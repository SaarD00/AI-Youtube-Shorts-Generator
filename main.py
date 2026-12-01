import argparse
import asyncio
import os
import shutil
import subprocess
import sys
from datetime import datetime

from dotenv import load_dotenv

from modules.brain import ContentBrain
from modules.asset_manager import AssetManager
from modules.audio import AudioEngine
from modules.composer import Composer
from modules import analytics, trends

load_dotenv()


def clean_cache():
    """
    Safely deletes temporary files.
    Includes a Safety Lock to prevent deleting anything outside the project.
    """
    print("🧹 Cleaning up temporary files...")

    # 1. Define the specific target folders
    folders_to_clean = [
        os.path.join(os.getcwd(), "assets", "audio_clips"),
        os.path.join(os.getcwd(), "assets", "video_clips"),
        os.path.join(os.getcwd(), "assets", "temp")
    ]

    for folder in folders_to_clean:
        # SAFETY CHECK 1: Ensure folder actually exists
        if not os.path.exists(folder):
            continue

        # SAFETY CHECK 2: Double check we are inside our project "assets" folder
        # This prevents the script from ever touching C:\ or System32
        if "assets" not in folder:
            print(f"   🚨 SECURITY ALERT: Skipping {folder} because it looks unsafe!")
            continue

        # Loop through files inside the folder
        for filename in os.listdir(folder):
            file_path = os.path.join(folder, filename)

            try:
                if os.path.isfile(file_path) or os.path.islink(file_path):
                    os.unlink(file_path) # Delete the file
                    print(f"      Deleted: {filename}") # Print so you can see it working
                elif os.path.isdir(file_path):
                    shutil.rmtree(file_path) # Delete subfolders if any
            except Exception as e:
                print(f"   ❌ Failed to delete {file_path}. Reason: {e}")

    print("✨ Workspace clean!")


def preflight(args=None):
    """
    Verifies everything an unattended run depends on. Returns a list of problems;
    an empty list means the pipeline is safe to start.
    """
    problems = []

    if args is not None and args.upload:
        try:
            from modules.publisher import has_credentials
            if not has_credentials():
                problems.append("YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN "
                                "are not set — run authorize_youtube.py once to mint them.")
        except ImportError as e:
            problems.append(f"--upload needs the Google client libraries ({e}). "
                            "Run: pip install -r requirements.txt")

    if not shutil.which("ffmpeg"):
        problems.append("ffmpeg not found on PATH — install it (see README Prerequisites).")
    if not shutil.which("ffprobe"):
        problems.append("ffprobe not found on PATH — it ships with ffmpeg.")

    if not os.getenv("GEMINI_API_KEY"):
        problems.append("GEMINI_API_KEY is not set — add it to your .env file.")
    if not os.getenv("PEXELS_API_KEY") and not os.getenv("PIXABAY_API_KEY"):
        problems.append("PEXELS_API_KEY is not set — add it to your .env file.")

    # Captions need an ffmpeg built with libass. Without it every scene would
    # fail to render, so fall back to no captions rather than to no video.
    if args is not None and not args.no_captions and shutil.which("ffmpeg"):
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                                 capture_output=True, text=True).stdout
        if " subtitles " not in filters:
            print("⚠️ This ffmpeg has no 'subtitles' filter (libass) — rendering without captions.")
            args.no_captions = True

    avatar = os.path.join(os.getcwd(), "assets", "avatar", "avatars.mp4")
    if not os.path.exists(avatar):
        # Not fatal: the composer simply skips avatar injection.
        print(f"⚠️ Avatar clip missing at {avatar} — continuing without avatar injection.")

    return problems


def build_output_name(prefix="short"):
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"


def resolve_language(args):
    """
    --lang wins; otherwise the voice decides (a pt-* voice means Portuguese),
    so picking an English voice in the web UI never reads a Portuguese script.
    """
    if args.lang:
        lang = args.lang
    elif args.voice:
        lang = "pt-BR" if args.voice.lower().startswith("pt-") else "en"
    else:
        lang = "pt-BR"
    voice = args.voice or ("pt-BR-FranciscaNeural" if lang == "pt-BR" else "en-US-AvaNeural")
    return lang, voice


def choose_topic(brain, args, lang):
    if args.topic:
        print(f"🎯 Using provided topic: {args.topic}")
        return {"topic": args.topic, "angle": "", "kind": "evergreen",
                "source": "manual", "trend": ""}
    # Learn from what already performed before picking today's topic.
    analytics.refresh()
    return brain.pick_topic(lang, analytics.insights())


