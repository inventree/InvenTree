"""Tests ensuring that a single failing plugin cannot break code which iterates over all plugins.

Each test injects one "broken" plugin (which raises an unexpected exception)
alongside one "good" plugin, and checks that:

- The calling code does not raise
- The "good" plugin is still processed
- The failure is recorded
"""

from types import SimpleNamespace
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from error_report.models import Error

import plugin.base.event.events as events_module
import plugin.staticfiles as staticfiles_module
from InvenTree.unit_test import InvenTreeAPITestCase
from machine import registry as machine_registry
from plugin import PluginMixinEnum, registry
from plugin.base.integration.AppMixin import AppMixin
from plugin.base.integration.ScheduleMixin import ScheduleMixin
from plugin.base.integration.SettingsMixin import SettingsMixin
from plugin.base.integration.UrlsMixin import UrlsMixin


def _raise(*args, **kwargs):
    """Simulate a plugin raising an unexpected error."""
    raise RuntimeError('Intentionally broken plugin')


def broken_plugin(slug: str = 'broken', **methods):
    """Construct a fake plugin where each named method raises an error."""
    return SimpleNamespace(slug=slug, **dict.fromkeys(methods, _raise))


def broken_errors() -> int:
    """Return the number of errors logged against the 'broken' plugin.

    Note: Filter by plugin, rather than counting all Error entries,
    so that the tests are independent of any other logged errors.
    """
    return Error.objects.filter(path__contains='plugin.broken.').count()


class RegistryWithMixinTest(TestCase):
    """registry.with_mixin() must survive a plugin whose 'enabled' check raises."""

    def test_with_mixin_skips_broken_plugin(self):
        """A broken plugin is excluded, without affecting other plugins."""
        registry.check_reload()

        expected = {p.slug for p in registry.with_mixin(PluginMixinEnum.BASE)}
        self.assertGreater(len(expected), 1)

        broken = registry.with_mixin(PluginMixinEnum.BASE)[0]

        with mock.patch.object(broken, 'mixin_enabled', side_effect=_raise):
            result = {p.slug for p in registry.with_mixin(PluginMixinEnum.BASE)}

        self.assertEqual(result, expected - {broken.slug})


class EventDispatchTest(TestCase):
    """register_event() must dispatch to remaining plugins if one fails."""

    @override_settings(PLUGIN_TESTING_EVENTS=True)
    def test_wants_process_event_failure(self):
        """A plugin raising in wants_process_event() is skipped."""
        broken = broken_plugin('broken', wants_process_event=True)
        good = SimpleNamespace(slug='good', wants_process_event=lambda event: True)

        with (
            mock.patch.object(registry, 'check_reload'),
            mock.patch.object(registry, 'with_mixin', return_value=[broken, good]),
            mock.patch.object(events_module, 'offload_task') as offload,
        ):
            events_module.register_event('test.event')

        # Only the "good" plugin had a task offloaded
        self.assertEqual(offload.call_count, 1)
        self.assertEqual(offload.call_args.args[1], 'good')

        self.assertEqual(broken_errors(), 1)


class StaticFilesTest(TestCase):
    """collect_plugins_static_files() continues past a failing plugin."""

    def test_collect_continues_after_failure(self):
        """Static files for later plugins are still collected."""
        copied = []

        def copy(slug):
            if slug == 'broken':
                _raise()
            copied.append(slug)

        with (
            mock.patch.object(registry, 'check_reload'),
            mock.patch.object(registry, 'plugins', {'broken': None, 'good': None}),
            mock.patch.object(
                staticfiles_module, 'acquire_lease_blocking', return_value=True
            ),
            mock.patch.object(staticfiles_module, 'release_lease') as release,
            mock.patch.object(
                staticfiles_module, '_copy_plugin_static_files', side_effect=copy
            ),
        ):
            staticfiles_module.collect_plugins_static_files()

        self.assertEqual(copied, ['good'])
        release.assert_called_once()
        self.assertEqual(broken_errors(), 1)


