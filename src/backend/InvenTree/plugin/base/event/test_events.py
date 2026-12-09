"""Unit tests for event triggering functions."""

from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth.models import AnonymousUser, User
from django.db import transaction
from django.test import RequestFactory, TestCase
from django.utils import timezone

from django_q.models import OrmQ

from common.models import InvenTreeSetting
from InvenTree.context import current_request
from plugin.base.event.events import (
    batch_events,
    bulk_trigger_event,
    register_event,
    trigger_event,
)


def strip_timestamp(kwargs: dict) -> dict:
    """Return a copy of the provided event kwargs, without the 'timestamp' entry."""
    return {k: v for k, v in kwargs.items() if k != 'timestamp'}


class BulkEventTriggerTests(TestCase):
    """Unit tests for the bulk_trigger_event function."""

    def test_bulk_trigger_event(self):
        """Test that bulk_trigger_event queues events in a single bulk database write."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        entries = [
            ((idx, idx + 1), {'animal': f'animal_{idx}', 'count': idx})
            for idx in range(10)
        ]

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            # Start with a blank slate
            OrmQ.objects.all().delete()

            # Queuing all 10 events should only take two database queries:
            # one to check the 'ENABLE_PLUGINS_EVENTS' setting, and one bulk_create
            with self.assertNumQueries(2):
                bulk_trigger_event('test.event', entries)

        self.assertEqual(OrmQ.objects.count(), 10)

        # Read out the pending tasks, and check that the args / kwargs match
        queued_tasks = OrmQ.objects.all().order_by('id')

        for task, (args, kwargs) in zip(queued_tasks, entries, strict=True):
            self.assertEqual(task.func(), 'plugin.base.event.events.register_event')
            self.assertEqual(task.group(), 'plugin')
            self.assertEqual(task.args(), ('test.event', *args))
            self.assertIn('timestamp', task.kwargs())
            self.assertEqual(strip_timestamp(task.kwargs()), kwargs)

    def test_bulk_trigger_event_preserves_timestamp(self):
        """Test that bulk_trigger_event does not overwrite a timestamp provided by an entry."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        provided = '2020-01-01T00:00:00+00:00'

        entries = [((), {'id': 1, 'timestamp': provided}), ((), {'id': 2})]

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            OrmQ.objects.all().delete()
            bulk_trigger_event('test.event', entries)

        tasks = list(OrmQ.objects.all().order_by('id'))
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0].kwargs()['timestamp'], provided)
        self.assertNotEqual(tasks[1].kwargs()['timestamp'], provided)


class BatchEventsTests(TestCase):
    """Unit tests for the batch_events() context manager."""

    def setUp(self):
        """Enable plugin events for all tests in this class."""
        super().setUp()
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)
        OrmQ.objects.all().delete()

    def test_events_queued_and_flushed_on_commit(self):
        """Events triggered inside batch_events() are queued and flushed as one bulk write on commit."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic(), batch_events():
                    for idx in range(10):
                        trigger_event('test.event', id=idx, value=f'v{idx}')

                    # Nothing should be queued yet - the batch only flushes on commit
                    self.assertEqual(OrmQ.objects.count(), 0)

        self.assertEqual(OrmQ.objects.count(), 10)

        queued_tasks = OrmQ.objects.all().order_by('id')

        for idx, task in enumerate(queued_tasks):
            self.assertEqual(task.args(), ('test.event',))
            self.assertEqual(
                strip_timestamp(task.kwargs()), {'id': idx, 'value': f'v{idx}'}
            )

    def test_events_grouped_by_name(self):
        """Events with different names in the same batch are flushed as separate bulk writes."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic(), batch_events():
                    for idx in range(5):
                        trigger_event('event.a', id=idx)
                    for idx in range(3):
                        trigger_event('event.b', id=idx)

        self.assertEqual(OrmQ.objects.count(), 8)
        self.assertEqual(
            sum(1 for task in OrmQ.objects.all() if task.args() == ('event.a',)), 5
        )
        self.assertEqual(
            sum(1 for task in OrmQ.objects.all() if task.args() == ('event.b',)), 3
        )

    def test_events_discarded_on_rollback(self):
        """Events queued in a batch are discarded, not fired, if the transaction rolls back."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            with self.captureOnCommitCallbacks(execute=True):
                try:
                    with transaction.atomic(), batch_events():
                        trigger_event('test.event', id=1)
                        raise ValueError('boom')
                except ValueError:
                    pass

        self.assertEqual(OrmQ.objects.count(), 0)

    def test_events_outside_batch_fire_immediately(self):
        """Events triggered outside any batch_events() context are unaffected - fired immediately."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            trigger_event('test.event', id=1)

        # No transaction commit or captureOnCommitCallbacks needed - it was never queued
        self.assertEqual(OrmQ.objects.count(), 1)

    def test_nested_batch_events_share_one_flush(self):
        """A nested batch_events() call reuses the outer batch, rather than flushing twice."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic(), batch_events():
                    trigger_event('test.event', id=1)
                    with batch_events():
                        trigger_event('test.event', id=2)
                    self.assertEqual(OrmQ.objects.count(), 0)

        self.assertEqual(OrmQ.objects.count(), 2)


class EventTimestampTests(TestCase):
    """Unit tests for the 'timestamp' recorded when an event is triggered."""

    def setUp(self):
        """Enable plugin events for all tests in this class."""
        super().setUp()
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)
        OrmQ.objects.all().delete()

    def test_timestamp_recorded(self):
        """A triggered event records the (ISO-8601) time at which it was triggered.

        With timezone support enabled (as in production), the timestamp is timezone aware, in UTC.
        """
        for use_tz in [True, False]:
            with (
                self.subTest(use_tz=use_tz),
                self.settings(
                    USE_TZ=use_tz,
                    PLUGIN_TESTING_EVENTS=True,
                    PLUGIN_TESTING_EVENTS_ASYNC=True,
                ),
            ):
                OrmQ.objects.all().delete()

                before = timezone.now()
                trigger_event('test.event', id=1)
                after = timezone.now()

                task = OrmQ.objects.get()
                timestamp = task.kwargs()['timestamp']

                self.assertIsInstance(timestamp, str)
                recorded = datetime.fromisoformat(timestamp)

                if use_tz:
                    self.assertEqual(recorded.utcoffset(), timedelta(0))
                else:
                    self.assertIsNone(recorded.tzinfo)

                self.assertTrue(before <= recorded <= after)

    def test_duplicate_events_ignore_timestamp(self):
        """Identical events which differ only by timestamp are still deduplicated in the queue."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            trigger_event('test.event', id=1, timestamp='2020-01-01T00:00:00+00:00')
            trigger_event('test.event', id=1, timestamp='2020-01-01T00:00:01+00:00')

            # A different event is not a duplicate
            trigger_event('test.event', id=2, timestamp='2020-01-01T00:00:02+00:00')

        tasks = list(OrmQ.objects.all().order_by('id'))
        self.assertEqual(len(tasks), 2)

        # The first (earliest) event is the one which is kept
        self.assertEqual(
            tasks[0].kwargs(), {'id': 1, 'timestamp': '2020-01-01T00:00:00+00:00'}
        )
        self.assertEqual(tasks[1].kwargs()['id'], 2)

    def test_batched_timestamp_is_trigger_time(self):
        """A batched event records the time it was triggered, not the time the batch was flushed."""
        trigger_time = timezone.now() - timedelta(hours=1)

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic(), batch_events():
                    with mock.patch(
                        'plugin.base.event.events.timezone.now',
                        return_value=trigger_time,
                    ):
                        trigger_event('test.event', id=1)

        task = OrmQ.objects.get()
        self.assertEqual(task.kwargs()['timestamp'], trigger_time.isoformat())

    def test_timestamp_passed_to_plugin(self):
        """The recorded timestamp is passed through to the plugin's process_event() method."""
        timestamp = '2020-01-01T00:00:00+00:00'

        plugin = mock.MagicMock()
        plugin.slug = 'mockplugin'
        plugin.wants_process_event.return_value = True

        with (
            self.settings(PLUGIN_TESTING=True, PLUGIN_TESTING_EVENTS=True),
            mock.patch('plugin.base.event.events.registry') as registry,
        ):
            registry.with_mixin.return_value = [plugin]
            registry.get_plugin.return_value = plugin

            register_event('test.event', id=1, timestamp=timestamp)

        plugin.process_event.assert_called_once_with(
            'test.event', id=1, timestamp=timestamp
        )


