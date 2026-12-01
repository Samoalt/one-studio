"""Independent, deliberately narrow PDF assembly audit.
Reopens rendered bytes, checks page mapping, hashes and text retention.
Scanned pages are unverified, not accepted on the strength of page count.
This is not yet semantic field, financial or visual certification.
"""
import hashlib
import re
from collections import Counter
import fitz

def words(text):
    return Counter(re.findall(r"\w+", text.casefold()))

def inspect(volumes, mapping, sections, production):
    findings, verified, unverified = [], set(), set()
    def issue(code, key, detail):
        findings.append({"code": code, "key": key, "detail": detail})
    parts = {}
    for group in sections.values():
        for part in group:
            if part["key"] in parts:
                issue("duplicate_artifact", part["key"], "Repeated artifact key")
            parts[part["key"]] = part
    docs = {}
    try:
        for i, vol in enumerate(volumes, 1):
            try:
                doc = fitz.open(stream=vol["pdf"], filetype="pdf")
                docs[i] = doc
                if len(doc) != vol["pages"]:
                    issue("volume_count", vol["name"], "Rendered page count differs")
                if hashlib.sha256(vol["pdf"]).hexdigest() != vol["sha256"]:
                    issue("volume_hash", vol["name"], "Rendered bytes differ from recorded hash")
            except Exception as exc:
                issue("unreadable_volume", vol["name"], str(exc))
        occupied, placed = set(), set()
        for row in mapping:
            key = row["key"]
            part = parts.get(key)
            doc = docs.get(row["volume"])
            first, last = row["page_from"], row["page_to"]
            if key in placed:
                issue("duplicate_placement", key, "Artifact placed more than once")
            placed.add(key)
            if part is None or doc is None or not 1 <= first <= last <= len(doc):
                issue("invalid_mapping", key, "Missing artifact or invalid rendered range")
                continue
            coords = {(row["volume"], n) for n in range(first, last + 1)}
            if occupied & coords:
                issue("overlap", key, "Page ranges overlap")
            occupied.update(coords)
            if hashlib.sha256(part["pdf"]).hexdigest() != row["sha256"]:
                issue("artifact_hash", key, "Source artifact hash differs")
                continue
            with fitz.open(stream=part["pdf"], filetype="pdf") as source:
                if len(source) != last-first+1:
                    issue("artifact_page_count", key, "Source and rendered page counts differ")
                    continue
                complete = True
                if not key.startswith(("evidence-", "security")):  # 2.0: Studio's own pages carry no internal identifiers
                    from .external_text import leaks
                    found = leaks(" ".join(p.get_text() for p in source))
                    if found:
                        issue("internal_identifier", key, "Internal identifiers in a tender page: " + ", ".join(found[:6]))
                for index, page in enumerate(source):
                    expected = words(page.get_text())
                    actual = words(doc[first-1+index].get_text())
                    if not expected:
                        unverified.add(key)
                        complete = False
                    elif expected - actual:
                        issue("text_loss", key, "Source text not retained on rendered page " + str(first+index))
                        complete = False
                if complete and not (part.get("source") or {}).get("placeholder"):
                    verified.add(key)
        for key in sorted(set(parts) - placed):
            issue("missing_artifact", key, "Produced artifact absent from rendered mapping")
    finally:
        for doc in docs.values():
            doc.close()
    verified_ids = set()
    for oid, entry in production["outputs"].items():
        linked = [a for a in production["artifacts"] if oid in a["output_ids"] and a["key"] in verified]
        if entry.get("kind") == "original":
            span = (entry.get("source") or {}).get("pages") or []
            if len(span) == 2 and all(isinstance(p, int) for p in span):
                actual = {p for a in linked for p in a.get("output_pages", {}).get(oid, [])}
                if set(range(span[0], span[1]+1)) <= actual:
                    verified_ids.add(oid)
        elif linked:
            verified_ids.add(oid)
    # D1: every planned output that is not verified in the PDF says why; a Studio gap is an engineering finding
    placed_keys = {a["key"]: a for a in production["artifacts"]}
    unverified_out, completeness = [], []
    for oid, entry in production["outputs"].items():
        if oid in verified_ids:
            continue
        linked = [a for a in production["artifacts"] if oid in a["output_ids"]]
        state, kind = entry.get("state"), entry.get("kind")
        if entry.get("placement") in ("editable", "internal"):
            why = "outside_volume"   # an editable copy or an internal review document, by design not in the tender
        elif any(a.get("placeholder") for a in linked) and not any(not a.get("placeholder") for a in linked):
            why = "placeholder"
        elif linked and any(a["key"] in unverified for a in linked):
            why = "image_only"
        elif linked:
            why = "not_rendered"
        elif kind in ("rule", "unresolved") or (kind == "generated" and not entry.get("artifact_key") and oid.startswith("job")):
            why = "not_a_document"
        elif state in ("customer", "missing") and kind in ("original", "form") or state == "customer":
            why = "customer_evidence_missing"
        elif state == "external":
            why = "external"
        elif state in ("blocked", "conflicting"):
            why = "blocked"
        elif state in ("not_applicable", "out_of_scope"):
            why = "not_applicable"   # planned, then found not to apply (e.g. no long-lead items): never a production gap
        elif entry.get("artifact_key") and entry["artifact_key"] not in placed_keys and state in ("missing", "proposed", "ready"):
            why = "studio_gap" if state != "missing" or oid.startswith("job") and ":qs:" not in oid else "not_produced_yet"
        else:
            why = "studio_gap"
        unverified_out.append(dict(output_id=oid, title=entry.get("title"), kind=kind, state=state, reason=why))
        if why == "studio_gap":   # completeness, not assembly: never fails the execution assembly gate
            completeness.append({"code": "planned_not_produced", "key": oid,
                                 "detail": f"Planned output not produced: {entry.get('title')} ({kind}, {state})"})
    reasons = {}
    for u in unverified_out:
        reasons[u["reason"]] = reasons.get(u["reason"], 0) + 1
    return {"schema": "studio.rendered-audit.v1", "scope": "assembly and extractable text only",
            "unverified": unverified_out, "unverified_by_reason": reasons, "completeness_findings": completeness,
            "findings": findings, "text_verified_artifacts": sorted(verified),
            "unverified_image_artifacts": sorted(unverified),
            "text_verified_output_ids": sorted(verified_ids),
            "unverified_planned_output_ids": sorted(set(production["outputs"]) - verified_ids)}


def verify_stored(manifest: dict, files: dict) -> dict:
    """A6: re-audit a stored package from its own bytes - each draft and execution volume reopened, its SHA-256 and
    page count compared with the immutable manifest. Detects any change after compilation."""
    findings = []
    for group in ("draft_volumes", "execution_volumes"):
        folder = "draft" if group == "draft_volumes" else "execution"
        for vol in manifest.get(group) or []:
            raw = files.get(f"{folder}/{vol['name']}")
            if raw is None:
                findings.append({"code": "volume_missing", "key": vol["name"], "detail": f"{folder}/{vol['name']} is not in the package"})
                continue
            if hashlib.sha256(raw).hexdigest() != vol["sha256"]:
                findings.append({"code": "volume_changed", "key": vol["name"], "detail": "Bytes differ from the manifest"})
            try:
                with fitz.open(stream=raw, filetype="pdf") as d:
                    if len(d) != vol["pages"]:
                        findings.append({"code": "volume_pages", "key": vol["name"], "detail": "Page count differs from the manifest"})
            except Exception as exc:  # noqa: BLE001
                findings.append({"code": "unreadable_volume", "key": vol["name"], "detail": str(exc)})
    return {"schema": "studio.stored-audit.v1", "findings": findings, "ok": not findings}
