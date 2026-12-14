"""Transactional creation, scoped reads, periodic rules, and email outbox."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.http import Http404
from django.utils import timezone

from apps.accounts.models import Utilisateur
from apps.accounts.scope import build_scope, system_scope
from apps.alerts.domain import (
    aware_session_end,
    is_due_after,
    monday_for,
    requires_email,
    stable_deduplication_key,
)
from apps.alerts.models import Alerte, AlerteEmail
from apps.alerts.selectors import (
    active_class_recipients,
    active_classes_for_current_year,
    configured_calendars_for_day,
    current_reports_without_makeup,
    current_unreported_occurrences,
    has_official_programming_overlapping,
    lock_alerte,
    lock_email_delivery,
    select_alertes,
)
from apps.planning.models import ProgrammationVersion
from apps.referentiel.models import Classe
from apps.suivi.domain import BUSINESS_TIME_ZONE


class AlerteValidationError(ValueError):
    """Raised when an alert payload, subject, or deduplication key is invalid."""


_SUBJECT_FIELDS = {
    "module": "module_id",
    "import_document": "import_document_id",
    "programmation_version": "programmation_version_id",
    "seance": "seance_id",
    "declaration": "declaration_id",
    "classe": "classe_id",
}
_ALLOWED_PAYLOAD_FIELDS = {
    "heures_effectuees_min",
    "heures_restantes_min",
    "nombre_seances",
    "numero_semaine",
    "date_reference",
    "periode_debut",
    "periode_fin",
}
_TYPE_SUBJECT = {
    Alerte.Type.IMPORT_A_VERIFIER: "import_document",
    Alerte.Type.IMPORT_BLOQUE: "import_document",
    Alerte.Type.NOUVELLE_SEMAINE: "programmation_version",
    Alerte.Type.REVISION_A_VALIDER: "programmation_version",
    Alerte.Type.CONFLIT_REVISION_RESOLU: "seance",
    Alerte.Type.SEANCES_JOUR_NON_DECLAREES: None,
    Alerte.Type.DECLARATION_EN_RETARD: None,
    Alerte.Type.MODULE_A_SURVEILLER: "module",
    Alerte.Type.FIN_MODULE_A_SIGNALER: "module",
    Alerte.Type.VOLUME_ATTEINT: "module",
    Alerte.Type.DEPASSEMENT_VOLUME: "module",
    Alerte.Type.FIN_MODULE_SIGNALEE: "module",
    Alerte.Type.MODULE_REOUVERTURE: "module",
    Alerte.Type.REPORT_SANS_NOUVELLE_DATE: "declaration",
    Alerte.Type.DEMANDE_RECTIFICATION: "declaration",
    Alerte.Type.SEMAINE_SANS_PROGRAMMATION: "classe",
    Alerte.Type.DECLARATION_LOT_SIGNEE: "classe",
}
_EMAIL_SUBJECT = "Nouvelle notification Pédago Pilot"
_EMAIL_BODY = (
    "Vous avez une nouvelle notification dans Pédago Pilot. "
    "Connectez-vous à votre compte pour la consulter."
)


def _validated_payload(payload: Mapping[str, object]) -> dict[str, int | str]:
    if not isinstance(payload, Mapping) or set(payload) - _ALLOWED_PAYLOAD_FIELDS:
        raise AlerteValidationError("Alert payload contains unsupported fields.")
    clean: dict[str, int | str] = {}
    for key, value in payload.items():
        if key in {"date_reference", "periode_debut", "periode_fin"}:
            if not isinstance(value, str):
                raise AlerteValidationError("date_reference must be an ISO date.")
            try:
                parsed = date.fromisoformat(value)
            except ValueError as exc:
                raise AlerteValidationError("date_reference must be an ISO date.") from exc
            if parsed.isoformat() != value:
                raise AlerteValidationError("date_reference must be an ISO date.")
            clean[key] = value
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise AlerteValidationError("Alert counters must be non-negative integers.")
        if key == "numero_semaine" and not 1 <= value <= 53:
            raise AlerteValidationError("numero_semaine must be explicit and between 1 and 53.")
        clean[key] = value
    if ("periode_debut" in clean) != ("periode_fin" in clean):
        raise AlerteValidationError("A period payload requires both explicit dates.")
    if "periode_debut" in clean:
        period_start = clean["periode_debut"]
        period_end = clean["periode_fin"]
        if (
            isinstance(period_start, str)
            and isinstance(period_end, str)
            and period_start > period_end
        ):
            raise AlerteValidationError("The period start must not follow the period end.")
    return clean


def _email_is_enabled() -> bool:
    return bool(getattr(settings, "ALERT_EMAIL_ENABLED", False)) and bool(
        getattr(settings, "DEFAULT_FROM_EMAIL", "")
    )


def _enqueue_email(delivery_id: UUID) -> None:
    """Best-effort post-commit dispatch; the beat sweep is the durable fallback."""
    try:
        from apps.alerts.tasks import deliver_alert_email

        deliver_alert_email.delay(str(delivery_id))
    except Exception:
        # Do not let a broker outage turn a committed business action into an
        # apparent HTTP failure. The periodic outbox sweep will retry it.
        return


def _create_email_outbox(alert: Alerte) -> AlerteEmail:
    state = (
        AlerteEmail.Etat.EN_ATTENTE
        if _email_is_enabled()
        else AlerteEmail.Etat.ATTENTE_CONFIGURATION
    )
    delivery, _created = AlerteEmail.objects.get_or_create(
        alerte=alert,
        defaults={"etat": state},
    )
    if state == AlerteEmail.Etat.EN_ATTENTE:
        transaction.on_commit(partial(_enqueue_email, delivery.pk))
    return delivery


def creer_alerte(
    *,
    destinataire_id: UUID,
    type_alerte: str,
    payload: Mapping[str, object],
    cle_dedup: str,
    module_id: UUID | None = None,
    import_document_id: UUID | None = None,
    programmation_version_id: UUID | None = None,
    seance_id: UUID | None = None,
    declaration_id: UUID | None = None,
    classe_id: UUID | None = None,
    email: bool | None = None,
) -> Alerte:
    """Create one minimized, correctly-targeted alert and optional email outbox."""
    if type_alerte not in Alerte.Type.values:
        raise AlerteValidationError("Unsupported alert type.")
    if not isinstance(cle_dedup, str) or not cle_dedup.strip() or len(cle_dedup) > 180:
        raise AlerteValidationError("cle_dedup must be non-blank and at most 180 characters.")
    clean_payload = _validated_payload(payload)
    subjects = {
        "module_id": module_id,
        "import_document_id": import_document_id,
        "programmation_version_id": programmation_version_id,
        "seance_id": seance_id,
        "declaration_id": declaration_id,
        "classe_id": classe_id,
    }
    provided = [field for field, value in subjects.items() if value is not None]
    if len(provided) != 1:
        raise AlerteValidationError("An alert must reference exactly one source entity.")
    target_field = _TYPE_SUBJECT[Alerte.Type(type_alerte)]
    expected_db_field = _SUBJECT_FIELDS.get(target_field) if target_field is not None else None
    if target_field is not None and provided[0] != expected_db_field:
        raise AlerteValidationError("The alert type does not match its source entity.")
    if target_field is None and provided[0] not in {"classe_id", "seance_id"}:
        raise AlerteValidationError("The alert type does not match its source entity.")
    if email is None:
        email = requires_email(type_alerte)
    if email and not requires_email(type_alerte):
        raise AlerteValidationError("Email is not an allowed channel for this alert type.")

    values: dict[str, Any] = {field: value for field, value in subjects.items()}
    values.update(
        destinataire_id=destinataire_id,
        type=type_alerte,
        canal=Alerte.Canal.IN_APP,
        payload=clean_payload,
        cle_dedup=cle_dedup,
    )
    with transaction.atomic():
        existing = Alerte.unscoped.filter(cle_dedup=cle_dedup).first()
        if existing is not None:
            expected = {
                **{field: value for field, value in subjects.items()},
                "destinataire_id": destinataire_id,
                "type": type_alerte,
                "payload": clean_payload,
            }
            if any(getattr(existing, field) != value for field, value in expected.items()):
                raise AlerteValidationError(
                    "The alert deduplication key was reused with other content."
                )
            if email:
                _create_email_outbox(existing)
            return existing
        try:
            alert = Alerte.unscoped.create(**values)
        except IntegrityError as exc:
            existing_after_race = Alerte.unscoped.filter(cle_dedup=cle_dedup).first()
            if existing_after_race is None:
                raise
            expected = {
                **{field: value for field, value in subjects.items()},
                "destinataire_id": destinataire_id,
                "type": type_alerte,
                "payload": clean_payload,
            }
            if any(
                getattr(existing_after_race, field) != value for field, value in expected.items()
            ):
                raise AlerteValidationError(
                    "The alert deduplication key was reused with other content."
                ) from exc
            alert = existing_after_race
        if email:
            _create_email_outbox(alert)
        return alert


def _recipient_ids(
    classe: Classe,
    *,
    roles: set[Utilisateur.Role],
    on_date: date | None = None,
) -> tuple[UUID, ...]:
    effective_date = on_date or timezone.localdate(timezone=BUSINESS_TIME_ZONE)
    return active_class_recipients(
        classe_id=classe.pk,
        filiere_id=classe.filiere_id,
        institution_id=classe.filiere.institution_id,
        roles=roles,
        on_date=effective_date,
    )


def notifier_import(document: Any) -> tuple[Alerte, ...]:
    """Notify the importer and alert Admins about unmatched official modules."""
    type_by_state = {
        "NEEDS_REVIEW": Alerte.Type.IMPORT_A_VERIFIER,
        "BLOCKED": Alerte.Type.IMPORT_BLOQUE,
    }
    type_alerte = type_by_state.get(document.etat)
    if type_alerte is None or not document.importe_par.is_active:
        return ()
    alerts = [
        creer_alerte(
            destinataire_id=document.importe_par_id,
            type_alerte=type_alerte,
            payload={},
            cle_dedup=stable_deduplication_key(type_alerte, document.pk),
            import_document_id=document.pk,
        )
    ]
    anomalies = document.anomalies_json if isinstance(document.anomalies_json, list) else []
    unmatched_modules = sum(
        1
        for item in anomalies
        if isinstance(item, Mapping) and item.get("code") == "V05_UNMATCHED_MODULE"
    )
    if document.etat == "NEEDS_REVIEW" and unmatched_modules:
        administrators = Utilisateur.objects.filter(
            est_actif=True,
            role=Utilisateur.Role.ADMIN_PLATEFORME,
        ).order_by("pk")
        for administrator in administrators:
            alerts.append(
                creer_alerte(
                    destinataire_id=administrator.pk,
                    type_alerte=Alerte.Type.IMPORT_A_VERIFIER,
                    # Keep the alert stable across re-reviews: a changed count
                    # would otherwise reuse the same idempotency key.
                    payload={},
                    cle_dedup=stable_deduplication_key(
                        Alerte.Type.IMPORT_A_VERIFIER,
                        document.pk,
                        "admin-module-review",
                        administrator.pk,
                    ),
                    import_document_id=document.pk,
                )
            )
    return tuple(alerts)


def notifier_revision_a_valider(version: ProgrammationVersion) -> tuple[Alerte, ...]:
    """Notify every active director assigned to the revision's class scope."""
    if version.statut != ProgrammationVersion.Statut.A_VALIDER:
        return ()
    programming = version.programmation
    classe = programming.classe
    recipients = _recipient_ids(classe, roles={Utilisateur.Role.DIRECTEUR})
    payload = {
        "numero_semaine": programming.numero_semaine,
        "date_reference": programming.date_debut.isoformat(),
    }
    return tuple(
        creer_alerte(
            destinataire_id=recipient_id,
            type_alerte=Alerte.Type.REVISION_A_VALIDER,
            payload=payload,
            cle_dedup=stable_deduplication_key(
                Alerte.Type.REVISION_A_VALIDER, version.pk, recipient_id
            ),
            programmation_version_id=version.pk,
        )
        for recipient_id in recipients
    )


