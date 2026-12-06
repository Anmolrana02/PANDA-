# Image for the review screen, the Next.js app (spec 07-infra D3, spec 09 step 10).
# Build from the repo root:
#   docker build -f infra/docker/web.Dockerfile -t panda-web .
# PANDA_API_URL (where the portal API is) is read when the server runs, so the
# same image works locally and on Azure.

# --- build: install, then the standalone production build ---
FROM node:22-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY portal_plane/web/package.json portal_plane/web/package-lock.json ./
RUN npm ci
COPY portal_plane/web/ ./
RUN npm run build

# --- run: only the self-contained server and its static files ---
FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/public ./public
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:3000/"]

CMD ["node", "server.js"]
