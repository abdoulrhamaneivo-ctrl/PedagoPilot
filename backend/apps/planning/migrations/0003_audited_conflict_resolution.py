from django.conf import settings
from django.db import migrations

AUDITED_GUARD_SQL = """
CREATE OR REPLACE FUNCTION planning_guard_seance_version() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'seance_version is immutable: DELETE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF (to_jsonb(NEW) - ARRAY['conflit_revision', 'statut_suivi', 'updated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['conflit_revision', 'statut_suivi', 'updated_at']) THEN
        RAISE EXCEPTION 'seance_version snapshot fields are immutable'
            USING ERRCODE = '55000';
    END IF;

    IF OLD.conflit_revision IS DISTINCT FROM NEW.conflit_revision THEN
        IF OLD.conflit_revision IS FALSE AND NEW.conflit_revision IS TRUE THEN
            RETURN NEW;
        END IF;

        IF OLD.conflit_revision IS TRUE AND NEW.conflit_revision IS FALSE
           AND EXISTS (
               SELECT 1
                 FROM audit_log AS entry
                 JOIN utilisateur AS actor ON actor.id = entry.actor_id
                WHERE entry.action = 'PROGRAMMATION_CONFLIT_RESOLU'
                  AND entry.entity = 'seance_version'
                  AND entry.entity_id = OLD.id
                  AND entry.actor_type = 'USER'
                  AND actor.role = 'DIRECTEUR'
                  AND actor.est_actif IS TRUE
           ) THEN
            RETURN NEW;
        END IF;

        RAISE EXCEPTION 'conflict resolution requires an active director audit entry'
            USING ERRCODE = '55000';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

LEGACY_GUARD_SQL = """
CREATE OR REPLACE FUNCTION planning_guard_seance_version() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'seance_version is immutable: DELETE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF (to_jsonb(NEW) - ARRAY['conflit_revision', 'statut_suivi', 'updated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['conflit_revision', 'statut_suivi', 'updated_at']) THEN
        RAISE EXCEPTION 'seance_version snapshot fields are immutable'
            USING ERRCODE = '55000';
    END IF;

    IF OLD.conflit_revision IS DISTINCT FROM NEW.conflit_revision THEN
        IF OLD.conflit_revision OR NOT NEW.conflit_revision THEN
            RAISE EXCEPTION 'conflit_revision may only transition from false to true'
                USING ERRCODE = '55000';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def install_audited_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(AUDITED_GUARD_SQL)


def restore_legacy_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(LEGACY_GUARD_SQL)


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
        ("planning", "0002_database_guards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(install_audited_guard, restore_legacy_guard),
    ]
