# artistdb/__init__.py
from flask import Flask, redirect, render_template, url_for
from werkzeug.exceptions import HTTPException

from . import updater
from .config import Config
from .version import VERSION
from .repository import NotConfigured, NotFound, StorageError
from .routes.artworks import bp as artworks_bp
from .services.images import BadImage
from .routes.box import bp as box_bp
from .routes.certificates import bp as certificates_bp
from .routes.main import bp as main_bp


def create_app(repo=None, config: dict = None) -> Flask:
    """
    repo:   optionally pass a ready Repository (tests use one with fake
            Google backends). Normally it is created after Google sign-in.
    config: optional overrides.
    """
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )
    app.config.from_object(Config)
    if config:
        app.config.update(config)
    if repo is not None:
        app.extensions["artistdb_repo"] = repo

    app.register_blueprint(main_bp)
    app.register_blueprint(artworks_bp)
    app.register_blueprint(certificates_bp)
    app.register_blueprint(box_bp)

    from .models import format_eur
    app.jinja_env.filters["eur"] = format_eur

    @app.context_processor
    def _globals():
        repo_ = app.extensions.get("artistdb_repo")
        sid = repo_.sheet_id if repo_ else ""
        return {"sheet_url": f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid else None,
                "update_available": updater.available if updater.app_bundle() else None,
                "app_version": VERSION}

    @app.errorhandler(NotConfigured)
    def _not_configured(_e):
        return redirect(url_for("main.setup_needed"))

    @app.errorhandler(NotFound)
    def _not_found(e):
        return render_template("error.html", title="Not found",
                               message=f"Artwork or file not found: {e}"), 404

    @app.errorhandler(StorageError)
    def _storage_error(e):
        app.logger.exception("Google storage error")
        return render_template("error.html", title="Could not reach the shared data",
                               message=str(e)), 502

    @app.errorhandler(BadImage)
    def _bad_image(e):
        return render_template("error.html", title="That file can't be used",
                               message=f"{e} Nothing was saved: go back and choose another file."), 400

    @app.errorhandler(HTTPException)
    def _http_error(e):
        return render_template("error.html", title=e.name, message=e.description), e.code

    @app.errorhandler(Exception)
    def _unexpected(e):
        # Never show a bare "Internal Server Error"; the details go to the log.
        app.logger.exception("Unexpected error")
        return render_template("error.html", title="Something went wrong",
                               message="The app hit an unexpected problem. Go back and try again; your data in "
                                       "the Google Sheet is safe. If it keeps happening, quit the app (⌘Q) and "
                                       "open it again. Still broken? Send the log file (Help → Show Log File) "
                                       "to whoever maintains the app."), 500

    return app
