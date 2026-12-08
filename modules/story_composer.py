"""
Renders a parkour-story Short: one continuous stretch of gameplay from
assets/backgrounds/parkour (your own recordings), the narration on top, the
story title as a card for the first sentence and word-by-word captions in the
middle of the screen.

The gameplay's own sound is dropped; the voice (and music from assets/music,
if any) is the only audio.
"""
import glob
import os
import random

import ffmpeg

from modules.captions import build_ass, fonts_dir
from modules.composer import Composer

VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm")
DEFAULT_BACKGROUND_DIR = os.path.join("assets", "backgrounds", "parkour")

# A short pause between sentences sounds more natural than back-to-back clips.
GAP_SECONDS = 0.12


def background_clips(folder=DEFAULT_BACKGROUND_DIR):
    return sorted(p for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True)
                  if p.lower().endswith(VIDEO_EXTENSIONS))


class StoryComposer:
    def __init__(self, background_dir=DEFAULT_BACKGROUND_DIR, output_dir=None,
                 captions=True, music=True):
        self.background_dir = background_dir
        self.output_dir = output_dir or os.path.join(os.getcwd(), "assets", "final_parkour")
        self.temp_dir = os.path.join(os.getcwd(), "assets", "temp")
        os.makedirs(self.output_dir, exist_ok=True)
        os.makedirs(self.temp_dir, exist_ok=True)
        self.captions = captions
        # The explainer composer owns music picking and ducking; reuse it.
        self._sound = Composer(captions=False, music=music, sfx=False)

    @staticmethod
    def _duration(path):
        try:
            return float(ffmpeg.probe(path)["format"]["duration"])
        except Exception:
            return 0.0

    def pick_background(self, length):
        """(clip path, start second) for a random stretch of gameplay at least `length` long."""
        clips = background_clips(self.background_dir)
        if not clips:
            raise RuntimeError(
                f"No gameplay in {self.background_dir}. Record some Minecraft parkour "
                "(1080p or higher, HUD hidden with F1) and put the .mp4 files there."
            )
        long_enough = [c for c in clips if self._duration(c) >= length + 2]
        clip = random.choice(long_enough or clips)
        spare = self._duration(clip) - length - 1
        start = round(random.uniform(1, spare), 2) if spare > 1 else 0.0
        return clip, start

    def _voice_track(self, scenes):
        """Joins the scene voice clips into one track. Returns (path, offsets, total)."""
        offsets, cursor, parts = [], 0.0, []
        silence = os.path.join(self.temp_dir, "story_gap.wav")
        ffmpeg.input(f"anullsrc=r=44100:cl=mono:d={GAP_SECONDS}", f="lavfi").output(
            silence).run(overwrite_output=True, quiet=True)
        for index, scene in enumerate(scenes):
            offsets.append(cursor)
            parts.append(ffmpeg.input(scene["audio_path"]).audio
                         .filter("aresample", 44100).filter("aformat", channel_layouts="mono"))
            cursor += float(scene["duration"])
            if index + 1 < len(scenes):
                parts.append(ffmpeg.input(silence).audio)
                cursor += GAP_SECONDS
        path = os.path.join(self.temp_dir, "story_voice.wav")
        joined = ffmpeg.concat(*parts, v=0, a=1)
        ffmpeg.output(joined, path).run(overwrite_output=True, quiet=True)
        return path, offsets, self._duration(path) or cursor

    def _captions_file(self, scenes, offsets, total, title):
        words = []
        for scene, offset in zip(scenes, offsets):
            for word in scene.get("words") or []:
                words.append({"text": word["text"], "start": word["start"] + offset,
                              "end": word["end"] + offset})
        # Scenes without word timings are spread evenly by build_ass.
        merged = {"id": "story", "duration": total, "words": words if words else None,
                  "text": " ".join(s["text"] for s in scenes)}
        if not words:
            merged.pop("words")
        path = os.path.join(self.temp_dir, "captions_story.ass")
        # The title card stays up while the first sentence (the hook) is read.
        hook_seconds = float(scenes[0]["duration"]) + 0.3
        build_ass(merged, path, hook_text=title, layout="story", hook_seconds=hook_seconds)
        return path

    def render(self, scenes, title, output_name, mood=None):
        """
        scenes: narrated scenes (audio_path, duration, words). Returns
        (final path, background info) or (None, None).
        """
        voice_path, offsets, total = self._voice_track(scenes)
        length = total + 0.4
        clip, start = self.pick_background(length)
        print(f"🎮 Gameplay: {os.path.basename(clip)} from {start:.1f}s ({length:.1f}s)")

        if self._duration(clip) >= start + length:
            source = ffmpeg.input(clip, ss=start, t=length)
        else:
            # A recording shorter than the story is looped.
            source = ffmpeg.input(clip, stream_loop=-1, t=length)
        video = (
            source.video
            .filter("scale", 1080, 1920, force_original_aspect_ratio="increase")
            .filter("crop", 1080, 1920)
            .filter("setsar", 1)
            .filter("fps", fps=30, round="up")
        )
        if self.captions:
            ass = self._captions_file(scenes, offsets, total, title)
            relative = os.path.relpath(ass).replace("\\", "/")
            options = {"fontsdir": fonts_dir()} if fonts_dir() else {}
            video = video.filter("subtitles", relative, **options)

        output_path = os.path.join(self.output_dir, output_name)
        voice = ffmpeg.input(voice_path).audio
        attempts = [("with music", self._sound._sound_design(voice, total, [], [mood] if mood else None)),
                    ("voice only", ffmpeg.input(voice_path).audio)]
        for label, audio in attempts:
            try:
                (
                    ffmpeg.output(video, audio, output_path, vcodec="libx264", acodec="aac",
                                  pix_fmt="yuv420p", movflags="faststart", preset="medium",
                                  t=length)
                    .run(overwrite_output=True, quiet=True)
                )
                print(f"✅ FINAL VIDEO SAVED: {output_path}")
                return output_path, {"clip": os.path.basename(clip), "start": start}
            except Exception as e:
                stderr = getattr(e, "stderr", None)
                log = stderr.decode("utf8", "replace") if stderr else str(e)
                print(f"❌ Render error ({label}): {log[-1200:]}")
        return None, None
