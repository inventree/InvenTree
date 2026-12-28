"""Unit tests for SupplierDataMixin."""

from unittest import mock

from django.urls import reverse

from company.models import SupplierPart
from InvenTree.unit_test import InvenTreeAPITestCase
from plugin import registry
from plugin.base.supplier.data import SupplierDataMixin, get_supplier_data_plugins
from plugin.base.supplier.tasks import SupplierPartUpdateError, update_supplier_part


class SupplierDataMixinTest(InvenTreeAPITestCase):
    """Tests for SupplierDataMixin, using SampleSupplierDataPlugin."""

    fixtures = [
        'category',
        'part',
        'location',
        'company',
        'manufacturer_part',
        'supplier_part',
    ]

    roles = ['purchase_order.view', 'purchase_order.change']

    def setUp(self):
        """Activate the sample plugin and point it at the supplier of supplier part 1."""
        super().setUp()

        self.plugin = registry.get_plugin('samplesupplierdata', active=None)
        config = self.plugin.plugin_config()
        config.active = True
        config.save()

        self.sp = SupplierPart.objects.get(pk=1)
        self.plugin.set_setting('SUPPLIER', self.sp.supplier.pk)

        self.url = reverse('api-supplier-part-update', kwargs={'pk': self.sp.pk})

    def test_mixin_defaults(self):
        """The base mixin supports no supplier parts, and the hook must be overridden."""
        mixin = SupplierDataMixin.__new__(SupplierDataMixin)

        self.assertFalse(mixin.supports_supplier_part(self.sp))

        with self.assertRaises(NotImplementedError):
            mixin.fetch_supplier_data(self.sp)

    def slugs(self, supplier_part) -> list[str]:
        """Return the slugs of the plugins which support a supplier part."""
        return [p.slug for p in get_supplier_data_plugins(supplier_part)]

    def test_supported_plugins(self):
        """Only plugins which support a supplier part are returned for it."""
        self.assertIn(self.plugin.slug, self.slugs(self.sp))

        other = SupplierPart.objects.exclude(supplier=self.sp.supplier).first()
        self.assertNotIn(self.plugin.slug, self.slugs(other))

        # An inactive plugin is not returned
        config = self.plugin.plugin_config()
        config.active = False
        config.save()
        self.assertNotIn(self.plugin.slug, self.slugs(self.sp))

    def test_supported_plugins_error(self):
        """A plugin which raises an error is skipped."""
        # The registry may have reloaded the plugin, so patch the current instance
        plugin = registry.get_plugin('samplesupplierdata')

        with mock.patch.object(
            plugin, 'supports_supplier_part', side_effect=RuntimeError
        ):
            self.assertNotIn(self.plugin.slug, self.slugs(self.sp))

    def test_fetch_supplier_data(self):
        """The sample plugin returns data for a supplier part."""
        data = self.plugin.fetch_supplier_data(self.sp)

        # The values are random, so check their shape and range
        self.assertEqual(data['sku'], self.sp.SKU)
        self.assertGreaterEqual(data['available'], 0)
        self.assertGreaterEqual(data['lead_time_days'], 0)

        breaks = data['price_breaks']
        self.assertEqual(len(breaks), 3)

        quantities = [pb['quantity'] for pb in breaks]
        prices = [pb['price'] for pb in breaks]
        self.assertEqual(quantities, sorted(set(quantities)))
        self.assertEqual(prices, sorted(prices, reverse=True))
        self.assertTrue(all(p > 0 for p in prices))
        self.assertTrue(all(pb['currency'] == 'USD' for pb in breaks))

        # A part unknown to the supplier
        self.sp.SKU = 'NOTFOUND-123'
        self.assertIsNone(self.plugin.fetch_supplier_data(self.sp))

    def test_update_info(self):
        """GET reports whether a supplier part can be updated, and by which plugins."""
        data = self.get(self.url).data
        self.assertTrue(data['can_update'])
        self.assertIn('samplesupplierdata', [p['key'] for p in data['plugins']])

        # A supplier part from another supplier is not supported
        other = SupplierPart.objects.exclude(supplier=self.sp.supplier).first()
        url = reverse('api-supplier-part-update', kwargs={'pk': other.pk})
        data = self.get(url).data
        self.assertNotIn('samplesupplierdata', [p['key'] for p in data['plugins']])

        # Unknown supplier part
        self.get(
            reverse('api-supplier-part-update', kwargs={'pk': 99999}), expected_code=404
        )

    def test_update_permissions(self):
        """GET needs view permission, POST needs change permission."""
        self.clearRoles()
        self.get(self.url, expected_code=403)
        self.post(self.url, expected_code=403)

        self.assignRole('purchase_order.view')
        self.get(self.url, expected_code=200)
        self.post(self.url, expected_code=403)

    def test_update(self):
        """POST updates the supplier part (no worker runs in tests, so the task runs at once)."""
        self.assertIsNone(self.sp.availability_updated)

        data = self.post(self.url, expected_code=200).data
        self.assertTrue(data['complete'])
        self.assertTrue(data['success'])

        self.sp.refresh_from_db()
        self.assertIsNotNone(self.sp.availability_updated)
        self.assertGreaterEqual(self.sp.available, 0)

        # A part unknown to the supplier: the task fails, and nothing is written
        SupplierPart.objects.filter(pk=self.sp.pk).update(
            SKU='NOTFOUND-123', availability_updated=None
        )
        data = self.post(self.url, expected_code=200).data
        self.assertTrue(data['complete'])
        self.assertFalse(data['success'])

        self.sp.refresh_from_db()
        self.assertIsNone(self.sp.availability_updated)

        # No plugin supports the part
        other = SupplierPart.objects.exclude(supplier=self.sp.supplier).first()
        url = reverse('api-supplier-part-update', kwargs={'pk': other.pk})
        self.post(url, expected_code=404)

    def test_update_offloaded(self):
        """With a worker running, POST offloads the task and returns its ID."""
        with mock.patch(
            'InvenTree.tasks.offload_task', return_value='abc123'
        ) as offload:
            # The mocked task is not really queued, so its status is 404
            data = self.post(self.url, expected_code=404).data

        self.assertEqual(data['task_id'], 'abc123')

        args, kwargs = offload.call_args
        self.assertEqual(args[0], update_supplier_part)
        self.assertEqual(args[1:], ('samplesupplierdata', self.sp.pk))
        self.assertFalse(kwargs['retry'])

    def test_update_task(self):
        """The task fails cleanly, without leaking plugin errors."""
        with self.assertRaises(SupplierPartUpdateError):
            update_supplier_part('no-such-plugin', self.sp.pk)

        with self.assertRaises(SupplierPartUpdateError):
            update_supplier_part('samplesupplierdata', 99999)

        plugin = registry.get_plugin('samplesupplierdata')

        # An unexpected plugin error is logged, but its text is not in the task result
        with mock.patch.object(
            plugin, 'fetch_supplier_data', side_effect=RuntimeError('token=secret')
        ):
            with self.assertRaises(SupplierPartUpdateError) as ctx:
                update_supplier_part('samplesupplierdata', self.sp.pk)

        self.assertNotIn('secret', str(ctx.exception))

        # Invalid data from the plugin is rejected
        for data in ['not a dict', {'available': -1}, {'available': 'many'}]:
            with mock.patch.object(plugin, 'fetch_supplier_data', return_value=data):
                with self.assertRaises(SupplierPartUpdateError):
                    update_supplier_part('samplesupplierdata', self.sp.pk)

        self.sp.refresh_from_db()
        self.assertIsNone(self.sp.availability_updated)
