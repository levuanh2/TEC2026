"""Session-wide test safety: LOCAL database / Supabase only (tests/_db_target.py).

The guard itself runs in tests/__init__.py, which pytest imports before this file and before any
test module, so it also holds under --noconftest / --confcutdir. Here: a clean exit (code 4) when
it refused the session, and a report header saying what it decided.
"""

from __future__ import annotations

import os

import pytest

try:
    from tests import GUARD_DECISION as _DECISION
except RuntimeError as exc:                           # tests/__init__.py refused the session
    pytest.exit(str(exc), returncode=4)


#: The ini-loaded guard plugin is the FIRST layer (it runs before entry-point plugins, PYTEST_PLUGINS and `-p`);
#: tests/__init__.py is the second. Overriding the ini addopts (`-o addopts=`, `-c other.ini`) drops the first layer,
#: so a plugin loading before tests/ could reach a hosted target (test_without_the_ini_plugin_the_early_probe_does_connect).
#: Such a session is refused: an unguarded run is never valid QA evidence (Round 16 QA guard incident).
UNORDERED_GUARD_ENV = "AGRICARBON_UNORDERED_GUARD"
UNORDERED_GUARD_VALUE = "control-test-only"
GUARD_PLUGIN = "tests._db_target"


def _guard_plugin_is_ours(config) -> bool:
    from pathlib import Path
    plugin = config.pluginmanager.get_plugin(GUARD_PLUGIN)
    origin = getattr(plugin, "__file__", None)
    return origin is not None and Path(origin).resolve() == (Path(__file__).parent / "_db_target.py").resolve()


def pytest_configure(config):
    if _guard_plugin_is_ours(config):
        return
    if os.environ.get(UNORDERED_GUARD_ENV) == UNORDERED_GUARD_VALUE:
        return
    raise pytest.UsageError(
        "DB target guard: the pytest.ini plugin `-p tests._db_target` is not loaded (ini addopts overridden, e.g."
        " `-o addopts=` or `-c <other ini>`). Plugins could load before the guard and reach a non-local target, so"
        " this session is refused and is not valid QA evidence. Keep the ini addopts; add options after them.")


def pytest_report_header(config):
    if _DECISION.action == "neutralize":
        return ["DB target guard: hosted values from backend/.env IGNORED for this session "
                f"({', '.join(_DECISION.neutralize)}); DB tests run only against a LOCAL stack"]
    if _DECISION.action == "allow-hosted":
        return ["DB target guard: " + "; ".join(_DECISION.reasons)]
    return ["DB target guard: local targets only (connections to any other host are refused)"]
