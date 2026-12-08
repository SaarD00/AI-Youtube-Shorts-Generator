"""
The one YouTube uploader every entry point uses (main.py --upload, upload.py,
upload_scheduled.py, daily_pipeline.py).

Credentials, in order:
1. YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN from the
   environment — minted once with authorize_youtube.py. Works unattended.
2. token.pickle in the project root, left by the older uploader. Still honoured
   so an existing VM keeps working; it is refreshed and saved back.

A second channel (another YouTube account, e.g. the parkour-story channel)
is a "channel profile": its refresh token lives in YOUTUBE_REFRESH_TOKEN_<NAME>
(minted with `authorize_youtube.py --channel <name>`), and it may have its own
YOUTUBE_CLIENT_ID_<NAME> / YOUTUBE_CLIENT_SECRET_<NAME>, else it shares the main
client. Pass channel="<name>" to YouTubeUploader. A channel never falls back to
the main channel's token, so a video cannot land on the wrong channel.

It also owns the upload history (assets/final/upload_history.json, one file per
channel profile) and the per-video sidecar metadata (<video>.json) written at
render time.
"""
import json
import os
import pickle
import random
import time
from datetime import datetime, timezone

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"

# Uploading only needs the first scope. authorize_youtube.py asks for all three
# so the analytics feedback loop can read how each video performed; read-only
# scopes cannot change anything on the channel.
SCOPES = [UPLOAD_SCOPE]
ALL_SCOPES = [UPLOAD_SCOPE, READONLY_SCOPE, ANALYTICS_SCOPE]

TOKEN_URI = "https://oauth2.googleapis.com/token"
LEGACY_TOKEN_FILE = os.path.join(PROJECT_DIR, "token.pickle")

HISTORY_FILE = os.path.join(PROJECT_DIR, "assets", "final", "upload_history.json")

CHUNK_SIZE = 4 * 1024 * 1024  # must be a multiple of 256 KB
MAX_RETRIES = 8
RETRYABLE_STATUS_CODES = (500, 502, 503, 504)


def channel_key(name, channel=None):
    """YOUTUBE_REFRESH_TOKEN for the main channel, YOUTUBE_REFRESH_TOKEN_PARKOUR for channel 'parkour'."""
    return f"{name}_{channel.upper()}" if channel else name


def channel_settings(channel=None):
    """(client_id, client_secret, refresh_token) for a channel profile."""
    if not channel:
        return (os.getenv("YOUTUBE_CLIENT_ID"), os.getenv("YOUTUBE_CLIENT_SECRET"),
                os.getenv("YOUTUBE_REFRESH_TOKEN"))
    # The OAuth client may be shared with the main channel; the token never is.
    return (os.getenv(channel_key("YOUTUBE_CLIENT_ID", channel)) or os.getenv("YOUTUBE_CLIENT_ID"),
            os.getenv(channel_key("YOUTUBE_CLIENT_SECRET", channel)) or os.getenv("YOUTUBE_CLIENT_SECRET"),
            os.getenv(channel_key("YOUTUBE_REFRESH_TOKEN", channel)))


def get_credentials(scopes=None, channel=None):
    """
    Returns refreshed Google credentials, or raises RuntimeError explaining how
    to set them up. Never opens a browser: scheduled runs have nobody to click.
    """
    scopes = scopes or SCOPES
    client_id, client_secret, refresh_token = channel_settings(channel)

    if client_id and client_secret and refresh_token:
        credentials = Credentials(
            token=None,
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
            token_uri=TOKEN_URI,
            scopes=scopes,
        )
        credentials.refresh(Request())
        return credentials

    if channel:
        raise RuntimeError(
            f"No YouTube credentials for channel '{channel}'. Run "
            f"`python authorize_youtube.py --channel {channel}`, sign in with that channel's "
            f"Google account, and it saves {channel_key('YOUTUBE_REFRESH_TOKEN', channel)} to .env."
        )

    if os.path.exists(LEGACY_TOKEN_FILE):
        with open(LEGACY_TOKEN_FILE, "rb") as token:
            credentials = pickle.load(token)
        missing = [s for s in scopes if s not in (credentials.scopes or [])]
        if missing:
            raise RuntimeError(
                f"token.pickle was not granted {', '.join(missing)}. "
                "Run authorize_youtube.py and put the printed values in .env."
            )
        if not credentials.valid:
            credentials.refresh(Request())
            with open(LEGACY_TOKEN_FILE, "wb") as token:
                pickle.dump(credentials, token)
        return credentials

    raise RuntimeError(
        "No YouTube credentials. Run authorize_youtube.py once and copy the "
        "values it prints into your .env file."
    )


