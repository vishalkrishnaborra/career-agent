from functools import partial

import pytest

from backend import browser_inspection


@pytest.fixture(autouse=True)
def headless_application_previews(monkeypatch):
    """Exercise the production preview flow without opening a foreground window."""
    monkeypatch.setattr(browser_inspection, "open_offline_preview",
                        partial(browser_inspection.open_offline_preview, headless=True))
