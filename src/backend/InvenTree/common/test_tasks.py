"""Tests for tasks in app common."""

import re
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings
from django.utils import timezone

import requests

from common.models import DataOutput, NewsFeedEntry, NotificationEntry
from common.settings import set_global_setting
from InvenTree.tasks import offload_task

from . import tasks as common_tasks


class TaskTest(TestCase):
    """Tests for common tasks."""

    def test_delete_old_notifications(self):
        """Test that old notification entries are deleted according to the setting.

        Previously, a second task in common.tasks deleted entries after a
        hard-coded 90 days, silently capping INVENTREE_DELETE_NOTIFICATIONS_DAYS.
        """
        from InvenTree.tasks import delete_old_notifications

        # The duplicate task has been removed
        self.assertFalse(hasattr(common_tasks, 'delete_old_notifications'))

        # Empty run
        self.assertEqual(NotificationEntry.objects.all().count(), 0)
        offload_task(delete_old_notifications)

        now = timezone.now()

        for key, age in [('recent', 10), ('medium', 100), ('old', 200)]:
            NotificationEntry.objects.create(key=key, uid=1)
            NotificationEntry.objects.filter(key=key).update(
                updated=now - timedelta(days=age)
            )

        # Retention period longer than 90 days is respected
        set_global_setting('INVENTREE_DELETE_NOTIFICATIONS_DAYS', 150)
        offload_task(delete_old_notifications)

        self.assertEqual(
            set(NotificationEntry.objects.values_list('key', flat=True)),
            {'recent', 'medium'},
        )

        # Shorter retention period
        set_global_setting('INVENTREE_DELETE_NOTIFICATIONS_DAYS', 30)
        offload_task(delete_old_notifications)

        self.assertEqual(
            list(NotificationEntry.objects.values_list('key', flat=True)), ['recent']
        )


class DataOutputStorageTests(TestCase):
    """Tests for DataOutput file storage paths and cleanup."""

    PATH_REGEX = r'^data_output/[0-9a-f]{32}/%s$'

    def setUp(self):
        """Use a temporary media directory for each test."""
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        media = override_settings(MEDIA_ROOT=tmp.name)
        media.enable()
        self.addCleanup(media.disable)

    def create_output(self, filename: str, data: bytes = b'a,b,c') -> DataOutput:
        """Create a completed DataOutput with an attached file."""
        output = DataOutput.objects.create(output_type='export')
        output.mark_complete(output=ContentFile(data, filename))
        return output

    def test_filename_preserved(self):
        """Repeated outputs with the same name keep the exact filename."""
        outputs = [self.create_output('InvenTree_Part.csv') for _ in range(3)]
        names = [o.output.name for o in outputs]

        for name in names:
            self.assertRegex(name, self.PATH_REGEX % re.escape('InvenTree_Part.csv'))
            self.assertTrue(default_storage.exists(name))

        # Each output lives in its own unique subdirectory
        self.assertEqual(len(set(names)), 3)

        # Contents are not overwritten by later outputs
        outputs[0].output.open('rb')
        self.assertEqual(outputs[0].output.read(), b'a,b,c')
        outputs[0].output.close()

    def test_directory_components_stripped(self):
        """Directory components in the requested filename are discarded."""
        output = self.create_output('../../../etc/evil.csv')
        self.assertRegex(output.output.name, self.PATH_REGEX % re.escape('evil.csv'))

    def test_long_filename(self):
        """A long filename fits within the field without truncation."""
        filename = 'x' * 150 + '.pdf'
        output = self.create_output(filename)
        self.assertTrue(output.output.name.endswith(filename))

    def test_cleanup_empty_dirs(self):
        """Empty output directories are removed; others are kept."""
        removed = self.create_output('old.csv')
        kept = self.create_output('kept.csv')

        removed_dir = removed.output.name.rsplit('/', 1)[0]
        kept_dir = kept.output.name.rsplit('/', 1)[0]

        # django-cleanup removes the file once the transaction commits
        with self.captureOnCommitCallbacks(execute=True):
            removed.delete()

        self.assertTrue(default_storage.exists(removed_dir))
        self.assertEqual(default_storage.listdir(removed_dir), ([], []))

        # Recently created directories are not touched
        common_tasks.cleanup_empty_data_output_dirs()
        self.assertTrue(default_storage.exists(removed_dir))

        common_tasks.cleanup_empty_data_output_dirs(min_age=timedelta(0))
        self.assertFalse(default_storage.exists(removed_dir))

        # Non-empty directory (and its file) remain
        self.assertTrue(default_storage.exists(kept_dir))
        self.assertTrue(default_storage.exists(kept.output.name))

    def test_cleanup_no_directory(self):
        """Cleanup is a no-op when no outputs have been generated yet."""
        self.assertFalse(default_storage.exists('data_output'))
        common_tasks.cleanup_empty_data_output_dirs(min_age=timedelta(0))

    def test_cleanup_old_outputs(self):
        """The daily task removes old outputs, their files and directories."""
        output = self.create_output('report.pdf')
        name = output.output.name
        DataOutput.objects.filter(pk=output.pk).update(
            created=timezone.now().date() - timedelta(days=10)
        )

        with (
            self.captureOnCommitCallbacks(execute=True),
            patch.object(
                common_tasks,
                'cleanup_empty_data_output_dirs',
                wraps=common_tasks.cleanup_empty_data_output_dirs,
            ) as cleanup,
        ):
            common_tasks.cleanup_old_data_outputs()

        cleanup.assert_called_once()
        self.assertFalse(DataOutput.objects.filter(pk=output.pk).exists())
        self.assertFalse(default_storage.exists(name))


