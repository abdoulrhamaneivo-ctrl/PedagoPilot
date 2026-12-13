from __future__ import annotations

from unittest.mock import patch
from urllib.request import Request

import pytest

from apps.common.http import open_provider_request


def test_provider_request_uses_approved_https_host_and_redirect_guard() -> None:
    request = Request("https://api.deepseek.com/v1/chat/completions")
    response = object()
    with patch("apps.common.http.build_opener") as build_opener:
        opener = build_opener.return_value
        opener.open.return_value = response

        result = open_provider_request(
            request,
            timeout=12,
            allowed_hosts={"api.deepseek.com"},
        )

    assert result is response
    opener.open.assert_called_once_with(request, timeout=12)
    redirect_guard = build_opener.call_args.args[0]
    same_host = redirect_guard.redirect_request(
        request,
        None,
        307,
        "Temporary Redirect",
        {},
        "https://api.deepseek.com/v1/next",
    )
    assert same_host is not None
    with pytest.raises(ValueError, match="approved host"):
        redirect_guard.redirect_request(
            request,
            None,
            307,
            "Temporary Redirect",
            {},
            "https://attacker.invalid/collect",
        )
    with pytest.raises(ValueError, match="approved host"):
        redirect_guard.redirect_request(
            request,
            None,
            307,
            "Temporary Redirect",
            {},
            "http://api.deepseek.com/cleartext",
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://api.deepseek.com/v1/chat/completions",
        "https://attacker.invalid/v1/chat/completions",
        "https://user:pass@api.deepseek.com/v1/chat/completions",
        "https://api.deepseek.com:8443/v1/chat/completions",
    ],
)
def test_provider_request_rejects_unapproved_urls_before_network(url: str) -> None:
    with patch("apps.common.http.build_opener") as build_opener:
        with pytest.raises(ValueError):
            open_provider_request(
                Request(url),
                timeout=12,
                allowed_hosts={"api.deepseek.com"},
            )
    build_opener.assert_not_called()
