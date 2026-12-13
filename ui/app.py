"""IronAsk operator console.

    streamlit run ui/app.py

Talks to the API over HTTP; it holds no retrieval or access logic of its own,
so what you see here is exactly what any client would get.
"""
from __future__ import annotations

import datetime
import html
import os
import sys
from pathlib import Path

import httpx
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

API = os.getenv("API_BASE_URL", "http://localhost:8080")
E = html.escape

st.set_page_config(page_title="IronAsk - Ironvale Components",
                   page_icon="\U0001F4CA", layout="wide",
                   initial_sidebar_state="expanded")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
:root{
  --navy:#10294A; --blue:#2563EB; --blue-700:#1D4ED8; --blue-50:#EEF4FC;
  --page:#F4F6F9; --card:#FFF; --border:#E3E8EF; --text:#1F2D3D;
  --muted:#64748B; --muted-2:#94A3B8; --green:#0E7C4A; --green-50:#DCF3E7;
  --amber:#B45309; --amber-50:#FDF2E3; --red:#B4432F;
}
[data-testid="stHeader"],[data-testid="stToolbar"],#MainMenu,footer{display:none;}
.stApp{background:var(--page);}
html,body,[class*="st-"],button,input,textarea{font-family:'Inter',system-ui,sans-serif;color:var(--text);}
.block-container{padding:1.1rem 2.2rem 6rem;max-width:1200px;}
.topbar{display:flex;align-items:center;gap:.9rem;margin-bottom:1.2rem;flex-wrap:wrap;}
.brandmark{width:32px;height:32px;border-radius:8px;background:var(--navy);
  display:flex;align-items:center;justify-content:center;flex:0 0 32px;}
