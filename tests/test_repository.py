"""Repository behaviour against the in-memory fake Google backends."""

import time

import pytest

from artistdb.repository import ConflictError, NotFound, Repository, TemplateConflict
from artistdb.repository.repo import ARTWORKS, ID_PROTECTION, LOGS, META

from conftest import PNG


def values(**kw):
    base = {"title": "Untitled", "medium": "Oil", "status": "working"}
    base.update(kw)
    return base


def writes(sheets):
    return [c for c in sheets.calls if isinstance(c, tuple) and c[0] == "write_cells"]


# ---------------------------------------------------------------- setup

def test_setup_creates_tabs_headers_protection_and_folders(repo, fakes):
    sheets, drive = fakes
    repo.ensure_setup()
    assert {ARTWORKS, LOGS, META} <= set(sheets.data)
    assert sheets.data[ARTWORKS][0][0] == "id"
    assert "updated_at" in sheets.data[ARTWORKS][0] and "updated_by" in sheets.data[ARTWORKS][0]
    assert ID_PROTECTION in sheets.protected
    names = {f["name"] for f in drive.files.values() if f.get("folder")}
    assert {"Artist Database files", "images", "templates", "_trash"} <= names


def test_setup_is_idempotent_across_installs(fakes, tmp_path):
    sheets, drive = fakes
    for _ in range(3):  # three computers starting the app
        Repository(sheets, drive, image_cache_dir=str(tmp_path / "c")).ensure_setup()
    assert sheets.protected.count(ID_PROTECTION) == 1
    assert sum(1 for f in drive.files.values() if f["name"] == "Artist Database files") == 1
    assert sheets.data[ARTWORKS][0].count("id") == 1


def test_missing_columns_are_added_and_column_order_is_free(fakes, tmp_path):
    sheets, drive = fakes
    # Someone made the sheet by hand with a different column order and fewer columns
    sheets.add_tab(ARTWORKS)
    sheets.data[ARTWORKS] = [["title", "id", "medium"], ["Old one", "7", "Ink"]]
    repo = Repository(sheets, drive, image_cache_dir=str(tmp_path / "c"))
    a = repo.get_artwork("7")
    assert a.title == "Old one" and a.medium == "Ink"
    assert "updated_by" in sheets.data[ARTWORKS][0]
    repo.update_artwork("7", {"title": "Renamed"})
    assert sheets.data[ARTWORKS][1][0] == "Renamed"  # written to the 'title' column, wherever it is


# ---------------------------------------------------------------- create / read

def test_create_and_read(repo):
    aid = repo.create_artwork(values(title="Blue", price="1000"))
    assert aid.startswith("A") and len(aid) == 6
    a = repo.get_artwork(aid)
    assert a.title == "Blue" and a.updated_by == "alice" and a.created_at is not None
    assert a.inc_vat == pytest.approx(1060)


def test_new_artworks_go_to_top(repo):
    first = repo.create_artwork(values(title="first"))
    second = repo.create_artwork(values(title="second"))
    assert [a.id for a in repo.list_artworks()] == [second, first]


def test_text_stays_text(repo, fakes):
    aid = repo.create_artwork(values(year="2020", edition_info="3/10", price="€1.200,50"))
    a = repo.get_artwork(aid)
    assert (a.year, a.edition_info, a.price) == ("2020", "3/10", "€1.200,50")


def test_rows_typed_into_the_sheet_get_an_id(repo, fakes):
    sheets, _ = fakes
    first = repo.create_artwork(values())
    sheets.append_rows(ARTWORKS, [["", "Typed in the sheet by hand", "", "", "Ink"]])
    repo.refresh()
    arts = repo.list_artworks()
    assert [a.title for a in arts] == ["Typed in the sheet by hand", "Untitled"]  # new on top
    assert arts[0].id != first and arts[0].medium == "Ink" and repo.rows_without_id() == 0


def test_renamed_header_is_restored_and_duplicates_reported(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values())
    sheets.hand_edit(ARTWORKS, 1, "price", "Prijs")  # someone renames a header
    repo.update_artwork(aid, {"price": "900"})        # still saves
    assert "price" in sheets.data[ARTWORKS][0]
    repo.refresh()
    assert repo.get_artwork(aid).price == "900"

    sheets.data[ARTWORKS].append(list(sheets.data[ARTWORKS][1]))  # copy-pasted row
    repo.refresh()
    assert repo.duplicate_ids() == [aid]


