"""Pluggable, free text-to-speech providers for Money-Geta narration.

Every provider runs a local executable with an argument list (never a shell) and writes one WAV/MP3 file.

- ``espeak``: espeak-ng, offline, tiny, robotic voice; works on low-end CPUs.
- ``piper``: Piper neural TTS, offline, CPU-only ONNX voices (~60 MB); recommended quality on 8 GB RAM.
- ``edge``: the ``edge-tts`` CLI; free and keyless but sends text to Microsoft's online speech service.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MAX_TEXT_CHARS = 4000
PROVIDERS = ("espeak", "piper", "edge")
NETWORK_PROVIDERS = {"edge"}


class TTSError(RuntimeError):
    """Raised when speech synthesis cannot produce a valid audio file."""


@dataclass(frozen=True)
class TTSConfig:
    provider: str
    voice: str = ""
    model: str = ""
    executable: str = ""
    allow_network: bool = False
    timeout: int = 300


def _clean_text(text: str) -> str:
    if not isinstance(text, str):
        raise TTSError("Narration text must be a string.")
    cleaned = " ".join(text.replace("\x00", " ").split())
    if not cleaned:
        raise TTSError("Narration text is empty.")
    if len(cleaned) > MAX_TEXT_CHARS:
        raise TTSError(f"Narration text exceeds {MAX_TEXT_CHARS} characters.")
    return cleaned


def _find(name: str, explicit: str = "") -> str:
    candidate = explicit or shutil.which(name)
    if not candidate or not Path(candidate).exists() and not shutil.which(candidate):
        raise TTSError(f"{name} executable not found; install it or pass its path.")
    return candidate


def build_command(config: TTSConfig, text: str, output: Path) -> tuple[list[str], bytes | None]:
    """Return the provider command and optional stdin payload. Text never goes through a shell."""
    text = _clean_text(text)
    if config.provider not in PROVIDERS:
        raise TTSError(f"Unsupported TTS provider: {config.provider}")
    if config.provider in NETWORK_PROVIDERS and not config.allow_network:
        raise TTSError("Edge TTS sends narration text to an online service; pass --allow-network to use it.")
    if config.provider == "espeak":
        exe = _find("espeak-ng", config.executable)
        cmd = [exe, "-w", str(output)]
        if config.voice:
            cmd += ["-v", config.voice]
        # Text goes through stdin: never parsed as options and free of Windows command-line quoting limits.
        return cmd + ["--stdin"], text.encode("utf-8")
    if config.provider == "piper":
        exe = _find("piper", config.executable)
        model = Path(config.model).expanduser()
        if not config.model or not model.is_file() or model.suffix.lower() != ".onnx":
            raise TTSError("Piper needs --tts-model pointing to a local .onnx voice file.")
        return [exe, "--model", str(model), "--output_file", str(output)], text.encode("utf-8")
    exe = _find("edge-tts", config.executable)
    cmd = [exe, "--text", text, "--write-media", str(output)]
    if config.voice:
        cmd += ["--voice", config.voice]
    return cmd, None


def probe_duration(path: Path, *, ffprobe: str | None = None,
                   runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> float:
    exe = ffprobe or shutil.which("ffprobe")
    if not exe:
        raise TTSError("ffprobe not found; install FFmpeg and add it to PATH.")
    result = runner([exe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                    capture_output=True, text=True, timeout=60, check=False)
    try:
        duration = float(json.loads(result.stdout)["format"]["duration"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise TTSError(f"Could not read the duration of {path.name}.") from None
    if not 0 < duration < 3600:
        raise TTSError(f"Synthesized audio {path.name} has an invalid duration.")
    return duration


def synthesize(config: TTSConfig, text: str, output: Path, *,
               runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> Path:
    """Synthesize ``text`` into a new ``output`` file; existing files are never overwritten."""
    output = output.expanduser()
    if output.exists() or output.is_symlink():
        raise TTSError(f"Refusing to overwrite existing audio: {output.name}")
    if output.suffix.lower() not in {".wav", ".mp3"}:
        raise TTSError("TTS output must be .wav or .mp3.")
    output.parent.mkdir(parents=True, exist_ok=True)
    # espeak-ng silently writes nothing for long output paths (fixed-size buffers), which deep Windows project
    # folders hit easily; synthesize into a short temporary path and move the result into place.
    with tempfile.TemporaryDirectory(prefix="mg-tts-") as work:
        staged = Path(work) / ("voice" + output.suffix.lower())
        command, stdin = build_command(config, text, staged)
        try:
            result = runner(command, input=stdin, capture_output=True, timeout=config.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TTSError(f"{config.provider} failed to run: {exc}") from None
        if result.returncode != 0 or not staged.is_file() or staged.stat().st_size < 64:
            stderr = result.stderr.decode("utf-8", "replace") if isinstance(result.stderr, bytes) else str(result.stderr or "")
            raise TTSError(f"{config.provider} did not produce audio: {stderr[-500:]}")
        if output.exists() or output.is_symlink():
            raise TTSError(f"Refusing to overwrite existing audio: {output.name}")
        shutil.move(str(staged), str(output))
    return output