.brandmark span{width:14px;height:14px;border-radius:3px;
  background:linear-gradient(135deg,#5B9BF8 50%,#CFE2FD 50%);}
.bt{font-weight:800;font-size:1.1rem;color:var(--navy);line-height:1.1;letter-spacing:-.02em;}
.bs{font-size:.74rem;color:var(--muted);}
.topbar .sp{flex:1;}
.pill{display:inline-flex;align-items:center;gap:.35rem;background:var(--card);
  border:1px solid var(--border);border-radius:8px;padding:.3rem .6rem;
  font-size:.74rem;color:var(--muted);white-space:nowrap;}
.pill b{color:var(--text);font-weight:600;}
.hero{background:var(--card);border:1px solid var(--border);border-radius:14px;
  padding:1.4rem 1.6rem;margin-bottom:1rem;}
.hero h1{font-size:1.6rem;font-weight:800;margin:0 0 .35rem;letter-spacing:-.025em;color:var(--navy);}
.hero h1 em{font-style:normal;color:var(--blue);}
.hero p{font-size:.88rem;color:var(--muted);margin:0;max-width:60ch;line-height:1.55;}
.notice{font-size:.73rem;color:var(--muted);margin:0 0 1.1rem .1rem;}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:.85rem;margin-bottom:1.2rem;}
.tile{background:var(--card);border:1px solid var(--border);border-radius:11px;padding:.8rem .9rem;}
.tile .tv{font-size:1.3rem;font-weight:800;color:var(--navy);line-height:1.15;}
.tile .tl{font-size:.73rem;color:var(--muted);margin-top:.1rem;}
.ask{display:flex;justify-content:flex-end;margin:1.1rem 0 .7rem;}
.ask .b{background:var(--navy);color:#fff;border-radius:11px;padding:.6rem .95rem;
  font-size:.94rem;max-width:72%;line-height:1.45;}
.card{background:var(--card);border:1px solid var(--border);border-radius:11px;
  padding:.95rem 1.05rem;margin-bottom:.7rem;}
.tags{display:flex;gap:.4rem;align-items:center;margin-bottom:.6rem;flex-wrap:wrap;}
.tag{display:inline-flex;align-items:center;gap:.3rem;border:1px solid var(--border);
  border-radius:7px;padding:.18rem .5rem;font-size:.72rem;color:var(--muted);}
.tag.ok{background:var(--green-50);border-color:#BEE6D2;color:var(--green);font-weight:600;}
.tag.warn{background:var(--amber-50);border-color:#F2DCBB;color:var(--amber);font-weight:600;}
.atext{font-size:1rem;line-height:1.62;}
.atext sup{color:var(--blue);font-weight:700;font-size:.7em;}
.cite{border-top:1px dashed var(--border);margin-top:.7rem;padding-top:.55rem;
  font-size:.78rem;color:var(--muted);line-height:1.65;}
.cite b{color:var(--text);font-weight:600;}
.cite .n{color:var(--blue);font-weight:700;}
.understood{font-size:.82rem;color:var(--muted);margin-bottom:.45rem;}
.understood b{color:var(--navy);font-weight:600;}
.deny{background:var(--page);border:1px solid var(--border);border-radius:9px;padding:.7rem .85rem;}
.deny .dh{font-size:.88rem;font-weight:600;color:var(--navy);}
.deny ul{margin:.45rem 0 0;padding-left:1.1rem;}
.deny li{font-size:.78rem;color:var(--muted);line-height:1.55;}
.chain{display:flex;align-items:center;flex-wrap:wrap;gap:.3rem;margin:.3rem 0;}
.cn{background:var(--card);border:1px solid var(--border);border-radius:7px;padding:.25rem .5rem;}
.cn .l{font-size:.62rem;color:var(--muted-2);display:block;line-height:1.1;}
.cn .v{font-size:.78rem;font-weight:600;color:var(--navy);display:block;}
.cr{font-size:.68rem;color:var(--muted);}
[data-testid="stSidebar"]{background:var(--card);border-right:1px solid var(--border);}
.sidecard{border:1px solid var(--border);border-radius:10px;padding:.7rem .75rem;margin-bottom:.8rem;}
.whoname{font-size:.86rem;font-weight:700;color:var(--navy);}
.whorole{font-size:.73rem;color:var(--muted);}
.legend{font-size:.68rem;font-weight:700;letter-spacing:.09em;color:var(--muted-2);
  text-transform:uppercase;margin:.9rem .1rem .35rem;}
[data-testid="stSidebar"] .stButton>button{width:100%;text-align:left;white-space:normal;
  height:auto;background:transparent;border:1px solid var(--border);border-radius:8px;
  color:var(--text);font-size:.8rem;padding:.4rem .6rem;margin-bottom:.25rem;line-height:1.35;}
[data-testid="stSidebar"] .stButton>button:hover{border-color:var(--blue);
  color:var(--blue-700);background:var(--blue-50);}
[data-testid="stExpander"]{border:1px solid var(--border);border-radius:9px;background:var(--card);}
[data-testid="stExpander"] summary{font-size:.8rem;color:var(--blue-700);}
[data-testid="stChatInput"]{border:1px solid var(--border);border-radius:10px;background:var(--card);}
@media (max-width:980px){.tiles{grid-template-columns:repeat(2,1fr);}
  .block-container{padding-left:1rem;padding-right:1rem;}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important;}}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

STARTERS = [
    "What does alarm E-417 mean on the DMC 850?",
    "What is the soak time for HX-220-B?",
    "What torque for M8 flange bolts?",
    "Breakdown downtime by machine on Line 1 in October 2026",
    "Which suppliers are behind deviations on Line 1 this year?",
    "What's the unit price of HX-220-B?",
]


@st.cache_data(ttl=30, show_spinner=False)
def get_users():
    return httpx.get(f"{API}/v1/users", timeout=10).json()


@st.cache_data(ttl=30, show_spinner=False)
def get_health():
    try:
        return httpx.get(f"{API}/health", timeout=5).json()
    except Exception:
        return {}


def sup_markers(text: str) -> str:
    out = E(text)
    for n in range(1, 10):
        out = out.replace(f"[{n}]", f"<sup>[{n}]</sup>")
    return out


def render(d: dict) -> None:
    status = d.get("status", "error")
    route = {"docs": "Procedures", "data": "Plant numbers",
             "graph": "Connections"}.get(d.get("route"), "Assistant")
    tag = {
        "answered": "<span class='tag ok'>✓ Verified from sources</span>",
        "not_found": "<span class='tag warn'>\U0001F50D Not found</span>",
        "out_of_scope": "<span class='tag'>Outside scope</span>",
        "error": "<span class='tag warn'>Error</span>",
    }.get(status, "<span class='tag'>Assistant</span>")

    p = d.get("pipeline") or {}
    ms = (p.get("timings_ms") or {}).get("total")
    meta = f"<span class='tag'>{ms/1000:.1f}s</span>" if ms else ""
    head = f"<div class='tags'><span class='tag'>{E(route)}</span>{tag}{meta}</div>"

    rq = d.get("rewritten_query")
    und = ""
    if rq and rq.strip().lower() != (d.get("question") or "").strip().lower():
        und = f"<div class='understood'>Understood as: <b>{E(rq)}</b></div>"

    if status in ("not_found", "out_of_scope"):
        hints = ("<li>Check the alarm code, part number or line in your question.</li>"
                 "<li>Some documents and lines are open only to other roles.</li>"
                 if status == "not_found" else
                 "<li>IronAsk covers procedures, plant numbers and supplier "
                 "connections for this plant.</li>")
        st.markdown(f"<div class='card'>{head}{und}<div class='deny'>"
                    f"<div class='dh'>\U0001F512 {E(d.get('answer',''))}</div>"
                    f"<ul>{hints}</ul></div></div>", unsafe_allow_html=True)
        return

    body = (f"<div class='card'>{head}{und}"
            f"<div class='atext'>{sup_markers(d.get('answer',''))}</div>")
    cits = d.get("citations") or []
    if cits:
        rows = []
        for c in cits:
            bits = [f"<span class='n'>[{c['n']}]</span> <b>{E(c['doc_id'])}</b>",
                    E(c.get("title") or "")]
            if c.get("section"):
                bits.append(E(str(c["section"])))
            if c.get("page") is not None:
                bits.append(f"<b>Page {c['page']}</b>")
            if c.get("source") == "scanned":
                bits.append("Scanned manual")
            if c.get("version"):
                bits.append(f"Version {E(str(c['version']))}")
            if c.get("effective_date"):
                bits.append(f"Effective {E(str(c['effective_date']))}")
            if c.get("superseded"):
                bits.append("<b style='color:#B45309'>Superseded</b>")
            rows.append(" · ".join(bits))
        body += f"<div class='cite'>{'<br>'.join(rows)}</div>"
    st.markdown(body + "</div>", unsafe_allow_html=True)

    for c in cits:
        if c.get("snippet"):
            with st.expander(f"Read {c['doc_id']} as filed"):
                st.write(c["snippet"])

    sql = d.get("sql")
    if sql:
        if sql.get("rows"):
            df = pd.DataFrame(sql["rows"], columns=sql["columns"])
            ch = sql.get("chart") or {}
            if ch.get("type") in ("bar", "line") and ch.get("x") and ch.get("y"):
                draw = st.bar_chart if ch["type"] == "bar" else st.line_chart
                draw(df, x=ch["x"], y=ch["y"], color="#2563EB", height=260)
            st.dataframe(df, use_container_width=True, hide_index=True)
        if sql.get("metric_note"):
            st.caption(sql["metric_note"])
        with st.expander("Show the SQL that produced this"):
            st.code(sql["sql"], language="sql")

    g = d.get("graph")
    if g and g.get("paths"):
        st.caption(f"{g.get('template')}({', '.join(f'{k}={v}' for k, v in (g.get('params') or {}).items())})"
                   f" · {g.get('path_count')} path(s)")
        for path in g["paths"][:8]:
            parts = []
            for it in path:
                if ":" in it:
                    lab, nm = it.split(":", 1)
                    parts.append(f"<div class='cn'><span class='l'>{E(lab)}</span>"
                                 f"<span class='v'>{E(nm)}</span></div>")
                else:
                    parts.append(f"<span class='cr'>{E(it.replace('_',' ').lower())} →</span>")
            st.markdown(f"<div class='chain'>{''.join(parts)}</div>",
                        unsafe_allow_html=True)

    if p.get("trace_id"):
        c1, c2, _ = st.columns([1, 1, 6])
        if c1.button("\U0001F44D", key=f"up_{d['request_id']}"):
            _feedback(d, "up")
        if c2.button("\U0001F44E", key=f"down_{d['request_id']}"):
            _feedback(d, "down")


def _feedback(d: dict, value: str) -> None:
    try:
        httpx.post(f"{API}/v1/feedback", json={
            "request_id": d["request_id"],
            "trace_id": (d.get("pipeline") or {}).get("trace_id"),
            "value": value,
        }, timeout=10)
        st.toast("Thanks - recorded against the trace.")
    except Exception:
        st.toast("Could not record that.")


# ----------------------------------------------------------------- shell ---
try:
    users = get_users()
except Exception:
    users = []

health = get_health()
st.markdown(
    "<div class='topbar'><div class='brandmark'><span></span></div>"
    "<div><div class='bt'>IronAsk</div>"
    "<div class='bs'>Ironvale Components · Hosur plant</div></div>"
    "<div class='sp'></div>"
    f"<span class='pill'>{'●' if health.get('ok') else '○'} "
    f"{'service up' if health.get('ok') else 'service down'}</span>"
    f"<span class='pill'><b>{health.get('chunks', 0)}</b> chunks indexed</span>"
    "<span class='pill'>Plant data <b>Aug–Oct 2026</b></span></div>",
    unsafe_allow_html=True)

if not users:
    st.markdown("<div class='card'><div class='tags'>"
                "<span class='tag warn'>Service unavailable</span></div>"
                "<div class='atext'>No connection to the IronAsk API. Start it "
                "with <code>uvicorn app.api:app --port 8080</code>, then "
                "reload.</div></div>", unsafe_allow_html=True)
    st.stop()

order = {"u_sup_l1": 0, "u_sup_l3": 1, "u_qe": 2, "u_head": 3}
users = sorted(users, key=lambda u: (order.get(u["user_id"], 9), u["name"]))

with st.sidebar:
    st.markdown("<div class='legend'>Signed in as</div>", unsafe_allow_html=True)
    names = {f"{u['name']} - {u['role'].replace('_',' ')}": u for u in users}
    user = names[st.selectbox("User", list(names), label_visibility="collapsed")]
    st.markdown(f"<div class='sidecard'><div class='whoname'>{E(user['name'])}</div>"
                f"<div class='whorole'>{E(user['role'].replace('_',' ').title())} "
                f"· {E(user['scope'])}</div></div>", unsafe_allow_html=True)
    st.caption("Role and line come from the plant's user record. Anything a "
               "question claims about who you are is ignored.")

    st.markdown("<div class='legend'>Try</div>", unsafe_allow_html=True)
    for i, q in enumerate(STARTERS):
        if st.button(q, key=f"s{i}"):
            st.session_state["pending"] = q

    st.markdown("<div class='legend'>Session</div>", unsafe_allow_html=True)
    if st.button("Clear conversation"):
        st.session_state["msgs"] = []
        st.rerun()
    st.page_link("pages/eval.py", label="Evaluation →")

if st.session_state.get("_uid") != user["user_id"]:
    st.session_state["_uid"] = user["user_id"]
    st.session_state["msgs"] = []
msgs = st.session_state.setdefault("msgs", [])

if not msgs:
    hour = datetime.datetime.now().hour
    greet = ("Good morning" if hour < 12 else
             "Good afternoon" if hour < 17 else "Good evening")
    st.markdown(
        f"<div class='hero'><h1>{greet}, "
        f"<em>{E(user['name'].split()[0])}.</em></h1>"
        f"<p>Ask about a procedure, an alarm, last month's downtime, or which "
        f"supplier sits behind a deviation. Every answer carries the document "
        f"it came from, down to the printed page.</p></div>",
        unsafe_allow_html=True)
    st.markdown(f"<div class='notice'>\U0001F512 Answering as "
                f"{E(user['name'])} · {E(user['scope'])}. Restricted "
                f"information is never shown.</div>", unsafe_allow_html=True)

for m in msgs:
    if m["role"] == "user":
        st.markdown(f"<div class='ask'><div class='b'>{E(m['text'])}</div></div>",
                    unsafe_allow_html=True)
    else:
        render(m["payload"])

pending = st.session_state.pop("pending", None)
q = st.chat_input("Ask about a procedure, a machine or a supplier") or pending

if q:
    history = [{"role": m["role"], "content": m["text"]} for m in msgs][-6:]
    msgs.append({"role": "user", "text": q})
    st.markdown(f"<div class='ask'><div class='b'>{E(q)}</div></div>",
                unsafe_allow_html=True)
    with st.spinner("Checking the documents and data you can open"):
        try:
            d = httpx.post(f"{API}/v1/ask", json={
                "user_id": user["user_id"], "question": q, "history": history,
            }, timeout=300).json()
        except Exception as exc:
            d = {"request_id": "err", "status": "error", "question": q,
                 "answer": "Something went wrong. Try again.",
                 "citations": [], "pipeline": {}, "route": None}
    render(d)
    msgs.append({"role": "assistant", "text": d.get("answer", ""), "payload": d})
