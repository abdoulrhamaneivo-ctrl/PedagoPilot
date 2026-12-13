"""Recipient-scoped in-app alerts and privacy-limited email delivery state."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.common.managers import ScopedManager

_ALERT_TYPES = (
    "IMPORT_A_VERIFIER",
    "IMPORT_BLOQUE",
    "NOUVELLE_SEMAINE",
    "REVISION_A_VALIDER",
    "CONFLIT_REVISION_RESOLU",
    "SEANCES_JOUR_NON_DECLAREES",
    "DECLARATION_EN_RETARD",
    "MODULE_A_SURVEILLER",
    "FIN_MODULE_A_SIGNALER",
    "VOLUME_ATTEINT",
    "DEPASSEMENT_VOLUME",
    "FIN_MODULE_SIGNALEE",
    "MODULE_REOUVERTURE",
    "REPORT_SANS_NOUVELLE_DATE",
    "DEMANDE_RECTIFICATION",
    "SEMAINE_SANS_PROGRAMMATION",
    "DECLARATION_LOT_SIGNEE",
)

_ALERT_EMAIL_STATES = (
    "EN_ATTENTE",
    "ATTENTE_CONFIGURATION",
    "EN_COURS",
    "ENVOYEE",
    "ECHEC",
)


class Alerte(models.Model):
    """An in-app notification linked to exactly one source entity."""

    class Type(models.TextChoices):
        IMPORT_A_VERIFIER = "IMPORT_A_VERIFIER", "Import à vérifier"
        IMPORT_BLOQUE = "IMPORT_BLOQUE", "Import bloqué"
        NOUVELLE_SEMAINE = "NOUVELLE_SEMAINE", "Nouvelle semaine importée"
        REVISION_A_VALIDER = "REVISION_A_VALIDER", "Révision à valider"
        CONFLIT_REVISION_RESOLU = "CONFLIT_REVISION_RESOLU", "Conflit de révision résolu"
        SEANCES_JOUR_NON_DECLAREES = "SEANCES_JOUR_NON_DECLAREES", "Séances du jour non déclarées"
        DECLARATION_EN_RETARD = "DECLARATION_EN_RETARD", "Déclaration en retard"
        MODULE_A_SURVEILLER = "MODULE_A_SURVEILLER", "Module à surveiller"
        FIN_MODULE_A_SIGNALER = "FIN_MODULE_A_SIGNALER", "Fin de module à signaler"
        VOLUME_ATTEINT = "VOLUME_ATTEINT", "Volume atteint"
        DEPASSEMENT_VOLUME = "DEPASSEMENT_VOLUME", "Dépassement du volume"
        FIN_MODULE_SIGNALEE = "FIN_MODULE_SIGNALEE", "Fin de module signalée"
        MODULE_REOUVERTURE = "MODULE_REOUVERTURE", "Module réouvert"
        REPORT_SANS_NOUVELLE_DATE = "REPORT_SANS_NOUVELLE_DATE", "Report sans nouvelle date"
        DEMANDE_RECTIFICATION = "DEMANDE_RECTIFICATION", "Demande de rectification"
        SEMAINE_SANS_PROGRAMMATION = "SEMAINE_SANS_PROGRAMMATION", "Semaine sans programmation"
        DECLARATION_LOT_SIGNEE = "DECLARATION_LOT_SIGNEE", "Déclaration journalière signée"

    class Canal(models.TextChoices):
        IN_APP = "IN_APP", "Dans l’application"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    destinataire = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="alertes_progression",
    )
    module = models.ForeignKey(
        "referentiel.Module",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alertes_progression",
    )
    import_document = models.ForeignKey(
        "imports.ImportDocument",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alertes",
    )
    programmation_version = models.ForeignKey(
        "planning.ProgrammationVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alertes",
    )
    seance = models.ForeignKey(
        "planning.Seance",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alertes",
    )
    declaration = models.ForeignKey(
        "suivi.Declaration",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alertes",
    )
    classe = models.ForeignKey(
        "referentiel.Classe",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alertes",
    )
    type = models.CharField(max_length=40, choices=Type.choices)
    canal = models.CharField(max_length=8, choices=Canal.choices, default=Canal.IN_APP)
    # Payloads are machine-generated summaries only; do not put names, contact
    # details, observations, or other user-authored text here.
    payload = models.JSONField(default=dict, blank=True)
    cle_dedup = models.CharField(max_length=180, unique=True)
    cree_le = models.DateTimeField(default=timezone.now, editable=False)
    lue_le = models.DateTimeField(null=True, blank=True)

    objects: ScopedManager[Alerte] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "alerte_progression"
        ordering = ("-cree_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(type__in=_ALERT_TYPES),
                name="alerte_type_allowed",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        module__isnull=False,
                        import_document__isnull=True,
                        programmation_version__isnull=True,
                        seance__isnull=True,
                        declaration__isnull=True,
                        classe__isnull=True,
                    )
                    | Q(
                        module__isnull=True,
                        import_document__isnull=False,
                        programmation_version__isnull=True,
                        seance__isnull=True,
                        declaration__isnull=True,
                        classe__isnull=True,
                    )
                    | Q(
                        module__isnull=True,
                        import_document__isnull=True,
                        programmation_version__isnull=False,
                        seance__isnull=True,
                        declaration__isnull=True,
                        classe__isnull=True,
                    )
                    | Q(
                        module__isnull=True,
                        import_document__isnull=True,
                        programmation_version__isnull=True,
                        seance__isnull=False,
                        declaration__isnull=True,
                        classe__isnull=True,
                    )
                    | Q(
                        module__isnull=True,
                        import_document__isnull=True,
                        programmation_version__isnull=True,
                        seance__isnull=True,
                        declaration__isnull=False,
                        classe__isnull=True,
                    )
                    | Q(
                        module__isnull=True,
                        import_document__isnull=True,
                        programmation_version__isnull=True,
                        seance__isnull=True,
                        declaration__isnull=True,
                        classe__isnull=False,
                    )
                ),
                name="alerte_exactly_one_subject",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        type__in=(
                            "VOLUME_ATTEINT",
                            "DEPASSEMENT_VOLUME",
                            "FIN_MODULE_A_SIGNALER",
                            "FIN_MODULE_SIGNALEE",
                            "MODULE_REOUVERTURE",
                            "MODULE_A_SURVEILLER",
                        ),
                        module__isnull=False,
                    )
                    | Q(
                        type__in=("IMPORT_A_VERIFIER", "IMPORT_BLOQUE"),
                        import_document__isnull=False,
                    )
                    | Q(
                        type__in=("NOUVELLE_SEMAINE", "REVISION_A_VALIDER"),
                        programmation_version__isnull=False,
                    )
                    | Q(
                        type="CONFLIT_REVISION_RESOLU",
                        seance__isnull=False,
                    )
                    | Q(
                        type="SEANCES_JOUR_NON_DECLAREES",
                        classe__isnull=False,
                    )
                    | Q(
                        type__in=("SEANCES_JOUR_NON_DECLAREES", "DECLARATION_EN_RETARD"),
                        seance__isnull=False,
                    )
                    | Q(
                        type__in=(
                            "DECLARATION_EN_RETARD",
                            "REPORT_SANS_NOUVELLE_DATE",
                            "DEMANDE_RECTIFICATION",
                        ),
                        declaration__isnull=False,
                    )
                    | Q(
                        type="SEMAINE_SANS_PROGRAMMATION",
                        classe__isnull=False,
                    )
                    | Q(
                        type="DECLARATION_LOT_SIGNEE",
                        classe__isnull=False,
                    )
                ),
                name="alerte_subject_matches_type",
            ),
            models.CheckConstraint(
                condition=Q(canal="IN_APP"),
                name="alerte_channel_in_app",
            ),
            models.CheckConstraint(
                condition=Q(lue_le__isnull=True) | Q(lue_le__gte=F("cree_le")),
                name="alerte_read_after_creation",
            ),
            models.CheckConstraint(
                condition=Q(cle_dedup__gt=""),
                name="alerte_dedup_key_required",
            ),
        ]
        indexes = [
            models.Index(fields=("destinataire", "-cree_le"), name="alerte_recipient_time_idx"),
            models.Index(
                fields=("destinataire", "-cree_le"),
                condition=Q(lue_le__isnull=True),
                name="alerte_recipient_unread_idx",
            ),
            models.Index(fields=("module", "-cree_le"), name="alerte_module_time_idx"),
            models.Index(fields=("import_document", "-cree_le"), name="alerte_import_time_idx"),
            models.Index(
                fields=("programmation_version", "-cree_le"), name="alerte_version_time_idx"
            ),
            models.Index(fields=("declaration", "-cree_le"), name="alerte_declaration_time_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.destinataire_id}:{self.type}:{self.pk}"


class AlerteEmail(models.Model):
    """Persisted email outbox state; content and recipient address are not duplicated."""

    class Etat(models.TextChoices):
        EN_ATTENTE = "EN_ATTENTE", "En attente"
        ATTENTE_CONFIGURATION = "ATTENTE_CONFIGURATION", "Configuration requise"
        EN_COURS = "EN_COURS", "En cours"
        ENVOYEE = "ENVOYEE", "Envoyée"
        ECHEC = "ECHEC", "Échec définitif"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    alerte = models.OneToOneField(
        Alerte,
        on_delete=models.PROTECT,
        related_name="livraison_email",
    )
    etat = models.CharField(max_length=24, choices=Etat.choices, default=Etat.EN_ATTENTE)
    tentatives = models.PositiveSmallIntegerField(default=0)
    cree_le = models.DateTimeField(default=timezone.now, editable=False)
    prochaine_tentative_le = models.DateTimeField(null=True, blank=True)
    dernier_essai_le = models.DateTimeField(null=True, blank=True)
    verrou_jusqua = models.DateTimeField(null=True, blank=True)
    envoyee_le = models.DateTimeField(null=True, blank=True)
    code_erreur = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "alerte_email_outbox"
        ordering = ("cree_le", "id")
        constraints = [
            models.CheckConstraint(
                condition=Q(etat__in=_ALERT_EMAIL_STATES),
                name="alerte_email_state_allowed",
            ),
            models.CheckConstraint(
                condition=Q(tentatives__gte=0),
                name="alerte_email_attempts_nonnegative",
            ),
            models.CheckConstraint(
                condition=(
                    Q(etat="ENVOYEE", envoyee_le__isnull=False)
                    | (~Q(etat="ENVOYEE") & Q(envoyee_le__isnull=True))
                ),
                name="alerte_email_sent_timestamp_match",
            ),
            models.CheckConstraint(
                condition=(
                    Q(etat="EN_COURS", verrou_jusqua__isnull=False)
                    | (~Q(etat="EN_COURS") & Q(verrou_jusqua__isnull=True))
                ),
                name="alerte_email_lease_matches_state",
            ),
            models.CheckConstraint(
                condition=(
                    Q(dernier_essai_le__isnull=True, tentatives=0)
                    | Q(dernier_essai_le__isnull=False, tentatives__gt=0)
                ),
                name="alerte_email_attempt_timestamp_match",
            ),
        ]
        indexes = [
            models.Index(
                fields=("prochaine_tentative_le", "cree_le"),
                condition=Q(etat="EN_ATTENTE"),
                name="alerte_email_pending_idx",
            ),
            models.Index(
                fields=("verrou_jusqua", "cree_le"),
                condition=Q(etat="EN_COURS"),
                name="alerte_email_lease_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.alerte_id}:{self.etat}"


class AlerteSeuils(models.Model):
    """Admin-editable alert thresholds with one application-wide record."""

    id = models.CharField(primary_key=True, max_length=12, default="global", editable=False)
    ecart_progression_minutes = models.PositiveIntegerField(default=240)
    sans_declaration_heures = models.PositiveIntegerField(default=48)
    report_sans_rattrapage_jours = models.PositiveIntegerField(default=7)
    modifie_par = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="seuils_alertes_modifies",
    )
    modifie_le = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "alerte_seuils"
        constraints = [
            models.CheckConstraint(
                condition=Q(id="global"),
                name="alert_threshold_singleton_key",
            ),
            models.CheckConstraint(
                condition=Q(
                    ecart_progression_minutes__gte=1,
                    sans_declaration_heures__gte=1,
                    report_sans_rattrapage_jours__gte=1,
                ),
                name="alert_thresholds_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"Seuils d'alerte {self.pk}"
