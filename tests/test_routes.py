"""The web pages, end to end, against the fake Google backends."""

import io
import re

from artistdb.repository.repo import ARTWORKS

from conftest import PNG


def add(client, **fields):
    data = {"title": "Red", "medium": "Oil", "year": "2024", "series": "S", "status": "working"}
    data.update(fields)
    r = client.post("/add-artwork", data=data, content_type="multipart/form-data")
    assert r.status_code == 302, r.data
    return r.headers["Location"].rsplit("/", 1)[-1]


def test_home_and_list(client):
    assert client.get("/").status_code == 200
    add(client, title="Visible")
    r = client.get("/artworks")
    assert r.status_code == 200 and b"Visible" in r.data and b"Refresh" in r.data


def test_add_with_image_and_serve_it(client, repo):
    data = {"title": "Pic", "medium": "Ink", "images": (io.BytesIO(PNG), "photo.png")}
    r = client.post("/add-artwork", data=data, content_type="multipart/form-data")
    aid = r.headers["Location"].rsplit("/", 1)[-1]
    art = repo.get_artwork(aid)
    assert len(art.images) == 1 and art.certificate_image == art.images[0]
    img = client.get(f"/uploads/{art.images[0]}")
    assert img.status_code == 200 and img.mimetype == "image/png" and img.data == PNG
    assert client.get(f"/artworks/{aid}").status_code == 200


def test_reject_non_image(client):
    data = {"title": "x", "medium": "y", "images": (io.BytesIO(b"hi"), "evil.exe")}
    assert client.post("/add-artwork", data=data, content_type="multipart/form-data").status_code == 400


def _edit_form(client, aid):
    html = client.get(f"/artworks/{aid}/edit").data.decode()
    base = re.search(r'name="_base" value="([^"]*)"', html).group(1)
    import html as h
    return h.unescape(base)


def test_edit_and_conflict_flow(client, repo, fakes):
    sheets, _ = fakes
    aid = add(client, price="100")
    base = _edit_form(client, aid)
    form = {"_base": base, "_images": "", "title": "Red", "medium": "Oil", "year": "2024",
            "series": "S", "status": "working", "price": "200"}

    # Someone edits the price in Google Sheets meanwhile
    row = [r[0] for r in sheets.data[ARTWORKS]].index(aid) + 1
    sheets.hand_edit(ARTWORKS, row, "price", "150")

    r = client.post(f"/artworks/{aid}/edit", data=form, content_type="multipart/form-data")
    assert r.status_code == 409
    assert b"Someone else changed this artwork" in r.data and b"150" in r.data
    repo.refresh()
    assert repo.get_artwork(aid).price == "150"

    # Saving again from the warning page keeps "mine"
    new_base = re.search(r'name="_base" value="([^"]*)"', r.data.decode()).group(1)
    import html as h
    form["_base"] = h.unescape(new_base)
    r = client.post(f"/artworks/{aid}/edit", data=form, content_type="multipart/form-data")
    assert r.status_code == 302
    repo.refresh()
    assert repo.get_artwork(aid).price == "200"


def test_edit_remove_and_add_images(client, repo, fakes):
    _, drive = fakes
    data = {"title": "P", "medium": "I", "images": [(io.BytesIO(PNG), "a.png"), (io.BytesIO(PNG), "b.png")]}
    aid = client.post("/add-artwork", data=data, content_type="multipart/form-data").headers["Location"].rsplit("/", 1)[-1]
    a, b = repo.get_artwork(aid).images
    form = {"_base": _edit_form(client, aid), "_images": f"{a},{b}", "title": "P", "medium": "I",
            "status": "working", "delete_image_filenames": a, "certificate_image_filename": b,
            "images": (io.BytesIO(PNG), "c.png")}
    assert client.post(f"/artworks/{aid}/edit", data=form, content_type="multipart/form-data").status_code == 302
    repo.refresh()
    art = repo.get_artwork(aid)
    assert art.images[0] == b and len(art.images) == 2 and art.certificate_image == b
    assert drive.files[a]["parent"] == repo.folder("trash")


