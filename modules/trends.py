"""
Collects what people are actually searching for and watching right now, so the
topic picker works from real trends instead of Gemini's training data.

Every source is free and optional. A source that fails (offline, blocked,
missing key) is skipped with a one-line note; the picker only needs one to work.

    Google Trends daily searches   RSS, no key
    Google News top stories        RSS, no key
    YouTube most popular           YOUTUBE_API_KEY (free), optional
    Reddit top posts of the day    no key, often rate-limited, optional
"""
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

import requests

# Generic client name: these are public feeds and nothing identifying is needed.
USER_AGENT = "AutoShortsAI/1.0 (trend research)"
TIMEOUT = 10

HISTORY_FILE = os.path.join(os.getcwd(), "assets", "topic_history.json")

# Topics covered within this window are not picked again.
HISTORY_DAYS = 60

DEFAULT_SUBREDDITS = "todayilearned,interestingasfuck,science,space,technology"

# Google News region settings per script language.
NEWS_EDITIONS = {
    "pt-BR": {"hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"},
    "en": {"hl": "en-US", "gl": "US", "ceid": "US:en"},
}
TREND_GEOS = {"pt-BR": "BR", "en": "US"}

# Google Trends' RSS puts traffic and news items in this namespace.
HT_NS = {"ht": "https://trends.google.com/trending/rss"}


def _get(url, **kwargs):
    headers = kwargs.pop("headers", {})
    headers.setdefault("User-Agent", USER_AGENT)
    response = requests.get(url, headers=headers, timeout=TIMEOUT, **kwargs)
    response.raise_for_status()
    return response


def _clean(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def google_trends(lang):
    """Today's fastest-rising searches, with approximate traffic and related headlines."""
    geo = TREND_GEOS.get(lang, "US")
    root = ET.fromstring(_get("https://trends.google.com/trending/rss", params={"geo": geo}).content)
    items = []
    for item in root.iter("item"):
        title = _clean(item.findtext("title"))
        if not title:
            continue
        traffic = _clean(item.findtext("ht:approx_traffic", namespaces=HT_NS))
        headlines = [
            _clean(news.findtext("ht:news_item_title", namespaces=HT_NS))
            for news in item.findall("ht:news_item", HT_NS)
        ]
        context = "; ".join(h for h in headlines if h)[:300]
        items.append({
            "source": "google_trends",
            "title": title,
            "signal": f"{traffic} searches" if traffic else "",
            "context": context,
        })
    return items


def google_news(lang):
    """Top stories plus the science and technology sections, which suit explainers."""
    edition = NEWS_EDITIONS.get(lang, NEWS_EDITIONS["en"])
    feeds = [
        "https://news.google.com/rss",
        "https://news.google.com/rss/headlines/section/topic/SCIENCE",
        "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY",
    ]
    items = []
    for feed in feeds:
        root = ET.fromstring(_get(feed, params=edition).content)
        for item in list(root.iter("item"))[:10]:
            # Titles arrive as "Headline - Publisher"; the publisher is noise.
            title = _clean(item.findtext("title")).rsplit(" - ", 1)[0]
            if title:
                items.append({"source": "google_news", "title": title, "signal": "", "context": ""})
    return items


def youtube_popular(lang):
    """What is trending on YouTube in the target region. Costs 1 quota unit."""
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        raise RuntimeError("YOUTUBE_API_KEY not set")
    response = _get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={
            "part": "snippet,statistics",
            "chart": "mostPopular",
            "regionCode": TREND_GEOS.get(lang, "US"),
            "maxResults": 25,
            "key": api_key,
        },
    )
    items = []
    for video in response.json().get("items", []):
        snippet = video.get("snippet", {})
        views = video.get("statistics", {}).get("viewCount")
        items.append({
            "source": "youtube_trending",
            "title": _clean(snippet.get("title")),
            "signal": f"{int(views):,} views" if views else "",
            "context": ", ".join(snippet.get("tags", [])[:6]),
        })
    return items


def reddit_top(lang):
    """Top posts of the day. Reddit blocks many anonymous clients, so this often fails."""
    subreddits = os.getenv("TREND_SUBREDDITS") or DEFAULT_SUBREDDITS
    items = []
    for sub in [s.strip() for s in subreddits.split(",") if s.strip()]:
        response = _get(f"https://www.reddit.com/r/{sub}/top.json", params={"t": "day", "limit": 8})
        for post in response.json().get("data", {}).get("children", []):
            data = post.get("data", {})
            if data.get("over_18") or data.get("stickied"):
                continue
            items.append({
                "source": f"reddit/{sub}",
                "title": _clean(data.get("title")),
                "signal": f"{data.get('ups', 0):,} upvotes",
                "context": "",
            })
    return items


SOURCES = {
    "google_trends": google_trends,
    "google_news": google_news,
    "youtube": youtube_popular,
    "reddit": reddit_top,
}

# Reddit is off by default: it answers most anonymous clients with 403.
# youtube is skipped quietly-ish when YOUTUBE_API_KEY is unset.
DEFAULT_SOURCES = "google_trends,google_news,youtube"


def collect(lang="en", sources=None):
    """
    Returns a de-duplicated list of trend candidates from every source that
    answered. An empty list means every source failed.
    """
    enabled = sources or (os.getenv("TREND_SOURCES") or DEFAULT_SOURCES).split(",")
    candidates, seen = [], set()
    for name in [s.strip() for s in enabled if s.strip()]:
        fetch = SOURCES.get(name)
        if not fetch:
            print(f"   ⚠️ Unknown trend source '{name}' — skipping.")
            continue
        try:
            found = fetch(lang)
        except Exception as e:
            print(f"   ⚠️ Trend source '{name}' unavailable ({str(e)[:80]}).")
            continue
        added = 0
        for item in found:
            key = item["title"].lower()
            if item["title"] and key not in seen:
                seen.add(key)
                candidates.append(item)
                added += 1
        print(f"   📈 {name}: {added} candidates")
    return candidates


# --- Topic history ---------------------------------------------------------

def load_history():
    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            history = json.load(f)
        return history if isinstance(history, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def recent_topics(days=HISTORY_DAYS):
    cutoff = datetime.now() - timedelta(days=days)
    recent = []
    for entry in load_history():
        try:
            if datetime.fromisoformat(entry["date"]) >= cutoff:
                recent.append(entry["topic"])
        except (KeyError, ValueError, TypeError):
            continue
    return recent + pending_draft_topics()


def pending_draft_topics():
    """
    Topics of scripts waiting for review in assets/scripts. They are not in the
    history until rendered, but a new draft must not pick the same topic.
    """
    folder = os.path.join(os.path.dirname(HISTORY_FILE), "scripts")
    topics = []
    if not os.path.isdir(folder):
        return topics
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                draft = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(draft, dict) and draft.get("topic") and not draft.get("rendered_to"):
            topics.append(draft["topic"])
    return topics


def record_topic(topic, source="", angle=""):
    os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
    history = load_history()
    history.append({
        "topic": topic,
        "source": source,
        "angle": angle,
        "date": datetime.now().isoformat(timespec="seconds"),
    })
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history[-500:], f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    for candidate in collect(os.getenv("TREND_LANG", "en")):
        print(f"[{candidate['source']}] {candidate['title']}  {candidate['signal']}")