def notifier_conflit_revision_resolu(
    *,
    seance_id: UUID,
    occurrence_ids: tuple[UUID, ...],
) -> tuple[Alerte, ...]:
    """Inform the class's active delegate after a director resolves a conflict."""
    from apps.planning.models import Seance

    seance = Seance.unscoped.select_related("classe", "classe__filiere").get(pk=seance_id)
    classe = seance.classe
    recipients = _recipient_ids(classe, roles={Utilisateur.Role.DELEGUE})
    payload = {"nombre_seances": len(occurrence_ids)}
    occurrence_key = ":".join(str(item) for item in sorted(occurrence_ids, key=str))
    return tuple(
        creer_alerte(
            destinataire_id=recipient_id,
            type_alerte=Alerte.Type.CONFLIT_REVISION_RESOLU,
            payload=payload,
            cle_dedup=stable_deduplication_key(
                Alerte.Type.CONFLIT_REVISION_RESOLU,
                seance.pk,
                occurrence_key,
                recipient_id,
            ),
            seance_id=seance.pk,
        )
        for recipient_id in recipients
    )


def notifier_nouvelle_semaine_officielle(version: ProgrammationVersion) -> tuple[Alerte, ...]:
    """Notify class delegate and directors when the first official week appears."""
    programming = version.programmation
    classe = programming.classe
    roles = {Utilisateur.Role.DELEGUE, Utilisateur.Role.DIRECTEUR}
    recipients = _recipient_ids(classe, roles=roles)
    payload = {
        "numero_semaine": programming.numero_semaine,
        "date_reference": programming.date_debut.isoformat(),
    }
    return tuple(
        creer_alerte(
            destinataire_id=recipient_id,
            type_alerte=Alerte.Type.NOUVELLE_SEMAINE,
            payload=payload,
            cle_dedup=stable_deduplication_key(
                Alerte.Type.NOUVELLE_SEMAINE, version.pk, recipient_id
            ),
            programmation_version_id=version.pk,
        )
        for recipient_id in recipients
    )


