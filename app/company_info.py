"""Build 1.8.1 — structured company information: the Company Master's company-level details, presented the way a
contractor's profile is read (legal identity, contact, addresses, directors and ownership, banking, advisers) instead
of a list of raw attributes. Nothing is rewritten: each value is the live CompanyFact, with its source.

Hygiene is shown, not hidden: a value that reads like explanatory text rather than a detail, an e-mail on another
company's domain, or a detail filed under the wrong heading is flagged for the person to check."""
import re
from collections import Counter

from .models import CompanyFact

SECTIONS = [
    ("legal", "Legal identity", [
        ("legal_name|registered_name|company_name", "Registered name"), ("trading_name|business_name", "Trading name"),
        ("registration_number|company_number|incorporation_number|reg_no", "Registration number"),
        ("incorporation_date|date_of_incorporation|registration_date", "Date of incorporation"),
        ("country_of_registration|country_of_incorporation|jurisdiction", "Country of registration"),
        ("company_type|legal_form|type_of_company|form_of_business", "Type of company"),
        ("kra_pin|pin|tax_pin|tax_id|vat", "KRA PIN"), ("nca_category|nca_registration|nca_class|contractor_category", "NCA category"),
        ("trade_licence|business_permit|single_business_permit", "Business permit"), ("agpo", "AGPO certificate"),
        ("nominal_capital|authorised_capital|authorized_capital", "Nominal capital"), ("issued_shares|issued_capital|paid_up_capital", "Issued capital"),
        ("about_us|nature_of_business|business_activit|principal_activit|services|sector", "Nature of business"),
    ]),
    ("contact", "Contact", [
        ("email", "E-mail"), ("telephone|phone|mobile|tel\\b|cell", "Telephone"), ("website|web|url", "Website"), ("fax", "Fax"),
        ("contact_person|contact_name|authorised_representative|authorized_representative", "Contact person"),
    ]),
    ("addresses", "Addresses", [
        ("physical_address|location|street|plot|building|town|city|county", "Physical address"), ("postal_address|p_o_box|po_box|box", "Postal address"),
        ("postal_code|post_code", "Postal code"),
    ]),
    ("banking", "Banking", [
        ("bankers|bank_name|bank\\b", "Bank"), ("branch", "Branch"), ("account_name", "Account name"),
        ("account_number|account_no|acc_no|iban", "Account number"), ("swift|bic|bank_code|sort_code", "Bank code"),
    ]),
    ("advisers", "Professional advisers", [
        ("auditor", "Auditors"), ("advocate|lawyer|legal_adviser|legal_advisor|attorney", "Advocates"),
        ("company_secretary_firm|secretar", "Company secretary"), ("insurer|insurance", "Insurers"), ("tax_adviser|accountant", "Accountants"),
    ]),
]
OFFICER = re.compile(r"director|secretary|chair|shareholder|owner|partner|proprietor|managing|ceo|chief executive|founder|principal officer", re.I)
SENSITIVE = {"account_number", "Account number"}


def _human(attr: str) -> str:
    a = (attr or "").replace("_", " ").strip()
    return a[:1].upper() + a[1:]


def _looks_explanatory(label: str, value: str) -> str | None:
    v = (value or "").strip()
    words = len(v.split())
    if label in ("Contact person",) and (words > 6 or re.search(r"\b(the|is|are|please|should|will|for|contact us)\b", v, re.I)):
        return "Reads like a sentence, not a person's name — check it"
    if label in ("Registration number", "KRA PIN", "Telephone", "E-mail", "Postal code", "Account number") and words > 6:
        return "Reads like explanatory text, not the detail itself — check it"
    if label == "E-mail" and "@" not in v:
        return "Not an e-mail address"
    return None


def _domain(v: str) -> str | None:
    m = re.search(r"@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", v or "")
    return m.group(1).lower() if m else None


def mask(v: str) -> str:
    digits = re.sub(r"\D", "", v or "")
    return ("•••• " + digits[-4:]) if len(digits) >= 6 else "••••"


def company_info(s, company, role: str = "member") -> dict:
    facts = (s.query(CompanyFact).filter_by(company_id=company.id, superseded_in=None)
             .order_by(CompanyFact.id.desc()).all())
    sections = {k: dict(key=k, title=t, rows=[]) for k, t, _ in SECTIONS}
    other = []
    seen = set()
    for f in facts:
        if f.entity_type != "company":
            continue
        attr = (f.attribute or "").lower()
        placed = False
        for key, _, rules in SECTIONS:
            for rx, label in rules:
                if re.search(rx, attr):
                    sk = (key, label, re.sub(r"\W+", " ", (f.value or "").lower()).strip())
                    if sk in seen:
                        placed = True
                        break
                    seen.add(sk)
                    sections[key]["rows"].append(dict(label=label, fact=f, value=f.value, flag=_looks_explanatory(label, f.value)))
                    placed = True
                    break
            if placed:
                break
        if not placed:
            other.append(dict(label=_human(f.attribute), fact=f, value=f.value,
                              flag="Filed as a company detail — it may belong under projects or equipment" if re.search(r"\d{4}|phase|record|vehicle|market|project", attr) else None))
    # directors and ownership: people whose role is a corporate office, and shareholdings
    people = {}
    for f in facts:
        if f.entity_type in ("person", "shareholder") and (f.attribute in ("role", "position", "designation", "shares", "shareholding", "nationality", "id_number")):
            p = people.setdefault(f.entity_name.strip(), dict(name=f.entity_name.strip(), roles=[], shares=None, facts=[]))
            if f.attribute in ("role", "position", "designation") and OFFICER.search(f.value or ""):
                p["roles"].append(f.value.strip())
            if f.attribute in ("shares", "shareholding"):
                p["shares"] = f.value.strip()
            p["facts"].append(f)
    officers = [p for p in people.values() if p["roles"] or p["shares"]]
    for p in officers:
        p["roles"] = sorted(set(p["roles"]), key=str.lower)
    # e-mail domains: flag addresses on a domain that is not the company's own
    emails = [r for r in sections["contact"]["rows"] if r["label"] == "E-mail"]
    doms = Counter(_domain(r["value"]) for r in emails if _domain(r["value"]))
    name_tokens = {t for t in re.findall(r"[a-z]{4,}", company.name.lower()) if t not in ("limited", "company", "kenya", "group", "holdings", "enterprises")}
    own = {d for d in doms if any(t in d for t in name_tokens)}
    public = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com", "ymail.com"}
    for r in emails:
        d = _domain(r["value"])
        if d and own and d not in own and d not in public:
            r["flag"] = r["flag"] or f"On {d}, not the company's own domain ({', '.join(sorted(own))}) — check it belongs to this company"
        elif d and not own and d not in public and name_tokens:
            r["flag"] = r["flag"] or f"The domain {d} does not resemble the company name — check it belongs to this company"
    # banking: account numbers are visible to administrators only
    can_see = role in ("owner", "admin")
    for r in sections["banking"]["rows"]:
        if r["label"] in SENSITIVE and not can_see:
            r["value"], r["masked"] = mask(r["value"]), True
    flags = sum(1 for sec in sections.values() for r in sec["rows"] if r.get("flag")) + sum(1 for r in other if r.get("flag"))
    return dict(sections=[sections[k] for k, _, _ in SECTIONS], officers=officers, other=other, flags=flags, can_see_bank=can_see)
