"""Build 5 routes. Existing auth guard protects both HTML and API job paths."""
from fastapi import APIRouter, Request, Form, File, UploadFile, HTTPException
from fastapi.responses import RedirectResponse, Response, JSONResponse
from .db import session_scope
from .models import SubmissionRevision, Task
from . import submission as sub

router = APIRouter()


def identity(request, approve=False):
    st=request.state
    if approve and st.role not in ('owner','admin'):
        raise HTTPException(403,'An authorised owner or administrator must approve release')
    if request.method=='POST' and st.role=='viewer': raise HTTPException(403,'Read-only workspace')
    return st.org_id,st.user_email


def failure(e):
    if isinstance(e,LookupError): return HTTPException(404,str(e))
    if isinstance(e,ValueError): return HTTPException(409,str(e))
    return HTTPException(422,str(e))


def _org_default(s,org,opt):
    from .models import Organisation
    th=((s.get(Organisation,org).settings or {}).get('doc_theme'))
    if th in sub.THEMES: opt=dict(opt,theme=th)
    return opt


@router.get('/jobs/{jid}/submission')
def studio(request:Request,jid:int,rid:int|None=None,live:bool=False):
    from .main import page
    org,_=identity(request)
    try:
        with session_scope() as s:
            job,company,tender=sub.owned(s,jid,org)
            revisions=s.query(SubmissionRevision).filter_by(job_id=jid,org_id=org).order_by(SubmissionRevision.id.desc()).all()
            rev=sub.record(s,jid,org,rid) if rid is not None else (revisions[0] if revisions else None)
            ev=sub.events(s,rev) if rev else []
            tasks=s.query(Task).filter_by(job_id=jid,kind='submission_compile').order_by(Task.id.desc()).all()
            busy=bool(rev and rev.status in ('queued','rendering'))
            exam=rev.snapshot.get('examiner') if rev and rev.snapshot else None
            manifest=rev.snapshot.get('manifest') if rev and rev.snapshot else None
            stale=False; err=None
            if exam:
                stale=sub.source_state(s,job,company,tender)!=exam.get('source_state')
            if live or (not rev and not busy):
                try:
                    now,_=sub.examine(jid,org)
                    stale=bool(exam and now['fingerprint']!=exam.get('fingerprint'))
                    exam=now
                except Exception as e: err=str(e)
            from .version import BUILD
            prov=(rev.snapshot or {}).get('provenance') if rev and rev.snapshot else None
            return page(request,'submission.html',outdated=sub.outdated(rev),prov=prov,current_build=BUILD,job=job,company=company,tender=tender,revision=rev,revisions=revisions,exam=exam,manifest=manifest,events=ev,approved=any(e.kind=='execution_approved' for e in ev),released=any(e.kind=='final_released' for e in ev),stale=stale,err=err,busy=busy,tasks=tasks,theme_options=sub.THEMES,section_names=sub.TITLES,groups=sub.grouped(exam['findings']) if exam else [],opt=rev.options if rev else _org_default(s,org,sub.default_options(exam)),refresh=busy)
    except (LookupError,ValueError) as e: raise failure(e)


@router.get('/api/jobs/{jid}/submission/examiner')
def examiner(request:Request,jid:int):
    org,_=identity(request)
    try: return JSONResponse(sub.serializable(sub.examine(jid,org)[0]))
    except (LookupError,ValueError) as e: raise failure(e)


@router.post('/jobs/{jid}/submission/generate')
def generate(request:Request,jid:int,theme:str=Form('forest'),order:str=Form(','.join(sub.DEFAULT_ORDER)),breaks:str=Form(''),cover:str=Form(''),dividers:str=Form(''),numbering:str=Form('labels'),arrangement:str=Form('register')):
    org,actor=identity(request)
    try:
        opt=sub.options(theme,[x.strip() for x in order.split(',') if x.strip()],[x.strip() for x in breaks.split(',') if x.strip()],cover=='yes',dividers=='yes',numbering,arrangement)
        rid=sub.queue(jid,org,actor,opt)
        return RedirectResponse(f'/jobs/{jid}/submission?rid={rid}',303)
    except (LookupError,ValueError) as e: raise failure(e)


