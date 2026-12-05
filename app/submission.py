"""ONE STUDIO build 5 — Independent Examiner and Submission Studio.

From GPT's build 5 package (reviewed against 1.5.1 and integrated): a read-only examiner over every specialist engine,
strict source integrity (exact bytes, hash, page bounds), the existing form renderer, the approved QS run, the technical
proposal, a PDF compositor (four themes, covers, dividers, contents, bookmarks, page map) and an append-only release
workflow (draft -> one consolidated execution approval -> executed volumes uploaded and released).

Integration changes: the examiner consumes the engines' own conclusions instead of second-guessing them (requirements
the Evidence Manager established automatically pass; a failed or unknown substantive check is an exception; an accepted
failed requirement is a recorded risk, not compliance); the technical proposal comes from technical_studio.state; the
tender's own submission instructions (serialisation, binding, copies, envelopes) set the defaults; the response can be
arranged in the order of the tender's own requirement register.

No model calls, no changes to Company/Tender/Response masters. Never signs or submits.
"""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import hashlib, io, json, re, subprocess, tempfile, zipfile, shutil
import pymupdf as fitz
from . import evidence_intel as ei, exports, preparation as prep, qs
from . import technical_studio as ts
from .db import session_scope
from .models import (Answer, CommercialConfirmation, Company, Document, EvidenceUnit, EvidenceAssessment, Form,
                     Job, Tender, TenderFact, Task, Response, SubmissionRevision, SubmissionEvent, Criterion, CompanyFact, Question, Entity, FactEntity, Field)

THEMES={'forest':('#153D32','#75AB83'),'laterite':('#783D32','#D69B68'),'cobalt':('#203E69','#75A9D9'),'graphite':('#303840','#B4B9BD')}
KINDS=('mandatory','qualification','forms','evidence','technical','pricing','security')
DEFAULT_ORDER=['mandatory','qualification','forms','evidence','technical','pricing','security']

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,default=str,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def sha(b): return hashlib.sha256(b).hexdigest()
def iso(x): return x.isoformat() if hasattr(x,'isoformat') else x

def owned(s,jid,org):
    j=s.get(Job,jid)
    c=s.get(Company,j.company_id) if j else None
    t=s.get(Tender,j.tender_id) if j else None
    if not c or not t or c.org_id!=org or t.org_id!=org: raise LookupError('Workspace not found')
    return j,c,t

def strict_pdf(s,j,doc_id,first,last,expected=None,owner='company',cache=None):
    """Read exact bytes once; verify scope, hash, actual page bounds. No fail-open."""
    d=s.get(Document,doc_id)
    oid=j.company_id if owner=='company' else j.tender_id
    if not d or d.owner_type!=owner or d.owner_id!=oid: raise ValueError('Document outside this workspace or not an original file')
    if not d.sha256 or len(d.sha256)!=64 or (expected and expected!=d.sha256): raise ValueError('Source hash is missing or changed')
    if cache is not None and d.id in cache: raw=cache[d.id]
    else:
        try: raw=Path(d.path).read_bytes()
        except OSError as e: raise ValueError('Source file unavailable') from e
        if sha(raw)!=d.sha256: raise ValueError('Source file hash changed')
        if cache is not None: cache[d.id]=raw
    try:
        with fitz.open(stream=raw,filetype='pdf') as pdf:
            if pdf.needs_pass: raise ValueError('Source PDF is encrypted')
            if not isinstance(first,int) or not isinstance(last,int) or not 1<=first<=last<=len(pdf): raise ValueError('Source page range invalid')
            if d.page_count and d.page_count!=len(pdf): raise ValueError('Stored page count differs from source PDF')
    except (RuntimeError,fitz.FileDataError) as e: raise ValueError('Source is not a readable PDF') from e
    return d,raw

def extract_pages(raw, pages):
    with fitz.open(stream=raw,filetype='pdf') as src, fitz.open() as out:
        for p in pages: out.insert_pdf(src,from_page=p-1,to_page=p-1)
        return out.tobytes(garbage=3,deflate=True)

def money(x):
    try:
        v=Decimal(str(x).replace(',','').replace('KES','').replace('KSh','').strip())
        return v.quantize(Decimal('.01')) if v.is_finite() else None
    except (InvalidOperation,ValueError,TypeError): return None

def normalize_order(order):
    order=order or list(DEFAULT_ORDER)
    if not isinstance(order,list) or len(order)!=len(KINDS) or set(order)!=set(KINDS): raise ValueError('Section order must contain every section exactly once')
    return order

def source_state(s,j,c,t):
    """Broad fingerprint catches changes even where 3b's decision fingerprint is incomplete."""
    def rows(cls,**kw):
        return [{col.name:getattr(r,col.name) for col in cls.__table__.columns if col.name not in ('path',)}
                for r in s.query(cls).filter_by(**kw).order_by(cls.id).all()]
    docs=rows(Document,owner_type='company',owner_id=c.id)+rows(Document,owner_type='tender',owner_id=t.id)
    # Avoid huge full text in serialised state; digest it separately in the same stable fingerprint.
    for d in docs: d['pages']=digest(d.get('pages'))
    return digest(dict(job=[j.id,j.company_master_version,j.tender_version,j.mandate],company=[c.id,c.name,c.master_version],
                       tender=[t.id,t.title,t.reference,t.version,t.sections],facts=rows(CompanyFact,company_id=c.id),
                       tender_facts=rows(TenderFact,tender_id=t.id),criteria=rows(Criterion,tender_id=t.id),
                       forms=[dict(id=f.id,code=f.code,title=f.title,blocks=f.blocks,status=f.status,applicability=f.applicability,
                                   source=[f.document_id,f.page_start,f.page_end],fields=[{col.name:getattr(x,col.name) for col in Field.__table__.columns} for x in f.fields])
                              for f in prep.job_forms(s,j,status=None).order_by(Form.id)],answers=rows(Answer,job_id=j.id),
                       responses=rows(Response,job_id=j.id),questions=rows(Question,job_id=j.id),entities=rows(Entity,company_id=c.id),units=rows(EvidenceUnit,company_id=c.id),
                       decisions=rows(EvidenceAssessment,job_id=j.id),docs=docs,
                       qs_runs=rows(qs.QsRun,job_id=j.id)))

def discount_basis(discount,total):
    """The discount as a commitment: its wording, the priced total it applies to and the evaluated price it gives (when it is
    a plain percentage). None when no discount is offered."""
    if not discount or re.fullmatch(r'\s*(none|nil|n/?a|no|0\s*%?|no discount\.?)\s*\.?\s*',str(discount),re.I): return None
    t=money(total) if total not in (None,'') else None
    m=re.search(r'(\d+(?:\.\d+)?)\s*%',str(discount))
    evaluated=(t*(Decimal(100)-Decimal(m.group(1)))/Decimal(100)).quantize(Decimal('0.01')) if (t is not None and m) else None
    b=dict(discount=str(discount).strip(),total=t,evaluated=evaluated,percent=m.group(1) if m else None)
    b['digest']=digest({k:str(v) for k,v in b.items()})
    return b


def confirm_discount(jid,org,actor,note):
    if not actor or not (note or '').strip(): raise ValueError('A signed-in person and a note are required')
    data,_=examine(jid,org)
    with session_scope() as s:
        j,c,t=owned(s,jid,org)
        disc=None
        for f in prep.job_forms(s,j):
            for fld in f.fields:
                if fld.field_key=='discounts':
                    a=s.query(Answer).filter_by(job_id=jid,field_id=fld.id).order_by(Answer.id.desc()).first()
                    if a and a.value not in (None,''): disc=str(a.value)
        b=discount_basis(disc,(data.get('pricing') or {}).get('total'))
        if not b: raise ValueError('No discount is offered on the Form of Tender')
        s.add(CommercialConfirmation(job_id=jid,org_id=org,kind='discount',basis={k:str(v) if isinstance(v,Decimal) else v for k,v in b.items()},
                                     actor=actor[:300],note=note.strip()[:2000]))
        return b


def evidence_checks(s,j,org,assessment,issue,cache):
    """The Evidence Manager's conclusions, consumed — not re-decided. Established / verified requirements pass without a
    click; their exact original pages are captured through the strict byte check. Failed or unknown substantive checks
    and evidence gaps are exceptions (blocking when the requirement is mandatory)."""
    items=[]; register=[]
    for r in assessment.get('rows',[]):
        key=r['key']; label=r['label']; status=r['status']; comps=r.get('components',[]); mandatory=r.get('stage')=='mandatory'
        register.append(dict(key=key,label=label,status=status,text=r.get('text',''),page=r.get('page'),workflow=r.get('workflow'),
                             stage=r.get('stage'),category=r.get('category'),compliance=r.get('compliance'),level=r.get('level'),
                             checks=r.get('checks',[]),note=r.get('note',''),technical_complete=r.get('technical_complete')))
        if status in ('routed','not_applicable'): continue
        if r.get('stale'): issue('evidence','blocking' if mandatory else 'exception',key,f'{label}: {r["stale"]}')
        if r.get('compliance')=='not_met':
            if mandatory: issue('qualification','blocking',key,f'{label}: a mandatory requirement the checks show is not met — accepting it does not make the tender responsive')
            else: issue('qualification','exception',key,f'{label}: accepted by a person although the checks show it is not met — a recorded risk')
        elif status not in ei.SATISFIED:
            issue('evidence' if status not in ('not_met','not_established') else 'qualification',
                  'blocking' if mandatory else 'exception',key,f'{label}: {status.replace("_"," ")} — {(r.get("note") or "")[:300]}')
        for c in comps:
            u=c.get('best') or {}
            if c.get('status') not in ei.SATISFIED:
                # the draft still shows where this requirement stands: the best pages on record (marked, never in an
                # execution copy), or a page saying what is to be inserted
                if status in ('routed','not_applicable') or c.get('status') in ('not_applicable','routed'): continue
                why=(c.get('note') or c.get('status') or '').replace('_',' ')[:300]
                if u.get('document_id') and u.get('page_from'):
                    try:
                        d,raw=strict_pdf(s,j,u['document_id'],u.get('page_from'),u.get('page_to'),u.get('source_sha256'),cache=cache)
                        items.append(dict(requirement=label,requirement_key=key,stage=r.get('stage'),document_id=d.id,filename=d.filename,sha256=d.sha256,
                                          pages=[u['page_from'],u['page_to']],unit_key=u.get('unit_key'),unit_revision=u.get('revision'),
                                          status=c['status'],holding=u.get('holding'),entity=u.get('entity_name'),draft_only=why,
                                          method='best available — not yet acceptable'))
                        continue
                    except ValueError: pass
                from .evidence import TYPES as _DT
                names=[(_DT.get(x) or (x.replace('_',' '),))[0] for x in c.get('types') or []]
                what=' or '.join(names) or 'document'
                if c.get('entity') and str(c['entity']) not in what: what=f"{what} — {c['entity']}"
                items.append(dict(requirement=label,requirement_key=key,stage=r.get('stage'),missing=what,
                                  draft_only=why,status=c.get('status')))
                continue
            if u.get('holding')!='original' or not u.get('document_id'): continue
            try:
                if u.get('historical') or u.get('duplicate_of'): raise ValueError('historical or duplicate evidence selected')
                if u.get('stale_confirmation'): raise ValueError(u['stale_confirmation'])
                d,raw=strict_pdf(s,j,u['document_id'],u.get('page_from'),u.get('page_to'),u.get('source_sha256'),cache=cache)
                items.append(dict(requirement=label,requirement_key=key,stage=r.get('stage'),document_id=d.id,filename=d.filename,sha256=d.sha256,
                                  pages=[u['page_from'],u['page_to']],unit_key=u.get('unit_key'),unit_revision=u.get('revision'),
                                  status=c['status'],holding='original',entity=u.get('entity_name'),
                                  method='confirmed by a person' if u.get('confirmed') else 'established automatically'))
            except ValueError as e: issue('attachment','blocking',key,f'{label}: {e}')
    return items,register


def instructions(s,t):
    """The tender's own submission instructions, read from its text (deterministic): serial page numbering, binding,
    copies, envelopes and separate technical/financial submissions. They set the composition defaults."""
    text=' '.join(re.sub(r'\s+',' ',p or '') for d in s.query(Document).filter_by(owner_type='tender',owner_id=t.id) for p in (d.pages or []))
    def find(rx):
        m=re.search(rx,text,re.I); return m.group(0)[:240] if m else None
    two=find(r'(separate(ly)?\s+sealed\s+envelopes?[^.]{0,120}(technical|financial))|(technical\s+(proposal|bid)[^.]{0,60}financial\s+(proposal|bid)[^.]{0,60}separate)')
    return dict(serialise=find(r'(serial(i[sz]e|ly)[^.]{0,120}pages)|(pages?[^.]{0,60}serially\s+numbered)|(paginat[^.]{0,80})'),
                binding=find(r'(tape|permanently|spiral|ring)\s*[- ]?bound[^.]{0,160}'),
                soft_copy=find(r'soft\s+copy[^.]{0,160}'),
                envelopes=find(r'single\s+sealed\s+envelope[^.]{0,160}') or two,
                two_envelope=bool(two))


