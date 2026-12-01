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


def body_text(title, pages):
    """Retain content even when it does not repeat the heading."""
    def normal(s):
        return " ".join(re.findall(r"[a-z0-9]+", s.lower()))
    heading = normal(title or "")
    return "\n".join(line.strip() for _, (text, _) in pages for line in text.splitlines()
                     if normal(line) and normal(line) != heading
                     and not re.search(r"^(working draft|not for submission|page \d+|tender no\b)", normal(line)))


def artifact_content(artifact, pages):
    """Check actual body structure; never equate presence with accuracy."""
    title = artifact.get("title", "")
    key = artifact.get("key", "")
    body = body_text(title, pages)
    if re.fullmatch(r"form-\d+", key) and re.search(r"\bPER-2\b", title, re.I):
        # A blank form may be present, but a title alone is not a form.
        return bool(re.search(r"\b(position|role)\b", body, re.I)
                    and re.search(r"\b(name|candidate)\b", body, re.I)
                    and re.search(r"\b(qualification|education|experience)\b", body, re.I))
    if key == "technical-methodology":
        return bool(len(body.split()) >= 30
                    and re.search(r"\b(scope|method|sequence|procedure|execution|activities)\b", body, re.I)
                    and re.search(r"\b(work|works|construction|installation|inspection|testing|resources|equipment)\b", body, re.I))
    if key == "technical-programme":
        return bool(re.search(r"\b(start|commencement)\b", body, re.I)
                    and re.search(r"\b(finish|completion|end)\b", body, re.I)
                    and re.search(r"\b(days?|weeks?|months?|duration)\b", body, re.I)
                    and re.search(r"\b\d+\b", body))
    if key == "technical-gantt":
        return bool(re.search(r"\b(days?|weeks?|months?|duration|critical path)\b", body, re.I)
                    and re.search(r"\b\d+\b", body))
    return own_content(title, pages)


def representation_keys(artifact, keys):
    """Keep primary documents and complementary representations distinct.

    Only explicitly typed manifest artifacts are classified as complementary.
    Multiple primary schedules still fail the oracle's exactly-one check.
    """
    kind = {"technical-gantt": ("programme", "programme_visual"),
            "boq-grand-summary": ("boq", "boq_summary")}.get(artifact.get("key"))
    if kind:
        return [kind[1] if k == kind[0] else k for k in keys]
    return keys


def technical_coherence(parts):
    """Conservative review of rendered technical content, not engineering certification.

    Detect explicit compression of stated durations without a demonstrated
    activity-level overlap. Other sequencing and resource checks require review
    against the canonical schedule; absence of a detected conflict is not a pass.
    """
    methods = parts.get("technical-methodology", [])
    programme = parts.get("technical-programme", [])
    if not methods or not programme:
        return {"state": "not_run", "findings": [], "qualified": False,
                "reason": "Rendered methodology and programme both required"}
    findings = []
    for page, (text, _) in methods:
        # The narrative may explicitly admit compressing its own durations.
        for match in re.finditer(r"[^.!?\n]*(?:overlap(?:ped|ping)?|compress(?:ed|ion)?)"
                                 r"\s+[^.!?]{0,160}?(?:fit\s+within|meet)\s+"
                                 r"(?:the\s+)?(?:stated\s+)?\d+\s*[- ]?(?:working\s+)?day[^.!?]*",
                                 text, re.I):
            findings.append({"code": "narrative_duration_compression",
                             "severity": "review", "page": page,
                             "detail": "Narrative compresses activities; verify overlap against activity-level logic.",
                             "excerpt": " ".join(match.group().split())})
    return {"state": "review_required", "qualified": False, "findings": findings,
            "reason": "Presence is not technical coherence; validate activities, dependencies, durations and resource allocations."}
