"""Tests for samantha_server.llm.model_profiles."""

from __future__ import annotations

import dataclasses
from types import MappingProxyType

import pytest

from samantha_server.llm import model_profiles
from samantha_server.llm.model_profiles import ModelProfile, profile_for, resolve_max_tokens

_PROFILED_IDS = [
    "Qwen3-Next-80B-A3B-Instruct-4bit",
    "gemma-4-26B-A4B-it-MLX-4bit",
    "Qwen3.5-35B-A3B-8bit",
    "Qwen2.5-Coder-32B-Instruct-MLX-4bit",
    "Qwen3.5-35B-A3B-4bit",
    "gemma-4-31b-it-4bit",
    "Qwen3.8-27B-MLX-4bit",
    "Qwen3.6-35B-A3B-4bit",
]


@pytest.mark.parametrize("model_id", _PROFILED_IDS)
def test_profiled_id_returns_version_1_profile_with_no_knobs(model_id: str) -> None:
    """Every served id has a v1 profile; none sets kwargs or max_tokens.

    By decision, Qwen3.5-35B-A3B-4bit keeps enable_thinking at the
    template default, so no profile carries chat_template_kwargs.
    """
    profile = profile_for(model_id)

    assert profile is not None
    assert profile.version == 1
    assert dict(profile.chat_template_kwargs) == {}
    assert profile.max_tokens is None


@pytest.mark.parametrize(
    "model_id",
    [
        "mlx-community/Qwen3-Next-80B-A3B-Instruct-4bit",  # nosec: model-id
        "Qwen3.5-35B-A3B",  # family stem of two profiled ids
        "Qwen3.5-35B-A3B-4bit-extra",
        "Qwen3.5-27B",  # old substring entry, not carried over
        "",
    ],
)
def test_lookup_is_exact_not_substring(model_id: str) -> None:
    """A prefixed path, stem, or extended id must not match a profiled id."""
    assert profile_for(model_id) is None


def test_unknown_model_returns_none() -> None:
    assert profile_for("some-arbitrary-model-id-2099") is None


def test_profile_is_immutable() -> None:
    """The registry hands out shared objects, so neither field may be mutated."""
    profile = profile_for("Qwen3.5-35B-A3B-4bit")
    assert profile is not None

    with pytest.raises(dataclasses.FrozenInstanceError):
        profile.version = 2  # type: ignore[misc]
    with pytest.raises(TypeError):
        profile.chat_template_kwargs["x"] = 1  # type: ignore[index]


def test_profile_defaults() -> None:
    profile = ModelProfile(version=3)

    assert dict(profile.chat_template_kwargs) == {}
    assert profile.max_tokens is None


@pytest.fixture
def capped_profile(monkeypatch: pytest.MonkeyPatch) -> str:
    """Register a profile with max_tokens=321 and return its model id."""
    model_id = "capped-model"
    monkeypatch.setattr(
        model_profiles,
        "_PROFILES",
        MappingProxyType({model_id: ModelProfile(version=2, max_tokens=321)}),
    )
    return model_id


def test_resolve_max_tokens_caller_value_wins(capped_profile: str) -> None:
    assert resolve_max_tokens(capped_profile, 99) == 99


def test_resolve_max_tokens_falls_back_to_profile(capped_profile: str) -> None:
    assert resolve_max_tokens(capped_profile, None) == 321


def test_resolve_max_tokens_falls_back_to_config_default() -> None:
    from samantha_server import config

    # Profiled with no max_tokens, and unprofiled: both use the config default.
    assert resolve_max_tokens("Qwen3.5-35B-A3B-4bit", None) == config.LLM_MAX_TOKENS
    assert resolve_max_tokens("some-unprofiled-model", None) == config.LLM_MAX_TOKENS
