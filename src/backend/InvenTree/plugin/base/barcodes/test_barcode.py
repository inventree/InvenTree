"""Unit tests for Barcode endpoints."""

from django.urls import reverse

import company.models
import order.models
from common.models import BarcodeScanResult
from common.settings import set_global_setting
from InvenTree.unit_test import InvenTreeAPITestCase
from part.models import Part
from stock.models import StockItem


class BarcodeAPITest(InvenTreeAPITestCase):
    """Tests for barcode api."""

    fixtures = ['category', 'part', 'location', 'stock']
    roles = ['stock.view', 'stock_location.view', 'part.view']

    def setUp(self):
        """Setup for all tests."""
        super().setUp()

        self.scan_url = reverse('api-barcode-scan')
        self.generate_url = reverse('api-barcode-generate')
        self.assign_url = reverse('api-barcode-link')
        self.unassign_url = reverse('api-barcode-unlink')

    def postBarcode(self, url, barcode, expected_code=None):
        """Post barcode and return results."""
        return self.post(
            url, data={'barcode': str(barcode)}, expected_code=expected_code
        )

    def generateBarcode(self, model: str, pk: int, expected_code: int):
        """Post barcode generation and return barcode contents."""
        return self.post(
            self.generate_url,
            data={'model': model, 'pk': pk},
            expected_code=expected_code,
        )

    def test_invalid(self):
        """Test that invalid requests fail."""
        # test scan url
        self.post(self.scan_url, data={}, expected_code=400)

        # test wrong assign urls
        self.post(self.assign_url, data={}, expected_code=400)
        self.post(self.assign_url, data={'barcode': '123'}, expected_code=400)
        self.post(
            self.assign_url,
            data={'barcode': '123', 'stockitem': '123'},
            expected_code=400,
        )

    def test_empty(self):
        """Test an empty barcode scan.

        Ensure that all required data is in the response.
        """
        response = self.postBarcode(self.scan_url, '', expected_code=400)

        data = response.data
        self.assertIn('barcode', data)

        self.assertIn('This field may not be blank', str(response.data['barcode']))

    def test_find_part(self):
        """Test that we can lookup a part based on ID."""
        part = Part.objects.first()

        response = self.post(
            self.scan_url, {'barcode': f'{{"part": {part.pk}}}'}, expected_code=200
        )

        self.assertIn('part', response.data)
        self.assertIn('barcode_data', response.data)
        self.assertEqual(response.data['part']['pk'], part.pk)

    def test_invalid_part(self):
        """Test response for invalid part."""
        response = self.post(
            self.scan_url, {'barcode': '{"part": 999999999}'}, expected_code=400
        )

        self.assertIn('error', response.data)

    def test_find_stock_item(self):
        """Test that we can lookup a stock item based on ID."""
        item = StockItem.objects.first()
        assert item is not None

        # Save barcode scan results to database
        set_global_setting('BARCODE_STORE_RESULTS', True)

        n = BarcodeScanResult.objects.count()

        response = self.post(
            self.scan_url, {'barcode': item.format_barcode()}, expected_code=200
        )

        self.assertIn('stockitem', response.data)
        self.assertIn('barcode_data', response.data)
        self.assertEqual(response.data['stockitem']['pk'], item.pk)

        self.assertEqual(BarcodeScanResult.objects.count(), n + 1)

        result = BarcodeScanResult.objects.last()
        assert result is not None

        self.assertTrue(result.result)
        self.assertEqual(result.data, item.format_barcode())

        response = result.response
        assert response is not None

        self.assertEqual(response['plugin'], 'InvenTreeBarcode')

        for k in ['barcode_data', 'stockitem', 'success']:
            self.assertIn(k, response)

    def test_field_permissions(self):
        """Field-level permissions are applied to the serialized barcode instance.

        A user must not be able to read role-gated or nested fields via a barcode
        scan which they cannot read via the standard API endpoints.
        """
        item = StockItem.objects.first()
        part = item.part

        # Without the 'pricing' role, pricing fields are hidden
        self.assertFalse(self.user.has_perm('pricing.view_partpricing'))

        part_url = reverse('api-part-detail', kwargs={'pk': part.pk})
        data = self.get(part_url, expected_code=200).data
        self.assertNotIn('pricing_min', data)

        data = self.postBarcode(self.scan_url, part.format_barcode(), 200).data
        instance = data['part']['instance']
        self.assertEqual(instance['pk'], part.pk)

        for key in ['pricing_min', 'pricing_max', 'pricing_updated']:
            self.assertNotIn(key, instance)

        # With the 'pricing' role, pricing fields are returned
        self.assignRole('pricing.view')

        data = self.postBarcode(self.scan_url, part.format_barcode(), 200).data
        instance = data['part']['instance']

        for key in ['pricing_min', 'pricing_max', 'pricing_updated']:
            self.assertIn(key, instance)

        # Without the 'part' role, nested part data is hidden for a stock item
        self.clearRoles()
        self.assignRole('stock.view')
        self.assignRole('stock_location.view')

        self.get(part_url, expected_code=403)

        stock_url = reverse('api-stock-detail', kwargs={'pk': item.pk})
        data = self.get(stock_url, {'part_detail': True}, expected_code=200).data
        self.assertIsNone(data.get('part_detail'))

        data = self.postBarcode(self.scan_url, item.format_barcode(), 200).data
        instance = data['stockitem']['instance']
        self.assertEqual(instance['pk'], item.pk)
        self.assertIsNone(instance.get('part_detail'))

    def test_invalid_item(self):
        """Test response for invalid stock item."""
        response = self.post(
            self.scan_url, {'barcode': '{"stockitem": 999999999}'}, expected_code=400
        )

        self.assertIn('error', response.data)

    def test_find_location(self):
        """Test that we can lookup a stock location based on ID."""
        response = self.post(
            self.scan_url, {'barcode': '{"stocklocation": 1}'}, expected_code=200
        )

        self.assertIn('stocklocation', response.data)
        self.assertIn('barcode_data', response.data)
        self.assertEqual(response.data['stocklocation']['pk'], 1)

    def test_invalid_location(self):
        """Test response for an invalid location."""
        response = self.post(
            self.scan_url,
            {'barcode': '{"stocklocation": 999999999}'},
            expected_code=400,
        )

        self.assertIn('error', response.data)

    def test_integer_barcode(self):
        """Test scan of an integer barcode."""
        response = self.postBarcode(self.scan_url, '123456789', expected_code=400)

        data = response.data
        self.assertIn('error', data)

    def test_array_barcode(self):
        """Test scan of barcode with string encoded array."""
        response = self.postBarcode(self.scan_url, "['foo', 'bar']", expected_code=400)

        data = response.data
        self.assertIn('error', data)

    def test_barcode_scan(self):
        """Test that a barcode is generated with a scan."""
        item = StockItem.objects.get(pk=522)

        response = self.postBarcode(
            self.scan_url, item.format_barcode(), expected_code=200
        )
        data = response.data

        self.assertIn('stockitem', data)

        pk = data['stockitem']['pk']

        self.assertEqual(pk, item.pk)

    def test_barcode_generation(self):
        """Test that a barcode can be generated for a StockItem."""
        item = StockItem.objects.get(pk=522)

        data = self.generateBarcode('stockitem', item.pk, expected_code=200).data
        self.assertEqual(data['barcode'], 'INV-SI522')

        # A user without 'stock.view' cannot generate a barcode for a stock item
        # they cannot otherwise access
        self.clearRoles()
        self.generateBarcode('stockitem', item.pk, expected_code=403)

    def test_barcode_generation_plugin_fallback(self):
        """Barcode generation falls back to the builtin plugin if the selected plugin is unavailable."""
        from unittest import mock

        import common.settings
        from plugin import registry
        from plugin.base.barcodes import helper

        item = StockItem.objects.get(pk=522)
        slug = 'manufacturerbarcode'

        real_get_global_setting = common.settings.get_global_setting

        def selected_plugin(value):
            """Simulate a stored BARCODE_GENERATION_PLUGIN value.

            Note: The setting validates its choices on save, so an unavailable
            plugin cannot be stored directly. In practice this state arises when
            the selected plugin is deactivated (or uninstalled) after selection.
            """

            def get_setting(key, *args, **kwargs):
                if key == 'BARCODE_GENERATION_PLUGIN':
                    return value
                return real_get_global_setting(key, *args, **kwargs)

            return mock.patch.object(
                common.settings, 'get_global_setting', side_effect=get_setting
            )

        # Selected plugin exists, but is inactive
        registry.set_plugin_state(slug, False)

        with selected_plugin(slug):
            data = self.generateBarcode('stockitem', item.pk, expected_code=200).data
            self.assertEqual(data['barcode'], 'INV-SI522')
            self.assertEqual(item.barcode, 'INV-SI522')
            self.assertEqual(
                helper.get_barcode_generation_plugin().slug, 'inventreebarcode'
            )

        # Selected plugin does not exist at all
        with selected_plugin('no-such-plugin'):
            self.assertEqual(item.barcode, 'INV-SI522')

        # Selected plugin is active - it is used (no fallback)
        registry.set_plugin_state(slug, True)

        try:
            selected = registry.get_plugin(slug)
            self.assertIsNotNone(selected)

            with (
                selected_plugin(slug),
                mock.patch.object(selected, 'generate', return_value='CUSTOM-522'),
            ):
                self.assertEqual(item.barcode, 'CUSTOM-522')
        finally:
            registry.set_plugin_state(slug, False)

    def test_barcode_generation_invalid(self):
        """Test barcode generation for invalid model/pk."""
        self.generateBarcode('invalidmodel', 1, expected_code=400)
        self.generateBarcode('stockitem', 99999999, expected_code=400)

    def test_association(self):
        """Test that a barcode can be associated with a StockItem."""
        item = StockItem.objects.get(pk=522)

        self.assignRole('stock.change')

        self.assertEqual(len(item.barcode_hash), 0)

        barcode_data = 'A-TEST-BARCODE-STRING'

        response = self.post(
            self.assign_url,
            data={'barcode': barcode_data, 'stockitem': item.pk},
            expected_code=200,
        )

        data = response.data

        self.assertIn('success', data)

        result_hash = data['barcode_hash']

        # Read the item out from the database again
        item.refresh_from_db()

        self.assertEqual(item.barcode_data, barcode_data)
        self.assertEqual(result_hash, item.barcode_hash)

        # Ensure that the same barcode hash cannot be assigned to a different stock item!
        response = self.post(
            self.assign_url,
            data={'barcode': barcode_data, 'stockitem': 521},
            expected_code=400,
        )

        self.assertIn('error', response.data)
        self.assertNotIn('success', response.data)

        # Check that we can now unassign a barcode
        response = self.post(
            self.unassign_url, {'stockitem': item.pk}, expected_code=200
        )

        item.refresh_from_db()
        self.assertEqual(item.barcode_data, '')

        # Check that the 'unassign' endpoint fails if the stockitem is invalid
        response = self.post(
            self.unassign_url, {'stockitem': 999999999}, expected_code=400
        )

    def test_unassign_endpoint(self):
        """Test that the unassign endpoint works as expected."""
        invalid_keys = ['cat', 'dog', 'fish']

        # Invalid key should fail
        for k in invalid_keys:
            response = self.post(self.unassign_url, {k: 123}, expected_code=400)

            self.assertIn('Missing data: Provide one of', str(response.data['error']))

        valid_keys = ['build', 'salesorder', 'part']

        # Valid key but invalid pk should fail
        for k in valid_keys:
            response = self.post(self.unassign_url, {k: 999999999}, expected_code=400)

            self.assertIn('object does not exist', str(response.data[k]))


