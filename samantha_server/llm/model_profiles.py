"""Per-model profile registry.

A profile holds the decoding and transport knobs one model needs:
`chat_template_kwargs` (a free mapping, since models differ in what the
template accepts) and `max_tokens`. Lookup is by the EXACT model id oMLX
serves, which for a locally converted model is the directory name, not
an HF repo id (see the plan's § 3 gemma row). A prefixed path, a family
stem, or an extended id does not match: the registry is a list of models
we have run, not a family pattern.

What a profile does not hold:

- No grammar field. The JSON-schema grammar is required for every model
  (a model that cannot be constrained is not a candidate), so there is
  nothing to vary per model.
- No validation status. Whether a model passed the gate lives in its
  results doc under `docs/`, not in config that ships with the code.

Bump `version` when a profile's knobs change. It is stamped on the
receipt's traces, so a replay can tell which knobs produced a decision.

An unprofiled model runs with defaults (no chat_template_kwargs,
`config.LLM_MAX_TOKENS`). The served API refuses one in any mode; the
replay `--models` sweep allows it so candidates can be screened first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final


@dataclass(frozen=True)
class ModelProfile:
    """Decoding/transport knobs for one served model id."""

    version: int
    chat_template_kwargs: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    # None means "use config.LLM_MAX_TOKENS".
    max_tokens: int | None = None


# Per the model-evaluation results, Qwen3.5-35B-A3B-4bit keeps enable_thinking
# at the template default, so no profile sets chat_template_kwargs yet.
_PROFILES: Final[Mapping[str, ModelProfile]] = MappingProxyType(
    {
        "Qwen3-Next-80B-A3B-Instruct-4bit": ModelProfile(version=1),
        "gemma-4-26B-A4B-it-MLX-4bit": ModelProfile(version=1),
        "gemma-4-31b-it-4bit": ModelProfile(version=1),
        "Qwen3.8-27B-MLX-4bit": ModelProfile(version=1),
        "Qwen3.6-35B-A3B-4bit": ModelProfile(version=1),
        "Qwen3.5-35B-A3B-8bit": ModelProfile(version=1),
        "Qwen2.5-Coder-32B-Instruct-MLX-4bit": ModelProfile(version=1),
        "Qwen3.5-35B-A3B-4bit": ModelProfile(version=1),
    }
)


def profile_for(model_id: str) -> ModelProfile | None:
    """Return the profile for exactly `model_id`, or None if unprofiled."""
    return _PROFILES.get(model_id)


def resolve_max_tokens(model_id: str, requested: int | None) -> int:
    """Caller value, else the model's profile max_tokens, else config.LLM_MAX_TOKENS."""
    # Imported here: config refuses to import until the environment is in place.
    from samantha_server import config

    if requested is not None:
        return requested
    profile = profile_for(model_id)
    if profile is not None and profile.max_tokens is not None:
        return profile.max_tokens
    return config.LLM_MAX_TOKENS
