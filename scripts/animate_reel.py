#!/usr/bin/env python3
"""
Animate famous funny internet clips into vertical 9:16 Instagram Reels.

Supports two engines:
1. AI Animation (default when GEMINI_API_KEY is set):
   Uses Gemini Omni 1.2 Flash (gemini-omni-1.2-flash) via google-genai SDK.
   - mode='keyframes': animates the committed Dramatic Chipmunk keyframes (3D, anime, or both)
   - mode='video': downloads/reads a short clip, trims to <=15s with ffmpeg, and restyles it
2. Storyboard Animatic Preview (--preview-animatic):
   Uses ffmpeg + a synthesized dramatic chord so the GitHub Actions pipeline can
   still output a playable 9:16 MP4 preview before GEMINI_API_KEY is configured.
"""

from __future__ import annotations

import argparse
import json
import math
import mimetypes
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.parse
import wave
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"
DEFAULT_MODEL = "gemini-omni-1.2-flash"

STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "3d": {
        "label": "3D Animated Film",
        "start_frame": ASSETS_DIR / "chipmunk_3d_start.jpg",
        "end_frame": ASSETS_DIR / "chipmunk_3d_end.jpg",
        "keyframe_prompt": (
            "A hilarious 5-second vertical 3D Pixar-style animated comedy clip recreating the "
            "classic Dramatic Chipmunk meme. Use the first image as the starting frame and the "
            "second image as the final frame. For the first 2 seconds, the chubby prairie dog "
            "sits calmly in profile inside the retro glass TV studio enclosure, blinking once. "
            "At 2 seconds, it whips its head sharply toward the camera as the camera crashes "
            "into an extreme dramatic zoom-in with wide-eyed deadpan shock and flying fur tufts, "
            "holding the stare with subtle trembling. Sound design: quiet studio hum followed by "
            "an explosive, iconic dramatic orchestral brass and timpani 'dun-dun-DUUUN' sting. "
            "Single unbroken shot, no text, no watermarks, no dialogue."
        ),
        "video_prompt": (
            "Transform this video into a polished 3D Pixar-style animated comedy film with "
            "expressive cartoon faces, fluffy detailed fur/hair, and cinematic lighting. "
            "Keep the exact comedic timing, camera movement, and action the same."
        ),
    },
    "anime": {
        "label": "Dramatic Shonen Anime",
        "start_frame": ASSETS_DIR / "chipmunk_anime_start.jpg",
        "end_frame": ASSETS_DIR / "chipmunk_anime_end.jpg",
        "keyframe_prompt": (
            "A hilarious 5-second vertical Japanese shonen anime comedy clip recreating the "
            "classic Dramatic Chipmunk meme. Use the first image as the starting frame and the "
            "second image as the final frame. For the first 2 seconds, the cel-shaded prairie "
            "dog sits innocently in profile in the quiet TV studio enclosure. At 2 seconds, it "
            "snaps its head violently toward the viewer with anime impact frames, flashing "
            "crimson-and-purple lightning, bold black speed lines, darkened forehead shading, "
            "and quivering sweat drops. Sound design: brief quiet silence followed by an "
            "over-the-top dramatic anime orchestral 'dun-dun-DUUUN' chord and thunder crack. "
            "Single unbroken shot, no text, no Japanese characters, no watermarks, no dialogue."
        ),
        "video_prompt": (
            "Transform this video into a vibrant, expressive Japanese comedy anime with bold "
            "line art, cel-shading, exaggerated reaction expressions, and dramatic speed lines "
            "on punchlines. Keep the exact comedic timing, camera movement, and action the same."
        ),
    },
    "claymation": {
        "label": "Stop-Motion Claymation",
        "start_frame": ASSETS_DIR / "chipmunk_3d_start.jpg",
        "end_frame": ASSETS_DIR / "chipmunk_3d_end.jpg",
        "keyframe_prompt": (
            "Transform this 5-second Dramatic Chipmunk sequence into charming stop-motion "
            "claymation animation with subtle fingerprint textures and miniature studio lighting. "
            "Use the first image as the starting frame and the second image as the final frame. "
            "Quiet pause for 2 seconds, then a snappy whip-turn zoom-in with a booming orchestral "
            "'dun-dun-DUUUN' sting. Single unbroken shot, no text, no watermarks."
        ),
        "video_prompt": (
            "Transform this video into tactile stop-motion claymation with visible handmade clay "
            "textures, miniature set lighting, and charming 12fps motion feel. Keep the exact "
            "comedic timing and action the same."
        ),
    },
    "comic": {
        "label": "Retro Comic Book",
        "start_frame": ASSETS_DIR / "chipmunk_anime_start.jpg",
        "end_frame": ASSETS_DIR / "chipmunk_anime_end.jpg",
        "keyframe_prompt": (
            "Animate this 5-second Dramatic Chipmunk meme in a bold retro halftone comic-book "
            "style with thick ink outlines, vibrant pop-art colors, and dramatic zoom lines. "
            "Use the first image as the starting frame and the second image as the final frame. "
            "Quiet 2-second hold followed by a snappy whip-turn zoom with a booming orchestral "
            "'dun-dun-DUUUN' sting. No text, no speech bubbles, no watermarks."
        ),
        "video_prompt": (
            "Transform this video into a bold retro halftone comic-book animation with thick ink "
            "outlines and vibrant pop-art colors. Keep the exact comedic timing and action the same."
        ),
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
    }
    if ext in mapping:
        return mapping[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def selected_styles(style_arg: str) -> list[str]:
    if style_arg == "both":
        return ["3d", "anime"]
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


def download_source_video(url: str, dest_dir: Path) -> Path:
    yt_dlp = require_binary("yt-dlp")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_template = str(dest_dir / "source_raw.%(ext)s")
    cmd = [
        yt_dlp,
        "--no-playlist",
        "--merge-output-format", "mp4",
        "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b",
        "-o", out_template,
        url,
    ]
    print(f"Downloading source clip via yt-dlp: {strip_query_params(url)}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp failed: {sanitize_error(proc.stderr or proc.stdout)}")
    candidates = sorted(dest_dir.glob("source_raw.*"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError("yt-dlp succeeded but no downloaded video file was found.")
    return candidates[0]


def prep_source_video(
    input_video: Path,
    output_video: Path,
    start_time: str,
    duration: int,
    aspect_ratio: str,
    keep_audio: bool,
) -> Path:
    ffmpeg = require_binary("ffmpeg")
    output_video.parent.mkdir(parents=True, exist_ok=True)
    start_sec = parse_start_seconds(start_time)

    # Scale to fit within 720p (ideal for Gemini Omni 1.2 Flash edits) without stretching
    max_w, max_h = (720, 1280) if aspect_ratio == "9:16" else (1280, 720)
    vf = (
        f"scale='min({max_w},iw)':'min({max_h},ih)':force_original_aspect_ratio=decrease,"
        "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    )
    cmd = [
        ffmpeg, "-y",
        "-ss", f"{start_sec:.3f}",
        "-i", str(input_video),
        "-t", str(duration),
        "-vf", vf,
        "-r", "24",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
    ]
    if keep_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(output_video)])

    print(f"Preparing clip: start={start_sec:.1f}s duration={duration}s keep_audio={keep_audio}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg prep failed: {sanitize_error(proc.stderr)}")
    return output_video


def synthesize_dramatic_sting(wav_path: Path, total_duration: float = 5.0, sample_rate: int = 44100) -> Path:
    """Generate a dramatic 'Dun-dun-DUUUN!' chord cue using pure stdlib Python."""
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(total_duration * sample_rate)

    # Three dramatic hits aligned to the prairie dog whip-turn at t=2.0s
    hits = [
        (1.85, 0.22, [73.42, 146.83, 174.61], 0.42),        # D minor punch 1
        (2.12, 0.22, [77.78, 155.56, 185.00], 0.46),        # Eb punch 2
        (2.40, 2.35, [55.00, 110.00, 138.59, 164.81, 220.0], 0.70),  # Giant dramatic brass chord
    ]

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)

        frames = bytearray()
        for i in range(n_samples):
            t = i / sample_rate
            sample = 0.0

            # Subtle studio ambience before the turn
            if t < 1.85:
                sample += 0.015 * math.sin(2.0 * math.pi * 60.0 * t)

            for start, length, freqs, gain in hits:
                dt = t - start
                if 0.0 <= dt <= length:
                    attack = min(1.0, dt / 0.018)
                    decay = math.exp(-dt * (2.6 if length < 1.0 else 0.95))
                    env = attack * decay
                    chord = 0.0
                    for f in freqs:
                        # Rich brass-like harmonic blend
                        chord += (
                            0.55 * math.sin(2.0 * math.pi * f * dt)
                            + 0.25 * math.sin(2.0 * math.pi * f * 2.0 * dt)
                            + 0.14 * math.sin(2.0 * math.pi * f * 3.0 * dt)
                            + 0.06 * math.sin(2.0 * math.pi * f * 4.0 * dt)
                        )
                    sample += gain * env * (chord / len(freqs))

            # Gentle soft clip
            sample = math.tanh(sample * 1.4)
            frames.extend(struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767)))

        wf.writeframes(frames)
    return wav_path


