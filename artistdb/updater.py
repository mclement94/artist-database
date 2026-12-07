# artistdb/updater.py
"""
Self-update for the installed Mac app, from GitHub Releases.

release.sh uploads "Artist-Database.zip" (the .app) to a release tagged vX.Y.Z.
The app compares that tag with its own VERSION; to update, it downloads and
unpacks the zip, then a small script swaps the .app once the app has quit
and starts the new one. Settings live outside the .app, so nothing is lost.
"""

import os
import subprocess
import sys
import tempfile

import requests

from .version import GITHUB_REPO, VERSION

ASSET = "Artist-Database.zip"
available = None  # (version, url) once the background check found a newer release


def _ver(tag: str) -> tuple:
    try:
        return tuple(int(x) for x in tag.lstrip("vV").split("."))
    except ValueError:
        return (0,)


def latest():
    """(version, download url) of a newer release, or None."""
    r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", timeout=10)
    if r.status_code == 404:  # nothing published yet
        return None
    r.raise_for_status()
    rel = r.json()
    url = next((a["browser_download_url"] for a in rel.get("assets", []) if a["name"] == ASSET), None)
    if url and _ver(rel["tag_name"]) > _ver(VERSION):
        return rel["tag_name"].lstrip("vV"), url
    return None


def app_bundle():
    """/Applications/Artist Database.app, or None when not running as the installed app."""
    if not getattr(sys, "frozen", False):
        return None
    path = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
    return path if path.endswith(".app") else None


def install(url: str):
    """Download the new version and hand over to a script that swaps it in after we quit."""
    bundle = app_bundle()
    if not bundle:
        raise RuntimeError("Updates only work in the installed app.")
    if not os.access(os.path.dirname(bundle), os.W_OK):
        raise RuntimeError(f"No permission to replace the app in {os.path.dirname(bundle)}.")
    work = tempfile.mkdtemp(prefix="artistdb-update-")
    zip_path = os.path.join(work, ASSET)
    with requests.get(url, stream=True, timeout=60) as r, open(zip_path, "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
    subprocess.run(["ditto", "-x", "-k", zip_path, work], check=True)
    new_app = os.path.join(work, os.path.basename(bundle))
    if not os.path.isdir(new_app):
        new_app = next(os.path.join(work, n) for n in os.listdir(work) if n.endswith(".app"))
    script = os.path.join(work, "swap.sh")
    with open(script, "w") as f:
        f.write(f"""#!/bin/bash
while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.5; done
xattr -dr com.apple.quarantine "{new_app}" 2>/dev/null
mv "{bundle}" "{work}/old.app" && mv "{new_app}" "{bundle}" || mv "{work}/old.app" "{bundle}"
open "{bundle}"
""")
    subprocess.Popen(["/bin/bash", script], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
