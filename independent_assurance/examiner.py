"""Independent arithmetic examiner. Explicit typed inputs, no Studio imports."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from collections import defaultdict

def number(x):
    if x is None or x=="" or isinstance(x,bool): return None
    try:
        d=Decimal(str(x).replace(",",""))
        return d if d.is_finite() else None
    except (InvalidOperation,ValueError): return None

def money(x):
    return x.quantize(Decimal(".01"),rounding=ROUND_HALF_UP)

def commercial(rows, bills, *, currency, tax_rate=None, tax_basis=None, discount=None, declared_total=None):
    """Rows: id,bill,kind,quantity,rate,amount,currency. Explicit bill subtotals.
    Tax rate is fraction, exclusive or inclusive; discount is absolute pre-tax.
    No inferred tax basis or zero-valued missing rates."""
    findings=[]; totals=defaultdict(lambda:Decimal(0)); incomplete=set(); ids=set(); checked=0
    def issue(code,ref,detail): findings.append(dict(code=code,ref=ref,detail=detail,severity="blocking"))
    for r in rows:
        rid=r["id"]; b=r.get("bill")
        if rid in ids: issue("duplicate_row",rid,"Duplicate identity"); incomplete.add(b); continue
        ids.add(rid)
        kind=r.get("kind"); q=number(r.get("quantity")); rate=number(r.get("rate")); a=number(r.get("amount"))
        if kind in ("heading","narrative","collection"):
            if kind!="collection" and (a not in (None,0) or rate not in (None,0)): issue("nonpayable_priced",rid,"Nonpayable row carries pricing")
            continue
        if kind not in ("payable","provisional"):
            issue("unknown_kind",rid,"Unclassified row"); incomplete.add(b); continue
        if not b or r.get("currency")!=currency:
            issue("scope",rid,"Bill or currency unresolved"); incomplete.add(b); continue
        if kind=="provisional":
            expected=number(r.get("source_allowance"))
            if expected is None or expected<0 or a is None or money(a)!=money(expected):
                issue("provisional_mismatch",rid,"Source allowance not established"); incomplete.add(b); continue
        else:
            if q is None or q<0 or (q!=0 and (rate is None or rate<0)):
                issue("unpriced_payable",rid,"Quantity or rate unresolved"); incomplete.add(b); continue
            expected=Decimal(0) if q==0 else q*rate
            if a is None or money(a)!=money(expected):
                issue("line_arithmetic",rid,"Amount differs from quantity times rate"); incomplete.add(b)
        totals[b]+=money(expected); checked+=1
    bill_ids=set()
    for b in bills:
        k=b["id"]
        if k in bill_ids: issue("duplicate_bill",k,"Duplicate bill"); incomplete.add(k)
        bill_ids.add(k)
        if k not in totals or k in incomplete or number(b.get("amount"))!=totals[k]:
            issue("bill_reconciliation",k,"Bill total not independently established")
    for k in totals.keys()-bill_ids: issue("missing_bill",k,"Payable rows have no declared bill")
    subtotal=sum(totals.values(),Decimal(0))
    tax=number(tax_rate); disc=number(discount); declared=number(declared_total)
    total=None
    if not rows or not bills: issue("empty_scope","total","No commercial scope")
    if tax is None or tax<0 or tax_basis not in ("inclusive","exclusive") or disc is None or not 0<=disc<=subtotal:
        issue("tax_discount_unresolved","total","Explicit tax basis, rate and discount required")
    elif not incomplete and not findings:
        base=subtotal-disc
        total=money(base*(1+tax) if tax_basis=="exclusive" else base)
        if declared!=total: issue("grand_total_mismatch","total","Declared grand total differs")
    return dict(schema="studio.commercial-examiner.v1",checked_rows=checked,partial_subtotal=str(subtotal),
                independently_reconciled_total=str(total) if total is not None else None,
                findings=findings,reconciled=total is not None and not findings,
                limitations=["Collection rows require separately verified source mappings.","No rate reasonableness or scope completeness certification."])

def financial(records):
    """Each record is one company/year/currency/scale/statement basis."""
    findings=[]; results=[]; seen=set()
    for r in records:
        scope=tuple(r.get(k) for k in ("company_id","year","currency","scale","statement_basis"))
        def issue(code,detail): findings.append(dict(scope=list(scope),code=code,detail=detail,severity="review"))
        if any(x is None or x=="" for x in scope) or scope in seen:
            issue("invalid_scope","Missing or duplicate financial scope"); continue
        seen.add(scope)
        v={k:number(r.get(k)) for k in ("assets","liabilities","equity","current_assets","current_liabilities")}
        a,l,e,ca,cl=(v[k] for k in ("assets","liabilities","equity","current_assets","current_liabilities"))
        if any(x is None for x in (a,l,e)): issue("balance_missing","Balance sheet incomplete")
        elif a!=l+e: issue("balance_mismatch","Assets differ from liabilities plus equity")
        if a is not None and ca is not None and ca>a: issue("current_assets_exceed_assets","Current assets exceed total")
        if l is not None and cl is not None and cl>l: issue("current_liabilities_exceed_total","Current liabilities exceed total")
        if any(x is not None and x<0 for x in (a,l,ca,cl)): issue("negative_balance","Unexpected negative balance")
        working=ca-cl if ca is not None and cl is not None else None
        results.append(dict(scope=list(scope),working_capital_candidate=str(working) if working is not None else None))
    return dict(schema="studio.financial-examiner.v1",rows=results,findings=findings,
                limitation="Arithmetic checks only. Derived candidates require source validation; equal-year profits are not inherently errors.")
