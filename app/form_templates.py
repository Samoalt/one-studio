"""Template Library (2.3): validated schemas for known PPRA standard tender forms (Works).

Each template defines the form's semantics, not just its look:
- anchors: patterns that must ALL appear on the form's first page (code + content), so the form is located by
  what it contains, never by discovery order
- items: verbatim-structured blocks with precise answer bindings (source class + attribute or decision)
- choices: explicit alternative declarations bound to a customer decision

The compiled output has the same shape as an AI transcription, so the rest of the pipeline (resolver, Examiner,
renderer) treats template forms and discovered forms the same way. Templates are a starting structure: each one is
compared against the tender's own copy and differences are recorded as variations for engineering review.
"""

VERSION = "PPRA-SBD-Works/2.5"


def T(text):
    return {"type": "text", "text": text}


def F(key, label, cls, hint=None, decision=None, ftype="text", required=True):
    return {"type": "field", "key": key, "label": label, "source_class": cls, "attribute_hint": hint,
            "decision_key": decision, "field_type": ftype, "required": required}


def SIG(key="signature", label="Signature"):
    return F(key, label, "authorisation", ftype="signature")


def C(key, label, decision, options, value_map=None, hidden=False):
    """Explicit alternative statements; exactly one is selected from the customer's decision.

    hidden=True: a declaration gate. The statement is already printed as the form's own wording; the gate records
    the customer's explicit confirmation of it and prints nothing in the clean copy."""
    hint = "map:" + ",".join(f"{k}={v}" for k, v in (value_map or {}).items()) if value_map else None
    return {"type": "choice", "key": key, "label": label, "decision_key": decision, "attribute_hint": hint,
            "options": [{"value": v, "text": t} for v, t in options], "hidden": hidden}


def I(text, *slots):
    """Inline blanks: a sentence of the form with answers written into it, e.g. 'I, {declarant}, of P.O. Box {po_box}'.
    Each {key} names one of the slot fields."""
    return {"type": "inline", "text": text, "slots": list(slots)}


def R(key, caption, columns, cls, hint=None, decision=None, sheets=False):
    return {"type": "table", "caption": caption, "columns": columns, "rows": [], "repeating": True, "key": key,
            "source_class": cls, "attribute_hint": hint, "decision_key": decision, "field_type": "table", "sheets": sheets}


def X(caption, columns, rows):
    """Fixed table. A cell written as (cls, hint_or_decision, key) is an answer slot; a string is fixed text."""
    out_rows, cells = [], []
    for r_i, row in enumerate(rows):
        out = []
        for c_i, cell in enumerate(row):
            if isinstance(cell, tuple):
                cls, ref, key = cell
                out.append("")
                cells.append({"row": r_i, "col": c_i, "key": key, "source_class": cls, "field_type": "text",
                              "attribute_hint": ref if cls != "decision" else (cell[3] if len(cell) > 3 else None),
                              "decision_key": ref if cls == "decision" else None})
            else:
                out.append(cell)
        out_rows.append(out)
    return {"type": "table", "caption": caption, "columns": columns, "rows": out_rows, "repeating": False, "cells": cells}


def IDENTITY():
    return [F("tenderer_name", "Tenderer's Name", "company", "company.legal_name"),
            F("date", "Date", "authorisation"),
            F("jv_member", "JV Member's Name", "decision", decision="jv_partner"),
            F("itt", "ITT No. and title", "tender", "tender_reference, tender_title")]


FIN_METRICS = [
    ("Total Assets (TA)", "total_assets"), ("Total Liabilities (TL)", "total_liabilities"),
    ("Total Equity/Net Worth (NW)", "net_worth"), ("Current Assets (CA)", "current_assets"),
    ("Current Liabilities (CL)", "current_liabilities"), ("Working Capital (WC)", "working_capital"),
    ("Total Revenue (TR)", "revenue"), ("Profits Before Taxes (PBT)", "profit_before_tax"),
    ("Cash Flow from Operating Activities", "operating_cash_flow"),
]


def _fin_matrix(years=5):
    cols = ["Type of financial information"] + [f"Year {i}" for i in range(1, years + 1)]
    rows = [["Financial year"] + [("derived", f"fin:year@{i}", f"year_{i}") for i in range(1, years + 1)]]
    for label, metric in FIN_METRICS:
        rows.append([label] + [("derived", f"fin:{metric}@{i}", f"{metric}_{i}") for i in range(1, years + 1)])
    return X("Financial Data", cols, rows)


