# syntax=docker/dockerfile:1
# Optional container image for one OMI node: strfry built at the commit pinned in
# node/VERSIONS, nak downloaded and checked against its pinned SHA-256 (both by
# node/install.sh), the omi tools, running as an unprivileged user.
#
# STATUS: built and run in CI on amd64 and arm64 (deploy-scripts-test, compose-test and
# release workflows); see node/TESTING.md for what those runs cover.
#
# Build from the repository root:
#   docker build -f node/Dockerfile -t omi-node .
# Run (data in a named volume; relay and search page published on loopback only, for
# Caddy on the host to proxy, see deploy/Caddyfile):
#   docker run -d --name omi --restart unless-stopped \
#     -v omi-data:/data -p 127.0.0.1:7777:7777 -p 127.0.0.1:8090:8090 \
#     -e OMI_NAME=omi1 -e OMI_PEERS="wss://omi2.example.org wss://omi3.example.org" omi-node
#   docker exec omi omi status            # or: docker run --rm -v omi-data:/data omi-node status
#   docker exec omi omi export --gzip     # snapshot into the volume (/data/node/snapshots)

# Debian 13 slim, pinned by digest (multi-arch index, resolved 2026-12-12).
ARG BASE=debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

FROM ${BASE} AS build
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git g++ make perl pkg-config \
      libtool python3 libssl-dev zlib1g-dev liblmdb-dev libflatbuffers-dev libsecp256k1-dev libzstd-dev \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY LICENSE ./
COPY node/ node/
COPY deploy/ deploy/
# install.sh picks the parallel job count from CPU and memory; pass --build-arg JOBS=1 on small builders.
ARG JOBS=""
# Reproducible builds: no Python bytecode (it embeds source mtimes), no git metadata or build
# log in the image (they hold timestamps); the strfry source tree itself is kept (GPL).
ENV PYTHONDONTWRITEBYTECODE=1
RUN OMI_BUILD_JOBS="${JOBS}" sh node/install.sh --prefix /opt/omi \
 && cp -R deploy /opt/omi/deploy \
 && git -C /opt/omi/src/strfry clean -xdfq && git -C /opt/omi/src/strfry submodule foreach --quiet git clean -xdfq \
 && git -C /opt/omi/src/strfry rev-parse HEAD > /opt/omi/src/strfry.commit \
 && find /opt/omi/src/strfry -name .git -prune -exec rm -rf {} + \
 && rm -f /opt/omi/src/strfry-build.log \
 && for f in $(ldd /opt/omi/bin/strfry | awk '/=> \// {print $3}'); do \
      dpkg -S "$f" 2>/dev/null || dpkg -S "/usr$f" 2>/dev/null || dpkg -S "$(readlink -f "$f")" 2>/dev/null || true; \
    done | cut -d: -f1 | sort -u > /opt/omi/share/omi/runtime-packages.txt \
 && cat /opt/omi/share/omi/runtime-packages.txt

FROM ${BASE}
# Links the ghcr.io package to the (public) source repository, so it inherits its visibility.
LABEL org.opencontainers.image.source="https://github.com/openmodelindex/openmodelindex" \
      org.opencontainers.image.description="Open Model Index node: relay, sync, search page and snapshots" \
      org.opencontainers.image.licenses="MIT AND GPL-3.0-only"
ENV PYTHONDONTWRITEBYTECODE=1
COPY --from=build /opt/omi /opt/omi
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates $(cat /opt/omi/share/omi/runtime-packages.txt) \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
      /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old /var/lib/dpkg/*-old \
 && useradd --system --uid 10001 --user-group --home-dir /data --shell /usr/sbin/nologin omi \
 && mkdir -p /data && chown omi:omi /data \
 && ln -s /opt/omi/bin/omi /usr/local/bin/omi \
 && /opt/omi/bin/strfry --version && /opt/omi/bin/nak --version </dev/null && /opt/omi/bin/omi --version
USER 10001:10001
# PYTHONUNBUFFERED: output of `omi` commands (progress lines, run summaries) reaches `docker compose
# logs` and `docker compose exec` at once, not when a buffer fills.
ENV OMI_HOME=/data/node PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 7777 8090
HEALTHCHECK --interval=60s --timeout=30s --start-period=30s \
  CMD /opt/omi/bin/omi --home /data/node status --json | grep -q '"running": true' || exit 1
ENTRYPOINT ["/opt/omi/deploy/container-entrypoint.sh"]
