# Animated Viral Meme Reels

Automated pipeline that turns famous short funny internet clips into vertical `9:16` animated Instagram Reels on **GitHub Actions** using **Gemini Omni 1.2 Flash** (`gemini-omni-1.2-flash`).

## Included Starter Clip: **Dramatic Chipmunk** (2007)

Two matched `9:16` start → end keyframe pairs are committed in [`assets/`](assets/):

- **3D Animated Film Style:** `assets/chipmunk_3d_start.jpg` → `assets/chipmunk_3d_end.jpg`
- **Dramatic Shonen Anime Style:** `assets/chipmunk_anime_start.jpg` → `assets/chipmunk_anime_end.jpg`

## Running on GitHub Actions

1. Add your Gemini API key as a repository secret (**Settings → Secrets and variables → Actions → New repository secret**):
   - Name: `GEMINI_API_KEY`
   - Value: your Gemini API key from Google AI Studio
2. Open the **Actions** tab → **Animate Funny Video Reel** → **Run workflow**:
   - `mode`: `keyframes` (starter *Dramatic Chipmunk* pairs) or `video` (download & restyle any short clip URL)
   - `style`: `both`, `3d`, `anime`, `claymation`, or `comic`
   - `duration`: `3`–`10` seconds for `keyframes` (default `5`), `3`–`15` seconds for `video`
   - `resolution`: `720p` (default), `1080p`, or `4k`
   - `source_video_url` / `start_time` / `keep_audio`: used when `mode=video`
3. Download the rendered `.mp4` files from the workflow run's **Artifacts** section.

> **Without `GEMINI_API_KEY`:** Pushes automatically validate the script and render downloadable `9:16` **storyboard animatic previews** (`*_animatic_preview.mp4`) using `ffmpeg` plus a synthesized dramatic *"dun-dun-DUUUN"* chord so the end-to-end GitHub Actions pipeline works right away. Once `GEMINI_API_KEY` is configured, runs switch automatically to full AI animation via `gemini-omni-1.2-flash`.

## Local Usage

```bash
pip install -r requirements.txt

# Validate config and assets (no API key required)
python3 scripts/animate_reel.py --dry-run

# Render a storyboard animatic preview (requires ffmpeg)
python3 scripts/animate_reel.py --preview-animatic --style both

# Full AI animation via Gemini Omni 1.2 Flash
export GEMINI_API_KEY="your-key"
python3 scripts/animate_reel.py --mode keyframes --style both --duration 5 --resolution 1080p

# Restyle any short funny video URL
python3 scripts/animate_reel.py --mode video \
  --source-url "https://www.youtube.com/watch?v=jHjFxJVeCQs" \
  --style anime --start-time 0 --duration 5 --keep-audio
```
