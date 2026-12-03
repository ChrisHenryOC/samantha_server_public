"""AppState dataclass and build_app_state factory for the FastAPI service.

AppState owns all long-lived dependencies constructed at startup. The
build_app_state() factory performs eager validation and raises
MisconfiguredEnvironmentError for any misconfiguration — the process must
not start with a broken config.

Decision (G1): build_app_state() is synchronous. The lifespan wrapper in
app.py is async for FastAPI compatibility, but the body is sequential.

Decision (G2): WEB_CONCURRENCY > 1 is a hard-fail. See Phase 3 design doc
§ Step 1 for rationale (session-state correctness invariant).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from opentelemetry.sdk.trace import TracerProvider

from samantha_server.api.receipt_writer import ReceiptWriter
from samantha_server.errors import MisconfiguredEnvironmentError
from samantha_server.llm.client import LLMClient
from samantha_server.observability.cached_probe import (
    CachedProbe,
    make_langfuse_probe,
    make_langfuse_stub_probe,
)
from samantha_server.observability.counters import CounterRegistry
from samantha_server.observability.drift import DriftMonitor
from samantha_server.queue.priority import PriorityEventQueue
from samantha_server.rules.loader import RuleIndex
from samantha_server.rules.query_executor import CatalogEntry, build_rule_failed_catalog
from samantha_server.scenarios.loader import Scenario
from samantha_server.skills.loader import SkillSpec

_log = logging.getLogger(__name__)

# Type aliases for Step-1 index shapes.
# ScenarioIndex and SkillIndex are plain Mappings at this point; named here
# so the AppState field types are readable and Steps 2/5/8/9/12 can widen them.
ScenarioIndex = Mapping[str, Scenario]
SkillIndex = Mapping[str, SkillSpec]


async def _cancel_and_await_task(
    task: asyncio.Task[None],
    *,
    label: str,
) -> None:
    """Cancel a single asyncio.Task and await it, logging appropriately.

    If the task already exited with an exception before shutdown, logs the
    exception at ERROR level. If the task is still running,
    cancels it and awaits it; non-CancelledError exceptions from the drain
    are logged at WARNING level and suppressed.

    ``cancelled()`` must be checked before ``.exception()`` because the
    latter raises CancelledError on a cancelled task.
    """
    if task.done():
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                _log.error(
                    "%s exited with exception before shutdown",
                    label,
                    exc_info=exc,
                )
    else:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            _log.exception("%s raised during shutdown drain", label)


@dataclass
class AppState:
    """All long-lived dependencies for the samantha_server FastAPI service.

    Constructed once by build_app_state() at startup. Steps 8/9/12 will
    extend this with tracer and drift_monitor fields respectively.

    Fields
    ------
    rule_index:
        Indexed RuleSpec objects, loaded from specs/ at startup.
    scenario_index:
        Mapping of scenario_id → Scenario loaded at startup.
    skill_index:
        Mapping of skill_name → SkillSpec loaded at startup.
    llm_client:
        Initialized LLM client implementation.
    receipt_writer:
        Owns the shared SQLite write connection (check_same_thread=False).
        Must satisfy ReceiptWriterProtocol.
    receipt_write_lock:
        asyncio.Lock serializing writes to receipt_writer from to_thread workers.
    counters:
        Process-lifetime monotonic counters for silent-loss observability.
    langfuse_probe:
        Cached readiness probe for the Langfuse exporter (Step 9 wires real probe).
    queue:
        Bounded priority event queue (Step 2). Constructed from cfg.QUEUE_BOUND
        by build_app_state(). Step 4 replaces the consumer body with dispatch_event.
    receipt_audit_conn:
        Read-only (query_only=1) SQLite connection for receipt read endpoints
        (Step 5.5). Structurally prevents accidental writes from the read path.
        Closed by aclose().
    consumer_task:
        Long-lived asyncio.Task that drains the queue. None until lifespan
        starts it in app.py. Cancelled and awaited in the lifespan finally clause.
    rule_failed_catalog:
        The ``rule_failed`` allowlist resolved against ``rule_index`` once at
        startup (design D5), so a misconfigured allowlist fails startup and no
        request re-walks or re-hashes the specs. ``None`` only on the unit-test
        path that builds AppState directly; the handler then refuses any
        ``rule_failed`` operation.
    is_draining:
        Set to True by the SIGTERM handler. Step 4 consumers check this flag
        and return 503 during the drain window.
    """

    rule_index: RuleIndex
    scenario_index: ScenarioIndex
    skill_index: SkillIndex
    llm_client: LLMClient
    receipt_writer: ReceiptWriter
    receipt_write_lock: asyncio.Lock
    counters: CounterRegistry
    langfuse_probe: CachedProbe
    commit_sha: str
    queue: PriorityEventQueue
    receipt_audit_conn: sqlite3.Connection
    consumer_task: asyncio.Task[None] | None = field(default=None)
    is_draining: bool = field(default=False)
    rule_failed_catalog: Mapping[str, CatalogEntry] | None = field(default=None)
    # ``None`` means OTel was not configured — the unit-test path that
    # builds AppState directly via ``make_minimal_app_state``.
    tracer_provider: TracerProvider | None = field(default=None)
    # Drift monitor + its lifespan task. None on the unit-test path
    # that builds AppState directly via the test helpers.
    drift_monitor: DriftMonitor | None = field(default=None)
    drift_task: asyncio.Task[None] | None = field(default=None)

    async def aclose(self) -> None:
        """Release long-lived resources on shutdown.

        Cancels and awaits consumer_task, then closes the SQLite write
        connection owned by receipt_writer. The receipt-writer close runs
        unconditionally: a non-CancelledError raised by the
        consumer (Step 4 dispatch_event panic) is logged but does not
        abort the close path. SQLite leaks are worse than a noisy log.

        Shutdown drain: after cancelling the consumer task, drains any
        payloads still in the queue and resolves their futures with
        ShutdownError so in-flight POST /events requests return promptly
        rather than hanging until their timeout expires.
        """
        from samantha_server.api.events import _QueuePayload
        from samantha_server.errors import ShutdownError

        if self.consumer_task is not None:
            await _cancel_and_await_task(self.consumer_task, label="consumer task")

        # Cancel + await the drift-alarm task using the same pattern.
        if self.drift_task is not None:
            await _cancel_and_await_task(self.drift_task, label="drift task")

        # Drain any payloads still in the queue after the consumer exits.
        # These items were enqueued but never dequeued — resolve their futures
        # with ShutdownError so POST /events callers get a deterministic error
        # rather than hanging until EVENT_DISPATCH_TIMEOUT_SEC fires.
        pending_count = self.queue.qsize()
        if pending_count > 0:
            _log.info(
                "Draining ~%d queued payload(s) on shutdown"
                " (estimate; heap may contain tombstones)",
                pending_count,
            )
        resolved = 0
        failed = 0
        # Drain the raw heap until it is empty.
        # range(qsize()) would under-drain when tombstones precede live items
        # on the heap: qsize() counts live items only, but get_nowait() dequeues
        # from the raw heap which includes tombstones. Looping until QueueEmpty
        # guarantees every live item is reached regardless of heap composition.
        while True:
            try:
                raw_item = self.queue._queue.get_nowait()
            except asyncio.QueueEmpty:
                # Normal loop exit — heap exhausted.
                break
            # Mirror the tombstone-skip logic from PriorityEventQueue.get():
            # a QueueItem is a tombstone when it has an event_id that is no
            # longer present in _id_map (cancel() removed the mapping).
            # Anonymous items (event_id=None) are always live.
            event_id = raw_item.event_id
            if event_id is not None and event_id not in self.queue._id_map:
                _log.debug("Shutdown drain: skipping tombstone for event_id %r", event_id)
                continue
            try:
                payload: _QueuePayload = raw_item.item
                # Count only futures this drain actually resolved — a
                # pre-settled future passing through is not a resolution
                #.
                if not payload.future.done():
                    payload.future.set_exception(ShutdownError())
                    resolved += 1
            except Exception:
                # An error draining this individual item must not strand the
                # remaining items — log and continue (review #3).
                failed += 1
                _log.error(
                    "Shutdown drain: failed to drain queued payload",
                    exc_info=True,
                )
        if resolved > 0 or failed > 0:
            if failed > 0:
                _log.info(
                    "Resolved %d pending future(s) with ShutdownError (%d failed to drain)",
                    resolved,
                    failed,
                )
            else:
                _log.info("Resolved %d pending future(s) with ShutdownError", resolved)

        # Wrap each close in try/except so that a failure in
        # receipt_writer.close() never prevents receipt_audit_conn.close()
        # from running. SQLite connection leaks are worse than a noisy log
        #.
        # Suppression semantics preserved: neither path may raise out of aclose().
        # Failures are logged at WARNING with exc_info so they are diagnosable
        # (a WAL-checkpoint-at-shutdown failure is the expected scenario).
        try:
            self.receipt_writer.close()
        except Exception:
            _log.warning("receipt_writer.close() raised during aclose", exc_info=True)
        try:
            self.receipt_audit_conn.close()
        except Exception:
            _log.warning("receipt_audit_conn.close() raised during aclose", exc_info=True)

        # Step 8: Flush in-flight spans on shutdown. Provider
        # shutdown is intentionally skipped — the global TracerProvider
        # may be shared (test isolation; OTel's set_tracer_provider is
        # one-shot per process), and a Python exit handler reclaims the
        # batch processors anyway. Both the False-return and
        # raised-exception paths bump ``counters.otel_export_failures``
        # so /readyz surfaces the silent loss; the exception is logged
        # but does not abort the rest of aclose. Using try/except
        # rather than contextlib.suppress here is load-bearing — the
        # suppress form would skip the counter increment when
        # force_flush raises (the increment would never run).
        if self.tracer_provider is not None:
            try:
                if not bool(self.tracer_provider.force_flush(30_000)):
                    self.counters.otel_export_failures.increment()
            except Exception as exc:
                self.counters.otel_export_failures.increment()
                # exc_info for parity with the other aclose
                # failure logs (was message-only).
                _log.warning(
                    "OTel provider force_flush raised during aclose: %s: %s",
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )


def build_app_state(
    *,
    _llm_client_override: LLMClient | None = None,
) -> AppState:
    """Construct every long-lived dependency; raise MisconfiguredEnvironmentError on misconfig.

    This is the startup-fatal validation path. Any failure here produces a
    non-zero process exit before /readyz ever serves a request.

    Validation performed:
    - WEB_CONCURRENCY must be 1 (G2: single-worker v0 invariant).
    - QUEUE_BOUND must be > 0 (already enforced at config import).
    - Phase-2 secrets (RECEIPT_SIGNING_KEY, PHI_HASH_SALT) validated by config.py.

    Parameters
    ----------
    _llm_client_override:
        Internal test-only override for the LLM client. Not part of the public
        API; tests monkeypatch this to avoid loading MLX model weights.
    """
    # Lazy import to avoid triggering config sentinel at collection time.
    import samantha_server.config as cfg

    # G2: hard-fail if operator accidentally sets WEB_CONCURRENCY > 1.
    # No escape hatch ships in v0; multi-worker support is the only legitimate override.
    if cfg.WEB_CONCURRENCY > 1:
        raise MisconfiguredEnvironmentError(
            f"WEB_CONCURRENCY={cfg.WEB_CONCURRENCY} is not supported in v0. "
            "samantha_server v0 must run as a single Uvicorn worker "
            "(--workers 1 / WEB_CONCURRENCY=1) for session-state correctness. "
            "See the multi-worker migration plan."
        )

    # Load engine indexes.
    rule_index = _load_rule_index()
    try:
        rule_failed_catalog = build_rule_failed_catalog(rule_index)
    except ValueError as exc:
        raise MisconfiguredEnvironmentError(str(exc)) from exc
    scenario_index = _load_scenario_index()
    skill_index = _load_skill_index()

    # Initialize the LLM client.
    llm_client = _llm_client_override if _llm_client_override is not None else _build_llm_client()

    # Open the receipt store. Uses a shared connection with check_same_thread=False
    # so to_thread workers can write without opening new connections.
    db_path = Path(cfg.RECEIPTS_DB_PATH)
    receipt_writer = ReceiptWriter.open(db_path)

    # Open a separate read-only (query_only=1) connection for the receipt read
    # endpoints (Step 5.5). Structural separation prevents accidental writes
    # from the read path.
    from samantha_server.receipts.store import _open_audit_conn

    receipt_audit_conn = _open_audit_conn(db_path)

    # Build the Langfuse probe. When LANGFUSE_ENABLED=false (the
    # test/CI default) the stub probe reports ``not_configured`` —
    # /readyz surfaces this as degraded JSON without making an outbound
    # call. When enabled, the real probe hits
    # ``{LANGFUSE_BASE_URL}/api/public/health`` with 5s TTL caching so a
    # /readyz flood doesn't amplify outbound traffic.
    if cfg.LANGFUSE_ENABLED:
        langfuse_probe = make_langfuse_probe(
            base_url=cfg.LANGFUSE_BASE_URL,
            ttl_sec=float(cfg.READYZ_LANGFUSE_PROBE_TTL_SEC),
            timeout_sec=cfg.READYZ_LANGFUSE_PROBE_TIMEOUT_SEC,
        )
    else:
        langfuse_probe = make_langfuse_stub_probe(ttl_sec=float(cfg.READYZ_LANGFUSE_PROBE_TTL_SEC))

    # Compute commit SHA once at startup; /version reads from AppState
    # rather than forking a subprocess per request.
    from samantha_server.api.health import get_commit_sha

    # Build the priority event queue (Step 2). consumer_task is left None
    # here; app.py's lifespan starts the task after build_app_state returns.
    queue = PriorityEventQueue(maxsize=cfg.QUEUE_BOUND)

    counters = CounterRegistry()

    # Build the drift monitor. It always exists (the rolling deque
    # keeps recording even when ``DRIFT_ALARM_WEBHOOK_URL`` is unset);
    # the webhook itself is gated on the URL inside ``check_and_fire``.
    drift_monitor = DriftMonitor(
        webhook_url=cfg.DRIFT_ALARM_WEBHOOK_URL,
        threshold=cfg.DRIFT_ALARM_THRESHOLD,
        window_sec=cfg.DRIFT_ALARM_WINDOW_SEC,
        check_interval_sec=cfg.DRIFT_ALARM_CHECK_INTERVAL_SEC,
        deque_maxlen=cfg.DRIFT_DEQUE_MAXLEN,
        counters=counters,
    )

    return AppState(
        rule_index=rule_index,
        rule_failed_catalog=rule_failed_catalog,
        scenario_index=scenario_index,
        skill_index=skill_index,
        llm_client=llm_client,
        receipt_writer=receipt_writer,
        receipt_write_lock=asyncio.Lock(),
        counters=counters,
        langfuse_probe=langfuse_probe,
        commit_sha=get_commit_sha(),
        queue=queue,
        receipt_audit_conn=receipt_audit_conn,
        drift_monitor=drift_monitor,
    )


# ---------------------------------------------------------------------------
# Private loader helpers
# ---------------------------------------------------------------------------


def _load_rule_index() -> RuleIndex:
    """Load and index rules from the default specs directory."""
    from samantha_server.rules.loader import RuleIndex, load_rule_specs

    specs_dir = Path(__file__).resolve().parents[1] / "rules" / "specs"
    if not specs_dir.exists():
        # No specs directory yet — return empty index.
        return RuleIndex([])
    return RuleIndex(load_rule_specs(specs_dir))


def _load_scenario_index() -> ScenarioIndex:
    """Load and index scenarios from the configured scenarios directory.

    Path comes from the ``SCENARIOS_DIR`` env var (read here rather than
    via ``config.py`` to keep the orchestrator boot path lazy; M2
    notes path-traversal validation as a follow-up). Defaults to the
    in-repo ``samantha_server/scenarios/`` package directory, which
    carries no built-in corpus.

    Returns an empty index when:
      - the directory does not exist, OR
      - the directory exists but is genuinely empty.

    Any other failure (malformed files, schema-version mismatch, future
    ``ScenarioCorpusError`` variants) propagates and crashes the lifespan,
    per the plan's "build_app_state raises loudly on misconfig" invariant
