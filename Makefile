# IronAsk
PY := .venv/Scripts/python.exe

.PHONY: help up down seed ingest graph corpus api ui eval eval-fast test test-fast lint clean

help:
	@echo "up       bring up Postgres, Neo4j, Langfuse"
	@echo "corpus   generate the 63-document corpus incl. scanned PDFs"
	@echo "seed     schema, data, roles, views, RLS"
	@echo "ingest   OCR, masking, chunking, dense + sparse indexes"
	@echo "graph    build the knowledge graph into Neo4j"
	@echo "api      run the API on :8080"
	@echo "ui       run the console on :8501"
	@echo "eval     run the golden set (LLM judge on)"
	@echo "test     all tests;  test-fast skips the LLM-backed ones"

up:
	docker compose up -d
down:
	docker compose down

corpus:
	$(PY) scripts/gen_corpus.py
seed:
	$(PY) seed/seed_db.py
ingest:
	$(PY) -m app.ingest.pipeline
graph:
	$(PY) -m app.graph.build

bootstrap: up corpus seed ingest graph

api:
	$(PY) -m uvicorn app.api:app --host 0.0.0.0 --port 8080
ui:
	$(PY) -m streamlit run ui/app.py

eval:
	$(PY) eval/run_eval.py
eval-fast:
	$(PY) eval/run_eval.py --no-judge
alarms:
	$(PY) scripts/alarm_comparison.py

test:
	$(PY) -m pytest -q
test-fast:
	$(PY) -m pytest -q -m "not slow"

clean:
	rm -rf .pytest_cache **/__pycache__