def notifier_demande_rectification(declaration: Any) -> tuple[Alerte, ...]:
    """Notify the assigned delegate without copying the director's reason."""
    classe = declaration.seance.classe
    recipients = _recipient_ids(classe, roles={Utilisateur.Role.DELEGUE})
    payload = {
        "date_reference": timezone.localtime(declaration.declare_le, BUSINESS_TIME_ZONE)
        .date()
        .isoformat()
    }
    return tuple(
        creer_alerte(
            destinataire_id=recipient_id,
            type_alerte=Alerte.Type.DEMANDE_RECTIFICATION,
            payload=payload,
            cle_dedup=stable_deduplication_key(
                Alerte.Type.DEMANDE_RECTIFICATION, declaration.pk, recipient_id
            ),
            declaration_id=declaration.pk,
        )
        for recipient_id in recipients
    )


def notifier_lot_declaration_signe(lot: Any, *, nombre_seances: int) -> tuple[Alerte, ...]:
    """Notify active directors that a delegate signed the day's declarations."""
    classe = lot.classe
    # The recipient is the Director currently responsible when signing occurs,
    # even if the declaration covers an earlier make-up date.
    recipients = _recipient_ids(classe, roles={Utilisateur.Role.DIRECTEUR})
    payload = {
        "date_reference": lot.date.isoformat(),
        "nombre_seances": nombre_seances,
    }
    return tuple(
        creer_alerte(
            destinataire_id=recipient_id,
            type_alerte=Alerte.Type.DECLARATION_LOT_SIGNEE,
            payload=payload,
            cle_dedup=stable_deduplication_key(
                Alerte.Type.DECLARATION_LOT_SIGNEE, lot.pk, recipient_id
            ),
            classe_id=classe.pk,
        )
        for recipient_id in recipients
    )


