from django.db import migrations

CURRENT_PAYLOAD_CHECK_SQL = """
ALTER TABLE alerte_progression
DROP CONSTRAINT IF EXISTS alerte_payload_numeric_summary_only;

ALTER TABLE alerte_progression
ADD CONSTRAINT alerte_payload_numeric_summary_only CHECK (
    jsonb_typeof(payload) = 'object'
    AND payload - ARRAY[
        'heures_effectuees_min',
        'heures_restantes_min',
        'nombre_seances',
        'numero_semaine',
        'date_reference',
        'periode_debut',
        'periode_fin'
    ] = '{}'::jsonb
    AND (
        NOT (payload ? 'heures_effectuees_min')
        OR CASE
            WHEN jsonb_typeof(payload -> 'heures_effectuees_min') = 'number'
            THEN (payload ->> 'heures_effectuees_min')::numeric >= 0
                 AND (payload ->> 'heures_effectuees_min')::numeric
                     = trunc((payload ->> 'heures_effectuees_min')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'heures_restantes_min')
        OR CASE
            WHEN jsonb_typeof(payload -> 'heures_restantes_min') = 'number'
            THEN (payload ->> 'heures_restantes_min')::numeric >= 0
                 AND (payload ->> 'heures_restantes_min')::numeric
                     = trunc((payload ->> 'heures_restantes_min')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'nombre_seances')
        OR CASE
            WHEN jsonb_typeof(payload -> 'nombre_seances') = 'number'
            THEN (payload ->> 'nombre_seances')::numeric >= 0
                 AND (payload ->> 'nombre_seances')::numeric
                     = trunc((payload ->> 'nombre_seances')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'numero_semaine')
        OR CASE
            WHEN jsonb_typeof(payload -> 'numero_semaine') = 'number'
            THEN (payload ->> 'numero_semaine')::numeric >= 1
                 AND (payload ->> 'numero_semaine')::numeric <= 53
                 AND (payload ->> 'numero_semaine')::numeric
                     = trunc((payload ->> 'numero_semaine')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'date_reference')
        OR CASE
            WHEN jsonb_typeof(payload -> 'date_reference') = 'string'
                 AND payload ->> 'date_reference' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            THEN (payload ->> 'date_reference')::date IS NOT NULL
            ELSE FALSE
        END
    )
    AND ((payload ? 'periode_debut') = (payload ? 'periode_fin'))
    AND (
        NOT (payload ? 'periode_debut')
        OR CASE
            WHEN jsonb_typeof(payload -> 'periode_debut') = 'string'
                 AND payload ->> 'periode_debut' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                 AND jsonb_typeof(payload -> 'periode_fin') = 'string'
                 AND payload ->> 'periode_fin' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            THEN (payload ->> 'periode_debut')::date <= (payload ->> 'periode_fin')::date
            ELSE FALSE
        END
    )
);
"""

PREVIOUS_PAYLOAD_CHECK_SQL = """
ALTER TABLE alerte_progression
DROP CONSTRAINT IF EXISTS alerte_payload_numeric_summary_only;

ALTER TABLE alerte_progression
ADD CONSTRAINT alerte_payload_numeric_summary_only CHECK (
    jsonb_typeof(payload) = 'object'
    AND payload - ARRAY[
        'heures_effectuees_min',
        'heures_restantes_min',
        'nombre_seances',
        'numero_semaine',
        'date_reference'
    ] = '{}'::jsonb
    AND (
        NOT (payload ? 'heures_effectuees_min')
        OR CASE
            WHEN jsonb_typeof(payload -> 'heures_effectuees_min') = 'number'
            THEN (payload ->> 'heures_effectuees_min')::numeric >= 0
                 AND (payload ->> 'heures_effectuees_min')::numeric
                     = trunc((payload ->> 'heures_effectuees_min')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'heures_restantes_min')
        OR CASE
            WHEN jsonb_typeof(payload -> 'heures_restantes_min') = 'number'
            THEN (payload ->> 'heures_restantes_min')::numeric >= 0
                 AND (payload ->> 'heures_restantes_min')::numeric
                     = trunc((payload ->> 'heures_restantes_min')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'nombre_seances')
        OR CASE
            WHEN jsonb_typeof(payload -> 'nombre_seances') = 'number'
            THEN (payload ->> 'nombre_seances')::numeric >= 0
                 AND (payload ->> 'nombre_seances')::numeric
                     = trunc((payload ->> 'nombre_seances')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'numero_semaine')
        OR CASE
            WHEN jsonb_typeof(payload -> 'numero_semaine') = 'number'
            THEN (payload ->> 'numero_semaine')::numeric >= 1
                 AND (payload ->> 'numero_semaine')::numeric <= 53
                 AND (payload ->> 'numero_semaine')::numeric
                     = trunc((payload ->> 'numero_semaine')::numeric)
            ELSE FALSE
        END
    )
    AND (
        NOT (payload ? 'date_reference')
        OR CASE
            WHEN jsonb_typeof(payload -> 'date_reference') = 'string'
                 AND payload ->> 'date_reference' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            THEN (payload ->> 'date_reference')::date IS NOT NULL
            ELSE FALSE
        END
    )
);
"""


def update_payload_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(CURRENT_PAYLOAD_CHECK_SQL)


def restore_payload_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(PREVIOUS_PAYLOAD_CHECK_SQL)


class Migration(migrations.Migration):
    dependencies = [("alerts", "0003_alerteseuils_remove_alerte_alerte_type_allowed_and_more")]

    operations = [
        migrations.RunPython(update_payload_guard, restore_payload_guard),
    ]
