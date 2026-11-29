"""Build 6 acceptance: the customer journey through the running Studio, scenario by scenario.

Run inside the app container (the worker container does the work):

    docker compose exec app python -m app.acceptance6 --email you@example.com --password '...' --scenarios A,B,C,D

Inputs (copy them into the container first; see docs/BUILD6_ACCEPTANCE.md):
    /data/acceptance/inbox/B/tender/*    a tender for a brand-new contractor        (scenario B)
    /data/acceptance/inbox/B/company/*   that contractor's individual documents     (scenario B)
    /data/acceptance/inbox/C/tender/*    a materially different tender for PAVICON  (scenario C)
    /data/acceptance/inbox/D1/…, D2/…    two companies' documents and tenders        (scenario D)

Outputs: /data/acceptance/results/<time>/ — every generated document (standard CVs, the working tender, the examiner
report, the editable pack with populated forms and the priced BoQ, the technical proposal, the signing guide where the
execution copy exists), the API's own account of every step, and report.md with the defect register.

The script acts as the customer through the same API the interface uses. Where Studio asks the customer a question, the
script answers conservatively ('unsure' / 'to be confirmed') and the report says so: those are not Studio's answers.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path

import httpx

BASE = os.getenv("STUDIO_URL", "http://127.0.0.1:8096")
ROOT = Path(os.getenv("ACCEPTANCE_DIR", "/data/acceptance"))


class Customer:
    def __init__(self, label):
        self.c = httpx.Client(base_url=BASE, timeout=180, follow_redirects=False)
        self.label = label

    def login(self, email, password):
        r = self.c.post("/api/v2/login", data={"email": email, "password": password})
        r.raise_for_status()
        return self

    def signup(self, org):
        email = f"acceptance-{secrets.token_hex(4)}@example.com"
        r = self.c.post("/api/v2/signup", data={"name": f"Acceptance {self.label}", "email": email, "password": secrets.token_urlsafe(16), "org": org})
        r.raise_for_status()
        return self

    def get(self, url, **kw):
        r = self.c.get(url, **kw)
        r.raise_for_status()
        return r.json() if "json" in r.headers.get("content-type", "") else r.content

    def post(self, url, **kw):
        r = self.c.post(url, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{url}: {r.status_code} {r.text[:300]}")
        return r.json() if "json" in r.headers.get("content-type", "") else r


def files_in(folder: Path):
    return [p for p in sorted(folder.glob("*")) if p.is_file() and not p.name.startswith(".")]


def wait(cu: Customer, pid: int, out: Path, minutes: int, answer=True, log=None):
    """Poll until AutoCompile stops running (or the time limit), answering Studio's questions conservatively."""
    end, answered, last = time.time() + minutes * 60, set(), None
    out.mkdir(parents=True, exist_ok=True)
    given = {}
    while time.time() < end:
        v = cu.get(f"/api/v2/projects/{pid}")
        sig = json.dumps([(s["key"], s["status"], s.get("detail")) for s in v["steps"]])
        if sig != last and log:
            log(f"  [{datetime.now():%H:%M:%S}] " + " · ".join(f"{s['key']}:{s['status']}" for s in v["steps"]))
            last = sig
        if v["status"] in ("needs_you", "ready") and answer:
            f = cu.get(f"/api/v2/projects/{pid}/forms")
            todo = {}
            for q in f.get("questions", []):
                if q["id"] in answered:
                    continue
                opts = [o["value"] for o in q.get("options") or []]
                todo[str(q["id"])] = ("unsure" if "unsure" in opts else "no" if "no" in opts and q["stage"] != "A" else opts[0]) if opts else "To be confirmed"
                answered.add(q["id"])
            if todo:
                given.update({k: dict(answer=val, question=next(q["text"] for q in f["questions"] if str(q["id"]) == k)) for k, val in todo.items()})
                (out / "answers-supplied-by-script.json").write_text(json.dumps(given, indent=2))
                cu.post(f"/api/v2/projects/{pid}/answers", json={"answers": todo})
                time.sleep(5)
                continue
        if v["status"] in ("needs_you", "ready", "paused"):
            return v
        time.sleep(15)
    return cu.get(f"/api/v2/projects/{pid}")


