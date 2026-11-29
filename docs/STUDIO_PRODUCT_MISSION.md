# STUDIO_PRODUCT_MISSION

> The product mission as written by the product owner (30 Nov 2026), kept verbatim as the permanent destination. What exists against it is in `STUDIO_CAPABILITY_REGISTER.md`; the order of work in `STUDIO_DEVELOPMENT_ROADMAP.md`.

ONE STUDIO — The complete product mission

I think we need to define the entire destination now, rather than continue developing Studio around individual defects in the latest tender submission.

The mission is to build an intelligent operating system for contractors and tendering businesses that takes them from discovering an opportunity to preparing a compliant, commercially sound submission, securing financing and ultimately executing the contract.

The contractor should not need to reconstruct their company every time they apply for a tender. Studio should already understand their business, capabilities, resources, financial position and documentation.

Equally, Studio should understand a tender beyond its forms. It should understand what the procuring entity wants, how it will evaluate bidders, what it will cost to execute the project and what the contractor needs to win.

The Nyamache draft is a useful milestone because it exposes the difference between automated document production and genuine tender intelligence.

We are building the latter.

1. The complete Studio ecosystem

ONE STUDIO

The intelligent contractor operating system

Your Office

Organisation and company operations

Opportunity Intelligence

Discover and evaluate tenders

Company Intelligence

Understand contractor capabilities

Tender Intelligence

Understand every requirement

Preparation Studio

Prepare forms and evidence

QS Studio

Costing and commercial intelligence

Technical Studio

Methodology and project planning

Procurement Studio

Suppliers, materials and quotations

Submission Studio

Compile, verify and execute

AutoBonds & Finance

Guarantees and access to capital

Project Studio

Execute awarded contracts

Intelligence Centre

Agents, analytics and learning

Shared intelligence infrastructure

Company Master · Tender Master · Document Vault · Agents · Templates · Evidence Graph · Workflow Engine

These are not twelve disconnected applications. They are capabilities operating on the same underlying intelligence.

Information generated in one module should improve every other relevant module.

PART I — The foundations

Mission 01: The organisation and digital office

This is where we need to correct the distinction between an organisation, a company and a workspace.

An organisation may manage several companies. A company may be preparing several tenders. Each tender may involve multiple employees, external consultants and agents.

The digital office should include:

Module	Full mission
Organisation management	Multiple companies, teams, permissions and shared resources
Company administration	Legal entities, directors, shareholders and registration
People	Employees, consultants, CVs, qualifications and availability
Document Vault	Original documents, versions, expiry dates and inline viewing
Assets and equipment	Ownership, hiring, maintenance and technical specifications
Projects	Completed contracts, ongoing works, references and evidence
Finance	Audited accounts, banking information, financial resources and obligations
Templates	Company-approved document, CV, letter and policy templates
Signatures and stamps	Authorised signatories, witnesses, stamps and execution permissions
Work management	Tasks, deadlines, requests, approvals and team assignments
Calendar	Tender deadlines, certificate expiries and operational events

Definition of success: A business can use Your Office even if it is not currently preparing a tender. It is the permanent digital home of the contractor.

Mission 02: Build a genuinely intelligent Company Master

Company Master should become a continuously improving digital representation of the business, not simply an extracted company profile.

It needs to accommodate contractors who upload a comprehensive profile, contractors who upload individual documents, and businesses that progressively build their records within Studio.

Company intelligence architecture

CR12

Certificates

Financials

CVs

Equipment logs

Contracts

Bank letters

Company profile

Completion certificates

Document intelligence and extraction

Classify · Extract · Identify entities · Normalise

Evidence and integrity engine

Resolve conflicts · Verify provenance · Detect duplicates

Canonical Company Master

Verified, structured and reusable business intelligence

Every significant company fact should know its source, effective date, owner, confidence level and verification status.

Intelligence domain	Required depth
Legal identity	Names, registration, addresses, ownership and directors
Financial intelligence	Financial years, statement types, amounts, currency and ratios
Personnel intelligence	Individual identities, qualifications, experience and project relationships
Equipment intelligence	Individual assets, specifications, availability and proof of ownership
Project intelligence	Contract values, dates, scope, client, completion status and references
Regulatory intelligence	Licences, classifications, issuing authorities and validity
Banking intelligence	Credit lines, guarantees, bank relationships and financial capacity
Policy intelligence	Existing approved policies and procedures

The system should also understand relationships.

For example, Alexander’s qualifications belong to Alexander, his experience belongs to the projects he worked on, and those projects may or may not belong to PAVICON.

That relationship is critical when preparing personnel and experience schedules.

Definition of success: Every tender-preparation module can consume Company Master without independently re-extracting or guessing company information.

Mission 03: Document and template infrastructure

We need an excellent document system underneath everything.

Studio should distinguish four document classes:

Original evidence

Immutable uploaded certificates, accounts, contracts and other source documents.

Reusable company templates

Approved CV designs, letterheads, policies, standard letters and company profiles.

Tender-specific working documents

