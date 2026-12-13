"""The graph route: question -> template + params -> paths -> plain words.

The model's only job here is to choose one of two templates and fill its
parameters. It never writes Cypher, and a reply naming anything other than
`supplier_exposure` or `deviation_trail` is discarded. A deterministic parser
runs as a fallback whenever the model is unavailable or returns something
unusable, so the route still works with no LLM at all.

The prose answer is assembled from the returned paths by code, not written by
the model. Graph rows name machines, parts and suppliers rather than people, but
building the sentence from a template keeps the guarantee structural rather than
incidental, and keeps the answer consistent with `graph.paths`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.config import settings
from app.db import admin_conn
from app.graph.templates import GraphAnswer, TEMPLATES, run_template
from app.llm import extract_json, generate
from app.models import Citation

PROMPT_VERSION = "graph-route-v1.3.0"

MAX_PATHS_RETURNED = 50

SYSTEM = """You choose which of two graph queries answers a question about the \
Ironvale plant, and fill in its parameters. Reply with JSON only.

Templates:
1. "supplier_exposure" - what is affected if a supplier is put on hold, or which
   machines and procedures depend on a supplier.
   params: {"supplier": "<supplier name as written in the question>"}
2. "deviation_trail" - which suppliers are behind quality deviations on a line
   in a period.
   params: {"line": "Line 1" | "Line 2" | "Line 3" | null,
            "period": "2026" | "September 2026" | null}

