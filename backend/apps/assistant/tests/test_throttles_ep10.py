"""IP-throttle forwarding-chain trust tests for EP-10."""

from __future__ import annotations

import pytest
from django.test import RequestFactory, override_settings

from apps.assistant.api.throttles import AssistantIPThrottle


@pytest.mark.rule("RG-39")
def test_ip_throttle_ignores_forwarded_for_from_untrusted_peer() -> None:
    request = RequestFactory().get(
        "/api/v1/assistant/conversations",
        REMOTE_ADDR="198.51.100.8",
        HTTP_X_FORWARDED_FOR="203.0.113.99",
    )

    with override_settings(ASSISTANT_TRUSTED_PROXY_IPS=("10.0.0.2",)):
        assert AssistantIPThrottle().get_ident(request) == "198.51.100.8"


@pytest.mark.rule("RG-39")
def test_ip_throttle_walks_trusted_forwarding_chain_from_the_right() -> None:
    request = RequestFactory().get(
        "/api/v1/assistant/conversations",
        REMOTE_ADDR="10.0.0.2",
        HTTP_X_FORWARDED_FOR="198.51.100.99, 203.0.113.10, 10.0.0.1",
    )

    with override_settings(ASSISTANT_TRUSTED_PROXY_IPS=("10.0.0.1", "10.0.0.2")):
        # The rightmost non-proxy address is the observed client address; a
        # forged value farther left in XFF cannot select a separate bucket.
        assert AssistantIPThrottle().get_ident(request) == "203.0.113.10"


@pytest.mark.rule("RG-39")
@pytest.mark.parametrize(
    "forwarded",
    ["not-an-ip", "203.0.113.10, invalid", ",203.0.113.10", "1.2.3.4,"],
)
def test_ip_throttle_uses_remote_addr_for_malformed_forwarded_chain(forwarded: str) -> None:
    request = RequestFactory().get(
        "/api/v1/assistant/conversations",
        REMOTE_ADDR="10.0.0.2",
        HTTP_X_FORWARDED_FOR=forwarded,
    )

    with override_settings(ASSISTANT_TRUSTED_PROXY_IPS=("10.0.0.2",)):
        assert AssistantIPThrottle().get_ident(request) == "10.0.0.2"


@pytest.mark.rule("RG-39")
def test_ip_throttle_uses_remote_addr_when_forwarding_chain_is_too_long() -> None:
    request = RequestFactory().get(
        "/api/v1/assistant/conversations",
        REMOTE_ADDR="10.0.0.2",
        HTTP_X_FORWARDED_FOR=",".join(["203.0.113.10"] * 33),
    )

    with override_settings(ASSISTANT_TRUSTED_PROXY_IPS=("10.0.0.2",)):
        assert AssistantIPThrottle().get_ident(request) == "10.0.0.2"
