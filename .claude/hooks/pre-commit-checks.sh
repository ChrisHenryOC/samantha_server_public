#!/bin/bash
# PreToolUse hook: run pytest and mypy before git commit commands
# Note: matcher in settings.json is "Bash" (broadest available); this script
# filters internally to only intercept git commit commands.

if ! command -v jq &>/dev/null; then
  echo "pre-commit-checks: jq is required but not installed" >&2
  exit 2
fi

INPUT=$(cat)
COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // empty')

# Only intercept commands that run git commit (anchored match, not substring)
if [[ ! "$COMMAND" =~ (^|[[:space:];&|])git[[:space:]]+commit([[:space:]]|$) ]]; then
  exit 0
fi

if [[ -z "$CLAUDE_PROJECT_DIR" ]]; then
  echo "pre-commit-checks: CLAUDE_PROJECT_DIR is not set, blocking commit" >&2
  exit 2
fi
cd "$CLAUDE_PROJECT_DIR" || { echo "pre-commit-checks: cannot cd to $CLAUDE_PROJECT_DIR" >&2; exit 2; }

# Skip cleanly when the Python project hasn't been initialized yet (pre-Phase-1).
# The hook activates automatically once `pyproject.toml` and `tests/` exist.
if [[ ! -f "pyproject.toml" || ! -d "tests" ]]; then
  exit 0
fi

# Run pytest
OUTPUT=$(uv run pytest --tb=short -q 2>&1)
EXIT_CODE=$?

if [[ $EXIT_CODE -ne 0 ]]; then
  # Block the commit - exit code 2 blocks the tool
  echo "$OUTPUT" >&2
  # Matches every probe-failure cause in samantha_server/llm/omlx_client.py:
  # "oMLX server probe ..." (unreachable, HTTP error) and "oMLX probe
  # response ..." (not ready, bad shape).
  if [[ "$OUTPUT" =~ oMLX\ (server\ )?probe ]]; then
    echo "pre-commit-checks: pytest failed because the oMLX probe failed (server unreachable or not ready, a known local condition) - start or restart oMLX at the configured base URL and retry." >&2
  fi
  exit 2
fi

# Run mypy. No path argument: an explicit path overrides [tool.mypy] files,
# which covers both samantha_server/ and .claude/scripts/ (see the comment
# in scripts/ci/run.sh). The redirect is placed before the command, not
# glued to it, so this line reads as a bare `uv run mypy` invocation to
# tests/harness/test_harness_prompt_files.py's path-argument guard.
MYPY_OUTPUT=$(2>&1 uv run mypy)
MYPY_EXIT_CODE=$?

if [[ $MYPY_EXIT_CODE -ne 0 ]]; then
  echo "$MYPY_OUTPUT" >&2
  exit 2
fi

exit 0
