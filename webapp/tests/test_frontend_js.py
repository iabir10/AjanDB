"""Runs the frontend's Node unit tests (tests/js/*.test.js) as part of the
normal pytest suite, so a regression in the browser-side HTML escaping fails
the same `pytest` run as everything else. Skipped when Node isn't installed."""
import os
import shutil
import subprocess

import pytest

JS_TEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js")


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_frontend_js_unit_tests_pass():
    test_files = sorted(
        os.path.join(JS_TEST_DIR, f) for f in os.listdir(JS_TEST_DIR) if f.endswith(".test.js"))
    assert test_files, "no frontend JS tests found"
    result = subprocess.run(
        ["node", "--test", *test_files], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
