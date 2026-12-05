from __future__ import annotations

import pytest

_PROVIDER_ENV_VARS = (
    "OPEN_MECHANIC_AI_PROVIDER",
    "OPEN_MECHANIC_LOCAL_URL",
    "OPEN_MECHANIC_LOCAL_MODEL",
    "OPEN_MECHANIC_LOCAL_API_KEY",
    "OPEN_MECHANIC_LOCAL_TIMEOUT",
)


@pytest.fixture(autouse=True)
def _clear_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _PROVIDER_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
