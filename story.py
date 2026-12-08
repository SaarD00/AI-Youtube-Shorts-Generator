"""
Parkour-story Shorts: a made-up "crazy story" narrated over Minecraft parkour
gameplay, for a second YouTube channel.

Same review flow as main.py (see CLAUDE.md):

    python story.py --from-file my_story.json                     # 1. a story you (or Claude) wrote
    python story.py --script-only [--runs N] [--premise "..."]   # 1. or Gemini, with USE_GEMINI=1
    # 2. review assets/scripts/story_<timestamp>.json, set "approved": true
    python story.py --script assets/scripts/story_<timestamp>.json  # 3. render
    python story.py --upload assets/final_parkour/<name>.mp4        # 4. upload, after the frame check

Gameplay comes from your own recordings in assets/backgrounds/parkour. The
voice is the same as the main channel's (ElevenLabs if configured, else edge-tts).
Uploads go to the channel profile in STORY_CHANNEL (default "parkour"): run
`python authorize_youtube.py --channel parkour` once with the new account.
"""
import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

from dotenv import load_dotenv

load_dotenv(".env")

from main import clean_cache, configured, resolve_language  # noqa: E402
from modules.audio import AudioEngine  # noqa: E402
from modules.brain import GEMINI_OFF, gemini_enabled  # noqa: E402
from modules.story import (SCRIPTS_DIR, TEMPLATE, StoryWriter, build_description,  # noqa: E402
                           check_story, make_draft, record_story, sanitize_scenes, word_count)
from modules.story_composer import DEFAULT_BACKGROUND_DIR, StoryComposer, background_clips  # noqa: E402


def story_channel():
    return (os.getenv("STORY_CHANNEL") or "parkour").strip().lower()


def save_draft(draft):
    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    path, n = os.path.join(SCRIPTS_DIR, f"story_{stamp}.json"), 1
    while os.path.exists(path):  # two drafts in the same second
        n += 1
        path = os.path.join(SCRIPTS_DIR, f"story_{stamp}_{n}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)
    return path


def load_draft(path):
    with open(path, encoding="utf-8") as f:
        draft = json.load(f)
    if draft.get("template") != TEMPLATE:
        raise ValueError(f"{path} is not a parkour-story draft; render it with main.py.")
    if draft.get("approved") is not True:
        raise ValueError(f'{path} is not approved yet. Review the story, then set "approved": true.')
    if draft.get("rendered_to"):
        raise ValueError(f"{path} was already rendered to {draft['rendered_to']}. "
                         'Remove "rendered_to" from it to render it again.')
    draft["scenes"] = sanitize_scenes(draft.get("scenes"))
    if len(draft["scenes"]) < 2:
        raise ValueError(f"{path} has no usable scenes.")
    return draft


def print_draft(draft, path):
    print(f"\n📜 STORY FOR REVIEW — {draft['premise']}")
    print(f"   Title: {draft['metadata']['title']}   Mood: {draft['mood']}   "
          f"Words: {word_count(draft['scenes'])}")
    for scene in draft["scenes"]:
        print(f"   {scene['id']}. {scene['text']}")
    for problem in draft.get("checks") or []:
        print(f"   ⚠️ {problem}")
    print(f"\n📝 Draft saved for review: {path}")
    print('   Edit it if needed, set "approved": true, then render it with:')
    print(f'   python story.py --script "{path}"')


def preflight(args):
    problems = []
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        problems.append("ffmpeg/ffprobe not found on PATH.")
    if args.script_only and not gemini_enabled():
        problems.append(GEMINI_OFF)
    elif args.script_only and not configured("GEMINI_API_KEY"):
        problems.append("GEMINI_API_KEY is not set — add it to your .env file.")
    if args.script and not background_clips(args.background):
        problems.append(f"No gameplay clips in {args.background}. Record Minecraft parkour "
                        "(HUD hidden with F1) and put the .mp4 files there.")
    if args.script and not args.no_captions and shutil.which("ffmpeg"):
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                                 capture_output=True, text=True).stdout
        if " subtitles " not in filters:
            print("⚠️ This ffmpeg has no 'subtitles' filter (libass) — rendering without captions.")
            args.no_captions = True
    return problems


