"""Fail-closed checks run right before composing a timeline: script approval and every scene asset's rights."""
from __future__ import annotations

from pathlib import Path

from scripts.media_library import list_media_assets
from scripts.script_registry import check_script


def timeline_gate(timeline: dict, *, root: Path | None = None) -> list[str]:
    """Return blocking problems; an empty list means the timeline may be composed as a draft preview."""
    problems: list[str] = []
    project_id, campaign_id = timeline.get("project_id"), timeline.get("campaign_id")
    script_id, sha256 = timeline.get("script_id"), timeline.get("script_sha256")
    if not all(isinstance(value, str) and value for value in (project_id, campaign_id, script_id, sha256)):
        return ["timeline is missing project, campaign or script identity"]
    passed, script_problems = check_script(project_id, campaign_id, script_id, sha256, root=root)
    if not passed:
        problems.extend(f"script: {item}" for item in script_problems)
    assets = {item["candidate_id"]: item for item in list_media_assets(project_id=project_id, campaign_id=campaign_id, root=root)}
    for scene in timeline.get("scenes", []):
        scene_id = scene.get("scene_id", "?")
        candidate_id = scene.get("candidate_id") or ""
        if not candidate_id:
            problems.append(f"{scene_id}: no rights-reviewed asset selected")
            continue
        asset = assets.get(candidate_id)
        if asset is None:
            problems.append(f"{scene_id}: asset {candidate_id} is not in the campaign library")
            continue
        if not asset.get("usable_for_selection"):
            problems.append(f"{scene_id}: asset {candidate_id} rights={asset.get('rights_status')} "
                            f"integrity={asset.get('integrity_status')} metadata_current={asset.get('metadata_current')}")
            continue
        try:
            same = Path(str(scene.get("visual_path", ""))).resolve() == Path(asset["local_path"]).resolve()
        except OSError:
            same = False
        if not same:
            problems.append(f"{scene_id}: visual path does not match the verified library file for {candidate_id}")
    return problems
