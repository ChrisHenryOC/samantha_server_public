#!/usr/bin/env bash
# Sequential multi-model replay sweep with an oMLX restart per model.
#
# `replay --models a,b --n-sweeps N` loops sweeps outside and models inside,
# so oMLX swaps models on every sweep and sequential runs hit HTTP 507
# memory-pressure errors. This script instead gives each model a fresh oMLX
# process: start oMLX, health-check /v1/models, warm the model up, run
# `replay --models <m> --n-sweeps N`, stop oMLX, next model.
#
# Usage:
#   scripts/sweep_with_restart.sh --models A,B,C [options] [-- extra replay args]
#
# Options:
#   --models LIST       comma-separated model ids (required)
#   --n-sweeps N        sweeps per model (default 5)
#   --omlx-bin PATH     oMLX executable (default: $OMLX_BIN, else `omlx`), so
#                       the same script drives v0.3.12 and v0.6.4
#   --out DIR           output dir (default results/sweeps/<UTC stamp>)
#   --corpus DIR        scenario directory (default tests/fixtures/scenarios)
#   --health-timeout S  seconds to wait for /v1/models (default 180)
#
# Everything after `--` is passed to replay unchanged, e.g.
#   -- --include-category query --raw-capture-dir results/raw_capture
#
# Outputs, per model: <out>/<model>.log (replay stdout+stderr) and
# <out>/omlx-<model>.log (server log); plus <out>/summary.tsv with the
# replay exit code, the stable-accuracy line, the model report's
# refused_llm_unavailable and llm_step_errors counts, and the number of
# HTTP 507 responses in the log.
#
# Refuses to run if something already listens on the oMLX port: it only
# stops oMLX processes it started itself. Exits non-zero if any model logged
# a refused_llm_unavailable outcome or an LLM step error, printed no model
# report, oMLX failed to come up, or replay produced no accuracy line (it
# crashed). A replay exit code of 1 alone is not a failure here: replay
# returns 1 whenever a model is below its 99.5% gate, which is the expected
# result for most models this script compares.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

models=""
n_sweeps=5
omlx_bin="${OMLX_BIN:-omlx}"
out_dir="results/sweeps/$(date -u +%Y%m%dT%H%M%SZ)"
corpus="tests/fixtures/scenarios"
health_timeout=180
replay_extra=()

die() {
  echo "sweep_with_restart: $*" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --models) models="$2"; shift 2 ;;
    --n-sweeps) n_sweeps="$2"; shift 2 ;;
    --omlx-bin) omlx_bin="$2"; shift 2 ;;
    --out) out_dir="$2"; shift 2 ;;
    --corpus) corpus="$2"; shift 2 ;;
    --health-timeout) health_timeout="$2"; shift 2 ;;
    --) shift; replay_extra=("$@"); break ;;
    -h | --help) sed -n '2,35p' "$0"; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[[ -n "$models" ]] || die "--models is required"
command -v "$omlx_bin" > /dev/null || die "oMLX binary not found: $omlx_bin"

# .env supplies the environment config.py reads; replay re-reads it.
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi
# Resolve through samantha_server.config, so its defaults and its
# loopback-only URL check apply here too instead of copies of them.
cfg_out="$(uv run python -c 'from samantha_server import config as c
print(c.LLM_OMLX_BASE_URL)
print(c.LLM_OMLX_AUTH_TOKEN or "")
print("true" if c.LANGFUSE_ENABLED else "false")
print(c.LANGFUSE_BASE_URL)')" || die "samantha_server.config failed to load (see above)"
{
  read -r base_url
  read -r token
  read -r lf_enabled
  read -r lf_url
} <<< "$cfg_out"
port="${base_url##*:}"
port="${port%%/*}"

if lsof -nP -iTCP:"$port" -sTCP:LISTEN > /dev/null 2>&1; then
  die "port $port is already in use; stop the running oMLX first"
fi

if [[ "$lf_enabled" == "true" ]]; then
  curl -fsS -m 5 "$lf_url/api/public/health" > /dev/null \
    || die "Langfuse is enabled but $lf_url is not healthy; restart it first"
fi

mkdir -p "$out_dir"
summary="$out_dir/summary.tsv"
printf 'model\treplay_exit\tstable\trefused_llm_unavailable\tllm_step_errors\thttp_507\n' > "$summary"

auth_args=()
[[ -n "$token" ]] && auth_args=(-H "Authorization: Bearer $token")

omlx_pid=""

