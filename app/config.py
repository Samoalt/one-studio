"""Runtime configuration, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./formslab.db")
    storage_dir: str = os.getenv("STORAGE_DIR", "./storage")
    llm_provider: str = os.getenv("LLM_PROVIDER", "openai")  # openai | mock
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    # Level 3 (advanced reasoning) and Level 2 (lightweight) models. Check current OpenAI model names.
    model_advanced: str = os.getenv("OPENAI_MODEL", "gpt-4.1")
    model_light: str = os.getenv("OPENAI_MODEL_LIGHT", "gpt-4.1-mini")
    # USD per 1M tokens. Verify against current OpenAI pricing for the models you configure.
    price_in_advanced: float = _f("PRICE_INPUT_PER_M", 2.00)
    price_out_advanced: float = _f("PRICE_OUTPUT_PER_M", 8.00)
    price_in_light: float = _f("PRICE_INPUT_PER_M_LIGHT", 0.40)
    price_out_light: float = _f("PRICE_OUTPUT_PER_M_LIGHT", 1.60)
    # Default per-job spending limit (USD) and warning share.
    job_limit_usd: float = _f("JOB_SPEND_LIMIT_USD", 10.0)
    job_warn_share: float = _f("JOB_SPEND_WARN_SHARE", 0.8)
    # Per-task character budget for document text sent to a model.
    chunk_chars: int = int(os.getenv("CHUNK_CHARS", "24000"))
    worker_poll_seconds: float = _f("WORKER_POLL_SECONDS", 1.5)
    # Form-level review per form (Level 3). Turn off with FORM_REASONER=off to save cost.
    form_reasoner: bool = os.getenv("FORM_REASONER", "on").lower() not in ("off", "0", "false")
    # ONE STUDIO build 2: the QS engine (services/qs-boq), reached only from the server.
    boq_service_url: str = os.getenv("BOQ_SERVICE_URL", "http://qs-boq:8091")
    boq_api_key: str = os.getenv("BOQ_API_KEY", "")
    # Market Agent cost (build 2b): USD per 1M tokens and per web-search call for MARKET_AGENT_MODEL — take them from
    # OpenAI's current pricing page. Unset: ONE STUDIO shows tokens only, never a guessed cost.
    market_price_in: float = _f("MARKET_PRICE_INPUT_PER_M", 0.0)
    market_price_out: float = _f("MARKET_PRICE_OUTPUT_PER_M", 0.0)
    market_price_search: float = _f("MARKET_PRICE_PER_WEB_SEARCH", 0.0)
    usd_to_kes: float = _f("USD_TO_KES", 0.0)


settings = Settings()
