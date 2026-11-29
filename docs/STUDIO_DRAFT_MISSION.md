# STUDIO_DRAFT_MISSION

> The current development mission (30 Nov 2026), verbatim from the product owner. It narrows `STUDIO_PRODUCT_MISSION.md` to one deliverable: the tender draft. The inventory against it is `DRAFT_ENGINEERING_INVENTORY.md`.

ONE STUDIO — Draft Document Engineering Mission

Yes. We should narrow our focus considerably.

Our immediate objective is to produce the best possible tender draft document from the original tender and all available company information.

Not the marketplace. Not project management. Not embedded finance. Not the entire contractor operating system.

Everything we engineer in this development phase should contribute directly to the quality, completeness, accuracy and presentation of the generated draft.

The draft is our acceptance test for the entire intelligence pipeline.

If we cannot see the intelligence reflected correctly in the final document, it does not matter how sophisticated the individual modules appear to be.

1. Define the ultimate output

Given two primary inputs:

* The original procuring entity’s tender document.
* All available company records, whether uploaded as a profile or individual documents.

Studio should produce a comprehensive, professionally formatted, editable tender submission draft that:

Dimension	Expected outcome
Completeness	Contains everything the tender requires
Accuracy	Uses the correct company and tender information
Relevance	Contains no unnecessary or irrelevant documents
Compliance	Follows the procuring entity’s requirements
Evidence	Includes available supporting documents
Financial integrity	Uses correctly interpreted and reconciled financial information
Commercial integrity	Contains a properly structured and priced BoQ
Technical quality	Includes a project-specific technical proposal
Consistency	Uses the same verified information throughout
Presentation	Looks like a professionally prepared tender
Transparency	Clearly identifies everything that remains outstanding
Editability	Allows a contractor to inspect, correct and complete the draft

The target is the maximum achievable draft using the available information, without fabricating information to create an illusion of completeness.

2. Engineer backwards from the final document

Instead of developing each module independently and hoping the outputs come together, we should define the ideal submission document and work backwards to establish what each engine must deliver.

The completed tender draft

Our primary acceptance benchmark

Document Composer & Quality Assurance

FormsComplete and accurate

EvidenceRelevant and attached

BoQCorrect and reconciled

Technical proposalTender-specific

DeclarationsPrepared for execution

Commercial commitmentsConsistent throughout

Requirements, matching and reasoning engine

Company Master

Tender Master

I would define 15 engineering missions, all focused exclusively on delivering this output.

A. Intelligence engineering

Mission 01 — Complete tender interpretation

Current problem: The Nyamache submission has a compliance index with only one requirement on page 6, despite the original document containing a substantial evaluation framework.

The system must understand the entire original tender before it starts preparing anything.

Engineer and firm up

* Full-document extraction, including scanned pages and tables.
* Section boundary detection.
* Mandatory evaluation requirements.
* Technical scoring and qualification requirements.
* Tender-specific instructions that modify standard templates.
* Required attachments and certification conditions.
* Submission structure and sequencing.
* Contractual commitments required at bidding stage.
* Contradictions, ambiguities and unresolved procuring entity placeholders.
* Addenda and amendments.

Required engine output

A structured Tender Master with separate registers for:

Register	Purpose
Requirements	Everything the bidder must satisfy
Forms	Everything the bidder must complete
Evidence	Everything the bidder must attach
Deliverables	Everything the bidder must produce
Commitments	Everything the bidder must agree to
Clarifications	Everything requiring interpretation or confirmation
Submission rules	How the final document must be assembled

Acceptance: A reviewer can compare the Tender Master against the original tender, requirement by requirement, without finding material omissions.

Mission 02 — Company Master completeness and integrity

Current problem: Information appears in some parts of the draft but not others. The same company information is being interpreted and used inconsistently.

For example, PAVICON’s contact information is available on its covering letter, but relevant fields remain blank elsewhere.

