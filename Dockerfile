FROM public.ecr.aws/docker/library/python:3.11-alpine3.25@sha256:59604d75b47cfb5aa59c56705a74c886877b09a68f9f2b3e16e7b95a0d504a5d AS base

FROM base AS dependencies
COPY requirements.lock /build/requirements.lock
# aiokafka has no musllinux wheel. Only the build stage gets a compiler.
RUN apk add --no-cache build-base \
    && python -m venv --without-pip /opt/venv \
    && python -m pip --python /opt/venv install --no-cache-dir --only-binary=:all: --no-binary=aiokafka --no-compile -r /build/requirements.lock \
    && python -m pip --python /opt/venv check

FROM base AS runtime
RUN apk upgrade --no-cache \
    && apk add --no-cache libstdc++ \
    && python -m pip uninstall -y setuptools wheel pip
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
CMD ["python", "-m", "uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
