"""Keep incoming TCP available while preventing the MCP service from initiating connections."""

import platform
import socket

from asm_mcp.toolchain.seccomp import (
    Comparison,
    EQUAL,
    GREATER_THAN,
    MASKED_EQUAL,
    NOT_EQUAL,
    syscall_filter,
)

_SOCKET_TYPE_MASK = 0xF
_TCP_FASTOPEN_FLAG = 0x20000000


def restrict_egress() -> None:
    """
    Install an inherited seccomp filter in the server process before it starts listening.

    TCP clients can connect to listening sockets and receive replies. New connections,
    packet sockets, IP datagrams, and io_uring's asynchronous network operations are denied.
    """
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("MCP egress protection requires x86-64 Linux")
    with syscall_filter() as policy:
        for name in (b"connect", b"io_uring_setup", b"io_uring_enter", b"io_uring_register"):
            policy.deny(name)
        for name, flags in ((b"sendto", 3), (b"sendmsg", 2), (b"sendmmsg", 3)):
            policy.deny(name, Comparison(
                flags, MASKED_EQUAL, _TCP_FASTOPEN_FLAG, _TCP_FASTOPEN_FLAG,
            ))
        families = {socket.AF_UNIX, socket.AF_INET, socket.AF_INET6, socket.AF_NETLINK}
        for family in range(socket.AF_NETLINK):
            if family not in families:
                policy.deny(b"socket", Comparison(0, EQUAL, family, 0))
        policy.deny(b"socket", Comparison(0, GREATER_THAN, socket.AF_NETLINK, 0))
        # Bubblewrap uses route netlink to bring up loopback in each private namespace.
        policy.deny(b"socket", Comparison(0, EQUAL, socket.AF_NETLINK, 0),
                    Comparison(2, NOT_EQUAL, socket.NETLINK_ROUTE, 0))
        for family in (socket.AF_INET, socket.AF_INET6):
            for sock_type in range(_SOCKET_TYPE_MASK + 1):
                if sock_type != socket.SOCK_STREAM:
                    policy.deny(b"socket", Comparison(0, EQUAL, family, 0),
                                Comparison(1, MASKED_EQUAL, _SOCKET_TYPE_MASK, sock_type))
        policy.load()