def test_duplicate_ids_refuse_to_write(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values())
    sheets.data[ARTWORKS].append(list(sheets.data[ARTWORKS][1]))  # copy-pasted row
    with pytest.raises(NotFound):
        repo.update_artwork(aid, {"title": "x"})


# ---------------------------------------------------------------- cache

def test_reads_are_cached_and_refresh_reloads(repo, fakes):
    sheets, _ = fakes
    repo.create_artwork(values())
    repo.list_artworks()
    n = len(sheets.calls)
    repo.list_artworks()
    repo.list_artworks()
    assert len(sheets.calls) == n  # served from cache
    repo.refresh()
    repo.list_artworks()
    assert len(sheets.calls) == n + 1  # Refresh button: one batch read
    repo.create_artwork(values())     # our own write invalidates the cache cheaply
    n = len(sheets.calls)
    repo.list_artworks()
    assert len(sheets.calls) == n + 1


def _wait_for_background(repo):
    for _ in range(200):
        if not repo._refreshing:
            return
        time.sleep(0.01)


def test_expired_cache_is_served_while_fresh_data_loads(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(title="Old"))
    repo.list_artworks()
    repo.cache_seconds = 0.01
    sheets.hand_edit(ARTWORKS, 2, "title", "New")  # someone edits the Sheet
    time.sleep(0.02)
    assert repo.get_artwork(aid).title == "Old"      # no waiting: the cached copy...
    _wait_for_background(repo)
    repo.cache_seconds = 30
    assert repo.get_artwork(aid).title == "New"      # ...and the fresh one right after


def test_background_read_never_hides_my_own_save(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(title="Old"))
    repo.list_artworks()
    stale = repo._read_snapshot()                    # a background read that started before the save
    gen = repo._gen
    repo.update_artwork(aid, {"title": "Mine"})
    repo._store(stale, gen)                          # ...finishes after it: must be thrown away
    assert repo.get_artwork(aid).title == "Mine"


def test_second_start_needs_one_read(repo, fakes, tmp_path):
    from artistdb.repository import Repository
    sheets, drive = fakes
    repo.create_artwork(values())
    repo.list_artworks()                             # first start ever: full setup
    sheets.calls.clear()
    again = Repository(sheets, drive, image_cache_dir=str(tmp_path / "c2"), user_name="alice")
    assert len(again.list_artworks()) == 1
    assert sheets.calls == [("read_tabs", ("Artworks", "LocationLog", "_meta"))]
    assert again.sheet_row_url(again.list_artworks()[0].id).startswith("https://docs.google.com/spreadsheets/d/")


def test_hand_edits_in_sheet_show_up_after_refresh(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(title="Before"))
    repo.list_artworks()
    sheets.hand_edit(ARTWORKS, 2, "title", "Edited in Google Sheets")
    repo.refresh()
    assert repo.get_artwork(aid).title == "Edited in Google Sheets"


# ---------------------------------------------------------------- update / conflicts

def test_update_writes_only_changed_cells_in_one_call(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(title="A", medium="Oil", notes="n"))
    base = repo.get_artwork(aid).field_values()
    before = len(writes(sheets))
    changes = dict(base, title="B", notes="n2")
    repo.update_artwork(aid, changes, base=base)
    w = writes(sheets)[before:]
    assert len(w) == 1                 # one batch call
    assert w[0][2] == 2 + 2            # title + notes + updated_at + updated_by
    assert repo.get_artwork(aid).title == "B"


def test_no_changes_no_write(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values())
    base = repo.get_artwork(aid).field_values()
    before = len(writes(sheets))
    repo.update_artwork(aid, dict(base), base=base)
    assert len(writes(sheets)) == before


def test_conflict_on_same_field(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(price="100"))
    base = repo.get_artwork(aid).field_values()
    sheets.hand_edit(ARTWORKS, 2, "price", "150")  # someone else, meanwhile
    with pytest.raises(ConflictError) as e:
        repo.update_artwork(aid, dict(base, price="200"), base=base)
    assert e.value.conflicts[0]["field"] == "price"
    assert e.value.conflicts[0]["theirs"] == "150" and e.value.conflicts[0]["mine"] == "200"
    repo.refresh()
    assert repo.get_artwork(aid).price == "150"  # nothing overwritten


