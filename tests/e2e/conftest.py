"""Gate for the browser tests in this folder.

They start a real Streamlit server and a headless Chrome and take several minutes, so a plain `pytest -q`
skips them. Run them with either of
    .venv/Scripts/python.exe -m pytest tests/e2e -m e2e
    SHOP_AIR_E2E=1 .venv/Scripts/python.exe -m pytest tests/e2e
"""
import importlib.util
import os

import pytest

# Without Playwright (requirements-dev.txt) these modules cannot even be imported, so pytest does not
# collect them at all and a plain `pytest -q` still runs the unit tests.
if importlib.util.find_spec("playwright") is None:
    collect_ignore_glob = ["*.py"]


def pytest_configure(config):
    config.addinivalue_line("markers", "e2e: end-to-end browser test (needs Chrome; run with -m e2e)")


def _enabled(config) -> bool:
    return os.environ.get("SHOP_AIR_E2E") == "1" or "e2e" in (config.getoption("-m") or "")


def pytest_collection_modifyitems(config, items):
    if _enabled(config):
        return
    skip = pytest.mark.skip(reason="browser test: run with -m e2e or SHOP_AIR_E2E=1")
    for item in items:
        if "e2e" in item.keywords:
            item.add_marker(skip)