Engineer and firm up

Company Master must have structured records for legal identity, ownership, directors, authorised representatives, personnel, projects, financial statements, equipment, licences, banking facilities and supporting documents.

We need to ensure:

Control	Required behaviour
Entity resolution	Information is associated with the correct person, asset or company
Source hierarchy	Appropriate authoritative documents take precedence
Date awareness	Facts are interpreted within the correct period
Typed information	Revenue, assets, liabilities, addresses and qualifications are not interchangeable
Conflict resolution	Inconsistent records are surfaced
Evidence provenance	Every important fact links to its source
Reusability	All downstream modules consume the same canonical facts

We should run extraction across all documents, not depend on a company profile being available.

Acceptance: If a supported company fact exists anywhere in the supplied records, Studio can find it, interpret it correctly and reuse it consistently in every appropriate part of the draft.

Mission 03 — Requirements-to-output planning engine

This is the missing bridge between Tender Master and document generation.

Before generating the draft, Studio should know exactly what it intends to generate.

For every tender requirement, it must determine whether the response is:

* A completed form.
* An original supporting document.
* A newly generated document.
* A commercial commitment.
* A selection or declaration.
* A financial instrument.
* A combination of the above.

Example: personnel requirement

Requirement: Provide a qualified structural engineer.

PER-1 schedule entry

Individual PER-2

Professional CV

Academic certificates

Registration evidence

Experience references

Complete personnel evidence package

One requirement may produce several documents

This planning engine should generate the entire anticipated submission structure before document compilation begins.

Acceptance: Every required output has a reason for existing, and every applicable tender requirement has at least one planned response.

B. Forms engineering

Mission 04 — Form discovery and template classification

The current draft contains duplicate CON-2, FIN-3.2 and experience forms. It also includes a qualification evaluation table and an unrelated insurance investment form. These are observable in the contents on page 4.

We must firm up the distinction between recognising a form name and recognising an actual form.

Required classifications

Document type	Treatment
Actual bidder form	Include where applicable
Reference to a form	Link to canonical form
Continuation page	Merge into parent form
Evaluation table	Convert into compliance requirements
Example or sample	Exclude unless specifically required
Procuring entity form	Exclude from bidder completion
Post-award contract form	Exclude from bidding draft unless required
Alternative form	Select the applicable alternative
Irrelevant document	Reject

Acceptance: The output has no duplicate canonical forms, no unrelated documents and no missing required bidder forms.

Mission 05 — Form instance compiler

This is particularly important because we already developed much of this logic independently.

The problem is not always identifying the correct form. It is generating the correct number of instances.

Form	Compilation logic
ELI-1.1	One per applicable tenderer
ELI-1.2	Per relevant JV member
PER-1	Consolidated personnel schedule
PER-2	Per required personnel assignment
EQU	Per required equipment item or approved grouping
EXP-4.2(a)	Per qualifying selected contract
EXP-4.2(b)	Per relevant key activity and experience requirement
FIN-3.1	Appropriate financial periods
FIN-3.4	Applicable current contract commitments

The Nyamache draft contains one generic equipment form and one largely empty personnel résumé form, rather than a compiled set of responses to the tender’s requirements.

Acceptance: Form instance counts are driven by tender requirements and selected entities, not simply by the number of detected templates.

Mission 06 — The universal field completion engine

This is where I would go significantly deeper.

For every form, Studio should create a complete register of all fields that can be completed.

Not only obvious table cells and blank lines.

It must recognise:

Field type	Example
Inline placeholders	Name of tenderer within a declaration
Dotted lines	Authorised representative
Bracketed instructions	Insert tender reference
Table cells	Financial figures
Checkboxes	Litigation declarations
Mutually exclusive alternatives	Yes or No
Repeating rows	Directors, projects or equipment
Calculated fields	Average turnover
Conditional fields	JV membership
Signature fields	Signatory or witness
Dates	Tender date or certification date
Long-form answers	Relevant professional experience

