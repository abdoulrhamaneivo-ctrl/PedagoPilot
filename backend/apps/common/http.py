"""Small outbound HTTP helpers for explicitly approved external providers."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def _validate_provider_url(url: str, allowed_hosts: Collection[str]) -> None:
    """Require HTTPS to an allowlisted host and standard TLS port."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid provider URL.") from exc

    host = parsed.hostname.lower() if parsed.hostname else None
    if (
        parsed.scheme != "https"
        or host not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
    ):
        raise ValueError("Provider URL must use HTTPS on an approved host.")


class _ApprovedProviderRedirects(HTTPRedirectHandler):
    """Reject provider redirects that leave the same HTTPS host allowlist."""

    def __init__(self, allowed_hosts: Collection[str]) -> None:
        super().__init__()
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)

    def redirect_request(
        self,
        request: Request,
        fp: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> Request | None:
        _validate_provider_url(new_url, self.allowed_hosts)
        return super().redirect_request(request, fp, code, message, headers, new_url)


def open_provider_request(
    request: Request,
    *,
    timeout: float,
    allowed_hosts: Collection[str],
) -> Any:
    """Open an allowlisted HTTPS request and constrain any redirect target."""
    normalized_hosts = frozenset(host.lower() for host in allowed_hosts)
    _validate_provider_url(request.full_url, normalized_hosts)
    opener = build_opener(_ApprovedProviderRedirects(normalized_hosts))
    return opener.open(request, timeout=timeout)
