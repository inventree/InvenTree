"""Tasks (processes that get offloaded) for common app."""

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import AppRegistryNotReady
from django.core.files.storage import default_storage
from django.db.utils import IntegrityError, OperationalError

import feedparser
import requests
import structlog
from opentelemetry import trace

import common.models
import InvenTree.helpers
from InvenTree.tasks import ScheduledTask, scheduled_task

tracer = trace.get_tracer(__name__)
logger = structlog.get_logger('inventree')


@tracer.start_as_current_span('cleanup_old_data_outputs')
@scheduled_task(ScheduledTask.DAILY)
def cleanup_old_data_outputs():
    """Remove old data outputs from the database."""
    # Remove any outputs which are older than 5 days
    # Note: Remove them individually, to ensure that the files are removed too
    threshold = InvenTree.helpers.current_date() - timedelta(days=5)

    for output in common.models.DataOutput.objects.filter(created__lte=threshold):
        output.delete()

    cleanup_empty_data_output_dirs()


def cleanup_empty_data_output_dirs(min_age: timedelta = timedelta(hours=1)):
    """Remove empty per-output subdirectories from the data output directory.

    Each DataOutput file is stored in its own random subdirectory.
    When the file is deleted, filesystem-based storage backends leave the
    (now empty) directory behind. Object storage (e.g. S3) has no real
    directories, so nothing is listed here and this is a no-op.

    Arguments:
        min_age: Only remove directories older than this, to avoid racing
            against an output file which is currently being written.
    """
    base = common.models.DATA_OUTPUT_DIR

    try:
        if not default_storage.exists(base):
            return
        subdirs, _files = default_storage.listdir(base)
    except (NotImplementedError, OSError):
        return

    threshold = InvenTree.helpers.current_time() - min_age

    for subdir in subdirs:
        path = f'{base}/{subdir}'

        try:
            dirs, files = default_storage.listdir(path)

            if dirs or files:
                continue

            if default_storage.get_modified_time(path) > threshold:
                continue

            default_storage.delete(path)
        except (NotImplementedError, OSError):
            # Directory not empty (written concurrently) or unsupported backend
            continue


@tracer.start_as_current_span('delete_old_api_calls')
@scheduled_task(ScheduledTask.DAILY)
def delete_old_api_calls():
    """Delete recorded API calls older than API_CALL_RETENTION_DAYS."""
    import common.api_calls

    try:
        common.api_calls.delete_old_records()
    except (AppRegistryNotReady, OperationalError):  # pragma: no cover
        logger.info("Could not perform 'delete_old_api_calls' - database not ready")


@tracer.start_as_current_span('update_news_feed')
@scheduled_task(ScheduledTask.DAILY)
def update_news_feed():
    """Update the newsfeed."""
    try:
        from common.models import NewsFeedEntry
    except AppRegistryNotReady:  # pragma: no cover
        logger.info("Could not perform 'update_news_feed' - App registry not ready")
        return

    # News feed isn't defined, no need to continue
    if not settings.INVENTREE_NEWS_URL or not isinstance(
        settings.INVENTREE_NEWS_URL, str
    ):
        return

    # Fetch and parse feed
    try:
        feed = requests.get(settings.INVENTREE_NEWS_URL, timeout=30)
        d = feedparser.parse(feed.content)
    except Exception:  # pragma: no cover
        logger.warning('update_news_feed: Error parsing the newsfeed')
        return

    # Get a reference list
    id_list = [a.feed_id for a in NewsFeedEntry.objects.all()]

    # Iterate over entries
    for entry in d.entries:
        # Check if id already exists
        if entry.id in id_list:
            continue

        # Enforce proper links for the entries
        if entry.link and str(entry.link).startswith('/'):
            entry.link = settings.INVENTREE_BASE_URL + str(entry.link)

        # Create entry
        try:
            NewsFeedEntry.objects.create(
                feed_id=entry.id,
                title=entry.title,
                link=entry.link,
                published=entry.published,
                author=entry.author,
                summary=entry.summary,
            )
        except (IntegrityError, OperationalError):
            # Sometimes errors-out on database start-up
            pass

    logger.info('update_news_feed: Sync done')