def has_credentials(channel=None):
    if channel:
        return all(channel_settings(channel))
    return bool(all(channel_settings()) or os.path.exists(LEGACY_TOKEN_FILE))


# --- Sidecar metadata ------------------------------------------------------

def sidecar_path(video_path):
    return os.path.splitext(video_path)[0] + ".json"


def load_sidecar(video_path):
    """The metadata main.py saved next to the video, or None."""
    try:
        with open(sidecar_path(video_path), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def save_sidecar(video_path, data):
    with open(sidecar_path(video_path), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# --- Upload history --------------------------------------------------------

def history_file(channel=None):
    """Each channel profile keeps its own history, so analytics only sees the main channel's."""
    if not channel:
        return HISTORY_FILE
    return os.path.join(os.path.dirname(HISTORY_FILE), f"upload_history_{channel}.json")


def load_history(channel=None):
    try:
        with open(history_file(channel), encoding="utf-8") as f:
            history = json.load(f)
        return history if isinstance(history, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def uploaded_filenames(channel=None):
    return {
        entry.get("filename") if isinstance(entry, dict) else entry
        for entry in load_history(channel)
    }


def record_upload(video_path, video_id, title, channel=None, publish_at=None):
    path = history_file(channel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    history = load_history(channel)
    entry = {
        "filename": os.path.basename(video_path),
        "video_id": video_id,
        "title": title,
        "url": f"https://youtube.com/shorts/{video_id}",
        "uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if publish_at:
        entry["publish_at"] = publish_at  # UTC; the video is private until then
    history.append(entry)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=4)


# --- Uploader ----------------------------------------------------------------

class YouTubeUploader:
    """
    Uploads a finished short to YouTube without ever needing a browser.
    """

    def __init__(self, channel=None):
        self.channel = channel or None
        if not has_credentials(self.channel):
            if self.channel:
                get_credentials(SCOPES, self.channel)  # raises with the how-to
            raise RuntimeError(
                "YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN are not set. "
                "Run authorize_youtube.py once and copy the values it prints into your .env file."
            )
        self._youtube = None

    def _service(self):
        if self._youtube is None:
            self._youtube = build("youtube", "v3", credentials=get_credentials(SCOPES, self.channel),
                                  cache_discovery=False)
        return self._youtube

    @staticmethod
    def _error_reason(error):
        try:
            return json.loads(error.content.decode("utf-8"))["error"]["errors"][0]["reason"]
        except Exception:
            return ""

    def _resumable_upload(self, request):
        response = None
        retry = 0
        while response is None:
            try:
                status, response = request.next_chunk()
                if status:
                    print(f"   📈 {int(status.progress() * 100)}%")
            except HttpError as e:
                if e.resp.status in RETRYABLE_STATUS_CODES and retry < MAX_RETRIES:
                    retry += 1
                    wait = 2 ** retry + random.uniform(0, 1)
                    print(f"   ⚠️ Transient upload error ({e.resp.status}). Retrying in {wait:.0f}s...")
                    time.sleep(wait)
                    continue
                reason = self._error_reason(e)
                if reason in ("quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded"):
                    print(f"❌ YouTube quota reached ({reason}). It resets at midnight Pacific time.")
                raise
            except (OSError, ConnectionError) as e:
                if retry >= MAX_RETRIES:
                    raise
                retry += 1
                wait = 2 ** retry + random.uniform(0, 1)
                print(f"   ⚠️ Network error ({type(e).__name__}). Retrying in {wait:.0f}s...")
                time.sleep(wait)
        return response

    def upload(self, video_path, title, description, tags=None, privacy_status="private",
               category_id="27", language=None, publish_at=None):
        """
        Uploads video_path and returns {"id", "url"}, or None on failure.

        privacy_status defaults to 'private' on purpose: an unverified Google
        Cloud project has its uploads forced private anyway, and it gives you a
        chance to review before anything goes live.

        publish_at (a timezone-aware datetime) uploads the video as private and
        lets YouTube make it public at that time, so nothing has to run then.
        """
        if not os.path.exists(video_path):
            print(f"❌ Upload skipped: {video_path} does not exist.")
            return None

        # A video rendered for one channel (its sidecar says which) is never
        # uploaded to another.
        meant_for = (load_sidecar(video_path) or {}).get("channel") or None
        if meant_for != self.channel:
            print(f"❌ Upload skipped: {os.path.basename(video_path)} was made for channel "
                  f"'{meant_for or 'main'}', not '{self.channel or 'main'}'.")
            return None

        # YouTube truncates past these limits, so trim deliberately instead.
        title = (title or os.path.basename(video_path))[:100]
        description = (description or "")[:5000]
        if "#Shorts" not in description:
            description = f"{description.strip()}\n\n#Shorts".strip()

        # YouTube rejects the whole upload if the tags add up to over 500 chars.
        kept_tags, length = [], 0
        for tag in tags or []:
            if length + len(tag) + 2 > 480:
                break
            kept_tags.append(tag)
            length += len(tag) + 2

        snippet = {
            "title": title,
            "description": description,
            "tags": kept_tags,
            "categoryId": str(category_id),
        }
        if language:
            snippet["defaultLanguage"] = language
            snippet["defaultAudioLanguage"] = language

        status = {"privacyStatus": privacy_status, "selfDeclaredMadeForKids": False}
        if publish_at is not None:
            if publish_at.tzinfo is None:
                print("❌ Upload skipped: publish_at needs a timezone.")
                return None
            when = publish_at.astimezone(timezone.utc)
            if when <= datetime.now(timezone.utc):
                print(f"❌ Upload skipped: publish_at {when.isoformat()} is in the past.")
                return None
            # YouTube only schedules private videos; it flips them to public at publishAt.
            privacy_status = "private"
            status["privacyStatus"] = privacy_status
            status["publishAt"] = when.strftime("%Y-%m-%dT%H:%M:%SZ")

        body = {"snippet": snippet, "status": status}

        print(f"📤 Uploading to YouTube as '{privacy_status}': {title}")
        if "publishAt" in status:
            print(f"   🕒 Goes public at {status['publishAt']} (UTC)")

        try:
            service = self._service()
        except Exception as e:
            print(f"❌ YouTube auth failed: {e}")
            return None

        try:
            media = MediaFileUpload(video_path, chunksize=CHUNK_SIZE, resumable=True,
                                    mimetype="video/mp4")
            request = service.videos().insert(part="snippet,status", body=body, media_body=media)
            response = self._resumable_upload(request)
        except Exception as e:
            print(f"❌ Upload failed: {e}")
            return None

        video_id = (response or {}).get("id")
        if not video_id:
            print(f"❌ Upload returned no video id: {response}")
            return None

        url = f"https://youtube.com/shorts/{video_id}"
        record_upload(video_path, video_id, title, self.channel,
                      publish_at=status.get("publishAt"))
        print(f"✅ Uploaded: {url}")
        return {"id": video_id, "url": url}
