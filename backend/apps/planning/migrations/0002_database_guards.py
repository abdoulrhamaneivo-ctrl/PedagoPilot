"""Close direct-SQL gaps in version publication and session duration."""

from django.db import migrations

VERSION_GUARD_SQL = """
CREATE OR REPLACE FUNCTION planning_guard_programmation_version() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.statut <> 'BROUILLON'
           OR NEW.valide_par_id IS NOT NULL
           OR NEW.valide_le IS NOT NULL THEN
            RAISE EXCEPTION 'programmation_version must be inserted as a draft'
                USING ERRCODE = '55000';
        END IF;
        RETURN NEW;
    END IF;

    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'programmation_version is immutable: DELETE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF (to_jsonb(NEW) - ARRAY['statut', 'valide_par_id', 'valide_le', 'updated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['statut', 'valide_par_id', 'valide_le', 'updated_at']) THEN
        RAISE EXCEPTION 'programmation_version snapshot fields are immutable'
            USING ERRCODE = '55000';
    END IF;

    IF NEW.statut IS NOT DISTINCT FROM OLD.statut
       AND NEW.valide_par_id IS NOT DISTINCT FROM OLD.valide_par_id
       AND NEW.valide_le IS NOT DISTINCT FROM OLD.valide_le THEN
        RAISE EXCEPTION 'programmation_version has no permitted lifecycle change'
            USING ERRCODE = '55000';
    END IF;

    IF NEW.statut IS DISTINCT FROM OLD.statut
       AND NOT (
           (OLD.statut = 'BROUILLON' AND NEW.statut IN ('A_VALIDER', 'OFFICIELLE', 'ANNULEE'))
           OR (OLD.statut = 'A_VALIDER' AND NEW.statut IN ('OFFICIELLE', 'ANNULEE'))
           OR (OLD.statut = 'OFFICIELLE' AND NEW.statut = 'REMPLACEE')
       ) THEN
        RAISE EXCEPTION 'invalid programmation_version lifecycle transition'
            USING ERRCODE = '55000';
    END IF;

    IF (NEW.valide_par_id IS DISTINCT FROM OLD.valide_par_id
        OR NEW.valide_le IS DISTINCT FROM OLD.valide_le)
       AND NOT (
           OLD.statut IN ('BROUILLON', 'A_VALIDER')
           AND NEW.statut = 'OFFICIELLE'
       ) THEN
        RAISE EXCEPTION 'version validation fields change only when publishing'
            USING ERRCODE = '55000';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS programmation_version_snapshot_guard ON programmation_version;
CREATE TRIGGER programmation_version_snapshot_guard
BEFORE INSERT OR UPDATE OR DELETE ON programmation_version
FOR EACH ROW EXECUTE FUNCTION planning_guard_programmation_version();
"""

VERSION_GUARD_REVERSE_SQL = """
DROP TRIGGER IF EXISTS programmation_version_snapshot_guard ON programmation_version;

CREATE OR REPLACE FUNCTION planning_guard_programmation_version() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'programmation_version is immutable: DELETE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF (to_jsonb(NEW) - ARRAY['statut', 'valide_par_id', 'valide_le', 'updated_at'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['statut', 'valide_par_id', 'valide_le', 'updated_at']) THEN
        RAISE EXCEPTION 'programmation_version snapshot fields are immutable'
            USING ERRCODE = '55000';
    END IF;

    IF NEW.statut IS NOT DISTINCT FROM OLD.statut
       AND NEW.valide_par_id IS NOT DISTINCT FROM OLD.valide_par_id
       AND NEW.valide_le IS NOT DISTINCT FROM OLD.valide_le THEN
        RAISE EXCEPTION 'programmation_version has no permitted lifecycle change'
            USING ERRCODE = '55000';
    END IF;

    IF NEW.statut IS DISTINCT FROM OLD.statut
       AND NOT (
           (OLD.statut = 'BROUILLON' AND NEW.statut IN ('A_VALIDER', 'OFFICIELLE', 'ANNULEE'))
           OR (OLD.statut = 'A_VALIDER' AND NEW.statut IN ('OFFICIELLE', 'ANNULEE'))
           OR (OLD.statut = 'OFFICIELLE' AND NEW.statut = 'REMPLACEE')
       ) THEN
        RAISE EXCEPTION 'invalid programmation_version lifecycle transition'
            USING ERRCODE = '55000';
    END IF;

    IF (NEW.valide_par_id IS DISTINCT FROM OLD.valide_par_id
        OR NEW.valide_le IS DISTINCT FROM OLD.valide_le)
       AND NOT (
           OLD.statut IN ('BROUILLON', 'A_VALIDER')
           AND NEW.statut = 'OFFICIELLE'
       ) THEN
        RAISE EXCEPTION 'version validation fields change only when publishing'
            USING ERRCODE = '55000';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER programmation_version_snapshot_guard
BEFORE UPDATE OR DELETE ON programmation_version
FOR EACH ROW EXECUTE FUNCTION planning_guard_programmation_version();
"""

DURATION_GUARD_SQL = """
CREATE FUNCTION planning_guard_session_duration() RETURNS trigger AS $$
DECLARE
    elapsed_seconds numeric;
BEGIN
    elapsed_seconds := EXTRACT(
        EPOCH FROM ((NEW.date + NEW.heure_fin) - (NEW.date + NEW.heure_debut))
    );

    IF elapsed_seconds <= 0
       OR MOD(elapsed_seconds, 60) <> 0
       OR NEW.duree_minutes <> elapsed_seconds / 60 THEN
        RAISE EXCEPTION 'duree_minutes must match the whole-minute local-time interval'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER seance_version_duration_guard
BEFORE INSERT OR UPDATE OF date, heure_debut, heure_fin, duree_minutes ON seance_version
FOR EACH ROW EXECUTE FUNCTION planning_guard_session_duration();
"""

DURATION_GUARD_REVERSE_SQL = """
DROP TRIGGER IF EXISTS seance_version_duration_guard ON seance_version;
DROP FUNCTION IF EXISTS planning_guard_session_duration();
"""


def install_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(VERSION_GUARD_SQL)
    schema_editor.execute(DURATION_GUARD_SQL)


def remove_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(DURATION_GUARD_REVERSE_SQL)
    schema_editor.execute(VERSION_GUARD_REVERSE_SQL)


class Migration(migrations.Migration):
    dependencies = [("planning", "0001_initial")]

    operations = [migrations.RunPython(install_guards, remove_guards)]
