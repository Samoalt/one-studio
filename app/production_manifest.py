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
        seen_titles = {}
        for index, out in enumerate(row["outputs"]):
            source = out.get("source") or {}
            kind = out["kind"]
            if kind == "form" and source.get("form_id"):
                identity = ["form", source["form_id"]]
            elif kind == "original" and source.get("document_id") and all(source.get("pages") or []):
                identity = ["original", source["document_id"], source["pages"]]
            else:
                # A7: stable across reorderings - the position only separates identical titles within one requirement
                n = seen_titles.get((kind, out["title"]), 0)
                seen_titles[(kind, out["title"])] = n + 1
                identity = [row["key"], kind, out["title"]] + ([n] if n else [])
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

def bind_artifacts(plan, sections):
    """Bind original evidence using exact document/range and requirement provenance.
    Multiple placed parts can collectively fulfil a source range. Never bind placeholders.
    Specialist producers use explicit artifact keys, not titles.
    """
    for parts in sections.values():
        for part in parts:
            source = dict(part.get("source") or {})
            if source.get("placeholder"):
                continue
            ids = set(source.get("output_ids", []))
            keys = set(source.get("requirement_keys", []))
            coverage = dict(source.get("output_pages") or {})
            for oid, out in plan["outputs"].items():
                ref = out.get("source") or {}
                if out.get("artifact_key") == part["key"]:
                    if out.get("state") not in ("missing", "blocked", "unverified"):
                        ids.add(oid)
                        keys.update(out.get("requirement_keys", []))
                elif out.get("kind") == "original" and ref.get("document_id") is not None and ref.get("document_id") == source.get("document_id"):
                    span = ref.get("pages") or []
                    if len(span) != 2 or not all(isinstance(p, int) for p in span):
                        continue
                    requested = set(range(span[0], span[1]+1))
                    # Per-page links prevent attributing a shared attachment to a different requirement.
                    matching = set(out.get("requirement_keys", []))
                    actual = {p for p in source.get("pages", [])
                              if p in requested and matching.intersection((source.get("page_requirements") or {}).get(str(p), []))}
                    if actual:
                        ids.add(oid)
                        coverage[oid] = sorted(actual)
            part["source"] = dict(source, output_ids=sorted(ids), requirement_keys=sorted(keys), output_pages=coverage)

# D2: a plan node and the specialist output that produce the same document are one output. The plan's generic
# title -> the specialist output(s) (by key suffix) that produce it.
EQUIVALENT = {
    "Priced bills of quantities": ["qs:boq-priced"],
    "Works programme (Gantt, critical path)": ["technical:programme", "technical:gantt"],
    "Works methodology": ["technical:methodology"],
    "Quality, risk mitigation and management plan": ["technical:quality", "technical:risk"],
    "Environmental and site safety plan": ["technical:environment", "technical:safety"],
}


def extend_specialists(plan, outputs):
    """Accept the specialist producer contract. A plan node with an established specialist equivalent (EQUIVALENT) is
    replaced by it: its requirements move to the specialist output(s), so one document is counted once."""
    for entry in outputs:
        oid = entry["output_id"]
        if oid in plan["outputs"]:
            raise ValueError("Duplicate specialist output ID")
        plan["outputs"][oid] = dict(entry, kind="generated")
        for key in entry.get("requirement_keys", []):
            if key in plan["requirements"] and oid not in plan["requirements"][key]:
                plan["requirements"][key].append(oid)
    by_suffix = {oid.split(":", 1)[1]: oid for oid in plan["outputs"] if oid.startswith("job") and ":" in oid}
    plan.setdefault("equivalences", {})
    for oid, out in list(plan["outputs"].items()):
        targets = [by_suffix[t] for t in EQUIVALENT.get(out.get("title"), []) if t in by_suffix]
        if out.get("kind") != "generated" or oid.startswith("job") or not targets:
            continue
        for key in out.get("requirement_keys", []):
            ids = plan["requirements"].get(key, [])
            plan["requirements"][key] = [x for x in ids if x != oid] + [t for t in targets if t not in ids]
            for t in targets:
                rk = plan["outputs"][t].setdefault("requirement_keys", [])
                if key not in rk:
                    rk.append(key)
        plan["equivalences"][oid] = targets
        del plan["outputs"][oid]

def capture(plan, sections):
    artifacts = []
    for section, parts in sections.items():
        for part in parts:
            source = part.get("source") or {}
            artifacts.append({"key": part["key"], "section": section, "title": part["title"],
                              "sha256": hashlib.sha256(part["pdf"]).hexdigest(),
                              "output_ids": source.get("output_ids", []),
                              "requirement_keys": source.get("requirement_keys", []),
                              "output_pages": source.get("output_pages", {}),
                              "placeholder": bool(source.get("placeholder"))})
    return dict(plan, artifacts=artifacts)
