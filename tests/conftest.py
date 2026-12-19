"""Keep collection and test runs independent of local Audi configuration."""

import os
import socket
import tempfile
from functools import partial
from inspect import signature
from types import SimpleNamespace

import pytest


@pytest.fixture
def mock_response_writer(monkeypatch):
    """aioresponses 0.7.9 omits the stream writer required by aiohttp 3.14."""
    from aioresponses import core

    if "stream_writer" in signature(core.ClientResponse).parameters:
        response = partial(core.ClientResponse, stream_writer=SimpleNamespace(output_size=0))
        monkeypatch.setattr(core, "ClientResponse", response)


def pytest_configure(config):
    # main and server read configuration at import time, before fixtures run.
    patch = pytest.MonkeyPatch()
    home = tempfile.TemporaryDirectory()
    config.add_cleanup(home.cleanup)
    config.add_cleanup(patch.undo)
    for name in list(os.environ):
        if name.startswith("AUDI_"):
            patch.delenv(name)
    patch.setenv("PYTHON_DOTENV_DISABLED", "1")
    patch.setenv("HOME", home.name)
    patch.setenv("USERPROFILE", home.name)

    def local_only(method):
        def guarded(sock, address):
            # Windows uses a loopback socket pair to wake the asyncio loop.
            if address[0] not in ("127.0.0.1", "::1"):
                raise AssertionError("Unexpected network access in offline tests")
            return method(sock, address)
        return guarded

    def no_dns(*args, **kwargs):
        raise AssertionError("Unexpected DNS lookup in offline tests")

    patch.setattr(socket, "getaddrinfo", no_dns)
    for method in ("connect", "connect_ex"):
        patch.setattr(socket.socket, method, local_only(getattr(socket.socket, method)))
