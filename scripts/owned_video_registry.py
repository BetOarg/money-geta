"""Local-first intake and integrity ledger for operator-owned/authorized video clips.

This module catalogs and copies local files only. It does not download, transcode,
render, publish, or certify legal ownership.
"""
from __future__ import annotations
import hashlib, json, math, os, re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from scripts.artifact_registry import _reject_symlink_components
from scripts.media_registry import _campaign_file

SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
MAX_IMPORT_BYTES = 20 * 1024 * 1024 * 1024
RIGHTS_BASES = {"self_recorded", "licensed", "permission_granted"}

class OwnedVideoError(ValueError):
    """Owned-video intake or verification failed safely."""

def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _ledger_path(campaign_file: Path) -> Path:
    path = campaign_file.parent / "owned_video_ledger.jsonl"
    _reject_symlink_components(path)
    return path

def _read_ledger(campaign_file: Path) -> list[dict[str, Any]]:
    ledger = _ledger_path(campaign_file)
    if not ledger.exists():
        return []
    if not ledger.is_file():
        raise OwnedVideoError("Owned-video ledger is not a regular file.")
    rows = []
    try:
        for line in ledger.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if not isinstance(item, dict) or item.get("schema_version") != 1 or item.get("event_type") != "owned_video_import":
                raise OwnedVideoError("Owned-video ledger contains an invalid record.")
            media_id, digest = item.get("media_id"), item.get("sha256")
            if not isinstance(media_id, str) or not re.fullmatch(r"[a-f0-9]{64}", media_id):
                raise OwnedVideoError("Owned-video ledger contains an invalid media ID.")
            if digest != media_id or item.get("rights_basis") not in RIGHTS_BASES:
                raise OwnedVideoError("Owned-video ledger contains invalid integrity or rights fields.")
            if not isinstance(item.get("reviewer"), str) or not item["reviewer"].strip() or not isinstance(item.get("rights_evidence"), str) or not item["rights_evidence"].strip():
                raise OwnedVideoError("Owned-video ledger is missing its operator rights attestation.")
            rows.append(item)
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise OwnedVideoError("Owned-video ledger is malformed or unreadable.") from None
    return rows