Completed forms, technical proposals, pricing schedules and editable drafts.

Executed documents

Approved, signed and stamped documents with controlled version history.

Every document should be viewable inline, editable where appropriate, downloadable, searchable and associated with its originating company or tender.

The template engine should support repeating tables, dynamic sections, conditional content, company branding, signature locations and evidence attachments.

This should be a reusable document-generation service, not something built separately inside every Studio module.

PART II — Understanding opportunities and tenders

Mission 04: Opportunity Intelligence

Studio should actively help companies identify opportunities worth pursuing.

Today, most tender portals simply list opportunities. We should be able to qualify those opportunities against the contractor’s actual capabilities.

The full opportunity lifecycle

1

Discover

Tender portals, procuring entities, uploaded documents and direct invitations

2

Enrich

Tender document, addenda, scope, deadlines and procurement method

3

Match

Company capabilities, location, NCA category, resources and experience

4

Evaluate

Eligibility, financial capacity, likely technical score and commercial potential

5

Decide

Bid, investigate, partner or decline

6

Activate

Create a tender workspace and assign responsibilities

Imagine PAVICON logs into Studio and sees the following rather than a generic list of tenders.

Recommended opportunities

Illustrative interface

County hospital construction

82%

Building works · Illustrative capability match

Strong project experience; specialist personnel gaps

Road upgrading project

94%

Civil works · Illustrative capability match

Strong equipment and experience alignment

Medical equipment supply

31%

Specialist supply · Illustrative capability match

Insufficient evidence of relevant supply experience

The match percentage must be explainable. It is not a prediction of winning the tender.

Eventually, Studio should be able to recommend whether the company should bid alone, form a joint venture, engage a specialist subcontractor, acquire additional equipment or simply avoid the opportunity.

Definition of success: A contractor can make an informed bid/no-bid decision before spending significant resources preparing a tender.

Mission 05: Tender Master — understand the complete tender

This is arguably the most important intelligence capability we still need to mature.

The Tender Master should understand a 330-page tender as a structured procurement exercise.

It should extract more than forms.

Intelligence layer	What Studio must understand
Tender identity	Title, reference, procuring entity and procurement method
Submission rules	Deadline, format, portal, volumes and serialisation
Mandatory requirements	Every pass/fail condition
Technical evaluation	Scoring categories, subcategories, thresholds and formulas
Financial evaluation	Pricing rules, taxes, discounts and corrections
Eligibility	Registration, nationality, classifications and restrictions
Forms	Applicable bidder-completed templates
Evidence	Required supporting documents
Personnel	Roles, qualifications, experience and quantities
Equipment	Types, quantities, capacity and ownership conditions
Project experience	Similarity, values, dates and completion criteria
Financial capacity	Turnover, liquidity, bank statements and credit lines
Technical scope	Specifications, drawings and work requirements
BoQ	Bills, items, quantities, units and summaries
Contract obligations	Payment terms, retention, securities and penalties
Programme	Duration, milestones and delivery requirements
Contradictions	Conflicting instructions and unresolved ambiguities
Addenda	Amendments and their impact on earlier requirements

The critical architectural principle

Every requirement must have a unique identity.

A requirement can then be associated with multiple forms, company facts, documents or tasks.

Example requirement record

MR04 — Certificate of company ownership

Outstanding

Requirement type

Mandatory

Document required

CR12

Validity condition

Within six months

Certification

Required

System actions

Search Company Master

Verify issue date and certification

Attach compliant evidence

Map to submission page

The requirement remains open until the system has enough evidence to support its completion.

Finding a document called CR12 is not the same as meeting the requirement.

Definition of success: Studio can produce a complete, source-linked digital interpretation of the tender, independently of which company is bidding.

Mission 06: Qualification and compliance intelligence

Once Company Master and Tender Master exist, the system should merge them into a live qualification assessment.

This is where Studio becomes fundamentally different from a document-filling tool.

Company Master

What we have

Tender Master

What is required

Qualification Engine

Requirement-by-requirement evidence assessment

Qualified

Partially qualified

Missing evidence

Not qualified

The engine should distinguish between:

* A company that meets a requirement and has the evidence.
* A company that meets it but needs additional evidence.
* A company that could meet it through hiring, financing or subcontracting.
* A company that genuinely does not qualify.
* A requirement that cannot be assessed because the tender is ambiguous.

These are very different commercial situations.

A missing certificate can be obtained. Insufficient project experience may not be fixable. Insufficient financial resources may represent a financing opportunity for AutoBonds.

Technical scoring simulator

We should be able to simulate the impact of resolving specific gaps.

Interactive qualification simulator

Illustrative scores using the Nyamache evaluation categories, not PAVICON’s verified assessment.

56/100

Below technical threshold

0 marks70% threshold100 marks

Simulate resolving outstanding gaps

Financial capability

15/23

Personnel

8/20

Completed projects

16/20

Equipment

10/17

Technical proposal

0/12

Ongoing projects

2/3

Presentation

3/3

Litigation history

2/2

Reset scenarioPassing a technical threshold does not override a failed mandatory requirement.

