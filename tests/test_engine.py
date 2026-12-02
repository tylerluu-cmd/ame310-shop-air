"""The validated engine must still pass every check, and nothing in airlab may import the interface."""
import pathlib
import re

from airlab.validation import all_checks


def test_all_validation_checks_pass():
    checks = all_checks()
    assert len(checks) == 18
    failed = [c["name"] for c in checks if not c["ok"]]
    assert not failed, failed


def test_model_is_separate_from_interface():
    pkg = pathlib.Path(__file__).resolve().parent.parent / "airlab"
    for f in pkg.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import|from)\s+(streamlit|plotly)", text, re.M), f.name