@router.post('/jobs/{jid}/submission/regenerate')
def regenerate(request:Request,jid:int,rebind:str=Form('')):
    """A fresh composition with the current application code from the existing preparation records, the design options
    of the latest revision kept. No AI, no approval needed; every earlier revision is kept. rebind=yes first re-runs the
    deterministic form bindings (instances and field bindings, no AI) so rule fixes reach the forms."""
    org,actor=identity(request)
    try:
        with session_scope() as s:
            sub.owned(s,jid,org)
            last=s.query(SubmissionRevision).filter_by(job_id=jid,org_id=org).order_by(SubmissionRevision.id.desc()).first()
            opt=dict(last.options) if last and last.options else _org_default(s,org,sub.default_options())
        rid=sub.queue(jid,org,actor,opt,rebind=rebind=='yes')
        return RedirectResponse(f'/jobs/{jid}/submission?rid={rid}',303)
    except (LookupError,ValueError) as e: raise failure(e)


@router.post('/jobs/{jid}/submission/discount')
def confirm_discount(request:Request,jid:int,note:str=Form(''),attest:str=Form('')):
    org,actor=identity(request,True)
    if attest!='yes': raise HTTPException(422,'Confirm the discount and its evaluated price')
    try: sub.confirm_discount(jid,org,actor,note)
    except (LookupError,ValueError) as e: raise failure(e)
    return RedirectResponse(f'/jobs/{jid}/submission?live=true',303)


@router.post('/jobs/{jid}/submission/security')
async def security(request:Request,jid:int,file:UploadFile=File(...)):
    org,actor=identity(request)
    raw=await file.read(40*1024*1024+1)
    try: sub.attach_security(jid,org,actor,file.filename,raw)
    except (LookupError,ValueError) as e: raise failure(e)
    return RedirectResponse(f'/jobs/{jid}/submission?live=true',303)


@router.post('/jobs/{jid}/submission/{rid}/approve')
def approve(request:Request,jid:int,rid:int,note:str=Form(''),attest:str=Form('')):
    org,actor=identity(request,True)
    if attest!='yes': raise HTTPException(422,'Consolidated review acknowledgement required')
    try: sub.approve_execution(jid,org,rid,actor,note)
    except (LookupError,ValueError) as e: raise failure(e)
    return RedirectResponse(f'/jobs/{jid}/submission?rid={rid}',303)


@router.post('/jobs/{jid}/submission/{rid}/finalise')
async def finalise(request:Request,jid:int,rid:int,files:list[UploadFile]=File(...),note:str=Form(''),attest:str=Form('')):
    org,actor=identity(request,True)
    if attest!='yes': raise HTTPException(422,'Execution and release attestation required')
    data={}
    if len(files)>5: raise HTTPException(422,'Maximum five volumes')
    for f in files:
        if not f.filename or f.filename in data: raise HTTPException(422,'Missing or duplicate volume name')
        raw=await f.read(150*1024*1024+1)
        if len(raw)>150*1024*1024: raise HTTPException(413,'Volume exceeds 150 MB')
        data[f.filename]=raw
    try: sub.finalise(jid,org,rid,actor,data,note)
    except (LookupError,ValueError) as e: raise failure(e)
    return RedirectResponse(f'/jobs/{jid}/submission?rid={rid}',303)


@router.get('/jobs/{jid}/submission/{rid}/download/{name}')
def download(request:Request,jid:int,rid:int,name:str,preview:bool=False):
    org,_=identity(request)
    try: raw=sub.download(jid,org,rid,name)
    except (LookupError,ValueError) as e: raise failure(e)
    mime='application/pdf' if name.endswith('.pdf') else 'application/json' if name.endswith('.json') else 'application/zip'
    return Response(raw,media_type=mime,headers={'Content-Disposition':f'{"inline" if preview and mime=="application/pdf" else "attachment"}; filename="{name}"','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})
