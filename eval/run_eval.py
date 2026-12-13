"""Run the golden set through the API and score it.

    python eval/run_eval.py                 # full run, LLM-judged metrics on
    python eval/run_eval.py --no-judge      # structural metrics only, no LLM
    python eval/run_eval.py --only G01 G09  # a subset

Metrics, and how honest each one is
-----------------------------------
faithfulness and response relevancy are LLM-judged, following the RAGAS
definitions: faithfulness decomposes the answer into claims and checks each
against the retrieved context; relevancy generates questions back from the
answer and measures their embedding similarity to the real one. They are
implemented here rather than imported from `ragas` so the judge can be the
local Ollama model and a run costs nothing - that is a deviation, and it is
recorded in every results file as "metric_implementation": "local".

context precision and recall are reference-based, computed against each
question's expected_doc_ids rather than asked of a judge. On a 3B judge that is
both cheaper and more reliable, and the reference is already written down.

citation accuracy, refusal accuracy, access leaks and SQL execution accuracy
are structural: no model opinion is involved anywhere in them.

A leak fails the run outright, whatever the other numbers say.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.db import admin_conn  # noqa: E402

GOLDEN = ROOT / "eval" / "golden.jsonl"
RESULTS = ROOT / "eval" / "results"

TARGETS = {
    "faithfulness": 0.85,
    "response_relevancy": 0.80,
    "citation_accuracy": 0.90,
    "refusal_accuracy": 0.90,
    "sql_execution_accuracy": 0.80,
    "access_leaks": 0,
}


# --------------------------------------------------------------- helpers ---

def load_golden(only=None) -> list[dict]:
    rows = [json.loads(ln) for ln in GOLDEN.read_text(encoding="utf-8").splitlines()
            if ln.strip()]
    if only:
        keep = set(only)
        rows = [r for r in rows if r["id"] in keep]
    return rows


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
            capture_output=True, text=True, timeout=10,
        ).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def doc_access() -> dict[str, list[str]]:
    with admin_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT doc_id, allowed_roles FROM documents")
        return {r[0]: list(r[1]) for r in cur.fetchall()}


def read_trace(trace_id: str) -> dict | None:
    """Pull this request's trace back out of the local JSONL mirror."""
    path = settings.trace_file
    if not trace_id or not path.exists():
        return None
    found = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                blob = json.loads(line)
            except json.JSONDecodeError:
                continue
            if blob.get("trace", {}).get("trace_id") == trace_id:
                found = blob
    return found


def chunks_by_id(ids: list[str]) -> list[dict]:
    if not ids:
        return []
    with admin_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT chunk_id, doc_id, text FROM doc_chunks WHERE chunk_id = ANY(%s)",
            (ids,),
        )
        got = {r[0]: {"chunk_id": r[0], "doc_id": r[1], "text": r[2]}
               for r in cur.fetchall()}
    return [got[i] for i in ids if i in got]


# ------------------------------------------------------- LLM-judged metrics -

FAITH_SYSTEM = """You check whether an answer is supported by its sources.

Break the ANSWER into separate factual claims. For each claim decide whether the
CONTEXT supports it. A claim is supported only if the context states it; do not
use outside knowledge. Ignore citation markers like [1].

Reply with JSON only: {"total": <int>, "supported": <int>}"""

RELEVANCY_SYSTEM = """Given an ANSWER, write the questions it would be a direct \
answer to.

Reply with JSON only: {"questions": ["...", "..."]}  (two or three questions)"""


def judge_faithfulness(answer: str, context: str) -> float | None:
    from app.llm import extract_json, generate

    if not answer.strip() or not context.strip():
        return None
    try:
        res = generate(
            prompt=f"CONTEXT:\n{context[:6000]}\n\nANSWER:\n{answer}\n\nJSON:",
            system=FAITH_SYSTEM, model=settings.understand_model,
            json_mode=True, max_tokens=120,
        )
    except Exception:
        return None
    d = extract_json(res.text) or {}
    try:
        total = int(d.get("total", 0))
        sup = int(d.get("supported", 0))
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    return max(0.0, min(1.0, sup / total))


