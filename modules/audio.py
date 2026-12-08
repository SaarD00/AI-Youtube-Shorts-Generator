"""
Voiceover for every scene, with the timing of each spoken word (the captions
use it).

Two narrators:
- ElevenLabs, when ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID are set. Pick any
  voice in their Voice Library, add it to "My Voices" and copy its voice ID.
- edge-tts (free Microsoft voices) otherwise, and as the fallback: if
  ElevenLabs fails on any scene, the whole video is re-voiced with edge-tts so
  one video never mixes two voices.
"""
import asyncio
import base64
import os

import edge_tts
import requests
from mutagen.mp3 import MP3

ELEVENLABS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps"
ELEVENLABS_DEFAULT_MODEL = "eleven_multilingual_v2"
# These mean the request will never work (bad key, no credits, voice not
# allowed on this plan), so retrying only wastes time.
ELEVENLABS_PERMANENT = {400, 401, 402, 403, 404, 422}


def _env_float(name, default):
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        print(f"⚠️ {name} is not a number — using {default}.")
        return default


def elevenlabs_configured():
    key = (os.getenv("ELEVENLABS_API_KEY") or "").strip()
    voice = (os.getenv("ELEVENLABS_VOICE_ID") or "").strip()
    return bool(key) and bool(voice) and not key.startswith("your_")


def words_from_alignment(alignment):
    """
    Groups ElevenLabs' per-character timings into words:
    [{'text', 'start', 'end'}], the same shape edge-tts word boundaries give.
    """
    if not alignment:
        return []
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    words, current = [], None
    for char, start, end in zip(chars, starts, ends):
        if char.isspace():
            if current:
                words.append(current)
                current = None
            continue
        if current is None:
            current = {"text": char, "start": float(start), "end": float(end)}
        else:
            current["text"] += char
            current["end"] = float(end)
    if current:
        words.append(current)
    return words


class ElevenLabsError(RuntimeError):
    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent


