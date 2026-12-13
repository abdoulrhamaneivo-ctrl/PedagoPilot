"""Password setup and recovery links delivered through the configured SMTP relay."""

from __future__ import annotations

import logging
import math
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.models import Utilisateur

logger = logging.getLogger(__name__)


def password_email_is_configured() -> bool:
    """Return whether an SMTP sender is ready, without checking account existence."""
    return all(
        (
            settings.EMAIL_HOST,
            settings.EMAIL_HOST_USER,
            settings.EMAIL_HOST_PASSWORD,
            settings.DEFAULT_FROM_EMAIL,
            settings.PASSWORD_RESET_URL,
        )
    )


def send_password_setup_email(user: Utilisateur, *, initial: bool = False) -> bool:
    """Send a single-use, expiring setup/reset link; report only delivery success."""
    if not user.is_active or not password_email_is_configured():
        return False

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    separator = "&" if "?" in settings.PASSWORD_RESET_URL else "?"
    url = (
        f"{settings.PASSWORD_RESET_URL}{separator}"
        f"{urlencode({'uid': uid, 'token': token})}"
    )
    subject = "Définir le mot de passe de votre compte PÉDAGO PILOT" if initial else (
        "Réinitialisation de votre mot de passe PÉDAGO PILOT"
    )
    intro = (
        "Votre compte PÉDAGO PILOT vient d’être créé. Choisissez votre mot de passe avec ce lien :"
        if initial
        else "Une demande de réinitialisation a été reçue. Choisissez un nouveau mot de passe :"
    )
    body = (
        f"Bonjour {user.nom},\n\n{intro}\n\n{url}\n\n"
        f"Ce lien ne peut être utilisé qu’une fois et expire après "
        f"{math.ceil(settings.PASSWORD_RESET_TIMEOUT / 60)} minutes. "
        "Si vous n’êtes pas à l’origine de cette demande, ignorez ce message.\n\n"
        "PÉDAGO PILOT — EMSP"
    )
    try:
        return send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        ) == 1
    except Exception as exc:
        logger.warning(
            "Password setup email could not be delivered",
            extra={"user_id": str(user.pk), "exception_type": type(exc).__name__},
        )
        return False
