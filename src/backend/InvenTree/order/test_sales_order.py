"""Unit tests for the SalesOrder models."""

import threading
from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Sum
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse

from django_q.models import OrmQ
from rest_framework.exceptions import ValidationError as DRFValidationError

import order.tasks
from common.models import InvenTreeSetting, NotificationMessage
from common.settings import set_global_setting
from company.models import Address, Company, Contact
from InvenTree import status_codes as status
from InvenTree.unit_test import (
    InvenTreeAPITestCase,
    InvenTreeTestCase,
    addUserPermission,
    stock_events,
    stock_history,
    stock_history_count,
)
from order.models import (
    SalesOrder,
    SalesOrderAllocation,
    SalesOrderExtraLine,
    SalesOrderLineItem,
    SalesOrderShipment,
)
from order.serializers import SalesOrderShipmentAllocationSerializer
from part.models import Part
from stock.events import StockEvents
from stock.models import StockItem, StockLocation
from stock.status_codes import StockHistoryCode
from users.models import Owner


class SalesOrderTest(InvenTreeAPITestCase):
    """Run tests to ensure that the SalesOrder model is working correctly."""

    fixtures = ['company', 'users']
    roles = ['sales_order.add']

    @classmethod
    def setUpTestData(cls):
        """Initial setup for this set of unit tests."""
        super().setUpTestData()

        # Create a Company to ship the goods to
        cls.customer = Company.objects.create(
            name='ABC Co', description='My customer', is_customer=True
        )

        # Create a Part to ship
        cls.part = Part.objects.create(
            name='Spanner',
            salable=True,
            description='A spanner that I sell',
            is_template=True,
        )
        cls.variant = Part.objects.create(
            name='Blue Spanner',
            salable=True,
            description='A blue spanner that I sell',
            variant_of=cls.part,
        )

        # Create some stock!
        cls.Sa = StockItem.objects.create(part=cls.part, quantity=100)
        cls.Sb = StockItem.objects.create(part=cls.part, quantity=200)
        cls.Sc = StockItem.objects.create(part=cls.variant, quantity=100)

        # Create a SalesOrder to ship against
        cls.order = SalesOrder.objects.create(
            customer=cls.customer, reference='SO-1234', customer_reference='ABC 55555'
        )

        # Create a Shipment against this SalesOrder
        cls.shipment = SalesOrderShipment.objects.create(
            order=cls.order, reference='SO-001'
        )

        # Create a line item
        cls.line = SalesOrderLineItem.objects.create(
            quantity=50, order=cls.order, part=cls.part
        )

        # Create an extra line
        cls.extraline = SalesOrderExtraLine.objects.create(
            quantity=1, order=cls.order, reference='Extra line'
        )

    def test_validate_address(self):
        """Test validation of the linked Address."""
        order = SalesOrder.objects.first()
        assert order is not None

        # Create an address for a different company
        company = Company.objects.exclude(pk=order.customer.pk).first()
        self.assertIsNotNone(company)
        address = Address.objects.create(
            company=company,
            primary=False,
            line1='123 Different St',
            line2='Elsewhere',
            postal_code='99999',
            country='US',
        )

        order.address = address
        assert order is not None

        with self.assertRaises(ValidationError) as err:
            order.clean()

        self.assertIn('Address does not match selected company', str(err.exception))

        # Update the address to match the correct company
        address.company = order.customer
        address.save()

        # Now validation should pass
        order.address = address
        assert order is not None
        order.clean()
        order.save()

    def test_so_reference(self):
        """Unit tests for sales order generation."""
        # Test that a good reference is created when we have no existing orders
        SalesOrder.objects.all().delete()

        self.assertEqual(SalesOrder.generate_reference(), 'SO-0001')

    def test_rebuild_reference(self):
        """Test that the 'reference_int' field gets rebuilt when the model is saved."""
        self.assertEqual(self.order.reference_int, 1234)

        self.order.reference = '999'
        self.order.save()
        self.assertEqual(self.order.reference_int, 999)

        self.order.reference = '1000K'
        self.order.save()
        self.assertEqual(self.order.reference_int, 1000)

    def test_overdue(self):
        """Tests for overdue functionality."""
        today = datetime.now().date()

        # By default, order is *not* overdue as the target date is not set
        self.assertFalse(self.order.is_overdue)

        # Set target date in the past
        self.order.target_date = today - timedelta(days=5)
        self.order.save()
        self.assertTrue(self.order.is_overdue)

        # Set target date in the future
        self.order.target_date = today + timedelta(days=5)
        self.order.save()
        self.assertFalse(self.order.is_overdue)

    def test_empty_order(self):
        """Test for an empty order."""
        self.assertEqual(self.line.quantity, 50)
        self.assertEqual(self.line.allocated_quantity(), 0)
        self.assertEqual(self.line.fulfilled_quantity(), 0)
        self.assertFalse(self.line.is_fully_allocated())
        self.assertFalse(self.line.is_overallocated())

        self.assertTrue(self.order.is_pending)
        self.assertFalse(self.order.is_fully_allocated())

    def test_add_duplicate_line_item(self):
        """Adding a duplicate line item to a SalesOrder is accepted."""
        for ii in range(1, 5):
            SalesOrderLineItem.objects.create(
                order=self.order, part=self.part, quantity=ii
            )

    def allocate_stock(self, full=True):
        """Allocate stock to the order."""
        SalesOrderAllocation.objects.create(
            line=self.line,
            shipment=self.shipment,
            item=StockItem.objects.get(pk=self.Sa.pk),
            quantity=25,
        )

        SalesOrderAllocation.objects.create(
            line=self.line,
            shipment=self.shipment,
            item=StockItem.objects.get(pk=self.Sb.pk),
            quantity=25 if full else 20,
        )

    def test_scratch_complete_allocation_single(self):
        """Scratch check: SalesOrderAllocation.complete_allocation() backwards-compat shim."""
        self.allocate_stock(True)

        allocations = list(self.shipment.allocations.all())
        self.assertEqual(len(allocations), 2)

        for allocation in allocations:
            allocation.complete_allocation(self.user)

        self.line.refresh_from_db()
        self.assertEqual(self.line.shipped, 50)

        for allocation in allocations:
            allocation.item.refresh_from_db()
            self.assertEqual(allocation.item.sales_order, self.order)
            self.assertEqual(allocation.item.customer, self.order.customer)

    def test_over_allocate(self):
        """Test that over allocation logic works."""
        SA = StockItem.objects.create(part=self.part, quantity=9)

        # First three allocations should succeed
        for _i in range(3):
            allocation = SalesOrderAllocation.objects.create(
                line=self.line, item=SA, quantity=3, shipment=self.shipment
            )

        # Editing an existing allocation with a larger quantity should fail
        with self.assertRaises(ValidationError):
            allocation.quantity = 4
            allocation.save()
            allocation.clean()

        # Next allocation should fail
        with self.assertRaises(ValidationError):
            allocation = SalesOrderAllocation.objects.create(
                line=self.line, item=SA, quantity=3, shipment=self.shipment
            )

            allocation.clean()

    def test_allocate_partial(self):
        """Partially allocate stock."""
        self.allocate_stock(False)

        self.assertFalse(self.order.is_fully_allocated())
        self.assertFalse(self.line.is_fully_allocated())
        self.assertEqual(self.line.allocated_quantity(), 45)
        self.assertEqual(self.line.fulfilled_quantity(), 0)

    def test_allocate_full(self):
        """Fully allocate stock."""
        self.allocate_stock(True)

        self.assertTrue(self.order.is_fully_allocated())
        self.assertTrue(self.line.is_fully_allocated())
        self.assertEqual(self.line.allocated_quantity(), 50)

    def test_complete_allocation_stale_line_instance(self):
        """The 'shipped' count is incremented atomically at the database level.

        Simulates two concurrent workers completing different allocations
        against the same order line, each holding its own (stale) copy of the line.
        """
        self.allocate_stock(True)

        alloc_a, alloc_b = SalesOrderAllocation.objects.filter(line=self.line).order_by(
            'pk'
        )

        # Cache a separate copy of the line on each allocation
        self.assertEqual(alloc_a.line.shipped, 0)
        self.assertEqual(alloc_b.line.shipped, 0)

        allocations = SalesOrderAllocation.objects.filter(line=self.line).order_by('pk')

        self.shipment.complete_allocations(allocations)

        # Both shipped quantities must be counted
        self.line.refresh_from_db()
        self.assertEqual(self.line.shipped, 50)

    def test_allocate_variant(self):
        """Allocate a variant of the designated item."""
        SalesOrderAllocation.objects.create(
            line=self.line,
            shipment=self.shipment,
            item=StockItem.objects.get(pk=self.Sc.pk),
            quantity=50,
        )
        self.assertEqual(self.line.allocated_quantity(), 50)

    def test_order_cancel(self):
        """Allocate line items then cancel the order."""
        self.allocate_stock(True)

        self.assertEqual(SalesOrderAllocation.objects.count(), 2)
        self.assertEqual(self.order.status, status.SalesOrderStatus.PENDING)

        self.order.cancel_order()
        self.assertEqual(SalesOrderAllocation.objects.count(), 0)
        self.assertEqual(self.order.status, status.SalesOrderStatus.CANCELLED)

        with self.assertRaises(ValidationError):
            self.order.can_complete(raise_error=True)

        # Now try to ship it - should fail
        with self.assertRaises(ValidationError):
            self.order.ship_order(None)

    def test_order_cancel_stale_instance_is_noop(self):
        """A second cancellation attempt with a stale order instance must be a no-op.

        Regression test: _action_cancel() checked 'status' on the caller's
        (potentially stale) instance, so two concurrent cancellation requests
        could both run the cancellation side effects (duplicate CANCELLED
        events). The status is now re-read (under lock) from the database
        before the check.
        """
        self.allocate_stock(True)
        self.assertEqual(SalesOrderAllocation.objects.count(), 2)

        # Two "concurrent" requests each hold their own instance of the order
        order_a = SalesOrder.objects.get(pk=self.order.pk)
        order_b = SalesOrder.objects.get(pk=self.order.pk)

        order_a.cancel_order()

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, status.SalesOrderStatus.CANCELLED)
        self.assertEqual(SalesOrderAllocation.objects.count(), 0)

        # The second (stale) instance still believes the order is PENDING -
        # cancellation must be skipped based on the database state
        self.assertEqual(order_b.status, status.SalesOrderStatus.PENDING)

        with self.assertRaises(ValidationError):
            order_b.cancel_order()

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, status.SalesOrderStatus.CANCELLED)

    def test_shipment_copies_parameters(self):
        """Parameters are copied when a stock item is split on shipment."""
        from common.models import Parameter, ParameterTemplate

        template = ParameterTemplate.objects.create(name='Colour')
        unique = ParameterTemplate.objects.create(
            name='Asset ID', unique=ParameterTemplate.UniqueOptions.GLOBAL
        )

        for item, colour in [(self.Sa, 'Red'), (self.Sb, 'Blue')]:
            Parameter.objects.create(
                template=template,
                model_type=StockItem.get_content_type(),
                model_id=item.pk,
                data=colour,
            )
            Parameter.objects.create(
                template=unique,
                model_type=StockItem.get_content_type(),
                model_id=item.pk,
                data=f'ID {colour}',
            )

        self.allocate_stock(True)
        self.shipment.complete_shipment(None)

        for item, colour in [(self.Sa, 'Red'), (self.Sb, 'Blue')]:
            # Each shipped item receives the parameters of the item it was split from
            shipped = StockItem.objects.get(parent=item, sales_order=self.order)
            self.assertEqual(shipped.parameters_map(), {'Colour': colour})

            # Unique parameters do not block the shipment, and remain with the original item
            self.assertEqual(
                item.parameters_map(), {'Colour': colour, 'Asset ID': f'ID {colour}'}
            )

    def test_shipment_copies_test_results(self):
        """Test results are copied when a stock item is split on shipment.

        Regression test: splitting stock in bulk did not copy the test results.
        """
        for item in [self.Sa, self.Sb]:
            item.part.testable = True
            item.part.save()

        self.Sa.add_test_result(test_name='Voltage', result=True, value='12')
        self.Sb.add_test_result(test_name='Voltage', result=False, value='3')

        self.allocate_stock(True)
        self.shipment.complete_shipment(None)

        for item, result, value in [(self.Sa, True, '12'), (self.Sb, False, '3')]:
            shipped = StockItem.objects.get(parent=item, sales_order=self.order)

            # The original item retains its own test results
            for stock_item in [item, shipped]:
                test_result = stock_item.test_results.get()
                self.assertEqual(test_result.result, result)
                self.assertEqual(test_result.value, value)

    def test_complete_order(self):
        """Allocate line items, then ship the order."""
        # Assert some stuff before we run the test
        # Initially there are three stock items
        self.assertEqual(StockItem.objects.count(), 3)

        # Take 25 units from each StockItem
        self.allocate_stock(True)

        self.assertEqual(SalesOrderAllocation.objects.count(), 2)

        # Attempt to ship the order (but shipments are not completed!)
        with self.assertRaises(ValidationError):
            self.order.ship_order(None)

        self.assertIsNone(self.shipment.shipment_date)
        self.assertFalse(self.shipment.is_complete())

        # Require that the shipment is checked before completion
        set_global_setting('SALESORDER_SHIPMENT_REQUIRES_CHECK', True)

        self.assertFalse(self.shipment.is_checked())
        self.assertFalse(self.shipment.check_can_complete(raise_error=False))

        with self.assertRaises(ValidationError) as err:
            self.shipment.complete_shipment(None)

        self.assertIn(
            'Shipment must be checked before it can be completed',
            err.exception.messages,
        )

        # Mark the shipment as checked
        self.shipment.checked_by = get_user_model().objects.first()
        self.shipment.save()
        self.assertTrue(self.shipment.is_checked())

        # Mark the shipments as complete
        self.shipment.complete_shipment(None)
        self.shipment.refresh_from_db()
        self.assertTrue(self.shipment.is_complete())

        # Check that each of the items have now been allocated to the customer
        for allocation in self.shipment.allocations.all():
            item = allocation.item
            self.assertEqual(item.customer, self.order.customer)
            self.assertEqual(item.sales_order, self.order)

        # Now, should be OK to ship
        result = self.order.ship_order(None)

        self.assertTrue(result)

        self.assertEqual(self.order.status, status.SalesOrderStatus.SHIPPED)
        self.assertIsNotNone(self.order.shipment_date)

        # There should now be 5 stock items
        self.assertEqual(StockItem.objects.count(), 5)

        sa = StockItem.objects.get(pk=self.Sa.pk)
        sb = StockItem.objects.get(pk=self.Sb.pk)
        sc = StockItem.objects.get(pk=self.Sc.pk)

        # 25 units subtracted from each of the original non-variant items
        self.assertEqual(sa.quantity, 75)
        self.assertEqual(sb.quantity, 175)
        self.assertEqual(sc.quantity, 100)

        # And 2 items created which are associated with the order
        outputs = StockItem.objects.filter(sales_order=self.order)
        self.assertEqual(outputs.count(), 2)

        for item in outputs.all():
            self.assertEqual(item.quantity, 25)

        self.assertEqual(sa.sales_order, None)
        self.assertEqual(sb.sales_order, None)

        # And the allocations still exist
        self.assertEqual(SalesOrderAllocation.objects.count(), 2)

        self.assertEqual(self.order.status, status.SalesOrderStatus.SHIPPED)

        self.assertTrue(self.order.is_fully_allocated())
        self.assertTrue(self.line.is_fully_allocated())
        self.assertEqual(self.line.fulfilled_quantity(), 50)
        self.assertEqual(self.line.allocated_quantity(), 50)

    def test_complete_order_stale_instance_is_noop(self):
        """A second completion attempt with a stale order instance must be a no-op.

        Regression test: _action_complete() checked 'status' on the caller's
        (potentially stale) instance, so two concurrent completion requests could
        both run the completion side effects (duplicate COMPLETED events and
        duplicate pricing-update scheduling). The status is now re-read (under
        lock) from the database before the check.
        """
        self.allocate_stock(True)
        self.shipment.complete_shipment(None)

        # Ship the order (PENDING -> SHIPPED)
        self.assertTrue(self.order.ship_order(None))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, status.SalesOrderStatus.SHIPPED)

        # Two "concurrent" requests each hold their own instance of the order,
        # both about to transition SHIPPED -> COMPLETE
        order_a = SalesOrder.objects.get(pk=self.order.pk)
        order_b = SalesOrder.objects.get(pk=self.order.pk)

        self.assertTrue(order_a.complete_order(None))

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, status.SalesOrderStatus.COMPLETE)

        # The second (stale) instance still believes the order is SHIPPED -
        # completion must be skipped based on the database state
        self.assertEqual(order_b.status, status.SalesOrderStatus.SHIPPED)

        with self.assertRaises(ValidationError) as err:
            order_b.complete_order(None)

        # complete_order() targets RETURN_VALUE(SHIPPED, COMPLETE), a State proxy with
        # no single fixed value - unlike a plain-target transition (e.g.
        # Build.cancel_build), inventree_transition cannot resolve a friendly "is
        # already Complete" message for it, so it falls back to the generic
        # "invalid transition" message instead. Assert on that message explicitly, so
        # a regression here (e.g. this falling back to some other error entirely) is
        # actually caught rather than passing on any ValidationError whatsoever.
        expected_source = (
            status.SalesOrderStatus.PENDING,
            status.SalesOrderStatus.IN_PROGRESS,
            status.SalesOrderStatus.ON_HOLD,
            status.SalesOrderStatus.SHIPPED,
        )
        self.assertIn(
            f'Invalid transition on Sales Order.status (source value should be'
            f' {list(expected_source)}, is {status.SalesOrderStatus.COMPLETE.value})',
            str(err.exception),
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, status.SalesOrderStatus.COMPLETE)

    def test_reallocate_remainder_after_partial_shipment(self):
        """Release only the unshipped stock for allocation to another order."""
        self.assignRole('sales_order.delete')
        self.assignRole('stock.view')
        stock = StockItem.objects.create(part=self.part, quantity=50)
        pending = SalesOrderShipment.objects.create(
            order=self.order, reference='SO-002'
        )
        shipped = SalesOrderAllocation.objects.create(
            line=self.line, shipment=self.shipment, item=stock, quantity=20
        )
        reserved = SalesOrderAllocation.objects.create(
            line=self.line, shipment=pending, item=stock, quantity=30
        )
        self.order.issue_order()
        self.post(
            reverse('api-so-shipment-ship', kwargs={'pk': self.shipment.pk}),
            {},
            expected_code=200,
        )

        # Shipping splits off 20 units, leaving the remaining 30 reserved.
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, 30)
        self.assertEqual(stock.unallocated_quantity(), 0)

        other_order = SalesOrder.objects.create(
            customer=self.customer, reference='SO-1235'
        )
        other_line = SalesOrderLineItem.objects.create(
            order=other_order, part=self.part, quantity=30
        )
        other_shipment = SalesOrderShipment.objects.create(
            order=other_order, reference='1'
        )
        url = reverse('api-so-allocate', kwargs={'pk': other_order.pk})
        data = {
            'shipment': other_shipment.pk,
            'items': [
                {'line_item': other_line.pk, 'stock_item': stock.pk, 'quantity': 30}
            ],
        }

        # Use the same stock filter as the sales order allocation form.
        stock_url = reverse('api-stock-list')
        filters = {'part': self.part.pk, 'available': True}
        available = self.get(stock_url, filters).data
        self.assertNotIn(stock.pk, [item['pk'] for item in available])

        self.delete(
            reverse('api-so-allocation-list'),
            {'items': [reserved.pk]},
            expected_code=200,
        )
        stock.refresh_from_db()
        self.assertEqual(stock.unallocated_quantity(), 30)
        available = self.get(stock_url, filters).data
        self.assertIn(stock.pk, [item['pk'] for item in available])

        self.post(url, data, format='json', expected_code=201)
        self.assertEqual(other_line.allocations.get(item=stock).quantity, 30)
        self.assertEqual(stock.unallocated_quantity(), 0)

        # Reallocating the remainder must leave the customer's stock intact.
        self.line.refresh_from_db()
        self.assertEqual(self.line.shipped, 20)
        shipped.refresh_from_db()
        self.assertEqual(shipped.item.quantity, 20)
        self.assertEqual(shipped.item.customer, self.customer)
        self.assertEqual(shipped.item.sales_order, self.order)
        self.assertEqual(
            stock_history(
                shipped.item, event_type=StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER
            ).count(),
            1,
        )

    def test_complete_shipment_task_is_idempotent(self):
        """Duplicate execution of the shipment completion task must not double-ship.

        Regression test: two rapid completion requests could enqueue the background
        completion task twice - each execution then completed every allocation again,
        double-counting the 'shipped' quantity and re-assigning stock to the customer.
        """
        self.allocate_stock(True)

        # Complete the shipment (the task runs inline during testing)
        self.shipment.complete_shipment(None)

        self.shipment.refresh_from_db()
        self.line.refresh_from_db()

        self.assertTrue(self.shipment.is_complete())
        self.assertEqual(self.line.shipped, 50)

        # A second completion request is rejected outright
        self.assertFalse(self.shipment.check_can_complete(raise_error=False))

        n_items = StockItem.objects.count()
        n_tracking = stock_history_count()

        # Simulate a duplicated task execution
        # (e.g. a second completion request submitted before the first task ran)
        order.tasks.complete_sales_order_shipment(self.shipment.pk, None, None)

        self.line.refresh_from_db()

        # The 'shipped' quantity must not be double-counted
        self.assertEqual(self.line.shipped, 50)

        # No additional stock items or tracking entries have been created
        self.assertEqual(StockItem.objects.count(), n_items)
        self.assertEqual(stock_history_count(), n_tracking)

    def test_shipment_many_items(self):
        """Test completion of a shipment with many items.

        Here, we create a shipment with a very large number of items assigned,
        and check that the shipment can be completed without error.

        This test is designed to test that the database does not error out,
        even when a large number of items are assigned to a shipment.

        It also checks that:
        - Stock items are split (or fully consumed) correctly
        - The correct stock tracking entries are created for each item
        - The associated ITEM_SPLIT / ITEM_ASSIGNED_TO_CUSTOMER events are queued
        - A low-stock check is queued for the (single) affected part
        - Line 'shipped' quantities and allocation->item references are updated correctly

        Ref: https://github.com/inventree/InvenTree/pull/11500
        """
        customer = Company.objects.create(name='Customer 2', is_customer=True)

        # Create a new SalesOrder
        so = SalesOrder.objects.create(customer=customer, reference='SO-5678')

        shipment = so.shipments.first()

        if not shipment:
            shipment = SalesOrderShipment.objects.create(
                reference='SHIP-MENT', order=so
            )

        # Create a part
        part = Part.objects.create(name='Part 1', salable=True)

        N_ITEMS = 750

        line = SalesOrderLineItem.objects.create(part=part, order=so, quantity=N_ITEMS)

        # Create stock items, and assign to shipment
        # Every 5th item has exactly the allocated quantity (no split required);
        # the rest have excess quantity (requiring a split)
        allocations = []
        stock_items = []

        for idx in range(N_ITEMS):
            stock_items.append(StockItem(part=part, quantity=1 + idx % 5))

        StockItem.objects.bulk_create(stock_items)

        # Re-fetch the created items, as bulk_create() does not guarantee that the
        # pk values of the passed-in objects are populated (e.g. on MySQL)
        stock_items = list(StockItem.objects.filter(part=part))

        # Original quantity of each stock item, keyed by pk (used for verification below)
        original_quantities = {item.pk: item.quantity for item in stock_items}
        split_pks = {pk for pk, qty in original_quantities.items() if qty > 1}
        exact_pks = {pk for pk, qty in original_quantities.items() if qty == 1}
        self.assertEqual(len(split_pks), N_ITEMS * 4 // 5)
        self.assertEqual(len(exact_pks), N_ITEMS // 5)

        # Check expected available quantity
        self.assertEqual(part.total_stock, 2250)

        # Allocate a single quantity from each stock item to the shipment
        for item in StockItem.objects.filter(part=part):
            allocations.append(
                SalesOrderAllocation(
                    line=line, shipment=shipment, item=item, quantity=1
                )
            )

        SalesOrderAllocation.objects.bulk_create(allocations)

        # Validate initial conditions for the SalesOrderShipment
        self.assertEqual(shipment.allocations.count(), N_ITEMS)
        self.assertIsNone(shipment.shipment_date)
        self.assertFalse(shipment.is_complete())
        self.assertTrue(shipment.check_can_complete(raise_error=False))

        # Complete the shipment via the API
        self.assignRole('sales_order.add')

        # Enable plugin events, and queue them (rather than firing synchronously),
        # so we can inspect exactly what was queued once the shipment is completed
        set_global_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        # Start with a fresh slate for the OrmQ queue
        OrmQ.objects.all().delete()

        url = reverse('api-so-shipment-ship', kwargs={'pk': shipment.pk})

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url,
                expected_code=200,
                benchmark=True,
                max_query_time=11,
                max_query_count=150,
            )

        self.assertEqual(response.status_code, 200)

        shipment.refresh_from_db()
        self.assertIsNotNone(shipment.shipment_date)
        self.assertTrue(shipment.is_complete())

        # Part stock quantity should have reduced by 1 for each allocated item
        part.refresh_from_db()
        self.assertEqual(part.total_stock, 2250 - N_ITEMS)

        # The line item should now show the full quantity as 'shipped'
        line.refresh_from_db()
        self.assertEqual(line.shipped, N_ITEMS)

        # Every allocation should now point to a StockItem which has been assigned to the customer
        self.assertEqual(
            shipment.allocations.filter(
                item__sales_order=so, item__customer=customer
            ).count(),
            N_ITEMS,
        )

        queued_tasks = list(OrmQ.objects.all())

        # register_event tasks queued for StockEvents.ITEM_SPLIT, one per split item
        split_event_tasks = [
            task
            for task in queued_tasks
            if task.func() == 'plugin.base.event.events.register_event'
            and task.args() == (StockEvents.ITEM_SPLIT,)
        ]
        self.assertEqual(len(split_event_tasks), len(split_pks))

        # register_event tasks queued for StockEvents.ITEM_ASSIGNED_TO_CUSTOMER, one per item
        customer_event_tasks = [
            task
            for task in queued_tasks
            if task.func() == 'plugin.base.event.events.register_event'
            and task.args() == (StockEvents.ITEM_ASSIGNED_TO_CUSTOMER,)
        ]
        self.assertEqual(len(customer_event_tasks), N_ITEMS)

        # 'notify_low_stock_if_required' should be queued exactly once - there is only
        # a single distinct part involved, despite the large number of stock items
        low_stock_tasks = [
            task
            for task in queued_tasks
            if task.func() == 'part.tasks.notify_low_stock_if_required'
        ]
        self.assertEqual(len(low_stock_tasks), 1)
        self.assertEqual(low_stock_tasks[0].args(), (part.pk,))

        # Exactly one 'split' event should exist per split (on the original item)
        self.assertEqual(
            stock_history_count(event_type=StockHistoryCode.SPLIT_CHILD_ITEM),
            len(split_pks),
        )

        # Exactly one 'shipped' event should exist per allocated item
        # (for split items, this is recorded against the creation of the new item)
        self.assertEqual(
            stock_history_count(
                event_type=StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER
            ),
            N_ITEMS,
        )

        # Check the original (exact-quantity) stock items were consumed directly, with no split
        for pk in exact_pks:
            item = StockItem.objects.get(pk=pk)
            self.assertEqual(item.quantity, 1)
            self.assertEqual(item.sales_order, so)
            self.assertEqual(item.customer, customer)

            self.assertFalse(
                stock_events(
                    item, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
                ).exists()
            )
            self.assertTrue(
                stock_events(
                    item,
                    event_type=StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER,
                    additional_data__deltas__salesorder__pk=so.pk,
                ).exists()
            )

        # Check that the split (excess-quantity) stock items were correctly split
        for pk in split_pks:
            original_item = StockItem.objects.get(pk=pk)
            original_quantity = original_quantities[pk]

            # The original item should retain the remainder, and *not* be shipped
            self.assertEqual(original_item.quantity, original_quantity - 1)
            self.assertIsNone(original_item.sales_order)
            self.assertIsNone(original_item.customer)

        # Spot-check a single split item for the exact linkage between tracking entries
        # (aggregate counts above already confirm this holds for every split item)
        sample_pk = next(iter(split_pks))
        sample_original = StockItem.objects.get(pk=sample_pk)
        sample_new_item = StockItem.objects.get(
            part=part, quantity=1, sales_order=so, parent=sample_original
        )

        self.assertEqual(sample_new_item.quantity, 1)

        # The new item records a single entry - its creation (as a child of the original),
        # with the 'shipped' event
        [created] = stock_history(sample_new_item)
        self.assertEqual(created.changes_dict['parent'], [None, sample_original.pk])
        self.assertEqual(
            created.event_type, StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER
        )
        self.assertEqual(created.additional_data['deltas']['salesorder']['pk'], so.pk)

        # The original item records the split
        self.assertTrue(
            stock_events(
                sample_original, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
            ).exists()
        )
        self.assertTrue(
            any(
                {
                    k: v
                    for k, v in task.kwargs().items()
                    if k not in {'timestamp', 'event_id'}
                }
                == {
                    'id': sample_new_item.pk,
                    'parent': sample_original.pk,
                    'user_id': self.user.pk,
                }
                for task in split_event_tasks
            )
        )

        # The allocation for the split item should now point at the new (split-off) item
        allocation = SalesOrderAllocation.objects.get(
            line=line, shipment=shipment, item=sample_new_item
        )
        self.assertNotEqual(allocation.item_id, sample_pk)

    def test_default_shipment(self):
        """Test sales order default shipment creation."""
        # Default setting value should be False
        self.assertEqual(
            False, InvenTreeSetting.get_setting('SALESORDER_DEFAULT_SHIPMENT')
        )

        # Create an order
        order_1 = SalesOrder.objects.create(
            customer=self.customer, reference='1235', customer_reference='ABC 55556'
        )

        # Order should have no shipments when setting is False
        self.assertEqual(0, order_1.shipment_count)

        # Update setting to True
        InvenTreeSetting.set_setting('SALESORDER_DEFAULT_SHIPMENT', True, None)
        self.assertEqual(
            True, InvenTreeSetting.get_setting('SALESORDER_DEFAULT_SHIPMENT')
        )

        # Create a second order
        order_2 = SalesOrder.objects.create(
            customer=self.customer, reference='1236', customer_reference='ABC 55557'
        )

        # Order should have one shipment
        self.assertEqual(1, order_2.shipment_count)
        self.assertEqual(1, order_2.pending_shipments().count())

        # Shipment should have default reference of '1'
        self.assertEqual('1', order_2.pending_shipments()[0].reference)

    def test_shipment_delivery(self):
        """Test the shipment delivery settings."""
        # Shipment delivery date should be empty before setting date
        self.assertIsNone(self.shipment.delivery_date)
        self.assertFalse(self.shipment.is_delivered())

    def test_shipment_address(self):
        """Unit tests for SalesOrderShipment address field."""
        shipment = SalesOrderShipment.objects.first()
        assert shipment is not None
        self.assertIsNotNone(shipment)

        # Set an address for the order
        address_1 = Address.objects.create(
            company=shipment.order.customer, title='Order Address', line1='123 Test St'
        )

        # Save the address against the order
        shipment.order.address = address_1
        assert shipment is not None
        shipment.order.clean()
        shipment.order.save()

        # By default, no address set
        self.assertIsNone(shipment.shipment_address)

        # But, the 'address' accessor defaults to the order address
        self.assertIsNotNone(shipment.address)
        self.assertEqual(shipment.address, shipment.order.address)

        # Set a custom address for the shipment
        address_2 = Address.objects.create(
            company=shipment.order.customer,
            title='Shipment Address',
            line1='456 Another St',
        )

        shipment.shipment_address = address_2
        assert shipment is not None
        shipment.clean()
        shipment.save()

        self.assertEqual(shipment.address, shipment.shipment_address)
        self.assertNotEqual(shipment.address, shipment.order.address)

        # Check that the shipment_address validation works
        other_company = Company.objects.exclude(pk=shipment.order.customer.pk).first()
        self.assertIsNotNone(other_company)

        address_2.company = other_company
        address_2.save()
        shipment.refresh_from_db()

        # This should error out (address company does not match customer)
        with self.assertRaises(ValidationError) as err:
            shipment.clean()

        self.assertIn(
            'Shipment address must match the customer', err.exception.messages
        )

    def test_shipment_contact(self):
        """Unit tests for SalesOrderShipment contact field."""
        shipment = SalesOrderShipment.objects.first()
        assert shipment is not None
        self.assertIsNotNone(shipment)
        self.assertIsNone(shipment.contact)

        contact = Contact.objects.create(
            company=shipment.order.customer, name='Shipment Contact'
        )

        shipment.contact = contact
        assert shipment is not None
        shipment.clean()
        shipment.save()

        shipment.refresh_from_db()
        self.assertEqual(shipment.contact, contact)

        # Contact must belong to the order customer
        other_company = Company.objects.exclude(pk=shipment.order.customer.pk).first()
        self.assertIsNotNone(other_company)

        shipment.contact = Contact.objects.create(
            company=other_company, name='Other Contact'
        )
        assert shipment is not None

        with self.assertRaises(ValidationError) as err:
            shipment.clean()

        self.assertIn('Contact does not match the customer', err.exception.messages)

    def test_overdue_notification(self):
        """Test overdue sales order notification."""
        self.ensurePluginsLoaded()

        user = get_user_model().objects.get(pk=3)

        addUserPermission(user, 'order', 'salesorder', 'view')
        user.is_active = True
        user.save()

        self.order.created_by = user
        self.order.responsible = Owner.create(obj=Group.objects.get(pk=2))
        self.order.target_date = datetime.now().date() - timedelta(days=1)
        self.order.save()

        # Check for overdue sales orders
        order.tasks.check_overdue_sales_orders()

        messages = NotificationMessage.objects.filter(
            category='order.overdue_sales_order'
        )

        self.assertEqual(len(messages), 1)

    def test_new_so_notification(self):
        """Test that a notification is sent when a new SalesOrder is issued.

        - The responsible user should receive a notification
        - The creating user should *not* receive a notification
        """
        so = SalesOrder.objects.create(
            customer=self.customer,
            reference='1234567',
            created_by=get_user_model().objects.get(pk=3),
            responsible=Owner.create(obj=Group.objects.get(pk=3)),
        )

        so.issue_order()

        messages = NotificationMessage.objects.filter(category='order.new_salesorder')

        # A notification should have been generated for user 4 (who is a member of group 3)
        self.assertTrue(messages.filter(user__pk=4).exists())

        # However *no* notification should have been generated for the creating user
        self.assertFalse(messages.filter(user__pk=3).exists())

    def test_metadata(self):
        """Unit tests for the metadata field."""
        for model in [
            SalesOrder,
            SalesOrderLineItem,
            SalesOrderExtraLine,
            SalesOrderShipment,
        ]:
            p = model.objects.first()
            assert p is not None

            self.assertIsNone(p.get_metadata('test'))
            self.assertEqual(p.get_metadata('test', backup_value=123), 123)

            # Test update via the set_metadata() method
            p.set_metadata('test', 3)
            self.assertEqual(p.get_metadata('test'), 3)

            for k in ['apple', 'banana', 'carrot', 'carrot', 'banana']:
                p.set_metadata(k, k)

            self.assertEqual(len(p.metadata.keys()), 4)

    def test_virtual_parts(self):
        """Test shipment of virtual parts against an order."""
        vp = Part.objects.create(
            name='Virtual Part',
            salable=True,
            virtual=True,
            description='A virtual part that I sell',
        )

        so = SalesOrder.objects.create(
            customer=self.customer,
            reference='SO-VIRTUAL-1',
            customer_reference='VIRT-001',
        )

        for qty in [5, 10, 15]:
            SalesOrderLineItem.objects.create(order=so, part=vp, quantity=qty)

        # Delete pending shipments (if any)
        so.shipments.all().delete()

        for line in so.lines.all():
            self.assertEqual(line.part.virtual, True)
            self.assertEqual(line.shipped, 0)
            self.assertGreater(line.quantity, 0)
            self.assertTrue(line.is_fully_allocated())
            self.assertTrue(line.is_completed())

        # Complete the order
        so.ship_order(None)

        so.refresh_from_db()
        self.assertEqual(so.status, status.SalesOrderStatus.SHIPPED)

        so.complete_order(None)
        so.refresh_from_db()
        self.assertEqual(so.status, status.SalesOrderStatus.COMPLETE)

        # Ensure that virtual line item quantity values have been updated
        for line in so.lines.all():
            self.assertEqual(line.shipped, line.quantity)

    def test_complete_shipment_with_reduced_allocated_stock(self):
        """Shipment must not count more stock than actually exists."""
        stock_item = StockItem.objects.create(part=self.part, quantity=10)

        SalesOrderAllocation.objects.create(
            line=self.line, shipment=self.shipment, item=stock_item, quantity=10
        )

        # Simulate stock being reduced while the allocation remains unchanged
        StockItem.objects.filter(pk=stock_item.pk).update(quantity=2)

        self.shipment.complete_allocations(
            self.shipment.allocations.all(), user=self.user
        )

        self.line.refresh_from_db()
        self.assertEqual(self.line.shipped, 2)

    def test_complete_shipment_with_zero_allocated_stock(self):
        """Shipment must skip allocations when no stock remains."""
        stock_item = StockItem.objects.create(part=self.part, quantity=10)

        SalesOrderAllocation.objects.create(
            line=self.line, shipment=self.shipment, item=stock_item, quantity=10
        )

        # Simulate stock being reduced to zero while the allocation remains
        StockItem.objects.filter(pk=stock_item.pk).update(quantity=0)

        self.shipment.complete_allocations(
            self.shipment.allocations.all(), user=self.user
        )

        self.line.refresh_from_db()
        self.assertEqual(self.line.shipped, 0)


class SalesOrderAutoAllocateTest(InvenTreeTestCase):
    """Tests for SalesOrder.auto_allocate_stock()."""

    fixtures = ['company', 'users']

    @classmethod
    def setUpTestData(cls):
        """Create a basic order, line items, and stock items for each test."""
        cls.customer = Company.objects.create(
            name='Auto Alloc Co', description='', is_customer=True
        )
        cls.part = Part.objects.create(
            name='Widget', salable=True, description='A salable widget'
        )
        cls.virtual_part = Part.objects.create(
            name='Virtual Widget',
            salable=True,
            virtual=True,
            description='A virtual part',
        )

        cls.loc_a = StockLocation.objects.create(name='Shelf A')
        cls.loc_b = StockLocation.objects.create(name='Shelf B', parent=cls.loc_a)

    def _make_order(self, qty=50):
        order = SalesOrder.objects.create(customer=self.customer)
        line = SalesOrderLineItem.objects.create(
            order=order, part=self.part, quantity=qty
        )
        shipment = SalesOrderShipment.objects.create(order=order)
        return order, line, shipment

    def test_allocates_single_item(self):
        """A single stock item that covers the full quantity is fully allocated."""
        order, line, _ = self._make_order(qty=30)
        stock = StockItem.objects.create(part=self.part, quantity=100)

        order.auto_allocate_stock()

        self.assertEqual(SalesOrderAllocation.objects.filter(line=line).count(), 1)
        alloc = SalesOrderAllocation.objects.get(line=line)
        self.assertEqual(alloc.item, stock)
        self.assertEqual(alloc.quantity, 30)
        self.assertTrue(line.is_fully_allocated())

    def test_interchangeable_consumes_multiple_items(self):
        """With interchangeable=True (default), multiple stock items are consumed."""
        order, line, _ = self._make_order(qty=50)
        StockItem.objects.create(part=self.part, quantity=20)
        StockItem.objects.create(part=self.part, quantity=40)

        order.auto_allocate_stock(interchangeable=True)

        total = SalesOrderAllocation.objects.filter(line=line).aggregate(
            t=Sum('quantity')
        )['t']
        self.assertEqual(total, 50)
        self.assertTrue(line.is_fully_allocated())

    def test_not_interchangeable_skips_split_stock(self):
        """With interchangeable=False, allocation is skipped when stock is split."""
        order, line, _ = self._make_order(qty=50)
        StockItem.objects.create(part=self.part, quantity=20)
        StockItem.objects.create(part=self.part, quantity=20)

        order.auto_allocate_stock(interchangeable=False)

        self.assertEqual(SalesOrderAllocation.objects.filter(line=line).count(), 0)
        self.assertFalse(line.is_fully_allocated())

    def test_not_interchangeable_uses_single_sufficient_item(self):
        """With interchangeable=False, a single item that covers the full qty is used."""
        order, line, _ = self._make_order(qty=30)
        StockItem.objects.create(part=self.part, quantity=10)
        StockItem.objects.create(part=self.part, quantity=50)

        order.auto_allocate_stock(interchangeable=False)

        self.assertEqual(SalesOrderAllocation.objects.filter(line=line).count(), 1)
        alloc = SalesOrderAllocation.objects.get(line=line)
        self.assertEqual(alloc.quantity, 30)

    def test_location_filter(self):
        """Only stock within the specified location tree is considered."""
        order, line, _ = self._make_order(qty=10)
        StockItem.objects.create(part=self.part, quantity=100, location=self.loc_a)
        StockItem.objects.create(part=self.part, quantity=100)  # no location

        order.auto_allocate_stock(location=self.loc_a)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(allocs.exists())
        for alloc in allocs:
            self.assertEqual(alloc.item.location, self.loc_a)

    def test_exclude_location_filter(self):
        """Stock within the excluded location tree is not used."""
        order, line, _ = self._make_order(qty=10)
        excluded = StockItem.objects.create(
            part=self.part, quantity=100, location=self.loc_a
        )
        included = StockItem.objects.create(part=self.part, quantity=100)

        order.auto_allocate_stock(exclude_location=self.loc_a)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(allocs.exists())
        allocated_items = [a.item for a in allocs]
        self.assertNotIn(excluded, allocated_items)
        self.assertIn(included, allocated_items)

    def test_skips_fully_allocated_lines(self):
        """Lines that are already fully allocated are not touched."""
        order, line, shipment = self._make_order(qty=10)
        existing = StockItem.objects.create(part=self.part, quantity=100)
        SalesOrderAllocation.objects.create(
            line=line, item=existing, quantity=10, shipment=shipment
        )
        self.assertTrue(line.is_fully_allocated())

        order.auto_allocate_stock()

        self.assertEqual(SalesOrderAllocation.objects.filter(line=line).count(), 1)

    def test_skips_virtual_parts(self):
        """Line items for virtual parts are skipped (virtual parts cannot hold stock)."""
        order = SalesOrder.objects.create(customer=self.customer)
        virtual_line = SalesOrderLineItem.objects.create(
            order=order, part=self.virtual_part, quantity=5
        )

        order.auto_allocate_stock()

        self.assertEqual(
            SalesOrderAllocation.objects.filter(line=virtual_line).count(), 0
        )
        # Virtual parts are considered fully allocated without any stock
        self.assertTrue(virtual_line.is_fully_allocated())

    def test_allocates_serialized_stock(self):
        """Serialized stock items are included in auto-allocation."""
        order, line, _ = self._make_order(qty=1)
        serialized = StockItem.objects.create(
            part=self.part, quantity=1, serial='SN001'
        )

        order.auto_allocate_stock()

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.item, serialized)
        self.assertTrue(line.is_fully_allocated())

    def test_shipment_assigned(self):
        """Allocations are assigned to the provided shipment."""
        order, line, shipment = self._make_order(qty=10)
        StockItem.objects.create(part=self.part, quantity=50)

        order.auto_allocate_stock(shipment=shipment)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(allocs.exists())
        for alloc in allocs:
            self.assertEqual(alloc.shipment, shipment)

    def test_sort_quantity_asc(self):
        """quantity_asc sort consumes smallest lots first."""
        order, line, _ = self._make_order(qty=15)
        small = StockItem.objects.create(part=self.part, quantity=5)
        StockItem.objects.create(part=self.part, quantity=100)

        order.auto_allocate_stock(stock_sort_by='quantity', interchangeable=True)

        allocs = SalesOrderAllocation.objects.filter(line=line).order_by('quantity')
        self.assertTrue(allocs.exists())
        # Small lot should be fully consumed
        self.assertTrue(any(a.item == small and a.quantity == 5 for a in allocs))

    def test_sort_quantity_desc(self):
        """quantity_desc sort consumes largest lots first."""
        order, line, _ = self._make_order(qty=15)
        StockItem.objects.create(part=self.part, quantity=5)
        large = StockItem.objects.create(part=self.part, quantity=100)

        order.auto_allocate_stock(stock_sort_by='-quantity', interchangeable=True)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertTrue(allocs.exists())
        # Large lot should be the first consumed (fully covers 15)
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.item, large)

    def test_task_resolves_pk_params(self):
        """auto_allocate_sales_order task resolves location/shipment pks to instances."""
        from order.tasks import auto_allocate_sales_order

        order, line, shipment = self._make_order(qty=10)
        StockItem.objects.create(part=self.part, quantity=50, location=self.loc_a)

        auto_allocate_sales_order(
            order.pk, location_id=self.loc_a.pk, shipment_id=shipment.pk
        )

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(allocs.exists())
        for alloc in allocs:
            self.assertEqual(alloc.shipment, shipment)
            self.assertEqual(alloc.item.location, self.loc_a)

    def test_task_exclude_location_pk(self):
        """auto_allocate_sales_order respects exclude_location_id parameter."""
        from order.tasks import auto_allocate_sales_order

        order, line, _ = self._make_order(qty=10)
        excluded = StockItem.objects.create(
            part=self.part, quantity=50, location=self.loc_a
        )
        included = StockItem.objects.create(part=self.part, quantity=50)

        auto_allocate_sales_order(order.pk, exclude_location_id=self.loc_a.pk)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(allocs.exists())
        allocated_items = [a.item for a in allocs]
        self.assertNotIn(excluded, allocated_items)
        self.assertIn(included, allocated_items)


