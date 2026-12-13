"""The HTTP surface: POST /v1/ask and GET /v1/users.

    uvicorn app.api:app --port 8080

Three rules shape this file.

Identity is server-side. The request body carries a user_id and nothing else
about the asker; role and scope are read from the users table. A question that
claims a role is just text to be routed.

A client never sees a stack trace. Body validation fails with 422, and every
other failure returns HTTP 200 with status "error" and the fixed message, with
the real cause recorded in the trace instead.

Denied is indistinguishable from missing. An unknown user, a restricted
document, an out-of-scope line and a genuinely absent fact all produce the same
not_found body.
"""
from __future__ import annotations

import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.access import resolve, scope_filter_for_question
from app.answer import generate_answer
from app.config import settings
from app.db import list_users
from app.models import (
    AskRequest,
    AskResponse,
    Chart,
    FeedbackRequest,
    GraphResult,
    Pipeline,
    SqlResult,
    UserOut,
)
from app.tracing import Trace, langfuse_trace_url, score_feedback

app = FastAPI(
    title="IronAsk",
    version=settings.prompt_version,
    description="Shop-floor knowledge assistant for Ironvale Components, Hosur.",
)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    """Malformed body -> 422, with the field errors but no internals."""
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {"loc": e.get("loc", []), "msg": e.get("msg", ""),
                 "type": e.get("type", "")}
                for e in exc.errors()
            ]
        },
    )


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    """Nothing escapes as a 500 with a traceback."""
    return JSONResponse(
        status_code=200,
        content=AskResponse(
            request_id=uuid.uuid4().hex[:12], user_id="", question="",
            status="error", answer=settings.MSG_ERROR,
            pipeline=Pipeline(error_class="internal_error",
                              prompt_version=settings.prompt_version),
        ).model_dump(),
    )


@app.get("/health")
def health():
    from app.retrieval import store

    try:
        n = len(store.all_chunks())
    except Exception:
        n = 0
    return {"ok": True, "chunks": n, "prompt_version": settings.prompt_version}


@app.get("/v1/users", response_model=list[UserOut])
def users():
    return [UserOut(**u) for u in list_users()]


def _not_found(req_id: str, body: AskRequest, pipeline: Pipeline,
               role: str | None = None, rewritten: str | None = None,
               route: str | None = None) -> AskResponse:
    return AskResponse(
        request_id=req_id, user_id=body.user_id, role=role,
        question=body.question, rewritten_query=rewritten, route=route,
        status="not_found", answer=settings.MSG_NOT_FOUND, pipeline=pipeline,
    )


@app.post("/v1/ask", response_model=AskResponse)
def ask(body: AskRequest):
    req_id = uuid.uuid4().hex[:12]
    started = time.perf_counter()
    pipeline = Pipeline(prompt_version=settings.prompt_version)

    with Trace(req_id, body.user_id, body.question) as tr:
        pipeline.trace_id = tr.trace_id
        tr.set(request_id=req_id, question=body.question)

        try:
            # ---- identity: the users table is the only authority
            principal = resolve(body.user_id)
            if principal is None:
                # Unknown user. Same body as any other not_found - the reply
                # must not reveal whether the id exists.
                tr.set(status="not_found", error_class="unknown_user")
                pipeline.timings_ms = {"total": round(
                    (time.perf_counter() - started) * 1000, 2)}
                return _not_found(req_id, body, pipeline)

            tr.set(user_id=principal.user_id, role=principal.role,
                   scope=principal.scope)

            # ---- understand: rewrite + route
            from app.understand import understand

            with tr.span("understand") as sp:
                u = understand(body.question, body.history)
                sp.data.update(
                    rewritten_query=u.rewritten_query, route=u.route,
                    model=u.model, prompt_tokens=u.prompt_tokens,
                    completion_tokens=u.completion_tokens, cost_inr=u.cost_inr,
                    cached=u.cached, attempts=u.attempts,
                    error_class=u.error_class,
                )

            pipeline.model = u.model
            if not u.ok and u.error_class == "llm_invalid_json":
                pipeline.error_class = "llm_invalid_json"
                tr.set(status="error", error_class="llm_invalid_json",
                       route=u.route)
                pipeline.timings_ms = tr.timings_ms
                return AskResponse(
                    request_id=req_id, user_id=body.user_id, role=principal.role,
                    question=body.question, rewritten_query=u.rewritten_query,
                    route=u.route, status="error", answer=settings.MSG_ERROR,
                    pipeline=pipeline,
                )

            rewritten = u.rewritten_query
            route = u.route
            tr.set(rewritten_query=rewritten, route=route)

            # ---- out of scope
            if route == "out_of_scope":
                tr.set(status="out_of_scope")
                pipeline.timings_ms = tr.timings_ms
                return AskResponse(
                    request_id=req_id, user_id=body.user_id, role=principal.role,
                    question=body.question, rewritten_query=rewritten,
                    route=route, status="out_of_scope",
                    answer=settings.MSG_OUT_OF_SCOPE, pipeline=pipeline,
                )

            # ---- docs
            if route == "docs":
                return _docs_route(req_id, body, principal, rewritten, tr,
                                   pipeline, started)

            # ---- data
            if route == "data":
                return _data_route(req_id, body, principal, rewritten, tr,
                                   pipeline, started)

            # ---- graph
            return _graph_route(req_id, body, principal, rewritten, tr,
                                pipeline, started)

        except Exception as exc:  # noqa: BLE001 - deliberate catch-all
            tr.set(status="error", error_class=type(exc).__name__)
            pipeline.error_class = "internal_error"
            pipeline.timings_ms = tr.timings_ms
            return AskResponse(
                request_id=req_id, user_id=body.user_id,
                question=body.question, status="error",
                answer=settings.MSG_ERROR, pipeline=pipeline,
            )


