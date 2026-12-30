# check=skip=CopyIgnoredFile,SecretsUsedInArgOrEnv
# (The first does not understand the allow-list in Dockerfile.dockerignore. The second takes POSTGRES_PASSWORD_FILE, a
# file path, for a secret.)

# Postgres 17 with PGroonga and pgvector.
# Build from the repo root: docker build -f docker/postgres/Dockerfile .

# pgvector's compiled files work in the PGroonga image because both images are Debian trixie with the same Postgres
# 17.12 packages. Update the two together, so that this stays true.
FROM pgvector/pgvector:0.8.7-pg17-trixie@sha256:89947206f52eac3a9df9b663df7e76987cbdc623be6576b3a524953d568700d7 AS pgvector

FROM groonga/pgroonga:4.1.1-debian-17@sha256:a9969fe0aba14ebbbab66e2d1e8acd1a7d6a1314e28785646cf0bf3acd80aae4
COPY --from=pgvector /usr/lib/postgresql/17/lib/vector.so /usr/lib/postgresql/17/lib/
COPY --from=pgvector /usr/share/postgresql/17/extension/vector* /usr/share/postgresql/17/extension/
COPY --chmod=755 docker/postgres/entrypoint.sh /usr/local/bin/lang3s-entrypoint.sh
# Only used when the container starts as root, which this one does not. Its old Go version has a critical vulnerability.
RUN rm /usr/local/bin/gosu

ENV POSTGRES_DB=lang3s \
    POSTGRES_PASSWORD_FILE=/run/secrets/POSTGRES_PASSWORD
# The base image's "postgres" user, as a number so that Kubernetes can check it is not root.
USER 999
# Over TCP, because the temporary server that sets up a new database listens only on a socket. A check on the socket
# would report healthy too early.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s \
    CMD ["pg_isready", "-q", "-h", "127.0.0.1"]
ENTRYPOINT ["lang3s-entrypoint.sh"]
# Setting ENTRYPOINT clears the CMD of the base image. Its port, volume and stop signal still apply.
CMD ["postgres"]
