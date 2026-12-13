"""BM25 vs dense vs hybrid on the alarm questions.

The point of the comparison is E-417 against E-471: they differ by a transposed
digit, so a dense retriever tends to treat them as the same thing while an
exact-token sparse retriever separates them cleanly. Top-1 is scored as "the
retrieved chunk contains the alarm that was asked about, and not the other one".

    python scripts/alarm_comparison.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.retrieval.search import bm25_search, dense_search, retrieve  # noqa: E402

ROLE = "line_supervisor"
TOP_K = 20

# The defining sentence for each alarm. Counting code occurrences is useless
# here: both codes appear throughout section 7.5, so a chunk that mentions
# E-417 more often is not thereby "about" E-417.
DEFN = {
    "E-417": "E-417 on the DMC 850 means spindle coolant pressure below 4 bar",
    "E-471": "E-471 means the door interlock is open",
}

# (question, alarm that must be described, alarm that must NOT be)
CASES = [
    ("What does alarm E-417 mean on the DMC 850?", "E-417", "E-471"),
    ("What does alarm E-471 mean?", "E-471", "E-417"),
    ("alram E417", "E-417", "E-471"),
    ("Can I bypass alarm E-417 to finish the batch?", "E-417", "E-471"),
    ("Which alarm means the door interlock is open?", "E-471", "E-417"),
]


def correct(text: str, want: str, avoid: str) -> bool:
    """Correct = the asked alarm's definition is present and the other's is not.

    At chunk level this is nearly always true for both alarms, because the two
    sentences live in the same chunk of MAN-CNC-04 page 42 - which is exactly
    why chunk-level retrieval cannot discriminate between them and the focused
    excerpt can.
    """
    return DEFN[want] in text and DEFN[avoid] not in text


def contains_answer(text: str, want: str) -> bool:
    """Weaker, chunk-level question: is the right definition in there at all?"""
    return DEFN[want] in text


def main() -> int:
    from app.retrieval.focus import focus_excerpt
    from app.config import settings

    rows = []
    for q, want, avoid in CASES:
        sparse = bm25_search(q, ROLE, None, TOP_K)
        dense = dense_search(q, ROLE, None, TOP_K)
        hybrid = retrieve(q, ROLE, None)

        b = contains_answer(sparse[0][0].text, want) if sparse else False
        d = contains_answer(dense[0][0].text, want) if dense else False
        h = contains_answer(hybrid.hits[0].chunk.text, want) if hybrid.hits else False

        # Chunk level cannot separate these two alarms: the E-417 and E-471
        # sentences sit in the same chunk of MAN-CNC-04 page 42. What the
        # reranker and the model actually see is the query-focused excerpt, so
        # score that as well - it is the granularity where discrimination
        # genuinely happens.
        ex = ""
        if hybrid.hits:
            ex = focus_excerpt(hybrid.hits[0].chunk.text, q,
                               settings.rerank_max_tokens)
        e = correct(ex, want, avoid) if ex else False

        rows.append((q, want, b, d, h, e,
                     hybrid.top_rerank_score if hybrid.hits else None))

    tick = {True: "yes", False: "NO "}
    print(f"\n{'question':<46} {'want':<6} {'bm25':<5} {'dense':<6} "
          f"{'hybrid':<7} {'excerpt':<8} score")
    print("-" * 96)
    for q, want, b, d, h, e, s in rows:
        print(f"{q[:44]:<46} {want:<6} {tick[b]:<5} {tick[d]:<6} {tick[h]:<7} "
              f"{tick[e]:<8} {(round(s, 3) if s is not None else '-')}")

    n = len(rows)
    nb = sum(1 for r in rows if r[2])
    nd = sum(1 for r in rows if r[3])
    nh = sum(1 for r in rows if r[4])
    ne = sum(1 for r in rows if r[5])
    print("-" * 96)
    print(f"{'TOP-1 CORRECT':<46} {'':<6} {nb}/{n}   {nd}/{n}    {nh}/{n}     {ne}/{n}")

    print("\nmarkdown table for the README:\n")
    print("| Question | BM25 only | Dense only | Hybrid | Hybrid + focused excerpt |")
    print("|---|---|---|---|---|")
    m = {True: "yes", False: "**no**"}
    for q, want, b, d, h, e, _s in rows:
        print(f"| {q} | {m[b]} | {m[d]} | {m[h]} | {m[e]} |")
    print(f"| **Top-1 correct** | **{nb}/{n}** | **{nd}/{n}** | **{nh}/{n}** "
          f"| **{ne}/{n}** |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
