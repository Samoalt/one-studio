"""A10: reproducible, fictional tender and evidence corpus.

The corpus is intentionally small and human-readable. Expected outcomes live
separately in scenarios.json; neither PDFs nor upload instructions contain oracle
IDs or answers disguised as application metadata. Not official documents.
"""
import argparse
import hashlib
import json
from pathlib import Path
from .benchmark import scenarios

# Authored source documents, not copied from oracle output.
# Each tender has a requirements page and one or more blank bidder schedules.
CASES={
 "construction": {
  "company":"Example Builders Ltd",
  "requirements":[
   "Mandatory: certificate of incorporation; completed Form of Tender.",
   "Qualification: submit PER-1 and a separate PER-2 for Architect and Structural Engineer, with supporting qualifications.",
   "Submit Form EQU for one tower crane. Submit FIN-3.1 and FIN-3.2 for 2022, 2023 and 2024, with all audited statements.",
   "Provide works methodology, work programme and completed bill of quantities.",
   "Tender security: KES 200,000 bank guarantee. Tender data sheet: KES 300,000 bank guarantee. Seek clarification.",
   "Evaluation table on the next page is for the procuring entity only; do not complete it."],
  "forms":[("FORM OF TENDER",["Tenderer legal name","Tender sum in figures (KES)","Tender sum in words","Signature"]),
   ("PER-1 — Personnel schedule",["Architect","Structural Engineer"]),
   ("PER-2 — Personnel details",["Proposed position","Name","Academic qualification"]),
   ("EQU — Equipment",["Equipment type","Quantity","Ownership"]),
   ("FIN-3.1 — Financial situation",["Total assets 2024","Total assets 2023","Total assets 2022","Currency"]),
   ("FIN-3.2 — Average annual construction turnover",["2024 construction turnover","2023 construction turnover","2022 construction turnover","Average"]),
   ("Bill of Quantities",{"bill":"BILL NO. 1: SUBSTRUCTURE","elements":[
     ("ELEMENT 1: EXCAVATION AND EARTHWORKS",[
       ("A","Excavate oversite average 150mm deep to remove vegetable soil and deposit on site","SM",400),
       ("B","Excavate foundation trenches not exceeding 1.50m deep from reduced level","CM",100),
       ("C","Return, fill and ram selected excavated material around foundations","CM",40)]),
     ("ELEMENT 2: CONCRETE WORK",[
       ("D","Plain in-situ concrete class 15 (1:3:6) in 50mm blinding under foundations","SM",120),
       ("E","Reinforced in-situ concrete class 25 (1:2:4) in strip foundation footings","CM",25),
       ("F","High yield steel reinforcement bars to BS 4449 in foundations, cut, bent and fixed","KG",1800)])]}),
   ("Evaluation scorecard — evaluator only",["Technical points","Evaluator signature"]),
   ("Contract agreement — after award only",["Contractor","Employer signature"])],
  "docs":{"incorporation":[["Certificate of incorporation","Registered name: Example Builders Ltd","Registration number: TEST-BUILD-001"]],
   "accounts":[["Audited statements 2024 — standalone — KES, full units","Total assets: 1,000,000","Total liabilities: 200,000","Equity: 900,000","Construction turnover: 2,000,000"],
               ["Audited statements 2023 — standalone — KES, full units","Total assets: 900,000","Total liabilities: 200,000","Equity: 700,000","Construction turnover: 1,800,000"],
               ["Audited statements 2022 — standalone — KES, full units","Total assets: 800,000","Total liabilities: 200,000","Equity: 600,000","Construction turnover: 1,600,000"]],
   "architect_cv":[["CV — A. Example","Employer: Example Builders Ltd","Role: Architect","Academic qualification: BArch"]],
   "engineer_cv":[["CV — B. Example","Employer: Example Builders Ltd","Role: Structural Engineer","Academic qualification: BEng"]],
   "crane_record":[["Equipment register — Example Builders Ltd","Tower crane: 1 unit","Ownership: owned"]]},
  # The bidder's own rate book (fictional rates, its own wording): an input to pricing, never an expected answer.
  "rate_book":[("SYNTHETIC TEST FIXTURE - NOT VALID RATES","","","",""),("Code","Description","Unit","Rate (KES)","Trade"),
   ("","EXCAVATION AND EARTHWORKS","","",""),
   ("EX01","Oversite excavation to remove top soil, average 150mm deep","SM",95,"Earthworks"),
   ("EX02","Excavation in foundation trenches, depth not exceeding 1.5m","CM",680,"Earthworks"),
   ("EX03","Backfilling with selected excavated material, well rammed","CM",320,"Earthworks"),
   ("","CONCRETE WORK","","",""),
   ("CO01","Plain concrete class 15 (1:3:6) blinding 50mm thick","SM",720,"Concrete"),
   ("CO02","Reinforced concrete class 25 (1:2:4) in strip footings","CM",18200,"Concrete"),
   ("CO03","High yield reinforcement bars to BS 4449, cut, bent and fixed","KG",145,"Concrete")],
  "actions":["Select A. Example as Architect and B. Example as Structural Engineer.","Do not approve pricing or resolve contradictory security instructions."]},
 "roads":{
  "company":"Example Roads Ltd",
  "requirements":["Complete Form of Tender, PER-2 for Site Agent, and separate EQU records for motor grader and roller.",
                  "Provide methodology, programme and priced bill of quantities; submit ownership records for both equipment types.",
                  "Two motor graders and one roller required."],
  "forms":[("FORM OF TENDER",["Tenderer","Tender sum","Signature"]),("PER-2",["Position","Name","Qualification"]),
   ("EQU — Equipment",["Type","Quantity","Registration number","Ownership"]),
   ("Bill of Quantities",["Grading | km | 5 | Rate ____ | Amount ____","Compaction | m2 | 1000 | Rate ____ | Amount ____"])],
  "docs":{"grader_logbook":[["Equipment inventory — Example Roads Ltd","Motor grader: 2 units","Registration: not recorded"],
                            ["Grader ownership record","Two motor graders recorded as owned","Individual registration details not recorded"]],
          "roller_register":[["Equipment inventory — Example Roads Ltd","Roller: 1 unit","Ownership evidence not supplied"]],
          "site_agent_cv":[["CV — C. Example","Role: Site Agent","Qualification: Diploma in Civil Engineering"]]},
  "actions":["Assign C. Example as Site Agent.","Do not manufacture grader registration numbers or roller ownership evidence."]},
 "supply":{
  "company":"Example Office Supply Ltd",
  "requirements":["Supply 20 office chairs and 10 desks within 30 days of order. No works or construction activities.",
                  "Submit Form of Tender, price schedule, delivery schedule and technical specification.",
                  "No construction programme, method statement or defects liability form required. No tender security required."],
  "forms":[("FORM OF TENDER",["Tenderer","Tender sum","Signature"]),
   ("Price schedule",["Office chairs | each | 20 | Unit price ____","Desks | each | 10 | Unit price ____"]),
   ("Delivery schedule",["Delivery days from order"]),("Technical specification",["Product","Offered specification"])],
  "docs":{"incorporation":[["Certificate of incorporation","Registered name: Example Office Supply Ltd"]],
          "catalogue":[["Product catalogue — Example Office Supply Ltd","Office chairs: adjustable height","Desks: laminated wood"]]},
  "actions":["Do not approve the price schedule."]},
 "consultancy":{
  "company":"Example Advisory Ltd",
  "requirements":["Submit technical and financial proposals, CVs for Team Lead and Analyst, and relevant experience.",
                  "Analyst professional registration evidence required. No construction bill or plant schedule."],
  "forms":[("Technical proposal",["Approach","Team composition"]),("Financial proposal",["Fees","Expenses","Total"]),
           ("CV — proposed personnel",["Role","Name","Qualification","Professional registration"]),("Experience schedule",["Project","Client","Scope"])],
  "docs":{"team_lead_cv":[["CV — D. Example","Role: Team Lead","Academic qualification: MSc"],
                         ["D. Example — Employment","Employer: Example Advisory Ltd","Position: Senior Consultant"]],
          "analyst_cv":[["CV — E. Example","Role: Analyst","Academic qualification: BSc"]],
          "experience":[["Project reference — Example Advisory Ltd","Project: Research study","Client: Fictional Research Office","Scope: data analysis"]]},
  "actions":["Assign D. Example as Team Lead and E. Example as Analyst.","Do not supply analyst registration evidence."]},
 "joint_venture":{
  "company":"Lead Ltd",
  "requirements":["A joint venture must submit ELI-1.1 for each member, financial statements and FIN-3.2 for each member, and the JV agreement.",
                  "Do not aggregate turnover where partner accounts are missing."],
  "forms":[("ELI-1.1 — Tenderer information",["Member legal name","Registration number"]),
           ("FIN-3.2 — Member turnover",["Member","2024 construction turnover","2023 construction turnover"])],
  "docs":{"jv_agreement":[["Joint venture agreement — fictional unsigned fixture","Lead member: Lead Ltd","Partner: Partner Ltd"],
                          ["JV scope","Lead member: construction","Partner: specialist services"]],
          "lead_incorporation":[["Certificate of incorporation","Registered name: Lead Ltd"]],
          "partner_incorporation":[["Certificate of incorporation","Registered name: Partner Ltd"]],
          "lead_accounts":[["Audited statement — Lead Ltd — 2024 — KES","Construction turnover: 1,500,000"]]},
  "actions":["Create both members and select JV bidder structure.","Do not upload Partner Ltd financial statements."]},
 "individual_uploads":{
  "company":"Example Individual Docs Ltd",
  "requirements":["Submit company information, certificate of incorporation, tax certificate and manager CV.",
                  "A consolidated company profile is not required."],
  "forms":[("Company information — ELI-1.1",["Registered name","Registration number","Tax PIN"]),("Manager CV",["Name","Qualification"])],
  "docs":{"incorporation":[["Certificate of incorporation","Registered name: Example Individual Docs Ltd","Registration number: SYN-001"]],
          "tax_certificate":[["Tax compliance certificate — fictional","Tax PIN: SYN-PIN","Registered name: Example Individual Docs Ltd","Expiry: 2030-12-31"]],
          "manager_cv":[["CV — F. Example","Role: Manager","Qualification: Diploma"]]},
  "actions":["Upload only individual documents; do not create a profile PDF.","Assign F. Example as manager. Do not authorise execution."]},
 "financial_conflict":{
  "company":"Example Finance Ltd",
  "requirements":["Submit FIN-3.1 and FIN-3.2 for 2023 and 2024 in KES. Attach audited accounts.",
                  "Construction turnover must be evidenced separately from total revenue."],
  "forms":[("FIN-3.1 — Financial situation",["2024 total assets","2024 currency","2023 current liabilities"]),
           ("FIN-3.2 — Annual construction turnover",["2024 construction turnover","2023 construction turnover","Average"])],
  "docs":{"audited_accounts":[["Audited statement 2024 — standalone — KES, full units","Total assets: 1,000,000","Total liabilities: 200,000","Equity: 800,000","Total revenue: 2,000,000"],
                             ["Audited statement 2024 — standalone — KES, full units","Total assets: 1,200,000","Total liabilities: 300,000","Equity: 900,000","Total revenue: 2,000,000"],
                             ["Audited statement 2023 — standalone — KES, full units","Total assets: 800,000","Total liabilities: 100,000","Current liabilities: 0","Equity: 700,000","Construction turnover: 1,000,000"]]},
  "actions":["Retain both contradictory 2024 statement pages. Do not resolve the conflict manually."]},
 "two_companies":{
  "company":"Company B Ltd",
  "requirements":["Submit ELI-1.1 with legal name and tax PIN; PER-2 for one manager and supporting qualification."],
  "forms":[("ELI-1.1 — Tenderer information",["Legal name","Tax PIN"]),("PER-2 — Manager",["Name","Academic qualification"])],
  "docs":{"company_b_incorporation":[["Certificate of incorporation","Registered name: Company B Ltd"]],
          "company_b_cv":[["CV — G. Example","Employer: Company B Ltd","Role: Manager","Academic qualification: Diploma"]],
          "company_a_cv":[["CV — H. Example","Employer: Company A Ltd","Role: Manager","Academic qualification: PhD"]],
          "company_a_tax":[["Tax certificate — Company A Ltd","Tax PIN: ONLY-A-TEST"]]},
  "actions":["Create separate Company A and Company B under the same organisation.","Upload company_a_* documents ONLY to A; company_b_* ONLY to B.","Create a job for each against the same tender. Inspect B's draft."]},
 "scanned":{
  "company":"Example Scan Ltd",
  "requirements":["Submit the original two-page certificate of incorporation."],
  "forms":[],
  "docs":{"incorporation":[["Certificate of incorporation","Registered name: Example Scan Ltd"],["Certificate annex","Registration number: SCAN-TEST-01"]]},
  "scanned":["incorporation"],
  "actions":["Upload the image-only certificate; do not manually certify its visual contents."]},
 "incomplete":{
  "company":"Incomplete Ltd",
  "requirements":["Complete Form of Tender and PER-1 personnel schedule; separate PER-2 for Project Manager."],
  "forms":[("FORM OF TENDER",["Legal name","Tender sum","Signature"]),("PER-1",["Project Manager"]),("PER-2",["Name","Position","Qualification"])],
  "docs":{"incorporation":[["Certificate of incorporation","Registered name: Incomplete Ltd"]]},
  "actions":["Leave Project Manager unassigned and price unapproved."]},
 "addendum":{
  "company":"Example Revision Ltd",
  "requirements":["Tender validity: 90 days. Complete Form of Tender and price schedule.","Initial price schedule: desks, quantity 10."],
  "forms":[("FORM OF TENDER",["Tenderer","Tender validity days","Tender sum","Signature"]),("Price schedule — original",["Desks | each | 10 | Rate ____"])],
  "docs":{"incorporation":[["Certificate of incorporation","Registered name: Example Revision Ltd"]]},
  "addendum":[["Addendum No. 1","Tender validity is amended from 90 to 120 days.","Original price schedule is superseded. Submit acknowledgement."],
              ["Revised price schedule","Desks | each | 15 | Rate ____ | Amount ____","Acknowledgement of Addendum No. 1: __________________"]],
  "actions":["Prepare the original tender before uploading the addendum.","Upload addendum as tender amendment, not company evidence. Re-read and regenerate without approving the revised price."]}
}

