"""Backward-compat golden test for LLM-trace receipts.

tests/regression/golden_llm_trace_receipts.json holds two receipts signed with
the code as it stood BEFORE engine provenance was added to QueryTrace and
LLMReviewTrace: a JSON-success QueryTrace and a JSON-success LLMReviewTrace.
Each entry is the stored ``payload_json`` plus the detached signature, signed
with a fixed deterministic test key (seed = bytes(range(32))).

The test rehydrates each payload the way the audit path does
(``EngineDecision.model_validate_json``) and asserts the signature still
verifies. New default-valued trace fields must therefore stay out of the
canonical payload (``exclude_defaults``) for receipts that predate them.

This file is a safety net, never regenerated silently. If the fixture is
missing the test fails. Regeneration is a reviewed, deliberate act: sign
fresh receipts for the same two decisions with the seed above and key id
"v1", and write each ``canonical_payload_bytes().decode()`` and
``signature.hex()`` into the JSON. Only regenerate after a deliberate
serialization change whose break of historical receipts has been accepted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from samantha_server.engine.decision import EngineDecision
from samantha_server.receipts.signing import (
    SignedReceipt,
    VerificationResult,
    _canonical_signing_payload,
    verify_signature,
)

_GOLDEN_PATH = Path(__file__).parent / "golden_llm_trace_receipts.json"
_ULID = "0" * 26


def _load_golden() -> dict[str, object]:
    if not _GOLDEN_PATH.exists():
        pytest.fail(
            "Golden file tests/regression/golden_llm_trace_receipts.json is missing. "
            "It holds pre-provenance receipts and is never regenerated silently. "
            "To regenerate (only after a reviewed, deliberate serialization change): "
            "sign a JSON-success QueryTrace decision and a JSON-success LLMReviewTrace "
            "decision with seed bytes(range(32)) and key id 'v1', then write each "
            "canonical_payload_bytes().decode() and signature.hex() into the JSON."
        )
    loaded: dict[str, object] = json.loads(_GOLDEN_PATH.read_text())
    return loaded


@pytest.mark.parametrize("name", ["query_json_success", "llm_review_json_success"])
def test_pre_gh471_receipt_still_verifies(name: str) -> None:
    golden = _load_golden()
    entry = golden["receipts"][name]  # type: ignore[index]
    payload_json: str = entry["payload_json"]
    decision = EngineDecision.model_validate_json(payload_json)
    receipt = SignedReceipt(
        receipt_id=_ULID,
        decision=decision,
        signer_key_id=str(golden["key_id"]),
        signature=bytes.fromhex(entry["signature_hex"]),
        signed_at_utc=datetime.now(tz=UTC),
    )

    result = verify_signature(
        receipt,
        current_key=bytes.fromhex(str(golden["key_seed_hex"])),
        current_key_id=str(golden["key_id"]),
    )

    assert result is VerificationResult.VALID
    assert _canonical_signing_payload(decision).decode() == payload_json
