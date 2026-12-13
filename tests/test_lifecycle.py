import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("balatro_lifecycle", ROOT / "scripts" / "runtime.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


@pytest.fixture
def install_tree(tmp_path, monkeypatch):
    private = tmp_path / "runtime"
    private.mkdir()
    (private / "game-token").write_text("test-only-" + "x" * 40)
    mods = tmp_path / "profile" / "Mods"
    mods.mkdir(parents=True)
    game = tmp_path / "game"
    game.mkdir()
    (game / "Balatro.exe").write_bytes(b"fixture")
    monkeypatch.setattr(runtime, "RUNTIME", private)
    monkeypatch.setattr(runtime, "tokens", lambda: None)
    monkeypatch.setattr(runtime, "any_game_running", lambda: False)
    monkeypatch.setattr(runtime, "mods_path", lambda: mods)
    return private, mods, game


def test_install_and_restore_preserve_original_and_unrelated_mods(install_tree):
    private, mods, game = install_tree
    original = mods / "BalatroMCP"
    original.mkdir()
    (original / "original.txt").write_text("keep")
    unrelated = mods / "BalatroAgent"
    unrelated.mkdir()
    (unrelated / "original.txt").write_text("untouched")
    result = runtime.install_mod(game, mods)
    assert result["rollback_available"]
    assert (unrelated / "original.txt").read_text() == "untouched"
    runtime.restore_mod()
    assert (original / "original.txt").read_text() == "keep"
    assert (unrelated / "original.txt").read_text() == "untouched"


def test_restore_refuses_overwriting_manual_changes(install_tree):
    _, mods, game = install_tree
    runtime.install_mod(game, mods)
    target = mods / "BalatroMCP" / "BalatroMCP.lua"
    target.write_text("owner changed this")
    with pytest.raises(RuntimeError, match="changed"):
        runtime.restore_mod()
    assert target.read_text() == "owner changed this"


def test_managed_path_rejects_root_and_traversal(tmp_path):
    with pytest.raises(ValueError):
        runtime.child(tmp_path, tmp_path)
    with pytest.raises(ValueError):
        runtime.child(tmp_path / ".." / "other", tmp_path)


def test_updating_managed_mod_keeps_the_original_rollback_point(install_tree):
    _, mods, game = install_tree
    original = mods / "BalatroMCP"
    original.mkdir()
    (original / "original.txt").write_text("pre-install original")
    runtime.install_mod(game, mods)
    runtime.install_mod(game, mods)
    runtime.restore_mod()
    assert (original / "original.txt").read_text() == "pre-install original"
