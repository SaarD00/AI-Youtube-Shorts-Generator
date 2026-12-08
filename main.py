import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

from dotenv import load_dotenv

from modules.brain import GEMINI_OFF, ContentBrain, gemini_enabled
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


def configured(name):
    """True when an env var holds a real value, not empty or a .env.example placeholder."""
    value = (os.getenv(name) or "").strip()
    return bool(value) and not value.startswith("your_")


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

    # Only an approved draft (--script) renders without Gemini writing the script.
    writes_script = args is None or not args.script
    if writes_script and not gemini_enabled():
        problems.append(f"{GEMINI_OFF} Render a reviewed draft with --script instead.")
    elif writes_script and not configured("GEMINI_API_KEY"):
        problems.append("GEMINI_API_KEY is not set — add it to your .env file.")
    if not configured("PEXELS_API_KEY") and not configured("PIXABAY_API_KEY"):
        problems.append("No footage source: set PIXABAY_API_KEY (free at pixabay.com/api/docs) "
                        "or PEXELS_API_KEY in your .env file.")

    # Captions need an ffmpeg built with libass. Without it every scene would
    # fail to render, so fall back to no captions rather than to no video.
    if args is not None and not args.no_captions and shutil.which("ffmpeg"):
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                                 capture_output=True, text=True).stdout
        if " subtitles " not in filters:
            print("⚠️ This ffmpeg has no 'subtitles' filter (libass) — rendering without captions.")
            args.no_captions = True

    if configured("ELEVENLABS_API_KEY") and not configured("ELEVENLABS_VOICE_ID"):
        print("⚠️ ELEVENLABS_API_KEY is set but ELEVENLABS_VOICE_ID is empty — using the free edge-tts voice.")

    avatar = os.path.join(os.getcwd(), "assets", "avatar", "avatars.mp4")
    if not os.path.exists(avatar):
        # Not fatal: the composer simply skips avatar injection.
        print(f"⚠️ Avatar clip missing at {avatar} — continuing without avatar injection.")

    return problems


def build_output_name(prefix="short"):
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"


def resolve_language(args):
    """
    English unless --lang asks for Portuguese. The voice is --voice, else
    VOICE from .env, else the language's default. A Portuguese voice without
    --lang pt-BR is swapped for the English default, so it never reads an
    English script with the wrong accent.
    """
    if not args.voice:
        env_voice = (os.getenv("VOICE") or "").strip()
        # VOICE is for the default (English) videos; a pt-BR run keeps Francisca.
        if env_voice and not (args.lang == "pt-BR" and env_voice.lower().startswith("en-")):
            args.voice = env_voice
    if args.lang:
        lang = args.lang
    elif args.voice:
        lang = "en"
        if args.voice.lower().startswith("pt-"):
            print(f"⚠️ {args.voice} is a Portuguese voice; videos are in English, so using en-US-AvaNeural.")
            args.voice = None
    else:
        lang = "en"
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


SCRIPTS_DIR = os.path.join(os.getcwd(), "assets", "scripts")


def write_script(args, lang):
    """
    Picks the topic, researches it and writes the script. Returns a draft
    dict (everything the render needs), or None on failure.
    """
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

    return {
        "approved": False,
        "topic": topic,
        "angle": choice["angle"],
        "kind": choice["kind"],
        "trend": choice["trend"],
        "trend_source": choice["source"],
        "lang": lang,
        "research_brief": brief,
        "research_sources": sources,
        "scenes": script,
    }


