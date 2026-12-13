"""Stable domain errors for account and assignment use cases."""


class DomainError(Exception):
    """Base exception for expected business-rule failures."""

    code = "DOMAIN_ERROR"


class PolicyViolation(DomainError):
    """The actor or requested state violates a domain policy."""

    code = "POLICY_VIOLATION"


class EntityNotFound(DomainError):
    """The requested entity does not exist in the actor's visible scope."""

    code = "NOT_FOUND"


class AssignmentConflict(DomainError):
    """An active assignment conflicts with a database uniqueness invariant."""

    code = "ASSIGNMENT_CONFLICT"


class AccountConflict(DomainError):
    """A new account conflicts with a unique identity constraint."""

    code = "ACCOUNT_CONFLICT"


class AlreadyInactive(DomainError):
    """The account or assignment is already inactive."""

    code = "ALREADY_INACTIVE"


class AlreadyActive(DomainError):
    """The account is already active."""

    code = "ALREADY_ACTIVE"
