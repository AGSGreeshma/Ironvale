"""The only two graph queries that exist.

The model never writes Cypher. It picks one of these templates and fills its
parameters; everything else is fixed here. That is what makes the graph route
safe to expose: there is no query surface to inject into.

Access is enforced *inside* the Cypher, not afterwards. Every node and edge
carries `source_doc_ids`, and a path is only returned when the caller could
open every document backing every hop:

    ALL(d IN r.source_doc_ids WHERE d IN $allowed)

An empty `source_doc_ids` means the fact came from the database rather than a
document (a machine runs a part; a part has a supplier), so it is readable by
anyone who can reach the route at all. The consequence that matters: a line
supervisor asking which suppliers sit behind Line 1 deviations gets nothing,
because every FOUND_ON edge is sourced from a QDR they cannot open - and
"nothing" is reported with the same not_found message as a question with no
answer.

Falls back to the Postgres mirror (graph_nodes / graph_edges) when Neo4j is
unreachable, applying the identical filter, so the route degrades rather than
failing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.config import settings
from app.db import admin_conn
from app.retrieval.store import doc_access_map

TEMPLATES = ("supplier_exposure", "deviation_trail")

# Relationship names come from the schema and are used verbatim in paths.
REL_NAMES = ("RUNS", "SUPPLIED_BY", "FOUND_ON", "INVOLVES", "COVERS")


@dataclass
class GraphAnswer:
    template: str
    params: dict
    paths: list[list[str]] = field(default_factory=list)
    nodes: list[dict] = field(default_factory=list)
    edges: list[dict] = field(default_factory=list)
    source_doc_ids: list[str] = field(default_factory=list)
    backend: str = "neo4j"

    @property
    def path_count(self) -> int:
        return len(self.paths)


def allowed_docs_for(role: str) -> list[str]:
    """Every document id this role may open."""
    return sorted(d for d, roles in doc_access_map().items() if role in roles)


# ---------------------------------------------------------------- Cypher ---

CYPHER_SUPPLIER_EXPOSURE = """
MATCH (s:Supplier)<-[r1:SUPPLIED_BY]-(p:Part)<-[r2:RUNS]-(m:Machine)
WHERE toLower(s.name) CONTAINS toLower($supplier)
  AND ALL(d IN r1.source_doc_ids WHERE d IN $allowed)
  AND ALL(d IN r2.source_doc_ids WHERE d IN $allowed)
  AND ALL(d IN s.source_doc_ids  WHERE d IN $allowed)
  AND ALL(d IN p.source_doc_ids  WHERE d IN $allowed)
  AND ALL(d IN m.source_doc_ids  WHERE d IN $allowed)
OPTIONAL MATCH (sop:SOP)-[r3:COVERS]->(m)
WHERE ALL(d IN r3.source_doc_ids WHERE d IN $allowed)
  AND ALL(d IN sop.source_doc_ids WHERE d IN $allowed)
RETURN s.name AS supplier, p.name AS part, m.name AS machine,
       m.line AS line, sop.name AS sop,
       r1.source_doc_ids + r2.source_doc_ids +
       coalesce(r3.source_doc_ids, []) AS srcs
ORDER BY machine, sop
"""

CYPHER_DEVIATION_TRAIL = """
MATCH (dev:Deviation)-[r1:FOUND_ON]->(m:Machine)
WHERE ($line IS NULL OR m.line = $line)
  AND ($since IS NULL OR dev.date >= $since)
  AND ($until IS NULL OR dev.date <= $until)
  AND ALL(d IN r1.source_doc_ids  WHERE d IN $allowed)
  AND ALL(d IN dev.source_doc_ids WHERE d IN $allowed)
  AND ALL(d IN m.source_doc_ids   WHERE d IN $allowed)
MATCH (dev)-[r2:INVOLVES]->(p:Part)-[r3:SUPPLIED_BY]->(s:Supplier)
WHERE ALL(d IN r2.source_doc_ids WHERE d IN $allowed)
  AND ALL(d IN r3.source_doc_ids WHERE d IN $allowed)
  AND ALL(d IN p.source_doc_ids  WHERE d IN $allowed)
  AND ALL(d IN s.source_doc_ids  WHERE d IN $allowed)
RETURN dev.name AS deviation, dev.date AS date, m.name AS machine,
       m.line AS line, p.name AS part, s.name AS supplier,
       r1.source_doc_ids + r2.source_doc_ids + r3.source_doc_ids AS srcs