def test_delete_reorder_bulk(client, repo):
    a, b, c = add(client, title="a"), add(client, title="b"), add(client, title="c")
    r = client.post("/artworks/reorder", json={"artwork_id": a, "above_id": None, "below_id": c})
    assert r.status_code == 200
    assert [x.title for x in repo.list_artworks()] == ["a", "c", "b"]

    r = client.post("/artworks/bulk-update", json={"artwork_ids": [a, b], "field": "status", "value": "for_sale"})
    assert r.status_code == 200 and "Updated 2" in r.json["message"]
    r = client.post("/artworks/bulk-update", json={"artwork_ids": [a], "field": "title", "value": "x"})
    assert r.status_code == 400

    client.post(f"/artworks/{b}/delete")
    assert b not in [x.id for x in repo.list_artworks()]
    assert client.get(f"/artworks/{b}").status_code == 404


def test_refresh_button(client, repo, fakes):
    sheets, _ = fakes
    aid = add(client, title="Before")
    client.get("/artworks")
    row = [r[0] for r in sheets.data[ARTWORKS]].index(aid) + 1
    sheets.hand_edit(ARTWORKS, row, "title", "After")
    assert b"After" not in client.get("/artworks").data  # cached
    client.post("/refresh", data={"next": "/artworks"})
    assert b"After" in client.get("/artworks").data


def test_box_page_logs_location(client, repo):
    aid = add(client)
    r = client.post(f"/artworks/{aid}/box", data={"location": "Storage A", "note": "packed"})
    assert r.status_code == 200 and b"Storage A" in r.data
    assert repo.current_location(aid).location == "Storage A"


def test_templates_api_and_conflict(client):
    r = client.get("/api/print-template")
    assert r.json["design_json"] is None
    r = client.post("/api/print-template", json={"design_json": {"a": 1}, "html": "<p>x</p>"})
    t1 = r.json["updated_at"]
    client.post("/api/print-template", json={"design_json": {"a": 2}, "html": "<p>y</p>", "base_updated_at": t1})
    r = client.post("/api/print-template", json={"design_json": {"a": 3}, "html": "<p>z</p>", "base_updated_at": t1})
    assert r.status_code == 409
    r = client.post("/api/print-template", json={"design_json": {"a": 3}, "html": "<p>z</p>",
                                                 "base_updated_at": t1, "force": True})
    assert r.status_code == 200
    assert client.get("/api/print-template").json["design_json"] == {"a": 3}


def test_pdfs_and_box_label(client, repo):
    """Real Playwright/Chromium rendering."""
    data = {"title": "Label me", "medium": "Ink", "images": (io.BytesIO(PNG), "p.png")}
    aid = client.post("/add-artwork", data=data, content_type="multipart/form-data").headers["Location"].rsplit("/", 1)[-1]

    # No print layout yet -> built-in label
    r = client.get(f"/artworks/{aid}/box-label")
    assert r.status_code == 200 and r.data[:4] == b"%PDF"

    # With a print layout -> uses it, with QR pointing to the Sheet row
    repo.save_template("print", "{}", '<h1>%%artwork_title%%</h1><img src="%%qr_code_url%%"><p>%%box_url%%</p>')
    captured = {}
    from artistdb.services import documents
    orig = documents.pdf
    documents.pdf = lambda h: captured.setdefault("h", h) and orig(h)
    try:
        r = client.get(f"/artworks/{aid}/box-label")
    finally:
        documents.pdf = orig
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    assert "Label me" in captured["h"] and 'src="data:image/png;base64,' in captured["h"]
    assert "docs.google.com/spreadsheets/d/SHEET123/edit#gid=" in captured["h"]

    r = client.get(f"/print-designer/pdf?ids={aid}")
    assert r.status_code == 200 and r.data[:4] == b"%PDF"

    assert client.get(f"/artworks/{aid}/certificate").status_code == 400  # no certificate template yet
    repo.save_template("certificate", "{}", '<h1>%%artwork_title%%</h1><img src="[[artwork_image_url]]">')
    r = client.get(f"/artworks/{aid}/certificate")
    assert r.status_code == 200 and r.data[:4] == b"%PDF"


