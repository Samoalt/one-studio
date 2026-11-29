"""1.8.2 — Opportunities from the AutoBonds tender and award feeds (network replaced by a fake feed)."""
from datetime import date, timedelta

import pymupdf as fitz
import pytest

import tests.test_pipeline  # noqa: F401
from app import market
from app.db import session_scope
from app.models import Document, MarketAward, MarketFile, MarketSync, MarketTender, MarketWatch, Task, Tender
from tests.test_zbuild81_org import _office

TODAY = date.today()


def _pdf(*pages):
    with fitz.open() as d:
        for t in pages:
            p = d.new_page()
            p.insert_textbox(fitz.Rect(40, 40, 560, 800), t, fontsize=10)
        return d.tobytes()


def _tenders(n=60):
    out = []
    for i in range(n):
        close = TODAY + timedelta(days=3 + i % 30)
        out.append(dict(tender_id=900000 + i, tender_ref=f"MKT/{i}/2026-27", tender_title=("CONSTRUCTION OF WARD OFFICES" if i % 3 == 0 else
                    "SUPPLY AND DELIVERY OF LABORATORY REAGENTS" if i % 3 == 1 else "PROVISION OF CLEANING SERVICES") + f" LOT {i}",
                    procuring_entity="Kiambu County" if i % 2 else "Kenya Ports Authority", procurement_category="Works" if i % 3 == 0 else "Goods",
                    procurement_method="Open Tender", financial_year_name="2026/2027", publish_date=(TODAY - timedelta(days=i % 20)).strftime("%a, %d %b %Y"),
                    close_date=close.strftime("%Y-%m-%d") + " 10:00:00", days_left=(close - TODAY).days, tender_fee="0.00",
                    tender_validity_days=180, venue="Main office", reservation_scheme=None, submission_method=None,
                    documents=[dict(id=7000 + i, doc_type="Tender Document", file_name=f"tender-{i}.pdf", url=f"https://tenders.go.ke/storage/Documents/{i}-tender.pdf", downloaded_at=None),
                               dict(id=8000 + i, doc_type="Tender Opening Minutes", file_name=f"minutes-{i}.pdf", url=f"https://tenders.go.ke/storage/Documents/{i}-min.pdf", downloaded_at=None)]))
    return out


AWARDS = [dict(award_date="Wed, 10 Jul 2026", clean_reference_no=f"KPA-{i}", contract_number=str(i), contract_value=f"{(i + 1) * 100000}.0",
               financial_year_name="2026-2027" if i % 2 else "2025/2026", procuring_entity="Kenya Ports Authority" if i % 2 else "Kiambu County",
               supplier_email=None, supplier_name="MLIMA BUILDERS" if i % 4 == 0 else f"SUPPLIER {i % 5}", supplier_phone=None,
               tender_ref=f"KPA/{i}", tender_title="Construction of ward offices block" if i % 2 else "Supply of laboratory reagents") for i in range(40)]

NOTICE = ("INVITATION TO TENDER. A mandatory site visit shall be held on 12th " + (TODAY + timedelta(days=6)).strftime("%B %Y") +
          " at 10.00 a.m. at the project site. Tender security of KES 200,000.00 in the form of a bank guarantee shall accompany the tender. "
          "A pre-bid meeting will be held on " + (TODAY + timedelta(days=4)).strftime("%d/%m/%Y") + ".")


@pytest.fixture
def feed(monkeypatch):
    """A feed that pages only with ?page=N (like the real one may) and serves PDFs for document URLs."""
    data = {"/tenders/active": _tenders(), "/awardees/all": AWARDS}
    calls = []

    def get_json(path, params=None):
        calls.append((path, dict(params or {})))
        recs = data[path]
        page = int((params or {}).get("page", 1))
        return dict(data=recs[(page - 1) * 25: page * 25], page=page, perpage=25, total=len(recs), rsp=True)

    def get_bytes(url):
        if "-min" in url:
            return _pdf("Opening minutes"), "application/pdf"
        return _pdf(NOTICE, "Section II instructions"), "application/pdf"

    monkeypatch.setattr(market, "_get_json", get_json)
    monkeypatch.setattr(market, "_get_bytes", get_bytes)
    return calls


