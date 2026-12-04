"""Money-Geta operational control plane for the local GTA VI video workflow."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.campaign_check import check_file
from scripts.session_paths import create_session_dir
from scripts.source_acquisition import download_source, validate_source_url

ROOT = Path(__file__).resolve().parents[1]
PATCHES = {
    "live.py": ("scripts/live.py", "c8208b6a0d9d0e4ddc93cfcd1ee123baeb0bb50a",
                ROOT / "patches/gtavi-claudecode/live-session-isolation.patch"),
}


def env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser().resolve() if value else None


def default_gtavi_dir() -> Path:
    """Use the reviewed, pinned source snapshot shipped inside Money-Geta."""
    return ROOT / "vendor/gtavi-claudecode"


def write_manifest(session_dir: Path, **fields) -> Path:
    """Persist a session checkpoint atomically without following symlinks or clobbering corrupt state."""
    import tempfile
    import uuid

    requested = Path(session_dir).expanduser()
    if requested.is_symlink():
        raise ValueError("Session directory cannot be a symlink.")
    requested.mkdir(parents=True, exist_ok=True)
    directory = requested.resolve()
    if not directory.is_dir():
        raise ValueError("Session path must be a directory.")
    manifest = directory / "money-geta.json"
    if manifest.is_symlink():
        raise ValueError("Session manifest cannot be a symlink.")
    current = {}
    if manifest.exists():
        if not manifest.is_file():
            raise ValueError("Session manifest must be a regular file.")
        current = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            raise ValueError("Session manifest must contain a JSON object.")
    now = datetime.now(timezone.utc).isoformat()
    current.setdefault("schema_version", 1)
    current.setdefault("session_id", uuid.uuid4().hex)
    current.setdefault("created_at", now)
    current.update(fields)
    current["updated_at"] = now
    payload = json.dumps(current, ensure_ascii=False, indent=2) + "\n"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n",
            prefix=".money-geta-", suffix=".tmp", dir=directory, delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, manifest)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()
    return manifest


def show_status(root: Path, limit: int = 20) -> int:
    root = root.expanduser().resolve()
    if not root.is_dir():
        print(f"INCOMPLETE: jobs directory does not exist: {root}")
        return 2
    manifests = sorted(
        root.rglob("money-geta.json"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )[:limit]
    if not manifests:
        print(f"No Money-Geta runs recorded in {root}")
        return 0
    for manifest in manifests:
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print(f"WARNING: unreadable run manifest: {manifest}")
            continue
        label = data.get("subject") or data.get("source") or data.get("source_url") or "untitled"
        print(f"{data.get('updated_at', 'unknown')} | {data.get('stage', 'unknown')} | {label} | {manifest.parent}")
    return 0

def doctor() -> int:
    git_path = shutil.which("git")
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    mpt_dir = env_path("MONEYPRINTERTURBO_DIR")
    bundled_ffmpeg = None
    if mpt_dir:
        bundled = mpt_dir / "lib/python/Lib/site-packages/imageio_ffmpeg/binaries"
        candidates = list(bundled.glob("ffmpeg*.exe")) if bundled.is_dir() else []
        bundled_ffmpeg = str(candidates[0]) if candidates else None

    checks = [
        ("Python", Path(sys.executable).exists(), sys.version.split()[0]),
        ("Git", git_path is not None, git_path or "not found"),
        ("FFmpeg on PATH", ffmpeg_path is not None, ffmpeg_path or "not found"),
        ("FFprobe on PATH", ffprobe_path is not None, ffprobe_path or "not found"),
    ]
    if bundled_ffmpeg:
        checks.append(("MoneyPrinterTurbo bundled FFmpeg", True, bundled_ffmpeg))
    optional_tools = [
        ("yt-dlp", shutil.which("yt-dlp")),
        ("PySceneDetect", shutil.which("scenedetect")),
        ("TTS espeak-ng (offline)", shutil.which("espeak-ng")),
        ("TTS Piper (offline)", shutil.which("piper")),
        ("TTS edge-tts (online, free)", shutil.which("edge-tts")),
    ]
    for label, executable in optional_tools:
        checks.append((label, executable is not None, executable or "not found on PATH"))
    whisper_check = subprocess.run(
        [sys.executable, "-c", "import faster_whisper"],
        capture_output=True, text=True, check=False,
    )
    checks.append(("faster-whisper", whisper_check.returncode == 0,
                   "installed" if whisper_check.returncode == 0 else "not installed in Money-Geta Python"))

    for label, ok, detail in checks:
        print(f"{'PASS' if ok else 'PENDING'} {label}: {detail}")

    configured_gtavi = env_path("GTAVI_CLAUDECODE_DIR") or default_gtavi_dir()
    configured = [
        ("GTA VI ClaudeCode", configured_gtavi, Path("scripts/moments.py")),
        ("MoneyPrinterTurbo", mpt_dir, Path("config.toml")),
    ]
    for label, path, marker in configured:
        ok = bool(path and (path / marker).is_file())
        print(f"{'PASS' if ok else 'PENDING'} {label}: {path or 'environment variable not set'}")
        checks.append((label, ok, str(path or "not configured")))

    if mpt_dir and (mpt_dir / "cli.py").is_file():
        try:
            mpt_python = resolve_mpt_python(mpt_dir, env_path("MONEYPRINTERTURBO_PYTHON"))
            help_result = subprocess.run(
                [str(mpt_python), str(mpt_dir / "cli.py"), "--help"],
                cwd=mpt_dir, capture_output=True, text=True, check=False,
            )
            required = ("--video-subject", "--video-source", "--video-materials", "--video-count", "--stop-at",
                        "--video-script", "--bgm-type", "--subtitle-enabled")
            ok = help_result.returncode == 0 and all(flag in help_result.stdout for flag in required)
            detail = str(mpt_python) if ok else (help_result.stderr.strip() or "CLI contract check failed")
        except (OSError, FileNotFoundError) as exc:
            ok, detail = False, str(exc)
        print(f"{'PASS' if ok else 'PENDING'} MoneyPrinterTurbo CLI: {detail}")
        checks.append(("MoneyPrinterTurbo CLI", ok, detail))

    gtavi_dir = configured_gtavi
    if (gtavi_dir / "scripts/moments.py").is_file():
        try:
            gtavi_python = resolve_gtavi_python(gtavi_dir)
            dependency = subprocess.run(
                [str(gtavi_python), "-c", "import numpy, faster_whisper"],
                cwd=gtavi_dir, capture_output=True, text=True, check=False,
            )
            ok = dependency.returncode == 0
            detail = str(gtavi_python) if ok else (dependency.stderr.strip() or "numpy/faster-whisper unavailable")
        except (OSError, FileNotFoundError) as exc:
            ok, detail = False, str(exc)
        print(f"{'PASS' if ok else 'PENDING'} GTA VI analysis runtime: {detail}")
        checks.append(("GTA VI analysis runtime", ok, detail))

    print("NOTE API credentials, Codex/Gemini login, image generation, TTS and a full render are not tested by doctor.")
    return 0 if all(item[1] for item in checks) else 2

def verify_patches(upstream: Path, apply: bool = False) -> int:
    git = shutil.which("git")
    if not git:
        print("FAIL Git executable not found")
        return 2
    if not (upstream / ".git").exists():
        print(f"FAIL not a Git checkout: {upstream}")
        return 2

    ready: list[tuple[str, Path]] = []
    failures = 0
    for label, (relative, expected, patch) in PATCHES.items():
        source = upstream / relative
        if not source.is_file() or not patch.is_file():
            print(f"FAIL {label}: source or patch missing")
            failures += 1
            continue
        actual = subprocess.run(
            [git, "hash-object", str(source)], capture_output=True, text=True, check=False
        )
        if actual.returncode or actual.stdout.strip() != expected:
            print(f"BLOCKED {label}: upstream blob differs; expected {expected}, got {actual.stdout.strip() or 'unavailable'}")
            failures += 1
            continue
        checked = subprocess.run(
            [git, "apply", "--check", str(patch)], cwd=upstream,
            capture_output=True, text=True, check=False
        )
        if checked.returncode:
            print(f"FAIL {label}: git apply --check: {(checked.stderr or checked.stdout).strip()}")
            failures += 1
            continue
        ready.append((label, patch))

    if failures:
        print("NO PATCHES APPLIED: resolve every compatibility failure first.")
        return 1
    if apply:
        for label, patch in ready:
            done = subprocess.run(
                [git, "apply", str(patch)], cwd=upstream,
                capture_output=True, text=True, check=False
            )
            if done.returncode:
                print(f"FAIL {label}: apply failed: {(done.stderr or done.stdout).strip()}")
                return 1
            print(f"APPLIED {label}")
    else:
        for label, _ in ready:
            print(f"PASS {label}: exact upstream blob; patch applies cleanly")
    return 0




def resolve_gtavi_python(gtavi_dir: Path, override: Path | None = None) -> Path:
    if override is not None:
        candidate = override.expanduser().resolve()
        if not candidate.is_file():
            raise FileNotFoundError(f"GTA VI ClaudeCode Python runtime not found: {candidate}")
        return candidate
    candidates = [
        gtavi_dir / ".venv/Scripts/python.exe",
        gtavi_dir / "venv/Scripts/python.exe",
        gtavi_dir / "lib/python/python.exe",
        gtavi_dir / ".venv/bin/python",
        gtavi_dir / "venv/bin/python",
        gtavi_dir / "lib/python/bin/python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return Path(sys.executable).resolve()



def run_live(args: argparse.Namespace) -> int:
    gtavi_dir = args.gtavi_dir.expanduser().resolve()
    script = gtavi_dir / "scripts/live.py"
    patch = ROOT / "patches/gtavi-claudecode/live-session-isolation.patch"
    if not script.is_file() or not patch.is_file():
        print("INCOMPLETE: live.py or the verified session-isolation patch is missing.")
        return 2
    if not args.confirm_recording:
        print("BLOCKED: recording requires explicit --confirm-recording.")
        return 2
    git = shutil.which("git")
    if not git or not (gtavi_dir / ".git").exists():
        print("INCOMPLETE: use a Git checkout of GTA VI ClaudeCode to verify the safety patch.")
        return 2
    reverse = subprocess.run(
        [git, "apply", "--reverse", "--check", str(patch)],
        cwd=gtavi_dir, capture_output=True, text=True, check=False,
    )
    if reverse.returncode:
        print("BLOCKED: live-session safety patch is not applied. Run money-geta upstream-check --apply first.")
        return 2
    missing_tools = [name for name in ("ffmpeg",) if not shutil.which(name)]
    if missing_tools:
        print("INCOMPLETE: live recording requires on-PATH tools: " + ", ".join(missing_tools))
        return 2
    try:
        python_exe = resolve_gtavi_python(gtavi_dir, args.gtavi_python)
    except FileNotFoundError as exc:
        print(f"INCOMPLETE: {exc}")
        return 2
    session = create_session_dir(args.jobs_root, "live-recording")
    write_manifest(session, stage="recording", source_url=args.url.split("?")[0], requested_minutes=args.minutes)
    env = os.environ.copy()
    env["CLIP_DESK_HOME"] = str(session)
    command = [
        str(python_exe), str(script), args.url,
        "--minutes", str(args.minutes),
        "--before", str(args.before), "--after", str(args.after),
        "--window", str(args.window), "--ratio", str(args.ratio),
        "--min-msgs", str(args.min_msgs), "--lag", str(args.lag),
        "--cooldown", str(args.cooldown),
    ]
    print("RECORDING: explicit operator confirmation received; unique session isolation verified.")
    result = subprocess.run(command, cwd=gtavi_dir, env=env, check=False)
    write_manifest(session, stage="recorded" if result.returncode == 0 else "recording_failed", exit_code=result.returncode)
    print(f"SESSION: {session}")
    return result.returncode

def run_moments(args: argparse.Namespace, session_dir: Path | None = None) -> int:
    gtavi_dir = args.gtavi_dir.expanduser().resolve()
    script = gtavi_dir / "scripts/moments.py"
    if not script.is_file():
        print(f"INCOMPLETE: GTA VI ClaudeCode moments.py not found: {script}")
        return 2
    source = args.source.expanduser().resolve()
    if not source.is_file():
        print(f"FAIL: local source video not found: {source}")
        return 2
    missing_tools = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing_tools:
        print("INCOMPLETE: GTA VI clip analysis requires on-PATH tools: " + ", ".join(missing_tools))
        return 2
    try:
        python_exe = resolve_gtavi_python(gtavi_dir, args.gtavi_python)
    except FileNotFoundError as exc:
        print(f"INCOMPLETE: {exc}")
        return 2

    dependency_check = subprocess.run(
        [str(python_exe), "-c", "import numpy, faster_whisper"],
        cwd=gtavi_dir, capture_output=True, text=True, check=False,
    )
    if dependency_check.returncode:
        print("INCOMPLETE: GTA VI Python environment needs numpy and faster-whisper.")
        if dependency_check.stderr:
            print(dependency_check.stderr.strip())
        return 2

    root = args.jobs_root.expanduser().resolve()
    session = session_dir.expanduser().resolve() if session_dir else create_session_dir(root, f"analysis-{source.stem}")
    session.mkdir(parents=True, exist_ok=True)
    write_manifest(session, stage="analyzing", source_path=str(source), requested_top=args.top,
                   min_seconds=args.min_seconds, max_seconds=args.max_seconds)
    env = os.environ.copy()
    env["CLIP_DESK_HOME"] = str(session)
    command = [
        str(python_exe), str(script), str(source),
        "--top", str(args.top), "--min", str(args.min_seconds),
        "--max", str(args.max_seconds),
    ]
    completed = subprocess.run(command, cwd=gtavi_dir, env=env, capture_output=True, text=True, check=False)
    if completed.stdout:
        print(completed.stdout.strip())
    if completed.stderr:
        print(completed.stderr.strip())
    if completed.returncode:
        write_manifest(session, stage="analysis_failed", exit_code=completed.returncode)
        print(f"FAIL: moments analysis exited {completed.returncode}")
        return completed.returncode
    for line in completed.stdout.splitlines():
        if line.startswith("job: "):
            job_path = Path(line[5:]).resolve()
            try:
                candidate_count = len(json.loads((job_path / "candidates.json").read_text(encoding="utf-8")).get("candidates", []))
            except (OSError, json.JSONDecodeError):
                candidate_count = None
            write_manifest(session, stage="analyzed", job_dir=str(job_path), candidate_count=candidate_count)
            print(f"SESSION: {session}")
            print(f'NEXT: money-geta cut-video --job-dir "{line[5:]}" --pick 1 --credit "@CREADOR"')
            return 0
    print("FAIL: moments.py completed without returning a job directory.")
    return 1




def run_process_source(args: argparse.Namespace) -> int:
    """Download a permitted source and analyze it in the same isolated session."""
    if not args.confirm_rights:
        print("BLOCKED: downloading requires explicit --confirm-rights.")
        return 2
    if args.max_seconds <= args.min_seconds or args.min_seconds <= 0:
        print("FAIL: max-seconds must be greater than a positive min-seconds value.")
        return 2
    gtavi_dir = args.gtavi_dir.expanduser().resolve()
    missing_upstream = [name for name in ("moments.py", "cut.py")
                        if not (gtavi_dir / "scripts" / name).is_file()]
    if missing_upstream:
        print("INCOMPLETE: GTA VI ClaudeCode is missing scripts: " + ", ".join(missing_upstream))
        return 2
    missing_tools = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing_tools:
        print("INCOMPLETE: source analysis requires these tools on PATH: " + ", ".join(missing_tools))
        return 2
    session = None
    try:
        url = validate_source_url(args.url)
        session = create_session_dir(args.jobs_root, "source-analysis")
        from urllib.parse import urlsplit
        write_manifest(session, stage="downloading", source_host=urlsplit(url).netloc,
                       rights_confirmed=True, workflow="download-and-analyze")
        source = download_source(url, session, args.ffmpeg_location)
        source_digest = hashlib.sha256()
        with source.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                source_digest.update(chunk)
        write_manifest(session, stage="source_ready", source_path=str(source),
                       file_size=source.stat().st_size, source_sha256=source_digest.hexdigest(), top=args.top,
                       min_seconds=args.min_seconds, max_seconds=args.max_seconds)
    except (OSError, RuntimeError, ValueError) as exc:
        if session is not None:
            write_manifest(session, stage="download_failed", failure=str(exc))
            print(f"WORKFLOW_SESSION: {session}")
        print(f"FAIL: source acquisition: {exc}")
        return 2

    analysis_args = argparse.Namespace(
        gtavi_dir=args.gtavi_dir, gtavi_python=args.gtavi_python, source=source,
        jobs_root=args.jobs_root, top=args.top, min_seconds=args.min_seconds,
        max_seconds=args.max_seconds,
    )
    result = run_moments(analysis_args, session_dir=session)
    print(f"WORKFLOW_SESSION: {session}")
    return result


def resume_source_session(args: argparse.Namespace) -> int:
    """Resume only a pristine source_ready session; never redownload or overwrite analysis outputs."""
    if not args.confirm_resume:
        print("BLOCKED: resuming requires explicit --confirm-resume.")
        return 2
    from scripts.artifact_registry import _reject_symlink_components
    _reject_symlink_components(args.jobs_root)
    root = args.jobs_root.expanduser().resolve()
    supplied = args.session_dir.expanduser()
    _reject_symlink_components(supplied)
    session = supplied.resolve(strict=True)
    if not session.is_dir() or not session.is_relative_to(root):
        print("BLOCKED: session must be a directory inside the configured jobs root.")
        return 2
    manifest_path = session / "money-geta.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        print("BLOCKED: session manifest is missing or unsafe.")
        return 2
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        print("BLOCKED: session manifest is unreadable or malformed.")
        return 2
    if not isinstance(manifest, dict) or manifest.get("schema_version", 1) != 1:
        print("BLOCKED: unsupported session manifest schema.")
        return 2
    if manifest.get("stage") != "source_ready" or manifest.get("workflow") != "download-and-analyze":
        print("BLOCKED: only untouched source_ready download-and-analyze sessions can be resumed.")
        return 2
    if manifest.get("rights_confirmed") is not True:
        print("BLOCKED: original rights confirmation is missing.")
        return 2
    try:
        source_input = Path(manifest["source_path"]).expanduser()
        _reject_symlink_components(source_input)
        source = source_input.resolve(strict=True)
        expected_size = manifest["file_size"]
        expected_sha256 = manifest.get("source_sha256")
        top = manifest["top"]
        minimum = manifest["min_seconds"]
        maximum = manifest["max_seconds"]
    except (KeyError, TypeError, OSError, ValueError):
        print("BLOCKED: source path, size or original analysis parameters are missing.")
        return 2
    if not source.is_file() or not source.is_relative_to(session):
        print("BLOCKED: source must be a regular file inside this session directory.")
        return 2
    if not isinstance(expected_size, int) or source.stat().st_size != expected_size:
        print("BLOCKED: source file size differs from the recorded checkpoint.")
        return 2
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        print("BLOCKED: original source SHA-256 is missing or invalid.")
        return 2
    if not isinstance(top, int) or isinstance(top, bool) or not 1 <= top <= 30:
        print("BLOCKED: recorded top-candidate parameter is invalid.")
        return 2
    if not isinstance(minimum, (int, float)) or not isinstance(maximum, (int, float)) or minimum <= 0 or maximum <= minimum:
        print("BLOCKED: recorded duration parameters are invalid.")
        return 2
    output_root = session / "jobs"
    if output_root.exists() or output_root.is_symlink():
        print("BLOCKED: analysis output directory already exists; possible partial outputs require manual inspection.")
        return 2
    digest = hashlib.sha256()
    with source.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual_sha256 = digest.hexdigest()
    if actual_sha256 != expected_sha256:
        print("BLOCKED: source SHA-256 differs from the original checkpoint.")
        return 2
    write_manifest(session, stage="analyzing", source_sha256=actual_sha256,
                   resume_count=1, resume_authorized_at=datetime.now(timezone.utc).isoformat())
    analysis_args = argparse.Namespace(
        gtavi_dir=args.gtavi_dir, gtavi_python=args.gtavi_python, source=source,
        jobs_root=root, top=top, min_seconds=minimum, max_seconds=maximum,
    )
    print("RESUME: source checkpoint verified; starting local moment analysis only.")
    return run_moments(analysis_args, session_dir=session)


def run_cut(args: argparse.Namespace) -> int:
    gtavi_dir = args.gtavi_dir.expanduser().resolve()
    script = gtavi_dir / "scripts/cut.py"
    job_dir = args.job_dir.expanduser().resolve()
    if not script.is_file() or not (job_dir / "candidates.json").is_file() or not (job_dir / "transcript.json").is_file():
        print("INCOMPLETE: cut.py, candidates.json or transcript.json is missing.")
        return 2
    try:
        candidates = json.loads((job_dir / "candidates.json").read_text(encoding="utf-8")).get("candidates", [])
    except (OSError, json.JSONDecodeError):
        print("FAIL: candidates.json is unreadable.")
        return 2
    if not any(item.get("n") == args.pick for item in candidates):
        print(f"FAIL: candidate {args.pick} does not exist in {job_dir}.")
        return 2
    required_tools = ["ffmpeg"] + (["ffprobe"] if args.layout in {"facecam", "react"} else [])
    missing_tools = [name for name in required_tools if not shutil.which(name)]
    if missing_tools:
        print("INCOMPLETE: clip rendering requires on-PATH tools: " + ", ".join(missing_tools))
        return 2
    try:
        python_exe = resolve_gtavi_python(gtavi_dir, args.gtavi_python)
    except FileNotFoundError as exc:
        print(f"INCOMPLETE: {exc}")
        return 2
    command = [
        str(python_exe), str(script), str(job_dir),
        "--pick", str(args.pick), "--layout", args.layout,
        "--captions", args.captions, "--credit", args.credit,
    ]
    if args.hook:
        command += ["--hook", args.hook]
    completed = subprocess.run(command, cwd=gtavi_dir, capture_output=True, text=True, check=False)
    if completed.stdout:
        print(completed.stdout.strip())
    if completed.stderr:
        print(completed.stderr.strip())
    if completed.returncode:
        print(f"FAIL: clip cutting exited {completed.returncode}")
        return completed.returncode
    output = next((Path(line.strip()) for line in reversed(completed.stdout.splitlines()) if line.strip().lower().endswith(".mp4")), None)
    if output is None or not output.is_file():
        print("FAIL: cut.py did not produce a verifiable MP4 path.")
        return 1
    session_dir = job_dir.parent.parent
    write_manifest(session_dir, stage="clip_ready", job_dir=str(job_dir), selected_candidate=args.pick,
                   layout=args.layout, clip_path=str(output.resolve()))
    print(f"CLIP: {output.resolve()}")
    return 0

def resolve_mpt_python(mpt_dir: Path, override: Path | None = None) -> Path:
    if override is not None:
        candidate = override.expanduser().resolve()
        if not candidate.is_file():
            raise FileNotFoundError(f"MoneyPrinterTurbo Python runtime not found: {candidate}")
        return candidate
    candidates = [
        mpt_dir / ".venv/Scripts/python.exe",
        mpt_dir / "venv/Scripts/python.exe",
        mpt_dir / "lib/python/python.exe",
        mpt_dir / ".venv/bin/python",
        mpt_dir / "venv/bin/python",
        mpt_dir / "lib/python/bin/python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return Path(sys.executable).resolve()


MAX_MPT_SCRIPT_CHARS = 5000


def resolve_approved_script(campaign_path: Path, script_id: str, sha256: str) -> dict:
    """Return the narration of a hash-bound, currently approved script draft for a projects-root campaign."""
    from scripts.script_registry import check_script, list_scripts

    campaign_file = campaign_path.expanduser().resolve(strict=True)
    try:
        manifest = json.loads(campaign_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Campaign manifest is unreadable.") from None
    project_id, campaign_id = manifest.get("project_id"), manifest.get("campaign_id")
    if not isinstance(project_id, str) or not isinstance(campaign_id, str):
        raise ValueError("Approved scripts require a project campaign (campaign.json with project_id/campaign_id).")
    root = campaign_file.parents[3]
    expected = root / project_id / "campaigns" / campaign_id / "campaign.json"
    if expected.resolve() != campaign_file:
        raise ValueError("Campaign manifest is not inside its projects root layout.")
    passed, problems = check_script(project_id, campaign_id, script_id, sha256, root=root)
    if not passed:
        raise ValueError("Script is not approved for this exact hash: " + "; ".join(problems))
    registered = next((item for item in list_scripts(project_id, campaign_id, root=root)
                       if item.get("script_id") == script_id), None)
    if registered is None:
        raise ValueError("Script registration disappeared during validation.")
    script_path = Path(registered["path"])
    data = script_path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("Script file changed after approval check.")
    script = json.loads(data.decode("utf-8"))["script"]
    narration = script["narration"].strip()
    if len(narration) > MAX_MPT_SCRIPT_CHARS:
        raise ValueError(f"Approved narration exceeds {MAX_MPT_SCRIPT_CHARS} characters for the MPT CLI.")
    return {"script_id": script_id, "sha256": sha256, "title": script["title"].strip(),
            "narration": narration, "path": str(script_path),
            "factual_claims_required": manifest.get("factual_claims_required") is True}


def run_mpt(args: argparse.Namespace) -> int:
    mpt_dir = args.mpt_dir.expanduser().resolve()
    mpt_runtime_root = Path(os.environ.get("MPT_HOME") or mpt_dir).expanduser().resolve()
    cli_file = mpt_dir / "cli.py"
    config_file = mpt_runtime_root / "config.toml"
    try:
        mpt_python = resolve_mpt_python(mpt_dir, args.mpt_python)
    except FileNotFoundError as exc:
        print(f"INCOMPLETE: {exc}")
        return 2
    if not cli_file.is_file() or not config_file.is_file():
        print(f"INCOMPLETE: MoneyPrinterTurbo requires cli.py and config.toml in {mpt_dir}")
        return 2
    try:
        config_text = config_file.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"FAIL: cannot read MoneyPrinterTurbo config.toml: {exc}")
        return 2
    if re.search(r"(?im)^\s*upload_post_auto_upload\s*=\s*true\s*(?:#.*)?$", config_text):
        print("BLOCKED: MoneyPrinterTurbo automatic cross-platform publishing is enabled. Set upload_post_auto_upload = false before using Money-Geta render.")
        return 2
    if not args.campaign.is_file():
        print(f"INCOMPLETE: campaign file not found: {args.campaign}")
        return 2
    passed, problems = check_file(args.campaign)
    if not passed:
        print("RESULT: INCOMPLETE")
        for problem in problems:
            print(f"- {problem}")
        return 2

    script_id = getattr(args, "script_id", None)
    script_sha256 = getattr(args, "script_sha256", None)
    allow_mpt_script = getattr(args, "allow_mpt_script", False)
    approved_script = None
    if bool(script_id) != bool(script_sha256):
        print("FAIL: --script-id and --script-sha256 must be given together.")
        return 2
    if script_id:
        try:
            approved_script = resolve_approved_script(args.campaign, script_id, script_sha256)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            print(f"BLOCKED: {exc}")
            return 2
        print(f"APPROVED SCRIPT: {script_id} sha256={script_sha256}")
    else:
        try:
            factual = json.loads(args.campaign.read_text(encoding="utf-8")).get("factual_claims_required") is True
        except (OSError, UnicodeError, json.JSONDecodeError, AttributeError):
            factual = False
        if factual:
            print("BLOCKED: this profile requires factual review; pass --script-id/--script-sha256 of an approved script.")
            return 2
        if not allow_mpt_script:
            print("BLOCKED: without an approved script MoneyPrinterTurbo would write an UNREVIEWED narration with its own LLM. "
                  "Pass --script-id/--script-sha256, or --allow-mpt-script to accept an unreviewed draft render.")
            return 2
        if not (args.subject or "").strip():
            print("FAIL: --subject is required when MoneyPrinterTurbo writes the script.")
            return 2
        print("WARNING: MoneyPrinterTurbo will generate an UNREVIEWED script; the render must be treated as a draft.")
    subject = approved_script["title"] if approved_script and not (args.subject or "").strip() else args.subject

    materials = [item.expanduser().resolve() for item in args.materials]
    missing = [str(item) for item in materials if not item.is_file()]
    if missing:
        print("FAIL: local media files not found:")
        for item in missing:
            print(f"- {item}")
        return 2
    if any("," in str(item) for item in materials):
        print("FAIL: material paths cannot contain commas (MoneyPrinterTurbo CLI delimiter).")
        return 2

    help_result = subprocess.run(
        [str(mpt_python), str(cli_file), "--help"],
        cwd=mpt_dir, capture_output=True, text=True, check=False,
    )
    if help_result.returncode != 0:
        print("FAIL: MoneyPrinterTurbo CLI help could not be executed.")
        if help_result.stderr:
            print(help_result.stderr.strip())
        return 2
    required_flags = (
        "--video-subject", "--video-source", "--video-materials",
        "--video-aspect", "--video-count", "--stop-at",
        "--video-script", "--bgm-type", "--subtitle-enabled",
    )
    missing_flags = [flag for flag in required_flags if flag not in help_result.stdout]
    if missing_flags:
        print("INCOMPATIBLE: installed MoneyPrinterTurbo CLI is missing required flags: " + ", ".join(missing_flags))
        return 2

    command = [
        str(mpt_python), str(cli_file),
        "--video-subject", subject,
        "--video-source", "local",
        "--video-materials", ",".join(str(item) for item in materials),
        "--video-aspect", args.aspect,
        "--video-count", str(args.count),
        "--stop-at", "video",
        # Bundled/random MPT music has no rights record in Money-Geta; never add it implicitly.
        "--bgm-type", "none",
        "--subtitle-enabled" if getattr(args, "subtitles", True) else "--no-subtitle-enabled",
    ]
    if approved_script:
        command += ["--video-script", approved_script["narration"]]
    if args.language:
        command += ["--video-language", args.language]
    if args.voice:
        command += ["--voice-name", args.voice]

    print("CAMPAIGN FIELDS: PASS")
    print("HUMAN REVIEW REQUIRED: confirm actual footage rights, creator credits and final export.")
    session = create_session_dir(args.jobs_root, f"render-{subject[:32]}")
    write_manifest(session, stage="rendering", subject=subject, campaign_path=str(args.campaign.resolve()),
                   input_media=[str(item) for item in materials], aspect=args.aspect, count=args.count,
                   engine="MoneyPrinterTurbo", bgm="none",
                   subtitles=bool(getattr(args, "subtitles", True)),
                   script_source="approved" if approved_script else "mpt_unreviewed",
                   script_id=script_id, script_sha256=script_sha256)
    print("Starting MoneyPrinterTurbo local-media pipeline...")
    completed = subprocess.run(command, cwd=mpt_dir, capture_output=True, text=True, check=False)
    if completed.stdout:
        print(completed.stdout.strip())
    if completed.stderr:
        print(completed.stderr.strip())
    if completed.returncode:
        write_manifest(session, stage="render_failed", exit_code=completed.returncode)
        print(f"MoneyPrinterTurbo exit code: {completed.returncode}")
        print(f"SESSION: {session}")
        return completed.returncode
    try:
        payload = json.loads(completed.stdout)
        videos = payload.get("result", {}).get("videos", [])
    except (json.JSONDecodeError, AttributeError, TypeError):
        write_manifest(session, stage="render_failed", failure="invalid task JSON")
        print("FAIL: MoneyPrinterTurbo returned no verifiable JSON task result.")
        print(f"SESSION: {session}")
        return 1
    if not videos:
        write_manifest(session, stage="render_failed", failure="no final video paths")
        print("FAIL: MoneyPrinterTurbo reported success without final video paths.")
        print(f"SESSION: {session}")
        return 1
    for item in videos:
        video = Path(item)
        if not video.is_absolute():
            video = mpt_runtime_root / video
        if not video.is_file():
            write_manifest(session, stage="render_failed", failure=f"missing artifact: {video}")
            print(f"FAIL: MoneyPrinterTurbo reported a missing video artifact: {video}")
            print(f"SESSION: {session}")
            return 1
        print(f"VIDEO: {video.resolve()}")
    registered_artifacts = []
    try:
        from scripts.artifact_registry import register_artifact, run_artifact_qc
        for item in videos:
            video = Path(item)
            if not video.is_absolute():
                video = mpt_runtime_root / video
            registered = register_artifact(
                args.campaign, video, allowed_root=mpt_runtime_root / "storage" / "tasks",
                metadata={"engine": "MoneyPrinterTurbo", "format": args.aspect,
                          "subject": subject, "language": args.language,
                          "script_source": "approved" if approved_script else "mpt_unreviewed",
                          "script_id": script_id, "script_sha256": script_sha256,
                          "count": args.count, "voice": args.voice,
                          "session_id": session.name, "task_id": payload.get("task_id")},
            )
            registered_artifacts.append(registered)
            print(f"ARTIFACT_ID: {registered['artifact_id']}")
            print(f"ARTIFACT_SHA256: {registered['sha256']}")
            qc = run_artifact_qc(args.campaign, registered["artifact_id"], registered["sha256"],
                                 expected_aspect=args.aspect)
            print("TECHNICAL_QC: PASS" if qc["passed"] else "TECHNICAL_QC: FAIL")
            for issue in qc["problems"]:
                print(f"QC ISSUE: {issue}")
            if not qc["passed"]:
                write_manifest(session, stage="technical_qc_failed", mpt_task_id=payload.get("task_id"),
                    artifact_id=registered["artifact_id"], artifact_sha256=registered["sha256"],
                    qc_problems=qc["problems"])
                print("BLOCKED: technical QC did not pass; publication-check will remain blocked.")
                print(f"SESSION: {session}")
                return 2
    except (OSError, ValueError, RuntimeError) as exc:
        write_manifest(session, stage="artifact_registration_failed", failure=str(exc),
                       output_videos=[str((Path(item) if Path(item).is_absolute() else mpt_runtime_root / item).resolve()) for item in videos])
        print(f"BLOCKED: final artifact could not be safely registered for human review: {exc}")
        print(f"SESSION: {session}")
        return 1
    write_manifest(session, stage="rendered_pending_human_review", mpt_task_id=payload.get("task_id"),
                   output_videos=[str((Path(item) if Path(item).is_absolute() else mpt_runtime_root / item).resolve()) for item in videos],
                   registered_artifacts=[{"artifact_id": item["artifact_id"], "sha256": item["sha256"]} for item in registered_artifacts])
    print(f"VERIFIED: {len(videos)} final video file(s) exist and are registered; human artifact approval is still pending.")
    print(f"SESSION: {session}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="money-geta", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="check local tools and configured upstream installations")
    profiles = sub.add_parser("profiles", help="list or inspect declarative content profiles")
    profile_actions = profiles.add_subparsers(dest="profile_action", required=True)
    profile_actions.add_parser("list", help="list available content profiles")
    profile_actions.add_parser("audit", help="report capability implementation gaps for every profile")
    profile_show = profile_actions.add_parser("show", help="show one profile's capabilities and rules")
    profile_show.add_argument("profile_id")
    projects = sub.add_parser("projects", help="create, list or inspect editorial projects")
    project_actions = projects.add_subparsers(dest="project_action", required=True)
    project_create = project_actions.add_parser("create", help="create a project bound to a content profile")
    project_create.add_argument("--name", required=True)
    project_create.add_argument("--profile", required=True)
    project_create.add_argument("--topic", default="")
    project_create.add_argument("--brief", default="")
    project_actions.add_parser("list", help="list local projects")
    project_show = project_actions.add_parser("show", help="inspect a project manifest")
    project_show.add_argument("project_id")
    campaigns = sub.add_parser("campaigns", help="create, list or inspect project campaigns")
    campaign_actions = campaigns.add_subparsers(dest="campaign_action", required=True)
    campaign_create = campaign_actions.add_parser("create", help="create an incomplete campaign draft")
    campaign_create.add_argument("--project", required=True)
    campaign_create.add_argument("--name", required=True)
    campaign_create.add_argument("--platform", required=True)
    campaign_list = campaign_actions.add_parser("list", help="list campaigns in a project")
    campaign_list.add_argument("--project", required=True)
    campaign_show = campaign_actions.add_parser("show", help="inspect a campaign manifest")
    campaign_show.add_argument("--project", required=True)
    campaign_show.add_argument("campaign_id")
    campaign_audit = campaign_actions.add_parser("audit", help="report local pipeline checkpoints for a campaign")
    campaign_audit.add_argument("--project", required=True)
    campaign_audit.add_argument("campaign_id")
    campaign_update = campaign_actions.add_parser("update", help="add sources, rights evidence, disclosures and explicit attestations")
    campaign_update.add_argument("--project", required=True)
    campaign_update.add_argument("campaign_id")
    campaign_update.add_argument("--source", action="append", default=[])
    campaign_update.add_argument("--rights-evidence", action="append", default=[])
    campaign_update.add_argument("--disclosure", action="append", default=[])
    campaign_update.add_argument("--credit", action="append", default=[])
    campaign_update.add_argument("--confirm-permissions", action="store_true")
    campaign_update.add_argument("--confirm-credits", action="store_true")
    campaign_update.add_argument("--no-credits-required", action="store_true")
    status = sub.add_parser("status", help="list recent Money-Geta workflow sessions")
    status.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    status.add_argument("--limit", type=int, choices=range(1, 101), default=20)
    sessions = sub.add_parser("sessions", help="audit interrupted or incomplete sessions without resuming them")
    session_actions = sessions.add_subparsers(dest="sessions_action", required=True)
    session_audit = session_actions.add_parser("audit", help="read-only audit of job/session manifests")
    session_audit.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    session_audit.add_argument("--limit", type=int, choices=range(1, 501), default=100)
    session_resume = session_actions.add_parser("resume-source", help="resume one untouched source_ready session after explicit confirmation")
    session_resume.add_argument("--session-dir", type=Path, required=True)
    session_resume.add_argument("--confirm-resume", action="store_true")
    session_resume.add_argument("--gtavi-dir", type=Path, default=default_gtavi_dir())
    session_resume.add_argument("--gtavi-python", type=Path, default=None)
    session_resume.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    session = sub.add_parser("new-session", help="allocate a unique, non-destructive recording workspace")
    session.add_argument("job_id")
    session.add_argument("--root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    script_review = sub.add_parser("script-review", help="register, approve, list or check hash-bound script drafts")
    review_actions = script_review.add_subparsers(dest="review_action", required=True)
    script_register = review_actions.add_parser("register")
    script_register.add_argument("--project", required=True)
    script_register.add_argument("--campaign", required=True)
    script_register.add_argument("--draft", type=Path, required=True)
    script_approve = review_actions.add_parser("approve")
    script_approve.add_argument("--project", required=True)
    script_approve.add_argument("--campaign", required=True)
    script_approve.add_argument("--script-id", required=True)
    script_approve.add_argument("--sha256", required=True)
    script_approve.add_argument("--reviewer", required=True)
    script_approve.add_argument("--decision", choices=("approved", "rejected"), required=True)
    script_approve.add_argument("--notes", default="")
    script_check = review_actions.add_parser("check")
    script_check.add_argument("--project", required=True)
    script_check.add_argument("--campaign", required=True)
    script_check.add_argument("--script-id", required=True)
    script_check.add_argument("--sha256", required=True)
    script_list = review_actions.add_parser("list")
    script_list.add_argument("--project", required=True)
    script_list.add_argument("--campaign", required=True)
    scriptdraft = sub.add_parser("script-draft", help="generate a local unapproved script draft from captured source evidence")
    scriptdraft.add_argument("--project", required=True)
    scriptdraft.add_argument("--campaign", required=True)
    scriptdraft.add_argument("--language", default="es-AR")
    scriptdraft.add_argument("--max-tokens", type=int, choices=range(250, 4001), default=2000)
    media_review = sub.add_parser("media-review", help="record an operator rights review of an image candidate")
    media_review.add_argument("--project", required=True)
    media_review.add_argument("--campaign", required=True)
    media_review.add_argument("--candidate-id", required=True)
    media_review.add_argument("--decision", choices=("approved", "rejected"), required=True)
    media_review.add_argument("--reviewer", required=True)
    media_review.add_argument("--rights-evidence", default="")
    media_review.add_argument("--license", default="")
    media_review.add_argument("--attribution", default="")
    media_review.add_argument("--source-reviewed", action="store_true")
    media_review.add_argument("--notes", default="")
    media_check = sub.add_parser("media-check", help="check current hash-bound rights review of an image candidate")
    media_check.add_argument("--project", required=True)
    media_check.add_argument("--campaign", required=True)
    media_check.add_argument("--candidate-id", required=True)
    media_download = sub.add_parser("media-download", help="download one currently approved image candidate (network opt-in required)")
    media_download.add_argument("--project", required=True)
    media_download.add_argument("--campaign", required=True)
    media_download.add_argument("--candidate-id", required=True)
    media_download.add_argument("--allow-network", action="store_true", help="explicitly permit this image download network request")
    media_download.add_argument("--confirm-download", action="store_true", help="confirm this exact approved candidate should be downloaded")
    library = sub.add_parser("asset-library", help="search and verify locally downloaded campaign assets")
    library_actions = library.add_subparsers(dest="library_action", required=True)
    library_list = library_actions.add_parser("list", help="list downloaded local media assets")
    library_list.add_argument("--project")
    library_list.add_argument("--campaign")
    library_search = library_actions.add_parser("search", help="search downloaded media metadata")
    library_search.add_argument("--query", required=True)
    library_search.add_argument("--project")
    library_search.add_argument("--campaign")
    library_verify = library_actions.add_parser("verify", help="verify file integrity and current rights approvals")
    library_verify.add_argument("--project")
    library_verify.add_argument("--campaign")
    owned_video = sub.add_parser("owned-video", help="import and verify local gameplay clips with rights attestations")
    owned_actions = owned_video.add_subparsers(dest="owned_video_action", required=True)
    owned_import = owned_actions.add_parser("import", help="copy one local video into the campaign library")
    owned_import.add_argument("--project", required=True)
    owned_import.add_argument("--campaign", required=True)
    owned_import.add_argument("--file", required=True, type=Path)
    owned_import.add_argument("--rights-basis", choices=("self_recorded", "licensed", "permission_granted"), required=True)
    owned_import.add_argument("--rights-evidence", required=True)
    owned_import.add_argument("--reviewer", required=True)
    owned_import.add_argument("--attribution", default="")
    owned_import.add_argument("--confirm-rights", action="store_true", help="attest that you own or are authorized to use this clip")
    for action in ("list", "verify", "probe"):
        owned_action = owned_actions.add_parser(action, help=f"{action} imported local gameplay videos")
        owned_action.add_argument("--project", required=True)
        owned_action.add_argument("--campaign", required=True)
    scene_assets = sub.add_parser("scene-assets", help="suggest approved local assets for scenes of a reviewed script")
    scene_assets.add_argument("--project", required=True)
    scene_assets.add_argument("--campaign", required=True)
    scene_assets.add_argument("--script-id", required=True)
    scene_assets.add_argument("--sha256", required=True)
    scene_assets.add_argument("--limit", type=int, choices=range(1, 11), default=5)
    narrate = sub.add_parser("narrate", help="synthesize free TTS narration for an approved script's timeline")
    narrate.add_argument("--project", required=True)
    narrate.add_argument("--campaign", required=True)
    narrate.add_argument("--script-id", required=True)
    narrate.add_argument("--sha256", required=True)
    narrate.add_argument("--provider", choices=("espeak", "piper", "edge"), default="espeak")
    narrate.add_argument("--voice", default="", help="espeak voice (es-419) or edge voice (es-AR-TomasNeural)")
    narrate.add_argument("--tts-model", default="", help="Piper .onnx voice file")
    narrate.add_argument("--tts-executable", default="", help="explicit path to espeak-ng/piper/edge-tts")
    narrate.add_argument("--allow-network", action="store_true", help="required for edge (online service)")
    preview = sub.add_parser("preview", help="compose a local draft MP4 preview of an approved script's timeline")
    preview.add_argument("--project", required=True)
    preview.add_argument("--campaign", required=True)
    preview.add_argument("--script-id", required=True)
    preview.add_argument("--sha256", required=True)
    preview.add_argument("--output", type=Path, required=True, help="new MP4 path (never overwritten)")
    preview.add_argument("--resolution", choices=("1080x1920", "720x1280", "540x960"), default="720x1280",
                         help="720x1280 is the recommended preview size on 8 GB RAM")
    preview.add_argument("--fps", type=int, choices=(24, 25, 30), default=30)
    image_search = sub.add_parser("image-search", help="find commercially-filtered stock images via Openverse and save candidates")
    image_search.add_argument("--project", required=True)
    image_search.add_argument("--campaign", required=True)
    image_search.add_argument("--query", required=True)
    image_search.add_argument("--aspect", choices=("tall", "wide", "square"), default="tall")
    image_search.add_argument("--limit", type=int, choices=range(1, 21), default=12)
    research = sub.add_parser("research", help="search and rank web-discovery leads for a campaign")
    research.add_argument("--project", required=True)
    research.add_argument("--campaign", required=True)
    research.add_argument("--query", action="append", required=True, help="search query (repeat up to 10 times)")
    campaign = sub.add_parser("campaign-check", help="validate campaign evidence fields (not legal clearance)")
    campaign.add_argument("--campaign", type=Path, required=True)
    acquire = sub.add_parser("download-source", help="download a permitted public source with yt-dlp")
    acquire.add_argument("--url", required=True)
    acquire.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    acquire.add_argument("--ffmpeg-location", type=Path, default=None)
    acquire.add_argument("--confirm-rights", action="store_true", help="confirm you have permission to download and edit this source")
    process = sub.add_parser("process-source", help="download a permitted source and analyze candidate moments in one session")
    process.add_argument("--url", required=True)
    process.add_argument("--confirm-rights", action="store_true", help="confirm you have permission to download and edit this source")
    process.add_argument("--ffmpeg-location", type=Path, default=None)
    process.add_argument("--gtavi-dir", type=Path, default=default_gtavi_dir())
    process.add_argument("--gtavi-python", type=Path, default=None)
    process.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    process.add_argument("--top", type=int, choices=range(1, 31), default=8)
    process.add_argument("--min-seconds", type=float, default=15)
    process.add_argument("--max-seconds", type=float, default=40)
    live = sub.add_parser("record-live", help="record a live source after explicit confirmation")
    live.add_argument("--gtavi-dir", type=Path, default=env_path("GTAVI_CLAUDECODE_DIR"))
    live.add_argument("--gtavi-python", type=Path, default=env_path("GTAVI_CLAUDECODE_PYTHON"))
    live.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    live.add_argument("--url", required=True)
    live.add_argument("--minutes", type=int, choices=range(1, 721), default=60)
    live.add_argument("--before", type=int, default=15)
    live.add_argument("--after", type=int, default=20)
    live.add_argument("--window", type=int, default=10)
    live.add_argument("--ratio", type=float, default=3)
    live.add_argument("--min-msgs", type=int, default=8)
    live.add_argument("--lag", type=float, default=8)
    live.add_argument("--cooldown", type=float, default=45)
    live.add_argument("--confirm-recording", action="store_true", help="confirm you have permission to record this stream")
    analyze = sub.add_parser("analyze-video", help="find candidate moments in a local VOD/video")
    analyze.add_argument("--gtavi-dir", type=Path, default=default_gtavi_dir())
    analyze.add_argument("--gtavi-python", type=Path, default=None)
    analyze.add_argument("--source", type=Path, required=True)
    analyze.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    analyze.add_argument("--top", type=int, choices=range(1, 31), default=8)
    analyze.add_argument("--min-seconds", type=float, default=15)
    analyze.add_argument("--max-seconds", type=float, default=40)
    cut = sub.add_parser("cut-video", help="render one analyzed candidate as a vertical clip")
    cut.add_argument("--gtavi-dir", type=Path, default=default_gtavi_dir())
    cut.add_argument("--gtavi-python", type=Path, default=None)
    cut.add_argument("--job-dir", type=Path, required=True)
    cut.add_argument("--pick", type=int, default=1)
    cut.add_argument("--layout", choices=["fill", "blur", "facecam", "react"], default="blur")
    cut.add_argument("--captions", choices=["word", "bubble", "none"], default="word")
    cut.add_argument("--hook", default="")
    cut.add_argument("--credit", required=True, help="creator handle/name to credit on the clip")
    render = sub.add_parser("render", help="run MoneyPrinterTurbo with a gated campaign and local media")
    render.add_argument("--mpt-dir", type=Path, default=env_path("MONEYPRINTERTURBO_DIR"))
    render.add_argument("--mpt-python", type=Path, default=env_path("MONEYPRINTERTURBO_PYTHON"))
    render.add_argument("--campaign", type=Path, required=True)
    render.add_argument("--subject", default="", help="video topic; defaults to the approved script title")
    render.add_argument("--script-id", default=None, help="approved script ID from script-review")
    render.add_argument("--script-sha256", default=None, help="exact SHA-256 of the approved script draft")
    render.add_argument("--allow-mpt-script", action="store_true",
                        help="let MPT's LLM write an unreviewed script (blocked for news/education)")
    render.add_argument("--no-subtitles", dest="subtitles", action="store_false")
    render.add_argument("--materials", type=Path, nargs="+", required=True)
    render.add_argument("--language", default="en-US")
    render.add_argument("--voice", default=None, help="MPT voice identifier; defaults to installed config")
    render.add_argument("--aspect", choices=["9:16", "16:9", "1:1"], default="9:16")
    render.add_argument("--count", type=int, choices=range(1, 21), default=1)
    render.add_argument("--jobs-root", type=Path, default=Path(os.environ.get("MONEY_GETA_JOBS_DIR", "jobs")))
    media = sub.add_parser("media", help="inspect, detect scenes, transcribe and subtitle local media")
    media.add_argument("media_args", nargs=argparse.REMAINDER)
    upstream = sub.add_parser("upstream-check", help="verify pinned upstream blobs and patch applicability")
    upstream.add_argument("--path", type=Path, default=env_path("GTAVI_CLAUDECODE_DIR"))
    upstream.add_argument("--apply", action="store_true", help="apply patches after all per-file checks; use on a clean clone")
    args = parser.parse_args(argv)

    if args.command == "media":
        from scripts.media_pipeline import main as media_main
        return media_main(args.media_args)
    if args.command == "profiles":
        from scripts.profile_registry import get_profile, list_profiles
        try:
            if args.profile_action == "audit":
                from scripts.profile_audit import audit_profiles
                report = audit_profiles(list_profiles())
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0
            if args.profile_action == "list":
                for profile in list_profiles():
                    print(f"{profile['id']} | {profile['name']} | {profile['status']}")
                return 0
            profile = get_profile(args.profile_id)
            print(json.dumps(profile, ensure_ascii=False, indent=2))
            return 0
        except (KeyError, ValueError) as exc:
            print(f"FAIL: {exc}")
            return 2
    if args.command == "script-review":
        from scripts.script_registry import ScriptReviewError, register_script, approve_script, check_script, list_scripts
        try:
            if args.review_action == "register":
                result = register_script(args.project, args.campaign, args.draft)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.review_action == "approve":
                result = approve_script(args.project, args.campaign, args.script_id, args.sha256,
                                      reviewer=args.reviewer, decision=args.decision, notes=args.notes)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.review_action == "list":
                result = list_scripts(args.project, args.campaign)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            passed, problems = check_script(args.project, args.campaign, args.script_id, args.sha256)
            print("SCRIPT_APPROVAL: PASS" if passed else "SCRIPT_APPROVAL: BLOCKED")
            for problem in problems:
                print(f"- {problem}")
            return 0 if passed else 2
        except (OSError, ValueError, RuntimeError, ScriptReviewError) as exc:
            print(f"FAIL: script review: {exc}")
            return 2
    if args.command == "script-draft":
        from scripts.scriptwriter import draft_campaign_script
        from scripts.providers.llm import ProviderConfigurationError, ProviderRequestError
        try:
            report = draft_campaign_script(args.project, args.campaign, language=args.language, max_tokens=args.max_tokens)
            print("SCRIPT: DRAFT · HUMAN REVIEW PENDING")
            print(f"TITLE: {report['script']['title']}")
            print(f"HOOK: {report['script']['hook']}")
            print(f"REPORT: {report['report_path']}")
            print("No approval, rendering, publishing or scheduling was performed.")
            return 0
        except (KeyError, ValueError, OSError, ProviderConfigurationError, ProviderRequestError) as exc:
            print(f"FAIL: script draft: {exc}")
            return 2
    if args.command == "media-review":
        from scripts.media_registry import MediaReviewError, review_media_candidate
        try:
            event = review_media_candidate(args.project, args.campaign, args.candidate_id,
                decision=args.decision, reviewer=args.reviewer, rights_evidence=args.rights_evidence,
                reviewed_license=args.license, attribution=args.attribution,
                source_reviewed=args.source_reviewed, notes=args.notes)
            print(json.dumps(event, ensure_ascii=False, indent=2))
            print("NOTE: this records an operator attestation; Money-Geta does not certify license accuracy.")
            return 0
        except (OSError, ValueError, RuntimeError, MediaReviewError) as exc:
            print(f"FAIL: media review: {exc}")
            return 2
    if args.command == "media-check":
        from scripts.media_registry import check_media_candidate
        passed, problems = check_media_candidate(args.project, args.campaign, args.candidate_id)
        print("MEDIA_RIGHTS_REVIEW: PASS" if passed else "MEDIA_RIGHTS_REVIEW: BLOCKED")
        for problem in problems:
            print(f"- {problem}")
        return 0 if passed else 2
    if args.command == "scene-assets":
        from scripts.scene_asset_matcher import build_scene_asset_plan
        try:
            report = build_scene_asset_plan(args.project, args.campaign, args.script_id, args.sha256,
                                           limit_per_scene=args.limit)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print("SCENE_ASSETS: SUGGESTIONS_ONLY · human review required; no render or publishing")
            return 0
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"FAIL: scene asset matching: {exc}")
            return 2
    if args.command == "narrate":
        from scripts.timeline_narration import narrate_timeline
        from scripts.tts import TTSConfig, TTSError
        config = TTSConfig(provider=args.provider, voice=args.voice, model=args.tts_model,
                           executable=args.tts_executable, allow_network=args.allow_network)
        try:
            manifest = narrate_timeline(args.project, args.campaign, args.script_id, args.sha256, config)
        except (OSError, ValueError, TTSError) as exc:
            print(f"FAIL: narration: {exc}")
            return 2
        total = sum(item["spoken_seconds"] for item in manifest["scenes"])
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        print(f"NARRATION: {len(manifest['scenes'])} scenes · {total:.1f}s · provider={manifest['provider']} · "
              "listen before approving; no render or publishing authorized")
        return 0
    if args.command == "preview":
        from scripts.script_registry import check_script
        from scripts.timeline_composer import compose_preview
        from scripts.timeline_plan import load_timeline
        try:
            passed, problems = check_script(args.project, args.campaign, args.script_id, args.sha256)
            if not passed:
                raise ValueError("script not approved for this hash: " + "; ".join(problems))
            timeline = load_timeline(args.project, args.campaign, args.script_id, args.sha256)
            if timeline is None:
                raise ValueError("no saved timeline for this script hash")
            from scripts.timeline_gate import timeline_gate
            blocking = timeline_gate(timeline)
            if blocking:
                raise ValueError("timeline gate blocked: " + "; ".join(blocking))
            width, height = (int(part) for part in args.resolution.split("x"))
            output = compose_preview(timeline, args.output, width=width, height=height, fps=args.fps)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"FAIL: preview: {exc}")
            return 2
        print(f"PREVIEW: {output}")
        print("NEXT: run central QC and human review before any final export; publishing stays manual.")
        return 0
    if args.command == "asset-library":
        from scripts.media_library import MediaLibraryError, list_media_assets, search_media_assets, verify_media_library
        try:
            if args.library_action == "list":
                result = list_media_assets(project_id=args.project, campaign_id=args.campaign)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.library_action == "search":
                result = search_media_assets(args.query, project_id=args.project, campaign_id=args.campaign)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            result = verify_media_library(project_id=args.project, campaign_id=args.campaign)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print("MEDIA_LIBRARY: " + result["status"])
            return 0 if result["status"] == "PASS" else 2
        except (OSError, ValueError, RuntimeError, MediaLibraryError) as exc:
            print(f"FAIL: media library: {exc}")
            return 2
    if args.command == "owned-video":
        from scripts.owned_video_registry import OwnedVideoError, import_owned_video, list_owned_videos, probe_owned_videos, verify_owned_videos
        try:
            if args.owned_video_action == "import":
                result = import_owned_video(args.project, args.campaign, args.file,
                    rights_basis=args.rights_basis, rights_evidence=args.rights_evidence,
                    reviewer=args.reviewer, attribution=args.attribution,
                    confirm_rights=args.confirm_rights)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                print("NOTE: rights status is an operator attestation, not legal certification; rendering remains blocked.")
                return 0
            if args.owned_video_action == "list":
                print(json.dumps(list_owned_videos(args.project, args.campaign), ensure_ascii=False, indent=2))
                return 0
            if args.owned_video_action == "probe":
                report = probe_owned_videos(args.project, args.campaign)
                print(json.dumps(report, ensure_ascii=False, indent=2))
                print("OWNED_VIDEO_PROBE: " + report["status"])
                return 0 if report["status"] in ("PASS", "EMPTY") else 2
            report = verify_owned_videos(args.project, args.campaign)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print("OWNED_VIDEO_LIBRARY: " + report["status"])
            return 0 if report["status"] == "PASS" else 2
        except (OSError, ValueError, RuntimeError, OwnedVideoError) as exc:
            print(f"FAIL: owned video: {exc}")
            return 2
    if args.command == "media-download":
        from scripts.approved_media_download import MediaDownloadError, download_approved_candidate
        try:
            result = download_approved_candidate(args.project, args.campaign, args.candidate_id,
                allow_network=args.allow_network, confirm_download=args.confirm_download)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print("NOTE: the downloaded file remains untrusted and is not automatically added to a render.")
            return 0
        except (OSError, ValueError, RuntimeError, MediaDownloadError) as exc:
            print(f"FAIL: media download: {exc}")
            return 2
    if args.command == "image-search":
        from scripts.providers.openverse import ImageSearchConfig, ImageSearchConfigurationError, ImageSearchRequestError, search_openverse, save_image_candidates
        try:
            config = ImageSearchConfig.from_env()
            config = ImageSearchConfig(allow_requests=config.allow_requests, timeout_seconds=config.timeout_seconds,
                                      max_results=args.limit, endpoint=config.endpoint)
            candidates = search_openverse(args.query, config=config, aspect_ratio=args.aspect)
            saved = save_image_candidates(args.project, args.campaign, candidates)
            print(json.dumps({"provider": "openverse", "query": args.query, "aspect": args.aspect,
                              "count": len(candidates), "rights_status": "unverified",
                              "ledger": saved, "candidates": [item.to_dict() for item in candidates]},
                             ensure_ascii=False, indent=2))
            print("NOTE: license metadata is not independently verified; check the original source page and attribution before use.")
            return 0
        except (OSError, ValueError, RuntimeError, ImageSearchConfigurationError, ImageSearchRequestError) as exc:
            print(f"FAIL: image search: {exc}")
            return 2
    if args.command == "research":
        from scripts.campaign_research import run_campaign_research
        from scripts.providers.search import SearchConfigurationError
        try:
            report = run_campaign_research(args.project, args.campaign, args.query)
            print(f"RESEARCH: {report['status'].upper()}")
            print(f"RESULTS: {report['result_count']} · UNIQUE SOURCES: {report['unique_source_count']}")
            for item in report["ranked_results"][:10]:
                print(f"#{item['rank']} · score {item['discovery_score']:.3f} · queries {item['query_count']} · {item['title']} · {item['canonical_url']}")
            print(f"REPORT: {report['report_path']}")
            print("NOTE: discovery score is not a popularity metric or factual/legal validation.")
            return 0 if report["status"] == "completed" else (1 if report["status"] == "partial" else 2)
        except (KeyError, ValueError, OSError, SearchConfigurationError) as exc:
            print(f"FAIL: campaign research: {exc}")
            return 2
    if args.command == "projects":
        from scripts.project_registry import create_project, get_project, list_projects
        try:
            if args.project_action == "create":
                path = create_project(args.name, args.profile, topic=args.topic, brief=args.brief)
                print(f"PROJECT: {path}")
                print("STATUS: draft")
                return 0
            if args.project_action == "list":
                items = list_projects()
                if not items: print("No projects found.")
                for item in items:
                    print(f"{item['project_id']} | {item['name']} | {item['profile_id']} | {item['status']}")
                return 0
            print(json.dumps(get_project(args.project_id), ensure_ascii=False, indent=2))
            return 0
        except (KeyError, ValueError, OSError) as exc:
            print(f"FAIL: {exc}")
            return 2
    if args.command == "campaigns":
        from scripts.campaign_registry import create_campaign, get_campaign, list_campaigns
        try:
            if args.campaign_action == "audit":
                from scripts.campaign_pipeline_audit import audit_campaign
                report = audit_campaign(args.project, args.campaign_id)
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0
            if args.campaign_action == "create":
                path = create_campaign(args.project, args.name, args.platform)
                print(f"CAMPAIGN: {path}")
                print("STATUS: draft — permissions, credits and sources remain unconfirmed.")
                return 0
            if args.campaign_action == "list":
                items = list_campaigns(args.project)
                if not items: print("No campaigns found.")
                for item in items:
                    print(f"{item['campaign_id']} | {item['campaign_name']} | {item['platform']} | {item['status']}")
                return 0
            if args.campaign_action == "update":
                from scripts.campaign_registry import update_campaign
                path = update_campaign(args.project, args.campaign_id, sources=args.source,
                    rights_evidence=args.rights_evidence, disclosures=args.disclosure,
                    credits=args.credit, confirm_permissions=args.confirm_permissions,
                    confirm_credits=args.confirm_credits, no_credits_required=args.no_credits_required)
                print(f"UPDATED: {path}")
                print("STATUS: draft — this records operator attestations; it is not legal clearance or publication approval.")
                return 0
            print(json.dumps(get_campaign(args.project, args.campaign_id), ensure_ascii=False, indent=2))
            return 0
        except (KeyError, ValueError, OSError) as exc:
            print(f"FAIL: {exc}")
            return 2
    if args.command == "doctor":
        return doctor()
    if args.command == "status":
        return show_status(args.jobs_root, args.limit)
    if args.command == "sessions":
        if args.sessions_action == "audit":
            from scripts.session_audit import audit_sessions
            try:
                report = audit_sessions(args.jobs_root, limit=args.limit)
            except ValueError as exc:
                print(f"BLOCKED: {exc}")
                return 2
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if all(item["status"] not in {"blocked", "unknown_stage"} for item in report["sessions"]) else 2
        if args.sessions_action == "resume-source":
            try:
                return resume_source_session(args)
            except (OSError, ValueError) as exc:
                print(f"BLOCKED: {exc}")
                return 2
    if args.command == "new-session":
        path = create_session_dir(args.root, args.job_id)
        write_manifest(path, stage="created", job_id=args.job_id)
        print(path)
        return 0
    if args.command == "campaign-check":
        passed, problems = check_file(args.campaign)
        if not passed:
            print("RESULT: INCOMPLETE")
            for item in problems:
                print(f"- {item}")
            return 2
        print("RESULT: CAMPAIGN_FIELDS_COMPLETE")
        print("HUMAN REVIEW REQUIRED: verify rights, credits, platform rules and final media.")
        return 0
    if args.command == "download-source":
        if not args.confirm_rights:
            print("BLOCKED: downloading requires explicit --confirm-rights.")
            return 2
        try:
            url = validate_source_url(args.url)
            session = create_session_dir(args.jobs_root, "source-download")
            from urllib.parse import urlsplit
            write_manifest(session, stage="downloading", source_host=urlsplit(url).netloc, rights_confirmed=True)
            output = download_source(url, session, args.ffmpeg_location)
            write_manifest(session, stage="source_ready", source_path=str(output), file_size=output.stat().st_size)
            print(f"SOURCE: {output}")
            print(f"SESSION: {session}")
            return 0
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"FAIL: {exc}")
            return 2
    if args.command == "process-source":
        return run_process_source(args)
    if args.command == "record-live":
        if args.gtavi_dir is None:
            print("INCOMPLETE: set GTAVI_CLAUDECODE_DIR to an external Git checkout for live recording")
            return 2
        return run_live(args)
    if args.command == "analyze-video":
        if not (args.gtavi_dir / "scripts/moments.py").is_file():
            print("INCOMPLETE: vendored moments.py is missing; restore vendor/gtavi-claudecode or pass --gtavi-dir")
            return 2
        if args.max_seconds <= args.min_seconds or args.min_seconds <= 0:
            print("FAIL: max-seconds must be greater than a positive min-seconds value.")
            return 2
        return run_moments(args)
    if args.command == "cut-video":
        if not (args.gtavi_dir / "scripts/cut.py").is_file():
            print("INCOMPLETE: vendored cut.py is missing; restore vendor/gtavi-claudecode or pass --gtavi-dir")
            return 2
        return run_cut(args)
    if args.command == "render":
        if args.mpt_dir is None:
            print("INCOMPLETE: set MONEYPRINTERTURBO_DIR or pass --mpt-dir")
            return 2
        return run_mpt(args)
    if args.command == "upstream-check":
        if args.path is None:
            print("INCOMPLETE: set GTAVI_CLAUDECODE_DIR or pass --path")
            return 2
        if args.apply:
            print("WARNING: applying patches changes the selected local upstream checkout.")
        return verify_patches(args.path.expanduser().resolve(), args.apply)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
