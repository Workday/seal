"""Tests for services.url_guard (SSRF mitigation for outbound URLs)."""
import socket
from unittest.mock import patch

import pytest

from services.url_guard import UnsafeOutboundURL, validate_outbound_url


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "gopher://example.com/",
    "ftp://example.com/x",
    "http:///no-host",
    "",
])
def test_rejects_non_http_or_hostless_urls(url):
    with pytest.raises(UnsafeOutboundURL):
        validate_outbound_url(url)


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",
    "http://[fe80::1]/",
    "http://0.0.0.0/",
    "http://[::ffff:169.254.169.254]/",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://metadata/",
])
def test_rejects_metadata_and_link_local_targets(url):
    with pytest.raises(UnsafeOutboundURL):
        validate_outbound_url(url)


def test_rejects_hostname_resolving_to_metadata_address():
    fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))]
    with patch("services.url_guard.socket.getaddrinfo", return_value=fake):
        with pytest.raises(UnsafeOutboundURL):
            validate_outbound_url("https://evil.example.com/")


def test_allows_public_https_host():
    fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    with patch("services.url_guard.socket.getaddrinfo", return_value=fake):
        assert validate_outbound_url(" https://api.example.com/v1 ") == "https://api.example.com/v1"


def test_allows_loopback_and_private_for_internal_agents():
    assert validate_outbound_url("http://127.0.0.1:9000/agent") == "http://127.0.0.1:9000/agent"
    assert validate_outbound_url("http://10.0.0.5/agent") == "http://10.0.0.5/agent"


def test_unresolvable_host_is_left_to_the_request_to_fail():
    with patch("services.url_guard.socket.getaddrinfo", side_effect=socket.gaierror("nope")):
        assert validate_outbound_url("https://no-such-host.invalid/") == "https://no-such-host.invalid/"
