"""Create the first platform administrator from one-time deployment secrets."""

from __future__ import annotations

import os

from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Utilisateur


class Command(BaseCommand):
    help = "Create the initial platform administrator if deployment credentials are set."

    def handle(self, *args: object, **options: object) -> None:
        # Keep bootstrap credentials in the hosting provider's secret store only.
        email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip().casefold()
        password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "")
        name = os.environ.get("BOOTSTRAP_ADMIN_NAME", "Administrateur plateforme").strip()
        if not email and not password:
            self.stdout.write("Initial administrator credentials are not configured; skipped.")
            return
        if not email or not password or not name:
            raise CommandError(
                "Set the bootstrap administrator email, password, and name together."
            )

        existing = Utilisateur.objects.filter(email__iexact=email).first()
        if existing is not None:
            if not existing.is_superuser:
                raise CommandError(
                    "The configured administrator email already belongs to a non-admin."
                )
            self.stdout.write("The initial platform administrator already exists; unchanged.")
            return

        validate_password(password)
        Utilisateur.objects.create_superuser(
            email=email,
            password=password,
            nom=name,
            must_change_password=True,
        )
        self.stdout.write(
            "Initial platform administrator created; change the password at first login."
        )
