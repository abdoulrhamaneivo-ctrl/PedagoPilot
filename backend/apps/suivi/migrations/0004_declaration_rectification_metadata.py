# Generated manually to enforce the immutable declaration lineage at the database boundary.

import django.db.models.functions.text
import django.db.models.lookups
from django.conf import settings
from django.db import migrations, models

GUARD_SQL_V3 = """
CREATE OR REPLACE FUNCTION suivi_guard_declaration() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'declaration is append-only: TRUNCATE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'declaration is append-only: DELETE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF NEW.est_courante IS DISTINCT FROM TRUE THEN
            RAISE EXCEPTION 'new declarations must be current'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.rectifie_declaration_id IS NULL THEN
            IF NEW.version IS DISTINCT FROM 1
               OR NEW.motif_rectification IS DISTINCT FROM '' THEN
                RAISE EXCEPTION
                    'initial declarations must be version one without correction metadata'
                    USING ERRCODE = '23514';
            END IF;

            IF NOT EXISTS (
                SELECT 1
                  FROM declaration_lot AS lot
                  JOIN seance AS session_identity
                    ON session_identity.id = NEW.seance_id
                   AND session_identity.classe_id = lot.classe_id
                  JOIN seance_version AS occurrence
                    ON occurrence.seance_id = session_identity.id
                   AND occurrence.date = lot.date
                  JOIN programmation_version AS version
                    ON version.id = occurrence.version_id
                   AND version.statut = 'OFFICIELLE'
                  JOIN programmation_hebdo AS programme
                    ON programme.id = version.programmation_id
                   AND programme.version_courante_id = version.id
                   AND programme.classe_id = lot.classe_id
                 WHERE lot.id = NEW.lot_id
                   AND lot.delegue_id = NEW.declare_par_id
            ) THEN
                RAISE EXCEPTION 'declaration must match the signer, class, day and current session'
                    USING ERRCODE = '23514';
            END IF;
        ELSIF NOT EXISTS (
            SELECT 1
              FROM declaration_lot AS lot
              JOIN seance AS session_identity
                ON session_identity.id = NEW.seance_id
               AND session_identity.classe_id = lot.classe_id
              JOIN declaration AS previous
                ON previous.id = NEW.rectifie_declaration_id
               AND previous.seance_id = NEW.seance_id
               AND previous.version + 1 = NEW.version
              JOIN declaration_lot AS previous_lot
                ON previous_lot.id = previous.lot_id
               AND previous_lot.date = lot.date
               AND previous_lot.classe_id = lot.classe_id
             WHERE lot.id = NEW.lot_id
               AND lot.delegue_id = NEW.declare_par_id
               AND regexp_replace(NEW.motif_rectification, '[[:space:]]', '', 'g') <> ''
        ) THEN
            RAISE EXCEPTION 'invalid rectification version, signer, class/day or reason'
                USING ERRCODE = '23514';
        END IF;

        RETURN NEW;
    END IF;

    IF TG_OP = 'UPDATE'
       AND OLD.est_courante IS TRUE
       AND NEW.est_courante IS FALSE
       AND (to_jsonb(NEW) - ARRAY['est_courante', 'updated_at'])
           IS NOT DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['est_courante', 'updated_at']) THEN
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'declaration signed content is immutable'
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION suivi_require_current_declaration() RETURNS trigger AS $$
BEGIN
    IF OLD.est_courante IS TRUE
       AND NEW.est_courante IS FALSE
       AND NOT EXISTS (
           SELECT 1
             FROM declaration AS current_declaration
            WHERE current_declaration.seance_id = NEW.seance_id
              AND current_declaration.est_courante IS TRUE
              AND current_declaration.rectifie_declaration_id = OLD.id
              AND current_declaration.version = OLD.version + 1
       ) THEN
        RAISE EXCEPTION 'a current declaration must be rectified in the same transaction'
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS declaration_insert_guard ON declaration;
CREATE TRIGGER declaration_insert_guard
BEFORE INSERT ON declaration
FOR EACH ROW EXECUTE FUNCTION suivi_guard_declaration();
"""


