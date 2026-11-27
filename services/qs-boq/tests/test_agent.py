"""QS agent: tools are honest (rates only from rate-book components), proposals flow to the bill as 'agent' lines,
QS acceptance turns them into learned decisions, and the runner loop works with any tool-calling provider."""
import json
import os

import pytest
from fastapi.testclient import TestClient

FX = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KNOWLEDGE_DIR", str(tmp_path / "kb"))
    import importlib
    import app.main as m
    importlib.reload(m)
    c = TestClient(m.app)
    with open(os.path.join(FX, "synthetic_finishes_bill.pdf"), "rb") as t, open(os.path.join(FX, "ladder_library.csv"), "rb") as lib:
        r = c.post("/v1/boq/price", files={"tender_pdf": ("t.pdf", t, "application/pdf"), "rate_library": ("lib.csv", lib, "text/csv")})
    job = r.json()["id"]
    open_line = next(i for i in c.get(f"/v1/boq/{job}").json()["items"] if i["status"] == "none")
    return c, job, open_line


def tool(c, job, name, **args):
    return c.post(f"/v1/boq/{job}/agent/tools/{name}", json=args).json()


def test_manifest_lists_tools(env):
    c, _, _ = env
    names = {t["name"] for t in c.get("/v1/agent/tools").json()["tools"]}
    assert {"open_lines", "item_context", "search_rates", "evaluate", "propose", "ask_qs", "route"} <= names


def test_context_and_search(env):
    c, job, line = env
    ctx = tool(c, job, "item_context", item_id=line["id"])
    assert ctx["item"]["item_id"] == line["id"] and "engine" in ctx
    res = tool(c, job, "search_rates", query="plaster", unit="m2")["results"]
    assert res and res[0]["code"].startswith("PL") and res[0]["unit_compatible"]


def test_evaluate_rejects_invented_codes_and_caps_allowances(env):
    c, job, line = env
    bad = tool(c, job, "evaluate", item_id=line["id"], components=[{"code": "R9999", "qty": 1}])
    assert not bad["ok"] and "not in this rate book" in bad["errors"][0]
    capped = tool(c, job, "evaluate", item_id=line["id"], components=[{"code": "PL12", "qty": 1}],
                  allowances=[{"name": "waste", "pct": 20}, {"name": "labour", "pct": 10}])
    assert not capped["ok"] and "cap" in capped["errors"][0]
    ok = tool(c, job, "evaluate", item_id=line["id"], components=[{"code": "PL12", "qty": 0.5, "note": "half"}, {"code": "PL24", "qty": 0.5}],
              allowances=[{"name": "arrises", "pct": 10, "reason": "narrow"}])
    assert ok["ok"] and ok["rate"] == pytest.approx((200 * 0.5 + 410 * 0.5) * 1.1)


def test_propose_apply_accept_learn(env):
    c, job, line = env
    p = tool(c, job, "propose", item_id=line["id"], components=[{"code": "PL24", "qty": 1}],
             rationale="Same work as the rate-book 24mm plaster.", confidence=0.8, method="equivalent_item")
    assert p["stored"] and p["rate"] == 410
    assert tool(c, job, "propose", item_id=line["id"], components=[{"code": "PL24", "qty": 1}], rationale="x", confidence=1)["stored"] is False
    tool(c, job, "ask_qs", item_id=line["id"], question="Thickness?", options=["12", "24"])
    st = c.get(f"/v1/boq/{job}/agent").json()
    assert len(st["proposals"]) == 1 and len(st["questions"]) == 1
    assert line["id"] not in {x["item_id"] for x in tool(c, job, "open_lines", statuses="none")["lines"]}
    applied = c.post(f"/v1/boq/{job}/agent/apply", json={}).json()
    it = next(i for i in c.get(f"/v1/boq/{applied['id']}").json()["items"] if i["id"] == line["id"])
    assert it["status"] == "agent" and it["rate"] == 410 and it["components"][0]["code"] == "PL24"
    assert c.get(f"/v1/qs/mappings/{applied['library_key']}").json()["count"] == 0         # nothing learned yet
    acc = c.post(f"/v1/boq/{applied['id']}/agent/accept", json={"item_ids": [line["id"]]}).json()
    it2 = next(i for i in c.get(f"/v1/boq/{acc['id']}").json()["items"] if i["id"] == line["id"])
    assert it2["status"] == "user" and it2["rate"] == 410 and line["id"] in acc["learned"]
    assert c.get(f"/v1/qs/mappings/{applied['library_key']}").json()["count"] == 1