This is the kind of intelligence that allows a contractor to decide where to invest their preparation time and resources.

Definition of success: Studio can identify exactly what prevents the contractor from qualifying, quantify the potential improvement from resolving gaps where scoring permits, and create a plan to address them.

PART III — The preparation factory

Mission 07: Complete Forms Studio

We have already done substantial work here through the independent Forms Lab builds. The objective should be to mature and integrate that work, not start again.

The complete forms engine needs seven capabilities.

Capability	Mission
Form discovery	Find actual bidder-completed forms across the entire tender
Form classification	Separate bidder forms, instructions, evaluation tables and post-award forms
Field mapping	Understand every field, checkbox, table and declaration
Instance compilation	Create the correct number of forms for personnel, equipment, projects and other entities
Answer reasoning	Retrieve and select the correct supported information
Form rendering	Populate original forms or faithfully reproduce approved equivalents
Coverage verification	Confirm every eligible field is addressed and explain every gap

The desired preparation workspace

Preparation Studio

Conceptual interface

Form register

ELI-1.1

FIN-3.1

FIN-3.2

PER-1

PER-2 × 11

EQU × 8

SD1 / SD2

Form FIN-3.1

Financial year

2024

Total assets

619,453,511

Total liabilities

Missing

Net worth

Review value

Evidence inspector

2024 financial statements

Validation

Liabilities missing

Balance sheet does not reconcile

Action

Request verified financial figures

Illustrative layout using issues observed in the recent draft.

The agent must know which question it is answering, which entity it is answering for and what evidence it is permitted to use.

It should never confuse one person’s degree with another person’s degree, a financial year with a financial amount, or a general company turnover figure with verified construction turnover.

Definition of success: Every required form instance exists, every eligible supported field is populated, every unsupported field is explained, and no factual answer is invented.

Mission 08: Evidence matching and document gap resolution

This deserves its own mission rather than being a small feature inside Forms Studio.

The tender submission requires both statements and proof.

Writing that a company owns a truck is different from attaching evidence that it owns the truck.

Studio should create an evidence chain:

Tender requirement

Provide suitable dumper trucks

Company capability

Company equipment register contains a tipper truck

Entity match

Assess vehicle type and required capacity

Supporting evidence

Logbook, ownership or hire agreement

Completed form

EQU instance containing verified information

Submission evidence

Form and supporting documents attached and indexed

Where evidence is missing, Studio should generate an actionable request and assign it to someone.

The system should say:

Provide the audited financial statements for the year ending 31 December 2024, including the statement of financial position showing total liabilities.

Not simply:

Financial information missing.

This is also where the digital office and task-management infrastructure become important.

Definition of success: Every tender requirement can be traced to adequate evidence or an explicit outstanding action.

Mission 09: Technical Proposal Studio

This is one of the largest new value areas.

Most tenders require a contractor to describe how they intend to execute the works. We can automate a significant portion of this preparation.

Technical Studio should consume the tender’s specifications, drawings, BoQ, contract conditions, project duration and selected company resources.

Output	Intelligence required
Understanding of the assignment	Project scope and procuring entity objectives
Construction methodology	Technical specifications and work items
Work breakdown structure	Project activities and dependencies
Construction programme	Sequence, productivity and available resources
Critical path analysis	Activity dependencies and durations
Mobilisation plan	Personnel, equipment and materials
Resource allocation	Staff availability and equipment deployment
Quality assurance plan	Inspection, testing and acceptance requirements
Health and safety plan	Work-specific hazards and mitigation
Environmental management	Site and environmental requirements
Risk register	Commercial, technical and operational risks
Cash flow forecast	Programme, procurement costs and payment terms
Procurement schedule	Materials, lead times and suppliers
Testing and commissioning	Specialist systems and handover requirements

Programme intelligence

Project programme

Illustrative hospital construction schedule over 130 weeks — not an engineering-approved programme.

An important distinction: the AI can propose a methodology, activity breakdown and assumptions, but the scheduling engine should calculate dependencies, critical paths and dates deterministically.

A competent project professional must approve the actual execution plan.

Definition of success: Studio can generate a tender-specific technical proposal that addresses the evaluation criteria, is consistent with the company’s proposed resources and can form the initial project execution plan if the contract is awarded.

PART IV — Commercial and financial intelligence

Mission 10: QS Studio — understand the true cost of the tender

The mission of QS Studio is not just to fill in rates against a Bill of Quantities.

It is to help the contractor understand the actual cost of undertaking the works, establish a defensible tender price and understand the commercial consequences of that price.

The complete QS pipeline

1. BoQ extraction

Extract the original bill structure, item references, descriptions, quantities and units.

2. Item classification

Distinguish measurable items, lump sums, provisional sums, headings and collections.

3. Technical interpretation

Understand materials, specifications, labour, equipment and installation requirements.

4. Rate construction

Build rates using cost books, historical prices, supplier quotes and resource consumption.

5. Commercial pricing

Apply overheads, profit, waste, transport, risk and relevant taxes.