@skipUnlessDBFeature('has_select_for_update')
class SalesOrderAllocateStockConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for sales order stock allocation.

    Uses two real threads (each with its own database connection) to reproduce
    the reported race: two concurrent allocation requests, against two
    different SalesOrder line items but the *same* StockItem, could each read
    the item's unallocated quantity before either had committed, and both
    create a SalesOrderAllocation for the full quantity - over-allocating the
    StockItem. There was no order-level lock serializing these requests
    against each other, since they target different orders.

    SalesOrderShipmentAllocationSerializer.save() now locks the referenced
    StockItem (select_for_update, via StockItem.lock_quantity()) before
    validating and creating each allocation, so only one of two concurrent
    full-quantity allocation requests against a shared StockItem may succeed.
    """

    fixtures = ['users']

    def setUp(self):
        """Create two SalesOrders which both request the same shared StockItem."""
        super().setUp()

        self.user = get_user_model().objects.get(pk=1)

        self.customer = Company.objects.create(
            name='Concurrency customer',
            description='Customer for allocation concurrency test',
            is_customer=True,
        )

        self.part = Part.objects.create(
            name='Concurrency salable part',
            description='Part for allocation concurrency test',
            salable=True,
        )

        self.order_a = SalesOrder.objects.create(
            customer=self.customer, reference='SO-CONC-A'
        )
        self.order_b = SalesOrder.objects.create(
            customer=self.customer, reference='SO-CONC-B'
        )

        self.line_a = SalesOrderLineItem.objects.create(
            quantity=5, order=self.order_a, part=self.part
        )
        self.line_b = SalesOrderLineItem.objects.create(
            quantity=5, order=self.order_b, part=self.part
        )

        # Only enough stock for *one* of the two full-quantity allocations below
        self.stock_item = StockItem.objects.create(part=self.part, quantity=5)

    def test_concurrent_allocation_does_not_over_allocate(self):
        """Two concurrent full-quantity allocation requests must not both succeed."""
        start_barrier = threading.Barrier(2, timeout=5)
        errors = []
        results = []

        # Wrap StockItem.lock_quantity() so both threads reach the (real,
        # database-level) row lock at the same time - one wins the lock and
        # proceeds, the other blocks until the winner's transaction completes.
        original_lock_quantity = StockItem.lock_quantity

        def synced_lock_quantity(self_item):
            start_barrier.wait(timeout=5)
            return original_lock_quantity(self_item)

        def allocate(line_item):
            try:
                serializer = SalesOrderShipmentAllocationSerializer(
                    data={
                        'items': [
                            {
                                'line_item': line_item.pk,
                                'stock_item': self.stock_item.pk,
                                'quantity': 5,
                            }
                        ]
                    },
                    context={'order': line_item.order},
                )
                serializer.is_valid(raise_exception=True)
                serializer.save()
                results.append('ok')
            except (ValidationError, DRFValidationError):
                results.append('rejected')
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                errors.append(exc)
            finally:
                connection.close()

        thread_a = threading.Thread(target=allocate, args=(self.line_a,))
        thread_b = threading.Thread(target=allocate, args=(self.line_b,))

        with mock.patch.object(StockItem, 'lock_quantity', synced_lock_quantity):
            thread_a.start()
            thread_b.start()

            thread_a.join(timeout=5)
            thread_b.join(timeout=5)

        self.assertFalse(thread_a.is_alive())
        self.assertFalse(thread_b.is_alive())
        self.assertEqual(errors, [])

        # Exactly one request must have been rejected as over-allocating
        self.assertEqual(sorted(results), ['ok', 'rejected'])

        total_allocated = (
            SalesOrderAllocation.objects.filter(item=self.stock_item).aggregate(
                q=Sum('quantity')
            )['q']
            or 0
        )

        self.assertEqual(total_allocated, 5)
        self.assertLessEqual(total_allocated, self.stock_item.quantity)


@skipUnlessDBFeature('has_select_for_update')
class SalesOrderAutoAllocateConcurrencyTest(TransactionTestCase):
    """Regression tests for over-allocation via SalesOrder.auto_allocate_stock().

    Auto-allocation read stock availability from unlocked snapshots, and wrote
    allocations via bulk_create(). Concurrent runs against *different* orders
    (which lock disjoint SalesOrder rows) could each claim the same stock,
    over-allocating a shared StockItem. Candidate stock items are now locked
    (StockItem.lock_for_allocation) before their availability is read.
    """

    fixtures = ['users']

    def setUp(self):
        """Create two SalesOrders which both request the same shared StockItem."""
        super().setUp()

        self.customer = Company.objects.create(
            name='Auto-allocate customer',
            description='Customer for auto-allocation concurrency test',
            is_customer=True,
        )

        self.part = Part.objects.create(
            name='Auto-allocate salable part',
            description='Part for auto-allocation concurrency test',
            salable=True,
        )

        self.order_a = SalesOrder.objects.create(
            customer=self.customer, reference='SO-AUTO-A'
        )
        self.order_b = SalesOrder.objects.create(
            customer=self.customer, reference='SO-AUTO-B'
        )

        self.line_a = SalesOrderLineItem.objects.create(
            quantity=5, order=self.order_a, part=self.part
        )
        self.line_b = SalesOrderLineItem.objects.create(
            quantity=5, order=self.order_b, part=self.part
        )

        # Only enough stock for *one* of the two orders
        self.stock_item = StockItem.objects.create(part=self.part, quantity=5)

        # Resolve (and thereby create) any settings read during allocation up front,
        # so that the threads below do not contend on inserting the same setting row
        StockItem.allowed_expiry_filter('STOCK_ALLOW_EXPIRED_SALE')

    def total_allocated(self):
        """Return the total quantity allocated against the shared StockItem."""
        return (
            SalesOrderAllocation.objects.filter(item=self.stock_item).aggregate(
                q=Sum('quantity')
            )['q']
            or 0
        )

    def test_concurrent_auto_allocate_does_not_over_allocate(self):
        """Concurrent auto-allocation against two orders must not over-allocate stock."""
        barrier = threading.Barrier(2, timeout=5)
        errors = []

        # Hold both threads at the plugin hook (after candidate stock has been
        # queried, before availability is resolved) until both have reached it,
        # so that their transactions genuinely overlap.
        def synced_apply_allocate_mixin(method, line_item, stock_items, **kwargs):
            barrier.wait()
            return stock_items

        def auto_allocate(sales_order):
            try:
                SalesOrder.objects.get(pk=sales_order.pk).auto_allocate_stock()
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                errors.append(exc)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=auto_allocate, args=(so,))
            for so in (self.order_a, self.order_b)
        ]

        with mock.patch(
            'order.models.apply_allocate_mixin', synced_apply_allocate_mixin
        ):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        for thread in threads:
            self.assertFalse(thread.is_alive())

        self.assertEqual(errors, [])

        # Exactly one order receives the stock
        self.assertEqual(self.total_allocated(), 5)

        allocated_orders = {
            alloc.line.order.pk
            for alloc in SalesOrderAllocation.objects.filter(item=self.stock_item)
        }
        self.assertEqual(len(allocated_orders), 1)

    def test_auto_allocate_shared_stock_across_lines(self):
        """Lines in a single run which share a stock item must not both claim it."""
        SalesOrderLineItem.objects.create(
            quantity=5, order=self.order_a, part=self.part
        )

        self.order_a.auto_allocate_stock()

        self.assertEqual(self.total_allocated(), 5)
        self.assertFalse(self.order_a.is_overallocated())

    def test_auto_allocate_repeated(self):
        """Repeated auto-allocation against the same order must not over-allocate it."""
        self.stock_item.quantity = 20
        self.stock_item.save()

        self.order_a.auto_allocate_stock()
        self.order_a.auto_allocate_stock()

        self.assertEqual(self.line_a.allocated_quantity(), 5)
        self.assertFalse(self.order_a.is_overallocated())


@skipUnlessDBFeature('has_select_for_update')
class SalesOrderShipmentCompleteConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for completing sales order shipments.

    Uses two real threads (each with its own database connection) to reproduce
    the race: two shipments which ship stock against the *same* line item (and
    from the same StockItem) are completed at the same time. Each task locked
    only its own shipment row, read the line 'shipped' quantity (and the stock
    item quantity) from an unlocked query, adjusted them in memory, and wrote
    the absolute values back - so one of the two updates was silently lost.

    SalesOrderShipment.complete_allocations() now locks the SalesOrderLineItem
    and StockItem rows, and re-reads their quantities, before adjusting them.
    """

    fixtures = ['users']

    def setUp(self):
        """Create a sales order with two shipments against the same line item."""
        super().setUp()

        self.user = get_user_model().objects.get(pk=1)

        customer = Company.objects.create(
            name='Shipment concurrency customer',
            description='Customer for shipment concurrency test',
            is_customer=True,
        )

        part = Part.objects.create(
            name='Shipment concurrency part',
            description='Part for shipment concurrency test',
            salable=True,
        )

        self.order = SalesOrder.objects.create(customer=customer, reference='SO-9992')

        self.line = SalesOrderLineItem.objects.create(
            quantity=6, order=self.order, part=part
        )

        self.stock_item = StockItem.objects.create(part=part, quantity=10)

        self.shipments = [
            SalesOrderShipment.objects.create(order=self.order, reference=ref)
            for ref in ['A', 'B']
        ]

        for shipment in self.shipments:
            SalesOrderAllocation.objects.create(
                line=self.line, item=self.stock_item, shipment=shipment, quantity=3
            )

    def test_concurrent_shipment_completion(self):
        """Two shipments against the same line item, completed concurrently, are both counted."""
        import order.models

        errors = []

        # Hold each task after it has read (and adjusted) the quantities, but
        # before it writes them, until the other task has reached the same point.
        # Once the rows are locked correctly, the second task cannot get this far
        # until the first has committed - so the barrier simply times out.
        barrier = threading.Barrier(2, timeout=2)

        original = order.models.bulk_create_and_fetch

        def synced_bulk_create_and_fetch(*args, **kwargs):
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass

            return original(*args, **kwargs)

        def complete(shipment):
            try:
                order.tasks.complete_sales_order_shipment(
                    shipment.pk, self.user.pk, None
                )
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                errors.append(exc)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=complete, args=(shipment,))
            for shipment in self.shipments
        ]

        with mock.patch.object(
            order.models, 'bulk_create_and_fetch', synced_bulk_create_and_fetch
        ):
            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=15)

        for thread in threads:
            self.assertFalse(thread.is_alive())

        self.assertEqual(errors, [])

        for shipment in self.shipments:
            shipment.refresh_from_db()
            self.assertTrue(shipment.is_complete())

        # Both shipments are counted against the line item
        self.line.refresh_from_db()
        self.assertEqual(self.line.shipped, 6)

        # Both quantities have been taken from the stock item
        self.stock_item.refresh_from_db()
        self.assertEqual(self.stock_item.quantity, 4)

        shipped_items = StockItem.objects.filter(
            parent=self.stock_item, sales_order=self.order
        )

        self.assertEqual(shipped_items.count(), 2)
        self.assertEqual(sum(item.quantity for item in shipped_items), 6)
