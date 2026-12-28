"""Unit tests for Part pricing calculations."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone

from djmoney.contrib.exchange.models import convert_money
from djmoney.money import Money
from error_report.models import Error

import common.currency
import company.models
import order.models
import part.models
import stock.models
from common.settings import set_global_setting
from InvenTree.unit_test import InvenTreeAPITestCase, InvenTreeTestCase
from order.status_codes import PurchaseOrderStatus
from pricing.models import (
    CostSource,
    PartInternalPriceBreak,
    PartPricing,
    StockItemCost,
    StockItemCostEntry,
)
from pricing.status_codes import CostType


class PartPricingTests(InvenTreeTestCase):
    """Unit tests for part pricing calculations."""

    def setUp(self):
        """Setup routines."""
        super().setUp()

        self.generate_exchange_rates()

        # Create a new part for performing pricing calculations
        # We will use 'metres' for the UOM here
        # Some SupplierPart instances will have different units!
        self.part = part.models.Part.objects.create(
            name='PP',
            description='A part with pricing, measured in metres',
            assembly=True,
            units='m',
        )

    def create_price_breaks(self):
        """Create some price breaks for the part, in various currencies."""
        # First supplier part (CAD)
        self.supplier_1 = company.models.Company.objects.create(
            name='Supplier 1', is_supplier=True
        )

        self.sp_1 = company.models.SupplierPart.objects.create(
            supplier=self.supplier_1,
            part=self.part,
            SKU='SUP_1',
            pack_quantity='200 cm',
        )

        # Native pack quantity should be 2m
        self.assertEqual(self.sp_1.pack_quantity_native, 2)

        company.models.SupplierPriceBreak.objects.create(
            part=self.sp_1, quantity=1, price=10.4, price_currency='CAD'
        )

        # Second supplier part (AUD)
        self.supplier_2 = company.models.Company.objects.create(
            name='Supplier 2', is_supplier=True
        )

        self.sp_2 = company.models.SupplierPart.objects.create(
            supplier=self.supplier_2, part=self.part, SKU='SUP_2', pack_quantity='2.5'
        )

        # Native pack quantity should be 2.5m
        self.assertEqual(self.sp_2.pack_quantity_native, 2.5)

        self.sp_3 = company.models.SupplierPart.objects.create(
            supplier=self.supplier_2,
            part=self.part,
            SKU='SUP_3',
            pack_quantity='10 inches',
        )

        # Native pack quantity should be 0.254m
        self.assertEqual(self.sp_3.pack_quantity_native, 0.254)

        company.models.SupplierPriceBreak.objects.create(
            part=self.sp_2, quantity=5, price=7.555, price_currency='AUD'
        )

        # Third supplier part (GBP)
        company.models.SupplierPriceBreak.objects.create(
            part=self.sp_2, quantity=10, price=4.55, price_currency='GBP'
        )

    @override_settings(TESTING_PRICING=True)
    def test_pricing_data(self):
        """Test link between Part and PartPricing model."""
        # Initially there is no associated Pricing data
        with self.assertRaises(ObjectDoesNotExist):
            pricing = self.part.pricing_data

        # Accessing in this manner should create the associated PartPricing instance
        pricing = self.part.pricing

        self.assertEqual(pricing.part, self.part)

        # Default values should be null
        self.assertIsNone(pricing.bom_cost_min)
        self.assertIsNone(pricing.bom_cost_max)

        self.assertIsNone(pricing.internal_cost_min)
        self.assertIsNone(pricing.internal_cost_max)

        self.assertIsNone(pricing.overall_min)
        self.assertIsNone(pricing.overall_max)

    def test_invalid_rate(self):
        """Ensure that conversion behaves properly with missing rates."""

    @override_settings(TESTING_PRICING=True)
    def test_simple(self):
        """Tests for hard-coded values."""
        pricing = self.part.pricing

        # Add internal pricing
        pricing.internal_cost_min = Money(1, 'USD')
        pricing.internal_cost_max = Money(4, 'USD')
        pricing.save()

        self.assertEqual(pricing.overall_min, Money('1', 'USD'))
        self.assertEqual(pricing.overall_max, Money('4', 'USD'))

        # Add supplier pricing
        pricing.supplier_price_min = Money(10, 'AUD')
        pricing.supplier_price_max = Money(15, 'CAD')
        pricing.save()

        # Minimum pricing should not have changed
        self.assertEqual(pricing.overall_min, Money('1', 'USD'))

        # Maximum price has changed, and was specified in a different currency
        self.assertEqual(pricing.overall_max, Money('8.823529', 'USD'))

        # Add BOM cost
        pricing.bom_cost_min = Money(0.1, 'GBP')
        pricing.bom_cost_max = Money(25, 'USD')
        pricing.save()

        self.assertEqual(pricing.overall_min, Money('0.111111', 'USD'))
        self.assertEqual(pricing.overall_max, Money('25', 'USD'))

    @override_settings(TESTING_PRICING=True)
    def test_supplier_part_pricing(self):
        """Test for supplier part pricing."""
        pricing = self.part.pricing

        # Initially, no information (not yet calculated)
        self.assertIsNone(pricing.supplier_price_min)
        self.assertIsNone(pricing.supplier_price_max)
        self.assertIsNone(pricing.overall_min)
        self.assertIsNone(pricing.overall_max)

        # Creating price breaks will cause the pricing to be updated
        self.create_price_breaks()

        pricing = self.part.pricing
        pricing.refresh_from_db()

        self.assertAlmostEqual(float(pricing.overall_min.amount), 2.015, places=2)
        self.assertAlmostEqual(float(pricing.overall_max.amount), 3.06, places=2)

        # Delete all supplier parts and re-calculate
        self.part.supplier_parts.all().delete()

        pricing = self.part.pricing
        pricing.refresh_from_db()

        self.assertIsNone(pricing.supplier_price_min)
        self.assertIsNone(pricing.supplier_price_max)

    @override_settings(TESTING_PRICING=True)
    def test_supplier_part_pack_quantity_update(self):
        """Test that changing pack_quantity on a SupplierPart triggers pricing recalculation."""
        supplier = company.models.Company.objects.create(
            name='Pack Test Supplier', is_supplier=True
        )

        sp = company.models.SupplierPart.objects.create(
            supplier=supplier, part=self.part, SKU='PACK_TEST', pack_quantity='1'
        )

        company.models.SupplierPriceBreak.objects.create(
            part=sp, quantity=1, price=50, price_currency='USD'
        )

        # Re-fetch pricing (the price break creation triggers the PartPricing row)
        pricing = self.part.pricing
        pricing.refresh_from_db()

        # Price per unit should be $50 / 1 = $50
        self.assertEqual(pricing.supplier_price_min, Money(50, 'USD'))

        # Now update pack_quantity to 100 (i.e. 100 units per pack)
        sp.pack_quantity = '100'
        sp.save()

        pricing = self.part.pricing
        pricing.refresh_from_db()

        # Price per unit should now be $50 / 100 = $0.50
        self.assertEqual(pricing.supplier_price_min, Money('0.5', 'USD'))
        self.assertEqual(pricing.supplier_price_max, Money('0.5', 'USD'))

    @override_settings(TESTING_PRICING=True)
    def test_internal_pricing(self):
        """Tests for internal price breaks."""
        # Ensure internal pricing is enabled
        set_global_setting('PART_INTERNAL_PRICE', True, None)

        pricing = self.part.pricing

        # Initially, no internal price breaks
        self.assertIsNone(pricing.internal_cost_min)
        self.assertIsNone(pricing.internal_cost_max)

        currency = common.currency.currency_code_default()

        for ii in range(5):
            # Let's add some internal price breaks
            PartInternalPriceBreak.objects.create(
                part=self.part, quantity=ii + 1, price=10 - ii, price_currency=currency
            )

            pricing = self.part.pricing
            pricing.refresh_from_db()

            # Expected money value
            m_expected = Money(10 - ii, currency)

            # Minimum cost should keep decreasing as we add more items
            self.assertEqual(pricing.internal_cost_min, m_expected)
            self.assertEqual(pricing.overall_min, m_expected)

            # Maximum cost should stay the same
            self.assertEqual(pricing.internal_cost_max, Money(10, currency))
            self.assertEqual(pricing.overall_max, Money(10, currency))

    @override_settings(TESTING_PRICING=True)
    def test_stock_item_pricing(self):
        """Test for stock item pricing data (from stock item PURCHASE cost entries)."""
        # Create a part
        p = part.models.Part.objects.create(
            name='Test part for pricing',
            description='hello world, this is a part description',
        )

        def make_item(*costs):
            """Create a stock item with the provided cost entries."""
            item = stock.models.StockItem.objects.create(part=p, quantity=10)

            for cost_type, cost in costs:
                StockItemCostEntry.objects.create_cost(
                    item, cost_type, CostSource.MANUAL, min_cost=cost
                )

            return item

        # Create some stock items
        make_item((CostType.PURCHASE, Money(10, 'AUD')))
        make_item((CostType.PURCHASE, Money(5, 'USD')))
        make_item((CostType.PURCHASE, Money(2, 'CAD')))

        # Ensure that initially, stock item pricing is disabled
        set_global_setting('PRICING_USE_STOCK_PRICING', False, None)

        pricing = p.pricing
        pricing.update_pricing()

        # Check that stock item pricing data is not used
        self.assertIsNone(pricing.purchase_cost_min)
        self.assertIsNone(pricing.purchase_cost_max)
        self.assertIsNone(pricing.overall_min)
        self.assertIsNone(pricing.overall_max)

        # Turn on stock pricing
        set_global_setting('PRICING_USE_STOCK_PRICING', True, None)

        pricing.update_pricing()

        self.assertIsNotNone(pricing.purchase_cost_min)
        self.assertIsNotNone(pricing.purchase_cost_max)

        self.assertEqual(pricing.overall_min, Money(1.176471, 'USD'))
        self.assertEqual(pricing.overall_max, Money(6.666667, 'USD'))

        # Only PURCHASE entries count towards the purchase cost (not e.g. landed costs)
        make_item(
            (CostType.PURCHASE, Money(1, 'USD')), (CostType.LANDED, Money(100, 'USD'))
        )

        pricing.update_pricing()
        self.assertEqual(pricing.purchase_cost_min, Money(1, 'USD'))
        self.assertEqual(pricing.purchase_cost_max, Money(6.666667, 'USD'))

        # Multiple PURCHASE entries for a stock item are summed, and ranges are respected
        item = make_item(
            (CostType.PURCHASE, Money(4, 'USD')), (CostType.PURCHASE, Money(4, 'USD'))
        )
        StockItemCostEntry.objects.create_cost(
            item,
            CostType.PURCHASE,
            CostSource.MANUAL,
            min_cost=Money(0, 'USD'),
            max_cost=Money(2, 'USD'),
        )

        pricing.update_pricing()
        self.assertEqual(pricing.purchase_cost_max, Money(10, 'USD'))

        # A stock item with an unconverted PURCHASE entry is skipped (not under-reported)
        StockItemCostEntry.objects.create_cost(
            item, CostType.PURCHASE, CostSource.MANUAL, min_cost=Money(1000, 'JPY')
        )

        pricing.update_pricing()
        self.assertEqual(pricing.purchase_cost_max, Money(6.666667, 'USD'))

        # The age window applies to the date of the cost entries
        set_global_setting('PRICING_STOCK_ITEM_AGE_DAYS', 30, None)

        old_date = timezone.now() - timedelta(days=60)
        StockItemCostEntry.objects.filter(stock_item__part=p).exclude(
            min_cost=Decimal(5)
        ).update(date=old_date)

        pricing.update_pricing()
        self.assertEqual(pricing.purchase_cost_min, Money(5, 'USD'))
        self.assertEqual(pricing.purchase_cost_max, Money(5, 'USD'))

        set_global_setting('PRICING_STOCK_ITEM_AGE_DAYS', 0, None)

    def test_stock_cost_age_after_split(self):
        """Splitting a stock item does not make an old cost count as new.

        Regression test: the date of a cost entry was 'auto_now', which Django applies to
        every insert - so the entries copied when splitting stock were dated 'now', and an
        old cost reappeared within the PRICING_STOCK_ITEM_AGE_DAYS window.
        """
        set_global_setting('PRICING_USE_STOCK_PRICING', True, None)
        set_global_setting('PRICING_STOCK_ITEM_AGE_DAYS', 30, None)

        try:
            p = part.models.Part.objects.create(
                name='Aged', description='A part', purchaseable=True
            )
            item = stock.models.StockItem.objects.create(part=p, quantity=10)

            entry = StockItemCostEntry.objects.create_cost(
                item, CostType.PURCHASE, CostSource.MANUAL, min_cost=Money(5, 'USD')
            )

            old_date = timezone.now() - timedelta(days=60)
            StockItemCostEntry.objects.filter(pk=entry.pk).update(date=old_date)

            pricing = p.pricing
            pricing.update_pricing()
            self.assertIsNone(pricing.purchase_cost_min)

            # Split the stock item - the cost is copied, with its original date
            new_item = item.splitStock(4)
            copied = new_item.cost_entries.get()
            self.assertEqual(copied.date, old_date)

            pricing.update_pricing()
            self.assertIsNone(pricing.purchase_cost_min)
            self.assertIsNone(pricing.purchase_cost_max)
        finally:
            set_global_setting('PRICING_STOCK_ITEM_AGE_DAYS', 0, None)

    @override_settings(TESTING_PRICING=True)
    def test_stock_item_cost_schedules_update(self):
        """Changing the cost entries of a stock item schedules a part pricing update."""
        p = part.models.Part.objects.create(name='Scheduled', description='A part')
        item = stock.models.StockItem.objects.create(part=p, quantity=10)

        with mock.patch.object(part.models.Part, 'schedule_pricing_update') as schedule:
            # The update is only scheduled once the transaction is committed
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                entry = StockItemCostEntry.objects.create_cost(
                    item, CostType.PURCHASE, CostSource.MANUAL, min_cost=Money(1, 'USD')
                )

            schedule.assert_not_called()

            for callback in callbacks:
                callback()

            schedule.assert_called_with(create=True, refresh=False)
            schedule.reset_mock()

            with self.captureOnCommitCallbacks(execute=True):
                entry.delete()

            schedule.assert_called_with(create=True, refresh=False)

    @override_settings(TESTING_PRICING=True)
    def test_copy_costs_no_pricing_update(self):
        """Copying cost entries does not schedule a part pricing update (by default).

        The copied entries are identical to the source entries (including their date),
        and the purchase cost of a part considers all of its stock items - so copying
        costs (split, serialize, shipment, consumption, duplicate) cannot change it.

        Note: Saving a stock item schedules its own pricing update (see
        stock.models.after_save_stock_item) - this test checks only the cost entries.
        """
        p = part.models.Part.objects.create(name='Copied', description='A part')
        item = stock.models.StockItem.objects.create(part=p, quantity=10)

        StockItemCostEntry.objects.create_cost(
            item, CostType.PURCHASE, CostSource.MANUAL, min_cost=Money(1, 'USD')
        )

        with mock.patch.object(
            StockItemCost.objects, 'schedule_part_pricing_updates'
        ) as schedule:
            # Splitting stock copies the cost entries
            with self.captureOnCommitCallbacks(execute=True):
                new_item = item.splitStock(4)

            self.assertEqual(new_item.cost_entries.count(), 1)
            schedule.assert_not_called()

            # Copying directly
            other = stock.models.StockItem.objects.create(part=p, quantity=1)

            with self.captureOnCommitCallbacks(execute=True):
                StockItemCostEntry.objects.copy_costs([(item, other)])

            self.assertEqual(other.cost_entries.count(), 1)
            schedule.assert_not_called()

            # Unless explicitly requested
            target = stock.models.StockItem.objects.create(part=p, quantity=1)

            with self.captureOnCommitCallbacks(execute=True):
                StockItemCostEntry.objects.copy_costs(
                    [(item, target)], schedule_pricing=True
                )

            schedule.assert_called_once()
            self.assertEqual(set(schedule.call_args.args[0]), {target.pk})

    @override_settings(TESTING_PRICING=True)
    def test_bom_pricing(self):
        """Unit test for BOM pricing calculations."""
        pricing = self.part.pricing

        self.assertIsNone(pricing.bom_cost_min)
        self.assertIsNone(pricing.bom_cost_max)

        currency = 'AUD'

        # Create pricing out of order, to ensure min/max values are calculated correctly
        for ii in range(5):
            # Create a new part for the BOM
            sub_part = part.models.Part.objects.create(
                name=f'Sub Part {ii}',
                description='A sub part for use in a BOM',
                component=True,
                assembly=False,
            )

            # Create some overall pricing
            sub_part_pricing = sub_part.pricing

            # Manually override internal price
            sub_part_pricing.internal_cost_min = Money(2 * (ii + 1), currency)
            sub_part_pricing.internal_cost_max = Money(3 * (ii + 1), currency)
            sub_part_pricing.save()

            part.models.BomItem.objects.create(
                part=self.part, sub_part=sub_part, quantity=5
            )

            # Check that the values have been updated correctly
            self.assertEqual(pricing.currency, 'USD')

        # Price range should have been automatically updated
        self.part.refresh_from_db()
        pricing = self.part.pricing

        expected_min = 100
        expected_max = 150

        # Final overall pricing checks
        self.assertEqual(pricing.overall_min, Money(expected_min, 'USD'))
        self.assertEqual(pricing.overall_max, Money(expected_max, 'USD'))

    @override_settings(TESTING_PRICING=True)
    def test_bom_pricing_piece_count(self):
        """BOM pricing must account for the piece_count of each BOM item."""
        sub_part = part.models.Part.objects.create(
            name='Wire',
            description='Cut-to-length wire',
            component=True,
            assembly=False,
        )

        sub_part_pricing = sub_part.pricing
        sub_part_pricing.internal_cost_min = Money(2, 'USD')
        sub_part_pricing.internal_cost_max = Money(3, 'USD')
        sub_part_pricing.save()

        part.models.BomItem.objects.create(
            part=self.part, sub_part=sub_part, quantity=4, piece_count=5
        )

        self.part.refresh_from_db()
        pricing = self.part.pricing
        pricing.update_bom_cost()

        # 4 x 5 = 20 units required per assembly
        self.assertEqual(pricing.bom_cost_min, Money(40, 'USD'))
        self.assertEqual(pricing.bom_cost_max, Money(60, 'USD'))

    @override_settings(TESTING_PRICING=True)
    def test_purchase_pricing(self):
        """Unit tests for historical purchase pricing."""
        self.create_price_breaks()

        pricing = self.part.pricing

        # Pre-calculation, pricing should be null

        self.assertIsNone(pricing.purchase_cost_min)
        self.assertIsNone(pricing.purchase_cost_max)

        # Generate some purchase orders
        po = order.models.PurchaseOrder.objects.create(
            supplier=self.supplier_2, reference='PO-009'
        )

        # Add some line items to the order

        # $5 AUD each @ 2.5m per unit = $2 AUD per metre
        line_1 = po.add_line_item(
            self.sp_2, quantity=10, purchase_price=Money(5, 'AUD')
        )

        # $3 CAD each @ 10 inches per unit = $0.3 CAD per inch = $11.81 CAD per metre
        line_2 = po.add_line_item(self.sp_3, quantity=5, purchase_price=Money(3, 'CAD'))

        pricing.update_purchase_cost()

        # Cost is still null, as the order is not complete
        self.assertIsNone(pricing.purchase_cost_min)
        self.assertIsNone(pricing.purchase_cost_max)

        po.status = PurchaseOrderStatus.COMPLETE.value
        po.save()

        set_global_setting(order.models.PurchaseOrder.UNLOCK_SETTING, True)

        pricing.update_purchase_cost()

        # Cost is still null, as the lines have not been received
        self.assertIsNone(pricing.purchase_cost_min)
        self.assertIsNone(pricing.purchase_cost_max)

        # Mark items as received
        line_1.received = 4
        line_1.save()

        line_2.received = 5
        line_2.save()

        pricing.update_purchase_cost()

        min_cost_aud = convert_money(pricing.purchase_cost_min, 'AUD')
        max_cost_cad = convert_money(pricing.purchase_cost_max, 'CAD')

        # Min cost in AUD = $2 AUD per metre
        self.assertAlmostEqual(float(min_cost_aud.amount), 2, places=2)

        # Min cost in USD
        self.assertAlmostEqual(
            float(pricing.purchase_cost_min.amount), 1.3333, places=2
        )

        # Max cost in CAD = $11.81 CAD per metre
        self.assertAlmostEqual(float(max_cost_cad.amount), 11.81, places=2)

        # Max cost in USD
        self.assertAlmostEqual(float(pricing.purchase_cost_max.amount), 6.95, places=2)

    @override_settings(TESTING_PRICING=True)
    def test_delete_with_pricing(self):
        """Test for deleting a part which has pricing information."""
        # Create some pricing data
        self.create_price_breaks()

        # Check that pricing does exist
        pricing = self.part.pricing

        pricing.update_pricing()
        pricing.save()

        self.assertIsNotNone(pricing.overall_min)
        self.assertIsNotNone(pricing.overall_max)

        self.part.active = False
        self.part.save()

        # Remove the part from the database
        self.part.delete()

        # Check that the pricing was removed also
        with self.assertRaises(PartPricing.DoesNotExist):
            pricing.refresh_from_db()

    @override_settings(TESTING_PRICING=True)
    def test_delete_without_pricing(self):
        """Test that we can delete a part which does not have pricing information."""
        pricing = self.part.pricing

        self.assertIsNone(pricing.pk)

        self.part.active = False
        self.part.save()

        self.part.delete()

        # Check that part was actually deleted
        with self.assertRaises(part.models.Part.DoesNotExist):
            self.part.refresh_from_db()

    @override_settings(TESTING_PRICING=True)
    def test_check_missing_pricing(self):
        """Tests for check_missing_pricing background task.

        Calling the check_missing_pricing task should:
        - Create PartPricing objects where there are none
        - Schedule pricing calculations for the newly created PartPricing objects
        """
        from part.tasks import check_missing_pricing

        # Create some parts
        for ii in range(100):
            part.models.Part.objects.create(
                name=f'Part_{ii}', description='A test part'
            )

        # Ensure there is no pricing data
        PartPricing.objects.all().delete()

        check_missing_pricing()

        # Check that PartPricing objects have been created
        self.assertEqual(PartPricing.objects.count(), 101)

    def test_check_missing_pricing_batches_scheduling(self):
        """check_missing_pricing() must batch its scheduling calls, not scan the task queue per part.

        Regression test: without batching, each PartPricing.schedule_for_update() call triggers
        offload_task() -> check_existing_task(), which scans and unpickles every row in the task
        queue to look for a duplicate. Calling this once per part inside check_missing_pricing's
        loops made scheduling cost grow with the queue backlog, which is what caused a background
        worker timeout in production (Sentry: "Task exceeded maximum timeout value (90 seconds)"
        raised from check_existing_task).
        """
        from part.tasks import check_missing_pricing

        # Create some parts (deliberately not using TESTING_PRICING here, so that
        # schedule_for_update() actually offloads via the task queue rather than running inline)
        for ii in range(20):
            part.models.Part.objects.create(
                name=f'Part_{ii}', description='A test part'
            )

        # Ensure there is no pricing data
        PartPricing.objects.all().delete()

        with self.captureOnCommitCallbacks(execute=True):
            with mock.patch('InvenTree.tasks.check_existing_task') as mock_check:
                check_missing_pricing()

        # Scheduling was batched - the per-call duplicate-check scan never ran
        mock_check.assert_not_called()

        # PartPricing objects were still created and scheduled for a background update
        self.assertEqual(PartPricing.objects.count(), 21)

    @override_settings(TESTING_PRICING=True)
    def test_delete_part_with_stock_items(self):
        """Test deleting a part instance with stock items.

        This is to test a specific edge condition which was discovered that caused an IntegrityError.
        Ref: https://github.com/inventree/InvenTree/issues/4419

        Essentially a series of on_delete listeners caused a new PartPricing object to be created,
        but it pointed to a Part instance which was slated to be deleted inside an atomic transaction.
        """
        p = part.models.Part.objects.create(
            name='my part', description='my part description', active=False
        )

        # Create some stock items
        for _idx in range(3):
            item = stock.models.StockItem.objects.create(part=p, quantity=10)

            StockItemCostEntry.objects.create_cost(
                item, CostType.PURCHASE, CostSource.MANUAL, min_cost=Money(10, 'USD')
            )

        # Manually schedule a pricing update (does not happen automatically in testing)
        p.schedule_pricing_update(create=True)

        # Check that a PartPricing object exists
        self.assertTrue(PartPricing.objects.filter(part=p).exists())

        # Delete the part
        p.delete()

        # Check that the PartPricing object has been deleted
        self.assertFalse(PartPricing.objects.filter(part_id=p.pk).exists())

        # Try to update pricing (should fail gracefully as the Part has been deleted)
        p.schedule_pricing_update(create=False)
        self.assertFalse(PartPricing.objects.filter(part_id=p.pk).exists())

    @override_settings(TESTING_PRICING=True)
    def test_get_part_deleted(self):
        """Test that PartPricing.get_part() returns None if the linked Part has been deleted.

        Regression test for a bug where a PartPricing instance which still held an
        in-memory reference to its linked Part (e.g. as passed into the background
        pricing update task) would raise Part.DoesNotExist when that Part had since
        been deleted from the database, instead of failing gracefully.
        """
        p = part.models.Part.objects.create(
            name='Deletable Part', description='A part which will be deleted'
        )

        # Accessing the 'pricing' property caches the (still in-memory) Part
        # instance against the 'part' relation of the new PartPricing object
        pricing = p.pricing
        self.assertIsNone(pricing.pk)
        self.assertEqual(pricing.get_part(), p)

        # Remove the underlying part directly via a queryset delete
        # (this bypasses Part.delete(), and cascades to remove any PartPricing row)
        part.models.Part.objects.filter(pk=p.pk).delete()

        # The 'pricing' object still holds a stale in-memory reference to the
        # now-deleted part - get_part() must detect this and return None
        self.assertIsNone(pricing.get_part())

    @override_settings(TESTING_PRICING=True)
    def test_pricing_methods_with_deleted_part(self):
        """Test that PartPricing update methods handle a deleted underlying Part gracefully.

        Regression test: none of these methods should raise Part.DoesNotExist
        (or otherwise error) if the linked Part no longer exists in the database.
        """
        p = part.models.Part.objects.create(
            name='Deletable Assembly',
            description='A part which will be deleted',
            assembly=True,
        )

        # Do not save this yet - simulate a pricing update which is still in-flight
        # (e.g. queued as a background task) when the linked part is deleted
        pricing = p.pricing

        part.models.Part.objects.filter(pk=p.pk).delete()

        # None of the following should raise an exception
        pricing.update_bom_cost()
        pricing.update_purchase_cost()
        pricing.update_internal_cost()
        pricing.update_supplier_cost()
        pricing.update_variant_cost()
        pricing.update_sale_cost()
        pricing.update_assemblies()
        pricing.update_templates()
        pricing.schedule_for_update()
        pricing.save()
        pricing.update_pricing()

        # As the part no longer exists, no PartPricing row should have been created
        self.assertFalse(PartPricing.objects.filter(part_id=p.pk).exists())

    @override_settings(TESTING_PRICING=True)
    def test_multi_level_bom(self):
        """Test that pricing for multi-level BOMs is calculated correctly."""
        # Create some parts
        A1 = part.models.Part.objects.create(
            name='A1', description='A1', assembly=True, component=True
        )
        B1 = part.models.Part.objects.create(
            name='B1', description='B1', assembly=True, component=True
        )
        C1 = part.models.Part.objects.create(
            name='C1', description='C1', assembly=True, component=True
        )
        D1 = part.models.Part.objects.create(
            name='D1', description='D1', assembly=True, component=True
        )
        D2 = part.models.Part.objects.create(
            name='D2', description='D2', assembly=True, component=True
        )
        D3 = part.models.Part.objects.create(
            name='D3', description='D3', assembly=True, component=True
        )

        # BOM Items
        part.models.BomItem.objects.create(part=A1, sub_part=B1, quantity=10)
        part.models.BomItem.objects.create(part=B1, sub_part=C1, quantity=2)
        part.models.BomItem.objects.create(part=C1, sub_part=D1, quantity=3)
        part.models.BomItem.objects.create(part=C1, sub_part=D2, quantity=4)
        part.models.BomItem.objects.create(part=C1, sub_part=D3, quantity=5)

        # Pricing data (only for low-level D parts)
        P1 = D1.pricing
        P1.override_min = 4.50
        P1.override_max = 5.50
        P1.save()
        P1.update_pricing()

        P2 = D2.pricing
        P2.override_min = 6.50
        P2.override_max = 7.50
        P2.save()
        P2.update_pricing()

        P3 = D3.pricing
        P3.override_min = 8.50
        P3.override_max = 9.50
        P3.save()
        P3.update_pricing()

        # Simple checks for low-level BOM items
        self.assertEqual(D1.pricing.overall_min, Money(4.50, 'USD'))
        self.assertEqual(D1.pricing.overall_max, Money(5.50, 'USD'))

        self.assertEqual(D2.pricing.overall_min, Money(6.50, 'USD'))
        self.assertEqual(D2.pricing.overall_max, Money(7.50, 'USD'))

        self.assertEqual(D3.pricing.overall_min, Money(8.50, 'USD'))
        self.assertEqual(D3.pricing.overall_max, Money(9.50, 'USD'))

        # Calculate pricing for "C" level part
        c_min = 3 * 4.50 + 4 * 6.50 + 5 * 8.50
        c_max = 3 * 5.50 + 4 * 7.50 + 5 * 9.50

        self.assertEqual(C1.pricing.overall_min, Money(c_min, 'USD'))
        self.assertEqual(C1.pricing.overall_max, Money(c_max, 'USD'))

        # Calculate pricing for "A" and "B" level parts
        b_min = 2 * c_min
        b_max = 2 * c_max

        a_min = 10 * b_min
        a_max = 10 * b_max

        self.assertEqual(B1.pricing.overall_min, Money(b_min, 'USD'))
        self.assertEqual(B1.pricing.overall_max, Money(b_max, 'USD'))

        self.assertEqual(A1.pricing.overall_min, Money(a_min, 'USD'))
        self.assertEqual(A1.pricing.overall_max, Money(a_max, 'USD'))

    def test_max_pricing_depth(self):
        """Exceeding the maximum pricing depth must skip the update cleanly.

        Regression test: the debug log message was previously passed with the
        arguments in the wrong order, raising a TypeError when debug logging was enabled.
        """
        pricing = self.part.pricing
        pricing.save()

        with self.assertLogs('inventree', level='DEBUG') as logs:
            pricing.schedule_for_update(counter=PartPricing.MAX_PRICING_DEPTH + 1)

        self.assertTrue(
            any('maximum depth exceeded' in message for message in logs.output)
        )

        pricing.refresh_from_db()
        self.assertFalse(pricing.scheduled_for_update)


class PartPricingRaceTests(InvenTreeAPITestCase):
    """Tests for concurrent creation of the PartPricing entry for a part.

    Two processes can each find that a part has no pricing entry, and then both try to create one.
    """

    roles = ['stock.add', 'stock.view', 'part.view']

    def setUp(self):
        """Create a part which does not have any pricing data."""
        super().setUp()

        self.generate_exchange_rates()

        self.part = part.models.Part.objects.create(
            name='Race', description='A part without any pricing data'
        )
        self.assertFalse(PartPricing.objects.filter(part=self.part).exists())

        Error.objects.all().delete()

    def test_save(self):
        """The second save must update the existing entry, and not break the transaction."""
        first = self.part.pricing
        second = self.part.pricing

        with transaction.atomic():
            first.save()
            second.save()

            # Database queries are still allowed within this transaction
            self.assertEqual(PartPricing.objects.filter(part=self.part).count(), 1)

        self.assertEqual(second.pk, first.pk)
        self.assertEqual(Error.objects.count(), 0)

        # The instance can be saved again, as normal
        second.internal_cost_min = Money(3, 'USD')
        second.save()
        first.refresh_from_db()
        self.assertEqual(first.internal_cost_min, Money(3, 'USD'))

    def test_save_preserves_values(self):
        """Values from both instances must be retained, including their currencies."""
        first = self.part.pricing
        second = self.part.pricing

        first.override_min = Money(5, 'AUD')
        first.internal_cost_max = Money(20, 'CAD')
        first.supplier_price_min = Money(7, 'CAD')
        first.scheduled_for_update = True
        first.save()

        second.override_max = Money(50, 'USD')
        second.supplier_price_min = Money(8, 'USD')
        second.save()

        pricing = PartPricing.objects.get(part=self.part)

        # Values only set by the first instance
        self.assertEqual(pricing.override_min, Money(5, 'AUD'))
        self.assertEqual(pricing.internal_cost_max, Money(20, 'CAD'))
        self.assertTrue(pricing.scheduled_for_update)

        # Values set by the second instance
        self.assertEqual(pricing.override_max, Money(50, 'USD'))
        self.assertEqual(pricing.supplier_price_min, Money(8, 'USD'))

        # Overall pricing accounts for the combined values
        self.assertAlmostEqual(
            pricing.overall_min.amount,
            convert_money(Money(5, 'AUD'), pricing.currency).amount,
            places=4,
        )
        self.assertAlmostEqual(
            pricing.overall_max.amount,
            convert_money(Money(50, 'USD'), pricing.currency).amount,
            places=4,
        )

    def test_save_failure(self):
        """Any other database error is logged, and must not break the transaction."""
        pricing = self.part.pricing
        pricing.save()

        with transaction.atomic():
            # Violates a 'not null' constraint
            pricing.scheduled_for_update = None
            pricing.save()

            self.assertEqual(PartPricing.objects.filter(part=self.part).count(), 1)

        self.assertEqual(Error.objects.filter(path='PartPricing.save').count(), 1)

        pricing.refresh_from_db()
        self.assertFalse(pricing.scheduled_for_update)

    def test_schedule(self):
        """An update is still scheduled, against the existing entry."""
        first = self.part.pricing
        second = self.part.pricing
        first.save()

        with mock.patch('InvenTree.tasks.offload_task') as offload:
            second.schedule_for_update()

        offload.assert_called_once()
        self.assertEqual(offload.call_args.args[1].pk, first.pk)

        first.refresh_from_db()
        self.assertTrue(first.scheduled_for_update)

    def test_update_pricing(self):
        """Calculated values are written to the existing entry."""
        set_global_setting('PART_INTERNAL_PRICE', True, None)

        PartInternalPriceBreak.objects.create(
            part=self.part, quantity=1, price=Money(12, 'USD')
        )

        first = self.part.pricing
        second = self.part.pricing
        first.save()
        second.update_pricing()

        first.refresh_from_db()
        self.assertEqual(first.internal_cost_min, Money(12, 'USD'))
        self.assertEqual(Error.objects.count(), 0)

    @override_settings(TESTING_PRICING=True)
    def test_create_stock_item(self):
        """Creating a stock item via the API must succeed, and the item must be saved."""
        stale = self.part.pricing
        self.part.pricing.save()

        with mock.patch.object(
            part.models.Part, 'pricing', new_callable=mock.PropertyMock
        ) as pricing:
            pricing.return_value = stale

            response = self.post(
                reverse('api-stock-list'),
                {'part': self.part.pk, 'quantity': 10},
                expected_code=201,
            )

        pricing.assert_called()

        self.assertTrue(
            stock.models.StockItem.objects.filter(pk=response.data[0]['pk']).exists()
        )
        self.assertEqual(PartPricing.objects.filter(part=self.part).count(), 1)
        self.assertEqual(Error.objects.count(), 0)
