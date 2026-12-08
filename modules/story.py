"""
Writes the "crazy story" for the parkour-story template: an original, made-up,
first-person story read over Minecraft parkour gameplay.

The stories are fiction and say so in the description. They never retell a
real post or a real person's life, and they stay family-friendly: Minecraft's
audience is young.
"""
import glob
import json
import os
import random
import re
from datetime import datetime

from modules.brain import CTA_WORDS, LANG_NAMES, MOODS, WEAK_OPENERS, _generate, _parse_json

TEMPLATE = "parkour_story"

HISTORY_FILE = os.path.join(os.getcwd(), "assets", "story_history.json")
SCRIPTS_DIR = os.path.join(os.getcwd(), "assets", "scripts")

# About 50-60 seconds at a normal narration pace.
MIN_WORDS, MAX_WORDS = 120, 175
MAX_HOOK_WORDS = 16

# Picked at random so the channel does not tell the same kind of story twice in a row.
GENRES = (
    "a neighbour feud that escalates in a ridiculous but harmless way",
    "a roommate with a baffling secret habit that turns out to have a sweet reason",
    "a family gathering where one tiny lie snowballs out of control",
    "a school project or science fair that goes spectacularly wrong",
    "a first day at a strange new job",
    "a pet that is clearly smarter than everyone in the house",
    "a mix-up with a delivery, a package or a wrong address",
    "a petty, harmless revenge on someone who kept taking credit",
    "a vacation where everything goes wrong in the funniest order",
    "a mystery in an apartment building that has a ridiculous explanation",
    "a talent show, competition or tryout with an unexpected winner",
    "a group chat message sent to the wrong person",
    "an inheritance of something bizarre from a great-aunt",
    "a wedding or birthday party saved at the last second by an unlikely hero",
    "a babysitting job with a kid who outsmarts the narrator",
    "a road trip with a GPS, a map and a stubborn relative",
)

RULES = """
CONTENT RULES (hard requirements):
- Completely original and FICTIONAL. Do not retell any real post, news story or real person's life.
  Never claim the story is true ("this really happened", "true story").
- Family-friendly: the audience includes kids. No crime, violence, injuries, death, illness,
  abuse, cheating or romance drama, sexual content, drugs, alcohol, gambling, weapons,
  politics, religion, or medical/financial advice. No swearing.
- No real people, celebrities, brands, companies, products or apps by name. Invented first
  names only (e.g. "my neighbour Gary").
- No bullying a person for who they are; revenge, if any, is harmless, legal and petty.
STYLE:
- First person, past tense, spoken out loud: short punchy sentences, no lists, no headings.
- Sentence 1 is the hook and the on-screen title: a concrete, strange situation in at most
  {max_hook} words, e.g. "My neighbour has mowed his lawn at 3 a.m. every night for a year."
  Not a question, not "Did you know", no "Part 1".
- Shape: hook (a strange situation) -> why it matters to the narrator -> two or three
  escalating beats where the narrator tries something and it backfires -> the reveal.
- Every sentence raises the stakes or adds a surprise; no filler, no recap, no scenery
  lists ("we drove past X and Y").
- The ending is a twist that makes the viewer re-read the hook: the strange situation
  had a reason nobody suspected, and it was set up by a small detail mentioned earlier.
  One complete final sentence. No "Part 2", no "comment below", no call to subscribe.
- {min_words}-{max_words} words in total.
"""

PROMPT = """You write viral narrated story Shorts in {lang_name}. The narration plays over
Minecraft parkour gameplay; the gameplay has nothing to do with the story.

Write ONE new story. Kind of story: {genre}.
{premise_line}
{avoid_line}
{rules}
Return JSON only:
{{
  "premise": "one sentence: what the story is about",
  "mood": one of {moods},
  "scenes": [{{"id": 1, "text": "the hook sentence"}}, {{"id": 2, "text": "one or two sentences"}}, ...],
  "metadata": {{
    "title": "YouTube title, max 70 characters, may start with one emoji, no clickbait lies",
    "teaser": "one or two sentences for the description that tease the twist without spoiling it",
    "tags": ["8-12 search tags"]
  }}
}}
Use 7 to 12 scenes. Scene 1 is only the hook sentence."""


def word_count(scenes):
    return sum(len(re.findall(r"[\w'’-]+", s.get("text", ""))) for s in scenes)