Look at the generated certificate of independent tender determination. The signatory name appears later in the form, but the declaration body still contains placeholders.

The system knows the company name, procuring entity and tender reference. There is no reason for those supported fields to remain unresolved.

Every field needs a state

Verified answerSupported directly by source evidence

Derived answerCalculated or logically derived from verified facts

Proposed answerRequires contractor confirmation

Missing informationNo adequate source available

Not applicableApplicability rule has been established

Execution requiredSignature, stamp or formal authorisation

Acceptance: Every eligible field is accounted for, and every answer supported by available evidence is populated. Unsupported declarations are never automatically confirmed.

Mission 07 — High-quality form rendering

We should treat form content and form presentation as two separate engineering problems.

The answer engine should produce correct structured content. The rendering engine should place that content into the document.

We need two rendering modes.

Original form

Preserve the procuring entity’s original page and place answers accurately.

Faithfully reconstructed form

Improve readability and support dynamic content while preserving required wording and fields.

The system should decide which rendering mode is permitted by the tender, rather than apply one universal strategy.

We need to resolve awkward page breaks, repeated headings, tiny tables, orphan signature blocks, excessive whitespace and overflowing content.

Acceptance: Every form is readable, correctly populated, faithfully reproduced and professionally presented without changing its substantive meaning.

C. Content and evidence engineering

Mission 08 — Supporting evidence compilation

This is one of the most obvious gaps in the generated submission.

The current document contains forms, BoQ and a tender security placeholder, but no dedicated supporting evidence package.

Studio needs to assemble the actual documents behind the answers.

Requirement	Document generation or attachment
Incorporation	Original incorporation certificate
Ownership	Relevant CR12
Tax compliance	Valid tax compliance certificate
NCA qualification	Registration and practising licences
Financial capability	Audited financial statements
Personnel	CVs and qualification certificates
Equipment	Logbooks, ownership or hire evidence
Project experience	Completion certificates, contracts and references
Authorisation	Power of attorney or other required instrument
Financial resources	Bank letters or facility evidence

Where documents are available, attach them. Where they are unavailable, create an explicit insertion point and record what is missing in the internal draft report.

We also need to preserve full multi-page documents instead of extracting only the pages from which facts were retrieved, unless the tender permits extracts.

Acceptance: Every available, relevant supporting document is attached to the draft in its appropriate place, and every missing attachment is explicitly recorded.

Mission 09 — Personnel, CV and project experience generation

This should be a dedicated content-generation capability.

Personnel package

For each selected individual, Studio should generate the appropriate personnel schedule entry, résumé form and company-standard CV, supported by available academic and professional certificates.

Project experience package

For each selected project, Studio should generate a structured experience record containing the verified client, scope, contract value, dates, completion status and relevance to the current tender.

The system should be able to produce a professionally formatted project reference sheet if additional narrative is permitted.

Crucially, it should rank projects by relevance rather than simply select the highest-value projects.

Acceptance: Personnel and project experience sections demonstrate the strongest supported case for the contractor, while respecting every tender-specific qualification condition.

Mission 10 — Financial schedule engineering

The generated FIN-3.1 and FIN-3.2 show why this cannot be left entirely to AI.

The financial engine must understand:

Financial dimension	Required treatment
Financial period	Exact year and reporting dates
Currency	KES or other reporting currency
Scale	Units, thousands or millions
Statement type	Balance sheet, income statement or cash flow
Consolidation	Individual company versus group accounts
Revenue classification	Total revenue versus construction turnover
Assets and liabilities	Correct accounting categories
Derived calculations	Deterministic formulas
Sources of finance	Verified available resources
Commitments	Outstanding financial and contractual obligations

It should automatically calculate relevant averages, ratios and totals while checking the underlying figures for inconsistencies.

If an accounting equation does not reconcile, that is a review event, not an invitation for AI to invent a balancing number.

