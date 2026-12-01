import os
import json
import re
import time
from google import genai
from google.genai import types
from dotenv import load_dotenv

from modules import trends

load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash"

# Gemini returns these when it is overloaded or rate-limiting rather than when
# the request itself is wrong, so they are worth waiting out.
RETRYABLE_STATUSES = (429, 500, 502, 503, 504)

# Longest a single retry will sleep. A daily-quota 429 reports delays far past
# anything worth blocking a run on.
MAX_RETRY_WAIT = 90

# The composer picks background music by mood, so the script may only use these.
MOODS = ("mysterious", "epic", "upbeat", "dramatic", "calm")

DEFAULT_NICHE = "edutainment: science, history, technology, nature, space and surprising facts"

LANG_NAMES = {"pt-BR": "Brazilian Portuguese", "en": "English"}


def _get_client():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set. Create a .env file or set the environment variable before running.")
    return genai.Client(api_key=api_key)

def _get_model():
    # An unset CI variable arrives as an empty string, not as None.
    return os.getenv("GEMINI_MODEL") or DEFAULT_MODEL

def _is_retryable(error):
    status = getattr(error, "code", None) or getattr(error, "status_code", None)
    if status in RETRYABLE_STATUSES:
        return True
    # Not every client error exposes a numeric code, so fall back to the text.
    text = str(error)
    return any(str(code) in text for code in RETRYABLE_STATUSES)

def _retry_delay(error):
    """
    Reads the retryDelay Gemini attaches to a 429. Plain backoff is often
    shorter than what the server actually wants, which just burns the retries.
    """
    match = re.search(r"'retryDelay':\s*'(\d+(?:\.\d+)?)s'", str(error))
    if not match:
        return None
    # Cap it: a daily quota reports delays no run should sit and wait out.
    return min(float(match.group(1)) + 1, MAX_RETRY_WAIT)

def _generate(prompt, retries=4, config=None):
    """
    Calls Gemini, waiting out the overload and rate-limit responses that a
    scheduled run hits regularly. Raises once the model is genuinely unreachable.
    """
    client = _get_client()
    model = _get_model()

    for attempt in range(retries):
        try:
            return client.models.generate_content(model=model, contents=prompt, config=config)
        except Exception as e:
            if attempt == retries - 1 or not _is_retryable(e):
                raise
            wait = _retry_delay(e) or 2 ** (attempt + 1)
            print(f"   ⚠️ Gemini unavailable (attempt {attempt+1}/{retries}). Retrying in {wait:.0f}s...")
            time.sleep(wait)

def _parse_json(text):
    """Parses a JSON reply, tolerating the markdown fences models like to add."""
    clean = (text or "").strip()
    clean = re.sub(r"^```(?:json)?\s*", "", clean)
    clean = re.sub(r"\s*```$", "", clean)
    return json.loads(clean)