def lister_alertes(actor: Utilisateur) -> QuerySet[Alerte]:
    """Return the authenticated actor's own alerts in newest-first order."""
    if not actor.is_active:
        raise Http404
    return select_alertes(build_scope(actor)).order_by("-cree_le", "id")


@transaction.atomic
def marquer_alerte_lue(actor: Utilisateur, alerte_id: UUID) -> Alerte:
    """Mark one actor-owned alert read, idempotently, at current UTC time."""
    if not actor.is_active:
        raise Http404
    alerte = lock_alerte(build_scope(actor), alerte_id)
    if alerte.destinataire_id != actor.pk:
        raise Http404
    if alerte.lue_le is None:
        alerte.lue_le = timezone.now().astimezone(UTC)
        alerte.save(update_fields=("lue_le",))
    return alerte


@transaction.atomic
def marquer_toutes_alertes_lues(actor: Utilisateur) -> int:
    """Mark all unread alerts owned by the active actor, without crossing scope."""
    if not actor.is_active:
        raise Http404
    return lister_alertes(actor).filter(lue_le__isnull=True).update(
        lue_le=timezone.now().astimezone(UTC)
    )


def _mark_outbox_configuration_missing(delivery_id: UUID) -> None:
    with transaction.atomic():
        try:
            delivery = lock_email_delivery(delivery_id)
        except Http404:
            return
        if delivery.etat not in {AlerteEmail.Etat.ENVOYEE, AlerteEmail.Etat.ECHEC}:
            delivery.etat = AlerteEmail.Etat.ATTENTE_CONFIGURATION
            delivery.verrou_jusqua = None
            delivery.prochaine_tentative_le = None
            delivery.save(update_fields=("etat", "verrou_jusqua", "prochaine_tentative_le"))


