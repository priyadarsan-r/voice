# Animated Viral Meme Reels (10–60s)

Automated pipeline that downloads a famous funny video (**10–60 seconds**), enforces the `10–60s` Instagram Reel duration rule on both the original and final animated video, and renders a vertical `9:16` animated MP4 on **GitHub Actions**.

## Default Test Clip: **"Wait a minute, who are you?"** (Kazoo Kid)

When `source_video_url` is left blank, the pipeline automatically fetches the classic *"Wait a minute, who are you?"* (*You On Kazoo!*) video using a fallback list (starting with the 30s YouTube clip and falling back to an Internet Archive mirror if YouTube blocks datacenter IPs).

## Two Animation Engines

- **`code` (no API key required):** Real frame-by-frame **OpenCV + NumPy** cartoon/anime animation! Applies multi-pass bilateral cel-shading, color quantization, adaptive ink outlines, vibrant color grading, vertical `9:16` blurred-canvas framing, and subtle punchline zoom synced to audio energy peaks while preserving the original audio 1:1.
- **`gemini` (when `GEMINI_API_KEY` secret is set):** Uses **Gemini Omni 1.2 Flash** (`gemini-omni-1.2-flash`). Videos longer than 15s (16–60s) are automatically split into `<=15s` chunks, animated individually, and concatenated back into one seamless `10–60s` Reel.
- **`auto` (default):** Uses `gemini` when `GEMINI_API_KEY` is configured, and `code` otherwise.

## Running on GitHub Actions

1. Pushes to `main`/`master` automatically fetch the **10–60s** *"Wait a minute, who are you?"* clip, animate it frame-by-frame into a `9:16` Reel, verify duration with `ffprobe`, and upload both the **animated MP4** and **trimmed original MP4** as workflow artifacts.
2. To run any custom video manually:
   - Open **Actions → Animate Funny Video Reel → Run workflow**
   - Pick `engine` (`auto`, `code`, `gemini`), `style` (`anime`, `comic`, `3d`, `claymation`, `both`), `duration` (`0` = auto `10–60s`, or explicit `10`–`60`), and optional `source_video_url` / `start_time` / `caption`.
3. Download the rendered `.mp4` files from the run's **Artifacts** panel.

> **Optional AI Upgrade:** Add `GEMINI_API_KEY` under **Settings → Secrets and variables → Actions** to switch `auto` mode from OpenCV code animation to generative AI animation via `gemini-omni-1.2-flash`.

## Local Usage

```bash
pip install -r requirements.txt

# Validate config
python3 scripts/animate_reel.py --dry-run

# Fetch "Wait a minute, who are you?" and animate it in code (no API key needed)
python3 scripts/animate_reel.py --engine code --style anime --duration 0

# Animate a custom 10-60s funny video URL
python3 scripts/animate_reel.py \
  --source-url "https://www.youtube.com/watch?v=ChpmKkWBb4w" \
  --style comic --duration 20 --aspect-ratio 9:16
```