def examine(jid,org,*,include_bytes=False):
    findings=[]; seen=set(); cache={}; forms=[]; blobs={}; technical=None; pricing=None
    # the form register runs in its own transaction before the examination reads anything (tenders read before 1.9 too)
    from .form_register import apply as register_forms
    with session_scope() as s0:
        _j,_c,_t=owned(s0,jid,org); _tid=_t.id
    if _tid: register_forms(_tid)
    def issue(domain,severity,key,message):
        k=(domain,severity,str(key),str(message))
        if k not in seen:
            seen.add(k); findings.append(dict(domain=domain,severity=severity,key=str(key),message=str(message)))
    with session_scope() as s:
        j,c,t=owned(s,jid,org); before=source_state(s,j,c,t); res=prep.latest_responses(s,jid); tf=prep.tender_facts(s,t.id)
        if j.company_master_version!=c.master_version or j.tender_version!=t.version: issue('masters','blocking','snapshot','Preparation snapshot differs from current master; refresh before release')
        if j.mandate not in (None,'complete'): issue('scope','exception','mandate',f'Workspace mandate is "{j.mandate}", not complete tender preparation')
        if any(x.kind!='submission_compile' and x.status in ('pending','running') for x in s.query(Task).filter_by(job_id=jid).all()): issue('workspace','blocking','tasks','Preparation jobs are still running')
        ans={}; duplicates=Counter(); eq_source={}; discount=None
        for a in s.query(Answer).filter_by(job_id=jid).order_by(Answer.id): ans[a.field_id]=a; duplicates[a.field_id]+=1
        for f in prep.job_forms(s,j).order_by(Form.document_id,Form.page_start,Form.id):
            applicable=prep.form_applicable(f,res)
            if applicable is False: continue
            if applicable is None: issue('forms','exception',f.id,f'{f.code}: applicability undecided')
            forms.append(dict(id=f.id,code=f.code,title=f.title,document_id=f.document_id,pages=[f.page_start,f.page_end],representation='existing form renderer'))
            if not f.fields: issue('forms','blocking',f.id,f'{f.code}: no field register')
            if not f.blocks: issue('forms','exception',f.id,f'{f.code}: no prescribed form transcription; review source layout before release')
            try: strict_pdf(s,j,f.document_id,f.page_start,f.page_end,owner='tender',cache=cache)
            except ValueError as e: issue('forms','blocking',f.id,f'{f.code}: original source unavailable: {e}')
            for fld in f.fields:
                a=ans.get(fld.id); name=f'{f.code}: {fld.label}'
                if a and a.value not in (None,''):
                    if 'source of the equipment' in (fld.label or '').lower(): eq_source[f.code]=str(a.value)
                    if fld.field_key=='discounts': discount=str(a.value)
                if duplicates[fld.id]>1: issue('forms','blocking',fld.id,f'{name}: duplicate answers')
                if not a:
                    if fld.required: issue('forms','blocking',fld.id,f'{name}: missing answer record')
                    continue
                if a.stale or a.verdict=='incorrect': issue('forms','blocking',fld.id,f'{name}: stale or rejected answer')
                if a.status=='reserved_for_signature': issue('execution','action',fld.id,f'{name}: authorised signature/seal required'); continue
                if a.status=='not_applicable':
                    if not a.reason and not fld.na_reason: issue('forms','exception',fld.id,f'{name}: N/A lacks a reason')
                    continue
                if a.status=='proposed': issue('forms','exception',fld.id,f'{name}: outstanding proposed commitment')
                elif fld.required and (a.status not in ('approved','populated') or a.value in (None,'',[],{})): issue('forms','blocking',fld.id,f'{name}: {a.status}')
                if a.status in ('approved','populated') and fld.source_class=='authorisation' and not any(str(x).startswith('response:') for x in a.source_refs or []): issue('execution','exception',fld.id,f'{name}: authorisation source not established')
                if a.status in ('approved','populated') and not a.source_refs and not a.customer_edited and not (fld.source_class=='derived' and a.derivation): issue('forms','exception',fld.id,f'{name}: no traceable source')
                for ref in a.source_refs or []:
                    m=re.fullmatch(r'(fact|tender_fact|response):(\d+)',str(ref))
                    if m:
                        kind,rid=m.group(1),int(m.group(2)); obj=s.get({'fact':CompanyFact,'tender_fact':TenderFact,'response':Response}[kind],rid)
                        valid=bool(obj and ((kind=='fact' and obj.company_id==j.company_id and obj.review_status not in ('quarantined','conflicting')) or (kind=='tender_fact' and obj.tender_id==j.tender_id) or (kind=='response' and obj.job_id==j.id)))
                        if not valid: issue('forms','blocking',fld.id,f'{name}: source reference invalid or outside workspace')
                        elif kind=='response' and res.get(obj.question_key) and res[obj.question_key].id!=obj.id: issue('forms','blocking',fld.id,f'{name}: source response has been revised')
                    elif re.fullmatch(r'doc:\d+:p\d+',str(ref)):
                        _,did,pnum=str(ref).split(':'); d=s.get(Document,int(did))
                        try:
                            if not d or d.owner_type not in ('tender','company'): raise ValueError('Invalid referenced source')
                            strict_pdf(s,j,int(did),int(pnum[1:]),int(pnum[1:]),owner=d.owner_type,cache=cache)
                        except ValueError as e: issue('forms','blocking',fld.id,f'{name}: {e}')
                for trace in a.trace or []:
                    if trace.get('step')=='financial_examiner' and (trace.get('note') or trace.get('reason')): issue('financial','exception','statements',str(trace.get('note') or trace.get('reason')))
        if not forms: issue('forms','exception','empty','No bidder forms prepared for this tender yet')
        try: assessment=ei.assess(jid,org)
        except Exception as e:
            assessment={'rows':[],'check':{},'closing':None}; issue('evidence','blocking','assessment','Evidence assessment unavailable: '+type(e).__name__)
        check=assessment.get('check',{})
        if not assessment.get('rows'): issue('requirements','blocking','register','Requirement register empty: the tender has not been read')
        elif check.get('numbering_gaps') or check.get('summary_items_not_in_checklist'):
            gaps=', '.join(map(str,check.get('numbering_gaps') or []))[:200]; extra='; '.join(map(str,check.get('summary_items_not_in_checklist') or []))[:300]
            issue('requirements','exception','register','Requirement register may be incomplete'+(f' — numbering gaps: {gaps}' if gaps else '')+(f' — in the tender summary but not the checklist: {extra}' if extra else ''))
        items,register=evidence_checks(s,j,org,assessment,issue,cache)
        # 1.9.0: the tender's own contradictions are never silently resolved (Tender Clarifications Register)
        from . import clarifications as clar
        for cq in clar.for_tender(s,t.id):
            if cq['open']:
                issue('clarifications','blocking' if cq['severity']=='critical' else 'exception',cq['key'],
                      f'Tender clarification open - the tender\'s statements conflict: {cq["title"]} (pages {", ".join(str(x["page"]) for x in cq["statements"])}) — {cq["safe"]}')
        # Read routed obligations; routing is not satisfaction.
        routed={r.get('workflow') for r in register if r['status']=='routed'}
        run=qs.latest_run(s,jid,completed=True); approved=qs.approved_run(s,jid)
        boq_required=bool(run or 'pricing' in routed or any(x.get('section_type')=='boq' for x in (t.sections or [])) or any(f.routed_to=='qs' for f in prep.job_forms(s,j,status=None)))
        if boq_required:
            if not run or not approved or run.id!=approved.id: issue('pricing','blocking','approval','Latest completed BoQ has not been approved')
            if run and run.service_id:
                try:
                    d=s.get(Document,run.document_id)
                    strict_pdf(s,j,run.document_id,1,1,owner='tender',cache=cache)
                    lines=qs.items(run.service_id); pdf,_=qs.file_stream(run.service_id,'boq_pages.pdf'); xlsx,_=qs.file_stream(run.service_id,'priced_boq.xlsx')
                    with fitz.open(stream=pdf,filetype='pdf') as qpdf:
                        if qpdf.needs_pass or not len(qpdf): raise ValueError('Invalid QS PDF')
                    if not zipfile.is_zipfile(io.BytesIO(xlsx)): raise ValueError('Invalid QS workbook')
                    pricing=dict(run_id=run.id,total=str(run.total),approved=bool(approved and approved.id==run.id),pdf_sha=sha(pdf),xlsx_sha=sha(xlsx),lines_digest=digest(lines),document_id=d.id,source_sha=d.sha256,summary=dict(run.summary or {}))
                    blobs['pricing_lines']=lines
                    for finding in (pricing['summary'].get('reconciliation') or {}).get('findings') or []:
                        if finding.get('severity') in ('critical','blocking'):
                            issue('pricing','blocking',finding.get('code','reconciliation'),finding.get('detail','Commercial reconciliation failed'))
                    blobs['pricing_pdf']=pdf; blobs['pricing_xlsx']=xlsx
                    if not lines or any(x.get('status')=='none' for x in lines): issue('pricing','blocking','lines','BoQ has missing rates or no lines')
                    price=res.get('tender_price')
                    if not price or money(price.value)!=money(run.total) or money(run.total) is None: issue('pricing','blocking','total','Tender Response Master price differs from the approved QS total')
                    # Reconcile every numeric tender price field that is bound to the same decision.
                    for f in prep.job_forms(s,j):
                        for fld in f.fields:
                            if fld.decision_key=='tender_price':
                                a=ans.get(fld.id)
                                if a and a.status in ('approved','populated'):
                                    if re.search(r'\bwords\b',fld.label,re.I):
                                        expected=prep.amount_in_words(qs.format_kes(run.total)) if run.total is not None else None
                                        if not expected or re.sub(r'\W','',str(a.value).lower())!=re.sub(r'\W','',expected.lower()): issue('pricing','blocking',fld.id,'Form of Tender amount in words differs from QS')
                                    elif money(a.value)!=money(run.total): issue('pricing','blocking',fld.id,'Form of Tender numeric amount differs from QS')
                except Exception as e: issue('pricing','blocking','artifact','QS source/export unavailable or invalid: '+type(e).__name__)
        tech_rows=[r for r in register if r.get('workflow')=='technical']
        has_tech=s.query(ts.TechnicalRevision).filter_by(job_id=jid).first() is not None
        if tech_rows or 'technical' in routed or has_tech:
            try:
                st=ts.state(jid,org)
                technical=dict(revision=st['revision'],approval=st['approval'],model=st['model'],result=st['result'],context=st['context'])
                if not st['revision']: issue('technical','blocking','missing','Technical proposal not drafted yet (Technical proposal tab)')
                else:
                    blocking=[f for f in st['result']['findings'] if f['severity']=='blocking']
                    gaps=[f for f in st['result']['findings'] if f['code'] in ('requirement_gap','document_gap')]
                    if blocking: issue('technical','blocking','programme',f'Technical proposal: {len(blocking)} blocking finding(s), e.g. {blocking[0]["message"]}')
                    if gaps: issue('technical','exception','completeness',f'Technical proposal: {len(gaps)} tender technical requirement(s) not addressed')
                    # 2.0: coherence - what the proposal's own documents, durations, sequence and resources disagree on
                    stale=[f_.get('ref') for f_ in st['result']['findings'] if f_['code']=='document_stale']
                    if stale: issue('technical','exception','coherence-document_stale',f"Technical proposal: {len(stale)} document(s) written for an earlier programme ({', '.join(map(str,stale[:8]))}) - regenerate or edit them so their durations and sequence match the programme")
                    for f_ in st['result']['findings']:
                        if f_['code'] in ('document_duration','resource_inconsistent','duplicate_listing','curing_unstated','equipment_unallocated'):
                            issue('technical','exception',f"coherence-{f_['code']}-{f_.get('ref') or ''}",'Technical proposal: '+f_['message'][:300])
                        elif f_['code'] in ('sequence_split','duration_compression'):
                            issue('technical','action',f"coherence-{f_['code']}-{f_.get('ref') or ''}",'Technical proposal (corrected, to authorise): '+f_['message'][:300])
                    if st['approval']!='approved': issue('technical','action','approval','Approve the technical proposal (one approval authorises its assumptions and commitments)')
                    # one tender, one story: an equipment form must agree with the commitments the technical proposal makes
                    def slug(x): return re.sub(r'[^a-z0-9]+','',str(x).lower())
                    for p in (st['model'] or {}).get('proposed_resources') or []:
                        if not str(p.get('id','')).startswith('proposed:hire-'): continue
                        item=slug(str(p['id'])[len('proposed:hire-'):])
                        for code,val in eq_source.items():
                            if '#' in code and slug(code.split('#',1)[1])==item and not re.search(r'hire|rent|leas',val,re.I):
                                issue('forms','exception',code,f"{code}: the form says the source is '{val}', but the approved technical proposal commits to hiring "
                                      f"{p.get('quantity')} ({p.get('basis','')}) — state the hired units and their agreements on the form")
            except Exception as e: issue('technical','blocking','adapter','Technical proposal unavailable: '+str(e)[:200])
        commercial=discount_basis(discount,(pricing or {}).get('total'))
        if commercial:
            ok=s.query(CommercialConfirmation).filter_by(job_id=jid,kind='discount').order_by(CommercialConfirmation.id.desc()).first()
            if not ok or ok.basis.get('digest')!=commercial['digest']:
                ev=f"; evaluated price KES {commercial['evaluated']:,.2f} on the priced total KES {commercial['total']:,.2f}" if commercial.get('evaluated') is not None else ''
                issue('pricing','exception','discount',f"Form of Tender offers a discount ('{discount}'){ev} — a commercial commitment: confirm it in Submission Studio")
        instr=instructions(s,t)
        security_required='security' in routed or str(tf.get('tender_security_required').value if tf.get('tender_security_required') else '').strip().lower() in ('yes','true','required')
        route=res.get('tender_security_route'); security=None
        if security_required:
            if route and route.value=='declaration' and any('securing_declaration' in (f.family or '') or f.applicability=='if_security_declaration' for f in prep.job_forms(s,j)):
                # Forms examiner handles signature; entitlement still needs tender-specific route validation.
                issue('security','exception','declaration','Confirm the tender permits the declaration route')
            else:
                amount=tf['tender_security_amount'].value if 'tender_security_amount' in tf else None
                security=dict(required=True,amount=amount,validity=tf['tender_security_validity_days'].value if 'tender_security_validity_days' in tf else None,
                              source='external provider (handoff)',document=None)
                from . import clarifications as clar_
                conflict=next((x for x in clar_.for_tender(s,t.id) if x.get('kind')=='security_amount' and x.get('open')),None)
                if conflict:  # 2.0: the tender states two amounts - none is printed as the tender security until it is clarified
                    security.update(amount=None,amount_conflict=conflict.get('title') or 'The tender states more than one security amount')
                gd=s.query(Document).filter_by(owner_type='tender',owner_id=t.id,doc_type='tender_security').order_by(Document.id.desc()).first()
                if gd:
                    try:
                        _,raw=strict_pdf(s,j,gd.id,1,max(1,gd.page_count or 1),owner='tender',cache=cache)
                        with fitz.open(stream=raw,filetype='pdf') as g: n=len(g)
                        security.update(document=gd.id,filename=gd.filename,sha256=gd.sha256,pages=n)
                        if include_bytes: blobs['security']=raw
                    except ValueError as e: issue('security','blocking','guarantee',f'Tender security: the uploaded guarantee cannot be used ({e})')
                if not security['document']:
                  issue('security','blocking','guarantee','Tender security: request the guarantee from your bank or insurer (or through AutoBonds as an external provider) and upload the issued guarantee; a reference alone is not a guarantee')
        from . import execution as xe
        execution_reqs=xe.examiner_findings(s,j,t,issue)
        if 'submission' in routed: issue('submission','action','physical','Follow tender-specific binding, packaging and delivery instructions')
        for r in register:
            if r['status']=='routed' and r.get('workflow') not in ('forms','pricing','technical','security','submission'): issue('requirements','exception',r['key'],f'{r["label"]}: routed requirement not handled')
        if not tf.get('submission_method'): issue('submission','action','instructions','Confirm delivery, volume order, signing and packaging against original tender in consolidated review')
        # Source integrity check for selected pages even if no human review was needed.
        for item in items:
            if include_bytes and item.get('document_id'): blobs[f'doc:{item["document_id"]}']=cache[item['document_id']]
        # Re-read with a fresh session; SQLAlchemy's identity map must not hide concurrent edits.
        with session_scope() as fresh:
            j2,c2,t2=owned(fresh,jid,org); after=source_state(fresh,j2,c2,t2)
        if before!=after: issue('workspace','blocking','changed','Source data changed during examination; retry')
        data=dict(job_id=jid,company=c.name,tender=t.title,reference=t.reference,closing=iso(assessment.get('closing')),source_state=after,
                  forms=forms,evidence=items,requirements=register,register_check=check,pricing=pricing,technical=technical,security=security,
                  submission_method=tf['submission_method'].value if 'submission_method' in tf else None,instructions=instr,execution=execution_reqs,findings=findings)
        data['fingerprint']=digest(data)
        data['can_prepare_execution']=not any(f['severity'] in ('blocking','exception') for f in findings)
        return data,blobs