def render_animatic_preview(
    start_frame: Path,
    end_frame: Path,
    output_mp4: Path,
    duration: int,
    aspect_ratio: str,
    resolution: str,
) -> Path:
    """Create a clearly labeled 9:16 storyboard animatic preview using ffmpeg."""
    ffmpeg = require_binary("ffmpeg")
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    width, height = RESOLUTION_DIMS.get(resolution, RESOLUTION_DIMS["720p"]).get(aspect_ratio, (720, 1280))
    fps = 24
    cut_sec = min(2.0, duration * 0.4)
    part1_dur = cut_sec
    part2_dur = max(1.0, duration - cut_sec)
    part1_frames = max(1, int(round(part1_dur * fps)))
    part2_frames = max(1, int(round(part2_dur * fps)))

    work_dir = output_mp4.parent / f"temp_{output_mp4.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)
    wav_path = synthesize_dramatic_sting(work_dir / "sting.wav", total_duration=float(duration))

    try:
        # Part 1: calm hold with tiny slow creep-in
        # Part 2: snappy dramatic zoom-in with slight comic micro-shake
        filter_complex = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,"
            f"zoompan=z='min(1.0+0.0018*on,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={part1_frames}:s={width}x{height}:fps={fps},trim=duration={part1_dur:.3f},setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p[v0];"
            f"[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,"
            f"zoompan=z='min(1.04+0.008*on,1.28)':"
            f"x='iw/2-(iw/zoom/2)+if(lt(on,14),sin(on*2.8)*12,0)':"
            f"y='ih/2-(ih/zoom/2)+if(lt(on,14),cos(on*3.4)*8,0)':"
            f"d={part2_frames}:s={width}x{height}:fps={fps},trim=duration={part2_dur:.3f},setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p[v1];"
            f"[v0][v1]xfade=transition=fadefast:duration=0.14:offset={max(0.0, part1_dur - 0.14):.3f},"
            f"format=yuv420p[v]"
        )

        cmd = [
            ffmpeg, "-y",
            "-i", str(start_frame),
            "-i", str(end_frame),
            "-i", str(wav_path),
            "-filter_complex", filter_complex,
            "-map", "[v]",
            "-map", "2:a",
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "20",
            "-c:a", "aac",
            "-b:a", "128k",
            "-shortest",
            "-movflags", "+faststart",
            str(output_mp4),
        ]
        print(f"Rendering storyboard animatic preview -> {output_mp4}")
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg animatic failed: {sanitize_error(proc.stderr)}")
        return output_mp4
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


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
            uri = strip_query_params(state_obj.uri)
            returned_mime = getattr(state_obj, "mime_type", None) or mime_type
            print(f"Ready: {file_name} ({state})")
            return {"uri": uri, "mime_type": returned_mime}
        if state == "FAILED":
            raise RuntimeError(f"File processing failed for {file_name}.")
        time.sleep(delay)
        delay = min(delay * 1.3, 10.0)
    raise TimeoutError(f"Timed out waiting for {file_name} to become ACTIVE.")


