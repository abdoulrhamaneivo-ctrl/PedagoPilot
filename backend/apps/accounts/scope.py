"""Server-derived authorization scope for scoped domain models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypeVar
from uuid import UUID

from django.db.models import Exists, Model, OuterRef, Q, QuerySet

from apps.accounts.models import Utilisateur
from apps.accounts.selectors import select_active_assignments_for_actor

ModelT = TypeVar("ModelT", bound=Model)


@dataclass(frozen=True, slots=True)
class Scope:
    """Immutable access boundary built from the authenticated actor's assignments."""

    actor_id: UUID | None
    role: str | None
    institution_ids: frozenset[UUID] = field(default_factory=frozenset)
    filiere_ids: frozenset[UUID] = field(default_factory=frozenset)
    classe_ids: frozenset[UUID] = field(default_factory=frozenset)
    unrestricted: bool = False

    @property
    def has_access(self) -> bool:
        """Return whether the scope grants any domain access."""
        return self.unrestricted or bool(
            self.institution_ids or self.filiere_ids or self.classe_ids
        )

    def filter_queryset(
        self,
        model: type[ModelT],
        queryset: QuerySet[ModelT],
    ) -> QuerySet[ModelT]:
        """Restrict a scoped-model queryset to the server-derived access boundary."""
        label = model._meta.label_lower

        # Imports are readable within the authenticated class scope. Platform
        # administrators may upload and review official timetables for the
        # administrative historical-capture workflow.
        if label == "imports.importdocument":
            if self.unrestricted and self.role == "SYSTEME":
                return queryset
            if self.unrestricted and self.role == Utilisateur.Role.ADMIN_PLATEFORME:
                return queryset
            if (
                self.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}
                or self.actor_id is None
                or not self.has_access
            ):
                return queryset.none()

            target_in_scope = (
                Q(classe_cible_id__in=self.classe_ids)
                | Q(classe_cible__filiere_id__in=self.filiere_ids)
                | Q(classe_cible__filiere__institution_id__in=self.institution_ids)
            )
            detected_in_scope = (
                Q(classe_detectee_id__in=self.classe_ids)
                | Q(classe_detectee__filiere_id__in=self.filiere_ids)
                | Q(classe_detectee__filiere__institution_id__in=self.institution_ids)
            )
            pending_owned = Q(
                importe_par_id=self.actor_id,
                classe_cible__isnull=True,
                classe_detectee__isnull=True,
            )
            # A pending upload can be polled by its owner. Once a class is
            # attached, every non-null class reference must remain in scope;
            # a mixed in-scope/out-of-scope record is hidden as well.
            references_in_scope = (Q(classe_cible__isnull=True) | target_in_scope) & (
                Q(classe_detectee__isnull=True) | detected_in_scope
            )
            return queryset.filter(
                references_in_scope & (target_in_scope | detected_in_scope | pending_owned)
            ).distinct()

        # Alerts are always private to their authenticated recipient. Platform
        # administration does not widen this personal inbox scope.
        if label == "alerts.alerte":
            if self.actor_id is None or not self.has_access:
                return queryset.none()
            return queryset.filter(destinataire_id=self.actor_id)

        # A generated report is private to its creator and visible only while
        # its saved class coverage still intersects the actor's current scope.
        # The reports service additionally checks that every covered class is
        # still authorized before returning the generated file.
        if label == "reports.rapport":
            if (
                self.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}
                or self.actor_id is None
                or not self.has_access
            ):
                return queryset.none()
            class_is_in_scope = (
                Q(classes_scope__pk__in=self.classe_ids)
                | Q(classes_scope__filiere_id__in=self.filiere_ids)
                | Q(classes_scope__filiere__institution_id__in=self.institution_ids)
            )
            return queryset.filter(genere_par_id=self.actor_id).filter(class_is_in_scope).distinct()

        # Assistant transcripts are private to the active Director or Delegate
        # who created them. A prior conversation may contain facts from several
        # classes, so every saved class must remain in the current scope; one
        # revoked class hides the whole transcript. An empty snapshot remains
        # owner-only, which allows a newly-created conversation to be listed.
        if label == "assistant.conversation":
            if (
                self.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}
                or self.actor_id is None
                or not self.has_access
            ):
                return queryset.none()

            from apps.assistant.models import Conversation
            from apps.referentiel.selectors import select_classes

            relation = Conversation.classes_scope.through
            unauthorized_coverage = relation.objects.filter(conversation_id=OuterRef("pk")).exclude(
                classe_id__in=select_classes(self).values("pk")
            )
            return queryset.filter(
                utilisateur_id=self.actor_id,
                utilisateur__est_actif=True,
            ).filter(~Exists(unauthorized_coverage))

        # Messages inherit both owner privacy and full class-coverage checks
        # from their parent conversation.
        if label == "assistant.messageia":
            if (
                self.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}
                or self.actor_id is None
                or not self.has_access
            ):
                return queryset.none()

            from apps.assistant.models import Conversation

            visible_conversations = Conversation.objects.for_scope(self).values("pk")
            return queryset.filter(conversation_id__in=visible_conversations)

        if self.unrestricted:
            return queryset
        if not self.has_access:
            return queryset.none()

        if label == "referentiel.institution":
            predicate = (
                Q(pk__in=self.institution_ids)
                | Q(filieres__pk__in=self.filiere_ids)
                | Q(filieres__classes__pk__in=self.classe_ids)
            )
        elif label == "referentiel.filiere":
            predicate = (
                Q(pk__in=self.filiere_ids)
                | Q(institution_id__in=self.institution_ids)
                | Q(classes__pk__in=self.classe_ids)
            )
        elif label == "referentiel.classe":
            predicate = (
                Q(pk__in=self.classe_ids)
                | Q(filiere_id__in=self.filiere_ids)
                | Q(filiere__institution_id__in=self.institution_ids)
            )
        elif label == "referentiel.anneeacademique":
            predicate = (
                Q(classes__pk__in=self.classe_ids)
                | Q(classes__filiere_id__in=self.filiere_ids)
                | Q(classes__filiere__institution_id__in=self.institution_ids)
            )
        elif label == "referentiel.calendriersemestre":
            predicate = (
                Q(classe_id__in=self.classe_ids)
                | Q(classe__filiere_id__in=self.filiere_ids)
                | Q(classe__filiere__institution_id__in=self.institution_ids)
            )
        elif label == "referentiel.module":
            predicate = (
                Q(classe_id__in=self.classe_ids)
                | Q(classe__filiere_id__in=self.filiere_ids)
                | Q(classe__filiere__institution_id__in=self.institution_ids)
            )
        elif label == "referentiel.modulealias":
            predicate = (
                Q(module__classe_id__in=self.classe_ids)
                | Q(module__classe__filiere_id__in=self.filiere_ids)
                | Q(module__classe__filiere__institution_id__in=self.institution_ids)
            )
        elif label == "accounts.affectation":
            predicate = (
                Q(classe_id__in=self.classe_ids)
                | Q(filiere_id__in=self.filiere_ids)
                | Q(institution_id__in=self.institution_ids)
                | Q(classe__filiere_id__in=self.filiere_ids)
                | Q(classe__filiere__institution_id__in=self.institution_ids)
                | Q(filiere__institution_id__in=self.institution_ids)
            )
        elif label in {
            "planning.programmationhebdo",
            "planning.programmationversion",
            "planning.seance",
            "planning.seanceversion",
        }:
            # Planning records inherit their authorization boundary from the
            # class attached to the weekly program (or stable session identity).
            class_path = {
                "planning.programmationhebdo": "classe",
                "planning.programmationversion": "programmation__classe",
                "planning.seance": "classe",
                "planning.seanceversion": "version__programmation__classe",
            }[label]
            predicate = (
                Q(**{f"{class_path}__pk__in": self.classe_ids})
                | Q(**{f"{class_path}__filiere_id__in": self.filiere_ids})
                | Q(
                    **{
                        f"{class_path}__filiere__institution_id__in": self.institution_ids,
                    }
                )
            )
        elif label in {
            "suivi.declarationlot",
            "suivi.declaration",
            "suivi.rattrapagelot",
            "suivi.rattrapageadministratif",
        }:
            # Follow-up records inherit the scope of their class through the
            # declaration lot or the stable planning session identity.
            class_path = {
                "suivi.declarationlot": "classe",
                "suivi.declaration": "seance__classe",
                "suivi.rattrapagelot": "classe",
                "suivi.rattrapageadministratif": "seance__classe",
            }[label]
            predicate = (
                Q(**{f"{class_path}__pk__in": self.classe_ids})
                | Q(**{f"{class_path}__filiere_id__in": self.filiere_ids})
                | Q(
                    **{
                        f"{class_path}__filiere__institution_id__in": self.institution_ids,
                    }
                )
            )
        elif label in {"progression.finmodule", "progression.examenevenement"}:
            # Progression and exam events inherit scope from their owning class.
            class_path = "module__classe" if label == "progression.finmodule" else "classe"
            predicate = (
                Q(**{f"{class_path}__pk__in": self.classe_ids})
                | Q(**{f"{class_path}__filiere_id__in": self.filiere_ids})
                | Q(
                    **{
                        f"{class_path}__filiere__institution_id__in": self.institution_ids,
                    }
                )
            )
        else:
            raise TypeError(f"{label} is not a supported scoped model.")

        return queryset.filter(predicate).distinct()