class EventUserTests(TestCase):
    """Unit tests for the 'user_id' added to events triggered by an authenticated user."""

    @classmethod
    def setUpTestData(cls):
        """Create a test user."""
        super().setUpTestData()
        cls.user = User.objects.create_user(username='event_user', password='password')

    def setUp(self):
        """Enable plugin events for all tests in this class."""
        super().setUp()
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)
        OrmQ.objects.all().delete()

    def user_request(self, user=None):
        """Return a context in which the provided user is the current request user."""
        request = RequestFactory().get('/')
        request.user = user or self.user
        return current_request(request)

    def queued_kwargs(self) -> list[dict]:
        """Return the kwargs of all queued event tasks, in order."""
        return [task.kwargs() for task in OrmQ.objects.all().order_by('id')]

    def test_user_id_added(self):
        """An event triggered within an authenticated request includes the user ID."""
        with (
            self.settings(PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True),
            self.user_request(),
        ):
            trigger_event('test.event', id=1)

        self.assertEqual(self.queued_kwargs()[0]['user_id'], self.user.pk)

    def test_no_user(self):
        """No user_id is added if there is no current request, or the user is not authenticated."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            trigger_event('test.event', id=1)

            with self.user_request(AnonymousUser()):
                trigger_event('test.event', id=2)

        kwargs = self.queued_kwargs()
        self.assertEqual(len(kwargs), 2)

        for entry in kwargs:
            self.assertNotIn('user_id', entry)

    def test_user_id_not_overridden(self):
        """A user_id explicitly provided by the caller (including None) is not overridden."""
        other = User.objects.create_user(username='other_user', password='password')

        with (
            self.settings(PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True),
            self.user_request(),
        ):
            trigger_event('test.event', id=1, user_id=other.pk)
            trigger_event('test.event', id=2, user_id=None)

        kwargs = self.queued_kwargs()
        self.assertEqual(kwargs[0]['user_id'], other.pk)
        self.assertIsNone(kwargs[1]['user_id'])

    def test_batched_user_id(self):
        """A batched event records the user at trigger time, even if flushed outside the request."""
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic(), batch_events():
                    with self.user_request():
                        trigger_event('test.event', id=1)
                    trigger_event('test.event', id=2)

        kwargs = self.queued_kwargs()
        self.assertEqual(kwargs[0]['user_id'], self.user.pk)
        self.assertNotIn('user_id', kwargs[1])

    def test_bulk_trigger_user_id(self):
        """bulk_trigger_event adds the current user ID to entries which do not provide one."""
        entries = [((), {'id': 1}), ((), {'id': 2, 'user_id': None})]

        with (
            self.settings(PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True),
            self.user_request(),
        ):
            bulk_trigger_event('test.event', entries)

        kwargs = self.queued_kwargs()
        self.assertEqual(kwargs[0]['user_id'], self.user.pk)
        self.assertIsNone(kwargs[1]['user_id'])