def render_with_gemini_omni(
    prompt: str,
    output_mp4: Path,
    model: str,
    aspect_ratio: str,
    duration: int,
    resolution: str,
    timeout: int = 600,
    first_frame: Path | None = None,
    last_frame: Path | None = None,
    source_video: Path | None = None,
) -> Path:
    from google import genai
    from google.genai import types

    if not get_api_key():
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")

    client = genai.Client(http_options=types.HttpOptions(timeout=timeout * 1000))
    input_parts: list[dict[str, str]] = []

    if first_frame:
        uploaded = upload_and_wait(client, types, first_frame)
        input_parts.append({"type": "image", **uploaded})
    if last_frame:
        uploaded = upload_and_wait(client, types, last_frame)
        input_parts.append({"type": "image", **uploaded})
    if source_video:
        uploaded = upload_and_wait(client, types, source_video)
        input_parts.append({"type": "video", **uploaded})

    input_parts.append({"type": "text", "text": prompt.strip()})

    response_format = {
        "type": "video",
        "delivery": "uri",
        "aspect_ratio": aspect_ratio,
        "duration": f"{duration}s",
        "resolution": resolution,
    }

    print(
        f"Calling {model}: aspect_ratio={aspect_ratio} duration={duration}s resolution={resolution}..."
    )
    interaction = client.interactions.create(
        model=model,
        input=input_parts,
        response_format=response_format,
    )

    output_video = getattr(interaction, "output_video", None)
    if not output_video or not getattr(output_video, "uri", None):
        extra = ""
        if source_video:
            extra = (
                " Note: uploading source videos for edits is unavailable in the EEA, "
                "Switzerland, UK, and some US states."
            )
        raise RuntimeError(f"Gemini Omni returned no video output.{extra}")

    video_uri = strip_query_params(output_video.uri)
    print(f"Downloading generated video from {video_uri} -> {output_mp4}")
    video_bytes = client.files.download(file=output_video.uri)
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    output_mp4.write_bytes(video_bytes)
    print(f"Saved AI-animated video: {output_mp4} ({len(video_bytes)} bytes)")
    return output_mp4


