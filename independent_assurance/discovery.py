"""A04: deterministic candidate discovery over canonical company facts.

Read-only, conservative matching. A candidate is not an approved answer.
Aliases are explicit, versioned and scoped by semantic domain.
"""
from collections import defaultdict, Counter
from decimal import Decimal, InvalidOperation
import re
import unicodedata

SCHEMA = "studio.discovery.v1"
ALIASES = {
    "company": {
        "legal_name": ("company.legal_name","registered company name"),
        "registration_number": ("company.registration_number","incorporation number"),
        "tax_pin": ("company.tax_pin","kra pin"),
        "postal_address": ("company.postal_address",),
        "physical_address": ("company.physical_address",),
        # Studio canonical company attributes (Claude, 2.0 qualification: requested by the product owner)
        "country_of_registration": ("company.country_of_registration","country of incorporation","country of registration"),
        "year_of_incorporation": ("company.year_of_incorporation","date of incorporation","incorporation date"),
        "email": ("company.email","e-mail address"),
        "telephone": ("company.telephone","telephone number","phone"),
        "fax": ("company.fax",),
        "contact_person": ("company.contact_person","authorised representative"),
        "city": ("company.city","town"),
        "building": ("company.building",),
        "floor": ("company.floor",),
        "trade_licence": ("company.trade_licence","business permit","single business permit"),
        "registering_body": ("company.registering_body",),
        "nature_of_business": ("company.nature_of_business","principal activity"),
        "nominal_capital": ("company.nominal_capital","authorised capital"),
        "issued_capital": ("company.issued_capital","issued shares","paid up capital"),
        "company_type": ("company.company_type","legal form","type of company"),
        "max_business_value": ("company.max_business_value",),
        "stock_exchange_listing": ("company.stock_exchange_listing",),
        "website": ("company.website",),
    },
    "person": {
        "name": ("person.name","full name"),
        "qualification": ("person.qualification","academic qualification"),
        "professional_registration": ("person.professional_registration","professional membership number"),
        "employment_title": ("person.employment_title","current job title"),
    },
    "equipment": {
        "make": ("equipment.make","manufacturer"),
        "model": ("equipment.model",),
        "quantity": ("equipment.quantity","number of units"),
        "registration_number": ("equipment.registration_number","vehicle registration"),
        "ownership": ("equipment.ownership","ownership status"),
    },
    "project": {
        "title": ("project.title","contract identification"),
        "contract_amount": ("project.contract_amount","total contract amount"),
        "completion_date": ("project.completion_date",),
        "client": ("project.client","procuring entity"),
        "role": ("project.role","role in contract"),
    },
    "financial": {
        "total_assets": ("fin:total_assets","total assets"),
        "total_liabilities": ("fin:total_liabilities","total liabilities"),
        "net_worth": ("fin:net_worth","total equity","net worth"),
        "current_assets": ("fin:current_assets","current assets"),
        "current_liabilities": ("fin:current_liabilities","current liabilities"),
        "revenue": ("fin:revenue","total revenue"),
        "construction_turnover": ("fin:turnover","fin:construction_turnover","construction turnover"),
        "profit_before_tax": ("fin:profit_before_tax","profit before tax"),
        "operating_cash_flow": ("fin:operating_cash_flow","operating cash flow"),
        "working_capital": ("fin:working_capital","working capital"),
    },
    "certificate": {
        "number": ("certificate.number","certificate number"),
        "issuer": ("certificate.issuer","issuing authority"),
        "expiry_date": ("certificate.expiry_date","expiry date"),
    },
}
ENTITY_DOMAINS = {"person","equipment","project","certificate"}
NUMERIC = {"quantity","contract_amount","total_assets","total_liabilities","net_worth",
           "current_assets","current_liabilities","revenue","construction_turnover",
           "profit_before_tax","operating_cash_flow","working_capital"}

def normal(value):
    return " ".join(unicodedata.normalize("NFKC",str(value)).casefold().split())

def _key(value):
    return re.sub(r"[\s._:-]+","_",normal(value)).strip("_")

def canonical(domain, attribute):
    if not attribute or domain not in ALIASES:
        return None
    target=_key(attribute)
    matches=[k for k,aliases in ALIASES[domain].items() if target in {_key(k),*(_key(a) for a in aliases)}]
    return matches[0] if len(matches)==1 else None

def _value_key(value, domain, attribute):
    if value is None or (isinstance(value,str) and not value.strip()):
        return None
    if domain=="financial" or attribute in NUMERIC:
        try:
            x=Decimal(str(value).replace(",",""))
            return x if x.is_finite() else None
        except InvalidOperation:
            return None
    # No fuzzy equivalence for names, dates, identifiers or record sets.
    if isinstance(value,(str,int)) and not isinstance(value,bool):
        return normal(value)
    return None