async def render(args):
    try:
        draft = load_draft(args.script)
    except (OSError, ValueError) as e:
        print(f"❌ {e}")
        return None
    problems = check_story(draft["scenes"])
    for problem in problems:
        print(f"   ⚠️ {problem}")

    args.lang = args.lang or draft.get("lang")
    _, voice = resolve_language(args)
    engine = AudioEngine(voice=voice)
    scenes = await engine.process_script(draft["scenes"])
    if len(scenes) != len(draft["scenes"]):
        # A story with a missing sentence no longer makes sense.
        print("❌ Not every sentence got a voice; not rendering a story with gaps.")
        return None

    composer = StoryComposer(background_dir=args.background, captions=not args.no_captions,
                             music=not args.no_music)
    name = args.output or f"story_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
    final_path, background = composer.render(scenes, draft["scenes"][0]["text"], name,
                                             mood=draft.get("mood"))
    if not final_path:
        return None

    metadata = {
        "title": draft["metadata"]["title"],
        "description": build_description(draft),
        "tags": draft["metadata"].get("tags") or [],
        "language": draft.get("lang") or "en",
    }
    from modules.publisher import save_sidecar
    save_sidecar(final_path, {
        "template": TEMPLATE,
        "channel": story_channel(),
        "premise": draft["premise"],
        "lang": draft.get("lang"),
        "voice": engine.voice_label,
        "background": background,
        "metadata": metadata,
        "scenes": [s["text"] for s in draft["scenes"]],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    })
    record_story(draft["premise"], metadata["title"], draft.get("genre", ""))

    draft["rendered_to"] = os.path.basename(final_path)
    with open(args.script, "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)
    print(f"📝 Title: {metadata['title']}")
    print(f"   Check the frames, then upload with: python story.py --upload \"{final_path}\"")

    if not args.keep_cache:
        clean_cache()
    return final_path


def upload(args):
    from modules.publisher import YouTubeUploader, load_sidecar, uploaded_filenames
    channel = story_channel()
    side = load_sidecar(args.upload)
    if not side or side.get("template") != TEMPLATE:
        print(f"❌ {args.upload} has no parkour-story sidecar (.json next to it).")
        return 1
    if os.path.basename(args.upload) in uploaded_filenames(channel):
        print(f"❌ {os.path.basename(args.upload)} was already uploaded to '{channel}'.")
        return 1
    meta = side["metadata"]
    try:
        result = YouTubeUploader(channel=channel).upload(
            args.upload, meta["title"], meta["description"], meta.get("tags"),
            privacy_status=args.privacy, language=meta.get("language"))
    except RuntimeError as e:
        print(f"❌ {e}")
        return 1
    return 0 if result else 1


def draft_from_file(args):
    """Makes a review draft from a story written by hand (or by Claude) instead of Gemini."""
    try:
        with open(args.from_file, encoding="utf-8") as f:
            data = json.load(f)
        lang = args.lang or data.get("lang") or "en"
        draft = make_draft(data, lang=lang, premise=args.premise, author=data.get("author") or "claude")
    except (OSError, ValueError) as e:
        print(f"❌ {args.from_file}: {e}")
        return 1
    draft["channel"] = story_channel()
    path = save_draft(draft)
    print_draft(draft, path)
    return 0


async def main_async(args):
    if args.upload:
        return upload(args)
    if args.from_file:
        return draft_from_file(args)
    problems = preflight(args)
    for problem in problems:
        print(f"❌ {problem}")
    if problems:
        return 1

    if args.script:
        return 0 if await render(args) else 1

    lang, _ = resolve_language(args)
    made = 0
    for run in range(args.runs):
        if args.runs > 1:
            print(f"\n===== STORY {run + 1}/{args.runs} =====")
        try:
            draft = StoryWriter().write(lang=lang, premise=args.premise)
        except Exception as e:
            print(f"❌ Story Error: {e}")
            continue
        draft["channel"] = story_channel()
        path = save_draft(draft)
        print_draft(draft, path)
        made += 1
    print(f"\n📦 Produced {made}/{args.runs} story draft(s).")
    return 0 if made == args.runs else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Parkour-story Shorts: a made-up story over Minecraft parkour.")
    parser.add_argument("--from-file", metavar="STORY_JSON",
                        help="Make a review draft from a story you wrote: JSON with premise, mood, "
                             "scenes (list of sentences, the first is the hook), title, teaser, tags.")
    parser.add_argument("--script-only", action="store_true",
                        help="Have Gemini write story drafts to assets/scripts for review and stop "
                             "(needs USE_GEMINI=1).")
    parser.add_argument("--script", metavar="DRAFT_JSON",
                        help='Render a reviewed story draft (it must have "approved": true).')
    parser.add_argument("--upload", metavar="VIDEO",
                        help="Upload a rendered story video to the story channel (STORY_CHANNEL).")
    parser.add_argument("--privacy", choices=("private", "unlisted", "public"), default="public",
                        help="Privacy status for --upload (default: public).")
    parser.add_argument("--premise", help="Build the story on this premise instead of a random kind of story.")
    parser.add_argument("--runs", type=int, default=1, help="How many drafts to write (default: 1).")
    parser.add_argument("--lang", choices=["pt-BR", "en"], help="Story language (default: en).")
    parser.add_argument("--voice", help="edge-tts voice (default: the main channel's voice).")
    parser.add_argument("--background", default=DEFAULT_BACKGROUND_DIR,
                        help=f"Folder of gameplay recordings (default: {DEFAULT_BACKGROUND_DIR}).")
    parser.add_argument("--output", help="Output file name (default: story_<timestamp>.mp4).")
    parser.add_argument("--no-music", action="store_true", help="Skip background music from assets/music.")
    parser.add_argument("--no-captions", action="store_true", help="Skip the burned-in captions.")
    parser.add_argument("--keep-cache", action="store_true", help="Keep intermediate audio files.")
    args = parser.parse_args(argv)
    modes = sum(bool(x) for x in (args.from_file, args.script_only, args.script, args.upload))
    if modes != 1:
        parser.error("choose exactly one of --from-file STORY, --script-only, --script DRAFT or --upload VIDEO")
    if args.runs < 1 or (args.runs != 1 and not args.script_only):
        parser.error("--runs only applies to --script-only")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
