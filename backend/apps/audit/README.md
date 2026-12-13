# Audit log

`AuditLog` is append-only by contract. `save()` rejects updates, instance and
queryset deletion/update are rejected by the ORM, and the initial migration adds
PostgreSQL triggers rejecting `UPDATE`, `DELETE`, and `TRUNCATE`. The triggers
are installed only on PostgreSQL; SQLite runs do not prove the append-only
database invariant. The EP-0 CI/acceptance gate must include PostgreSQL.

`actor_id` is a UUID value without a foreign key because the accounts app is
introduced in EP-1. That avoids coupling audit retention to account deletion.
`write_audit_entry()` appends one row in an atomic transaction; call it from the
same outer transaction as the sensitive write so both commit or roll back
together. User entries include an actor UUID; system entries have no actor UUID.

Audit reads must be added only behind selectors that enforce the authenticated
user's scope. This app intentionally exposes no global read endpoint or admin
registration.
