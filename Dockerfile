FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
LABEL ru.mango.workspace="0.1.0"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 WORKSPACE_HOME=/state
WORKDIR /app
RUN --mount=type=bind,target=/src --mount=type=secret,id=build_ca \
    set -eu; \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir --disable-pip-version-check -r /src/requirements.txt; \
    pip check; \
    useradd --uid 11055 --no-create-home mango; \
    install -d -m 700 -o mango -g mango /state
RUN --mount=type=bind,target=/src \
    set -eu; \
    cp -r /src/*.py /src/index.html /src/public /src/licenses /src/requirements.txt /app; \
    chmod -R a+rX /app
USER mango
EXPOSE 8460
HEALTHCHECK --start-period=8s --interval=30s --timeout=5s CMD ["python","-c","import http.client,json,sys; c=http.client.HTTPConnection('127.0.0.1',8460,timeout=3); c.request('GET','/health'); r=c.getresponse(); sys.exit(0 if r.status==200 and json.load(r).get('status')=='ok' else 1)"]
CMD ["python","-m","uvicorn","main:app","--host","0.0.0.0","--port","8460","--no-access-log","--no-proxy-headers"]
