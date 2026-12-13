"""Resolve local Breeze sampling presets without leaking them into main.py."""

from __future__ import annotations

import random
from typing import NamedTuple

MODES = ("natural", "stable", "custom")
DEFAULT_TEMPERATURE = 0.9
DEFAULT_TOP_K = 50
DEFAULT_TOP_P = 1.0
DEFAULT_REPETITION = 1.1


class Sampling(NamedTuple):
    params: dict
    seed: int


def _random_seed() -> int:
    return random.randint(1, 2**31 - 1)


def fresh_seed() -> int:
    """A one-shot seed for preview resampling."""
    return _random_seed()


def _near(value: float, target: float, eps: float = 1e-6) -> bool:
    return abs(float(value) - target) < eps


def resolve_sampling(
    mode: str,
    *,
    temperature: float = DEFAULT_TEMPERATURE,
    top_k: int = DEFAULT_TOP_K,
    top_p: float = DEFAULT_TOP_P,
    repetition_penalty: float = DEFAULT_REPETITION,
    random_seed: bool = True,
    seed: int = 42,
    seed_override: int | None = None,
) -> Sampling:
    """Return the payload fields and the base seed for one synthesis job.

    ``params`` deliberately omits model defaults. Stable uses explicit values
    because its whole point is repeatability; custom only sends fields that
    differ from the defaults.
    """
    mode = str(mode or "natural").strip().lower()
    if mode not in MODES:
        mode = "natural"

    if mode == "natural":
        params: dict = {}
        chosen_seed = _random_seed()
    elif mode == "stable":
        params = {
            "temperature": 0.65,
            "top_k": 20,
            "repetition_penalty": 1.15,
        }
        chosen_seed = 42
    else:
        params = {}
        if not _near(temperature, DEFAULT_TEMPERATURE):
            params["temperature"] = float(temperature)
        if int(top_k) != DEFAULT_TOP_K:
            params["top_k"] = int(top_k)
        if not _near(top_p, DEFAULT_TOP_P):
            params["top_p"] = float(top_p)
        if not _near(repetition_penalty, DEFAULT_REPETITION):
            params["repetition_penalty"] = float(repetition_penalty)
        chosen_seed = _random_seed() if random_seed else int(seed)

    if seed_override is not None:
        chosen_seed = int(seed_override)
    return Sampling(params=params, seed=chosen_seed)