class ContentBrain:
    def pick_topic(self, lang="pt-BR", insights=""):
        """
        Chooses today's topic from real trend data.

        Returns {"topic", "angle", "kind", "source", "trend"}. kind is "news"
        for something happening now, "evergreen" otherwise; it sets the pacing.
        Falls back to an evergreen pick when no trend source answers.
        """
        print("📈 Collecting live trends...")
        candidates = trends.collect(lang)
        recent = trends.recent_topics()
        niche = os.getenv("CHANNEL_NICHE") or DEFAULT_NICHE

        if candidates:
            listing = "\n".join(
                f"{i}. [{c['source']}] {c['title']}"
                + (f" ({c['signal']})" if c['signal'] else "")
                + (f" — {c['context']}" if c['context'] else "")
                for i, c in enumerate(candidates[:60])
            )
        else:
            print("   ⚠️ No trend source answered. Picking an evergreen topic instead.")
            listing = "(no trend data available today)"

        prompt = f"""
    You choose the topic for today's YouTube Short on a faceless channel.

    Channel niche: {niche}
    Audience language: {LANG_NAMES.get(lang, lang)}
    Format: a 30-50 second narrated explainer built ONLY from stock footage
    (no footage of specific real people, events or logos is available).

    ### TODAY'S TRENDS
    {listing}

    ### ALREADY COVERED (never repeat these or near-duplicates)
    {json.dumps(recent[-40:], ensure_ascii=False)}

    ### WHAT HAS WORKED ON THIS CHANNEL
    {insights or "(no performance data yet)"}

    ### HOW TO CHOOSE
    - Ride a trend people are searching for right now, but through an
      explainer angle that fits the niche. Example: trend "World Cup" ->
      "Why the World Cup ball flies differently than any other ball".
      The angle must be something the trend makes people curious about TODAY.
    - REJECT: crime, violence, deaths, accidents, disasters with victims,
      partisan politics, elections, court cases, celebrity gossip, gambling,
      anything medical-advice or financial-advice, anything about a private
      person. Sports results only via a science/history angle.
    - Prefer angles with a surprising twist, a clear "wait, what?" fact and
      visuals that stock footage can show (nature, space, cities, machines,
      science labs, history, oceans, animals...).
    - If no trend gives a safe, interesting angle, pick a strong evergreen
      topic in the niche instead (source_index = -1).

    Return ONLY strict JSON:
    {{"topic": "short topic name in {LANG_NAMES.get(lang, lang)}",
      "angle": "one sentence: the specific question the video answers",
      "kind": "news" or "evergreen",
      "source_index": <number of the trend used, or -1>,
      "why": "one sentence on why this will get views today"}}
    """

        try:
            choice = _parse_json(_generate(prompt).text)
            topic = str(choice["topic"]).strip()
            if not topic:
                raise ValueError("empty topic")
        except Exception as e:
            print(f"   ⚠️ Topic picker failed ({e}). Using the plain picker.")
            topic = self.get_trending_topic()
            choice = {"topic": topic, "angle": "", "kind": "evergreen", "source_index": -1}

        index = choice.get("source_index", -1)
        trend = candidates[index] if isinstance(index, int) and 0 <= index < len(candidates[:60]) else None
        result = {
            "topic": topic,
            "angle": str(choice.get("angle", "")).strip(),
            "kind": "news" if choice.get("kind") == "news" else "evergreen",
            "source": trend["source"] if trend else "evergreen",
            "trend": trend["title"] if trend else "",
        }

        # Recorded in history by main.py only once the video actually renders,
        # so a failed run does not burn a good topic.
        print(f"🎯 Selected Topic: {result['topic']}")
        if result["angle"]:
            print(f"   Angle: {result['angle']}")
        if trend:
            print(f"   From trend: [{trend['source']}] {trend['title']}")
        if choice.get("why"):
            print(f"   Why: {choice['why']}")
        return result

    def get_trending_topic(self):
        """
        Plain fallback picker: asks Gemini for a topic with no trend data.
        """
        recent = trends.recent_topics()
        prompts = ("Give me 1 specific, viral, and engaging topic for a Short Documentary. "
                   "It should be a 'Engaging Did you know' fact or a 'Fun/intriguing Engaging News'. "
                   f"Do not use any of these: {json.dumps(recent[-30:], ensure_ascii=False)}. "
                   "return ONLY the topic name.")
        response = _generate(prompts)
        topic = response.text.strip()
        print(f"🎯 Selected Topic: {topic}")
        return topic

    def research(self, topic, angle="", lang="pt-BR"):
        """
        Builds a short fact sheet with Google Search grounding, so a video about
        something that happened this week states real facts instead of guesses.

        Returns (brief, sources). Both are empty when grounding is unavailable
        or disabled; the script is then written without specific numbers.
        """
        if os.getenv("GROUNDING", "1").lower() in ("0", "false", "no", "off"):
            return "", []

        print("🔎 Researching with Google Search grounding...")
        prompt = f"""
    Research this topic using Google Search and write a compact fact sheet in English.

    Topic: {topic}
    Angle: {angle or "(general explainer)"}

    Include:
    - 6 to 10 verified facts, each with the concrete number, date or name.
    - The single most surprising fact, marked "MOST SURPRISING:".
    - One common misconception, if any.
    - Anything that is disputed or uncertain, marked "UNCERTAIN:".
    No introduction, just the list.
    """
        config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
        try:
            response = _generate(prompt, config=config)
        except Exception as e:
            print(f"   ⚠️ Grounded research unavailable ({str(e)[:100]}). Writing without it.")
            return "", []

        sources = []
        try:
            metadata = response.candidates[0].grounding_metadata
            for chunk in (metadata.grounding_chunks or []):
                web = getattr(chunk, "web", None)
                if web and web.uri:
                    sources.append({"title": web.title or "", "url": web.uri})
        except (AttributeError, IndexError, TypeError):
            pass

        brief = (response.text or "").strip()
        print(f"   ✅ Fact sheet ready ({len(brief.splitlines())} lines, {len(sources)} sources).")
        return brief, sources

    def generate_script(self, topic, lang="pt-BR", angle="", brief="", kind="evergreen"):
        """
        Writes the scene list. Scene 1 also carries "hook_text", the short
        on-screen line shown over the first seconds.
        """
        lang_instruction = "Strictly in PORTUGUESE (Brasil)" if lang == "pt-BR" else "Strictly in ENGLISH"
        if kind == "news":
            pacing = "6-7 scenes, 30-40 seconds spoken in total (about 85-110 words). Fast, urgent."
        else:
            pacing = "8-9 scenes, 40-50 seconds spoken in total (about 110-140 words)."

        facts = (f"### RESEARCH (the only source for numbers, dates and names)\n{brief}"
                 if brief else
                 "### RESEARCH\nNone available. Avoid precise numbers or dates you are not certain of.")

        print(f"📝 Writing script in {lang} for: {topic}...")
        prompt = f"""
    You are the lead scriptwriter for a high-retention "Edutainment" YouTube Shorts channel.
    Topic: {topic}
    Angle: {angle or "(pick the most surprising angle)"}

    {facts}

    ### 1. THE HOOK (decides whether anyone watches)
    - Write 5 different hook lines, then use the strongest as scene 1's text.
    - A hook opens a curiosity gap in under 12 words: a paradox, a shocking
      number, a bold claim, or "this ___ shouldn't exist".
    - Never start with "Did you know", a greeting, or the channel.
    - "hook_text": the same idea as 2-6 punchy words for the on-screen title
      (e.g. "THIS RIVER RUNS BACKWARDS"), in the script language.

    ### 2. SCRIPT REQUIREMENTS (The Voiceover)
    - **Language:** Write the text strictly in {lang_instruction}.
    - **Perspective:** Strictly **3rd Person** ("Scientists found..." / "Cientistas descobriram...").
    - **Tone:** Engaging, fast-paced, logical. No fluff. Short sentences (max 20 words per scene).
    - **Length:** {pacing}
    - **Flow:** Hook -> Context -> Mechanism (How it works) -> Twist -> Loop.
    - **Loop ending:** The last scene must end on a half-sentence that leads
      straight back into scene 1's words, so the Short replays seamlessly.
      No "subscribe", no "like", no goodbye.

    ### 3. VISUAL REQUIREMENTS (Dual Visuals)
    - For EVERY scene, provide TWO distinct search terms in **ENGLISH** (Pexels works best in English):
      - **visual_1:** Matches the *start* of the sentence.
      - **visual_2:** Matches the *end* of the sentence or provides a reaction/context.
    - **Strictly Literal:** If the text is "The economy crashed," do NOT search "sad man". Search "Stock market red chart".
    - 2-4 words each, concrete nouns stock footage actually has. No real people's names, no logos.
    - Never repeat the same search term in two scenes.

    ### 4. MOOD
    - "mood" for each scene, one of: {", ".join(MOODS)}.

    ### OUTPUT FORMAT (Strict JSON object):
    {{
        "hook_options": ["...", "...", "...", "...", "..."],
        "hook_text": "THIS RIVER RUNS BACKWARDS",
        "scenes": [
            {{
                "id": 1,
                "text": "In 1995, fourteen wolves were released into Yellowstone Park, and they changed the rivers.",
                "visual_1": "wolves running snow aerial",
                "visual_2": "river flowing forest drone",
                "mood": "mysterious"
            }}
        ]
    }}
    """

        # Unattended runs cannot recover from a single malformed reply, so retry.
        for attempt in range(3):
            response = _generate(prompt)

            try:
                script_data = _parse_json(response.text)
            except json.JSONDecodeError:
                print(f"   ⚠️ Invalid JSON (attempt {attempt+1}/3). Raw output:")
                print((response.text or "")[:500])
                continue

            hook_text = ""
            if isinstance(script_data, dict):
                hook_text = str(script_data.get("hook_text", "")).strip()
                script_data = script_data.get("scenes")

            script_data = self._sanitize(script_data)
            if script_data:
                script_data[0]["hook_text"] = hook_text
                if hook_text:
                    print(f"   🪝 Hook: {script_data[0]['text']}")
                return script_data
            print(f"   ⚠️ Script had no usable scenes (attempt {attempt+1}/3).")

        print("❌ Script generation failed after 3 attempts.")
        return None

    def generate_metadata(self, topic, script_data, lang="pt-BR", trend=""):
        """
        Writes the YouTube title, description and tags for a finished short.
        Falls back to the topic itself if the model misbehaves — a weak title is
        better than a failed upload.
        """
        narration = " ".join(scene['text'] for scene in script_data)
        language = LANG_NAMES.get(lang, lang)

        prompt = f"""
    Write YouTube Shorts metadata for this video, entirely in {language}.

    Topic: {topic}
    Trend it rides: {trend or "(evergreen)"}
    Narration: {narration}

    Rules:
    - "title": under 70 characters. Curiosity-driven: tease the twist without
      giving it away. May start with ONE fitting emoji. Include the trend's
      search term naturally if there is one. No ALL CAPS, no "!!!".
    - "description": 2 sentences that make people want to watch, then a blank
      line, then 3-5 relevant hashtags ending with #Shorts.
    - "tags": 10-15 lowercase search keywords people would actually type,
      including the trend term. No "#" prefix.

    Return ONLY strict JSON:
    {{"title": "...", "description": "...", "tags": ["...", "..."]}}
    """

        fallback = {
            "title": topic[:80],
            "description": f"{topic}\n\n#Shorts",
            "tags": [],
            "language": lang,
        }

        try:
            metadata = _parse_json(_generate(prompt).text)
        except Exception as e:
            print(f"   ⚠️ Metadata generation failed ({e}). Using the topic as the title.")
            return fallback

        if not isinstance(metadata, dict) or not str(metadata.get('title', '')).strip():
            print("   ⚠️ Metadata had no usable title. Using the topic as the title.")
            return fallback

        tags = metadata.get('tags') or []
        if not isinstance(tags, list):
            tags = []

        description = str(metadata.get('description', '')).strip() or fallback['description']
        if "#Shorts" not in description:
            description = f"{description}\n\n#Shorts"

        return {
            "title": str(metadata['title']).strip(),
            "description": description,
            "tags": [str(tag).strip() for tag in tags if str(tag).strip()],
            "language": lang,
        }

    @staticmethod
    def _sanitize(script_data):
        """
        Drops malformed scenes and renumbers ids so downstream modules can rely
        on 'id' and 'text' always being present.
        """
        if not isinstance(script_data, list):
            print(f"   ⚠️ Expected a list of scenes, got {type(script_data).__name__}.")
            return None

        scenes = []
        for raw in script_data:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get('text', '')).strip()
            if not text:
                continue
            scene = dict(raw)
            scene['text'] = text
            scene['id'] = len(scenes) + 1
            if scene.get('mood') not in MOODS:
                scene['mood'] = "mysterious"
            scenes.append(scene)

        return scenes or None


# --- TESTING THE MODULE ---
if __name__ == "__main__":
    brain = ContentBrain()
    choice = brain.pick_topic()
    brief, _ = brain.research(choice["topic"], choice["angle"])
    script = brain.generate_script(choice["topic"], angle=choice["angle"], brief=brief, kind=choice["kind"])

    # Save to file to verify
    with open("script.json", "w", encoding="utf-8") as f:
        json.dump(script, f, ensure_ascii=False, indent=4)