def test_other_fields_changed_by_others_are_kept(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(price="100", notes="old"))
    base = repo.get_artwork(aid).field_values()
    sheets.hand_edit(ARTWORKS, 2, "notes", "their note")
    repo.update_artwork(aid, dict(base, price="200"), base=base)  # form still has old notes
    repo.refresh()
    a = repo.get_artwork(aid)
    assert a.price == "200" and a.notes == "their note"


def test_same_change_by_both_is_not_a_conflict(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(price="100"))
    base = repo.get_artwork(aid).field_values()
    sheets.hand_edit(ARTWORKS, 2, "price", "200")
    repo.update_artwork(aid, dict(base, price="200"), base=base)


def test_force_overwrites(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(price="100"))
    base = repo.get_artwork(aid).field_values()
    sheets.hand_edit(ARTWORKS, 2, "price", "150")
    repo.update_artwork(aid, dict(base, price="200"), base=base, force=True)
    repo.refresh()
    assert repo.get_artwork(aid).price == "200"


def test_row_found_by_id_even_after_sorting(repo, fakes):
    sheets, _ = fakes
    a1 = repo.create_artwork(values(title="one"))
    a2 = repo.create_artwork(values(title="two"))
    repo.list_artworks()
    header, *rows = sheets.data[ARTWORKS]
    sheets.data[ARTWORKS] = [header] + rows[::-1]  # someone sorted the sheet
    repo.update_artwork(a1, {"title": "ONE"})
    repo.refresh()
    assert repo.get_artwork(a1).title == "ONE" and repo.get_artwork(a2).title == "two"


# ---------------------------------------------------------------- delete / bulk / order

def test_soft_delete(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values())
    repo.delete_artwork(aid)
    with pytest.raises(NotFound):
        repo.get_artwork(aid)
    assert repo.list_artworks() == []
    assert len(sheets.data[ARTWORKS]) == 2  # the row is still there
    deleted_col = sheets.data[ARTWORKS][0].index("deleted")
    assert sheets.data[ARTWORKS][1][deleted_col] == "TRUE"


def test_bulk_update_skips_sold_in_one_call(repo, fakes):
    sheets, _ = fakes
    a = repo.create_artwork(values(status="working"))
    b = repo.create_artwork(values(status="sold"))
    before = len(writes(sheets))
    updated, skipped = repo.bulk_update([a, b], "series", "Spring")
    assert (updated, skipped) == (1, 1)
    assert len(writes(sheets)) == before + 1
    assert repo.get_artwork(a).series == "Spring" and repo.get_artwork(b).series == ""


def test_move_writes_one_cell(repo, fakes):
    sheets, _ = fakes
    ids = [repo.create_artwork(values(title=t)) for t in "abcd"]
    shown = [a.id for a in repo.list_artworks()]  # d c b a
    assert shown == ids[::-1]
    before = len(writes(sheets))
    # drag "a" (last) between "d" and "c"
    repo.move_artwork(ids[0], above_id=ids[3], below_id=ids[2])
    w = writes(sheets)[before:]
    assert len(w) == 1 and w[0][2] == 1
    assert [a.title for a in repo.list_artworks()] == ["d", "a", "c", "b"]
    repo.move_artwork(ids[1], above_id=None, below_id=ids[3])  # "b" to the top
    assert [a.title for a in repo.list_artworks()] == ["b", "d", "a", "c"]
    repo.move_artwork(ids[3], above_id=ids[2], below_id=None)  # "d" to the bottom
    assert [a.title for a in repo.list_artworks()] == ["b", "a", "c", "d"]


def test_move_with_tied_sort_orders_renumbers(repo, fakes):
    sheets, _ = fakes
    ids = [repo.create_artwork(values(title=t), sort_order=1) for t in "abc"]
    shown = [a.id for a in repo.list_artworks()]
    repo.move_artwork(shown[2], above_id=shown[0], below_id=shown[1])
    assert [a.id for a in repo.list_artworks()] == [shown[0], shown[2], shown[1]]