class AudioEngine:
    def __init__(self, voice="en-US-AvaNeural"):
        self.voice = voice
        # VOICE_RATE / VOICE_PITCH in .env shape the delivery. "+0%" is about
        # 9% slower than the "+10%" used before 2026-12-08, which felt rushed.
        self.rate = (os.getenv("VOICE_RATE") or "+0%").strip()
        self.pitch = (os.getenv("VOICE_PITCH") or "+0Hz").strip()
        self.output_dir = os.path.join(os.getcwd(), "assets", "audio_clips")
        os.makedirs(self.output_dir, exist_ok=True)

        self.use_elevenlabs = elevenlabs_configured()
        self.eleven_key = (os.getenv("ELEVENLABS_API_KEY") or "").strip()
        self.eleven_voice = (os.getenv("ELEVENLABS_VOICE_ID") or "").strip()
        self.eleven_model = (os.getenv("ELEVENLABS_MODEL") or ELEVENLABS_DEFAULT_MODEL).strip()
        self.eleven_settings = {
            "stability": _env_float("ELEVENLABS_STABILITY", 0.5),
            "similarity_boost": _env_float("ELEVENLABS_SIMILARITY", 0.75),
            "style": _env_float("ELEVENLABS_STYLE", 0.0),
            # 0.91: about 9% slower than ElevenLabs' normal pace (range 0.7-1.2).
            "speed": _env_float("ELEVENLABS_SPEED", 0.91),
            "use_speaker_boost": True,
        }

    @property
    def voice_label(self):
        """What narrated the video, for the sidecar."""
        if self.use_elevenlabs:
            return f"elevenlabs:{self.eleven_voice} ({self.eleven_model})"
        return self.voice

    # ---------- ElevenLabs ----------

    def _elevenlabs_request(self, text, previous_text, next_text):
        body = {
            "text": text,
            "model_id": self.eleven_model,
            "voice_settings": self.eleven_settings,
        }
        # Neighbouring scenes let the voice keep one natural flow across cuts.
        if previous_text:
            body["previous_text"] = previous_text
        if next_text:
            body["next_text"] = next_text
        response = requests.post(
            ELEVENLABS_URL.format(voice_id=self.eleven_voice),
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": self.eleven_key, "Content-Type": "application/json"},
            json=body,
            timeout=90,
        )
        if response.status_code != 200:
            try:
                detail = response.json().get("detail")
                if isinstance(detail, dict):
                    detail = detail.get("message") or detail.get("status") or detail
            except ValueError:
                detail = response.text[:300]
            raise ElevenLabsError(f"ElevenLabs {response.status_code}: {detail}",
                                  permanent=response.status_code in ELEVENLABS_PERMANENT)
        return response.json()

    async def _generate_elevenlabs(self, text, output_path, previous_text="", next_text=""):
        data = await asyncio.to_thread(self._elevenlabs_request, text, previous_text, next_text)
        audio = base64.b64decode(data.get("audio_base64") or "")
        if not audio:
            raise ElevenLabsError("ElevenLabs returned no audio")
        with open(output_path, "wb") as f:
            f.write(audio)
        words = words_from_alignment(data.get("alignment") or data.get("normalized_alignment"))
        return output_path, words

    # ---------- edge-tts ----------

    async def _generate_edge(self, text, output_path):
        communicate = edge_tts.Communicate(text, self.voice, rate=self.rate,
                                           pitch=self.pitch, boundary="WordBoundary")
        words = []
        with open(output_path, "wb") as audio_file:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_file.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    # edge-tts reports offsets in 100-nanosecond ticks.
                    start = chunk["offset"] / 10_000_000
                    words.append({
                        "text": chunk["text"],
                        "start": start,
                        "end": start + chunk["duration"] / 10_000_000,
                    })
        if os.path.getsize(output_path) == 0:
            raise RuntimeError("edge-tts returned no audio")
        return output_path, words

    async def generate_audio(self, text, output_filename, retries=3,
                             previous_text="", next_text="", provider=None):
        """
        Generates one MP3 with retry logic to handle connection drops.
        Returns (path, words): words carry each spoken word's start/end in
        seconds, which the captions use.
        """
        output_path = os.path.join(self.output_dir, output_filename)
        provider = provider or ("elevenlabs" if self.use_elevenlabs else "edge")

        for attempt in range(retries):
            try:
                if provider == "elevenlabs":
                    return await self._generate_elevenlabs(text, output_path, previous_text, next_text)
                return await self._generate_edge(text, output_path)
            except Exception as e:
                print(f"      ⚠️ Audio Error (Attempt {attempt+1}/{retries}): {e}")
                if getattr(e, "permanent", False) or attempt == retries - 1:
                    print("      ❌ Failed to generate audio.")
                    raise
                await asyncio.sleep(2)  # Wait before retrying

    def get_audio_duration(self, file_path):
        try:
            audio = MP3(file_path)
            return audio.info.length
        except Exception as e:
            print(f"❌ Error reading audio length: {e}")
            return 0.0

    async def _narrate(self, script_data, provider):
        """Voices every scene with one provider. Returns the scenes that got audio."""
        narrated = []
        for index, scene in enumerate(script_data):
            scene_id = scene['id']
            filename = f"voice_{scene_id}.mp3"
            previous_text = script_data[index - 1]['text'] if index > 0 else ""
            next_text = script_data[index + 1]['text'] if index + 1 < len(script_data) else ""

            try:
                file_path, words = await self.generate_audio(
                    scene['text'], filename, previous_text=previous_text,
                    next_text=next_text, provider=provider)
            except Exception as e:
                if provider == "elevenlabs":
                    raise  # process_script re-voices the whole video with edge-tts
                print(f"   ❌ Skipping Scene {scene_id} due to audio error.")
                continue

            duration = self.get_audio_duration(file_path)
            if duration <= 0:
                if provider == "elevenlabs":
                    raise ElevenLabsError(f"unreadable audio for scene {scene_id}")
                print(f"   ❌ Skipping Scene {scene_id}: unreadable audio duration.")
                continue

            narrated.append(dict(scene, audio_path=file_path, duration=duration, words=words))
            print(f"   ✅ Scene {scene_id}: {duration:.2f}s generated.")

            # Be polite to the API; prevents edge-tts connection timeouts.
            await asyncio.sleep(1 if provider == "edge" else 0.3)
        return narrated

    async def process_script(self, script_data):
        who = f"ElevenLabs voice {self.eleven_voice}" if self.use_elevenlabs else self.voice
        print(f"🎙️ Starting Audio Generation for {len(script_data)} scenes ({who})...")

        # Only scenes that actually got audio are kept: the composer reads
        # 'audio_path'/'duration' unconditionally and would crash on a scene
        # that was skipped here.
        narrated = None
        if self.use_elevenlabs:
            try:
                narrated = await self._narrate(script_data, "elevenlabs")
            except Exception as e:
                print(f"   ⚠️ ElevenLabs failed ({e}) — re-voicing the whole video with {self.voice}.")
                self.use_elevenlabs = False
        if narrated is None:
            narrated = await self._narrate(script_data, "edge")

        if len(narrated) < len(script_data):
            print(f"   ⚠️ {len(script_data) - len(narrated)} scene(s) dropped without audio.")

        return narrated
