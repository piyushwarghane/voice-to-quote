"""Hinglish/Marathi aliases for rate-card rows (app/aliases.py): LLM suggestions, filters, matching, learning."""

from decimal import Decimal as D

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import aliases, main
from app.conversation import Conversation, Inbound
from app.db import SessionLocal
from app.jobs import RATE_ALIASES
from app.models import Contractor, Job, RateItem
from app.pipeline.match import match_item
from app.pipeline.schemas import AliasSuggestions, Extraction, ItemAliases, ReplyDecision
from tests.conftest import PHONE, dims, item
from tests.test_flow import FakeLLM, FakeWA, no_stt, window_extraction

WARDROBE = "Wardrobe (laminate finish)"


class AliasLLM(FakeLLM):
    def __init__(self, suggestions: dict[str, list[str]], extraction=None, replies=None):
        super().__init__(extraction or window_extraction(), replies)
        self.suggestions = suggestions  # item name -> what the "LLM" proposes
        self.alias_calls: list[list[dict]] = []

    async def suggest_aliases(self, items):
        self.alias_calls.append(items)
        return AliasSuggestions(items=[ItemAliases(id=i["id"], aliases=self.suggestions.get(i["name"], []))
                                       for i in items])


def rows(contractor_id) -> dict[str, RateItem]:
    with SessionLocal() as db:
        return {r.name: r for r in db.scalars(select(RateItem).where(RateItem.contractor_id == contractor_id))}


def alias_jobs():
    with SessionLocal() as db:
        return db.scalars(select(Job).where(Job.kind == RATE_ALIASES)).all()


def ext(description, raw_text, **kw) -> Extraction:
    return Extraction(customer_name="Mr. Patil", customer_phone=None, site_address="Baner", site_state=None,
                      items=[item(raw_text=raw_text, description=description, **kw)], ambiguities=[])


def test_clean_filters_suggestions(rate_card):
    wardrobe = next(r for r in rate_card if r.name == WARDROBE)
    got = aliases.clean(
        ["Kapat", "kapat", "  AlMaRi ", "kaam", "ab", WARDROBE, "khidki", "Aluminium sliding window", "x" * 41,
         "कपाट", "cupboard.", "almirah"], wardrobe, rate_card)
    # dupes, generic, too short/long, own name, another row's name, another row's own alias, own existing
    # aliases (almari, cupboard) are all dropped
    assert got == ["kapat", "कपाट", "almirah"]


def test_card_label_lists_other_names(rate_card):
    w = next(r for r in rate_card if r.name == WARDROBE)
    w.auto_aliases = "kapat|कपाट"
    assert aliases.card_label(w) == f"{WARDROBE} — also called: wardrobe, almari, cupboard, kapat, कपाट"
    w.aliases, w.auto_aliases = "", None
    assert aliases.card_label(w) == WARDROBE


def test_auto_alias_matches_and_shared_alias_asks(rate_card):
    by = {r.name: r for r in rate_card}
    kapat = item(raw_text="kapat", description="kapat")
    assert match_item(kapat, rate_card, 80).item is None
    by[WARDROBE].auto_aliases = "kapat"
    m = match_item(kapat, rate_card, 80)
    assert m.item is by[WARDROBE] and m.question is None
    # the same word suggested for two rows: ask, never guess
    by["MS safety grill"].auto_aliases = "kapat"
    m = match_item(kapat, rate_card, 80)
    assert m.item is None and m.question and "?" in m.question


async def test_fill_job_adds_auto_aliases_once(contractor):
    llm = AliasLLM({WARDROBE: ["Kapat", "almari", "कपाट", "kaam"], "False ceiling (gypsum)": ["POP", "silling"]})
    convo = Conversation(FakeWA(), llm, no_stt)
    await convo.fill_aliases(contractor.id)
    r = rows(contractor.id)
    assert r[WARDROBE].auto_alias_list() == ["kapat", "कपाट"]  # almari is already the contractor's
    assert r["False ceiling (gypsum)"].auto_alias_list() == ["silling"]  # "pop" too
    assert r[WARDROBE].alias_list() == ["wardrobe", "almari", "cupboard"]  # contractor's own untouched
    assert r["On-grid solar system"].auto_aliases == ""  # asked, nothing kept: not asked again
    assert len(llm.alias_calls) == 1 and len(llm.alias_calls[0]) == len(r)

    await convo.fill_aliases(contractor.id)
    assert len(llm.alias_calls) == 1  # every row done: no second LLM call


