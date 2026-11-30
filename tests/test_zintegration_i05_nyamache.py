"""Integration I05 (A2): Nyamache prepared forms composed into an actual draft - PER-1 once, PER-2 for every role,
EQU for every equipment item, placed under the requirements that call for them and verified in the rendered PDF."""
import json
import shutil

import pytest

from app import form_register as fr, instances, submission as sub, template_engine as te
from app.db import session_scope
from app.models import Company, Document, Job, Tender
from tests.test_znyamache_forms import PAGES, _own_org

needs_office = pytest.mark.skipif(not shutil.which("soffice") and not shutil.which("libreoffice"), reason="LibreOffice required")


@needs_office
def test_a2_nyamache_prepared_forms_are_composed_and_verified():
    org = _own_org("compose@nyamache.example")
    with session_scope() as s:
        co = Company(org_id=org, name="Composition Benchmark Builders Ltd")
        s.add(co)
        t = Tender(org_id=org, title="Nyamache composition benchmark", reference="2682756-2026/2027", version=1, status="analysed")
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="5" * 64, pages=PAGES,
                       page_count=len(PAGES), status="extracted"))
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        tid, jid = t.id, j.id
    te.apply_templates(tid)
    fr.apply(tid)
    instances.compile_instances(jid)
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    pages = manifest["draft_pages"]
    titles = [m["title"] for m in pages]
    per2 = [t for t in titles if "PER-2" in t]
    equ = [t for t in titles if "EQU" in t or "Equipment" in t and "Deployment" not in t]
    assert len([t for t in titles if "PER-1" in t]) == 1
    assert len(per2) == 11, per2
    assert len(equ) >= 8, equ
    assert any("Biomedical" in t for t in per2) and any("Tower crane" in t or "Tower cranes" in t for t in equ)
    # placed under the requirement that calls for them, not in a general forms pile
    assert all(m["section"] in ("qualification", "mandatory", "forms") for m in pages if "PER-2" in m["title"])
    # verified in the rendered PDF: every placed form part is text-verified or flagged image-only, none lost
    audit = manifest["rendered_audit"]
    assert not [f for f in audit["findings"] if f["code"] in ("text_loss", "missing_artifact", "invalid_mapping", "overlap")]
    placed_forms = {m["key"] for m in pages if m["key"].startswith("form-")}
    assert placed_forms and placed_forms <= set(audit["text_verified_artifacts"]) | set(audit["unverified_image_artifacts"])
    # shared requirement references: a form serving several requirements carries all of them (A3)
    prod = manifest["production_manifest"]
    per1 = next(a for a in prod["artifacts"] if "PER-1" in a["title"])
    assert len(per1["requirement_keys"]) >= 2
    # A3: the compliance index cites a page for a requirement when a placed part carries its key; every personnel
    # requirement (11 roles) is carried by a placed part (its PER-2, and PER-1 shared by all of them)
    reqs = [r for r in data["requirements"] if (r.get("label") or "").startswith("Personnel")]
    carried = {k for m in pages for k in (m.get("source") or {}).get("requirement_keys") or []}
    assert reqs and all(r["key"] in carried for r in reqs), [r["label"] for r in reqs if r["key"] not in carried]
    # A6: the stored package re-audits from its own bytes; any change after compilation is caught
    import io
    import zipfile
    from app import pdf_audit
    z = zipfile.ZipFile(io.BytesIO(artifacts["draft.zip"]))
    files = {n: z.read(n) for n in z.namelist()}
    assert pdf_audit.verify_stored(manifest, files)["ok"]
    name = f"draft/{manifest['draft_volumes'][0]['name']}"
    files[name] = files[name][:-10] + b"tampered!!"
    assert {f["code"] for f in pdf_audit.verify_stored(manifest, files)["findings"]} >= {"volume_changed"}

    # 2.0 WS7: the independent assurance report travels in the pack, read-only, never a certification
    ia = json.loads(z.read("review/independent-quality-report.json"))
    assert ia["summary"]["submission_certified"] is False and ia["stages"]["assembly"]["state"] == "completed"
    assert manifest["independent_assurance"]["submission_certified"] is False
    prov = json.loads(z.read("review/provenance.json"))
    assert prov["commit"] and prov["build"] and prov["compiled_at"]
