# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Local-only transport for the Isaac Go2 protocol (length-prefixed JSON).

Unix domain socket (default) or 127.0.0.1 TCP. No pickle, no network
fallback; the endpoint is validated loopback-only at both ends.
"""

from __future__ import annotations

import socket
import time

from dimos.simulation.isaac_go2 import protocol

INCOMPLETE_DETAILS = ("incomplete frame", "incomplete length prefix")


class TransportError(RuntimeError):
    pass


def parse_endpoint(endpoint: str) -> tuple[str, str | int]:
    """Validate a simulation endpoint; reject anything non-local."""
    if endpoint.startswith("unix://"):
        path = endpoint[len("unix://"):]
        if not path.startswith("/"):
            raise TransportError("unix endpoint must be an absolute path")
        return ("unix", path)
    host, _, port = endpoint.partition(":")
    if host not in ("127.0.0.1", "localhost"):
        raise TransportError("simulation endpoint must be loopback-only "
                             "(unix:// or 127.0.0.1)")
    if not port.isdigit() or not (0 < int(port) < 65536):
        raise TransportError(f"invalid loopback port {port!r}")
    return ("tcp", int(port))


class UnixSocketClient:
    """Blocking client link; one frame per send/recv call."""

    def __init__(self, endpoint: str, connect_timeout_s: float = 2.0) -> None:
        self._kind, target = parse_endpoint(endpoint)
        if self._kind == "unix":
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        else:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._sock.settimeout(connect_timeout_s)
            if self._kind == "unix":
                self._sock.connect(str(target))
            else:
                self._sock.connect(("127.0.0.1", int(target)))
        except OSError as exc:
            self._sock.close()
            self._sock = None  # type: ignore[assignment]
            raise TransportError(f"cannot connect to {endpoint}: {exc}") from exc
        self._buffer = b""

    def send(self, message: dict) -> None:
        if self._sock is None:
            raise TransportError("connection closed")
        try:
            self._sock.sendall(protocol.encode_frame(message))
        except OSError as exc:
            raise TransportError(f"send failed: {exc}") from exc

    def recv(self, timeout_s: float) -> dict | None:
        """Return one frame, None on timeout; raises TransportError on close."""
        if self._sock is None:
            raise TransportError("connection closed")
        deadline = time.monotonic() + max(timeout_s, 0.0)
        while True:
            if self._buffer:
                try:
                    message, self._buffer = protocol.decode_at(self._buffer)
                    return message
                except protocol.ProtocolError as exc:
                    if exc.detail not in INCOMPLETE_DETAILS:
                        raise TransportError(str(exc)) from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(65536)
            except TimeoutError:
                return None
            except OSError as exc:
                raise TransportError(f"recv failed: {exc}") from exc
            if not chunk:
                raise TransportError("connection closed")
            self._buffer += chunk

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None  # type: ignore[assignment]


class LoopbackLink:
    """Deterministic in-memory duplex link for unit tests (no sockets)."""

    def __init__(self) -> None:
        self.client_out: list[dict] = []
        self.server_out: list[dict] = []

    # client side
    def send(self, message: dict) -> None:
        self.client_out.append(protocol.decode_frame(protocol.encode_frame(message)))

    def take_client_frame(self) -> dict | None:
        return self.client_out.pop(0) if self.client_out else None

    # server side (tests drive the core directly)
    def push_server_frame(self, message: dict) -> None:
        self.server_out.append(message)

    def take_server_frame(self) -> dict | None:
        return self.server_out.pop(0) if self.server_out else None