def test_many_moves_between_same_neighbours(repo):
    ids = [repo.create_artwork(values(title=t)) for t in "ab"]
    top, bottom = [a.id for a in repo.list_artworks()]
    extra = [repo.create_artwork(values(title=f"x{i}"), sort_order=-100 - i) for i in range(60)]
    for x in extra:  # keep squeezing items between the same two neighbours
        current = [a.id for a in repo.list_artworks()]
        repo.move_artwork(x, above_id=top, below_id=current[1])
    order = [a.id for a in repo.list_artworks()]
    assert order[0] == top and order[-1] == bottom and len(set(order)) == len(order)


# ---------------------------------------------------------------- location log

def test_location_log_append_only(repo, fakes):
    aid = repo.create_artwork(values())
    repo.add_location(aid, "Studio", "packed")
    time.sleep(1.01)
    repo.add_location(aid, "Gallery")
    logs = repo.location_logs(aid)
    assert [l.location for l in logs] == ["Gallery", "Studio"]
    assert repo.current_location(aid).location == "Gallery"
    assert logs[0].changed_by == "alice"


# ---------------------------------------------------------------- images

def test_images_upload_cache_and_redownload(repo, fakes, tmp_path):
    _, drive = fakes
    aid = repo.create_artwork(values())
    fid = repo.upload_image(aid, "photo.png", PNG)
    assert drive.files[fid]["parent"] == repo.folder("images")
    assert repo.image_mime(fid) == "image/png"
    # another computer: empty cache, same Drive
    other = Repository(fakes[0], drive, image_cache_dir=str(tmp_path / "other"))
    assert open(other.image_path(fid), "rb").read() == PNG
    assert other.image_data_uri(fid).startswith("data:image/png;base64,")


def test_image_ids_cannot_escape_cache(repo):
    with pytest.raises(NotFound):
        repo.image_path("../../etc/passwd")


def test_trash_image_moves_not_deletes(repo, fakes):
    _, drive = fakes
    fid = repo.upload_image("A1", "p.png", PNG)
    repo.trash_image(fid)
    assert fid in drive.files and drive.files[fid]["parent"] == repo.folder("trash")


# ---------------------------------------------------------------- templates

def test_template_roundtrip_large(repo):
    big = '{"x": "' + "y" * 200_000 + '"}'  # far beyond the 50k Sheets cell limit
    t = repo.save_template("print", big, "<p>%%artwork_title%%</p>")
    got = repo.get_template("print")
    assert got["design_json"] == big and got["updated_at"] == t


def test_template_conflict(repo):
    t1 = repo.save_template("certificate", "{}", "<p>1</p>")
    time.sleep(0.001)
    repo.save_template("certificate", "{}", "<p>2</p>", base_updated_at=t1)  # someone else
    with pytest.raises(TemplateConflict):
        repo.save_template("certificate", "{}", "<p>mine</p>", base_updated_at=t1)
    repo.save_template("certificate", "{}", "<p>mine</p>", base_updated_at=t1, force=True)
    repo.refresh()
    assert repo.get_template("certificate")["html"] == "<p>mine</p>"


def test_european_prices():
    from artistdb.models import Artwork, format_eur, parse_price
    cases = {"3.500€": 3500, "30.000€  excl.": 30000, "1.250,50": 1250.5, "€ 1,250.50": 1250.5,
             "900": 900, "12,5": 12.5, "€1.000.000": 1_000_000, "": None, "op aanvraag": None}
    for text, expected in cases.items():
        assert parse_price(text) == expected, text
    a = Artwork(id="1", price="3.500€")
    assert format_eur(a.exc_vat) == "€ 3.500,00" and format_eur(a.inc_vat) == "€ 3.710,00"


