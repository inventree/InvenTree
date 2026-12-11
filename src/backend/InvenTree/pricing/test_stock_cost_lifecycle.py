"""Tests for stock item cost data across the stock item lifecycle.

Covers the business logic which creates, copies or combines stock item cost entries:
splitting, serializing, merging, disassembly and shipping.
"""

import collections
from decimal import Decimal

from django.contrib.auth.models import User

from djmoney.money import Money

from company.models import Company
from order.models import (
    SalesOrder,
    SalesOrderAllocation,
    SalesOrderLineItem,
    SalesOrderShipment,
)
from part.models import BomItem, Part
from pricing.models import CostSource, StockItemCost, StockItemCostEntry
from pricing.status_codes import CostType
from pricing.test_stock_cost import StockItemCostTestBase
from stock.models import StockItem


class StockItemCostLifecycleBase(StockItemCostTestBase):
    """Base class with helpers for creating stock items with cost data."""

    def make_item(self, quantity=100, part=None, **kwargs):
        """Create a new stock item."""
        return StockItem.objects.create(
            part=part or self.item.part, quantity=quantity, **kwargs
        )

    def add_cost(self, item, cost_type=CostType.PURCHASE, **kwargs):
        """Add a (manual) cost entry against a stock item."""
        return StockItemCostEntry.objects.create_cost(
            item, cost_type, kwargs.pop('source', CostSource.MANUAL), **kwargs
        )

    def entry_values(self, item) -> list:
        """Return the comparable values of each cost entry for a stock item."""
        return [
            (
                entry.cost_type,
                entry.source,
                entry.currency,
                entry.min_cost,
                entry.max_cost,
                entry.converted_currency,
                entry.converted_min_cost,
                entry.converted_max_cost,
                entry.user_id,
                entry.notes,
                entry.source_data,
            )
            for entry in item.cost_entries.order_by('cost_type', 'pk')
        ]

    def assertSummary(self, item, min_cost, max_cost):
        """Check the cost summary of a stock item."""
        summary = StockItemCost.objects.get(stock_item=item)
        self.assertEqual(summary.currency, 'USD')
        self.assertAlmostEqual(summary.min_cost, Decimal(min_cost), places=4)
        self.assertAlmostEqual(summary.max_cost, Decimal(max_cost), places=4)


class CopyCostTests(StockItemCostLifecycleBase):
    """Cost entries are copied when a stock item is duplicated."""

    def test_copy_costs(self):
        """Entries are copied verbatim (including converted values), and summaries created."""
        self.generate_exchange_rates()

        user = User.objects.create(username='copier')
        source = self.make_item()

        self.add_cost(source, min_cost=Money(10, 'USD'), user=user)
        self.add_cost(
            source,
            CostType.LANDED,
            min_cost=Money(3, 'AUD'),
            max_cost=Money(6, 'AUD'),
            source_data={'invoice': 'INV-1'},
            notes='Freight',
        )

        # The exchange rate changes - copied entries must *not* be reconverted
        self.clear_rate_cache()
        from djmoney.contrib.exchange.models import Rate

        Rate.objects.filter(currency='AUD').update(value=3)

        targets = [self.make_item(), self.make_item()]

        created = StockItemCostEntry.objects.copy_costs([
            (source, targets[0]),
            (source.pk, targets[1].pk),
            (source, source),
        ])

        self.assertEqual(len(created), 4)

        for target in targets:
            self.assertEqual(self.entry_values(target), self.entry_values(source))
            self.assertSummary(target, 12, 14)

        # The source is unchanged (copying onto itself is ignored)
        self.assertEqual(source.cost_entries.count(), 2)

        # Copying from an item without costs removes any (stale) summary
        empty = self.make_item()
        stale = self.make_item()
        StockItemCost.objects.create(stock_item=stale, currency='USD')

        self.assertEqual(StockItemCostEntry.objects.copy_costs([(empty, stale)]), [])
        self.assertFalse(StockItemCost.objects.filter(stock_item=stale).exists())

        with self.assertRaises(ValueError):
            StockItemCostEntry.objects.copy_costs([(source, StockItem())])

    def test_split(self):
        """A split stock item carries the same unit cost."""
        item = self.make_item(quantity=100)
        self.add_cost(item, min_cost=Money(4, 'USD'), max_cost=Money(5, 'USD'))

        new_item = item.splitStock(30, user=None)

        self.assertEqual(new_item.quantity, 30)
        self.assertEqual(self.entry_values(new_item), self.entry_values(item))
        self.assertSummary(new_item, 4, 5)
        self.assertSummary(item, 4, 5)

    def test_serialize(self):
        """Each serialized stock item carries the same unit cost."""
        part = Part.objects.create(
            name='Serialized part', description='A trackable part', trackable=True
        )

        item = self.make_item(quantity=10, part=part)
        self.add_cost(item, min_cost=Money(7, 'USD'))

        items = item.serializeStock(3, ['S1', 'S2', 'S3'], user=None)

        self.assertEqual(len(items), 3)

        for serialized in items:
            self.assertEqual(self.entry_values(serialized), self.entry_values(item))
            self.assertSummary(serialized, 7, 7)

    def test_ship_partial_allocation(self):
        """Stock split off when shipping a sales order carries the same unit cost."""
        part = Part.objects.create(name='Salable', description='Salable', salable=True)
        customer = Company.objects.create(name='Customer', is_customer=True)

        item = self.make_item(quantity=100, part=part)
        self.add_cost(item, min_cost=Money(2, 'USD'))

        order = SalesOrder.objects.create(customer=customer, reference='SO-COST')
        shipment = SalesOrderShipment.objects.create(order=order, reference='1')
        line = SalesOrderLineItem.objects.create(order=order, part=part, quantity=30)

        SalesOrderAllocation.objects.create(
            line=line, shipment=shipment, item=item, quantity=30
        )

        shipment.complete_allocations(SalesOrderAllocation.objects.filter(line=line))

        shipped = StockItem.objects.get(parent=item, sales_order=order)
        self.assertEqual(shipped.quantity, 30)
        self.assertEqual(self.entry_values(shipped), self.entry_values(item))
        self.assertSummary(shipped, 2, 2)

    def test_ship_multiple_sources(self):
        """Each split-off item carries the cost of its *own* source item.

        Regression test: the split-off items are bulk created, and matched back to their
        source items by position - so a mismatch would copy the wrong cost data.
        """
        part = Part.objects.create(name='Salable', description='Salable', salable=True)
        customer = Company.objects.create(name='Customer', is_customer=True)

        items = [self.make_item(quantity=100, part=part) for _ in range(4)]

        for idx, item in enumerate(items):
            self.add_cost(item, min_cost=Money(idx + 1, 'USD'))

        order = SalesOrder.objects.create(customer=customer, reference='SO-COST-2')
        shipment = SalesOrderShipment.objects.create(order=order, reference='1')
        line = SalesOrderLineItem.objects.create(order=order, part=part, quantity=40)

        # Allocated in an order which does not match the stock item (primary key) order
        for item in [items[2], items[0], items[3], items[1]]:
            SalesOrderAllocation.objects.create(
                line=line, shipment=shipment, item=item, quantity=10
            )

        shipment.complete_allocations(SalesOrderAllocation.objects.filter(line=line))

        for idx, item in enumerate(items):
            shipped = StockItem.objects.get(parent=item, sales_order=order)
            self.assertEqual(shipped.quantity, 10)
            self.assertEqual(self.entry_values(shipped), self.entry_values(item))
            self.assertSummary(shipped, idx + 1, idx + 1)


