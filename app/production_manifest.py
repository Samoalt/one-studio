"""Draft Factory M1: stable output identities and explicit form routing.
Non-form producers retain their existing adapters; their artifacts are inventoried,
not automatically treated as fulfilling unbound planned outputs.
"""
import hashlib
import json

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()

def build(plan):
    outputs, requirements = {}, {}
    for row in plan["items"]:
        ids = []
        for index, out in enumerate(row["outputs"]):
            source = out.get("source") or {}
            kind = out["kind"]
            if kind == "form" and source.get("form_id"):
                identity = ["form", source["form_id"]]
            elif kind == "original" and source.get("document_id") and all(source.get("pages") or []):
                identity = ["original", source["document_id"], source["pages"]]
            else:
                identity = [row["key"], kind, out["title"], index]
            oid = "output-" + digest([plan["job_id"], identity])[:24]
            entry = outputs.setdefault(oid, dict(out, output_id=oid, requirement_keys=[]))
            if row["key"] != "forms:section" and row["key"] not in entry["requirement_keys"]:
                entry["requirement_keys"].append(row["key"])
            ids.append(oid)
        if row["key"] != "forms:section":
            requirements[row["key"]] = list(dict.fromkeys(ids))
    return {"schema": "studio.production-plan.v1", "job_id": plan["job_id"],
            "outputs": outputs, "requirements": requirements}

def bind_forms(plan, inputs):
    by_form = {}
    for oid, entry in plan["outputs"].items():
        fid = (entry.get("source") or {}).get("form_id")
        if entry["kind"] == "form" and fid is not None:
            by_form[fid] = (oid, entry["requirement_keys"])
    for item in inputs:
        if item["kind"] != "forms":
            continue
        binding = by_form.get(item["source"]["id"])
        if binding:
            oid, keys = binding
            item["source"] = dict(item["source"], output_ids=[oid], requirement_keys=list(keys))

def capture(plan, sections):
    artifacts = []
    for section, parts in sections.items():
        for part in parts:
            source = part.get("source") or {}
            artifacts.append({"key": part["key"], "section": section, "title": part["title"],
                              "sha256": hashlib.sha256(part["pdf"]).hexdigest(),
                              "output_ids": source.get("output_ids", []),
                              "requirement_keys": source.get("requirement_keys", []),
                              "placeholder": bool(source.get("placeholder"))})
    return dict(plan, artifacts=artifacts)