def test_qr_form_link_and_answers(repo, fakes):
    sheets, _ = fakes
    aid = repo.create_artwork(values(title="Catchers I"))
    art = repo.get_artwork(aid)
    assert "docs.google.com/spreadsheets" in repo.qr_url(art)        # no form yet: the Sheet row
    assert repo.location_logs(aid) == []

    form = "https://docs.google.com/forms/d/e/F/viewform?usp=pp_url&entry.1=XXXX"
    repo.set_qr_form_url(form)
    assert repo.qr_url(art) == form.replace("XXXX", f"{aid}%20%E2%80%93%20Catchers%20I")

    # Google adds the answers tab when the form is linked (any name/language)
    repo.add_location(aid, "Studio", changed_at="2026-01-01 09:00:00")
    sheets.add_tab("Formulierreacties 1")
    sheets.data["Formulierreacties 1"] = [
        ["Tijdstempel", "Artwork", "Location", "Note", "E-mailadres"],
        ["2026-12-02T11:00:00.000Z", f"{aid.lower()} – Catchers I", "Storage B", "shelf 3", "bob@example.com"],
        ["2026-12-02T12:00:00.000Z", "", "no artwork: ignored", "", ""],
    ]
    repo.refresh()
    logs = repo.location_logs(aid)
    assert [(l.location, l.changed_by) for l in logs] == [("Storage B", "bob@example.com"), ("Studio", "alice")]
    assert logs[0].changed_at.strftime("%Y-%m-%d %H:%M") == "2026-12-02 11:00" and logs[0].note == "shelf 3"


def test_qr_form_shared_through_the_sheet(repo, fakes, tmp_path):
    from artistdb.repository import Repository
    sheets, drive = fakes
    repo.set_qr_form_url("https://docs.google.com/forms/d/e/F/viewform?entry.1=XXXX")
    other = Repository(sheets, drive, image_cache_dir=str(tmp_path / "c2"), user_name="bob")  # a colleague
    assert other.qr_form_url().endswith("entry.1=XXXX")


def test_preload_fetches_pictures(repo, fakes, tmp_path):
    import os
    from artistdb.repository import Repository
    sheets, drive = fakes
    aid = repo.create_artwork(values())
    fid = repo.upload_image(aid, "a.png", PNG)
    repo.update_artwork(aid, {"images": fid})
    colleague = Repository(sheets, drive, image_cache_dir=str(tmp_path / "new-mac"), user_name="bob")
    colleague.preload_rest()
    assert os.path.isfile(str(tmp_path / "new-mac" / fid))


def test_designs_are_served_from_memory_and_refreshed_in_background(repo, fakes):
    _, drive = fakes
    repo.save_template("certificate", "{}", "<p>v1</p>")
    assert repo.get_template("certificate")["html"] == "<p>v1</p>"   # saved copy: no download needed
    other = repo.__class__(repo.sheets, drive, image_cache_dir=repo.image_cache_dir, user_name="bob")
    other.save_template("certificate", "{}", "<p>v2</p>", base_updated_at=repo.get_template("certificate")["updated_at"])
    repo.cache_seconds = 0
    assert repo.get_template("certificate")["html"] == "<p>v1</p>"   # no waiting...
    for _ in range(200):
        if "certificate" not in repo._templates_loading:
            break
        time.sleep(0.01)
    repo.cache_seconds = 30
    assert repo.get_template("certificate")["html"] == "<p>v2</p>"   # ...the colleague's design arrives


def test_pdf_pictures_are_shrunk_and_only_when_used(repo, client, app):
    import base64, io
    from PIL import Image
    from artistdb.services import documents
    buf = io.BytesIO()
    Image.new("RGB", (3000, 1500), "red").save(buf, "JPEG")
    aid = repo.create_artwork(values())
    fid = repo.upload_image(aid, "big.jpg", buf.getvalue())
    repo.update_artwork(aid, {"images": fid, "certificate_image": fid})
    art = repo.get_artwork(aid)
    with app.app_context():
        uri = documents.tags(art, "X")["artwork_image_url"]
        assert max(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).size) == 2000
        html = documents.pages("<h1>%%artwork_title%%</h1>", [art], "X")
        assert "base64" not in html  # design without pictures or QR: nothing heavy added


def test_design_files_are_remembered_in_the_sheet(repo, fakes, tmp_path):
    from artistdb.repository import Repository
    sheets, drive = fakes
    repo.save_template("print", "{}", "<p>label</p>")
    colleague = Repository(sheets, drive, image_cache_dir=str(tmp_path / "c2"), user_name="bob")
    finds = []
    real_find = drive.find
    drive.find = lambda *a, **k: finds.append(a) or real_find(*a, **k)
    assert colleague.get_template("print")["html"] == "<p>label</p>" and finds == []  # no searching