6. Reconciliation

Verify every quantity, rate, amount, collection, bill and grand summary.

7. Commercial approval

Review assumptions and approve the final tender sum.

8. Output

Original-format priced BoQ, Excel workbook, cost plan and tender price.

We should have several distinct pricing approaches.

Pricing method	Purpose
Historical rate book	Use established company experience
Construction costs handbook	Establish industry reference prices
Market research agent	Discover current market prices
Supplier quotations	Obtain actual available commercial offers
First-principles rate build-up	Calculate material, labour and equipment components
Manual QS pricing	Allow professionals to override and approve rates

All of these should preserve their sources.

The AI should interpret and recommend. The deterministic engine should calculate and reconcile.

Commercial simulation

We should also provide the contractor with a commercial decision-making tool.

Interactive tender pricing model

Illustrative KES millions. All mark-ups and tax treatment are adjustable assumptions.

Proposed tender price

KES 115.35M

Direct project cost

KES 80M

Overheads on direct cost

8%

Risk allowance on direct cost

5%

Profit mark-up on estimated cost

10%

Applicable tax assumption

16%

Direct costs

80.00M

Overheads

6.40M

Risk allowance

4.00M

Expected profit

9.04M

Tax

15.91M

Estimated pre-tax profit margin

9.1%

The actual product should support pricing at item, section and project level.

Definition of success: Every payable BoQ item is correctly identified and priced or explicitly withheld, every calculation reconciles, every rate has an auditable basis, and the contractor approves one authoritative tender sum.

Mission 11: Procurement Intelligence and supplier marketplace

This is where the independent Procurement Agent we developed becomes strategically important.

A BoQ is effectively a future procurement demand document.

If Studio understands the BoQ, it can anticipate which materials and services the contractor will need to procure, in what quantities and approximately when.

Bill of Quantities

Material and resource requirements

Cement

Steel

Aggregates

Electrical

Medical systems

Equipment hire

Procurement Agent

Market discovery, supplier validation and quotation requests

QS StudioImproved rates

Supplier marketplaceCommercial transactions

The full procurement capability should support supplier discovery, verified product specifications, live quotation requests, price comparison, delivery terms, purchase orders, supplier contracts, delivery tracking and supplier performance.

Over time, Studio can build a proprietary construction pricing intelligence database from actual quotations and purchases rather than relying exclusively on published prices.

The contractor benefits from better procurement decisions. Studio benefits from increasingly valuable market intelligence.

Definition of success: A contractor can convert tender quantities into verified procurement requirements, receive comparable quotations and use approved rates directly in the QS workflow.

Mission 12: AutoBonds and embedded financial services

This is where I believe the wider commercial opportunity becomes considerably more interesting.

AutoBonds currently solves an important transaction: guarantees.

Studio can allow AutoBonds to understand the entire underlying commercial activity that creates demand for guarantees and finance.

Tender or project event	Potential financial service
Opportunity identified	Financial eligibility assessment
Bid preparation	Bid bond
Financial capacity requirement	Creditworthiness letter or approved facility
Tender awarded	Performance bond
Mobilisation required	Advance payment guarantee
Materials procurement	Supplier finance or letters of credit
Working capital shortfall	Project financing
Certified payment claim	Invoice or certificate financing
Supplier payment obligations	Reverse factoring
Contract retention	Retention guarantee
Import requirements	Documentary trade finance
Project cash surplus	Cash management and treasury products

The embedded finance opportunity

ONE STUDIO

Demand, project and contractor intelligence

AutoBonds Financial Infrastructure

Assess and orchestrate financing requirements

BanksGuarantees, credit and trade finance

InsurersGuarantees and project insurance

LendersWorking capital and receivables

SuppliersTrade credit and supply chain finance

Funded contractor and project

Finance embedded into actual business activity

The intelligent part is that we should not wait until the contractor asks for financing.

The system should be capable of identifying a financing requirement while the tender is being prepared.

For example:

* The contractor has enough experience but insufficient available financial resources.
* The QS model shows a working capital shortfall during mobilisation.
* The construction programme indicates a significant imported equipment purchase.
* The proposed supplier terms require payment before the employer pays the contractor.

Studio can identify these gaps and initiate appropriate financing workflows, subject to customer consent, provider requirements and actual credit approval.

This connects directly to the trade finance neobank direction we have been exploring for AutoBonds.

Definition of success: Studio identifies and quantifies financing requirements arising throughout the tender and project lifecycle and connects the contractor to appropriate regulated financial partners.

PART V — Submission and assurance

Mission 13: The Submission Composer

The generated Nyamache document demonstrates that we have a credible foundation here.

The ultimate Composer should be a relatively deterministic service.

It should not discover tender requirements, select company facts, generate prices or independently decide which personnel qualify.

Those decisions must already have been made upstream.

Approved inputs

Completed forms

Supporting evidence

Priced BoQ

Technical proposal

Tender security

Company declarations

Submission Manifest

Authoritative document order and inclusion rules

Submission Composer

Render · Assemble · Paginate · Index

Technical volume

