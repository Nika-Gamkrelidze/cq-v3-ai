"""The pre-import scan and the structure-aware import (services/kb_scan.py, kb_structure.py).

The fixture below imitates the document that made this necessary (a Georgian two-column
procedure PDF, 2026-12-01): a running title and "pg. N" on every page, numbered rules with
notes, a prohibition cut at a page end, a version-history first page and an approval last
page. The text is invented; only the layout is copied.
"""
import uuid

import pytest

from app.services import kb_restructure as kr
from app.services import kb_scan, kb_structure
from app.services.kb_ingest import CHUNK_SIZE
from app.services.kb_structure import CONTEXT_MARK, blocks, chunk_structured, clean_pages

TITLE = "ქვითრის გაცემის პროცედურა"
LONG = ("ოპერატორი ამოწმებს გადახდის სტატუსს სისტემაში და მხოლოდ წარმატებული გადახდის "
        "შემთხვევაში აგზავნის ქვითარს ელფოსტაზე. ")

PAGES = [
    # 1: document control
    f"pg. 1\n{TITLE}\nდოკუმენტის ისტორია\nვერსია დოკუმენტის მფლობელი დოკუმენტის ავტორი\n"
    "დამტკიცების მეთოდი დამტკიცების თარიღი\n1.0 განყოფილება ნინო ბერიძე დამტკიცებულია\n"
    "24/05/2019 1/06/2019",
    # 2: section 1 and the start of section 2
    f"pg. 2\n{TITLE}\nწინამდებარე დოკუმენტი აღწერს ქვითრის გაცემის წესს.\n"
    "1. ქვითრის\nმოთხოვნა\n1.1 მომხმარებელი ქვითარს ითხოვს ცხელ ხაზზე ან ჩატში.\n"
    "2. ქვითრის\nგაცემა\n2.1 " + LONG * 7 + "\nN1 - 10-ზე მეტი ქვითრის შემთხვევაში იგზავნება "
    "ამონაწერი.\nN2 - დაუშვებელია ქვითარი (თუ ქვითარში",
    # 3: the prohibition continues across the page break
    f"pg. 3\n{TITLE}\nფიქსირდება პირადი ნომერი) გადაეცეს სხვა პირს. გამონაკლისი "
    "თანხმდება უფროსთან.\nN3 - ცნობა გაიცემა მხოლოდ გადამხდელზე.",
    # 4: approval sheet
    f"pg. 4\n{TITLE}\nდოკუმენტის დასახელება {TITLE}\nდამტკიცების თარიღი 09/01/2025\n"
    "სახელი/გვარი თანამდებობა ხელმოწერა/კომენტარი თარიღი\nგიორგი ბერიძე იურისტი",
]


# ---- cleaning ----------------------------------------------------------------------------------
def test_running_title_and_page_numbers_go_and_the_title_stays_once():
    c = clean_pages(PAGES)
    assert "pg. " not in c.text
    assert c.text.count(TITLE) == 2            # kept once at the top + once inside page 4's body
    assert c.text.startswith(TITLE)
    assert c.removed_lines >= 6


def test_a_sentence_cut_at_a_page_end_is_joined():
    c = clean_pages(PAGES, drop={1, 4})
    assert "(თუ ქვითარში\nფიქსირდება პირადი ნომერი)" in c.text
    assert c.joined_pages == 1


def test_a_page_that_ends_a_sentence_or_opens_an_item_is_not_joined():
    c = clean_pages(["ერთი წინადადება.\nბოლო.", "ახალი აბზაცი"])
    assert c.text == "ერთი წინადადება.\nბოლო.\n\nახალი აბზაცი" and c.joined_pages == 0
    c = clean_pages(["უსასრულო ხაზი", "3.1 ახალი წესი"])
    assert c.joined_pages == 0


def test_dropped_pages_are_left_out():
    c = clean_pages(PAGES, drop={1, 4})
    assert "დოკუმენტის ისტორია" not in c.text and "იურისტი" not in c.text
    assert c.dropped_pages == [1, 4]


def test_a_single_page_document_passes_through():
    assert clean_pages(["ერთი\r\nორი"]).text == "ერთი\nორი"


# ---- blocks and chunks -------------------------------------------------------------------------
def test_section_titles_are_recognised():
    titles = [b.section for b in blocks(clean_pages(PAGES).text) if b.heading]
    assert titles == ["1. ქვითრის მოთხოვნა", "2. ქვითრის გაცემა"]


