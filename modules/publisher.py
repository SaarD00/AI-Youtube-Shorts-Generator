"""
The one YouTube uploader every entry point uses (main.py --upload, upload.py,
upload_scheduled.py, daily_pipeline.py).

Credentials, in order:
1. YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN from the
   environment — minted once with authorize_youtube.py. Works unattended.
2. token.pickle in the project root, left by the older uploader. Still honoured
   so an existing VM keeps working; it is refreshed and saved back.

It also owns the shared upload history (assets/final/upload_history.json) and
the per-video sidecar metadata (<video>.json) that main.py writes at render time.
"""
import json
import os
import pickle
import random
import time
from datetime import datetime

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


def get_credentials(scopes=None):
    """
    Returns refreshed Google credentials, or raises RuntimeError explaining how
    to set them up. Never opens a browser: scheduled runs have nobody to click.
    """
    scopes = scopes or SCOPES
    client_id = os.getenv("YOUTUBE_CLIENT_ID")
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET")
    refresh_token = os.getenv("YOUTUBE_REFRESH_TOKEN")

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


def has_credentials():
    return bool(
        (os.getenv("YOUTUBE_CLIENT_ID") and os.getenv("YOUTUBE_CLIENT_SECRET")
         and os.getenv("YOUTUBE_REFRESH_TOKEN"))
        or os.path.exists(LEGACY_TOKEN_FILE)
    )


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

def load_history():
    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            history = json.load(f)
        return history if isinstance(history, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def uploaded_filenames():
    return {
        entry.get("filename") if isinstance(entry, dict) else entry
        for entry in load_history()
    }


def record_upload(video_path, video_id, title):
    os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
    history = load_history()
    history.append({
        "filename": os.path.basename(video_path),
        "video_id": video_id,
        "title": title,
        "url": f"https://youtube.com/shorts/{video_id}",
        "uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=4)


# --- Uploader ----------------------------------------------------------------

class YouTubeUploader:
    """
    Uploads a finished short to YouTube without ever needing a browser.
    """

    def __init__(self):
        if not has_credentials():
            raise RuntimeError(
                "YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN are not set. "
                "Run authorize_youtube.py once and copy the values it prints into your .env file."
            )
        self._youtube = None

    def _service(self):
        if self._youtube is None:
            self._youtube = build("youtube", "v3", credentials=get_credentials(SCOPES),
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
               category_id="27", language=None):
        """
        Uploads video_path and returns {"id", "url"}, or None on failure.

        privacy_status defaults to 'private' on purpose: an unverified Google
        Cloud project has its uploads forced private anyway, and it gives you a
        chance to review before anything goes live.
        """
        if not os.path.exists(video_path):
            print(f"❌ Upload skipped: {video_path} does not exist.")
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

        body = {
            "snippet": snippet,
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        }

        print(f"📤 Uploading to YouTube as '{privacy_status}': {title}")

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
        record_upload(video_path, video_id, title)
        print(f"✅ Uploaded: {url}")
        return {"id": video_id, "url": url}