def test_feed_paging_is_discovered_and_every_record_stored(feed):
    r = market.sync("tenders")
    assert r == dict(status="complete", fetched=60, total=60, added=r["added"]) and r["added"] >= 0
    with session_scope() as s:
        run = market.last_sync(s, "tenders")
        assert run.status == "complete" and run.paging.startswith("page=")
        t = s.query(MarketTender).filter_by(feed_id="900001").one()
        assert t.entity == "Kiambu County" and t.closes_on == (TODAY + timedelta(days=4)).isoformat() and t.sector == "medical"
        assert len(t.documents) == 2 and t.documents[0]["key"] == "7001"
        assert s.query(MarketTender).filter_by(feed_id="900000").one().sector == "building"
    assert market.sync("awards")["fetched"] == 40


def test_documents_are_read_for_site_visits_and_security(feed):
    market.sync("tenders")
    with session_scope() as s:
        mid = s.query(MarketTender).filter_by(feed_id="900002").one().id
    f = market.read_tender(mid)
    sv = [e for e in f["events"] if e["kind"] == "site_visit"][0]
    assert sv["date"] == (TODAY + timedelta(days=6)).replace(day=12).isoformat()
    assert sv["mandatory"] and sv["page"] == 1 and "10.00 a.m" in (sv["time"] or "")
    assert any(e["kind"] == "pre_bid" and e["date"] == (TODAY + timedelta(days=4)).isoformat() for e in f["events"])
    assert f["security"][0]["amount"] == 200000
    assert [x["name"] for x in f["read"]] == ["tender-2.pdf"]  # opening minutes are not read