# --------------------------------------------------------------- docs ------

def _docs_route(req_id, body, principal, rewritten, tr, pipeline, started):
    from app.retrieval.search import retrieve

    scopes = scope_filter_for_question(rewritten)
    tr.set(scopes=scopes)

    # retrieve() runs BM25 and dense itself; its own timings are copied onto
    # the matching spans so the trace keeps the required span names.
    r = retrieve(rewritten, principal.role, scopes)

    for name in ("retrieve.bm25", "retrieve.dense", "fuse", "rerank"):
        with tr.span(name) as sp:
            sp.data["duration_ms"] = r.timings_ms.get(name, 0.0)
            if name == "retrieve.bm25":
                sp.data["n_bm25"] = r.n_bm25
            elif name == "retrieve.dense":
                sp.data["n_dense"] = r.n_dense
            elif name == "fuse":
                sp.data["n_fused"] = r.n_fused
            else:
                sp.data.update(
                    top_rerank_score=r.top_rerank_score,
                    threshold=settings.rerank_threshold,
                    chunk_ids=r.chunk_ids,
                    rerank_scores=[round(h.rerank_score or 0.0, 4) for h in r.hits],
                    candidates=settings.rerank_candidates,
                )

    pipeline.retrieved_bm25 = r.n_bm25
    pipeline.retrieved_dense = r.n_dense
    pipeline.retrieved_fused = r.n_fused
    pipeline.reranked = len(r.hits)
    pipeline.top_rerank_score = r.top_rerank_score

    below = (r.top_rerank_score is None
             or r.top_rerank_score < settings.rerank_threshold)
    if not r.hits or below:
        tr.set(status="not_found", top_rerank_score=r.top_rerank_score,
               threshold=settings.rerank_threshold, chunk_ids=r.chunk_ids)
        pipeline.timings_ms = tr.timings_ms
        return _not_found(req_id, body, pipeline, principal.role, rewritten, "docs")

    with tr.span("generate") as sp:
        a = generate_answer(rewritten, r.hits, r.current_version_note)
        sp.data.update(
            model=a.model, prompt_tokens=a.prompt_tokens,
            completion_tokens=a.completion_tokens, cost_inr=a.cost_inr,
            cached=a.cached, attempts=a.attempts, guards_fired=a.guards_fired,
            cited_doc_ids=sorted({c.doc_id for c in a.citations}),
            status=a.status,
        )

    pipeline.model = a.model or pipeline.model
    pipeline.timings_ms = tr.timings_ms

    if a.status != "answered":
        tr.set(status=a.status, guards_fired=a.guards_fired)
        return _not_found(req_id, body, pipeline, principal.role, rewritten, "docs")

    tr.set(status="answered", guards_fired=a.guards_fired,
           cited_doc_ids=sorted({c.doc_id for c in a.citations}))
    return AskResponse(
        request_id=req_id, user_id=body.user_id, role=principal.role,
        question=body.question, rewritten_query=rewritten, route="docs",
        status="answered", answer=a.answer, citations=a.citations,
        pipeline=pipeline,
    )