class MixinActivationTest(TestCase):
    """Mixin activation at registry load continues past a failing plugin."""

    def plugins(self, good):
        """Return a (slug, plugin) list with one broken plugin first."""
        broken = broken_plugin('broken', mixin_enabled=True)
        broken.is_active = lambda: True
        return [('broken', broken), ('good', good)]

    def test_settings_mixin(self):
        """Settings for the good plugin are still registered."""
        good = SimpleNamespace(
            slug='good',
            mixin_enabled=lambda key: True,
            settings={'A': {}},
            user_settings={'B': {}},
        )
        reg = SimpleNamespace()

        SettingsMixin._activate_mixin(reg, self.plugins(good))

        self.assertEqual(reg.mixins_settings, {'good': {'A': {}}})
        self.assertEqual(reg.mixins_user_settings, {'good': {'B': {}}})
        self.assertEqual(broken_errors(), 1)

    @override_settings(PLUGIN_TESTING=True)
    def test_schedule_mixin(self):
        """Tasks for the good plugin are still registered."""
        good = mock.Mock(slug='good')
        good.is_active.return_value = True
        good.mixin_enabled.return_value = True
        good.get_task_names.return_value = []

        ScheduleMixin._activate_mixin(registry, self.plugins(good))

        good.register_tasks.assert_called_once()
        self.assertEqual(broken_errors(), 1)

    @override_settings(PLUGIN_TESTING=True)
    def test_urls_mixin(self):
        """URLs are still updated when a later plugin provides them."""
        good = SimpleNamespace(slug='good', mixin_enabled=lambda key: True)
        reg = mock.Mock()

        UrlsMixin._activate_mixin(reg, self.plugins(good))

        reg._update_urls.assert_called_once()
        self.assertEqual(broken_errors(), 1)

    @override_settings(PLUGIN_TESTING=True, TESTING=True)
    def test_app_mixin(self):
        """A broken plugin does not abort app registration."""
        good = SimpleNamespace(slug='good', mixin_enabled=lambda key: False)
        reg = mock.Mock(installed_apps=[])

        # No apps changed -> no reload in testing mode, and no exception raised
        AppMixin._activate_mixin(reg, self.plugins(good))

        reg._reload_apps.assert_not_called()
        self.assertEqual(broken_errors(), 1)


class MachineDriverInitTest(TestCase):
    """Machine registry initializes remaining drivers if one fails."""

    def setUp(self):
        """Start from a clean machine registry state.

        Note: Registry errors are held in shared (cached) state,
        so may persist from other tests.
        """
        super().setUp()
        machine_registry.set_shared_state('errors', [])

    def tearDown(self):
        """Reset machine registry state."""
        machine_registry.driver_instances = {}
        machine_registry.machines = {}
        machine_registry.set_shared_state('errors', [])
        super().tearDown()

    def test_init_driver_failure(self):
        """A driver raising in init_driver() does not block other drivers."""
        broken = mock.Mock()
        broken.init_driver.side_effect = _raise
        broken.get_provider_plugin.return_value = SimpleNamespace(slug='broken')

        good = mock.Mock()

        machine_registry.driver_instances = {'broken': broken, 'good': good}
        machine_registry.machines = {}

        # Call the undecorated method, to bypass the registry reload checks
        load_machines = type(machine_registry).load_machines.__wrapped__
        load_machines(machine_registry, main=True)

        good.init_driver.assert_called_once()
        self.assertEqual(len(machine_registry.errors), 1)
        self.assertEqual(broken_errors(), 1)


class SupplierListTest(InvenTreeAPITestCase):
    """The supplier list API returns results from working plugins."""

    roles = ['part.add']

    def test_list_with_broken_plugin(self):
        """A plugin raising in get_suppliers() is skipped."""
        good = SimpleNamespace(
            slug='good',
            get_suppliers=lambda: [SimpleNamespace(slug='acme', name='ACME')],
        )
        broken = broken_plugin('broken', get_suppliers=True)

        with mock.patch.object(registry, 'with_mixin', return_value=[broken, good]):
            res = self.get(reverse('api-supplier-list'), expected_code=200)

        self.assertEqual(len(res.data), 1)
        self.assertEqual(res.data[0]['plugin_slug'], 'good')
        self.assertEqual(broken_errors(), 1)
