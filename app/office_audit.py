"""Build 1.8.1 — read-only audit of an installation's offices, companies, bids and actions.

    docker compose exec app python -m app.office_audit

Prints, for every organisation: its name, whether the name matches one of its companies, each company with its
registration number (and where it came from), its bids with closing dates and stage, the records that may be
duplicates, and the Action Centre measurements. Changes nothing.
"""
from datetime import date

from . import office, reconcile
from .db import session_scope
from .models import Company, Job, Organisation, Tender


def main() -> None:
    with session_scope() as s:
        for o in s.query(Organisation).order_by(Organisation.id).all():
            cs = s.query(Company).filter_by(org_id=o.id).order_by(Company.id).all()
            if not cs:
                continue
            ctx = office.org_context(s, o.id)
            print(f"\n=== Office #{o.id}: {o.name}" + (f"   <- named like its company '{ctx['named_after'].name}'" if ctx["named_after"] else ""))
            for c in cs:
                reg, where = reconcile.registration_of(s, c)
                print(f"  Company #{c.id}: {c.name} [{c.status or 'active'}{', merged into #' + str(c.merged_into) if c.merged_into else ''}]"
                      f"  reg: {reg or 'none on record'}{' (' + where + ')' if reg else ''}")
                for j in s.query(Job).filter_by(company_id=c.id).order_by(Job.id).all():
                    t = s.get(Tender, j.tender_id)
                    b = office.bid(s, j, c, t)
                    print(f"     bid #{j.id}: {t.title[:60]} · ref {t.reference or '-'} · closes {b['closing_text'] or '?'}"
                          f"{' (past)' if b['closing'] and b['closing'] < date.today() else ''} · {b['stage_name']} · {b['label']}"
                          f"{' · archived' if (j.office or {}).get('archived') else ''}")
            for d in reconcile.candidates(s, o.id):
                print(f"  ? {d['title']} — {d['basis']}")
                for r in d["records"]:
                    print(f"      - {r['name']} · {r['detail']}")
            rep = office.actions_report(s, o.id)
            m = rep["metrics"]
            print(f"  Actions: {m['customer']} for people ({m['blockers']} required before release) from {m['raw']} individual checks; "
                  f"{m['auto']} filled by Studio, {m['resolved']} already answered; {m['history']} on past tenders not counted; {m['problems']} Studio problems")
            s.rollback()  # read-only: discard anything a derived view touched


if __name__ == "__main__":
    main()