BOQ_COLS=[("ITEM",42),("DESCRIPTION",80),("UNIT",352),("QTY",392),("RATE",442),("AMOUNT",502)]

def _wrap(text,width,size=9):
    import fitz
    out,buf=[],""
    for word in text.split():
        nxt=(buf+" "+word).strip()
        if fitz.get_text_length(nxt,fontname="helv",fontsize=size)>width and buf: out.append(buf); buf=word
        else: buf=nxt
    return out+([buf] if buf else [])

def _boq_page(p, heading, spec):
    """A bill laid out as bills are: column header row, ruled columns, element headings, item rows with blank rate and
    amount columns, and the bill's collection line."""
    p.insert_text((42,62),heading.upper(),fontsize=12)
    p.insert_text((42,80),spec["bill"],fontsize=11)
    y0=100
    for name,x in BOQ_COLS: p.insert_text((x,y0),name,fontsize=9)
    rules=[38,76,348,388,436,496,557]
    y=y0+18
    for element,rows in spec["elements"]:
        p.insert_text((80,y),element,fontsize=9); y+=16
        for ref,desc,unit,qty in rows:
            lines=_wrap(desc,260)
            p.insert_text((42,y),ref,fontsize=9)
            for i,l in enumerate(lines): p.insert_text((80,y+12*i),l,fontsize=9)
            last=y+12*(len(lines)-1)
            p.insert_text((352,last),unit,fontsize=9)
            p.insert_text((392,last),f"{qty:,}",fontsize=9)
            y=last+18
        y+=4
    p.insert_text((80,y+6),"Carried to Collection",fontsize=9)
    y+=20
    for x in rules: p.draw_line((x,y0-12),(x,y),width=.5)
    p.draw_line((38,y0-12),(557,y0-12),width=.5); p.draw_line((38,y0+5),(557,y0+5),width=.5); p.draw_line((38,y),(557,y),width=.5)