# ----- Render only from examiner's captured sources --------------------------------
from docx import Document as Docx
from docx.shared import Pt, Cm, Inches
from .config import settings


def default_options(data=None):
    """Defaults from the tender's own instructions: serial numbering on every page (visible) when the tender asks for it;
    a separate volume for the financial proposal when it asks for separate envelopes."""
    ins=(data or {}).get('instructions') or {}
    return options('forest',None,['pricing'] if ins.get('two_envelope') else [],True,True,'margin' if ins.get('serialise') else 'labels','register')


def enforce(opt,data):
    """Mandatory submission instructions from the tender override design preferences; the design stays the user's.
    Returns (options, the constraints applied)."""
    ins=(data or {}).get('instructions') or {}; opt=dict(opt); applied=[]
    if ins.get('serialise') and opt.get('numbering')!='margin':
        opt['numbering']='margin'; applied.append('Visible serial numbering on every page (the tender requires it)')
    if ins.get('two_envelope'):
        order=[k for k in opt['order'] if k!='pricing']+['pricing']
        breaks=list(dict.fromkeys([b for b in opt.get('breaks') or [] if b!=order[0]]+['pricing']))
        if order!=opt['order'] or breaks!=opt.get('breaks'):
            applied.append('Financial proposal in its own volume, after everything else (separate envelopes)')
        opt['order'],opt['breaks']=order,breaks
    return opt,applied


def options(theme='forest',order=None,breaks=None,cover=True,dividers=True,numbering='labels',arrangement='register'):
    order=normalize_order(order)
    if arrangement not in ('register','by_kind'): raise ValueError('Unknown arrangement')
    if theme not in THEMES: raise ValueError('Unknown document theme')
    if not isinstance(breaks or [],list) or any(x not in KINDS or x==order[0] for x in breaks or []): raise ValueError('Invalid volume split')
    if numbering not in ('labels','margin'): raise ValueError('Unknown numbering mode')
    return dict(theme=theme,order=order,breaks=list(dict.fromkeys(breaks or [])),cover=bool(cover),dividers=bool(dividers),numbering=numbering,
                arrangement=arrangement)


def render_inputs(jid,org,data):
    """Reuse the accepted compiler/renderer; no new field mapping or facts."""
    inputs=[]
    with session_scope() as s:
        j,c,t=owned(s,jid,org)
        if source_state(s,j,c,t)!=data['source_state']: raise ValueError('Source changed before rendering')
        answers={a.field_id:a for a in s.query(Answer).filter_by(job_id=jid).order_by(Answer.id)}
        lh=exports._letterhead(s,j)
        for row in data['forms']:
            form=s.get(Form,row['id']); fields=list(form.fields)
            renderer=exports.Renderer('clean')
            if form.blocks: renderer.render_form(form,{f.field_key:f for f in fields},answers,lh)
            elif fields: renderer.render_field_list(form,fields,answers)
            else:
                # 2.0: a prescribed form Studio has not transcribed is placed as the tender prints it (its own pages), never
                # as an 'unavailable' stub; transcribing it is Studio's action, not the contractor's
                from .external_text import form_title
                orig=_original_form_pages(s,form)
                inputs.append(dict(kind='forms',title=form_title(form.code,form.title,form.instance_label),key=f'form-{form.id}',
                                   source=dict(row,untranscribed=True),**({'pdf':orig} if orig else {'docx':_form_text_docx(s,form)})))
                continue
            from .external_text import form_title
            inputs.append(dict(kind='forms',title=form_title(form.code,form.title,form.instance_label),key=f'form-{form.id}',docx=renderer.bytes(),source=row))
    return inputs


def _original_form_pages(s,form):
    """The form's own pages from the tender PDF, when the file is readable; None otherwise."""
    d=s.get(Document,form.document_id) if form.document_id else None
    if not d or not d.path or not form.page_start: return None
    try:
        raw=Path(d.path).read_bytes()
        return extract_pages(raw,list(range(form.page_start,(form.page_end or form.page_start)+1)))
    except Exception: return None


def _form_text_docx(s,form):
    """The form reconstructed from the tender's own text (no PDF available): heading and every printed line, with
    blank answer lines kept, so nothing the tender asks is lost."""
    from docx import Document as Docx_
    d=s.get(Document,form.document_id) if form.document_id else None
    pages=(d.pages or [])[(form.page_start or 1)-1:(form.page_end or form.page_start or 1)] if d else []
    doc=Docx_(); doc.add_heading(form.title or form.code,level=1)
    for t in pages:
        for ln in [re.sub(r'\s+',' ',x).strip() for x in (t or '').splitlines()]:
            if ln and not re.fullmatch(r'\d{1,3}',ln): doc.add_paragraph(ln+(' ______________________' if ln.endswith(':') else ''))
    if not pages: doc.add_paragraph('The form as printed in the tender document, pages %s–%s.'%(form.page_start,form.page_end))
    b=io.BytesIO(); doc.save(b); return b.getvalue()


def cv_inputs(jid,org,data):
    """I03: one CV per person named for a required role - the standard CV from the person's own record (cv.render),
    keyed cv-<role> so the planned 'CV - role' output binds to it and the register places it after that role's PER-2.
    A role with no named person, or a name that matches no person of THIS company, produces nothing (the plan keeps
    it as a customer item): no CV is ever borrowed from another company's people."""
    from . import cv as cvmod
    from .binding import _name_tokens
    out=[]
    with session_scope() as s:
        j,c,t=owned(s,jid,org); res=prep.latest_responses(s,jid)
        people=[p for p in cvmod.people(s,c.id) if not p['corporate_only'] or p['technical']]
        cid=c.id
    by_role={}
    for r in data.get('requirements') or []:
        if r.get('category')=='personnel' or (r.get('label') or '').startswith('Personnel'):
            slug=(r.get('role_key') or '').split(':',1)[1] if r.get('role_key') else None
            role=r.get('subject') or (slug.replace('_',' ').title() if slug else None)
            if not role and ':' in (r.get('text') or ''):  # 'Project Manager: degree and 10 years' (as the plan reads it)
                role=r['text'].split(':',1)[0].strip()
            if role: by_role.setdefault(slug or prep._role_slug(role),(role,[]))[1].append(r['key'])
    done=set()
    for slug,(role,keys) in by_role.items():
        resp=res.get(f'key_personnel:{slug}')
        name=str(resp.value).strip() if resp and resp.value else ''
        want=_name_tokens(name)
        if len(want)<2: continue
        match=[p for p in people if len(want&_name_tokens(p['name']))>=2]
        if len(match)!=1: continue  # ambiguous or not this company's person: never guessed
        p=match[0]
        try: pdf,_=cvmod.render(cid,p['id'],org)
        except LookupError: continue
        # inside the tender the page frame is the tender's: the CV's own running header and footer are dropped, so
        # nothing is printed twice or shrunk below readable size
        with fitz.open(stream=pdf,filetype='pdf') as src, fitz.open() as body:
            for i in range(len(src)):
                pg=body.new_page(width=595,height=740); pg.show_pdf_page(pg.rect,src,i,clip=fitz.Rect(0,62,595,802))
            pdf=body.tobytes(garbage=3,deflate=True)
        out.append(dict(kind='forms',title=f'Curriculum vitae — {p["name"]} ({role})',key=f'cv-{slug}',pdf=pdf,
                        source={'id':f'cv-{slug}','producer':'cv','entity_id':p['id'],'company_id':cid,'role':role,'requirement_keys':list(keys)}))
        done.add(slug)
    return out

def specialist_inputs(jid,org,data):
    """I04: the specialist documents placed in the tender (technical section, by applicability) and the specialist files
    kept beside it. Placed: the programme bar chart, the long-lead procurement schedule and the equipment deployment
    schedule, when the tender is a works contract with a programme. Editable only (E1): the grand summary (the volume
    carries the one core grand-summary page) and the resource register (the engine's Resources document is placed).
    Internal (review/): the commercial and delivery risk register, the FIN data with every reason, the commercial
    reconciliation (E2). Nothing here is a prescribed form: the FIN forms are bound through the form engine (I01)."""
    place,files=[],{}
    try:
        from . import specialist_docs as sdoc, technical_scope as tsc, technical_studio as ts_
        content=sdoc.data(jid,org)
        with session_scope() as s:
            row=ts_.latest(s,jid)
        works=bool((data.get('technical') or {}).get('revision')) and content.get('procurement',{}).get('applicable',False)
        gantt=tsc.gantt_pdf(row.result if row else None,f"Work programme — revision {row.revision}" if row else "Work programme") if works else None
        if gantt:
            place.append(dict(kind='technical',title='Programme bar chart',key='technical-gantt',pdf=gantt,
                              source={'technical_revision':row.revision,'producer':'specialist'}))
        # CI10: the project organogram (Technical Agent deliverable): the tender's required positions with the people
        # committed to them, drawn from the current commitments at compile time. The company's own organogram stays a
        # separate company document (its original is evidence, never replaced or re-stamped).
        try:
            from . import organogram as og
            with session_scope() as s:
                tree=og.project(s,s.get(Job,jid))
            if tree['positions']:
                place.append(dict(kind='technical',title='Project organogram',key='technical-organogram',pdf=og.pdf(tree),
                                  source={'producer':'technical','organogram':og.fingerprint(tree),'positions':tree['positions'],
                                          'confirmed':tree['confirmed'],'provisional':tree['provisional'],'vacant':tree['vacant']}))
                files['editable/project-organogram.svg']=og.render(tree).encode()
        except Exception as e:  # noqa: BLE001
            files['review/organogram-error.txt']=f'Project organogram unavailable: {e}'.encode()
        for key,title in (('procurement','Procurement schedule — long-lead items'),('equipment-deployment','Equipment deployment schedule')):
            c=content.get(key)
            if works and c and (c.get('items')):
                place.append(dict(kind='technical',title=title,key=f'specialist-{key}',docx=sdoc.docx(key,c,'clean'),source={'producer':'specialist'}))
        for key in ('grand-summary','resources'):
            if key in content: files[f'editable/specialist-{key}.docx']=sdoc.docx(key,content[key],'clean')
        for key in ('risk-register','fin-3.1','fin-3.2'):
            if key in content: files[f'review/specialist-{key}-review.docx']=sdoc.docx(key,content[key],'review')
        pricing=data.get('pricing') or {}
        files['review/commercial-reconciliation.json']=json.dumps(dict(
            run_id=pricing.get('run_id'),approved=pricing.get('approved'),
            reconciliation=(pricing.get('summary') or {}).get('reconciliation'),
            grand_summary=content.get('grand-summary')),indent=2,ensure_ascii=False,default=str).encode()
    except Exception as e:  # noqa: BLE001  (a specialist failure never stops the draft; it is recorded)
        files['review/specialist-error.txt']=f'Specialist documents unavailable: {e}'.encode()
    return place,files


def _organisation_doc(doc,ctx):
    """Project organisation from the canonical team: one row per position the tender requires, with the person named for
    it (or 'to be named'); None when the tender names no positions."""
    roles=[]
    for r in ctx.get('requirements') or []:
        lab=r.get('label') or ''
        if lab.startswith('Personnel'):
            role=lab.split('·',1)[1].strip() if '·' in lab else (r.get('text') or '').split(':',1)[0].strip()
            if role and role not in roles: roles.append(role)
    if not roles: return None
    named={}
    for p in ctx.get('resources') or []:
        if p.get('kind')=='person' and p.get('selected'):
            named[re.sub(r'[^a-z]','',p['selected'].replace('chosen as','').lower())]=p['name']
    d=doc('Project organisation and key personnel')
    d.add_paragraph('The works will be directed through the key positions the tender requires. Each position is filled by the person '
                    'named for it in this tender (with that person\'s PER-2 and CV); a position not yet named is shown as such. '
                    'No other person is presented as part of the tender team.')
    t=d.add_table(rows=1,cols=3); t.style='Light Grid Accent 1'
    for c_,lab in zip(t.rows[0].cells,['Position required by the tender','Proposed person','Basis']): c_.text=lab
    for role in roles:
        who=named.get(re.sub(r'[^a-z]','',role.lower()))
        for c_,v in zip(t.add_row().cells,[role,who or 'To be named',"Named for this position" if who else 'Awaiting the company\'s nomination']): c_.text=v
    d.add_heading('Reporting lines',1)
    lead=roles[0]
    d.add_paragraph(f"The {lead} leads the site team and reports to the company's management; "
                    + ("the other key personnel report to the "+lead+" for their disciplines." if len(roles)>1 else "")
                    )
    return d


