#!/usr/bin/env python3
"""
Download a famous funny short video (10-60 seconds) and convert it into a
vertical 9:16 animated Instagram Reel.

Catalog automation (--auto-next): renders the next unrendered clip from
data/clips.json, records completed/failed clips in data/state.json, and
writes a ready-to-post caption.txt next to the MP4. Scheduled GitHub Actions
runs use this mode daily, so each run produces a new famous funny video.

Engines:
- code (zero API key required):
    Real frame-by-frame Python/OpenCV/NumPy cartoon animation pipeline.
    Transforms every frame with edge-preserving cel shading, color quantization,
    adaptive ink outlines, saturation pop, vertical 9:16 blurred-canvas framing,
    and subtle punchline zoom synced to audio peaks while keeping original audio.
- gemini (when GEMINI_API_KEY is set):
    Uses Gemini Omni 1.2 Flash (gemini-omni-1.2-flash) via google-genai SDK.
    Automatically splits 16-60s videos into <=15s chunks, animates each chunk,
    and stitches them seamlessly back into a single 10-60s MP4 Reel.
- auto (default):
    Uses 'gemini' if GEMINI_API_KEY is set, otherwise 'code'.
"""

from __future__ import annotations

import argparse
import json
import math
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"
DEFAULT_CATALOG = REPO_ROOT / "data" / "clips.json"
DEFAULT_STATE = REPO_ROOT / "data" / "state.json"
DEFAULT_MODEL = "gemini-omni-1.2-flash"

MIN_REEL_SECONDS = 10
MAX_REEL_SECONDS = 60
OMNI_MAX_CHUNK_SECONDS = 15
DEFAULT_LONG_CLIP_TRIM_SECONDS = 30
DURATION_TOLERANCE_SECONDS = 0.5

DEFAULT_CLIP_NAME = "wait_a_minute_who_are_you"
DEFAULT_SOURCE_CANDIDATES: list[dict[str, str]] = [
    {
        "label": "Kazoo Kid - Wait a Minute (30s YouTube clip)",
        "url": "https://www.youtube.com/watch?v=ChpmKkWBb4w",
        "start_time": "0",
    },
    {
        "label": "Wait A Minute, Who Are You Meme (YouTube)",
        "url": "https://www.youtube.com/watch?v=cw9FIeHbdB8",
        "start_time": "0",
    },
    {
        "label": "MEME WAIT A MINUTE, WHO ARE YOU ORIGINAL (YouTube)",
        "url": "https://www.youtube.com/watch?v=KVscKE1nfAI",
        "start_time": "0",
    },
    {
        "label": "You On Kazoo (Internet Archive mirror)",
        "url": "https://archive.org/details/youtube-B1tL6rFsyAQ",
        "start_time": "0",
        "find_phrase": "wait a minute",
    },
]

STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "anime": {
        "label": "Cel-Shaded Anime",
        "gemini_prompt": (
            "Redraw this video as a clean 2D cartoon (toon) animation: flat cel colors, "
            "bold clean ink outlines, simple readable shapes, like a modern animated meme. "
            "Every character and object must look hand-drawn, not like a photo filter. "
            "Keep the exact comedic timing, framing, movements, and original audio the same."
        ),
        "code": {
            "bilateral_passes": 3,
            "bilateral_d": 7,
            "bilateral_sigma": 75,
            "color_levels": 7,
            "edge_block": 15,
            "edge_c": 12,
            "palette_colors": 14,
            "edge_thick": 1,
            "saturation": 1.38,
            "contrast": 1.10,
            "brightness": 8,
            "fps": 24,
            "comic_border": False,
            "warm_tint": False,
            "grain": 0.0,
            "jitter": 0,
        },
    },
    "comic": {
        "label": "Bold Comic Book",
        "gemini_prompt": (
            "Redraw this video as a bold 2D cartoon (toon) animation with thick black ink "
            "outlines and flat pop-art colors, like an animated meme. Every character and "
            "object must look hand-drawn, not like a photo filter. "
            "Keep the exact comedic timing, movements, and original audio the same."
        ),
        "code": {
            "bilateral_passes": 3,
            "bilateral_d": 9,
            "bilateral_sigma": 90,
            "color_levels": 5,
            "edge_block": 15,
            "edge_c": 12,
            "palette_colors": 11,
            "edge_thick": 2,
            "saturation": 1.55,
            "contrast": 1.18,
            "brightness": 6,
            "fps": 24,
            "comic_border": False,
            "warm_tint": False,
            "grain": 0.0,
            "jitter": 0,
        },
    },
    "3d": {
        "label": "Soft 3D Cartoon",
        "gemini_prompt": (
            "Transform this video into a polished 3D animated comedy movie with expressive "
            "stylized cartoon characters, smooth shading, and cinematic lighting. "
            "Keep the exact comedic timing, lip movements, and original audio the same."
        ),
        "code": {
            "bilateral_passes": 4,
            "bilateral_d": 9,
            "bilateral_sigma": 85,
            "color_levels": 12,
            "edge_block": 15,
            "edge_c": 14,
            "palette_colors": 20,
            "edge_thick": 0,
            "saturation": 1.25,
            "contrast": 1.08,
            "brightness": 10,
            "fps": 24,
            "comic_border": False,
            "warm_tint": True,
            "grain": 0.0,
            "jitter": 0,
        },
    },
    "claymation": {
        "label": "Stop-Motion Claymation",
        "gemini_prompt": (
            "Transform this video into tactile stop-motion claymation with handmade clay "
            "textures, miniature set lighting, and charming 12fps motion. "
            "Keep the exact comedic timing, lip movements, and original audio the same."
        ),
        "code": {
            "bilateral_passes": 3,
            "bilateral_d": 9,
            "bilateral_sigma": 95,
            "color_levels": 6,
            "edge_block": 15,
            "edge_c": 12,
            "palette_colors": 14,
            "edge_thick": 1,
            "saturation": 1.22,
            "contrast": 1.12,
            "brightness": 5,
            "fps": 12,
            "comic_border": False,
            "warm_tint": True,
            "grain": 6.0,
            "jitter": 2,
        },
    },
}

RESOLUTION_DIMS = {
    "360p": {"9:16": (360, 640), "16:9": (640, 360)},
    "720p": {"9:16": (720, 1280), "16:9": (1280, 720)},
    "1080p": {"9:16": (1080, 1920), "16:9": (1920, 1080)},
    "4k": {"9:16": (2160, 3840), "16:9": (3840, 2160)},
}


def get_api_key() -> str | None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    return key or None


def strip_query_params(url: str | None) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.urlunparse(parsed._replace(query=""))


