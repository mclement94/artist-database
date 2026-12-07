# artistdb/repository/__init__.py
"""
All Google Sheet / Drive access lives in this package.
Routes and services call get_repo() and never talk to Google directly.

The app reaches the Sheet through the "Artist Database connector", a small
Apps Script inside the Sheet (apps_script.gs). Its connection link (Web app
URL + secret key) is the only setting needed: CONNECTION_LINK in .env.
"""

import getpass
import os

from flask import current_app

from .backends import ScriptClient, ScriptDrive, ScriptSheets, StorageError, looks_like_script_url, normalize_web_app_url, split_connection_link  # noqa: F401
from .repo import ConflictError, NotFound, Repository, TemplateConflict  # noqa: F401

SCRIPT_TEMPLATE = os.path.join(os.path.dirname(__file__), "apps_script.gs")


class NotConfigured(Exception):
    pass


def connector_script(secret: str, folder_name: str) -> str:
    """The Apps Script code to paste into the Sheet, with this install's secret key."""
    with open(SCRIPT_TEMPLATE, encoding="utf-8") as f:
        code = f.read()
    return code.replace("{{SECRET}}", secret).replace("{{FOLDER_NAME}}", folder_name.replace("'", ""))


def default_user_name(config) -> str:
    try:
        return config.get("USER_NAME") or getpass.getuser()
    except Exception:
        return "unknown"


def build_repo(config, client: ScriptClient = None) -> Repository:
    """Create the Repository that talks to the connector script."""
    link = config.get("CONNECTION_LINK", "")
    url, key = split_connection_link(link)
    if not (looks_like_script_url(url) and key):
        raise NotConfigured()
    client = client or ScriptClient(link)
    return Repository(
        ScriptSheets(client),
        ScriptDrive(client),
        image_cache_dir=config["IMAGE_CACHE_DIR"],
        user_name=default_user_name(config),
        cache_seconds=config.get("CACHE_SECONDS", 30),
        drive_folder_name=config.get("DRIVE_FOLDER_NAME", "Artist Database files"),
    )


def get_repo() -> Repository:
    """The Repository for this app (created on first use)."""
    ext = current_app.extensions
    repo = ext.get("artistdb_repo")
    if repo is None:
        repo = build_repo(current_app.config)
        ext["artistdb_repo"] = repo
    return repo


def reset_repo():
    current_app.extensions.pop("artistdb_repo", None)
