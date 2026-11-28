.PHONY: install seed run eval report gate serve web-api web-ui web-build web-test test eval-replay record-demo record-live eval-live-replay

SNAPSHOT ?= real-2026-11-25

install:
	python3 -m venv .venv
	.venv/bin/pip install -U pip
	.venv/bin/pip install -e ".[dev]"

seed:
	.venv/bin/stay-agent seed

run:
	.venv/bin/stay-agent run "$(Q)"

eval:
	.venv/bin/stay-agent eval --suite scenarios --repeats 2 --out reports/eval.json

report:
	.venv/bin/stay-agent report --input reports/eval.json --out reports/eval.md

gate:
	.venv/bin/stay-agent compare --baseline baselines/core.json --current reports/eval.json --out reports/gate-core.md
	.venv/bin/stay-agent eval --suite scenarios/hidden --repeats 1 --out reports/hidden.json
	.venv/bin/stay-agent compare --baseline baselines/hidden.json --current reports/hidden.json --out reports/gate-hidden.md

serve:
	.venv/bin/stay-agent serve --host 127.0.0.1 --port 8000

web-api:
	.venv/bin/stay-agent web --host 127.0.0.1 --port 8000

web-ui:
	cd apps/web && npm run dev

web-build:
	cd apps/web && npm run build

web-test:
	.venv/bin/pytest
	cd apps/web && npm run build

test:
	.venv/bin/pytest

record-demo:
	.venv/bin/python scripts/record_demo_snapshot.py

eval-replay:
	.venv/bin/stay-agent eval --suite scenarios/replay --source replay \
	  --snapshot demo-shenzhen --fake --repeats 2 --out reports/replay.json

record-live:
	.venv/bin/stay-agent eval --suite scenarios/live --source live \
	  --snapshot $(SNAPSHOT) --record --fake --out reports/live-record.json

eval-live-replay:
	.venv/bin/stay-agent eval --suite scenarios/live --source replay \
	  --snapshot $(SNAPSHOT) --fake --repeats 2 --out reports/live-replay.json \
	  --results-out reports/live-replay.jsonl
