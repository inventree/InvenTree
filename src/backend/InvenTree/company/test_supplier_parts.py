"""Unit tests specific to the SupplierPart model."""

from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings

from company.models import Company, SupplierPart
from InvenTree.unit_test import InvenTreeTestCase
from part.models import Part


class SupplierPartPackUnitsTests(InvenTreeTestCase):
    """Unit tests for the SupplierPart pack_quantity field."""

    def test_pack_quantity_dimensionless(self):
        """Test valid values for the 'pack_quantity' field."""
        # Create a part without units (dimensionless)
        part = Part.objects.create(
            name='Test Part', description='Test part description', component=True
        )

        # Create a supplier (company)
        company = Company.objects.create(name='Test Company', is_supplier=True)

        # Create a supplier part for this part
        sp = SupplierPart.objects.create(part=part, supplier=company, SKU='TEST-SKU')

        # All these values are valid for a dimensionless part
        pass_tests = {
            '': 1,
            '1': 1,
            '1.01': 1.01,
            '12.000001': 12.000001,
            '99.99': 99.99,
        }

        # All these values are invalid for a dimensionless part
        fail_tests = ['1.2m', '-1', '0', '0.0', '100 feet', '0 amps']

        for test, expected in pass_tests.items():
            sp.pack_quantity = test
            sp.full_clean()
            self.assertEqual(sp.pack_quantity_native, expected)

        for test in fail_tests:
            sp.pack_quantity = test
            with self.assertRaises(ValidationError):
                sp.full_clean()

    def test_pack_quantity(self):
        """Test pack_quantity for a part with a specified dimension."""
        # Create a part with units 'm'
        part = Part.objects.create(
            name='Test Part',
            description='Test part description',
            component=True,
            units='m',
        )

        # Create a supplier (company)
        company = Company.objects.create(name='Test Company', is_supplier=True)

        # Create a supplier part for this part
        sp = SupplierPart.objects.create(part=part, supplier=company, SKU='TEST-SKU')

        # All these values are valid for a part with dimension 'm'
        pass_tests = {
            '': 1,
            '1': 1,
            '1m': 1,
            '1.01m': 1.01,
            '1.01': 1.01,
            '5 inches': 0.127,
            '27 cm': 0.27,
            '3km': 3000,
            '14 feet': 4.2672,
            '0.5 miles': 804.672,
        }

        # All these values are invalid for a part with dimension 'm'
        # Either the values are invalid, or the units are incompatible
        fail_tests = ['-1', '-1m', '0', '0m', '12 deg', '57 amps', '-12 oz', '17 yaks']

        for test, expected in pass_tests.items():
            sp.pack_quantity = test
            sp.full_clean()
            self.assertEqual(
                round(Decimal(sp.pack_quantity_native), 10),
                round(Decimal(str(expected)), 10),
            )

        for test in fail_tests:
            sp.pack_quantity = test
            with self.assertRaises(ValidationError):
                sp.full_clean()


@override_settings(TESTING_PRICING=True)
class SupplierPartPricingUpdateTests(InvenTreeTestCase):
    """Saving a SupplierPart only schedules a pricing update when pricing could change."""

    @classmethod
    def setUpTestData(cls):
        """Create parts and a supplier."""
        super().setUpTestData()

        cls.part = Part.objects.create(
            name='Pricing Part', description='Test part', purchaseable=True
        )
        cls.other_part = Part.objects.create(
            name='Other Part', description='Test part', purchaseable=True
        )
        cls.supplier = Company.objects.create(name='Supplier', is_supplier=True)

    def setUp(self):
        """Watch for pricing updates on any Part."""
        super().setUp()

        patcher = mock.patch.object(Part, 'schedule_pricing_update')
        self.schedule = patcher.start()
        self.addCleanup(patcher.stop)

    def create(self):
        """Create a supplier part, and reset the mock."""
        sp = SupplierPart.objects.create(
            part=self.part, supplier=self.supplier, SKU='SKU-1'
        )
        self.schedule.reset_mock()
        return sp

    def test_create(self):
        """Creating a SupplierPart schedules a pricing update."""
        SupplierPart.objects.create(part=self.part, supplier=self.supplier, SKU='NEW')
        self.schedule.assert_called_once()

    def test_availability(self):
        """Updating the available quantity does not schedule a pricing update."""
        sp = self.create()

        sp.update_available_quantity(100)

        self.schedule.assert_not_called()
        sp.refresh_from_db()
        self.assertEqual(sp.available, 100)
        self.assertIsNotNone(sp.availability_updated)

    def test_other_fields(self):
        """Changes to fields which do not affect pricing do not schedule an update."""
        sp = self.create()

        sp.note = 'Checked'
        sp.description = 'Updated description'
        sp.save()

        sp.save(update_fields=['note'])

        self.schedule.assert_not_called()

    def test_pack_quantity(self):
        """Changing the pack quantity schedules a pricing update."""
        sp = self.create()

        sp.pack_quantity = '10'
        sp.save()
        self.schedule.assert_called_once()

        # Saving again with no change does not
        self.schedule.reset_mock()
        sp.save()
        self.schedule.assert_not_called()

    def test_part(self):
        """Moving the SupplierPart to another Part schedules a pricing update."""
        sp = self.create()

        sp.part = self.other_part
        sp.save()
        self.schedule.assert_called_once()

    def test_update_fields(self):
        """update_fields which include a pricing field still schedule an update."""
        sp = self.create()

        sp.pack_quantity = '5'
        sp.save(update_fields=['pack_quantity', 'pack_quantity_native'])
        self.schedule.assert_called_once()

        # A foreign key may be named by its attribute name
        self.schedule.reset_mock()
        sp.part = self.other_part
        sp.save(update_fields=['part_id'])
        self.schedule.assert_called_once()
