"""Qualification-only observation helpers, independent of the application."""
import re

def own_content(title,pages):
    """Artifact presence, not field completeness. Keep all non-boilerplate text.
    Ignore repeated exact title lines and known page furniture, not arbitrary line counts.
    Images alone establish possible presence, not authenticity."""
    def normal(s): return " ".join(re.findall(r"[a-z0-9]+",s.lower()))
    heading=normal(title or "")
    for _,(text,images) in pages:
        lines=[normal(x) for x in text.splitlines()]
        body=[x for x in lines if x and x!=heading and not re.search(r"working draft|not for submission|^page \d+|^tender no\b",x)]
        joined=" ".join(body)
        if images: return True
        if re.search(r"form of tender",title,re.I):
            if re.search(r"tender price|amount in figures|tender validity|signature|offer to",joined): return True
        elif re.search(r"\bPER-1\b|personnel schedule",title,re.I):
            if re.search(r"candidate|title of position|architect|structural engineer|time commitment",joined): return True
        elif re.search(r"incorporation",title,re.I):
            if re.search(r"incorporated|company number|registration number|registrar|certificate of incorporation",joined) and len(joined.split())>=8: return True
        else:
            words=[w for w in re.findall(r"[a-z]{4,}",heading) if w not in {"form","tender","tenderer","schedule","details","section","contractor","with"}]
            if len(joined.split())>=8 and any(re.search(r"\b"+re.escape(w)+r"\b",joined) for w in words): return True
    return False

def security_conflict(findings,actions):
    """Require explicit conflict language in a security-related record."""
    for f in list(findings)+list(actions):
        msg=" ".join(str(f.get(k) or "") for k in ("domain","code","title","message","detail","description","reason")).lower()
        if re.search(r"security|guarantee",msg) and re.search(r"conflict|contradict|differ|inconsisten",msg): return True
    return False

def summarise(report):
    """Preserve bridge findings and append additional stage findings once."""
    stages=report["stages"]
    extra={"commercial","financial","document_standards","operations"}
    findings=[f for f in report.get("findings",[]) if f.get("stage") not in extra]
    for name in extra:
        if name not in stages: continue
        s=stages[name]
        if s["state"]=="error":
            findings.append(dict(stage=name,code="stage_error",severity="blocking",detail=s.get("error")))
        elif s["state"]=="completed":
            for f in (s.get("result") or {}).get("findings",[]):
                findings.append(dict(f,stage=name,severity=f.get("severity","review")))
    report["findings"]=findings
    report["summary"]=dict(stages_completed=sum(s["state"]=="completed" for s in stages.values()),
        stages_not_run=[k for k,s in stages.items() if s["state"]=="not_run"],
        stages_failed=[k for k,s in stages.items() if s["state"]=="error"],
        blocking_findings=sum(f.get("severity")=="blocking" for f in findings),
        review_findings=sum(f.get("severity")=="review" for f in findings),submission_certified=False)
    return report
