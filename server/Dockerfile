FROM ghcr.io/astral-sh/uv:0.13.4 AS uv

# Build the email renderer and backoffice assets with the same Node/pnpm setup.
FROM node:24.23.0-slim AS node-builder

ENV PNPM_HOME="/pnpm"
ENV PATH="$PNPM_HOME:$PATH"
RUN corepack enable
WORKDIR /app

FROM node-builder AS build-emails-bin

COPY emails/pnpm-lock.yaml emails/package.json emails/pnpm-workspace.yaml ./
RUN --mount=type=cache,target=/pnpm/store \
  pnpm install --frozen-lockfile --store-dir=/pnpm/store

COPY emails/src src/
COPY emails/tsconfig.json emails/tsdown.config.mjs ./
RUN pnpm run build

FROM node-builder AS build-backoffice

COPY polar/backoffice/pnpm-lock.yaml polar/backoffice/package.json polar/backoffice/pnpm-workspace.yaml ./
RUN --mount=type=cache,target=/pnpm/store \
  pnpm install --frozen-lockfile --store-dir=/pnpm/store

COPY polar/backoffice/ .
RUN pnpm run build

# Deployment builds refresh IPInfo; font URLs and checksums are version-pinned.
FROM alpine:3.21 AS download-cjk-fonts

RUN apk add --no-cache ca-certificates curl
RUN sed -i -e 's|^mozilla/emSign_ECC_Root_CA_-_G3.crt|!&|' /etc/ca-certificates.conf \
  && update-ca-certificates

COPY --chmod=755 docker/download_cjk_fonts.sh /usr/local/bin/download-cjk-fonts
RUN download-cjk-fonts

FROM --platform=$BUILDPLATFORM python:3.14.6-slim AS production

LABEL org.opencontainers.image.source=https://github.com/wura-io/polar \
  org.opencontainers.image.description="Polar" \
  org.opencontainers.image.licenses=Apache-2.0

COPY --from=uv /uv /uvx /bin/

# Empty PYTHONTZPATH makes zoneinfo use the tzdata package pinned in uv.lock
ENV PYTHONUNBUFFERED=1 \
  PYTHONTZPATH="" \
  UV_COMPILE_BYTECODE=1 \
  UV_LINK_MODE=copy \
  UV_NO_SYNC=1 \
  PATH="/root/.local/bin:$PATH"

WORKDIR /app/server

RUN --mount=type=bind,source=uv.lock,target=uv.lock \
  --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
  --mount=type=bind,source=packages,target=packages \
  --mount=type=bind,source=services,target=services \
  --mount=type=cache,target=/root/.cache/uv \
  apt-get update \
  && apt-get install -y build-essential ca-certificates curl git libpq5 \
  && sed -i -e 's|^mozilla/emSign_ECC_Root_CA_-_G3.crt|!&|' \
    -e 's|^mozilla/Comodo_AAA_Services_root.crt|!&|' /etc/ca-certificates.conf \
  && update-ca-certificates \
  && uv sync --no-group dev --frozen --no-editable --package event-mover --no-install-package polar \
  && apt-get autoremove -y build-essential git \
  && rm -rf /var/lib/apt/lists/*

# Copy build artifacts in their own layers before the source, so they keep their
# digests and are not re-uploaded when only the source changes.
COPY --from=download-cjk-fonts /fonts/ /app/server/polar/invoice/fonts/
COPY --from=build-emails-bin /app/bin/react-email-pkg /app/server/
COPY --from=build-backoffice /app/static /app/server/polar/backoffice/static
COPY . /app/server/
RUN --mount=type=cache,target=/root/.cache/uv uv pip install --no-deps --editable .
COPY --from=repo /security.txt /app/security.txt

ARG RELEASE_VERSION
ENV RELEASE_VERSION=${RELEASE_VERSION} \
  POLAR_EMAIL_RENDERER_BINARY_PATH=/app/server/react-email-pkg

CMD ["uv", "run", "gunicorn", "polar.app:app", "-c", "python:polar.gunicorn", \
  "--worker-class", "polar.gunicorn.UvicornWorker", "--preload", \
  "--bind", "0.0.0.0:10000", "--keep-alive", "5", \
  "--max-requests", "50000", "--max-requests-jitter", "10000", \
  "--graceful-timeout", "35", "--timeout", "90"]