def technical_inputs(technical):
    """The technical proposal as editable Word documents (rendered to PDF with the rest): method statements by work
    package, the programme with how each duration was set, resources, and each written section."""
    if not technical or not technical.get('revision'): return []
    model=technical['model']; result=technical['result']; ctx=technical['context']
    from .technical import DOCUMENTS
    def doc(title):
        from docx.shared import RGBColor
        d=Docx(); d.styles['Normal'].font.name='Arial'; d.styles['Normal'].font.size=Pt(10.5)
        d.styles['Normal'].paragraph_format.space_after=Pt(6); d.styles['Normal'].paragraph_format.line_spacing=1.15
        for name,size in (('Title',22),('Heading 1',14),('Heading 2',12)):
            st_=d.styles[name]; st_.font.name='Arial'; st_.font.size=Pt(size); st_.font.bold=True; st_.font.color.rgb=RGBColor(0x15,0x3D,0x32)
        for sec in d.sections: sec.left_margin=sec.right_margin=Cm(2.2); sec.top_margin=sec.bottom_margin=Cm(2.2)
        d.add_heading(title,0); return d
    # 2.0: Studio's internal identifiers never reach the tender - people and requirements by name
    from .external_text import clean_docx
    names={r['id']:r['name'] for r in ctx.get('resources',[]) if r.get('id')}
    reqs={r['id']:(r.get('label') or '').split('·')[-1].strip() or r.get('label') for r in ctx.get('requirements',[]) if r.get('id')}
    def save(d,k,title):
        b=io.BytesIO(); d.save(b); return dict(kind='technical',title=title,key=f'technical-{k}',docx=clean_docx(b.getvalue(),names,reqs),source={'technical_revision':technical.get('revision'),'approval':technical.get('approval')})
    out=[]
    # 2.0 WS5: the project organisation is bound to the canonical team - the positions the tender requires and the people
    # the company named for them - never to whoever the narrative happened to mention (directors, secretaries)
    org=_organisation_doc(doc,ctx)
    if org is not None: out.append(save(org,'organisation','Project organisation and key personnel'))
    for k in ('methodology','mobilisation') if org is not None else ('methodology','mobilisation','organisation'):
        if (model.get('documents') or {}).get(k):
            d=doc(DOCUMENTS[k])
            for para in model['documents'][k].split('\n'):
                if para.strip(): d.add_paragraph(para.strip())
            out.append(save(d,k,DOCUMENTS[k]))
    d=doc('Method statements by work package')
    for a in model.get('activities') or []:
        d.add_heading(f"{a['id']} {a.get('title','')}",1)
        if a.get('qty'): d.add_paragraph(f"Quantity: {a['qty']:,.0f} {a.get('unit') or ''} · {len(a.get('boq_ids') or [])} bill items",style=None)
        for para in str(a.get('methodology') or '').split('\n'):
            if para.strip(): d.add_paragraph(para.strip())
    out.append(save(d,'method-statements','Method statements by work package'))
    if result.get('schedule'):
        d=doc('Work programme')
        c=result.get('contract') or {}
        d.add_paragraph(f"Programme: {result.get('working_days')} working days. Time for completion: {c.get('period') or 'not stated'} ({c.get('basis') or ''}).")
        table=d.add_table(rows=1,cols=7); table.style='Light Grid Accent 1'; table.autofit=False
        widths=[Inches(w) for w in (0.55,2.75,0.7,0.7,0.45,0.45,0.9)]
        for cell,label in zip(table.rows[0].cells,['No.','Work package','Start','Finish','Days','Float','Basis']): cell.text=label
        for x in result['schedule']:
            basis=('calculated' if x.get('duration_basis','').startswith(('cost','milestone','spans')) else
                   'agent' if 'Agent' in x.get('duration_basis','') else 'set')+(' · critical' if x.get('critical') else '')
            vals=[x['id'],x['title'],x.get('start') or f"day {x['early_start']+1}",x.get('finish') or f"day {x['early_finish']}",x['duration'],
                  x['float'],basis]
            for cell,v in zip(table.add_row().cells,vals): cell.text=str(v)
        for col,w in zip(table.columns,widths): col.width=w
        for row in table.rows:
            for cell,w in zip(row.cells,widths):
                cell.width=w
                for par in cell.paragraphs:
                    for run in par.runs: run.font.size=Pt(8.5)
        out.append(save(d,'programme','Work programme'))
    names={r['id']:r['name'] for r in ctx.get('resources',[])}|{p['id']:p['name'] for p in model.get('proposed_resources') or []}
    alloc=[(a,x) for a in model.get('activities') or [] for x in a.get('allocations') or []]
    people=[r for r in ctx.get('resources',[]) if r['kind']=='person' and r.get('selected')]
    if alloc or people or model.get('proposed_resources'):
        d=doc('Resources')
        if people:
            d.add_heading('Key personnel',1)
            for r in people: d.add_paragraph(f"{r['name']} — {r['selected']}")
        if alloc:
            d.add_heading('Equipment by work package',1)
            table=d.add_table(rows=1,cols=3); table.style='Light Grid Accent 1'
            for cell,label in zip(table.rows[0].cells,['Work package','Equipment','Quantity']): cell.text=label
            for a,x in alloc:
                for cell,v in zip(table.add_row().cells,[a.get('title',''),names.get(x['resource_id'],x['resource_id']),x.get('quantity','')]): cell.text=str(v)
        if model.get('proposed_resources'):
            d.add_heading('Additional equipment to be hired',1)
            for p in model['proposed_resources']: d.add_paragraph(f"{p['name']}: {p.get('quantity','')} — {p.get('basis','')}")
        out.append(save(d,'resources','Resources'))
    for k,title in DOCUMENTS.items():
        if k in ('methodology','mobilisation','organisation','programme','resources'): continue
        v=(model.get('documents') or {}).get(k)
        if v and str(v).strip():
            d=doc(title)
            for para in str(v).split('\n'):
                if para.strip(): d.add_paragraph(para.strip())
            out.append(save(d,k,title))
    return out


def _content_key(docx):
    """Identity of a Word document by its content (every part's bytes), not its zip timestamps."""
    h=hashlib.sha256()
    with zipfile.ZipFile(io.BytesIO(docx)) as z:
        for n in sorted(z.namelist()):
            h.update(n.encode()); h.update(z.read(n))
    return h.hexdigest()


def _render_cache():
    from .config import settings
    p=Path(settings.storage_dir)/'render-cache'; p.mkdir(parents=True,exist_ok=True); return p


def convert_docx(inputs):
    """Batch convert actual renderer output, with isolated LO profile. No shell or arbitrary file names.
    2.0 selective regeneration: a document whose content is unchanged since an earlier composition reuses its rendering
    (keyed by content, so any change to the document renders it again); only changed documents are converted."""
    if not inputs: return
    cache=_render_cache(); todo=[]
    for item in inputs:
        try:
            item['_ck']=_content_key(item['docx']); hit=cache/f"{item['_ck']}.pdf"
            if hit.is_file():
                item['pdf']=hit.read_bytes(); item.setdefault('source',{})['render']='reused'; continue
        except Exception: item['_ck']=None  # noqa: BLE001
        todo.append(item)
    _convert(todo)
    for item in todo:
        item.setdefault('source',{})['render']='rendered'
        if item.get('_ck'):
            try: (cache/f"{item['_ck']}.pdf").write_bytes(item['pdf'])
            except OSError: pass
    for item in inputs: item.pop('_ck',None)


def _convert(inputs):
    if not inputs: return
    executable=shutil.which('libreoffice') or shutil.which('soffice')
    if not executable: raise RuntimeError('LibreOffice Writer is required for form PDF rendering; install the Docker build dependency')
    with tempfile.TemporaryDirectory(prefix='studio-compose-') as folder:
        root=Path(folder); out=root/'pdf'; out.mkdir(); paths=[]
        for i,item in enumerate(inputs):
            p=root/f'item-{i:04d}.docx'; p.write_bytes(item['docx']); paths.append(p)
        for start in range(0,len(paths),30):
            proc=subprocess.run([executable,f'-env:UserInstallation={(root/"profile").as_uri()}','--headless','--convert-to','pdf','--outdir',str(out),*[str(p) for p in paths[start:start+30]]],capture_output=True,timeout=360,check=False)
            if proc.returncode: raise RuntimeError('Document conversion failed: '+proc.stderr.decode(errors='replace')[-400:])
        for item,p in zip(inputs,paths):
            target=out/(p.stem+'.pdf')
            if not target.is_file(): raise RuntimeError(f'Renderer did not generate {item["title"]}')
            item['pdf']=target.read_bytes()
            with fitz.open(stream=item['pdf'],filetype='pdf') as pdf:
                if not len(pdf): raise RuntimeError('Empty rendered document')


def _runs(pages):
    runs=[]
    for p in sorted(pages):
        if not runs or runs[-1][-1]+1!=p: runs.append([])
        runs[-1].append(p)
    return runs


def _short(t,n=70):
    t=re.sub(r'\s+',' ',str(t or '')).strip()
    return t if len(t)<=n else t[:n].rsplit(' ',1)[0]+'…'


def _words(t): return set(re.findall(r'[a-z]{4,}',(t or '').lower()))-{'form','tender','with','from','that','this','shall','provide','duly','signed','stamped','format'}


def section_inputs(data,blobs,forms=(),opt=None,stage='draft'):
    """The response, arranged. 'register' (default): in the order of the tender's own requirement register — each
    mandatory requirement followed by its prepared form and its exact evidence pages, then the qualification criteria
    with theirs; a page already placed is not repeated (the page map records every requirement it supports).
    'by_kind': forms, then all evidence, as GPT's package composed it. Then the technical proposal, the priced bill and
    the tender security in both. Never copies a company profile in full."""
    arrangement=(opt or {}).get('arrangement','register')
    sections={k:[] for k in KINDS}
    # draft and execution are composed independently: an execution copy is built from acceptable evidence only, with its
    # own page index, so a draft placeholder can never displace an acceptable page
    placed_forms=set(); placed={}  # (document_id, page) -> the section that holds it
    if stage=='execution':
        data=dict(data,evidence=[e for e in data['evidence'] if not e.get('draft_only') and not e.get('missing')])
    def evidence_part(kind,items,title_prefix=''):
        by_doc={}
        for it in [x for x in items if x.get('missing')]:
            sections[kind].append(dict(kind=kind,key=f"missing-{it['requirement_key']}-{len(sections[kind])}",
                                       title=f"{title_prefix}{it['missing']} (to be inserted)",
                                       pdf=_notice_pdf(f"{it['requirement']}: {it['missing']}",[f"To be inserted: {it['missing']}.",f"Why: {it['draft_only']}",
                                                                                                'This page is a placeholder in the draft and is never part of an execution copy.']),
                                       source={'placeholder':True,'requirement_keys':[it['requirement_key']]}))
        items=[x for x in items if not x.get('missing')]
        for it in items:
            d=by_doc.setdefault((it['document_id'],bool(it.get('draft_only'))),dict(id=it['document_id'],filename=it['filename'],sha256=it['sha256'],pages={},
                                                                                     draft_only=it.get('draft_only')))
            for p in range(it['pages'][0],it['pages'][1]+1): d['pages'].setdefault(p,[]).append(it['requirement_key'])
        for (doc_id,_),d in by_doc.items():
            raw=blobs[f'doc:{doc_id}']
            if sha(raw)!=d['sha256']: raise ValueError('Captured source hash changed')
            new=[p for p in d['pages'] if (doc_id,p) not in placed]
            for p in d['pages']:
                if (doc_id,p) in placed:  # shared page: placed once, every requirement it supports kept in the manifest
                    src=placed[(doc_id,p)]['source']
                    for k in d['pages'][p]:
                        if k not in src['requirement_keys']: src['requirement_keys'].append(k)
                        if k not in src['page_requirements'].setdefault(str(p),[]): src['page_requirements'][str(p)].append(k)
            for pp in _runs(new):
                reqs=sorted({k for p in pp for k in d['pages'][p]})
                what=title_prefix or f'{d["filename"]} · '
                sections[kind].append(dict(kind=kind,key=f'evidence-{doc_id}-{pp[0]}{"-draft" if d["draft_only"] else ""}',
                                           title=f'{what}{"[to resolve] " if d["draft_only"] else ""}source pages {pp[0]}–{pp[-1]}',
                                           pdf=_flag_pages(extract_pages(raw,pp),d['draft_only']) if d['draft_only'] else extract_pages(raw,pp),
                                           source={'document_id':doc_id,'filename':d['filename'],'sha256':d['sha256'],'pages':pp,'requirement_keys':reqs,
                                                                             'page_requirements':{str(p):d['pages'][p] for p in pp},
                                                                             **({'placeholder':True,'draft_only':d['draft_only']} if d['draft_only'] else {})}))
                for p in pp: placed[(doc_id,p)]=sections[kind][-1]
    if arrangement=='register':
        reg=data.get('requirements') or []
        for r in reg:
            kind='mandatory' if r.get('stage')=='mandatory' else 'qualification'
            if data.get('production_plan') is not None or r.get('workflow')=='forms':
                want=_words(r.get('text'))
                for f in forms:
                    if f['source']['id'] not in placed_forms and (r['key'] in f['source'].get('requirement_keys', []) if data.get('production_plan') is not None else len(_words(f['title'])&want)>=2):
                        placed_forms.add(f['source']['id']); sections[kind].append(dict(f,kind=kind,title=f"{r['label']}: {f['title']}"))
            items=[e for e in data['evidence'] if e['requirement_key']==r['key']]
            if items: evidence_part(kind,items,f"{r['label']}: {_short(r.get('text'))} — ")
        for f in forms:
            if f['source']['id'] not in placed_forms: sections['forms'].append(f)
    else:
        sections['forms']=list(forms)
        evidence_part('evidence',data['evidence'])
    if 'pricing_pdf' in blobs:
        price_keys=[r['key'] for r in data.get('requirements') or [] if r.get('workflow')=='pricing']  # the index cites these pages
        sections['pricing'].append(dict(kind='pricing',title='Priced bill of quantities',key='priced-boq',pdf=blobs['pricing_pdf'],
                                        source=dict(data['pricing'] or {},requirement_keys=price_keys)))
    sec=data.get('security') or {}
    sec_keys=[r['key'] for r in data.get('requirements') or [] if r.get('workflow')=='security']  # the index cites this page for them
    if sec.get('document') and blobs.get('security'):
        sections['security'].append(dict(kind='security',title='Tender security',key='security',pdf=blobs['security'],
                                         source={'document_id':sec['document'],'sha256':sec.get('sha256'),'provider':'external','requirement_keys':sec_keys}))
    elif sec.get('required') and not sec.get('document') and stage!='execution':
        sections['security'].append(dict(kind='security',title='Tender security (to be inserted)',key='security-placeholder',
                                         pdf=_notice_pdf('Tender security',[f"Amount: {sec.get('amount') or (('not settled - ' + sec['amount_conflict'] + '; awaiting the procuring entity') if sec.get('amount_conflict') else 'as stated in the tender data sheet')}",
                                                                         f"Validity: {sec.get('validity') or 'as stated in the tender data sheet'}",
                                                                         'Obtain the guarantee from your bank or insurer (AutoBonds can arrange it as an external provider); the issued guarantee replaces this page.',
                                                                         'This page is a placeholder in the draft and is never part of an execution copy.']),
                                         source={'placeholder':True,'requirement_keys':sec_keys}))
    return sections


