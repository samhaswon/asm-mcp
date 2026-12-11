"""Verify the server's inherited network policy in a disposable process."""

import platform
import socket
import subprocess
import sys
import unittest


@unittest.skipUnless(
    platform.system() == "Linux" and platform.machine() == "x86_64", "requires x86-64 Linux",
)
class EgressTests(unittest.TestCase):
    def test_allows_incoming_tcp_but_denies_new_connections_and_datagrams(self) -> None:
        source = """
import errno
import socket
import sys
from asm_mcp.mcp.egress import restrict_egress

restrict_egress()
try:
    with socket.socket() as client:
        client.connect(("127.0.0.1", int(sys.argv[1])))
except PermissionError as error:
    assert error.errno == errno.EPERM
else:
    raise AssertionError("outbound TCP connection succeeded")
try:
    with socket.socket() as client:
        client.sendto(b"test", 0x20000000, ("127.0.0.1", int(sys.argv[1])))
except PermissionError as error:
    assert error.errno == errno.EPERM
else:
    raise AssertionError("TCP Fast Open succeeded")
try:
    socket.socket(type=socket.SOCK_DGRAM)
except PermissionError as error:
    assert error.errno == errno.EPERM
else:
    raise AssertionError("IP datagram socket was created")

with socket.socket() as server:
    server.bind(("127.0.0.1", 0))
    server.listen()
    server.settimeout(5)
    print(server.getsockname()[1], flush=True)
    connection, _ = server.accept()
    with connection:
        connection.sendall(b"ok")
"""
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            args = [sys.executable, "-c", source, str(listener.getsockname()[1])]
            with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as process:
                try:
                    port = int(process.stdout.readline())
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
                        self.assertEqual(client.recv(2), b"ok")
                    self.assertEqual(process.wait(timeout=5), 0)
                finally:
                    if process.poll() is None:
                        process.kill()