def test_not_configured_redirects_to_setup(tmp_path):
    from artistdb import create_app
    app = create_app(config={"TESTING": True, "CONNECTION_LINK": ""})
    r = app.test_client().get("/artworks")
    assert r.status_code == 302 and r.headers["Location"].endswith("/setup")


def test_setup_page_shows_script_with_secret_and_saves_link(tmp_path, monkeypatch):
    from artistdb import create_app
    import artistdb.routes.main as main_routes

    env = tmp_path / ".env"
    env.write_text("USER_NAME=Ann\nCONNECTION_LINK=\n")
    app = create_app(config={"TESTING": True, "CONNECTION_LINK": "", "ENV_FILE": str(env),
                             "DATA_DIR": str(tmp_path)})
    c = app.test_client()
    page = c.get("/setup").data.decode()
    secret = (tmp_path / "connector_secret").read_text()
    assert f"const SECRET = &#39;{secret}&#39;" in page or f"const SECRET = '{secret}'" in page
    assert "{{SECRET}}" not in page

    calls = []

    class FakeClient:
        def __init__(self, link, **kw):
            calls.append(link)

        def call(self, op):
            return {"sheet_id": "SHEETXYZ"}

    monkeypatch.setattr(main_routes, "ScriptClient", FakeClient)
    r = c.post("/setup", data={"web_app_url": "https://script.google.com/macros/s/AKfycbxDEPLOYMENT1234567890/exec"})
    assert r.status_code == 302 and "/connection" in r.headers["Location"]
    link = f"https://script.google.com/macros/s/AKfycbxDEPLOYMENT1234567890/exec?key={secret}"
    assert calls == [link]
    assert f"CONNECTION_LINK={link}" in env.read_text() and "USER_NAME=Ann" in env.read_text()
    assert app.config["CONNECTION_LINK"] == link

    # Work/school account link and the bare deployment ID are accepted too
    for pasted, url in [
        ("https://script.google.com/a/macros/studio.be/s/AKfycbxWORKSPACE123456789/exec",
         "https://script.google.com/a/macros/studio.be/s/AKfycbxWORKSPACE123456789/exec"),
        ("  AKfycbxJUSTTHEID1234567890  ", "https://script.google.com/macros/s/AKfycbxJUSTTHEID1234567890/exec"),
    ]:
        secret = (tmp_path / "connector_secret").read_text() if (tmp_path / "connector_secret").exists() else None
        c.get("/setup")
        secret = (tmp_path / "connector_secret").read_text()
        r = c.post("/setup", data={"web_app_url": pasted})
        assert r.status_code == 302, pasted
        assert calls[-1] == f"{url}?key={secret}"

    # Editor address pasted by mistake -> specific help
    r = c.post("/setup", data={"web_app_url": "https://script.google.com/home/projects/1abcDEF/edit"})
    assert b"Apps Script editor" in r.data

    # Bad link -> friendly error, nothing saved
    r = c.post("/setup", data={"connection_link": "https://example.com/x"})
    assert b"doesn&#39;t look like" in r.data or b"doesn't look like" in r.data


def test_all_pages_render(client):
    aid = add(client)
    for url in ["/", "/artworks", "/artworks?status=sold", f"/artworks/{aid}", f"/artworks/{aid}/edit",
                f"/artworks/{aid}/box", "/add-artwork", "/certificate-designer", "/print-layout-designer",
                "/print-designer", "/setup"]:
        assert client.get(url).status_code == 200, url


