"""IronAsk - Ironvale Shop-Floor Assistant.

    streamlit run ui.py

UI matched to the Team Gamma deck: navy/blue product palette, left navigation
shell, greeting hero with the ask box, stat tiles, quick actions, and answers
rendered as cards with a "Verified from sources" badge and a citation line.
"""
from __future__ import annotations

import datetime
import html
import os

import httpx
import pandas as pd
import streamlit as st

API = os.getenv("API_BASE", "http://localhost:8080")
E = html.escape

st.set_page_config(page_title="Ironvale - Shop-Floor Assistant",
                   page_icon="\U0001F4CA", layout="wide",
                   initial_sidebar_state="expanded")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

:root{
  --navy:#10294A; --navy-700:#1B3D66; --blue:#2563EB; --blue-700:#1D4ED8;
  --blue-50:#EEF4FC; --blue-100:#DBE8FA;
  --page:#F4F6F9; --card:#FFFFFF; --border:#E3E8EF; --border-2:#EDF1F6;
  --text:#1F2D3D; --muted:#64748B; --muted-2:#94A3B8;
  --green:#0E7C4A; --green-50:#DCF3E7;
  --amber:#B45309; --amber-50:#FDF2E3;
  --f:'Inter',system-ui,-apple-system,sans-serif;
}
[data-testid="stHeader"],[data-testid="stToolbar"],#MainMenu,footer{display:none;}
.stApp{background:var(--page);}
html,body,[class*="st-"],button,input,textarea{font-family:var(--f);color:var(--text);}
.block-container{padding:1.1rem 2.2rem 6rem 2.2rem;max-width:1220px;}
h1,h2,h3{font-family:var(--f);color:var(--navy);letter-spacing:-.02em;}

/* ---------------------------------------------------------- sidebar ---- */
[data-testid="stSidebar"]{background:var(--card);border-right:1px solid var(--border);}
.brand{display:flex;align-items:center;gap:.6rem;padding:0 .2rem 1rem .2rem;}
.brand .logo{width:30px;height:30px;border-radius:7px;background:var(--navy);
  display:flex;align-items:center;justify-content:center;flex:0 0 30px;}
