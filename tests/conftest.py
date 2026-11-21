"""Shared test isolation."""
from pathlib import Path

import pytest

from pipeline import compile as compiler
from pipeline import designs

REAL_CLIENTS_DIR = designs.ROOT / designs.CLIENTS_FOLDER  # the owner's real client folder: never written by a test


def _listing(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) if folder.exists() else []


@pytest.fixture(autouse=True, scope="session")
def real_clients_untouched():
    """The owner's real clients/ folder lists the same files after the suite as before it (names only: no client file
    is read)."""
    before = _listing(REAL_CLIENTS_DIR)
    yield
    assert _listing(REAL_CLIENTS_DIR) == before, "a test wrote under the real clients/ folder"


@pytest.fixture(autouse=True)
def isolated_prompt_rules(monkeypatch, tmp_path):
    """Every test compiles with an empty rules file, never brand/prompt_rules.json: an owner switching a rule on must
    not change what the suite sees. A test that needs rules points compiler.RULES_PATH at its own file."""
    path = tmp_path / "isolated_prompt_rules.json"
    path.write_text('{"rules": []}\n', encoding="utf-8")
    monkeypatch.setattr(compiler, "RULES_PATH", path)
    return path


@pytest.fixture(autouse=True)
def isolated_client_registry(monkeypatch, tmp_path):
    """Every test reads an empty client registry and writes client files under its own temporary clients/ folder,
    never the real clients/ (designs.CLIENTS_DIR is the one copy every module reads): the owner's real uploads must
    not change what the suite sees, and the suite never touches them. The registry still names files
    clients/<slug>/<name>; designs.client_path finds them in the temporary folder."""
    folder = tmp_path / "clients"
    path = tmp_path / "isolated_client_registry.json"
    path.write_text('{"designs": []}\n', encoding="utf-8")
    monkeypatch.setattr(designs, "CLIENTS_DIR", folder)
    monkeypatch.setattr(designs, "CLIENT_REGISTRY", path)
    return path


@pytest.fixture
def client_folders():
    """The test's own clients/ folder (temporary, removed with tmp_path): nothing to clean up in the real one."""
    return designs.CLIENTS_DIR
