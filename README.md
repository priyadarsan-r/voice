# Animated Viral Meme Reels (10–60s)

Automated pipeline that turns famous funny internet videos into vertical
`9:16` animated Instagram Reels on **GitHub Actions** — no manual work per
video. Every original clip is **10–60 seconds**, and the animated output is
kept inside the same 10–60s range.

## How the automation works

1. **Catalog:** `data/clips.json` holds a queue of famous funny clips
   (Sneezing Baby Panda, Surprised Kitty, Keyboard Cat, Fenton, Kazoo Kid,
   Harlem Shake, Me at the zoo, …). Each entry was checked against the source
   metadata when added: the original is 10–60s. Clips outside that range
   (Otters Holding Hands at 101s, Dramatic Chipmunk at 5s, …) are deliberately
   not in the catalog.
2. **Schedule:** the workflow runs **daily at 09:00 IST** (03:30 UTC), and
   also when the pipeline code or catalog changes.
3. **Rotation:** each run renders the next unrendered catalog clip
   (`--auto-next`), trying up to 3 clips so one dead link never wastes a day,
   then commits `data/state.json` so the next run moves on to a new video
   instead of repeating one. Failed clips are recorded with their error.
4. **Strict duration rule:** the downloaded original is re-checked before
   rendering; anything outside 10–60s is refused in catalog mode, and the
   final MP4 is verified with `ffprobe`.
5. **Delivery:** the animated MP4, the trimmed original, `manifest.json` and a
   ready-to-post `caption.txt` are uploaded as workflow artifacts (30 days)
   and published as a **GitHub Release** (`reel-YYYYMMDD-<clip_id>`) for a
   durable download link.

## Two animation engines

- **`code` (no API key required):** real frame-by-frame **OpenCV + NumPy**
  cartoon/anime animation — multi-pass bilateral cel-shading, color
  quantization, adaptive ink outlines, vibrant color grading, vertical `9:16`
  blurred-canvas framing, a top badge with the clip's hook line, and subtle
  punchline zoom synced to audio energy peaks, preserving the original audio.
- **`gemini` (when `GEMINI_API_KEY` secret is set):** **Gemini Omni 1.2
  Flash** (`gemini-omni-1.2-flash`) generative video-to-video animation.
  Videos longer than 15s are split into `<=15s` chunks, animated individually
  and concatenated back into one seamless 10–60s Reel. Note: Omni has no free
  tier (about $0.07/second at 720p), so a 20s reel costs roughly $1.40.
- **`auto` (default):** `gemini` when `GEMINI_API_KEY` is configured, `code`
  otherwise. If Gemini fails in auto mode, the run falls back to the code
  engine instead of producing nothing (the manifest records the fallback).

> To use the paid AI engine, add `GEMINI_API_KEY` under
> **Settings → Secrets and variables → Actions**. Without it, everything runs
> free on the code engine.

### YouTube bot checks on Actions runners

YouTube often answers datacenter IPs (including GitHub Actions) with
"Sign in to confirm you're not a bot". The pipeline fights this in layers:
archive.org mirrors are listed first for clips that have one (no bot check),
yt-dlp retries with several player clients, and the workflow starts a
bgutil PO-token provider sidecar. If a clip still cannot be downloaded, the
run moves to the next catalog clip and records the failure in
`data/state.json` instead of producing nothing.

For the remaining YouTube-only clips, the reliable extra layer is a cookies
file: export `cookies.txt` from a browser signed in to a **throwaway** Google
account (never your main account — it can get flagged), base64-encode it
(`base64 -w 0 cookies.txt`) and store it as the `YOUTUBE_COOKIES` Actions
secret. Cookies expire and need refreshing occasionally.

## Running manually

- **Actions → Animate Funny Video Reel → Run workflow**
- Leave `clip_id` and `source_video_url` blank to render the next catalog clip,
  set `clip_id` (e.g. `sneezing_baby_panda`) for a specific one, or paste any
  custom 10–60s `source_video_url`.
- Pick `engine` (`auto`/`code`/`gemini`), `style`
  (`auto`/`anime`/`comic`/`3d`/`claymation`/`both`), `duration`
  (`0` = keep the full clip, or explicit `10`–`60`).

## Adding new clips

Append an entry to `data/clips.json` with a unique `id`, `title`, `year`,
`expected_duration` (must be 10–60), `style`, `badge` (short hook shown on the
reel), `hook` (first caption line) and one or more `sources` (fallback URLs
are tried in order). The rotation picks it up automatically once earlier clips
are done.

## Local usage

```bash
pip install -r requirements.txt

# Validate config and see which clip is next
python3 scripts/animate_reel.py --auto-next --dry-run

# Render the next catalog clip (free code engine)
python3 scripts/animate_reel.py --auto-next --engine code

# Render one specific catalog clip
python3 scripts/animate_reel.py --clip-id sneezing_baby_panda --engine code

# Animate a custom 10-60s funny video URL
python3 scripts/animate_reel.py \
  --source-url "https://www.youtube.com/watch?v=0Bmhjf0rKe8" \
  --style comic --duration 0 --aspect-ratio 9:16

# Tests (catalog/state/duration rules)
python3 -m unittest discover -s tests
```

## Posting

Generation is fully automatic. Posting to the new Instagram profile is not
wired up yet — that needs the profile created plus its own Instagram user ID
and access token stored as Actions secrets (never reuse another account's
token). Until then, download the day's MP4 + `caption.txt` from the Release
and post it, or ask for the publish step to be added.