def test_the_prohibition_lands_in_one_piece_with_its_section():
    pieces = chunk_structured(clean_pages(PAGES, drop={1, 4}).text)
    n2 = [p for p in pieces if "N2 - დაუშვებელია" in p]
    assert len(n2) == 1
    assert "გადაეცეს სხვა პირს" in n2[0]                      # the rest of the SAME rule
    assert n2[0].startswith(CONTEXT_MARK + "2. ქვითრის გაცემა")
    assert all(len(p) <= CHUNK_SIZE for p in pieces)


def test_an_item_longer_than_a_piece_is_cut_between_sentences_and_keeps_its_opening():
    text = "1. სათაური\n1.1 " + LONG * 20 + "\n1.2 მოკლე."
    pieces = chunk_structured(text)
    assert all(len(p) <= CHUNK_SIZE for p in pieces)
    cont = [p for p in pieces if "› 1.1" in p.split("\n", 1)[0]]
    assert cont, "a continuation names the item it continues"
    body = "".join(p.split("\n", 1)[1] for p in pieces if p.startswith(CONTEXT_MARK))
    assert "ოპერატორი ამოწმებ" in body
    for p in pieces:                                   # no piece starts mid-word
        first_body = p.split("\n", 1)[-1]
        assert first_body[:1] != " "


def test_bullets_stay_with_the_item_that_introduced_them():
    pieces = chunk_structured("1.1 მომხმარებლები არიან:\n✓ ოპერატორი;\n✓ მენეჯერი.\n1.2 სხვა.")
    assert pieces == ["1.1 მომხმარებლები არიან:\n✓ ოპერატორი;\n✓ მენეჯერი.\n\n1.2 სხვა."]


def test_dates_amounts_and_versions_are_not_mistaken_for_items():
    for line in ("24/05/2019 1/06/2019", "20 ქვითარი), თანამშრომელი", "10-ზე მეტი"):
        assert not kb_structure.is_block_start(line), line
    for line in ("3.1 წესი", "5.1.2 წესი", "N2 - წესი", "შენიშვნა: წესი", "## Heading", "2. სათაური"):
        assert kb_structure.is_block_start(line), line


def test_markdown_is_chunked_by_its_headings():
    md = "# Hours\nOpen 9-18.\n\n# Refunds\nWithin 14 days.\n\nOnly with a receipt."
    pieces = chunk_structured(md)
    assert pieces[0].startswith("# Hours") and "Refunds" not in pieces[0]
    assert pieces[1].startswith("# Refunds") and "receipt" in pieces[1]


# ---- the checks --------------------------------------------------------------------------------
def _doc(pages, **kw):
    return kb_scan.Document(kind=kw.pop("kind", "pdf"), pages=pages, **kw)


def _scan(doc, fix=False, restructure=False, duplicate=None):
    control = kb_scan.control_pages(doc.pages) if doc.kind == "pdf" else []
    cleaned = clean_pages(doc.pages, drop=set(control) if fix else None)
    return {i.code: i for i in kb_scan.scan(doc, cleaned, control=control, fixed=fix,
                                            restructure=restructure, duplicate=duplicate)}


def test_document_control_pages_are_found_and_are_fixable():
    issues = _scan(_doc(PAGES))
    assert issues["control_pages"].pages == [1, 4]
    assert issues["control_pages"].severity == kb_scan.STOP and issues["control_pages"].fixable
    fixed = _scan(_doc(PAGES), fix=True)
    assert "control_pages" not in fixed and fixed["control_removed"].pages == [1, 4]


def test_a_procedure_page_that_mentions_a_signature_is_not_control():
    # Three control phrases, but running prose: a procedure, not a version table.
    prose = ("ასლს მომხმარებელი ადასტურებს ხელმოწერა ფურცელზე. ძველი ვერსია ინახება "
             "საქაღალდეში. დოკუმენტის ავტორი ამოწმებს ასლს. ") * 4
    assert kb_scan.control_pages([prose, prose]) == []


def test_confidential_documents_stop_and_say_ai_restructure_sends_the_text():
    issues = _scan(_doc(["ეს დოკუმენტი კონფიდენციალურია. წესი პირველი."], kind="text"),
                   restructure=True)
    assert issues["confidential"].severity == kb_scan.STOP
    assert issues["confidential"].params == {"ai": True}
    assert "AI provider" in issues["confidential"].message


def _iban(country="GE", bank="TB", account="0000000123456789"):
    body = bank + account
    check = 98 - int("".join(str(int(c, 36)) for c in body + country + "00")) % 97
    return f"{country}{check:02d}{body}"