def _flag_pages(raw,why):
    """Draft only: a red band on pages that are on record but not yet acceptable (the reason in it). Never in an execution copy."""
    with fitz.open(stream=raw,filetype='pdf') as d:
        for p in d:
            r=fitz.Rect(p.rect.x0+20,p.rect.y0+8,p.rect.x1-20,p.rect.y0+30)
            p.draw_rect(r,color=(.75,.1,.1),fill=(1,.93,.93),width=.8)
            text(p,(r.x0+6,r.y0+14),('TO RESOLVE: '+str(why))[:150],7.5,(.6,.05,.05),True)
        return d.tobytes()


def _notice_pdf(title,lines):
    with fitz.open() as d:
        p=d.new_page(width=W,height=H); text(p,(56,110),title,20,(.1,.2,.25),True); y=150
        for l in lines:
            for w in wrap(l,W-112,11): text(p,(56,y),w,11); y+=17
            y+=6
        return d.tobytes()


_FIELD=re.compile(r"(.+?): (.+): ([a-z_ ]+|authorised signature/seal required|outstanding proposed commitment)$")
WHERE={'forms':('Prepare','?tab=prepare'),'execution':('Prepare','?tab=prepare'),'evidence':('Evidence','/evidence'),
       'qualification':('Evidence','/evidence'),'attachment':('Evidence','/evidence'),'financial':('Prepare','?tab=prepare'),
       'pricing':('Pricing (QS)','/qs'),'technical':('Technical proposal','/technical'),'requirements':('Evidence','/evidence')}


def grouped(findings):
    """Findings as work to do: form fields grouped per form and reason, each with where it is resolved."""
    out=[]; idx={}
    for f in findings:
        m=_FIELD.match(f['message']) if f['domain'] in ('forms','execution') else None
        if m:
            k=(f['severity'],f['domain'],m.group(1),m.group(3))
            if k in idx: out[idx[k]]['fields'].append(m.group(2)); continue
            idx[k]=len(out); out.append(dict(severity=f['severity'],domain=f['domain'],title=f"{m.group(1)} — {m.group(3).replace('_',' ')}",fields=[m.group(2)]))
        else:
            out.append(dict(severity=f['severity'],domain=f['domain'],title=f['message'],fields=[]))
    order={'blocking':0,'exception':1,'action':2}
    for g in out:
        g['fields']=list(dict.fromkeys(g['fields'])); g['where']=WHERE.get(g['domain'])
    return sorted(out,key=lambda g:order.get(g['severity'],9))


def examiner_pdf(data):
    """The examiner's report as a readable internal PDF: what is ready, what is outstanding and why, by area."""
    order={'blocking':0,'exception':1,'action':2}
    rows=sorted(data['findings'],key=lambda f:(order.get(f['severity'],9),f['domain']))
    with fitz.open() as d:
        p=d.new_page(width=W,height=H); y=70
        def line(t,size=10,bold=False,color=(.12,.16,.15)):
            nonlocal p,y
            for w in wrap(t,W-100,size,bold):
                if y>H-60: p=d.new_page(width=W,height=H); y=60
                text(p,(50,y),w,size,color,bold); y+=size*1.45
        line('EXAMINER REPORT — INTERNAL, NOT FOR SUBMISSION',9,True,(.6,.2,.2)); y+=6
        line(str(data['tender']),15,True); line(str(data['company']),11); y+=8
        ok=not any(f['severity'] in ('blocking','exception') for f in rows)
        line('Execution copy can be prepared.' if ok else f"{sum(f['severity']=='blocking' for f in rows)} blocking, "
             f"{sum(f['severity']=='exception' for f in rows)} exception(s), {sum(f['severity']=='action' for f in rows)} action(s) before execution.",11,True)
        ins=data.get('instructions') or {}
        for k,lbl in (('serialise','Serial numbering'),('binding','Binding'),('soft_copy','Soft copy'),('envelopes','Envelopes')):
            if ins.get(k): line(f'{lbl}: {ins[k]}',9)
        ready=[e for e in data['evidence'] if not e.get('draft_only')]
        y+=8; line(f"Evidence pages captured: {len(ready)} references ready, {len(data['evidence'])-len(ready)} to resolve (shown in the draft, marked) · forms: {len(data['forms'])}",9)
        cur=None
        for f in rows:
            if f['severity']!=cur:
                cur=f['severity']; y+=8; line({'blocking':'Blocking — must be resolved','exception':'Exceptions — Studio needs your help',
                                               'action':'Actions — authorise, sign or deliver'}.get(cur,cur),12,True)
            if f.get('_grouped'): continue
            m=re.match(r"(.+?): (.+): ([a-z_ ]+|authorised signature/seal required|outstanding proposed commitment)$",f['message'])
            if f['domain'] in ('forms','execution') and m:
                same=[g for g in rows if g['severity']==f['severity'] and g['domain']==f['domain'] and
                      (lambda mm: mm and mm.group(1)==m.group(1) and mm.group(3)==m.group(3))(
                          re.match(r"(.+?): (.+): ([a-z_ ]+|authorised signature/seal required|outstanding proposed commitment)$",g['message']))]
                for g in same: g['_grouped']=True
                fields=list(dict.fromkeys(re.match(r"(.+?): (.+): ",g['message']).group(2) for g in same))
                line(f"[{f['domain']}] {m.group(1)} - {m.group(3).replace('_',' ')}: {len(fields)} field(s): {'; '.join(fields)}",9)
            else:
                line(f"[{f['domain']}] {f['message']}",9)
        for f in rows: f.pop('_grouped',None)
        return d.tobytes()


# PDF design: page geometry and hierarchy are independent of content. The four themes
# are an implementation of the previously agreed direction; original design archive not in baseline.
W,H=595.28,841.89
TITLES={'mandatory':'Mandatory requirements','qualification':'Qualification and technical criteria','forms':'Tender forms',
        'evidence':'Supporting evidence','technical':'Technical proposal','pricing':'Priced bill of quantities','security':'Tender security'}

def rgb(hexval): return tuple(int(hexval.lstrip('#')[i:i+2],16)/255 for i in (0,2,4))
_FOLD=str.maketrans({'\u2014':'-','\u2013':'-','\u2018':"'",'\u2019':"'",'\u201c':'"','\u201d':'"','\u2248':'~','\u2026':'...','\u2022':'\u00b7'})
def fold(value): return str(value or '').translate(_FOLD)
def text(page,xy,value,size=11,color=(.12,.16,.15),bold=False):
    value=fold(value)
    # Use a local font if installed, preserving non-Latin names in generated front matter.
    name='DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    fp=Path('/usr/share/fonts/truetype/dejavu')/name
    try:
        str(value).encode('latin-1'); latin=True
    except UnicodeEncodeError: latin=False
    # built-in Helvetica keeps the text searchable (the soft copy is a replica of the original); an embedded font only
    # where a name needs characters outside Latin-1
    kwargs={'fontname':'hebo' if bold else 'helv'} if latin or not fp.exists() else {'fontname':'studioBold' if bold else 'studioRegular','fontfile':str(fp)}
    page.insert_text(xy,str(value),fontsize=size,color=color,**kwargs)
def wrap(value,width,size,bold=False):
    name='DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    fp=Path('/usr/share/fonts/truetype/dejavu')/name
    font=fitz.Font('hebo' if bold else 'helv')
    out=[]
    for paragraph in fold(value).splitlines() or ['']:
        line=''
        for word in paragraph.split():
            # Break unusually long strings without clipping.
            if font.text_length(word,fontsize=size)>width:
                if line: out.append(line); line=''
                part=''
                for char in word:
                    if part and font.text_length(part+char,fontsize=size)>width: out.append(part); part=char
                    else: part+=char
                line=part
            elif line and font.text_length(line+' '+word,fontsize=size)>width: out.append(line); line=word
            else: line=(line+' '+word).strip()
        out.append(line)
    return out

def cover_page(pdf,data,opt,vol,n,stage):
    p=pdf.new_page(width=W,height=H); dark,accent=map(rgb,THEMES[opt['theme']]); white=(1,1,1)
    p.draw_rect(p.rect,color=dark,fill=dark); p.draw_rect(fitz.Rect(0,0,13,H),color=accent,fill=accent)
    p.draw_rect(fitz.Rect(43,74,100,79),color=accent,fill=accent)
    text(p,(43,53),'TENDER RESPONSE',13,white,True)
    y=151; title=str(data['tender']); size=29
    lines=wrap(title,W-86,size,True)
    while len(lines)>9 and size>16: size-=1; lines=wrap(title,W-86,size,True)
    if len(lines)>14: raise ValueError('Tender title too long for cover; use a shorter display title in Tender Master')
    for line in lines: text(p,(43,y),line,size,white,True); y+=size*1.22
    y=max(y+35,470)
    for line in wrap(data['company'],W-86,17,True): text(p,(43,y),line,17,white,True); y+=23
    for v in (f'Reference: {data.get("reference") or "Not recorded"}',f'Volume {vol} of {n}'):
        for line in wrap(v,W-86,11): text(p,(43,y+15),line,11,white); y+=16
    status='DRAFT — NOT FOR SUBMISSION' if stage=='draft' else 'TENDER SUBMISSION'
    text(p,(43,H-77),status,14,white,True)
    if stage=='draft': text(p,(43,H-50),'Review and execute where required before submission.',10,white)

def divider_page(pdf,title,n,opt):
    p=pdf.new_page(width=W,height=H); dark,accent=map(rgb,THEMES[opt['theme']]); p.draw_rect(fitz.Rect(0,0,W,280),color=dark,fill=dark)
    text(p,(43,75),f'SECTION {n:02d}',13,(1,1,1),True); y=146
    for l in wrap(title,W-86,30,True): text(p,(43,y),l,30,(1,1,1),True); y+=38
    p.draw_rect(fitz.Rect(43,310,160,316),color=accent,fill=accent)

def toc_chunks(entries):
    chunks=[]; chunk=[]; y=118
    for e in entries:
        lines=wrap(e['title'],W-145,10,e['level']==1); height=max(22,14*len(lines)+8)
        if y+height>H-65 and chunk: chunks.append(chunk); chunk=[]; y=118
        chunk.append((e,lines,height)); y+=height
    if chunk or not chunks: chunks.append(chunk)
    return chunks

def toc_page(pdf,chunk,opt,vol):
    p=pdf.new_page(width=W,height=H); dark,accent=map(rgb,THEMES[opt['theme']]);
    text(p,(43,53),f'CONTENTS  /  VOLUME {vol}',12,dark,True); p.draw_line((43,66),(W-43,66),color=accent,width=2)
    y=118
    for e,lines,height in chunk:
        x=43 if e['level']==1 else 57
        for i,l in enumerate(lines): text(p,(x,y+i*14),l,10,dark,e['level']==1)
        text(p,(W-72,y),str(e['page']),10,dark,True)
        y+=height


def page_count(raw):
    with fitz.open(stream=raw,filetype='pdf') as src:
        if src.needs_pass or not len(src): raise ValueError('Invalid composition input PDF')
        return len(src)


def front_matter(jid,org,data):
    """What the designed front matter says, from the records: the company's letterhead details, the procuring entity,
    the signatory (from Stamps & signatures, else the Form of Tender), the commitments for Tender at a glance, the
    company's brand, and the grand summary of the priced bills. Nothing is invented: what is unknown is left blank."""
    from . import cv as cvmod, document_design as dd
    from .binding import company_attr
    from .models import CompanyFact, Field, Signatory
    with session_scope() as s:
        j,c,t=owned(s,jid,org); tf=prep.tender_facts(s,t.id); res=prep.latest_responses(s,jid)
        facts=[f for f in s.query(CompanyFact).filter_by(company_id=c.id,superseded_in=None) if f.review_status!='quarantined']
        ans={}; bykey={}
        for a,fld in s.query(Answer,Field).join(Field,Answer.field_id==Field.id).filter(Answer.job_id==jid):
            if a.status in ('populated','approved') and a.value not in (None,'',[],{}):
                ans.setdefault((fld.label or '').lower(),str(a.value)); bykey.setdefault(fld.field_key,str(a.value))
        def find(*pats):
            for label,v in ans.items():
                if any(re.search(p_,label) for p_ in pats): return v
        def cattr(*names):
            for n in names:
                v=company_attr(facts,n)
                if v: return v[0]
        tv=lambda k:(tf[k].value if k in tf and tf[k].value else None)
        br=cvmod.branding(s,c)
        sig=next((g for g in s.query(Signatory).filter_by(company_id=c.id,status='active').order_by(Signatory.id) if g.authority=='tender_signing'),None)
        if sig: signatory=dict(name=sig.name,position=sig.position)
        else:
            nm=find(r'person duly authori[sz]ed to sign',r'authori[sz]ed representative.*name',r'^name of (the )?signatory')
            pos=find(r'title of the person signing',r'capacity',r'designation of (the )?signatory')
            signatory=dict(name=nm.title() if nm and nm.isupper() else nm,position=(pos.title() if pos and pos.isupper() else pos) or 'Authorised signatory') if nm else None
        addr=[x for x in [cattr('physical_address','address','location'),cattr('postal_address')] if x] or [x for x in [find(r'^location'),find(r'postal address')] if x]
        contacts=[x for x in [cattr('telephone','phone'),cattr('email')] if x] or [x for x in [find(r'^telephone'),find(r'e-?mail')] if x]
        entity=tv('procuring_entity') or find(r'name of the procuring entity') or 'The Procuring Entity'
        sec=data.get('security') or {}
        valid_until=find(r'adhere (by|to) this tender until')
        validity=f"{tv('bid_validity_days')} days" if tv('bid_validity_days') and re.fullmatch(r'\d+',str(tv('bid_validity_days')).strip()) else tv('bid_validity_days')
        validity=(f"{validity}, to {valid_until}" if validity and valid_until else validity or (f"until {valid_until}" if valid_until else None))
        tech=(data.get('technical') or {}).get('result') or {}
        bidder=res.get('bidder_structure').value if res.get('bidder_structure') else None
        discount_text=bykey.get('discounts') or find(r'discounts? offered')
        conf=s.query(CommercialConfirmation).filter_by(job_id=jid,kind='discount').order_by(CommercialConfirmation.id.desc()).first()
        disc=None
        if discount_text and data.get('pricing'):
            basis=discount_basis(discount_text,data['pricing'].get('total'))
            if basis and conf and conf.basis.get('digest')==basis['digest'] and basis.get('evaluated') is not None:
                disc=dict(label=str(discount_text).strip(),amount=float(basis['total'])-float(basis['evaluated']))
        contact=find(r'contact person')
        fm=dict(
            company_address=[dd.short(a,70) for a in addr][:3], company_contacts=[dd.short(x,60) for x in contacts][:2],
            company_tagline=(c.branding or {}).get('letterhead') or '',
            entity_lines=dd.wrap(entity,236,10.5), entity_address=[tv('procuring_entity_address')] if tv('procuring_entity_address') else [],
            closing=" ".join(x for x in [tv('closing_date'),tv('closing_time')] if x) or None,
            signatory=signatory, contact=contact.split(',')[0].strip() if contact else None,
            validity=validity,
            security_line=(f"{sec.get('amount')}" + (f", valid for {sec.get('validity')}" if sec.get('validity') else '')) if sec.get('required') and sec.get('amount') else None,
            security_conflict=sec.get('amount_conflict'),
            packaging=dd.short(tv('submission_method') or '',70) or None)
        rows=[("Tender price","As stated in the Form of Tender (see contents)"),
              ("Discount",(f"{discount_text} - confirmed" if disc else f"{discount_text} - to be confirmed") if discount_text else "None offered"),
              ("Tender validity",validity or "As required by the tender"),
              ("Tender security",fm['security_line'] or (f"Amount not settled: {fm['security_conflict']} - awaiting clarification" if fm.get('security_conflict') else None) or ("Tender-securing declaration" if res.get('tender_security_route') and res['tender_security_route'].value=='declaration' else "As required by the tender")),
              ("Time for completion"," - ".join(x for x in [tv('max_completion_period'),(f"our programme: {tech['working_days']} working days" if tech.get('working_days') else None)] if x) or "As stated in the tender"),
              ("Authorised signatory",f"{signatory['name']}, {signatory['position']}" if signatory else "To be named (Stamps & signatures)"),
              ("Bidding as",{'sole':'Sole tenderer','joint_venture':'Joint venture'}.get(bidder,bidder or 'Not stated')),
              ("Addenda acknowledged",res['addenda_acknowledged'].value if res.get('addenda_acknowledged') else (tv('addenda') or 'None recorded'))]
        fm['glance']=rows
        fm['brand']=dict(primary=(c.branding or {}).get('primary'),accent=(c.branding or {}).get('accent'),logo=br.get('logo'))
        fm['discount']=disc
    return fm