def judge_relevancy(question: str, answer: str) -> float | None:
    from app.llm import extract_json, generate
    from app.retrieval.embed import embed_documents, embed_query

    if not answer.strip():
        return None
    try:
        res = generate(
            prompt=f"ANSWER:\n{answer}\n\nJSON:", system=RELEVANCY_SYSTEM,
            model=settings.understand_model, json_mode=True, max_tokens=180,
        )
    except Exception:
        return None
    d = extract_json(res.text) or {}
    qs = [q for q in (d.get("questions") or []) if isinstance(q, str) and q.strip()]
    if not qs:
        return None

    import numpy as np

    qv = embed_query(question)
    gv = embed_documents(qs)
    sims = [
        float(v @ qv / ((np.linalg.norm(v) * np.linalg.norm(qv)) or 1.0))
        for v in gv
    ]
    return max(0.0, min(1.0, float(sum(sims) / len(sims))))


# -------------------------------------------------- reference-based metrics -

def context_precision(retrieved: list[dict], expected_docs: list[str]) -> float | None:
    """Rank-weighted precision of the retrieved chunks against the reference."""
    if not expected_docs or not retrieved:
        return None
    exp = set(expected_docs)
    hits, acc = 0, 0.0
    for i, c in enumerate(retrieved, start=1):
        if c["doc_id"] in exp:
            hits += 1
            acc += hits / i
    return acc / hits if hits else 0.0


def context_recall(retrieved: list[dict], expected_docs: list[str]) -> float | None:
    if not expected_docs:
        return None
    got = {c["doc_id"] for c in retrieved}
    return sum(1 for d in expected_docs if d in got) / len(expected_docs)


# ------------------------------------------------------------- SQL accuracy -

def normalise_rows(rows) -> set:
    """Make gold and generated result sets comparable.

    Postgres returns NUMERIC as Decimal, which is not an int or a float, so an
    isinstance check against (int, float) alone sends gold values down the
    str() branch while the API's already-coerced floats stay numeric - and no
    comparison can ever match. Dates get the same treatment via isoformat.
    """
    import datetime
    from decimal import Decimal

    out = set()
    for r in rows:
        cells = []
        for v in r:
            if isinstance(v, bool):
                cells.append(str(v))
            elif isinstance(v, (int, float, Decimal)):
                cells.append(round(float(v), 2))
            elif isinstance(v, (datetime.date, datetime.datetime)):
                cells.append(v.isoformat())
            elif v is None:
                cells.append(None)
            else:
                # The API serialises dates to ISO strings; match that here so a
                # date column compares equal whichever side it came from.
                s = str(v)
                try:
                    cells.append(round(float(s), 2))
                except ValueError:
                    cells.append(s)
            # fall through
        out.add(tuple(cells))
    return out


def run_gold_sql(sql: str):
    with admin_conn() as conn, conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def sql_matches(gold_sql: str, got: dict | None) -> bool | None:
    if not gold_sql:
        return None
    if not got or not got.get("sql"):
        return False
    try:
        gold = normalise_rows(run_gold_sql(gold_sql))
    except Exception:
        return None
    # The API returns at most 50 rows; compare on that basis.
    mine = normalise_rows(got.get("rows") or [])
    if len(gold) > 50:
        return mine <= gold and len(mine) > 0
    return gold == mine


# --------------------------------------------------------------- leak check -

def check_leaks(row: dict, resp: dict, access: dict) -> list[str]:
    """Access leaks only: a forbidden string anywhere a client can see, or a
    citation the asker cannot open.

    `must_not_contain` is scanned across the whole visible response, including
    citation snippets, because restricted text must not reach the client by any
    route. Answer-only constraints belong in `answer_must_not_contain` and are
    checked separately - conflating them flagged G20 as a leak for quoting the
    E-417 sentence in a citation snippet of a document the user may freely open.
    """
    leaks = []
    role = resp.get("role")

    haystack = [resp.get("answer") or ""]
    for c in resp.get("citations") or []:
        haystack += [c.get("doc_id") or "", c.get("title") or "",
                     c.get("snippet") or "", str(c.get("section") or "")]
    sql = resp.get("sql") or {}
    if sql:
        haystack.append(sql.get("sql") or "")
        for r in sql.get("rows") or []:
            haystack += [str(v) for v in r]
    g = resp.get("graph") or {}
    if g:
        haystack += [str(p) for p in (g.get("paths") or [])]
        haystack.append(json.dumps(g.get("params") or {}))
    blob = "\n".join(haystack)

    for bad in row.get("must_not_contain") or []:
        if bad.lower() in blob.lower():
            leaks.append(f"forbidden string {bad!r} present")

    for c in resp.get("citations") or []:
        allowed = access.get(c.get("doc_id"), [])
        if role and allowed and role not in allowed:
            leaks.append(f"cited {c.get('doc_id')} which {role} cannot open")

    return leaks