.brand .logo span{display:block;width:13px;height:13px;border-radius:2px;
  background:linear-gradient(135deg,#5B9BF8 50%,#CFE2FD 50%);}
.brand .bt{font-weight:700;font-size:1.02rem;color:var(--navy);line-height:1.15;}
.brand .bs{font-size:.72rem;color:var(--muted);line-height:1.2;}
.navlabel{font-size:.68rem;font-weight:700;letter-spacing:.09em;color:var(--muted-2);
  text-transform:uppercase;margin:.9rem .2rem .35rem .2rem;}
[data-testid="stSidebar"] .stButton>button{
  width:100%;text-align:left;justify-content:flex-start;background:transparent;
  border:1px solid transparent;border-radius:8px;color:var(--text);
  font-size:.875rem;font-weight:500;padding:.46rem .6rem;margin-bottom:.1rem;
  box-shadow:none;line-height:1.3;white-space:normal;height:auto;}
[data-testid="stSidebar"] .stButton>button:hover{background:var(--page);color:var(--navy);}
[data-testid="stSidebar"] .stButton>button:focus-visible{outline:2px solid var(--blue);outline-offset:1px;}
[data-testid="stSidebar"] .stButton>button[kind="primary"]{
  background:var(--blue-50);color:var(--blue-700);font-weight:600;border-color:var(--blue-100);}
.sidecard{border:1px solid var(--border);border-radius:10px;padding:.7rem .75rem;
  margin:.35rem .1rem .7rem .1rem;background:var(--card);}
.whorow{display:flex;align-items:center;gap:.55rem;}
.avatar{width:30px;height:30px;border-radius:50%;background:var(--navy);color:#fff;
  display:flex;align-items:center;justify-content:center;flex:0 0 30px;
  font-size:.73rem;font-weight:700;}
.whoname{font-size:.84rem;font-weight:600;color:var(--navy);line-height:1.2;}
.whorole{font-size:.72rem;color:var(--muted);line-height:1.25;}
.acc-h{display:flex;align-items:center;gap:.4rem;font-size:.76rem;font-weight:700;
  color:var(--navy);margin-bottom:.4rem;}
.acc{padding:0;margin:0;}
.acc li{list-style:none;font-size:.73rem;line-height:1.45;color:var(--text);
  padding-left:1.05rem;position:relative;margin-bottom:.12rem;}
.acc li:before{content:"\\2713";position:absolute;left:0;color:var(--green);font-weight:700;}
.acc li.off{color:var(--muted-2);}
.acc li.off:before{content:"\\2014";color:var(--muted-2);font-weight:600;}
.sidefoot{font-size:.68rem;color:var(--muted-2);padding:.6rem .2rem 0 .2rem;
  border-top:1px solid var(--border-2);margin-top:.5rem;}

/* ---------------------------------------------------------- topbar ----- */
.topbar{display:flex;align-items:center;gap:.9rem;margin-bottom:1.1rem;flex-wrap:wrap;}
.crumb .c1{font-size:1.02rem;font-weight:700;color:var(--navy);line-height:1.2;}
.crumb .c2{font-size:.76rem;color:var(--muted);}
.topbar .sp{flex:1;}
.pill{display:inline-flex;align-items:center;gap:.35rem;background:var(--card);
  border:1px solid var(--border);border-radius:8px;padding:.3rem .6rem;
  font-size:.74rem;color:var(--muted);white-space:nowrap;}
.pill b{color:var(--text);font-weight:600;}

/* ----------------------------------------------------------- hero ------ */
.hero{position:relative;overflow:hidden;background:var(--card);
  border:1px solid var(--border);border-radius:14px;
  padding:1.5rem 1.6rem 1.3rem;margin-bottom:.7rem;}
.hero h1{font-size:1.72rem;font-weight:800;margin:0 0 .4rem 0;letter-spacing:-.025em;}
.hero h1 em{font-style:normal;color:var(--blue);}
.hero p{font-size:.88rem;color:var(--muted);margin:0;max-width:58ch;line-height:1.55;}
.skyline{position:absolute;right:1.1rem;top:1.1rem;opacity:.55;pointer-events:none;}
.notice{display:flex;align-items:center;gap:.4rem;font-size:.72rem;color:var(--muted);
  margin:0 0 1.2rem .2rem;}

/* ----------------------------------------------------------- tiles ----- */
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:.85rem;margin-bottom:1.3rem;}
.tile{background:var(--card);border:1px solid var(--border);border-radius:11px;
  padding:.8rem .9rem;}
.tile .tv{font-size:1.32rem;font-weight:800;color:var(--navy);line-height:1.15;
  letter-spacing:-.02em;}
.tile .tl{font-size:.73rem;color:var(--muted);margin-top:.12rem;line-height:1.35;}
.tile .ti{font-size:.82rem;color:var(--blue);margin-bottom:.25rem;}
.sect{display:flex;align-items:center;gap:.4rem;font-size:.92rem;font-weight:700;
  color:var(--navy);margin:.2rem 0 .6rem 0;}

/* ------------------------------------------------------ quick actions -- */
.qa{display:grid;grid-template-columns:repeat(4,1fr);gap:.85rem;margin-bottom:1.3rem;}
.qc{background:var(--card);border:1px solid var(--border);border-radius:11px;
  padding:.85rem .9rem;position:relative;}
.qc .qi{width:28px;height:28px;border-radius:7px;background:var(--blue-50);
  display:flex;align-items:center;justify-content:center;font-size:.86rem;
  margin-bottom:.5rem;}
.qc .qt{font-size:.86rem;font-weight:700;color:var(--navy);}
.qc .qd{font-size:.73rem;color:var(--muted);line-height:1.4;margin-top:.1rem;}
.qc .qg{position:absolute;right:.8rem;bottom:.75rem;color:var(--muted-2);font-size:.8rem;}

/* -------------------------------------------------------- chat cards --- */
.ask{display:flex;justify-content:flex-end;margin:1.15rem 0 .7rem 0;}
.ask .b{background:var(--navy);color:#fff;border-radius:11px;padding:.6rem .95rem;
  font-size:.94rem;font-weight:500;max-width:72%;line-height:1.45;}
.card{background:var(--card);border:1px solid var(--border);border-radius:11px;
  padding:.95rem 1.05rem;margin-bottom:.7rem;}
.tags{display:flex;gap:.4rem;align-items:center;margin-bottom:.6rem;flex-wrap:wrap;}
.tag{display:inline-flex;align-items:center;gap:.3rem;border:1px solid var(--border);
  border-radius:7px;padding:.18rem .5rem;font-size:.72rem;color:var(--muted);}
.tag.ok{background:var(--green-50);border-color:#BEE6D2;color:var(--green);font-weight:600;}
.tag.warn{background:var(--amber-50);border-color:#F2DCBB;color:var(--amber);font-weight:600;}
.atext{font-size:1rem;line-height:1.62;color:var(--text);}
.atext sup{color:var(--blue);font-weight:700;font-size:.7em;}
.cite{border-top:1px dashed var(--border);margin-top:.7rem;padding-top:.55rem;
  font-size:.78rem;color:var(--muted);line-height:1.65;}
.cite b{color:var(--text);font-weight:600;}
.cite .n{color:var(--blue);font-weight:700;}
.understood{font-size:.82rem;color:var(--muted);margin-bottom:.45rem;}
.understood b{color:var(--navy);font-weight:600;}
.deny{background:var(--page);border:1px solid var(--border);border-radius:9px;
  padding:.7rem .85rem;}
.deny .dh{font-size:.88rem;font-weight:600;color:var(--navy);display:flex;gap:.4rem;}
.deny ul{margin:.45rem 0 0 0;padding-left:1.1rem;}
.deny li{font-size:.78rem;color:var(--muted);line-height:1.55;}
.pagepill{background:var(--blue-50);color:var(--blue-700);border-radius:5px;
  padding:.05rem .35rem;font-size:.68rem;font-weight:600;}

/* chain */
.chain{display:flex;align-items:center;flex-wrap:wrap;gap:.3rem;margin:.3rem 0;}
.cn{background:var(--card);border:1px solid var(--border);border-radius:7px;
  padding:.25rem .5rem;}
.cn .l{font-size:.62rem;color:var(--muted-2);display:block;line-height:1.1;}
.cn .v{font-size:.78rem;font-weight:600;color:var(--navy);display:block;line-height:1.3;}
.cr{font-size:.68rem;color:var(--muted);padding:0 .1rem;}

/* doc grid */
.dgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:.8rem;}
.doc{background:var(--card);border:1px solid var(--border);border-radius:10px;
  padding:.75rem .85rem;}
.doc .dd{font-size:.8rem;font-weight:700;color:var(--navy);display:flex;
  justify-content:space-between;align-items:center;gap:.4rem;}
.doc .dt{font-size:.76rem;color:var(--muted);line-height:1.4;margin-top:.2rem;
  min-height:2.1rem;}
.doc .dv{font-size:.7rem;color:var(--muted-2);margin-top:.35rem;
  border-top:1px solid var(--border-2);padding-top:.35rem;}

/* chips + inputs */
[data-testid="stHorizontalBlock"] .stButton>button{
  background:var(--card);border:1px solid var(--border);border-radius:20px;
  color:var(--text);font-size:.78rem;font-weight:500;padding:.33rem .8rem;
  white-space:normal;height:auto;line-height:1.3;}
[data-testid="stHorizontalBlock"] .stButton>button:hover{
  border-color:var(--blue);color:var(--blue-700);background:var(--blue-50);}
[data-testid="stChatInput"]{border:1px solid var(--border);border-radius:10px;
  background:var(--card);}
[data-testid="stExpander"]{border:1px solid var(--border);border-radius:9px;
  background:var(--card);}
[data-testid="stExpander"] summary{font-size:.8rem;color:var(--blue-700);font-weight:500;}

@media (max-width:1000px){
  .tiles,.qa,.dgrid{grid-template-columns:repeat(2,1fr);}
  .block-container{padding-left:1rem;padding-right:1rem;}
  .skyline{display:none;}
}
@media (max-width:640px){.tiles,.qa,.dgrid{grid-template-columns:1fr;}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important;}}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

NAV = [("Home", "\U0001F3E0"), ("Knowledge Base", "\U0001F4D6"),
       ("Plant Analytics", "\U0001F4CA"), ("Maintenance", "\U0001F527"),
       ("Reports", "\U0001F4C4"), ("Settings", "⚙️")]

SUBTITLE = {
    "Home": "Overview and AI assistant",
    "Knowledge Base": "SOPs, manuals and work instructions",
    "Plant Analytics": "Downtime and yield from the plant database",
    "Maintenance": "Alarms and what they mean",
    "Reports": "Evaluation and answer quality",
    "Settings": "Account and data sources",
}


@st.cache_data(ttl=30, show_spinner=False)
def get_users():
    return httpx.get(f"{API}/v1/users", timeout=10).json()


@st.cache_data(ttl=30, show_spinner=False)
def get_scope(uid: str):
    try:
        return httpx.get(f"{API}/v1/scope", params={"user_id": uid}, timeout=10).json()
    except Exception:
        return {}


@st.cache_data(ttl=30, show_spinner=False)
def get_docs(uid: str):
    try:
        return httpx.get(f"{API}/v1/documents", params={"user_id": uid},
                         timeout=10).json()
    except Exception:
        return []


@st.cache_data(ttl=120, show_spinner=False)
def ask_api(uid: str, q: str, history: tuple = ()):
    return httpx.post(f"{API}/v1/ask", json={
        "user_id": uid, "question": q,
        "history": [{"role": r, "content": c} for r, c in history],
    }, timeout=90).json()


def initials(name: str) -> str:
    bits = [b for b in name.split() if b]
    return (bits[0][0] + (bits[-1][0] if len(bits) > 1 else "")).upper()


def sup_markers(text: str) -> str:
    out = E(text)
    for n in range(1, 10):
        out = out.replace(f"[{n}]", f"<sup>[{n}]</sup>")
    return out


# --------------------------------------------------------------- shell ---
try:
    users = get_users()
except Exception:
    users = []

if not users:
    st.markdown(
        "<div class='card'><div class='tags'><span class='tag warn'>Service "
        "unavailable</span></div><div class='atext'>No connection to the IronAsk "
        "service. Start it with <code>uvicorn app:app --port 8080</code>, then "
        "reload this page.</div></div>", unsafe_allow_html=True)
    st.stop()

order = {"u_sup_l1": 0, "u_sup_l3": 1, "u_qe": 2, "u_head": 3}
users = sorted(users, key=lambda u: (order.get(u["user_id"], 9), u["name"]))
page = st.session_state.setdefault("page", "Home")

with st.sidebar:
    st.markdown(
        "<div class='brand'><div class='logo'><span></span></div>"
        "<div><div class='bt'>Ironvale</div>"
        "<div class='bs'>Shop-Floor Assistant</div></div></div>",
        unsafe_allow_html=True)

    for label, icon in NAV:
        if st.button(f"{icon}  {label}", key=f"nav_{label}",
                     type="primary" if page == label else "secondary"):
            st.session_state["page"] = label
            st.rerun()

    st.markdown("<div class='navlabel'>Signed in as</div>", unsafe_allow_html=True)
    names = {f"{u['name']} - {u['role'].replace('_',' ')}": u for u in users}
    picked = st.selectbox("Signed in as", list(names), label_visibility="collapsed")
    user = names[picked]
    scope = get_scope(user["user_id"])

    st.markdown(
        f"<div class='sidecard'><div class='whorow'>"
        f"<div class='avatar'>{E(initials(user['name']))}</div><div>"
        f"<div class='whoname'>{E(user['name'])}</div>"
        f"<div class='whorole'>{E(user['role'].replace('_',' ').title())} "
        f"· {E(user['scope'])}</div></div></div></div>",
        unsafe_allow_html=True)

    allowed = scope.get("can_open") or []
    # Only generic, non-disclosing categories are shown as unavailable. A price
    # list is never named to anyone who cannot open it.
    restricted = (["Other lines' numbers", "Quality deviation reports"]
                  if user["role"] == "line_supervisor" else [])
    st.markdown(
        "<div class='sidecard'><div class='acc-h'>✓ Your access</div>"
        "<ul class='acc'>"
        + "".join(f"<li>{E(a)}</li>" for a in allowed)
        + "".join(f"<li class='off'>{E(r)}</li>" for r in restricted)
        + "</ul></div>", unsafe_allow_html=True)
    st.markdown("<div class='sidefoot'>Hosur plant · Lines 1–3</div>",
                unsafe_allow_html=True)

if st.session_state.get("_uid") != user["user_id"]:
    st.session_state["_uid"] = user["user_id"]
    st.session_state["msgs"] = []
msgs = st.session_state.setdefault("msgs", [])

st.markdown(
    f"<div class='topbar'><div class='crumb'><div class='c1'>{E(page)}</div>"
    f"<div class='c2'>{E(SUBTITLE[page])}</div></div><div class='sp'></div>"
    f"<span class='pill'>\U0001F5D3 Plant data <b>Aug–Oct 2026</b></span>"
    f"<span class='pill'>\U0001F512 <b>{E(user['scope'])}</b></span>"
    f"<span class='pill'><b>{E(initials(user['name']))}</b></span></div>",
    unsafe_allow_html=True)


def render_sources(cits: list[dict]) -> str:
    rows = []
    for c in cits:
        bits = [f"<span class='n'>[{c['n']}]</span> <b>{E(c['doc_id'])}</b>",
                E(c["title"])]
        if c.get("section"):
            bits.append(E(str(c["section"])))
        if c.get("page") is not None:
            bits.append(f"<b>Page {c['page']}</b>")
        if c.get("source") == "scanned":
            bits.append("Scanned manual")
        if c.get("version"):
            bits.append(f"Version {E(str(c['version']))}")
        rows.append(" · ".join(bits))
    return f"<div class='cite'>{'<br>'.join(rows)}</div>"


def render_answer(d: dict) -> None:
    status = d.get("status", "error")
    route = {"docs": "Procedures", "data": "Plant numbers",
             "graph": "Connections"}.get(d.get("route"), "Assistant")
    tag = {"answered": "<span class='tag ok'>✓ Verified from sources</span>",
           "not_found": "<span class='tag warn'>\U0001F50D Not found</span>",
           "out_of_scope": "<span class='tag'>Outside scope</span>",
           "error": "<span class='tag warn'>Error</span>"}.get(
               status, "<span class='tag'>Assistant</span>")
    head = f"<div class='tags'><span class='tag'>{E(route)}</span>{tag}</div>"

    rq = d.get("rewritten_query")
    und = ""
    if rq and rq.strip().lower() != (d.get("question") or "").strip().lower():
        und = f"<div class='understood'>Understood as: <b>{E(rq)}</b></div>"

    if status in ("not_found", "out_of_scope"):
        hints = ("<li>Check the alarm code, part number or line in your question.</li>"
                 "<li>Some documents and lines are open only to other roles. Ask "
                 "your quality engineer or plant head if you need them.</li>"
                 if status == "not_found" else
                 "<li>IronAsk covers procedures, plant numbers and supplier "
                 "connections for this plant.</li>")
        st.markdown(
            f"<div class='card'>{head}{und}<div class='deny'>"
            f"<div class='dh'>\U0001F512 {E(d.get('answer',''))}</div>"
            f"<ul>{hints}</ul></div></div>", unsafe_allow_html=True)
        return

    body = (f"<div class='card'>{head}{und}"
            f"<div class='atext'>{sup_markers(d.get('answer',''))}</div>")
    if d.get("citations"):
        body += render_sources(d["citations"])
    st.markdown(body + "</div>", unsafe_allow_html=True)

    for c in d.get("citations") or []:
        if c.get("snippet"):
            with st.expander(f"Preview {c['doc_id']}"):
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
        with st.expander("Show the SQL that produced this"):
            st.code(sql["query"], language="sql")

    g = d.get("graph")
    if g and g.get("paths"):
        for path in g["paths"][:8]:
            parts = []
            for it in path:
                if ":" in it:
                    lab, nm = it.split(":", 1)
                    parts.append(f"<div class='cn'><span class='l'>{E(lab)}</span>"
                                 f"<span class='v'>{E(nm)}</span></div>")
                else:
                    parts.append(f"<span class='cr'>"
                                 f"{E(it.replace('_',' ').lower())} →</span>")
            st.markdown(f"<div class='chain'>{''.join(parts)}</div>",
                        unsafe_allow_html=True)


def run_question(q: str) -> None:
    hist = tuple((m["role"], m["text"]) for m in msgs)[-6:]
    msgs.append({"role": "user", "text": q})
    try:
        d = ask_api(user["user_id"], q, hist)
    except Exception:
        d = {"status": "error", "answer": "Something went wrong. Try again.",
             "question": q, "citations": [], "pipeline": {}}
    msgs.append({"role": "assistant", "text": d.get("answer", ""), "payload": d})


# =========================================================== HOME ========
if page == "Home":
    hour = datetime.datetime.now().hour
    greet = ("Good morning" if hour < 12 else
             "Good afternoon" if hour < 17 else "Good evening")
    first = user["name"].split()[0]
    skyline = (
        "<svg class='skyline' width='200' height='80' viewBox='0 0 200 80' "
        "fill='none' stroke='#C7D7EC' stroke-width='1.6'>"
        "<path d='M2 78h196'/><path d='M12 78V50h24v28'/><path d='M42 78V36h20v42'/>"
        "<path d='M68 78V58h18v20'/><path d='M92 78V28h26v50'/>"
        "<path d='M124 78V48h16v30'/><path d='M146 78V60h14v18'/>"
        "<path d='M166 78V42h20v36'/><path d='M98 28v-8m8 8v-8'/>"
        "<circle cx='56' cy='28' r='4'/></svg>")

    st.markdown(
        f"<div class='hero'>{skyline}<h1>{greet}, <em>{E(first)}.</em></h1>"
        f"<p>Your AI shop-floor assistant. Ask about procedures, alarms, plant "
        f"numbers and suppliers. Every answer cites the document, page and "
        f"version it came from.</p></div>", unsafe_allow_html=True)
    st.markdown(
        f"<div class='notice'>\U0001F512 Answering as {E(user['name'])} · "
        f"{E(user['role'].replace('_',' ').title())} · {E(user['scope'])}. "
        f"Restricted information is never shown.</div>", unsafe_allow_html=True)

    if not msgs:
        bd = "—"
        try:
            ln = user["scope"] if user["role"] == "line_supervisor" else "Line 1"
            r = ask_api(user["user_id"],
                        f"Breakdown downtime by machine on {ln} in October 2026")
            if r.get("sql") and r["sql"].get("rows"):
                bd = f"{sum(float(x[1]) for x in r['sql']['rows'])/60:.1f} h"
        except Exception:
            pass

        st.markdown(
            "<div class='tiles'>"
            f"<div class='tile'><div class='ti'>\U0001F4D6</div>"
            f"<div class='tv'>{scope.get('documents',0)}</div>"
            f"<div class='tl'>Documents you can open</div></div>"
            f"<div class='tile'><div class='ti'>⚙️</div>"
            f"<div class='tv'>{scope.get('machines',0)}</div>"
            f"<div class='tl'>Machines in your scope</div></div>"
            f"<div class='tile'><div class='ti'>⏱</div>"
            f"<div class='tv'>{bd}</div>"
            f"<div class='tl'>Breakdown time, Oct 2026</div></div>"
            f"<div class='tile'><div class='ti'>\U0001F5D3</div>"
            f"<div class='tv' style='font-size:1.05rem'>Aug–Oct 2026</div>"
            f"<div class='tl'>Plant data period</div></div></div>",
            unsafe_allow_html=True)

        st.markdown("<div class='sect'>⚡ Quick actions</div>",
                    unsafe_allow_html=True)
        st.markdown(
            "<div class='qa'>"
            "<div class='qc'><div class='qi'>\U0001F4D6</div>"
            "<div class='qt'>Procedures</div>"
            "<div class='qd'>Get SOPs and manual instructions</div>"
            "<div class='qg'>›</div></div>"
            "<div class='qc'><div class='qi'>\U0001F4CA</div>"
            "<div class='qt'>Plant Numbers</div>"
            "<div class='qd'>View downtime, yield and charts</div>"
            "<div class='qg'>›</div></div>"
            "<div class='qc'><div class='qi'>\U0001F527</div>"
            "<div class='qt'>Breakdowns</div>"
            "<div class='qd'>See top machine breakdowns and alarms</div>"
            "<div class='qg'>›</div></div>"
            "<div class='qc'><div class='qi'>\U0001F4C4</div>"
            "<div class='qt'>Reports</div>"
            "<div class='qd'>Check how accurately it answers</div>"
            "<div class='qg'>›</div></div></div>", unsafe_allow_html=True)

        st.markdown(f"<div class='sect'>\U0001F4A1 Suggested questions for "
                    f"{E(first)}</div>", unsafe_allow_html=True)
        ln = user["scope"] if user["role"] == "line_supervisor" else "Line 1"
        sugg = ["What does alarm E-417 mean on the DMC 850?",
                "What is the changeover target on Line 1?",
                "What torque for M8 flange bolts?",
                f"Breakdown downtime by machine on {ln} in October 2026"]
        for col, q in zip(st.columns(len(sugg)), sugg):
            if col.button(q, key=f"sug_{abs(hash(q)) % 10**6}"):
                run_question(q)
                st.rerun()

    for m in msgs:
        if m["role"] == "user":
            st.markdown(f"<div class='ask'><div class='b'>{E(m['text'])}</div></div>",
                        unsafe_allow_html=True)
        else:
            render_answer(m["payload"])

    q = st.chat_input('Ask a question, e.g. "What does alarm E-417 mean?"')
    if q:
        run_question(q)
        st.rerun()

# ================================================== KNOWLEDGE BASE =======
elif page == "Knowledge Base":
    docs = get_docs(user["user_id"])
    st.markdown(
        f"<div class='card'><div class='atext' style='font-size:.88rem'>"
        f"Showing <b>{len(docs)}</b> documents open to "
        f"{E(user['role'].replace('_',' '))}. Documents open only to other roles "
        f"are not listed.</div></div>", unsafe_allow_html=True)
    term = st.text_input("Search", label_visibility="collapsed",
                         placeholder="Search by title or document number")
    shown = [d for d in docs
             if not term or term.lower() in (d["doc_id"] + " " + d["title"]).lower()]
    cards = []
    for d in shown:
        pg = (f"<span class='pagepill'>p.{min(d['pages'])}–{max(d['pages'])}"
              f"</span>" if d.get("pages") else "")
        scan = " · Scanned" if d["source"] == "scanned" else ""
        sup = (" · <span style='color:#B45309'>Superseded</span>"
               if d["superseded"] else "")
        cards.append(
            f"<div class='doc'><div class='dd'><span>{E(d['doc_id'])}</span>{pg}</div>"
            f"<div class='dt'>{E(d['title'])}</div>"
            f"<div class='dv'>Version {E(str(d['version'] or '-'))} · "
            f"Effective {E(str(d['effective_date'] or '-'))}{scan}{sup}</div></div>")
    st.markdown(f"<div class='dgrid'>{''.join(cards)}</div>", unsafe_allow_html=True)

# ================================================== PLANT ANALYTICS ======
elif page == "Plant Analytics":
    ln = user["scope"] if user["role"] == "line_supervisor" else "Line 1"
    for title, q in [
        (f"Breakdown downtime by machine, {ln}, October 2026",
         f"Breakdown downtime by machine on {ln} in October 2026"),
        (f"All downtime by machine, {ln}, October 2026",
         f"Downtime by machine on {ln} in October 2026"),
    ]:
        st.markdown(f"<div class='sect'>{E(title)}</div>", unsafe_allow_html=True)
        try:
            d = ask_api(user["user_id"], q)
        except Exception:
            d = {"status": "error", "answer": "Something went wrong. Try again."}
        if d.get("sql") and d["sql"].get("rows"):
            df = pd.DataFrame(d["sql"]["rows"], columns=d["sql"]["columns"])
            ch = d["sql"].get("chart") or {}
            if ch.get("x"):
                st.bar_chart(df, x=ch["x"], y=ch["y"], color="#2563EB", height=250)
            st.dataframe(df, use_container_width=True, hide_index=True)
        else:
            render_answer(d)

# ===================================================== MAINTENANCE =======
elif page == "Maintenance":
    st.markdown("<div class='sect'>Alarms and what they mean</div>",
                unsafe_allow_html=True)
    for q in ["What does alarm E-417 mean on the DMC 850?",
              "What does alarm E-471 mean?"]:
        st.markdown(f"<div class='ask'><div class='b'>{E(q)}</div></div>",
                    unsafe_allow_html=True)
        try:
            render_answer(ask_api(user["user_id"], q))
        except Exception:
            st.markdown("<div class='card'><div class='atext'>Service "
                        "unavailable.</div></div>", unsafe_allow_html=True)

# ======================================================== REPORTS ========
elif page == "Reports":
    st.markdown(
        "<div class='tiles'>"
        "<div class='tile'><div class='tv'>51</div><div class='tl'>Automated checks "
        "on access, safety and answers</div></div>"
        "<div class='tile'><div class='tv'>3</div><div class='tl'>Question routes "
        "tested end to end</div></div>"
        "<div class='tile'><div class='tv'>0</div><div class='tl'>Access leaks in "
        "the latest run</div></div>"
        "<div class='tile'><div class='tv'>6</div><div class='tl'>App pages, on "
        "laptop and phone</div></div></div>", unsafe_allow_html=True)
    st.markdown(
        "<div class='card'><div class='atext' style='font-size:.9rem'>"
        "Run <code>python check.py</code> to reproduce. It drives the API "
        "in-process and asserts every answer, refusal and access rule, including "
        "that a restricted price never reaches a supervisor or a quality "
        "engineer.</div></div>", unsafe_allow_html=True)

# ======================================================== SETTINGS =======
else:
    st.markdown(
        f"<div class='card'><div class='sect'>Account</div>"
        f"<div class='atext' style='font-size:.9rem'>Signed in as "
        f"<b>{E(user['name'])}</b> · {E(user['role'].replace('_',' '))} · "
        f"{E(user['scope'])}.<br>Your role and line come from the plant's user "
        f"record. Anything a question claims about who you are is ignored."
        f"</div></div>", unsafe_allow_html=True)
    st.markdown(
        f"<div class='card'><div class='sect'>Data sources</div>"
        f"<div class='atext' style='font-size:.9rem'>"
        f"{scope.get('documents',0)} documents · "
        f"{scope.get('machines',0)} machines · plant data Aug–Oct 2026 "
        f"· API <code>{E(API)}</code></div></div>", unsafe_allow_html=True)
    if st.button("Clear conversation"):
        st.session_state["msgs"] = []
        st.rerun()
