"""Shared vocabularies: tender fact keys and the decision-key catalogue used by the Question Engine."""

TENDER_FACT_KEYS = {
    "tender_reference": "Tender number / reference",
    "tender_title": "Tender name or description",
    "procuring_entity": "Name of the procuring entity",
    "procuring_entity_address": "Address of the procuring entity",
    "closing_date": "Tender closing / submission deadline date",
    "closing_time": "Tender closing time",
    "submission_method": "How and where tenders are submitted",
    "currency": "Tender currency",
    "tender_security_required": "Whether tender security is required (yes/no)",
    "tender_security_amount": "Tender security amount or percentage",
    "tender_security_form": "Acceptable forms of tender security",
    "tender_security_validity_days": "Validity period required for tender security",
    "bid_validity_days": "Tender validity period",
    "max_completion_period": "Maximum or required completion / contract period",
    "site_visit_required": "Whether a site visit is mandatory (yes/no)",
    "site_visit_date": "Date of site visit",
    "pre_bid_meeting": "Pre-bid / pre-tender meeting details",
    "lots": "Lots, if the tender is split into lots (comma separated)",
    "joint_ventures_allowed": "Whether joint ventures are permitted (yes/no)",
    "mandatory_requirements": "Mandatory eligibility requirements (semicolon separated)",
    "key_personnel_requirements": "Required key personnel roles with qualifications/experience (semicolon separated, 'Role: requirement')",
    "equipment_requirements": "Required equipment with quantities (semicolon separated, 'Item: quantity')",
    "addenda": "Addenda issued (semicolon separated)",
    "financial_years_required": "Number of years of audited financial statements / financial history required",
}

