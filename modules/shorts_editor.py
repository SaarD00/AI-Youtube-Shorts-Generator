"""Core validation and FFmpeg composition for uploaded Shorts footage."""
import os
import re
import shutil
import tempfile
from urllib.parse import urlparse

import ffmpeg


WIDTH = 1080
HEIGHT = 1920
MAX_DURATION = 180
LAYOUTS = {"stacked", "gameplay_background"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def validate_youtube_url(url):
    """Return a YouTube video ID, or raise ValueError for unsupported URLs."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    video_id = None

    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Enter a valid YouTube video URL.")
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = parsed.path.strip("/").split("/")[0]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
        if parsed.path == "/watch":
            from urllib.parse import parse_qs
            video_id = parse_qs(parsed.query).get("v", [None])[0]
        else:
            parts = parsed.path.strip("/").split("/")
            if len(parts) == 2 and parts[0] in {"embed", "shorts", "live"}:
                video_id = parts[1]

    if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Enter a valid YouTube video URL.")
    return video_id


def validate_edit(layout, start, duration, caption, settings=None):
    """Normalize and validate user-controlled render settings."""
    if layout not in LAYOUTS:
        raise ValueError("Choose a supported scene layout.")
    try:
        start = float(start)
        duration = float(duration)
    except (TypeError, ValueError):
        raise ValueError("Trim start and duration must be numbers.") from None
    if start < 0:
        raise ValueError("Trim start cannot be negative.")
    if duration < 1 or duration > MAX_DURATION:
        raise ValueError("Duration must be between 1 and 180 seconds.")
    caption = (caption or "").strip()
    if len(caption) > 160:
        raise ValueError("Caption must be 160 characters or fewer.")
    settings = settings or {}

    def number(name, default, minimum, maximum):
        try:
            value = float(settings.get(name, default))
        except (TypeError, ValueError):
            raise ValueError(f"{name.replace('_', ' ').capitalize()} must be a number.") from None
        if value < minimum or value > maximum:
            raise ValueError(f"{name.replace('_', ' ').capitalize()} must be between {minimum} and {maximum}.")
        return value

    fps = number("fps", 30, 30, 60)
    if fps not in {30, 60}:
        raise ValueError("Frame rate must be 30 or 60 FPS.")
    shape = settings.get("webcam_shape", "rectangle")
    if shape not in {"rectangle", "circle"}:
        raise ValueError("Choose a supported webcam frame.")
    return {
        "layout": layout,
        "start": start,
        "duration": duration,
        "caption": caption,
        "fps": int(fps),
        "speed": number("speed", 1, 0.5, 2),
        "webcam_size": number("webcam_size", 42, 20, 70),
        "webcam_x": number("webcam_x", 50, 0, 100),
        "webcam_y": number("webcam_y", 50, 0, 100),
        "gameplay_zoom": number("gameplay_zoom", 1, 1, 2),
        "crop_x": number("crop_x", 50, 0, 100),
        "crop_y": number("crop_y", 50, 0, 100),
        "gameplay_volume": number("gameplay_volume", 100, 0, 200),
        "webcam_volume": number("webcam_volume", 100, 0, 200),
        "music_volume": number("music_volume", 20, 0, 100),
        "webcam_shape": shape,
    }


def validate_video_file(upload, field_name):
    if upload is None or not upload.filename:
        raise ValueError(f"Upload a {field_name} video to continue.")
    extension = os.path.splitext(upload.filename)[1].lower()
    if extension not in VIDEO_EXTENSIONS:
        raise ValueError(f"{field_name.capitalize()} must be a supported video file.")


def validate_audio_file(upload):
    if upload is None or not upload.filename:
        return
    extension = os.path.splitext(upload.filename)[1].lower()
    if extension not in AUDIO_EXTENSIONS:
        raise ValueError("Background music must be an MP3, WAV, M4A, AAC, or OGG file.")


def _fit(stream, width, height, zoom=1, crop_x=50, crop_y=50, fps=30, speed=1, duration=30):
    width_scaled = int(width * zoom)
    height_scaled = int(height * zoom)
    return (
        stream.filter("trim", duration=duration * speed)
        .setpts(f"(PTS-STARTPTS)/{speed}")
        .filter("scale", width_scaled, height_scaled, force_original_aspect_ratio="increase")
        .filter("crop", width, height,
                x=f"(in_w-out_w)*{crop_x / 100}",
                y=f"(in_h-out_h)*{crop_y / 100}")
        .filter("setsar", "1")
        .filter("fps", fps=fps)
    )


def _caption_textfile(text, directory):
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".txt", delete=False, dir=directory
    )
    try:
        handle.write(text.replace("\r", " ").replace("\n", " "))
        return handle.name
    finally:
        handle.close()


def _caption_font():
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        candidates = [os.path.join(windir, "Fonts", "arial.ttf")]
    elif os.name == "darwin":
        candidates = ["/System/Library/Fonts/Supplemental/Arial.ttf"]
    else:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise RuntimeError("Caption rendering requires an installed Arial or DejaVu Sans font.")


def render_short(gameplay_path, webcam_path, output_path, edit, audio_source="gameplay"):
    """Render a 1080x1920 H.264/AAC MP4 from the two uploaded source clips."""
    if audio_source not in {"gameplay", "webcam", "mute"}:
        raise ValueError("Choose gameplay, webcam, or muted audio.")

    input_options = {"ss": edit["start"]}
    gameplay = ffmpeg.input(gameplay_path, stream_loop=-1, **input_options)
    webcam = ffmpeg.input(webcam_path, stream_loop=-1, **input_options)
    fps = edit["fps"]
    speed = edit["speed"]

    if edit["layout"] == "stacked":
        upper = _fit(
            webcam.video, WIDTH, HEIGHT // 2,
            fps=fps, speed=speed, duration=edit["duration"],
        )
        lower = _fit(
            gameplay.video, WIDTH, HEIGHT // 2, zoom=edit["gameplay_zoom"],
            crop_x=edit["crop_x"], crop_y=edit["crop_y"], fps=fps,
            speed=speed, duration=edit["duration"],
        )
        video = ffmpeg.filter([upper, lower], "vstack", inputs=2)
    else:
        background = _fit(
            gameplay.video, WIDTH, HEIGHT, zoom=edit["gameplay_zoom"],
            crop_x=edit["crop_x"], crop_y=edit["crop_y"], fps=fps,
            speed=speed, duration=edit["duration"],
        )
        webcam_width = int(WIDTH * edit["webcam_size"] / 100)
        if edit["webcam_shape"] == "circle":
            webcam_width = max(2, webcam_width // 2 * 2)
            webcam_height = webcam_width
        else:
            webcam_height = max(2, int(webcam_width * 9 / 16) // 2 * 2)
        foreground = _fit(
            webcam.video, webcam_width, webcam_height, fps=fps,
            speed=speed, duration=edit["duration"],
        )
        if edit["webcam_shape"] == "circle":
            foreground = foreground.filter("format", "yuva420p").filter(
                "geq",
                lum="p(X,Y)",
                cb="p(X,Y)",
                cr="p(X,Y)",
                a="if(lte((X-W/2)*(X-W/2)+(Y-H/2)*(Y-H/2),(min(W,H)/2)*(min(W,H)/2)),255,0)",
            )
        x = f"(W-w)*{edit['webcam_x'] / 100}"
        y = f"(H-h)*{edit['webcam_y'] / 100}"
        video = ffmpeg.overlay(background, foreground, x=x, y=y)

    caption_path = None
    caption_file_path = None
    font_copy_path = None
    try:
        if edit["caption"]:
            caption_file_path = _caption_textfile(edit["caption"], os.getcwd())
            caption_path = os.path.basename(caption_file_path)
            font_path = _caption_font()
            try:
                font_path = os.path.relpath(font_path, os.getcwd())
            except ValueError:
                font_copy_path = os.path.join(os.getcwd(), f".shorts-font-{os.getpid()}.ttf")
                shutil.copyfile(font_path, font_copy_path)
                font_path = os.path.basename(font_copy_path)
            font_path = font_path.replace("\\", "/")
            video = video.filter(
                "drawtext",
                fontfile=font_path,
                textfile=caption_path,
                fontcolor="white",
                fontsize=48,
                borderw=2,
                bordercolor="black",
                box=1,
                boxcolor="black@0.58",
                boxborderw=18,
                x="(w-text_w)/2",
                y="h*0.78",
            )

        output = {
            "vcodec": "libx264",
            "pix_fmt": "yuv420p",
            "r": fps,
            "t": edit["duration"],
            "movflags": "+faststart",
            "preset": "medium",
            "crf": 18,
        }
        streams = [video]
        if audio_source != "mute":
            selected = gameplay if audio_source == "gameplay" else webcam
            volume = edit["gameplay_volume"] if audio_source == "gameplay" else edit["webcam_volume"]
            audio = selected.audio.filter("atrim", duration=edit["duration"] * speed)
            audio = audio.filter("asetpts", "PTS-STARTPTS").filter("atempo", speed)
            audio = audio.filter("volume", volume / 100)

        music_path = edit.get("music_path")
        if music_path:
            music = ffmpeg.input(music_path, stream_loop=-1)
            music_audio = (
                music.audio.filter("atrim", duration=edit["duration"])
                .filter("asetpts", "PTS-STARTPTS")
                .filter("volume", edit["music_volume"] / 100)
            )
            if audio_source == "mute":
                audio = music_audio
            else:
                audio = ffmpeg.filter([audio, music_audio], "amix", inputs=2, duration="first")

        if audio_source == "mute" and not music_path:
            output["an"] = None
        else:
            streams.append(audio)
            output["acodec"] = "aac"

        ffmpeg.output(*streams, output_path, **output).run(overwrite_output=True, quiet=True)
        return output_path
    except ffmpeg.Error as error:
        details = error.stderr.decode("utf-8", errors="replace") if error.stderr else str(error)
        raise RuntimeError(f"FFmpeg could not render this edit: {details[-1200:]}") from error
    finally:
        if caption_file_path:
            try:
                os.remove(caption_file_path)
            except OSError:
                pass
        if font_copy_path:
            try:
                os.remove(font_copy_path)
            except OSError:
                pass