Where required

Financial volume

Where required

It needs to support different tender submission structures, multiple volumes, separate technical and financial envelopes, maximum file sizes, chronological numbering, bookmarks, document ordering, covering letters and compliance indexes.

The original tender should determine how the submission is organised.

Definition of success: The Composer reliably assembles exactly the approved documents, in the required order and format, without changing the approved information.

Mission 14: Independent Tender Assurance

This is an essential product capability and potentially a standalone commercial service.

A separate review engine should assess the actual assembled tender against the original tender requirements.

Not the database.

Not the internal status flags.

The actual document the contractor intends to submit.

The reviewer must be able to identify missing attachments, incomplete forms, incorrect page references, inconsistent names, mismatched prices, invalid certificates, unsigned declarations, conflicting information and submission format violations.

Submission assurance report

Illustrative pre-submission review

Submission blocked

Critical requirements remain unresolved

Mandatory compliance

Failed

Technical qualification

Not established

Form completeness

Incomplete

Supporting evidence

Missing documents

Financial integrity

Reconciliation errors

Tender security

Not verified

Document pagination

Passed

Signatures and stamps

Pending

Working drafts remain available, but the document cannot be classified as submission-ready.

We should also allow companies to upload a tender submission they prepared outside Studio and have Studio audit it.

That could become a powerful customer acquisition product in its own right.

A contractor does not need to adopt the full platform to benefit from automated tender assurance.

Definition of success: The assurance engine can independently identify material submission defects, explain them with source references and prevent Studio from presenting an incomplete tender as verified.

Mission 15: Execution, signatures and submission

Once the tender has been approved, Studio should enable controlled execution.

This includes authorised company signatories, signature and stamp placement, witness requirements, tender-specific authorisation, final locked PDFs, document hashes and an execution history.

It should also distinguish between a stored signature image, an electronically signed document and a tender requiring a physical signature or independently certified document.

For electronic procurement portals, the system can prepare portal-compatible submission files and provide submission instructions. Direct submission should only be enabled where a supported and authorised integration exists.

The contractor should be able to record submission receipts, acknowledgements and the exact version that was submitted.

Definition of success: The company knows exactly what was approved, who authorised it, what was submitted and when.

PART VI — Beyond the tender

Mission 16: Contract and Project Studio

The relationship with the contractor should not end when the tender is submitted.

That would mean abandoning a significant amount of valuable information that we have already generated.

If the contractor wins, the approved tender should become the foundation of their project workspace.

Awarded tender

Convert to live project

Priced BoQ

Project budget

Works programme

Project schedule

Selected personnel

Project team

Equipment schedule

Resource allocation

Material requirements

Procurement plan

Contract conditions

Obligations register

Financial projections

Cash flow management

Technical proposal

Execution methodology

The project module should eventually cover:

Capability	Mission
Contract management	Obligations, milestones and commercial terms
Project planning	Baseline programme and progress tracking
Budget control	Actual costs versus tender estimates
Procurement	Material requests, orders and deliveries
Site operations	Progress reports, site instructions and issues
Payment certificates	Valuations, applications and certified amounts
Variations	Scope changes and financial impact
Cash flow	Forecast, payment delays and financing requirements
Guarantees	Performance, advance payment and retention securities
Subcontractors	Scope, payments and delivery obligations
Handover	Testing, completion and defects management
Project closure	Final accounts, profitability and completion evidence

There is an important feedback loop here.

Once a project is completed, its verified information should return to Company Master. Completion certificates, actual project costs, personnel experience and supplier performance should improve future tender preparation.

Studio should get smarter with every project a company undertakes.

Definition of success: The contractor does not have to reconstruct the project after winning the tender. The approved tender intelligence becomes the starting point for project execution.

Mission 17: Business Intelligence and organisational learning

Eventually, Studio will have substantial insight into a contractor’s business.

It should use that information to help the business make better decisions.

Tender performance

Win / loss

Success by sector, procuring entity and project size

Commercial performance

Margins

Tender estimates versus actual project costs

Capability development

Readiness

Recurring qualification and evidence gaps

Financial intelligence

Liquidity

Project cash demands and funding exposure

Market intelligence

Pricing

Supplier prices, historical rates and procurement trends

Resource intelligence

Utilisation

Personnel and equipment availability

The system could identify that a company consistently loses points because it lacks a particular category of professional, that its tender prices regularly underestimate certain materials, or that a specific type of project generates stronger margins.

These insights should be based on accumulated evidence rather than generic AI recommendations.

Definition of success: Studio improves the contractor’s underlying business performance, not merely the speed at which they prepare documents.

PART VII — The underlying technology mission

Mission 18: Build an agent-first architecture

I don’t think Studio should ultimately feel like traditional enterprise software with twenty menus and hundreds of forms.

It should be an intelligent environment in which agents perform meaningful work across the organisation.

However, we must avoid building one enormous AI agent that attempts to do everything.

Studio Orchestrator

Understand the objective and coordinate work

Company Agent

Understand company records

Tender Agent

Interpret procurement documents

