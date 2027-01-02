"""Task definitions for the 'importer' app."""

from datetime import timedelta

import structlog

import InvenTree.helpers
import InvenTree.tasks

logger = structlog.get_logger('inventree')


def import_data(session_id: int):
    """Load data from the provided file.

    Attempt to load data from the provided file, and potentially handle any errors.
    """
    import importer.models

    try:
        session = importer.models.DataImportSession.objects.get(pk=session_id)
        logger.info("Loading data from session ID '%s'", session_id)
        session.import_data()
    except (ValueError, importer.models.DataImportSession.DoesNotExist):
        logger.error("Data import session with ID '%s' does not exist", session_id)
        return


@InvenTree.tasks.scheduled_task(InvenTree.tasks.ScheduledTask.DAILY)
def cleanup_import_sessions():
    """Periodically remove old import sessions.

    Every 5 days, remove any importer sessions that are more than 5 days old
    """
    CLEANUP_DAYS = 5

    import importer.models

    if not InvenTree.tasks.check_daily_holdoff('cleanup_import_sessions', CLEANUP_DAYS):
        return

    logger.info('Cleaning old data import sessions')

    before = InvenTree.helpers.current_date() - timedelta(days=CLEANUP_DAYS)

    sessions = importer.models.DataImportSession.objects.filter(timestamp__lte=before)

    if sessions.count() > 0:
        logger.info('Deleting %s old data import sessions', sessions.count())
        sessions.delete()

    InvenTree.tasks.record_task_success('cleanup_import_sessions')


def _get_task_request(user, session_id: int):
    """Construct a request object for use in a background import task.

    Serializers may require a request object (e.g. to determine the user who
    is performing the import), but the original request cannot be passed to
    the background worker - so a new request object is constructed here.
    """
    from urllib.parse import urlparse

    from django.conf import settings
    from django.test.client import RequestFactory
    from django.urls import reverse

    factory_kwargs = {}

    # Use the configured site URL, so that any absolute URLs are generated correctly
    if site_url := getattr(settings, 'SITE_URL', None):
        url = urlparse(site_url)

        if url.hostname:
            factory_kwargs['SERVER_NAME'] = url.hostname
            factory_kwargs['SERVER_PORT'] = str(
                url.port or (443 if url.scheme == 'https' else 80)
            )

            if url.scheme == 'https':
                factory_kwargs['wsgi.url_scheme'] = 'https'

    request = RequestFactory(**factory_kwargs).post(
        reverse('api-import-session-accept-rows', kwargs={'pk': session_id})
    )
    request.user = user

    return request


def _error_message(exc: Exception) -> str:
    """Return a readable error message for the provided exception."""
    from django.core.exceptions import ValidationError as DjangoValidationError

    from rest_framework.exceptions import ValidationError as DRFValidationError
    from rest_framework.serializers import as_serializer_error

    if isinstance(exc, (DjangoValidationError, DRFValidationError)):
        messages = []

        for value in as_serializer_error(exc).values():
            if isinstance(value, (list, tuple)):
                messages.extend(str(v) for v in value)
            else:
                messages.append(str(value))

        return '; '.join(messages)

    return str(exc)


def import_rows(session_id: int, row_ids: list[int], output_id: int, user_id: int):
    """Import the specified rows of data, for the given import session.

    This function is designed to be run by the background worker,
    so that a large import does not block the web server.

    Arguments:
        session_id: The ID of the DataImportSession
        row_ids: The IDs of the DataImportRow objects to import
        output_id: The ID of the DataOutput object used to track progress
        user_id: The ID of the user who requested the import

    - Progress is recorded against the DataOutput object after each row
    - Each row is locked while it is processed, and rows which have already been
      completed are skipped - so a row is never imported twice, even if this task
      is run multiple times (or concurrently)
    """
    from django.contrib.auth.models import User
    from django.db import transaction
    from django.utils.translation import gettext_lazy as _

    import importer.models
    from common.models import DataOutput
    from InvenTree.cache import temporary_session_cache
    from InvenTree.exceptions import log_error

    if (output := DataOutput.objects.filter(pk=output_id).first()) is None:
        logger.warning("import_rows: DataOutput '%s' not found", output_id)
        return

    if output.complete:
        # This task has already been completed
        return

    session = importer.models.DataImportSession.objects.filter(pk=session_id).first()

    if session is None:
        output.mark_failure(error=_('Import session not found'))
        return

    user = User.objects.filter(pk=user_id).first() if user_id else None

    if user is None:
        output.mark_failure(error=_('User not found'))
        return

    request = _get_task_request(user, session_id)

    output.total = len(row_ids)
    output.progress = 0
    output.save()

    try:
        # Background tasks triggered by the imported rows (e.g. BOM validation checks for
        # the same assembly) are batched, and de-duplicated, across all rows - rather than
        # each being checked against the worker queue and offloaded individually.
        # The batch is flushed once all rows have been processed.
        # Note: Tasks triggered by a row which is later rolled back are still offloaded;
        # such tasks re-read the database state when they run, so this is harmless.
        with InvenTree.tasks.batch_offload_tasks(), temporary_session_cache():
            for idx, row_id in enumerate(row_ids):
                with transaction.atomic():
                    row = (
                        importer.models.DataImportRow.objects
                        .select_for_update()
                        .filter(pk=row_id, session=session)
                        .first()
                    )

                    # Rows may have already been imported (or removed) in the meantime
                    if row is not None and row.valid and not row.complete:
                        # Share the session, rather than fetching it again for each row
                        row.session = session
                        row.validate(commit=True, request=request, check_complete=False)

                DataOutput.objects.filter(pk=output.pk).update(progress=idx + 1)

    except Exception as exc:
        log_error(f'importer.session.{session_id}', scope='importer', user_id=user.pk)
        output.refresh_from_db()
        output.mark_failure(error=_error_message(exc))
        return

    session.refresh_from_db()
    session.check_complete()

    output.refresh_from_db()
    output.mark_complete(progress=len(row_ids))
