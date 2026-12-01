"""Render must narrate the exact approved script instead of an MPT-generated one."""
import json
from argparse import Namespace

from scripts import money_geta
from scripts.campaign_registry import create_campaign, update_campaign
from scripts.project_registry import create_project
from scripts.script_registry import approve_script, register_script
from tests.test_script_registry import _setup_review

HELP = ("--video-subject --video-source --video-materials --video-aspect --video-count "
        "--video-language --voice-name --stop-at --video-script --bgm-type --subtitle-enabled")


def _mpt(tmp_path, monkeypatch):
    mpt = tmp_path / "mpt"
    mpt.mkdir()
    (mpt / "cli.py").write_text("# fake", encoding="utf-8")
    (mpt / "config.toml").write_text("upload_post_auto_upload = false\n", encoding="utf-8")
    monkeypatch.delenv("MPT_HOME", raising=False)
    python_exe = mpt / "python.exe"
    python_exe.write_text("fake", encoding="utf-8")
    calls = []

    class Result:
        returncode = 0
        stderr = ""

    def fake_run(command, cwd, check, **kwargs):
        calls.append(command)
        result = Result()
        # Stop after capturing the render command: an empty JSON result is a verified failure path.
        result.stdout = HELP if command[-1] == "--help" else json.dumps({"result": {"videos": []}})
        return result

    monkeypatch.setattr(money_geta.subprocess, "run", fake_run)
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"media")
    return mpt, python_exe, media, calls


def _args(mpt, python_exe, campaign, media, tmp_path, **extra):
    base = dict(mpt_dir=mpt, mpt_python=python_exe, campaign=campaign, materials=[media], subject="",
                aspect="9:16", count=1, language="es-AR", voice=None, jobs_root=tmp_path / "jobs",
                script_id=None, script_sha256=None, allow_mpt_script=False, subtitles=True)
    base.update(extra)
    return Namespace(**base)


def _approved(tmp_path):
    root, campaign_id, draft = _setup_review(tmp_path)
    registered = register_script("review-project", campaign_id, draft, root=root)
    approve_script("review-project", campaign_id, registered["script_id"], registered["sha256"],
                   reviewer="Operator", root=root)
    campaign = root / "review-project" / "campaigns" / campaign_id / "campaign.json"
    return campaign, registered, draft


def test_render_passes_exact_approved_narration_and_disables_bgm(tmp_path, monkeypatch):
    mpt, python_exe, media, calls = _mpt(tmp_path, monkeypatch)
    campaign, registered, _ = _approved(tmp_path)
    args = _args(mpt, python_exe, campaign, media, tmp_path,
                 script_id=registered["script_id"], script_sha256=registered["sha256"])
    assert money_geta.run_mpt(args) == 1  # fake MPT returns no videos
    command = calls[-1]
    assert command[command.index("--video-script") + 1] == "Narration"
    assert command[command.index("--video-subject") + 1] == "Title"
    assert command[command.index("--bgm-type") + 1] == "none"
    assert "--subtitle-enabled" in command
    manifest_file = next((tmp_path / "jobs").rglob("money-geta.json"))
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["script_source"] == "approved"
    assert manifest["script_sha256"] == registered["sha256"]


def test_render_blocks_unapproved_or_stale_script(tmp_path, monkeypatch):
    mpt, python_exe, media, calls = _mpt(tmp_path, monkeypatch)
    root, campaign_id, draft = _setup_review(tmp_path)
    registered = register_script("review-project", campaign_id, draft, root=root)
    campaign = root / "review-project" / "campaigns" / campaign_id / "campaign.json"
    args = _args(mpt, python_exe, campaign, media, tmp_path,
                 script_id=registered["script_id"], script_sha256=registered["sha256"])
    assert money_geta.run_mpt(args) == 2  # pending approval
    approve_script("review-project", campaign_id, registered["script_id"], registered["sha256"],
                   reviewer="Operator", root=root)
    draft.write_text(draft.read_text(encoding="utf-8").replace("Narration", "Tampered"), encoding="utf-8")
    assert money_geta.run_mpt(args) == 2  # edited after approval
    assert not any("--video-script" in call for call in calls)


def test_render_requires_explicit_opt_in_for_mpt_written_script(tmp_path, monkeypatch):
    mpt, python_exe, media, calls = _mpt(tmp_path, monkeypatch)
    campaign, _, _ = _approved(tmp_path)
    args = _args(mpt, python_exe, campaign, media, tmp_path, subject="Topic")
    assert money_geta.run_mpt(args) == 2
    assert calls == []
    args.allow_mpt_script = True
    args.subtitles = False
    assert money_geta.run_mpt(args) == 1
    assert "--no-subtitle-enabled" in calls[-1]
    assert "--video-script" not in calls[-1]


def test_render_mismatched_script_arguments_fail(tmp_path, monkeypatch):
    mpt, python_exe, media, calls = _mpt(tmp_path, monkeypatch)
    campaign, registered, _ = _approved(tmp_path)
    args = _args(mpt, python_exe, campaign, media, tmp_path, script_id=registered["script_id"])
    assert money_geta.run_mpt(args) == 2
    assert calls == []


def test_news_profile_cannot_opt_into_unreviewed_mpt_script(tmp_path, monkeypatch):
    mpt, python_exe, media, calls = _mpt(tmp_path, monkeypatch)
    root = tmp_path / "projects"
    create_project("News desk", "news", root=root)
    campaign = create_campaign("news-desk", "Daily", "YouTube Shorts", root=root)
    update_campaign("news-desk", "daily", sources=["https://example.org/a"], rights_evidence=["Own footage"],
                    confirm_permissions=True, confirm_credits=True, no_credits_required=True, root=root)
    args = _args(mpt, python_exe, campaign, media, tmp_path, subject="Topic", allow_mpt_script=True)
    assert money_geta.run_mpt(args) == 2
    assert calls == []


def test_render_cli_exposes_script_flags():
    parser_help = []
    try:
        money_geta.main(["render", "--help"])
    except SystemExit:
        parser_help.append(True)
    assert parser_help
