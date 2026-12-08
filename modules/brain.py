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

# Longest a single retry will sleep. Past this it is quicker to switch models.
MAX_RETRY_WAIT = 20

# Used when the main model is overloaded (503) or out of quota.
DEFAULT_FALLBACK_MODEL = "gemini-3.5-flash-lite"

# Per request. Scripts come back in well under this; a hung call should not
# hold up the run.
REQUEST_TIMEOUT_MS = 90_000

# The composer picks background music by mood, so the script may only use these.
MOODS = ("mysterious", "epic", "upbeat", "dramatic", "calm")

DEFAULT_NICHE = "edutainment: science, history, technology, nature, space and surprising facts"

LANG_NAMES = {"pt-BR": "Brazilian Portuguese", "en": "English"}

# Openers that make a viewer swipe away, in both script languages.
WEAK_OPENERS = ("did you know", "have you ever", "hi ", "hello", "hey ", "welcome", "in this video",
                "today we", "você sabia", "voce sabia", "já pensou", "olá", "oi ", "neste vídeo",
                "nesse vídeo", "hoje vamos", "bem-vindo")

# Calls to action that do not belong in the last line.
CTA_WORDS = ("subscribe", "like and", "follow for", "inscreva", "curta o", "deixe seu like", "siga o canal")


# Claude writes the topics, research, scripts, stories and titles itself, in
# Claude Code sessions (see CLAUDE.md). Gemini writes only with USE_GEMINI=1.
GEMINI_OFF = ("Gemini is turned off: Claude writes the scripts, stories and titles in a Claude Code "
              "session (see CLAUDE.md). Set USE_GEMINI=1 in .env to let Gemini write again.")


class GeminiDisabled(RuntimeError):
    """Raised instead of calling Gemini while it is turned off."""


def gemini_enabled():
    """True when USE_GEMINI=1 lets Gemini write."""
    return (os.getenv("USE_GEMINI") or "").strip().lower() in ("1", "true", "yes", "on")


def _get_client():
    if not gemini_enabled():
        raise GeminiDisabled(GEMINI_OFF)
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set. Create a .env file or set the environment variable before running.")
    # Without a timeout one stalled request blocks the whole run indefinitely.
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS))

def _get_model():
    # An unset CI variable arrives as an empty string, not as None.
    return os.getenv("GEMINI_MODEL") or DEFAULT_MODEL