def test_personal_data_is_counted_and_never_repeated_back():
    iban = _iban()
    text = (f"ბარათი 4111 1111 1111 1111, პირადი ნომერი 01001012345, ანგარიში {iban}. "
            "არა-ბარათი 1234567812345678.")
    counts, samples = kb_scan.personal_data(text)
    assert counts == {"ids": 1, "cards": 1, "ibans": 1}
    joined = " ".join(samples)
    assert "4111111111111111" not in joined and "01001012345" not in joined and iban not in joined
    assert "•" in joined


def test_scanned_pages_and_broken_encodings_stop_the_import():
    issues = _scan(_doc(["ტექსტი " * 50, "", "ტექსტი " * 50], image_pages={2}))
    assert issues["scanned_pages"].pages == [2]
    assert "scanned_pages" not in _scan(_doc(["ტექსტი " * 50, "", "ტექსტი " * 50]))  # blank page
    issues = _scan(_doc(["�" * 20 + " ტექსტი " * 10], kind="text"))
    assert issues["garbled_text"].params["count"] == 20


def test_an_old_georgian_font_with_latin_text_stops():
    issues = _scan(_doc(["mxolod gadamxdelze gaicema cnoba " * 5], fonts={"BCDE+AcadNusx"}))
    assert issues["legacy_font"].params["fonts"] == ["BCDE+AcadNusx"]
    ok = _scan(_doc(["მხოლოდ გადამხდელზე გაიცემა " * 5], fonts={"AcadNusx"}))
    assert "legacy_font" not in ok                     # one AcadNusx word in a Unicode document


def test_notes_do_not_stop_and_duplicates_do():
    issues = _scan(_doc(PAGES), fix=True, duplicate="Old copy")
    assert issues["duplicate"].severity == kb_scan.STOP
    assert issues["cleaned"].severity == kb_scan.NOTE
    # Pages 2-3 kept: two "pg. N" lines + page 3's running title; one sentence joined.
    assert issues["cleaned"].params == {"lines": 3, "joined": 1}


# ---- prepare_upload ----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_check_stops_and_import_anyway_records_what_was_forced(monkeypatch):
    async def no_duplicate(*a, **kw):
        return None
    monkeypatch.setattr(kb_scan, "_duplicate", no_duplicate)
    data = ("ეს დოკუმენტი კონფიდენციალურია.\n1.1 წესი " + "ტექსტი " * 60).encode()
    with pytest.raises(kb_scan.ScanStop) as stop:
        await kb_scan.prepare_upload(client_id="c", filename="a.txt", content_type="text/plain",
                                     data=data, restructure=False, check=True, fix=False,
                                     max_ai_chars=100_000)
    assert stop.value.report["stops"] == 1 and stop.value.report["forced"] == []
    text, report = await kb_scan.prepare_upload(
        client_id="c", filename="a.txt", content_type="text/plain", data=data,
        restructure=False, check=False, fix=False, max_ai_chars=100_000)
    assert "1.1 წესი" in text and report["forced"] == ["confidential"]
    assert kb_scan.summary(report) == {"forced": ["confidential"], "notes": []}


@pytest.mark.asyncio
async def test_unreadable_and_oversized_uploads_are_rejected_before_the_scan(monkeypatch):
    async def no_duplicate(*a, **kw):
        return None
    monkeypatch.setattr(kb_scan, "_duplicate", no_duplicate)
    with pytest.raises(kb_scan.ScanReject) as e:
        await kb_scan.prepare_upload(client_id="c", filename="a.txt", content_type="text/plain",
                                     data=b"   ", restructure=False, check=True, fix=False,
                                     max_ai_chars=10)
    assert e.value.status == 422
    with pytest.raises(kb_scan.ScanReject, match="too large"):
        await kb_scan.prepare_upload(client_id="c", filename="a.txt", content_type="text/plain",
                                     data=b"x" * 50, restructure=True, check=True, fix=False,
                                     max_ai_chars=10)


# ---- AI restructure: whole rules per call, and no lost prohibitions ------------------------------
def test_restructure_segments_are_whole_rules_and_know_their_section():
    text = clean_pages(PAGES, drop={1, 4}).text
    parts = kr._sections(text, limit=400)
    assert any("N2 - დაუშვებელია" in s and "გადაეცეს სხვა პირს" in s for s, _ in parts)
    assert any(sec == "2. ქვითრის გაცემა" for _, sec in parts)


