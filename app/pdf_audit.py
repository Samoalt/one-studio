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
    return {"schema": "studio.rendered-audit.v1", "scope": "assembly and extractable text only",
            "findings": findings, "text_verified_artifacts": sorted(verified),
            "unverified_image_artifacts": sorted(unverified),
            "text_verified_output_ids": sorted(verified_ids),
            "unverified_planned_output_ids": sorted(set(production["outputs"]) - verified_ids)}