def _claim_email_delivery(delivery_id: UUID) -> tuple[AlerteEmail, str] | None:
    now = timezone.now()
    with transaction.atomic():
        try:
            delivery = lock_email_delivery(delivery_id)
        except Http404:
            return None
        if delivery.etat in {AlerteEmail.Etat.ENVOYEE, AlerteEmail.Etat.ECHEC}:
            return None
        # Rows created while outbound mail was disabled are permanently in-app
        # notifications; enabling SMTP later must not replay the backlog.
        if delivery.etat == AlerteEmail.Etat.ATTENTE_CONFIGURATION:
            return None
        if not delivery.alerte.destinataire.is_active:
            delivery.etat = AlerteEmail.Etat.ECHEC
            delivery.code_erreur = "RECIPIENT_INACTIVE"
            delivery.verrou_jusqua = None
            delivery.prochaine_tentative_le = None
            delivery.save(
                update_fields=("etat", "code_erreur", "verrou_jusqua", "prochaine_tentative_le")
            )
            return None
        if not _email_is_enabled():
            delivery.etat = AlerteEmail.Etat.ATTENTE_CONFIGURATION
            delivery.verrou_jusqua = None
            delivery.prochaine_tentative_le = None
            delivery.save(update_fields=("etat", "verrou_jusqua", "prochaine_tentative_le"))
            return None
        max_attempts = int(getattr(settings, "ALERT_EMAIL_MAX_ATTEMPTS", 3))
        if delivery.tentatives >= max_attempts:
            delivery.etat = AlerteEmail.Etat.ECHEC
            delivery.code_erreur = "EMAIL_RETRY_LIMIT_REACHED"
            delivery.verrou_jusqua = None
            delivery.prochaine_tentative_le = None
            delivery.save(
                update_fields=("etat", "code_erreur", "verrou_jusqua", "prochaine_tentative_le")
            )
            return None
        recipient = delivery.alerte.destinataire.email
        if not recipient:
            delivery.etat = AlerteEmail.Etat.ECHEC
            delivery.code_erreur = "RECIPIENT_ADDRESS_UNAVAILABLE"
            delivery.verrou_jusqua = None
            delivery.prochaine_tentative_le = None
            delivery.save(
                update_fields=("etat", "code_erreur", "verrou_jusqua", "prochaine_tentative_le")
            )
            return None
        if (
            delivery.etat == AlerteEmail.Etat.EN_COURS
            and delivery.verrou_jusqua
            and delivery.verrou_jusqua > now
        ):
            return None
        if delivery.prochaine_tentative_le is not None and delivery.prochaine_tentative_le > now:
            return None
        delivery.etat = AlerteEmail.Etat.EN_COURS
        delivery.verrou_jusqua = now + timedelta(minutes=5)
        delivery.prochaine_tentative_le = None
        delivery.dernier_essai_le = now
        delivery.tentatives += 1
        delivery.save(
            update_fields=(
                "etat",
                "verrou_jusqua",
                "prochaine_tentative_le",
                "dernier_essai_le",
                "tentatives",
            )
        )
        return delivery, recipient