.
    """
    from samantha_server.scenarios.index import build_scenario_index
    from samantha_server.scenarios.loader import load_scenarios

    default_dir = Path(__file__).resolve().parents[2] / "scenarios"
    scenarios_dir = Path(os.environ.get("SCENARIOS_DIR", str(default_dir)))

    # Minimal path-traversal denylist. The bare-env-var read
    # bypasses config.py validators; a hostile or accidental
    # ``SCENARIOS_DIR=/etc`` would otherwise walk a system directory.
    # This isn't a full allowlist (POC concession — the comprehensive
    # version would route through an `_optional_path_under` helper);
    # rejecting the obvious system roots is enough to defang the attack.
    resolved = scenarios_dir.resolve()
    for forbidden in (Path("/etc"), Path("/proc"), Path("/sys"), Path("/dev")):
        if resolved.is_relative_to(forbidden):
            raise MisconfiguredEnvironmentError(
                f"SCENARIOS_DIR resolves under a system directory ({forbidden}); "
                "refusing to load. Point SCENARIOS_DIR at a corpus directory "
                "under your home or the repo. (Raw value omitted per G18.)"
            )

    if not scenarios_dir.exists():
        return {}

    # Empty-directory case: no files to load. Test explicitly rather than
    # catching a non-empty-malformed_files ScenarioCorpusError, which
    # silently absorbed schema-version errors.
    if not any(scenarios_dir.iterdir()):
        return {}

    scenarios = load_scenarios(scenarios_dir)
    return build_scenario_index(scenarios)


def _load_skill_index() -> SkillIndex:
    """Load and index skills from the default specs directory.

    discover() returns a dict[skill_name, SkillSpec] keyed by skill name.
    """
    from samantha_server.skills.loader import discover

    return discover()


def _build_llm_client(*, allow_unprofiled: bool = False) -> LLMClient:
    """Build the LLM client from config.

    The oMLX branch refuses a model id with no profile in
    `llm/model_profiles.py`, in every output mode (specimen review calls
    `complete_json` regardless of mode), because serving it would run on
    defaults no one has validated. `allow_unprofiled=True` lifts that for the
    replay `--models` sweep, which screens candidates before they have a
    profile.

    PHI invariant: the literal clinical-query text
    travels in the LLM prompt unredacted under the local-LLM +
    self-hosted-Langfuse topology. Every provider listed below MUST be
    loopback-constrained (in-process MLX or a localhost-only server such
    as oMLX, with config-level URL validation in samantha_server.config).
    Adding a cloud provider (OpenAI, Anthropic, Bedrock, etc.) to this
    acceptlist would silently transit query text in cleartext over a
    third-party boundary and is NOT permitted under the current PHI policy.
    """
    import samantha_server.config as cfg
    from samantha_server.llm.mlx_client import MLXClient
    from samantha_server.llm.model_profiles import profile_for
    from samantha_server.llm.omlx_client import OMLXClient

    if cfg.LLM_PROVIDER == "mlx":
        # MLXClient accepts model_path only; model_name is stored in config for audit logs.
        return MLXClient(model_path=cfg.LLM_MODEL_PATH)

    if cfg.LLM_PROVIDER == "omlx":
        if not allow_unprofiled and profile_for(cfg.LLM_MODEL_NAME) is None:
            raise MisconfiguredEnvironmentError(
                f"LLM_MODEL_NAME={cfg.LLM_MODEL_NAME!r} has no model profile; the served "
                "API refuses an unprofiled model. Add a profile to "
                "samantha_server/llm/model_profiles.py to serve it."
            )
        # OMLXClient probes the loopback oMLX server at construction.
        return OMLXClient()

    raise MisconfiguredEnvironmentError(
        f"Unknown LLM_PROVIDER={cfg.LLM_PROVIDER!r}. Supported: 'mlx', 'omlx'."
    )


__all__ = ["AppState", "ScenarioIndex", "SkillIndex", "build_app_state"]