INDEX_STATUS={'missing':'Missing — document requested','external':'Issued by your bank or insurer — to be inserted','decision_needed':'Your decision needed','review':'To review',
              'routed':'Prepared in Studio — to be placed','not_established':'Not established from your records','not_met':'Not met',
              'expired':'Expired — renew','expires_before_closing':'Expires before closing — renew','claim_only':'Document not on file',
              'needs_certified_copy':'Certified copy needed','dates_unknown':'Dates to confirm','partial':'Partly provided'}


def compose(data,sections,opt,stage='draft',fm=None):
    """Compose the designed tender (docs/BUILD6 page map): cover, covering letter, tender at a glance, contents and
    compliance index, then each section behind its divider, every content page placed whole inside the page frame with
    the running header and footer. Pages are numbered serially across volumes. Returns the volumes and the page-source
    map (every placed page with its section, part and source). Nothing is drawn over source content."""
    from . import document_design as dd
    if stage not in ('draft','execution'): raise ValueError('Invalid stage')
    if stage=='execution' and not data['can_prepare_execution']: raise ValueError('Examiner has unresolved release findings')
    fm=fm or {}
    br=dd.brand_from(opt['theme'],THEMES,fm.get('brand'))
    volumes=[]; current=[]
    for kind in opt['order']:
        if kind in opt['breaks'] and current: volumes.append(current); current=[]
        if sections.get(kind): current.append((kind,sections[kind]))
    if current: volumes.append(current)
    if not volumes: volumes=[[]]
    reqs=data.get('requirements') or []
    # ---- pass 1: the plan (page numbers before any page is drawn)
    plans=[]; g=0; secno=0
    for vn,group in enumerate(volumes,1):
        first=vn==1
        entries=[]; rel=0; secs=[]
        for kind,parts in group:
            secno+=1; secs.append(secno)
            entries.append(dict(level=1,no=secno,title=TITLES[kind],rel=rel,kind=kind))
            if opt['dividers']: rel+=1
            for part in parts:
                n=page_count(part['pdf'])
                entries.append(dict(level=2,title=part['title'],rel=rel,key=part['key'],n=n,part=part,kind=kind))
                rel+=n
        nfixed=int(opt['cover'])+(2 if first else 0)
        for e in entries: e['page']=0
        ntoc=len(dd.toc_chunks(dd.toc_rows(entries),True))
        idx=[]
        if first:
            for r in reqs: idx.append(dict(ref=r.get('label') or '',requirement=dd.short(r.get('text') or '',140),evidence='',page='-',key=r.get('key'),status=r.get('status'),workflow=r.get('workflow')))
        nidx=len(dd.index_chunks(idx)) if idx else 0
        front=nfixed+ntoc+nidx
        for e in entries: e['page']=g+front+e['rel']+1
        plans.append(dict(vn=vn,group=group,entries=entries,front=front,ntoc=ntoc,nidx=nidx,idx=idx,secs=secs,size=front+rel))
        g+=front+rel
    total=g
    # where each requirement is answered (first page) and by what
    parts=[e for pl in plans for e in pl['entries'] if e['level']==2]
    for pl in plans:
        for row in pl['idx']:
            hits=[e for e in parts if row['key'] in ((e['part'].get('source') or {}).get('requirement_keys') or [])
                  or (row['ref'] and dd.clean_title(e['title']).startswith(row['ref']+':'))]
            if hits:
                # 2.0: the page that answers THIS requirement - a part carrying fewer requirements (the role's own PER-2) before a
                # schedule shared by many (PER-1); the shared page is still named in the evidence
                spec=min(len((e['part'].get('source') or {}).get('requirement_keys') or []) or 999 for e in hits)
                best=[e for e in hits if (len((e['part'].get('source') or {}).get('requirement_keys') or []) or 999)==spec]
                row['page']=str(min(e['page'] for e in best))
                ev=[]
                for e in hits:
                    t=dd.clean_title(e['title']); t=t.split(':',1)[1].strip() if dd.code_of(t) else t
                    t=t.split(' - ')[-1] if ' - ' in t else t
                    if t not in ev: ev.append(t)
                row['evidence']=dd.short('; '.join(ev),120)
            elif row.get('workflow')=='submission':  # a presentation rule: met by the document as a whole
                row['page']=f'1–{total}'
                row['evidence']=f'Applied throughout: one bound volume, pages numbered 1 to {total}'
            else:
                st=row.get('status') or ''
                row['evidence']=('Not in this document — ' if stage=='execution' else '')+INDEX_STATUS.get(st,'To be provided')
    fot=next((e['page'] for e in parts if re.search(r'form of tender',e['title'],re.I) and e['kind'] in ('forms','mandatory','qualification')),None)
    # ---- pass 2: the pages
    out=[]; mapping=[]; g=0
    for pl in plans:
        vn,group,entries=pl['vn'],pl['group'],pl['entries']
        roles={}  # page index -> (section label, requirement label, header?)
        with fitz.open() as pdf:
            if opt['cover']: dd.cover(pdf,data,fm,br,vn,len(plans),stage,total)
            if vn==1:
                dd.covering_letter(pdf,data,fm,br,stage,fot,has_boq=any(p_['key'] in ('priced-boq','boq-grand-summary') for p_ in sections.get('pricing') or []),
                                   has_security=any(p_['key']=='security' for p_ in sections.get('security') or [])); roles[len(pdf)-1]=('Covering letter',None,False)
                dd.glance(pdf,data,fm,br,fm.get('glance') or [])
                roles[len(pdf)-1]=('Front matter',None,True)
            front_refs='Covering letter 2 - Tender at a glance 3' + (f' - Compliance index {g+int(opt["cover"])+2+pl["ntoc"]+1}' if pl['nidx'] else '') if vn==1 else ''
            for k,chunk in enumerate(dd.toc_chunks(dd.toc_rows(entries),True)):
                dd.contents(pdf,chunk,k==0,br,front_refs); roles[len(pdf)-1]=('Front matter - Contents',None,True)
            if pl['idx']:
                for k,chunk in enumerate(dd.index_chunks(pl['idx'])):
                    dd.compliance_index(pdf,chunk,k==0,br); roles[len(pdf)-1]=('Front matter - Compliance index',None,True)
            si=0
            for kind,ps in group:
                no=pl['secs'][si]; si+=1
                mine=[e for e in entries if e['level']==2 and e['kind']==kind]
                if opt['dividers']:
                    items=[]; seen=set()
                    for e in mine:
                        t=dd.clean_title(e['title']); code=dd.code_of(t); label=t.split(':',1)[1].strip() if code else t
                        if (code or label) in seen: continue
                        seen.add(code or label); items.append((code,label,e['page']))
                    dd.divider(pdf,no,TITLES[kind],items,br)
                for e in mine:
                    part=e['part']; first_=len(pdf)+1; src=part['pdf']
                    t=dd.clean_title(part['title'])
                    label=t if kind in ('mandatory','qualification','evidence') else None
                    trim=not part['key'].startswith(('evidence-','security'))  # Studio-prepared pages only, never original evidence
                    with fitz.open(stream=src,filetype='pdf') as original:
                        for i in range(len(original)):
                            dd.place(pdf,original,i,label,trim)
                            roles[len(pdf)-1]=(f"{no} - {TITLES[kind]}",label,True)
                    last=len(pdf)
                    mapping.append(dict(volume=vn,section=kind,key=part['key'],title=part['title'],page_from=first_,page_to=last,global_from=g+first_,global_to=g+last,sha256=sha(src),source=part.get('source',{})))
            for i,(sec,label,head) in roles.items():
                dd.stamp(pdf[i],br,data['company'],data.get('reference'),sec,g+i+1,total,stage,label,head)
            toc=[]
            for e in entries:
                toc.append([e['level'],f"{e['no']} {e['title']}" if e['level']==1 else dd.clean_title(e['title']),max(1,e['page']-g)])
            if toc: pdf.set_toc(toc)
            pdf.set_page_labels([{'startpage':0,'prefix':'','style':'D','firstpagenum':g+1}])
            pdf.set_metadata({'title':str(data['tender'])[:500],'author':str(data['company'])[:200],'subject':stage,'creator':'AutoBonds Studio Build 6'})
            raw=pdf.tobytes(garbage=3,deflate=True)
            out.append(dict(name=f'volume-{vn:02d}.pdf',pdf=raw,pages=len(pdf),global_from=g+1,sha256=sha(raw)))
            g+=len(pdf)
    return out,mapping


def make_zip(files):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as z:
        for name,raw in files.items(): z.writestr(name,raw)
    return stream.getvalue()


def _approved_discount(jid,org,disc):
    """E3: the grand summary applies a discount only when the canonical commitment (commit:discount) is approved."""
    if not disc: return None
    try:
        from . import commitments as cm
        d=cm.get(jid,org,'discount')
    except Exception:
        return None
    return disc if d and d.get('status')=='approved' else None


def independent_report(package,sources,discovery_input=None,extra=None):
    """The independent assurance bridge over an actual package (None when the package is not installed or fails: the
    draft never depends on it). Its findings are evidence for review, never a release decision."""
    try:
        from independent_assurance.bridge import run_package
    except Exception:  # noqa: BLE001
        return None
    try:
        rep=run_package(package,sources=sources or None,discovery_input=discovery_input)
        rep['scope']='Independent read-only audit of this package (ChatGPT engineering, independent_assurance/). Not a submission certification.'
    except Exception as e:  # noqa: BLE001
        return {'schema':'studio.independent-convergence.v1','error':str(e)[:500],'summary':{'stages_failed':['bridge'],'submission_certified':False}}
    # B01/B04/B05: the independent commercial (priced workbook), financial and document-standards examiners and the
    # observed operational metrics, each its own stage; a failing stage is recorded, never fatal
    def stage(name,fn):
        try:
            result=fn()
            rep['stages'][name]=({'state':'not_run','reason':result.get('reason','Not run')} if result.get('state')=='not_run' else {'state':'completed','result':result})
        except Exception as e: rep['stages'][name]={'state':'error','error':str(e)[:300]}  # noqa: BLE001
    ex=extra or {}
    try:
        from independent_assurance import examiner, operations, standards, workbook_adapter
    except Exception:  # noqa: BLE001
        return rep
    stage('commercial',lambda:workbook_adapter.examine(package))
    if ex.get('financial_records') is not None: stage('financial',lambda:examiner.financial(ex['financial_records']))
    if ex.get('generated_keys'): stage('document_standards',lambda:standards.qualify(package,[{'artifact_key':k,'generated':True} for k in ex['generated_keys']]))
    if ex.get('events') is not None: stage('operations',lambda:operations.measure(ex['events']))
    from independent_assurance.qualification_fixes import summarise
    for name in ('financial','document_standards','operations'):
        rep['stages'].setdefault(name,{'state':'not_run','reason':'Required inputs absent'})
    summarise(rep)
    from independent_assurance.real_world import enrich
    enrich(rep,package)
    rep['critical']=critical_findings(rep)
    return rep


def commercial_not_run(rep):
    """The independent workbook examination did not run (no priced workbook), in either stage shape."""
    st=((rep or {}).get('stages') or {}).get('commercial') or {}
    return st.get('state')=='not_run' or (st.get('result') or {}).get('state')=='not_run'


def presentation_view(pres):
    """What the customer-facing Quality & Actions view shows of the independent report: grouped findings (blocking first,
    then by size), what was not examined and why, and information-utilisation counts. The raw findings stay in the
    report (Advanced diagnostics)."""
    if not pres: return None
    order={'blocking':0,'review':1}
    groups=sorted(pres.get('groups') or [],key=lambda g:(order.get(g.get('severity'),2),-(g.get('count') or 1)))
    return dict(raw_count=pres.get('raw_count'),grouped_count=pres.get('grouped_count'),
                groups=[dict(severity=g.get('severity'),stage=g.get('stage'),code=g.get('code'),title=g.get('title'),
                             artifact_kind=g.get('artifact_kind'),action=str(g.get('action') or '')[:300],count=g.get('count') or 1,
                             pages=(g.get('pages') or [])[:8]) for g in groups[:300]],
                unexamined=pres.get('unexamined') or [],
                utilisation={k:v for k,v in (pres.get('utilisation') or {}).items() if k in ('state','counts','reason','limitations')},
                certified=False)


