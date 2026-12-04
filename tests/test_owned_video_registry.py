from pathlib import Path
import json
import pytest
from scripts.project_registry import create_project
from scripts.campaign_registry import create_campaign
from scripts.owned_video_registry import OwnedVideoError, import_owned_video, list_owned_videos, verify_owned_videos

def setup_campaign(tmp_path):
    root = tmp_path / "projects"
    create_project("Gaming project", "viral", root=root)
    create_campaign("gaming-project", "Gameplay", "YouTube Shorts", root=root)
    return root

def test_import_copies_video_and_records_rights_attestation(tmp_path):
    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"test video bytes")
    before = source.read_bytes()
    result = import_owned_video("gaming-project", "gameplay", source,
        rights_basis="self_recorded", rights_evidence="Recorded directly by the operator",
        reviewer="Operator", confirm_rights=True, root=root)
    assert source.read_bytes() == before
    assert result["integrity_status"] == "verified"
    assert result["rights_status"] == "operator_attested"
    assert result["usable_for_render"] is False
    imported = list_owned_videos("gaming-project", "gameplay", root=root)
    assert len(imported) == 1 and imported[0]["integrity_status"] == "verified"
    assert Path(imported[0]["local_path"]).read_bytes() == before

def test_import_requires_explicit_rights_confirmation(tmp_path):
    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"video")
    with pytest.raises(OwnedVideoError, match="explicit confirmation"):
        import_owned_video("gaming-project", "gameplay", source,
            rights_basis="self_recorded", rights_evidence="I recorded it",
            reviewer="Operator", root=root)

def test_import_rejects_unsupported_extension_and_symlink(tmp_path):
    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.txt"
    source.write_text("not a video")
    with pytest.raises(OwnedVideoError, match="Unsupported video extension"):
        import_owned_video("gaming-project", "gameplay", source,
            rights_basis="self_recorded", rights_evidence="I recorded it",
            reviewer="Operator", confirm_rights=True, root=root)
    link = tmp_path / "capture.mp4"
    try:
        link.symlink_to(source)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this runner.")
    with pytest.raises((ValueError, OSError)):
        import_owned_video("gaming-project", "gameplay", link,
            rights_basis="self_recorded", rights_evidence="I recorded it",
            reviewer="Operator", confirm_rights=True, root=root)

def test_import_is_idempotent_and_never_overwrites_source(tmp_path):
    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"same bytes")
    kwargs = dict(rights_basis="self_recorded", rights_evidence="Recorded by me",
                  reviewer="Operator", confirm_rights=True, root=root)
    first = import_owned_video("gaming-project", "gameplay", source, **kwargs)
    second = import_owned_video("gaming-project", "gameplay", source, **kwargs)
    assert first["media_id"] == second["media_id"]
    assert len(list_owned_videos("gaming-project", "gameplay", root=root)) == 1
    assert source.read_bytes() == b"same bytes"

def test_verify_detects_tampered_import(tmp_path):
    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"video bytes")
    result = import_owned_video("gaming-project", "gameplay", source,
        rights_basis="self_recorded", rights_evidence="Recorded by me",
        reviewer="Operator", confirm_rights=True, root=root)
    imported = list_owned_videos("gaming-project", "gameplay", root=root)
    Path(imported[0]["local_path"]).write_bytes(b"tampered")
    report = verify_owned_videos("gaming-project", "gameplay", root=root)
    assert report["status"] == "BLOCKED"
    assert report["issues"][0]["integrity_status"] == "hash_mismatch"

def test_invalid_ledger_record_is_rejected(tmp_path):
    root = setup_campaign(tmp_path)
    campaign_file = root / "gaming-project" / "campaigns" / "gameplay" / "campaign.json"
    (campaign_file.parent / "owned_video_ledger.jsonl").write_text(json.dumps({"schema_version": 1}) + "\n")
    with pytest.raises(OwnedVideoError, match="invalid record"):
        list_owned_videos("gaming-project", "gameplay", root=root)

def test_third_party_import_requires_attribution(tmp_path):
    root = setup_campaign(tmp_path)
    source = tmp_path / "licensed.mp4"
    source.write_bytes(b"licensed video")
    with pytest.raises(OwnedVideoError, match="Attribution is required"):
        import_owned_video("gaming-project", "gameplay", source,
            rights_basis="licensed", rights_evidence="Written license checked",
            reviewer="Operator", confirm_rights=True, root=root)

