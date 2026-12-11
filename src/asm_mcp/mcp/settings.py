from dataclasses import dataclass, field
import os
from pathlib import Path

from asm_mcp.toolchain.subprocesses import ToolLimits

_LOOPBACK_HOSTS = (
    "localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*",
)


def _integer(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _list(name: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    value = os.environ.get(name)
    if value is None:
        return default
    items = tuple(item.strip() for item in value.split(",") if item.strip())
    if "*" in items:
        raise ValueError(f"{name} does not accept an unrestricted wildcard")
    return items


def _bearer_token() -> str | None:
    token = os.environ.get("ASM_MCP_BEARER_TOKEN")
    path = os.environ.get("ASM_MCP_BEARER_TOKEN_FILE")
    if token is not None and path is not None:
        raise ValueError("configure one of ASM_MCP_BEARER_TOKEN and ASM_MCP_BEARER_TOKEN_FILE")
    if path is not None:
        with Path(path).open("rb") as source:
            data = source.read(4097)
        if len(data) > 4096:
            raise ValueError("bearer token file exceeds 4096 bytes")
        token = data.decode("ascii").strip()
    if token is not None and (
        not 1 <= len(token) <= 4096 or any(not 33 <= ord(char) <= 126 for char in token)
    ):
        raise ValueError("bearer token must contain 1 to 4096 visible ASCII characters")
    return token


@dataclass(frozen=True, slots=True)
class Settings:
    database: Path = Path("data/reference.sqlite3")
    host: str = "127.0.0.1"
    port: int = 8080
    allowed_hosts: tuple[str, ...] = _LOOPBACK_HOSTS
    allowed_origins: tuple[str, ...] = ()
    bearer_token: str | None = field(default=None, repr=False)
    max_concurrent_tools: int = 2
    max_request_bytes: int = 1024 * 1024
    max_result_bytes: int = 256 * 1024
    tool_limits: ToolLimits = field(default_factory=ToolLimits)

    @classmethod
    def from_env(cls) -> "Settings":
        """
        Load limits and transport configuration from the operator's environment.

        :return: Validated server settings.
        """
        return cls(
            database=Path(os.environ.get("ASM_MCP_DATABASE", "data/reference.sqlite3")),
            host=os.environ.get("ASM_MCP_HOST", "127.0.0.1"),
            port=_integer("ASM_MCP_PORT", 8080, 1, 65535),
            allowed_hosts=_list("ASM_MCP_ALLOWED_HOSTS", _LOOPBACK_HOSTS),
            allowed_origins=_list("ASM_MCP_ALLOWED_ORIGINS"),
            bearer_token=_bearer_token(),
            max_concurrent_tools=_integer("ASM_MCP_MAX_CONCURRENT_TOOLS", 2, 1, 16),
            max_request_bytes=_integer("ASM_MCP_MAX_REQUEST_BYTES", 1024 * 1024, 4096, 4194304),
            max_result_bytes=_integer("ASM_MCP_MAX_RESULT_BYTES", 256 * 1024, 4096, 4194304),
            tool_limits=ToolLimits(
                timeout_seconds=_integer("ASM_MCP_TOOL_TIMEOUT", 12, 1, 120),
            ),
        )