Acceptance: Every populated financial value is traceable to its original source and reporting period, calculated values reconcile, and anomalies are surfaced before compilation.

Mission 11 — Technical narrative generation engine

There are documents the company will not necessarily have in its existing records because they must be generated specifically for the tender.

These include methodology, programme of works, mobilisation plans, risk assessments and project-specific proposals.

The agent needs to identify every required narrative deliverable and generate it using the actual tender context.

Tender specifications

Scope and BoQ

Project duration

Company capabilities

Selected personnel

Selected equipment

Technical content agent

Generate specific responses to the evaluation criteria

Methodology

Work programme

Gantt chart

Quality plan

Safety plan

Risk register

Environmental plan

Mobilisation plan

We must distinguish between a newly proposed project-specific plan and an existing approved corporate policy. Studio can prepare the former but must not falsely represent it as the latter.

Acceptance: Every required technical narrative is present, relevant to the actual works and internally consistent with the tender’s duration, scope and proposed resources.

D. Commercial document engineering

Mission 12 — BoQ extraction, pricing and rendering

I would retain this as an isolated engineering workstream but make its approved output a mandatory input into the draft.

The current Nyamache draft demonstrates three distinct problems: identifying payable items, completing prices and reconciling the resulting document.

These should be solved separately.

Engine	Required output
BoQ extraction	Faithful structured representation of original bills
Classification	Correct distinction between payable and non-payable rows
Specification matching	Correct understanding of the item being priced
Rate engine	Supported proposed unit rates
Calculation engine	Deterministic quantities × rates
Hierarchy engine	Correct collections, bill totals and grand summary
Completeness engine	Every payable item accounted for
Rendering engine	Faithful priced BoQ in the required format

A key architectural rule

There should be a one-to-one correspondence between an original measurable BoQ item and its structured digital record.

The system must not lose items, silently change quantities, price descriptive text or double-count collection totals.

For example, in the generated draft on page 48, descriptions identifying the quantity surveyor and electrical/mechanical engineers have been assigned monetary amounts. This is a classification defect, not a pricing defect.

Acceptance: The priced document preserves the original BoQ structure, every payable item has a verified or proposed price status, and the grand summary reconciles with the underlying items.

Mission 13 — Global tender commitments and consistency engine

Certain values should never be independently generated by different modules.

There must be a canonical tender commitment record.

Commitment	Authoritative source
Company legal name	Company Master
Tender reference	Tender Master
Procuring entity	Tender Master
Tender sum	Approved BoQ
Amount in words	Deterministic conversion
Tender validity	Resolved tender requirements
Security amount	Resolved security requirements
Security validity	Resolved security requirements
Completion period	Tender requirements and approved programme
Authorised signatory	Verified company authorisation
Discounts	Contractor-approved commercial decision
Addenda	Confirmed addenda register
Bid arrangement	Contractor-approved bidding structure

The same value must flow into every document that references it.

Canonical Tender Sum

Single approved financial value

Form of Tender

Covering letter

BoQ grand summary

Amount in words

Financial proposal

Tender at a glance

If the tender sum changes in QS Studio, every dependent document should update or be flagged as stale.

Acceptance: No material inconsistencies exist between sections of the generated document.

E. Final document engineering

Mission 14 — The professional Submission Composer

This is where everything comes together.

We should preserve the good work demonstrated in the 130-page Nyamache draft while significantly improving document composition quality.

The desired document should include, where applicable:

Illustrative final tender structure — actual order controlled by the tender

01

Cover pageCompany branding and tender identity

02

Covering letterTender-specific, accurate and prepared for execution

03

Table of contentsAutomatically generated page references

04

Compliance indexRequirement-to-document mapping

05

Mandatory complianceStatutory documents and declarations

06

Company qualificationCompany information and supporting evidence

07

Financial capacityFinancial schedules and supporting accounts

08

