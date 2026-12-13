"""Authentication, progressive lockout, and short-lived reauthentication."""

from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Any

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.http import HttpRequest
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.accounts.models import Utilisateur
from apps.audit.services import write_audit_entry

# The salt is public; Django's SECRET_KEY provides the signing secret.
_REAUTH_TOKEN_SALT = "pedago-pilot.auth.reauthentication.v1"  # nosec B105


class AuthenticationServiceUnavailable(RuntimeError):
    """Raised when shared cache state is unavailable; authentication fails closed."""


def authenticate_credentials(
    request: HttpRequest,
    email: str,
    password: str,
) -> Utilisateur | None:
    """Verify credentials with a generic failure result and a shared lockout state.

    Failure counters are keyed by a one-way digest of the normalized email and
    source IP. The cache backend is shared Redis in configured environments; if
    it cannot be reached, this service raises rather than bypassing lockout.
    """
    normalized_email = email.strip().casefold()
    ip_address = request.META.get("REMOTE_ADDR", "")
    digest = _login_digest(normalized_email, ip_address)
    account_digest = _login_digest(normalized_email, "")
    failure_key = f"auth:login:fail:{digest}"
    lock_key = f"auth:login:lock:{digest}"
    account_failure_key = f"auth:login:account-fail:{account_digest}"
    account_lock_key = f"auth:login:account-lock:{account_digest}"

    try:
        locked = bool(_cache_get(lock_key)) or bool(_cache_get(account_lock_key))
    except AuthenticationServiceUnavailable:
        _write_login_audit(
            request=request,
            action="AUTH_LOGIN_UNAVAILABLE",
            digest=digest,
        )
        raise
    user: Utilisateur | None
    try:
        user = Utilisateur.objects.get(email=normalized_email)
    except Utilisateur.DoesNotExist:
        user = None

    if user is None:
        password_matches = check_password(password, _dummy_password_hash())
    else:
        password_matches = user.check_password(password)

    # A valid password is always accepted for an active account. Lockout keeps
    # incorrect guesses out, but must not strand the rightful account owner.
    if user is not None and user.is_active and password_matches:
        _cache_delete(failure_key)
        _cache_delete(lock_key)
        _cache_delete(account_failure_key)
        _cache_delete(account_lock_key)
        _write_login_audit(
            request=request,
            action="AUTH_CREDENTIALS_VERIFIED",
            digest=digest,
            actor=user,
        )
        return user

    _write_login_audit(
        request=request,
        action="AUTH_LOGIN_FAILED",
        digest=digest,
    )
    if not locked:
        _record_login_failure(failure_key, lock_key)
        _record_login_failure(account_failure_key, account_lock_key)
    return None


def reauthenticate(request: HttpRequest, password: str) -> str | None:
    """Rotate the current session key and return a password-verified short token."""
    user: Any = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.is_active:
        return None
    if not user.check_password(password):
        _write_user_auth_audit(request, user, "AUTH_REAUTH_FAILED")
        return None

    session = request.session
    session.cycle_key()
    now = timezone.now().timestamp()
    if "_auth_started_at" not in session:
        session["_auth_started_at"] = now
    session["_auth_last_seen_at"] = now
    session.set_expiry(settings.AUTH_SESSION_IDLE_TIMEOUT_SECONDS)
    session.modified = True

    signer = TimestampSigner(salt=_REAUTH_TOKEN_SALT)
    token = signer.sign_object(
        {
            "actor_id": str(user.pk),
            "session_key": session.session_key,
            "purpose": "sensitive_action",
        }
    )
    _write_user_auth_audit(request, user, "AUTH_REAUTH_SUCCEEDED")
    return token


def verify_reauth_token(request: HttpRequest, token: str) -> bool:
    """Verify a reauthentication token for this actor and current session only."""
    user: Any = getattr(request, "user", None)
    if (
        user is None
        or not user.is_authenticated
        or not user.is_active
        or not isinstance(token, str)
        or not token
        or len(token) > 2048
        or request.session.session_key is None
    ):
        return False

    signer = TimestampSigner(salt=_REAUTH_TOKEN_SALT)
    try:
        payload = signer.unsign_object(
            token,
            max_age=min(settings.AUTH_REAUTH_MAX_AGE_SECONDS, 300),
        )
    except (BadSignature, SignatureExpired, TypeError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    return (
        payload.get("actor_id") == str(user.pk)
        and payload.get("session_key") == request.session.session_key
        and payload.get("purpose") == "sensitive_action"
    )


def _login_digest(normalized_email: str, ip_address: str) -> str:
    """Return a non-reversible cache identifier without storing PII."""
    return salted_hmac(
        "accounts.login.lockout",
        f"{normalized_email}\0{ip_address}",
        secret=settings.SECRET_KEY,
    ).hexdigest()


def _write_login_audit(
    *,
    request: HttpRequest,
    action: str,
    digest: str,
    actor: Utilisateur | None = None,
) -> None:
    """Audit a login outcome without storing the submitted email or password."""
    write_audit_entry(
        action=action,
        entity="utilisateur" if actor is not None else "authentification",
        entity_id=actor.pk if actor is not None else uuid.UUID(hex=digest[:32]),
        actor_id=actor.pk if actor is not None else None,
        request_id=_request_id(request),
        ip=_request_ip(request),
        after={"result": "SUCCEEDED" if actor is not None else "FAILED"},
    )


def _write_user_auth_audit(
    request: HttpRequest,
    user: Utilisateur,
    action: str,
) -> None:
    write_audit_entry(
        action=action,
        entity="utilisateur",
        entity_id=user.pk,
        actor_id=user.pk,
        request_id=_request_id(request),
        ip=_request_ip(request),
        after={"result": action.removeprefix("AUTH_REAUTH_")},
    )


def _request_id(request: HttpRequest) -> str:
    request_id = getattr(request, "request_id", None)
    return request_id if isinstance(request_id, str) else ""


def _request_ip(request: HttpRequest) -> str | None:
    ip_address = request.META.get("REMOTE_ADDR")
    return ip_address if isinstance(ip_address, str) and ip_address else None


def _record_login_failure(failure_key: str, lock_key: str) -> None:
    try:
        if not cache.add(
            failure_key,
            1,
            timeout=settings.AUTH_LOGIN_FAILURE_WINDOW_SECONDS,
        ):
            try:
                failure_count = cache.incr(failure_key)
            except ValueError:
                # Counter expired between the add and increment; begin a new window.
                cache.set(
                    failure_key,
                    1,
                    timeout=settings.AUTH_LOGIN_FAILURE_WINDOW_SECONDS,
                )
                failure_count = 1
        else:
            failure_count = 1

        threshold = settings.AUTH_LOGIN_FAILURE_LIMIT
        delays = settings.AUTH_LOGIN_LOCKOUT_DELAYS_SECONDS or (900,)
        if failure_count >= threshold:
            delay_index = min(failure_count - threshold, len(delays) - 1)
            cache.set(lock_key, True, timeout=delays[delay_index])
    except Exception as exc:
        raise AuthenticationServiceUnavailable from exc


def _cache_get(key: str) -> object:
    try:
        return cache.get(key)
    except Exception as exc:
        raise AuthenticationServiceUnavailable from exc


def _cache_delete(key: str) -> None:
    try:
        cache.delete(key)
    except Exception as exc:
        raise AuthenticationServiceUnavailable from exc


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    """Create one process-local Argon2 hash to flatten nonexistent-user timing."""
    return make_password("pedago-pilot-invalid-user-password")