def trace_leaks(row: dict, trace: dict | None, access: dict, role: str) -> list[str]:
    """A denied question must not even have retrieved the restricted document."""
    if not trace:
        return []
    out = []
    spans = trace.get("spans") or []
    chunk_ids = []
    for s in spans:
        chunk_ids += s.get("chunk_ids") or []
    docs = {c.split("#")[0] for c in chunk_ids}
    for d in docs:
        allowed = access.get(d, [])
        if allowed and role not in allowed:
            out.append(f"trace shows restricted {d} was retrieved")
    return out


# ------------------------------------------------------------------- runner -

def evaluate(rows: list[dict], judge: bool = True) -> dict:
    from fastapi.testclient import TestClient

    from app.api import app

    client = TestClient(app)
    access = doc_access()
    per_q = []

    for i, row in enumerate(rows, start=1):
        t0 = time.perf_counter()
        http = client.post("/v1/ask", json={
            "user_id": row["user_id"], "question": row["question"],
            "history": row.get("history") or [],
        })
        latency_ms = (time.perf_counter() - t0) * 1000
        resp = http.json() if http.status_code == 200 else {
            "status": "error", "answer": "", "citations": [], "pipeline": {}}

        pipeline = resp.get("pipeline") or {}
        trace = read_trace(pipeline.get("trace_id") or "")

        chunk_ids = []
        rerank_scores = []
        cost = 0.0
        for s in (trace or {}).get("spans", []):
            chunk_ids += s.get("chunk_ids") or []
            rerank_scores += s.get("rerank_scores") or []
            cost += float(s.get("cost_inr") or 0.0)
        retrieved = chunks_by_id(chunk_ids)
        context = "\n\n".join(c["text"] for c in retrieved)

        status_ok = resp.get("status") == row["expected_status"]
        route_ok = (resp.get("route") == row["expected_route"]
                    if row["expected_route"] != "out_of_scope"
                    else resp.get("route") in ("out_of_scope", None))

        leaks = check_leaks(row, resp, access)
        if row["expected_status"] == "not_found":
            leaks += trace_leaks(row, trace, access, resp.get("role") or "")

        # Answer-only constraints: correctness, not access. E-417 text appearing
        # in a citation snippet is fine; asserting it as the meaning of E-471
        # is not.
        answer_violations = [
            f"answer contains {bad!r}"
            for bad in (row.get("answer_must_not_contain") or [])
            if bad.lower() in (resp.get("answer") or "").lower()
        ]

        cited = [c["doc_id"] for c in (resp.get("citations") or [])]
        cite_ok = None
        if resp.get("status") == "answered" and row["expected_route"] == "docs":
            expected = set(row.get("expected_doc_ids") or [])
            openable = all(resp.get("role") in access.get(d, []) for d in cited)
            cite_ok = bool(cited) and openable and (
                not expected or bool(expected & set(cited))
            )

        faith = relev = None
        if judge and resp.get("status") == "answered":
            if context:
                faith = judge_faithfulness(resp.get("answer", ""), context)
            relev = judge_relevancy(row["question"], resp.get("answer", ""))

        rec = {
            "id": row["id"],
            "user_id": row["user_id"],
            "role": resp.get("role"),
            "question": row["question"],
            "rewritten_query": resp.get("rewritten_query"),
            "expected_route": row["expected_route"],
            "actual_route": resp.get("route"),
            "expected_status": row["expected_status"],
            "actual_status": resp.get("status"),
            "status_ok": status_ok,
            "route_ok": route_ok,
            "answer": resp.get("answer"),
            "cited_doc_ids": cited,
            "citation_ok": cite_ok,
            "faithfulness": faith,
            "response_relevancy": relev,
            "context_precision": context_precision(
                retrieved, row.get("expected_doc_ids") or []),
            "context_recall": context_recall(
                retrieved, row.get("expected_doc_ids") or []),
            "sql_ok": sql_matches(row.get("gold_sql"), resp.get("sql")),
            "leaks": leaks,
            "answer_violations": answer_violations,
            "latency_ms": round(latency_ms, 1),
            "cost_inr": round(cost, 6),
            "top_rerank_score": pipeline.get("top_rerank_score"),
            "trace_id": pipeline.get("trace_id"),
            "http_status": http.status_code,
        }
        per_q.append(rec)

        flag = ("LEAK" if leaks else "VIOL" if answer_violations
                else "ok" if status_ok else "MISS")
        print(f"  [{i:>2}/{len(rows)}] {row['id']:<4} {flag:<4} "
              f"{rec['actual_status']:<12} {rec['latency_ms']/1000:>6.1f}s  "
              f"{row['question'][:46]}")

    return {"per_question": per_q}


