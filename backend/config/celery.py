import os

from celery import Celery  # type: ignore[import-untyped]
from celery.schedules import crontab  # type: ignore[import-untyped]

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("pedago_pilot")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
app.conf.beat_schedule = {
    "alerts-evaluate-rules": {
        "task": "alerts.evaluate_periodic_rules",
        "schedule": 900.0,
    },
    "alerts-dispatch-email-outbox": {
        "task": "alerts.dispatch_email_outbox",
        "schedule": 60.0,
    },
    "alerts-no-programming-monday": {
        "task": "alerts.evaluate_periodic_rules",
        "schedule": crontab(minute=0, hour=10, day_of_week="monday"),
    },
    # One shared evaluation at 18:00 Abidjan handles both daily delegate
    # reminders and the Friday rolling seven-day summary.
    "alerts-evening-18h-abidjan": {
        "task": "alerts.evaluate_periodic_rules",
        "schedule": crontab(minute=0, hour=18),
    },
    "archive-retained-data": {
        "task": "audit.archive_old_data",
        "schedule": crontab(minute=15, hour=2),
    },
}
