# app.py
"""
Start the Artist Database on this computer.

  python app.py            -> http://127.0.0.1:5050 (only reachable from this computer)
  python app.py --open     -> same, and opens the browser

Already running? Then it just opens the browser. Port taken by another
program? Then it picks a free one.
"""

import socket
import sys
import threading
import webbrowser

import requests
from waitress import serve

from artistdb import create_app

app = create_app()


def _already_running(url: str) -> bool:
    try:
        return requests.get(url + "ping", timeout=2).text == "artist-database"
    except requests.RequestException:
        return False


def _port_free(host: str, port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex((host, port)) != 0


if __name__ == "__main__":
    host, port = app.config["HOST"], app.config["PORT"]
    url = f"http://{host}:{port}/"
    if _already_running(url):
        print(f"The Artist Database is already running: opening {url}")
        webbrowser.open(url)
        sys.exit(0)
    while not _port_free(host, port):
        port += 1
    url = f"http://{host}:{port}/"
    if "--open" in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Artist Database running at {url}")
    print("Keep this window open while you use the app. Close it to stop the app.")
    serve(app, host=host, port=port, threads=8)
