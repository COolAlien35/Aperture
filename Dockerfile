FROM public.ecr.aws/docker/library/python:3.11-slim-trixie@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS base

FROM base AS dependencies
COPY requirements.lock /build/requirements.lock
RUN python -m venv --without-pip /opt/venv \
    && python -m pip --python /opt/venv install --no-cache-dir --only-binary=:all: --no-compile -r /build/requirements.lock \
    && python -m pip --python /opt/venv check

FROM base AS runtime
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp
WORKDIR /app
COPY --from=dependencies /opt/venv /opt/venv
COPY gateway/ gateway/
COPY consumer/ consumer/
COPY relay/ relay/
COPY reconciliation/ reconciliation/

USER 10001:10001
EXPOSE 8000
STOPSIGNAL SIGTERM
CMD ["python", "-m", "uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
