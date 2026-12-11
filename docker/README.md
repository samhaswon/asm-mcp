# Docker deployment

The build uses the amd64 Ubuntu 24.04 image pinned by digest. It installs Ubuntu's
LLVM and Clang 18 packages, GCC 13, Python 3, Bubblewrap, and libseccomp. The
image build context excludes reference datasets, XML sources, local credentials,
and workspace configuration.

Build the dataset-free base image with:

```sh
docker/build.sh base
```

Build an initialized image from a SQLite snapshot produced and checked locally:

```sh
docker/build.sh initialized /absolute/path/to/reference.sqlite3
```

The snapshot is passed as a BuildKit secret and copied into a root-owned,
read-only database location only in the `initialized` target. The build checks
SQLite integrity, schema version 1, and the `datasets` table. It never copies
XML inputs into the image. An empty but schema-valid snapshot is accepted.

Run the initialized image on the host loopback interface:

```sh
docker compose up -d
```

The default published address is `http://127.0.0.1:8080/mcp`. Set
`ASM_MCP_PUBLISHED_PORT` to change the host port. The service listens on port
8080 inside the container. Compose uses a project-specific bridge, publishes
only the loopback host address, drops all Linux capabilities, runs read-only as
UID/GID 10001, and provides a 256 MiB `/tmp` tmpfs. CPU, memory, and process
limits are set to the initial values in `DESIGN.md`. Compose uses the checked-in
seccomp profile in `docker/seccomp/default.json`. It extends Docker's default
syscall allowlist with namespace and mount syscalls needed by Bubblewrap. The
application adds a stricter seccomp filter to each tool process after Bubblewrap
has created its namespaces. The server's inherited seccomp filter blocks new
outbound connections and IP datagrams on the bridge.

Bubblewrap needs a dedicated AppArmor profile installed on the Docker host.
Before starting Compose, install and load the supplied profile:

```sh
sudo install -m 0644 docker/asm-mcp-bwrap.apparmor \
  /etc/apparmor.d/asm-mcp-bwrap
sudo apparmor_parser -r /etc/apparmor.d/asm-mcp-bwrap
```

Compose selects `asm-mcp-bwrap` by default. `ASM_MCP_APPARMOR_PROFILE` can
select another already-loaded profile for local verification. The supplied
profile uses AppArmor's unconfined mode for this container so Bubblewrap can
create its user and mount namespaces. The container and tool-worker seccomp
filters, capability limits, read-only root, and worker namespaces provide the
runtime isolation.

For bearer authentication, put a token in a local file readable by the service
and start with the auth override:

```sh
ASM_MCP_BEARER_TOKEN_FILE=/absolute/path/to/token \
  docker compose -f compose.yaml -f docker/compose.auth.yaml up -d
```

The file is mounted as a Compose secret at `/run/secrets/mcp_bearer_token` and
is not added to the image. Alternatively, place an authenticated private
reverse proxy in front of the loopback-only endpoint.

`docker/smoke.sh` starts an independent Compose deployment on a temporary
loopback port and checks concurrent reference and LLVM MCA calls, compilation,
and ELF inspection over HTTP. It tears down its deployment on exit.
`docker compose down` stops the regular service.
