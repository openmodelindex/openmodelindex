# syntax=docker/dockerfile:1
# Optional container image for one OMI node: strfry built at the commit pinned in
# node/VERSIONS, nak downloaded and checked against its pinned SHA-256 (both by
# node/install.sh), the omi tools, running as an unprivileged user.
#
# STATUS: written without Docker available locally. It is verified only once the CI job
# requested in the sprint notes builds it and runs a node in it. Until then treat it as
# untested; the systemd deployment (deploy/bootstrap.sh) is the primary path.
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
RUN OMI_BUILD_JOBS="${JOBS}" sh node/install.sh --prefix /opt/omi \
 && cp -R deploy /opt/omi/deploy \
 && git -C /opt/omi/src/strfry clean -xdfq && git -C /opt/omi/src/strfry submodule foreach --quiet git clean -xdfq \
 && for f in $(ldd /opt/omi/bin/strfry | awk '/=> \// {print $3}'); do \
      dpkg -S "$f" 2>/dev/null || dpkg -S "/usr$f" 2>/dev/null || dpkg -S "$(readlink -f "$f")" 2>/dev/null || true; \
    done | cut -d: -f1 | sort -u > /opt/omi/share/omi/runtime-packages.txt \
 && cat /opt/omi/share/omi/runtime-packages.txt

FROM ${BASE}
COPY --from=build /opt/omi /opt/omi
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates $(cat /opt/omi/share/omi/runtime-packages.txt) \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --user-group --home-dir /data --shell /usr/sbin/nologin omi \
 && mkdir -p /data && chown omi:omi /data \
 && ln -s /opt/omi/bin/omi /usr/local/bin/omi \
 && /opt/omi/bin/strfry --version && /opt/omi/bin/nak --version </dev/null && /opt/omi/bin/omi --version
USER 10001:10001
ENV OMI_HOME=/data/node
VOLUME /data
EXPOSE 7777 8090
HEALTHCHECK --interval=60s --timeout=30s --start-period=30s \
  CMD /opt/omi/bin/omi --home /data/node status --json | grep -q '"running": true' || exit 1
ENTRYPOINT ["/opt/omi/deploy/container-entrypoint.sh"]