Compliance Agent

Assess qualification

Forms Agent

Prepare tender answers

Evidence Agent

Find and verify supporting records

QS Agent

Interpret costing requirements

Market Agent

Research prices and suppliers

Technical Agent

Prepare execution proposals

Finance Agent

Assess funding requirements

Assurance Agent

Independently review submissions

Office Agent

Manage requests and administration

Project Agent

Support contract execution

Deterministic services

Calculations · Scheduling · Document rendering · Validation · Permissions · Database transactions

Shared canonical data

Company Master · Tender Master · Projects · Evidence · Decisions · Approved outputs

Where AI should and should not be used

AI reasoning	Deterministic software
Understanding documents	Financial calculations
Interpreting requirements	Date calculations
Extracting contextual information	Database transactions
Matching experience to requirements	Page numbering
Drafting technical methodologies	BoQ arithmetic
Suggesting supplier alternatives	Permissions
Identifying inconsistencies	Version control
Recommending actions	Status reconciliation
Researching market information	Approved data propagation
Explaining findings	Critical path computation

We should use AI where language, context, ambiguity and reasoning matter.

We should use conventional software where certainty, repeatability and mathematical integrity matter.

This distinction alone would help resolve a number of the regressions we have experienced.

Mission 19: The Studio knowledge and data architecture

We need to establish a formal data contract across all modules.

The modules must agree on what constitutes a company, a person, a project, a requirement, a document, a fact and an approved answer.

Canonical object	Purpose
Organisation	Tenant and operating environment
Company	Legal entity undertaking business
Person	Unique individual
Asset	Individual piece of equipment or property
Project	Previous, ongoing or awarded contract
Document	Original or generated record
Fact	Structured information supported by a source
Tender	Procurement opportunity
Requirement	Individual condition or deliverable
Evidence link	Relationship between a requirement and its proof
Form definition	Reusable structure of a form
Form instance	Tender-specific instance of that form
Field answer	Individual answer and its supporting evidence
BoQ item	Individual classified bill entry
Rate	Sourced and approved unit price
Proposal	Suggested action or content requiring review
Decision	Approved resolution and its authority
Submission manifest	Complete approved submission structure
Execution record	Signed, locked and submitted output

The reason for this is simple: we cannot allow every module to develop its own interpretation of the same objects.

That leads to duplicate extraction, inconsistent information and regressions when we integrate independently developed capabilities.

Mission 20: Quality engineering and non-regression

We have reached a point where quality engineering needs to be a permanent product capability.

Not a final exercise after development.

Every significant build should be evaluated against a permanent library of acceptance cases.

Benchmark library

Benchmark	What it should test
Kajiado tender	Complex forms, repeat instances and company evidence
Nyamache hospital	Mandatory criteria, technical scoring, extensive BoQ and specialist works
Simple supply tender	Short forms and straightforward procurement
Road construction tender	Civil works, equipment and quantity surveying
International tender	Currency, foreign bidders and cross-border requirements
Joint venture tender	Multiple companies and shared qualification
Scanned tender	Poor-quality and image-based document extraction
Tender with addenda	Changes to original requirements
Contractor without a company profile	Individual-document intelligence
Incomplete company records	Missing evidence and honest gap reporting
Multiple-company organisation	Data isolation and permissions

Quality measurement

We should have measurable metrics for every capability.

Metric	Target or acceptance principle
Mandatory requirement recall	100% on verified benchmark tenders
Required form detection	100% on verified benchmarks
Form instance coverage	100% of required instances represented
Supported field completion	100% of eligible, verified answers placed
Unsupported factual answers	Zero in approved outputs
Cross-entity data contamination	Zero
Duplicate canonical forms	Zero unintended duplicates
Financial calculation accuracy	100% against verified inputs
BoQ arithmetic accuracy	100% against verified quantities and rates
Evidence traceability	Every accepted evidence-based answer traceable
Submission index accuracy	100%
Critical defect detection	All seeded critical defects detected in acceptance tests
Company data isolation	No unauthorised cross-company access
Repeatability	Equivalent material results across independent runs

These should be acceptance targets, not marketing claims about untested real-world performance.

We should also measure false positives. An agent that flags every requirement as suspicious is not necessarily a good agent.

PART VIII — Where we actually are

Based on our previous development work and the latest generated submission, this is how I would map the overall programme.

This is a product-level assessment, not a verified audit of the latest GitHub code.

Studio capability maturity

Current assessment based on observed builds and outputs

Organisation and Your Office

Under development

Document Vault

Foundation established

Company Master

Substantial foundation

Document templates

Partial capability

Opportunity discovery

Foundation established

Tender Master

Material gaps

Qualification engine

Partial capability

Forms Lab

Substantial independent build

Forms integration

Incomplete or regressed

Evidence assembly

Material gaps

Technical Proposal Studio

Not demonstrated

QS Studio

Working foundation; integrity gaps

Procurement Agent

Working independent prototype

AutoBonds guarantees

Established separate platform

Embedded project finance

Expansion opportunity

Submission Composer

