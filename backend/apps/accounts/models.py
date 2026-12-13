from __future__ import annotations

import uuid
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.common.managers import ScopedManager


class UtilisateurManager(BaseUserManager["Utilisateur"]):
    """Manager for email-authenticated users."""

    use_in_migrations = True

    @staticmethod
    def _normalize_email(email: str) -> str:
        return BaseUserManager.normalize_email(email).strip().casefold()

    def create_user(
        self,
        email: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> Utilisateur:
        if not email:
            raise ValueError("An email address is required.")
        user = self.model(email=self._normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def get_by_natural_key(self, username: str | None) -> Utilisateur:
        return self.get(email__iexact=username)

    def create_superuser(
        self,
        email: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> Utilisateur:
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("est_actif", True)
        extra_fields.setdefault("role", Utilisateur.Role.ADMIN_PLATEFORME)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("A superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("A superuser must have is_superuser=True.")
        return self.create_user(email, password, **extra_fields)


class Utilisateur(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        DIRECTEUR = "DIRECTEUR", "Directeur"
        DELEGUE = "DELEGUE", "Délégué"
        ADMIN_PLATEFORME = "ADMIN_PLATEFORME", "Administrateur plateforme"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # auth.E003 requires unique=True for USERNAME_FIELD; Lower() also blocks case variants.
    email = models.EmailField(max_length=254, unique=True)
    nom = models.CharField(max_length=255)
    telephone = models.CharField(max_length=32, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices)
    est_actif = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=False)
    mfa_active = models.BooleanField(default=False)
    last_login = models.DateTimeField(
        blank=True,
        null=True,
        db_column="dernier_login",
        verbose_name="dernier login",
    )
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects: UtilisateurManager = UtilisateurManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["nom"]

    class Meta:
        db_table = "utilisateur"
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="utilisateur_email_ci_uniq",
            ),
        ]
        indexes = [models.Index(fields=("role", "est_actif"), name="user_role_active_idx")]

    @property
    def is_active(self) -> bool:
        """Expose the project's French active flag to Django's auth framework."""
        return self.est_actif

    @is_active.setter
    def is_active(self, value: bool) -> None:
        self.est_actif = value

    def __str__(self) -> str:
        return self.email


class Affectation(models.Model):
    class Role(models.TextChoices):
        DIRECTEUR = "DIRECTEUR", "Directeur"
        DELEGUE = "DELEGUE", "Délégué"
        ADMIN_PLATEFORME = "ADMIN_PLATEFORME", "Administrateur plateforme"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    utilisateur = models.ForeignKey(
        "accounts.Utilisateur",
        on_delete=models.PROTECT,
        related_name="affectations",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    classe = models.ForeignKey(
        "referentiel.Classe",
        on_delete=models.PROTECT,
        related_name="affectations",
        null=True,
        blank=True,
    )
    filiere = models.ForeignKey(
        "referentiel.Filiere",
        on_delete=models.PROTECT,
        related_name="affectations",
        null=True,
        blank=True,
    )
    institution = models.ForeignKey(
        "referentiel.Institution",
        on_delete=models.PROTECT,
        related_name="affectations",
        null=True,
        blank=True,
    )
    date_debut = models.DateField()
    date_fin = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects: ScopedManager[Affectation] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "affectation"
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "utilisateur",
                    "role",
                    "classe",
                    "filiere",
                    "institution",
                    "date_debut",
                ),
                nulls_distinct=False,
                name="affectation_target_start_uniq",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        role="ADMIN_PLATEFORME",
                        classe__isnull=True,
                        filiere__isnull=True,
                        institution__isnull=True,
                    )
                    | Q(
                        role="DIRECTEUR",
                        classe__isnull=False,
                        filiere__isnull=True,
                        institution__isnull=True,
                    )
                    | Q(
                        role="DIRECTEUR",
                        classe__isnull=True,
                        filiere__isnull=False,
                        institution__isnull=True,
                    )
                    | Q(
                        role="DIRECTEUR",
                        classe__isnull=True,
                        filiere__isnull=True,
                        institution__isnull=False,
                    )
                    | Q(
                        role="DELEGUE",
                        classe__isnull=False,
                        filiere__isnull=True,
                        institution__isnull=True,
                    )
                ),
                name="affectation_role_scope_consistent",
            ),
            models.CheckConstraint(
                condition=~Q(role="DELEGUE") | Q(classe__isnull=False),
                name="affectation_delegate_requires_class",
            ),
            models.CheckConstraint(
                condition=Q(date_fin__isnull=True) | Q(date_fin__gte=F("date_debut")),
                name="affectation_date_range_valid",
            ),
            models.UniqueConstraint(
                fields=("classe",),
                condition=Q(role="DELEGUE", date_fin__isnull=True),
                name="one_open_delegate_per_class",
            ),
        ]
        indexes = [
            models.Index(fields=("utilisateur", "date_debut"), name="aff_user_start_idx"),
            models.Index(fields=("filiere",), name="aff_filiere_idx"),
            models.Index(fields=("institution",), name="aff_institution_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.role}:{self.utilisateur_id}"
