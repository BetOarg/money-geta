"""CLI wiring for narrate/preview: both fail closed before touching FFmpeg or TTS."""
from scripts import money_geta


def test_preview_cli_blocks_unknown_script(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MONEY_GETA_PROJECTS_DIR", str(tmp_path / "projects"))
    code = money_geta.main(["preview", "--project", "p", "--campaign", "c", "--script-id", "s",
                            "--sha256", "a" * 64, "--output", str(tmp_path / "out.mp4")])
    assert code == 2
    assert "FAIL: preview" in capsys.readouterr().out
    assert not (tmp_path / "out.mp4").exists()


def test_narrate_cli_edge_without_network_opt_in_is_blocked(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MONEY_GETA_PROJECTS_DIR", str(tmp_path / "projects"))
    code = money_geta.main(["narrate", "--project", "p", "--campaign", "c", "--script-id", "s",
                            "--sha256", "a" * 64, "--provider", "edge"])
    assert code == 2
    assert "FAIL: narration" in capsys.readouterr().out