def test_request_fill_queues_one_job_per_contractor(contractor):
    with SessionLocal() as db:
        aliases.request_fill(db, contractor.id)
        aliases.request_fill(db, contractor.id)
        db.commit()
    jobs = alias_jobs()
    assert len(jobs) == 1 and jobs[0].payload == {"contractor_id": contractor.id}
    assert jobs[0].key == f"aliases:{contractor.id}"


def test_dashboard_save_queues_job_resets_renamed_and_keeps_removals(contractor):
    with SessionLocal() as db:
        for r in db.scalars(select(RateItem)):
            r.auto_aliases = "kapat|कपाट" if r.name == WARDROBE else ""
        db.commit()
    from tests.test_dashboard import _client, _login
    client, wa = _client()
    with client:
        _login(client, wa)
        items = client.get("/api/rate-card").json()["items"]
        by = {r["name"]: r for r in items}
        assert by[WARDROBE]["auto_aliases"] == ["kapat", "कपाट"]
        by[WARDROBE]["auto_aliases"] = ["कपाट"]  # contractor removed "kapat"
        by["MS safety grill"]["name"] = "MS safety grill (heavy)"  # renamed: suggest again
        items.append({"name": "Wallpaper", "aliases": [], "category": "", "uom": "sqft", "rate": "120",
                      "hsn_sac": "", "gst_rate": "18"})
        assert client.put("/api/rate-card", json={"items": items}).status_code == 200
    r = rows(contractor.id)
    assert r[WARDROBE].auto_alias_list() == ["कपाट"]
    assert r["MS safety grill (heavy)"].auto_aliases is None and r["Wallpaper"].auto_aliases is None
    assert r["Aluminium sliding window"].auto_aliases == ""  # untouched
    assert len(alias_jobs()) == 1


def test_admin_rate_card_import_queues_job(contractor):
    client = TestClient(main.app)
    csv = "name,aliases,category,uom,rate,hsn_sac,gst_rate\nWardrobe,,,sqft,1400,9954,18\n"
    r = client.put(f"/admin/contractors/{PHONE}/rate-card", files={"file": ("c.csv", csv)},
                   headers={"X-Admin-Token": main.settings.admin_token})
    assert r.status_code == 200
    assert len(alias_jobs()) == 1 and rows(contractor.id)["Wardrobe"].auto_aliases is None


async def test_contractor_answer_teaches_alias(contractor):
    """'kapat' is not on the card -> question; the contractor says it's the wardrobe -> learned for next time."""
    asked = ext("kapat", "do kapat saat by aath", count=2, dims=dims(7, 8, "ft"))
    answered = ext(WARDROBE, "do kapat saat by aath", count=2, dims=dims(7, 8, "ft"))
    llm = AliasLLM({}, extraction=asked,
                   replies=[ReplyDecision(intent="edit", updated=answered, reply_text=None)])
    wa = FakeWA()
    convo = Conversation(wa, llm, no_stt)
    await convo.handle(Inbound("k1", PHONE, "text", text="Patil ji, do kapat saat by aath"))
    assert "kapat" in wa.sent[-1][1] and "nahi mila" in wa.sent[-1][1]
    await convo.handle(Inbound("k2", PHONE, "text", text="kapat matlab wardrobe"))
    kind, payload = wa.sent[-1]
    body = payload[0] if kind == "buttons" else payload
    assert f"Yaad rakh liya: 'kapat' = {WARDROBE}" in body
    assert "kapat" in rows(contractor.id)[WARDROBE].alias_list()
    # the extraction model now sees it too
    with SessionLocal() as db:
        c = db.get(Contractor, contractor.id)
        labels = [aliases.card_label(r) for r in c.rate_items]
    assert any(l.startswith(WARDROBE) and "kapat" in l for l in labels)


async def test_spoken_price_or_ambiguity_teaches_nothing(rate_card, contractor):
    by = {r.name: r for r in rate_card}
    # a spoken price: the contractor priced it, didn't name a card item
    old = [{"source_text": "ek jacuzzi", "rate_item_id": None, "match_score": 40.0, "description": "jacuzzi"}]
    new_item = item(raw_text="ek jacuzzi", description=WARDROBE, rate_override=D("5000"), count=1)
    new = [{"source_text": "ek jacuzzi", "rate_item_id": by[WARDROBE].id}]
    with SessionLocal() as db:
        assert aliases.learn(db, rate_card, old, [new_item], new, 80) == []
    # an ambiguity (score above the threshold): picking one row doesn't make the word mean only that row
    old = [{"source_text": "window", "rate_item_id": None, "match_score": 95.0, "description": "window"}]
    new_item = item(raw_text="window", description="UPVC casement window", count=1)
    new = [{"source_text": "window", "rate_item_id": by["UPVC casement window"].id}]
    with SessionLocal() as db:
        assert aliases.learn(db, rate_card, old, [new_item], new, 80) == []