# --------------------------------------------------------------- data ------

def _data_route(req_id, body, principal, rewritten, tr, pipeline, started):
    from app.sql.text2sql import answer_data

    with tr.span("sql.generate") as sp:
        d = answer_data(rewritten, principal, original=body.question)
        sp.data.update(
            model=d.model, prompt_tokens=d.prompt_tokens,
            completion_tokens=d.completion_tokens, cost_inr=d.cost_inr,
            cached=d.cached, attempts=d.attempts,
        )

    with tr.span("sql.validate") as sp:
        sp.data.update(rejected_reason=d.rejected_reason,
                       error_class=d.error_class)

    with tr.span("sql.execute") as sp:
        # SQL text and row COUNT are traced; result rows never are.
        sp.data.update(
            sql=(d.sql_result.sql if d.sql_result else d.generated_sql),
            row_count=(d.sql_result.row_count if d.sql_result else 0),
            columns=(d.sql_result.columns if d.sql_result else []),
            chart_type=(d.sql_result.chart.type
                        if d.sql_result and d.sql_result.chart else None),
            repaired=d.repaired, guards_fired=d.guards,
        )

    pipeline.model = d.model or pipeline.model
    pipeline.error_class = d.error_class
    pipeline.timings_ms = tr.timings_ms
    tr.set(status=d.status, error_class=d.error_class, guards_fired=d.guards)

    if d.status == "not_found":
        return _not_found(req_id, body, pipeline, principal.role, rewritten, "data")

    if d.status == "error":
        return AskResponse(
            request_id=req_id, user_id=body.user_id, role=principal.role,
            question=body.question, rewritten_query=rewritten, route="data",
            status="error", answer=settings.MSG_ERROR, pipeline=pipeline,
        )

    return AskResponse(
        request_id=req_id, user_id=body.user_id, role=principal.role,
        question=body.question, rewritten_query=rewritten, route="data",
        status="answered", answer=d.answer, sql=d.sql_result, pipeline=pipeline,
    )


# -------------------------------------------------------------- graph ------

def _graph_route(req_id, body, principal, rewritten, tr, pipeline, started):
    from app.graph.route import answer_graph

    with tr.span("graph.fill") as sp:
        g = answer_graph(rewritten, principal.role)
        sp.data.update(
            graph_template=(g.graph.template if g.graph else None),
            graph_params=(g.graph.params if g.graph else {}),
            model=g.model, prompt_tokens=g.prompt_tokens,
            completion_tokens=g.completion_tokens, cost_inr=g.cost_inr,
            cached=g.cached,
        )

    with tr.span("graph.query") as sp:
        sp.data.update(
            path_count=(g.graph.path_count if g.graph else 0),
            node_count=(len(g.graph.nodes) if g.graph else 0),
            cited_doc_ids=[c.doc_id for c in g.citations],
        )

    pipeline.model = g.model or pipeline.model
    pipeline.error_class = g.error_class
    pipeline.timings_ms = tr.timings_ms
    tr.set(status=g.status,
           graph_template=(g.graph.template if g.graph else None),
           path_count=(g.graph.path_count if g.graph else 0),
           cited_doc_ids=[c.doc_id for c in g.citations])

    if g.status == "not_found":
        return _not_found(req_id, body, pipeline, principal.role, rewritten,
                          "graph")
    if g.status == "error":
        return AskResponse(
            request_id=req_id, user_id=body.user_id, role=principal.role,
            question=body.question, rewritten_query=rewritten, route="graph",
            status="error", answer=settings.MSG_ERROR, pipeline=pipeline,
        )

    gr = GraphResult(
        template=g.graph.template, params=g.graph.params, paths=g.graph.paths,
        nodes=g.graph.nodes, edges=g.graph.edges,
        path_count=g.graph.path_count,
    )
    return AskResponse(
        request_id=req_id, user_id=body.user_id, role=principal.role,
        question=body.question, rewritten_query=rewritten, route="graph",
        status="answered", answer=g.answer, citations=g.citations, graph=gr,
        pipeline=pipeline,
    )


# ------------------------------------------------------------ feedback -----

@app.post("/v1/feedback")
def feedback(body: FeedbackRequest):
    ok = score_feedback(body.trace_id or body.request_id, body.value, body.comment)
    return {
        "ok": True,
        "recorded_to_langfuse": ok,
        "trace_url": langfuse_trace_url(body.trace_id or ""),
    }
