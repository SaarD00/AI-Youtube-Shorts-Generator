"""
Learns from the channel's own results.

For every uploaded short at least MIN_AGE_DAYS old, it pulls views, average
view duration and average percentage viewed from the YouTube Analytics API and
stores them with the topic, trend and hook the video used. The topic picker
then sees which kinds of videos held viewers and which were swiped away.

Needs the analytics scopes: re-run authorize_youtube.py once if your token was
minted before they were added. Without them this module just says so and the
pipeline carries on.

    python -m modules.analytics          # refresh stats and print the report
"""
import json
import os
from datetime import date, datetime, timedelta

from modules.publisher import (ANALYTICS_SCOPE, PROJECT_DIR, get_credentials,
                               has_credentials, load_history, load_sidecar)

PERFORMANCE_FILE = os.path.join(PROJECT_DIR, "assets", "performance.json")
FINAL_DIR = os.path.join(PROJECT_DIR, "assets", "final")

# Shorts get most of their views in the first days; younger stats mislead.
MIN_AGE_DAYS = 2
# Refresh at most this often; each video costs one Analytics API query.
REFRESH_HOURS = 20


def _load():
    try:
        with open(PERFORMANCE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save(data):
    os.makedirs(os.path.dirname(PERFORMANCE_FILE), exist_ok=True)
    with open(PERFORMANCE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _is_stale(data):
    try:
        last = datetime.fromisoformat(data.get("_updated", ""))
    except ValueError:
        return True
    return datetime.now() - last > timedelta(hours=REFRESH_HOURS)


def refresh(force=False):
    """
    Updates assets/performance.json. Returns True if stats were refreshed.
    Never raises: a broken analytics call must not stop a video from rendering.
    """
    data = _load()
    if not force and not _is_stale(data):
        return False
    if not has_credentials():
        return False

    try:
        from googleapiclient.discovery import build
        credentials = get_credentials([ANALYTICS_SCOPE])
        service = build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)
    except Exception as e:
        print(f"   ⚠️ Analytics unavailable ({str(e)[:120]}). "
              "Re-run authorize_youtube.py to grant analytics access.")
        return False

    today = date.today()
    videos = data.setdefault("videos", {})
    updated = 0
    for entry in load_history():
        if not isinstance(entry, dict) or not entry.get("video_id"):
            continue
        try:
            uploaded = datetime.strptime(entry["uploaded_at"][:10], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            continue
        if (today - uploaded).days < MIN_AGE_DAYS:
            continue

        try:
            report = service.reports().query(
                ids="channel==MINE",
                startDate=uploaded.isoformat(),
                endDate=today.isoformat(),
                metrics="views,averageViewDuration,averageViewPercentage,likes,subscribersGained",
                filters=f"video=={entry['video_id']}",
            ).execute()
        except Exception as e:
            print(f"   ⚠️ Analytics query failed for {entry['video_id']}: {str(e)[:120]}")
            continue

        rows = report.get("rows") or [[0, 0, 0, 0, 0]]
        views, avg_duration, avg_percent, likes, subs = rows[0]
        sidecar = load_sidecar(os.path.join(FINAL_DIR, entry.get("filename", ""))) or {}
        videos[entry["video_id"]] = {
            "title": entry.get("title", ""),
            "topic": sidecar.get("topic", ""),
            "trend": sidecar.get("trend", ""),
            "kind": sidecar.get("kind", ""),
            "hook": sidecar.get("hook", ""),
            "uploaded": uploaded.isoformat(),
            "views": int(views),
            "avg_view_seconds": round(float(avg_duration), 1),
            "avg_view_percent": round(float(avg_percent), 1),
            "likes": int(likes),
            "subscribers": int(subs),
        }
        updated += 1

    data["_updated"] = datetime.now().isoformat(timespec="seconds")
    _save(data)
    if updated:
        print(f"   📊 Analytics refreshed for {updated} video(s).")
    return True


def insights(limit=5):
    """
    A short text block for the topic picker: what held viewers, what did not.
    Empty when there is too little data to say anything.
    """
    videos = list(_load().get("videos", {}).values())
    if len(videos) < 4:
        return ""

    # Retention decides whether Shorts get pushed; views confirm it.
    ranked = sorted(videos, key=lambda v: (v["avg_view_percent"], v["views"]), reverse=True)

    def line(v):
        return (f'- "{v["topic"] or v["title"]}" ({v["kind"] or "?"}'
                + (f', trend: {v["trend"]}' if v["trend"] else "")
                + f') — {v["views"]:,} views, {v["avg_view_percent"]}% watched'
                + (f', hook: "{v["hook"]}"' if v["hook"] else ""))

    best = ranked[:limit]
    worst = ranked[-limit:] if len(ranked) > limit else []
    text = "Best performers (make more like these):\n" + "\n".join(line(v) for v in best)
    if worst:
        text += "\n\nWorst performers (avoid these patterns):\n" + "\n".join(line(v) for v in reversed(worst))
    return text


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    refresh(force=True)
    print(insights() or "Not enough data yet: need at least 4 uploads older than "
          f"{MIN_AGE_DAYS} days.")
