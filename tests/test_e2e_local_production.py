"""Real end-to-end local production: approved script -> rights-reviewed asset -> timeline -> espeak-ng voice
-> FFmpeg preview -> technical QC -> human approval gate -> local export.

Runs real FFmpeg/ffprobe/espeak-ng (no network, no paid service). Script text is hand-authored here, so the
LLM draft step itself is NOT exercised; human review/approval steps are recorded programmatically.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.artifact_registry import (acknowledge_central_qc, approve_artifact, check_artifact, register_artifact,
                                      run_artifact_qc)
from scripts.artifact_registry import main as artifact_main
from scripts.gui_qc import run_registered_artifact_qc
from scripts.campaign_registry import create_campaign, update_campaign
from scripts.media_registry import _campaign_file, _candidate_hash, review_media_candidate
from scripts.project_registry import create_project
from scripts.providers.openverse import _normalize, save_image_candidates
from scripts.providers.source_reader import SourceDocument, record_source_document
from scripts.scene_asset_matcher import build_scene_asset_plan
from scripts.script_registry import approve_script, register_script
from scripts.timeline_composer import compose_preview
from scripts.timeline_gate import timeline_gate
from scripts.timeline_narration import narrate_timeline
from scripts.timeline_plan import create_timeline_from_visual_plan, load_timeline, save_timeline
from scripts.timeline_preview_qc import review_preview
from scripts.tts import TTSConfig

FFMPEG, FFPROBE, ESPEAK = shutil.which("ffmpeg"), shutil.which("ffprobe"), shutil.which("espeak-ng")
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE and ESPEAK), reason="needs ffmpeg, ffprobe and espeak-ng")

PROJECT, CAMPAIGN = "playa-demo", "atardecer"


def _png(path: Path, color: str) -> bytes:
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c={color}:s=360x640", "-frames:v", "1", str(path)], check=True, timeout=60)
    return path.read_bytes()


def _add_library_asset(root: Path, tmp: Path, title: str, color: str) -> str:
    raw = {"title": title, "url": f"https://cdn.example/{color}.png",
           "foreign_landing_url": f"https://source.example/{color}", "creator": "Test Author",
           "creator_url": "https://source.example/author", "license": "by", "license_version": "4.0",
           "license_url": "https://creativecommons.org/licenses/by/4.0/", "source": "Openverse",
           "category": "photograph", "thumbnail": "https://cdn.example/t.jpg", "width": 360, "height": 640,
           "attribution": "Test Author"}
    candidate_obj = _normalize(title, [raw])[0]
    save_image_candidates(PROJECT, CAMPAIGN, [candidate_obj], root=root)
    candidate = candidate_obj.to_dict()
    review_media_candidate(PROJECT, CAMPAIGN, candidate["candidate_id"], decision="approved", reviewer="Operator",
                           rights_evidence="Original license page checked", reviewed_license="CC BY 4.0",
                           attribution="Test Author", source_reviewed=True, root=root)
    campaign_file = _campaign_file(PROJECT, CAMPAIGN, root)
    assets = campaign_file.parent / "media_assets"
    assets.mkdir(exist_ok=True)
    data = _png(assets / f"{candidate['candidate_id']}.png", color)
    record = {"schema_version": 1, "event_type": "approved_media_download",
              "candidate_id": candidate["candidate_id"], "candidate_sha256": _candidate_hash(candidate),
              "source_url": candidate["image_url"], "source_page_url": candidate["source_page_url"],
              "license": candidate["license"], "license_url": candidate["license_url"],
              "creator": candidate["creator"], "attribution": candidate["attribution"],
              "local_path": f"media_assets/{candidate['candidate_id']}.png",
              "sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data),
              "downloaded_at": "2026-12-02T12:00:00Z"}
    with (campaign_file.parent / "media_download_ledger.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return candidate["candidate_id"]


def test_full_local_production_flow(tmp_path: Path) -> None:
    root = tmp_path / "projects"
    # 1-2. Project and campaign with evidence fields.
    create_project("Playa demo", "viral", root=root)
    create_campaign(PROJECT, "Atardecer", "YouTube Shorts", root=root)
    source = "https://example.org/playa"
    update_campaign(PROJECT, CAMPAIGN, sources=[source], rights_evidence=["Licencias CC BY revisadas"],
                    credits=["Imágenes: Test Author, CC BY 4.0"], confirm_permissions=True, confirm_credits=True, root=root)
    record_source_document(PROJECT, CAMPAIGN, SourceDocument(
        schema_version=1, evidence_id="ev-1", requested_url=source, final_url=source, status_code=200,
        content_type="text/html", title="Playa", description="", text="Atardeceres en la costa.",
        content_sha256="h", byte_count=24, redirect_count=0, retrieved_at="2026-12-02T00:00:00+00:00"), root=root)
    # 3-4. Script draft, registration and hash-bound human approval.
    drafts = root / PROJECT / "campaigns" / CAMPAIGN / "drafts"
    drafts.mkdir()
    draft = drafts / "draft.json"
    draft.write_text(json.dumps({
        "schema_version": 1, "status": "draft", "project_id": PROJECT, "campaign_id": CAMPAIGN,
        "profile_id": "viral", "language": "es-AR", "model": "manual", "input_sha256": "x",
        "source_ids": ["ev-1"], "supported_claim_ids": [], "approval": {"status": "pending", "approved_sha256": None},
        "script": {"title": "Atardecer", "hook": "Mirá esto.", "narration": "Mirá este atardecer. Y esta noche.",
                   "cta": "Seguinos.", "source_ids": ["ev-1"], "claims": [],
                   "scenes": [{"visual": "golden sunset beach", "narration": "Mirá este atardecer dorado en la playa."},
                              {"visual": "blue night ocean", "narration": "Y cuando cae la noche, el mar se vuelve azul."}]},
    }), encoding="utf-8")
    script = register_script(PROJECT, CAMPAIGN, draft, root=root)
    approve_script(PROJECT, CAMPAIGN, script["script_id"], script["sha256"], reviewer="Operator", root=root)
    # 5. Rights-reviewed, hash-verified assets in the local library.
    sunset = _add_library_asset(root, tmp_path, "Golden sunset beach", "orange")
    night = _add_library_asset(root, tmp_path, "Blue night ocean", "navy")
    # 6. Scene matching; the operator picks the top suggestion per scene.
    plan = build_scene_asset_plan(PROJECT, CAMPAIGN, script["script_id"], script["sha256"], root=root)
    for scene in plan["scenes"]:
        best = scene["suggestions"][0]
        scene.update(selected_candidate_id=best["candidate_id"], selected_asset=best, human_reviewed=True)
    assert [s["selected_candidate_id"] for s in plan["scenes"]] == [sunset, night]
    # 7. Editable timeline with a transition.
    timeline = create_timeline_from_visual_plan(plan)
    timeline["scenes"][1].update(transition_in="dissolve", transition_duration_seconds=0.4)
    save_timeline(timeline, root=root)
    # 8. Real offline voice and subtitles timed to it.
    manifest = narrate_timeline(PROJECT, CAMPAIGN, script["script_id"], script["sha256"],
                                TTSConfig("espeak", voice="es-419"), root=root)
    assert len(manifest["scenes"]) == 2 and all(item["spoken_seconds"] > 1 for item in manifest["scenes"])
    timeline = load_timeline(PROJECT, CAMPAIGN, script["script_id"], script["sha256"], root=root)
    # 9. Gate + preview render.
    assert timeline_gate(timeline, root=root) == []
    renders = root / PROJECT / "campaigns" / CAMPAIGN / "renders"
    preview = compose_preview(timeline, renders / "preview.mp4", ffmpeg=FFMPEG, width=360, height=640, fps=24)
    probe = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                                       "-of", "json", str(preview)], capture_output=True, text=True, check=True).stdout)
    expected = sum(s["duration_seconds"] for s in timeline["scenes"]) - 0.4
    assert {s["codec_type"] for s in probe["streams"]} == {"video", "audio"}
    assert float(probe["format"]["duration"]) == pytest.approx(expected, abs=0.3)
    # 10. Technical/perceptual preview QC.
    report = review_preview(preview, timeline)
    assert report["status"] == "PASS", report
    # 11. Hash-bound artifact registration, artifact QC, human decision.
    campaign_json = root / PROJECT / "campaigns" / CAMPAIGN / "campaign.json"
    artifact = register_artifact(campaign_json, preview, allowed_root=renders, metadata={"script_id": script["script_id"]})
    qc = run_artifact_qc(campaign_json, artifact["artifact_id"], artifact["sha256"], require_audio=True)
    assert qc["passed"] is True, qc
    # Central QC (technical + perceptual: black frames, silence, clipping) bound to the exact MP4 hash.
    central = run_registered_artifact_qc(campaign_json, artifact["artifact_id"], artifact["sha256"])
    assert central["central"]["status"] in {"READY_FOR_HUMAN_REVIEW", "REVIEW_REQUIRED"}, central["central"]
    gate = ["--campaign", str(campaign_json), "publication-check", "--artifact-id", artifact["artifact_id"],
            "--sha256", artifact["sha256"]]
    assert artifact_main(gate) == 2  # no human decision yet: blocked
    if central["central"]["status"] == "REVIEW_REQUIRED":
        acknowledge_central_qc(campaign_json, artifact["artifact_id"], artifact["sha256"], reviewer="Operator",
                               notes="Synthetic voice and still images reviewed.")
    approve_artifact(campaign_json, artifact["artifact_id"], artifact["sha256"], reviewer="Operator",
                     notes="Watched and listened to the full preview.")
    assert check_artifact(campaign_json, artifact["artifact_id"], artifact["sha256"]) == (True, [])
    assert artifact_main(gate) == 0  # review gate only; nothing is published
    # 12. Local export of the approved, unchanged artifact (no publishing).
    export = tmp_path / "exports" / "atardecer.mp4"
    export.parent.mkdir()
    shutil.copy2(preview, export)
    assert hashlib.sha256(export.read_bytes()).hexdigest() == artifact["sha256"]
