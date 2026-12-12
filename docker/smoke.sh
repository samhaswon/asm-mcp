#!/bin/sh
set -eu

project="asm-mcp-smoke-$$"
export ASM_MCP_PUBLISHED_PORT=0
trap 'docker compose -p "$project" down --timeout 5' EXIT
docker compose -p "$project" up -d

endpoint=$(docker compose -p "$project" port asm-mcp 8080)
if ! python3 - "$endpoint" <<'PY'
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import sys
from time import monotonic, sleep

host, port = sys.argv[1].rsplit(":", 1)
assert host == "127.0.0.1", f"Unexpected published interface: {host}"
version = "2025-11-25"


def post(method, params=None, request_id=None):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    if request_id is not None:
        message["id"] = request_id
    with closing(HTTPConnection(host, int(port), timeout=30)) as connection:
        connection.request("POST", "/mcp", json.dumps(message), {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": version,
        })
        response = connection.getresponse()
        body = response.read()
        assert response.status == (202 if request_id is None else 200), (response.status, body)
        if request_id is None:
            return
        packet = json.loads(body)
        assert packet.get("id") == request_id and "result" in packet, packet
        return packet["result"]


deadline = monotonic() + 15
while True:
    try:
        session = post("initialize", {
            "protocolVersion": version, "capabilities": {},
            "clientInfo": {"name": "asm-mcp-smoke", "version": "1"},
        }, 1)
        break
    except (ConnectionRefusedError, ConnectionResetError):
        if monotonic() >= deadline:
            raise
        sleep(0.2)
version = session["protocolVersion"]
post("notifications/initialized")


def tool(request_id, name, **arguments):
    result = post("tools/call", {"name": name, "arguments": arguments}, request_id)
    assert not result.get("isError"), (name, result)
    return result["structuredContent"]


datasets = tool(2, "get_dataset_info")["datasets"]
assert datasets, "The smoke check requires an initialized image."
reference_tools = {"intel": "search_intrinsics", "uops": "search_instructions"}
with ThreadPoolExecutor(max_workers=3) as pool:
    model = pool.submit(tool, 3, "analyze_assembly", assembly="add eax, ebx", iterations=5)
    references = [
        pool.submit(tool, request_id, reference_tools[item["source"]], limit=1)
        for request_id, item in enumerate(datasets, start=4)
    ]
    assert all(reference.result()["results"] for reference in references)
    assert model.result()["regions"][0]["metrics"]["Instructions"] == 5

compiled = tool(6, "compile", source="int f(int x) { return x + 1; }", outputs=["object"])
assert tool(7, "inspect_object", data_hex=compiled["object_hex"])["code_size"] > 0
print("Concurrent reference and MCA, compilation, and ELF inspection passed over Compose HTTP.")
PY
then
    docker compose -p "$project" logs
    exit 1
fi