# Needs to be set to allow SQLite to store entries.
# Use override_settings (not direct assignment) so that the setting is restored
# afterwards, and the database connection timezone is updated to match -
# otherwise later tests see naive datetimes from the database (on PostgreSQL)
@override_settings(USE_TZ=True)
class NewsFeedTests(TestCase):
    """Tests for update_news_feed task.

    Tests cover different networking and addressing possibilities.
    """

    def setUp(self):
        """Setup for tests."""
        # Store setting to restore on teardown
        self.news_url = settings.INVENTREE_NEWS_URL

        NewsFeedEntry.objects.all().delete()

    def tearDown(self):
        """Teardown for tests."""
        # Restore proper setting
        settings.INVENTREE_NEWS_URL = self.news_url

        NewsFeedEntry.objects.all().delete()

    def test_valid_url(self):
        """Tests that news feed is updated when accessing a valid URL."""
        try:
            common_tasks.update_news_feed()
        except Exception as ex:  # pragma: no cover
            self.fail(f'News feed raised exceptions: {ex}')

        self.assertNotEqual(NewsFeedEntry.objects.all().count(), 0)

    def test_connection_error(self):
        """Test connecting to an unavailable endpoint.

        This also emulates calling the endpoint behind a blocking proxy.
        """
        settings.INVENTREE_NEWS_URL = 'http://10.255.255.1:81'

        # Simulate the connection timing out, rather than waiting for a real timeout
        with (
            patch(
                'common.tasks.requests.get',
                side_effect=requests.exceptions.ConnectTimeout,
            ) as mock_get,
            self.assertLogs('inventree', level='WARNING'),
        ):
            common_tasks.update_news_feed()

        mock_get.assert_called_once_with(settings.INVENTREE_NEWS_URL, timeout=30)

        self.assertEqual(NewsFeedEntry.objects.all().count(), 0)

    def test_unset_url(self):
        """Test that no call is made to news feed if URL setting is invalid."""
        settings.INVENTREE_NEWS_URL = ''

        self.assertTrue(
            offload_task(common_tasks.update_news_feed)
        )  # Task considered complete
        self.assertEqual(
            NewsFeedEntry.objects.all().count(), 0
        )  # No Feed entries created

        settings.INVENTREE_NEWS_URL = 0

        self.assertTrue(
            offload_task(common_tasks.update_news_feed)
        )  # Task considered complete
        self.assertEqual(
            NewsFeedEntry.objects.all().count(), 0
        )  # No Feed entries created

        settings.INVENTREE_NEWS_URL = None

        self.assertTrue(
            offload_task(common_tasks.update_news_feed)
        )  # Task considered complete
        self.assertEqual(
            NewsFeedEntry.objects.all().count(), 0
        )  # No Feed entries created