PersonnelSchedules, CVs and certificates

09

EquipmentIndividual records and supporting evidence

10

Project experienceRelevant experience and proof of completion

11

Technical proposalMethodology, programme and plans

12

Financial proposalForm of Tender and priced BoQ

13

Tender securityIssued instrument or outstanding insertion point

14

Other requirementsTender-specific additional documents

Document quality standards

Feature	Required behaviour
Branding	Consistent company identity and approved letterhead
Typography	Professional hierarchy and readable tables
Pagination	Continuous and accurate numbering
Indexing	Correct page ranges for every included document
Navigation	Clickable contents and PDF bookmarks
Original attachments	Preserve their appearance and authenticity
Orientation	Correct handling of landscape and portrait pages
Page breaks	No orphan headings or isolated signature lines
Signatures	Correct spaces and controlled application
Stamps	Correct placement where required
Export	Editable source documents and compiled PDF
Inline viewing	Every page and component inspectable within Studio

The final draft should not look like a collection of automated system outputs. It should look like one professionally prepared tender.

Acceptance: The generated document is coherent, easy to navigate, editable through Studio and suitable for professional review.

Mission 15 — Independent output quality assurance

This is the final engineering mission, and it should not be optional.

We should build an agent whose entire responsibility is to review the generated output against the inputs.

It should effectively do what I did when comparing your two PDFs.

Seven independent audits

Audit	Question answered
Requirement audit	Is every required response represented?
Form audit	Are the correct forms present and populated?
Evidence audit	Are the supporting documents actually attached?
Factual audit	Are answers consistent with their source documents?
Commercial audit	Do financial commitments and BoQ totals reconcile?
Visual audit	Is every page legible and correctly rendered?
Assembly audit	Are sections, indexes, pagination and volumes correct?

The reviewer must examine the actual rendered PDF, including the visual appearance of its pages.

Checking that a field has a database value does not establish that the value has appeared correctly on the document.

Introduce a closed-loop correction process

An omitted statutory document should go back to the evidence engine. An incorrect financial value should go back to Company Master or the financial engine. A misplaced answer should go back to the renderer.

The assurance agent should not simply patch the PDF. That would conceal the underlying engineering defect.

Acceptance: The system produces an auditable quality report, resolves correctable defects and clearly differentiates genuine information gaps from system failures.

3. The most important engineering principle: three separate completeness measures

I think we have previously made the mistake of treating completeness as one number.

We need three separate measures.

Draft quality measurement

Illustrative scenario — not measured results from the Nyamache draft.

Tender requirement coverage

100%

All applicable requirements understood and represented.

Available information utilisation

100%

All usable information already supplied has been correctly consumed.

Actual submission readiness

78%

Some documents, approvals or information must still be provided.

Studio may produce an outstanding draft even when the company has not supplied everything necessary for a complete submission.

That is perfectly acceptable.

What is not acceptable is Studio failing to use information that it already possesses or failing to identify requirements that are clearly stated in the tender.

We should aim for 100% system coverage and 100% supported information utilisation, regardless of the customer’s actual readiness.

4. How we should organise the engineering work

I would consolidate these 15 missions into six substantial development packages rather than undertake another series of small incremental builds.

Build package	Missions covered	Main deliverable
A — Intelligence foundation	01–03	Complete requirements and submission plan
B — Forms factory	04–07	Complete, accurate, rendered forms
C — Evidence and content factory	08–11	Supporting documents, CVs, financial schedules and technical proposals
D — Commercial integrity	12–13	Reconciled BoQ and consistent tender commitments
E — Document composition	14	Professionally assembled draft
F — Independent assurance	15	Verified output and correction loop

Packages B, C and D can be engineered in parallel once the interface contracts from Package A are defined.

We should avoid having them independently implement their own interpretations of the same tender.

5. The engineering approach — AI versus deterministic software

We need to be very deliberate about this.

