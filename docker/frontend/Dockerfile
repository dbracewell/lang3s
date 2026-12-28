# check=skip=CopyIgnoredFile,SecretsUsedInArgOrEnv
# (The first does not understand the allow-list in Dockerfile.dockerignore. The second takes AUTH_DATABASE_URL, a file
# path, for a secret.)

# Build from the repo root: docker build -f docker/frontend/Dockerfile .

# An ARG, not a shared stage: --platform has no effect on a FROM that names a stage.
ARG NODE_IMAGE=node:24.24.0-trixie-slim@sha256:fc3d17e5f2086c620cceb5410af6a7b1e44e6e3079865fbd991101784c896fe6

# The first two stages run on the build machine's platform. Their output fits every platform: it is JavaScript, plus
# better-sqlite3, which ships prebuilt binaries for all of them.
FROM --platform=$BUILDPLATFORM $NODE_IMAGE AS dependencies
WORKDIR /app
# Corepack installs the pnpm version that the root package.json pins.
COPY package.json ./
RUN corepack enable
WORKDIR /app/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
# --ignore-scripts: better-sqlite3 would otherwise run node-gyp, which needs build tools and is not needed.
RUN --mount=type=cache,target=/pnpm-store \
    pnpm install --prod --frozen-lockfile --ignore-scripts --store-dir /pnpm-store
# One package in "dependencies" with vite or typescript as a peer brings the whole toolchain into the image.
RUN packages=$(ls node_modules/.pnpm) || exit 1; \
    if echo "$packages" | grep -E '^(@playwright\+|@vitest\+|(playwright|playwright-core|typescript|vite|vitest)@)'; then \
        echo 'ERROR: the production install contains the build and test packages above.' \
            'Move the package that needs them to devDependencies in frontend/package.json.' >&2; \
        exit 1; \
    fi

FROM dependencies AS build
RUN --mount=type=cache,target=/pnpm-store \
    pnpm install --frozen-lockfile --ignore-scripts --store-dir /pnpm-store
COPY frontend/ ./
RUN pnpm build

FROM $NODE_IMAGE
WORKDIR /app
COPY --from=dependencies /app/frontend/package.json ./
COPY --from=dependencies /app/frontend/node_modules node_modules
COPY --from=build /app/frontend/build build
RUN install -d -o node -g node /data

ENV NODE_ENV=production \
    AUTH_DATABASE_URL=/data/auth.db
VOLUME /data
EXPOSE 3000
# The image's "node" user, as a number so that Kubernetes can check it is not root.
USER 1000
# The home page redirects whether or not an admin exists, and reads the auth database to decide where to. Unlike
# /api/auth/ok, it is not rate limited. Only a 2xx or 3xx is healthy, and the redirect is not followed.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s \
    CMD ["node", "-e", "fetch('http://127.0.0.1:' + (process.env.PORT || 3000), { redirect: 'manual' }).then((r) => process.exit(r.status >= 200 && r.status < 400 ? 0 : 1), () => process.exit(1))"]
CMD ["node", "build"]
