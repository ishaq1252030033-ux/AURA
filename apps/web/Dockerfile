# syntax=docker/dockerfile:1.7@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e
FROM node:24.24.0-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4 AS builder

WORKDIR /opt/aura/apps/web

RUN corepack enable && corepack prepare pnpm@10.28.2 --activate || npm install -g pnpm@10.28.2

# Install locked dependencies cleanly (non-secret build, production assets only)
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY apps/web/index.html apps/web/tsconfig.json apps/web/tsconfig.app.json apps/web/tsconfig.node.json apps/web/vite.config.ts ./
COPY apps/web/src ./src

ENV NODE_ENV=production
RUN pnpm run build

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0

COPY --from=builder /opt/aura/apps/web/dist /srv/aura-web
COPY infra/proxy/Caddyfile.local /etc/caddy/Caddyfile

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]
