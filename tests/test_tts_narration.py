"""Unit tests for free TTS providers, timeline narration and the pre-compose gate."""
import json
import shutil
from pathlib import Path

import pytest

import scripts.timeline_gate as gate_module
from scripts import tts
from scripts.script_registry import approve_script, register_script
from scripts.timeline_gate import timeline_gate
from scripts.timeline_narration import narrate_timeline, scene_start_times
from scripts.timeline_plan import load_timeline, save_timeline
from tests.test_script_registry import _setup_review


def test_espeak_text_goes_through_stdin_not_argv(tmp_path):
    exe = tmp_path / "espeak-ng"
    exe.write_text("", encoding="utf-8")
    command, stdin = tts.build_command(tts.TTSConfig("espeak", voice="es-419", executable=str(exe)),
                                       "--version  is text", tmp_path / "a.wav")
    assert command[-1] == "--stdin" and stdin == b"--version is text"
    assert not any("version" in part for part in command)
    assert command[command.index("-v") + 1] == "es-419"


def test_edge_requires_network_opt_in_and_piper_requires_onnx(tmp_path):
    exe = tmp_path / "tool"
    exe.write_text("", encoding="utf-8")
    with pytest.raises(tts.TTSError, match="allow-network"):
        tts.build_command(tts.TTSConfig("edge", executable=str(exe)), "hola", tmp_path / "a.mp3")
    command, _ = tts.build_command(tts.TTSConfig("edge", voice="es-AR-TomasNeural", executable=str(exe),
                                                 allow_network=True), "hola", tmp_path / "a.mp3")
    assert "--write-media" in command
    with pytest.raises(tts.TTSError, match="onnx"):
        tts.build_command(tts.TTSConfig("piper", executable=str(exe)), "hola", tmp_path / "a.wav")
    model = tmp_path / "es_AR-voice.onnx"
    model.write_bytes(b"x")
    command, stdin = tts.build_command(tts.TTSConfig("piper", model=str(model), executable=str(exe)),
                                       "hola", tmp_path / "a.wav")
    assert stdin == b"hola" and "--output_file" in command


def test_text_validation_and_no_overwrite(tmp_path):
    exe = tmp_path / "espeak-ng"
    exe.write_text("", encoding="utf-8")
    config = tts.TTSConfig("espeak", executable=str(exe))
    with pytest.raises(tts.TTSError, match="empty"):
        tts.build_command(config, "   ", tmp_path / "a.wav")
    with pytest.raises(tts.TTSError, match="exceeds"):
        tts.build_command(config, "a" * (tts.MAX_TEXT_CHARS + 1), tmp_path / "a.wav")
    existing = tmp_path / "exists.wav"
    existing.write_bytes(b"old")
    with pytest.raises(tts.TTSError, match="overwrite"):
        tts.synthesize(config, "hola", existing)
    assert existing.read_bytes() == b"old"


def test_failed_synthesis_removes_partial_output(tmp_path):
    exe = tmp_path / "espeak-ng"
    exe.write_text("", encoding="utf-8")
    target = tmp_path / "out.wav"

    class Result:
        returncode = 1
        stderr = b"boom"

    def runner(command, **kwargs):
        Path(command[command.index("-w") + 1]).write_bytes(b"partial" * 20)
        return Result()

    with pytest.raises(tts.TTSError, match="boom"):
        tts.synthesize(tts.TTSConfig("espeak", executable=str(exe)), "hola", target, runner=runner)
    assert not target.exists()


@pytest.mark.skipif(not shutil.which("espeak-ng"), reason="needs espeak-ng")
def test_real_espeak_handles_long_output_paths(tmp_path):
    deep = tmp_path.joinpath(*(["carpeta-de-proyecto-con-nombre-largo"] * 7))
    target = deep / "escena-001.wav"
    assert len(str(target)) > 250
    tts.synthesize(tts.TTSConfig("espeak", voice="es-419"), "-v Mirá esto, ñandú.", target)
    assert target.stat().st_size > 1000


def test_scene_start_times_follow_transition_overlaps():
    scenes = [{"duration_seconds": 3.0}, {"duration_seconds": 2.0, "transition_in": "dissolve",
               "transition_duration_seconds": 0.5}, {"duration_seconds": 4.0, "transition_in": "cut"}]
    assert scene_start_times(scenes) == [0.0, 2.5, 4.5]


