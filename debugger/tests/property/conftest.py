"""Deterministic Hypothesis configuration for ONYX property/fuzz tests.

The expansion plan specifies a deterministic seed literal ``0xBAREMETAL`` for
``max_examples=200`` property runs (CI-blocking) and ``max_examples=10000``
nightly fuzz runs. That literal is not a valid hexadecimal integer, so derive a
stable 64-bit integer from its exact bytes and register it with Hypothesis.
"""

from __future__ import annotations

import hashlib
import os
import random

from hypothesis import HealthCheck, register_random, settings

ONYX_PROPERTY_SEED_TEXT = "0xBAREMETAL"
ONYX_PROPERTY_SEED = int.from_bytes(
    hashlib.sha256(ONYX_PROPERTY_SEED_TEXT.encode("ascii")).digest()[:8],
    "big",
)

_RANDOM = random.Random(ONYX_PROPERTY_SEED)
register_random(_RANDOM)

settings.register_profile(
    "onyx-property",
    max_examples=200,
    derandomize=True,
    deadline=None,
    suppress_health_check=[
        HealthCheck.function_scoped_fixture,
        HealthCheck.too_slow,
    ],
)
settings.register_profile(
    "onyx-fuzz",
    max_examples=10000,
    derandomize=True,
    deadline=None,
    suppress_health_check=[
        HealthCheck.function_scoped_fixture,
        HealthCheck.too_slow,
    ],
)
settings.load_profile(os.environ.get("ONYX_HYPOTHESIS_PROFILE", "onyx-property"))