def _get_models():
    """The configured model first, then the fallback for when it is overloaded."""
    primary = _get_model()
    fallback = os.getenv("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL)
    return [primary] + ([fallback] if fallback and fallback != primary else [])

def _is_quota_exhausted(error):
    # A spent quota will not come back within this run; waiting it out only stalls.
    text = str(error)
    return "RESOURCE_EXHAUSTED" in text and "quota" in text.lower()

def _is_retryable(error):
    status = getattr(error, "code", None) or getattr(error, "status_code", None)
    if status in RETRYABLE_STATUSES:
        return True
    # Not every client error exposes a numeric code, so fall back to the text.
    text = str(error)
    if "timeout" in type(error).__name__.lower() or "timed out" in text.lower():
        return True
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

def _generate(prompt, retries=3, config=None):
    """
    Calls Gemini, riding out short overloads and switching to the fallback
    model when the main one stays overloaded or its quota is spent. Raises once
    every model has failed.
    """
    client = _get_client()
    last_error = None

    for model in _get_models():
        for attempt in range(retries):
            try:
                return client.models.generate_content(model=model, contents=prompt, config=config)
            except Exception as e:
                last_error = e
                if _is_quota_exhausted(e):
                    print(f"   ⚠️ {model}: quota exhausted.")
                    break
                if not _is_retryable(e):
                    raise
                if attempt == retries - 1:
                    print(f"   ⚠️ {model} still unavailable after {retries} attempts.")
                    break
                wait = min(_retry_delay(e) or 2 ** (attempt + 1), MAX_RETRY_WAIT)
                print(f"   ⚠️ {model} unavailable (attempt {attempt+1}/{retries}). Retrying in {wait:.0f}s...")
                time.sleep(wait)
    raise last_error

def _shared_run(a, b):
    """Longest run of consecutive words two sentences have in common."""
    a = re.findall(r"\w+", a.lower())
    b = re.findall(r"\w+", b.lower())
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            best = max(best, k)
    return best

def _parse_json(text):
    """Parses a JSON reply, tolerating the markdown fences models like to add."""
    clean = (text or "").strip()
    clean = re.sub(r"^```(?:json)?\s*", "", clean)
    clean = re.sub(r"\s*```$", "", clean)
    return json.loads(clean)


class ContentBrain:
    def pick_topic(self, lang="en", insights=""):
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

    def research(self, topic, angle="", lang="en"):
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

    # ------------------------------------------------------------------ script
    @staticmethod
    def _pacing(kind):
        if kind == "news":
            return (6, 7, 85, 110, "6-7 scenes, 30-40 seconds spoken in total (about 85-110 words). Fast, urgent.")
        return (8, 9, 110, 140, "8-9 scenes, 40-50 seconds spoken in total (about 110-140 words).")

    def generate_script(self, topic, lang="en", angle="", brief="", kind="evergreen"):
        """
        Writes the scene list, then has an editor pass check and fix it before
        anything is rendered: the hook, that every scene follows from the one
        before, that the main point is stated plainly, and that the ending lands.

        Scene 1 carries "hook_text" (on-screen title over the first seconds),
        plus "main_point" and "subject" for the metadata. The scene that states
        the main point carries "key_text", its on-screen title card. Scenes
        that name a specific thing carry "image", a search for a real picture.
        """
        lang_instruction = "Strictly in PORTUGUESE (Brasil)" if lang == "pt-BR" else "Strictly in ENGLISH"
        pacing = self._pacing(kind)[4]

        facts = (f"### RESEARCH (the only source for numbers, dates and names)\n{brief}"
                 if brief else
                 "### RESEARCH\nNone available. Avoid precise numbers or dates you are not certain of.")

        print(f"📝 Writing script in {lang} for: {topic}...")
        prompt = f"""
    You are the lead scriptwriter for a high-retention "Edutainment" YouTube Shorts channel.
    Topic: {topic}
    Angle: {angle or "(pick the most surprising angle)"}

    {facts}

    ### 0. DECIDE BEFORE WRITING
    - "subject": the specific real thing this video is about, in ENGLISH, the
      way its Wikipedia article is titled (e.g. "Antikythera mechanism").
    - "main_point": the ONE thing a viewer should remember, as one plain sentence.
      Everything in the script exists to set up and deliver this.

    ### 1. THE HOOK (scene 1 — decides whether anyone watches)
    - Write 5 different hook lines, then use the strongest as scene 1's text.
    - It must work in the first 2 seconds: open a curiosity gap in under 14
      words with a paradox, a shocking number, a bold claim, or "this ___
      shouldn't exist". Name or clearly point at the subject.
    - The hook must be honest: the video must actually answer it. No bait.
    - Never start with "Did you know", a question to the viewer like "Have you
      ever", a greeting, "In this video", or the channel.
    - "hook_text": the same idea as 2-6 punchy words for the on-screen title
      (e.g. "THIS RIVER RUNS BACKWARDS"), in the script language.

    ### 2. THE STORY ARC (it must make sense from start to end)
    - Scene 1: Hook.
    - Scene 2: Context. Within 5 seconds the viewer knows exactly what this is
      and why it matters. No slow build-up.
    - Middle scenes: How it works, step by step. Each scene answers the
      question the previous scene raised, so the viewer always wants the next
      line. Link them with words like "but", "so", "that's why", "then".
      Explain any term the first time it appears. No filler, no repetition.
    - Main-point scene (around 60-75% of the way through): states the
      main_point plainly. This is the payoff of the hook. Set
      "main_point_scene" to its id and "key_text" to the main point in 2-6
      punchy words for an on-screen title card (script language).
    - Final scene: a satisfying ending: the consequence or "so what" of the
      main point that leaves the viewer thinking "wow". Its last sentence must
      flow naturally back into scene 1's opening words, so a replay feels
      seamless, while still making sense as an ending. It is a complete
      sentence: never trail off with "..." or a cut-off half sentence. Do not
      repeat the hook's words in it: the replay itself says them next.
      No "subscribe", no "like", no "follow", no goodbye.

    ### 3. SCRIPT REQUIREMENTS (The Voiceover)
    - **Language:** Write the text strictly in {lang_instruction}.
    - **Perspective:** Strictly **3rd Person** ("Scientists found..." / "Cientistas descobriram...").
    - **Tone:** Engaging, fast-paced, logical. Short sentences (max 22 words per scene).
    - **Length:** {pacing}

    ### 4. VISUAL REQUIREMENTS
    - "image": a search phrase in ENGLISH for a real photo of the SPECIFIC
      thing the scene talks about, as found on Wikipedia / Wikimedia Commons
      (e.g. "Antikythera mechanism fragment", "Voyager 1 spacecraft",
      "Mariana Trench map"). REQUIRED for scene 1 and the main-point scene;
      also for every scene that names a specific place, animal, object,
      building, artwork, vehicle, event or phenomenon. "" only when the scene is
      purely general. Never a living person. Search for what the narration
      describes, not the camera or spacecraft that photographed it: "dark sand
      streaks Mars dunes", not "Mars Reconnaissance Orbiter".
    - For EVERY scene, also TWO stock-footage search terms in **ENGLISH**:
      - **visual_1:** Matches the *start* of the sentence (used when no picture is found).
      - **visual_2:** Matches the *end* of the sentence or provides context.
    - **Strictly Literal:** If the text is "The economy crashed," do NOT search "sad man". Search "Stock market red chart".
    - 2-4 words each, concrete nouns stock footage actually has. No real people's names, no logos.
    - Never repeat the same search term in two scenes.

    ### 5. MOOD
    - "mood" for each scene, one of: {", ".join(MOODS)}.

    ### OUTPUT FORMAT (Strict JSON object):
    {{
        "subject": "Wolves in Yellowstone National Park",
        "main_point": "Wolves made elk move, which let the trees regrow and changed the rivers' course.",
        "hook_options": ["...", "...", "...", "...", "..."],
        "hook_text": "WOLVES MOVED RIVERS",
        "main_point_scene": 6,
        "key_text": "WOLVES MOVED RIVERS",
        "scenes": [
            {{
                "id": 1,
                "text": "In 1995, fourteen wolves were released into Yellowstone, and they changed the rivers.",
                "image": "Yellowstone gray wolf",
                "visual_1": "wolves running snow aerial",
                "visual_2": "river flowing forest drone",
                "mood": "mysterious"
            }}
        ]
    }}
    """

        # Unattended runs cannot recover from a single malformed reply, so retry.
        draft = None
        for attempt in range(3):
            response = _generate(prompt)
            try:
                draft = self._parse_draft(_parse_json(response.text))
            except json.JSONDecodeError:
                print(f"   ⚠️ Invalid JSON (attempt {attempt+1}/3). Raw output:")
                print((response.text or "")[:500])
                continue
            if draft:
                break
            print(f"   ⚠️ Script had no usable scenes (attempt {attempt+1}/3).")

        if not draft:
            print("❌ Script generation failed after 3 attempts.")
            return None

        draft = self.review_script(draft, topic, angle, brief, lang, kind)
        return self._finalize(draft)

    def review_script(self, draft, topic, angle="", brief="", lang="en", kind="evergreen", rounds=2):
        """
        An editor pass over the draft before anything is rendered. Automatic
        checks catch the mechanical problems (weak opener, missing main point,
        a call to subscribe); the model reads it as a viewer would and fixes
        the hook, the logic between scenes and the ending. Returns the best
        version seen; the draft itself if the editor is unavailable.
        """
        language = LANG_NAMES.get(lang, lang)
        best, best_issues = draft, self._check_script(draft, kind)

        for round_no in range(1, rounds + 1):
            issues = self._check_script(draft, kind)
            print(f"🧐 Reviewing script (round {round_no}/{rounds})...")
            if issues:
                for issue in issues:
                    print(f"   • {issue}")

            prompt = f"""
    You are the senior editor of a high-retention YouTube Shorts channel. Below is
    a draft script (JSON). Read it out loud in your head as a viewer scrolling
    past would hear it, then fix it so it is ready to record.

    Topic: {topic}
    Angle: {angle or "(none given)"}
    Language of the narration: {language}

    ### RESEARCH (the only source for numbers, dates and names)
    {brief or "None. Remove any precise number or date that is not certain."}

    ### AUTOMATIC CHECKS FOUND
    {chr(10).join("- " + i for i in issues) if issues else "- nothing"}

    ### SCORE EACH 1-10, then fix everything below 9
    1. hook: Would a viewer stop scrolling within 2 seconds? Is it concrete,
       surprising, under 14 words, about the real subject, and honestly paid
       off later? No "Did you know", no greeting, no question to the viewer.
    2. clarity: Does scene 2 tell the viewer what this is and why it matters?
       Is every term explained? Would someone with no background follow it?
    3. flow: Does each scene follow logically from the one before, with no
       jumps, contradictions, repetition or filler? Does the story make sense
       from start to end? The mechanism the middle scenes build up must be the
       same one the main point names: never set up one explanation (e.g. gas
       pressure) and then pay off a different one (e.g. sliding sand).
       "subject" must be the thing the main point is about.
    4. main_point: Is the main point stated plainly in the main-point scene,
       and does it answer the hook? Does "key_text" match it?
    5. ending: Does the last scene land a satisfying payoff (not a summary,
       not a call to subscribe), and does its last sentence lead naturally back
       into scene 1 so a replay feels seamless? It must be a complete sentence,
       never trailing off with "...".
    6. visuals: Does every scene that names a specific thing have an "image"
       search for a real photo of it (scene 1 and the main-point scene always)?
       Do visual_1 / visual_2 literally match the words?

    ### RULES FOR THE REVISED SCRIPT
    - Same JSON format and fields as the draft, narration in {language}.
    - Keep the length: {self._pacing(kind)[4]}
    - Only facts from the research. Third person. Max 22 words per scene.
    - "approved" is true only if every score is 9 or more after your fixes.

    ### DRAFT
    {json.dumps(draft, ensure_ascii=False, indent=1)}

    Return ONLY strict JSON:
    {{"scores": {{"hook": 0, "clarity": 0, "flow": 0, "main_point": 0, "ending": 0, "visuals": 0}},
      "problems_found": ["what was wrong and how you fixed it", "..."],
      "approved": true,
      "script": {{ ...the full revised script, same format as the draft... }}}}
    """
            try:
                review = _parse_json(_generate(prompt).text)
                revised = self._parse_draft(review.get("script"))
            except Exception as e:
                print(f"   ⚠️ Script review unavailable ({str(e)[:120]}). Using the best version so far.")
                break
            if not revised:
                print("   ⚠️ Editor returned no usable script. Keeping the previous version.")
                break

            scores = review.get("scores") or {}
            if scores:
                print("   📊 " + ", ".join(f"{k} {v}" for k, v in scores.items()))
            for problem in (review.get("problems_found") or [])[:6]:
                print(f"   ✏️ {str(problem)[:160]}")

            revised_issues = self._check_script(revised, kind)
            # The editor's version wins unless it broke more than it fixed.
            if len(revised_issues) <= len(best_issues):
                best, best_issues = revised, revised_issues
            draft = revised

            if review.get("approved") is True and not revised_issues:
                print("   ✅ Script approved by the editor.")
                break

        if best_issues:
            print(f"   ⚠️ Going ahead with {len(best_issues)} minor issue(s) left.")
        return best

    def _parse_draft(self, data):
        """
        Normalizes a script reply into {"subject", "main_point", "hook_text",
        "key_text", "main_point_scene", "scenes"}. None when it has no scenes.
        """
        if isinstance(data, list):
            data = {"scenes": data}
        if not isinstance(data, dict):
            return None
        scenes = self._sanitize(data.get("scenes"))
        if not scenes:
            return None
        try:
            main_scene = int(data.get("main_point_scene") or 0)
        except (TypeError, ValueError):
            main_scene = 0
        return {
            "subject": str(data.get("subject") or "").strip(),
            "main_point": str(data.get("main_point") or "").strip(),
            "hook_text": str(data.get("hook_text") or "").strip(),
            "key_text": str(data.get("key_text") or "").strip(),
            "main_point_scene": main_scene,
            "scenes": [{k: s.get(k, "") for k in ("id", "text", "image", "visual_1", "visual_2", "mood")}
                       for s in scenes],
        }

    def _check_script(self, draft, kind="evergreen"):
        """Mechanical problems a script must not ship with, as readable lines."""
        issues = []
        scenes = draft["scenes"]
        min_scenes, max_scenes, min_words, max_words, _ = self._pacing(kind)
        first = scenes[0]["text"]
        opener = first.lower().strip(" ¿¡\"'")

        if not min_scenes - 1 <= len(scenes) <= max_scenes + 1:
            issues.append(f"Has {len(scenes)} scenes; needs {min_scenes}-{max_scenes}.")
        total = sum(len(s["text"].split()) for s in scenes)
        if not min_words * 0.85 <= total <= max_words * 1.15:
            issues.append(f"Narration is {total} words; needs about {min_words}-{max_words}.")
        if any(opener.startswith(b) for b in WEAK_OPENERS):
            issues.append("Hook starts with a weak opener (did you know / greeting / 'in this video').")
        if len(first.split()) > 18:
            issues.append(f"Hook is {len(first.split())} words; it must land in under 14.")
        if not draft["hook_text"]:
            issues.append("hook_text (on-screen hook title) is missing.")
        if not draft["main_point"]:
            issues.append("main_point is missing: the video has no clear takeaway.")
        if not 2 <= draft["main_point_scene"] <= len(scenes):
            issues.append("main_point_scene does not point at a scene after the hook.")
        if not draft["key_text"]:
            issues.append("key_text (on-screen main point) is missing.")
        if not scenes[0]["image"] and not draft["subject"]:
            issues.append("Scene 1 has no 'image': the viewer never sees what the video is about.")
        long_scenes = [s["id"] for s in scenes if len(s["text"].split()) > 26]
        if long_scenes:
            issues.append(f"Scene(s) {long_scenes} are too long to follow; max 22 words.")
        last = scenes[-1]["text"].lower()
        if last.rstrip().endswith(("...", "…")) or last.rstrip()[-1:] not in ".!?\"'”":
            issues.append("The last scene trails off; it must end on a complete, satisfying sentence.")
        if _shared_run(first, scenes[-1]["text"]) >= 5 and len(scenes) > 1:
            issues.append("The last scene repeats the hook word for word; on replay the viewer hears it twice.")
        if any(word in last for word in CTA_WORDS):
            issues.append("The last scene asks to subscribe/like/follow; it must end on the payoff.")
        return issues

    @staticmethod
    def _finalize(draft):
        """Turns a reviewed draft into the scene list the pipeline renders."""
        scenes = draft["scenes"]
        subject = draft["subject"]
        # Scene 1 and the main point always show the real subject.
        if subject and not scenes[0].get("image"):
            scenes[0]["image"] = subject
        main_index = draft["main_point_scene"] - 1
        if not 1 <= main_index < len(scenes):
            # Main point unplaced: the scene about two thirds of the way in.
            main_index = max(1, round(len(scenes) * 0.65) - 1)
        if subject and not scenes[main_index].get("image"):
            scenes[main_index]["image"] = subject
        scenes[main_index]["key_text"] = draft["key_text"]

        scenes[0]["hook_text"] = draft["hook_text"]
        scenes[0]["main_point"] = draft["main_point"]
        scenes[0]["subject"] = subject

        print(f"   🪝 Hook: {scenes[0]['text']}")
        if draft["main_point"]:
            print(f"   🎯 Main point (scene {main_index + 1}): {draft['main_point']}")
        print(f"   🏁 Ending: {scenes[-1]['text']}")
        return scenes

    def generate_metadata(self, topic, script_data, lang="en", trend=""):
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
    Main point of the video: {script_data[0].get("main_point") or "(see narration)"}
    Narration: {narration}

    Rules:
    - "title": under 70 characters. Curiosity-driven: tease the twist without
      giving the main point away; the title must promise exactly what the
      video delivers. May start with ONE fitting emoji. Include the trend's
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
            for field in ('image', 'visual_1', 'visual_2'):
                scene[field] = str(scene.get(field) or "").strip()
            if not scene['visual_1']:
                scene['visual_1'] = scene['image'] or "abstract background"
            if not scene['visual_2']:
                scene['visual_2'] = scene['visual_1']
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
