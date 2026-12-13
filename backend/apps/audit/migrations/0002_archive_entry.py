import uuid

from django.db import migrations, models
from django.db.models import Q

APPEND_ONLY_FUNCTION_SQL = """
CREATE FUNCTION archive_entry_reject_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'archive_entry is append-only: %% is prohibited', TG_OP
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;
"""


def install_archive_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(APPEND_ONLY_FUNCTION_SQL)
    schema_editor.execute(
        """
        CREATE TRIGGER archive_entry_no_update
        BEFORE UPDATE ON archive_entry
        FOR EACH ROW EXECUTE FUNCTION archive_entry_reject_mutation()
        """
    )
    schema_editor.execute(
        """
        CREATE TRIGGER archive_entry_no_delete
        BEFORE DELETE ON archive_entry
        FOR EACH ROW EXECUTE FUNCTION archive_entry_reject_mutation()
        """
    )
    schema_editor.execute(
        """
        CREATE TRIGGER archive_entry_no_truncate
        BEFORE TRUNCATE ON archive_entry
        FOR EACH STATEMENT EXECUTE FUNCTION archive_entry_reject_mutation()
        """
    )


def remove_archive_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP TRIGGER IF EXISTS archive_entry_no_truncate ON archive_entry")
    schema_editor.execute("DROP TRIGGER IF EXISTS archive_entry_no_delete ON archive_entry")
    schema_editor.execute("DROP TRIGGER IF EXISTS archive_entry_no_update ON archive_entry")
    schema_editor.execute("DROP FUNCTION IF EXISTS archive_entry_reject_mutation()")


class Migration(migrations.Migration):
    dependencies = [("audit", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="ArchiveEntry",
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
                ("category", models.CharField(max_length=32)),
                ("entity_id", models.UUIDField()),
                ("archived_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "archive_entry",
                "ordering": ("archived_at", "category", "entity_id"),
            },
        ),
        migrations.AddConstraint(
            model_name="archiveentry",
            constraint=models.UniqueConstraint(
                fields=("category", "entity_id"),
                name="archive_category_entity_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="archiveentry",
            constraint=models.CheckConstraint(
                condition=Q(
                    category__in=(
                        "alert",
                        "alert_email",
                        "account",
                        "academic_year",
                        "assistant_conversation",
                        "assistant_message",
                        "audit_log",
                        "calendar",
                        "class",
                        "declaration",
                        "declaration_lot",
                        "institution",
                        "import_document",
                        "module",
                        "module_alias",
                        "module_teacher",
                        "module_event",
                        "planning",
                        "planning_occurrence",
                        "planning_version",
                        "report",
                        "session_identity",
                        "study_track",
                        "teacher",
                        "assignment",
                    )
                ),
                name="archive_category_allowed",
            ),
        ),
        migrations.AddIndex(
            model_name="archiveentry",
            index=models.Index(
                fields=["category", "archived_at"],
                name="archive_category_time_idx",
            ),
        ),
        migrations.RunPython(install_archive_triggers, remove_archive_triggers),
    ]
