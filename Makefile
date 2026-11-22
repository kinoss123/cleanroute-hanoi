# CleanRoute Core B - common tasks. Run from the repository root.
PY ?= python3
BACK = cd backend &&

.PHONY: install test test-backend test-frontend demo-graph osm graph validate benchmark loadtest run-backend run-frontend up down

install:
	$(BACK) $(PY) -m pip install -r requirements-dev.txt
	cd frontend && npm ci

test: test-backend test-frontend

test-backend:
	$(BACK) $(PY) -m pytest -q

test-frontend:
	cd frontend && npx vitest run && npm run build

demo-graph:            ## synthetic network for offline demos (NOT real roads)
	$(BACK) $(PY) -m cleanroute.graph.synthetic city --out data/demo_city.osm && \
	$(PY) -m cleanroute.graph.build --osm data/demo_city.osm --out data/demo_synthetic_graph.npz --note "SYNTHETIC demo city - not real roads"

osm:                   ## download the inner-Hanoi OSM extract (needs internet)
	$(BACK) $(PY) -m cleanroute.graph.osm_download --out data/hanoi_inner.osm

graph: osm             ## build the real road graph
	$(BACK) $(PY) -m cleanroute.graph.build --osm data/hanoi_inner.osm --out data/graph.npz --note "OSM via Overpass"

validate:
	$(BACK) $(PY) -m cleanroute.graph.validate --graph data/graph.npz --out reports/graph_validation.md

benchmark:             ## 1000 OD pairs, all modes
	$(BACK) GRAPH_PATH=data/graph.npz $(PY) scripts/benchmark.py --pairs 1000 --out reports/benchmark

loadtest:
	$(BACK) $(PY) scripts/loadtest.py --url http://localhost:8000 --requests 300 --concurrency 8

run-backend:
	$(BACK) GRAPH_PATH=$${GRAPH_PATH:-data/graph.npz} LOG_JSON=0 uvicorn cleanroute.api.app:app --reload --port 8000

run-frontend:
	cd frontend && npm run dev

up:
	test -f .env || cp .env.example .env
	docker compose up -d --build

down:
	docker compose down
