import uuid

from django.db import migrations, models
from django.db.models import Q

APPEND_ONLY_FUNCTION_SQL = """
CREATE FUNCTION audit_log_reject_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: %% is prohibited', TG_OP
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;
"""

DROP_APPEND_ONLY_FUNCTION_SQL = "DROP FUNCTION IF EXISTS audit_log_reject_mutation()"


def install_append_only_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        # The production invariant is PostgreSQL-enforced. SQLite can exercise
        # ordinary model/service tests but does not validate this database gate.
        return
    schema_editor.execute(APPEND_ONLY_FUNCTION_SQL)
    schema_editor.execute(
        """
        CREATE TRIGGER audit_log_no_update
        BEFORE UPDATE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION audit_log_reject_mutation()
        """
    )
    schema_editor.execute(
        """
        CREATE TRIGGER audit_log_no_delete
        BEFORE DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION audit_log_reject_mutation()
        """
    )
    schema_editor.execute(
        """
        CREATE TRIGGER audit_log_no_truncate
        BEFORE TRUNCATE ON audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION audit_log_reject_mutation()
        """
    )


def remove_append_only_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
    schema_editor.execute("DROP TRIGGER IF EXISTS audit_log_no_delete ON audit_log")
    schema_editor.execute("DROP TRIGGER IF EXISTS audit_log_no_update ON audit_log")
    schema_editor.execute(DROP_APPEND_ONLY_FUNCTION_SQL)


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="AuditLog",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "actor_type",
                    models.CharField(
                        choices=[("USER", "User"), ("SYSTEM", "System")],
                        max_length=8,
                    ),
                ),
                ("actor_id", models.UUIDField(blank=True, null=True)),
                ("action", models.CharField(max_length=100)),
                ("entity", models.CharField(max_length=100)),
                ("entity_id", models.UUIDField()),
                ("before", models.JSONField(blank=True, null=True)),
                ("after", models.JSONField(blank=True, null=True)),
                ("ip", models.GenericIPAddressField(blank=True, null=True)),
                ("request_id", models.CharField(max_length=128)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "audit_log",
                "ordering": ("created_at", "id"),
            },
        ),
        migrations.AddConstraint(
            model_name="auditlog",
            constraint=models.CheckConstraint(
                condition=(
                    Q(actor_type="SYSTEM", actor_id__isnull=True)
                    | Q(actor_type="USER", actor_id__isnull=False)
                ),
                name="audit_actor_type_consistent",
            ),
        ),
        migrations.AddIndex(
            model_name="auditlog",
            index=models.Index(fields=["entity", "entity_id"], name="audit_entity_idx"),
        ),
        migrations.AddIndex(
            model_name="auditlog",
            index=models.Index(fields=["actor_id", "created_at"], name="audit_actor_idx"),
        ),
        migrations.RunPython(install_append_only_triggers, remove_append_only_triggers),
    ]
