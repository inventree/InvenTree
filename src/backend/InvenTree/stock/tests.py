"""Tests for stock app."""

import datetime
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import connection, transaction
from django.db.models import Sum
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from django_q.models import OrmQ
from djmoney.money import Money
from rest_framework.test import APIClient

import InvenTree.helpers
from audit.helpers import write_batched
from audit.models import AuditLogEntry
from build.models import Build
from common.models import InvenTreeSetting, Parameter, ParameterTemplate, ProjectCode
from common.settings import set_global_setting
from company.models import Company
from InvenTree.unit_test import (
    AdminTestCase,
    InvenTreeTestCase,
    stock_events,
    stock_history,
)
from order.models import SalesOrder
from part.models import BomItem, Part, PartTestTemplate
from plugin.base.event.events import batch_events
from stock.events import StockEvents
from stock.generators import generate_batch_code
from stock.status_codes import StockHistoryCode, StockStatus

from .models import StockItem, StockItemTestResult, StockLocation, StockLocationType


class StockTestBase(InvenTreeTestCase):
    """Base class for running Stock tests."""

    fixtures = [
        'category',
        'part',
        'test_templates',
        'location',
        'stock',
        'stock_tests',
    ]

    @classmethod
    def setUpTestData(cls):
        """Setup for all tests."""
        super().setUpTestData()

        # Extract some shortcuts from the fixtures
        cls.home = StockLocation.objects.get(name='Home')
        cls.bathroom = StockLocation.objects.get(name='Bathroom')
        cls.diningroom = StockLocation.objects.get(name='Dining Room')

        cls.office = StockLocation.objects.get(name='Office')
        cls.drawer1 = StockLocation.objects.get(name='Drawer_1')
        cls.drawer2 = StockLocation.objects.get(name='Drawer_2')
        cls.drawer3 = StockLocation.objects.get(name='Drawer_3')


