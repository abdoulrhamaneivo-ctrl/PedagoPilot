"""Periodic archival tasks for retained data."""

from celery import shared_task  # type: ignore[import-untyped]

from apps.audit.retention import archiver_donnees_anciennes


@shared_task(name="audit.archive_old_data", ignore_result=True)  # type: ignore[untyped-decorator]
def archive_old_data() -> int:
    return archiver_donnees_anciennes()
