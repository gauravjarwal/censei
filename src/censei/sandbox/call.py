"""Calls the sandbox from inside its own container. Used by the health check and by tests.

python -m censei.sandbox.call --health
python -m censei.sandbox.call < request.json
"""

import http.client
import socket
import sys

from censei.sandbox.contract import SOCKET


class SocketConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


def main() -> int:
    connection = SocketConnection("sandbox", timeout=60)
    if "--health" in sys.argv:
        connection.request("GET", "/health")
    else:
        body = sys.stdin.buffer.read()
        connection.request("POST", "/run", body, {"Content-Type": "application/json"})
    response = connection.getresponse()
    sys.stdout.write(response.read().decode())
    return 0 if response.status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
