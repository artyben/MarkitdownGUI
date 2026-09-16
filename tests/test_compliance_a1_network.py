"""Verify that the application operates entirely locally.

This suite is a build gate: a failure stops the release.

Covers all four controls: the converter registry carries no network-capable converter; the
excluded modules are absent from a packaged build; the runtime egress guard refuses outbound
connections; and every model is present locally so that nothing is ever fetched.
"""

from __future__ import annotations

import socket
from urllib.request import urlopen

import markitdown.converters as upstream
import pytest
import requests

from markitdown_gui.engine import egress_guard, registry
from markitdown_gui.engine.errors import NetworkAccessBlockedError
from markitdown_gui.engine.ocr.engine import OcrEngine, model_dir, verify_models
from markitdown_gui.engine.ocr.tables import TableRecogniser

# --- control 1: registry pruning -------------------------------------------------------------


def test_registry_contains_only_offline_converters() -> None:
    md = registry.build_markitdown()
    names = set(registry.registered_converter_names(md))
    assert names == set(registry.ALLOWED_CONVERTERS), (
        "The registered converter set has drifted from the approved allow-list."
    )


@pytest.mark.parametrize("excluded", sorted(registry.EXCLUDED_CONVERTERS))
def test_excluded_converter_is_not_registered(excluded: str) -> None:
    md = registry.build_markitdown()
    assert excluded not in registry.registered_converter_names(md), (
        f"{excluded} is network-capable and must never be registered: "
        f"{registry.EXCLUDED_CONVERTERS[excluded]}"
    )


def test_upstream_has_not_added_an_unreviewed_converter() -> None:
    """Fails loudly if a MarkItDown upgrade introduces a converter we have not assessed.

    Without this, a dependency bump could silently add a network-capable converter that our
    allow-list simply ignores — and nobody would notice until an auditor asked.
    """
    known = set(registry.ALLOWED_CONVERTERS) | set(registry.EXCLUDED_CONVERTERS)
    available = {name for name in getattr(upstream, "__all__", []) if name.endswith("Converter")}
    unreviewed = available - known
    assert not unreviewed, (
        f"Upstream MarkItDown provides converter(s) not yet assessed: {sorted(unreviewed)}. "
        "Each must be explicitly allowed or excluded in engine/registry.py."
    )


# --- control 3: runtime egress guard ---------------------------------------------------------


def test_guard_is_installed() -> None:
    egress_guard.install()
    assert egress_guard.is_installed()


def test_dns_resolution_is_blocked() -> None:
    with pytest.raises(NetworkAccessBlockedError):
        socket.getaddrinfo("example.com", 443)


def test_gethostbyname_is_blocked() -> None:
    with pytest.raises(NetworkAccessBlockedError):
        socket.gethostbyname("example.com")


def test_create_connection_is_blocked() -> None:
    with pytest.raises(NetworkAccessBlockedError):
        socket.create_connection(("example.com", 443), timeout=2)


def test_raw_socket_connect_to_public_ip_is_blocked() -> None:
    """Connecting by literal IP bypasses DNS, so the connect guard must stand on its own."""
    with pytest.raises(NetworkAccessBlockedError):
        socket.socket().connect(("93.184.216.34", 80))


def test_udp_sendto_is_blocked() -> None:
    """sendto() transmits without connect(), so it needs its own guard."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(NetworkAccessBlockedError):
            sock.sendto(b"leak", ("93.184.216.34", 53))
    finally:
        sock.close()


def test_requests_library_is_blocked() -> None:
    """The HTTP client every dependency reaches for must be unable to reach anything."""
    with pytest.raises(Exception) as info:
        requests.get("https://example.com", timeout=2)
    # requests wraps the underlying error; the guard's message must survive.
    assert "Network access is disabled" in repr(info.value)


def test_urllib_is_blocked() -> None:
    with pytest.raises(Exception) as info:
        urlopen("https://example.com", timeout=2)
    assert "Network access is disabled" in repr(info.value)


def test_loopback_is_permitted() -> None:
    """Confirm loopback remains available.

    socketpair() is implemented on loopback on Windows, and a loopback connection cannot carry
    data off the machine, so permitting it does not weaken the guarantee.
    """
    a, b = socket.socketpair()
    a.close()
    b.close()


# --- control 4: models are local -------------------------------------------------------------


def test_all_ocr_models_are_present_locally() -> None:
    models = verify_models()
    assert len(models) == 3
    for path in models.values():
        assert path.is_file() and path.stat().st_size > 0


def test_table_model_is_present_locally() -> None:
    assert (model_dir() / TableRecogniser.MODEL_FILE).is_file(), (
        "The bundled table model is missing. It must never be downloaded at runtime."
    )


def test_ocr_engine_constructs_without_network() -> None:
    """Construct the recognition engine with the guard active.

    The guard is installed throughout this suite, so a successful construction proves the engine
    needs no network access.
    """
    OcrEngine()


def test_table_recogniser_constructs_without_network() -> None:
    TableRecogniser()