GUARD_SQL_V2 = """
CREATE OR REPLACE FUNCTION suivi_guard_declaration() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'declaration is append-only: TRUNCATE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'declaration is append-only: DELETE is prohibited'
            USING ERRCODE = '55000';
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF NEW.est_courante IS DISTINCT FROM TRUE THEN
            RAISE EXCEPTION 'new declarations must be current'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.rectifie_declaration_id IS NULL THEN
            IF NOT EXISTS (
                SELECT 1
                  FROM declaration_lot AS lot
                  JOIN seance AS session_identity
                    ON session_identity.id = NEW.seance_id
                   AND session_identity.classe_id = lot.classe_id
                  JOIN seance_version AS occurrence
                    ON occurrence.seance_id = session_identity.id
                   AND occurrence.date = lot.date
                  JOIN programmation_version AS version
                    ON version.id = occurrence.version_id
                   AND version.statut = 'OFFICIELLE'
                  JOIN programmation_hebdo AS programme
                    ON programme.id = version.programmation_id
                   AND programme.version_courante_id = version.id
                   AND programme.classe_id = lot.classe_id
                 WHERE lot.id = NEW.lot_id
                   AND lot.delegue_id = NEW.declare_par_id
            ) THEN
                RAISE EXCEPTION 'declaration must match the signer, class, day and current session'
                    USING ERRCODE = '23514';
            END IF;
        ELSIF NOT EXISTS (
            SELECT 1
              FROM declaration_lot AS lot
              JOIN declaration_lot AS previous_lot
                ON previous_lot.date = lot.date
              JOIN seance AS session_identity
                ON session_identity.id = NEW.seance_id
               AND session_identity.classe_id = lot.classe_id
              JOIN declaration AS previous
                ON previous.id = NEW.rectifie_declaration_id
               AND previous.seance_id = NEW.seance_id
               AND previous.version + 1 = NEW.version
               AND previous_lot.id = previous.lot_id
             WHERE lot.id = NEW.lot_id
               AND lot.delegue_id = NEW.declare_par_id
        ) THEN
            RAISE EXCEPTION 'invalid rectification version, signer or class/day'
                USING ERRCODE = '23514';
        END IF;

        RETURN NEW;
    END IF;

    IF TG_OP = 'UPDATE'
       AND OLD.est_courante IS TRUE
       AND NEW.est_courante IS FALSE
       AND (to_jsonb(NEW) - ARRAY['est_courante', 'updated_at'])
           IS NOT DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['est_courante', 'updated_at']) THEN
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'declaration signed content is immutable'
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION suivi_require_current_declaration() RETURNS trigger AS $$
BEGIN
    IF OLD.est_courante IS TRUE
       AND NEW.est_courante IS FALSE
       AND NOT EXISTS (
           SELECT 1
             FROM declaration AS current_declaration
            WHERE current_declaration.seance_id = NEW.seance_id
              AND current_declaration.est_courante IS TRUE
              AND current_declaration.rectifie_declaration_id = OLD.id
              AND current_declaration.version = OLD.version + 1
       ) THEN
        RAISE EXCEPTION 'a current declaration must be rectified in the same transaction'
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


def update_declaration_guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(GUARD_SQL_V3)


def restore_declaration_guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER IF EXISTS declaration_insert_guard ON declaration;")
        schema_editor.execute(GUARD_SQL_V2)


class Migration(migrations.Migration):
    dependencies = [
        ("suivi", "0003_enforce_declaration_payload_guards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="declaration",
            name="declaration_rectification_motif_required",
        ),
        migrations.AddConstraint(
            model_name="declaration",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("motif_rectification", ""),
                        ("rectifie_declaration__isnull", True),
                        ("version", 1),
                    ),
                    models.Q(
                        ("rectifie_declaration__isnull", False),
                        django.db.models.lookups.GreaterThan(
                            django.db.models.functions.text.Length(
                                django.db.models.functions.text.Trim(
                                    django.db.models.functions.text.Replace(
                                        django.db.models.functions.text.Replace(
                                            django.db.models.functions.text.Replace(
                                                django.db.models.functions.text.Replace(
                                                    django.db.models.functions.text.Replace(
                                                        django.db.models.functions.text.Replace(
                                                            "motif_rectification",
                                                            models.Value(" "),
                                                            models.Value(""),
                                                        ),
                                                        models.Value("\t"),
                                                        models.Value(""),
                                                    ),
                                                    models.Value("\n"),
                                                    models.Value(""),
                                                ),
                                                models.Value("\r"),
                                                models.Value(""),
                                            ),
                                            models.Value("\x0c"),
                                            models.Value(""),
                                        ),
                                        models.Value("\x0b"),
                                        models.Value(""),
                                    )
                                )
                            ),
                            models.Value(0),
                        ),
                    ),
                    _connector="OR",
                ),
                name="declaration_rectification_metadata_valid",
            ),
        ),
        migrations.RunPython(update_declaration_guards, restore_declaration_guards),
    ]