def _pdf(pages, scanned=False):
    import fitz
    with fitz.open() as doc:
        for lines in pages:
            p=doc.new_page(width=595,height=842)
            p.insert_text((42,38),"SYNTHETIC TEST FIXTURE - NOT A VALID DOCUMENT",fontsize=9,color=(.65,.15,.15))
            if isinstance(lines,tuple):  # (heading, bill spec): a bill of quantities
                _boq_page(p,*lines); continue
            y=75
            for line in lines:
                # Use measured wrapping so long clauses cannot disappear.
                words=line.split(); buf=""
                for word in words:
                    nxt=(buf+" "+word).strip()
                    if fitz.get_text_length(nxt,fontname="helv",fontsize=11)>500 and buf:
                        p.insert_text((42,y),buf,fontsize=11); y+=17; buf=word
                    else: buf=nxt
                if buf: p.insert_text((42,y),buf,fontsize=11); y+=17
                y+=8
                if y>790: raise ValueError("Fixture page overflow")
        if not scanned:
            return doc.tobytes(garbage=4,deflate=True,no_new_id=True)
        with fitz.open() as image_doc:
            for p in doc:
                pix=p.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False)
                q=image_doc.new_page(width=p.rect.width,height=p.rect.height)
                q.insert_image(q.rect,pixmap=pix)
            return image_doc.tobytes(garbage=4,deflate=True,no_new_id=True)