def _load_history():
    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _recent(field, limit):
    """A field of the stories already told, then of drafts still waiting for review."""
    values = [e.get(field) for e in _load_history() if isinstance(e, dict)]
    for path in sorted(glob.glob(os.path.join(SCRIPTS_DIR, "story_*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                draft = json.load(f)
        except (OSError, ValueError):
            continue
        if not draft.get("rendered_to"):
            values.append(draft.get(field))
    return [v for v in values if v][-limit:]


def recent_premises(limit=40):
    return _recent("premise", limit)


def pick_genre():
    """A kind of story not used by recent stories or pending drafts, when there is one."""
    used = set(_recent("genre", len(GENRES) - 1))
    fresh = [g for g in GENRES if g not in used]
    return random.choice(fresh or GENRES)


def record_story(premise, title, genre=""):
    history = _load_history()
    history.append({"premise": premise, "title": title, "genre": genre,
                    "date": datetime.now().isoformat(timespec="seconds")})
    os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history[-500:], f, ensure_ascii=False, indent=2)


def check_story(scenes):
    """Problems a reviewer must look at. An empty list means none were found."""
    problems = []
    if not scenes:
        return ["no scenes"]
    hook = scenes[0]["text"]
    hook_words = len(hook.split())
    if hook_words > MAX_HOOK_WORDS:
        problems.append(f"hook is {hook_words} words (max {MAX_HOOK_WORDS})")
    if hook.lower().startswith(WEAK_OPENERS) or hook.rstrip().endswith("?"):
        problems.append("hook opens weakly or is a question")
    words = word_count(scenes)
    if not MIN_WORDS <= words <= MAX_WORDS:
        problems.append(f"story is {words} words (aim for {MIN_WORDS}-{MAX_WORDS})")
    last = scenes[-1]["text"].strip()
    if any(w in last.lower() for w in CTA_WORDS) or "part 2" in last.lower():
        problems.append("last line asks for a follow/subscribe or promises a part 2")
    if not last.endswith((".", "!", "”", '"')):
        problems.append("last line is not a complete sentence")
    return problems


def sanitize_scenes(scenes):
    """Keeps scenes that have text, renumbered 1..n. A scene is a dict with "text" or a plain string."""
    clean = []
    for scene in scenes or []:
        raw = scene.get("text") if isinstance(scene, dict) else scene
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        if text:
            clean.append({"id": len(clean) + 1, "text": text})
    return clean


def make_draft(data, lang="en", genre="", premise=None, author="gemini"):
    """
    Turns a written story into a draft for review. `data` has premise, mood,
    scenes (strings or {"text": ...}) and title/teaser/tags, either at the top
    level or under "metadata". Raises ValueError if the story is unusable.
    """
    scenes = sanitize_scenes(data.get("scenes"))
    if len(scenes) < 4:
        raise ValueError("the story has fewer than 4 scenes")
    mood = data.get("mood") if data.get("mood") in MOODS else "upbeat"
    meta = data.get("metadata") or {k: data.get(k) for k in ("title", "teaser", "tags")}
    title = str(meta.get("title") or scenes[0]["text"])[:100]
    tags = [str(t) for t in (meta.get("tags") or []) if str(t).strip()][:12]
    for tag in ("storytime", "minecraft parkour", "story", "shorts"):
        if tag not in tags:
            tags.append(tag)
    genre = str(data.get("genre") or genre or "")

    return {
        "template": TEMPLATE,
        "approved": False,
        "author": author,
        "premise": str(data.get("premise") or premise or genre or scenes[0]["text"]),
        "genre": genre,
        "lang": lang,
        "mood": mood,
        "scenes": scenes,
        "metadata": {
            "title": title,
            "teaser": str(meta.get("teaser") or "").strip(),
            "tags": tags,
        },
        "checks": check_story(scenes),
    }


class StoryWriter:
    """Has Gemini write a story. In a Claude Code session Claude writes them itself (story.py --from-file)."""

    def write(self, lang="en", premise=None):
        """Returns a draft dict for review, or raises on failure."""
        recent = recent_premises()
        genre = pick_genre()
        prompt = PROMPT.format(
            lang_name=LANG_NAMES.get(lang, "English"),
            genre=genre,
            premise_line=f"Build it on this premise: {premise}" if premise else "",
            avoid_line=("Do not reuse any of these earlier premises:\n- " + "\n- ".join(recent)) if recent else "",
            rules=RULES.format(max_hook=MAX_HOOK_WORDS, min_words=MIN_WORDS, max_words=MAX_WORDS),
            moods=", ".join(MOODS),
        )
        print(f"📝 Writing a {lang} story ({premise or genre})...")
        data = _parse_json(_generate(prompt).text)
        return make_draft(data, lang=lang, genre=genre, premise=premise, author="gemini")


def build_description(draft):
    """The description: teaser, the fiction note, hashtags."""
    teaser = draft.get("metadata", {}).get("teaser", "").strip()
    note = "This is a fictional story, narrated over Minecraft parkour gameplay."
    tags = "#storytime #minecraftparkour #story #Shorts"
    return "\n\n".join(p for p in (teaser, note, tags) if p)
