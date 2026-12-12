"""End-to-end tests for the official MCP SDK transports."""

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client
except ImportError:  # MCP is an optional extra.
    ClientSession = None

from asm_mcp import build_database


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "intel_intrinsics_sample.xml"


class McpTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if ClientSession is None:
            raise unittest.SkipTest("install asm-mcp[mcp] to run MCP integration tests")

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="asm-mcp-mcp-test-")
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "reference.sqlite3"
        build_database(self.database, intel=FIXTURE)

    def _stdio(self, *calls):
        async def run():
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "asm_mcp", "--database", str(self.database), "serve",
                      "--transport", "stdio"],
                env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    return await asyncio.gather(*(call(session) for call in calls))

        return asyncio.run(run())

    def test_stdio_tool_schemas_and_invocation(self) -> None:
        async def discover(session):
            response = await session.list_tools()
            tools = {tool.name: tool for tool in response.tools}
            self.assertIn("search_intrinsics", tools)
            self.assertIn("get_server_info", tools)
            schema = tools["search_intrinsics"].inputSchema
            self.assertIn("query", schema["properties"])
            self.assertFalse(schema.get("additionalProperties", True))
            result = await session.call_tool("search_intrinsics", {"query": "_mm_add_ps"})
            self.assertFalse(result.isError)
            payload = result.structuredContent
            self.assertIsInstance(payload, dict)
            self.assertTrue(payload.get("results"))
            return result

        self._stdio(discover)

    def test_stdio_structured_tool_error(self) -> None:
        async def invoke(session):
            result = await session.call_tool("get_intrinsic", {})
            self.assertTrue(result.isError)
            self.assertEqual(result.structuredContent["error"]["code"], "invalid_argument")

        self._stdio(invoke)

    def test_stdio_compile_inspect_and_analyze(self) -> None:
        async def invoke(session):
            compiled = await session.call_tool("compile", {
                "source": "int increment(int x) { auto offset = 1; return x + offset; }",
                "compiler": "g++", "outputs": ["object"],
            })
            self.assertFalse(compiled.isError, compiled.structuredContent)
            inspected, analyzed = await asyncio.gather(
                session.call_tool("inspect_object", {
                    "data_hex": compiled.structuredContent["object_hex"],
                }),
                session.call_tool("analyze_assembly", {
                    "assembly": "add eax, ebx", "iterations": 5, "include": ["timeline"],
                }),
            )
            self.assertFalse(inspected.isError, inspected.structuredContent)
            self.assertGreater(inspected.structuredContent["code_size"], 0)
            self.assertFalse(analyzed.isError, analyzed.structuredContent)
            region = analyzed.structuredContent["regions"][0]
            self.assertEqual(region["metrics"]["Instructions"], 5)
            self.assertIn("TimelineView", region["optional_views"])

        self._stdio(invoke)

    def _start_http(self, *, token: str | None = None) -> tuple[subprocess.Popen, int]:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        for key in ("ASM_MCP_BEARER_TOKEN", "ASM_MCP_BEARER_TOKEN_FILE", "ASM_MCP_ALLOWED_HOSTS",
                    "ASM_MCP_ALLOWED_ORIGINS", "ASM_MCP_MAX_REQUEST_BYTES"):
            env.pop(key, None)
        if token is not None:
            env["ASM_MCP_BEARER_TOKEN"] = token
        process = subprocess.Popen(
            [sys.executable, "-m", "asm_mcp", "--database", str(self.database), "serve",
             "--transport", "streamable-http", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        self.addCleanup(self._stop_process, process)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                detail = process.stderr.read().decode(errors="replace")
                self.fail(f"MCP HTTP server exited early: {detail}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    return process, port
            except OSError:
                time.sleep(0.05)
        self.fail("MCP HTTP server did not start")

    @staticmethod
    def _stop_process(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if process.stderr:
            process.stderr.close()

    def test_streamable_http_invocation_and_concurrent_calls(self) -> None:
        _, port = self._start_http()

        async def run():
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    tools = {tool.name for tool in (await session.list_tools()).tools}
                    self.assertIn("search_intrinsics", tools)
                    calls = [session.call_tool("search_intrinsics", {"query": query})
                             for query in ("_mm_add_ps", "_mm_sub_ps")]
                    responses = await asyncio.gather(*calls)
                    self.assertTrue(all(not response.isError for response in responses))
                    self.assertTrue(all(response.structuredContent.get("results")
                                        for response in responses))

        asyncio.run(run())

    def test_http_rejects_untrusted_origin_and_oversized_body(self) -> None:
        _, port = self._start_http()

        async def run():
            import httpx

            async with httpx.AsyncClient() as client:
                bad_origin = await client.post(
                    f"http://127.0.0.1:{port}/mcp",
                    headers={"Origin": "https://other-origin.invalid",
                             "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "1"}}},
                )
                self.assertEqual(bad_origin.status_code, 403)
                bad_host = await client.post(
                    f"http://127.0.0.1:{port}/mcp",
                    headers={"Host": "other-host.invalid",
                             "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
                )
                self.assertEqual(bad_host.status_code, 421)
                too_large = await client.post(
                    f"http://127.0.0.1:{port}/mcp",
                    headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
                    content=json.dumps({"padding": "x" * (1024 * 1024 + 100)}),
                )
                self.assertEqual(too_large.status_code, 413)

        asyncio.run(run())

    def test_http_bearer_token_is_required_when_configured(self) -> None:
        _, port = self._start_http(token="test-secret-token")

        async def run():
            import httpx

            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"http://127.0.0.1:{port}/mcp",
                    headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"},
                    content="{}",
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers.get("www-authenticate"), "Bearer")
                for authorization, status in (
                    ("Bearer test-secret-token", 200),
                    ("bearer test-secret-token", 200),
                    ("BEARER TEST-SECRET-TOKEN", 401),
                ):
                    response = await client.post(
                        f"http://127.0.0.1:{port}/mcp",
                        headers={"Authorization": authorization,
                                 "Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                    )
                    self.assertEqual(response.status_code, status)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