def draft_from_file(path, lang=None):
    """
    A review draft from a script written by hand (or by Claude) instead of
    Gemini. The file has the fields Gemini's script has (subject, main_point,
    hook_text, key_text, main_point_scene, scenes) plus topic, angle, kind,
    research_brief, research_sources and, optionally, metadata (title,
    description, tags) so the render does not ask Gemini for those either.
    Returns (draft, problems); raises ValueError if it has no usable scenes.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    brain = ContentBrain()
    parsed = brain._parse_draft(data)
    if not parsed:
        raise ValueError("the script has no usable scenes")
    kind = data.get("kind") or "evergreen"
    problems = brain._check_script(parsed, kind)
    if not str(data.get("topic") or "").strip():
        problems.append("topic is missing.")
    if not str(data.get("research_brief") or "").strip():
        problems.append("research_brief is empty: the facts cannot be checked.")
    scenes = brain._finalize(parsed)

    draft = {
        "approved": False,
        "author": data.get("author") or "claude",
        "topic": str(data.get("topic") or parsed["subject"] or scenes[0]["text"]).strip(),
        "angle": str(data.get("angle") or "").strip(),
        "kind": kind,
        "trend": str(data.get("trend") or "").strip(),
        "trend_source": data.get("trend_source") or "manual",
        "lang": lang or data.get("lang") or "en",
        "research_brief": str(data.get("research_brief") or "").strip(),
        "research_sources": data.get("research_sources") or [],
        "scenes": scenes,
        "checks": problems,
    }
    if data.get("fact_check"):
        draft["fact_check"] = data["fact_check"]
    meta = data.get("metadata") or {}
    if str(meta.get("title") or "").strip():
        draft["metadata"] = {
            "title": str(meta["title"]).strip(),
            "description": str(meta.get("description") or "").strip(),
            "tags": [str(t).strip() for t in (meta.get("tags") or []) if str(t).strip()],
        }
    elif gemini_enabled():
        problems.append("metadata.title is missing: Gemini will write the title at render time.")
    else:
        problems.append("metadata is missing: add a title, description and tags before rendering.")
    return draft, problems


def written_metadata(draft, lang):
    """The title/description/tags written into the draft, or None to have Gemini write them."""
    meta = draft.get("metadata") or {}
    if not str(meta.get("title") or "").strip():
        return None
    description = str(meta.get("description") or "").strip() or draft["topic"]
    if "#Shorts" not in description:
        description = f"{description}\n\n#Shorts"
    return {"title": str(meta["title"]).strip()[:100], "description": description,
            "tags": list(meta.get("tags") or []), "language": lang}


def save_draft(draft):
    """Writes a draft for review to assets/scripts and returns its path."""
    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    path, n = os.path.join(SCRIPTS_DIR, f"draft_{stamp}.json"), 1
    while os.path.exists(path):  # two drafts in the same second
        n += 1
        path = os.path.join(SCRIPTS_DIR, f"draft_{stamp}_{n}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)
    return path


def fact_check_problem(fact_check):
    """
    What is wrong with a draft's "fact_check" (each fact in the narration with
    the sources that confirm it, written during review), or None if it is fine.
    """
    if not isinstance(fact_check, list) or not fact_check:
        return ('there is no "fact_check". During review, list every fact in the narration '
                'as {"claim": "...", "sources": ["url", ...]} (see CLAUDE.md).')
    for i, entry in enumerate(fact_check, 1):
        if not isinstance(entry, dict) or not str(entry.get("claim") or "").strip():
            return f'fact_check entry {i} has no "claim".'
        sources = entry.get("sources")
        if not isinstance(sources, list) or not any(str(s).strip() for s in sources):
            return f'fact_check entry {i} ("{str(entry["claim"])[:60]}") has no sources.'
    return None


def load_draft(path):
    """
    Loads a reviewed draft. Refuses one that is not marked approved, so a
    script nobody has read can never be rendered by accident.
    """
    with open(path, encoding="utf-8") as f:
        draft = json.load(f)
    if draft.get("template"):
        raise ValueError(f"{path} is a {draft['template']} draft; render it with story.py.")
    if draft.get("approved") is not True:
        raise ValueError(f'{path} is not approved yet. Review the script, then set "approved": true.')
    if draft.get("rendered_to"):
        raise ValueError(f"{path} was already rendered to {draft['rendered_to']}. "
                         'Remove "rendered_to" from it to render it again.')
    problem = fact_check_problem(draft.get("fact_check"))
    if problem:
        raise ValueError(f"{path}: {problem}")
    scenes = ContentBrain._sanitize(draft.get("scenes"))
    if not scenes:
        raise ValueError(f"{path} has no usable scenes.")
    draft["scenes"] = scenes
    return draft


def print_draft(draft):
    print(f"\n📜 SCRIPT FOR REVIEW — {draft['topic']}")
    first = draft["scenes"][0]
    print(f"   Hook title: {first.get('hook_text', '')}")
    print(f"   Main point: {first.get('main_point', '')}")
    for scene in draft["scenes"]:
        key = f"  [{scene['key_text']}]" if scene.get("key_text") else ""
        print(f"   {scene['id']}. {scene['text']}{key}")


async def generate_one(args):
    """
    Runs the full pipeline once. Returns the final video path, or None on
    failure. With --script-only it stops after the script and returns the
    draft's path; with --script it renders an approved draft instead of
    writing a new one.
    """
    lang, voice = resolve_language(args)

    # 1. BRAIN: Pick a trend, research it, write the script
    if args.script:
        try:
            draft = load_draft(args.script)
        except (OSError, ValueError) as e:
            print(f"❌ {e}")
            return None
        lang = draft.get("lang") or lang
        if not written_metadata(draft, lang) and not gemini_enabled():
            # Checked now rather than after a few minutes of rendering.
            print(f"❌ {args.script} has no metadata.title. Add \"metadata\" (title, description, "
                  "tags) to it: Gemini is turned off, so nothing else writes them.")
            return None
        if lang == "pt-BR" and not args.voice:
            voice = "pt-BR-FranciscaNeural"
        print(f"📜 Rendering approved script: {draft['topic']}")
    else:
        draft = write_script(args, lang)
        if not draft:
            return None
        if args.script_only:
            path = save_draft(draft)
            print_draft(draft)
            print(f"\n📝 Draft saved for review: {path}")
            print('   Edit it if needed, set "approved": true, then render it with:')
            print(f'   python main.py --script "{path}"')
            return path

    brain = ContentBrain()
    topic = draft["topic"]
    choice = {"angle": draft.get("angle", ""), "kind": draft.get("kind", "evergreen"),
              "trend": draft.get("trend", ""), "source": draft.get("trend_source", "manual")}
    sources = draft.get("research_sources") or []
    script = draft["scenes"]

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
    if asset_manager.images and draft.get("avoid_pictures"):
        # Commons files a reviewer saw on a contact sheet and ruled out.
        asset_manager.images.used.update(str(t) for t in draft["avoid_pictures"])
    assets_map = asset_manager.get_videos(script)

    # 4. COMPOSER: Merge Video + Audio + Captions
    composer = Composer(captions=not args.no_captions, music=not args.no_music, sfx=args.sfx)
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
    metadata = (written_metadata(draft, lang)
                or brain.generate_metadata(topic, script, lang=lang, trend=choice["trend"]))
    credits = asset_manager.image_credits
    if credits:
        # Commons licences (CC BY / BY-SA) require crediting each picture.
        lines = "\n".join(f"• {c}" for c in credits)
        metadata["description"] = f"{metadata['description']}\n\nImages:\n{lines}"[:4900]
    from modules.publisher import save_sidecar
    save_sidecar(final_path, {
        "topic": topic,
        "angle": choice["angle"],
        "kind": choice["kind"],
        "trend": choice["trend"],
        "trend_source": choice["source"],
        "hook": script[0]["text"],
        "hook_text": script[0].get("hook_text", ""),
        "subject": script[0].get("subject", ""),
        "main_point": script[0].get("main_point", ""),
        "image_credits": credits,
        "lang": lang,
        "voice": audio_engine.voice_label,
        "metadata": metadata,
        "research_sources": sources,
        "scenes": [{k: scene.get(k) for k in ("text", "image", "visual_1", "visual_2", "mood", "key_text")}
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

    if args.script:
        # Mark the draft as used, so the same script is not rendered twice.
        draft_record = dict(draft, rendered_to=os.path.basename(final_path))
        draft_record["scenes"] = [{k: v for k, v in scene.items()
                                   if k not in ("audio_path", "duration", "words")}
                                  for scene in script]
        try:
            with open(args.script, "w", encoding="utf-8") as f:
                json.dump(draft_record, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    if not args.keep_cache:
        clean_cache()

    return final_path


async def main_async(args):
    if args.from_file:
        # Only turns a written script into a draft; nothing else is needed for that.
        try:
            draft, problems = draft_from_file(args.from_file, args.lang)
        except (OSError, ValueError) as e:
            print(f"❌ {args.from_file}: {e}")
            return 1
        path = save_draft(draft)
        print_draft(draft)
        for problem in problems:
            print(f"   ⚠️ {problem}")
        print(f"\n📝 Draft saved for review: {path}")
        print('   Edit it if needed, set "approved": true, then render it with:')
        print(f'   python main.py --script "{path}"')
        return 0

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

    kind = "script draft(s)" if args.script_only else "video(s)"
    print(f"\n📦 Produced {len(produced)}/{args.runs} {kind}.")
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
                        help="Language for voiceover and script (default: en).")
    parser.add_argument("--voice", help="edge-tts voice (default: Ava for en, Francisca for pt-BR).")
    parser.add_argument("--output", help="Output filename for a single run (default: timestamped).")
    parser.add_argument("--keep-cache", action="store_true", help="Keep intermediate audio/video files.")
    parser.add_argument("--fail-fast", action="store_true", help="Stop the batch on the first failed run.")
    parser.add_argument("--check", action="store_true", help="Run preflight checks and exit.")
    parser.add_argument("--no-captions", action="store_true", help="Skip the burned-in word-by-word captions.")
    parser.add_argument("--no-music", action="store_true", help="Skip background music from assets/music.")
    parser.add_argument("--sfx", action="store_true",
                        help="Add a whoosh on every scene transition (off by default).")
    parser.add_argument("--no-grounding", action="store_true",
                        help="Write the script without Google Search research (saves grounded-request quota).")
    parser.add_argument("--from-file", metavar="SCRIPT_JSON",
                        help="Make a review draft from a script you wrote (no Gemini); see README.")
    parser.add_argument("--script-only", action="store_true",
                        help="Have Gemini write the script (needs USE_GEMINI=1), save it to "
                             "assets/scripts for review and stop.")
    parser.add_argument("--script", metavar="DRAFT_JSON",
                        help='Render a reviewed draft from --from-file (it must have "approved": true).')
    parser.add_argument("--upload", action="store_true", help="Upload each finished video to YouTube.")
    parser.add_argument("--privacy", choices=("private", "unlisted", "public"), default="private",
                        help="Privacy status for uploads (default: private).")

    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.script and args.script_only:
        parser.error("--script and --script-only cannot be combined")
    if args.script and args.topic:
        parser.error("--script already holds its topic; drop --topic")
    if args.script and args.runs != 1:
        parser.error("--script renders one draft; use --runs 1")
    if args.from_file and (args.script or args.script_only or args.topic or args.upload or args.runs != 1):
        parser.error("--from-file only makes a draft; use it on its own (optionally with --lang)")
    if args.script_only and args.upload:
        parser.error("--script-only stops before the video, so there is nothing to upload")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
