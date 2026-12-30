"""Tests for rate limiting of calls made with APICallMixin."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

import requests_mock

from common.models import ApiCallRecord
from common.settings import get_global_setting, set_global_setting
from plugin import InvenTreePlugin
from plugin._internal.base import MixinBase
from plugin.base.integration.api import ratelimit
from plugin.base.integration.test_api_call import RecordingMixin
from plugin.mixins import APICallMixin, api
from plugin.models import PluginConfig

BASE = 'https://api.example.com'
START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


class LimitedPlugin(RecordingMixin, APICallMixin, InvenTreePlugin):
    """Plugin with rate limits, used for testing."""

    NAME = 'RateLimitTest'
    SLUG = 'ratelimittest'

    API_RATE_LIMITS = ['3/minute']

    def get_api_url(self):
        """Provide the URL dynamically."""
        return BASE


class UnlimitedPlugin(RecordingMixin, APICallMixin, InvenTreePlugin):
    """Plugin without rate limits, used for testing."""

    NAME = 'RateLimitNone'
    SLUG = 'ratelimitnone'

    def get_api_url(self):
        """Provide the URL dynamically."""
        return BASE


class ApiClient(RecordingMixin, APICallMixin, MixinBase):
    """A helper class which makes calls on behalf of a plugin (or of no plugin)."""

    API_RATE_LIMITS = ['1/minute']

    def __init__(self, plugin=None):
        """Store the owning plugin."""
        super().__init__()
        self.plugin = plugin

    def get_api_url(self):
        """Provide the URL dynamically."""
        return BASE


class Clock:
    """A controllable replacement for ratelimit._now()."""

    def __init__(self):
        """Start at a fixed time."""
        self.now = START

    def __call__(self):
        """Return the current (fake) time."""
        return self.now

    def advance(self, seconds: float):
        """Move the clock forward."""
        self.now += timedelta(seconds=seconds)


class RateLimitParsingTest(TestCase):
    """Parsing of rate limits and Retry-After values."""

    def test_parse_rate(self):
        """Valid rates are parsed into calls per period."""
        cases = {
            '120/minute': (120, 60),
            '1000/day': (1000, 86400),
            '5/s': (5, 1),
            '10/5min': (10, 300),
            '2 / hours': (2, 3600),
            '1/2d': (1, 172800),
        }

        for rate, (count, period) in cases.items():
            with self.subTest(rate=rate):
                limit = ratelimit.parse_rate(rate)
                self.assertEqual(limit.count, count)
                self.assertEqual(limit.period, period)
                self.assertEqual(limit.rate, rate.strip())

    def test_parse_rate_invalid(self):
        """Invalid rates are rejected."""
        for rate in [
            '',
            '120',
            'minute',
            '0/minute',
            '10/0min',
            '10/fortnight',
            '-1/s',
        ]:
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                ratelimit.parse_rate(rate)

    def test_parse_retry_after(self):
        """Retry-After can be a number of seconds, or an HTTP date."""
        self.assertEqual(ratelimit.parse_retry_after('30'), 30)
        self.assertEqual(ratelimit.parse_retry_after(' 1.5 '), 1.5)

        # Limited to MAX_RETRY_AFTER
        self.assertEqual(ratelimit.parse_retry_after('999999'), 3600)

        future = datetime.now(timezone.utc) + timedelta(seconds=120)
        seconds = ratelimit.parse_retry_after(format_datetime(future, usegmt=True))
        self.assertAlmostEqual(seconds, 120, delta=5)

        for value in [None, '', 'soon', '0', '-5', 'nan']:
            with self.subTest(value=value):
                self.assertIsNone(ratelimit.parse_retry_after(value))


@patch('plugin.base.integration.api.ratelimit._now', new_callable=Clock)
class RateLimitTest(TestCase):
    """Enforcement of rate limits, stored in the plugin metadata."""

    def setUp(self):
        """Create the plugin."""
        super().setUp()
        self.plugin = LimitedPlugin()

    def acquire(self, *rates):
        """Use up one call from the given limits."""
        ratelimit.acquire(self.plugin, [ratelimit.parse_rate(r) for r in rates])

    def state(self) -> dict:
        """Return the stored rate limit state."""
        config = PluginConfig.objects.get(key=self.plugin.slug)
        return (config.metadata or {}).get(ratelimit.RATE_LIMIT_METADATA_KEY, {})

    def test_burst_then_steady_rate(self, clock):
        """A full burst is allowed, then one call per interval."""
        for _ in range(3):
            self.acquire('3/minute')

        with self.assertRaises(api.ApiThrottledError) as err:
            self.acquire('3/minute')

        self.assertAlmostEqual(err.exception.retry_after, 20)

        # Not yet...
        clock.advance(19)

        with self.assertRaises(api.ApiThrottledError) as err:
            self.acquire('3/minute')

        self.assertAlmostEqual(err.exception.retry_after, 1)

        # ...and now one more call is allowed
        clock.advance(1)
        self.acquire('3/minute')

        with self.assertRaises(api.ApiThrottledError):
            self.acquire('3/minute')

        # After a full period, the whole burst is available again
        clock.advance(60)

        for _ in range(3):
            self.acquire('3/minute')

    def test_multiple_limits(self, clock):
        """Every limit must allow the call; a refused call uses up none of them."""
        self.acquire('5/minute', '2/hour')
        self.acquire('5/minute', '2/hour')
        before = self.state()

        # Refused by the hourly limit...
        with self.assertRaises(api.ApiThrottledError) as err:
            self.acquire('5/minute', '2/hour')

        # ...so the minute limit was not used up either
        self.assertEqual(self.state(), before)
        self.assertAlmostEqual(err.exception.retry_after, 1800)

    def test_limits_dropped(self, clock):
        """State for limits which are no longer declared is removed."""
        self.acquire('5/minute', '2/hour')
        self.assertEqual(set(self.state()['limits']), {'5/minute', '2/hour'})

        self.acquire('5/minute')
        self.assertEqual(set(self.state()['limits']), {'5/minute'})

    def test_block(self, clock):
        """block() refuses calls until the time has passed; a longer block is kept."""
        ratelimit.block(self.plugin, 30)
        ratelimit.block(self.plugin, 10)

        with self.assertRaises(api.ApiThrottledError) as err:
            self.acquire('3/minute')

        self.assertAlmostEqual(err.exception.retry_after, 30)

        clock.advance(30)
        self.acquire('3/minute')
        self.assertNotIn('blocked_until', self.state())

    def test_metadata_kept(self, clock):
        """Metadata stored by others is kept, and PluginConfig.save() is not called."""
        config = self.plugin.plugin_config()
        config.set_metadata('other-plugin', {'value': 1})

        with patch.object(PluginConfig, 'save') as save:
            self.acquire('3/minute')
            ratelimit.block(self.plugin, 5)

        save.assert_not_called()

        config.refresh_from_db()
        self.assertEqual(config.metadata['other-plugin'], {'value': 1})
        self.assertIn('limits', config.metadata[ratelimit.RATE_LIMIT_METADATA_KEY])
        self.assertIn(
            'blocked_until', config.metadata[ratelimit.RATE_LIMIT_METADATA_KEY]
        )

        ratelimit.reset(self.plugin)
        config.refresh_from_db()
        self.assertNotIn(ratelimit.RATE_LIMIT_METADATA_KEY, config.metadata)
        self.assertEqual(config.metadata['other-plugin'], {'value': 1})

    def test_invalid_state(self, clock):
        """Invalid stored state is ignored, rather than breaking calls."""
        config = self.plugin.plugin_config()
        config.set_metadata(
            ratelimit.RATE_LIMIT_METADATA_KEY,
            {'limits': {'3/minute': 'not a time'}, 'blocked_until': 12},
        )

        self.acquire('3/minute')

        config.set_metadata(ratelimit.RATE_LIMIT_METADATA_KEY, 'garbage')
        self.acquire('3/minute')


@requests_mock.Mocker()
@patch('plugin.base.integration.api.ratelimit._now', new_callable=Clock)
class ApiCallRateLimitTest(TestCase):
    """Rate limits applied by api_call()."""

    def test_api_call_throttled(self, m, clock):
        """Calls over the limit are refused without a request, and recorded as throttled."""
        m.get(f'{BASE}/items', json={'ok': True})
        plugin = LimitedPlugin()

        for _ in range(3):
            self.assertEqual(plugin.api_call('items', key='items'), {'ok': True})

        # Raised even without raise_for_status: there is no response to return
        with patch('common.api_calls.log_failure') as log_failure:
            for _ in range(10):
                with self.assertRaises(api.ApiThrottledError) as err:
                    plugin.api_call('items', key='items', log_error=True)

        self.assertEqual(m.call_count, 3)
        self.assertAlmostEqual(err.exception.retry_after, 20)
        self.assertEqual(plugin.last.status, api.ApiCallStatus.THROTTLED)
        self.assertEqual(plugin.last.attempts, 0)

        # Not reported as a failure of the external API
        log_failure.assert_not_called()

        self.assertEqual(
            ApiCallRecord.objects.filter(
                plugin=plugin.slug, status=ApiCallRecord.Status.THROTTLED
            ).count(),
            10,
        )

        clock.advance(20)
        plugin.api_call('items')
        self.assertEqual(m.call_count, 4)

    def test_dynamic_limits(self, m, clock):
        """get_api_rate_limits() can provide the limits, e.g. from a setting."""
        m.get(f'{BASE}/items', json={})
        plugin = LimitedPlugin()

        with patch.object(plugin, 'get_api_rate_limits', return_value=['1/hour']):
            plugin.api_call('items')

            with self.assertRaises(api.ApiThrottledError):
                plugin.api_call('items')

        with patch.object(plugin, 'get_api_rate_limits', return_value=[]):
            plugin.api_call('items')

        self.assertEqual(m.call_count, 2)

    def test_retry_after(self, m, clock):
        """A 429 response with Retry-After pauses calls from a plugin with rate limits."""
        m.get(
            f'{BASE}/items',
            [
                {'status_code': 429, 'headers': {'Retry-After': '45'}},
                {'json': {'ok': True}},
            ],
        )
        plugin = LimitedPlugin()

        with self.assertRaises(api.ApiRateLimitedError):
            plugin.api_call('items', raise_for_status=True)

        with self.assertRaises(api.ApiThrottledError) as err:
            plugin.api_call('items')

        self.assertAlmostEqual(err.exception.retry_after, 45)
        self.assertEqual(m.call_count, 1)

        clock.advance(45)
        self.assertEqual(plugin.api_call('items'), {'ok': True})

    def test_retry_after_without_limits(self, m, clock):
        """A plugin without rate limits (and no global maximum) is not paused by a 429 response."""
        set_global_setting('API_CALL_RATE_LIMIT', '')
        m.get(
            f'{BASE}/items',
            [
                {'status_code': 429, 'headers': {'Retry-After': '45'}},
                {'json': {'ok': True}},
            ],
        )
        plugin = UnlimitedPlugin()

        plugin.api_call('items', simple_response=False)
        self.assertEqual(plugin.api_call('items'), {'ok': True})

        config = PluginConfig.objects.filter(key=plugin.slug).first()
        self.assertNotIn(
            ratelimit.RATE_LIMIT_METADATA_KEY, (config.metadata or {}) if config else {}
        )

    def test_invalid_limit(self, m, clock):
        """An invalid rate limit is a configuration error: no request is sent."""
        m.get(f'{BASE}/items', json={})
        plugin = LimitedPlugin()

        with patch.object(plugin, 'get_api_rate_limits', return_value=['lots']):
            with self.assertRaises(api.ApiConfigError):
                plugin.api_call('items')

        self.assertEqual(m.call_count, 0)
        self.assertEqual(plugin.last.status, api.ApiCallStatus.CONFIG_ERROR)

    def test_helper_class(self, m, clock):
        """A helper class uses the rate limit state of its owning plugin."""
        m.get(f'{BASE}/items', json={})
        owner = UnlimitedPlugin()
        client = ApiClient(plugin=owner)

        client.api_call('items')

        with self.assertRaises(api.ApiThrottledError):
            client.api_call('items')

        self.assertIn(
            ratelimit.RATE_LIMIT_METADATA_KEY,
            PluginConfig.objects.get(key=owner.slug).metadata,
        )

        # Without an owning plugin, there is nowhere to store the state: not limited
        orphan = ApiClient()
        orphan.api_call('items')
        orphan.api_call('items')

        self.assertEqual(m.call_count, 3)


@requests_mock.Mocker()
@patch('plugin.base.integration.api.ratelimit._now', new_callable=Clock)
class GlobalRateLimitTest(TestCase):
    """The API_CALL_RATE_LIMIT setting: a maximum rate, applied to each plugin."""

    def setUp(self):
        """Set the global maximum rate."""
        super().setUp()
        set_global_setting('API_CALL_RATE_LIMIT', '2/minute')

    def tearDown(self):
        """Remove the global maximum rate."""
        set_global_setting('API_CALL_RATE_LIMIT', '')
        super().tearDown()

    def test_plugin_without_limits(self, m, clock):
        """A plugin which declares no limits is held to the global maximum."""
        m.get(f'{BASE}/items', json={})
        plugin = UnlimitedPlugin()

        plugin.api_call('items')
        plugin.api_call('items')

        with self.assertRaises(api.ApiThrottledError) as err:
            plugin.api_call('items')

        self.assertAlmostEqual(err.exception.retry_after, 30)

    def test_applied_per_plugin(self, m, clock):
        """Each plugin has its own allowance under the global maximum."""
        m.get(f'{BASE}/items', json={})
        first = UnlimitedPlugin()
        second = LimitedPlugin()

        first.api_call('items')
        first.api_call('items')

        with self.assertRaises(api.ApiThrottledError):
            first.api_call('items')

        second.api_call('items')
        second.api_call('items')
        self.assertEqual(m.call_count, 4)

    def test_plugin_cannot_exceed(self, m, clock):
        """A plugin which declares a higher rate is still held to the global maximum."""
        m.get(f'{BASE}/items', json={})
        plugin = LimitedPlugin()

        with patch.object(plugin, 'get_api_rate_limits', return_value=['100/minute']):
            plugin.api_call('items')
            plugin.api_call('items')

            with self.assertRaises(api.ApiThrottledError):
                plugin.api_call('items')

    def test_plugin_lower_rate(self, m, clock):
        """A plugin can set a lower rate than the global maximum."""
        m.get(f'{BASE}/items', json={})
        plugin = LimitedPlugin()

        with patch.object(plugin, 'get_api_rate_limits', return_value=['1/minute']):
            plugin.api_call('items')

            with self.assertRaises(api.ApiThrottledError) as err:
                plugin.api_call('items')

        self.assertAlmostEqual(err.exception.retry_after, 60)

    def test_retry_after(self, m, clock):
        """With the global maximum set, a 429 response pauses any plugin."""
        m.get(f'{BASE}/items', status_code=429, headers={'Retry-After': '90'})
        plugin = UnlimitedPlugin()

        plugin.api_call('items', simple_response=False)

        with self.assertRaises(api.ApiThrottledError) as err:
            plugin.api_call('items')

        self.assertAlmostEqual(err.exception.retry_after, 90)

    def test_no_limit(self, m, clock):
        """A blank setting means no global maximum."""
        m.get(f'{BASE}/items', json={})
        set_global_setting('API_CALL_RATE_LIMIT', '')
        plugin = UnlimitedPlugin()

        for _ in range(10):
            plugin.api_call('items')

        config = PluginConfig.objects.filter(key=plugin.slug).first()
        self.assertNotIn(
            ratelimit.RATE_LIMIT_METADATA_KEY, (config.metadata or {}) if config else {}
        )

    def test_setting_validation(self, m, clock):
        """The setting only accepts a comma separated list of rate limits."""
        for value in ['', '120/minute', '120/minute, 1000/day']:
            with self.subTest(value=value):
                set_global_setting('API_CALL_RATE_LIMIT', value)
                self.assertEqual(get_global_setting('API_CALL_RATE_LIMIT'), value)

        for value in ['fast', '120', '120/minute, lots']:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                set_global_setting('API_CALL_RATE_LIMIT', value)