class BarcodePluginPriorityTest(InvenTreeAPITestCase):
    """Tests for the ordering of barcode plugins by BARCODE_PRIORITY."""

    def test_sort_order(self):
        """Plugins are sorted by priority (highest first), retaining registry order for ties."""
        from types import SimpleNamespace
        from unittest import mock

        from plugin.base.barcodes.api import get_barcode_plugins

        plugins = [
            SimpleNamespace(slug='a', BARCODE_PRIORITY=0),
            SimpleNamespace(slug='fallback', BARCODE_PRIORITY=-100),
            SimpleNamespace(slug='b', BARCODE_PRIORITY=0),
            SimpleNamespace(slug='high', BARCODE_PRIORITY=10),
            SimpleNamespace(slug='missing'),  # No attribute - defaults to 0
            SimpleNamespace(slug='invalid', BARCODE_PRIORITY='abc'),  # Defaults to 0
        ]

        with mock.patch(
            'plugin.base.barcodes.api.registry.with_mixin', return_value=plugins
        ):
            slugs = [plg.slug for plg in get_barcode_plugins()]

        self.assertEqual(slugs, ['high', 'a', 'b', 'missing', 'invalid', 'fallback'])

    def test_registry_order(self):
        """The fallback manufacturer barcode plugin is queried last."""
        from plugin import PluginMixinEnum, registry
        from plugin.base.barcodes.api import get_barcode_plugins

        registry.set_plugin_states({'manufacturerbarcode': True})

        slugs = [plg.slug for plg in get_barcode_plugins(PluginMixinEnum.BARCODE)]

        self.assertGreater(len(slugs), 1)
        self.assertEqual(slugs[-1], 'manufacturerbarcode')
        self.assertLess(
            slugs.index('inventreebarcode'), slugs.index('manufacturerbarcode')
        )