def livrer_email_alerte(delivery_id: UUID) -> bool:
    """Send a generic email outside the originating business transaction."""
    claimed = _claim_email_delivery(delivery_id)
    if claimed is None:
        return False
    delivery, recipient = claimed
    if not recipient:
        _finish_email_failure(delivery.pk, code="RECIPIENT_ADDRESS_UNAVAILABLE")
        return False
    try:
        sent = send_mail(
            subject=_EMAIL_SUBJECT,
            message=_EMAIL_BODY,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient],
            fail_silently=False,
        )
        if sent != 1:
            raise RuntimeError("EMAIL_BACKEND_REJECTED_MESSAGE")
    except Exception:
        _finish_email_failure(delivery.pk, code="EMAIL_TRANSPORT_ERROR")
        return False
    with transaction.atomic():
        current = lock_email_delivery(delivery.pk)
        current.etat = AlerteEmail.Etat.ENVOYEE
        current.envoyee_le = timezone.now()
        current.verrou_jusqua = None
        current.code_erreur = ""
        current.save(update_fields=("etat", "envoyee_le", "verrou_jusqua", "code_erreur"))
    return True


def _finish_email_failure(delivery_id: UUID, *, code: str) -> None:
    max_attempts = int(getattr(settings, "ALERT_EMAIL_MAX_ATTEMPTS", 3))
    with transaction.atomic():
        try:
            delivery = lock_email_delivery(delivery_id)
        except Http404:
            return
        delivery.verrou_jusqua = None
        delivery.code_erreur = code
        if delivery.tentatives >= max_attempts:
            delivery.etat = AlerteEmail.Etat.ECHEC
            delivery.prochaine_tentative_le = None
        else:
            delivery.etat = AlerteEmail.Etat.EN_ATTENTE
            backoff_seconds = min(3600, 60 * (2 ** max(delivery.tentatives - 1, 0)))
            delivery.prochaine_tentative_le = timezone.now() + timedelta(seconds=backoff_seconds)
        delivery.save(
            update_fields=("etat", "verrou_jusqua", "code_erreur", "prochaine_tentative_le")
        )


