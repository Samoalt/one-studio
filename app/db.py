from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


_kwargs = {"pool_pre_ping": True}
if settings.database_url.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(settings.database_url, **_kwargs)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    from . import models  # noqa: F401  (register tables)

    Base.metadata.create_all(engine)
    _add_missing_columns()
    _unique_indexes()
    _legacy_price_scopes()


# One logical record, whatever two workers do at the same time (identity, evidence revisions, requests, links).
UNIQUE_INDEXES = [
    ("uq_kg_entity_live", "kg_entities", "company_id, kind, key", "merged_into IS NULL"),
    ("uq_kg_fact_entity", "kg_fact_entities", "fact_id", None),
    ("uq_evidence_unit_rev", "evidence_units", "company_id, unit_key, revision", None),
    ("uq_obligation_request", "evidence_obligation_requests", "job_id, request_key", None),
]


def _unique_indexes() -> None:
    """Created when absent. If existing rows already break one, the index is skipped and logged (data is never
    deleted to make a constraint fit)."""
    import logging

    from sqlalchemy import text
    for name, table, cols, where in UNIQUE_INDEXES:
        try:
            with engine.begin() as conn:
                conn.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({cols})" + (f" WHERE {where}" if where else "")))
        except Exception as e:  # noqa: BLE001
            logging.getLogger("one_studio").warning("unique index %s not created: %s", name, str(e)[:200])


def _legacy_price_scopes() -> None:
    """Before 1.4.0 an uploaded supplier catalogue went straight into the shared library. Without a recorded publication
    it is not a verified supplier catalogue: it returns to the uploading organisation (found through the uploader), or,
    when that cannot be established, is withheld from everyone. Idempotent."""
    from .models import CataloguePublication, EvidenceRef, Membership, PriceObservation, User
    with session_scope() as s:
        legacy = s.query(PriceObservation).filter(PriceObservation.scope == "shared", PriceObservation.source == "supplier_catalogue").all()
        for o in legacy:
            ev = s.get(EvidenceRef, o.evidence_id) if o.evidence_id else None
            if ev and s.query(CataloguePublication).filter_by(evidence_id=ev.id, withdrawn_at=None).first():
                o.scope = "supplier"
                continue
            org = None
            if ev and ev.captured_by:
                u = s.query(User).filter((User.email == ev.captured_by) | (User.name == ev.captured_by)).first()
                m = s.query(Membership).filter_by(user_id=u.id).first() if u else None
                org = m.org_id if m else None
            o.scope, o.org_id = "private", org
            if ev and ev.kind == "supplier_catalogue":
                ev.kind, ev.org_id = "supplier_catalogue_private", org


def _add_missing_columns() -> None:
    """Lightweight upgrade: add columns introduced by newer versions to existing tables, keeping all data."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl_type = col.type.compile(dialect=engine.dialect)
                default = ""
                if col.default is not None and getattr(col.default, "is_scalar", False):
                    v = col.default.arg
                    if isinstance(v, bool):
                        default = f" DEFAULT {'TRUE' if v else 'FALSE'}" if engine.dialect.name == "postgresql" else f" DEFAULT {int(v)}"
                    elif isinstance(v, (int, float)):
                        default = f" DEFAULT {v}"
                    elif isinstance(v, str):
                        default = f" DEFAULT '{v}'"
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl_type}{default}'))


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