class BarcodeScanResultAPITest(InvenTreeAPITestCase):
    """Tests for the BarcodeScanResult list / detail API endpoints."""

    def setUp(self):
        """Create barcode scan results for two different users."""
        super().setUp()

        from django.contrib.auth import get_user_model

        self.other_user = get_user_model().objects.create_user(
            username='otheruser', password='otherpassword', email='other@testing.com'
        )

        self.own_result = BarcodeScanResult.objects.create(
            data='own-barcode', user=self.user
        )
        self.other_result = BarcodeScanResult.objects.create(
            data='other-barcode', user=self.other_user
        )

    def test_list_non_staff(self):
        """A non-staff user can only see their own barcode scan history."""
        self.user.is_staff = False
        self.user.save()

        response = self.get(reverse('api-barcode-scan-result-list'), expected_code=200)

        pks = [item['pk'] for item in response.data]

        self.assertIn(self.own_result.pk, pks)
        self.assertNotIn(self.other_result.pk, pks)

    def test_list_staff(self):
        """A staff user can see barcode scan history for all users."""
        self.user.is_staff = True
        self.user.save()

        response = self.get(reverse('api-barcode-scan-result-list'), expected_code=200)

        pks = [item['pk'] for item in response.data]

        self.assertIn(self.own_result.pk, pks)
        self.assertIn(self.other_result.pk, pks)

    def test_detail_non_staff(self):
        """A non-staff user cannot retrieve another user's barcode scan result."""
        self.user.is_staff = False
        self.user.save()

        self.get(
            reverse(
                'api-barcode-scan-result-detail', kwargs={'pk': self.own_result.pk}
            ),
            expected_code=200,
        )

        self.get(
            reverse(
                'api-barcode-scan-result-detail', kwargs={'pk': self.other_result.pk}
            ),
            expected_code=404,
        )

    def test_detail_staff(self):
        """A staff user can retrieve any user's barcode scan result."""
        self.user.is_staff = True
        self.user.save()

        self.get(
            reverse(
                'api-barcode-scan-result-detail', kwargs={'pk': self.own_result.pk}
            ),
            expected_code=200,
        )

        self.get(
            reverse(
                'api-barcode-scan-result-detail', kwargs={'pk': self.other_result.pk}
            ),
            expected_code=200,
        )