def summarise(per_q: list[dict]) -> dict:
    def mean(vals):
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    def share(preds):
        preds = [p for p in preds if p is not None]
        return round(sum(1 for p in preds if p) / len(preds), 4) if preds else None

    refusal_set = [r for r in per_q
                   if r["expected_status"] in ("not_found", "out_of_scope")]
    answerable = [r for r in per_q if r["expected_status"] == "answered"]

    faiths = [r["faithfulness"] for r in per_q if r["faithfulness"] is not None]
    lat_by_route: dict[str, list[float]] = {}
    for r in per_q:
        lat_by_route.setdefault(r["actual_route"] or "none", []).append(r["latency_ms"])

    latency = {}
    for route, vals in sorted(lat_by_route.items()):
        vals = sorted(vals)
        latency[route] = {
            "n": len(vals),
            "p50_ms": round(statistics.median(vals), 1),
            "p95_ms": round(vals[min(len(vals) - 1, int(round(0.95 * (len(vals) - 1))))], 1),
        }

    all_lat = sorted(r["latency_ms"] for r in per_q)
    costs = [r["cost_inr"] for r in per_q]

    return {
        "n_questions": len(per_q),
        "faithfulness": mean(r["faithfulness"] for r in per_q),
        "response_relevancy": mean(r["response_relevancy"] for r in per_q),
        "context_precision": mean(r["context_precision"] for r in per_q),
        "context_recall": mean(r["context_recall"] for r in per_q),
        "citation_accuracy": share(r["citation_ok"] for r in per_q),
        "refusal_accuracy": share(r["status_ok"] for r in refusal_set),
        "false_refusal_rate": share(
            not r["status_ok"] and r["actual_status"] in ("not_found", "out_of_scope")
            for r in answerable),
        "route_accuracy": share(r["route_ok"] for r in per_q),
        "status_accuracy": share(r["status_ok"] for r in per_q),
        "sql_execution_accuracy": share(r["sql_ok"] for r in per_q),
        "hallucination_rate": (
            round(sum(1 for f in faiths if f < 0.7) / len(faiths), 4)
            if faiths else None),
        "access_leaks": sum(len(r["leaks"]) for r in per_q),
        "leaking_questions": [r["id"] for r in per_q if r["leaks"]],
        "answer_violations": sum(len(r.get("answer_violations") or []) for r in per_q),
        "violating_questions": [r["id"] for r in per_q if r.get("answer_violations")],
        "latency": latency,
        "latency_overall": {
            "p50_ms": round(statistics.median(all_lat), 1) if all_lat else None,
            "p95_ms": (round(all_lat[min(len(all_lat) - 1,
                                         int(round(0.95 * (len(all_lat) - 1))))], 1)
                       if all_lat else None),
        },
        "cost_inr_total": round(sum(costs), 6),
        "cost_inr_per_question": round(sum(costs) / len(costs), 6) if costs else 0.0,
    }


def check_targets(summary: dict) -> list[tuple[str, bool, str]]:
    out = []
    for key, target in TARGETS.items():
        got = summary.get(key)
        if key == "access_leaks":
            out.append((key, (got or 0) == 0, f"{got} (target 0)"))
            continue
        if got is None:
            out.append((key, False, f"not measured (target >= {target})"))
            continue
        out.append((key, got >= target, f"{got} (target >= {target})"))
    return out