Capability	AI	Deterministic
Interpret tender requirements	✓	
Extract meaning from documents	✓	
Resolve semantic field mappings	✓	
Suggest relevant personnel and projects	✓	
Generate technical narratives	✓	
Interpret construction specifications	✓	
Propose answers from evidence	✓	
Validate entity relationships		✓
Calculate financial averages		✓
Calculate BoQ totals		✓
Manage document versions		✓
Generate correct instance counts		✓
Reconcile tender commitments		✓
Generate page numbering and indexes		✓
Enforce signature permissions		✓
Assess rendered document quality	✓	✓
Enforce final readiness gates		✓

The objective is not to have one enormous AI agent produce an entire tender PDF.

It is to build an engineered document production pipeline that uses AI where reasoning is necessary and deterministic software where correctness must be repeatable.

6. A permanent draft acceptance laboratory

Instead of building against one tender and then discovering regressions with the next, we should establish a Draft Lab.

We already have two useful starting benchmarks: the Kajiado tender used extensively during Forms Lab development and the Nyamache Hospital tender.

We should expand the benchmark set deliberately.

Benchmark	What it tests
Kajiado works tender	Standard forms and company data mapping
Nyamache Hospital	Complex requirements, specialist personnel, technical proposals and BoQ
Simple supply tender	Non-construction forms and product specifications
Consultancy tender	Personnel-heavy technical proposals
Scanned tender	Document recognition and OCR
Tender with addenda	Requirement updates and version management
Joint venture tender	Conditional forms and multiple legal entities
Incomplete company records	Honest gap handling
Individual document uploads	Company Master without a company profile

Each benchmark should have a manually verified expected-output register.

Whenever Claude delivers a new build, the system should generate drafts for the benchmark suite and compare the results against the previous accepted version.

Not just test that APIs work.

Not just test that the UI loads.

Test the actual generated documents.

7. What I would consider a successful next release

ONE STUDIO — Draft acceptance gates

0/18

Working acceptance checklist for reviewing the next Claude build.

Complete tender requirement register

Zero irrelevant forms

Zero unintended duplicate forms

All required form instances generated

All supported fields correctly populated

All available supporting evidence attached

Financial figures reconciled or flagged

All required technical narratives generated

BoQ payable items correctly classified

BoQ totals deterministically reconciled

Tender commitments consistent across documents

Professional document layout

Correct contents and compliance index

All documents inspectable inline

No unauthorised signatures or stamps

Independent rendered-output audit

Specific report of genuinely missing information

Repeatable results across independent runs

Copy acceptance checklist

8. What we should explicitly NOT develop in this phase

To protect the objective, I would remove the following from this development mission:

* Supplier marketplace transactions.
* Live procurement fulfilment.
* Advanced financing integrations.
* Post-award project management.
* Contractor accounting and ERP expansion.
* Automated tender portal submission.
* Unrelated dashboard redesigns.

We should only develop the underlying capabilities where they directly improve the generated draft.

For example, we need personnel management because it improves PER-1, PER-2 and CV outputs. We need equipment management because it improves EQU forms. We need procurement research because it improves BoQ pricing.

The draft determines the scope.

9. The master instruction to Claude

ONE STUDIO — Complete Tender Draft Engineering Programme

Primary mission

Engineer ONE STUDIO to produce the most complete, accurate, evidence-backed and professionally presented tender submission draft achievable from an original tender document and all available company records.

The generated draft document is the primary product and the primary end-to-end acceptance benchmark.

Do not expand into unrelated product capabilities during this development programme.

Engineering scope

Implement and integrate the following 15 capabilities:

