FROM oven/bun:1.3.14 AS bun
FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/bin/bun /usr/local/bin/bunx \
    && ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

ENV PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    BUN_INSTALL_CACHE_DIR=/tmp/bun-cache
ARG LOCAL_UID=1000
RUN getent passwd "$LOCAL_UID" >/dev/null || useradd --uid "$LOCAL_UID" --no-create-home builder
WORKDIR /opt/rooms/extension
COPY extension/package.json extension/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
WORKDIR /opt/rooms
COPY . .
CMD ["bash", "docker/scripts/build.sh"]