Rules:
- Choose exactly one template.
- Copy the supplier name from the question. Do not invent one.
- Lines are written "Line 1", "Line 2", "Line 3". Use null if no line is named.
- Reply with exactly: {"template": "...", "params": {...}}"""

SUPPLIERS = ["Arcflow Castings", "Metsun Fasteners", "Tamron Seals",
             "Shakti Forgings", "Velkon Bearings"]

_EXPOSURE = re.compile(
    r"\b(on hold|put on hold|suspend\w*|affected|affect|exposure|depends? on|"
    r"stop(?:ped)? supplying|drop\w* (?:a )?supplier)\b", re.I)
_LINE = re.compile(r"\bline\s*([123])\b", re.I)
_MACHINE = re.compile(r"\b(CNC-L1|FUR-L2|PRS-L3|LKT-L3)-\d{2}\b", re.I)


@dataclass
class GraphRouteResult:
    status: str                       # answered | not_found | error
    answer: str
    graph: GraphAnswer | None = None
    citations: list[Citation] = field(default_factory=list)
    error_class: str | None = None
    model: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_inr: float = 0.0
    cached: bool = False
    picked_by: str = "llm"            # llm | rules


# ----------------------------------------------------------- template pick --

def pick_by_rules(question: str) -> tuple[str, dict]:
    """Deterministic template choice. Also the fallback when the LLM fails."""
    named = next((s for s in SUPPLIERS
                  if s.split()[0].lower() in question.lower()), None)

    if named and _EXPOSURE.search(question):
        return "supplier_exposure", {"supplier": named}

    line = None
    m = _LINE.search(question)
    if m:
        line = f"Line {m.group(1)}"
    else:
        mm = _MACHINE.search(question)
        if mm:
            line = f"Line {mm.group(0).upper().split('-')[1][1]}"

    period = None
    ym = re.search(r"\b(20\d\d)\b", question)
    if ym:
        period = ym.group(1)
    elif re.search(r"\bthis year\b", question, re.I):
        period = str(settings.now_ist().year)
    elif re.search(r"\blast year\b", question, re.I):
        period = str(settings.now_ist().year - 1)

    if named and not _EXPOSURE.search(question) and not _LINE.search(question):
        return "supplier_exposure", {"supplier": named}

    return "deviation_trail", {"line": line, "period": period}


def pick_template(question: str) -> tuple[str, dict, dict]:
    """(template, params, llm_stats). Falls back to rules on any problem."""
    stats = {"model": None, "p": 0, "c": 0, "cost": 0.0, "cached": False,
             "picked_by": "llm"}
    try:
        res = generate(
            prompt=f"Question: {question}\n\nJSON:",
            system=SYSTEM, model=settings.understand_model,
            json_mode=True, max_tokens=200,
        )
    except Exception:
        stats["picked_by"] = "rules"
        t, p = pick_by_rules(question)
        return t, p, stats

    stats.update(model=res.model, p=res.prompt_tokens, c=res.completion_tokens,
                 cost=res.cost_inr, cached=res.cached)

    data = extract_json(res.text) or {}
    name = str(data.get("template", "")).strip()
    params = data.get("params") or {}

    if name not in TEMPLATES or not isinstance(params, dict):
        stats["picked_by"] = "rules"
        t, p = pick_by_rules(question)
        return t, p, stats

    # Validate the parameters the model filled in rather than trusting them.
    if name == "supplier_exposure":
        sup = str(params.get("supplier", "")).strip()
        match = next((s for s in SUPPLIERS
                      if s.split()[0].lower() in sup.lower()), None) if sup else None
        if not match:
            match = next((s for s in SUPPLIERS
                          if s.split()[0].lower() in question.lower()), None)
        if not match:
            stats["picked_by"] = "rules"
            t, p = pick_by_rules(question)
            return t, p, stats
        return name, {"supplier": match}, stats

    line = params.get("line")
    if line is not None:
        lm = _LINE.search(str(line))
        line = f"Line {lm.group(1)}" if lm else None
    period = params.get("period")
    period = str(period) if period not in (None, "", "null") else None
    return name, {"line": line, "period": period}, stats


# ----------------------------------------------------------------- answer ---

def _doc_titles(doc_ids: list[str]) -> dict[str, str]:
    if not doc_ids:
        return {}
    with admin_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT doc_id, title FROM documents WHERE doc_id = ANY(%s)", (doc_ids,)
        )
        return {r[0]: r[1] for r in cur.fetchall()}


def _citations(doc_ids: list[str]) -> list[Citation]:
    titles = _doc_titles(doc_ids)
    return [
        Citation(n=i, doc_id=d, title=titles.get(d, d), chunk_id=d, snippet="")
        for i, d in enumerate(sorted(doc_ids), start=1)
    ]


def _names(paths, idx: int, prefix: str) -> list[str]:
    out = set()
    for p in paths:
        if len(p) > idx and p[idx].startswith(prefix):
            out.add(p[idx].split(":", 1)[1])
    return sorted(out)


def _line_of(machine: str) -> str | None:
    m = re.match(r"^(?:CNC|FUR|PRS|LKT)-L(\d)-\d{2}$", machine)
    return f"Line {m.group(1)}" if m else None


def compose_answer(g: GraphAnswer, marks: str) -> str:
    """Plain-words summary, assembled from the paths by code."""
    if g.template == "supplier_exposure":
        parts = _names(g.paths, 2, "Part:")
        machines = _names(g.paths, 4, "Machine:")
        sops = _names(g.paths, 6, "SOP:")
        lines = sorted({ln for ln in (_line_of(m) for m in machines) if ln})

        s = (f"Putting {g.params.get('supplier')} on hold affects "
             f"{len(machines)} machine{'s' if len(machines) != 1 else ''}")
        if lines:
            s += f" across {len(lines)} line{'s' if len(lines) != 1 else ''} "
            s += f"({', '.join(lines)})"
        if parts:
            s += f", through part{'s' if len(parts) != 1 else ''} {', '.join(parts)}"
        s += f": {', '.join(machines)}."
        if sops:
            s += (f" The procedures covering them, which would need review, are "
                  f"{', '.join(sops)}.")
        return s + marks

    # deviation_trail
    by_supplier: dict[str, list[tuple[str, str, str]]] = {}
    for p in g.paths:
        dev = p[0].split(":", 1)[1]
        mach = p[2].split(":", 1)[1]
        part = p[4].split(":", 1)[1]
        sup = p[6].split(":", 1)[1]
        by_supplier.setdefault(sup, []).append((dev, mach, part))

    where = g.params.get("line") or "the plant"
    period = g.params.get("period")
    scope = f" in {period}" if period and period != "all" else ""

    bits = []
    for sup in sorted(by_supplier):
        rows = by_supplier[sup]
        devs = ", ".join(sorted({d for d, _, _ in rows}))
        machines = ", ".join(sorted({m for _, m, _ in rows}))
        parts = ", ".join(sorted({p for _, _, p in rows}))
        bits.append(f"{sup} ({devs}, {parts} on {machines})")

    return (f"{len(by_supplier)} supplier"
            f"{'s are' if len(by_supplier) != 1 else ' is'} behind deviations on "
            f"{where}{scope}: {'; '.join(bits)}.{marks}")


def answer_graph(question: str, role: str) -> GraphRouteResult:
    name, params, stats = pick_template(question)

    try:
        g = run_template(name, params, role)
    except Exception as exc:
        return GraphRouteResult(
            status="error", answer=settings.MSG_ERROR,
            error_class="graph_query_failed", model=stats["model"],
            prompt_tokens=stats["p"], completion_tokens=stats["c"],
            cost_inr=stats["cost"], cached=stats["cached"],
            picked_by=stats["picked_by"],
        )

    if not g.paths:
        # No reachable path, whether because nothing matches or because every
        # path was dropped by the access filter. Both report the same message.
        return GraphRouteResult(
            status="not_found", answer=settings.MSG_NOT_FOUND, graph=g,
            model=stats["model"], prompt_tokens=stats["p"],
            completion_tokens=stats["c"], cost_inr=stats["cost"],
            cached=stats["cached"], picked_by=stats["picked_by"],
        )

    cits = _citations(g.source_doc_ids)
    marks = "".join(f" [{c.n}]" for c in cits)
    answer = compose_answer(g, marks)

    total = len(g.paths)
    g.paths = g.paths[:MAX_PATHS_RETURNED]

    return GraphRouteResult(
        status="answered", answer=answer, graph=g, citations=cits,
        model=stats["model"], prompt_tokens=stats["p"],
        completion_tokens=stats["c"], cost_inr=stats["cost"],
        cached=stats["cached"], picked_by=stats["picked_by"],
    )