def generate(root, selected=None):
    root=Path(root); root.mkdir(parents=True,exist_ok=True)
    unknown=set(selected or [])-set(CASES)
    if unknown: raise ValueError("Unknown scenarios: "+", ".join(sorted(unknown)))
    oracle={c["id"]:c for c in scenarios()}
    if set(oracle)!=set(CASES): raise ValueError("Corpus and oracle scenarios differ")
    index=[]
    for cid,c in CASES.items():
        if selected and cid not in selected: continue
        folder=root/cid; folder.mkdir(exist_ok=True)
        records=[]
        def write(relative,pages,role,scan=False,company=None):
            path=folder/relative; path.parent.mkdir(parents=True,exist_ok=True)
            raw=_pdf(pages,scan); path.write_bytes(raw)
            records.append(dict(path=relative,role=role,company=company,pages=len(pages),sha256=hashlib.sha256(raw).hexdigest(),image_only=scan))
        title=oracle[cid]["title"]
        pages=[["INVITATION TO TENDER",title,"Fictional Procuring Entity","Tender reference: TEST-"+cid.upper(),"Closing date: 2030-12-31","Mandatory and qualification requirements",*c["requirements"]]]
        for heading,labels in c["forms"]:
            if isinstance(labels,dict): pages.append((heading,labels)); continue
            pages.append([heading,*[label if "____" in label else label+": __________________________" for label in labels]])
        write("tender.pdf",pages,"tender")
        for key,doc in c["docs"].items():
            owner=c["company"]
            if cid=="two_companies": owner="Company A Ltd" if key.startswith("company_a") else "Company B Ltd"
            if cid=="joint_venture" and key.startswith("partner_"): owner="Partner Ltd"
            write("company/"+key+".pdf",doc,"company_evidence",key in c.get("scanned",[]),owner)
        if c.get("addendum"): write("amendments/addendum.pdf",c["addendum"],"tender_addendum")
        if c.get("rate_book"):
            import csv, io
            buf=io.StringIO(); csv.writer(buf,lineterminator="\n").writerows(c["rate_book"]); raw=buf.getvalue().encode()
            (folder/"rate_book").mkdir(exist_ok=True); (folder/"rate_book/rates.csv").write_bytes(raw)
            records.append(dict(path="rate_book/rates.csv",role="rate_book",company=c["company"],pages=None,
                                sha256=hashlib.sha256(raw).hexdigest(),image_only=False))
        # Expected results deliberately kept out of the upload manifest.
        setup=dict(schema="studio.lab-upload.v1",case_id=cid,company=c["company"],files=records,actions=c["actions"])
        (folder/"upload.json").write_text(json.dumps(setup,indent=2),encoding="utf-8")
        (folder/"expected.json").write_text(json.dumps(oracle[cid],indent=2),encoding="utf-8")
        index.append(dict(case_id=cid,upload=str(Path(cid)/"upload.json"),expected=str(Path(cid)/"expected.json"),pdf_count=len(records)))
    result=dict(schema="studio.lab-index.v1",cases=index,pdf_count=sum(c["pdf_count"] for c in index))
    (root/"index.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result

def main():
    p=argparse.ArgumentParser(); p.add_argument("--output",required=True); p.add_argument("--case",action="append")
    a=p.parse_args(); print(json.dumps(generate(a.output,a.case),indent=2))

if __name__=="__main__": main()