def test_runner_loop_with_a_scripted_provider(env, monkeypatch):
    c, job, line = env
    from app.agent import runner as R
    script = [
        [{"id": "1", "name": "item_context", "args": {"item_id": line["id"]}}],
        [{"id": "2", "name": "search_rates", "args": {"query": "plaster", "unit": "m2"}}],
        [{"id": "3", "name": "propose", "args": {"item_id": line["id"], "components": [{"code": "PL12", "qty": 1}],
                                                 "rationale": "12mm plaster is the same work.", "confidence": 0.7}}],
    ]
    calls = iter(script)
    monkeypatch.setattr(R.Runner, "_chat", lambda self, msgs: (next(calls, []), None))
    monkeypatch.setattr(R.Runner, "_append", lambda self, msgs, cs, res: msgs.append({"tool_results": len(res)}))
    jd = os.path.join(os.environ["JOBS_DIR"], job)
    r = R.Runner(jd, provider="openai", model="test", max_lines=1, statuses="none")
    st = r.run()
    assert st["state"] == "finished" and st["log"][0]["outcome"] == "propose"
    assert c.get(f"/v1/boq/{job}/agent").json()["proposals"][0]["rate"] == 200


def test_run_without_provider_is_a_clear_error(env, monkeypatch):
    c, job, _ = env
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    assert c.post(f"/v1/boq/{job}/agent/run", json={}).status_code == 422


def test_openai_responses_api_loop(env, monkeypatch):
    """The default OpenAI path: Responses API function calls in, function_call_output items back."""
    c, job, line = env
    from app.agent import runner as R
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    sent = []
    replies = iter([
        {"output": [{"type": "reasoning", "id": "rs1", "summary": []},
                    {"type": "function_call", "call_id": "c1", "name": "search_rates", "arguments": json.dumps({"query": "plaster", "unit": "m2"})}],
         "usage": {"input_tokens": 900, "output_tokens": 60}},
        {"output": [{"type": "function_call", "call_id": "c2", "name": "propose", "arguments": json.dumps(
            {"item_id": line["id"], "components": [{"code": "PL24", "qty": 1}], "rationale": "Same work as 24mm plaster.",
             "confidence": 0.8})}], "usage": {"input_tokens": 1500, "output_tokens": 80}},
    ])

    def fake_post(url, body, headers, tries=5):
        sent.append((url, json.loads(json.dumps(body))))
        return next(replies)
    monkeypatch.setattr(R.Runner, "_post", staticmethod(fake_post))
    r = R.Runner(os.path.join(os.environ["JOBS_DIR"], job), provider="openai", model="gpt-test", max_lines=1, statuses="none")
    st = r.run()
    assert st["state"] == "finished" and st["log"][0]["outcome"] == "propose"
    assert st["tokens"] == {"input": 2400, "output": 140}
    assert sent[0][0].endswith("/responses") and sent[0][1]["tools"][0]["type"] == "function"
    second_input = sent[1][1]["input"]
    assert any(i.get("type") == "reasoning" for i in second_input)                       # reasoning items carried
    assert any(i.get("type") == "function_call_output" and i["call_id"] == "c1" for i in second_input)
    assert c.get(f"/v1/boq/{job}/agent").json()["proposals"][0]["rate"] == 410


def test_budget_stops_cleanly(env, monkeypatch):
    c, job, line = env
    from app.agent import runner as R
    monkeypatch.setenv("AGENT_MAX_TOKENS_PER_RUN", "0")
    r = R.Runner(os.path.join(os.environ["JOBS_DIR"], job), provider="openai", model="m", max_lines=3, statuses="none")
    assert r.run()["state"] == "stopped"