def import_owned_video(project_id: str, campaign_id: str, source: Path | str, *,
                       rights_basis: str, rights_evidence: str, reviewer: str,
                       attribution: str = "", confirm_rights: bool = False,
                       root: Path | None = None) -> dict[str, Any]:
    if not confirm_rights:
        raise OwnedVideoError("Import requires explicit confirmation that you own or are authorized to use this clip.")
    if rights_basis not in RIGHTS_BASES:
        raise OwnedVideoError("Rights basis must be self_recorded, licensed or permission_granted.")
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer.strip()) > 120:
        raise OwnedVideoError("Reviewer must be 1–120 characters.")
    if not isinstance(rights_evidence, str) or not rights_evidence.strip() or len(rights_evidence.strip()) > 2000:
        raise OwnedVideoError("Rights evidence must contain 1–2000 characters.")
    if not isinstance(attribution, str) or len(attribution) > 1000:
        raise OwnedVideoError("Attribution must not exceed 1000 characters.")
    if rights_basis != "self_recorded" and not attribution.strip():
        raise OwnedVideoError("Attribution is required for licensed or permission-granted third-party clips.")
    source_path = Path(source).expanduser()
    _reject_symlink_components(source_path)
    try:
        source_path = source_path.resolve(strict=True)
    except OSError:
        raise OwnedVideoError("Source video does not exist or cannot be resolved.") from None
    if not source_path.is_file():
        raise OwnedVideoError("Source must be a regular local file.")
    extension = source_path.suffix.lower()
    if extension not in SUPPORTED_VIDEO_EXTENSIONS:
        raise OwnedVideoError("Unsupported video extension. Supported: " + ", ".join(sorted(SUPPORTED_VIDEO_EXTENSIONS)))
    size = source_path.stat().st_size
    if size <= 0 or size > MAX_IMPORT_BYTES:
        raise OwnedVideoError(f"Video size must be between 1 byte and {MAX_IMPORT_BYTES} bytes.")
    campaign_file = _campaign_file(project_id, campaign_id, root)
    campaign_root = campaign_file.parent.resolve(strict=True)
    assets_dir = campaign_root / "media_assets" / "owned_video"
    _reject_symlink_components(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    _reject_symlink_components(assets_dir)
    resolved_assets = assets_dir.resolve(strict=True)
    if not resolved_assets.is_dir() or not resolved_assets.is_relative_to(campaign_root):
        raise OwnedVideoError("Owned-video directory is outside the campaign library.")
    digest = _hash_file(source_path)
    destination = resolved_assets / f"{digest}{extension}"
    rows = _read_ledger(campaign_file)
    existing = next((row for row in rows if row.get("media_id") == digest), None)
    if existing:
        return next((item for item in list_owned_videos(project_id, campaign_id, root=root) if item["media_id"] == digest), existing)
    if destination.exists() or destination.is_symlink():
        _reject_symlink_components(destination)
        if not destination.is_file() or _hash_file(destination) != digest:
            raise OwnedVideoError("A file already exists at the content-addressed destination with different bytes.")
    else:
        try:
            with source_path.open("rb") as source_handle, destination.open("xb") as target_handle:
                while True:
                    block = source_handle.read(1024 * 1024)
                    if not block:
                        break
                    target_handle.write(block)
                target_handle.flush()
                os.fsync(target_handle.fileno())
        except Exception:
            if destination.exists() and not destination.is_symlink():
                destination.unlink()
            raise
    event = {
        "schema_version": 1, "event_type": "owned_video_import",
        "media_id": digest, "sha256": digest,
        "local_path": f"media_assets/owned_video/{destination.name}",
        "original_filename": source_path.name, "size_bytes": size,
        "rights_basis": rights_basis, "rights_evidence": rights_evidence.strip(),
        "attribution": attribution.strip(), "reviewer": reviewer.strip(),
        "imported_at": datetime.now(timezone.utc).isoformat(),
    }
    with _ledger_path(campaign_file).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return {**event, "integrity_status": "verified", "rights_status": "operator_attested", "usable_for_render": False}

def list_owned_videos(project_id: str, campaign_id: str, *, root: Path | None = None) -> list[dict[str, Any]]:
    campaign_file = _campaign_file(project_id, campaign_id, root)
    campaign_root = campaign_file.parent.resolve(strict=True)
    assets_dir = campaign_root / "media_assets" / "owned_video"
    output = []
    for record in _read_ledger(campaign_file):
        rel = record.get("local_path")
        suffix = Path(str(rel)).suffix.lower()
        expected = f"media_assets/owned_video/{record['media_id']}{suffix}"
        if rel != expected or suffix not in SUPPORTED_VIDEO_EXTENSIONS:
            raise OwnedVideoError("Owned-video ledger contains an unsafe asset path.")
        path = campaign_root / rel
        integrity = "missing_or_unsafe"
        try:
            _reject_symlink_components(path)
            resolved = path.resolve(strict=True)
            if resolved.is_file() and resolved.is_relative_to(assets_dir.resolve(strict=True)):
                integrity = "verified" if _hash_file(resolved) == record["sha256"] else "hash_mismatch"
        except (OSError, ValueError, RuntimeError):
            pass
        output.append({**record, "local_path": str(path), "integrity_status": integrity,
                       "rights_status": "operator_attested", "usable_for_render": False})
    return output

def verify_owned_videos(project_id: str, campaign_id: str, *, root: Path | None = None) -> dict[str, Any]:
    items = list_owned_videos(project_id, campaign_id, root=root)
    issues = [item for item in items if item["integrity_status"] != "verified"]
    status = "EMPTY" if not items else ("PASS" if not issues else "BLOCKED")
    return {"status": status, "asset_count": len(items), "verified_count": len(items) - len(issues),
            "blocked_count": len(issues),
            "issues": [{"media_id": item["media_id"], "integrity_status": item["integrity_status"]} for item in issues],
            "items_by_id": {item["media_id"]: item for item in items}}


def probe_owned_videos(project_id: str, campaign_id: str, *, root: Path | None = None) -> dict[str, Any]:
    """Validate imported files with local FFprobe without changing the rights ledger."""
    from scripts.media_pipeline import inspect_media

    items = list_owned_videos(project_id, campaign_id, root=root)
    results = []
    for item in items:
        result = {
            "media_id": item["media_id"],
            "local_path": item["local_path"],
            "integrity_status": item["integrity_status"],
            "usable_for_render": False,
        }
        if item["integrity_status"] != "verified":
            result.update({"probe_status": "BLOCKED", "reason": "File integrity must pass before probing."})
            results.append(result)
            continue
        try:
            metadata = inspect_media(Path(item["local_path"]))
            video = metadata.get("video") or {}
            duration = metadata.get("duration_seconds")
            width, height = video.get("width"), video.get("height")
            valid = (
                isinstance(duration, (int, float))
                and math.isfinite(duration)
                and duration > 0
                and isinstance(width, int) and width > 0
                and isinstance(height, int) and height > 0
                and isinstance(video.get("codec_name"), str) and bool(video["codec_name"])
            )
            if not valid:
                result.update({
                    "probe_status": "BLOCKED",
                    "reason": "FFprobe did not report a valid duration, video codec and positive dimensions.",
                    "metadata": metadata,
                })
            else:
                result.update({"probe_status": "PASS", "metadata": metadata})
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            result.update({"probe_status": "BLOCKED", "reason": str(exc) or "FFprobe validation failed."})
        results.append(result)

    blocked = sum(row["probe_status"] != "PASS" for row in results)
    status = "EMPTY" if not results else ("PASS" if blocked == 0 else "BLOCKED")
    return {
        "status": status,
        "asset_count": len(results),
        "probed_count": len(results) - blocked,
        "blocked_count": blocked,
        "items": results,
        "render_authorized": False,
        "publishing_authorized": False,
    }
