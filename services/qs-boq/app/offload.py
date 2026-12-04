"""COM09 §10 — long pricing runs outside the web-server process.

Root cause of the Deluxe Ventures 480-page failures (QS child process died, Studio saw RemoteProtocolError, no container
restart, no OOM): the service runs under uvicorn's multiprocess supervisor (`--workers 2`). The supervisor pings every
worker over a pipe and kills a worker that does not answer within `--timeout-worker-healthcheck` (5 s by default). The
answer comes from a plain Python thread inside the worker (uvicorn `Process.always_pong`). Pricing ran in the same
process on a thread-pool thread; long stretches of PDF text extraction and matching inside C extensions (PyMuPDF,
rapidfuzz, regex over whole bills) hold the GIL for seconds at a time, so the pong thread could not run, the supervisor
judged the worker dead and replaced it, and the in-flight request was cut. Raising the timeout to 180 s hid this by
waiting longer for the GIL.

The durable fix is to run the CPU work in a separate process (its own interpreter and GIL): the web worker's event loop
and its health-check thread stay responsive however long a bill takes, and the supervisor's default timeout is enough.
A pricing process that dies (memory, a crash) is reported as an error for the caller's bounded retry, never as a hung
request, and the pool is replaced for the next call.

QS_PRICING_PROCESSES (default 1) sets how many bills are priced at once per web worker; 0 runs pricing in the web
process as before (for debugging only)."""
from __future__ import annotations

import multiprocessing
import os
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from starlette.concurrency import run_in_threadpool

_pool: ProcessPoolExecutor | None = None
_lock = threading.Lock()


class PricingProcessStopped(RuntimeError):
    """The pricing process ended before it answered (killed, out of memory, crashed). Inputs and earlier runs are kept."""


def _size() -> int:
    try:
        return max(0, int(os.environ.get("QS_PRICING_PROCESSES", "1")))
    except ValueError:
        return 1


def pool() -> ProcessPoolExecutor | None:
    global _pool
    if _size() == 0:
        return None
    with _lock:
        if _pool is None:
            # spawn: a clean interpreter (no inherited threads or locks from the web worker); recycled after a number of
            # bills so a slow leak in a C extension cannot grow without bound
            _pool = ProcessPoolExecutor(max_workers=_size(), mp_context=multiprocessing.get_context("spawn"),
                                        max_tasks_per_child=int(os.environ.get("QS_PRICING_TASKS_PER_PROCESS", "20")))
        return _pool


def _reset() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None


def _invoke(env, fn, args, kwargs):
    """In the pricing process: the caller's current configuration (folders, policy) first, then the work."""
    import sys
    os.environ.update(env)
    m = sys.modules.get("app.main")
    if m is not None and env.get("JOBS_DIR"):
        m.JOBS = env["JOBS_DIR"]
    return fn(*args, **kwargs)


def _call(fn, args, kwargs):
    p = pool()
    if p is None:
        return fn(*args, **kwargs)
    try:
        return p.submit(_invoke, dict(os.environ), fn, args, kwargs).result()
    except BrokenProcessPool as e:
        _reset()
        raise PricingProcessStopped("The pricing process stopped before it finished (it may have run out of memory). "
                                    "Nothing was lost; try again.") from e


async def run(fn, *args, **kwargs):
    """Run fn(*args, **kwargs) in the pricing process without blocking the event loop (or the health-check thread)."""
    return await run_in_threadpool(_call, fn, args, kwargs)
