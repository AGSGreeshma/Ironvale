"""Evaluation page: latest run, trend across runs, and the failures.

    (opened from the sidebar of ui/app.py)

Reads eval/results/*.json directly. Nothing here recomputes a metric; if a
number is not in the results file it is shown as not measured rather than
filled in.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent.parent
RESULTS = ROOT / "eval" / "results"
LANGFUSE = os.getenv("LANGFUSE_HOST", "http://localhost:3100")

TARGETS = {
    "faithfulness": 0.85,
    "response_relevancy": 0.80,
    "citation_accuracy": 0.90,
    "refusal_accuracy": 0.90,
    "sql_execution_accuracy": 0.80,
}

st.set_page_config(page_title="IronAsk - Evaluation", page_icon="\U0001F4C8",
                   layout="wide")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
.stApp{background:#F4F6F9;}
html,body,[class*="st-"]{font-family:'Inter',system-ui,sans-serif;color:#1F2D3D;}
.block-container{padding:1.2rem 2.2rem 4rem;max-width:1200px;}
h1,h2,h3{color:#10294A;letter-spacing:-.02em;}
.mcards{display:grid;grid-template-columns:repeat(4,1fr);gap:.85rem;margin:.6rem 0 1.4rem;}
.mc{background:#fff;border:1px solid #E3E8EF;border-radius:11px;padding:.8rem .9rem;}
.mc .v{font-size:1.45rem;font-weight:800;line-height:1.1;}
.mc .l{font-size:.73rem;color:#64748B;margin-top:.15rem;}
.mc .t{font-size:.68rem;margin-top:.3rem;font-weight:600;}
.pass{color:#0E7C4A;} .fail{color:#B4432F;}
.meta{font-size:.78rem;color:#64748B;}
</style>
""", unsafe_allow_html=True)


def load_runs() -> list[dict]:
    out = []
    for p in sorted(RESULTS.glob("*.json")):
        try:
            blob = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if "summary" in blob:
            blob["_file"] = p.name
            out.append(blob)
    return sorted(out, key=lambda b: b.get("timestamp", ""))


runs = load_runs()

st.title("Evaluation")
if not runs:
    st.info("No runs yet. Produce one with  `python eval/run_eval.py`  "
            "(add `--no-judge` to skip the LLM-judged metrics).")
    st.stop()

latest = runs[-1]
s = latest["summary"]

st.markdown(
    f"<div class='meta'>Latest run <b>{latest.get('timestamp')}</b> &middot; "
    f"commit <code>{latest.get('git_commit')}</code> &middot; "
    f"prompt <code>{latest.get('prompt_version')}</code> &middot; "
    f"{s.get('n_questions')} questions &middot; "
    f"judge {'on' if latest.get('judge_enabled') else 'off'} &middot; "
    f"{latest.get('elapsed_s')}s</div>", unsafe_allow_html=True)


def card(label: str, value, target=None, invert=False) -> str:
    if value is None:
        return (f"<div class='mc'><div class='v' style='color:#94A3B8'>&mdash;</div>"
                f"<div class='l'>{label}</div>"
                f"<div class='t' style='color:#94A3B8'>not measured</div></div>")
    if target is None:
        txt = ""
    else:
        ok = (value <= target) if invert else (value >= target)
        txt = (f"<div class='t {'pass' if ok else 'fail'}'>"
               f"{'PASS' if ok else 'FAIL'} &middot; target "
               f"{'≤' if invert else '≥'} {target}</div>")
    shown = value if isinstance(value, int) else f"{value:.3f}"
    return (f"<div class='mc'><div class='v'>{shown}</div>"
            f"<div class='l'>{label}</div>{txt}</div>")