def validate_args(args: argparse.Namespace) -> None:
    if args.mode == "keyframes":
        if not (3 <= args.duration <= 10):
            raise ValueError(f"Two-frame keyframe interpolation supports 3-10s (got {args.duration}s).")
        for style in selected_styles(args.style):
            preset = STYLE_PRESETS[style]
            if not preset["start_frame"].is_file() or not preset["end_frame"].is_file():
                raise FileNotFoundError(
                    f"Missing keyframe asset(s) for style '{style}': "
                    f"{preset['start_frame']} / {preset['end_frame']}"
                )
    elif args.mode == "video":
        if not (3 <= args.duration <= 15):
            raise ValueError(f"Video editing supports 3-15s (got {args.duration}s).")
        if not args.source_url and not args.source_file:
            raise ValueError("In --mode video, provide either --source-url or --source-file.")
        if args.source_file and not Path(args.source_file).is_file():
            raise FileNotFoundError(f"Source file not found: {args.source_file}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Turn famous funny clips into animated 9:16 Instagram Reels."
    )
    parser.add_argument("--mode", choices=["keyframes", "video"], default="keyframes")
    parser.add_argument("--style", choices=["3d", "anime", "claymation", "comic", "both"], default="both")
    parser.add_argument("--aspect-ratio", choices=["9:16", "16:9"], default="9:16")
    parser.add_argument("--resolution", choices=["360p", "720p", "1080p", "4k"], default="720p")
    parser.add_argument("--duration", type=int, default=5)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--source-url", default="")
    parser.add_argument("--source-file", default="")
    parser.add_argument("--start-time", default="0")
    parser.add_argument("--keep-audio", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--custom-prompt", default="")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs and assets without calling APIs.")
    parser.add_argument(
        "--preview-animatic",
        action="store_true",
        help="Render an ffmpeg storyboard animatic preview (used when GEMINI_API_KEY is not set).",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        validate_args(args)
    except Exception as exc:
        print(f"Validation error: {sanitize_error(exc)}", file=sys.stderr)
        return 2

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    styles = selected_styles(args.style)
    has_key = get_api_key() is not None
    results: list[dict[str, Any]] = []

    if args.dry_run:
        print("DRY RUN: configuration and assets are valid.")
        for style in styles:
            preset = STYLE_PRESETS[style]
            prompt = args.custom_prompt.strip() or (
                preset["keyframe_prompt"] if args.mode == "keyframes" else preset["video_prompt"]
            )
            results.append(
                {
                    "style": style,
                    "label": preset["label"],
                    "mode": args.mode,
                    "engine": "dry-run",
                    "duration": args.duration,
                    "resolution": args.resolution,
                    "aspect_ratio": args.aspect_ratio,
                    "prompt": prompt,
                }
            )
            print(f"  - [{style}] {preset['label']} ({args.duration}s {args.aspect_ratio} {args.resolution})")
        (out_dir / "manifest.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        return 0

    try:
        if args.mode == "keyframes":
            for style in styles:
                preset = STYLE_PRESETS[style]
                prompt = args.custom_prompt.strip() or preset["keyframe_prompt"]
                if has_key and not args.preview_animatic:
                    target = out_dir / f"dramatic_chipmunk_{style}.mp4"
                    render_with_gemini_omni(
                        prompt=prompt,
                        output_mp4=target,
                        model=args.model,
                        aspect_ratio=args.aspect_ratio,
                        duration=args.duration,
                        resolution=args.resolution,
                        timeout=args.timeout,
                        first_frame=preset["start_frame"],
                        last_frame=preset["end_frame"],
                    )
                    engine = args.model
                elif args.preview_animatic:
                    target = out_dir / f"dramatic_chipmunk_{style}_animatic_preview.mp4"
                    render_animatic_preview(
                        start_frame=preset["start_frame"],
                        end_frame=preset["end_frame"],
                        output_mp4=target,
                        duration=args.duration,
                        aspect_ratio=args.aspect_ratio,
                        resolution=args.resolution,
                    )
                    engine = "ffmpeg-animatic-preview"
                else:
                    raise RuntimeError(
                        "GEMINI_API_KEY is not set. Add GEMINI_API_KEY as a GitHub Actions secret "
                        "for AI animation, or run with --preview-animatic."
                    )

                results.append(
                    {
                        "style": style,
                        "label": preset["label"],
                        "mode": args.mode,
                        "engine": engine,
                        "path": str(target.relative_to(REPO_ROOT)) if target.is_relative_to(REPO_ROOT) else str(target),
                        "size_bytes": target.stat().st_size,
                        "duration": args.duration,
                        "resolution": args.resolution,
                        "aspect_ratio": args.aspect_ratio,
                    }
                )
        else:
            if not has_key:
                raise RuntimeError(
                    "GEMINI_API_KEY is required for --mode video restyling."
                )
            work_dir = out_dir / "temp_source"
            try:
                if args.source_file:
                    raw_clip = Path(args.source_file)
                else:
                    raw_clip = download_source_video(args.source_url, work_dir)
                prepped = prep_source_video(
                    input_video=raw_clip,
                    output_video=work_dir / "prepped.mp4",
                    start_time=args.start_time,
                    duration=args.duration,
                    aspect_ratio=args.aspect_ratio,
                    keep_audio=args.keep_audio,
                )
                for style in styles:
                    preset = STYLE_PRESETS[style]
                    prompt = args.custom_prompt.strip() or preset["video_prompt"]
                    target = out_dir / f"restyle_{style}.mp4"
                    render_with_gemini_omni(
                        prompt=prompt,
                        output_mp4=target,
                        model=args.model,
                        aspect_ratio=args.aspect_ratio,
                        duration=args.duration,
                        resolution=args.resolution,
                        timeout=args.timeout,
                        source_video=prepped,
                    )
                    results.append(
                        {
                            "style": style,
                            "label": preset["label"],
                            "mode": args.mode,
                            "engine": args.model,
                            "path": str(target.relative_to(REPO_ROOT)) if target.is_relative_to(REPO_ROOT) else str(target),
                            "size_bytes": target.stat().st_size,
                            "duration": args.duration,
                            "resolution": args.resolution,
                            "aspect_ratio": args.aspect_ratio,
                        }
                    )
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)

        (out_dir / "manifest.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))
        return 0
    except Exception as exc:
        print(f"Error: {sanitize_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