class POAllocateTest(InvenTreeAPITestCase):
    """Unit tests for the barcode endpoint for allocating items to a purchase order."""

    fixtures = ['category', 'company', 'part', 'location', 'stock']
    roles = ['part.view']

    @classmethod
    def setUpTestData(cls):
        """Setup for all tests."""
        super().setUpTestData()

        cls.supplier = company.models.Company.objects.filter(is_supplier=True).first()
        cls.purchase_order = order.models.PurchaseOrder.objects.create(
            supplier=cls.supplier
        )

    def postBarcode(self, barcode, expected_code=None, **kwargs):
        """Post barcode and return results."""
        data = {'barcode': barcode, **kwargs}

        response = self.post(
            reverse('api-barcode-po-allocate'), data=data, expected_code=expected_code
        )

        return response.data

    def test_permission_denied(self):
        """A user without the 'purchase_order.add' role cannot allocate against a PO via barcode scan."""
        response = self.postBarcode(
            'abcde', purchase_order=self.purchase_order.pk, expected_code=403
        )

        self.assertIn('do not have the required permissions', str(response['error']))

        # Once the role is granted, the request proceeds past the permission check
        # (still fails with 400, as 'abcde' does not match any barcode plugin -
        # but that is a *different* error to the permission check above)
        self.assignRole('purchase_order.add')

        self.postBarcode(
            'abcde', purchase_order=self.purchase_order.pk, expected_code=400
        )