def build_scope(actor: Utilisateur | None) -> Scope:
    """Build a scope from the authenticated user and currently active assignments.

    No client-supplied IDs or role values are accepted here. Empty assignment
    sets produce a deny-all scope. The platform administrator receives an
    explicit unrestricted scope because their role is stored on the user record.
    """
    if actor is None or not actor.is_authenticated or not actor.is_active:
        return Scope(actor_id=None, role=None)

    role = actor.role
    if role == Utilisateur.Role.ADMIN_PLATEFORME:
        return Scope(actor_id=actor.pk, role=role, unrestricted=True)

    active_assignments = select_active_assignments_for_actor(actor.pk)
    authorized = tuple(item for item in active_assignments if item.role == role)

    if role == Utilisateur.Role.DELEGUE:
        classe_ids = frozenset(item.classe_id for item in authorized if item.classe_id is not None)
        return Scope(actor_id=actor.pk, role=role, classe_ids=classe_ids)

    if role == Utilisateur.Role.DIRECTEUR:
        return Scope(
            actor_id=actor.pk,
            role=role,
            institution_ids=frozenset(
                item.institution_id for item in authorized if item.institution_id is not None
            ),
            filiere_ids=frozenset(
                item.filiere_id for item in authorized if item.filiere_id is not None
            ),
            classe_ids=frozenset(
                item.classe_id for item in authorized if item.classe_id is not None
            ),
        )

    return Scope(actor_id=actor.pk, role=role)


def system_scope() -> Scope:
    """Return an explicit internal scope for trusted background system work."""
    return Scope(actor_id=None, role="SYSTEME", unrestricted=True)