def test_photos_are_converted_and_junk_refused(client, repo):
    import io as _io
    from PIL import Image
    buf = _io.BytesIO()
    Image.new("RGB", (5000, 3000), "blue").save(buf, "WEBP")
    data = {"title": "Big", "medium": "Ink", "images": (_io.BytesIO(buf.getvalue()), "phone.webp")}
    r = client.post("/add-artwork", data=data, content_type="multipart/form-data")
    art = repo.get_artwork(r.headers["Location"].rsplit("/", 1)[-1])
    img = Image.open(repo.image_path(art.images[0]))
    assert img.format == "JPEG" and max(img.size) == 4000

    data = {"title": "Junk", "medium": "Ink", "images": (_io.BytesIO(b"not a picture"), "notes.pdf")}
    r = client.post("/add-artwork", data=data, content_type="multipart/form-data")
    assert r.status_code == 400 and b"Nothing was saved" in r.data
    assert all(a.title != "Junk" for a in repo.list_artworks())


def test_unexpected_errors_get_a_friendly_page(app, client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr(app.extensions["artistdb_repo"], "list_artworks", boom)
    r = client.get("/artworks")
    assert r.status_code == 500 and b"Something went wrong" in r.data


def test_ping(client):
    assert client.get("/ping").data == b"artist-database"


def test_update_banner_only_in_installed_app(client, monkeypatch):
    from artistdb import updater
    monkeypatch.setattr(updater, "available", ("9.9.9", "https://example.invalid/x.zip"))
    assert b"Install update" not in client.get("/").data          # running from source: no banner
    monkeypatch.setattr(updater, "app_bundle", lambda: "/Applications/Artist Database.app")
    assert b"Install update" in client.get("/").data and b"9.9.9" in client.get("/").data


def test_version_compare(monkeypatch):
    from artistdb import updater

    class R:
        def __init__(self, tag):
            self.tag = tag
        status_code = 200

        def raise_for_status(self):
            pass
        def json(self):
            return {"tag_name": self.tag, "assets": [{"name": "Artist-Database.zip", "browser_download_url": "u"}]}

    monkeypatch.setattr(updater, "VERSION", "1.2.0")
    for tag, newer in (("v1.2.0", False), ("v1.1.9", False), ("v1.10.0", True), ("v2.0.0", True)):
        monkeypatch.setattr(updater.requests, "get", lambda *a, **k: R(tag))
        assert bool(updater.latest()) == newer, tag


def test_qr_form_page(client, repo):
    add(client, title="Box me")
    assert b"Set it up" in client.get("/qr-form").data
    r = client.post("/qr-form", data={"url": "https://example.com/form"})
    assert b"a Google Form link" in r.data and not repo.qr_form_url()
    r = client.post("/qr-form", data={"url": "https://docs.google.com/forms/d/e/F/viewform?entry.1=abc"})
    assert b"XXXX" in r.data and not repo.qr_form_url()
    r = client.post("/qr-form", data={"url": "https://docs.google.com/forms/d/e/F/viewform?entry.1=XXXX"})
    assert b"Saved" in r.data and b"Try it" in r.data and "entry.1=" in repo.qr_form_url()
    client.post("/qr-form", data={"remove": "1"})
    assert repo.qr_form_url() == ""


def test_print_certificates_for_selection(client, repo):
    a, b = add(client, title="One"), add(client, title="Two")
    assert client.get("/certificates/pdf").status_code == 400                       # nothing selected
    assert b"No certificate design" in client.get(f"/certificates/pdf?ids={a}").data  # no design yet
    repo.save_template("certificate", "{}", "<h1>%%artwork_title%%</h1>")
    r = client.get(f"/certificates/pdf?ids={a}&ids={b}")
    assert r.status_code == 200 and r.data[:4] == b"%PDF" and b"certificates.pdf" in r.headers["Content-Disposition"].encode()
    assert b"Print certificates" in client.get("/artworks").data