leaks = s.get("access_leaks") or 0
st.markdown(
    "<div class='mcards'>"
    + card("Faithfulness", s.get("faithfulness"), TARGETS["faithfulness"])
    + card("Response relevancy", s.get("response_relevancy"),
           TARGETS["response_relevancy"])
    + card("Citation accuracy", s.get("citation_accuracy"),
           TARGETS["citation_accuracy"])
    + card("Refusal accuracy", s.get("refusal_accuracy"),
           TARGETS["refusal_accuracy"])
    + "</div><div class='mcards'>"
    + card("SQL execution accuracy", s.get("sql_execution_accuracy"),
           TARGETS["sql_execution_accuracy"])
    + card("Access leaks", leaks, 0, invert=True)
    + card("Hallucination rate", s.get("hallucination_rate"), 0.15, invert=True)
    + card("Route accuracy", s.get("route_accuracy"))
    + "</div>", unsafe_allow_html=True)

if leaks:
    st.error(f"{leaks} access leak(s) in this run: "
             f"{', '.join(s.get('leaking_questions') or [])}. "
             f"A leak invalidates the run regardless of the other numbers.")
else:
    st.success("No access leaks in this run.")

# ------------------------------------------------------------------ trend --
st.subheader("Trend across runs")
if len(runs) < 2:
    st.caption("One run so far. The trend appears once there are two.")
else:
    rows = []
    for r in runs:
        rs = r["summary"]
        rows.append({
            "run": r.get("timestamp", "")[-8:],
            "faithfulness": rs.get("faithfulness"),
            "relevancy": rs.get("response_relevancy"),
            "citation": rs.get("citation_accuracy"),
            "refusal": rs.get("refusal_accuracy"),
            "sql": rs.get("sql_execution_accuracy"),
            "leaks": rs.get("access_leaks"),
        })
    df = pd.DataFrame(rows).set_index("run")
    st.line_chart(df[["faithfulness", "relevancy", "citation", "refusal", "sql"]],
                  height=260)
    if df["leaks"].fillna(0).sum():
        st.bar_chart(df[["leaks"]], color="#B4432F", height=160)

# ------------------------------------------------------------- latency -----
st.subheader("Latency and cost")
lat = s.get("latency") or {}
if lat:
    st.dataframe(
        pd.DataFrame([
            {"route": k, "n": v["n"], "p50 ms": v["p50_ms"], "p95 ms": v["p95_ms"]}
            for k, v in lat.items()
        ]), use_container_width=True, hide_index=True)
st.caption(
    f"Overall p50 {s['latency_overall']['p50_ms']} ms / "
    f"p95 {s['latency_overall']['p95_ms']} ms · "
    f"cost per question Rs {s.get('cost_inr_per_question')} · "
    f"total Rs {s.get('cost_inr_total')} "
    f"({latest.get('llm_provider')}, {latest.get('answer_model')})")

# ------------------------------------------------------------ failures -----
st.subheader("Questions off expectation")
per_q = latest.get("per_question") or []
bad = [r for r in per_q if not r.get("status_ok") or r.get("leaks")]
if not bad:
    st.success("Every question matched its expected status, with no leaks.")
else:
    st.dataframe(pd.DataFrame([{
        "id": r["id"],
        "user": r["user_id"],
        "question": r["question"][:60],
        "expected": r["expected_status"],
        "actual": r["actual_status"],
        "leaks": "; ".join(r.get("leaks") or []),
        "faithfulness": r.get("faithfulness"),
        "trace": f"{LANGFUSE}/trace/{r.get('trace_id')}" if r.get("trace_id") else "",
    } for r in bad]), use_container_width=True, hide_index=True,
        column_config={"trace": st.column_config.LinkColumn("Langfuse trace")})

with st.expander("All questions in this run"):
    st.dataframe(pd.DataFrame([{
        "id": r["id"], "user": r["user_id"], "route": r["actual_route"],
        "status": r["actual_status"], "ok": r["status_ok"],
        "faithfulness": r.get("faithfulness"),
        "relevancy": r.get("response_relevancy"),
        "ctx precision": r.get("context_precision"),
        "ctx recall": r.get("context_recall"),
        "citations": ", ".join(r.get("cited_doc_ids") or []),
        "latency s": round((r.get("latency_ms") or 0) / 1000, 1),
    } for r in per_q]), use_container_width=True, hide_index=True)

st.caption(f"Results files: {RESULTS}")
