"""Shared test isolation."""
import shutil

import pytest

from pipeline import compile as compiler
from pipeline import designs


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
    """Every test reads an empty client registry, never clients/designs.json: the owner's real uploads must not change
    what the suite sees (the longest prompt, the design options). Uploads in tests still write their files under
    clients/<slug>/, with zz-test names the client_folders fixture removes."""
    path = tmp_path / "isolated_client_registry.json"
    path.write_text('{"designs": []}\n', encoding="utf-8")
    monkeypatch.setattr(designs, "CLIENT_REGISTRY", path)
    return path


@pytest.fixture
def client_folders():
    """Removes the clients/zz-test-* folders a test's uploads made; the owner's own client folders are never touched."""
    yield designs.CLIENTS_DIR
    for folder in designs.CLIENTS_DIR.glob("zz-test-*"):
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