async def test_rate_card_save_on_whatsapp_queues_aliases(contractor):
    from tests.test_phase3 import BillLLM, bl, paper
    llm = BillLLM(paper([bl(description="Wooden flooring", quantity=100, unit="sqft", rate=118)],
                        prices_include_gst=False))
    wa = FakeWA()
    convo = Conversation(wa, llm, no_stt)
    await convo.handle(Inbound("p1", PHONE, "image", media_id="i1", mime="image/jpeg"))
    await convo.handle(Inbound("m1", PHONE, "text", text="rate card banao"))
    save = next(b for b, _ in wa.sent[-1][1][1] if b.startswith("rc_save"))
    await convo.handle(Inbound("b1", PHONE, "button", button_id=save))
    assert "Hinglish/Marathi naam" in wa.sent[-1][1]
    assert len(alias_jobs()) == 1


def test_csv_preview_has_no_suggestions_so_a_merge_keeps_them(contractor):
    with SessionLocal() as db:
        for r in db.scalars(select(RateItem)):
            r.auto_aliases = "kapat" if r.name == WARDROBE else ""
        db.commit()
    from tests.test_dashboard import _client, _login
    client, wa = _client()
    with client:
        _login(client, wa)
        csv = f"name,aliases,category,uom,rate,hsn_sac,gst_rate\n{WARDROBE},,,sqft,1500,9954,18\n"
        preview = client.post("/api/rate-card/parse-csv", files={"file": ("c.csv", csv)}).json()["items"]
        assert "auto_aliases" not in preview[0]
        items = client.get("/api/rate-card").json()["items"]
        for it in items:
            if it["name"] == WARDROBE:  # what the dashboard's merge sends: the CSV row with the existing id
                it.update({k: v for k, v in preview[0].items() if k != "id"})
                it.pop("auto_aliases", None)
        assert client.put("/api/rate-card", json={"items": items}).status_code == 200
    r = rows(contractor.id)[WARDROBE]
    assert r.rate == D("1500") and r.auto_alias_list() == ["kapat"]


def test_exact_name_or_own_alias_beats_short_suggestions(rate_card):
    """A short suggested alias on another row ("wall" -> painting) must not make an exact name ask or misroute;
    an exact hit on a suggestion alone gets no such priority."""
    by = {r.name: r for r in rate_card}
    by["Wall painting (premium emulsion)"].auto_aliases = "kitchen wall"
    by["Modular kitchen base unit (BWP ply)"].auto_aliases = "kitchen wall"  # shared suggestion
    m = match_item(item(raw_text="x", description="Modular kitchen wall unit (BWP ply)"), rate_card, 80)
    assert m.item is by["Modular kitchen wall unit (BWP ply)"]
    m = match_item(item(raw_text="x", description="kitchen upper"), rate_card, 80)  # contractor's own alias
    assert m.item is by["Modular kitchen wall unit (BWP ply)"]
    m = match_item(item(raw_text="x", description="kitchen wall"), rate_card, 80)  # only suggestions: ask
    assert m.item is None and m.question


def test_which_one_question_lists_every_close_row_exact_words_first(rate_card):
    """Four rows tie on 'kapat': the question must not drop the wardrobe just because it comes later."""
    by = {r.name: r for r in rate_card}
    by["Modular kitchen base unit (BWP ply)"].auto_aliases = "khalcha kapat"
    by["Modular kitchen wall unit (BWP ply)"].auto_aliases = "varcha kapat"
    by["UPVC casement window"].auto_aliases = "kapat khidki"
    by[WARDROBE].auto_aliases = "kapat"
    m = match_item(item(raw_text="x", description="kapat"), rate_card, 80)
    assert m.item is None
    assert m.question.startswith(f"'kapat' — '{WARDROBE}' (₹")  # the exact word leads
    for name in ("Modular kitchen base unit (BWP ply)", "Modular kitchen wall unit (BWP ply)", "UPVC casement window"):
        assert f"'{name}'" in m.question
    assert m.question.count("' (₹") == 4 and m.question.count(" ya ") == 1