class StockTest(StockTestBase):
    """Tests to ensure that the stock location tree functions correctly."""

    def test_link(self):
        """Test the link URL field validation."""
        item = StockItem.objects.get(pk=1)

        # Check that invalid URLs fail
        for bad_url in ['test.com', 'httpx://abc.xyz', 'https:google.com']:
            with self.assertRaises(ValidationError):
                item.link = bad_url
                item.save()
                item.full_clean()

        # Check that valid URLs pass - and check custom schemes
        for good_url in [
            'https://test.com',
            'https://digikey.com/datasheets?file=1010101010101.bin',
            'ftp://download.com:8080/file.aspx',
        ]:
            item.link = good_url
            item.save()
            item.full_clean()

        # A long URL should fail
        long_url = 'https://website.co.uk?query=' + 'a' * 1973

        with self.assertRaises(ValidationError):
            item.link = long_url
            item.full_clean()

        # Shorten by a single character, will pass
        long_url = long_url[:-1]

        item.link = long_url
        item.save()

    @override_settings(EXTRA_URL_SCHEMES=['ssh'])
    def test_exteneded_schema(self):
        """Test that extended URL schemes are allowed."""
        item = StockItem.objects.get(pk=1)
        item.link = 'ssh://user:pwd@deb.org:223'
        item.save()
        item.full_clean()

    def test_serial_numbers(self):
        """Test serial number uniqueness."""
        # Ensure that 'global uniqueness' setting is enabled
        InvenTreeSetting.set_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', True, self.user)

        part_a = Part.objects.create(
            name='A', description='A part with a description', trackable=True
        )
        part_b = Part.objects.create(
            name='B', description='B part with a description', trackable=True
        )

        # Create a StockItem for part_a
        StockItem.objects.create(part=part_a, quantity=1, serial='ABCDE')

        # Create a StockItem for part_a (but, will error due to identical serial)
        with self.assertRaises(ValidationError):
            StockItem.objects.create(part=part_b, quantity=1, serial='ABCDE')

        # Now, allow serial numbers to be duplicated between different parts
        InvenTreeSetting.set_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', False, self.user)

        StockItem.objects.create(part=part_b, quantity=1, serial='ABCDE')

    def test_expiry(self):
        """Test expiry date functionality for StockItem model."""
        today = datetime.datetime.now().date()

        item = StockItem.objects.create(
            location=self.office, part=Part.objects.get(pk=1), quantity=10
        )

        # Without an expiry_date set, item should not be "expired"
        self.assertFalse(item.is_expired())

        # Set the expiry date to today
        item.expiry_date = today
        item.save()

        self.assertFalse(item.is_expired())

        # Set the expiry date in the future
        item.expiry_date = today + datetime.timedelta(days=5)
        item.save()

        self.assertFalse(item.is_expired())

        # Set the expiry date in the past
        item.expiry_date = today - datetime.timedelta(days=5)
        item.save()

        self.assertTrue(item.is_expired())

    def test_is_building(self):
        """Test that the is_building flag does not count towards stock."""
        part = Part.objects.get(pk=1)

        # Record the total stock count
        n = part.total_stock

        StockItem.objects.create(part=part, quantity=5)

        # And there should be *no* items being build
        self.assertEqual(part.quantity_being_built, 0)

        build = Build.objects.create(
            reference='BO-4444', part=part, title='A test build', quantity=1
        )

        # Add some stock items which are "building"
        for _ in range(10):
            StockItem.objects.create(
                part=part, build=build, quantity=10, is_building=True
            )

        # The "is_building" quantity should not be counted here
        self.assertEqual(part.total_stock, n + 5)

        self.assertEqual(part.quantity_being_built, 1)

    def test_loc_count(self):
        """Test count function."""
        self.assertEqual(StockLocation.objects.count(), 7)

    def test_url(self):
        """Test get_absolute_url function."""
        it = StockItem.objects.get(pk=2)
        self.assertEqual(it.get_absolute_url(), '/web/stock/item/2')
        self.assertEqual(self.home.get_absolute_url(), '/web/stock/location/1')

    def test_strings(self):
        """Test str function."""
        it = StockItem.objects.get(pk=1)
        self.assertEqual(str(it), '4000 x M2x4 LPHS @ Dining Room')

    def test_parent_locations(self):
        """Test parent."""
        # Ensure pathstring gets updated
        self.drawer3.save()

        self.assertEqual(self.office.parent, None)
        self.assertEqual(self.drawer1.parent, self.office)
        self.assertEqual(self.drawer2.parent, self.office)
        self.assertEqual(self.drawer3.parent, self.office)

        self.assertEqual(self.drawer3.pathstring, 'Office/Drawer_3')

        # Move one of the drawers
        self.drawer3.parent = self.home
        self.drawer3.save()

        self.assertNotEqual(self.drawer3.parent, self.office)

        self.assertEqual(self.drawer3.pathstring, 'Home/Drawer_3')

    def test_children(self):
        """Test has_children."""
        self.assertTrue(self.office.has_children)

        self.assertFalse(self.drawer2.has_children)

        children = [item.pk for item in self.office.getUniqueChildren()]

        self.assertIn(self.drawer1.id, children)
        self.assertIn(self.drawer2.id, children)

        self.assertNotIn(self.bathroom.id, children)

    def test_items(self):
        """Test has_items."""
        # Drawer 3 should have three stock items
        self.assertEqual(self.drawer3.stock_items.count(), 18)
        self.assertEqual(self.drawer3.item_count, 18)

    def test_stock_count(self):
        """Test stock count."""
        part = Part.objects.get(pk=1)
        entries = part.stock_entries()

        self.assertEqual(entries.count(), 2)

        # There should be 9000 screws in stock
        self.assertEqual(part.total_stock, 9000)

        # There should be 16 widgets "in stock"
        self.assertEqual(
            StockItem.objects.filter(part=25).aggregate(Sum('quantity'))[
                'quantity__sum'
            ],
            16,
        )

    def test_delete_location(self):
        """Test deleting stock."""
        # How many stock items are there?
        n_stock = StockItem.objects.count()

        # What parts are in drawer 3?
        stock_ids = [
            part.id for part in StockItem.objects.filter(location=self.drawer3.id)
        ]

        # Delete location - parts should move to parent location
        self.drawer3.delete()

        # There should still be the same number of parts
        self.assertEqual(StockItem.objects.count(), n_stock)

        # stock should have moved
        for s_id in stock_ids:
            s_item = StockItem.objects.get(id=s_id)
            self.assertEqual(s_item.location, self.office)

    def test_move(self):
        """Test stock movement functions."""
        # Move 4,000 screws to the bathroom
        it = StockItem.objects.get(pk=1)
        self.assertNotEqual(it.location, self.bathroom)
        self.assertTrue(it.move(self.bathroom, 'Moved to the bathroom', None))
        self.assertEqual(it.location, self.bathroom)

        # There now should be 2 lots of screws in the bathroom
        self.assertEqual(
            StockItem.objects.filter(part=1, location=self.bathroom).count(), 2
        )

        # Check that a tracking item was added
        track = stock_events(it).last()
        assert track

        self.assertEqual(track.event_type, StockHistoryCode.STOCK_MOVE)
        self.assertEqual(track.notes, 'Moved to the bathroom')

    def test_self_move(self):
        """Test moving stock to its current location."""
        it = StockItem.objects.get(pk=1)

        n = stock_events(it).count()
        self.assertTrue(it.move(it.location, 'Moved to same place', None))

        # A STOCK_UPDATE event is recorded
        self.assertEqual(stock_events(it).count(), n + 1)
        self.assertEqual(
            stock_events(it).last().event_type, StockHistoryCode.STOCK_UPDATE
        )

    def test_partial_move(self):
        """Test partial stock moving."""
        w1 = StockItem.objects.get(pk=100)

        # A batch code is required to split partial stock!
        w1.batch = 'BW1'
        w1.save()

        # Move 6 of the units
        self.assertTrue(w1.move(self.diningroom, 'Moved', None, quantity=6))

        # There should be 4 remaining
        self.assertEqual(w1.quantity, 4)

        # There should also be a new object still in drawer3
        self.assertEqual(StockItem.objects.filter(part=25).count(), 5)
        widget = StockItem.objects.get(location=self.drawer3.id, part=25, quantity=4)

        # Try to move negative units
        self.assertFalse(widget.move(self.bathroom, 'Test', None, quantity=-100))
        self.assertEqual(StockItem.objects.filter(part=25).count(), 5)

        # Try to move to a blank location
        self.assertFalse(widget.move(None, 'null', None))

    def test_split_stock(self):
        """Test stock splitting."""
        # Split the 1234 x 2K2 resistors in Drawer_1

        n = StockItem.objects.filter(part=3).count()

        stock = StockItem.objects.get(id=1234)
        stock.splitStock(1000, None, self.user)
        self.assertEqual(stock.quantity, 234)

        # There should be a new stock item too!
        self.assertEqual(StockItem.objects.filter(part=3).count(), n + 1)

        # Try to split a negative quantity
        stock.splitStock(-10, None, self.user)
        self.assertEqual(StockItem.objects.filter(part=3).count(), n + 1)

        stock.splitStock(stock.quantity, None, self.user)
        self.assertEqual(StockItem.objects.filter(part=3).count(), n + 1)

    def test_split_stock_tracking_deltas(self):
        """The parent's SPLIT_CHILD_ITEM tracking entry must reference the new child item."""
        parent = StockItem.objects.get(id=1234)
        child = parent.splitStock(100, None, self.user)

        parent_entry = stock_events(
            parent, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
        ).first()
        assert parent_entry

        self.assertIsNotNone(parent_entry)
        self.assertEqual(
            parent_entry.additional_data['deltas']['stockitem']['pk'], child.pk
        )

    def test_delete_reparents_children(self):
        """Test that deleting an intermediate item re-links children to the grandparent."""
        grandparent = StockItem.objects.get(id=1234)

        parent = grandparent.splitStock(200, None, self.user)
        assert parent
        child_a = parent.splitStock(50, None, self.user)
        assert child_a
        child_b = parent.splitStock(50, None, self.user)
        assert child_b

        self.assertEqual(parent.parent, grandparent)
        self.assertEqual(child_a.parent, parent)
        self.assertEqual(child_b.parent, parent)

        # Deleting the intermediate item grafts its children onto the grandparent
        parent.delete()

        child_a.refresh_from_db()
        child_b.refresh_from_db()

        self.assertEqual(child_a.parent, grandparent)
        self.assertEqual(child_b.parent, grandparent)

        # Deleting a top-level item leaves its children with no parent
        grandparent.delete()

        child_a.refresh_from_db()
        child_b.refresh_from_db()

        self.assertIsNone(child_a.parent)
        self.assertIsNone(child_b.parent)

    def test_implicit_delete_reparents_children(self):
        """Test child re-linking when items are deleted by depletion or merging."""
        grandparent = StockItem.objects.get(id=1234)

        # An item depleted to zero with delete_on_deplete set is deleted
        parent = grandparent.splitStock(200, None, self.user)
        assert parent
        child = parent.splitStock(50, None, self.user)
        assert child

        parent.delete_on_deplete = True
        parent.save()

        self.assertTrue(parent.take_stock(150, self.user, notes='Deplete'))
        self.assertFalse(StockItem.objects.filter(pk=parent.pk).exists())

        child.refresh_from_db()
        self.assertEqual(child.parent, grandparent)

        # An item absorbed by a merge is also deleted
        source = grandparent.splitStock(100, None, self.user)
        assert source
        kid = source.splitStock(25, None, self.user)
        assert kid

        target = StockItem.objects.create(
            part=grandparent.part,
            supplier_part=grandparent.supplier_part,
            quantity=10,
            location=grandparent.location,
        )

        target.merge_stock_items([source], raise_error=True, user=self.user)

        self.assertFalse(StockItem.objects.filter(pk=source.pk).exists())

        kid.refresh_from_db()
        self.assertEqual(kid.parent, grandparent)

    def test_over_adjustment_quantities(self):
        """Stock adjustments are clamped to the available stock quantity.

        Regression test: take_stock / allocateToCustomer / installStockItem
        previously recorded the *requested* quantity in the stock history,
        even when less stock was actually removed / allocated / installed.
        """
        part = Part.objects.create(
            name='Clamp part',
            description='A part for quantity clamping tests',
            salable=True,
            component=True,
        )

        # --- take_stock: remove more than available ---
        item = StockItem.objects.create(part=part, quantity=10, delete_on_deplete=False)

        self.assertTrue(item.take_stock(25, self.user, notes='over-remove'))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 0)

        # History records the quantity which was *actually* removed
        entry = stock_events(item).last()
        assert entry
        self.assertEqual(entry.additional_data['deltas']['removed'], 10.0)
        self.assertEqual(
            [Decimal(value) for value in entry.changes_dict['quantity']], [10, 0]
        )

        # Removing stock from an empty item fails, and adds no history
        n = stock_history(item).count()
        self.assertFalse(item.take_stock(5, self.user))
        self.assertEqual(stock_history(item).count(), n)

        # --- allocateToCustomer: allocate more than available ---
        customer = Company.objects.create(name='Clamp customer', is_customer=True)

        item = StockItem.objects.create(part=part, quantity=10)

        allocated = item.allocateToCustomer(customer, quantity=25, user=self.user)
        assert allocated

        # The whole item is allocated (no split occurs)
        self.assertEqual(allocated.pk, item.pk)
        self.assertEqual(allocated.customer, customer)

        # History records the quantity which was *actually* allocated
        entry = stock_events(allocated).last()
        assert entry
        self.assertEqual(entry.additional_data['deltas']['quantity'], 10.0)

        # A zero quantity is rejected outright
        item = StockItem.objects.create(part=part, quantity=10)

        with self.assertRaises(ValidationError):
            item.allocateToCustomer(customer, quantity=0, user=self.user)

        # --- installStockItem: install more than available ---
        assembly = Part.objects.create(
            name='Clamp assembly',
            description='An assembly for quantity clamping tests',
            assembly=True,
        )

        parent_item = StockItem.objects.create(part=assembly, quantity=1)
        component = StockItem.objects.create(part=part, quantity=10)

        parent_item.installStockItem(component, 25, self.user, 'over-install')

        component.refresh_from_db()
        self.assertEqual(component.belongs_to, parent_item)
        self.assertEqual(component.quantity, 10)

        # Both history entries record the quantity which was *actually* installed
        entry = stock_events(
            component, event_type=StockHistoryCode.INSTALLED_INTO_ASSEMBLY
        ).last()
        assert entry
        self.assertEqual(entry.additional_data['deltas']['quantity'], 10.0)

        entry = stock_events(
            parent_item, event_type=StockHistoryCode.INSTALLED_CHILD_ITEM
        ).last()
        assert entry
        self.assertEqual(entry.additional_data['deltas']['quantity'], 10.0)

        # A zero quantity is rejected outright
        other = StockItem.objects.create(part=part, quantity=5)

        with self.assertRaises(ValidationError):
            parent_item.installStockItem(other, 0, self.user, 'bad install')

    def test_uninstall_into_structural_location(self):
        """Test that an item cannot be uninstalled into a structural location."""
        parent = StockItem.objects.get(pk=1)

        item = StockItem.objects.get(pk=2)
        item.belongs_to = parent
        item.save()

        n_entries = stock_history(item).count()
        n_parent_entries = stock_history(parent).count()

        structural = StockLocation.objects.create(
            name='Structural location', structural=True
        )

        with self.assertRaises(ValidationError):
            item.uninstall_into_location(structural, self.user, 'Uninstalling')

        # The item remains installed, with no location change or tracking entries
        item.refresh_from_db()
        self.assertEqual(item.belongs_to, parent)
        self.assertNotEqual(item.location, structural)
        self.assertEqual(stock_history(item).count(), n_entries)
        self.assertEqual(stock_history(parent).count(), n_parent_entries)

        # Uninstalling into a non-structural location is still permitted
        item.uninstall_into_location(self.drawer2, self.user, 'Uninstalling')

        item.refresh_from_db()
        self.assertIsNone(item.belongs_to)
        self.assertEqual(item.location, self.drawer2)

    def test_child_items(self):
        """Test the 'children' reverse relation and 'child_count' property.

        Regression test: StockItem previously defined a 'children' property
        (shadowed by the reverse FK accessor, and referencing a method which no
        longer exists on the model). The property has been removed - 'children'
        must resolve to the reverse foreign-key manager for the 'parent' field.
        """
        part = Part.objects.create(
            name='Child test part', description='A part for child item testing'
        )

        parent = StockItem.objects.create(part=part, quantity=100)
        assert parent

        self.assertEqual(parent.children.count(), 0)
        self.assertEqual(parent.child_count, 0)
        self.assertEqual(parent.get_children().count(), 0)

        # Split off two child items
        child_1 = parent.splitStock(10, None, self.user)
        assert child_1
        child_2 = parent.splitStock(20, None, self.user)

        parent.refresh_from_db()
        self.assertEqual(parent.quantity, 70)

        children = parent.children.all()

        self.assertEqual(children.count(), 2)
        self.assertEqual(parent.child_count, 2)
        self.assertIn(child_1, children)
        self.assertIn(child_2, children)

        # get_children() proxies the same relation
        self.assertEqual(
            list(parent.get_children().order_by('pk')), list(children.order_by('pk'))
        )

        # Only *direct* children are included
        grandchild = child_1.splitStock(5, None, self.user)

        self.assertEqual(parent.child_count, 2)
        self.assertEqual(child_1.child_count, 1)
        self.assertIn(grandchild, child_1.children.all())
        self.assertNotIn(grandchild, parent.children.all())

    def test_adjustment_stale_quantity(self):
        """Stock adjustments operate on database quantities, not stale in-memory copies.

        Simulates concurrent adjustment operations, where each worker holds
        its own (stale) in-memory copy of the same StockItem.
        """
        item = StockItem.objects.get(pk=1234)
        self.assertEqual(item.quantity, 1234)

        # Remove stock via two independent in-memory copies
        item_a = StockItem.objects.get(pk=item.pk)
        item_b = StockItem.objects.get(pk=item.pk)

        self.assertTrue(item_a.take_stock(100, self.user))
        self.assertTrue(item_b.take_stock(200, self.user))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 934)

        # Add stock via a stale copy
        item_c = StockItem.objects.get(pk=item.pk)
        item.take_stock(34, self.user)

        self.assertTrue(item_c.add_stock(100, self.user))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 1000)

        # Split stock via a stale copy
        item_d = StockItem.objects.get(pk=item.pk)
        item.take_stock(500, self.user)

        child = item_d.splitStock(300, None, self.user)
        assert child

        item.refresh_from_db()
        self.assertEqual(item.quantity, 200)
        self.assertEqual(child.quantity, 300)

        # A full-quantity move via a stale copy must not resurrect removed stock
        item_e = StockItem.objects.get(pk=item.pk)
        item.take_stock(50, self.user)

        self.assertTrue(item_e.move(self.diningroom, 'Move', self.user))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 150)
        self.assertEqual(item.location, self.diningroom)

    def test_merge_stale_quantity(self):
        """Merging stock items uses database quantities, not stale in-memory values."""
        part = Part.objects.get(pk=3)

        target = StockItem.objects.create(part=part, quantity=100)
        source = StockItem.objects.create(part=part, quantity=50)

        # Hold a stale copy of the target, and adjust the real row underneath it
        stale_target = StockItem.objects.get(pk=target.pk)
        target.take_stock(60, self.user)

        stale_target.merge_stock_items([source], user=self.user)

        target.refresh_from_db()
        self.assertEqual(target.quantity, 90)
        self.assertFalse(StockItem.objects.filter(pk=source.pk).exists())

    def test_stocktake(self):
        """Test stocktake function."""
        # Perform stocktake
        it = StockItem.objects.get(pk=2)
        self.assertEqual(it.quantity, 5000)
        it.stocktake(255, None, notes='Counted items!')

        self.assertEqual(it.quantity, 255)

        # Check that a tracking item was added
        track = stock_events(it).last()
        assert track

        self.assertEqual(track.event_type, StockHistoryCode.STOCK_COUNT)
        self.assertIn('Counted items', track.notes)

        n = stock_history(it).count()
        self.assertFalse(
            it.stocktake(
                -1,
                None,
                notes='test negative stocktake',
                status=StockStatus.DAMAGED.value,
            )
        )

        # Ensure no history was added
        self.assertEqual(stock_history(it).count(), n)

        it.refresh_from_db()
        self.assertEqual(it.status, StockStatus.OK.value)

        # Next, perform a valid stocktake
        it.stocktake(
            100, None, notes='test stocktake', status=StockStatus.DAMAGED.value
        )

        it.refresh_from_db()
        self.assertEqual(it.quantity, 100)
        self.assertEqual(it.status, StockStatus.DAMAGED.value)

    def get_counted_events(self):
        """Helper: return queued OrmQ tasks corresponding to a StockEvents.ITEM_COUNTED event.

        stocktake() also fires an ITEM_QUANTITY_UPDATED event (via updateQuantity()) and may
        offload a (deduped) low-stock notification task, so tests filter down to just the
        ITEM_COUNTED entries they care about, rather than asserting the raw queue total.
        """
        return [
            task
            for task in OrmQ.objects.all().order_by('id')
            if task.args() == (StockEvents.ITEM_COUNTED,)
        ]

    def test_stocktake_batch_events(self):
        """Test that batch_events() collapses per-item stocktake() events into one bulk write.

        StockItem.stocktake() always calls trigger_event() exactly as it does when called
        standalone (see test_stocktake_events_outside_batch below) - a bulk caller wraps its
        loop in batch_events() to collapse those N individual event offloads into a single
        bulk_trigger_event() call, fired when the enclosing transaction commits.
        """
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        part = Part.objects.create(
            name='Batch stocktake part', description='For batch stocktake testing'
        )

        items = [
            StockItem.objects.create(part=part, location=self.home, quantity=idx + 1)
            for idx in range(10)
        ]

        OrmQ.objects.all().delete()

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            # All 10 ITEM_COUNTED events should be queued via a single bulk write,
            # fired when the transaction commits (captured here via captureOnCommitCallbacks)
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic(), batch_events():
                    for idx, item in enumerate(items):
                        item.stocktake(100 + idx, self.user, notes='Batch stocktake')

        counted_tasks = self.get_counted_events()
        self.assertEqual(len(counted_tasks), 10)

        for idx, (task, item) in enumerate(zip(counted_tasks, items, strict=True)):
            self.assertEqual(task.func(), 'plugin.base.event.events.register_event')
            kwargs = task.kwargs()
            kwargs.pop('timestamp')
            kwargs.pop('event_id')
            self.assertEqual(
                kwargs,
                {'id': item.id, 'quantity': 100.0 + idx, 'user_id': self.user.pk},
            )

    def test_stocktake_events_outside_batch(self):
        """Test that stocktake() still fires events immediately when called outside batch_events()."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        item = StockItem.objects.get(pk=2)
        assert item

        OrmQ.objects.all().delete()

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            item.stocktake(42, self.user, notes='Single stocktake')

        # No batch_events() context was active, so the event was queued immediately -
        # no transaction commit or captureOnCommitCallbacks is required to see it
        counted_tasks = self.get_counted_events()
        self.assertEqual(len(counted_tasks), 1)
        kwargs = counted_tasks[0].kwargs()
        kwargs.pop('timestamp')
        kwargs.pop('event_id')
        self.assertEqual(
            kwargs, {'id': item.id, 'quantity': 42.0, 'user_id': self.user.pk}
        )

    def test_add_stock(self):
        """Test adding stock."""
        it = StockItem.objects.get(pk=2)
        n = it.quantity
        it.add_stock(45, None, notes='Added some items')

        self.assertEqual(it.quantity, n + 45)

        # Check that a tracking item was added
        track = stock_events(it).last()
        assert track

        self.assertEqual(track.event_type, StockHistoryCode.STOCK_ADD)
        self.assertIn('Added some items', track.notes)

        self.assertFalse(it.add_stock(-10, None))

    def test_allocate_to_customer(self):
        """Test allocating stock to a customer."""
        it = StockItem.objects.get(pk=2)
        n = it.quantity
        an = n - 10
        customer = Company.objects.create(name='MyTestCompany')
        order = SalesOrder.objects.create(description='Test order')
        ait = it.allocateToCustomer(
            customer, quantity=an, order=order, user=None, notes='Allocated some stock'
        )
        assert ait

        # Check if new stockitem is created
        self.assertTrue(ait)
        # Check correct quantity of new allocated stock
        self.assertEqual(ait.quantity, an)
        # Check if new stock is assigned to correct customer
        self.assertEqual(ait.customer, customer)
        # Check if new stock is assigned to correct sales order
        self.assertEqual(ait.sales_order, order)
        # Check location is None because this stock is now allocated to a user
        self.assertFalse(ait.location)

        # Check that a tracking item was added
        track = stock_events(ait).last()
        assert track

        self.assertEqual(track.event_type, StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER)
        self.assertIn('Allocated some stock', track.notes)

    def test_return_from_customer(self):
        """Test removing previous allocated stock from customer."""
        it = StockItem.objects.get(pk=2)

        # First establish total stock for this part
        allstock_before = StockItem.objects.filter(part=it.part).aggregate(
            Sum('quantity')
        )['quantity__sum']

        n = it.quantity
        an = n - 10
        customer = Company.objects.create(name='MyTestCompany')
        order = SalesOrder.objects.create(description='Test order')

        ait = it.allocateToCustomer(
            customer, quantity=an, order=order, user=None, notes='Allocated some stock'
        )
        assert ait

        self.assertEqual(ait.quantity, an)
        self.assertTrue(ait.parent, it)

        # There should be only quantity 10x remaining
        it.refresh_from_db()
        self.assertEqual(it.quantity, 10)

        ait.return_from_customer(
            it.location, None, merge=True, notes='Stock returned from customer'
        )

        # When returned stock is returned to its original (parent) location, check that the parent has correct quantity
        it.refresh_from_db()
        self.assertEqual(it.quantity, n)

        ait = it.allocateToCustomer(
            customer, quantity=an, order=order, user=None, notes='Allocated some stock'
        )
        assert ait
        ait.return_from_customer(
            self.drawer3, None, notes='Stock removed from customer'
        )

        # Check correct assignment of the new location
        self.assertEqual(ait.location, self.drawer3)
        # We should be un allocated
        self.assertFalse(ait.is_allocated())
        # No customer should be assigned
        self.assertFalse(ait.customer)
        # We dont belong to anyone
        self.assertFalse(ait.belongs_to)
        # Assigned sales order should be None
        self.assertFalse(ait.sales_order)

        # Check that a tracking item was added
        track = stock_events(ait).last()
        assert track

        self.assertEqual(track.event_type, StockHistoryCode.RETURNED_FROM_CUSTOMER)
        self.assertIn('Stock removed from customer', track.notes)

        # Establish total stock for the part after remove from customer to check that we still have the correct quantity in stock
        allstock_after = StockItem.objects.filter(part=it.part).aggregate(
            Sum('quantity')
        )['quantity__sum']
        self.assertEqual(allstock_before, allstock_after)

    def test_take_stock(self):
        """Test stock removal."""
        it = StockItem.objects.get(pk=2)
        n = it.quantity
        it.take_stock(15, None, notes='Removed some items')

        self.assertEqual(it.quantity, n - 15)

        # Check that a tracking item was added
        track = stock_events(it).last()
        assert track

        self.assertEqual(track.event_type, StockHistoryCode.STOCK_REMOVE)
        self.assertIn('Removed some items', track.notes)
        self.assertTrue(stock_events(it).exists())

        # Test that negative quantity does nothing
        self.assertFalse(it.take_stock(-10, None))

    def test_deplete_stock(self):
        """Test depleted stock deletion."""
        w1 = StockItem.objects.get(pk=100)
        w2 = StockItem.objects.get(pk=101)

        # Take 25 units from w1 (there are only 10 in stock)
        w1.take_stock(30, None, notes='Took 30')

        # Get from database again
        w1 = StockItem.objects.get(pk=100)
        self.assertEqual(w1.quantity, 0)

        # Take 25 units from w2 (will be deleted)
        w2.take_stock(30, None, notes='Took 30')

        # This StockItem should now have been deleted
        with self.assertRaises(StockItem.DoesNotExist):
            w2 = StockItem.objects.get(pk=101)

    def test_serials(self):
        """Tests for stock serialization."""
        p = Part.objects.create(
            name='trackable part',
            description='A trackable part which can be tracked',
            trackable=True,
        )

        # Ensure we do not have unique serials enabled
        InvenTreeSetting.set_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', False, None)

        item = StockItem.objects.create(part=p, quantity=1)

        self.assertFalse(item.serialized)

        item.serial = None
        item.save()
        self.assertFalse(item.serialized)

        item.serial = '    '
        item.save()
        self.assertFalse(item.serialized)

        item.serial = ''
        item.save()
        self.assertFalse(item.serialized)

        item.serial = '1'
        item.save()
        self.assertTrue(item.serialized)

    def test_big_serials(self):
        """Unit tests for "large" serial numbers which exceed integer encoding."""
        p = Part.objects.create(
            name='trackable part',
            description='A trackable part with really big serial numbers',
            trackable=True,
        )

        item = StockItem.objects.create(part=p, quantity=1)

        for sn in [12345, '12345', ' 12345 ']:
            item.serial = sn
            item.save()

            self.assertEqual(item.serial_int, 12345)

        item.serial = '-123'
        item.save()

        # Negative number should map to positive value
        self.assertEqual(item.serial_int, 123)

        # Test a very very large value
        item.serial = '99999999999999999999999999999999999999999999999999999'
        item.save()

        # The 'integer' portion has been clipped to a maximum value
        self.assertEqual(item.serial_int, 0x7FFFFFFF)

        # Non-numeric values should encode to zero
        for sn in ['apple', 'banana', 'carrot']:
            item.serial = sn
            item.save()

            self.assertEqual(item.serial_int, 0)

        # Next, test for increment / decrement functionality
        item.serial = 100
        item.save()

        item_next = StockItem.objects.create(part=p, serial=150, quantity=1)

        self.assertEqual(item.get_next_serialized_item(), item_next)

        item_prev = StockItem.objects.create(part=p, serial=' 57', quantity=1)

        self.assertEqual(item.get_next_serialized_item(reverse=True), item_prev)

        # Create a number of serialized stock items around the current item
        for i in range(75, 125):
            try:
                StockItem.objects.create(part=p, serial=i, quantity=1)
            except Exception:
                pass

        item_next = item.get_next_serialized_item()
        item_prev = item.get_next_serialized_item(reverse=True)
        assert item_next
        assert item_prev

        self.assertEqual(item_next.serial_int, 101)
        self.assertEqual(item_prev.serial_int, 99)

    def test_serialize_stock_invalid(self):
        """Test manual serialization of parts.

        Each of these tests should fail
        """
        # Test serialization of non-serializable part
        item = StockItem.objects.get(pk=1234)

        with self.assertRaises(ValidationError):
            item.serializeStock(5, [1, 2, 3, 4, 5], self.user)

        with self.assertRaises(ValidationError):
            item.serializeStock(5, [1, 2, 3], self.user)

        # Pick a StockItem which can actually be serialized
        item = StockItem.objects.get(pk=100)

        # Try an invalid quantity
        with self.assertRaises(ValidationError):
            item.serializeStock('k', [], self.user)

        with self.assertRaises(ValidationError):
            item.serializeStock(-1, [], self.user)

        # Not enough serial numbers for all stock items.
        with self.assertRaises(ValidationError):
            item.serializeStock(3, 'hello', self.user)

    def test_serialize_stock_valid(self):
        """Perform valid stock serializations."""
        # There are 10 of these in stock
        # Item will deplete when deleted
        item = StockItem.objects.get(pk=100)
        item.delete_on_deplete = True

        item.save()

        n = StockItem.objects.filter(part=25).count()

        self.assertEqual(item.quantity, 10)

        # Ensure we do not have unique serials enabled
        InvenTreeSetting.set_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', False, None)

        item.serializeStock(3, [1, 2, 3], self.user)

        self.assertEqual(item.quantity, 7)

        # Try to serialize again (with same serial numbers)
        with self.assertRaises(ValidationError):
            item.serializeStock(3, [1, 2, 3], self.user)

        # Try to serialize too many items
        with self.assertRaises(ValidationError):
            item.serializeStock(13, [1, 2, 3], self.user)

        # Serialize some more stock
        item.serializeStock(5, [6, 7, 8, 9, 10], self.user)

        self.assertEqual(item.quantity, 2)

        # There should be 8 more items now
        self.assertEqual(StockItem.objects.filter(part=25).count(), n + 8)

        # Serialize the remainder of the stock
        item.serializeStock(2, [99, 100], self.user)

    def test_metadata(self):
        """Unit tests for the metadata field."""
        for model in [StockItem, StockLocation]:
            p = model.objects.first()
            assert p

            self.assertIsNone(p.get_metadata('test'))
            self.assertEqual(p.get_metadata('test', backup_value=123), 123)

            # Test update via the set_metadata() method
            p.set_metadata('test', 3)
            self.assertEqual(p.get_metadata('test'), 3)

            for k in ['apple', 'banana', 'carrot', 'carrot', 'banana']:
                p.set_metadata(k, k)

            self.assertEqual(len(p.metadata.keys()), 4)

    def test_merge(self):
        """Test merging of multiple stock items."""
        from djmoney.money import Money

        part = Part.objects.first()
        assert part
        part.stock_items.all().delete()

        # Test simple merge without any pricing information
        s1 = StockItem.objects.create(part=part, quantity=10)
        s2 = StockItem.objects.create(part=part, quantity=20)
        s3 = StockItem.objects.create(part=part, quantity=30)

        self.assertEqual(part.stock_items.count(), 3)
        s1.merge_stock_items([s2, s3])
        self.assertEqual(part.stock_items.count(), 1)
        s1.refresh_from_db()
        self.assertEqual(s1.quantity, 60)
        self.assertIsNone(s1.purchase_price)

        merge_entry = stock_events(
            s1, event_type=StockHistoryCode.MERGED_STOCK_ITEMS
        ).first()
        assert merge_entry
        self.assertIsNotNone(merge_entry)
        self.assertEqual(merge_entry.additional_data['deltas']['added'], 50.0)
        self.assertEqual(
            [Decimal(value) for value in merge_entry.changes_dict['quantity']], [10, 60]
        )

        part.stock_items.all().delete()

        # Create some stock items with pricing information
        s1 = StockItem.objects.create(part=part, quantity=10, purchase_price=None)
        s2 = StockItem.objects.create(
            part=part, quantity=15, purchase_price=Money(10, 'USD')
        )
        s3 = StockItem.objects.create(part=part, quantity=30)

        self.assertEqual(part.stock_items.count(), 3)
        s1.merge_stock_items([s2, s3])
        self.assertEqual(part.stock_items.count(), 1)
        s1.refresh_from_db()
        self.assertEqual(s1.quantity, 55)
        self.assertEqual(s1.purchase_price, Money(10, 'USD'))

        part.stock_items.all().delete()

        s1 = StockItem.objects.create(
            part=part, quantity=10, purchase_price=Money(5, 'USD')
        )
        s2 = StockItem.objects.create(
            part=part, quantity=25, purchase_price=Money(10, 'USD')
        )
        s3 = StockItem.objects.create(
            part=part, quantity=5, purchase_price=Money(75, 'USD')
        )

        self.assertEqual(part.stock_items.count(), 3)
        s1.merge_stock_items([s2, s3])
        self.assertEqual(part.stock_items.count(), 1)
        s1.refresh_from_db()
        self.assertEqual(s1.quantity, 40)

        # Final purchase price should be the weighted average
        self.assertAlmostEqual(s1.purchase_price.amount, 16.875, places=3)

    def test_merge_protected_items(self):
        """Stock items in a protected state cannot be absorbed by a merge.

        Regression test: merge_stock_items() used to run the generic state checks
        (in production, assigned to customer, etc.) against the *target* item only,
        allowing e.g. a build output to be merged away and deleted.
        """
        part = Part.objects.first()
        assert part
        part.stock_items.all().delete()

        target = StockItem.objects.create(part=part, quantity=10)

        # The incoming item is "in production" (a build output)
        part.assembly = True
        part.save()

        bo = Build.objects.create(
            reference='BO-9998', part=part, title='Merge test build', quantity=20
        )

        building = StockItem.objects.create(
            part=part, quantity=20, build=bo, is_building=True
        )

        # Without raise_error, the merge is refused silently
        target.merge_stock_items([building])

        target.refresh_from_db()
        building.refresh_from_db()

        self.assertEqual(part.stock_items.count(), 2)
        self.assertEqual(target.quantity, 10)
        self.assertEqual(building.quantity, 20)

        # With raise_error, the merge raises a ValidationError
        with self.assertRaises(ValidationError):
            target.merge_stock_items([building], raise_error=True)

        # An item assigned to a customer is likewise protected
        customer = Company.objects.create(name='MergeCust', is_customer=True)
        assigned = StockItem.objects.create(part=part, quantity=5, customer=customer)

        target.merge_stock_items([assigned])

        target.refresh_from_db()
        self.assertEqual(target.quantity, 10)
        self.assertTrue(StockItem.objects.filter(pk=assigned.pk).exists())

    def test_notify_low_stock(self):
        """Test that the 'notify_low_stock' task is triggered correctly."""
        FUNC_NAME = 'part.tasks.notify_low_stock_if_required'

        from django_q.models import OrmQ

        # Start from a blank slate
        OrmQ.objects.all().delete()

        def check_func() -> bool:
            """Check that the 'notify_low_stock_if_required' task has been triggered."""
            found = False
            for task in OrmQ.objects.all():
                if task.func() == FUNC_NAME:
                    found = True
                    break

            # Clear the task queue (for the next test)
            OrmQ.objects.all().delete()

            return found

        self.assertFalse(check_func())

        part = Part.objects.first()

        # Create a new stock item for this part
        item = StockItem.objects.create(
            part=part, quantity=100, location=StockLocation.objects.first()
        )

        self.assertTrue(check_func())
        self.assertFalse(check_func())

        # Re-count the stock item
        item.stocktake(99, None)

        self.assertTrue(check_func())

    def test_purchase_price(self):
        """Test purchase price field."""
        from common.currency import currency_code_default
        from common.settings import set_global_setting

        part = Part.objects.filter(virtual=False).first()

        for currency in ['AUD', 'USD', 'JPY']:
            set_global_setting('INVENTREE_DEFAULT_CURRENCY', currency)
            self.assertEqual(currency_code_default(), currency)

            # Create stock item, do not specify currency - should get default
            item = StockItem.objects.create(part=part, quantity=10)
            self.assertEqual(item.purchase_price_currency, currency)

            # Create stock item, specify currency
            item = StockItem.objects.create(
                part=part, quantity=10, purchase_price=Money(5, 'GBP')
            )
            self.assertEqual(item.purchase_price_currency, 'GBP')

    def test_project_code(self):
        """Test project_code assignment, propagation on split/serialize, and SET_NULL on delete."""
        part = Part.objects.create(
            name='Project Code Test Part',
            description='Part for project code tests',
            trackable=True,
        )

        pc = ProjectCode.objects.create(
            code='STK-PRJ-01', description='Stock Project Code'
        )

        # Create stock item with project_code
        item = StockItem.objects.create(part=part, quantity=10, project_code=pc)
        self.assertEqual(item.project_code, pc)

        # Splitting stock preserves project_code on the new item
        split_item = item.splitStock(4, location=item.location)
        self.assertIsNotNone(split_item)
        self.assertEqual(split_item.project_code, pc)

        # Serializing stock preserves project_code on serialized items
        serialized_items = item.serializeStock(3, ['SN-PC-1', 'SN-PC-2', 'SN-PC-3'])
        self.assertEqual(len(serialized_items), 3)
        for s_item in serialized_items:
            self.assertEqual(s_item.project_code, pc)

        # Deleting the ProjectCode sets StockItem.project_code to None (SET_NULL)
        pc.delete()
        item.refresh_from_db()
        split_item.refresh_from_db()
        self.assertIsNone(item.project_code)
        self.assertIsNone(split_item.project_code)
        for s_item in serialized_items:
            s_item.refresh_from_db()
            self.assertIsNone(s_item.project_code)


class StockSplitParameterTest(StockTestBase):
    """Tests for copying parameters when a stock item is split or serialized."""

    EXPECTED = {'Colour': 'Red', 'Length': '10'}

    def setUp(self):
        """Create a stock item with some associated parameters."""
        super().setUp()

        self.trackable = Part.objects.create(
            name='Parameter Part', description='Part with parameters', trackable=True
        )
        self.item = StockItem.objects.create(
            part=self.trackable, quantity=100, location=self.home
        )

        for name, data, unique in [
            ('Colour', 'Red', ParameterTemplate.UniqueOptions.NONE),
            ('Length', '10', ParameterTemplate.UniqueOptions.NONE),
            ('Asset ID', 'A-1', ParameterTemplate.UniqueOptions.GLOBAL),
        ]:
            Parameter.objects.create(
                template=ParameterTemplate.objects.create(name=name, unique=unique),
                model_type=StockItem.get_content_type(),
                model_id=self.item.pk,
                data=data,
            )

    def test_split(self):
        """Parameters are copied when a stock item is split."""
        # Parameters with a uniqueness requirement prevent the item from being split
        with self.assertRaises(ValidationError) as err:
            self.item.splitStock(10, None, self.user)

        self.assertIn('Asset ID', str(err.exception))
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 100)
        self.assertFalse(StockItem.objects.filter(parent=self.item).exists())

        child = self.item.splitStock(10, None, self.user, skip_unique_parameters=True)

        # Parameters with a uniqueness requirement remain with the original item
        self.assertEqual(child.parameters_map(), self.EXPECTED)
        self.assertEqual(self.item.parameters_list.count(), 3)

        length = child.get_parameter('Length')
        self.assertEqual(length.data_numeric, 10)

        # The copies are independent of the original parameters
        length.data = '20'
        length.save()
        self.assertEqual(self.item.get_parameter('Length').data, '10')

    def test_partial_move(self):
        """Parameters are copied when part of a stock item is moved."""
        with self.assertRaises(ValidationError):
            self.item.move(self.bathroom, None, self.user, quantity=10)

        self.assertTrue(
            self.item.move(
                self.bathroom, None, self.user, quantity=10, skip_unique_parameters=True
            )
        )

        child = StockItem.objects.get(parent=self.item)
        self.assertEqual(child.location, self.bathroom)
        self.assertEqual(child.parameters_map(), self.EXPECTED)

        # Moving the entire item does not split it, so all parameters are retained
        self.assertTrue(self.item.move(self.bathroom, None, self.user))
        self.assertEqual(self.item.parameters_list.count(), 3)

    def test_assign_and_return(self):
        """Unique parameters are checked for partial customer assignment and return."""
        customer = Company.objects.create(name='Customer', is_customer=True)

        with self.assertRaises(ValidationError):
            self.item.allocateToCustomer(customer, quantity=10, user=self.user)

        child = self.item.allocateToCustomer(
            customer, quantity=10, user=self.user, skip_unique_parameters=True
        )
        self.assertEqual(child.parameters_map(), self.EXPECTED)

        # The entire item can be assigned, as it is not split
        self.item.allocateToCustomer(customer, user=self.user)
        self.assertEqual(self.item.parameters_list.count(), 3)

    def test_serialize(self):
        """Parameters are copied to each new item when serializing stock."""
        # Parameters with a uniqueness requirement prevent the item from being serialized
        with self.assertRaises(ValidationError) as err:
            self.item.serializeStock(3, ['1', '2', '3'], self.user)

        self.assertIn('Asset ID', str(err.exception))

        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 100)
        self.assertEqual(self.item.parameters_list.count(), 3)
        self.assertFalse(StockItem.objects.filter(parent=self.item).exists())

        items = self.item.serializeStock(
            3, ['1', '2', '3'], self.user, skip_unique_parameters=True
        )

        self.assertEqual(len(items), 3)

        for item in items:
            self.assertEqual(item.parameters_map(), self.EXPECTED)

        self.assertEqual(self.item.parameters_list.count(), 3)

        # The creation of each new parameter is recorded in the audit log
        pks = Parameter.objects.filter(
            model_type=StockItem.get_content_type(),
            model_id__in=[item.pk for item in items],
        ).values_list('pk', flat=True)

        self.assertEqual(
            AuditLogEntry.objects
            .get_for_model(Parameter)
            .filter(object_pk__in=[str(pk) for pk in pks])
            .count(),
            6,
        )


class StockCopyTestResultsTest(StockTestBase):
    """Tests for copying test results between stock items in bulk."""

    def test_bulk_copy(self):
        """Each target receives the results of its own source, without a query per item."""
        part = Part.objects.create(name='Tested Part', description='x', testable=True)

        sources = [StockItem.objects.create(part=part, quantity=100) for _ in range(2)]

        for idx, source in enumerate(sources):
            for value in range(3):
                source.add_test_result(test_name='Voltage', value=f'{idx}-{value}')

        def count_queries(n):
            items = [
                (source, StockItem.objects.create(part=part, quantity=1))
                for source in sources
                for _ in range(n)
            ]

            with CaptureQueriesContext(connection) as context:
                StockItem.bulk_copy_test_results(items)

            for source, target in items:
                self.assertEqual(
                    list(target.test_results.values_list('value', 'date')),
                    list(source.test_results.values_list('value', 'date')),
                )
                self.assertEqual(target.test_results.count(), 3)

            return len(context)

        # Allow for a bulk insert being split into batches (e.g. by SQLite)
        # Any query performed for each new item would add (at least) 18 queries
        self.assertLess(count_queries(10) - count_queries(1), 5)


class TrackingEventBatchTests(StockTestBase):
    """Unit tests for batching stock tracking events (audit entries) via write_batched()."""

    def history(self, item):
        """Return the audit entries for the provided stock item."""
        return AuditLogEntry.objects.get_for_object(item).order_by('pk')

    def test_events_written_on_exit(self):
        """Tracking events recorded inside write_batched() are written when the context exits."""
        item = StockItem.objects.get(pk=2)

        n = self.history(item).count()

        with transaction.atomic(), write_batched():
            for idx in range(10):
                item.add_tracking_entry(
                    StockHistoryCode.STOCK_COUNT,
                    self.user,
                    deltas={'quantity': idx},
                    notes=f'Batch entry {idx}',
                )

            # Nothing should be written yet
            self.assertEqual(self.history(item).count(), n)

        entries = list(self.history(item)[n:])
        self.assertEqual(len(entries), 10)

        for idx, entry in enumerate(entries):
            self.assertEqual(entry.event_type, StockHistoryCode.STOCK_COUNT)
            self.assertEqual(entry.additional_data['deltas']['quantity'], idx)
            self.assertEqual(entry.notes, f'Batch entry {idx}')

    def test_events_discarded_on_rollback(self):
        """Tracking events are discarded if the transaction rolls back."""
        item = StockItem.objects.get(pk=2)

        n = self.history(item).count()

        try:
            with transaction.atomic(), write_batched():
                item.add_tracking_entry(
                    StockHistoryCode.STOCK_COUNT, self.user, deltas={'quantity': 1}
                )
                raise ValueError('boom')
        except ValueError:
            pass

        self.assertEqual(self.history(item).count(), n)

    def test_events_outside_batch_written_immediately(self):
        """Tracking events recorded outside any batch are written immediately."""
        item = StockItem.objects.get(pk=2)

        n = self.history(item).count()

        item.add_tracking_entry(
            StockHistoryCode.STOCK_COUNT, self.user, deltas={'quantity': 1}
        )

        self.assertEqual(self.history(item).count(), n + 1)

    def test_stocktake_batch(self):
        """Integration test: batching stocktake() events via the StockCountSerializer path."""
        part = Part.objects.create(
            name='Batch tracking part', description='For batch tracking testing'
        )

        items = [
            StockItem.objects.create(part=part, location=self.home, quantity=idx + 1)
            for idx in range(10)
        ]

        with transaction.atomic(), write_batched():
            for idx, item in enumerate(items):
                item.stocktake(100 + idx, self.user, notes='Batch stocktake')

        for item in items:
            entry = self.history(item).last()
            assert entry
            self.assertEqual(entry.event_type, StockHistoryCode.STOCK_COUNT)
            self.assertEqual(entry.notes, 'Batch stocktake')


class StockBarcodeTest(StockTestBase):
    """Run barcode tests for the stock app."""

    def test_stock_item_barcode_basics(self):
        """Simple tests for the StockItem barcode integration."""
        item = StockItem.objects.get(pk=1)

        self.assertEqual(StockItem.barcode_model_type(), 'stockitem')

        # Render simple barcode data for the StockItem
        barcode = item.barcode
        self.assertEqual(barcode, 'INV-SI1')

    def test_location_barcode_basics(self):
        """Simple tests for the StockLocation barcode integration."""
        # Set the barcode plugin to use the legacy barcode format
        from plugin import registry

        plugin = registry.get_plugin('inventreebarcode')

        plugin.set_setting('INTERNAL_BARCODE_FORMAT', 'json')

        self.assertEqual(StockLocation.barcode_model_type(), 'stocklocation')

        loc = StockLocation.objects.get(pk=1)

        barcode = loc.format_barcode()
        self.assertEqual('{"stocklocation": 1}', barcode)

        # Revert the barcode format to the default
        plugin.set_setting('INTERNAL_BARCODE_FORMAT', 'short')


class StockBatchCodeTest(StockTestBase):
    """Tests for the STOCK_BATCH_CODE_TEMPLATE setting and batch code generation."""

    def create_item(self):
        """Create a new StockItem, using the default batch code."""
        return StockItem.objects.create(
            part=Part.objects.get(pk=1), location=StockLocation.objects.get(pk=1)
        )

    def test_invalid_template_rejected(self):
        """Templates which cannot be compiled cannot be saved."""
        for template in ['{% if year %}', '{{ year|notafilter }}', '{% notatag %}']:
            with self.assertRaises(ValidationError):
                set_global_setting('STOCK_BATCH_CODE_TEMPLATE', template)

        # Valid (and empty) templates can be saved
        set_global_setting('STOCK_BATCH_CODE_TEMPLATE', 'B{{ year }}')
        set_global_setting('STOCK_BATCH_CODE_TEMPLATE', '')

    def test_default_batch_code(self):
        """Test batch code generation from the template."""
        # Default: no batch code
        self.assertEqual(generate_batch_code(), '')
        self.assertEqual(self.create_item().batch, '')

        set_global_setting('STOCK_BATCH_CODE_TEMPLATE', 'B{{ year }}-{{ week }}')
        now = InvenTree.helpers.current_time()
        item = self.create_item()
        self.assertEqual(item.batch, f'B{now.year}-{now.isocalendar()[1]}')

        # Generated values are truncated to fit the batch field
        set_global_setting('STOCK_BATCH_CODE_TEMPLATE', 'X' * 150)
        item = self.create_item()
        self.assertEqual(item.batch, 'X' * 100)

    def test_template_errors(self):
        """Errors in the batch code template must not prevent stock creation."""
        # A template which compiles, but fails when rendered
        set_global_setting(
            'STOCK_BATCH_CODE_TEMPLATE', '{% include "missing_template.html" %}'
        )
        self.assertEqual(generate_batch_code(), '')
        self.assertEqual(self.create_item().batch, '')

        # A malformed template stored in the database (bypassing validation)
        InvenTreeSetting.objects.filter(key='STOCK_BATCH_CODE_TEMPLATE').update(
            value='{% if year %}'
        )
        cache.clear()

        self.assertEqual(generate_batch_code(), '')
        self.assertEqual(self.create_item().batch, '')


class VariantTest(StockTestBase):
    """Tests for calculation stock counts against templates / variants."""

    def test_variant_stock(self):
        """Test variant functions."""
        # Check the 'Chair' variant
        chair = Part.objects.get(pk=10000)

        # No stock items for the variant part itself
        self.assertEqual(chair.stock_entries(include_variants=False).count(), 0)

        self.assertEqual(chair.stock_entries().count(), 12)

        green = Part.objects.get(pk=10003)
        self.assertEqual(green.stock_entries(include_variants=False).count(), 0)
        self.assertEqual(green.stock_entries().count(), 3)

        # Test with an "external" location
        entry = green.stock_entries().first()
        entry.location = StockLocation.objects.create(
            name='External Location', description='An external location', external=True
        )
        entry.save()

        self.assertEqual(green.stock_entries(include_external=True).count(), 3)
        self.assertEqual(green.stock_entries(include_external=False).count(), 2)

    def test_serial_numbers(self):
        """Test serial number functionality for variant / template parts."""
        InvenTreeSetting.set_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', False, self.user)

        chair = Part.objects.get(pk=10000)

        # Operations on the top-level object
        [
            self.assertFalse(chair.validate_serial_number(i))
            for i in [1, 2, 3, 4, 5, 20, 21, 22]
        ]

        self.assertFalse(chair.validate_serial_number(20))
        self.assertFalse(chair.validate_serial_number(21))
        self.assertFalse(chair.validate_serial_number(22))

        self.assertTrue(chair.validate_serial_number(30))

        self.assertEqual(chair.get_latest_serial_number(), '22')

        # Check for conflicting serial numbers
        to_check = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

        conflicts = chair.find_conflicting_serial_numbers(to_check)

        self.assertEqual(len(conflicts), 6)

        # Same operations on a sub-item
        variant = Part.objects.get(pk=10003)
        self.assertEqual(variant.get_latest_serial_number(), '22')

        # Create a new serial number
        n = variant.get_latest_serial_number()

        item = StockItem(part=variant, quantity=1, serial=n)

        # This should fail
        with self.assertRaises(ValidationError):
            item.save()

        # This should pass, although not strictly an int field now.
        item.serial = int(n) + 1
        item.save()

        # Attempt to create the same serial number but for a variant (should fail!)
        # Reset the primary key and tree_id values
        item.pk = None
        item.part = Part.objects.get(pk=10004)

        with self.assertRaises(ValidationError):
            item.save()

        item.serial = int(n) + 2
        item.save()


class StockLocationTreeTest(StockTestBase):
    """Unit test for the StockLocation tree structure."""

    def test_pathstring(self):
        """Check that pathstring updates occur as expected."""
        a = StockLocation.objects.create(name='A')
        b = StockLocation.objects.create(name='B', parent=a)
        c = StockLocation.objects.create(name='C', parent=b)
        d = StockLocation.objects.create(name='D', parent=c)

        def refresh():
            a.refresh_from_db()
            b.refresh_from_db()
            c.refresh_from_db()
            d.refresh_from_db()

        # Initial checks
        self.assertEqual(a.pathstring, 'A')
        self.assertEqual(b.pathstring, 'A/B')
        self.assertEqual(c.pathstring, 'A/B/C')
        self.assertEqual(d.pathstring, 'A/B/C/D')

        c.name = 'Cc'
        c.save()

        refresh()
        self.assertEqual(a.pathstring, 'A')
        self.assertEqual(b.pathstring, 'A/B')
        self.assertEqual(c.pathstring, 'A/B/Cc')
        self.assertEqual(d.pathstring, 'A/B/Cc/D')

        b.name = 'Bb'
        b.save()

        refresh()
        self.assertEqual(a.pathstring, 'A')
        self.assertEqual(b.pathstring, 'A/Bb')
        self.assertEqual(c.pathstring, 'A/Bb/Cc')
        self.assertEqual(d.pathstring, 'A/Bb/Cc/D')

        a.name = 'Aa'
        a.save()

        refresh()
        self.assertEqual(a.pathstring, 'Aa')
        self.assertEqual(b.pathstring, 'Aa/Bb')
        self.assertEqual(c.pathstring, 'Aa/Bb/Cc')
        self.assertEqual(d.pathstring, 'Aa/Bb/Cc/D')

        d.name = 'Dd'
        d.save()

        refresh()
        self.assertEqual(a.pathstring, 'Aa')
        self.assertEqual(b.pathstring, 'Aa/Bb')
        self.assertEqual(c.pathstring, 'Aa/Bb/Cc')
        self.assertEqual(d.pathstring, 'Aa/Bb/Cc/Dd')

        # Test a really long name
        # (it will be clipped to < 250 characters)
        a.name = 'A' * 100
        a.save()
        b.name = 'B' * 100
        b.save()
        c.name = 'C' * 100
        c.save()
        d.name = 'D' * 100
        d.save()

        refresh()
        self.assertEqual(len(a.pathstring), 100)
        self.assertEqual(len(b.pathstring), 201)
        self.assertEqual(len(c.pathstring), 249)
        self.assertEqual(len(d.pathstring), 249)

        self.assertTrue(d.pathstring.startswith('AAAAAAAA'))
        self.assertTrue(d.pathstring.endswith('DDDDDDDD'))

    def test_location_tree(self):
        """Unit tests for stock location tree structure (MPTT).

        Ensure that the MPTT structure is rebuilt correctly,
        and the current ancestor tree is observed.

        Ref: https://github.com/inventree/InvenTree/issues/2636
        Ref: https://github.com/inventree/InvenTree/issues/2733
        """
        # First, we will create a stock location structure

        A = StockLocation.objects.create(name='A', description='Top level location')
        B1 = StockLocation.objects.create(name='B1', parent=A)
        B2 = StockLocation.objects.create(name='B2', parent=A)
        B3 = StockLocation.objects.create(name='B3', parent=A)
        C11 = StockLocation.objects.create(name='C11', parent=B1)
        C12 = StockLocation.objects.create(name='C12', parent=B1)
        C21 = StockLocation.objects.create(name='C21', parent=B2)
        C22 = StockLocation.objects.create(name='C22', parent=B2)
        C31 = StockLocation.objects.create(name='C31', parent=B3)
        C32 = StockLocation.objects.create(name='C32', parent=B3)

        # Check that the tree_id is correct for each sublocation
        for loc in [B1, B2, B3, C11, C12, C21, C22, C31, C32]:
            self.assertEqual(loc.tree_id, A.tree_id)

        # Check that the tree levels are correct for each node in the tree

        self.assertEqual(A.level, 0)
        self.assertEqual(A.get_ancestors().count(), 0)

        for loc in [B1, B2, B3]:
            self.assertEqual(loc.parent, A)
            self.assertEqual(loc.level, 1)
            self.assertEqual(loc.get_ancestors().count(), 1)

        for loc in [C11, C12]:
            self.assertEqual(loc.parent, B1)
            self.assertEqual(loc.level, 2)
            self.assertEqual(loc.get_ancestors().count(), 2)

        for loc in [C21, C22]:
            self.assertEqual(loc.parent, B2)
            self.assertEqual(loc.level, 2)
            self.assertEqual(loc.get_ancestors().count(), 2)

        for loc in [C31, C32]:
            self.assertEqual(loc.parent, B3)
            self.assertEqual(loc.level, 2)
            self.assertEqual(loc.get_ancestors().count(), 2)

        # Spot-check for C32
        ancestors = C32.get_ancestors(include_self=True)

        self.assertEqual(ancestors[0], A)
        self.assertEqual(ancestors[1], B3)
        self.assertEqual(ancestors[2], C32)

        # At this point, we are confident that the tree is correctly structured.

        # Let's delete node B3 from the tree. We expect that:
        # - C31 should move directly under A
        # - C32 should move directly under A

        # Add some stock items to B3
        for _ in range(10):
            StockItem.objects.create(
                part=Part.objects.get(pk=1), quantity=10, location=B3
            )

        self.assertEqual(StockItem.objects.filter(location=B3).count(), 10)
        self.assertEqual(StockItem.objects.filter(location=A).count(), 0)

        B3.delete()

        A.refresh_from_db()
        C31.refresh_from_db()
        C32.refresh_from_db()

        # Stock items have been moved to A
        self.assertEqual(StockItem.objects.filter(location=A).count(), 10)

        # Parent should be A
        self.assertEqual(C31.parent, A)
        self.assertEqual(C32.parent, A)

        self.assertEqual(C31.tree_id, A.tree_id)
        self.assertEqual(C31.level, 1)

        self.assertEqual(C32.tree_id, A.tree_id)
        self.assertEqual(C32.level, 1)

        # Ancestor tree should be just A
        ancestors = C31.get_ancestors()
        self.assertEqual(ancestors.count(), 1)
        self.assertEqual(ancestors[0], A)

        ancestors = C32.get_ancestors()
        self.assertEqual(ancestors.count(), 1)
        self.assertEqual(ancestors[0], A)

        # Delete A
        A.delete()

        # Stock items have been moved to top-level location
        self.assertEqual(StockItem.objects.filter(location=None).count(), 10)

        for loc in [B1, B2, C11, C12, C21, C22]:
            loc.refresh_from_db()

        self.assertEqual(B1.parent, None)
        self.assertEqual(B2.parent, None)

        self.assertEqual(C11.parent, B1)
        self.assertEqual(C12.parent, B1)
        self.assertEqual(C11.get_ancestors().count(), 1)
        self.assertEqual(C12.get_ancestors().count(), 1)

        self.assertEqual(C21.parent, B2)
        self.assertEqual(C22.parent, B2)

        ancestors = C21.get_ancestors()

        self.assertEqual(C21.get_ancestors().count(), 1)
        self.assertEqual(C22.get_ancestors().count(), 1)


class TestResultTest(StockTestBase):
    """Tests for the StockItemTestResult model."""

    def test_test_count(self):
        """Test test count."""
        item = StockItem.objects.get(pk=105)
        tests = item.test_results
        self.assertEqual(tests.count(), 4)

        results = item.getTestResults(test='Temperature Test')
        self.assertEqual(results.count(), 2)

        # Passing tests
        self.assertEqual(item.getTestResults(result=True).count(), 3)
        self.assertEqual(item.getTestResults(result=False).count(), 1)

        # Result map
        result_map = item.testResultMap()

        self.assertEqual(len(result_map), 3)

        # Keys are all lower-case and do not contain spaces
        for test in ['firmwareversion', 'settingschecksum', 'temperaturetest']:
            self.assertIn(test, result_map.keys())

    def test_test_results(self):
        """Test test results."""
        item = StockItem.objects.get(pk=522)

        status = item.requiredTestStatus()

        self.assertEqual(status['total'], 5)
        self.assertEqual(status['passed'], 2)
        self.assertEqual(status['failed'], 1)

        self.assertFalse(item.passedAllRequiredTests())

        # Add some new test results to make it pass!
        test = StockItemTestResult.objects.get(pk=8)
        test.result = False
        test.save()

        status = item.requiredTestStatus()
        self.assertEqual(status['total'], 5)
        self.assertEqual(status['passed'], 1)
        self.assertEqual(status['failed'], 2)

        template = PartTestTemplate.objects.get(pk=3)

        StockItemTestResult.objects.create(
            stock_item=item, template=template, result=True
        )

        # Still should be failing at this point,
        # as the most recent "apply paint" test was False
        self.assertFalse(item.passedAllRequiredTests())

        template = PartTestTemplate.objects.get(pk=2)

        # Add a new test result against this required test
        StockItemTestResult.objects.create(
            stock_item=item,
            template=template,
            date=datetime.datetime(2022, 12, 12),
            result=True,
        )

        self.assertFalse(item.passedAllRequiredTests())

        # Generate a passing result for all required tests
        for template in item.part.getRequiredTests():
            StockItemTestResult.objects.create(
                stock_item=item,
                template=template,
                result=True,
                date=datetime.datetime(2025, 12, 12),
            )

        self.assertTrue(item.passedAllRequiredTests())

    def test_duplicate_item_tests(self):
        """Test duplicate item behaviour."""
        # Create an example stock item by copying one from the database (because we are lazy)

        from plugin import registry

        item = StockItem.objects.get(pk=522)

        # Let's duplicate this item
        item.pk = None
        item.parent = None
        item.tree_id = None
        item.serial = None
        item.quantity = 50

        # Try with an invalid batch code (according to sample validation plugin)
        item.batch = 'X234'

        # Ensure that the sample validation plugin is activated
        registry.set_plugin_state('validator', True)
        plugin = registry.get_plugin('validator', active=True)
        plugin.set_setting('BATCH_CODE_PREFIX', 'B')

        with self.assertRaises(ValidationError):
            item.save()

        item.batch = 'B123'
        item.save()

        plugin.set_setting('BATCH_CODE_PREFIX', '')

        # Do some tests!
        item.add_test_result(test_name='Firmware', result=True)
        item.add_test_result(test_name='Paint Color', result=True, value='Red')
        item.add_test_result(test_name='Applied Sticker', result=False)

        self.assertEqual(item.test_results.count(), 3)
        self.assertEqual(item.quantity, 50)

        # Split some items out
        item2 = item.splitStock(20, None, None)
        assert item2

        self.assertEqual(item.quantity, 30)

        self.assertEqual(item.test_results.count(), 3)
        self.assertEqual(item2.test_results.count(), 3)

        item2.add_test_result(test_name='A new test')

        self.assertEqual(item.test_results.count(), 3)
        self.assertEqual(item2.test_results.count(), 4)

        # Test StockItem serialization
        # Note: This will create a new StockItem with a new serial number

        plugin.set_setting('SERIAL_SKIP_MULTIPLE_OF_5', True)

        with self.assertRaises(ValidationError):
            # Serial number #100 will be rejected by the sample plugin
            item2.serializeStock(1, [100], self.user)

        item2.serializeStock(1, [101], self.user)

        plugin.set_setting('SERIAL_SKIP_MULTIPLE_OF_5', False)

        # Add a test result to the parent *after* serialization
        item2.add_test_result(test_name='abcde')

        self.assertEqual(item2.test_results.count(), 5)

        item3 = StockItem.objects.get(serial=101, part=item2.part)

        self.assertEqual(item3.test_results.count(), 4)

    def test_installed_tests(self):
        """Test test results for stock in stock.

        Or, test "test results" for "stock items" installed "inside" a "stock item"
        """
        # Get a "master" stock item
        item = StockItem.objects.get(pk=105)

        tests = item.testResultMap(include_installed=False)
        self.assertEqual(len(tests), 3)

        # There are no "sub items" installed at this stage
        tests = item.testResultMap(include_installed=False)
        self.assertEqual(len(tests), 3)

        # Create a stock item which is installed *inside* the master item
        sub_item = StockItem.objects.create(
            part=item.part, quantity=1, belongs_to=item, location=None
        )

        # Now, create some test results against the sub item
        # Ensure there is a matching PartTestTemplate
        if template := PartTestTemplate.objects.filter(
            part=item.part, key='firmwareversion'
        ).first():
            pass
        else:
            template = PartTestTemplate.objects.create(
                part=item.part, test_name='Firmware Version', required=True
            )

        # First test is overshadowed by the same test for the parent part
        StockItemTestResult.objects.create(
            stock_item=sub_item,
            template=template,
            date=datetime.datetime.now().date(),
            result=True,
        )

        # Should return the same number of tests as before
        tests = item.testResultMap(include_installed=True)
        self.assertEqual(len(tests), 6)

        if template := PartTestTemplate.objects.filter(
            part=item.part, key='somenewtest'
        ).first():
            pass
        else:
            template = PartTestTemplate.objects.create(
                part=item.part, test_name='Some New Test', required=True
            )

        # Now, add a *unique* test result for the sub item
        StockItemTestResult.objects.create(
            stock_item=sub_item,
            template=template,
            date=datetime.datetime.now().date(),
            result=False,
            value='abcde',
        )

        tests = item.testResultMap(include_installed=True)
        self.assertEqual(len(tests), 7)

        self.assertIn('somenewtest', tests)
        self.assertEqual(sub_item.test_results.count(), 2)

        # Check that asking for test result map for *top item only* still works
        tests = item.testResultMap(include_installed=False)
        self.assertEqual(len(tests), 3)
        self.assertNotIn('somenewtest', tests)

    def test_shared_attachment(self):
        """A file shared by copied test results is only deleted with its last user."""
        items = [
            StockItem.objects.create(part=Part.objects.get(pk=25)) for _ in range(3)
        ]
        items[0].add_test_result(
            test_name='Shared', attachment=ContentFile(b'a', name='shared.txt')
        )
        shared = items[0].test_results.get().attachment.name

        for item in items[1:]:
            item.copyTestResultsFrom(items[0])

        first, last = (item.test_results.get() for item in items[1:])

        def check(action, exists):
            """Perform an action, and check if the shared file still exists."""
            with self.captureOnCommitCallbacks(execute=True):
                action()

            self.assertEqual(default_storage.exists(shared), exists)

        def replace_file(result):
            """Upload a new file against the provided test result."""
            result.attachment = ContentFile(b'b', name='new.txt')
            result.save()

        check(lambda: replace_file(first), True)
        check(items[0].delete, True)
        check(lambda: replace_file(last), False)

        # Files which are not shared are deleted along with the test result
        names = [first.attachment.name, last.attachment.name]
        self.assertTrue(all(map(default_storage.exists, names)))
        check(
            StockItemTestResult.objects.filter(pk__in=[first.pk, last.pk]).delete, False
        )
        self.assertFalse(any(map(default_storage.exists, names)))


class StockLocationTest(InvenTreeTestCase):
    """Tests for the StockLocation model."""

    def test_icon(self):
        """Test stock location icon."""
        # No default icon set
        loc = StockLocation.objects.create(name='Test Location')
        loc_type = StockLocationType.objects.create(
            name='Test Type', icon='ti:cube-send:outline'
        )
        self.assertEqual(loc.icon, '')

        # Set a default icon
        InvenTreeSetting.set_setting(
            'STOCK_LOCATION_DEFAULT_ICON', 'ti:package:outline'
        )
        self.assertEqual(loc.icon, 'ti:package:outline')

        # Assign location type and check that it takes precedence over default icon
        loc.location_type = loc_type
        loc.save()
        self.assertEqual(loc.icon, 'ti:cube-send:outline')

        # Set a custom icon and assert that it takes precedence over all other icons
        loc.icon = 'ti:tag:outline'
        loc.save()
        self.assertEqual(loc.icon, 'ti:tag:outline')
        InvenTreeSetting.set_setting('STOCK_LOCATION_DEFAULT_ICON', '')

        # Test that the icon can be set to None again
        loc.icon = ''
        loc.location_type = None
        loc.save()
        self.assertEqual(loc.icon, '')

    def test_exclude_from_stock(self):
        """Test that stock items in locations with exclude_from_stock=True are excluded from available stock."""
        part = Part.objects.create(
            name='RnD Test Part', description='Part for RnD stock test'
        )
        normal_loc = StockLocation.objects.create(
            name='Warehouse A', exclude_from_stock=False
        )
        rnd_loc = StockLocation.objects.create(name='RnD Lab', exclude_from_stock=True)

        item_normal = StockItem.objects.create(
            part=part, location=normal_loc, quantity=10
        )
        item_rnd = StockItem.objects.create(part=part, location=rnd_loc, quantity=25)

        self.assertTrue(item_normal.in_stock)
        self.assertFalse(item_rnd.in_stock)
        self.assertEqual(part.total_stock, 10)
        self.assertEqual(part.available_stock, 10)

        rnd_loc.exclude_from_stock = False
        rnd_loc.save()
        item_rnd.refresh_from_db()
        self.assertTrue(item_rnd.in_stock)
        self.assertEqual(part.total_stock, 35)
        self.assertEqual(part.available_stock, 35)


class AdminTest(AdminTestCase):
    """Tests for the admin interface integration."""

    def test_admin(self):
        """Test the admin URL."""
        self.helper(model=StockLocationType)


@skipUnlessDBFeature('has_select_for_update')
class StockItemSerialConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for StockItem._create_serial_numbers().

    Uses two real threads (each with its own database connection) to reproduce
    the reported race: two concurrent requests to create a StockItem with the
    *same* serial number for the same Part could both check for conflicts
    before either had committed its bulk_create - producing two StockItem rows
    sharing one (part, serial) pair.

    _create_serial_numbers() now locks (select_for_update, on the Part rows
    covering the relevant scope - see StockItem._lock_serial_numbers()) and
    re-validates for conflicts under that lock before creating anything, and
    a database-level UniqueConstraint on (part, serial) backstops it, so only
    one of two concurrent requests for the same serial number may succeed.
    """

    fixtures = ['users']

    def setUp(self):
        """Create a single trackable Part to create serialized stock against."""
        super().setUp()

        self.part = Part.objects.create(
            name='Concurrency serial part',
            description='Part for serial creation concurrency test',
            trackable=True,
        )

    def test_concurrent_creation_does_not_duplicate_serial(self):
        """Two concurrent requests for the same serial number must not both succeed."""
        start_barrier = threading.Barrier(2, timeout=5)
        errors = []
        results = []

        # Wrap StockItem._lock_serial_numbers() so both threads reach the
        # (real, database-level) row lock at the same time - one wins the
        # lock and proceeds, the other blocks until the winner's transaction
        # completes.
        original_lock_serial_numbers = StockItem._lock_serial_numbers

        def synced_lock_serial_numbers(part, serials):
            start_barrier.wait(timeout=5)
            return original_lock_serial_numbers(part, serials)

        def create():
            try:
                StockItem._create_serial_numbers(['SN-RACE'], part=self.part)
                results.append('ok')
            except ValidationError:
                results.append('rejected')
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                errors.append(exc)
            finally:
                connection.close()

        thread_a = threading.Thread(target=create)
        thread_b = threading.Thread(target=create)

        with mock.patch.object(
            StockItem, '_lock_serial_numbers', synced_lock_serial_numbers
        ):
            thread_a.start()
            thread_b.start()

            thread_a.join(timeout=5)
            thread_b.join(timeout=5)

        self.assertFalse(thread_a.is_alive())
        self.assertFalse(thread_b.is_alive())
        self.assertEqual(errors, [])

        # Exactly one request must have been rejected as a duplicate
        self.assertEqual(sorted(results), ['ok', 'rejected'])

        # The serial number must only have been created once
        self.assertEqual(
            StockItem.objects.filter(part=self.part, serial='SN-RACE').count(), 1
        )