# Decision catalogue. Each entry becomes one structured question; all fields sharing the key
# depend on it. stage A = foundational (asked before initial preparation).
# suggest: whether Studio may propose an answer from evidence (never for declarations or offers).
DECISIONS = {
    "bidder_structure": dict(
        stage="A", group="Participation and representation", order=10,
        text="How are you participating in this tender?", answer_type="selection",
        options=[("sole", "Independent (sole bidder)"), ("joint_venture", "Joint venture")],
        authority="explicit_authorisation", suggest=False,
    ),
    "lots": dict(
        stage="A", group="Participation and representation", order=20,
        text="Which lots are you bidding for?", answer_type="multi_selection",
        authority="explicit_authorisation", suggest=False,
    ),
    "eligibility_confirmed": dict(
        stage="A", group="Eligibility", order=30,
        text="Do you meet the tender's mandatory eligibility requirements listed below?", answer_type="selection",
        options=[("yes", "Yes"), ("no", "No"), ("unsure", "Unsure — check for me")],
        authority="confirmation", suggest=False,
    ),
    "site_visit": dict(
        stage="A", group="Eligibility", order=40,
        text="Has the company attended the required site visit or pre-bid meeting?", answer_type="selection",
        options=[("yes", "Attended"), ("no", "Not attended")],
        authority="confirmation", suggest=False, promotable=False,
    ),
    "jv_partner": dict(
        stage="B", group="Participation and representation", order=50,
        text="Name the joint venture partner(s) and lead partner.", answer_type="text",
        authority="explicit_authorisation", suggest=False, promotable=True,
        condition={"key": "bidder_structure", "op": "eq", "value": "joint_venture"},
    ),
    "authorised_representative": dict(
        stage="B", group="Participation and representation", order=60,
        text="Who is the authorised representative signing this tender?", answer_type="person",
        authority="explicit_authorisation", suggest=True,
    ),
    "power_of_attorney": dict(
        stage="B", group="Participation and representation", order=70,
        text="Will the signatory act under a power of attorney for this tender?", answer_type="selection",
        options=[("yes", "Yes — I will provide it"), ("no", "No — the signatory is a director")],
        authority="confirmation", suggest=False,
    ),
    "conflict_of_interest": dict(
        stage="B", group="Eligibility and declarations", order=110,
        text="Does the company have any conflict of interest in relation to this procurement?", answer_type="selection",
        options=[("no", "No"), ("yes", "Yes — declare details")],
        authority="explicit_authorisation", suggest=False,
    ),
    "debarment": dict(
        stage="B", group="Eligibility and declarations", order=120,
        text="Is the company currently debarred or suspended from public procurement?", answer_type="selection",
        options=[("no", "No"), ("yes", "Yes")],
        authority="explicit_authorisation", suggest=False,
    ),
    "litigation": dict(
        stage="B", group="Eligibility and declarations", order=130,
        text="Is the company involved in any current or past litigation that the tender asks you to declare?", answer_type="selection",
        options=[("none", "No"), ("yes", "Yes — declare details")],
        authority="explicit_authorisation", suggest=False,
    ),
    "addenda_acknowledged": dict(
        stage="B", group="Eligibility and declarations", order=140,
        text="Confirm the addenda you have received and taken into account", answer_type="multi_selection",
        authority="confirmation", suggest=False,
    ),
    "key_personnel": dict(
        stage="B", group="Project team", order=200,
        text="Who is your proposed {role}?", answer_type="person",
        authority="confirmation", suggest=True,
    ),
    "equipment_commitment": dict(
        stage="B", group="Equipment and resources", order=300,
        text="Commit the equipment the tender requires", answer_type="narrative",
        authority="confirmation", suggest=True,
    ),
    "completion_period": dict(
        stage="B", group="Technical commitments", order=400,
        text="Confirm the completion period you offer", answer_type="text",
        authority="explicit_authorisation", suggest=False,
    ),
    "subcontracting": dict(
        stage="B", group="Technical commitments", order=410,
        text="Will any works be subcontracted?", answer_type="selection",
        options=[("none", "No"), ("yes", "Yes — state to whom and for what")],
        authority="confirmation", suggest=False,
    ),
    "current_workload": dict(
        stage="B", group="Technical commitments", order=420,
        text="Do you have current contract commitments to declare?", answer_type="selection",
        options=[("none", "No current contracts"), ("yes", "Yes — list the contracts and the work outstanding")],
        authority="confirmation", suggest=False, promotable=True,
    ),
    "tender_price": dict(
        stage="B", group="Commercial offer", order=500,
        text="What is your total tender price (from your approved BoQ)?", answer_type="text",
        authority="explicit_authorisation", suggest=False,
    ),
    "discount": dict(
        stage="B", group="Commercial offer", order=510,
        text="Are you offering a discount?", answer_type="selection",
        options=[("none", "No discount"), ("yes", "Yes — state the discount")],
        authority="explicit_authorisation", suggest=False,
    ),
    "bid_validity": dict(
        stage="B", group="Commercial offer", order=520,
        text="Confirm your tender validity period.", answer_type="number",
        authority="explicit_authorisation", suggest=True,
    ),
    "technical_deviations": dict(
        stage="B", group="Commercial offer", order=530,
        text="Are you proposing any deviations from the technical specifications?", answer_type="selection",
        options=[("none", "No deviations"), ("yes", "Yes — describe the deviations")],
        authority="explicit_authorisation", suggest=False,
    ),
    "experience_projects": dict(
        stage="B", group="Experience", order=250,
        text="Which past projects should be presented as experience?", answer_type="multi_selection",
        authority="confirmation", suggest=True,
    ),
    "personnel_commitment": dict(
        stage="B", group="Project team", order=260,
        text="Confirm the proposed staff's commitments: appointment duration and time commitment",
        answer_type="text", authority="confirmation", suggest=True,
    ),
    "independent_determination": dict(
        stage="B", group="Eligibility and declarations", order=150,
        text="Certificate of Independent Tender Determination: which statement is true?", answer_type="selection",
        options=[("a", "(a) We arrived at our tender independently, without consultation or arrangement with any competitor"),
                 ("b", "(b) We have consulted or have arrangements with competitors, disclosed in attached documents")],
        authority="explicit_authorisation", suggest=False,
    ),
    "state_owned": dict(
        stage="B", group="Eligibility and declarations", order=160,
        text="Is the tenderer a state-owned enterprise or institution?", answer_type="selection",
        options=[("no", "No — we are not a state-owned enterprise or institution"),
                 ("yes", "Yes — we are state-owned but meet the requirements of ITT 3.8")],
        authority="explicit_authorisation", suggest=False,
    ),
    "commissions": dict(
        stage="B", group="Commercial offer", order=540,
        text="Have you paid, or will you pay, any commissions, gratuities or fees for this tender or contract?",
        answer_type="selection", options=[("none", "No"), ("yes", "Yes — declare them")],
        authority="explicit_authorisation", suggest=False,
    ),
    "discount_method": dict(
        stage="B", group="Commercial offer", order=515,
        text="How is the discount applied to calculate the net price? (e.g. '2% deducted from the total tender sum')",
        answer_type="text", authority="explicit_authorisation", suggest=False,
        condition={"key": "discount", "op": "neq", "value": "none"},
    ),
    "non_performance": dict(
        stage="B", group="Eligibility and declarations", order=135,
        text="Form CON-2: since the start of the reporting period, has any contract been not performed or withdrawn?",
        answer_type="selection", options=[("none", "No — contract non-performance did not occur"),
                                          ("not_performed", "Yes — contract(s) not performed (details required)"),
                                          ("withdrawn", "Yes — contract(s) withdrawn (details required)")],
        authority="explicit_authorisation", suggest=False,
    ),
    "no_corrupt_practice": dict(
        stage="B", group="Eligibility and declarations", order=170,
        text="Form SD2: do you confirm that the bidder, its servants, agents and subcontractors have not offered or been asked "
             "for any inducement, and will not engage in corrupt, fraudulent or collusive practice?",
        answer_type="selection", options=[("yes", "Yes — we make this declaration"), ("no", "No — we cannot make this declaration")],
        authority="explicit_authorisation", suggest=False,
    ),
    "code_of_ethics": dict(
        stage="B", group="Eligibility and declarations", order=175,
        text="Have you read the Public Procurement and Asset Disposal Act 2015, its Regulations and the Code of Ethics, and do "
             "you commit to abide by the Code?",
        answer_type="selection", options=[("yes", "Yes — we commit to the Code of Ethics"), ("no", "No")],
        authority="explicit_authorisation", suggest=False,
    ),
    "signatory_residence": dict(
        stage="B", group="Participation and representation", order=60,
        text="Where does the authorised signatory reside? (town, country — used in the sworn self-declarations)",
        answer_type="text", authority="confirmation", suggest=True,
    ),
    "financial_resources": dict(
        stage="B", group="Commercial offer", order=545,
        text="Which financial resources will fund this contract?",
        answer_type="narrative", authority="confirmation", suggest=True,
    ),
    "tender_security_route": dict(
        stage="C", group="Tender security", order=600,
        text="How will you provide the tender security?", answer_type="selection",
        options=[("autobonds", "Obtain a bid bond through AutoBonds"), ("existing", "I already have tender security"),
                 ("declaration", "Tender-securing declaration (if permitted)"), ("later", "Resolve this later")],
        authority="explicit_authorisation", suggest=False,
    ),
    "tender_security_reference": dict(
        stage="C", group="Tender security", order=610,
        text="Enter the tender security issuer and reference number.", answer_type="text",
        authority="confirmation", suggest=False,
        condition={"key": "tender_security_route", "op": "in", "value": ["existing", "autobonds"]},
    ),
}

