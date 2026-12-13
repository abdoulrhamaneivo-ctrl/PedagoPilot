from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Utilisateur
from apps.audit.models import ArchiveEntry, AuditLog
from apps.audit.retention import archiver_donnees_anciennes
from apps.audit.services import write_audit_entry


def create_entry() -> AuditLog:
    return AuditLog.objects.create(
        actor_type=AuditLog.ActorType.SYSTEM,
        actor_id=None,
        action="TEST",
        entity="test_entity",
        entity_id=uuid4(),
        request_id=str(uuid4()),
    )


@pytest.mark.django_db
@pytest.mark.rule("RG-38")
def test_audit_orm_rejects_instance_and_queryset_mutations() -> None:
    entry = create_entry()

    entry.action = "CHANGED"
    with pytest.raises(TypeError, match="append-only"):
        entry.save()
    with pytest.raises(TypeError, match="append-only"):
        AuditLog.objects.filter(pk=entry.pk).update(action="CHANGED")
    with pytest.raises(TypeError, match="append-only"):
        AuditLog.objects.filter(pk=entry.pk).delete()
    with pytest.raises(TypeError, match="append-only"):
        entry.delete()


@pytest.mark.django_db
@pytest.mark.rule("RG-38")
def test_audit_write_rolls_back_with_the_calling_transaction() -> None:
    entity_id = uuid4()
    request_id = str(uuid4())

    with pytest.raises(RuntimeError, match="rollback outer work"):
        with transaction.atomic():
            write_audit_entry(
                action="TEST",
                entity="test_entity",
                entity_id=entity_id,
                request_id=request_id,
            )
            raise RuntimeError("rollback outer work")

    assert not AuditLog.objects.filter(entity_id=entity_id).exists()


@pytest.mark.django_db
@pytest.mark.rule("RG-38")
def test_audit_entry_defaults_to_user_when_actor_id_is_provided() -> None:
    actor_id = uuid4()

    entry = write_audit_entry(
        action="TEST",
        entity="test_entity",
        entity_id=uuid4(),
        request_id=str(uuid4()),
        actor_id=actor_id,
    )

    assert entry.actor_type == AuditLog.ActorType.USER
    assert entry.actor_id == actor_id


@pytest.mark.django_db
@pytest.mark.rule("RG-38")
@pytest.mark.parametrize(
    ("actor_type", "actor_id", "message"),
    [
        (
            AuditLog.ActorType.USER,
            None,
            "USER audit entries require actor_id",
        ),
        (
            AuditLog.ActorType.SYSTEM,
            uuid4(),
            "SYSTEM audit entries cannot have actor_id",
        ),
    ],
)
def test_audit_entry_rejects_invalid_actor_combinations(
    actor_type: AuditLog.ActorType,
    actor_id: UUID | None,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        write_audit_entry(
            action="TEST",
            entity="test_entity",
            entity_id=uuid4(),
            request_id=str(uuid4()),
            actor_type=actor_type,
            actor_id=actor_id,
        )


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_three_month_archival_marks_old_records_and_never_deletes_them() -> None:
    actor = Utilisateur.objects.create_user(
        email="archive-retention@example.test",
        password="Correct-Horse-29!",
        nom="Compte archive",
        role=Utilisateur.Role.ADMIN_PLATEFORME,
    )
    archived_time = timezone.now()
    Utilisateur.objects.filter(pk=actor.pk).update(
        created_at=archived_time - timedelta(days=120)
    )

    created = archiver_donnees_anciennes(now=archived_time)

    assert created >= 1
    assert ArchiveEntry.objects.filter(category="account", entity_id=actor.pk).exists()
    assert Utilisateur.objects.filter(pk=actor.pk).exists()
    assert archiver_donnees_anciennes(now=archived_time) == 0


class AuditPostgresTriggerTests(TransactionTestCase):
    """Exercise the database-level invariant, which SQLite cannot provide."""

    reset_sequences = False

    def _fixture_teardown(self) -> None:
        # The isolated Django test database is destroyed after the test run.
        # Per-test flush issues TRUNCATE, which RG-38's append-only trigger forbids.
        pass

    def setUp(self) -> None:
        super().setUp()
        if connection.vendor != "postgresql":
            self.skipTest("append-only database triggers are PostgreSQL-specific")
        self.entry = create_entry()

    def assert_mutation_blocked(self, sql: str, params: tuple[object, ...] = ()) -> None:
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)

    @pytest.mark.integration
    @pytest.mark.rule("RG-38")
    def test_postgres_trigger_blocks_update(self) -> None:
        self.assert_mutation_blocked(
            "UPDATE audit_log SET action = %s WHERE id = %s",
            ("CHANGED", self.entry.pk),
        )

    @pytest.mark.integration
    @pytest.mark.rule("RG-38")
    def test_postgres_trigger_blocks_delete(self) -> None:
        self.assert_mutation_blocked(
            "DELETE FROM audit_log WHERE id = %s",
            (self.entry.pk,),
        )

    @pytest.mark.integration
    @pytest.mark.rule("RG-38")
    def test_postgres_trigger_blocks_truncate(self) -> None:
        self.assert_mutation_blocked("TRUNCATE TABLE audit_log")

    @pytest.mark.integration
    @pytest.mark.rule("S10")
    def test_archive_entry_trigger_blocks_update_delete_and_truncate(self) -> None:
        entry = ArchiveEntry.objects.create(
            category="account",
            entity_id=uuid4(),
            archived_at=timezone.now(),
        )
        self.assert_mutation_blocked(
            "UPDATE archive_entry SET category = %s WHERE id = %s",
            ("teacher", entry.pk),
        )
        self.assert_mutation_blocked("DELETE FROM archive_entry WHERE id = %s", (entry.pk,))
        self.assert_mutation_blocked("TRUNCATE TABLE archive_entry")


@pytest.mark.django_db
@pytest.mark.rule("EP2-Q7")
def test_only_platform_admin_can_read_ip_address_from_audit_api() -> None:
    admin = Utilisateur.objects.create_user(
        email="audit-reader@example.test",
        password="Correct-Horse-29!",
        nom="Administrateur audit",
        role=Utilisateur.Role.ADMIN_PLATEFORME,
    )
    director = Utilisateur.objects.create_user(
        email="audit-blocked@example.test",
        password="Correct-Horse-29!",
        nom="Directeur sans portée",
        role=Utilisateur.Role.DIRECTEUR,
    )
    entry = write_audit_entry(
        action="TEST_IP_VISIBILITY",
        entity="test_entity",
        entity_id=uuid4(),
        request_id=str(uuid4()),
        actor_id=admin.pk,
        ip="192.0.2.44",
    )
    test_cache = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "audit-api-test-cache",
        }
    }
    with override_settings(CACHES=test_cache):
        admin_client = APIClient()
        admin_client.force_authenticate(admin)
        response = admin_client.get(f"/api/v1/admin/audit/?entity_id={entry.entity_id}")
        assert response.status_code == 200
        assert response.data["count"] == 1
        assert response.data["results"][0]["ip"] == "192.0.2.44"

        director_client = APIClient()
        director_client.force_authenticate(director)
        forbidden = director_client.get("/api/v1/admin/audit/")
        assert forbidden.status_code == 403