stop_omlx() {
  if [[ -n "$omlx_pid" ]] && kill -0 "$omlx_pid" 2> /dev/null; then
    kill "$omlx_pid"
    for _ in $(seq 1 60); do
      kill -0 "$omlx_pid" 2> /dev/null || break
      sleep 1
    done
    kill -0 "$omlx_pid" 2> /dev/null && kill -9 "$omlx_pid"
  fi
  omlx_pid=""
}
trap stop_omlx EXIT
trap 'exit 130' INT TERM

# Sum of a "<name>: N" line in the model report, or empty when it is absent.
report_count() {
  awk -v key="$1:" '$1 == key && $2 ~ /^[0-9]+$/ && NF == 2 {s += $2; n = 1} END {if (n) print s}' "$2"
}

# Waits until /v1/models lists $1. Returns non-zero on timeout or if oMLX dies.
wait_healthy() {
  local model="$1" deadline=$((SECONDS + health_timeout))
  while ((SECONDS < deadline)); do
    kill -0 "$omlx_pid" 2> /dev/null || return 1
    if curl -fsS -m 5 ${auth_args[@]+"${auth_args[@]}"} "$base_url/v1/models" 2> /dev/null \
      | grep -q "\"$model\""; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# One max_tokens=1 completion so the weights load before any timed request.
warm_up() {
  local model="$1"
  curl -fsS -m 600 ${auth_args[@]+"${auth_args[@]}"} -H "Content-Type: application/json" \
    -d "{\"model\":\"$model\",\"messages\":[{\"role\":\"user\",\"content\":\"ok\"}],\"max_tokens\":1}" \
    "$base_url/v1/chat/completions" > /dev/null
}

overall=0
IFS=',' read -r -a model_list <<< "$models"
for model in "${model_list[@]}"; do
  safe="${model//\//_}"
  log="$out_dir/$safe.log"
  echo "=== $model: starting oMLX ($omlx_bin)"

  "$omlx_bin" serve > "$out_dir/omlx-$safe.log" 2>&1 &
  omlx_pid=$!

  if ! wait_healthy "$model"; then
    echo "=== $model: oMLX not healthy within ${health_timeout}s; skipping" >&2
    printf '%s\tnot_run\t-\t-\t-\t-\n' "$model" >> "$summary"
    overall=1
    stop_omlx
    continue
  fi
  echo "=== $model: warming up"
  warm_up "$model" || echo "=== $model: warm-up request failed (replay will retry)" >&2

  echo "=== $model: replay --n-sweeps $n_sweeps (log: $log)"
  set +e
  PYTHONUNBUFFERED=1 uv run python -m samantha_server.scenarios.replay "$corpus" \
    --models "$model" --n-sweeps "$n_sweeps" --progress \
    ${replay_extra[@]+"${replay_extra[@]}"} > "$log" 2>&1
  rc=$?
  set -e

  stop_omlx

  # The N-sweep summary (and its Stable line) only prints for N > 1.
  stable="$(grep -m1 '^Stable accuracy:' "$log" | sed 's/^Stable accuracy: *//' || true)"
  [[ -n "$stable" ]] \
    || stable="$(grep -m1 '^Overall accuracy' "$log" | sed 's/^Overall accuracy *: *//' || true)"
  # Take the counts from the model report's own lines: a bare grep also
  # matches a line that reads 0. Without the refusal line, fall
  # back to counting mentions, which fails closed. Replay can print its
  # accuracy line and skip the model report, so a missing step-error line
  # fails the run too.
  refused="$(report_count refused_llm_unavailable "$log")"
  [[ -n "$refused" ]] || refused="$(grep -c 'refused_llm_unavailable' "$log" || true)"
  step_errors="$(report_count llm_step_errors "$log")"
  http507="$(grep -c "HTTP 507" "$log" || true)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$model" "$rc" "${stable:--}" "$refused" "${step_errors:--}" "$http507" >> "$summary"
  echo "=== $model: exit=$rc stable=${stable:--} refused_llm_unavailable=$refused llm_step_errors=${step_errors:--} http_507=$http507"
  ((refused == 0)) || overall=1
  if [[ -z "$step_errors" ]]; then
    echo "=== $model: no model report in $log; step errors unknown" >&2
    overall=1
  elif ((step_errors != 0)); then
    overall=1
  fi
  if [[ -z "$stable" ]]; then
    echo "=== $model: no accuracy line in $log; replay did not finish" >&2
    overall=1
  fi
done

echo
column -t -s $'\t' "$summary"
exit "$overall"
