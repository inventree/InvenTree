"""Unit tests for SupplierDataMixin."""

from decimal import Decimal
from unittest import mock

from django.urls import reverse

from company.models import SupplierPart, SupplierPriceBreak
from InvenTree.unit_test import InvenTreeAPITestCase
from plugin import registry
from plugin.base.supplier.data import (
    PriceBreak,
    SupplierDataError,
    SupplierDataMixin,
    SupplierPartData,
    get_supplier_data_plugins,
)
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

        # With ALL_SUPPLIERS on, the sample supports parts from any supplier
        self.plugin.set_setting('ALL_SUPPLIERS', True)
        self.assertIn(self.plugin.slug, self.slugs(other))
        self.plugin.set_setting('ALL_SUPPLIERS', False)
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
        self.assertIsInstance(data, SupplierPartData)
        self.assertEqual(data.sku, self.sp.SKU)
        self.assertGreaterEqual(data.available, 0)
        self.assertGreaterEqual(data.lead_time_days, 0)

        breaks = data.price_breaks
        self.assertEqual(len(breaks), 3)

        quantities = [pb.quantity for pb in breaks]
        prices = [pb.price for pb in breaks]
        self.assertEqual(quantities, sorted(set(quantities)))
        self.assertEqual(prices, sorted(prices, reverse=True))
        self.assertTrue(all(p > 0 for p in prices))
        self.assertTrue(all(pb.currency == 'USD' for pb in breaks))

        # The sample's data is accepted by update_supplier_data
        self.plugin.validate_supplier_data(self.sp, data)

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
        for data in [
            {'sku': self.sp.SKU},
            SupplierPartData(sku=self.sp.SKU, available=-1),
            SupplierPartData(sku='OTHER-SKU', available=1),
        ]:
            with mock.patch.object(plugin, 'fetch_supplier_data', return_value=data):
                with self.assertRaises(SupplierPartUpdateError):
                    update_supplier_part('samplesupplierdata', self.sp.pk)

        self.sp.refresh_from_db()
        self.assertIsNone(self.sp.availability_updated)

    def data(self, **kwargs) -> SupplierPartData:
        """Return SupplierPartData for the test supplier part."""
        return SupplierPartData(sku=self.sp.SKU, **kwargs)

    def breaks(self) -> dict:
        """Return the test supplier part's price breaks, as {quantity: (pk, price)}."""
        return {
            int(pb.quantity): (pb.pk, pb.price.amount)
            for pb in SupplierPriceBreak.objects.filter(part=self.sp)
        }

    def test_update_supplier_data(self):
        """Stock is written, and price breaks are made to match the supplier's."""
        SupplierPriceBreak.objects.filter(part=self.sp).delete()
        SupplierPriceBreak.objects.create(part=self.sp, quantity=1, price=2)
        SupplierPriceBreak.objects.create(part=self.sp, quantity=10, price=1.5)
        SupplierPriceBreak.objects.create(part=self.sp, quantity=500, price=0.5)
        before = self.breaks()

        self.plugin.update_supplier_data(
            self.sp,
            self.data(
                available=Decimal(123),
                lead_time_days=42,
                price_breaks=[
                    PriceBreak(1, Decimal(2), 'USD'),  # unchanged
                    PriceBreak(10, Decimal('1.25'), 'usd'),  # updated
                    PriceBreak(100, Decimal(1), 'USD'),  # added
                ],
            ),
        )

        self.sp.refresh_from_db()
        self.assertEqual(self.sp.available, 123)
        self.assertIsNotNone(self.sp.availability_updated)
        self.assertEqual(self.sp.lead_time_days, 42)

        after = self.breaks()
        self.assertEqual(set(after.keys()), {1, 10, 100})  # 500 was deleted
        self.assertEqual(after[1], before[1])  # unchanged break is kept as it was
        self.assertEqual(after[10], (before[10][0], Decimal('1.25')))
        self.assertEqual(after[100][1], Decimal(1))

        # Missing values leave the existing ones unchanged
        self.plugin.update_supplier_data(self.sp, self.data())
        self.sp.refresh_from_db()
        self.assertEqual(self.sp.available, 123)
        self.assertEqual(self.sp.lead_time_days, 42)
        self.assertEqual(self.breaks(), after)

        # A lead time of 0 (immediate) is written
        self.plugin.update_supplier_data(self.sp, self.data(lead_time_days=0))
        self.sp.refresh_from_db()
        self.assertEqual(self.sp.lead_time_days, 0)

    def test_update_supplier_data_invalid(self):
        """Invalid data is rejected, and nothing is written."""
        SupplierPriceBreak.objects.filter(part=self.sp).delete()
        SupplierPriceBreak.objects.create(part=self.sp, quantity=1, price=2)
        SupplierPart.objects.filter(pk=self.sp.pk).update(lead_time_days=7)
        self.sp.refresh_from_db()
        before = self.breaks()

        invalid = [
            {'sku': self.sp.SKU, 'available': 1},
            SupplierPartData(sku='OTHER-SKU', available=1),
            self.data(available=-1),
            self.data(available='lots'),
            self.data(available=Decimal('NaN')),
            self.data(available=True),
            self.data(lead_time_days=-1),
            self.data(lead_time_days=1.5),
            self.data(lead_time_days='6 weeks'),
            self.data(lead_time_days=True),
            self.data(available=1, price_breaks='cheap'),
            self.data(available=1, price_breaks=[{'quantity': 1}]),
            self.data(available=1, price_breaks=[PriceBreak(0, Decimal(1), 'USD')]),
            self.data(available=1, price_breaks=[PriceBreak(1.5, Decimal(1), 'USD')]),
            self.data(available=1, price_breaks=[PriceBreak(1, Decimal(-1), 'USD')]),
            self.data(available=1, price_breaks=[PriceBreak(1, Decimal(1), 'XYZ')]),
            self.data(
                available=1,
                price_breaks=[
                    PriceBreak(5, Decimal(1), 'USD'),
                    PriceBreak(5, Decimal(2), 'USD'),
                ],
            ),
        ]

        for data in invalid:
            with self.subTest(data=data):
                with self.assertRaises(SupplierDataError):
                    self.plugin.update_supplier_data(self.sp, data)

        self.sp.refresh_from_db()
        self.assertIsNone(self.sp.availability_updated)
        self.assertEqual(self.sp.lead_time_days, 7)
        self.assertEqual(self.breaks(), before)

    def test_update_supplier_data_atomic(self):
        """If writing price breaks fails, the stock change is rolled back too."""
        with mock.patch(
            'plugin.base.supplier.data._sync_price_breaks', side_effect=RuntimeError
        ):
            with self.assertRaises(RuntimeError):
                self.plugin.update_supplier_data(
                    self.sp,
                    self.data(
                        available=Decimal(5),
                        price_breaks=[PriceBreak(1, Decimal(1), 'USD')],
                    ),
                )

        self.sp.refresh_from_db()
        self.assertIsNone(self.sp.availability_updated)

    def test_update_supplier_data_concurrent_edit(self):
        """Changes made while the data was being fetched are not overwritten."""
        # The task loaded the supplier part before the (slow) fetch from the supplier...
        stale = SupplierPart.objects.get(pk=self.sp.pk)

        # ...and meanwhile, a user edits it
        SupplierPart.objects.filter(pk=self.sp.pk).update(
            note='Edited during the update', pack_quantity='12'
        )

        self.plugin.update_supplier_data(
            stale, self.data(available=Decimal(77), lead_time_days=21)
        )

        self.sp.refresh_from_db()
        self.assertEqual(self.sp.note, 'Edited during the update')
        self.assertEqual(self.sp.pack_quantity, '12')
        self.assertEqual(self.sp.available, 77)
        self.assertEqual(self.sp.lead_time_days, 21)

        # The caller's instance is refreshed too
        self.assertEqual(stale.note, 'Edited during the update')
        self.assertEqual(stale.available, 77)

    def test_update_supplier_data_override(self):
        """The task passes the fetched data to the plugin's update_supplier_data."""
        plugin = registry.get_plugin('samplesupplierdata')

        with mock.patch.object(plugin, 'update_supplier_data') as update:
            update_supplier_part('samplesupplierdata', self.sp.pk)

        supplier_part, data = update.call_args.args
        self.assertEqual(supplier_part.pk, self.sp.pk)
        self.assertIsInstance(data, SupplierPartData)