def _timeline(tmp_path, *, approve=True):
    root, campaign_id, draft = _setup_review(tmp_path)
    registered = register_script("review-project", campaign_id, draft, root=root)
    if approve:
        approve_script("review-project", campaign_id, registered["script_id"], registered["sha256"],
                       reviewer="Operator", root=root)
    music = tmp_path / "music.wav"
    music.write_bytes(b"RIFF" + b"0" * 100)
    timeline = {
        "schema_version": 1, "plan_type": "editable_timeline", "project_id": "review-project",
        "campaign_id": campaign_id, "script_id": registered["script_id"], "script_sha256": registered["sha256"],
        "status": "draft", "human_review_required": True, "render_authorized": False,
        "publishing_authorized": False,
        "scenes": [
            {"scene_id": "scene-001", "position": 1, "duration_seconds": 5.0, "visual_path": "", "candidate_id": "",
             "visual_description": "", "narration": "Primera escena.", "subtitle_text": "Primera escena."},
            {"scene_id": "scene-002", "position": 2, "duration_seconds": 5.0, "visual_path": "", "candidate_id": "",
             "visual_description": "", "narration": "Segunda escena.", "subtitle_text": "",
             "transition_in": "dissolve", "transition_duration_seconds": 0.5},
        ],
        "audio_tracks": [{"name": "Música", "source_path": str(music), "start_seconds": 0, "duration_seconds": 5,
                          "volume": 0.2, "fade_in_seconds": 0, "fade_out_seconds": 0}],
    }
    save_timeline(timeline, root=root)
    return root, campaign_id, registered


def _fake_synth(config, text, output):
    output.write_bytes(b"RIFF" + text.encode("utf-8") * 20)
    return output


def test_narration_fits_durations_subtitles_and_tracks(tmp_path):
    root, campaign_id, registered = _timeline(tmp_path)
    manifest = narrate_timeline("review-project", campaign_id, registered["script_id"], registered["sha256"],
                                tts.TTSConfig("espeak"), root=root, synth=_fake_synth,
                                duration_probe=lambda path: 2.0)
    saved = load_timeline("review-project", campaign_id, registered["script_id"], registered["sha256"], root=root)
    first, second = saved["scenes"]
    assert first["duration_seconds"] == pytest.approx(2.5)
    assert (first["subtitle_start_seconds"], first["subtitle_end_seconds"]) == (0.15, 2.15)
    assert second["duration_seconds"] == pytest.approx(3.0)  # lead includes the 0.5 s dissolve
    assert second["subtitle_text"] == "Segunda escena." and second["subtitle_start_seconds"] == 0.65
    names = [track["name"] for track in saved["audio_tracks"]]
    assert names == ["Música", "Narración scene-001", "Narración scene-002"]
    assert saved["audio_tracks"][2]["start_seconds"] == pytest.approx(2.0 + 0.65)
    assert saved["render_authorized"] is False and manifest["network_used"] is False
    run_manifest = Path(manifest["scenes"][0]["audio_path"]).parent / "narration.json"
    assert json.loads(run_manifest.read_text(encoding="utf-8"))["scenes"][1]["scene_id"] == "scene-002"
    # Re-running replaces generated narration tracks instead of stacking them.
    narrate_timeline("review-project", campaign_id, registered["script_id"], registered["sha256"],
                     tts.TTSConfig("espeak"), root=root, synth=_fake_synth, duration_probe=lambda path: 1.0)
    saved = load_timeline("review-project", campaign_id, registered["script_id"], registered["sha256"], root=root)
    assert len(saved["audio_tracks"]) == 3


def test_narration_blocks_unapproved_script(tmp_path):
    root, campaign_id, registered = _timeline(tmp_path, approve=False)
    with pytest.raises(ValueError, match="not approved"):
        narrate_timeline("review-project", campaign_id, registered["script_id"], registered["sha256"],
                         tts.TTSConfig("espeak"), root=root, synth=_fake_synth, duration_probe=lambda p: 1.0)


def test_timeline_gate_requires_verified_rights_assets(tmp_path, monkeypatch):
    root, campaign_id, registered = _timeline(tmp_path)
    timeline = load_timeline("review-project", campaign_id, registered["script_id"], registered["sha256"], root=root)
    asset = tmp_path / "a.png"
    asset.write_bytes(b"png")
    good = {"candidate_id": "img-1", "usable_for_selection": True, "local_path": str(asset)}
    monkeypatch.setattr(gate_module, "list_media_assets", lambda **kwargs: [good])
    problems = timeline_gate(timeline, root=root)
    assert len(problems) == 2 and all("no rights-reviewed asset" in item for item in problems)
    for scene in timeline["scenes"]:
        scene.update(candidate_id="img-1", visual_path=str(asset))
    assert timeline_gate(timeline, root=root) == []
    timeline["scenes"][1]["visual_path"] = str(tmp_path / "other.png")
    assert "does not match" in timeline_gate(timeline, root=root)[0]
    monkeypatch.setattr(gate_module, "list_media_assets", lambda **kwargs: [dict(good, usable_for_selection=False,
                                                                                    rights_status="review_stale")])
    assert all("review_stale" in item for item in timeline_gate(timeline, root=root))
    timeline["script_sha256"] = "0" * 64
    assert any(item.startswith("script:") for item in timeline_gate(timeline, root=root))