class MergeCostTests(StockItemCostLifecycleBase):
    """Merging stock items combines their cost data."""

    def test_merge_weighted_average(self):
        """One weighted-average entry is created per cost type."""
        a = self.make_item(quantity=10)
        b = self.make_item(quantity=30)
        c = self.make_item(quantity=10)

        self.add_cost(a, min_cost=Money(5, 'USD'))
        self.add_cost(a, CostType.LANDED, min_cost=Money(1, 'USD'))
        self.add_cost(b, min_cost=Money(7, 'USD'), max_cost=Money(9, 'USD'))

        old_entries = list(
            StockItemCostEntry.objects.filter(stock_item__in=[a, b]).values_list(
                'pk', flat=True
            )
        )

        purchase_entries = list(
            StockItemCostEntry.objects.filter(
                stock_item__in=[a, b], cost_type=CostType.PURCHASE
            ).values_list('pk', flat=True)
        )

        # Note: the merged items are deleted (losing their primary key)
        merged_pks = sorted([a.pk, b.pk])

        # 'c' has no cost data (unknown cost) - excluded from the weighting
        a.merge_stock_items([b, c])

        a.refresh_from_db()
        self.assertEqual(a.quantity, 50)

        entries = {entry.cost_type: entry for entry in a.cost_entries.all()}
        self.assertEqual(set(entries.keys()), {CostType.PURCHASE, CostType.LANDED})

        # PURCHASE: (5 x 10 + 7 x 30) / 40 = 6.5 ; (5 x 10 + 9 x 30) / 40 = 8
        purchase = entries[CostType.PURCHASE]
        self.assertEqual(purchase.source, CostSource.MERGE)
        self.assertEqual(purchase.currency, 'USD')
        self.assertEqual(purchase.min_cost, Decimal('6.5'))
        self.assertEqual(purchase.max_cost, Decimal('8'))

        self.assertEqual(purchase.source_data['merged_items'], merged_pks)
        # The original entries are recorded against the merged entry
        self.assertEqual(
            sorted(e['pk'] for e in purchase.source_data['entries']),
            sorted(purchase_entries),
        )

        # LANDED: (1 x 10 + 0 x 30) / 40 = 0.25
        landed = entries[CostType.LANDED]
        self.assertEqual(landed.min_cost, Decimal('0.25'))
        self.assertEqual(landed.max_cost, Decimal('0.25'))

        self.assertSummary(a, '6.75', '8.25')

        # The original entries no longer exist
        self.assertFalse(StockItemCostEntry.objects.filter(pk__in=old_entries).exists())

    def merged_entries(self, item) -> dict:
        """Return the merged entries of a stock item, keyed by (cost type, currency)."""
        entries = {(e.cost_type, e.currency): e for e in item.cost_entries.all()}

        for entry in entries.values():
            self.assertEqual(entry.source, CostSource.MERGE)

        return entries

    def test_merge_mixed_currencies(self):
        """Mixed currencies produce one entry per currency - nothing is converted or excluded.

        Regression test: entries without an exchange rate were excluded from the average,
        while their stock item still counted towards the total quantity. The merged entry
        understated the cost, and was stored as a complete (converted) cost.
        """
        self.generate_exchange_rates()

        a = self.make_item(quantity=10)
        b = self.make_item(quantity=10)
        c = self.make_item(quantity=20)

        self.add_cost(a, min_cost=Money(10, 'USD'))

        # 15 AUD = 10 USD
        self.add_cost(b, min_cost=Money(15, 'AUD'))

        # No exchange rate available for JPY
        jpy = self.add_cost(c, min_cost=Money(1000, 'JPY'))
        self.assertIsNone(jpy.converted_min_cost)

        a.merge_stock_items([b, c])

        entries = self.merged_entries(a)

        self.assertEqual(
            set(entries.keys()),
            {
                (CostType.PURCHASE, 'USD'),
                (CostType.PURCHASE, 'AUD'),
                (CostType.PURCHASE, 'JPY'),
            },
        )

        # Each currency is averaged over the total quantity (40), in that currency
        # USD: 10 x 10 / 40 = 2.5 ; AUD: 15 x 10 / 40 = 3.75 ; JPY: 1000 x 20 / 40 = 500
        usd = entries[CostType.PURCHASE, 'USD']
        aud = entries[CostType.PURCHASE, 'AUD']
        jpy = entries[CostType.PURCHASE, 'JPY']

        self.assertEqual(usd.min_cost, Decimal('2.5'))
        self.assertEqual(aud.min_cost, Decimal('3.75'))
        self.assertEqual(jpy.min_cost, Decimal(500))

        # Each merged entry records only its own original entries
        self.assertEqual([e['currency'] for e in jpy.source_data['entries']], ['JPY'])
        self.assertNotIn('excluded_entries', jpy.source_data)

        # The JPY entry cannot be converted - it is kept, and the summary is incomplete
        self.assertIsNone(jpy.converted_min_cost)

        summary = StockItemCost.objects.get(stock_item=a)
        self.assertEqual(summary.min_cost, Decimal(5))
        self.assertEqual(summary.max_cost, Decimal(5))
        self.assertTrue(summary.incomplete)

    def test_merge_preserves_total_cost(self):
        """The total cost of the merged stock items is preserved exactly, per currency."""
        items = [self.make_item(quantity=q) for q in (3, 7, 11)]

        costs = [
            (items[0], CostType.PURCHASE, 'USD', '1.10', '1.30'),
            (items[0], CostType.LANDED, 'GBP', '0.20', '0.20'),
            (items[1], CostType.PURCHASE, 'USD', '0.95', '1.05'),
            (items[1], CostType.PURCHASE, 'CNY', '6.00', '7.00'),
            (items[2], CostType.LANDED, 'GBP', '0.05', '0.15'),
            (items[2], CostType.FEES, 'JPY', '12', '12'),
        ]

        totals = collections.defaultdict(lambda: [Decimal(0), Decimal(0)])

        for item, cost_type, currency, low, high in costs:
            self.add_cost(
                item,
                cost_type,
                min_cost=Money(low, currency),
                max_cost=Money(high, currency),
            )
            totals[cost_type, currency][0] += Decimal(low) * item.quantity
            totals[cost_type, currency][1] += Decimal(high) * item.quantity

        items[0].merge_stock_items(items[1:])
        items[0].refresh_from_db()

        total_quantity = Decimal(items[0].quantity)
        self.assertEqual(total_quantity, 21)

        entries = self.merged_entries(items[0])
        self.assertEqual(set(entries.keys()), set(totals.keys()))

        for key, (low, high) in totals.items():
            entry = entries[key]
            self.assertAlmostEqual(entry.min_cost * total_quantity, low, places=4)
            self.assertAlmostEqual(entry.max_cost * total_quantity, high, places=4)

    def test_merge_unconvertible_cost_type(self):
        """A cost type with no convertible entries is kept (not dropped).

        Regression test: when no entry of a cost type had a usable converted value,
        the cost type was skipped entirely - and the original entries were deleted along
        with the merged stock items, losing the cost (and any record of it).
        """
        # No exchange rates are available at all
        a = self.make_item(quantity=10)
        b = self.make_item(quantity=30)

        self.add_cost(a, CostType.LANDED, min_cost=Money(7, 'CNY'))
        self.add_cost(b, CostType.LANDED, min_cost=Money(300, 'JPY'))
        self.add_cost(b, CostType.PURCHASE, min_cost=Money(2, 'USD'))

        a.merge_stock_items([b])

        entries = self.merged_entries(a)

        self.assertEqual(
            set(entries.keys()),
            {
                (CostType.LANDED, 'CNY'),
                (CostType.LANDED, 'JPY'),
                (CostType.PURCHASE, 'USD'),
            },
        )

        # CNY: 7 x 10 / 40 = 1.75 ; JPY: 300 x 30 / 40 = 225 ; USD: 2 x 30 / 40 = 1.5
        self.assertEqual(entries[CostType.LANDED, 'CNY'].min_cost, Decimal('1.75'))
        self.assertEqual(entries[CostType.LANDED, 'JPY'].min_cost, Decimal(225))
        self.assertEqual(entries[CostType.PURCHASE, 'USD'].min_cost, Decimal('1.5'))

        # The original values are recorded against the merged entries
        self.assertEqual(
            entries[CostType.LANDED, 'JPY'].source_data['entries'][0]['min_cost'],
            '300.000000',
        )

        # The summary only includes the USD cost, and is incomplete
        summary = StockItemCost.objects.get(stock_item=a)
        self.assertEqual(summary.min_cost, Decimal('1.5'))
        self.assertTrue(summary.incomplete)

    def test_merge_date(self):
        """A merged entry is dated as the newest of the original entries (not 'now')."""
        from datetime import timedelta

        from django.utils import timezone

        a = self.make_item(quantity=10)
        b = self.make_item(quantity=10)

        old = self.add_cost(a, min_cost=Money(4, 'USD'))
        newer = self.add_cost(b, min_cost=Money(6, 'USD'))
        landed = self.add_cost(b, CostType.LANDED, min_cost=Money(1, 'USD'))

        dates = {
            old.pk: timezone.now() - timedelta(days=200),
            newer.pk: timezone.now() - timedelta(days=50),
            landed.pk: timezone.now() - timedelta(days=500),
        }

        for pk, date in dates.items():
            StockItemCostEntry.objects.filter(pk=pk).update(date=date)

        a.merge_stock_items([b])

        entries = self.merged_entries(a)

        # Each merged entry takes the newest date of its own original entries
        self.assertEqual(entries[CostType.PURCHASE, 'USD'].date, dates[newer.pk])
        self.assertEqual(entries[CostType.LANDED, 'USD'].date, dates[landed.pk])

    def test_merge_single_currency(self):
        """A cost type with a single (non default) currency is averaged in that currency."""
        a = self.make_item(quantity=10)
        b = self.make_item(quantity=30)

        # No exchange rates are required
        self.add_cost(a, min_cost=Money(4, 'AUD'))
        self.add_cost(b, min_cost=Money(8, 'AUD'))

        a.merge_stock_items([b])

        entry = a.cost_entries.get()
        self.assertEqual(entry.currency, 'AUD')
        self.assertEqual(entry.min_cost, Decimal(7))

    def test_merge_target_only(self):
        """If only the target has cost data, its entries are left untouched."""
        a = self.make_item(quantity=10)
        b = self.make_item(quantity=10)

        entry = self.add_cost(a, min_cost=Money(5, 'USD'))

        a.merge_stock_items([b])

        self.assertEqual(list(a.cost_entries.all()), [entry])
        self.assertSummary(a, 5, 5)