def test_owned_video_cli_import_list_and_verify(tmp_path, monkeypatch, capsys):
    from scripts.money_geta import main
    root = setup_campaign(tmp_path)
    source = tmp_path / "cli-capture.mp4"
    source.write_bytes(b"cli video")
    monkeypatch.setenv("MONEY_GETA_PROJECTS_DIR", str(root))
    assert main(["owned-video", "import", "--project", "gaming-project", "--campaign", "gameplay",
        "--file", str(source), "--rights-basis", "self_recorded", "--rights-evidence",
        "Recorded directly by the operator", "--reviewer", "Operator", "--confirm-rights"]) == 0
    assert "operator_attested" in capsys.readouterr().out
    assert main(["owned-video", "list", "--project", "gaming-project", "--campaign", "gameplay"]) == 0
    assert "cli-capture.mp4" in capsys.readouterr().out
    assert main(["owned-video", "verify", "--project", "gaming-project", "--campaign", "gameplay"]) == 0
    assert "OWNED_VIDEO_LIBRARY: PASS" in capsys.readouterr().out


def test_probe_owned_videos_requires_valid_video_stream(tmp_path, monkeypatch):
    from scripts.owned_video_registry import probe_owned_videos
    from scripts import media_pipeline

    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"video bytes")
    import_owned_video("gaming-project", "gameplay", source,
        rights_basis="self_recorded", rights_evidence="Recorded by me",
        reviewer="Operator", confirm_rights=True, root=root)

    monkeypatch.setattr(media_pipeline, "inspect_media", lambda path: {
        "source": str(path), "duration_seconds": 12.5, "format": "mov,mp4",
        "video": {"codec_name": "h264", "width": 1080, "height": 1920},
        "audio": {"codec_name": "aac"},
    })
    report = probe_owned_videos("gaming-project", "gameplay", root=root)
    assert report["status"] == "PASS"
    assert report["probed_count"] == 1
    assert report["items"][0]["metadata"]["duration_seconds"] == 12.5
    assert report["items"][0]["usable_for_render"] is False
    assert report["render_authorized"] is False
    assert report["publishing_authorized"] is False


def test_probe_owned_videos_blocks_corrupt_or_non_video_media(tmp_path, monkeypatch):
    from scripts.owned_video_registry import probe_owned_videos
    from scripts import media_pipeline

    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"not a real video")
    import_owned_video("gaming-project", "gameplay", source,
        rights_basis="self_recorded", rights_evidence="Recorded by me",
        reviewer="Operator", confirm_rights=True, root=root)

    monkeypatch.setattr(media_pipeline, "inspect_media", lambda path: {
        "source": str(path), "duration_seconds": 0, "format": "mov,mp4",
        "video": {}, "audio": {},
    })
    report = probe_owned_videos("gaming-project", "gameplay", root=root)
    assert report["status"] == "BLOCKED"
    assert report["blocked_count"] == 1
    assert report["items"][0]["probe_status"] == "BLOCKED"
    assert report["items"][0]["usable_for_render"] is False


def test_probe_owned_videos_blocks_when_ffprobe_fails(tmp_path, monkeypatch):
    from scripts.owned_video_registry import probe_owned_videos
    from scripts import media_pipeline

    root = setup_campaign(tmp_path)
    source = tmp_path / "capture.mp4"
    source.write_bytes(b"corrupt")
    import_owned_video("gaming-project", "gameplay", source,
        rights_basis="self_recorded", rights_evidence="Recorded by me",
        reviewer="Operator", confirm_rights=True, root=root)

    def fail_probe(path):
        raise RuntimeError("ffprobe could not parse input")
    monkeypatch.setattr(media_pipeline, "inspect_media", fail_probe)
    report = probe_owned_videos("gaming-project", "gameplay", root=root)
    assert report["status"] == "BLOCKED"
    assert "ffprobe could not parse input" in report["items"][0]["reason"]


def test_owned_video_cli_probe(tmp_path, monkeypatch, capsys):
    from scripts.money_geta import main
    from scripts import media_pipeline

    root = setup_campaign(tmp_path)
    source = tmp_path / "cli-capture.mp4"
    source.write_bytes(b"cli video")
    monkeypatch.setenv("MONEY_GETA_PROJECTS_DIR", str(root))
    assert main(["owned-video", "import", "--project", "gaming-project", "--campaign", "gameplay",
        "--file", str(source), "--rights-basis", "self_recorded", "--rights-evidence",
        "Recorded directly by the operator", "--reviewer", "Operator", "--confirm-rights"]) == 0
    capsys.readouterr()
    monkeypatch.setattr(media_pipeline, "inspect_media", lambda path: {
        "source": str(path), "duration_seconds": 5.0, "format": "mov,mp4",
        "video": {"codec_name": "h264", "width": 720, "height": 1280}, "audio": {},
    })
    assert main(["owned-video", "probe", "--project", "gaming-project", "--campaign", "gameplay"]) == 0
    assert "OWNED_VIDEO_PROBE: PASS" in capsys.readouterr().out
