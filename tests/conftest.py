"""Shared fixture: the real QS engine (services/qs-boq) as a separate process, as it runs in Docker."""
import os
import socket
import subprocess
import sys
import tempfile
import time

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(__file__))
QS_DIR = os.path.join(ROOT, "services", "qs-boq")


@pytest.fixture(scope="session")
def qs_engine():
    from app.config import settings
    if os.getenv("QS_ENGINE_URL"):  # development: reuse an engine that is already running (and keeps its jobs)
        old = settings.boq_service_url
        object.__setattr__(settings, "boq_service_url", os.environ["QS_ENGINE_URL"])
        yield {"url": os.environ["QS_ENGINE_URL"], "jobs_dir": os.getenv("QS_ENGINE_JOBS", "")}
        object.__setattr__(settings, "boq_service_url", old)
        return
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    tmp = tempfile.mkdtemp()
    # COM09: the Market Agent answers from a deterministic research fixture (no web, no OpenAI) that tests write
    env = dict(os.environ, JOBS_DIR=f"{tmp}/jobs", KNOWLEDGE_DIR=f"{tmp}/k", RATE_LIBRARY_DIR=f"{tmp}/r", AGENT_PROVIDER="none",
               MARKET_PROVIDER="fixture", MARKET_FIXTURE=f"{tmp}/market_fixture.json", QS_PRICING_PROCESSES="1")
    for k in ("DATABASE_URL", "STORAGE_DIR", "OPENAI_API_KEY"):
        env.pop(k, None)
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                         cwd=QS_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            if httpx.get(url + "/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        p.kill()
        raise RuntimeError("QS engine did not start: " + p.stderr.read().decode()[-800:])
    old = settings.boq_service_url
    object.__setattr__(settings, "boq_service_url", url)
    yield {"url": url, "jobs_dir": f"{tmp}/jobs", "fixture": f"{tmp}/market_fixture.json"}
    object.__setattr__(settings, "boq_service_url", old)
    p.kill()
