"""Create an idempotent, development-only PÉDAGO PILOT demo catalog."""

from __future__ import annotations

import os
import uuid
from datetime import date
from typing import Any

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.domain.errors import (
    AccountConflict,
    AssignmentConflict,
    PolicyViolation,
)
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.services.assignments import create_assignment
from apps.accounts.services.users import create_user
from apps.audit.models import AuditLog
from apps.audit.services import write_audit_entry
from apps.referentiel.domain import ReferentielConflict
from apps.referentiel.models import Classe, Enseignant
from apps.referentiel.services import (
    create_annee,
    create_classe,
    create_enseignant,
    create_filiere,
    create_institution,
    create_module,
)


class Command(BaseCommand):
    help = "Create development demo accounts and EP-2 reference data."

    _REQUEST_ID = ""

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--year-start",
            help="Approved start date for the 2026-2027 academic year (YYYY-MM-DD).",
        )
        parser.add_argument(
            "--year-end",
            help="Approved end date for the 2026-2027 academic year (YYYY-MM-DD).",
        )

    def handle(self, *args: Any, **options: Any) -> str | None:
        del args
        if not settings.DEBUG:
            raise CommandError("The demo seed is available only with DEBUG enabled.")

        year_start = self._parse_date(
            options.get("year_start") or os.environ.get("PEDAGO_DEMO_YEAR_START"),
            name="PEDAGO_DEMO_YEAR_START / --year-start",
        )
        year_end = self._parse_date(
            options.get("year_end") or os.environ.get("PEDAGO_DEMO_YEAR_END"),
            name="PEDAGO_DEMO_YEAR_END / --year-end",
        )
        if year_end < year_start:
            raise CommandError("The academic-year end must be on or after its start.")
        if year_start > timezone.localdate():
            raise CommandError(
                "The demo account assignments cannot start in the future; choose an "
                "academic-year start date on or before today."
            )

        self._REQUEST_ID = str(uuid.uuid4())
        try:
            with transaction.atomic():
                admin = self._bootstrap_admin()
                institution = create_institution(
                    actor=admin,
                    nom="EMSP",
                    code="EMSP",
                    aliases=["École Multinationale Supérieure des Postes d'Abidjan"],
                    request_id=self._REQUEST_ID,
                )
                filiere = create_filiere(
                    actor=admin,
                    institution_id=institution.pk,
                    nom="Digitalisation des services",
                    code_faculte="FS MENUM",
                    aliases=["FS MENUM"],
                    request_id=self._REQUEST_ID,
                )
                year = create_annee(
                    actor=admin,
                    libelle="2026-2027",
                    date_debut=year_start,
                    date_fin=year_end,
                    est_courante=False,
                    request_id=self._REQUEST_ID,
                )
                class_l2 = create_classe(
                    actor=admin,
                    filiere_id=filiere.pk,
                    annee_academique_id=year.pk,
                    niveau=Classe.Niveau.L2,
                    promotion="2026-2027",
                    nom="Digitalisation des services 2",
                    aliases=["DSER 2"],
                    request_id=self._REQUEST_ID,
                )
                class_l3 = create_classe(
                    actor=admin,
                    filiere_id=filiere.pk,
                    annee_academique_id=year.pk,
                    niveau=Classe.Niveau.L3,
                    promotion="2026-2027",
                    nom="Digitalisation des services 3",
                    aliases=["DSER 3"],
                    request_id=self._REQUEST_ID,
                )

                # These settings names are resolved at runtime; no credential is embedded here.
                director = self._get_or_create_account(
                    admin,
                    email="directeur@demo.pedago-pilot.test",
                    name="Directeur Demo",
                    role=Utilisateur.Role.DIRECTEUR,
                    password_env="PEDAGO_DEMO_DIRECTOR_PASSWORD",  # nosec B106
                )
                delegate_l2 = self._get_or_create_account(
                    admin,
                    email="delegue-l2@demo.pedago-pilot.test",
                    name="Délégué L2 Demo",
                    role=Utilisateur.Role.DELEGUE,
                    password_env="PEDAGO_DEMO_DELEGATE_L2_PASSWORD",  # nosec B106
                )
                delegate_l3 = self._get_or_create_account(
                    admin,
                    email="delegue-l3@demo.pedago-pilot.test",
                    name="Délégué L3 Demo",
                    role=Utilisateur.Role.DELEGUE,
                    password_env="PEDAGO_DEMO_DELEGATE_L3_PASSWORD",  # nosec B106
                )

                create_assignment(
                    actor=admin,
                    user_id=director.pk,
                    role=Affectation.Role.DIRECTEUR,
                    date_debut=year_start,
                    institution_id=institution.pk,
                    request_id=self._REQUEST_ID,
                )
                create_assignment(
                    actor=admin,
                    user_id=delegate_l2.pk,
                    role=Affectation.Role.DELEGUE,
                    date_debut=year_start,
                    classe_id=class_l2.pk,
                    request_id=self._REQUEST_ID,
                )
                create_assignment(
                    actor=admin,
                    user_id=delegate_l3.pk,
                    role=Affectation.Role.DELEGUE,
                    date_debut=year_start,
                    classe_id=class_l3.pk,
                    request_id=self._REQUEST_ID,
                )

                teacher_ndri = create_enseignant(
                    actor=admin,
                    titre="Dr",
                    nom_complet="N'DRI",
                    aliases=["N’DRI", "N DRI"],
                    statut=Enseignant.Statut.CONFIRME,
                    request_id=self._REQUEST_ID,
                )
                teacher_sissoko = create_enseignant(
                    actor=admin,
                    titre="M.",
                    nom_complet="SISSOKO O.",
                    aliases=["Sissoko O"],
                    statut=Enseignant.Statut.CONFIRME,
                    request_id=self._REQUEST_ID,
                )
                create_module(
                    actor=admin,
                    class_id=class_l3.pk,
                    semestre=5,
                    code="DEMO-S5-GPM",
                    intitule_officiel="Gestion de projet en marketing",
                    volume_minutes=60 * 60,
                    enseignant_ids=[teacher_ndri.pk],
                    request_id=self._REQUEST_ID,
                )
                create_module(
                    actor=admin,
                    class_id=class_l3.pk,
                    semestre=5,
                    code="DEMO-S5-DN",
                    intitule_officiel="Droit du numérique",
                    volume_minutes=40 * 60,
                    enseignant_ids=[teacher_sissoko.pk],
                    request_id=self._REQUEST_ID,
                )
        except (
            AccountConflict,
            AssignmentConflict,
            IntegrityError,
            PolicyViolation,
            ReferentielConflict,
        ) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "Demo referentials are ready. Classes remain inactive until "
                "an admin activates one. "
                "Module codes marked DEMO have fictitious volumes."
            )
        )
        return None

    def _bootstrap_admin(self) -> Utilisateur:
        email = "admin@demo.pedago-pilot.test"
        existing = Utilisateur.objects.filter(email=email).first()
        if existing is not None:
            self._validate_account(existing, role=Utilisateur.Role.ADMIN_PLATEFORME)
            return existing

        password = self._required_password("PEDAGO_DEMO_ADMIN_PASSWORD")
        admin = Utilisateur(
            email=email,
            nom="Admin plateforme Demo",
            role=Utilisateur.Role.ADMIN_PLATEFORME,
            est_actif=True,
        )
        self._validate_password(password, admin)
        admin.set_password(password)
        admin.save(force_insert=True)
        write_audit_entry(
            actor_type=AuditLog.ActorType.SYSTEM,
            action="DEMO_SEED_ADMIN_CREATED",
            entity="utilisateur",
            entity_id=admin.pk,
            request_id=self._REQUEST_ID,
            after={"role": admin.role, "est_actif": True},
        )
        return admin

    def _get_or_create_account(
        self,
        admin: Utilisateur,
        *,
        email: str,
        name: str,
        role: str,
        password_env: str,
    ) -> Utilisateur:
        normalized_email = email.casefold()
        existing = Utilisateur.objects.filter(email=normalized_email).first()
        if existing is not None:
            self._validate_account(existing, role=role)
            return existing
        return create_user(
            actor=admin,
            email=normalized_email,
            nom=name,
            role=role,
            password=self._required_password(password_env),
            request_id=self._REQUEST_ID,
        )

    @staticmethod
    def _validate_account(user: Utilisateur, *, role: str) -> None:
        if user.role != role or not user.is_active:
            raise CommandError(
                f"Existing demo account {user.email} is inactive or has a different role."
            )

    @staticmethod
    def _validate_password(password: str, user: Utilisateur) -> None:
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            raise CommandError("The demo password does not meet the password policy.") from exc

    @staticmethod
    def _required_password(environment_name: str) -> str:
        password = os.environ.get(environment_name, "")
        if not password:
            raise CommandError(
                f"Set {environment_name} for each demo account that must be created."
            )
        return password

    @staticmethod
    def _parse_date(value: str | None, *, name: str) -> date:
        if not value:
            raise CommandError(f"Set {name}; the demo seed does not assume academic-year dates.")
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise CommandError(f"{name} must use YYYY-MM-DD format.") from exc
