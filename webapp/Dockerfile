FROM python:3.13-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY webapp/requirements.txt webapp/requirements.txt
# lxml's LICENSES.txt identifies unlicensed XSL transforms in this unused module.
# Exclude it within the install layer so those files never enter the image.
RUN python -m pip install --no-cache-dir --only-binary=:all: -r webapp/requirements.txt && \
    python -c "from pathlib import Path; import lxml, shutil; shutil.rmtree(Path(lxml.__file__).parent / 'isoschematron')"

FROM runtime AS build
COPY requirements-build.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements-build.txt
COPY third-party third-party
COPY tools tools
COPY webapp webapp
COPY LICENSE THIRD_PARTY_NOTICES.md .
RUN python tools/build_workbench.py --container && python webapp/app.py --check-db

FROM node:22-slim AS old-browsers
WORKDIR /app/webapp
COPY webapp/package.json webapp/package-lock.json ./
RUN npm ci --ignore-scripts
COPY webapp/build_old_browsers.mjs webapp/index.html ./
COPY webapp/assets/css assets/css
COPY webapp/assets/js assets/js
RUN npm run build:old-browsers

FROM runtime
ENV TWGS_DB_READONLY=1 TWGS_CACHE_DIR=/tmp/twgs-workbench-cache TWGS_PREWARM_CACHES=1
COPY LICENSE THIRD_PARTY_NOTICES.md .
COPY webapp/__init__.py webapp/app.py webapp/db.py webapp/docker-entrypoint.py webapp/*.html webapp/
COPY tools/dry_run_extract_schematic_nets.py tools/twgs_mcp_server.py tools/workbench_catalog.py tools/extraction_config.json tools/
COPY third-party/reactivemicro/schematic third-party/reactivemicro/schematic
COPY --from=build /app/webapp/assets webapp/assets
COPY --from=old-browsers /app/webapp/assets/old-browsers webapp/assets/old-browsers
COPY --from=build /app/webapp/data/TWGS_Workbench.sqlite /app/webapp/data/repair_guide.json webapp/data/
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('TWGS_PORT', '8080') + '/api/status', timeout=3).close()"
ENTRYPOINT ["python", "/app/webapp/docker-entrypoint.py"]
