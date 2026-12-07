# app.py
"""For working on the app: run it in the browser (python app.py --open). Colleagues use the Mac app (desktop.py)."""

import sys
import webbrowser

from waitress import serve

from artistdb import create_app

app = create_app()

if __name__ == "__main__":
    url = f"http://{app.config['HOST']}:{app.config['PORT']}/"
    print(f"Artist Database running at {url} (Ctrl+C to stop)")
    if "--open" in sys.argv:
        webbrowser.open(url)
    serve(app, host=app.config["HOST"], port=app.config["PORT"], threads=8)
