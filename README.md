# 🎬 AutoShorts AI: The Automated Faceless Video Generator

![Views](https://komarev.com/ghpvc/?username=SaarD00-AI-Youtube-Shorts-Generator&style=for-the-badge&color=blue)


**AutoShorts AI** is a Python pipeline that creates viral-style "Faceless" YouTube Shorts and TikToks from a topic. It handles the production chain: AI topic/script generation, voiceover generation, stock footage sourcing, and FFmpeg editing with transitions and avatar injection.

---

## ✨ Key Features

- **📈 Real trends, not guesses:** Pulls today's rising searches from Google Trends, top stories from Google News and (optionally) YouTube's trending chart, then has Gemini pick the trend with the best explainer angle for your niche — skipping crime, politics and tragedies. Topics are never repeated within 60 days.
- **🔎 Fact-checked scripts:** Researches the chosen topic with Gemini's Google Search grounding, so a video about this week's news states real numbers and dates.
- **🪝 Hooks that stop the scroll:** Gemini writes 5 hooks and uses the strongest, shows it as a big on-screen title for the first seconds, and ends the script on a line that loops back into the opening.
- **💬 Word-by-word captions:** Burned-in captions in 2-3 word chunks with the spoken word highlighted, timed from the TTS word boundaries. Most Shorts are watched muted.
- **🎵 Music and sound design:** Background music picked by mood from `assets/music`, ducked under the voice, plus a whoosh on every transition.
- **🗣️ Voiceovers:** Generates narration with `edge-tts` (Portuguese or English).
- **🎞️ Dual-Visual System:** Downloads **two distinct stock videos** per scene from **Pexels** (with **Pixabay** as fallback), never the same clip twice in one video.
- **✂️ FFmpeg Editing:** Syncs video to audio, cuts every scene in half (A/B split), and randomly applies `xfade` transitions between scenes.
- **📊 Learns from your channel:** Reads each upload's views and retention from YouTube Analytics and tells the topic picker which kinds of videos held viewers.
- **🤖 Random Avatar Injection:** Inserts your "Avatar/Mascot" video into random middle scenes to build channel identity.
- **🪟 Windows Ready:** Uses `yuv420p` and `faststart` so the files play everywhere.

---

## 📂 Project Structure

```text
AutoShorts-AI/
│
├── assets/
│   ├── final/               # 🏆 Finished videos + a .json of metadata per video
│   ├── avatar/avatars.mp4   # ⚠️ Your avatar clip
│   ├── music/               # Optional: background tracks, or music/<mood>/ subfolders
│   ├── sfx/                 # Optional: your own transition sounds (else one is synthesized)
│   ├── fonts/               # Optional: caption fonts (.ttf), used with CAPTION_FONT
│   ├── topic_history.json   # Topics already covered (auto)
│   └── performance.json     # Channel stats per video (auto)
│
├── modules/
│   ├── trends.py            # Trend sources (Google Trends, News, YouTube, Reddit)
│   ├── brain.py             # Topic picker, research, scriptwriter, metadata (Gemini)
│   ├── audio.py             # Voice + word timings (edge-tts)
│   ├── captions.py          # Word-by-word caption files (.ass)
│   ├── asset_manager.py     # Pexels/Pixabay downloader (Dual-Visual logic)
│   ├── composer.py          # FFmpeg editor: captions, transitions, music, SFX
│   ├── publisher.py         # The YouTube uploader every script uses
│   ├── analytics.py         # YouTube Analytics feedback loop
│   └── metadata_generator.py# Metadata for older videos without a .json
│
├── main.py                  # Generate (and optionally upload) videos
├── daily_pipeline.py        # Generate N videos then upload them (cron on a VM)
├── upload.py                # Upload what is in assets/final, interactively
├── upload_scheduled.py      # Upload the next N pending videos (cron)
├── webapp.py                # Phone-friendly web UI
└── authorize_youtube.py     # One-time YouTube OAuth
```

---

## 🛠️ Prerequisites

1. **Python 3.10+** installed.
2. **FFmpeg** installed and added to your system PATH.

- _Windows:_ `winget install ffmpeg` (or download from [ffmpeg.org](https://ffmpeg.org/download.html)).
- _Verify:_ Type `ffmpeg -version` in your terminal.

3. **API Keys:**

- **Google Gemini API Key** (Free tier available).
- **Pexels API Key** (Free).
- No Ngrok token is required for the default voiceover path. The current pipeline uses `edge-tts`.

---

## 🚀 Installation

### 1. Clone the Repository

```bash
git clone https://github.com/yourusername/AutoShorts-AI.git
cd AutoShorts-AI

```

### 2. Install Dependencies

```bash
pip install -r requirements.txt

```

### 3. Environment Setup

Create the required folders and add your avatar:

1. Create folder: `assets/avatar`
2. Place your avatar video inside and name it: `avatars.mp4`

### 4. Configure API Keys

Copy `.env.example` to `.env` and fill in your key:

```bash
cp .env.example .env
```

Required:

- `GEMINI_API_KEY` for script generation
- `PEXELS_API_KEY` for stock video search/download

Optional (all free):

- `PIXABAY_API_KEY` — second footage source.
- `YOUTUBE_API_KEY` — adds YouTube's trending chart to the trend sources.
- `CHANNEL_NICHE` — what your channel covers; the picker only rides trends that fit it.
- `GEMINI_MODEL` to override the default `gemini-3.5-flash` model.

See `.env.example` for the rest (trend sources, caption font, music volume).

### 5. Music (optional)

Drop royalty-free tracks (e.g. from the YouTube Audio Library or Pixabay Music)
into `assets/music/`. To match the video's mood, use subfolders named
`mysterious`, `epic`, `upbeat`, `dramatic` or `calm`. Without music the video is
rendered with voice and transition sounds only.

---

## 🎮 How to Run

### Generate Video

Run the main script:

```bash
python main.py

```

1. It collects today's trends, picks one with a good angle for your niche, researches it, writes the script, generates the audio, downloads stock footage, and edits the video with captions and music.
2. The final video is saved to `assets/final/` with a timestamped name (e.g. `short_20260812_193000.mp4`), next to a `.json` holding its topic, script and YouTube title/description/tags.

### Automated / Unattended Runs

`main.py` is fully non-interactive and returns a non-zero exit code when a run
fails, so it drops straight into cron, systemd timers, or CI.

```bash
# Verify keys, ffmpeg and assets without generating anything
python main.py --check

# Pin the topic instead of letting the AI choose one
python main.py --topic "Why the Sahara was once green"

# Batch: produce 3 videos in one invocation
python main.py --runs 3

# English video with a UK voice and a fixed output name
python main.py --lang en --voice en-GB-SoniaNeural --output daily_short.mp4

# See today's trend candidates without generating anything
python -m modules.trends
```

| Flag | Purpose |
| --- | --- |
| `--topic` | Skip the AI topic picker and use your own topic. |
| `--runs N` | Generate N videos in one invocation (default `1`). |
| `--lang` | `pt-BR` or `en`. Default: follows `--voice`, else `pt-BR`. |
| `--voice` | Any `edge-tts` voice (default: Francisca for pt-BR, Ava for en). |
| `--no-captions` | Skip the burned-in captions. |
| `--no-music` / `--no-sfx` | Skip background music / transition whooshes. |
| `--no-grounding` | Write the script without Google Search research. |
| `--output` | Output filename for a single run (default: timestamped). |
| `--keep-cache` | Keep intermediate audio/video files instead of cleaning them. |
| `--fail-fast` | Stop a batch at the first failed run. |
| `--check` | Run preflight checks (ffmpeg, API keys, avatar) and exit. |
| `--upload` | Upload each finished video to YouTube (see below). |
| `--privacy` | `private` (default), `unlisted`, or `public` for uploads. |

Schedule a daily short with cron:

```cron
0 9 * * * cd /path/to/AutoShorts-AI && /usr/bin/python3 main.py >> run.log 2>&1
```

---

## 📱 Web Interface

`webapp.py` is a phone-friendly UI over the same pipeline: pick a topic and a
voice, watch the log live, then play or download the finished MP4 straight to
your device.

```bash
pip install -r requirements.txt

# Local only
python webapp.py

# Reachable from your phone on the same network
APP_PASSWORD=pick-something python webapp.py --host 0.0.0.0 --port 8000
```

Then open `http://<your-computer-ip>:8000` on the phone.

- One run at a time — rendering saturates the CPU, so a second concurrent run
  would only make both slower. Starting one while another is going returns a
  clear error instead of queueing silently.
- **`--host` other than `127.0.0.1` requires `APP_PASSWORD`.** The server
  refuses to start otherwise: anyone who found the URL could spend your Gemini
  and Pexels quota.
- Set `FLASK_SECRET_KEY` too, otherwise the signing key is regenerated on every
  restart and you get logged out.

### Docker

```bash
cp .env.example .env      # fill in the keys, APP_PASSWORD and FLASK_SECRET_KEY
docker compose up -d
```

The image ships its own ffmpeg and serves the app with gunicorn. A few things
are deliberate:

- The port is published on `127.0.0.1` only. Put Caddy, nginx, or a Cloudflare
  Tunnel in front rather than exposing the container directly.
- **One worker.** The job state that tracks a running render lives in process
  memory, so a second worker would report "idle" while a render is going.
- `assets/final` is a volume, so finished videos survive a rebuild, and
  `assets/avatar` is mounted read-only.
- Compose refuses to start without `APP_PASSWORD` and `FLASK_SECRET_KEY` set.

Note that a container is not where you want a *scheduled* run — for that use the
GitHub Actions workflow or cron on the host, both of which call `main.py`
directly.

To reach it from outside your network, put it behind a tunnel
(`cloudflared tunnel --url http://localhost:8000`, `ngrok http 8000`) or a
reverse proxy with HTTPS — with `APP_PASSWORD` set, since the app has no other
protection.

---

## 🤖 Claude Code on the web

`.claude/hooks/session-start.sh` prepares a remote session automatically:
installs ffmpeg, installs the Python dependencies, and appends the agent
proxy's CA to certifi — `edge-tts` pins certifi's bundle directly, so without
that last step every voiceover fails TLS verification and no audio is produced.

The hook only runs when `CLAUDE_CODE_REMOTE=true`, so local machines are left
alone. Put `GEMINI_API_KEY` and `PEXELS_API_KEY` in the environment config and a
session comes up ready to run `python main.py`.

---

## 📺 Auto-Upload to YouTube

With `--upload`, the pipeline writes the title, description and tags with Gemini
and publishes the finished short straight to your channel. Uploading needs OAuth,
not just an API key, so there is a one-time browser step.

### 1. Create OAuth credentials

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project.
2. Enable **YouTube Data API v3**.
3. **APIs & Services → Credentials → Create OAuth client ID → Desktop app**.
4. Copy the client ID and client secret.

### 2. Mint a refresh token (once, on a machine with a browser)

```bash
python authorize_youtube.py --client-id XXX --client-secret YYY
```

It opens the Google consent screen and prints three values. Besides uploading,
it asks for read-only analytics access, which the feedback loop uses. If you
minted a token before this was added, run it again. Put them in your
`.env` for local runs, or add them as repository secrets (`YOUTUBE_CLIENT_ID`,
`YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN`) for the Actions workflow.

### 3. Run

```bash
python main.py --upload                      # publishes as private
python main.py --upload --privacy unlisted
python main.py --runs 3 --upload             # batch, each one uploaded
```

### ⚠️ Things that will bite you

- **Uploads default to `private`.** An unverified Google Cloud project has its
  uploads forced private by YouTube regardless of what you pass, so treat
  `--privacy public` as taking effect only after your app is verified.
- **A project in "Testing" mode expires its refresh token after 7 days.** Move
  the OAuth consent screen from *Testing* to *In production* to get a
  long-lived token, otherwise the scheduled workflow starts failing weekly.
- **Quota.** An upload costs 1600 units against a default daily quota of 10,000,
  so roughly **6 uploads per day** before the API starts refusing.
- Every uploader (`main.py --upload`, `upload.py`, `upload_scheduled.py`) uses
  the same credentials and the same `assets/final/upload_history.json`, so a
  video is never uploaded twice. An old `token.pickle` still works for uploads.
- A failed upload never discards the video — the MP4 stays in `assets/final/`
  and the workflow still publishes it as an artifact.

---

## 📊 Learning from Results

Once a few uploads are at least 2 days old, each run reads their views and
average percentage watched from YouTube Analytics (at most once a day) and gives
the topic picker the best and worst performers. Retention is what makes YouTube
push a Short, so that is what it ranks by. To see the report yourself:

```bash
python -m modules.analytics
```

---

## 🧩 Module Breakdown

### `trends.py` (The Scout)

- Collects candidates from Google Trends (RSS), Google News (top, science, technology) and, with keys, YouTube trending and Reddit. Any source that fails is skipped.

### `brain.py` (The Writer)

- **Topic:** Gemini picks the trend with the best safe explainer angle for `CHANNEL_NICHE`, avoiding topics from the last 60 days and leaning on what performed well.
- **Research:** a grounded Google Search call builds a fact sheet the script must stick to.
- **Script:** 6-7 fast scenes for news, 8-9 for evergreen topics; best of 5 hooks; loop ending; two visual keywords and a mood per scene.

### `audio.py` (The Voice)

- Generates MP3 clips with `edge-tts` and records when each word is spoken, for the captions.

### `captions.py` (The Subtitler)

- Writes an `.ass` file per scene: 2-3 word chunks, current word highlighted, and the hook title over the first seconds of scene 1.

### `asset_manager.py` (The Librarian)

- Searches Pexels (then Pixabay) for **portrait** videos, two per scene, never reusing a clip, and skips 4K files when an HD one exists.

### `composer.py` (The Editor)

- **Scene Processing:** Video A for the first half of the narration, Video B for the second, captions burned in.
- **Avatar Injection:** Replaces random middle scenes with your avatar loop.
- **Stitching:** `xfade` transitions, whooshes on each cut, background music ducked under the voice. If the mix fails on an older FFmpeg, it re-renders with voice only.

---

## ⚠️ Troubleshooting

**Q: The video is black or corrupt (0x80004005 error).**

- **Fix:** This is usually a Windows codec issue. The updated `composer.py` forces `pix_fmt='yuv420p'`. Try opening the file with VLC Media Player.

**Q: There are no captions.**

- **Fix:** Your FFmpeg was built without libass (`ffmpeg -filters` has no `subtitles`). The run prints a warning and continues without captions. The gyan.dev builds on Windows and the apt package on Linux include it.

**Q: Captions use the wrong font.**

- **Fix:** Set `CAPTION_FONT` to a font installed on the machine, or put a `.ttf` in `assets/fonts/` and set `CAPTION_FONT` to its family name.

**Q: "Avatar file missing" error.**

- **Fix:** Ensure your folder structure is exactly `assets/avatar/avatars.mp4`.

**Q: The audio is silent or fails.**

- **Fix:** Check your internet connection and that `edge-tts` is installed from `requirements.txt`.

**Q: FFmpeg error "Exec format error" or "not found".**

- **Fix:** Ensure FFmpeg is installed and accessible from your command line.

---

## 📜 License

This project is open-source. Feel free to modify and build your own automation empire!