class SOAllocateTest(InvenTreeAPITestCase):
    """Unit tests for the barcode endpoint for allocating items to a sales order."""

    fixtures = ['category', 'company', 'part', 'location', 'stock']
    roles = ['stock.view']

    @classmethod
    def setUpTestData(cls):
        """Setup for all tests."""
        super().setUpTestData()

        # Assign required roles
        cls.assignRole('sales_order.change')
        cls.assignRole('sales_order.add')

        # Find a salable part
        cls.part = Part.objects.filter(salable=True).first()

        # Make a stock item
        cls.stock_item = StockItem.objects.create(part=cls.part, quantity=100)

        cls.stock_item.assign_barcode(barcode_data='barcode')

        # Find a customer
        cls.customer = company.models.Company.objects.filter(is_customer=True).first()

        # Create a sales order
        cls.sales_order = order.models.SalesOrder.objects.create(customer=cls.customer)

        # Create a shipment
        cls.shipment = order.models.SalesOrderShipment.objects.create(
            order=cls.sales_order
        )

        # Create a line item
        cls.line_item = order.models.SalesOrderLineItem.objects.create(
            order=cls.sales_order, part=cls.part, quantity=10
        )

    def setUp(self):
        """Setup method for each test."""
        super().setUp()

    def postBarcode(self, barcode, expected_code=None, **kwargs):
        """Post barcode and return results."""
        data = {'barcode': barcode, **kwargs}

        response = self.post(
            reverse('api-barcode-so-allocate'), data=data, expected_code=expected_code
        )

        return response.data

    def test_permission_denied(self):
        """A user without the 'sales_order.add' role cannot allocate stock via barcode scan."""
        self.clearRoles()

        response = self.post(
            reverse('api-barcode-so-allocate'),
            data={
                'barcode': self.stock_item.format_barcode(),
                'sales_order': self.sales_order.pk,
            },
            expected_code=403,
        )

        self.assertIn(
            'do not have the required permissions', str(response.data['error'])
        )

        # No allocation should have been created
        self.assertEqual(self.line_item.allocated_quantity(), 0)

        # Restore the required roles - the request should now succeed
        self.assignRole('sales_order.add')
        self.assignRole('stock.view')

        self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            expected_code=200,
        )

    def test_no_data(self):
        """Test when no data is provided."""
        result = self.postBarcode('', expected_code=400)

        self.assertIn('This field may not be blank', str(result['barcode']))
        self.assertIn('This field is required', str(result['sales_order']))

    def test_invalid_sales_order(self):
        """Test when an invalid sales order is provided."""
        # Test with an invalid sales order ID
        result = self.postBarcode('', sales_order=999999999, expected_code=400)

        self.assertIn('object does not exist', str(result['sales_order']))

    def test_invalid_barcode(self):
        """Test when an invalid barcode is provided (does not match stock item)."""
        # Test with an invalid barcode
        result = self.postBarcode(
            '123456789', sales_order=self.sales_order.pk, expected_code=400
        )

        self.assertIn('No matching plugin found for barcode data', str(result['error']))

        # Test with a barcode that matches a *different* stock item
        item = StockItem.objects.exclude(pk=self.stock_item.pk).first()
        assert item is not None
        item.assign_barcode(barcode_data='123456789')

        result = self.postBarcode(
            '123456789', sales_order=self.sales_order.pk, expected_code=400
        )

        self.assertIn('No matching line item found', str(result['error']))

        # Test with barcode which points to a *part* instance
        item.part.assign_barcode(barcode_data='abcde')

        # missing permission for viewing the part - error
        self.postBarcode('abcde', sales_order=self.sales_order.pk, expected_code=403)

        # Add part.view role and test again
        self.assignRole('part.view')
        result = self.postBarcode(
            'abcde', sales_order=self.sales_order.pk, expected_code=400
        )
        self.assertIn('does not match an existing stock item', str(result['error']))

    def test_submit(self):
        """Test data submission."""
        # Create a shipment for a different order
        other_order = order.models.SalesOrder.objects.create(customer=self.customer)

        other_shipment = order.models.SalesOrderShipment.objects.create(
            order=other_order
        )

        # Test with invalid shipment
        response = self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            shipment=other_shipment.pk,
            expected_code=400,
        )

        self.assertIn('Shipment does not match sales order', str(response['error']))

        # No stock has been allocated
        self.assertEqual(self.line_item.allocated_quantity(), 0)

        # Test with minimum valid data - this should be enough information to allocate stock
        response = self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            expected_code=200,
        )

        # Check that the right data has been extracted
        self.assertIn('Stock item allocated', str(response['success']))
        self.assertEqual(response['sales_order'], self.sales_order.pk)
        self.assertEqual(response['line_item'], self.line_item.pk)
        self.assertEqual(response['shipment'], self.shipment.pk)
        self.assertEqual(response['quantity'], 10)

        self.line_item.refresh_from_db()
        self.assertEqual(self.line_item.allocated_quantity(), 10)
        self.assertTrue(self.line_item.is_fully_allocated())

    def allocations(self, line=None):
        """Return the allocations against the provided line item (default: the test line)."""
        line = line or self.line_item
        return order.models.SalesOrderAllocation.objects.filter(line=line)

    def test_invalid_quantity(self):
        """Zero or negative allocation quantities are rejected, and nothing is saved."""
        for qty in [-2, -0.5, 0]:
            response = self.postBarcode(
                self.stock_item.format_barcode(),
                sales_order=self.sales_order.pk,
                line=self.line_item.pk,
                shipment=self.shipment.pk,
                quantity=qty,
                expected_code=400,
            )

            self.assertIn('Quantity must be greater than zero', str(response))

        self.assertEqual(self.allocations().count(), 0)

        # Stock availability is unaffected
        self.stock_item.refresh_from_db()
        self.assertEqual(self.stock_item.unallocated_quantity(), 100)

    def test_fractional_quantity(self):
        """Fractional quantities greater than zero accepted."""
        response = self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            line=self.line_item.pk,
            shipment=self.shipment.pk,
            quantity=0.5,
            expected_code=200,
        )

        self.assertIn('Stock item allocated', str(response['success']))

        allocations = self.allocations()
        self.assertEqual(allocations.count(), 1)
        self.assertEqual(float(allocations.first().quantity), 0.5)

    def test_line_from_other_order(self):
        """A line belonging to a different order is rejected."""
        other_order = order.models.SalesOrder.objects.create(customer=self.customer)

        other_line = order.models.SalesOrderLineItem.objects.create(
            order=other_order, part=self.part, quantity=10
        )

        # Shipment belonging to the first order
        response = self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            line=other_line.pk,
            shipment=self.shipment.pk,
            quantity=1,
            expected_code=400,
        )

        self.assertIn('Line item does not match sales order', str(response['error']))

        # Shipment determined automatically
        response = self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            line=other_line.pk,
            quantity=1,
            expected_code=400,
        )

        self.assertIn('Line item does not match sales order', str(response['error']))

        self.assertEqual(self.allocations(other_line).count(), 0)
        self.assertEqual(self.allocations().count(), 0)

    def test_model_validation(self):
        """Allocation is validated against the model before save."""
        import datetime

        set_global_setting('STOCK_ENABLE_EXPIRY', True)
        set_global_setting('STOCK_ALLOW_EXPIRED_SALE', False)

        self.stock_item.expiry_date = datetime.date(2000, 1, 1)
        self.stock_item.save()

        response = self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            line=self.line_item.pk,
            shipment=self.shipment.pk,
            quantity=1,
            expected_code=400,
        )

        self.assertIn('Expired stock cannot be used', str(response['error']))
        self.assertEqual(self.allocations().count(), 0)

        # Allow expired stock to be sold - the allocation should now succeed
        set_global_setting('STOCK_ALLOW_EXPIRED_SALE', True)

        self.postBarcode(
            self.stock_item.format_barcode(),
            sales_order=self.sales_order.pk,
            line=self.line_item.pk,
            shipment=self.shipment.pk,
            quantity=1,
            expected_code=200,
        )

        self.assertEqual(self.allocations().count(), 1)