async def generate_one(args):
    """
    Runs the full pipeline once. Returns the final video path, or None on failure.
    """
    lang, voice = resolve_language(args)

    # 1. BRAIN: Pick a trend, research it, write the script
    brain = ContentBrain()
    try:
        choice = choose_topic(brain, args, lang)
        topic = choice["topic"]
        brief, sources = ("", []) if args.no_grounding else brain.research(topic, choice["angle"], lang)
        script = brain.generate_script(topic, lang=lang, angle=choice["angle"],
                                       brief=brief, kind=choice["kind"])
    except Exception as e:
        print(f"❌ Brain Error: {e}")
        return None

    if not script:
        print("❌ Script generation failed.")
        return None

    # 2. AUDIO: Generate Voice
    audio_engine = AudioEngine(voice=voice)
    try:
        script = await audio_engine.process_script(script)
    except Exception as e:
        print(f"❌ Audio Error: {e}")
        return None

    if not script:
        print("❌ No scene produced audio.")
        return None

    # 3. ASSETS: Get Stock Video
    asset_manager = AssetManager()
    assets_map = asset_manager.get_videos(script)

    # 4. COMPOSER: Merge Video + Audio + Captions
    composer = Composer(captions=not args.no_captions, music=not args.no_music, sfx=not args.no_sfx)
    final_scene_paths = composer.render_all_scenes(script, assets_map)

    # 5. STITCH WITH TRANSITIONS, MUSIC AND SFX
    if not final_scene_paths:
        print("❌ Failed to generate any scenes.")
        return None

    output_name = args.output if (args.output and args.runs == 1) else build_output_name()
    final_path = composer.concatenate_with_transitions(
        final_scene_paths, output_name, moods=[scene.get("mood") for scene in script])

    if not final_path:
        return None

    # 6. METADATA: written now, while the topic and script are known, and kept
    # next to the video so any later upload (upload.py, upload_scheduled.py)
    # uses it instead of guessing from the filename.
    trends.record_topic(topic, choice["source"], choice["angle"])
    metadata = brain.generate_metadata(topic, script, lang=lang, trend=choice["trend"])
    from modules.publisher import save_sidecar
    save_sidecar(final_path, {
        "topic": topic,
        "angle": choice["angle"],
        "kind": choice["kind"],
        "trend": choice["trend"],
        "trend_source": choice["source"],
        "hook": script[0]["text"],
        "hook_text": script[0].get("hook_text", ""),
        "lang": lang,
        "voice": voice,
        "metadata": metadata,
        "research_sources": sources,
        "scenes": [{k: scene.get(k) for k in ("text", "visual_1", "visual_2", "mood")}
                   for scene in script],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    })
    print(f"📝 Title: {metadata['title']}")

    # 7. PUBLISH (optional)
    if args.upload:
        try:
            # Imported here so the render-only path never needs the Google
            # client libraries installed.
            from modules.publisher import YouTubeUploader
            YouTubeUploader().upload(
                final_path,
                title=metadata['title'],
                description=metadata['description'],
                tags=metadata['tags'],
                privacy_status=args.privacy,
                language=lang,
            )
        except Exception as e:
            # The video rendered fine; a failed upload should not discard it.
            print(f"❌ Upload Error: {e}")

    if not args.keep_cache:
        clean_cache()

    return final_path


async def main_async(args):
    if args.check:
        problems = preflight(args)
        for problem in problems:
            print(f"❌ {problem}")
        if problems:
            return 1
        print("✅ Preflight passed — ready to run.")
        return 0

    problems = preflight(args)
    if problems:
        for problem in problems:
            print(f"❌ {problem}")
        return 1

    produced = []
    for run_index in range(args.runs):
        if args.runs > 1:
            print(f"\n===== RUN {run_index + 1}/{args.runs} =====")
        print("🚀 STARTING AUTOMATION...")

        try:
            final_path = await generate_one(args)
        except Exception as e:
            print(f"❌ Unexpected failure: {e}")
            final_path = None

        if final_path:
            produced.append(final_path)
        elif args.fail_fast:
            print("🛑 Stopping: --fail-fast is set.")
            break

    print(f"\n📦 Produced {len(produced)}/{args.runs} video(s).")
    for path in produced:
        print(f"   • {path}")

    # Non-zero exit tells cron/CI the run needs attention.
    return 0 if len(produced) == args.runs else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="AutoShorts AI — generate faceless YouTube Shorts end-to-end."
    )
    parser.add_argument("--topic", help="Skip the AI topic picker and use this topic.")
    parser.add_argument("--runs", type=int, default=1, help="How many videos to generate (default: 1).")
    parser.add_argument("--lang", choices=["pt-BR", "en"],
                        help="Language for voiceover and script (default: from --voice, else pt-BR).")
    parser.add_argument("--voice", help="edge-tts voice (default: Francisca for pt-BR, Ava for en).")
    parser.add_argument("--output", help="Output filename for a single run (default: timestamped).")
    parser.add_argument("--keep-cache", action="store_true", help="Keep intermediate audio/video files.")
    parser.add_argument("--fail-fast", action="store_true", help="Stop the batch on the first failed run.")
    parser.add_argument("--check", action="store_true", help="Run preflight checks and exit.")
    parser.add_argument("--no-captions", action="store_true", help="Skip the burned-in word-by-word captions.")
    parser.add_argument("--no-music", action="store_true", help="Skip background music from assets/music.")
    parser.add_argument("--no-sfx", action="store_true", help="Skip the whoosh on scene transitions.")
    parser.add_argument("--no-grounding", action="store_true",
                        help="Write the script without Google Search research (saves grounded-request quota).")
    parser.add_argument("--upload", action="store_true", help="Upload each finished video to YouTube.")
    parser.add_argument("--privacy", choices=("private", "unlisted", "public"), default="private",
                        help="Privacy status for uploads (default: private).")

    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
