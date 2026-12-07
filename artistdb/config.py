# artistdb/config.py
"""
Central configuration.

Per-user files (settings, image cache, secret key) live in the user's
app-data folder, so updates never touch them and they are never committed:
  ~/Library/Application Support/ArtistDatabase

Settings: `settings.env` in that folder for the installed app; when
running from the source code, `.env` next to app.py (copy `.env.example`).
"""

import os
import secrets
import sys

from dotenv import load_dotenv
from platformdirs import user_data_dir

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FROZEN = getattr(sys, "frozen", False)  # running as the installed .app
DATA_DIR = os.environ.get("ARTISTDB_DATA_DIR") or user_data_dir("ArtistDatabase", appauthor=False)
os.makedirs(DATA_DIR, exist_ok=True)
ENV_FILE = os.path.join(DATA_DIR, "settings.env") if FROZEN else os.path.join(BASE_DIR, ".env")
load_dotenv(ENV_FILE)


def _secret_key(data_dir: str) -> str:
    """A random per-install key for Flask sessions, created once."""
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = os.path.join(data_dir, "secret_key")
    if not os.path.isfile(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


class Config:
    BASE_DIR = BASE_DIR

    # Per-user app data (image cache, secret key)
    DATA_DIR = DATA_DIR
    IMAGE_CACHE_DIR = os.path.join(DATA_DIR, "image_cache")
    os.makedirs(IMAGE_CACHE_DIR, exist_ok=True)

    SECRET_KEY = _secret_key(DATA_DIR)

    ENV_FILE = ENV_FILE

    # Google: the connector script's Web app link incl. ?key=... (see SETUP.md)
    CONNECTION_LINK = os.environ.get("CONNECTION_LINK", "").strip()
    DRIVE_FOLDER_NAME = os.environ.get("DRIVE_FOLDER_NAME", "Artist Database files")
    CACHE_SECONDS = int(os.environ.get("CACHE_SECONDS", "30"))

    # Local server
    HOST = "127.0.0.1"
    PORT = int(os.environ.get("PORT", "5050"))

    # Name shown in the sheet's updated_by column (defaults to your computer's user name)
    USER_NAME = os.environ.get("USER_NAME", "").strip()

    # App defaults
    ARTIST_NAME = os.environ.get("ARTIST_NAME", "Miet Warlop")
    UNLAYER_PROJECT_ID = os.environ.get("UNLAYER_PROJECT_ID") or None
