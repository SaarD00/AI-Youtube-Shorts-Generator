"""
One-time YouTube authorization.

Run this on a machine with a browser. It opens the Google consent screen once
and mints a refresh token that never needs a browser again. It is saved into
.env; for GitHub Actions copy it into repository secrets.

It asks for upload access plus read-only access to the channel's analytics,
which the topic picker uses to learn what performs well. Re-run it if your
token predates the analytics scopes.

    python authorize_youtube.py

It reads YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET from .env (or pass
--client-id / --client-secret).

A second channel (e.g. the parkour-story channel on its own Google account):

    python authorize_youtube.py --channel parkour

Sign in with THAT channel's account (and pick its channel if Google asks). It
saves YOUTUBE_REFRESH_TOKEN_PARKOUR and leaves the main channel's token alone.
While the Google Cloud project is in Testing mode, first add that account under
OAuth consent screen -> Test users.

Get the client id/secret from Google Cloud Console → APIs & Services →
Credentials → Create OAuth client ID → Desktop app, with the YouTube Data API v3
enabled for the project.
"""
import argparse
import os
import sys

from dotenv import load_dotenv, set_key
from google_auth_oauthlib.flow import InstalledAppFlow

from modules.publisher import ALL_SCOPES, channel_key

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(ENV_FILE)


def main():
    parser = argparse.ArgumentParser(description="Mint a YouTube refresh token.")
    parser.add_argument("--channel",
                        help="Channel profile name for a second YouTube account (e.g. parkour). "
                             "Its token is saved as YOUTUBE_REFRESH_TOKEN_<NAME>.")
    parser.add_argument("--client-id", help="OAuth client id (default: from .env).")
    parser.add_argument("--client-secret", help="OAuth client secret (default: from .env).")
    args = parser.parse_args()
    channel = (args.channel or "").strip().lower() or None
    if channel and not channel.isidentifier():
        parser.error("--channel must be a simple name like 'parkour'.")
    # A channel may have its own OAuth client; otherwise it shares the main one.
    args.client_id = (args.client_id or os.getenv(channel_key("YOUTUBE_CLIENT_ID", channel))
                      or os.getenv("YOUTUBE_CLIENT_ID"))
    args.client_secret = (args.client_secret or os.getenv(channel_key("YOUTUBE_CLIENT_SECRET", channel))
                          or os.getenv("YOUTUBE_CLIENT_SECRET"))

    if not args.client_id or not args.client_secret:
        parser.error("--client-id and --client-secret are required.")

    client_config = {
        "installed": {
            "client_id": args.client_id,
            "client_secret": args.client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }

    flow = InstalledAppFlow.from_client_config(client_config, ALL_SCOPES)
    # prompt='consent' forces Google to return a refresh token even if this
    # account already granted the scope on a previous run.
    credentials = flow.run_local_server(port=0, prompt="consent", access_type="offline")

    if not credentials.refresh_token:
        print("❌ Google did not return a refresh token. Revoke the app's access at "
              "https://myaccount.google.com/permissions and run this again.")
        return 1

    if os.path.exists(ENV_FILE):
        # quote_mode="never" keeps the plain KEY=value style of the file.
        for key, value in (("YOUTUBE_CLIENT_ID", args.client_id),
                           ("YOUTUBE_CLIENT_SECRET", args.client_secret),
                           ("YOUTUBE_REFRESH_TOKEN", credentials.refresh_token)):
            set_key(ENV_FILE, key, value, quote_mode="never")
        print("\n✅ Authorized. Saved YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and "
              "YOUTUBE_REFRESH_TOKEN to .env.")
        print("   For GitHub Actions, copy the same three values into repository secrets.")
    else:
        print("\n✅ Authorized. Add these to your .env (or to repository secrets):\n")
        print(f"YOUTUBE_CLIENT_ID={args.client_id}")
        print(f"YOUTUBE_CLIENT_SECRET={args.client_secret}")
        print(f"YOUTUBE_REFRESH_TOKEN={credentials.refresh_token}")
    print("\n⚠️ While the Google Cloud project is in 'Testing' mode this token "
          "expires after 7 days. Publish the app (Testing → In production) to "
          "make it long-lived.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
