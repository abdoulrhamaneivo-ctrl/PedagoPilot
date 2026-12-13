from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("imports", "0001_initial")]

    operations = [
        migrations.RemoveConstraint(
            model_name="importdocument",
            name="import_actor_sha256_idempotency_uniq",
        ),
    ]