@tracer.start_as_current_span('delete_old_notes_images')
@scheduled_task(ScheduledTask.DAILY)
def delete_old_notes_images():
    """Remove old, unreferenced notes images from the database.

    Each NotesImage is linked to a specific Note via a required foreign key, so
    (unlike the pre-refactor version of this task) we only need to check whether
    the image is still referenced in *that one* note's content, rather than
    searching every note-supporting model's table for a matching substring.

    Anything older than ~3 months is removed, unless it is still referenced in
    its associated note's content. Images whose file no longer exists in storage
    are removed regardless of age, since there's nothing left to keep around.
    """
    try:
        from common.models import NotesImage
    except AppRegistryNotReady:
        logger.info(
            "Could not perform 'delete_old_notes_images' - App registry not ready"
        )
        return

    # Remove any images whose file no longer exists in storage, regardless of
    # age - there's nothing left to keep around
    for image in NotesImage.objects.all():
        if not image.image or not default_storage.exists(image.image.name):
            logger.info(
                'delete_old_notes_images: Deleting image %s - file does not exist',
                image.pk,
            )
            image.delete()

    before = InvenTree.helpers.current_date() - timedelta(days=90)

    old_images = NotesImage.objects.filter(date__lte=before).select_related('note')

    for image in old_images:
        if image.image.url not in image.note.content:
            logger.info(
                'delete_old_notes_images: Deleting image %s - not referenced by note %s',
                image.pk,
                image.note.pk,
            )
            image.delete()


@tracer.start_as_current_span('rebuild_parameters')
def rebuild_parameters(template_id):
    """Rebuild all parameters for a given template.

    This function is called when a base template is changed,
    which may cause the base unit to be adjusted.
    """
    from common.models import Parameter, ParameterTemplate

    try:
        template = ParameterTemplate.objects.get(pk=template_id)
    except ParameterTemplate.DoesNotExist:
        return

    parameters = Parameter.objects.filter(template=template)

    n = 0

    for parameter in parameters:
        # Update the parameter if the numeric value has changed
        value_old = parameter.data_numeric
        parameter.calculate_numeric_value()

        if value_old != parameter.data_numeric:
            parameter.full_clean()
            parameter.save()
            n += 1

    if n > 0:
        logger.info("Rebuilt %s parameters for template '%s'", n, template.name)


@tracer.start_as_current_span('rebuild_attachment')
def rebuild_attachment(attachment_id: int):
    """Rebuild the given attachment, if possible.

    This task is called whenever an attachment is saved, and perform the following tasks:

    - Check if the attachment is an image file, and update the "is_image" field accordingly
    - Attempt to generate a thumbnail for the attachment
    """
    from common.models import Attachment

    try:
        attachment = Attachment.objects.get(pk=attachment_id)
    except Attachment.DoesNotExist:
        logger.warning(
            'rebuild_attachment: Attachment %s does not exist', attachment_id
        )
        return

    attachment.is_image = attachment.check_is_image()
    attachment.generate_thumbnail()
    attachment.save(rebuild=False)


@tracer.start_as_current_span('process_webhook_message')
def process_webhook_message(message_id: str):
    """Process a single received webhook message (offloaded after it is received)."""
    import common.webhooks

    common.webhooks.process_message(message_id)


@tracer.start_as_current_span('retry_webhook_messages')
@scheduled_task(ScheduledTask.MINUTES, 5)
def retry_webhook_messages():
    """Queue webhook messages which are due for another processing attempt."""
    import common.webhooks

    try:
        common.webhooks.retry_messages()
    except (AppRegistryNotReady, OperationalError):  # pragma: no cover
        logger.info('Could not retry webhook messages - database not ready')


@tracer.start_as_current_span('delete_old_webhook_messages')
@scheduled_task(ScheduledTask.DAILY)
def delete_old_webhook_messages():
    """Delete webhook messages older than WEBHOOK_RETENTION_DAYS."""
    import common.webhooks

    try:
        common.webhooks.delete_old_messages()
    except (AppRegistryNotReady, OperationalError):  # pragma: no cover
        logger.info('Could not delete old webhook messages - database not ready')
