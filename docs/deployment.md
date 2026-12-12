# MCP deployment

ASM-MCP serves stateless Streamable HTTP at `/mcp` and also supports stdio.
The server exposes the same reference and static toolchain operations as the
local library. It reads an immutable SQLite snapshot and handles each tool call
independently. Binary arguments and results use hexadecimal strings.

## Run from a checkout

Install the MCP extra on an x86-64 Linux host with the native prerequisites
listed in the [README](../README.md). The server also requires `libseccomp.so.2`
(`libseccomp2` on Ubuntu).

```sh
python -m pip install '.[mcp]'
asm-mcp --database /absolute/path/reference.sqlite3 serve --transport streamable-http
```

The listener defaults to `127.0.0.1:8080`. For a client that launches its own
server process, use `serve --transport stdio`. Stdio uses stdout for MCP
messages and stderr for diagnostics.

## Build and run the container

Use an x86-64 Docker host with BuildKit and Docker Compose 2.17 or newer.
[Install the supplied AppArmor profile](../docker/README.md) once, then run these
commands from the checkout:

```sh
./docker/download-data.sh
docker compose up --build -d
```

The download command uses `curl` to fetch the Intel Intrinsics Guide and uops.info
XML into `data/xml/`. Set `ASM_MCP_XML_DIR` to use a different directory for both
commands. Compose builds the checked SQLite snapshot from those files in an
offline Docker build step. The running service reads the snapshot from the
image. Run the same two commands to refresh both datasets.

Keep the initialized image private according to the
[dataset terms](../THIRD_PARTY_NOTICES.md). The [Docker guide](../docker/README.md)
also covers prebuilt snapshots, the dataset-free image, and the smoke test.

Compose publishes the endpoint on host loopback, runs under UID and GID 10001,
drops capabilities, and uses a read-only root filesystem with a bounded tmpfs
for requests. A project-specific bridge allows Docker to publish the loopback
listener. The application installs a seccomp filter that denies new
connections and IP datagram sockets for the server and its subprocesses. It
still accepts incoming TCP connections and sends responses. Bubblewrap creates
a separate network and filesystem namespace for each native tool invocation.

The host kernel and container security profile must permit Bubblewrap to
create its user, process, and network namespaces. Run the container smoke check
on the intended deployment host.

```sh
./docker/smoke.sh
```

## HTTP access and limits

Keep the service behind a private network boundary. For access beyond the
loopback listener, use a private TLS reverse proxy and configure bearer
authentication on the service or authentication at the proxy.

- `ASM_MCP_HOST` and `ASM_MCP_PORT` set the listener, with defaults
  `127.0.0.1` and `8080` for local launches.
- `ASM_MCP_DATABASE` selects the snapshot. The global `--database` CLI
  option takes precedence.
- `ASM_MCP_ALLOWED_HOSTS` and `ASM_MCP_ALLOWED_ORIGINS` take comma-separated
  values. The default hosts are loopback names and addresses. Browser origins
  require explicit entries. For a proxy that forwards its public hostname in
  the Host header, add that exact hostname to the host allowlist.
- Set `ASM_MCP_BEARER_TOKEN_FILE` to a readable secret file or
  `ASM_MCP_BEARER_TOKEN` to a token. Configure the client to send the token
  in its Authorization header. Stdio access is controlled by the local process
  launcher.
- `ASM_MCP_MAX_CONCURRENT_TOOLS`, `ASM_MCP_MAX_REQUEST_BYTES`,
  `ASM_MCP_MAX_RESULT_BYTES`, and `ASM_MCP_TOOL_TIMEOUT` adjust the defaults
  of two tool calls, 1 MiB per HTTP request body, 256 KiB per tool result
  payload, and 12 seconds per native subprocess, respectively.

Tool failures return MCP `isError` and an `error` object with a short code
and message. For a result-limit failure, narrow the query, request fewer
output fields, or use a smaller input. By default the server logs operational
diagnostics without logging source code, request bodies, or binary inputs.

## Docker CI

The [Docker workflow](../.github/workflows/docker.yml) can
run manually from the GitHub Actions tab. It builds both image variants and
exercises the HTTP endpoint using synthetic XML fixtures. After a successful
push or manual run on `main`, it publishes the dataset-free image to Docker Hub
as `samhaswon/asm-mcp:latest` and `samhaswon/asm-mcp:sha-<commit>`. Publishing
uses the `DOCKER_PASSWORD` GitHub secret, which must be a token with Write
permission for the `samhaswon` Docker Hub account.

## Connect Codex

If Docker runs on another machine, forward its loopback port from the client:

```sh
ssh -N -L 8080:127.0.0.1:8080 user@docker-host
```

To add the local Compose deployment as a Streamable HTTP server:

```sh
codex mcp add asm-mcp --url http://127.0.0.1:8080/mcp
```

The equivalent Codex configuration is:

```toml
[mcp_servers.asm-mcp]
url = "http://127.0.0.1:8080/mcp"
tool_timeout_sec = 60
```

For authenticated HTTP, set `bearer_token_env_var = "ASM_MCP_CLIENT_TOKEN"`
on that table and export the corresponding client-side secret. For a stdio
connection, use a separate table with the installed executable and database
path:

```toml
[mcp_servers.asm-mcp-local]
command = "/absolute/path/to/asm-mcp"
args = ["--database", "/absolute/path/reference.sqlite3", "serve", "--transport", "stdio"]
tool_timeout_sec = 60
```

See the [Codex MCP configuration guide](https://developers.openai.com/codex/mcp)
for config file locations and client options.
