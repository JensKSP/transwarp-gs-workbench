PYTHON ?= python3
VENV ?= .venv
PY := $(VENV)/bin/python

# The page again for browsers down to Chrome 49 and Firefox 52. Making it needs Node.js.
OLD_BROWSERS := webapp/assets/old-browsers/workbench.js

.PHONY: build setup run dev check lint lint-python browser old-browsers

# Python is enough for a build. Files for old browsers are kept current once they exist.
build: setup $(wildcard $(OLD_BROWSERS))
	$(PY) tools/build_workbench.py
	$(PY) webapp/app.py --check-db

setup: $(VENV)/.workbench-deps

$(VENV)/.workbench-deps: requirements-build.txt webapp/requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -r requirements-build.txt
	touch $@

old-browsers: $(OLD_BROWSERS)

$(OLD_BROWSERS): webapp/node_modules/.package-lock.json webapp/build_old_browsers.mjs \
		webapp/index.html $(wildcard webapp/assets/css/*.css webapp/assets/js/*.js)
	npm --prefix webapp run build:old-browsers

webapp/node_modules/.package-lock.json: webapp/package-lock.json
	npm --prefix webapp ci --ignore-scripts

run:
	$(PY) webapp/app.py

dev: build
	$(PY) webapp/app.py

check: build
	$(PY) -m unittest discover -s webapp/tests
	$(PY) tools/run_http_smoke.py

lint:
	npm --prefix webapp ci --ignore-scripts
	npm --prefix webapp run lint:web

lint-python: setup
	$(PY) -m pip install ruff==0.17.8
	$(PY) -m ruff check .

browser: build $(if $(TWGS_OLD_BROWSER),old-browsers)
	$(PY) -m pip install websocket-client==1.8.0
	$(PY) tools/run_browser_e2e.py
