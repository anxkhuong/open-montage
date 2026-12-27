"""The product defaults to platform-only keys and a charging wallet; older tests cover the quota
and bring-your-own-key code paths, so switch those on/off unless a test says otherwise."""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio" / "server"))

# Importing ``app`` creates folders under PROJECTS_ROOT; never let a test run write into the real one.
_TEST_ROOT = tempfile.mkdtemp(prefix="om-studio-tests-")
os.environ["PROJECTS_ROOT"] = _TEST_ROOT
atexit.register(shutil.rmtree, _TEST_ROOT, ignore_errors=True)


@pytest.fixture(autouse=True)
def _legacy_modes(monkeypatch):
    monkeypatch.setenv("STUDIO_WALLET", "0")
    monkeypatch.setenv("STUDIO_BYOK", "1")
    monkeypatch.setenv("STUDIO_ADMIN_SELF_REGISTER", "1")
    monkeypatch.setenv("STUDIO_ADMIN_REQUIRE_2FA", "0")
    import rate_limit

    rate_limit.LIMITER.reset()