class DisassemblyCostTests(StockItemCostLifecycleBase):
    """Cost entries recorded when disassembling a stock item.

    - Explicit (per line) unit costs are recorded as provided
    - The remaining cost of the assembly is allocated across the other lines,
      weighted by part pricing - only if pricing is available for *every* such line
    - All entries use the MATERIAL cost type
    """

    def setUp(self):
        """Create an assembly with two components."""
        super().setUp()

        self.assembly = Part.objects.create(
            name='Assembly', description='An assembly', assembly=True
        )

        self.components = [
            Part.objects.create(name=f'Component {idx}', description='A component')
            for idx in range(2)
        ]

        self.bom_items = [
            BomItem.objects.create(part=self.assembly, sub_part=component, quantity=1)
            for component in self.components
        ]

    def set_pricing(self, part, min_price, max_price=None):
        """Set the (overall) pricing data for a part."""
        pricing = part.pricing
        pricing.override_min = Money(min_price, 'USD')
        pricing.override_max = Money(max_price or min_price, 'USD')
        pricing.save()

        self.assertEqual(part.pricing.overall_min.amount, min_price)

    def disassemble(self, item, lines, user=None):
        """Disassemble 2 units of the provided item."""
        return item.disassemble(
            2, [{'bom_item': bom_item, **line} for bom_item, line in lines], user=user
        )

    def assertDecimals(self, values: list, expected: list):
        """Check a list of (string) decimal values recorded in the source data."""
        self.assertEqual(
            [Decimal(value) for value in values], [Decimal(e) for e in expected]
        )

    def assertEntry(self, item, min_cost, max_cost, allocation):
        """Check the (single) disassembly cost entry for a component."""
        entry = item.cost_entries.get()

        self.assertEqual(entry.cost_type, CostType.MATERIAL)
        self.assertEqual(entry.source, CostSource.DISASSEMBLY)
        self.assertAlmostEqual(float(entry.min_cost), float(min_cost), places=5)
        self.assertAlmostEqual(float(entry.max_cost), float(max_cost), places=5)
        self.assertEqual(entry.source_data['allocation'], allocation)

        # The cost summary of the component matches its (single) entry
        if entry.currency == 'USD':
            self.assertSummary(item, Decimal(str(min_cost)), Decimal(str(max_cost)))

        return entry

    def assertNoCost(self, item):
        """Check that a component has no cost entries (and no cost summary)."""
        self.assertFalse(item.cost_entries.exists())
        self.assertFalse(StockItemCost.objects.filter(stock_item=item).exists())

    def test_allocated_from_pricing(self):
        """The cost of the disassembled units is apportioned using part pricing."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'), max_cost=Money(12, 'USD'))

        # Weights: 4 x 1 = 4 and 6 x 2 = 12 (1/4 and 3/4 of the total)
        self.set_pricing(self.components[0], 1)
        self.set_pricing(self.components[1], 1, 3)

        components = self.disassemble(
            item,
            [
                (self.bom_items[0], {'quantity': 4}),
                (self.bom_items[1], {'quantity': 6}),
            ],
        )

        # Total cost = 2 x 10 (min) / 2 x 12 (max)
        entry = self.assertEntry(components[0], 20 / 4 / 4, 24 / 4 / 4, 'pricing')
        self.assertEntry(components[1], 20 * 3 / 4 / 6, 24 * 3 / 4 / 6, 'pricing')

        self.assertEqual(entry.source_data['stock_item'], item.pk)
        self.assertDecimals(entry.source_data['allocated_cost'], [20, 24])

        # The cost range (estimate) of the assembly carries through
        self.assertSummary(components[0], '1.25', '1.5')

    def test_missing_pricing(self):
        """No cost is allocated unless pricing is available for every line."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))

        # Pricing for only one of the two components
        self.set_pricing(self.components[0], 1)

        components = self.disassemble(
            item,
            [
                (self.bom_items[0], {'quantity': 4}),
                (self.bom_items[1], {'quantity': 6}),
            ],
        )

        for component in components:
            self.assertNoCost(component)

    def test_no_cost_data(self):
        """Components of an assembly without cost data have no cost entries."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.set_pricing(self.components[0], 1)

        components = self.disassemble(item, [(self.bom_items[0], {'quantity': 4})])

        self.assertNoCost(components[0])

    def test_explicit_costs(self):
        """Explicit unit costs are recorded (no 'pricing' role is required)."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))

        lines = [
            (self.bom_items[0], {'quantity': 4, 'unit_cost': Money(3, 'USD')}),
            (self.bom_items[1], {'quantity': 6, 'unit_cost': Money(1, 'USD')}),
        ]

        # Explicit costs do not require any pricing data
        components = self.disassemble(item, lines)

        for component, cost in zip(components, [3, 1], strict=True):
            self.assertEntry(component, cost, cost, 'explicit')

        # No 'pricing' role is required - the cost is part of the stock operation
        user = User.objects.create(username='no-pricing')

        item = self.make_item(quantity=5, part=self.assembly)

        components = self.disassemble(item, lines, user=user)

        for component, cost in zip(components, [3, 1], strict=True):
            entry = self.assertEntry(component, cost, cost, 'explicit')
            self.assertEqual(entry.user, user)

    def test_explicit_and_allocated(self):
        """The remaining cost (after explicit costs) is allocated across the other lines."""
        self.generate_exchange_rates()

        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'), max_cost=Money(12, 'USD'))

        # Only the line *without* an explicit cost requires pricing data
        self.set_pricing(self.components[1], 1)

        # 4 x 1.5 AUD = 6 AUD = 4 USD
        components = self.disassemble(
            item,
            [
                (self.bom_items[0], {'quantity': 4, 'unit_cost': Money('1.5', 'AUD')}),
                (self.bom_items[1], {'quantity': 6}),
            ],
        )

        entry = components[0].cost_entries.get()
        self.assertEqual(entry.currency, 'AUD')
        self.assertEqual(entry.min_cost, Decimal('1.5'))

        # 1.5 AUD = 1 USD
        self.assertSummary(components[0], 1, 1)

        # Remaining cost: 20 - 4 = 16 (min) / 24 - 4 = 20 (max), across 6 units
        entry = self.assertEntry(components[1], 16 / 6, 20 / 6, 'pricing')
        self.assertDecimals([entry.source_data['explicit_cost']], [4])
        self.assertDecimals(entry.source_data['allocated_cost'], [16, 20])

    def test_explicit_without_pricing(self):
        """Lines without an explicit cost (or pricing data) have no cost recorded."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))

        components = self.disassemble(
            item,
            [
                (self.bom_items[0], {'quantity': 4, 'unit_cost': Money(1, 'USD')}),
                (self.bom_items[1], {'quantity': 6}),
            ],
        )

        self.assertEntry(components[0], 1, 1, 'explicit')
        self.assertNoCost(components[1])

    def test_explicit_exceeds_cost(self):
        """Nothing is allocated if the explicit costs exceed the cost of the assembly."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))
        self.set_pricing(self.components[1], 1)

        # 4 x 5 = 20 USD (the entire cost of the disassembled units)
        components = self.disassemble(
            item,
            [
                (self.bom_items[0], {'quantity': 4, 'unit_cost': Money(5, 'USD')}),
                (self.bom_items[1], {'quantity': 6}),
            ],
        )

        self.assertEntry(components[0], 5, 5, 'explicit')
        self.assertNoCost(components[1])

    def test_installed_items_deducted(self):
        """The cost of installed items is deducted from the allocated cost."""
        item = self.make_item(quantity=2, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))

        self.set_pricing(self.components[0], 1)
        self.set_pricing(self.components[1], 1)

        # An installed item (2 x 3 USD) for the first component
        installed = self.make_item(quantity=2, part=self.components[0])
        installed.belongs_to = item
        installed.save()
        self.add_cost(installed, min_cost=Money(3, 'USD'))

        # 2 x 10 USD - 2 x 3 USD = 14 USD remaining
        components = item.disassemble(
            2,
            [
                {'bom_item': self.bom_items[0], 'quantity': 4},
                {'bom_item': self.bom_items[1], 'quantity': 2},
            ],
            user=None,
        )

        installed.refresh_from_db()
        self.assertIsNone(installed.belongs_to)

        # The installed item keeps its own cost
        entry = installed.cost_entries.get()
        self.assertEqual(entry.cost_type, CostType.PURCHASE)
        self.assertEqual(entry.min_cost, 3)
        self.assertSummary(installed, 3, 3)

        # Two new items (2 units each, equal pricing) share the remaining 14 USD
        created = [c for c in components if c.pk != installed.pk]
        self.assertEqual(len(created), 2)

        for component in created:
            self.assertEqual(component.quantity, 2)
            entry = self.assertEntry(component, '3.5', '3.5', 'pricing')
            self.assertDecimals(entry.source_data['installed_cost'], [6, 6])

    def test_installed_items_exceed_cost(self):
        """Nothing is allocated if installed items account for the entire cost."""
        item = self.make_item(quantity=1, part=self.assembly)
        self.add_cost(item, min_cost=Money(5, 'USD'))
        self.set_pricing(self.components[1], 1)

        installed = self.make_item(quantity=1, part=self.components[0])
        installed.belongs_to = item
        installed.save()
        self.add_cost(installed, min_cost=Money(8, 'USD'))

        components = item.disassemble(
            1,
            [
                {'bom_item': self.bom_items[0], 'quantity': 1},
                {'bom_item': self.bom_items[1], 'quantity': 1},
            ],
            user=None,
        )

        created = [c for c in components if c.pk != installed.pk]
        self.assertEqual(len(created), 1)
        self.assertNoCost(created[0])

    def test_incomplete_assembly_cost(self):
        """Nothing is allocated if the cost of the disassembled item is incomplete."""
        item = self.make_item(quantity=5, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))

        # No exchange rate for JPY - the summary of the assembly is incomplete
        self.add_cost(item, CostType.LANDED, min_cost=Money(1000, 'JPY'))
        self.assertTrue(StockItemCost.objects.get(stock_item=item).incomplete)

        self.set_pricing(self.components[0], 1)
        self.set_pricing(self.components[1], 1)

        components = self.disassemble(
            item,
            [
                (self.bom_items[0], {'quantity': 4}),
                (self.bom_items[1], {'quantity': 6}),
            ],
        )

        for component in components:
            self.assertNoCost(component)

    def test_incomplete_installed_cost(self):
        """Nothing is allocated if the cost of an installed item is incomplete."""
        item = self.make_item(quantity=1, part=self.assembly)
        self.add_cost(item, min_cost=Money(20, 'USD'))
        self.set_pricing(self.components[1], 1)

        installed = self.make_item(quantity=1, part=self.components[0])
        installed.belongs_to = item
        installed.save()
        self.add_cost(installed, min_cost=Money(3, 'USD'))
        self.add_cost(installed, CostType.LANDED, min_cost=Money(1000, 'JPY'))

        components = item.disassemble(
            1,
            [
                {'bom_item': self.bom_items[0], 'quantity': 1},
                {'bom_item': self.bom_items[1], 'quantity': 1},
            ],
            user=None,
        )

        created = [c for c in components if c.pk != installed.pk]
        self.assertEqual(len(created), 1)
        self.assertNoCost(created[0])

    def install(self, item, part, quantity=1, min_cost=None, max_cost=None):
        """Install a new stock item (with an optional cost range) into another item."""
        installed = self.make_item(quantity=quantity, part=part)
        installed.belongs_to = item
        installed.save()

        if min_cost is not None or max_cost is not None:
            self.add_cost(
                installed,
                min_cost=None if min_cost is None else Money(min_cost, 'USD'),
                max_cost=None if max_cost is None else Money(max_cost, 'USD'),
            )

        return installed

    def disassemble_installed(self, item, quantity, lines, installed):
        """Disassemble an item with installed items, and return the *created* components."""
        components = item.disassemble(
            quantity,
            [{'bom_item': bom_item, **line} for bom_item, line in lines],
            user=None,
        )

        return [c for c in components if c.pk not in {i.pk for i in installed}]

    def test_installed_range_wider_than_assembly(self):
        """An installed cost range wider than the assembly range (regression test).

        Subtracting matching bounds - ($10 - $12) less ($1 - $8) - gives ($9 - $4),
        a minimum above the maximum, which failed validation and rolled back the
        entire disassembly. Interval subtraction gives ($2 - $11).
        """
        item = self.make_item(quantity=1, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'), max_cost=Money(12, 'USD'))
        self.set_pricing(self.components[1], 1)

        installed = self.install(item, self.components[0], min_cost=1, max_cost=8)

        created = self.disassemble_installed(
            item,
            1,
            [
                (self.bom_items[0], {'quantity': 1}),
                (self.bom_items[1], {'quantity': 1}),
            ],
            [installed],
        )

        self.assertEqual(len(created), 1)

        entry = self.assertEntry(created[0], 2, 11, 'pricing')
        self.assertDecimals(entry.source_data['installed_cost'], [1, 8])
        self.assertDecimals(entry.source_data['allocated_cost'], [2, 11])

        # The disassembly completed - the installed item was removed from the assembly
        installed.refresh_from_db()
        self.assertIsNone(installed.belongs_to)
        self.assertSummary(installed, 1, 8)

    def test_installed_range_single_value_assembly(self):
        """An installed cost range, deducted from an assembly with a single unit cost."""
        item = self.make_item(quantity=2, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'))
        self.set_pricing(self.components[1], 1)

        # 2 units at 1 - 3 USD = 2 - 6 USD
        installed = self.install(
            item, self.components[0], quantity=2, min_cost=1, max_cost=3
        )

        created = self.disassemble_installed(
            item,
            2,
            [
                (self.bom_items[0], {'quantity': 2}),
                (self.bom_items[1], {'quantity': 4}),
            ],
            [installed],
        )

        # Remaining: (20 - 6) to (20 - 2) = 14 - 18 USD, across 4 units
        entry = self.assertEntry(created[0], '3.5', '4.5', 'pricing')
        self.assertDecimals(entry.source_data['installed_cost'], [2, 6])
        self.assertDecimals(entry.source_data['allocated_cost'], [14, 18])

    def test_installed_range_minimum_floored(self):
        """The remaining minimum is floored at zero, while the maximum remains positive."""
        item = self.make_item(quantity=1, part=self.assembly)
        self.add_cost(item, min_cost=Money(5, 'USD'), max_cost=Money(20, 'USD'))
        self.set_pricing(self.components[1], 1)

        installed = self.install(item, self.components[0], min_cost=1, max_cost=8)

        created = self.disassemble_installed(
            item,
            1,
            [
                (self.bom_items[0], {'quantity': 1}),
                (self.bom_items[1], {'quantity': 1}),
            ],
            [installed],
        )

        # (5 - 8) floored at 0, to (20 - 1) = 19
        self.assertEntry(created[0], 0, 19, 'pricing')

    def test_installed_range_exceeds_cost(self):
        """Nothing is allocated if even the minimum installed cost exceeds the maximum cost."""
        item = self.make_item(quantity=1, part=self.assembly)
        self.add_cost(item, min_cost=Money(5, 'USD'), max_cost=Money(6, 'USD'))
        self.set_pricing(self.components[1], 1)

        installed = self.install(item, self.components[0], min_cost=7, max_cost=9)

        created = self.disassemble_installed(
            item,
            1,
            [
                (self.bom_items[0], {'quantity': 1}),
                (self.bom_items[1], {'quantity': 1}),
            ],
            [installed],
        )

        self.assertNoCost(created[0])

    def test_installed_range_and_explicit(self):
        """Installed cost ranges and explicit costs are both deducted."""
        third = Part.objects.create(name='Component 2', description='A component')
        bom_item = BomItem.objects.create(
            part=self.assembly, sub_part=third, quantity=1
        )

        item = self.make_item(quantity=2, part=self.assembly)
        self.add_cost(item, min_cost=Money(10, 'USD'), max_cost=Money(15, 'USD'))
        self.set_pricing(third, 1)

        # Installed: 2 units at 1 - 2 USD = 2 - 4 USD
        installed = self.install(
            item, self.components[0], quantity=2, min_cost=1, max_cost=2
        )

        created = self.disassemble_installed(
            item,
            2,
            [
                (self.bom_items[0], {'quantity': 2}),
                # Explicit: 2 x 3 USD = 6 USD
                (self.bom_items[1], {'quantity': 2, 'unit_cost': Money(3, 'USD')}),
                (bom_item, {'quantity': 4}),
            ],
            [installed],
        )

        self.assertEqual(len(created), 2)
        explicit, automatic = sorted(
            created, key=lambda c: c.part_id != self.components[1].pk
        )

        self.assertEntry(explicit, 3, 3, 'explicit')

        # Remaining: (20 - 4 - 6) to (30 - 2 - 6) = 10 - 22 USD, across 4 units
        entry = self.assertEntry(automatic, '2.5', '5.5', 'pricing')
        self.assertDecimals(entry.source_data['installed_cost'], [2, 4])
        self.assertDecimals([entry.source_data['explicit_cost']], [6])
        self.assertDecimals(entry.source_data['allocated_cost'], [10, 22])

    def test_cost_pool_bounds(self):
        """The remaining cost range is valid (min <= max) for any combination of ranges."""
        from types import SimpleNamespace

        # (assembly min, max, quantity), [(installed min, max, qty)], explicit total,
        # expected (remaining min, max) - or None if nothing remains
        cases = [
            ((10, 12, 1), [(1, 8, 1)], 0, (2, 11)),
            ((10, 12, 1), [(1, 1, 1)], 0, (9, 11)),
            ((10, 10, 1), [(1, 8, 1)], 0, (2, 9)),
            ((10, 12, 2), [(1, 8, 1)], 0, (12, 23)),
            ((10, 12, 2), [(1, 3, 2)], 0, (14, 22)),
            ((10, 12, 2), [(1, 2, 1), (2, 5, 1)], 0, (13, 21)),
            ((10, 12, 1), [(1, 8, 1)], 1, (1, 10)),
            ((10, 12, 1), [(3, 5, 1)], 4, (1, 5)),
            ((5, 20, 1), [(1, 8, 1)], 0, (0, 19)),
            ((5, 6, 1), [(7, 9, 1)], 0, None),
            ((5, 6, 1), [(1, 2, 1)], 5, None),
            ((10, 12, 1), [], 0, (10, 12)),
            ((10, 12, 1), [], 11, (0, 1)),
        ]

        for (
            min_cost,
            max_cost,
            quantity,
        ), installed_costs, explicit, expected in cases:
            with self.subTest(
                assembly=(min_cost, max_cost, quantity),
                installed=installed_costs,
                explicit=explicit,
            ):
                item = self.make_item(quantity=quantity, part=self.assembly)
                self.add_cost(
                    item,
                    min_cost=Money(min_cost, 'USD'),
                    max_cost=Money(max_cost, 'USD'),
                )

                installed = [
                    self.install(item, self.components[0], qty, low, high)
                    for low, high, qty in installed_costs
                ]

                lines = (
                    [
                        (
                            {'unit_cost': Money(explicit, 'USD')},
                            SimpleNamespace(quantity=1),
                        )
                    ]
                    if explicit
                    else []
                )

                pool = item.disassembly_cost_pool(quantity, installed, lines)

                if expected is None:
                    self.assertIsNone(pool)
                    continue

                self.assertIsNotNone(pool)
                self.assertLessEqual(pool['remaining_min'], pool['remaining_max'])
                self.assertEqual(pool['remaining_min'], Decimal(expected[0]))
                self.assertEqual(pool['remaining_max'], Decimal(expected[1]))


class StocktakeCostTests(StockItemCostLifecycleBase):
    """Stocktake values stock items using their recorded unit cost."""

    def test_stocktake_value(self):
        """The stock value is calculated from the cost summary of each stock item."""
        from common.settings import set_global_setting
        from part.models import PartStocktake
        from part.stocktake import perform_stocktake

        set_global_setting('STOCKTAKE_ENABLE', True)
        self.generate_exchange_rates()

        part = Part.objects.create(name='Valued part', description='A part')

        a = self.make_item(quantity=10, part=part)
        self.add_cost(a, min_cost=Money(2, 'USD'), max_cost=Money(3, 'USD'))

        # 15 AUD = 10 USD
        b = self.make_item(quantity=5, part=part)
        self.add_cost(b, min_cost=Money(15, 'AUD'))

        # No recorded cost (and no part pricing) - no contribution
        self.make_item(quantity=4, part=part)

        perform_stocktake(part_id=part.pk)

        stocktake = PartStocktake.objects.get(part=part)

        self.assertEqual(stocktake.item_count, 3)
        self.assertEqual(stocktake.quantity, 19)

        # min: 10 x 2 + 5 x 10 = 70 ; max: 10 x 3 + 5 x 10 = 80
        self.assertAlmostEqual(stocktake.cost_min.amount, Decimal(70), places=4)
        self.assertAlmostEqual(stocktake.cost_max.amount, Decimal(80), places=4)
        self.assertEqual(str(stocktake.cost_min.currency), 'USD')

    def test_stocktake_incomplete(self):
        """A stock item with an incomplete cost is valued using part pricing.

        Regression test: the partial (converted) cost of a stock item with an
        unconvertible cost entry was used as its full unit cost.
        """
        from common.settings import set_global_setting
        from part.models import PartStocktake
        from part.stocktake import perform_stocktake, stock_item_unit_cost

        set_global_setting('STOCKTAKE_ENABLE', True)
        self.generate_exchange_rates()

        part = Part.objects.create(name='Valued part', description='A part')

        pricing = part.pricing
        pricing.override_min = Money(7, 'USD')
        pricing.override_max = Money(7, 'USD')
        pricing.save()

        # Complete cost: 2 USD
        a = self.make_item(quantity=10, part=part)
        self.add_cost(a, min_cost=Money(2, 'USD'))

        # Incomplete cost: 1 USD + 1000 JPY (no exchange rate)
        b = self.make_item(quantity=5, part=part)
        self.add_cost(b, min_cost=Money(1, 'USD'))
        self.add_cost(b, CostType.LANDED, min_cost=Money(1000, 'JPY'))

        summary = StockItemCost.objects.get(stock_item=b)
        self.assertTrue(summary.incomplete)
        self.assertEqual(summary.min_cost, Decimal(1))

        # By default, the (partial) unit cost is returned
        b.refresh_from_db()
        self.assertEqual(stock_item_unit_cost(b), (Money(1, 'USD'), Money(1, 'USD')))
        self.assertIsNone(stock_item_unit_cost(b, allow_incomplete=False))

        a.refresh_from_db()
        self.assertEqual(
            stock_item_unit_cost(a, allow_incomplete=False),
            (Money(2, 'USD'), Money(2, 'USD')),
        )

        perform_stocktake(part_id=part.pk)

        stocktake = PartStocktake.objects.get(part=part)

        # 10 x 2 (recorded cost) + 5 x 7 (part pricing - not the partial cost of 1)
        self.assertAlmostEqual(stocktake.cost_min.amount, Decimal(55), places=4)
        self.assertAlmostEqual(stocktake.cost_max.amount, Decimal(55), places=4)