@skipUnlessDBFeature('has_select_for_update')
class StockItemSerialBatchConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for overlapping batch serial creation.

    Extends the single-serial race in StockItemSerialConcurrencyTest to the
    more realistic case of *bulk* serial number creation: three concurrent
    requests, each creating 10 serial numbers, with the requested ranges
    overlapping pairwise (but not all three sharing any single serial):

        A: 1-10
        B: 6-15   (overlaps A on 6-10, and C on 11-15)
        C: 11-20

    Since _create_serial_numbers() creates its whole batch atomically (a
    conflict anywhere in the batch aborts the batch entirely), and A and C do
    not share any serial with each other, exactly one of the following must
    occur:

        - B is rejected, and A and C both succeed in full, or
        - B succeeds in full, and both A and C are rejected

    In neither case can two of the three batches both succeed, and in neither
    case can any serial number be created more than once. Since all three
    batches target the same Part, StockItem._lock_serial_numbers() locks the
    same Part rows for each of them (rather than locking anything specific to
    the requested serials), so the three requests are fully serialized
    against each other regardless of which serials they overlap on.
    """

    fixtures = ['users']

    def setUp(self):
        """Create a single trackable Part to create serialized stock against."""
        super().setUp()

        self.part = Part.objects.create(
            name='Concurrency batch serial part',
            description='Part for batch serial creation concurrency test',
            trackable=True,
        )

    def test_concurrent_overlapping_batches_do_not_duplicate_serials(self):
        """Three concurrent, partially-overlapping batch creation requests must stay consistent."""
        start_barrier = threading.Barrier(3, timeout=10)
        errors = []
        results = {}
        results_lock = threading.Lock()

        # Wrap StockItem._lock_serial_numbers() so all three threads reach the
        # (real, database-level) row locks at the same time, maximising
        # contention across the overlapping sets of serial numbers.
        original_lock_serial_numbers = StockItem._lock_serial_numbers

        def synced_lock_serial_numbers(part, serials):
            start_barrier.wait(timeout=10)
            return original_lock_serial_numbers(part, serials)

        batches = {
            'a': [str(i) for i in range(1, 11)],  # 1-10
            'b': [str(i) for i in range(6, 16)],  # 6-15
            'c': [str(i) for i in range(11, 21)],  # 11-20
        }

        def create(name, serials):
            try:
                StockItem._create_serial_numbers(serials, part=self.part)
                with results_lock:
                    results[name] = 'ok'
            except ValidationError:
                with results_lock:
                    results[name] = 'rejected'
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                with results_lock:
                    errors.append(exc)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=create, args=(name, serials))
            for name, serials in batches.items()
        ]

        with mock.patch.object(
            StockItem, '_lock_serial_numbers', synced_lock_serial_numbers
        ):
            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=10)

        for thread in threads:
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(set(results.keys()), {'a', 'b', 'c'})

        # Batch 'b' overlaps both 'a' and 'c', which do not overlap each
        # other - so either 'b' alone wins, or both 'a' and 'c' win, never
        # any other combination
        ok = {name for name, outcome in results.items() if outcome == 'ok'}
        self.assertIn(ok, [{'b'}, {'a', 'c'}])

        # No serial number was created more than once
        created_serials = list(
            StockItem.objects.filter(part=self.part).values_list('serial', flat=True)
        )
        self.assertEqual(len(created_serials), len(set(created_serials)))

        # The created serials are exactly the union of the winning batches -
        # each successful batch's serials all exist, and (since a rejected
        # batch creates nothing at all) nothing beyond that union exists
        expected_serials = set()
        for name in ok:
            expected_serials.update(batches[name])

        self.assertEqual(set(created_serials), expected_serials)


@skipUnlessDBFeature('has_select_for_update')
class StockItemSerialGloballyUniqueConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for the globally-unique locking path.

    Reproduces the same race as StockItemSerialConcurrencyTest, but with
    SERIAL_NUMBER_GLOBALLY_UNIQUE enabled and the two concurrent requests
    targeting *different* parts (in different variant trees). There is no
    single Part tree covering this scope, so StockItem._lock_serial_numbers()
    instead locks the SERIAL_NUMBER_GLOBALLY_UNIQUE setting's own row - this
    verifies that still serializes the two requests correctly.
    """

    fixtures = ['users']

    def setUp(self):
        """Create two unrelated trackable Parts (in different variant trees)."""
        super().setUp()

        InvenTreeSetting.set_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', True, None)
        self.addCleanup(
            InvenTreeSetting.set_setting, 'SERIAL_NUMBER_GLOBALLY_UNIQUE', False, None
        )

        self.part_a = Part.objects.create(
            name='Globally-unique concurrency part A',
            description='Part A for globally-unique serial concurrency test',
            trackable=True,
        )
        self.part_b = Part.objects.create(
            name='Globally-unique concurrency part B',
            description='Part B for globally-unique serial concurrency test',
            trackable=True,
        )

    def test_concurrent_creation_across_parts_does_not_duplicate_serial(self):
        """Two concurrent requests for different parts must not both succeed."""
        start_barrier = threading.Barrier(2, timeout=5)
        errors = []
        results = {}
        results_lock = threading.Lock()

        original_lock_serial_numbers = StockItem._lock_serial_numbers

        def synced_lock_serial_numbers(part, serials):
            start_barrier.wait(timeout=5)
            return original_lock_serial_numbers(part, serials)

        def create(name, part):
            try:
                StockItem._create_serial_numbers(['SN-RACE'], part=part)
                with results_lock:
                    results[name] = 'ok'
            except ValidationError:
                with results_lock:
                    results[name] = 'rejected'
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                with results_lock:
                    errors.append(exc)
            finally:
                connection.close()

        thread_a = threading.Thread(target=create, args=('a', self.part_a))
        thread_b = threading.Thread(target=create, args=('b', self.part_b))

        with mock.patch.object(
            StockItem, '_lock_serial_numbers', synced_lock_serial_numbers
        ):
            thread_a.start()
            thread_b.start()

            thread_a.join(timeout=5)
            thread_b.join(timeout=5)

        self.assertFalse(thread_a.is_alive())
        self.assertFalse(thread_b.is_alive())
        self.assertEqual(errors, [])

        # Exactly one request must have been rejected as a duplicate, even
        # though the two parts are unrelated
        self.assertEqual(sorted(results.values()), ['ok', 'rejected'])

        # The serial number must only have been created once, across both parts
        self.assertEqual(
            StockItem.objects.filter(
                part__in=[self.part_a, self.part_b], serial='SN-RACE'
            ).count(),
            1,
        )