ORDER BY date, deviation
"""


def _driver():
    from neo4j import GraphDatabase

    d = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    d.verify_connectivity()
    return d


def _run_cypher(query: str, params: dict) -> list[dict]:
    driver = _driver()
    try:
        with driver.session() as s:
            return [dict(r) for r in s.run(query, **params)]
    finally:
        driver.close()


# --------------------------------------------------- Postgres mirror path ---

def _mirror_edges(allowed: set[str]) -> list[dict]:
    """Edges from the Postgres mirror, already access-filtered."""
    with admin_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT e.src, e.rel, e.dst, e.source_doc_ids,"
            "       ns.label, ns.name, ns.props, ns.source_doc_ids,"
            "       nd.label, nd.name, nd.props, nd.source_doc_ids"
            " FROM graph_edges e"
            " JOIN graph_nodes ns ON ns.node_key = e.src"
            " JOIN graph_nodes nd ON nd.node_key = e.dst"
        )
        rows = cur.fetchall()

    out = []
    for (src, rel, dst, esrcs, sl, sn, sp, ssrcs, dl, dn, dp, dsrcs) in rows:
        if not set(esrcs or []) <= allowed:
            continue
        if not set(ssrcs or []) <= allowed or not set(dsrcs or []) <= allowed:
            continue
        out.append({
            "src": src, "rel": rel, "dst": dst, "srcs": list(esrcs or []),
            "src_label": sl, "src_name": sn, "src_props": sp or {},
            "dst_label": dl, "dst_name": dn, "dst_props": dp or {},
        })
    return out


def _mirror_supplier_exposure(supplier: str, allowed: set[str]) -> list[dict]:
    edges = _mirror_edges(allowed)
    by_rel: dict[str, list[dict]] = {}
    for e in edges:
        by_rel.setdefault(e["rel"], []).append(e)

    rows = []
    for e1 in by_rel.get("SUPPLIED_BY", []):
        if supplier.lower() not in e1["dst_name"].lower():
            continue
        part_key = e1["src"]
        for e2 in by_rel.get("RUNS", []):
            if e2["dst"] != part_key:
                continue
            machine_key = e2["src"]
            sops = [e3 for e3 in by_rel.get("COVERS", []) if e3["dst"] == machine_key]
            if not sops:
                rows.append({
                    "supplier": e1["dst_name"], "part": e1["src_name"],
                    "machine": e2["src_name"],
                    "line": (e2["src_props"] or {}).get("line"),
                    "sop": None, "srcs": e1["srcs"] + e2["srcs"],
                })
            for e3 in sops:
                rows.append({
                    "supplier": e1["dst_name"], "part": e1["src_name"],
                    "machine": e2["src_name"],
                    "line": (e2["src_props"] or {}).get("line"),
                    "sop": e3["src_name"],
                    "srcs": e1["srcs"] + e2["srcs"] + e3["srcs"],
                })
    return sorted(rows, key=lambda r: (r["machine"], r["sop"] or ""))


def _mirror_deviation_trail(line, since, until, allowed: set[str]) -> list[dict]:
    edges = _mirror_edges(allowed)
    by_rel: dict[str, list[dict]] = {}
    for e in edges:
        by_rel.setdefault(e["rel"], []).append(e)

    rows = []
    for e1 in by_rel.get("FOUND_ON", []):
        mprops = e1["dst_props"] or {}
        dprops = e1["src_props"] or {}
        if line and mprops.get("line") != line:
            continue
        date = dprops.get("date") or ""
        if since and date and date < since:
            continue
        if until and date and date > until:
            continue
        dev_key = e1["src"]
        for e2 in by_rel.get("INVOLVES", []):
            if e2["src"] != dev_key:
                continue
            for e3 in by_rel.get("SUPPLIED_BY", []):
                if e3["src"] != e2["dst"]:
                    continue
                rows.append({
                    "deviation": e1["src_name"], "date": date,
                    "machine": e1["dst_name"], "line": mprops.get("line"),
                    "part": e2["dst_name"], "supplier": e3["dst_name"],
                    "srcs": e1["srcs"] + e2["srcs"] + e3["srcs"],
                })
    return sorted(rows, key=lambda r: (r["date"], r["deviation"]))


# ------------------------------------------------------------- templates ---

def supplier_exposure(supplier: str, role: str) -> GraphAnswer:
    """Machines and SOPs affected if `supplier` is put on hold."""
    allowed = allowed_docs_for(role)
    params = {"supplier": supplier, "allowed": allowed}
    backend = "neo4j"
    try:
        rows = _run_cypher(CYPHER_SUPPLIER_EXPOSURE, params)
    except Exception:
        backend = "postgres_mirror"
        rows = _mirror_supplier_exposure(supplier, set(allowed))

    paths, srcs = [], set()
    machines, sops, parts = set(), set(), set()
    for r in rows:
        base = [f"Supplier:{r['supplier']}", "SUPPLIED_BY",
                f"Part:{r['part']}", "RUNS", f"Machine:{r['machine']}"]
        if r.get("sop"):
            base += ["COVERS", f"SOP:{r['sop']}"]
            sops.add(r["sop"])
        paths.append(base)
        machines.add(r["machine"])
        parts.add(r["part"])
        srcs.update(r.get("srcs") or [])

    return GraphAnswer(
        template="supplier_exposure",
        params={"supplier": supplier},
        paths=paths,
        nodes=[{"label": "Machine", "name": m} for m in sorted(machines)]
        + [{"label": "SOP", "name": s} for s in sorted(sops)]
        + [{"label": "Part", "name": p} for p in sorted(parts)],
        source_doc_ids=sorted(srcs),
        backend=backend,
    )


def deviation_trail(line: str | None, period: str | None, role: str) -> GraphAnswer:
    """Suppliers behind deviations on `line` during `period`."""
    since, until = parse_period(period)
    allowed = allowed_docs_for(role)
    params = {"line": line, "since": since, "until": until, "allowed": allowed}
    backend = "neo4j"
    try:
        rows = _run_cypher(CYPHER_DEVIATION_TRAIL, params)
    except Exception:
        backend = "postgres_mirror"
        rows = _mirror_deviation_trail(line, since, until, set(allowed))

    paths, srcs = [], set()
    suppliers, machines, devs = set(), set(), set()
    for r in rows:
        paths.append([
            f"Deviation:{r['deviation']}", "FOUND_ON", f"Machine:{r['machine']}",
            "INVOLVES", f"Part:{r['part']}", "SUPPLIED_BY",
            f"Supplier:{r['supplier']}",
        ])
        suppliers.add(r["supplier"])
        machines.add(r["machine"])
        devs.add(r["deviation"])
        srcs.update(r.get("srcs") or [])

    return GraphAnswer(
        template="deviation_trail",
        params={"line": line or "all lines", "period": period or "all"},
        paths=paths,
        nodes=[{"label": "Supplier", "name": s} for s in sorted(suppliers)]
        + [{"label": "Machine", "name": m} for m in sorted(machines)]
        + [{"label": "Deviation", "name": d} for d in sorted(devs)],
        source_doc_ids=sorted(srcs),
        backend=backend,
    )


# ----------------------------------------------------------------- period ---

_YEAR = re.compile(r"\b(20\d\d)\b")
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}


def parse_period(period: str | None) -> tuple[str | None, str | None]:
    """'2026' / 'September 2026' / '2026-08-01..2026-10-31' -> (since, until)."""
    if not period:
        return None, None
    p = period.strip().lower()
    if p in ("all", "any", "all time"):
        return None, None

    m = re.match(r"(\d{4}-\d{2}-\d{2})\s*(?:\.\.|to|-)\s*(\d{4}-\d{2}-\d{2})", p)
    if m:
        return m.group(1), m.group(2)

    year = _YEAR.search(p)
    y = int(year.group(1)) if year else settings.now_ist().year

    for name, num in _MONTHS.items():
        if name in p:
            last = [31, 29 if y % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30,
                    31, 30, 31][num - 1]
            return f"{y}-{num:02d}-01", f"{y}-{num:02d}-{last:02d}"

    if re.search(r"\b(q[1-4])\b", p):
        q = int(re.search(r"\bq([1-4])\b", p).group(1))
        start_m = (q - 1) * 3 + 1
        end_m = start_m + 2
        last = [31, 30, 31, 30, 31, 31, 30, 31, 30, 31, 30, 31][end_m - 1]
        return f"{y}-{start_m:02d}-01", f"{y}-{end_m:02d}-{last:02d}"

    return f"{y}-01-01", f"{y}-12-31"


def run_template(name: str, params: dict, role: str) -> GraphAnswer:
    if name == "supplier_exposure":
        return supplier_exposure(str(params.get("supplier", "")).strip(), role)
    if name == "deviation_trail":
        return deviation_trail(
            params.get("line") or None, params.get("period") or None, role
        )
    raise ValueError(f"unknown template {name!r}; allowed: {TEMPLATES}")