1. Complete tender interpretation.
2. Canonical Company Master completeness and integrity.
3. Requirements-to-output planning.
4. Form discovery and template classification.
5. Requirement-driven form instance compilation.
6. Universal field completion and coverage.
7. High-quality original and reconstructed form rendering.
8. Supporting evidence compilation.
9. Personnel, CV and project experience generation.
10. Deterministic financial schedule engineering.
11. Tender-specific technical narrative generation.
12. BoQ extraction, classification, pricing and reconciliation.
13. Canonical tender commitments and cross-document consistency.
14. Professional submission document composition.
15. Independent rendered-output assurance and correction.

Development approach

First inspect the existing implementation and identify which capabilities already exist, which are partially implemented, which have regressed and which are genuinely absent.

Reuse the proven Forms Lab, Company Master, Tender Master, QS and submission capabilities. Do not create competing implementations without demonstrating why replacement is necessary.

Organise delivery into six integrated engineering packages:

* A: Intelligence foundation.
* B: Forms factory.
* C: Evidence and content factory.
* D: Commercial integrity.
* E: Document composition.
* F: Independent assurance.

Define explicit input and output contracts between all engines.

Use AI for interpretation, semantic reasoning, matching and narrative generation. Use deterministic software for calculations, validation, versioning, document assembly, reconciliation and enforcement of quality gates.

Required quality principles

* Every tender requirement must be accounted for.
* Every available and adequately supported answer must be used.
* Every required form instance must be generated.
* Every relevant available supporting document must be attached.
* Every missing document or answer must be explicitly identified.
* Every financial figure must be traceable and appropriately validated.
* Every material contradiction must be surfaced.
* No fabricated company facts, qualifications, prices, certifications or declarations.
* No irrelevant forms or unintended duplicate forms.
* No unauthorised execution of documents.
* No silent failures.
* No complete-looking output that misrepresents its actual readiness.

Draft outputs

For every tender run, produce:

1. The complete compiled draft PDF.
2. Editable document components.
3. Complete tender requirement register.
4. Required and generated document manifest.
5. Form instance and field coverage registers.
6. Supporting evidence register.
7. Financial integrity report.
8. BoQ reconciliation report.
9. Cross-document consistency report.
10. Missing information and document request register.
11. Tender clarifications register.
12. Independent final output quality report.

Keep operational diagnostics separate from the clean tender draft wherever possible.

Acceptance and regression testing

Use the original Kajiado tender and the Nyamache Level IV Hospital tender as permanent regression benchmarks.

The existing 130-page PAVICON Nyamache draft is a baseline output, not an accepted quality standard.

Establish manually verified expected requirements, forms, instances and evidence for each benchmark.

Test the actual generated PDFs against the original tenders and available company records.

Demonstrate repeatability across independent runs and prevent regression against previously accepted capabilities.

Final success condition

Given any supported tender and a company’s available documents, ONE STUDIO should prepare the maximum achievable professional submission draft without requiring the contractor to manually reconstruct information that the system already possesses.

The contractor’s remaining work should be limited to supplying genuinely missing information, resolving commercial decisions, confirming declarations, reviewing proposed content and authorising execution.

The system must distinguish those outstanding customer actions from its own engineering failures.

10. Where this gets us

The real test is simple.

I upload a tender. I select a company. I click Generate Draft.

Target Studio experience

PAVICON (K) Limited

Company selected

Nyamache Level IV Hospital

Original tender document

Generate intelligent draft

Interpret, match, populate, generate, assemble and verify

Your tender draft

Illustrative target outcome

All required sections represented

Available evidence incorporated

Forms and calculations checked

Outstanding actions identified

I should receive a document that would ordinarily have taken an experienced tender preparation team several days to assemble.

My work as the contractor should then be to review, correct, provide missing documents, make commercial decisions and sign.

Studio should do everything else that can reasonably be automated.

That is the mission I would lock down now.

One qualification: these are proposed engineering contracts and acceptance standards derived from the observable draft defects and our previous development work. I have not verified which of the 15 capabilities are already correctly implemented in the latest source code. Claude should perform that inventory before modifying the architecture, so we preserve our previous successes rather than rebuild them unnecessarily.