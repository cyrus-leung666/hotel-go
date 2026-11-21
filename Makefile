.PHONY: install seed run eval report serve test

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

serve:
	.venv/bin/stay-agent serve --host 127.0.0.1 --port 8000

test:
	.venv/bin/pytest
