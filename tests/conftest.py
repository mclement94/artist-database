import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    # Keep tests away from the real per-user app-data folder
    monkeypatch.setenv("ARTISTDB_DATA_DIR", str(tmp_path / "appdata"))


@pytest.fixture
def fakes():
    from fakes import FakeDrive, FakeSheets
    return FakeSheets(), FakeDrive()


@pytest.fixture
def repo(fakes, tmp_path):
    from artistdb.repository import Repository
    sheets, drive = fakes
    return Repository(sheets, drive, image_cache_dir=str(tmp_path / "cache"), user_name="alice",
                      sheet_id="SHEET123")


@pytest.fixture
def app(repo):
    from artistdb import create_app
    app = create_app(repo=repo, config={"TESTING": True})
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def _png():
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(buf, "PNG")
    return buf.getvalue()


PNG = _png()
