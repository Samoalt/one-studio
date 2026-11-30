"""Field-level utilisation accounting using independently adjudicated candidate links.

No fuzzy entity matching: callers must establish relevance, entity identity and provenance.
"""
def measure(fields, facts, candidates, answers):
    fact_by_id={f["id"]:f for f in facts}
    rows=[]
    for field in fields:
        fid=field["id"]
        eligible=[]; excluded=[]
        for link in candidates.get(fid,[]):
            fact=fact_by_id.get(link["fact_id"])
            if not fact:
                raise ValueError("Unknown candidate fact")
            reason=None
            if not link.get("relevant"): reason="irrelevant"
            elif fact.get("company_id")!=field.get("company_id"): reason="wrong_company"
            elif field.get("entity_id") is not None and fact.get("entity_id")!=field["entity_id"]: reason="wrong_entity"
            elif fact.get("state")!="verified" or not fact.get("source"): reason="unverified_source"
            elif fact.get("value") is None or fact.get("value")=="": reason="empty_fact"
            if reason: excluded.append(dict(fact_id=fact["id"],reason=reason))
            else: eligible.append(fact["id"])
        answer=answers.get(fid,{})
        used=set(answer.get("fact_ids",[]))
        supported=bool(used) and used.issubset(set(eligible)) and answer.get("value") not in (None,"") and answer.get("state") in ("approved","populated","verified")
        if not field.get("applicable",True): status="not_applicable"
        elif supported: status="used_supported"
        elif used or answer.get("value") not in (None,""): status="answer_needs_verification"
        elif eligible: status="available_not_used"
        elif excluded: status="candidate_not_eligible"
        else: status="no_candidate"
        rows.append(dict(field_id=fid,status=status,eligible_fact_ids=eligible,excluded=excluded,used_fact_ids=sorted(used)))
    counts={s:sum(r["status"]==s for r in rows) for s in sorted({r["status"] for r in rows})}
    available=sum(bool(r["eligible_fact_ids"]) for r in rows if r["status"]!="not_applicable")
    return dict(schema="studio.utilisation.v1",rows=rows,counts=counts,eligible_fields=available,
                supported_fields=counts.get("used_supported",0),
                utilisation=counts.get("used_supported",0)/available if available else None,
                limitation="Measures adjudicated links, not correctness of answer transformations or discovery recall.")