def test_a_dropped_prohibition_is_detected_with_the_whole_rule():
    src = "N2 - დაუშვებელია ქვითარი\nგადაეცეს სხვა პირს.\nN3 - ცნობა გაიცემა მხოლოდ გადამხდელზე."
    good = "N2: დაუშვებელია ქვითრის გადაცემა სხვა პირზე.\nN3: ცნობა გაიცემა მხოლოდ გადამხდელზე."
    bad = "N2: ქვითარი გადაეცემა სხვა პირს.\nN3: ცნობა გაიცემა მხოლოდ გადამხდელზე."
    assert kr._lost_restrictions(src, good) == {}
    lost = kr._lost_restrictions(src, bad)
    assert list(lost) == ["დაუშვებელ"]
    assert lost["დაუშვებელ"] == ["N2 - დაუშვებელია ქვითარი გადაეცეს სხვა პირს."]


@pytest.mark.asyncio
async def test_restructure_repairs_then_refuses_a_flipped_rule(monkeypatch):
    async def fake_settings():
        return {"anthropic_api_key": "k", "llm_model": "m"}
    monkeypatch.setattr(kr.settings_store, "get_effective", fake_settings)
    prompts = []

    async def flipping(**kw):
        prompts.append(kw["user"])
        return {"entries": [{"topic": "N2", "content": "ქვითარი გადაეცემა სხვა პირს."}]}
    monkeypatch.setattr(kr.llm, "call_tool", flipping)
    with pytest.raises(kr.RestructureError, match="prohibition"):
        await kr.restructure("N2 - დაუშვებელია ქვითარი გადაეცეს სხვა პირს.", client_id="c")
    assert len(prompts) == 2 and "<rules>" in prompts[1]

    async def repaired(**kw):
        if "<rules>" in kw["user"]:
            return {"entries": [{"topic": "N2", "content": "დაუშვებელია ქვითრის გადაცემა სხვა პირზე."}]}
        return {"entries": [{"topic": "N2", "content": "ქვითარი გადაეცემა სხვა პირს."}]}
    monkeypatch.setattr(kr.llm, "call_tool", repaired)
    pairs = await kr.restructure("N2 - დაუშვებელია ქვითარი გადაეცეს სხვა პირს.", client_id="c")
    assert any("დაუშვებელია" in c for c, _ in pairs)


@pytest.mark.asyncio
async def test_a_part_that_starts_inside_a_section_is_told_which(monkeypatch):
    async def fake_settings():
        return {"anthropic_api_key": "k", "llm_model": "m"}
    monkeypatch.setattr(kr.settings_store, "get_effective", fake_settings)
    seen = []
    text = "2. ქვითრის\nგაცემა\n2.1 " + "სიტყვა " * 40 + "\n2.2 " + "სიტყვა " * 40
    original = kr._sections
    monkeypatch.setattr(kr, "_sections", lambda t, limit=300: original(t, 300))

    async def echo(**kw):
        seen.append(kw["user"])
        return {"entries": [{"topic": "t", "content": kw["user"]}]}
    monkeypatch.setattr(kr.llm, "call_tool", echo)
    await kr.restructure(text, client_id="c")
    assert len(seen) >= 2
    assert "continues the section «2. ქვითრის გაცემა»" not in seen[0]
    assert any("continues the section «2. ქვითრის გაცემა»" in u for u in seen[1:])


# ---- the route: 409 with the report, then "import anyway" --------------------------------------
def test_the_upload_route_stops_then_imports_anyway(api, seed):
    a = seed["a"]
    headers = {"X-API-Key": a["api_key"]}
    body = f"ეს დოკუმენტი კონფიდენციალურია. {uuid.uuid4().hex}\n1.1 წესი " + "ტექსტი " * 60
    files = {"file": ("rules.txt", body.encode(), "text/plain")}

    stopped = api.post("/kb/documents/upload", headers=headers, files=files, data={"check": "1"})
    assert stopped.status_code == 409
    detail = stopped.json()["detail"]
    assert detail["code"] == "kb_scan_stop"
    assert [i["code"] for i in detail["scan"]["issues"] if i["severity"] == "stop"] == ["confidential"]

    forced = api.post("/kb/documents/upload", headers=headers, files=files)
    assert forced.status_code == 200, forced.text
    assert forced.json()["scan"]["forced"] == ["confidential"]
    doc = api.get(f"/kb/documents/{forced.json()['id']}", headers=headers).json()
    assert doc["metadata"]["import_scan"]["forced"] == ["confidential"]