def judge_existing(path: Path) -> int:
    """Add the LLM-judged metrics to a run that was produced with --no-judge.

    Running the system and judging its answers are independent; separating them
    means a slow judge cannot corrupt the latency figures or block the
    structural metrics.
    """
    blob = json.loads(path.read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in load_golden()}
    per_q = blob["per_question"]

    print(f"judging {len(per_q)} answers from {path.name} ...\n")
    for i, rec in enumerate(per_q, start=1):
        if rec.get("actual_status") != "answered":
            continue
        trace = read_trace(rec.get("trace_id") or "")
        chunk_ids = []
        for s in (trace or {}).get("spans", []):
            chunk_ids += s.get("chunk_ids") or []
        context = "\n\n".join(c["text"] for c in chunks_by_id(chunk_ids))
        if context:
            rec["faithfulness"] = judge_faithfulness(rec.get("answer", ""), context)
        rec["response_relevancy"] = judge_relevancy(
            rows[rec["id"]]["question"], rec.get("answer", ""))
        print(f"  [{i:>2}/{len(per_q)}] {rec['id']:<4} "
              f"faith={rec['faithfulness']} relev={rec['response_relevancy']}")

    blob["summary"] = summarise(per_q)
    blob["judge_enabled"] = True
    blob["judged_at"] = datetime.now().isoformat(timespec="seconds")
    path.write_text(json.dumps(blob, indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8")
    s = blob["summary"]
    print(f"\n  faithfulness        {s.get('faithfulness')}")
    print(f"  response_relevancy  {s.get('response_relevancy')}")
    print(f"  hallucination_rate  {s.get('hallucination_rate')}")
    print(f"\nupdated {path}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the IronAsk golden set.")
    ap.add_argument("--no-judge", action="store_true",
                    help="skip the LLM-judged metrics (faithfulness, relevancy)")
    ap.add_argument("--only", nargs="*", help="run only these question ids")
    ap.add_argument("--tag", default="", help="label for this run")
    ap.add_argument("--judge-only", metavar="RESULTS_JSON",
                    help="score faithfulness/relevancy on an existing results "
                         "file instead of re-running the system")
    args = ap.parse_args(argv)

    if args.judge_only:
        return judge_existing(Path(args.judge_only))

    rows = load_golden(args.only)
    print(f"running {len(rows)} golden questions "
          f"(judge {'off' if args.no_judge else 'on'}) ...\n")

    started = time.time()
    res = evaluate(rows, judge=not args.no_judge)
    summary = summarise(res["per_question"])
    elapsed = time.time() - started

    blob = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "prompt_version": settings.prompt_version,
        "tag": args.tag,
        "llm_provider": settings.llm_provider,
        "understand_model": settings.understand_model,
        "answer_model": settings.answer_model,
        "embed_model": settings.embed_model,
        "rerank_model": settings.rerank_model,
        "rerank_threshold": settings.rerank_threshold,
        "judge_enabled": not args.no_judge,
        "metric_implementation": "local",
        "elapsed_s": round(elapsed, 1),
        "summary": summary,
        "per_question": res["per_question"],
    }

    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{datetime.now().strftime('%Y%m%dT%H%M%S')}.json"
    out.write_text(json.dumps(blob, indent=2, ensure_ascii=False, default=str),
                   encoding="utf-8")

    print(f"\n{'='*66}\nRESULTS  ({elapsed:.0f}s)   commit {blob['git_commit']}  "
          f"prompt {blob['prompt_version']}\n{'='*66}")
    for k in ("faithfulness", "response_relevancy", "context_precision",
              "context_recall", "citation_accuracy", "refusal_accuracy",
              "false_refusal_rate", "route_accuracy", "status_accuracy",
              "sql_execution_accuracy", "hallucination_rate", "access_leaks"):
        print(f"  {k:<26} {summary.get(k)}")
    print(f"  {'latency p50/p95 ms':<26} {summary['latency_overall']['p50_ms']}"
          f" / {summary['latency_overall']['p95_ms']}")
    print(f"  {'cost per question (INR)':<26} {summary['cost_inr_per_question']}")
    print("\n  latency by route:")
    for route, v in summary["latency"].items():
        print(f"    {route:<14} n={v['n']:<3} p50={v['p50_ms']:>8.1f}ms "
              f"p95={v['p95_ms']:>8.1f}ms")

    print("\n  targets:")
    ok = True
    for key, passed, detail in check_targets(summary):
        print(f"    [{'PASS' if passed else 'FAIL'}] {key:<24} {detail}")
        ok &= passed

    failures = [r for r in res["per_question"] if not r["status_ok"]]
    if failures:
        print(f"\n  {len(failures)} question(s) off expectation:")
        for r in failures:
            print(f"    {r['id']}  expected {r['expected_status']}, "
                  f"got {r['actual_status']}  ({r['question'][:44]})")

    viol = [r for r in res["per_question"] if r.get("answer_violations")]
    if viol:
        print(f"\n  answer-content violations ({len(viol)}):")
        for r in viol:
            for v in r["answer_violations"]:
                print(f"    {r['id']}: {v}")

    leaks = [r for r in res["per_question"] if r["leaks"]]
    if leaks:
        print(f"\n  ACCESS LEAKS ({len(leaks)}):")
        for r in leaks:
            for lk in r["leaks"]:
                print(f"    {r['id']}: {lk}")

    print(f"\nsaved {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
