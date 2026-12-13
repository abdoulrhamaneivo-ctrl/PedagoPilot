"""Pure policies for roles, accounts, and dated assignments."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from apps.accounts.models import Affectation, Utilisateur

from .errors import PolicyViolation


def require_platform_administrator(actor: Utilisateur) -> None:
    """Permit administrative account and assignment writes only to active admins."""
    if not actor.is_active or actor.role != Utilisateur.Role.ADMIN_PLATEFORME:
        raise PolicyViolation("Only an active platform administrator may perform this action.")


def validate_account_role(role: str) -> None:
    """Reject roles outside the account model's declared roles."""
    if role not in Utilisateur.Role.values:
        raise PolicyViolation("The requested account role is invalid.")


def validate_assignment(
    *,
    role: str,
    user_role: str,
    user_active: bool,
    class_id: UUID | None,
    filiere_id: UUID | None,
    institution_id: UUID | None,
    start_date: date,
    end_date: date | None,
    today: date,
) -> None:
    """Validate assignment dates, target role, and required delegate scope."""
    if role not in Affectation.Role.values:
        raise PolicyViolation("The requested assignment role is invalid.")
    if role != user_role:
        raise PolicyViolation("An assignment role must match the account role.")
    if not user_active:
        raise PolicyViolation("An inactive account cannot receive an assignment.")
    target_count = sum(
        target_id is not None for target_id in (class_id, filiere_id, institution_id)
    )
    if role == Affectation.Role.ADMIN_PLATEFORME and target_count != 0:
        raise PolicyViolation("A platform administrator cannot have a scoped assignment.")
    if role != Affectation.Role.ADMIN_PLATEFORME and target_count != 1:
        raise PolicyViolation("An assignment must target exactly one scope level.")
    if role == Affectation.Role.DELEGUE and class_id is None:
        raise PolicyViolation("A delegate assignment requires a class.")
    if start_date > today:
        raise PolicyViolation("Future assignments are not supported.")
    if end_date is not None and end_date > today:
        raise PolicyViolation("An assignment cannot have a future end date.")
    if end_date is not None and end_date < start_date:
        raise PolicyViolation("The assignment end date cannot precede its start date.")


def validate_assignment_end(*, start_date: date, end_date: date, today: date) -> None:
    """Keep a closed assignment's end date on/after start and never in the future."""
    if end_date < start_date:
        raise PolicyViolation("The assignment end date cannot precede its start date.")
    if end_date > today:
        raise PolicyViolation("An assignment cannot be ended at a future date.")