def relancer_outbox_email(*, limit: int = 100) -> int:
    """Queue due or lease-expired email rows without logging their addresses."""
    if not _email_is_enabled():
        return 0
    now = timezone.now()
    due_ids = tuple(
        AlerteEmail.objects.filter(etat=AlerteEmail.Etat.EN_ATTENTE)
        .filter(models_q_due_email(now))
        .order_by("cree_le", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    expired_ids = tuple(
        AlerteEmail.objects.filter(
            etat=AlerteEmail.Etat.EN_COURS,
            verrou_jusqua__lte=now,
        )
        .order_by("verrou_jusqua", "pk")
        .values_list("pk", flat=True)[: max(limit - len(due_ids), 0)]
    )
    for delivery_id in (*due_ids, *expired_ids):
        _enqueue_email(delivery_id)
    return len(due_ids) + len(expired_ids)


def models_q_due_email(now: datetime) -> Any:
    """Return the outbox pending-time predicate without exposing a raw queryset."""
    return Q(prochaine_tentative_le__isnull=True) | Q(prochaine_tentative_le__lte=now)


def evaluer_alertes_periodiques(*, now: datetime | None = None) -> dict[str, int]:
    """Evaluate explicit-date alert rules; safe to rerun due to stable keys."""
    current = now or timezone.now()
    local_now = timezone.localtime(current, BUSINESS_TIME_ZONE)
    today = local_now.date()
    scope = system_scope()
    emitted = {
        "jour": _alerter_seances_jour_non_declarees(scope=scope, now=local_now),
        "retards": _alerter_seances_en_retard(scope=scope, now=local_now),
        "reports": _alerter_reports_sans_rattrapage(scope=scope, now=current),
        "modules": _alerter_modules_a_surveiller(now=local_now),
        "semaines": _alerter_semaines_sans_programmation(scope=scope, today=today, now=local_now),
    }
    return emitted


def _alerter_seances_jour_non_declarees(*, scope: Any, now: datetime) -> int:
    # The official timetable determines whether this is a class day; do not
    # infer school days from weekdays (some schedules include Saturday/Sunday).
    if now.time().replace(tzinfo=None) < time(18, 0):
        return 0
    today = now.date()
    occurrences = current_unreported_occurrences(scope=scope, through_date=today).filter(date=today)
    grouped: dict[UUID, int] = defaultdict(int)
    classes: dict[UUID, Classe] = {}
    for occurrence in occurrences.iterator(chunk_size=1000):
        classe = occurrence.version.programmation.classe
        grouped[classe.pk] += 1
        classes[classe.pk] = classe
    created = 0
    for classe_id, count in grouped.items():
        classe = classes[classe_id]
        for recipient_id in _recipient_ids(classe, roles={Utilisateur.Role.DELEGUE}):
            creer_alerte(
                destinataire_id=recipient_id,
                type_alerte=Alerte.Type.SEANCES_JOUR_NON_DECLAREES,
                payload={"nombre_seances": count, "date_reference": today.isoformat()},
                cle_dedup=stable_deduplication_key(
                    Alerte.Type.SEANCES_JOUR_NON_DECLAREES, classe_id, today, recipient_id
                ),
                classe_id=classe_id,
            )
            created += 1
    return created


def _alerter_seances_en_retard(*, scope: Any, now: datetime) -> int:
    from apps.alerts.thresholds import get_alert_thresholds

    threshold = timedelta(hours=get_alert_thresholds()["sans_declaration_heures"])
    created = 0
    for occurrence in current_unreported_occurrences(scope=scope, through_date=now.date()).iterator(
        chunk_size=1000
    ):
        ended = aware_session_end(occurrence.date, occurrence.heure_fin, BUSINESS_TIME_ZONE)
        if not is_due_after(ended, now=now, delay=threshold):
            continue
        classe = occurrence.version.programmation.classe
        for recipient_id in _recipient_ids(
            classe,
            roles={Utilisateur.Role.DELEGUE, Utilisateur.Role.DIRECTEUR},
        ):
            creer_alerte(
                destinataire_id=recipient_id,
                type_alerte=Alerte.Type.DECLARATION_EN_RETARD,
                payload={"date_reference": occurrence.date.isoformat()},
                cle_dedup=stable_deduplication_key(
                    Alerte.Type.DECLARATION_EN_RETARD,
                    occurrence.seance_id,
                    recipient_id,
                ),
                seance_id=occurrence.seance_id,
            )
            created += 1
    return created


def _alerter_reports_sans_rattrapage(*, scope: Any, now: datetime) -> int:
    from apps.alerts.thresholds import get_alert_thresholds

    days = get_alert_thresholds()["report_sans_rattrapage_jours"]
    cutoff = now - timedelta(days=days)
    created = 0
    for declaration in current_reports_without_makeup(scope=scope, declared_before=cutoff).iterator(
        chunk_size=1000
    ):
        classe = declaration.seance.classe
        reference_date = timezone.localtime(declaration.declare_le, BUSINESS_TIME_ZONE).date()
        for recipient_id in _recipient_ids(
            classe,
            roles={Utilisateur.Role.DELEGUE, Utilisateur.Role.DIRECTEUR},
            on_date=now.astimezone(BUSINESS_TIME_ZONE).date(),
        ):
            creer_alerte(
                destinataire_id=recipient_id,
                type_alerte=Alerte.Type.REPORT_SANS_NOUVELLE_DATE,
                payload={"date_reference": reference_date.isoformat()},
                cle_dedup=stable_deduplication_key(
                    Alerte.Type.REPORT_SANS_NOUVELLE_DATE, declaration.pk, recipient_id
                ),
                declaration_id=declaration.pk,
            )
            created += 1
    return created


def _alerter_modules_a_surveiller(*, now: datetime | None = None) -> int:
    """Use dashboard rules once per director, falling back only after truncation."""
    from apps.dashboard.services import dashboard_attention
    from apps.progression.selectors import select_modules_progression

    role = Utilisateur.Role.DIRECTEUR
    local_now = timezone.localtime(now or timezone.now(), BUSINESS_TIME_ZONE)
    today = local_now.date()
    if today.weekday() != 4 or local_now.time().replace(tzinfo=None) < time(18, 0):
        return 0
    period_start = today - timedelta(days=6)
    directors = (
        Utilisateur.objects.filter(est_actif=True, role=role)
        .order_by("pk")
        .iterator(chunk_size=500)
    )
    created = 0
    for director in directors:
        scope = build_scope(director)
        if not scope.has_access:
            continue
        result = dashboard_attention(director, None)
        rows = result.get("modules", [])
        if not isinstance(rows, list):
            continue
        eligible_rows = [row for row in rows if isinstance(row, dict)]
        seen_module_ids = {
            str(row["module_id"]) for row in eligible_rows if isinstance(row.get("module_id"), str)
        }
        created += _emit_module_attention_rows(
            director=director,
            rows=eligible_rows,
            period_start=period_start,
            period_end=today,
        )
        # The dashboard caps its response at 100 rows. Query only modules that
        # fell beyond that cap; the common case remains one attention query per
        # director, with no silently skipped modules in larger scopes.
        if result.get("modules_tronques") is True:
            for module in select_modules_progression(scope).iterator(chunk_size=500):
                if str(module.pk) in seen_module_ids:
                    continue
                fallback = dashboard_attention(director, {"module": str(module.pk)})
                fallback_rows = fallback.get("modules", [])
                if isinstance(fallback_rows, list):
                    created += _emit_module_attention_rows(
                        director=director,
                        rows=[row for row in fallback_rows if isinstance(row, dict)],
                        period_start=period_start,
                        period_end=today,
                    )
    return created


def _emit_module_attention_rows(
    *,
    director: Utilisateur,
    rows: list[dict[str, Any]],
    period_start: date,
    period_end: date,
) -> int:
    """Create one weekly, reason-specific alert for each attention module."""
    created = 0
    for row in rows:
        module_id = row.get("module_id")
        reasons = row.get("raison_codes")
        if not isinstance(module_id, str) or not isinstance(reasons, list):
            continue
        try:
            parsed_module_id = UUID(module_id)
            effectue = row["effectue_minutes"]
            restant = row["restant_minutes"]
            if isinstance(effectue, bool) or not isinstance(effectue, int):
                continue
            if isinstance(restant, bool) or not isinstance(restant, int):
                continue
        except (KeyError, ValueError):
            continue
        reason_signature = ",".join(sorted(str(value) for value in reasons))
        creer_alerte(
            destinataire_id=director.pk,
            type_alerte=Alerte.Type.MODULE_A_SURVEILLER,
            payload={
                "heures_effectuees_min": effectue,
                "heures_restantes_min": restant,
                "periode_debut": period_start.isoformat(),
                "periode_fin": period_end.isoformat(),
            },
            cle_dedup=stable_deduplication_key(
                Alerte.Type.MODULE_A_SURVEILLER,
                parsed_module_id,
                director.pk,
                period_start.isoformat(),
                period_end.isoformat(),
                reason_signature,
            ),
            module_id=parsed_module_id,
        )
        created += 1
    return created


def _alerter_semaines_sans_programmation(*, scope: Any, today: date, now: datetime) -> int:
    if today.weekday() != 0 or now.time().replace(tzinfo=None) < time(10, 0):
        return 0
    monday = monday_for(today)
    sunday = monday + timedelta(days=6)
    calendars = configured_calendars_for_day(scope=scope, day=monday)
    calendar_class_ids: set[UUID] = set()
    for calendar in calendars:
        # A Monday which is explicitly a public holiday is not a school week
        # start for this rule. No ISO week number is inferred or stored.
        if monday not in calendar.jours_feries and monday not in calendar.jours_sans_cours:
            calendar_class_ids.add(calendar.classe_id)
    if not calendar_class_ids:
        return 0
    created = 0
    for classe in active_classes_for_current_year(scope=scope).filter(pk__in=calendar_class_ids):
        if has_official_programming_overlapping(
            scope=scope,
            classe_id=classe.pk,
            starts=monday,
            ends=sunday,
        ):
            continue
        for recipient_id in _recipient_ids(
            classe,
            roles={Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE},
            on_date=today,
        ):
            creer_alerte(
                destinataire_id=recipient_id,
                type_alerte=Alerte.Type.SEMAINE_SANS_PROGRAMMATION,
                payload={"date_reference": monday.isoformat()},
                cle_dedup=stable_deduplication_key(
                    Alerte.Type.SEMAINE_SANS_PROGRAMMATION, classe.pk, monday, recipient_id
                ),
                classe_id=classe.pk,
            )
            created += 1
    return created