Strong assembly foundation

Independent assurance

Material gaps

Signatures and execution

Incomplete

Project Studio

Future expansion

Business Intelligence

Future expansion

What is important here is that we have already built a considerable amount of the underlying capability.

The challenge is that some of our strongest independently developed engines are not yet functioning together as a coherent product.

I suspect integration and architectural consistency are now as important as developing additional intelligence.

PART IX — How I would execute the entire mission

I would not create twenty sequential development phases for the twenty missions above.

That would take us back to incremental development, where we repeatedly fix one small component without establishing the overall destination.

Instead, I would organise the entire programme into six major development missions, with independent workstreams running where appropriate.

Programme 1 — ONE STUDIO Foundation

Objective: Establish the permanent operating environment and shared data infrastructure.

Workstream	Deliverable
Organisation architecture	Multi-company, multi-user, role-based system
Company Master	Canonical records, relationships and evidence
Document Vault	Inline viewing, classification and document lifecycle
Template engine	High-quality reusable company documents
Execution infrastructure	Signatories, signatures and stamps
Data architecture	Shared object definitions and module contracts
Workflow engine	Requests, assignments, tasks and approvals

Exit condition: all Studio modules can reliably access the correct company records and shared document infrastructure.

Programme 2 — Tender Intelligence and Qualification

Objective: Make Studio capable of fully understanding tenders and assessing contractors against them.

Workstream	Deliverable
Tender ingestion	Complete document and addenda processing
Requirement extraction	Mandatory, technical, financial and submission conditions
Clarification engine	Conflicts and ambiguities
Qualification engine	Requirement-to-capability matching
Evidence register	Documents and facts required for compliance
Technical scoring	Explainable assessment and simulations
Gap resolution	Actionable information and document requests

Exit condition: Studio can accurately explain everything a contractor needs to submit before attempting to generate that submission.

Programme 3 — Intelligent Preparation Factory

Objective: Produce all the required content for a tender.

Workstream	Deliverable
Forms Lab integration	Complete form discovery and instance compilation
Answer engine	Verified field-level answers
Evidence assembly	Required original documents linked and attached
Technical Studio	Project-specific technical proposals
Programme engine	WBS, dependencies, Gantt and critical path
Financial intelligence	Verified financial schedules and reconciliations
Preparation workspace	Human review, correction and approval

Exit condition: every required tender deliverable exists or has an explicit, actionable outstanding gap.

Programme 4 — Commercial and Procurement Intelligence

Objective: Establish a reliable commercial basis for every tender.

Workstream	Deliverable
BoQ extraction	Complete hierarchy and correct row classification
Rate intelligence	Cost books, historical data and market research
Procurement Agent	Supplier discovery and quotation management
QS calculations	Deterministic pricing and reconciliation
Commercial review	Profit, overhead, risk and sensitivity
Cash flow	Project funding requirements
Finance integration	Bid bonds and relevant financial products

Exit condition: Studio can produce a defensible, professionally approved tender price supported by traceable commercial assumptions.

Programme 5 — Submission and Assurance

Objective: Produce and verify a responsive tender submission.

Workstream	Deliverable
Submission Manifest	Complete requirement-driven document plan
Composer	Final volumes, contents and pagination
Document audit	Independent comparison with original requirements
Execution	Signing, stamping and controlled approval
Submission	Portal-compatible outputs and submission records
Quality framework	Repeatable acceptance testing and regression protection

Exit condition: a contractor can confidently prepare, review, approve and submit a tender through Studio, with all known material gaps clearly surfaced.

Programme 6 — Contract Operations and Financial Ecosystem

Objective: Extend Studio from tender preparation into the contractor’s ongoing business.

Workstream	Deliverable
Project Studio	Convert awarded tenders into project workspaces
Procurement marketplace	Purchase orders and supplier transactions
Embedded finance	Project finance and trade finance workflows
Contract management	Obligations, variations and payment certificates
Project intelligence	Actual versus estimated project performance
Learning infrastructure	Return verified project experience to Company Master
Business intelligence	Organisational and commercial insights

Exit condition: Studio becomes a daily operational platform rather than an application used only when a tender is available.

PART X — What we should build next

There is a difference between defining the full mission and attempting to build everything simultaneously.

I would define our next major product release as:

ONE STUDIO — Complete Tender Lifecycle

The release should bring Programmes 1–5 together into a single functioning tender journey. Programme 6 remains the subsequent expansion.

1

Set up organisation and company

Your Office

2

Upload and understand company documents

Company Master

3

Discover or upload a tender

Opportunity Intelligence

4

Understand the complete tender

Tender Master

5

Assess qualification and resolve gaps

Compliance Intelligence

6

Complete forms and attach evidence

Preparation Studio

7

Develop the technical proposal

Technical Studio

8

Price the BoQ and establish funding needs

QS & Finance

9

Obtain tender security

AutoBonds

10

Compile the submission

Submission Studio

11

Independently audit the actual document

Assurance Engine

12

Approve, sign and prepare for submission

Execution