def critical_findings(rep):
    """Verified critical defects in the independent report that must stop final execution (never the draft): an approved
    priced workbook whose independently recomputed total or line amounts disagree with what Studio reports."""
    out=[]
    com=((rep.get('stages') or {}).get('commercial') or {}).get('result') or {}
    if com.get('state')=='completed' and com.get('reported_approved'):
        if com.get('total_matches') is False:
            out.append({'code':'approved_total_mismatch','detail':f"Approved BoQ total {com.get('reported_total')} differs from the independently recomputed {com.get('recalculated_partial_total')}"})
        bad=[f for f in com.get('findings') or [] if f.get('code')=='cached_amount_mismatch']
        if bad: out.append({'code':'line_amount_mismatch','detail':f'{len(bad)} priced line amount(s) differ from quantity x rate'})
        structural=((rep.get('stages') or {}).get('commercial_structure') or {}).get('result') or {}
        for finding in structural.get('findings') or []:
            if finding.get('severity')=='blocking': out.append({'code':finding['code'],'detail':finding['detail']})
    return out


def compile_package(jid,org,opt,progress=None):
    if progress: progress('Examining current tender response')
    data,blobs=examine(jid,org,include_bytes=True)
    if any(f['key']=='changed' and f['domain']=='workspace' for f in data['findings']):
        # the first examination of a workspace records its own evidence decisions (part of the fingerprint): examine
        # once more on the settled state; a second change is a real concurrent edit
        data,blobs=examine(jid,org,include_bytes=True)
        if any(f['key']=='changed' and f['domain']=='workspace' for f in data['findings']): raise ValueError('Source changed during examination; retry')
    from . import draft_plan, production_manifest as pm, pdf_audit
    raw_plan=draft_plan.plan(jid,org)
    plan=pm.build(raw_plan)
    # D4: integrated - the specialist producer contract is a hard dependency, never silently skipped
    from . import specialist_outputs
    pm.extend_specialists(plan, specialist_outputs.outputs(jid,org,{'rows':data['requirements']})['outputs'])
    with session_scope() as s_:
        j_,c_,t_=owned(s_,jid,org)
        if source_state(s_,j_,c_,t_)!=data['source_state']: raise ValueError('Sources changed during production planning')
    data['production_plan']=plan
    if progress: progress('Rendering prepared forms and technical documents')
    spec_place,spec_files=specialist_inputs(jid,org,data)
    inputs=render_inputs(jid,org,data)+cv_inputs(jid,org,data)+technical_inputs(data['technical'])+spec_place; convert_docx([x for x in inputs if 'pdf' not in x])
    pm.bind_forms(plan, inputs)
    sections=section_inputs(data,blobs,[x for x in inputs if x['kind']=='forms'],opt)
    for item in inputs:
        if item['kind']=='technical': sections['technical'].append(item)
    if progress: progress('Composing volumes, contents and bookmarks')
    opt,applied=enforce(opt,data)
    fm=front_matter(jid,org,data)
    from . import document_design as dd
    summary=None
    if 'pricing_xlsx' in blobs and sections.get('pricing'):
        pricing=data['pricing']
        bills=dd.bills_from_items(blobs.get('pricing_lines') or [])
        if bills:
            summary=dict(kind='pricing',title='Grand summary',key='boq-grand-summary',
                         pdf=dd.boq_summary_pdf(data,fm,dd.brand_from(opt['theme'],THEMES,fm.get('brand')),bills,_approved_discount(jid,org,fm.get('discount'))),
                         source={'generated':'grand summary','run_id':pricing['run_id'],
                                 'requirement_keys':[r['key'] for r in data.get('requirements') or [] if r.get('workflow')=='pricing'],
                                 'reconciled':bool(pricing.get('summary',{}).get('reconciliation'))})
            sections['pricing'].insert(0,summary)
    pm.bind_artifacts(plan, sections)
    production=pm.capture(plan, sections)
    draft,mapping=compose(data,sections,opt,'draft',fm)
    audit=pdf_audit.inspect(draft,mapping,sections,production)
    exec_sections=section_inputs(data,blobs,[x for x in inputs if x['kind']=='forms'],opt,stage='execution')
    for item in inputs:
        if item['kind']=='technical': exec_sections['technical'].append(item)
    if summary: exec_sections['pricing'].insert(0,summary)
    exec_sections={k:[x for x in v if not (x.get('source') or {}).get('placeholder')] for k,v in exec_sections.items()}
    pm.bind_artifacts(plan, exec_sections)
    execution,execution_map=compose(data,exec_sections,opt,'execution',fm) if data['can_prepare_execution'] else ([],[])
    execution_audit=pdf_audit.inspect(execution,execution_map,exec_sections,pm.capture(plan,exec_sections)) if execution else None
    if execution_audit and execution_audit['findings']:
        # D3: the draft stands; the execution copy is withheld with the audit's findings (never shipped unverified)
        execution_audit=dict(execution_audit,withheld=True,reason='Execution assembly audit failed: the execution copy is withheld; the draft is kept')
        execution,execution_map=[],[]
    from . import execution as xe
    with session_scope() as s:
        j,_,t=owned(s,jid,org)
        exec_plan=xe.prepare(s,j,t,{x['name']:x['pdf'] for x in execution},execution_map)
    # Immutable manifest references actual byte hashes; internal review files never enter the submission volume.
    with session_scope() as s_:
        prov=dict(provenance(s_,owned(s_,jid,org)[0]),compiled_at=datetime.now(timezone.utc).isoformat())
    manifest={'schema':'studio.submission.v1','provenance':prov,'examiner_fingerprint':data['fingerprint'],'options':opt,'tender_constraints':applied,'draft_volumes':[{k:v for k,v in x.items() if k!='pdf'} for x in draft],
              'draft_pages':mapping,'execution_volumes':[{k:v for k,v in x.items() if k!='pdf'} for x in execution],'execution_pages':execution_map,
              'evidence':data['evidence'],'pricing':data['pricing'],'forms':data['forms'],'execution':exec_plan,
              'production_manifest':production,'rendered_audit':audit,'execution_audit':execution_audit}
    files={f'draft/{x["name"]}':x['pdf'] for x in draft}
    files.update({f'editable/{x["key"]}.docx':x['docx'] for x in inputs if x.get('docx')})
    files.update(spec_files)   # E1/E2: the editable grand summary and the internal specialist diagnostics, never in the volume
    if 'pricing_xlsx' in blobs: files['editable/priced-boq.xlsx']=blobs['pricing_xlsx']
    files['review/manifest.json']=json.dumps(manifest,indent=2,ensure_ascii=False,default=str).encode()
    files['review/production-manifest.json']=json.dumps(production,indent=2,ensure_ascii=False,default=str).encode()
    files['review/rendered-audit.json']=json.dumps(audit,indent=2,ensure_ascii=False,default=str).encode()
    # the examiner's record, not a copy of the technical proposal (that is in the pack as documents)
    tech=data.get('technical') or {}
    # Internal review snapshot from the exact technical revision used for this draft.
    # Retain cost rows, not company evidence or the full technical model.
    cost=(tech.get('result') or {}).get('phased_cost')
    ctx=tech.get('context') or {}
    if tech.get('revision') and isinstance(cost,dict) and (ctx.get('qs') or {}).get('run_id'):
        rec=(tech.get('result') or {}).get('cost_reconciliation') or {}
        snapshot={'context':{'job_id':ctx.get('job_id'),'qs':ctx.get('qs')},
                  'revision':tech['revision'],'approval':tech.get('approval'),
                  'phased_cost':[{'period':k,'amount':v} for k,v in cost.items()],
                  'commercial_adjustments':rec.get('commercial_adjustments') or [],
                  'reconciliation':{k:rec.get(k) for k in ('phased_total','unscheduled','reserves_total','tax','qs_subtotal','qs_total','reconciles','difference','statement')}}
        if not cost:  # never an unexplained empty cash flow
            snapshot['phased_cost_note']='No cash flow: '+('; '.join(f['message'] for f in (tech.get('result') or {}).get('findings') or [] if f.get('severity')=='blocking')[:600] or 'the programme could not be calculated')
        files['review/technical-cost-snapshot.json']=json.dumps(snapshot,indent=2,default=str).encode()
    slim=dict(data,technical={k:tech.get(k) for k in ('revision','approval')}|{'working_days':(tech.get('result') or {}).get('working_days'),
                                                                              'findings':(tech.get('result') or {}).get('findings')} if tech else None)
    files['review/examiner.json']=json.dumps(slim,indent=2,ensure_ascii=False,default=str).encode()
    files['review/examiner-report.pdf']=examiner_pdf(data)
    files['review/provenance.json']=json.dumps(prov,indent=2,ensure_ascii=False,default=str).encode()
    files['README.txt']=(b'INTERNAL DRAFT PACK. Review files and editable sources are not submission attachments. The draft volume(s) are not for submission.\n'
                         +f"Built by ONE STUDIO {prov['build']} at commit {prov['commit']} ({prov.get('branch') or ''}), {prov['compiled_at']}. Upstream revisions: review/provenance.json\n".encode())
    # 2.0 WS7: ChatGPT's independent assurance (independent_assurance/, separate code) audits the actual package read-only,
    # with the original evidence bytes; its report travels in the pack and never gates or certifies anything
    from .assurance_adapter import LIMITATION, discovery_input, financial_records, telemetry
    with session_scope() as s_:
        disc=discovery_input(s_,jid)
        extra={'financial_records':financial_records(s_,jid),'events':telemetry(s_,jid),
               'generated_keys':[m['key'] for m in mapping if not str(m['key']).startswith(('evidence-','security','missing-'))]}
    ia=independent_report(make_zip(files),{int(k[4:]):v for k,v in blobs.items() if k.startswith('doc:') and isinstance(v,(bytes,bytearray))},disc,extra)
    if ia is not None:
        ia.setdefault('limitations',[]).append(LIMITATION)
        if commercial_not_run(ia) and any(r.get('workflow')=='pricing' for r in data.get('requirements') or []):
            # recorded as a production finding (outside the examiner stages) and the summary recomputed, so it is counted
            ia.setdefault('findings',[]).append({'stage':'production','code':'required_workbook_missing','severity':'blocking',
                                                 'detail':'The tender requires a priced BoQ; the package has none (production gap)'})
            try:
                from independent_assurance.qualification_fixes import summarise
                summarise(ia)
            except Exception: pass  # noqa: BLE001
        if ia.get('critical'):
            # verified critical defects stop final execution: the execution copy is withheld; the draft stands
            manifest['execution_withheld_by_assurance']=ia['critical']
            manifest['execution_volumes']=[]; manifest['execution_pages']=[]
            execution=[]
    if ia is not None:
        if 'presentation' in ia:
            from independent_assurance.real_world import refresh_presentation
            refresh_presentation(ia,manifest)
        files['review/independent-quality-report.json']=json.dumps(ia,indent=2,ensure_ascii=False,default=str).encode()
        manifest['independent_assurance']=ia.get('summary')
        manifest['independent_presentation']=presentation_view(ia.get('presentation'))
    # 2.0 WS7: the quality report of this revision - six measures, and the open items as actions by responsible party
    from . import quality_report
    with session_scope() as s_:
        ans=[(a.status,a.value) for a in s_.query(Answer).filter_by(job_id=jid)]
        from . import utilisation
        util=utilisation.register(s_,jid,raw_plan)  # A2: Studio's own account of every company record in this tender
    files['review/information-utilisation.json']=json.dumps(util,indent=2,ensure_ascii=False,default=str).encode()
    manifest['information_utilisation']={k:util[k] for k in ('counts','by_domain','rate','note')}
    manifest['information_utilisation']['available_unused']=[{k:r.get(k) for k in ('entity','attribute','reason')}
                                                            for r in util['facts'] if r['status']=='available_unused'][:40]
    quality=quality_report.report(data,manifest,ans,ia)
    manifest['quality']={k:quality[k] for k in ('measures','open_items_by_party','actions')}
    files['review/quality-report.json']=json.dumps(quality,indent=2,ensure_ascii=False,default=str).encode()
    files['review/manifest.json']=json.dumps(manifest,indent=2,ensure_ascii=False,default=str).encode()
    artifacts={'draft.zip':make_zip(files),'draft-examiner-report.pdf':files['review/examiner-report.pdf']}
    artifacts.update({f'draft-{x["name"]}':x['pdf'] for x in draft})
    artifacts.update({f'execution-{x["name"]}':x['pdf'] for x in execution})
    if execution: artifacts['execution.zip']=make_zip({x['name']:x['pdf'] for x in execution})
    # Recompute from a fresh read including actual file bytes and QS exports.
    if progress: progress('Checking source snapshot has not changed')
    current,_=examine(jid,org)
    if current['fingerprint']!=data['fingerprint']: raise ValueError('Sources changed while composing; generate a new revision')
    return data,manifest,artifacts

# ----- Durable composition and release workflow -----------------------------------
import os
import secrets


def serializable(x):
    return json.loads(json.dumps(x,default=str,ensure_ascii=False))


def record(s,jid,org,rid,lock=False):
    owned(s,jid,org)
    q=s.query(SubmissionRevision).filter_by(id=rid,job_id=jid,org_id=org)
    r=(q.with_for_update() if lock else q).first()
    if not r: raise LookupError('Submission revision not found')
    return r


def events(s,r):
    return s.query(SubmissionEvent).filter_by(revision_id=r.id,org_id=r.org_id).order_by(SubmissionEvent.id).all()


def storage_root(r):
    return Path(settings.storage_dir)/'submission'/str(r.org_id)/str(r.job_id)/str(r.id)


def persist_blob(r,name,raw):
    if not re.fullmatch(r'[a-zA-Z0-9._-]+',name) or '..' in name: raise ValueError('Invalid artefact name')
    root=storage_root(r); root.mkdir(parents=True,exist_ok=True)
    digest_=sha(raw); target=root/f'{digest_}-{name}'
    if target.exists():
        if sha(target.read_bytes())!=digest_: raise ValueError('Existing artefact is corrupted')
    else:
        fd,tmp=tempfile.mkstemp(dir=root,prefix='.write-')
        try:
            with os.fdopen(fd,'wb') as handle: handle.write(raw); handle.flush(); os.fsync(handle.fileno())
            os.replace(tmp,target)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    return dict(sha256=digest_,bytes=len(raw),name=name)


def read_blob(r,meta):
    name=meta.get('name',''); h=meta.get('sha256','')
    if not re.fullmatch(r'[a-zA-Z0-9._-]+',name) or '..' in name or not re.fullmatch(r'[0-9a-f]{64}',h): raise ValueError('Invalid stored artefact reference')
    try: raw=(storage_root(r)/f'{h}-{name}').read_bytes()
    except OSError as e: raise ValueError('Stored artefact unavailable') from e
    if sha(raw)!=h or len(raw)!=meta.get('bytes'): raise ValueError('Stored artefact hash or length changed')
    return raw