STAGE_A_ALWAYS = ["bidder_structure"]  # UX09: eligibility is asked only when the mandatory requirements were identified

# ------------------------------------------------------------------ UX09 typed decision contract
# Every decision has a structured response type (the control Studio and Your Office show and the validation applied),
# the agent responsible, its downstream consumers and its blocking class. answer_type above stays the legacy display type.
RESPONSE_TYPES = ("boolean", "declaration", "single", "multi", "person_ranked", "projects", "number", "money", "date", "duration",
                  "personnel_commitments", "equipment_commitments", "financing", "upload", "confirm_value", "approval", "text")
TYPED = {
    "preparation_mandate": dict(response="single", agent="Studio", consumers=["AutoCompile scope"], blocking="processing"),
    "price_boq": dict(response="single", agent="Commercial", consumers=["QS pricing"], blocking="processing"),
    "bidder_structure": dict(response="single", agent="Company Intelligence", blocking="processing",
                             consumers=["Form of Tender", "ELI-1.1 / ELI-1.2", "JV forms", "power of attorney", "compliance index"]),
    "lots": dict(response="multi", agent="Tender Intelligence", blocking="processing",
                 consumers=["lot allocation of personnel and equipment", "bid securities per lot", "Form of Tender"]),
    "eligibility_confirmed": dict(response="single", agent="Examiner", blocking="processing", consumers=["qualification assessment"]),
    "site_visit": dict(response="single", agent="Company Intelligence", blocking="release",
                       consumers=["site visit certificate", "compliance index"]),
    "jv_partner": dict(response="text", agent="Company Intelligence", blocking="release", consumers=["JV forms", "Form of Tender"]),
    "authorised_representative": dict(response="person_ranked", agent="Company Intelligence", blocking="release",
                                      consumers=["Form of Tender", "declarations", "power of attorney", "covering letter"]),
    "power_of_attorney": dict(response="single", agent="Company Intelligence", blocking="release", consumers=["power of attorney"]),
    "conflict_of_interest": dict(response="declaration", agent="Company Intelligence", blocking="release", legal=True,
                                 consumers=["self-declaration forms", "Form of Tender"]),
    "debarment": dict(response="boolean", agent="Company Intelligence", blocking="release", legal=True, consumers=["self-declaration forms"]),
    "litigation": dict(response="declaration", agent="Company Intelligence", blocking="release", legal=True,
                       consumers=["litigation history form", "self-declaration forms"]),
    "addenda_acknowledged": dict(response="multi", agent="Tender Intelligence", blocking="release", consumers=["Form of Tender"]),
    "key_personnel": dict(response="person_ranked", agent="Technical", blocking="release",
                          consumers=["personnel schedule (PER-1)", "CV forms (PER-2)", "technical resource plan", "methodology",
                                     "qualification assessment", "examiner", "working draft"]),
    "equipment_commitment": dict(response="equipment_commitments", agent="Technical", blocking="release",
                                 consumers=["equipment forms (EQU)", "technical deployment plan", "resource allocation",
                                            "evidence requests", "examiner"]),
    "completion_period": dict(response="confirm_value", agent="Technical", blocking="release",
                              consumers=["Form of Tender", "work programme", "covering letter"]),
    "subcontracting": dict(response="declaration", agent="Technical", blocking="release", consumers=["subcontractor schedule"]),
    "current_workload": dict(response="declaration", agent="Company Intelligence", blocking="release",
                             consumers=["current commitments form", "financial capacity"]),
    "tender_price": dict(response="money", agent="Commercial", blocking="release",
                         consumers=["Form of Tender", "covering letter", "tender security request"]),
    "discount": dict(response="declaration", agent="Commercial", blocking="release", legal=True, consumers=["Form of Tender"]),
    "bid_validity": dict(response="confirm_value", agent="Tender Intelligence", blocking="release", legal=True,
                         consumers=["Form of Tender", "tender security request"]),
    "technical_deviations": dict(response="declaration", agent="Technical", blocking="release", legal=True,
                                 consumers=["Form of Tender", "technical proposal"]),
    "experience_projects": dict(response="projects", agent="Company Intelligence", blocking="release",
                                consumers=["general experience (EXP-4.1)", "specific experience (EXP-4.2)", "supporting evidence",
                                           "qualification assessment", "compliance index", "working draft"]),
    "personnel_commitment": dict(response="personnel_commitments", agent="Technical", blocking="release",
                                 consumers=["personnel schedule (PER-1)", "CV forms (PER-2)", "technical resource plan"]),
    "independent_determination": dict(response="single", agent="Company Intelligence", blocking="release", legal=True,
                                      consumers=["certificate of independent tender determination"]),
    "state_owned": dict(response="single", agent="Company Intelligence", blocking="release", legal=True, consumers=["ELI forms"]),
    "commissions": dict(response="declaration", agent="Commercial", blocking="release", legal=True, consumers=["Form of Tender"]),
    "discount_method": dict(response="text", agent="Commercial", blocking="release", legal=True, consumers=["Form of Tender"]),
    "non_performance": dict(response="declaration", agent="Company Intelligence", blocking="release", legal=True,
                            consumers=["CON-2 history of non-performing contracts"]),
    "no_corrupt_practice": dict(response="single", agent="Company Intelligence", blocking="release", legal=True,
                                consumers=["SD2 self-declaration"]),
    "code_of_ethics": dict(response="single", agent="Company Intelligence", blocking="release", legal=True, consumers=["self-declarations"]),
    "signatory_residence": dict(response="text", agent="Company Intelligence", blocking="release",
                                consumers=["sworn self-declarations"]),
    "financial_resources": dict(response="financing", agent="Commercial", blocking="release",
                                consumers=["financial resources form (FIN-3.2)", "qualification assessment"]),
    "tender_security_route": dict(response="single", agent="Commercial", blocking="release", consumers=["tender security request"]),
    "tender_security_reference": dict(response="text", agent="Commercial", blocking="release", consumers=["tender security"]),
}
FINANCING = [("own_funds", "Own funds"), ("existing_facility", "Existing credit facility"), ("proposed_facility", "Proposed facility")]
SOURCING = [("owned", "Owned"), ("hired", "Hired"), ("leased", "Leased"), ("unconfirmed", "Sourcing unconfirmed")]
TIME_COMMITMENT = [("full_time", "Full-time"), ("part_time", "Part-time"), ("custom", "Custom")]

# Form applicability values understood by the platform and the decision they depend on.
APPLICABILITY = {
    "always": None,
    "optional": None,
    "if_joint_venture": ("bidder_structure", "joint_venture"),
    "if_sole": ("bidder_structure", "sole"),
    "if_security_declaration": ("tender_security_route", "declaration"),
}


def decision_catalogue_text() -> str:
    lines = []
    for k, d in DECISIONS.items():
        t = d["text"].replace("{role}", "<role>")
        lines.append(f"- {k}: {t}")
    lines.append("- key_personnel:<role_slug> for a named role, e.g. key_personnel:project_manager")
    lines.append("- custom:<slug> for any other tender-specific decision not listed")
    return "\n".join(lines)