def test_watch_adopt_and_pages(feed):
    c, org, cids = _office()
    market.sync("tenders")
    market.sync("awards")
    with session_scope() as s:
        mid = s.query(MarketTender).filter_by(feed_id="900003").one().id
    market.read_tender(mid)
    page = c.get("/opportunities").text
    assert "Open tenders" in page and "Construction Of Ward Offices Lot 3" in page and "AutoBonds tender feed" in page
    assert "Laboratory" in c.get("/opportunities?sector=medical").text
    assert c.post(f"/market/{mid}/watch", data={"on": "1"}, follow_redirects=False).status_code == 303
    w = c.get("/opportunities?tab=watch").text
    assert "Lot 3" in w and "Watching" in w
    visits = c.get("/opportunities?tab=visits&watched=1").text
    assert "Site visit" in visits and "Mandatory" in visits
    ics = c.get("/market/visits.ics").text
    assert "BEGIN:VEVENT" in ics and "Site visit (mandatory)" in ics
    detail = c.get(f"/market/{mid}").text
    assert "KES 200K" in detail and "Who usually wins here" in detail and "Add to my tenders" in detail
    # view the document inside Studio (fetched once, then kept)
    with session_scope() as s:
        t = s.get(MarketTender, mid)
        key = t.documents[0]["key"]
    r = c.get(f"/market/{mid}/files/{key}/tender-3.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and r.headers["content-type"] == "application/pdf"
    assert "attachment" in c.get(f"/market/{mid}/files/{key}/tender-3.pdf?download=1").headers["content-disposition"]
    # add to my tenders: one tender for the office, documents fetched by the worker, never twice
    r = c.post(f"/market/{mid}/adopt", follow_redirects=False)
    tid = int(r.headers["location"].split("?")[0].rsplit("/", 1)[1])
    from app.market_routes import adopt_documents
    assert adopt_documents(tid, mid) == 1
    with session_scope() as s:
        t = s.get(Tender, tid)
        assert t.org_id == org and t.office["market_id"] == mid and t.status == "analysing" and t.reference == "MKT/3/2026-27"
        assert s.query(Document).filter_by(owner_type="tender", owner_id=tid).count() == 1
        assert len([x for x in s.query(Task).filter_by(kind="ingest_tender").all() if (x.payload or {}).get("tender_id") == tid]) == 1
    again = c.post(f"/market/{mid}/adopt", follow_redirects=False)
    assert f"/opportunities/{tid}" in again.headers["location"]
    assert "In your tenders" in c.get("/opportunities?q=LOT+3").text
    ana = c.get("/opportunities?tab=analytics").text
    assert "Who is buying" in ana and "Top suppliers" in ana and "MLIMA BUILDERS" in ana
    assert "Kenya Ports Authority" in c.get("/market/entity?name=Kenya+Ports+Authority").text
    assert "Its customers" in c.get("/market/supplier?name=MLIMA+BUILDERS").text
    assert "laboratory" in c.get("/opportunities?tab=awards&q=reagents").text.lower()
    assert c.get("/opportunities/notices").status_code == 200


def test_documents_only_from_the_portal_and_failures_are_honest(feed, monkeypatch):
    market.sync("tenders")
    with session_scope() as s:
        t = s.query(MarketTender).filter_by(feed_id="900004").one()
        t.documents = [dict(key="x", type="Tender Document", name="evil.pdf", url="http://169.254.169.254/latest", published=None)]
        with pytest.raises(PermissionError):
            market.fetch_doc(s, t, "x")

    def boom(path, params=None):
        raise ConnectionError("feed down")
    monkeypatch.setattr(market, "_get_json", boom)
    assert market.sync("tenders")["status"] == "failed"
    with session_scope() as s:
        assert market.last_sync(s, "tenders").status == "failed" and market.last_good(s, "tenders").status == "complete"
        assert s.query(MarketTender).filter_by(feed_id="900005").one().active  # a failed run never removes tenders


def test_partial_when_the_feed_cannot_be_paged(monkeypatch):
    def first_page_only(path, params=None):
        return dict(data=_tenders(25), page=1, perpage=25, total=495)
    monkeypatch.setattr(market, "_get_json", first_page_only)
    r = market.sync("tenders")
    assert r["status"] == "partial" and r["fetched"] == 25 and r["total"] == 495
    with session_scope() as s:
        assert "MARKET_FEED_PAGE_PARAM" in market.last_sync(s, "tenders").error


def test_wizard_finds_a_tender_by_number_and_starts_from_it(feed):
    from app.models import Company, Project
    c, org, cids = _office()
    market.sync("tenders")
    r = c.get("/api/v2/tender-search?q=MKT/7/2026").json()
    assert r["market"] and r["market"][0]["reference"] == "MKT/7/2026-27" and r["market"][0]["score"] >= 90
    assert not any(x["reference"] == "MKT/17/2026-27" for x in r["market"][:1])
    assert c.get("/api/v2/tender-search?q=nakuru").json()["market"] == []  # words match at word starts only
    mid = r["market"][0]["id"]
    # from the portal: taken into My tenders (documents fetched by the worker), then the project starts
    p = c.post("/api/v2/projects", data={"market_id": str(mid), "company_id": str(cids[0])}).json()
    with session_scope() as s:
        pr = s.get(Project, p["id"])
        t = s.get(Tender, pr.tender_id)
        assert t.org_id == org and t.office["market_id"] == mid and pr.company_id == cids[0]
        assert t.title == "Supply And Delivery Of Laboratory Reagents Lot 7"
    # the same tender is now found in My tenders, and the same company never gets a second project for it
    r2 = c.get("/api/v2/tender-search?q=MKT/7/2026-27").json()
    assert r2["mine"] and r2["mine"][0]["id"] == t.id and not any(x["id"] == mid for x in r2["market"])
    again = c.post("/api/v2/projects", data={"tender_id": str(t.id), "company_id": str(cids[0])}).json()
    assert again == {"id": p["id"], "existing": True}
    other = c.post("/api/v2/projects", data={"tender_id": str(t.id), "company_id": str(cids[1])}).json()
    assert other["id"] != p["id"]
    # nothing chosen and nothing uploaded: refused
    assert c.post("/api/v2/projects", data={"title": "Something", "company_id": str(cids[0])}).status_code == 422