def provenance(s,j):
    """What a compiled revision was built from: the application build and the upstream data revisions (preparation run,
    priced bill, technical proposal, tender commitments). Shown with the revision; a different build marks it outdated."""
    from .models import CommitmentRevision, RunSnapshot
    from .version import BRANCH, BUILD, COMMIT, VERSION
    snap=s.query(RunSnapshot).filter_by(job_id=j.id).order_by(RunSnapshot.id.desc()).first()
    run=qs.latest_run(s,j.id,completed=True); ap=qs.approved_run(s,j.id)
    tech=ts.latest(s,j.id)
    com=s.query(CommitmentRevision).filter_by(job_id=j.id).order_by(CommitmentRevision.id.desc()).first()
    return {'app_version':VERSION,'build':BUILD,'commit':COMMIT,'branch':BRANCH,
            'company_master':{'version':j.company_master_version},'tender':{'version':j.tender_version},
            'preparation':{'snapshot':snap.id,'kind':snap.kind,'build':snap.build,'at':snap.created_at.isoformat() if snap.created_at else None} if snap else None,
            'pricing':{'run':run.id,'approved':bool(ap and ap.id==run.id)} if run else None,
            'technical':{'revision':getattr(tech,'revision',None) or getattr(tech,'id',None),'state':getattr(tech,'state',None)} if tech else None,
            'commitments':{'revision':com.revision} if com else None}


def outdated(r):
    """Why a compiled revision no longer reflects the application: it was built by another application build
    (or before builds were recorded). Source-data changes are reported separately (stale)."""
    from .version import BUILD, COMMIT
    if not r or r.status!='compiled': return None
    prov=(r.snapshot or {}).get('provenance') or {}
    built=prov.get('build')
    if built==BUILD and (prov.get('commit') in (None,COMMIT) or COMMIT=='unknown'): return None
    if built==BUILD: return f"Compiled by {built} at commit {str(prov.get('commit'))[:7]}; the application has changed since"
    return f"Compiled by {built}" if built else "Compiled before this build recorded its version"


def queue(jid,org,actor,opt,rebind=False):
    if not actor: raise ValueError('Authenticated actor required')
    with session_scope() as s:
        j,c,t=owned(s,jid,org)
        s.query(Job).filter_by(id=jid).with_for_update().one()
        running=s.query(Task).filter(Task.job_id==jid,Task.kind=='submission_compile',Task.status.in_(['pending','running'])).first()
        if running: return int(running.payload['revision_id'])
        r=SubmissionRevision(org_id=org,job_id=jid,created_by=actor[:300],status='queued',options=opt)
        s.add(r); s.flush()
        s.add(Task(job_id=jid,kind='submission_compile',payload={'revision_id':r.id,'org_id':org,'rebind':bool(rebind)},max_attempts=2))
        return r.id


def compile_task(task,progress=None):
    rid,org=int(task.payload['revision_id']),int(task.payload['org_id'])
    with session_scope() as s:
        r=record(s,task.job_id,org,rid,lock=True)
        if r.status=='compiled': return {'revision':rid,'already_compiled':True}
        r.status='rendering'; r.error=None; opt=r.options
    try:
        if (task.payload or {}).get('rebind'):
            # deterministic only, no AI: repeat-form instances and every field binding re-run with the current code;
            # customer answers and edits are kept (the same path as the job's Recompile)
            prep.deterministic_refresh(task.job_id,progress)
        data,manifest,artifacts=compile_package(task.job_id,org,opt,progress)
        prov=dict(manifest.get('provenance') or {},rebind=bool((task.payload or {}).get('rebind')))
        with session_scope() as s:
            r=record(s,task.job_id,org,rid,lock=True)
            if r.status=='compiled': return {'revision':rid,'already_compiled':True}
            r.artifacts={name:persist_blob(r,name,raw) for name,raw in artifacts.items()}
            r.snapshot=serializable({'examiner':data,'manifest':manifest,'execution':manifest.get('execution') or {},'provenance':prov}); r.status='compiled'; r.completed_at=datetime.now(timezone.utc); r.error=None
        return {'revision':rid,'findings':len(data['findings']),'execution_candidate':data['can_prepare_execution']}
    except Exception as e:
        with session_scope() as s:
            r=record(s,task.job_id,org,rid,lock=True)
            if r.status!='compiled': r.status='failed' if task.attempts>=task.max_attempts else 'queued'; r.error=str(e)[:1000]
        raise


def current_for(r):
    if r.status!='compiled': raise ValueError('Composition is not complete')
    current,_=examine(r.job_id,r.org_id)
    if current['fingerprint']!=r.snapshot['examiner']['fingerprint']: raise ValueError('Source data changed; generate a new revision')
    if not current['can_prepare_execution']: raise ValueError('Examiner has unresolved material findings')
    return current


def approval(s,r):
    return next((e for e in reversed(events(s,r)) if e.kind=='execution_approved'),None)


def approve_execution(jid,org,rid,actor,note):
    if not actor or not note.strip(): raise ValueError('Authenticated reviewer and consolidated review acknowledgement required')
    with session_scope() as s:
        r=record(s,jid,org,rid,lock=True)
        current_for(r)
        if 'execution.zip' not in r.artifacts: raise ValueError('No execution candidate exists')
        read_blob(r,r.artifacts['execution.zip'])
        for name,meta in r.artifacts.items():
            if name.startswith('execution-'): read_blob(r,meta)
        existing=approval(s,r)
        if existing: return existing.id
        e=SubmissionEvent(revision_id=r.id,org_id=org,actor=actor[:300],kind='execution_approved',
                          basis={'fingerprint':r.snapshot['examiner']['fingerprint'],'archive_sha256':r.artifacts['execution.zip']['sha256']},note=note.strip()[:2000])
        s.add(e); s.flush(); return e.id


def verify_execution_copy(expected,uploaded):
    """Detect obvious replacement/reordering on text PDFs. Wet-signature scans may not be machine-verifiable.
    This is not a cryptographic or identity/signature check. Signed PDF bytes are retained untouched.
    """
    with fitz.open(stream=expected,filetype='pdf') as src, fitz.open(stream=uploaded,filetype='pdf') as signed:
        if signed.needs_pass or len(src)!=len(signed): raise ValueError('Executed volume page count differs from execution copy or is encrypted')
        # Text preservation is a guard against changed prices and missing pages. Image-only signatures/scans need attestation.
        from difflib import SequenceMatcher
        scans=[]; pages={}
        for i,(a,b) in enumerate(zip(src,signed),1):
            at=' '.join(a.get_text().split()); bt=' '.join(b.get_text().split())
            if not at or not bt:
                # image-only on either side (a scan, a signed print, an image page): compared visually instead
                score=visual_similarity(a,b)
                if score is None: pages[i]='not established'; scans.append(i); continue
                if score<.55: raise ValueError(f'Executed volume page {i} does not visually match the execution copy (similarity {score:.2f})')
                pages[i]='visual match' if score>=.8 else 'visual: partly established'
                if score<.8: scans.append(i)
                continue
            pages[i]='text'
            if at and bt:
                # Extra signature text is acceptable; changing or removing original text is not.
                ratio=SequenceMatcher(None,at,bt,autojunk=False).ratio() if len(at)<10000 and len(bt)<12000 else (1 if at in bt else 0)
                if at not in bt and ratio<.97: raise ValueError(f'Executed volume page {i} differs materially from execution copy')
                # Check existing numbers (including dates and prices) weren't replaced.
                old=Counter(re.findall(r'\d[\d,.]*',at)); new=Counter(re.findall(r'\d[\d,.]*',bt))
                if any(new[k]<v for k,v in old.items()): raise ValueError(f'Executed volume page {i} has changed numeric content')
        return {'pages':len(signed),'scan_pages':scans,'page_methods':{str(k):v for k,v in pages.items()},
                'method':'text and numbers where readable; page images otherwise; signatures attested by the releasing person (not cryptographically verified)'}


def visual_similarity(a,b,w=48):
    """Correlation of small blurred greyscale renderings of two pages (1 = the same page). Signatures and stamps change a
    small area and barely move it; a substituted page does. None when a page cannot be rendered."""
    try:
        def thumb(p):
            z=w/max(p.rect.width,1); pix=p.get_pixmap(matrix=fitz.Matrix(z,z),colorspace=fitz.csGRAY,alpha=False)
            h=int(round(w*p.rect.height/max(p.rect.width,1)))
            if pix.width!=w or pix.height!=h:
                pix=fitz.Pixmap(pix,w,h,None) if hasattr(fitz.Pixmap,'__init__') else pix
            return list(pix.samples)[:w*h],pix.width,pix.height
        x,wa,ha=thumb(a); y,wb,hb=thumb(b)
        n=min(len(x),len(y))
        if n<100: return None
        x,y=x[:n],y[:n]
        mx=sum(x)/n; my=sum(y)/n
        vx=sum((v-mx)**2 for v in x); vy=sum((v-my)**2 for v in y)
        if vx<1e-6 and vy<1e-6: return 1.0 if abs(mx-my)<8 else 0.0
        if vx<1e-6 or vy<1e-6: return 0.0
        return sum((p-mx)*(q-my) for p,q in zip(x,y))/((vx*vy)**.5)
    except Exception:  # noqa: BLE001
        return None


def finalise(jid,org,rid,actor,files,note):
    if not actor or not note.strip(): raise ValueError('Authenticated final reviewer and execution attestation required')
    with session_scope() as s:
        r=record(s,jid,org,rid,lock=True); current_for(r)
        ap=approval(s,r)
        if not ap: raise ValueError('Approve execution copy first')
        if any(e.kind=='final_released' for e in events(s,r)): raise ValueError('Final release already recorded; generate a new revision to replace it')
        volumes=r.snapshot['manifest']['execution_volumes']; expected={v['name']:v for v in volumes}
        if set(files)!=set(expected): raise ValueError('Upload exactly the approved volumes using their volume names')
        checks={}; metas={}
        for name,raw in files.items():
            if not raw or len(raw)>150*1024*1024: raise ValueError('Executed volume is empty or exceeds 150 MB')
            original=read_blob(r,r.artifacts['execution-'+name]); checks[name]=verify_execution_copy(original,raw)
            metas[name]=persist_blob(r,'final-'+name,raw)
        archive=persist_blob(r,'final.zip',make_zip(files))
        e=SubmissionEvent(revision_id=rid,org_id=org,actor=actor[:300],kind='final_released',basis={'execution_approval_id':ap.id,'fingerprint':ap.basis['fingerprint'],'volumes':metas,'archive':archive,'checks':checks},note=note.strip()[:2000]); s.add(e); s.flush(); return e.id


def download(jid,org,rid,name):
    with session_scope() as s:
        r=record(s,jid,org,rid)
        if r.status!='compiled': raise ValueError('Composition is not complete')
        if name.startswith('draft') and name in r.artifacts: return read_blob(r,r.artifacts[name])
        if name.startswith('execution') and name in r.artifacts:
            current_for(r)
            if not approval(s,r): raise ValueError('Execution copy has not been approved')
            return read_blob(r,r.artifacts[name])
        if name in ('diagnostics.json','information-utilisation.json'):  # review only: read from the stored draft pack
            import zipfile as _z
            z=_z.ZipFile(io.BytesIO(read_blob(r,r.artifacts['draft.zip'])))
            return z.read('review/independent-quality-report.json' if name=='diagnostics.json' else 'review/information-utilisation.json')
        if name=='signing-guide.pdf':
            from . import execution as xe
            current_for(r)
            if not approval(s,r): raise ValueError('Execution copy has not been approved')
            st=xe.state(s,r,r.snapshot['examiner']['fingerprint'])
            return xe.signing_guide(r,st['placements'],st['requirements'],st['summary'])
        if name.startswith('signed-volume-') and name in r.artifacts:
            from . import execution as xe
            current_for(r)
            st=xe.state(s,r,r.snapshot['examiner']['fingerprint'])
            if not st['valid'] or name not in (st['valid']['event'].basis.get('signed') and {'signed-'+k for k in st['valid']['event'].basis['signed']} or set()):
                raise ValueError('The signing authorisation for these volumes is no longer valid')
            return read_blob(r,r.artifacts[name])
        final=next((e for e in reversed(events(s,r)) if e.kind=='final_released'),None)
        if final and (name=='final.zip' or name.startswith('final-volume-')):
            current_for(r)
            meta=final.basis['archive'] if name=='final.zip' else final.basis['volumes'].get(name[len('final-'):])
            if meta: return read_blob(r,meta)
        raise LookupError('Artefact not found')


def release_signed(jid,org,rid,actor,note):
    """Build 6: release the volumes Studio signed on a valid electronic authorisation. Externally executed requirements
    (sworn, witnessed, certified) must each have their executed document on file first."""
    from . import execution as xe
    with session_scope() as s:
        r=record(s,jid,org,rid)
        current_for(r)
        st=xe.state(s,r,r.snapshot['examiner']['fingerprint'])
        v=st['valid']
        if not v or v['event'].basis.get('method')!='electronic_image' or not v['event'].basis.get('signed'):
            raise ValueError('No valid authorisation to sign through Studio for this revision')
        done={e.basis.get('key') for e in st['externals']}
        need=[q for q in st['requirements'] if q['key'] in ('commissioner','certified_copy','witness') and q['key'] not in done]
        if need: raise ValueError('Upload the externally executed documents first: '+', '.join(q['label'] for q in need))
        files={k:read_blob(r,m) for k,m in v['event'].basis['signed'].items()}
    return finalise(jid,org,rid,actor,files,note)


def attach_security(jid,org,actor,filename,raw):
    """The issued tender security (bank guarantee or insurance bond), obtained from the external provider, attached to
    the workspace's tender. The examiner then reads it like any other original, and the compositor inserts it."""
    if not raw or raw[:5]!=b'%PDF-': raise ValueError('Upload the issued guarantee as a PDF')
    from .documents import store_upload
    with session_scope() as s:
        j,c,t=owned(s,jid,org); tid=t.id
    did=store_upload('tender',tid,filename or 'tender-security.pdf',raw)
    with session_scope() as s:
        d=s.get(Document,did)
        with fitz.open(stream=raw,filetype='pdf') as g: d.page_count=len(g); d.pages=[p.get_text() for p in g]
        d.doc_type,d.status,d.type_method,d.confirmed_by='tender_security','extracted','confirmed',(actor or '')[:300]
    return did
