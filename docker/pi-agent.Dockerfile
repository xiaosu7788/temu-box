FROM node:22-bookworm-slim

ENV NODE_ENV=production \
    PI_TELEMETRY=0 \
    PI_SKIP_VERSION_CHECK=1 \
    PI_OFFLINE=1

WORKDIR /app/pi-agent

COPY pi-agent/package.json pi-agent/package-lock.json ./
RUN npm ci --omit=dev

COPY pi-agent/src ./src
COPY shared /app/shared

USER node
EXPOSE 8090
CMD ["node", "src/server.mjs"]
