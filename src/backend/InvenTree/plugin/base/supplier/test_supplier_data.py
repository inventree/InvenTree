"""Unit tests for SupplierDataMixin."""

from unittest import mock

from django.test import TestCase

from company.models import SupplierPart
from plugin import registry
from plugin.base.supplier.data import SupplierDataMixin, get_supplier_data_plugins


class SupplierDataMixinTest(TestCase):
    """Tests for SupplierDataMixin, using SampleSupplierDataPlugin."""

    fixtures = [
        'category',
        'part',
        'location',
        'company',
        'manufacturer_part',
        'supplier_part',
    ]

    def setUp(self):
        """Activate the sample plugin and point it at the supplier of supplier part 1."""
        super().setUp()

        self.plugin = registry.get_plugin('samplesupplierdata', active=None)
        config = self.plugin.plugin_config()
        config.active = True
        config.save()

        self.sp = SupplierPart.objects.get(pk=1)
        self.plugin.set_setting('SUPPLIER', self.sp.supplier.pk)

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