The acceptance test should be the entire journey, not whether an individual screen works.

We should take Nyamache, Kajiado and at least one significantly different tender, start with original company documents and finish with complete submission drafts and independent assurance reports.

Where the company genuinely lacks capabilities, the system must identify those shortcomings rather than fabricate a complete submission.

Definition of done for the next major release

Release acceptance checklist

0/14

Multiple companies supported with proper data isolation

Original company documents processed into verified Company Master

Complete tender requirements and contradictions identified

Mandatory and technical evaluation criteria assessed

All applicable form instances generated

Every supported answer populated with evidence

Missing documentation converted into actionable requests

Technical proposal and works programme produced

BoQ classified, priced and reconciled

Financial requirements identified and guarantee workflow available

Submission assembled according to actual tender requirements

Independent assurance completed against the final PDF

Signing, approval and document controls operational

Acceptance tests repeated across multiple tender types

Copy acceptance checklistChecklist for formal verification, not a declaration that existing capabilities are absent.

PART XI — The commercial vision

I think there are ultimately four businesses within this ecosystem.

01 — Contractor operating software

Subscriptions, company administration, document intelligence, tender preparation and collaboration.

02 — Intelligent professional services

Tender audits, QS services, compliance reviews, technical proposals and assisted preparation.

03 — Procurement marketplace

Supplier discovery, quotations, construction materials, equipment hire and transaction facilitation.

04 — Embedded financial infrastructure

Guarantees, insurance, trade finance, supply chain finance and project funding.

This is important because Studio does not necessarily need to extract all its commercial value from software subscriptions.

Software can create the relationship. Intelligence can increase engagement. Procurement can generate commercial transactions. AutoBonds can participate in the financial activity arising from those transactions.

The long-term competitive advantage is the relationship between all four.

The Studio intelligence and transaction flywheel

A competitor can build a form-filling agent. Another can build a QS tool. Another can sell bid bonds.

It is much more difficult to replicate a trusted platform that understands the contractor, the opportunity, the project economics, the supply chain, the financing requirement and the eventual performance of that project.

That is the potential strategic advantage.

PART XII — What we need Claude to understand

Before issuing the next major development instruction, I would establish seven permanent development principles.

Principle	Instruction
One architecture	Independent engines must integrate through shared canonical contracts
Requirements first	The tender determines what must be produced
Evidence first	Facts require provenance and appropriate verification
No unnecessary rebuilding	Reuse capabilities already demonstrated in Forms Lab, QS and Procurement Agent
AI with deterministic controls	Reasoning and calculation must remain distinct
Independent assurance	Generation and verification must be separate processes
Non-regression	Every new build must preserve previously accepted capabilities

We also need a permanent set of product and engineering documents in GitHub.

Proposed document	Purpose
STUDIO_PRODUCT_MISSION.md	The complete product vision
STUDIO_MASTER_ARCHITECTURE.md	Module and service boundaries
STUDIO_DATA_CONTRACT.md	Canonical entities and interfaces
STUDIO_AGENT_CONTRACT.md	Agent responsibilities and restrictions
STUDIO_UI_UX_CONTRACT.md	Approved interface patterns and experience
STUDIO_ACCEPTANCE_FRAMEWORK.md	Quality targets and test requirements
STUDIO_CAPABILITY_REGISTER.md	Existing, partial, missing and regressed capabilities
STUDIO_DEVELOPMENT_ROADMAP.md	Major programmes and dependencies
STUDIO_BUILD_STATE.md	Current verified build and outstanding work

These would expand our existing ONE STUDIO development contract so that the product mission, architectural decisions and verified progress remain available regardless of whether we are working in ChatGPT, Claude or directly with developers.

The next instruction to Claude should be to audit the entire existing implementation against this mission before rebuilding anything. For each capability, establish whether it exists, works independently, works within Studio, has regressed or has never been developed.

That gives us an implementation gap analysis rather than another speculative rewrite.

The ultimate destination

Discover. Qualify. Prepare. Finance. Deliver.

An intelligent operating environment that enables businesses to compete for opportunities, mobilise the resources they need, execute contracts and grow.

One company record

Reusable across opportunities

One tender intelligence layer

Every requirement understood

One commercial truth

Verified pricing and commitments

One connected lifecycle

From opportunity to completed project

My recommendation is that we stop thinking of Studio as a tender preparation tool.

Tender preparation is our entry point into the contractor’s entire business lifecycle.

AutoBonds gives us an existing entry point into financial transactions. Studio gives us visibility into the underlying economic activity that generates those transactions.

Together, they have the potential to become operating and financial infrastructure for the construction and procurement economy, initially in Kenya and subsequently across other African markets.

That is the mission I would build towards.

Scope and limitations: I have deliberately expanded the mission beyond the immediate tender-generation problem to include procurement, contract execution and embedded finance. Those are proposed strategic extensions, not claims that these capabilities already exist. The twenty missions, six implementation programmes and capability maturity assessments are my proposed structure. The next step requires verification against the current repository and independently developed services before we determine precisely what needs building, integrating or correcting.