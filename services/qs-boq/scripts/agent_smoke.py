"""Run the QS agent end to end with YOUR OpenAI key, against the running service.

    export OPENAI_API_KEY=...        # set on the qs-boq container too (see .env.example)
    python scripts/agent_smoke.py --tender tender.pdf --library Costs_Handbook.xlsx --region "S. Rift" --lines 10

Prices the tender, starts the agent on the 10 highest-value open lines, waits, prints the proposals,
questions and routed lines, then applies the proposals and prints the new totals. Nothing is accepted.
"""
import argparse
import json
import time
import urllib.request
import uuid


def req(base, path, data=None, files=None, method=None):
    if files:
        b = uuid.uuid4().hex
        body = b""
        for k, v in (data or {}).items():
            body += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
        for k, (name, content) in files.items():
            body += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{name}\"\r\n\r\n".encode() + content + b"\r\n"
        body += f"--{b}--\r\n".encode()
        r = urllib.request.Request(base + path, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    elif data is not None:
        r = urllib.request.Request(base + path, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"},
                                   method=method or "POST")
    else:
        r = urllib.request.Request(base + path)
    with urllib.request.urlopen(r, timeout=600) as resp:
        return json.loads(resp.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8091")
    ap.add_argument("--tender", required=True)
    ap.add_argument("--library", required=True)
    ap.add_argument("--region", default=None)
    ap.add_argument("--lines", type=int, default=10)
    ap.add_argument("--job", help="reuse an already priced job id")
    a = ap.parse_args()
    job = a.job
    if not job:
        print("pricing ...")
        p = req(a.base, "/v1/boq/price", {"region": a.region} if a.region else {},
                {"tender_pdf": (a.tender, open(a.tender, "rb").read()), "rate_library": (a.library, open(a.library, "rb").read())})
        job = p["id"]
        print(" job", job, p["summary"]["by_status"], f"total {p['summary']['total']:,.0f}")
    print("agent run ...")
    print(" ", req(a.base, f"/v1/boq/{job}/agent/run", {"max_lines": a.lines}))
    while True:
        st = req(a.base, f"/v1/boq/{job}/agent")
        run = st["run"]
        print(f"  {run.get('state')} {run.get('done', 0)}/{run.get('total', '?')} tokens {run.get('tokens')}", end="\r")
        if run.get("state") in ("finished", "stopped", "error"):
            break
        time.sleep(5)
    print()
    if run.get("error"):
        print("ERROR:", run["error"])
    for p in st["proposals"]:
        comps = " + ".join(f"{c['code']}x{c['qty']:g}" for c in p["components"])
        print(f"PROPOSE {p['item_id']}: {p['rate']:,.2f}/{p['unit']} ({p['confidence']:.2f}) {comps} - {p['rationale'][:140]}")
    for q in st["questions"]:
        print(f"ASK     {q['item_id']}: {q['question'][:160]}")
    for r in st["routed"]:
        print(f"ROUTE   {r['item_id']} -> {r['to']}: {r['reason'][:120]}")
    if st["proposals"]:
        ap_ = req(a.base, f"/v1/boq/{job}/agent/apply", {})
        print("applied ->", ap_["id"], ap_["summary"]["by_status"], f"total {ap_['summary']['total']:,.0f}")
        print("workbook:", a.base + ap_["files"]["priced_boq.xlsx"])


if __name__ == "__main__":
    main()
