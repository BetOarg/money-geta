"""Generate per-scene narration for an approved script's timeline and time subtitles to it."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from scripts.project_registry import default_projects_root
from scripts.script_registry import check_script
from scripts.timeline_plan import MAX_DURATION, MIN_DURATION, load_timeline, save_timeline
from scripts.tts import NETWORK_PROVIDERS, TTSConfig, TTSError, probe_duration, synthesize

TRACK_PREFIX = "Narración "
LEAD_SECONDS = 0.15
TAIL_SECONDS = 0.35


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scene_start_times(scenes: list[dict]) -> list[float]:
    """Start of each scene on the composed preview, matching the composer's transition overlaps."""
    starts: list[float] = []
    cursor = 0.0
    for index, scene in enumerate(scenes):
        if index:
            overlap = float(scene.get("transition_duration_seconds", 0) or 0)
            if str(scene.get("transition_in", "cut")).lower() == "cut":
                overlap = 0.0
            cursor += float(scenes[index - 1]["duration_seconds"]) - overlap
        starts.append(round(cursor, 3))
    return starts


def narrate_timeline(project_id: str, campaign_id: str, script_id: str, sha256: str, config: TTSConfig, *,
                     root: Path | None = None, synth: Callable = synthesize,
                     duration_probe: Callable[[Path], float] = probe_duration) -> dict:
    """Synthesize narration for every scene of the saved timeline of an approved script.

    Scene durations grow or shrink to fit the voice, subtitles are timed to it, and one narration track per
    scene is placed on the timeline. Previously generated narration tracks are replaced; other tracks stay.
    Audio files go to a new run folder and are never overwritten.
    """
    root = (root or default_projects_root()).expanduser().resolve()
    passed, problems = check_script(project_id, campaign_id, script_id, sha256, root=root)
    if not passed:
        raise ValueError("Script is not approved for this exact hash: " + "; ".join(problems))
    timeline = load_timeline(project_id, campaign_id, script_id, sha256, root=root)
    if timeline is None:
        raise ValueError("No saved timeline for this script hash; build it from the scene visual plan first.")
    scenes = [dict(scene) for scene in timeline["scenes"]]
    if not any(str(scene.get("narration", "")).strip() for scene in scenes):
        raise ValueError("The timeline has no narration text to synthesize.")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    run_dir = root / project_id / "campaigns" / campaign_id / "narration" / f"{script_id}_{sha256[:12]}" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    suffix = ".mp3" if config.provider == "edge" else ".wav"
    records = []
    for index, scene in enumerate(scenes):
        text = " ".join(str(scene.get("narration", "")).split())
        if not text:
            continue
        audio = synth(config, text, run_dir / f"{scene['scene_id']}{suffix}")
        spoken = duration_probe(audio)
        lead = LEAD_SECONDS
        if index and str(scene.get("transition_in", "cut")).lower() != "cut":
            lead += float(scene.get("transition_duration_seconds", 0) or 0)
        duration = round(max(MIN_DURATION, lead + spoken + TAIL_SECONDS), 3)
        if duration > MAX_DURATION:
            raise ValueError(f"{scene['scene_id']} narration lasts {spoken:.1f}s; split the scene (max {MAX_DURATION}s).")
        scene["duration_seconds"] = duration
        if not str(scene.get("subtitle_text", "")).strip():
            scene["subtitle_text"] = text
        scene["subtitle_start_seconds"] = round(lead, 3)
        scene["subtitle_end_seconds"] = round(min(duration, lead + spoken), 3)
        records.append({"scene_id": scene["scene_id"], "scene_index": index, "lead_seconds": round(lead, 3),
                        "spoken_seconds": round(spoken, 3), "audio_path": str(audio),
                        "audio_sha256": _sha256(audio),
                        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
    starts = scene_start_times(scenes)
    tracks = [track for track in timeline.get("audio_tracks", [])
              if not str(track.get("name", "")).startswith(TRACK_PREFIX)]
    for record in records:
        tracks.append({"name": f"{TRACK_PREFIX}{record['scene_id']}", "source_path": record["audio_path"],
                       "start_seconds": round(starts[record["scene_index"]] + record["lead_seconds"], 3),
                       "duration_seconds": record["spoken_seconds"], "volume": 1.0,
                       "fade_in_seconds": 0, "fade_out_seconds": 0})
    updated = dict(timeline, scenes=scenes, audio_tracks=tracks)
    timeline_path = save_timeline(updated, root=root)
    manifest = {
        "schema_version": 1, "manifest_type": "narration_run", "run_id": run_id,
        "project_id": project_id, "campaign_id": campaign_id, "script_id": script_id, "script_sha256": sha256,
        "provider": config.provider, "voice": config.voice, "model": Path(config.model).name if config.model else "",
        "network_used": config.provider in NETWORK_PROVIDERS,
        "created_at": datetime.now(timezone.utc).isoformat(), "scenes": records,
        "timeline_path": str(timeline_path), "timeline_sha256": _sha256(timeline_path),
        "human_review_required": True,
    }
    temp = run_dir / f".tmp-{uuid.uuid4().hex}"
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, run_dir / "narration.json")
    return manifest


__all__ = ["TTSError", "narrate_timeline", "scene_start_times"]