def _identity(field, fact):
    if field.get("company_id") is None or fact.get("company_id")!=field["company_id"]:
        return "wrong_or_missing_company"
    if field["domain"] in ENTITY_DOMAINS:
        if field.get("entity_id") is None:
            return "entity_not_selected"
        if fact.get("entity_id")!=field["entity_id"]:
            return "wrong_or_missing_entity"
    elif field["domain"]=="company" and fact.get("entity_id") is not None:
        return "not_company_level"
    if field["domain"]=="financial":
        if field.get("year") is None or fact.get("year")!=field["year"]:
            return "wrong_or_missing_period"
        if not field.get("currency") or fact.get("currency")!=field["currency"]:
            return "wrong_or_missing_currency"
        if field.get("scale") is None or fact.get("scale")!=field["scale"]:
            return "wrong_or_missing_scale"
        if not field.get("statement_basis") or fact.get("statement_basis")!=field["statement_basis"]:
            return "wrong_or_missing_statement_basis"
    if field["domain"]=="project" and field.get("attribute")=="contract_amount":
        if not field.get("currency") or fact.get("currency")!=field["currency"]:
            return "wrong_or_missing_currency"
    if field["domain"]=="equipment" and field.get("attribute")=="quantity":
        if not field.get("unit") or fact.get("unit")!=field["unit"]:
            return "wrong_or_missing_unit"
    return None

def discover(fields, facts, answers=None):
    """Input contracts: fields and facts have stable unique id, company_id,
    domain, attribute, and applicable entity/period/currency/scale/basis/unit.
    Facts have value, state, source; source is a dict with document_id, page,
    and quote. Answers are optional existing values and fact_ids.
    Returns proposals and diagnostics; never mutates inputs.
    """
    answers=answers or {}
    if len({f["id"] for f in fields})!=len(fields) or len({f["id"] for f in facts})!=len(facts):
        raise ValueError("Duplicate field or fact ID")
    index=defaultdict(list)
    for f in facts:
        a=canonical(f.get("domain"),f.get("attribute"))
        if a: index[(f["domain"],a)].append(f)
    rows=[]
    for original in fields:
        field=dict(original)
        domain=field.get("domain")
        a=canonical(domain,field.get("attribute"))
        field["attribute"]=a
        row=dict(field_id=field["id"],domain=domain,attribute=a,eligible=[],excluded=[],proposal=None)
        if not field.get("applicable",True):
            row["status"]="not_applicable"; rows.append(row); continue
        if not a:
            row["status"]="unsupported_attribute"; rows.append(row); continue
        if field.get("company_id") is None or (domain in ENTITY_DOMAINS and field.get("entity_id") is None):
            row["status"]="scope_unresolved"; rows.append(row); continue
        if domain=="financial" and any(field.get(k) in (None,"") for k in ("year","currency","scale","statement_basis")):
            row["status"]="scope_unresolved"; rows.append(row); continue
        groups=defaultdict(list)
        for fact in index[(domain,a)]:
            reason=_identity(field,fact)
            src=fact.get("source") or {}
            key=_value_key(fact.get("value"),domain,a)
            if not reason and (fact.get("state")!="verified" or not isinstance(src,dict) or src.get("document_id") is None or not isinstance(src.get("page"),int) or src["page"]<1 or not str(src.get("quote") or "").strip()):
                reason="unverified_or_untraceable"
            if not reason and key is None: reason="empty_or_unsupported_value"
            if reason:
                row["excluded"].append(dict(fact_id=fact["id"],reason=reason))
            else:
                row["eligible"].append(dict(fact_id=fact["id"],value=fact["value"],source=src))
                groups[key].append(fact)
        current=answers.get(field["id"],{})
        value=current.get("value")
        has_answer=value is not None and value!=""
        if len(groups)>1:
            row["status"]="conflicting_candidates"
        elif not groups:
            row["status"]="unsupported_answer" if has_answer else ("candidates_excluded" if row["excluded"] else "no_candidate")
        else:
            key,group=next(iter(groups.items()))
            ids=[f["id"] for f in group]
            row["proposal"]=dict(value=group[0]["value"],fact_ids=ids,state="proposed")
            if not has_answer:
                row["status"]="available_not_used"
            elif _value_key(value,domain,a)!=key:
                row["status"]="answer_value_mismatch"
            elif not current.get("fact_ids") or not set(current["fact_ids"]).issubset(set(ids)):
                row["status"]="answer_provenance_missing_or_wrong"
            elif current.get("state") not in ("approved","populated","verified"):
                row["status"]="answer_pending_review"
            else:
                row["status"]="used_supported"
        rows.append(row)
    counts=dict(Counter(r["status"] for r in rows))
    eligible=sum(bool(r["eligible"]) for r in rows)
    resolvable=sum(r["proposal"] is not None for r in rows)
    return dict(schema=SCHEMA,rows=rows,counts=counts,eligible_fields=eligible,
                unambiguous_fields=resolvable,supported_fields=counts.get("used_supported",0),
                utilisation=counts.get("used_supported",0)/resolvable if resolvable else None,
                limitations=["Closed alias dictionary; unknown attributes require review.",
                             "Requires stable canonical identities and independently verified facts.",
                             "No source extraction, currency conversion, derivation or automatic answer approval."])
