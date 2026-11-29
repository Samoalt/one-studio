# Build 6 — final integration and product acceptance (1.7.0)

The Complete Journey interface is now the product. It runs on **http://127.0.0.1:3200** with your existing database;
legacy Studio on 3100 is not touched.

## What is in 1.7.0

| Area | What it does |
| --- | --- |
| Public landing, sign-up, log-in, onboarding | Real accounts. A new contractor signs up, names the office, and goes straight to the wizard with the files they dropped on the landing page. |
| Home | Greeting, the composer, real projects with their status ("AutoCompile running", "3 need you", "Working draft ready"). Workspaces prepared earlier in the office (Kajiado) appear here automatically, unchanged. |
| Preparation wizard | Uploads the real tender and company files, records how you bid, who signs, the litigation answer and what Studio should prepare. |
| AutoCompile | Drives the existing engines in order and writes what it did, step by step: reads the tender, reads the company, opens the workspace and applies your wizard answers (only those), fills the forms, checks the evidence, prices the BoQ, drafts the technical proposal, examines and composes the working tender. When a question only you can answer comes up, that branch stops and asks; the rest carries on. New documents or answers redo only what depends on them. Pause and resume. |
| Project workspace | Every tab reads the real records: Submission (real pages, section thumbnails, examiner findings per part), Tender, Company (people and standard CVs), Requirements, Forms (with Studio's questions to answer), Commercial, Technical, Examiner, Execution, Instructions. Deep editing opens the office page in place. |
| Action Centre | Everything waiting for you across companies and tenders, including signing requests addressed to you. |
| Your office | The full professional back office (Company Master, evidence library, pricing, technical, Submission Studio, rate books, price library, organisation), inside the same frame. |
| Stamps & signatures | Per legal company: stamp, seal, signature and initials specimens per signatory, powers of attorney, board resolutions, authorised representatives with authority, limits and expiry. Stored by hash outside the web root, versioned, shown only as watermarked specimens, every view and use logged. Administrators manage; only the signatory authorises their own signature. |
| Execution requirements | Read from the tender's own words (sign and stamp, initial every page, witness, Commissioner for Oaths, certified copies, power of attorney, handwritten-only, electronic permitted) and shown as examiner actions. |
| Execution mode | In Submission Studio after the consolidated review: every signature, stamp, initial and witness location found on the execution copy, adjustable by dragging; summary counts; sign through Studio (images applied by Studio, labelled as images, not a digital signature), print and sign (with a signing guide), or send to an authorised representative; upload externally executed documents; release. Authorisation is bound to the exact revision, positions and asset versions, and lapses on any material change. |
| Standard CV | Generated from the one Company Master record per person (the same record the tender's PER forms read), with company branding, sources on every line, identity numbers never printed, "evidence to add" listed, corporate officers flagged. |
| Branding | Company logo, colours and letterhead line for CVs and company documents; never applied to the wording or structure of prescribed tender forms. |

The legacy CV builder (alternative-studio, Personnel 4.2/4.3) was audited first. Its rules were kept (no invented
qualifications; a director is not a technical nominee because a CR12 names them; working copies only). Its separate
`ci40_people` table was not ported: one person, one record, in the Company Master.

## Step by step on your Mac

You are already in the `one-studio` folder in Terminal.

**1. Update and restart** (one command)

```bash
git pull && docker compose up -d --build
```

**2. Open Studio**: http://127.0.0.1:3200 — log in with your existing account. Kajiado is on the home page.

**3. (For the execution test) add PAVICON's signing identity**: Your office → Companies → PAVICON → Stamps & signatures.
Add yourself as an authorised representative using your Studio e-mail, upload a stamp image and your signature and
initials images (PNG or JPG).

**4. Put the acceptance documents in place.** On your Desktop make this folder structure and copy the PDFs in:

```
acceptance/inbox/B/tender/     a tender for a brand-new contractor
acceptance/inbox/B/company/    that contractor's individual documents (CR12, KRA PIN, TCC, NCA, CVs, accounts…)
acceptance/inbox/C/tender/     a materially different tender for PAVICON (roads or supplies)
acceptance/inbox/D1/tender/    tender 1 for the consultancy test
acceptance/inbox/D1/company/   company 1's documents
acceptance/inbox/D2/tender/    tender 2
acceptance/inbox/D2/company/   company 2's documents
```

Then copy them into Studio:

```bash
docker compose exec app mkdir -p /data/acceptance/inbox
docker compose cp ~/Desktop/acceptance/inbox/. app:/data/acceptance/inbox/
```

**5. Run the four scenarios** (replace the e-mail and password with your Studio login):

```bash
docker compose exec app python -m app.acceptance6 --email you@example.com --password 'your-password'
```

It prints each step as AutoCompile works. Each project may take a while with the real model; the limit is 60 minutes
per project (`--minutes 90` to allow more). To run only some: `--scenarios A,C`.

**6. Bring the results to your Desktop:**

```bash
docker compose cp app:/data/acceptance/results ~/Desktop/acceptance-results
```

Open `report.md` in the newest folder, then open the PDFs: the working tender (`draft-volume-01.pdf`), the examiner
report, the standard CVs (`cvs/`), the editable pack (`draft.zip`: populated forms and the priced BoQ) and the
technical proposal. Visual review is the point of this round.

**7. Also try by hand in the browser**: sign up as a new contractor in a private window; drop a tender on the landing
page; answer Studio's questions in the Forms tab; replace a document (＋ Documents in the project); watch only the
affected steps re-run; open Submission Studio → approve → Prepare for signing.

## Tested here (sandbox, mock model)

70 automated tests pass (one more needs LibreOffice and is skipped in the sandbox), including:

- Execution end to end: requirements read from the tender, placements found on the execution copy (signature, stamp
  and initials on every page), nobody signing for someone else, Studio applying the images, release blocked until the
  sworn and certified documents are uploaded, a moved signature lapsing the authorisation, a new company fact lapsing
  every authorisation.
- The standard CV from the Company Master (qualifications, registration, years, no identity numbers, evidence to add,
  corporate officer flag) and branding.
- The customer journey through the API: sign-up, a new contractor with individual documents, AutoCompile through to a
  composed working tender, Studio's questions answered, pause and resume, adoption of office workspaces without
  answering anything on the customer's behalf, and isolation between organisations.
- The interface clicked through in Chrome against a running Studio: landing → sign-up → onboarding → wizard with real
  uploads → AutoCompile → questions → working tender → examiner → office → Action Centre.

## Known limits (the defect register to start from)

1. AutoBonds API (tender security issue), wallet, subscriptions and payments: deferred as agreed. The security step
   remains a handoff and an examiner item.
2. Opportunities: no live listings or awards feed is connected; the page says so.
3. Further instructions typed to Studio are recorded on the project and shown to reviewers; the engines do not yet
   act on free text.
4. No Google sign-in or self-service password reset; administrators add people in Organisation.
5. A signature image placed by Studio is not a cryptographic digital signature. Where a tender demands one, the
   signatory applies it with their own certificate. Witness and Commissioner for Oaths execution happen outside
   Studio and are uploaded.
6. Signature, stamp and initial positions are found from the words on the page ("Signature", "Official stamp",
   "Witness" …). Forms that only draw an empty box with no label need a position added by hand.
7. Deep editing (field register, BoQ rates, programme, cover themes) still happens in the office pages, opened inside
   Studio; they use the earlier office styling.
8. Fonts come from Google Fonts: without internet the interface falls back to system fonts.
