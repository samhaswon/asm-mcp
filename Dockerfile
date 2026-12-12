# syntax=docker/dockerfile:1.7
FROM --platform=linux/amd64 ubuntu@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS build

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pip python3-venv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python3 -m pip wheel --wheel-dir /wheels '.[mcp]'

FROM --platform=linux/amd64 ubuntu@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS base

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/asm-mcp/bin:/usr/bin:/bin \
    ASM_MCP_HOST=0.0.0.0 \
    ASM_MCP_PORT=8080 \
    ASM_MCP_DATABASE=/var/lib/asm-mcp/reference.sqlite3

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bubblewrap \
        ca-certificates \
        gcc g++ gcc-13 g++-13 \
        clang-18 llvm-18 llvm-18-tools \
        libseccomp2 \
        python3 python3-minimal python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o root -g root -m 0555 /var/lib/asm-mcp

COPY LICENSE THIRD_PARTY_NOTICES.md /usr/share/doc/asm-mcp/
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    python3 -m venv /opt/asm-mcp \
    && /opt/asm-mcp/bin/pip install --no-index --find-links=/wheels 'asm-mcp[mcp]' \
    && test "$(gcc-13 -dumpfullversion | cut -d. -f1)" = 13 \
    && test "$(clang-18 --version | head -n1 | sed -E 's/.*version ([0-9]+).*/\1/')" = 18 \
    && test "$(llvm-mca-18 --version | head -n1 | sed -E 's/.*version ([0-9]+).*/\1/')" = 18

USER 10001:10001
WORKDIR /tmp
EXPOSE 8080
ENTRYPOINT ["asm-mcp"]
CMD ["serve", "--transport", "streamable-http"]

FROM base AS initialized-from-xml
USER root
RUN --network=none \
    --mount=type=bind,from=reference_xml,source=/data-latest.xml,target=/tmp/data-latest.xml \
    --mount=type=bind,from=reference_xml,source=/instructions.xml,target=/tmp/instructions.xml \
    asm-mcp --database /var/lib/asm-mcp/reference.sqlite3 data build \
        --intel /tmp/data-latest.xml --uops /tmp/instructions.xml \
    && chmod 0444 /var/lib/asm-mcp/reference.sqlite3
USER 10001:10001

FROM base AS initialized
USER root
ARG REFERENCE_DB_SHA256
RUN --mount=type=secret,id=reference_db,required=true \
    test -n "$REFERENCE_DB_SHA256" \
    && echo "$REFERENCE_DB_SHA256  /run/secrets/reference_db" | sha256sum --check --status \
    && install -o root -g root -m 0444 /run/secrets/reference_db \
        /var/lib/asm-mcp/reference.sqlite3 \
    && python3 -c 'import sqlite3; p="file:/var/lib/asm-mcp/reference.sqlite3?mode=ro"; c=sqlite3.connect(p, uri=True); assert c.execute("PRAGMA quick_check").fetchone()[0] == "ok"; assert c.execute("PRAGMA user_version").fetchone()[0] == 1; assert c.execute("SELECT name FROM sqlite_master WHERE type=\"table\" AND name=\"datasets\"").fetchone(); c.close()'
USER 10001:10001
