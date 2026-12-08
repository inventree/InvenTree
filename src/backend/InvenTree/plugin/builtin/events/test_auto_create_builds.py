"""Unit tests for the AutoCreateBuildsPlugin."""

from decimal import Decimal

from build.models import Build, BuildItem
from build.status_codes import BuildStatus
from common.settings import set_global_setting
from company.models import Company
from InvenTree.unit_test import InvenTreeTestCase
from order.models import SalesOrder, SalesOrderLineItem
from part.models import BomItem, Part
from plugin import registry
from stock.models import StockItem


class AutoCreateBuildsTest(InvenTreeTestCase):
    """Tests for automatically creating child build orders."""

    @classmethod
    def setUpTestData(cls):
        """Create a multi-level assembly tree.

        top -> sub_1 (x0.5) -> sub_2 (x2) -> sub_3 (x1)
        """
        super().setUpTestData()

        # Changing plugin state forces a registry reload - do it once per class
        registry.set_plugin_state('autocreatebuilds', True)

        cls.top = Part.objects.create(name='Top', description='Top', assembly=True)
        cls.sub_1 = Part.objects.create(
            name='Sub 1', description='Sub 1', assembly=True, component=True
        )
        cls.sub_2 = Part.objects.create(
            name='Sub 2', description='Sub 2', assembly=True, component=True
        )
        cls.sub_3 = Part.objects.create(
            name='Sub 3', description='Sub 3', assembly=True, component=True
        )

        BomItem.objects.create(part=cls.top, sub_part=cls.sub_1, quantity=0.5)
        BomItem.objects.create(part=cls.sub_1, sub_part=cls.sub_2, quantity=2)
        BomItem.objects.create(part=cls.sub_2, sub_part=cls.sub_3, quantity=1)

    def setUp(self):
        """Activate the plugin and create a top-level build order."""
        super().setUp()

        self.plugin = registry.get_plugin('autocreatebuilds')

        self.build = Build.objects.create(
            part=self.top, quantity=3, status=BuildStatus.PRODUCTION, title='Top build'
        )

    def set_depth(self, depth: int):
        """Set the cascade depth for the plugin."""
        self.plugin.set_setting('CASCADE_DEPTH', depth)

    def set_cap(self, cap: bool):
        """Set whether the plugin caps the build quantity."""
        self.plugin.set_setting('CAP_BUILD_QUANTITY', cap)

    def set_merge(self, merge: bool):
        """Set whether the plugin merges into existing pending builds."""
        self.plugin.set_setting('MERGE_BUILDS', merge)

    def run_plugin(self, build=None):
        """Run the plugin against the top-level build, executing any cascaded tasks."""
        build = build or self.build

        with self.captureOnCommitCallbacks(execute=True):
            self.plugin.create_child_builds(build.pk, self.plugin.get_cascade_depth())

    def quantity(self, build) -> int:
        """Return the current quantity of the provided build."""
        build.refresh_from_db()
        return build.quantity

    def test_default_depth(self):
        """With the default depth, only direct children are created."""
        self.assertEqual(self.plugin.get_cascade_depth(), 1)

        self.run_plugin()

        children = self.build.children.all()
        self.assertEqual(children.count(), 1)

        child = children.first()
        self.assertEqual(child.part, self.sub_1)
        self.assertEqual(child.status, BuildStatus.PENDING)

        # 3 x 0.5 = 1.5, rounded up
        self.assertEqual(child.quantity, 2)

        self.assertEqual(child.children.count(), 0)
        self.assertEqual(Build.objects.count(), 2)

    def test_cascade(self):
        """Child builds are cascaded down to the configured depth."""
        self.set_depth(2)
        self.run_plugin()

        child = self.build.children.get()
        grandchild = child.children.get()

        self.assertEqual(grandchild.part, self.sub_2)
        self.assertEqual(grandchild.quantity, 4)
        self.assertEqual(grandchild.children.count(), 0)

        # Increasing the depth extends the existing tree
        self.set_depth(5)
        self.run_plugin()

        great_grandchild = grandchild.children.get()
        self.assertEqual(great_grandchild.part, self.sub_3)
        self.assertEqual(great_grandchild.quantity, 4)

        self.assertEqual(Build.objects.count(), 4)

    def test_idempotent(self):
        """Running the plugin multiple times does not create duplicate builds."""
        self.set_depth(3)

        for _ in range(3):
            self.run_plugin()

        self.assertEqual(Build.objects.count(), 4)

        for part in [self.sub_1, self.sub_2, self.sub_3]:
            self.assertEqual(Build.objects.filter(part=part).count(), 1)

    def test_sufficient_stock(self):
        """No child build is created if there is sufficient stock."""
        StockItem.objects.create(part=self.sub_1, quantity=Decimal(10))

        self.set_depth(3)
        self.run_plugin()

        self.assertEqual(self.build.children.count(), 0)
        self.assertEqual(Build.objects.count(), 1)

    def test_inactive_build(self):
        """No child builds are created for an inactive build order."""
        self.build.status = BuildStatus.CANCELLED
        self.build.save()

        self.run_plugin()

        self.assertEqual(self.build.children.count(), 0)

    def test_validation_error(self):
        """A sub-assembly which fails validation is skipped."""
        set_global_setting('BUILDORDER_REQUIRE_ACTIVE_PART', True)

        self.sub_1.active = False
        self.sub_1.save()

        self.run_plugin()

        self.assertEqual(self.build.children.count(), 0)

    def test_other_build_demand(self):
        """Demand from other active build orders is included in the calculation."""
        # Another (unallocated) build order which also requires sub_1
        Build.objects.create(
            part=self.top, quantity=4, status=BuildStatus.PENDING, title='Other build'
        )

        self.set_cap(False)
        self.run_plugin()

        # (3 x 0.5) + (4 x 0.5) = 3.5, rounded up
        self.assertEqual(self.build.children.get().quantity, 4)

    def test_sales_order_demand(self):
        """Demand from open sales orders is included in the calculation."""
        customer = Company.objects.create(name='Customer', is_customer=True)
        order = SalesOrder.objects.create(customer=customer)
        SalesOrderLineItem.objects.create(order=order, part=self.sub_1, quantity=5)

        self.set_cap(False)
        self.run_plugin()

        # (3 x 0.5) + 5 = 6.5, rounded up
        self.assertEqual(self.build.children.get().quantity, 7)

    def test_allocated_stock(self):
        """Allocated stock is not counted twice against the demand."""
        item = StockItem.objects.create(part=self.sub_1, quantity=Decimal(10))

        other = Build.objects.create(
            part=self.top, quantity=20, status=BuildStatus.PENDING, title='Other build'
        )

        BuildItem.objects.create(
            build_line=other.build_lines.get(), stock_item=item, quantity=10
        )

        self.set_cap(False)
        self.run_plugin()

        # (3 x 0.5) + (20 x 0.5) - 10 in stock = 1.5, rounded up
        self.assertEqual(self.build.children.get().quantity, 2)

    def test_existing_production(self):
        """Quantity already in production offsets demand from other orders."""
        Build.objects.create(
            part=self.top, quantity=4, status=BuildStatus.PENDING, title='Other build'
        )

        Build.objects.create(
            part=self.sub_1, quantity=3, status=BuildStatus.PENDING, title='Sub build'
        )

        self.set_cap(False)
        self.run_plugin()

        # (3 x 0.5) + (4 x 0.5) - 3 in production = 0.5, rounded up
        self.assertEqual(self.build.children.get().quantity, 1)

    def test_cap_default(self):
        """By default, the build quantity is capped to the parent build requirement."""
        self.assertTrue(self.plugin.get_cap_quantity())

        customer = Company.objects.create(name='Customer', is_customer=True)
        order = SalesOrder.objects.create(customer=customer)
        SalesOrderLineItem.objects.create(order=order, part=self.sub_1, quantity=50)

        self.run_plugin()

        # Total shortfall is 51.5, but this build only requires 1.5
        self.assertEqual(self.build.children.get().quantity, 2)

    def test_cap_partial(self):
        """A shortfall smaller than the parent build requirement is not increased."""
        StockItem.objects.create(part=self.sub_1, quantity=Decimal(3))

        Build.objects.create(
            part=self.top, quantity=4, status=BuildStatus.PENDING, title='Other build'
        )

        self.run_plugin()

        # (3 x 0.5) + (4 x 0.5) - 3 in stock = 0.5 (less than the 1.5 required here)
        self.assertEqual(self.build.children.get().quantity, 1)

    def test_merge_default(self):
        """By default, a new child build is created even if a pending build exists."""
        self.assertFalse(self.plugin.get_merge_builds())

        pending = Build.objects.create(
            part=self.sub_1, quantity=1, status=BuildStatus.PENDING, title='Pending'
        )

        self.run_plugin()

        # Shortfall of 1.5 - 1 (pending) = 0.5, rounded up
        self.assertEqual(self.build.children.get().quantity, 1)
        self.assertEqual(self.quantity(pending), 1)

    def test_merge(self):
        """The required quantity is merged into the most recent pending build."""
        self.set_merge(True)

        older = Build.objects.create(
            part=self.sub_1, quantity=1, status=BuildStatus.PENDING, title='Older'
        )
        newer = Build.objects.create(
            part=self.sub_1, quantity=1, status=BuildStatus.PENDING, title='Newer'
        )

        # Builds which are not pending are not merged into
        Build.objects.create(
            part=self.sub_1, quantity=1, status=BuildStatus.PRODUCTION, title='Active'
        )

        self.build.quantity = 10
        self.build.save()

        self.run_plugin()

        # Shortfall of (10 x 0.5) - 3 (in production) = 2
        self.assertEqual(self.build.children.count(), 0)
        self.assertEqual(self.quantity(newer), 3)
        self.assertEqual(self.quantity(older), 1)

        # Re-running the plugin does not merge the quantity again
        self.run_plugin()
        self.assertEqual(self.quantity(newer), 3)
        self.assertEqual(Build.objects.filter(part=self.sub_1).count(), 3)

    def test_merge_no_pending(self):
        """A new child build is created if there is no pending build to merge into."""
        self.set_merge(True)

        self.run_plugin()

        self.assertEqual(self.build.children.get().quantity, 2)

    def test_merge_cascade_unprocessed(self):
        """The entire merged build is processed, if it has not been processed before."""
        self.set_merge(True)
        self.set_depth(2)

        pending = Build.objects.create(
            part=self.sub_1, quantity=1, status=BuildStatus.PENDING, title='Pending'
        )

        self.run_plugin()

        # Shortfall of 1.5 - 1 (pending) = 0.5, rounded up
        self.assertEqual(self.quantity(pending), 2)
        self.assertEqual(self.build.children.count(), 0)

        # A child build is created for the entire merged build (2 x 2)
        child = pending.children.get()
        self.assertEqual(child.part, self.sub_2)
        self.assertEqual(child.quantity, 4)

    def test_merge_cascade(self):
        """Merged quantities are propagated down through previously processed builds."""
        self.set_depth(3)
        self.run_plugin()

        sub_1_build = self.build.children.get()
        sub_2_build = sub_1_build.children.get()
        sub_3_build = sub_2_build.children.get()

        self.assertEqual(sub_1_build.quantity, 2)
        self.assertEqual(sub_2_build.quantity, 4)
        self.assertEqual(sub_3_build.quantity, 4)

        # A second top-level build, which merges into the existing tree
        self.set_merge(True)

        other = Build.objects.create(
            part=self.top, quantity=4, status=BuildStatus.PRODUCTION, title='Other'
        )

        for _ in range(2):
            # Running multiple times does not merge the quantities again
            self.run_plugin(other)

            self.assertEqual(other.children.count(), 0)
            self.assertEqual(Build.objects.count(), 5)

            # Shortfall of (3 x 0.5) + (4 x 0.5) - 2 (in production) = 1.5 -> 2
            self.assertEqual(self.quantity(sub_1_build), 4)

            # The additional 2 x sub_1 requires an additional 4 x sub_2
            self.assertEqual(self.quantity(sub_2_build), 8)
            self.assertEqual(self.quantity(sub_3_build), 8)
