"""Model gateway: structured outputs, usage recording and per-job spending limits.

Every model call goes through `call()`. It records tokens and cost in `usage_records`,
adds cost to the job, and refuses to run once the job's hard limit is reached.

LLM_PROVIDER=mock runs the caller-supplied `mock` function instead of a model, so the
whole pipeline can be tested without an API key.
"""
import json
import time

from .config import settings
from .db import session_scope
from .models import Job, Usage


class BudgetExceeded(Exception):
    pass


class LLMError(Exception):
    pass


_client = None


def _openai():
    global _client
    if _client is None:
        if not settings.openai_api_key:
            raise LLMError("OPENAI_API_KEY is not set. Add it to .env or set LLM_PROVIDER=mock.")
        from openai import OpenAI

        _client = OpenAI(api_key=settings.openai_api_key)
    return _client


def _strictify(schema: dict) -> dict:
    """OpenAI strict mode: every object lists all properties as required and forbids extras."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" or (isinstance(schema.get("type"), list) and "object" in schema["type"]):
            props = schema.get("properties", {})
            schema["required"] = list(props.keys())
            schema["additionalProperties"] = False
        for v in list(schema.values()):
            if isinstance(v, dict):
                _strictify(v)
            elif isinstance(v, list):
                for i in v:
                    _strictify(i)
    return schema


def check_budget(job_id: int | None) -> None:
    if job_id is None:
        return
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job and job.spent_usd >= job.spend_limit_usd:
            raise BudgetExceeded(
                f"Job {job_id} reached its spending limit (${job.spend_limit_usd:.2f}). Raise the limit to continue."
            )


def job_level_cap(job_id: int | None, level: int) -> int:
    """Past the warning threshold, drop advanced reasoning to the lightweight model."""
    if job_id is None or level < 3:
        return level
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job and job.spent_usd >= job.spend_limit_usd * settings.job_warn_share:
            return 2
    return level


def call(
    *,
    name: str,
    version: str,
    system: str,
    user: str,
    schema: dict,
    level: int = 3,
    mock=None,
    job_id: int | None = None,
    task_id: int | None = None,
    scope: str = "job",
    scope_id: int | None = None,
) -> dict:
    """Run one structured model call and return the parsed JSON object."""
    check_budget(job_id)
    level = job_level_cap(job_id, level)
    model = settings.model_advanced if level >= 3 else settings.model_light
    t0 = time.time()
    in_tok = out_tok = 0

    if settings.llm_provider == "mock":
        if mock is None:
            raise LLMError(f"No mock defined for prompt '{name}'")
        result = mock(user)
        in_tok, out_tok = len(system + user) // 4, len(json.dumps(result)) // 4
        model = "mock"
    else:
        client = _openai()
        last_err = None
        for attempt in range(3):
            try:
                resp = client.chat.completions.create(
                    model=model,
                    temperature=0,  # 2.6 repeatability: the same inputs give the same answers
                    seed=20260,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": name, "schema": _strictify(json.loads(json.dumps(schema))), "strict": True},
                    },
                )
                content = resp.choices[0].message.content
                result = json.loads(content)
                if resp.usage:
                    in_tok, out_tok = resp.usage.prompt_tokens, resp.usage.completion_tokens
                break
            except Exception as e:  # network, rate limit, invalid JSON
                last_err = e
                time.sleep(2 ** attempt)
        else:
            raise LLMError(f"{name} failed after retries: {last_err}")

    if level >= 3:
        cost = in_tok / 1e6 * settings.price_in_advanced + out_tok / 1e6 * settings.price_out_advanced
    else:
        cost = in_tok / 1e6 * settings.price_in_light + out_tok / 1e6 * settings.price_out_light
    if model == "mock":
        cost = 0.0

    with session_scope() as s:
        s.add(
            Usage(
                job_id=job_id, task_id=task_id, scope=scope, scope_id=scope_id, prompt_name=name,
                prompt_version=version, model=model, level=level, input_tokens=in_tok, output_tokens=out_tok,
                cost_usd=cost, duration_ms=int((time.time() - t0) * 1000),
            )
        )
        if job_id is not None:
            job = s.get(Job, job_id)
            if job:
                job.spent_usd = (job.spent_usd or 0) + cost
    return result