TEMPLATES = [
    {
        "family": "ELI-1.1", "title": "Tenderer Information Form", "pages": 1,
        "anchors": [r"ELI\s*[-–]?\s*1\.1", r"year of incorporation"],
        "items": [
            F("date", "Date", "authorisation"),
            F("itt", "ITT No. and title", "tender", "tender_reference, tender_title"),
            F("tenderer_name", "Tenderer's name", "company", "company.legal_name"),
            F("jv_members", "In case of Joint Venture (JV), name of each member", "decision", decision="jv_partner"),
            F("country", "Tenderer's actual or intended country of registration", "company", "company.country_of_registration"),
            F("year_incorporated", "Tenderer's actual or intended year of incorporation", "company", "company.year_of_incorporation"),
            F("legal_address", "Tenderer's legal address in country of registration", "company", "company.physical_address"),
            T("Tenderer's authorized representative information"),
            F("rep_name", "Name", "decision", decision="authorised_representative"),
            F("rep_address", "Address", "decision", decision="authorised_representative"),
            F("rep_telephone", "Telephone/Fax numbers", "decision", decision="authorised_representative"),
            F("rep_email", "E-mail address", "decision", decision="authorised_representative"),
            T("1. Attached are copies of original documents of: Articles of Incorporation (or equivalent documents of "
              "constitution or association), and/or documents of registration of the legal entity named above, in "
              "accordance with ITT 3.6; in case of JV, letter of intent to form JV or JV agreement, in accordance with "
              "ITT 3.5; in case of state-owned enterprise or institution, documents establishing legal and financial "
              "autonomy, operation under commercial law, and that the Tenderer is not under the supervision of the "
              "Procuring Entity."),
            T("2. Included are the organizational chart and a list of Board of Directors."),
        ],
    },
    {
        "family": "PER-1", "title": "Contractor's Representative and Key Personnel Schedule", "pages": 1,
        "anchors": [r"PER\s*[-–]?\s*1\b", r"Key Personnel"],
        "items": [
            T("Tenderers should provide the names and details of the suitably qualified Contractor's Representative "
              "and Key Personnel to perform the Contract. The data on their experience should be supplied using the "
              "Form PER-2 below for each candidate."),
            R("team", "Contractor's Representative and Key Personnel",
              ["Title of position", "Name of candidate", "Duration of appointment",
               "Time commitment for this position", "Expected time schedule for this position"],
              "decision", "records:team", "key_personnel"),
        ],
    },
    {
        "family": "PER-2", "title": "Resume and Declaration - Contractor's Representative and Key Personnel", "pages": 2,
        "anchors": [r"PER\s*[-–]?\s*2\b", r"Resume|Curriculum"],
        "items": [
            F("tenderer_name", "Name of Tenderer", "company", "company.legal_name"),
            F("position", "Position [#1]: title of position from Form PER-1", "decision", decision="key_personnel"),
            T("Personnel information"),
            F("name", "Name", "decision", decision="key_personnel"),
            F("dob", "Date of birth", "decision", decision="key_personnel"),
            F("address", "Address", "decision", decision="key_personnel"),
            F("email", "E-mail", "decision", decision="key_personnel"),
            F("prof_qual", "Professional qualifications", "decision", decision="key_personnel"),
            F("acad_qual", "Academic qualifications", "decision", decision="key_personnel"),
            F("languages", "Language proficiency (speaking, reading and writing)", "decision", decision="key_personnel"),
            T("Present employment"),
            F("employer_address", "Address of employer", "company", "company.postal_address"),
            F("employer_telephone", "Telephone", "company", "company.telephone"),
            F("employer_contact", "Contact (manager / personnel officer)", "company", "company.contact_person"),
            F("employer_fax", "Fax", "company", "company.fax", required=False),
            F("job_title", "Job title", "decision", decision="key_personnel"),
            F("years_with_employer", "Years with present employer", "decision", decision="key_personnel"),
            T("Summarize professional experience in reverse chronological order. Indicate particular technical and "
              "managerial experience relevant to the project."),
            R("experience", "Project experience", ["Project", "Role", "Duration of involvement", "Relevant experience"],
              "decision", "records:person_projects", "key_personnel"),
            T("Declaration"),
            T("I, the undersigned, certify that to the best of my knowledge and belief, the information contained in "
              "this Form PER-2 correctly describes myself, my qualifications and my experience. I confirm that I am "
              "available as certified in the following table and throughout the expected time schedule for this "
              "position as provided in the Tender:"),
            X("Commitment details", ["Commitment to duration of contract", "Time commitment"],
              [[("decision", "personnel_commitment", "commit_duration"), ("decision", "personnel_commitment", "commit_time")]]),
            T("I understand that any misrepresentation or omission in this Form may: (a) be taken into consideration "
              "during Tender evaluation; (b) result in my disqualification from participating in the Tender; (c) "
              "result in my dismissal from the contract."),
            F("declarant", "Name of Contractor's Representative or Key Personnel", "decision", decision="key_personnel"),
            SIG("person_signature"), F("person_date", "Date (day month year)", "authorisation"),
            T("Countersignature of authorized representative of the Tenderer:"),
            SIG("rep_signature"), F("rep_date", "Date (day month year)", "authorisation"),
        ],
    },
    {
        "family": "FIN-3.1", "title": "Financial Situation and Performance", "pages": 2,
        "anchors": [r"FIN\s*[-–]?\s*3\.1", r"Financial Situation"],
        "items": IDENTITY() + [
            F("currency", "Type of financial information in (currency)", "derived", "fin:currency"),
            F("years", "Historic information for previous years", "derived", "fin:years"),
            _fin_matrix(5),
            T("*Refer to ITT 15 for the exchange rate."),
        ],
    },
    {
        "family": "FIN-3.2", "title": "Average Annual Construction Turnover", "pages": 1,
        "anchors": [r"FIN\s*[-–]?\s*3\.2", r"Average Annual Construction Turnover"],
        "items": IDENTITY() + [
            X("Annual turnover data (construction only)",
              ["Year", "Amount", "Currency", "Exchange rate", "Kenya Shilling equivalent"],
              [[("derived", f"fin:year@{i}", f"year_{i}"), ("derived", f"fin:turnover@{i}", f"amount_{i}"),
                ("derived", f"fin:currency@{i}", f"currency_{i}"), ("derived", f"fin:fx@{i}", f"fx_{i}"),
                ("derived", f"fin:turnover_kes@{i}", f"kes_{i}")] for i in range(1, 6)]),
            F("average", "Average Annual Construction Turnover", "derived", "calc:avg_turnover"),
            T("* See Section III, Evaluation and Qualification Criteria, Sub-Factor 3.2."),
        ],
    },
    {
        "family": "EXP-4.2(a)", "title": "Specific Construction and Contract Management Experience", "pages": 2,
        "anchors": [r"EXP\s*[-–]?\s*4\.2\s*\(?\s*a", r"Specific Construction"],
        "items": IDENTITY() + [
            R("similar", "Similar contract information",
              ["Contract Identification", "Award date", "Completion date", "Role in Contract",
               "Total Contract Amount (Kenya Shilling)", "If member in a JV or sub-contractor, participation in total contract amount",
               "Procuring Entity's Name", "Address", "Telephone/fax number", "E-mail",
               "Description of the similarity in accordance with Sub-Factor 4.2(a) of Section III"],
              "decision", "records:projects_selected", "experience_projects", sheets=True),
        ],
    },
    {
        "family": "EXP-4.1", "title": "General Construction Experience", "pages": 1,
        "anchors": [r"EXP\s*[-–]?\s*4\.1", r"General\s*Construction\s*Experience"],
        "items": IDENTITY() + [
            R("contracts", "General construction experience",
              ["Starting Year", "Ending Year", "Contract name", "Brief description of the works performed by the Tenderer",
               "Amount of contract", "Name of Procuring Entity", "Address", "Role of Tenderer"],
              "decision", "records:projects_selected", "experience_projects", sheets=True),
        ],
    },
    {
        "family": "CBQ", "title": "Tenderer's Eligibility - Confidential Business Questionnaire", "pages": 3,
        "anchors": [r"Confidential Business Questionnaire", r"Registered Company|Sole Proprietor"],
        "items": [
            T("Tenderer is instructed to complete the particulars required in this Form, one form for each entity if "
              "Tender is a JV. Tenderer is further reminded that it is an offence to give false information on this Form."),
            T("(a) Tenderer's details"),
            F("pe_name", "Name of the Procuring Entity", "tender", "procuring_entity"),
            F("reference", "Reference Number of the Tender", "tender", "tender_reference"),
            F("opening", "Date and Time of Tender Opening", "tender", "closing_date"),
            F("tenderer_name", "Name of the Tenderer", "company", "company.legal_name"),
            F("country", "Country", "company", "company.country_of_registration"),
            F("city", "City", "company", "company.city"),
            F("location", "Location", "company", "company.physical_address"),
            F("building", "Building", "company", "company.building", required=False),
            F("floor", "Floor", "company", "company.floor", required=False),
            F("postal", "Postal Address", "company", "company.postal_address"),
            F("contact", "Name and email of contact person", "company", "company.contact_person"),
            F("telephone", "Telephone", "company", "company.telephone"),
            F("licence", "Current Trade License Registration Number and Expiring date", "company", "company.trade_licence"),
            F("registering_body", "Name, country and full address of Registering Body/Agency", "company", "company.registering_body"),
            F("nature", "Description of Nature of Business", "company", "company.nature_of_business"),
            F("max_value", "Maximum value of business which the Tenderer handles", "company", "company.max_business_value"),
            F("stock_exchange", "State if Tenderer's Company is listed in stock exchange", "company", "company.stock_exchange_listing"),
            T("(b) Sole Proprietor, provide the following details."),
            F("sp_name", "Name in full", "company", "person.name"), F("sp_age", "Age", "company", "person.age"),
            F("sp_nationality", "Nationality", "company", "person.nationality"),
            F("sp_origin", "Country of Origin", "company", "person.country_of_origin"),
            F("sp_citizenship", "Citizenship", "company", "person.citizenship"),
            T("(c) Partnership, provide the following details."),
            R("partners", "Partners", ["Names of Partners", "Nationality", "Citizenship", "% Shares owned"], "company", "records:partners"),
            T("(d) Registered Company, provide the following details."),
            F("company_type", "Private or public Company", "company", "company.company_type"),
            F("nominal_capital", "Nominal capital, Kenya Shillings (equivalent)", "company", "company.nominal_capital"),
            F("issued_capital", "Issued capital, Kenya Shillings (equivalent)", "company", "company.issued_capital"),
            R("directors", "Directors", ["Names of Director", "Nationality", "Citizenship", "% Shares owned"], "company", "records:directors"),
            T("(e) Disclosure of interest - Interest of the Firm in the Procuring Entity."),
            C("interest", "Are there any person/persons in the Procuring Entity who has/have an interest or relationship in this firm?",
              "conflict_of_interest", [("no", "No"), ("yes", "Yes")]),
            R("interest_details", "If yes, provide details",
              ["Names of Person", "Designation in the Procuring Entity", "Interest or Relationship with Tenderer"],
              "decision", None, "conflict_of_interest"),
            X("Conflict of interest disclosure", ["Type of Conflict", "Disclosure YES OR NO", "If YES provide details of the relationship with Tenderer"],
              [[t, ("decision", "conflict_of_interest", f"coi_{i}_yn"), ("decision", "conflict_of_interest", f"coi_{i}_details")]
               for i, t in enumerate([
                   "Tenderer directly or indirectly controls, is controlled by or is under common control with another tenderer.",
                   "Tenderer receives or has received any direct or indirect subsidy from another tenderer.",
                   "Tenderer has the same legal representative as another tenderer.",
                   "Tenderer has a relationship with another tenderer, directly or through common third parties, that puts it in a position to influence the tender of another tenderer, or influence the decisions of the Procuring Entity regarding this tendering process.",
                   "Any of the Tenderer's affiliates participated as a consultant in the preparation of the design or technical specifications of the works that are the subject of the tender.",
                   "Tenderer would be providing goods, works, non-consulting services or consulting services during implementation of the contract specified in this Tender Document.",
                   "Tenderer has a close business or family relationship with a professional staff of the Procuring Entity who are directly or indirectly involved in the preparation of the Tender document or specifications of the Contract, and/or the Tender evaluation process of such contract.",
                   "Tenderer has a close business or family relationship with a professional staff of the Procuring Entity who would be involved in the implementation or supervision of such Contract.",
               ], start=1)]),
            T("Certification: On behalf of the Tenderer, I certify that the information given above is complete, current "
              "and accurate as at the date of submission."),
            F("signatory_name", "Name of authorised person", "authorisation"),
            F("signatory_capacity", "Capacity/Position of authorised signatory", "authorisation"),
            SIG(), F("signing_date", "Date of signing", "authorisation"),
        ],
    },
    {
        "family": "FORM OF TENDER", "title": "Form of Tender", "pages": 4,
        "anchors": [r"FORM OF TENDER", r"Dear Sirs|we,? the undersigned"],
        "items": [
            T("The Tenderer must prepare this Form of Tender on stationery with its letterhead clearly showing the "
              "Tenderer's complete name and business address."),
            F("submission_date", "Date of this Tender submission", "authorisation"),
            F("tender_name", "Tender Name and Identification", "tender", "tender_title, tender_reference"),
            F("alternative", "Alternative No.", "tender", "alternative_no", required=False),
            F("to", "To", "tender", "procuring_entity"),
            T("Dear Sirs,"),
            T("1. In accordance with the Conditions of Contract, Specifications, Drawings and Bills of Quantities for the "
              "execution of the above named Works, we, the undersigned offer to construct and complete the Works and "
              "remedy any defects therein for the sum of:"),
            F("price_figures", "Amount in figures", "decision", decision="tender_price"),
            F("price_words", "Amount in words", "decision", decision="tender_price"),
            T("2. We undertake, if our tender is accepted, to commence the Works as soon as is reasonably possible after "
              "the receipt of the notice to commence, and to complete the whole of the Works comprised in the Contract "
              "within the time stated in the Special Conditions of Contract."),
            F("binding_until", "We agree to adhere by this tender until", "derived", "calc:validity_expiry"),
            T("4. We understand that you are not bound to accept the lowest or any tender you may receive."),
            T("5. We, the undersigned, further declare that:"),
            T("i) No reservations: We have examined and have no reservations to the tender document, including Addenda issued in accordance with ITT 28:"),
            F("addenda", "Addenda", "decision", decision="addenda_acknowledged"),
            C("eligibility", "ii) Eligibility", "conflict_of_interest",
              [("affirm", "We meet the eligibility requirements and have no conflict of interest in accordance with ITT 3 and 4.")],
              {"no": "affirm"}),
            C("not_suspended", "iii) Tender-Securing Declaration", "debarment",
              [("affirm", "We have not been suspended nor declared ineligible by the Procuring Entity based on execution of a "
                          "Tender-Securing or Proposal-Securing Declaration in accordance with ITT 19.8.")],
              {"no": "affirm"}),
            T("iv) Conformity: We offer to execute in conformity with the tendering documents and in accordance with the "
              "implementation and completion specified in the construction schedule, the following Works:"),
            F("works", "Brief description of the Works", "tender", "tender_title"),
            T("v) Tender Price: The total price of our Tender, excluding any discounts offered, is:"),
            F("total_figures", "Total price - figures", "decision", decision="tender_price"),
            F("total_words", "Total price - words", "decision", decision="tender_price"),
            T("vi) Discounts: The discounts offered and the methodology for their application are:"),
            F("discounts", "The discounts offered are", "decision", decision="discount"),
            F("discount_method", "The exact method of calculations to determine the net price after application of discounts",
              "decision", decision="discount_method"),
            F("validity", "Tender Validity Period", "decision", decision="bid_validity"),
            T("Performance Security: If our Tender is accepted, we commit to obtain a Performance Security in accordance "
              "with the Tendering document. One Tender per Tenderer: We are not submitting any other Tender(s) as an "
              "individual Tender, and we are not participating in any other Tender(s) as a Joint Venture member or as a "
              "sub-contractor. Suspension and Debarment: We, along with any of our subcontractors, suppliers, "
              "manufacturers or service providers, are not subject to a temporary suspension or a debarment imposed by the PPRA."),
            C("state_owned", "State-owned enterprise or institution", "state_owned",
              [("no", "We are not a state-owned enterprise or institution."),
               ("yes", "We are a state-owned enterprise or institution but meet the requirements of ITT 3.8.")]),
            T("Commissions, gratuities, fees: We have paid, or will pay the following commissions, gratuities, or fees "
              "with respect to the tender process or execution of the Contract (if none, \"none\"):"),
            R("commissions", "Commissions, gratuities, or fees", ["Name of Recipient", "Address", "Reason", "Amount"],
              "decision", None, "commissions"),
            T("Binding Contract; Not Bound to Accept; Fraud and Corruption; Collusive practices: we have signed the "
              "Certificate of Independent Tender Determination; Code of Ethics; Beneficial Ownership Information: as set "
              "out in the tender document, which we accept in full."),
            T("We, the Tenderer, have duly completed, signed and stamped the following Forms as part of our Tender: "
              "a) Tenderer's Eligibility - Confidential Business Questionnaire; b) Certificate of Independent Tender "
              "Determination; c) Self-Declaration of the Tenderer; d) Declaration and commitment to the Code of Ethics."),
            F("tenderer_name", "Name of the Tenderer", "company", "company.legal_name"),
            F("signatory_name", "Name of the person duly authorized to sign the Tender on behalf of the Tenderer", "authorisation"),
            F("signatory_title", "Title of the person signing the Tender", "authorisation"),
            SIG("signature", "Signature of the person named above"),
            F("signing_date", "Date signed", "authorisation"),
        ],
    },
    {
        "family": "CITD", "title": "Certificate of Independent Tender Determination", "pages": 1,
        "anchors": [r"INDEPENDENT TENDER DETERMINATION", r"competitor"],
        "items": [
            F("pe", "Name of Procuring Entity", "tender", "procuring_entity"),
            F("tender", "Name and number of tender", "tender", "tender_title, tender_reference"),
            F("tenderer", "Name of Tenderer", "company", "company.legal_name"),
            T("I certify, on behalf of the Tenderer, that: 1. I have read and I understand the contents of this "
              "Certificate; 2. I understand that the Tender will be disqualified if this Certificate is found not to be "
              "true and complete in every respect; 3. I am the authorized representative of the Tenderer with authority "
              "to sign this Certificate, and to submit the Tender on behalf of the Tenderer; 4. For the purposes of this "
              "Certificate and the Tender, the word \"competitor\" shall include any individual or organization, other "
              "than the Tenderer, whether or not affiliated with the Tenderer, who has been requested to submit a Tender "
              "in response to this request for tenders, or could potentially submit a tender based on their "
              "qualifications, abilities or experience;"),
            C("disclosure", "5. The Tenderer discloses that (check one):", "independent_determination",
              [("a", "a) The Tenderer has arrived at the Tender independently from, and without consultation, "
                     "communication, agreement or arrangement with, any competitor;"),
               ("b", "b) The Tenderer has entered into consultations, communications, agreements or arrangements with "
                     "one or more competitors regarding this request for tenders, and the Tenderer discloses, in the "
                     "attached document(s), complete details thereof.")]),
            T("6.-8. In particular, there has been no consultation, communication, agreement or arrangement with any "
              "competitor regarding prices, methods, factors or formulas used to calculate prices, the intention or "
              "decision to submit or not to submit a tender, the quality, quantity, specifications or delivery "
              "particulars, and the terms of the Tender have not been and will not be knowingly disclosed to any "
              "competitor, except as specifically disclosed pursuant to paragraph 5(b) above."),
            F("signatory_name", "Name", "authorisation"),
            F("signatory_title", "Title", "authorisation"),
            SIG(), F("signing_date", "Date", "authorisation"),
        ],
    },
    {
        # rev 2 (2.6): never located on the FIN-3.4 page (run 9-11: FIN-3.4 was superseded by a misplaced FIN-3.3)
        "family": "FIN-3.3", "title": "Financial Resources", "pages": 1, "rev": 2,
        "anchors": [r"FIN\s*[-–]?\s*3\.3", r"sources? of financing"],
        "items": IDENTITY() + [
            T("Specify proposed sources of financing, such as liquid assets, unencumbered real assets, lines of credit, "
              "and other financial means, net of current commitments, available to meet the total construction cash flow "
              "demands of the subject contract or contracts as specified in Section III, Evaluation and Qualification Criteria."),
            R("resources", "Financial Resources", ["No.", "Source of financing", "Amount (Kenya Shilling equivalent)"],
              "decision", "records:financial_resources", "financial_resources"),
        ],
    },
    {
        # rev 2 (2.5): one form per required equipment item (Form Instance Compiler), one field per attribute
        "family": "EQU", "title": "Equipment", "pages": 1, "rev": 2,
        "anchors": [r"EQUIPMENT", r"Item of equipment", r"manufacturer"],
        "items": [
            T("The Tenderer shall provide adequate information to demonstrate clearly that it has the capability to meet "
              "the requirements for the key equipment listed in Section III, Evaluation and Qualification Criteria. A "
              "separate Form shall be prepared for each item of equipment listed, or for alternative equipment proposed by "
              "the Tenderer."),
            F("tenderer_name", "Tenderer's Name", "company", "company.legal_name"),
            F("item", "Item of equipment", "derived", "instance:label"),
            T("Equipment information"),
            F("manufacturer", "Name of manufacturer", "company", "equipment.manufacturer"),
            F("model", "Model and power rating", "company", "equipment.model"),
            F("capacity", "Capacity", "company", "equipment.capacity"),
            F("year", "Year of manufacture", "company", "equipment.year_of_manufacture"),
            T("Current status"),
            F("location", "Current location", "company", "equipment.location"),
            F("commitments", "Details of current commitments", "company", "equipment.commitments"),
            T("Source"),
            F("source", "Indicate source of the equipment (owned, rented, leased, specially manufactured)", "company", "equipment.ownership"),
            T("Omit the following information for equipment owned by the Tenderer."),
            F("owner", "Owner: name, address, telephone, fax, e-mail", "company", "equipment.owner"),
            F("agreements", "Agreements: details of rental / lease / manufacture agreements specific to the project", "company",
              "equipment.agreements"),
        ],
    },
    {
        "family": "SD1", "title": "Self Declaration that the Person/Tenderer is not Debarred", "pages": 1,
        "anchors": [r"FORM\s*SD\s*[-–]?\s*1\b", r"debarred"],
        "items": [
            T("SELF DECLARATION THAT THE PERSON/TENDERER IS NOT DEBARRED IN THE MATTER OF THE PUBLIC PROCUREMENT AND "
              "ASSET DISPOSAL ACT 2015."),
            I("I, {declarant}, of Post Office Box {po_box} being a resident of {resident_of} in the Republic of {republic} "
              "do hereby make a statement as follows: -",
              F("declarant", "Name of the declarant", "authorisation"),
              F("po_box", "Post Office Box", "company", "company.postal_address"),
              F("resident_of", "Town of residence of the declarant", "decision", "part:town", "signatory_residence"),
              F("republic", "Republic of", "decision", "part:country", "signatory_residence")),
            I("1. THAT I am the Company Secretary/ Chief Executive/Managing Director/Principal Officer/Director of "
              "{company} (insert name of the Company) who is a Bidder in respect of Tender No. {tender_no} for "
              "{tender_title} (insert tender title/description) for {pe} (insert name of the Procuring entity) and duly "
              "authorized and competent to make this statement.",
              F("company", "Name of the Company", "company", "company.legal_name"),
              F("tender_no", "Tender No.", "tender", "tender_reference"),
              F("tender_title", "Tender title/description", "tender", "tender_title"),
              F("pe", "Name of the Procuring Entity", "tender", "procuring_entity")),
            T("2. THAT the aforesaid Bidder, its Directors and subcontractors have not been debarred from participating "
              "in procurement proceeding under Part IV of the Act."),
            T("3. THAT what is deponed to here in above is true to the best of my knowledge, information and belief."),
            C("not_debarred", "Declaration that the bidder is not debarred (Form SD1)", "debarment",
              [("affirm", "The bidder, its directors and subcontractors have not been debarred.")], {"no": "affirm"}, hidden=True),
            F("title", "Title", "authorisation"), SIG(), F("date", "Date", "authorisation"),
            F("stamp", "Bidder Official Stamp", "authorisation", ftype="signature"),
        ],
    },
    {
        "family": "SD2", "title": "Self Declaration that the Person/Tenderer will not Engage in any Corrupt or Fraudulent Practice",
        "pages": 1,
        "anchors": [r"FORM\s*SD\s*[-–]?\s*2\b", r"corrupt"],
        "items": [
            T("SELF DECLARATION THAT THE PERSON/TENDERER WILL NOT ENGAGE IN ANY CORRUPT OR FRAUDULENT PRACTICE."),
            I("I, {declarant} of P.O. Box {po_box} being a resident of {resident_of} in the Republic of {republic} do "
              "hereby make a statement as follows: -",
              F("declarant", "Name of the declarant", "authorisation"),
              F("po_box", "P.O. Box", "company", "company.postal_address"),
              F("resident_of", "Town of residence of the declarant", "decision", "part:town", "signatory_residence"),
              F("republic", "Republic of", "decision", "part:country", "signatory_residence")),
            I("1. THAT I am the Chief Executive/Managing Director/Principal Officer/Director of {company} (insert name of "
              "the Company) who is a Bidder in respect of Tender No. {tender_no} for {tender_title} (insert tender "
              "title/description) for {pe} (insert name of the Procuring entity) and duly authorized and competent to make "
              "this statement.",
              F("company", "Name of the Company", "company", "company.legal_name"),
              F("tender_no", "Tender No.", "tender", "tender_reference"),
              F("tender_title", "Tender title/description", "tender", "tender_title"),
              F("pe", "Name of the Procuring Entity", "tender", "procuring_entity")),
            I("2. THAT the aforesaid Bidder, its servants and/or agents/subcontractors will not engage in any corrupt or "
              "fraudulent practice and has not been requested to pay any inducement to any member of the Board, "
              "Management, Staff and/or employees and/or agents of {pe2} (insert name of the Procuring entity) which is "
              "the procuring entity.",
              F("pe2", "Name of the Procuring Entity (paragraph 2)", "tender", "procuring_entity")),
            I("3. THAT the aforesaid Bidder, its servants and/or agents/subcontractors have not offered any inducement to "
              "any member of the Board, Management, Staff and/or employees and/or agents of {pe3} (name of the procuring "
              "entity).",
              F("pe3", "Name of the Procuring Entity (paragraph 3)", "tender", "procuring_entity")),
            T("4. THAT the aforesaid Bidder will not engage /has not engaged in any corrosive practice with other bidders "
              "participating in the subject tender."),
            T("5. THAT what is deponed to here in above is true to the best of my knowledge information and belief."),
            C("no_corruption", "Declaration of no corrupt or fraudulent practice (Form SD2)", "no_corrupt_practice",
              [("affirm", "The bidder will not engage, and has not engaged, in corrupt, fraudulent or collusive practice.")],
              {"yes": "affirm"}, hidden=True),
            F("title", "Title", "authorisation"), SIG(), F("date", "Date", "authorisation"),
            F("stamp", "Bidder's Official Stamp", "authorisation", ftype="signature"),
        ],
    },
    {
        "family": "CODE OF ETHICS", "title": "Declaration and Commitment to the Code of Ethics", "pages": 1,
        "anchors": [r"CODE\s+OF\s+ETHICS", r"commit to abide|abide by the provisions"],
        "items": [
            I("I {declarant} (person) on behalf of (Name of the Business/ Company/Firm) {company} declare that I have read "
              "and fully understood the contents of the Public Procurement & Asset Disposal Act, 2015, Regulations and the "
              "Code of Ethics for persons participating in Public Procurement and Asset Disposal and my responsibilities "
              "under the Code.",
              F("declarant", "Name of the declarant", "authorisation"),
              F("company", "Name of the Business/Company/Firm", "company", "company.legal_name")),
            T("I do here by commit to abide by the provisions of the Code of Ethics for persons participating in Public "
              "Procurement and Asset Disposal."),
            C("commitment", "Commitment to the Code of Ethics", "code_of_ethics",
              [("affirm", "Read and committed to the Code of Ethics.")], {"yes": "affirm"}, hidden=True),
            F("signatory_name", "Name of Authorized signatory", "authorisation"), SIG("sign", "Sign"),
            F("position", "Position", "authorisation"),
            F("office_address", "Office address", "company", "company.physical_address"),
            F("telephone", "Telephone", "company", "company.telephone"),
            F("email", "E-mail", "company", "company.email"),
            F("firm", "Name of the Firm/Company", "company", "company.legal_name"),
            F("date", "Date", "authorisation"),
            F("seal", "Company Seal/ Rubber Stamp where applicable", "authorisation", ftype="signature"),
            T("Witness"),
            F("witness_name", "Witness name", "authorisation"), SIG("witness_sign", "Witness sign"),
            F("witness_date", "Witness date", "authorisation"),
        ],
    },
    {
        "family": "FIN-3.4", "title": "Current Contract Commitments / Works in Progress", "pages": 1,
        "anchors": [r"FIN\s*[-–]?\s*3\.4", r"Current Contract Commitments"],
        "items": IDENTITY() + [
            T("Tenderers and each member to a JV should provide information on their current commitments on all contracts "
              "that have been awarded, or for which a letter of intent or acceptance has been received, or for contracts "
              "approaching completion, but for which an unqualified, full completion certificate has yet to be issued."),
            R("commitments", "Current Contract Commitments",
              ["No.", "Name of Contract", "Procuring Entity's Contact Address, Tel", "Value of Outstanding Work [Current Kenya Shilling Equivalent]",
               "Estimated Completion Date", "Average Monthly Invoicing Over Last Six Months [Kenya Shilling/month]"],
              "decision", None, "current_workload"),
        ],
    },
    {
        "family": "CON-2", "title": "Historical Contract Non-Performance, Pending Litigation and Litigation History", "pages": 2,
        "anchors": [r"CON\s*[-–]?\s*2", r"Non[- ]Performance|Litigation"],
        "items": IDENTITY() + [
            F("since_year", "Reporting period starts 1st January of (year)", "derived", "calc:history_year"),
            T("Non-Performed Contracts in accordance with Section III, Evaluation and Qualification Criteria"),
            C("non_performance", "", "non_performance",
              [("none", "Contract non-performance did not occur since 1st January [insert year] specified in Section III, "
                        "Evaluation and Qualification Criteria, Sub-Factor 2.1."),
               ("not_performed", "Contract(s) not performed since 1st January [insert year] specified in Section III, "
                                 "Evaluation and Qualification Criteria, requirement 2.1"),
               ("withdrawn", "Contract(s) withdrawn since 1st January [insert year] specified in Section III, Evaluation "
                             "and Qualification Criteria, requirement 2.1")]),
            R("non_performed", "Details for non-performed or withdrawn contracts",
              ["Year", "Non-performed portion of contract", "Contract Identification",
               "Total Contract Amount (current value, currency, exchange rate and Kenya Shilling equivalent)"],
              "decision", None, "non_performance"),
            T("Pending Litigation, in accordance with Section III, Evaluation and Qualification Criteria"),
            C("pending", "", "litigation",
              [("none", "No pending litigation in accordance with Section III, Evaluation and Qualification Criteria, Sub-Factor 2.3."),
               ("pending", "Pending litigation in accordance with Section III, Evaluation and Qualification Criteria, "
                           "Sub-Factor 2.3 as indicated below.")], {"no": "none", "none": "none", "yes": "pending"}),
            R("pending_details", "Details for pending litigation",
              ["Year of dispute", "Amount in dispute (currency)", "Contract Identification", "Name of Procuring Entity",
               "Matter in dispute", "Party who initiated the dispute", "Status of dispute"], "decision", None, "litigation"),
            T("Litigation History in accordance with Section III, Evaluation and Qualification Criteria"),
            C("history", "", "litigation",
              [("none", "No Litigation History in accordance with Section III, Evaluation and Qualification Criteria, Sub-Factor 2.4."),
               ("history", "Litigation History in accordance with Section III, Evaluation and Qualification Criteria, "
                           "Sub-Factor 2.4 as indicated below.")], {"no": "none", "none": "none", "yes": "history"}),
            R("history_details", "Details for litigation history",
              ["Year of award", "Outcome as percentage of net worth", "Contract Identification", "Name of Procuring Entity",
               "Matter in dispute", "Party who initiated the dispute", "Reason(s) for litigation and award decision"],
              "decision", None, "litigation"),
            T("Include details relating to potential bid-rigging practices such as previous occasions where tenders were "
              "withdrawn, joint bids with competitors, subcontracting work to unsuccessful tenderers, etc."),
        ],
    },
]

BENCHMARK_FAMILIES = ["ELI-1.1", "PER-1", "PER-2", "FIN-3.1", "EXP-4.2(a)", "CBQ", "FORM OF TENDER"]


def _compile(it: dict) -> dict:
    return {"type": it["type"], "text": it.get("text"), "label": it.get("label"), "page": None,
            "required": it.get("required", True), "key": it.get("key"), "field_type": it.get("field_type"),
            "source_class": it.get("source_class"), "attribute_hint": it.get("attribute_hint"),
            "decision_key": it.get("decision_key"), "caption": it.get("caption"), "columns": it.get("columns") or [],
            "rows": it.get("rows") or [], "repeating": it.get("repeating"), "cells": it.get("cells") or [],
            "options": it.get("options") or [], "sheets": it.get("sheets", False), "hidden": it.get("hidden", False)}


def compile_template(t: dict) -> list[dict]:
    """Template items -> transcription-shaped blocks for the shared pipeline."""
    out = []
    for it in t["items"]:
        if it["type"] == "inline":
            out.append({"type": "inline", "text": it["text"], "slots": [_compile(x) for x in it["slots"]]})
            continue
        b = _compile(it)
        out.append(b)
    return out
