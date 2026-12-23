FROM oven/bun:1.3.14 AS bun
FROM node:24-bookworm AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends chromium \
    && rm -rf /var/lib/apt/lists/*
COPY --from=python:3.12-slim-bookworm /usr/local /usr/local
COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
RUN ln -s bun /usr/local/bin/bunx && ldconfig \
    && groupadd room-members \
    && useradd -m -g room-members room1 && useradd -m -g room-members user1 \
    && useradd -m -g room-members user2 \
    && chmod 700 /home/room1 /home/user1 /home/user2 \
    && install -d -o room1 -g room-members -m 750 /run/openchamber-rooms
WORKDIR /opt/rooms
ARG WEB_VERSION=2.11.1
RUN npm install -g @opencode/cli@2.6.4 "@openchamber/web@${WEB_VERSION}"
RUN npm install --no-save playwright-core@1.66.1
COPY extension/package*.json extension/
RUN npm ci --prefix extension --ignore-scripts
FROM runtime AS web
RUN groupadd reviewers \
    && usermod -g reviewers -aG room-members user1 \
    && usermod -aG reviewers user2 \
    && useradd -m -g room-members user3 && useradd -m -g room-members user4 \
    && chmod 700 /home/user3 /home/user4
COPY . .
RUN node deploy/install-web.mjs /usr/local/lib/node_modules/@openchamber/web
RUN ROOMS_OUTPUT_DIR=/opt/packages python3 scripts/build.py
CMD ["python3", "-u", "docker/test/web/start.py"]
