"""Build 4 adapter: existing job, QS and Response Master; no new database."""
from fastapi import APIRouter, HTTPException, Request, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
import json
import re
from . import qs, technical
from .db import session_scope
from .models import Job, Company, Tender, CompanyFact, TenderFact, Question, Response

router=APIRouter()
templates=Jinja2Templates(directory=str(Path(__file__).parent/"templates"))
KEY="technical_execution_model_v1"

def context(s,jid,org):
    job=s.get(Job,jid)
    if not job:
        raise HTTPException(404)
    company,tender=s.get(Company,job.company_id),s.get(Tender,job.tender_id)
    if not company or not tender or company.org_id!=org or tender.org_id!=org:
        raise HTTPException(404)
    run=qs.latest_run(s,jid,completed=True)
    approved=qs.approved_run(s,jid)
    lines=[]
    if run and run.service_id:
        try:
            lines=qs.items(run.service_id)
        except Exception:
            raise HTTPException(503,"QS service unavailable; existing technical revision preserved")
    boq=[dict(id=str(x["id"]),description=x.get("resolved") or x.get("text") or "",qty=x.get("qty"),unit=x.get("unit"),amount=x.get("amount"),kind=x.get("kind")) for x in lines if x.get("kind")!="percent"]
    facts=s.query(CompanyFact).filter(CompanyFact.company_id==company.id,CompanyFact.superseded_in.is_(None)).order_by(CompanyFact.id).all()
    resources=[dict(id=f"fact:{f.id}",name=f.entity_name,attribute=f.attribute,value=f.value,capacity=None,document_id=f.document_id,page=f.page,review_status=f.review_status) for f in facts if f.entity_type in ("person","equipment")]
    # Fact IDs are references, not independent resource capacities. Capacity remains unknown until reconciled.
    reqs=[dict(id=f"tender_fact:{f.id}",key=f.key,text=f.value,document_id=f.document_id,page=f.page) for f in s.query(TenderFact).filter_by(tender_id=tender.id).order_by(TenderFact.id).all() if re.search(r"scope|technical|methodolog|programme|completion|duration|equipment|personnel|safety|quality|environment|milestone",f.key,re.I)]
    return dict(company_id=company.id,company_version=company.master_version,tender_id=tender.id,tender_version=tender.version,
        qs_run=run.id if run else None,approved_qs=bool(run and approved and run.id==approved.id),boq=boq,resources=resources,requirements=reqs)

def latest(s,jid):
    return s.query(Response).filter_by(job_id=jid,question_key=KEY).order_by(Response.id.desc()).first()

def state(s,jid,org):
    ctx=context(s,jid,org)
    row=latest(s,jid)
    value=row.value if row else None
    return dict(context=ctx,model=value["model"] if value else technical.seed(ctx),revision=row.id if row else None,
        result=value["result"] if value else None,stale=bool(value and value["result"]["source_fingerprint"]!=technical.fingerprint(ctx)))

@router.get("/api/jobs/{jid}/technical")
def get_model(request:Request,jid:int):
    with session_scope() as s:
        return state(s,jid,request.state.org_id)

@router.get("/jobs/{jid}/technical",response_class=HTMLResponse)
def workspace(request:Request,jid:int):
    with session_scope() as s:
        data=state(s,jid,request.state.org_id)
    return templates.TemplateResponse(request,"technical.html",dict(request=request,job_id=jid,data=data,model_json=json.dumps(data["model"],indent=2),me={"name":request.state.user_name,"email":request.state.user_email,"org":request.state.org_name,"role":request.state.role}))

@router.post("/jobs/{jid}/technical")
def save(request:Request,jid:int,model_json:str=Form(...),revision:str=Form("")):
    if request.state.role=="viewer":
        raise HTTPException(403)
    try:
        model=json.loads(model_json)
        if not isinstance(model,dict):
            raise ValueError("Model must be an object")
        with session_scope() as s:
            # Lock the existing job to serialize technical revisions on Postgres.
            job=s.query(Job).filter_by(id=jid).with_for_update().first()
            ctx=context(s,jid,request.state.org_id)
            prev=latest(s,jid)
            if str(prev.id if prev else "")!=revision:
                raise HTTPException(409,"A newer revision exists; reload before saving")
            result=technical.plan(model,ctx)
            val=dict(model=model,result=result,approval="draft")
            if not prev or prev.value!=val:
                q=s.query(Question).filter_by(job_id=jid,question_key=KEY).first()
                if not q:
                    q=Question(job_id=jid,question_key=KEY,stage="B",group="Technical execution",text="Technical execution model",
                        answer_type="narrative",decision_authority="explicit_authorisation",promotable=False,status="proposed")
                    s.add(q)
                    s.flush()
                s.add(Response(job_id=jid,question_id=q.id,question_key=KEY,value=val,respondent=request.state.user_email,
                    revision=(prev.revision+1 if prev else 1),promote_to_profile=False))
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:
        raise HTTPException(422,str(e))
    return RedirectResponse(f"/jobs/{jid}/technical",status_code=303)

@router.get("/api/jobs/{jid}/technical/export")
def export(request:Request,jid:int):
    with session_scope() as s:
        data=state(s,jid,request.state.org_id)
    if not data["result"]:
        raise HTTPException(409,"Calculate a draft first")
    return JSONResponse(data,headers={"Content-Disposition":f'attachment; filename="technical-draft-{jid}.json"'})