def sanitize_error(err: Any) -> str:
    text = str(err or "")
    key = get_api_key()
    if key and len(key) >= 8:
        text = text.replace(key, "[REDACTED_KEY]")
    text = re.sub(r"AIza[0-9A-Za-z_\-]{30,}", "[REDACTED_KEY]", text)
    text = re.sub(r"AQ\.[0-9A-Za-z_\-]{20,}", "[REDACTED_KEY]", text)
    text = re.sub(r"ya29\.[0-9A-Za-z_\-]+", "[REDACTED_TOKEN]", text)
    text = re.sub(r"Bearer\s+[A-Za-z0-9_\-\.]+", "Bearer [REDACTED_TOKEN]", text, flags=re.IGNORECASE)
    text = re.sub(
        r"([?&](?:key|api_key|apiKey|access_token|auth|signature)=)[^&\s\"'<>()]+",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(r"\s+", " ", text).strip()
    return text[:497] + "..." if len(text) > 500 else text


def require_binary(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Required binary '{name}' not found in PATH.")
    return path


def detect_mime_type(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
    }
    if ext in mapping:
        return mapping[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def selected_styles(style_arg: str) -> list[str]:
    if style_arg == "both":
        return ["anime", "comic"]
    if style_arg not in STYLE_PRESETS:
        raise ValueError(f"Unknown style '{style_arg}'. Choose from: {', '.join(STYLE_PRESETS)}, both")
    return [style_arg]


def parse_start_seconds(value: str) -> float:
    raw = str(value).strip()
    if not raw:
        return 0.0
    if ":" in raw:
        parts = [float(p) for p in raw.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        raise ValueError(f"Invalid timestamp '{value}'. Use seconds, MM:SS, or HH:MM:SS.")
    return max(0.0, float(raw))


def probe_video_info(video_path: Path) -> dict[str, Any]:
    ffprobe = require_binary("ffprobe")
    cmd = [
        ffprobe, "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {video_path}: {sanitize_error(proc.stderr)}")
    data = json.loads(proc.stdout)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    duration = float(fmt.get("duration") or v_stream.get("duration") or 0.0)
    return {
        "duration": duration,
        "width": int(v_stream.get("width") or 0),
        "height": int(v_stream.get("height") or 0),
        "has_audio": has_audio,
    }


def validate_reel_duration(duration: float, label: str) -> None:
    if duration < MIN_REEL_SECONDS - DURATION_TOLERANCE_SECONDS:
        raise ValueError(
            f"{label} duration ({duration:.2f}s) is shorter than the minimum {MIN_REEL_SECONDS}s Reel requirement."
        )
    if duration > MAX_REEL_SECONDS + DURATION_TOLERANCE_SECONDS:
        raise ValueError(
            f"{label} duration ({duration:.2f}s) exceeds the maximum {MAX_REEL_SECONDS}s Reel requirement."
        )


def download_from_archive_org(item_url: str, dest_dir: Path) -> Path:
    """Fallback direct download from Internet Archive metadata API."""
    match = re.search(r"archive\.org/details/([^/?#]+)", item_url)
    if not match:
        raise RuntimeError(f"Not an archive.org/details/ URL: {item_url}")
    identifier = match.group(1)
    meta_url = f"https://archive.org/metadata/{urllib.parse.quote(identifier)}"
    req = urllib.request.Request(meta_url, headers={"User-Agent": "animated-reels-bot/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        meta = json.loads(resp.read().decode("utf-8"))

    files = meta.get("files", [])
    preferred = [
        f for f in files
        if str(f.get("name", "")).lower().endswith((".mp4", ".webm", ".mkv"))
    ]
    # Prefer mp4, then webm, then mkv; pick smallest playable non-sample video if multiple
    preferred.sort(
        key=lambda f: (
            0 if f["name"].lower().endswith(".mp4") else (1 if f["name"].lower().endswith(".webm") else 2),
            int(f.get("size") or 999_999_999),
        )
    )
    if not preferred:
        raise RuntimeError(f"No downloadable video file found in Archive.org item '{identifier}'.")

    chosen = preferred[0]["name"]
    dl_url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(chosen)}"
    out_path = dest_dir / f"source_archive{Path(chosen).suffix.lower()}"
    print(f"Downloading Archive.org file directly: {dl_url}")
    dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "animated-reels-bot/1.0"})
    with urllib.request.urlopen(dl_req, timeout=180) as resp, open(out_path, "wb") as out_f:
        shutil.copyfileobj(resp, out_f)
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError("Archive.org download produced an empty file.")
    return out_path


def download_via_ytdlp(url: str, dest_dir: Path) -> Path:
    yt_dlp = require_binary("yt-dlp")
    dest_dir.mkdir(parents=True, exist_ok=True)

    # YouTube frequently bot-checks datacenter IPs (GitHub Actions runners):
    # "Sign in to confirm you're not a bot". No single flag reliably clears it,
    # so try several player clients in turn, use a cookies file when the
    # workflow provides one (YOUTUBE_COOKIES_FILE secret), and let the
    # bgutil PO-token provider plugin help when it is installed/running.
    # Catalog entries also list archive.org mirrors first where one exists,
    # which avoids YouTube entirely for those clips.
    cookies_file = os.environ.get("YOUTUBE_COOKIES_FILE", "").strip()
    attempts: list[list[str]] = [
        [],
        ["--extractor-args", "youtube:player_client=tv,ios"],
        ["--extractor-args", "youtube:player_client=android_vr,web"],
        ["--extractor-args", "youtube:player_client=mweb"],
    ]
    errors: list[str] = []
    for attempt_no, extra_args in enumerate(attempts, start=1):
        for old in dest_dir.glob("source_raw.*"):
            old.unlink(missing_ok=True)
        out_template = str(dest_dir / "source_raw.%(ext)s")
        cmd = [
            yt_dlp,
            "--no-playlist",
            "--no-warnings",
            "--sleep-requests", "1",
            "--retries", "3",
            "--merge-output-format", "mp4",
            "-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b[height<=720]/b",
            "-o", out_template,
        ]
        if cookies_file and Path(cookies_file).is_file():
            cmd.extend(["--cookies", cookies_file])
        cmd.extend(extra_args)
        cmd.append(url)
        print(f"Trying yt-dlp (attempt {attempt_no}/{len(attempts)}): {strip_query_params(url)}")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        except subprocess.TimeoutExpired:
            errors.append(f"attempt {attempt_no}: timed out")
            continue
        if proc.returncode == 0:
            candidates = sorted(dest_dir.glob("source_raw.*"), key=lambda p: p.stat().st_mtime, reverse=True)
            candidates = [c for c in candidates if not c.name.endswith(".part")]
            if candidates:
                return candidates[0]
            errors.append(f"attempt {attempt_no}: finished without writing a video file")
        else:
            errors.append(f"attempt {attempt_no}: {sanitize_error(proc.stderr or proc.stdout)}")
            print(f"  yt-dlp attempt {attempt_no} failed: {errors[-1][:200]}", file=sys.stderr)
    raise RuntimeError("yt-dlp failed: " + " | ".join(errors))


def fetch_source_video(
    source_url: str,
    source_file: str,
    dest_dir: Path,
    default_start_time: str,
    candidates: list[dict[str, str]] | None = None,
) -> tuple[Path, dict[str, str]]:
    dest_dir.mkdir(parents=True, exist_ok=True)

    if source_file:
        path = Path(source_file)
        if not path.is_file():
            raise FileNotFoundError(f"Source file not found: {source_file}")
        return path, {"label": path.name, "url": str(path), "start_time": default_start_time}

    if candidates is None:
        candidates = (
            [{"label": "Custom URL", "url": source_url, "start_time": default_start_time}]
            if source_url.strip()
            else DEFAULT_SOURCE_CANDIDATES
        )

    errors: list[str] = []
    for candidate in candidates:
        url = candidate["url"]
        try:
            if "archive.org/details/" in url:
                # Direct archive.org download first: no bot checks, unlike YouTube.
                try:
                    raw = download_from_archive_org(url, dest_dir)
                except Exception:
                    raw = download_via_ytdlp(url, dest_dir)
            else:
                raw = download_via_ytdlp(url, dest_dir)
            return raw, {
                "label": candidate["label"],
                "url": url,
                "start_time": candidate.get("start_time", default_start_time),
                "find_phrase": candidate.get("find_phrase", ""),
            }
        except Exception as exc:
            msg = f"{candidate['label']} -> {sanitize_error(exc)}"
            print(f"Source attempt failed: {msg}", file=sys.stderr)
            errors.append(msg)

    raise RuntimeError(
        "Failed to download source video from all candidates: " + " | ".join(errors)
    )


def find_phrase_timestamp(
    video_path: Path,
    phrase: str,
    work_dir: Path,
    max_scan_seconds: float = 480.0,
    lead_in_seconds: float = 4.0,
) -> float | None:
    """Locate a spoken meme quote in a long video using faster-whisper (tiny.en)."""
    phrase_clean = re.sub(r"[^a-z0-9 ]+", "", phrase.lower()).strip()
    if not phrase_clean:
        return None
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("faster-whisper not installed; skipping phrase timestamp lookup.", file=sys.stderr)
        return None

    ffmpeg = require_binary("ffmpeg")
    work_dir.mkdir(parents=True, exist_ok=True)
    scan_wav = work_dir / "phrase_scan.wav"
    cmd = [
        ffmpeg, "-y",
        "-i", str(video_path),
        "-t", f"{max_scan_seconds:.1f}",
        "-vn", "-ac", "1", "-ar", "16000",
        str(scan_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not scan_wav.exists():
        print(f"Could not extract audio for phrase scan: {sanitize_error(proc.stderr)}", file=sys.stderr)
        return None

    try:
        import numpy as np

        with wave.open(str(scan_wav), "rb") as wf:
            pcm = wf.readframes(wf.getnframes())
        audio_f32 = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0

        print(f"Scanning first {int(max_scan_seconds)}s for phrase '{phrase}' via faster-whisper...")
        model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(audio_f32, beam_size=1, word_timestamps=True)
        matches: list[tuple[float, str]] = []
        secondary: list[tuple[float, str]] = []
        for seg in segments:
            text_raw = (seg.text or "").strip()
            text_norm = re.sub(r"[^a-z0-9 ]+", "", text_raw.lower())
            if phrase_clean in text_norm:
                print(f"  [MATCH] {seg.start:.2f}s-{seg.end:.2f}s: {text_raw}")
                hit_t = seg.start
                if seg.words:
                    for w in seg.words:
                        wn = re.sub(r"[^a-z0-9]+", "", (w.word or "").lower())
                        if wn == phrase_clean.split()[0]:
                            hit_t = w.start
                            break
                matches.append((hit_t, text_raw))
                break
            elif "who are you" in text_norm or "wait" in text_norm:
                print(f"  [NEAR]  {seg.start:.2f}s-{seg.end:.2f}s: {text_raw}")
                secondary.append((seg.start, text_raw))
        chosen = matches[0] if matches else (
            next((m for m in secondary if "who are you" in m[1].lower()), None)
        )
        if chosen:
            start_at = max(0.0, chosen[0] - lead_in_seconds)
            print(f"Selected start_time={start_at:.2f}s (quote at {chosen[0]:.2f}s: '{chosen[1]}')")
            return start_at
        print(f"Phrase '{phrase}' not found in first {int(max_scan_seconds)}s.")
        return None
    finally:
        scan_wav.unlink(missing_ok=True)


def prepare_source_clip(
    input_video: Path,
    output_video: Path,
    start_time: str,
    requested_duration: int,
    keep_audio: bool,
    strict_source_duration: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Trim and normalize source clip, strictly enforcing the 10-60s Reel range."""
    ffmpeg = require_binary("ffmpeg")
    info = probe_video_info(input_video)
    src_dur = info["duration"]
    print(f"Downloaded source video: {info['width']}x{info['height']}, {src_dur:.2f}s, audio={info['has_audio']}")

    if src_dur < MIN_REEL_SECONDS - DURATION_TOLERANCE_SECONDS:
        raise ValueError(
            f"Original video is only {src_dur:.2f}s — must be at least {MIN_REEL_SECONDS}s."
        )
    if strict_source_duration and src_dur > MAX_REEL_SECONDS + DURATION_TOLERANCE_SECONDS:
        raise ValueError(
            f"Original video is {src_dur:.2f}s — catalog clips must be "
            f"{MIN_REEL_SECONDS}-{MAX_REEL_SECONDS}s before trimming."
        )

    start_sec = parse_start_seconds(start_time)
    if start_sec >= src_dur - MIN_REEL_SECONDS:
        print(
            f"Requested start_time ({start_sec:.1f}s) leaves <{MIN_REEL_SECONDS}s; resetting start_time=0s."
        )
        start_sec = 0.0

    available = max(0.0, src_dur - start_sec)
    if requested_duration <= 0:
        # Auto mode: keep full clip if already 10-60s, otherwise trim to 30s default
        target_dur = available if available <= MAX_REEL_SECONDS else float(DEFAULT_LONG_CLIP_TRIM_SECONDS)
    else:
        target_dur = min(float(requested_duration), available)

    target_dur = max(float(MIN_REEL_SECONDS), min(float(MAX_REEL_SECONDS), target_dur))
    if target_dur > available + DURATION_TOLERANCE_SECONDS:
        target_dur = available
    validate_reel_duration(target_dur, "Prepared source clip")

    output_video.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y",
        "-ss", f"{start_sec:.3f}",
        "-i", str(input_video),
        "-t", f"{target_dur:.3f}",
        "-vf", "scale='min(720,iw)':'min(720,ih)':force_original_aspect_ratio=decrease,pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-r", "24",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "21",
        "-pix_fmt", "yuv420p",
    ]
    if keep_audio and info["has_audio"]:
        cmd.extend(["-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(output_video)])

    print(f"Trimming source clip: start={start_sec:.2f}s duration={target_dur:.2f}s keep_audio={keep_audio}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg trim failed: {sanitize_error(proc.stderr)}")

    trimmed_info = probe_video_info(output_video)
    validate_reel_duration(trimmed_info["duration"], "Trimmed source clip")
    return output_video, trimmed_info


def compute_audio_envelope(video_path: Path, fps: float, total_frames: int, work_dir: Path) -> list[float]:
    """Compute a normalized per-frame audio energy curve (0..1) for punchline zoom accents."""
    import numpy as np

    ffmpeg = require_binary("ffmpeg")
    wav_path = work_dir / "audio_env.wav"
    cmd = [
        ffmpeg, "-y", "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "8000",
        str(wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not wav_path.exists():
        return [0.0] * max(1, total_frames)

    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            return [0.0] * max(1, total_frames)

        win = max(1, int(sr / max(1.0, fps)))
        env = []
        for idx in range(max(1, total_frames)):
            s0 = idx * win
            s1 = min(samples.size, s0 + win)
            if s0 >= samples.size:
                env.append(0.0)
            else:
                rms = float(np.sqrt(np.mean(samples[s0:s1] ** 2)))
                env.append(rms)
        peak = max(env) or 1.0
        # Smooth and keep only strong punchline peaks
        norm = [min(1.0, v / peak) for v in env]
        smoothed: list[float] = []
        prev = 0.0
        for v in norm:
            cur = 0.65 * prev + 0.35 * v
            smoothed.append(cur)
            prev = cur
        return smoothed
    finally:
        wav_path.unlink(missing_ok=True)


def compute_toon_palette(frames: Any, colors: int) -> Any:
    """One fixed flat-color palette per clip, so colors do not flicker frame to frame.

    Sampled from several frames across the clip (a single first frame is often
    a fade or an unrepresentative shot and washes the whole palette out).
    """
    import cv2
    import numpy as np

    if not isinstance(frames, (list, tuple)):
        frames = [frames]
    samples = []
    for frame_bgr in frames:
        small = cv2.resize(frame_bgr, (160, max(2, int(160 * frame_bgr.shape[0] / frame_bgr.shape[1]))),
                           interpolation=cv2.INTER_AREA)
        if hasattr(cv2, "edgePreservingFilter"):
            small = cv2.edgePreservingFilter(small, flags=1, sigma_s=60, sigma_r=0.45)
        samples.append(small.reshape(-1, 3).astype(np.float32))
    data = np.vstack(samples)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 16, 1.0)
    _, _, centers = cv2.kmeans(data, max(6, colors), None, criteria, 1, cv2.KMEANS_PP_CENTERS)
    # Boost palette saturation so toon colors stay vivid after quantization
    centers_u8 = centers.clip(0, 255).astype(np.uint8).reshape(1, -1, 3)
    hsv = cv2.cvtColor(centers_u8, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.45, 0, 255)
    vivid = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR).reshape(-1, 3)
    return vivid.astype(np.float32)


_PALETTE_LUT_CACHE: dict[int, Any] = {}


def _palette_lut(palette: Any) -> Any:
    """32^3-bin lookup table mapping any BGR color to its nearest palette color."""
    import numpy as np

    key = id(palette)
    lut = _PALETTE_LUT_CACHE.get(key)
    if lut is not None:
        return lut
    centers = (np.arange(32, dtype=np.float32) * 8 + 4)
    bb, gg, rr = np.meshgrid(centers, centers, centers, indexing="ij")
    bins = np.stack([bb, gg, rr], axis=-1).reshape(-1, 3)
    dists = ((bins[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)
    labels = np.argmin(dists, axis=1)
    lut = palette[labels].clip(0, 255).astype(np.uint8)
    _PALETTE_LUT_CACHE.clear()
    _PALETTE_LUT_CACHE[key] = lut
    return lut


def stylize_frame(frame_bgr: Any, cfg: dict[str, Any], rng: Any, palette: Any = None) -> Any:
    """Toonify one frame: flat cel colors from a fixed palette + clean ink outlines.

    This is a proper cartoon look (flat color regions, dark outlines), not a
    posterize filter: edge-preserving smoothing kills source noise/speckle,
    every pixel snaps to the clip's fixed palette, and outlines come from a
    cleaned edge map so faces and subjects stay readable.
    """
    import cv2
    import numpy as np

    h, w = frame_bgr.shape[:2]

    # 1. Edge-preserving smoothing (keeps subject edges, removes video noise)
    work = frame_bgr
    if hasattr(cv2, "edgePreservingFilter"):
        for _ in range(2):
            work = cv2.edgePreservingFilter(work, flags=1, sigma_s=60, sigma_r=0.45)
    else:
        for _ in range(cfg["bilateral_passes"]):
            work = cv2.bilateralFilter(work, d=cfg["bilateral_d"],
                                       sigmaColor=cfg["bilateral_sigma"],
                                       sigmaSpace=cfg["bilateral_sigma"])
    work = cv2.medianBlur(work, 5)

    # 2. Snap to the clip's flat toon palette (nearest color per pixel)
    if palette is None:
        palette = compute_toon_palette(frame_bgr, int(cfg.get("palette_colors", 14)))
    # Nearest palette color via a cached 32^3 color-bin lookup table:
    # exact per-pixel distance search is far too slow in CI.
    lut = _palette_lut(palette)
    bins = (work >> 3).astype(np.int32)
    idx = (bins[:, :, 0] << 10) | (bins[:, :, 1] << 5) | bins[:, :, 2]
    painted = lut[idx]

    # 3. Saturation / contrast pop so the toon colors read on a phone screen
    hsv = cv2.cvtColor(painted, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * cfg["saturation"], 0, 255)
    hsv[:, :, 2] = np.clip(hsv[:, :, 2] * cfg["contrast"] + cfg["brightness"], 0, 255)
    colored = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)

    # 4. Clean ink outlines: strong edges only, speckle removed morphologically
    gray = cv2.medianBlur(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY), 7)
    edges = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY,
        cfg["edge_block"], cfg["edge_c"],
    )
    edges = cv2.morphologyEx(edges, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    if cfg["edge_thick"] > 1:
        edges = cv2.erode(edges, np.ones((2, 2), np.uint8), iterations=cfg["edge_thick"] - 1)
    if cfg["edge_thick"] == 0:
        edge_mask = cv2.cvtColor(edges, cv2.COLOR_GRAY2BGR).astype(np.float32) / 255.0
        colored = (colored.astype(np.float32) * (0.80 + 0.20 * edge_mask)).astype(np.uint8)
    else:
        ink_color = np.array([30, 25, 30], dtype=np.float32)
        mask = (edges < 128).astype(np.float32)[:, :, None]
        colored = (colored.astype(np.float32) * (1.0 - 0.82 * mask) + ink_color * (0.82 * mask)).astype(np.uint8)

    grain = float(cfg.get("grain") or 0.0)
    if grain > 0.0:
        noise = rng.normal(0.0, grain, (h, w, 1)).astype(np.float32)
        colored = np.clip(colored.astype(np.float32) + noise, 0, 255).astype(np.uint8)

    if cfg.get("comic_border"):
        cv2.rectangle(colored, (4, 4), (w - 5, h - 5), (20, 20, 24), thickness=8)

    return colored


def compose_vertical_reel_frame(
    fg_bgr: Any,
    out_w: int,
    out_h: int,
    zoom: float,
    jitter_x: int,
    jitter_y: int,
    label_text: str,
) -> Any:
    """Vertical 9:16 meme-reel layout: hook badge, full-width toon panel, blurred toon backdrop.

    Most source clips are landscape and low-res, so a full-bleed center crop
    would upscale a tiny slice and pixelate. A full-width panel keeps the
    whole joke in frame and the subject sharp; the backdrop is the same toon
    frame blurred and darkened so the reel still fills the screen.
    """
    import cv2
    import numpy as np

    h, w = fg_bgr.shape[:2]

    # Blurred backdrop via a tiny downscale (fast) instead of a huge blur kernel
    tiny_w, tiny_h = max(2, out_w // 6), max(2, out_h // 6)
    bg_scale = max(tiny_w / w, tiny_h / h)
    bg = cv2.resize(fg_bgr, (max(tiny_w, int(round(w * bg_scale))),
                             max(tiny_h, int(round(h * bg_scale)))), interpolation=cv2.INTER_AREA)
    x0 = (bg.shape[1] - tiny_w) // 2
    y0 = (bg.shape[0] - tiny_h) // 2
    canvas = cv2.resize(bg[y0:y0 + tiny_h, x0:x0 + tiny_w], (out_w, out_h),
                        interpolation=cv2.INTER_LINEAR)
    canvas = (canvas.astype(np.float32) * 0.45).astype(np.uint8)

    # Full-width toon panel with a slight punch-in zoom on audio peaks
    panel_w = int(round(out_w * zoom))
    panel_h = int(round(panel_w * h / w))
    if panel_h > int(out_h * 0.78):
        panel_h = int(out_h * 0.78)
        panel_w = int(round(panel_h * w / h))
    panel = cv2.resize(fg_bgr, (panel_w, panel_h), interpolation=cv2.INTER_CUBIC)
    cx = (out_w - panel_w) // 2 + jitter_x
    cy = int(out_h * 0.30) + jitter_y
    src_x0, src_y0 = max(0, -cx), max(0, -cy)
    dst_x0, dst_y0 = max(0, cx), max(0, cy)
    copy_w = min(panel_w - src_x0, out_w - dst_x0)
    copy_h = min(panel_h - src_y0, out_h - dst_y0)
    if copy_w > 0 and copy_h > 0:
        canvas[dst_y0:dst_y0 + copy_h, dst_x0:dst_x0 + copy_w] = panel[
            src_y0:src_y0 + copy_h, src_x0:src_x0 + copy_w
        ]
        cv2.rectangle(canvas, (dst_x0, dst_y0), (dst_x0 + copy_w - 1, dst_y0 + copy_h - 1),
                      (245, 245, 245), thickness=3)

    # Hook badge, top safe zone (below Instagram's header overlay)
    badge_y = int(out_h * 0.10)
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = max(0.6, out_w / 900.0)
    thickness = max(2, int(round(out_w / 330.0)))
    (tw, th), _ = cv2.getTextSize(label_text, font, font_scale, thickness)
    bx = (out_w - tw) // 2
    pad_x, pad_y = 20, 12
    cv2.rectangle(canvas, (bx - pad_x, badge_y - th - pad_y), (bx + tw + pad_x, badge_y + pad_y),
                  (18, 18, 22), thickness=-1)
    cv2.rectangle(canvas, (bx - pad_x, badge_y - th - pad_y), (bx + tw + pad_x, badge_y + pad_y),
                  (255, 214, 70), thickness=2)
    cv2.putText(canvas, label_text, (bx, badge_y), font, font_scale, (255, 255, 255), thickness, cv2.LINE_AA)

    return canvas


def animate_video_in_code(
    source_video: Path,
    output_mp4: Path,
    style: str,
    aspect_ratio: str,
    resolution: str,
    keep_audio: bool,
    caption_text: str,
) -> Path:
    """Animate every frame of source_video in code using OpenCV + NumPy + ffmpeg."""
    import cv2
    import numpy as np

    cfg = STYLE_PRESETS[style]["code"]
    out_w, out_h = RESOLUTION_DIMS.get(resolution, RESOLUTION_DIMS["720p"]).get(aspect_ratio, (720, 1280))
    # Cap code engine at 1080p for reasonable CI runtime
    if out_w > 1080 and aspect_ratio == "9:16":
        out_w, out_h = 1080, 1920
    elif out_w > 1920 and aspect_ratio == "16:9":
        out_w, out_h = 1920, 1080

    target_fps = int(cfg["fps"])
    info = probe_video_info(source_video)
    duration = info["duration"]
    validate_reel_duration(duration, "Source video for code animation")

    work_dir = output_mp4.parent / f"temp_code_{style}"
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_mp4 = work_dir / "video_only.mp4"

    cap = cv2.VideoCapture(str(source_video))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV could not open source video: {source_video}")

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    total_src_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or round(duration * src_fps))
    audio_env = compute_audio_envelope(source_video, src_fps, total_src_frames, work_dir)
    rng = np.random.default_rng(42)

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(raw_mp4), fourcc, float(target_fps), (out_w, out_h))
    if not writer.isOpened():
        cap.release()
        raise RuntimeError("OpenCV VideoWriter failed to initialize.")

    print(
        f"Code-animating '{style}' ({STYLE_PRESETS[style]['label']}): "
        f"{duration:.2f}s -> {out_w}x{out_h} @ {target_fps}fps..."
    )

    label_text = caption_text.strip() or f"{STYLE_PRESETS[style]['label'].upper()} EDITION"
    # Fixed flat-color palette sampled across the clip (no per-frame flicker,
    # no washed-out palette from an unrepresentative first frame)
    palette_frames = []
    for frac in (0.15, 0.4, 0.65, 0.9):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_src_frames * frac))
        ok_f, sample = cap.read()
        if ok_f:
            palette_frames.append(sample)
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    palette = compute_toon_palette(palette_frames, int(cfg.get("palette_colors", 14))) if palette_frames else None
    frame_step = max(1.0, src_fps / float(target_fps))
    next_emit = 0.0
    src_idx = 0
    written = 0
    last_styled = None

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if src_idx + 1e-6 >= next_emit:
                # Stylize at a consistent 720px width: upscaling low-res sources
                # first keeps ink outlines thin instead of chunky blocks
                fh, fw = frame.shape[:2]
                work_w = 600
                if fw != work_w:
                    interp = cv2.INTER_CUBIC if fw < work_w else cv2.INTER_AREA
                    frame_small = cv2.resize(frame, (work_w, max(2, int(round(fh * work_w / fw)))),
                                             interpolation=interp)
                else:
                    frame_small = frame

                styled = stylize_frame(frame_small, cfg, rng, palette=palette)
                energy = audio_env[min(src_idx, len(audio_env) - 1)] if audio_env else 0.0
                # Punch in slightly on energetic voice/punchline moments
                zoom = 1.0 + max(0.0, energy - 0.55) * 0.22
                jit = int(cfg.get("jitter") or 0)
                jx = int(rng.integers(-jit, jit + 1)) if jit > 0 else 0
                jy = int(rng.integers(-jit, jit + 1)) if jit > 0 else 0

                if aspect_ratio == "9:16":
                    reel_frame = compose_vertical_reel_frame(styled, out_w, out_h, zoom, jx, jy, label_text)
                else:
                    reel_frame = cv2.resize(styled, (out_w, out_h), interpolation=cv2.INTER_CUBIC)

                writer.write(reel_frame)
                last_styled = reel_frame
                written += 1
                next_emit += frame_step
            src_idx += 1

        # Pad slightly if rounding trimmed a frame shy of target duration
        min_expected = int(math.floor(duration * target_fps))
        while last_styled is not None and written < min_expected:
            writer.write(last_styled)
            written += 1
    finally:
        cap.release()
        writer.release()

    if written == 0:
        raise RuntimeError("No frames were rendered during code animation.")

    # Mux back into H.264 MP4 with original funny audio synced 1:1
    ffmpeg = require_binary("ffmpeg")
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-i", str(raw_mp4)]
    if keep_audio and info["has_audio"]:
        cmd.extend(["-i", str(source_video), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.extend(["-map", "0:v:0", "-an"])
    cmd.extend([
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-shortest",
        "-movflags", "+faststart",
        str(output_mp4),
    ])
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg mux failed: {sanitize_error(proc.stderr)}")

    shutil.rmtree(work_dir, ignore_errors=True)
    out_info = probe_video_info(output_mp4)
    validate_reel_duration(out_info["duration"], f"Animated output ({style})")
    print(f"Saved code-animated Reel: {output_mp4} ({out_info['duration']:.2f}s, {output_mp4.stat().st_size} bytes)")
    return output_mp4


ANIMEGAN_WEIGHTS = {
    # Scene/meme clips: Paprika style is trained on scenery + characters.
    "paprika": "https://github.com/bryandlee/animegan2-pytorch/raw/main/weights/paprika.pt",
    # Face close-ups: FacePortrait v2 is trained on 512x512 faces.
    "face_paint_512_v2": "https://github.com/bryandlee/animegan2-pytorch/raw/main/weights/face_paint_512_v2.pt",
    "celeba_distill": "https://github.com/bryandlee/animegan2-pytorch/raw/main/weights/celeba_distill.pt",
}


def animegan_weights_for_clip(clip: dict[str, Any] | None, requested: str = "auto") -> str:
    """Pick AnimeGANv2 weights: explicit request > catalog field > clip kind."""
    if requested and requested != "auto":
        if requested not in ANIMEGAN_WEIGHTS:
            raise ValueError(f"Unknown AnimeGAN weights: {requested}")
        return requested
    clip = clip or {}
    named = str(clip.get("animegan_weights") or "")
    if named in ANIMEGAN_WEIGHTS:
        return named
    if clip.get("kind") == "expression":
        return "face_paint_512_v2"
    return "paprika"


def ensure_animegan_weights(name: str) -> Path:
    """Download pretrained AnimeGANv2 weights from bryandlee/animegan2-pytorch."""
    import urllib.request

    cache_dir = Path(os.environ.get("ANIMEGAN_CACHE_DIR", Path.home() / ".cache" / "voice-animegan"))
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f"{name}.pt"
    if dest.is_file() and dest.stat().st_size > 1_000_000:
        return dest
    url = ANIMEGAN_WEIGHTS[name]
    print(f"Downloading AnimeGANv2 weights '{name}' from {url}")
    tmp = dest.with_suffix(".pt.part")
    urllib.request.urlretrieve(url, tmp)
    if tmp.stat().st_size <= 1_000_000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Downloaded AnimeGAN weights look truncated: {name}")
    tmp.replace(dest)
    return dest


def animate_video_with_animegan(
    source_video: Path,
    output_mp4: Path,
    style: str,
    aspect_ratio: str,
    resolution: str,
    keep_audio: bool,
    caption_text: str,
    weights_name: str = "paprika",
) -> Path:
    """Animate with AnimeGANv2 (bryandlee/animegan2-pytorch) frame by frame on CPU.

    Free and fully automatic in GitHub Actions: the workflow installs CPU
    PyTorch, weights (~8.6 MB) download from the upstream repo, and frames are
    stylized in batches at 15 fps (ANIMEGAN_FPS) to keep CI runtime sane.
    """
    import cv2
    import numpy as np
    import torch

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from animegan_model import Generator

    torch.set_num_threads(max(1, os.cpu_count() or 2))
    weights_path = ensure_animegan_weights(weights_name)
    model = Generator()
    state = torch.load(weights_path, map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    model.eval()

    cfg = STYLE_PRESETS[style]["code"]
    out_w, out_h = RESOLUTION_DIMS.get(resolution, RESOLUTION_DIMS["720p"]).get(aspect_ratio, (720, 1280))
    if out_w > 1080 and aspect_ratio == "9:16":
        out_w, out_h = 1080, 1920
    target_fps = float(os.environ.get("ANIMEGAN_FPS", "15"))
    info = probe_video_info(source_video)
    duration = info["duration"]
    validate_reel_duration(duration, "Source video for AnimeGAN animation")

    work_dir = output_mp4.parent / f"temp_animegan_{style}"
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_mp4 = work_dir / "video_only.mp4"

    cap = cv2.VideoCapture(str(source_video))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV could not open source video: {source_video}")
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    total_src_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or round(duration * src_fps))
    audio_env = compute_audio_envelope(source_video, src_fps, total_src_frames, work_dir)
    rng = np.random.default_rng(42)

    writer = cv2.VideoWriter(str(raw_mp4), cv2.VideoWriter_fourcc(*"mp4v"),
                             float(target_fps), (out_w, out_h))
    if not writer.isOpened():
        cap.release()
        raise RuntimeError("OpenCV VideoWriter failed to initialize.")

    label_text = caption_text.strip() or f"{STYLE_PRESETS[style]['label'].upper()} EDITION"
    print(f"AnimeGANv2 ({weights_name}) animating: {duration:.2f}s -> {out_w}x{out_h} @ {target_fps}fps...")

    def prep(frame: Any) -> tuple[Any, int, int]:
        fh, fw = frame.shape[:2]
        scale = min(1.0, 512 / max(fw, fh))
        nw = max(256, int(round(fw * scale / 32)) * 32)
        nh = max(256, int(round(fh * scale / 32)) * 32)
        resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 127.5 - 1.0
        return np.transpose(rgb, (2, 0, 1)), nw, nh

    frame_step = max(1.0, src_fps / target_fps)
    next_emit = 0.0
    src_idx = 0
    written = 0
    last_frame = None
    prev_styled = None
    batch: list[tuple[Any, int]] = []

    def flush_batch() -> None:
        nonlocal written, last_frame, prev_styled
        if not batch:
            return
        tensors = torch.from_numpy(np.stack([b[0] for b in batch]))
        with torch.no_grad():
            outputs = model(tensors).cpu().numpy()
        for (_, idx), out in zip(batch, outputs):
            img = ((np.transpose(out, (1, 2, 0)) * 0.5 + 0.5).clip(0, 1) * 255).astype(np.uint8)
            styled = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            # Gentle temporal blend tames AnimeGAN frame-to-frame flicker
            if prev_styled is not None and prev_styled.shape == styled.shape:
                styled = cv2.addWeighted(styled, 0.82, prev_styled, 0.18, 0)
            prev_styled = styled
            energy = audio_env[min(idx, len(audio_env) - 1)] if audio_env else 0.0
            zoom = 1.0 + max(0.0, energy - 0.55) * 0.22
            if aspect_ratio == "9:16":
                reel_frame = compose_vertical_reel_frame(styled, out_w, out_h, zoom, 0, 0, label_text)
            else:
                reel_frame = cv2.resize(styled, (out_w, out_h), interpolation=cv2.INTER_CUBIC)
            writer.write(reel_frame)
            last_frame = reel_frame
            written += 1
        batch.clear()

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if src_idx + 1e-6 >= next_emit:
                tensor, _, _ = prep(frame)
                batch.append((tensor, src_idx))
                if len(batch) >= 4:
                    flush_batch()
                next_emit += frame_step
            src_idx += 1
        flush_batch()
        min_expected = int(math.floor(duration * target_fps))
        while last_frame is not None and written < min_expected:
            writer.write(last_frame)
            written += 1
    finally:
        cap.release()
        writer.release()

    if written == 0:
        raise RuntimeError("No frames were rendered during AnimeGAN animation.")

    ffmpeg = require_binary("ffmpeg")
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-i", str(raw_mp4)]
    if keep_audio and info["has_audio"]:
        cmd.extend(["-i", str(source_video), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.extend(["-map", "0:v:0", "-an"])
    cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p",
                "-shortest", "-movflags", "+faststart", str(output_mp4)])
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg mux failed: {sanitize_error(proc.stderr)}")
    shutil.rmtree(work_dir, ignore_errors=True)
    out_info = probe_video_info(output_mp4)
    validate_reel_duration(out_info["duration"], f"Animated output ({style})")
    print(f"Saved AnimeGAN Reel: {output_mp4} ({out_info['duration']:.2f}s, {output_mp4.stat().st_size} bytes)")
    return output_mp4


def upload_and_wait(client: Any, types_mod: Any, file_path: Path, max_timeout: int = 300) -> dict[str, str]:
    mime_type = detect_mime_type(file_path)
    print(f"Uploading {file_path.name} ({file_path.stat().st_size} bytes, {mime_type})...")
    file_obj = client.files.upload(
        file=str(file_path),
        config=types_mod.UploadFileConfig(display_name=file_path.name, mime_type=mime_type),
    )
    file_name = file_obj.name
    start = time.time()
    delay = 2.0
    while time.time() - start < max_timeout:
        state_obj = client.files.get(name=file_name)
        state = state_obj.state.name if hasattr(state_obj.state, "name") else str(state_obj.state)
        if state == "ACTIVE":
            return {
                "uri": strip_query_params(state_obj.uri),
                "mime_type": getattr(state_obj, "mime_type", None) or mime_type,
            }
        if state == "FAILED":
            raise RuntimeError(f"File processing failed for {file_name}.")
        time.sleep(delay)
        delay = min(delay * 1.3, 10.0)
    raise TimeoutError(f"Timed out waiting for {file_name} to become ACTIVE.")


def animate_video_with_gemini_omni(
    source_video: Path,
    output_mp4: Path,
    prompt: str,
    model: str,
    aspect_ratio: str,
    resolution: str,
    keep_audio: bool,
    timeout: int = 600,
) -> Path:
    """Animate 10-60s clips with Gemini Omni 1.2 Flash by chunking into <=15s edits."""
    from google import genai
    from google.genai import types

    if not get_api_key():
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")

    ffmpeg = require_binary("ffmpeg")
    info = probe_video_info(source_video)
    total_dur = info["duration"]
    validate_reel_duration(total_dur, "Source video for Gemini Omni")

    work_dir = output_mp4.parent / f"temp_gemini_{output_mp4.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)
    client = genai.Client(http_options=types.HttpOptions(timeout=timeout * 1000))

    try:
        chunks: list[tuple[float, float]] = []
        cursor = 0.0
        while cursor < total_dur - 0.15:
            remaining = total_dur - cursor
            seg = min(float(OMNI_MAX_CHUNK_SECONDS), remaining)
            # Avoid tiny <3s tail chunk by folding it into the previous segment if possible
            if seg < 3.0 and chunks:
                prev_start, prev_dur = chunks[-1]
                if prev_dur + seg <= float(OMNI_MAX_CHUNK_SECONDS):
                    chunks[-1] = (prev_start, prev_dur + seg)
                    break
                # Otherwise split the last two evenly
                half = (prev_dur + seg) / 2.0
                chunks[-1] = (prev_start, half)
                chunks.append((prev_start + half, half))
                break
            chunks.append((cursor, seg))
            cursor += seg

        rendered_chunks: list[Path] = []
        for idx, (c_start, c_dur) in enumerate(chunks, start=1):
            chunk_in = work_dir / f"chunk_{idx:02d}_in.mp4"
            chunk_out = work_dir / f"chunk_{idx:02d}_out.mp4"
            split_cmd = [
                ffmpeg, "-y",
                "-ss", f"{c_start:.3f}",
                "-i", str(source_video),
                "-t", f"{c_dur:.3f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p",
            ]
            if keep_audio and info["has_audio"]:
                split_cmd.extend(["-c:a", "aac", "-b:a", "128k"])
            else:
                split_cmd.append("-an")
            split_cmd.append(str(chunk_in))
            subprocess.run(split_cmd, check=True, capture_output=True)

            print(f"Gemini Omni chunk {idx}/{len(chunks)}: start={c_start:.2f}s dur={c_dur:.2f}s")
            uploaded = upload_and_wait(client, types, chunk_in)
            interaction = client.interactions.create(
                model=model,
                input=[
                    {"type": "video", **uploaded},
                    {"type": "text", "text": prompt.strip()},
                ],
                response_format={
                    "type": "video",
                    "delivery": "uri",
                    "aspect_ratio": aspect_ratio,
                    "duration": f"{max(3, min(15, int(round(c_dur))))}s",
                    "resolution": resolution,
                },
            )
            out_vid = getattr(interaction, "output_video", None)
            if not out_vid or not getattr(out_vid, "uri", None):
                raise RuntimeError(
                    "Gemini Omni returned no video output for chunk. "
                    "Note: video-to-video editing is unavailable in EEA, Switzerland, UK, and some US states."
                )
            chunk_out.write_bytes(client.files.download(file=out_vid.uri))
            rendered_chunks.append(chunk_out)

        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        if len(rendered_chunks) == 1:
            shutil.copy2(rendered_chunks[0], output_mp4)
        else:
            concat_txt = work_dir / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{c.resolve()}'" for c in rendered_chunks) + "\n",
                encoding="utf-8",
            )
            concat_cmd = [
                ffmpeg, "-y",
                "-f", "concat", "-safe", "0",
                "-i", str(concat_txt),
                "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(output_mp4),
            ]
            proc = subprocess.run(concat_cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg concat failed: {sanitize_error(proc.stderr)}")

        out_info = probe_video_info(output_mp4)
        validate_reel_duration(out_info["duration"], "Gemini Omni output")
        return output_mp4
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def load_catalog(catalog_path: Path) -> list[dict[str, Any]]:
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    clips = data["clips"] if isinstance(data, dict) else data
    seen: set[str] = set()
    for clip in clips:
        clip_id = clip.get("id", "")
        if not clip_id or clip_id in seen:
            raise ValueError(f"Catalog clip ids must be unique and non-empty: {clip_id!r}")
        seen.add(clip_id)
        expected = float(clip.get("expected_duration") or 0)
        if not (MIN_REEL_SECONDS <= expected <= MAX_REEL_SECONDS):
            raise ValueError(
                f"Catalog clip {clip_id} expected_duration {expected}s is outside "
                f"{MIN_REEL_SECONDS}-{MAX_REEL_SECONDS}s."
            )
        if not clip.get("sources"):
            raise ValueError(f"Catalog clip {clip_id} has no sources.")
    return clips


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"completed": [], "failed": []}
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state.setdefault("completed", [])
    state.setdefault("failed", [])
    return state


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def pending_clips(
    clips: list[dict[str, Any]], state: dict[str, Any], include_failed: bool = False
) -> list[dict[str, Any]]:
    done = {entry.get("id") for entry in state.get("completed", [])}
    failed = {entry.get("id") for entry in state.get("failed", [])}
    return [
        clip
        for clip in clips
        if clip["id"] not in done and (include_failed or clip["id"] not in failed)
    ]


def build_instagram_caption(clip: dict[str, Any]) -> str:
    title = clip.get("title", "This viral classic")
    year = clip.get("year")
    hook = clip.get("hook") or "You remember this one."
    title_line = f"{title} ({year}), animated" if year else f"{title}, animated"
    return (
        f"{hook} 😂\n\n"
        f"Famous funny videos, reimagined as animation 🎬\n"
        f"Episode: {title_line}\n\n"
        f"Which viral video should I animate next? 👇\n\n"
        f"#animated #funnyvideos #viralvideos #cartoon #memes #reels #nostalgia"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch a 10-60s funny viral video and animate it into a vertical 9:16 Instagram Reel."
    )
    parser.add_argument(
        "--engine",
        choices=["animegan", "auto", "code", "gemini"],
        default="animegan",
        help="Animation engine: 'animegan' (AnimeGANv2, free, default), 'code' (OpenCV toon), "
             "'gemini' (paid Omni), or 'auto' (animegan with code fallback).",
    )
    parser.add_argument(
        "--style",
        choices=["auto", "anime", "comic", "3d", "claymation", "both"],
        default="auto",
        help="Animation style preset ('auto' = catalog clip style or anime; 'both' renders anime + comic).",
    )
    parser.add_argument("--aspect-ratio", choices=["9:16", "16:9"], default="9:16")
    parser.add_argument("--resolution", choices=["360p", "720p", "1080p", "4k"], default="720p")
    parser.add_argument(
        "--duration",
        type=int,
        default=0,
        help="Target Reel duration in seconds (0 = auto keep full 10-60s clip; otherwise 10-60).",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--source-url", default="", help="Video URL (defaults to the catalog / Kazoo Kid).")
    parser.add_argument("--source-file", default="", help="Optional local video file path.")
    parser.add_argument("--start-time", default="0", help="Start timestamp (seconds or MM:SS).")
    parser.add_argument(
        "--find-phrase",
        default="",
        help="Optional spoken quote to auto-locate in a long source video (requires faster-whisper).",
    )
    parser.add_argument("--keep-audio", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--caption", default="", help="Top Reel badge text for code engine.")
    parser.add_argument("--custom-prompt", default="", help="Custom prompt override for Gemini Omni engine.")
    parser.add_argument(
        "--animegan-weights",
        choices=["auto", "paprika", "face_paint_512_v2", "celeba_distill"],
        default="auto",
        help="AnimeGANv2 weights (auto = paprika for meme/scene clips, face_paint_512_v2 for expression clips).",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--dry-run", action="store_true", help="Validate config without downloading or rendering.")
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG), help="Catalog of famous 10-60s funny clips.")
    parser.add_argument("--state", default=str(DEFAULT_STATE), help="Rotation state (completed/failed clip ids).")
    parser.add_argument(
        "--auto-next",
        action="store_true",
        help="Pick the next unrendered catalog clip, render it, and record it in the state file.",
    )
    parser.add_argument("--clip-id", default="", help="Render one specific catalog clip by id.")
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="In --auto-next mode, try up to this many catalog clips before failing the run.",
    )
    parser.add_argument(
        "--strict-source-duration",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Refuse originals outside 10-60s (default on; catalog mode always strict).",
    )
    return parser


def render_one(args: argparse.Namespace, clip: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Download one clip, enforce the 10-60s rule, animate it, write manifest + caption."""
    style_arg = args.style
    if style_arg == "auto":
        style_arg = (clip or {}).get("style") or "anime"
    styles = selected_styles(style_arg)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    has_key = get_api_key() is not None
    active_engine = args.engine
    if active_engine == "auto":
        active_engine = "animegan"

    duration = args.duration or int((clip or {}).get("target_duration") or 0)
    badge = args.caption.strip() or (clip or {}).get("badge") or "WAIT A MINUTE, WHO ARE YOU?"
    clip_slug = (clip or {}).get("id") or (
        DEFAULT_CLIP_NAME if not args.source_url and not args.source_file else "funny_reel"
    )
    strict = bool(clip) or args.strict_source_duration

    work_dir = out_dir / "temp_download"
    results: list[dict[str, Any]] = []
    try:
        # Try each catalog source in turn: a dead link or an out-of-range
        # original falls through to the next source instead of killing the run.
        if clip and not args.source_url and not args.source_file:
            source_attempts: list[list[dict[str, str]] | None] = [
                [source] for source in clip["sources"]
            ]
        else:
            source_attempts = [None]

        raw_video = None
        source_meta: dict[str, str] = {}
        errors: list[str] = []
        for candidates in source_attempts:
            try:
                candidate_video, candidate_meta = fetch_source_video(
                    source_url=args.source_url,
                    source_file=args.source_file,
                    dest_dir=work_dir,
                    default_start_time=args.start_time,
                    candidates=candidates,
                )
                raw_info = probe_video_info(candidate_video)
                if strict and not (
                    MIN_REEL_SECONDS - DURATION_TOLERANCE_SECONDS
                    <= raw_info["duration"]
                    <= MAX_REEL_SECONDS + DURATION_TOLERANCE_SECONDS
                ):
                    raise ValueError(
                        f"Original is {raw_info['duration']:.2f}s, outside "
                        f"{MIN_REEL_SECONDS}-{MAX_REEL_SECONDS}s."
                    )
                raw_video, source_meta = candidate_video, candidate_meta
                break
            except Exception as exc:
                label = (candidates or [{}])[0].get("label", "source")
                errors.append(f"{label} -> {sanitize_error(exc)}")
                print(f"Source attempt failed: {errors[-1]}", file=sys.stderr)
        if raw_video is None:
            raise RuntimeError("All sources failed: " + " | ".join(errors))

        raw_info = probe_video_info(raw_video)
        start_time = source_meta.get("start_time", args.start_time)
        phrase_hint = args.find_phrase.strip() or source_meta.get("find_phrase", "")
        if (
            phrase_hint
            and raw_info["duration"] > MAX_REEL_SECONDS
            and parse_start_seconds(start_time) == 0.0
        ):
            found_ts = find_phrase_timestamp(
                raw_video,
                phrase_hint,
                work_dir,
                max_scan_seconds=min(raw_info["duration"], 900.0),
                lead_in_seconds=4.0,
            )
            if found_ts is not None:
                start_time = f"{found_ts:.2f}"

        trimmed_path = out_dir / f"{clip_slug}_original.mp4"
        prepped_video, prepped_info = prepare_source_clip(
            input_video=raw_video,
            output_video=trimmed_path,
            start_time=start_time,
            requested_duration=duration,
            keep_audio=args.keep_audio,
            strict_source_duration=strict,
        )

        instagram_caption = build_instagram_caption(clip) if clip else ""
        for style in styles:
            preset = STYLE_PRESETS[style]
            out_mp4 = out_dir / f"{clip_slug}_{style}_animated.mp4"
            engine_label = "opencv-code-animation"
            if active_engine == "animegan":
                weights_name = animegan_weights_for_clip(clip, args.animegan_weights)
                try:
                    animate_video_with_animegan(
                        source_video=prepped_video,
                        output_mp4=out_mp4,
                        style=style,
                        aspect_ratio=args.aspect_ratio,
                        resolution=args.resolution,
                        keep_audio=args.keep_audio,
                        caption_text=badge,
                        weights_name=weights_name,
                    )
                    engine_label = f"animegan2-{weights_name}"
                except Exception as exc:
                    # A scheduled run must never come back empty-handed:
                    # fall back to the free OpenCV toon and say so in the manifest.
                    print(
                        f"AnimeGAN engine failed ({sanitize_error(exc)}); "
                        "falling back to code animation.",
                        file=sys.stderr,
                    )
                    animate_video_in_code(
                        source_video=prepped_video,
                        output_mp4=out_mp4,
                        style=style,
                        aspect_ratio=args.aspect_ratio,
                        resolution=args.resolution,
                        keep_audio=args.keep_audio,
                        caption_text=badge,
                    )
                    engine_label = "opencv-code-animation (animegan fallback)"
            elif active_engine == "gemini":
                prompt = args.custom_prompt.strip() or preset["gemini_prompt"]
                try:
                    animate_video_with_gemini_omni(
                        source_video=prepped_video,
                        output_mp4=out_mp4,
                        prompt=prompt,
                        model=args.model,
                        aspect_ratio=args.aspect_ratio,
                        resolution=args.resolution,
                        keep_audio=args.keep_audio,
                        timeout=args.timeout,
                    )
                    engine_label = args.model
                except Exception as exc:
                    if args.engine == "gemini":
                        raise
                    # auto mode must never leave a scheduled run empty-handed:
                    # fall back to the free code engine and say so in the manifest.
                    print(
                        f"Gemini engine failed ({sanitize_error(exc)}); "
                        "falling back to code animation.",
                        file=sys.stderr,
                    )
                    animate_video_in_code(
                        source_video=prepped_video,
                        output_mp4=out_mp4,
                        style=style,
                        aspect_ratio=args.aspect_ratio,
                        resolution=args.resolution,
                        keep_audio=args.keep_audio,
                        caption_text=badge,
                    )
                    engine_label = "opencv-code-animation (gemini fallback)"
            else:
                animate_video_in_code(
                    source_video=prepped_video,
                    output_mp4=out_mp4,
                    style=style,
                    aspect_ratio=args.aspect_ratio,
                    resolution=args.resolution,
                    keep_audio=args.keep_audio,
                    caption_text=badge,
                )

            out_info = probe_video_info(out_mp4)
            results.append(
                {
                    "clip_id": (clip or {}).get("id"),
                    "title": (clip or {}).get("title"),
                    "year": (clip or {}).get("year"),
                    "hook": (clip or {}).get("hook"),
                    "badge": badge,
                    "instagram_caption": instagram_caption,
                    "style": style,
                    "label": preset["label"],
                    "engine": engine_label,
                    "source_label": source_meta.get("label"),
                    "source_url": source_meta.get("url"),
                    "source_duration": round(raw_info["duration"], 2),
                    "prepared_duration": round(prepped_info["duration"], 2),
                    "output_duration": round(out_info["duration"], 2),
                    "aspect_ratio": args.aspect_ratio,
                    "resolution": f"{out_info['width']}x{out_info['height']}",
                    "has_audio": out_info["has_audio"],
                    "path": str(out_mp4.relative_to(REPO_ROOT)) if out_mp4.is_relative_to(REPO_ROOT) else str(out_mp4),
                    "original_path": str(prepped_video.relative_to(REPO_ROOT)) if prepped_video.is_relative_to(REPO_ROOT) else str(prepped_video),
                    "size_bytes": out_mp4.stat().st_size,
                }
            )

        (out_dir / "manifest.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        if instagram_caption:
            (out_dir / "caption.txt").write_text(instagram_caption + "\n", encoding="utf-8")
        print(json.dumps(results, indent=2))
        return results
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def main() -> int:
    args = build_parser().parse_args()
    if args.duration != 0 and not (MIN_REEL_SECONDS <= args.duration <= MAX_REEL_SECONDS):
        print(
            f"Validation error: --duration must be 0 (auto) or between {MIN_REEL_SECONDS} and {MAX_REEL_SECONDS} seconds.",
            file=sys.stderr,
        )
        return 2

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    has_key = get_api_key() is not None
    active_engine = args.engine
    if active_engine == "auto":
        active_engine = "animegan"

    clips: list[dict[str, Any]] = []
    state: dict[str, Any] = {"completed": [], "failed": []}
    if args.auto_next or args.clip_id:
        clips = load_catalog(Path(args.catalog))
        state = load_state(Path(args.state))

    if args.dry_run:
        if args.clip_id:
            chosen = [c for c in clips if c["id"] == args.clip_id]
            if not chosen:
                print(f"Validation error: unknown --clip-id {args.clip_id!r}", file=sys.stderr)
                return 2
            next_clip = chosen[0]
        elif args.auto_next:
            queue = pending_clips(clips, state)
            next_clip = queue[0] if queue else None
        else:
            next_clip = None
        source_desc = (
            args.source_file
            or args.source_url
            or (next_clip["title"] if next_clip else DEFAULT_SOURCE_CANDIDATES[0]["label"])
        )
        style_arg = args.style
        if style_arg == "auto":
            style_arg = (next_clip or {}).get("style") or "anime"
        print(
            f"DRY RUN OK: engine={active_engine} styles={selected_styles(style_arg)} "
            f"duration={'auto(10-60s)' if args.duration == 0 else f'{args.duration}s'} "
            f"aspect={args.aspect_ratio} res={args.resolution} keep_audio={args.keep_audio} "
            f"source='{source_desc}'"
            + (f" clip_id={next_clip['id']}" if next_clip else "")
            + (f" queue_remaining={len(pending_clips(clips, state))}" if args.auto_next else "")
        )
        manifest = [
            {
                "clip_id": (next_clip or {}).get("id"),
                "title": (next_clip or {}).get("title"),
                "style": s,
                "label": STYLE_PRESETS[s]["label"],
                "engine": f"dry-run ({active_engine})",
                "aspect_ratio": args.aspect_ratio,
                "resolution": args.resolution,
                "source": source_desc,
                "duration_rule": f"{MIN_REEL_SECONDS}-{MAX_REEL_SECONDS}s",
            }
            for s in selected_styles(style_arg)
        ]
        (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return 0

    try:
        if args.clip_id:
            chosen = [c for c in clips if c["id"] == args.clip_id]
            if not chosen:
                print(f"Validation error: unknown --clip-id {args.clip_id!r}", file=sys.stderr)
                return 2
            render_one(args, clip=chosen[0])
            return 0

        if args.auto_next:
            queue = pending_clips(clips, state)
            if not queue:
                print(
                    "Catalog exhausted: every clip is completed or failed. "
                    "Add new 10-60s clips to data/clips.json.",
                    file=sys.stderr,
                )
                return 1
            attempts = 0
            last_error: Exception | None = None
            for clip in queue:
                if attempts >= max(1, args.max_attempts):
                    break
                attempts += 1
                print(f"Auto-next attempt {attempts}: {clip['id']} ({clip['title']})")
                try:
                    results = render_one(args, clip=clip)
                except Exception as exc:
                    last_error = exc
                    print(f"Clip {clip['id']} failed: {sanitize_error(exc)}", file=sys.stderr)
                    state["failed"] = [e for e in state["failed"] if e.get("id") != clip["id"]]
                    state["failed"].append(
                        {
                            "id": clip["id"],
                            "title": clip.get("title"),
                            "error": sanitize_error(exc),
                            "failed_at": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                    save_state(Path(args.state), state)
                    continue
                state["failed"] = [e for e in state["failed"] if e.get("id") != clip["id"]]
                state["completed"].append(
                    {
                        "id": clip["id"],
                        "title": clip.get("title"),
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                        "engine": results[0].get("engine") if results else None,
                        "output": results[0].get("path") if results else None,
                        "output_duration": results[0].get("output_duration") if results else None,
                    }
                )
                save_state(Path(args.state), state)
                print(f"Recorded {clip['id']} as completed in {args.state}")
                return 0
            print(
                f"Error: {attempts} catalog clip(s) failed in this run. "
                f"Last error: {sanitize_error(last_error)}",
                file=sys.stderr,
            )
            return 1

        render_one(args)
        return 0
    except Exception as exc:
        print(f"Error: {sanitize_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
