"""Shared test fixtures."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    """Load an anonymised Glowmarkt response from tests/fixtures."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock: Any, enable_custom_integrations: None) -> None:
    """Start the recorder (a dependency) and allow integrations from custom_components/.

    ``recorder_mock`` must come before ``hass`` is created, hence first here.
    """
    return


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry failed Glowmarkt requests at once, so tests stay fast."""
    monkeypatch.setattr("custom_components.uk_smart_meter_statistics.api.RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(
        "custom_components.uk_smart_meter_statistics.statistics.CATCHUP_MAX_DELAY", 0.0
    )