@skipUnlessDBFeature('has_select_for_update')
class StockItemSerialAPIConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test driven through the real StockItem creation API.

    Same race as StockItemSerialConcurrencyTest, but issued as five
    concurrent HTTP POST requests against the 'api-stock-list' endpoint
    (stock.api.StockList.create()) rather than calling
    StockItem._create_serial_numbers() directly - this exercises the full
    view/serializer stack (permission checks, serial number extraction,
    pre-validation) under concurrency, not just the locking primitive itself.
    """

    fixtures = ['users']

    def setUp(self):
        """Create a superuser and a single trackable Part to create serialized stock against."""
        super().setUp()

        self.user = get_user_model().objects.get(username='sue_the_superuser')

        self.part = Part.objects.create(
            name='API concurrency serial part',
            description='Part for API serial creation concurrency test',
            trackable=True,
        )

    def test_concurrent_api_creation_does_not_duplicate_serial(self):
        """Five concurrent API requests for the same serial number must not all succeed."""
        n_threads = 5
        start_barrier = threading.Barrier(n_threads, timeout=10)
        errors = []
        results = []
        results_lock = threading.Lock()

        url = reverse('api-stock-list')

        # Wrap StockItem._lock_serial_numbers() so all five threads reach the
        # (real, database-level) row lock at the same time, regardless of how
        # long each request takes to reach that point.
        original_lock_serial_numbers = StockItem._lock_serial_numbers

        def synced_lock_serial_numbers(part, serials):
            start_barrier.wait(timeout=10)
            return original_lock_serial_numbers(part, serials)

        def create():
            client = APIClient()
            client.force_authenticate(user=self.user)

            try:
                response = client.post(
                    url,
                    {
                        'part': self.part.pk,
                        'quantity': 1,
                        'serial_numbers': 'SN-API-RACE',
                    },
                    format='json',
                )
                with results_lock:
                    results.append(response.status_code)
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                with results_lock:
                    errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=create) for _ in range(n_threads)]

        with mock.patch.object(
            StockItem, '_lock_serial_numbers', synced_lock_serial_numbers
        ):
            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=15)

        for thread in threads:
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])

        # Exactly one request must have succeeded; the rest must have been
        # rejected as duplicates
        self.assertEqual(results.count(201), 1)
        self.assertEqual(results.count(400), n_threads - 1)

        # The serial number must only have been created once
        self.assertEqual(
            StockItem.objects.filter(part=self.part, serial='SN-API-RACE').count(), 1
        )


@skipUnlessDBFeature('has_select_for_update')
class StockItemInstallConcurrencyTest(TransactionTestCase):
    """Two assemblies must not consume the same stock."""

    fixtures = ['users']

    def setUp(self):
        """Create two assemblies that accept the same component."""
        super().setUp()
        self.user = get_user_model().objects.get(username='sue_the_superuser')
        assembly = Part.objects.create(name='Assembly', assembly=True, trackable=True)
        self.component = Part.objects.create(name='Component', trackable=True)
        BomItem.objects.create(part=assembly, sub_part=self.component, quantity=1)
        self.parents = [
            StockItem.objects.create(part=assembly, serial=serial, quantity=1)
            for serial in ('A', 'B')
        ]
        # Initialize the setting before both requests try to read it for the first time.
        InvenTreeSetting.get_setting_object(
            'STOCK_ENFORCE_BOM_INSTALLATION', cache=False
        )

    def install_concurrently(self, stock, quantity):
        """Let both requests finish validation before either starts saving."""
        from stock.serializers import InstallStockItemSerializer

        ready = threading.Barrier(2, timeout=10)
        save = InstallStockItemSerializer.save

        def synchronized_save(serializer):
            ready.wait()
            return save(serializer)

        def install(parent):
            client = APIClient()
            client.force_authenticate(user=self.user)
            try:
                return client.post(
                    reverse('api-stock-item-install', kwargs={'pk': parent.pk}),
                    {'stock_item': stock.pk, 'quantity': quantity},
                    format='json',
                )
            finally:
                connection.close()

        with (
            mock.patch.object(InstallStockItemSerializer, 'save', synchronized_save),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            responses = list(pool.map(install, self.parents))

        self.assertCountEqual(
            [response.status_code for response in responses],
            [201, 400],
            msg=[(response.status_code, response.data) for response in responses],
        )
        winner = 0 if responses[0].status_code == 201 else 1
        return self.parents[winner], responses[1 - winner].data

    def test_concurrent_serial_installation(self):
        """A serialized component must stay with the assembly that installed it."""
        stock = StockItem.objects.create(part=self.component, serial='C', quantity=1)
        parent, errors = self.install_concurrently(stock, 1)
        stock.refresh_from_db()
        self.assertEqual(stock.belongs_to_id, parent.pk)
        self.assertIn('stock_item', errors)

    def test_concurrent_partial_installation(self):
        """The second request must not silently install fewer units than requested."""
        stock = StockItem.objects.create(part=self.component, batch='B1', quantity=10)
        parent, errors = self.install_concurrently(stock, 7)
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, 3)
        installed = StockItem.objects.get(belongs_to__in=self.parents)
        self.assertEqual(installed.quantity, 7)
        self.assertEqual(installed.belongs_to_id, parent.pk)
        self.assertIn('quantity', errors)


@skipUnlessDBFeature('has_select_for_update')
class StockItemTakeStockConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for StockItem.take_stock().

    Uses two real threads (each with its own database connection) to reproduce
    a reported race: take_stock() capped the requested removal quantity
    against self.quantity *before* calling lock_quantity() (which locks the
    row and refreshes self.quantity from the database). Two concurrent
    full-quantity removal requests against the same StockItem, each starting
    from its own (initially correct, but potentially stale by the time the
    lock is acquired) in-memory copy, could both cap to the same amount - the
    first to acquire the lock removes it all, and the second, upon acquiring
    the lock, would find nothing left, but would still record a phantom
    removal in the stock history and report success.

    take_stock() now performs the cap *after* lock_quantity() has refreshed
    self.quantity, so the loser of the race is correctly capped to zero and
    rejects the request instead of recording a phantom removal.
    """

    fixtures = ['users']

    def setUp(self):
        """Create a single StockItem with just enough quantity for one removal."""
        super().setUp()

        self.user = get_user_model().objects.get(pk=1)

        self.part = Part.objects.create(
            name='Take stock concurrency part',
            description='Part for take_stock concurrency test',
        )

        self.item = StockItem.objects.create(
            part=self.part, quantity=10, delete_on_deplete=False
        )

    def test_concurrent_take_stock_does_not_phantom_remove(self):
        """Two concurrent full-quantity removals must not both report success."""
        start_barrier = threading.Barrier(2, timeout=5)
        errors = []
        results = []
        results_lock = threading.Lock()

        # Wrap StockItem.lock_quantity() so both threads reach the (real,
        # database-level) row lock at the same time - one wins the lock and
        # proceeds, the other blocks until the winner's transaction completes.
        original_lock_quantity = StockItem.lock_quantity

        def synced_lock_quantity(self_item):
            start_barrier.wait(timeout=5)
            return original_lock_quantity(self_item)

        def take_stock():
            try:
                # Each thread works from its own in-memory copy, fetched
                # before either has removed anything - mirroring a real
                # request handler that loads the item, then races another.
                item = StockItem.objects.get(pk=self.item.pk)
                result = item.take_stock(10, self.user)
                with results_lock:
                    results.append(result)
            except Exception as exc:  # pragma: no cover - surfaced via errors list
                with results_lock:
                    errors.append(exc)
            finally:
                connection.close()

        thread_a = threading.Thread(target=take_stock)
        thread_b = threading.Thread(target=take_stock)

        with mock.patch.object(StockItem, 'lock_quantity', synced_lock_quantity):
            thread_a.start()
            thread_b.start()

            thread_a.join(timeout=5)
            thread_b.join(timeout=5)

        self.assertFalse(thread_a.is_alive())
        self.assertFalse(thread_b.is_alive())
        self.assertEqual(errors, [])

        # Exactly one removal must have succeeded; the other must have been
        # rejected (nothing left to remove) rather than reporting a phantom
        # success
        self.assertEqual(sorted(results), [False, True])

        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 0)

        # No phantom removal may appear in the tracking history: the total
        # recorded 'removed' amount must not exceed the quantity that
        # actually existed
        total_removed = sum(
            (entry.additional_data or {}).get('deltas', {}).get('removed', 0)
            for entry in stock_events(self.item)
        )
        self.assertEqual(total_removed, 10)