def collect(cu: Customer, pid: int, out: Path, log) -> dict:
    """Every output the project has produced, saved; and what could not be produced."""
    out.mkdir(parents=True, exist_ok=True)
    v = cu.get(f"/api/v2/projects/{pid}")
    (out / "project.json").write_text(json.dumps(v, indent=2, default=str))
    got, defects = [], []
    for name, url in [("forms.json", f"/api/v2/projects/{pid}/forms"), ("requirements.json", f"/api/v2/projects/{pid}/requirements"),
                      ("commercial.json", f"/api/v2/projects/{pid}/commercial"), ("technical.json", f"/api/v2/projects/{pid}/technical"),
                      ("submission.json", f"/api/v2/projects/{pid}/submission")]:
        try:
            (out / name).write_text(json.dumps(cu.get(url), indent=2, default=str))
        except Exception as e:  # noqa: BLE001
            defects.append(f"{name}: {e}")
    sub = json.loads((out / "submission.json").read_text()) if (out / "submission.json").exists() else {}
    jid, rid = sub.get("job_id"), sub.get("revision")
    if rid and sub.get("status") == "compiled":
        for n in ["draft.zip", "draft-examiner-report.pdf"] + [f"draft-{x['name']}" for x in sub.get("volumes", [])]:
            try:
                (out / n).write_bytes(cu.get(f"/jobs/{jid}/submission/{rid}/download/{n}"))
                got.append(n)
            except Exception as e:  # noqa: BLE001
                defects.append(f"download {n}: {e}")
        if sub.get("approved"):
            try:
                (out / "signing-guide.pdf").write_bytes(cu.get(f"/jobs/{jid}/submission/{rid}/download/signing-guide.pdf"))
                got.append("signing-guide.pdf")
            except Exception as e:  # noqa: BLE001
                defects.append(f"signing guide: {e}")
    elif v.get("job_id"):
        defects.append("No working tender composed" + (f" (revision {rid}: {sub.get('status')} {sub.get('error') or ''})" if rid else ""))
    if jid:
        try:
            r = cu.c.get(f"/jobs/{jid}/technical/export")
            if r.status_code == 200 and r.content[:2] == b"PK":
                (out / "technical-proposal.zip").write_bytes(r.content)
                got.append("technical-proposal.zip")
        except Exception:  # noqa: BLE001
            pass
    me = cu.get("/api/v2/me")
    cid = v["company_id"]
    try:
        for person in cu.get(f"/api/companies/{cid}/people"):
            raw = cu.get(f"/companies/{cid}/people/{person['id']}/cv.pdf")
            fn = "cv-" + "".join(ch if ch.isalnum() else "-" for ch in person["name"].lower()) + ".pdf"
            (out / "cvs").mkdir(exist_ok=True)
            (out / "cvs" / fn).write_bytes(raw)
            got.append("cvs/" + fn)
    except Exception as e:  # noqa: BLE001
        defects.append(f"standard CVs: {e}")
    for s in v["steps"]:
        if s["status"] == "failed":
            defects.append(f"step {s['key']} failed: {s.get('detail')}")
    log(f"  outputs: {len(got)} file(s); {len(defects)} defect(s)")
    return dict(project=v, outputs=got, defects=defects, company=next((c["name"] for c in me["companies"] if c["id"] == cid), ""))


