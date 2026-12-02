from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import perceptual_qc


def test_analyze_parses_black_freeze_silence(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    stderr = """
black_start:1.000 black_end:2.500 black_duration:1.500
freeze_start:3.000 freeze_duration:2.500 freeze_end:5.500
silence_start:0.000
silence_end:4.000 | silence_duration:4.000
"""
    monkeypatch.setattr(perceptual_qc.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stderr=stderr, stdout=""))
    report = perceptual_qc.analyze(media)
    assert report["mode"] == "observational"
    assert report["observations"]["black_segments"] == [{"start": 1.0, "end": 2.5, "duration": 1.5}]
    assert report["observations"]["freeze_segments"] == [{"start": 3.0, "duration": 2.5, "end": 5.5}]
    assert report["observations"]["silence_starts"] == [0.0]
    assert report["observations"]["silence_segments_ended"] == [{"end": 4.0, "duration": 4.0}]


def test_missing_file_rejected(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        perceptual_qc.analyze(tmp_path / "missing.mp4")


def test_ffmpeg_failure_raises(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    monkeypatch.setattr(perceptual_qc.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stderr="bad input", stdout=""))
    with pytest.raises(RuntimeError, match="exit code 1"):
        perceptual_qc.analyze(media)


def test_threshold_validation(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    with pytest.raises(ValueError, match="Thresholds"):
        perceptual_qc.analyze(media, freeze_min=-1)


import shutil as _shutil
import subprocess as _subprocess

import pytest as _pytest


@_pytest.mark.skipif(not _shutil.which("ffmpeg"), reason="FFmpeg is required")
def test_real_ffmpeg_accepts_filters_and_reports_black_and_silence(tmp_path):
    """Regression: an invalid blackdetect option made every real FFmpeg run fail (exit 8)."""
    from scripts.perceptual_qc import analyze
    clip = tmp_path / "black-silent.mp4"
    _subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                     "-f", "lavfi", "-i", "color=c=black:s=160x90:r=24:d=3",
                     "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "3",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip)], check=True, timeout=60)
    report = analyze(clip, black_min=1.0, freeze_min=2.0, silence_min=1.0)
    assert report["observations"]["black_segments"], report
    assert report["observations"]["silence_starts"], report
