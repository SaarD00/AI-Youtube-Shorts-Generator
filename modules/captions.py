"""
Builds .ass subtitle files for burned-in, word-by-word captions.

Most Shorts are watched muted, so every scene shows its narration in short
2-3 word chunks with the word being spoken highlighted. Scene 1 also gets the
hook as a big on-screen title for its first seconds, and the scene that states
the video's main point shows it as a gold title card.

Timings come from edge-tts word boundaries (scene['words']). When those are
missing, words are spread across the scene in proportion to their length.
"""
import os

# Fonts: libass looks the name up in the system fonts, plus assets/fonts if it
# exists. Drop a .ttf there (e.g. Montserrat ExtraBold) and set CAPTION_FONT.
DEFAULT_FONT = "Arial Black"
FONTS_DIR = os.path.join("assets", "fonts")

# ASS colours are &HAABBGGRR.
WHITE = "&H00FFFFFF"
BLACK = "&H00000000"
HIGHLIGHT = "&H0000D7FF"   # gold
HOOK_BOX = "&H00000000"

MAX_WORDS_PER_CHUNK = 3
MAX_CHARS_PER_CHUNK = 16
HOOK_SECONDS = 2.8
KEY_POINT_SECONDS = 4.0


def _font():
    return os.getenv("CAPTION_FONT") or DEFAULT_FONT


def fonts_dir():
    """Relative path ffmpeg's subtitles filter should search, or None."""
    return FONTS_DIR.replace("\\", "/") if os.path.isdir(FONTS_DIR) else None


def _ts(seconds):
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int(seconds % 3600 // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _escape(text):
    # Braces start override blocks and backslashes start tags in ASS.
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _estimate_words(text, duration):
    """Even spread by character count, used when the TTS gave no timings."""
    words = text.split()
    total = sum(len(w) for w in words) or 1
    timed, cursor = [], 0.0
    for word in words:
        length = duration * len(word) / total
        timed.append({"text": word, "start": cursor, "end": cursor + length})
        cursor += length
    return timed


def _chunks(words):
    chunk = []
    for word in words:
        too_long = len(" ".join(w["text"] for w in chunk + [word])) > MAX_CHARS_PER_CHUNK
        if chunk and (len(chunk) >= MAX_WORDS_PER_CHUNK or too_long):
            yield chunk
            chunk = []
        chunk.append(word)
        # Break after punctuation so a chunk never straddles two sentences.
        if word["text"].rstrip()[-1:] in ".,;:!?":
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def build_ass(scene, output_path, hook_text="", key_text="", layout="explainer",
              hook_seconds=HOOK_SECONDS):
    """
    Writes the caption file for one scene and returns its path.

    layout "story" (narrated stories over gameplay) centres the captions on
    screen and shows hook_text as a white title card at the top.
    """
    duration = float(scene.get("duration") or 0)
    words = scene.get("words") or _estimate_words(scene["text"], duration)
    font = _font()
    if layout == "story":
        caption_style = (f"Style: Caption,{font},92,{WHITE},{WHITE},{BLACK},&H80000000,"
                         "-1,0,0,0,100,100,0,0,1,8,3,5,80,80,0,1")
        hook_style = (f"Style: Hook,{font},70,{BLACK},{BLACK},{WHITE},&H00000000,"
                      "-1,0,0,0,100,100,0,0,3,28,0,8,110,110,330,1")
    else:
        caption_style = (f"Style: Caption,{font},86,{WHITE},{WHITE},{BLACK},&H80000000,"
                         "-1,0,0,0,100,100,0,0,1,7,3,2,80,80,560,1")
        hook_style = (f"Style: Hook,{font},104,{WHITE},{WHITE},{HOOK_BOX},&H00000000,"
                      "-1,0,0,0,100,100,0,0,3,22,0,8,90,90,260,1")

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        caption_style,
        hook_style,
        f"Style: KeyPoint,{font},92,{BLACK},{BLACK},{HIGHLIGHT},&H00000000,"
        "-1,0,0,0,100,100,0,0,3,20,0,8,90,90,240,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    if hook_text:
        end = min(hook_seconds, duration) if duration else hook_seconds
        title = hook_text if layout == "story" else hook_text.upper()
        lines.append(
            f"Dialogue: 1,{_ts(0)},{_ts(end)},Hook,,0,0,0,,{{\\fad(120,220)}}{_escape(title)}"
        )

    if key_text:
        # Lands just after the scene starts, so it reads as the answer arriving.
        start = min(0.3, duration / 4) if duration else 0.3
        end = min(start + KEY_POINT_SECONDS, duration) if duration else start + KEY_POINT_SECONDS
        lines.append(
            f"Dialogue: 1,{_ts(start)},{_ts(end)},KeyPoint,,0,0,0,,"
            f"{{\\fad(150,250)\\fscx85\\fscy85\\t(0,180,\\fscx100\\fscy100)}}{_escape(key_text.upper())}"
        )

    chunks = list(_chunks(words))
    for index, chunk in enumerate(chunks):
        next_start = chunks[index + 1][0]["start"] if index + 1 < len(chunks) else None
        # Hold the last word until the next chunk starts, unless there is a real
        # pause; then let it clear so silence is not covered by stale text.
        chunk_end = chunk[-1]["end"] + 0.25
        if next_start is not None and next_start - chunk[-1]["end"] < 0.6:
            chunk_end = next_start
        if duration:
            chunk_end = min(chunk_end, duration)

        for i, word in enumerate(chunk):
            start = word["start"]
            end = chunk[i + 1]["start"] if i + 1 < len(chunk) else chunk_end
            if end <= start:
                continue
            parts = []
            for j, other in enumerate(chunk):
                text = _escape(other["text"].upper())
                if j == i:
                    parts.append(f"{{\\c{HIGHLIGHT}&\\fscx112\\fscy112}}{text}{{\\r}}")
                else:
                    parts.append(text)
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Caption,,0,0,0,,{' '.join(parts)}")

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return output_path