def new_project(cu, title, tender_dir, company_dir=None, company_id=None, scope="complete"):
    files = [("tender_files", (p.name, p.read_bytes())) for p in files_in(tender_dir)]
    if company_dir:
        files += [("company_files", (p.name, p.read_bytes())) for p in files_in(company_dir)]
    data = dict(title=title, mode="Independent", declaration="Unknown", scope=scope)
    if company_id:
        data["company_id"] = str(company_id)
    else:
        data["new_company"] = title.split("—")[0].strip() + " contractor" if not company_dir else company_dir.parent.name.replace("_", " ")
    if not files:
        raise RuntimeError(f"No tender files in {tender_dir}")
    return cu.post("/api/v2/projects", data=data, files=files)["id"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True, help="your Studio login (the PAVICON office)")
    ap.add_argument("--password", required=True)
    ap.add_argument("--scenarios", default="A,B,C,D")
    ap.add_argument("--minutes", type=int, default=60, help="time limit per project")
    ap.add_argument("--project", type=int, default=0, help="scenario A: use this project number")
    a = ap.parse_args()
    out = ROOT / "results" / datetime.now().strftime("%Y%m%d-%H%M")
    out.mkdir(parents=True, exist_ok=True)
    lines = []

    def log(x):
        print(x, flush=True)
        lines.append(x)
    results = {}
    inbox = ROOT / "inbox"
    owner = Customer("owner").login(a.email, a.password)
    want = [x.strip().upper() for x in a.scenarios.split(",")]
    if "A" in want:
        log("Scenario A — PAVICON x Kajiado (existing real data)")
        ps = owner.get("/api/v2/projects")
        kaj = [p for p in ps if "kajiado" in p["title"].lower()]
        if not kaj:
            results["A"] = dict(defects=["No Kajiado workspace found in this office"], outputs=[])
        else:
            def prepared(p):  # the workspace furthest along: an approved BoQ, a technical proposal, the largest working tender
                com = owner.get(f"/api/v2/projects/{p['id']}/commercial").get("run") or {}
                tech = owner.get(f"/api/v2/projects/{p['id']}/technical")
                sub = owner.get(f"/api/v2/projects/{p['id']}/submission")
                pages = sum(v["pages"] for v in sub.get("volumes") or [])
                return (bool(com.get("approved")), bool(com), bool(tech.get("revision")), pages)
            pick = [p for p in kaj if a.project and p["id"] == a.project] or kaj
            best = max(pick, key=prepared)
            pid = best["id"]
            log(f"  {len(kaj)} Kajiado workspace(s); using project {pid} (workspace #{best['job_id']}), the one furthest along")
            v = wait(owner, pid, out / "A", 10, answer=False, log=log)
            results["A"] = collect(owner, pid, out / "A", log)
    if "B" in want:
        log("Scenario B — a new contractor with individual documents, no company profile")
        if not files_in(inbox / "B" / "tender"):
            results["B"] = dict(defects=["Inputs missing: /data/acceptance/inbox/B/tender and B/company"], outputs=[])
        else:
            cu = Customer("B").signup("Scenario B contractor office")
            pid = new_project(cu, "Scenario B tender", inbox / "B" / "tender", inbox / "B" / "company")
            wait(cu, pid, out / "B", a.minutes, log=log)
            results["B"] = collect(cu, pid, out / "B", log)
            results["B"]["customer"] = cu
    if "C" in want:
        log("Scenario C — a materially different tender for PAVICON")
        if not files_in(inbox / "C" / "tender"):
            results["C"] = dict(defects=["Inputs missing: /data/acceptance/inbox/C/tender"], outputs=[])
        else:
            me = owner.get("/api/v2/me")
            pav = next((c for c in me["companies"] if "pavicon" in c["name"].lower()), me["companies"][0] if me["companies"] else None)
            pid = new_project(owner, "Scenario C tender", inbox / "C" / "tender", company_id=pav["id"])
            wait(owner, pid, out / "C", a.minutes, log=log)
            results["C"] = collect(owner, pid, out / "C", log)
    if "D" in want:
        log("Scenario D — one consultancy, two companies, two tenders at once")
        if not (files_in(inbox / "D1" / "tender") and files_in(inbox / "D2" / "tender")):
            results["D"] = dict(defects=["Inputs missing: /data/acceptance/inbox/D1 and D2 (tender/ and company/ each)"], outputs=[])
        else:
            cu = Customer("D").signup("Scenario D consultancy")
            p1 = new_project(cu, "Scenario D tender 1", inbox / "D1" / "tender", inbox / "D1" / "company")
            p2 = new_project(cu, "Scenario D tender 2", inbox / "D2" / "tender", inbox / "D2" / "company")
            wait(cu, p1, out / "D1", a.minutes, log=log)
            wait(cu, p2, out / "D2", a.minutes, log=log)
            r1, r2 = collect(cu, p1, out / "D1", log), collect(cu, p2, out / "D2", log)
            iso = []
            outsider = results.get("B", {}).get("customer") or Customer("outsider").signup("Outsider office")
            for pid in (p1, p2):
                r = outsider.c.get(f"/api/v2/projects/{pid}")
                if r.status_code != 404:
                    iso.append(f"another organisation could read project {pid} ({r.status_code})")
            if {x["id"] for x in outsider.get("/api/v2/projects")} & {p1, p2}:
                iso.append("another organisation lists these projects")
            results["D"] = dict(outputs=r1["outputs"] + r2["outputs"], defects=r1["defects"] + r2["defects"] + iso,
                                project=dict(steps=r1["project"]["steps"] + r2["project"]["steps"]), isolation="passed" if not iso else "FAILED")
    # report
    rep = [f"# Build 6 acceptance — {datetime.now():%d %b %Y %H:%M}", "", f"Studio at {BASE}. Results in this folder.", ""]
    for k, r in results.items():
        rep += [f"## Scenario {k}", ""]
        for s in (r.get("project") or {}).get("steps", []):
            rep.append(f"- **{s['title']}** — {s['status']}: {s.get('detail', '')}")
            for n in s.get("needs") or []:
                rep.append(f"  - needs: {n}")
        if r.get("isolation"):
            rep.append(f"- Organisation isolation: {r['isolation']}")
        rep += ["", f"Outputs ({len(r.get('outputs', []))}): " + ", ".join(r.get("outputs", [])) or "none", ""]
        rep += ["Defects:"] + [f"- {d}" for d in r.get("defects", [])] if r.get("defects") else ["Defects: none recorded by the script."]
        rep.append("")
    rep += ["## Defect register", ""] + [f"- [{k}] {d}" for k, r in results.items() for d in r.get("defects", [])]
    rep += ["", "Answers the script gave on the customer's behalf are in answers-supplied-by-script.json in each scenario folder.",
            "Document quality is reviewed by opening the PDFs; this script does not judge it.", "", "## Log", "", "```", *lines, "```"]
    (out / "report.md").write_text("\n".join(rep))
    print(f"\nReport: {out / 'report.md'}")


if __name__ == "__main__":
    main()
