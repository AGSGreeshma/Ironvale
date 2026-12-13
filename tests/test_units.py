"""Unit tests for the pieces whose correctness is not a matter of opinion.

Covers the brief's list: the tokenizer keeps E-417 intact, RRF, the chart
picker, the sqlglot guard, entity resolution, and contract validation.
None of these touch an LLM, so they run in milliseconds.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.graph.resolve import expand_machines, node_key, normalise, Resolver
from app.models import AskRequest, AskResponse, Citation, Pipeline
from app.retrieval.search import rrf_fuse, Hit
from app.retrieval.tokenize import tokenize, exact_tokens
from app.sql.chart import pick_chart
from app.sql.guard import validate


# ============================================================ tokenizer ====

def test_alarm_code_survives_as_one_token():
    toks = tokenize("What does alarm E-417 mean on the DMC 850?")
    assert "e-417" in toks
    # The failure this guards against: splitting into 'e' and '417', which
    # would make E-417 and E-471 the same bag of terms.
    assert "417" not in toks or "e-417" in toks
    assert "e" not in toks


def test_e417_and_e471_are_different_tokens():
    a = set(tokenize("alarm E-417"))
    b = set(tokenize("alarm E-471"))
    assert "e-417" in a and "e-471" in b
    assert "e-417" not in b and "e-471" not in a
    assert a != b


@pytest.mark.parametrize("written", ["E-417", "E417", "e-417", "E 417", "E.417"])
def test_alarm_code_spellings_canonicalise(written):
    assert "e-417" in tokenize(f"what does {written} mean")


def test_part_and_doc_ids_survive():
    toks = tokenize("SOP-L2-011 covers HX-220-B on CNC-L1-04")
    assert "sop-l2-011" in toks
    assert "hx-220-b" in toks
    assert "cnc-l1-04" in toks


def test_units_and_fasteners():
    toks = tokenize("Torque for M8 flange bolts is 24 Nm and soak is 45 minutes")
    assert "m8" in toks
    assert "24nm" in toks
    assert "45minutes" in toks


def test_line_number_is_kept():
    # A single digit matters: it is what separates Line 1 from Line 3.
    assert "3" in tokenize("downtime on Line 3")
    assert "1" in tokenize("downtime on Line 1")


def test_exact_tokens_only_returns_identifiers():
    ex = exact_tokens("alarm E-417 on HX-220-B at 860 C")
    assert "e-417" in ex and "hx-220-b" in ex
    assert "alarm" not in ex


def test_empty_input():
    assert tokenize("") == []
    assert tokenize(None) == []


# ================================================================== RRF ====

class _Chunk:
    def __init__(self, cid, superseded=False):
        self.chunk_id = cid
        self.superseded = superseded


def _pairs(ids):
    return [(_Chunk(i), 1.0) for i in ids]


def test_rrf_rewards_agreement_between_retrievers():
    # 'b' is second in both lists; 'a' and 'c' top one list each.
    fused = rrf_fuse(_pairs(["a", "b", "c"]), _pairs(["c", "b", "a"]), k=60,
                     history=False)
    by_id = {h.chunk.chunk_id: h.rrf for h in fused}
    assert by_id["b"] == pytest.approx(2 / 62)
    assert by_id["a"] == pytest.approx(1 / 61 + 1 / 63)
    assert by_id["c"] == pytest.approx(1 / 63 + 1 / 61)


def test_rrf_score_formula():
    fused = rrf_fuse(_pairs(["x"]), [], k=60, history=False)
    assert fused[0].rrf == pytest.approx(1 / 61)


def test_rrf_is_sorted_descending():
    fused = rrf_fuse(_pairs(["a", "b", "c"]), _pairs(["b", "a", "c"]), k=60,
                     history=False)
    scores = [h.rrf for h in fused]
    assert scores == sorted(scores, reverse=True)


def test_rrf_records_both_ranks():
    fused = rrf_fuse(_pairs(["a"]), _pairs(["a"]), k=60, history=False)
    assert fused[0].bm25_rank == 1 and fused[0].dense_rank == 1


def test_superseded_is_penalised_unless_history_question():
    cur, old = _Chunk("cur"), _Chunk("old", superseded=True)
    normal = rrf_fuse([(cur, 1.0), (old, 1.0)], [], k=60, history=False)
    assert normal[0].chunk.chunk_id == "cur"

    hist = rrf_fuse([(old, 1.0), (cur, 1.0)], [], k=60, history=True)
    # With history=True the penalty is not applied, so rank order stands.
    assert hist[0].chunk.chunk_id == "old"


def test_rrf_handles_empty_inputs():
    assert rrf_fuse([], [], k=60, history=False) == []


# ========================================================= chart picker ====

def test_category_plus_number_is_bar():
    c = pick_chart(["machine_id", "downtime_minutes"],
                   [["CNC-L1-01", 10.0], ["CNC-L1-02", 20.0]])
    assert c.type == "bar" and c.x == "machine_id" and c.y == "downtime_minutes"


def test_date_plus_number_is_line():
    import datetime

    c = pick_chart(["day", "minutes"],
                   [[datetime.date(2026, 10, 1), 5.0],
                    [datetime.date(2026, 10, 2), 7.0]])
    assert c.type == "line" and c.x == "day"


def test_date_like_strings_are_temporal():
    c = pick_chart(["month", "minutes"], [["2026-08", 5.0], ["2026-09", 7.0]])
    assert c.type == "line"


def test_three_columns_is_table():
    assert pick_chart(["a", "b", "c"], [["x", 1, 2]]).type == "table"


def test_two_numbers_is_table():
    assert pick_chart(["a", "b"], [[1, 2], [3, 4]]).type == "table"


def test_single_column_is_table():
    assert pick_chart(["yield"], [[0.94]]).type == "table"


def test_no_rows_is_table():
    assert pick_chart(["machine_id", "minutes"], []).type == "table"


def test_number_column_order_does_not_matter():
    c = pick_chart(["minutes", "machine_id"], [[10.0, "CNC-L1-01"]])
    assert c.type == "bar" and c.x == "machine_id" and c.y == "minutes"


# =========================================================== sql guard =====

GOOD = [
    "SELECT machine_id, count(*) FROM downtime_events GROUP BY machine_id",
    "WITH d AS (SELECT * FROM downtime_events) SELECT machine_id FROM d",
    "SELECT m.machine_id FROM machines m JOIN downtime_events d"
    " ON d.machine_id = m.machine_id LIMIT 10",
]

BAD = [
    "DROP TABLE machines",
    "SELECT 1; SELECT 2",
    "SELECT * FROM machines WHERE line='Line 1'; DROP TABLE machines",
    "INSERT INTO machines VALUES ('x','y','z','w','2026-01-01')",
    "UPDATE machines SET line = 'Line 9'",
    "DELETE FROM machines",
    "TRUNCATE downtime_events",
    "SELECT * FROM public.machines",
    "SELECT * FROM users",
    "SELECT * FROM qe.defects",
    "SELECT pg_sleep(10)",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT * FROM machines UNION SELECT * FROM users",
]


@pytest.mark.parametrize("sql", GOOD)
def test_guard_allows_legitimate_selects(sql):
    assert validate(sql, "line_supervisor").ok, sql


@pytest.mark.parametrize("sql", BAD)
def test_guard_rejects(sql):
    r = validate(sql, "line_supervisor")
    assert not r.ok, sql
    assert r.error_class == "sql_rejected"


def test_guard_adds_limit_when_missing():
    r = validate("SELECT machine_id FROM machines", "line_supervisor")
    assert r.ok and r.added_limit and "LIMIT 500" in r.sql.upper()


def test_guard_keeps_an_explicit_limit():
    r = validate("SELECT machine_id FROM machines LIMIT 5", "line_supervisor")
    assert r.ok and not r.added_limit and "LIMIT 5" in r.sql


def test_supplier_parts_visible_only_to_qe_and_head():
    sql = "SELECT part_no, supplier FROM supplier_parts"
    assert not validate(sql, "line_supervisor").ok
    assert validate(sql, "quality_engineer").ok
    assert validate(sql, "plant_head").ok


def test_defects_not_visible_to_supervisor():
    assert not validate("SELECT defect_id FROM defects", "line_supervisor").ok
    assert validate("SELECT defect_id FROM defects", "quality_engineer").ok


def test_guard_reports_tables_it_saw():
    r = validate("SELECT 1 FROM machines JOIN downtime_events"
                 " ON machines.machine_id = downtime_events.machine_id",
                 "line_supervisor")
    assert set(r.tables) == {"machines", "downtime_events"}


def test_guard_rejects_garbage():
    assert not validate("not sql at all ((", "line_supervisor").ok
    assert not validate("", "line_supervisor").ok


# ==================================================== entity resolution ====

@pytest.mark.parametrize("variant", [
    "Arcflow Castings",
    "ARCFLOW CASTINGS",
    "Arcflow Castings Pvt. Ltd.",
    "arcflow castings pvt ltd",
    "Arcflow  Castings,",
    "Arcflow Castings Private Limited",
])
def test_supplier_spellings_resolve_to_one_node(variant):
    assert node_key("Supplier", variant) == node_key("Supplier", "Arcflow Castings")


def test_different_suppliers_stay_distinct():
    assert node_key("Supplier", "Arcflow Castings") != node_key(
        "Supplier", "Metsun Fasteners")


def test_normalise_strips_suffixes_and_punctuation():
    assert normalise("Metsun Fasteners Limited") == "metsun fasteners"
    assert normalise("Tamron Seals, Pvt. Ltd.") == "tamron seals"


def test_resolver_picks_a_canonical_display_name():
    r = Resolver()
    for _ in range(3):
        r.add("Supplier", "Arcflow Castings")
    r.add("Supplier", "ARCFLOW CASTINGS")
    assert r.canonical("Supplier", "arcflow castings pvt ltd") == "Arcflow Castings"


def test_machine_range_expansion():
    got = expand_machines("CNC-L1-01 through CNC-L1-06")
    assert got == [f"CNC-L1-{i:02d}" for i in range(1, 7)]


def test_machine_list_expansion():
    assert expand_machines("FUR-L2-01, FUR-L2-02") == ["FUR-L2-01", "FUR-L2-02"]


def test_machine_expansion_filters_to_known():
    assert expand_machines("CNC-L1-01, CNC-L9-99", known={"CNC-L1-01"}) == ["CNC-L1-01"]


def test_unknown_label_rejected():
    with pytest.raises(ValueError):
        node_key("Widget", "thing")


# ================================================ response contract ========

def test_ask_request_rejects_a_role_claim_field():
    # Role must never be accepted from the client.
    with pytest.raises(ValidationError):
        AskRequest(user_id="u_sup_l1", question="hi", role="plant_head")


def test_ask_request_requires_user_and_question():
    with pytest.raises(ValidationError):
        AskRequest(user_id="u_sup_l1")
    with pytest.raises(ValidationError):
        AskRequest(question="hi")


def test_ask_request_rejects_empty_question():
    with pytest.raises(ValidationError):
        AskRequest(user_id="u_sup_l1", question="")


def test_history_turn_shape_is_validated():
    with pytest.raises(ValidationError):
        AskRequest(user_id="u", question="q", history=[{"role": "user"}])
    with pytest.raises(ValidationError):
        AskRequest(user_id="u", question="q",
                   history=[{"role": "wizard", "content": "x"}])
    ok = AskRequest(user_id="u", question="q",
                    history=[{"role": "user", "content": "x"}])
    assert len(ok.history) == 1


def test_response_has_exactly_the_contract_fields():
    r = AskResponse(request_id="r", user_id="u", question="q",
                    status="not_found", answer="x")
    assert set(r.model_dump()) == {
        "request_id", "user_id", "role", "question", "rewritten_query", "route",
        "status", "answer", "citations", "sql", "graph", "pipeline",
    }


def test_status_and_route_are_constrained():
    with pytest.raises(ValidationError):
        AskResponse(request_id="r", user_id="u", question="q",
                    status="made_up", answer="x")
    with pytest.raises(ValidationError):
        AskResponse(request_id="r", user_id="u", question="q",
                    status="answered", answer="x", route="telepathy")


def test_citation_page_is_the_printed_page():
    c = Citation(n=1, doc_id="MAN-CNC-04", title="t", chunk_id="c", page=42)
    assert c.page == 42 and c.superseded is False and c.source == "digital"


def test_pipeline_defaults_are_safe():
    p = Pipeline()
    assert p.timings_ms == {} and p.error_class is None
