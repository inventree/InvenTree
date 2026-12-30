"""Unit tests for the BomItem model."""

import hashlib
from decimal import Decimal
from unittest import mock

import django.core.exceptions as django_exceptions
from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

import build.models
import part.filters
import stock.models
from common.settings import set_global_setting

from .models import BomItem, BomItemSubstitute, Part


class BomItemTest(TestCase):
    """Class for unit testing BomItem model."""

    fixtures = [
        'category',
        'part',
        'location',
        'bom',
        'company',
        'supplier_part',
        'part_pricebreaks',
        'price_breaks',
    ]

    def setUp(self):
        """Create initial data."""
        super().setUp()

        self.bob = Part.objects.get(id=100)
        self.orphan = Part.objects.get(name='Orphan')
        self.r1 = Part.objects.get(name='R_2K2_0805')

    def test_str(self):
        """Test the string representation of a BOMItem."""
        b = BomItem.objects.get(id=1)
        self.assertEqual(str(b), '10 x M2x4 LPHS to make BOB | Bob | A2')

    def test_has_bom(self):
        """Test the has_bom attribute."""
        self.assertFalse(self.orphan.has_bom)
        self.assertTrue(self.bob.has_bom)

        self.assertEqual(self.bob.bom_count, 4)

    def test_in_bom(self):
        """Test BOM aggregation."""
        parts = self.bob.getRequiredParts()

        self.assertIn(self.orphan, parts)

        # A direct match only needs an existence check.
        with self.assertNumQueries(1):
            self.assertTrue(self.bob.check_if_part_in_bom(self.orphan))

    def test_bom_substitute_query_count(self):
        """Adding a BOM line with a substitute should not add lookup queries."""
        assembly = Part.objects.create(name='Assembly', assembly=True)
        first = BomItem.objects.create(part=assembly, sub_part=self.r1, quantity=1)
        alternate = Part.objects.create(name='Alternate resistor', component=True)
        BomItemSubstitute.objects.create(bom_item=first, part=alternate)

        with CaptureQueriesContext(connection) as queries:
            self.assertTrue(assembly.check_if_part_in_bom(alternate))

        second = BomItem.objects.create(part=assembly, sub_part=self.orphan, quantity=1)
        other = Part.objects.create(name='Alternate component', component=True)
        BomItemSubstitute.objects.create(bom_item=second, part=other)

        with self.assertNumQueries(len(queries)):
            self.assertTrue(assembly.check_if_part_in_bom(other))

        unrelated = Part.objects.create(name='Unrelated part', component=True)
        self.assertFalse(assembly.check_if_part_in_bom(unrelated))

    def test_used_in(self):
        """Test that the 'used_in_count' attribute is calculated correctly."""
        self.assertEqual(self.bob.used_in_count, 1)
        self.assertEqual(self.orphan.used_in_count, 1)

    def test_self_reference(self):
        """Test that we get an appropriate error when we create a BomItem which points to itself."""
        with self.assertRaises(django_exceptions.ValidationError):
            # A validation error should be raised here
            item = BomItem.objects.create(part=self.bob, sub_part=self.bob, quantity=7)
            item.clean()  # pragma: no cover

    def test_integer_quantity(self):
        """Test integer validation for BomItem."""
        p = Part.objects.create(
            name='test', description='part description', component=True, trackable=True
        )

        # Creation of a BOMItem with a non-integer quantity of a trackable Part should fail
        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=self.bob, sub_part=p, quantity=21.7)

        # But with an integer quantity, should be fine
        BomItem.objects.create(part=self.bob, sub_part=p, quantity=21)

    def test_attrition(self):
        """Test that BOM line attrition values are calculated correctly."""
        item = BomItem.objects.get(part=100, sub_part=50)

        item.quantity = 300
        item.attrition = 5  # 5% attrition

        # Calculate total required quantity
        # Quantity = 300 (+ 5%)
        # Get quantity required to build B = 10
        # Q * B = 3000 + 5% = 3150
        n = item.get_required_quantity(10)

        self.assertEqual(n, 3150)

    def test_setup_quantity(self):
        """Test the 'setup_quantity' attribute."""
        item = BomItem.objects.get(pk=4)

        # Default is 0
        self.assertEqual(item.setup_quantity, 0)
        self.assertEqual(item.get_required_quantity(1), 3)
        self.assertEqual(item.get_required_quantity(10), 30)

        item.setup_quantity = 5
        item.save()

        # Now the required quantity should include the setup quantity
        self.assertEqual(item.get_required_quantity(1), 8)  # 3 + 5 = 8
        self.assertEqual(item.get_required_quantity(10), 35)  # 30 + 5 = 35

        # Setup quantity can be excluded from the calculation
        self.assertEqual(item.get_required_quantity(1, include_setup=False), 3)
        self.assertEqual(item.get_required_quantity(10, include_setup=False), 30)

    def test_required_quantity_input_types(self):
        """Test that get_required_quantity accepts int, float and Decimal inputs."""
        item = BomItem.objects.get(pk=4)

        for value, expected in [
            (10, Decimal('30')),
            (Decimal('2.5'), Decimal('7.5')),
            (2.5, Decimal('7.5')),
            (0.1, Decimal('0.3')),
        ]:
            result = item.get_required_quantity(value)
            self.assertIsInstance(result, Decimal)
            self.assertEqual(result, expected)

    def test_round_up(self):
        """Test the 'rounding_multiple' attribute."""
        item = BomItem.objects.get(pk=4)

        # Default is null
        self.assertIsNone(item.rounding_multiple)
        self.assertEqual(item.get_required_quantity(1), 3)  # 3 x 1 = 3
        self.assertEqual(item.get_required_quantity(10), 30)  # 3 x 10 = 30
        self.assertEqual(item.get_required_quantity(25), 75)  # 3 x 25 = 75

        # Set a round-up multiple
        item.rounding_multiple = 17
        item.save()

        # Now the required quantity should be rounded up to the nearest multiple of 17
        self.assertEqual(
            item.get_required_quantity(1), 17
        )  # 3 x 1 = 3, rounded up to nearest multiple of 17
        self.assertEqual(
            item.get_required_quantity(2), 17
        )  # 3 x 2 = 6, rounded up to nearest multiple of 17
        self.assertEqual(
            item.get_required_quantity(5), 17
        )  # 3 x 5 = 15, rounded up to nearest multiple of 17
        self.assertEqual(
            item.get_required_quantity(10), 34
        )  # 3 x 10 = 30, rounded up to nearest multiple of 17
        self.assertEqual(
            item.get_required_quantity(100), 306
        )  # 3 x 100 = 300, rounded up to nearest multiple of 17

        # The rounded value must remain a Decimal (not a float)
        self.assertIsInstance(item.get_required_quantity(10), Decimal)

        # Next, let's create a new Build order
        bo = build.models.Build.objects.create(
            part=item.part, quantity=21, reference='BO-9999', title='Test Build Order'
        )

        # Build line items have been auto created
        lines = bo.build_lines.all().filter(bom_item=item)
        self.assertEqual(lines.count(), 1)
        line = lines.first()

        self.assertEqual(
            line.quantity, 68
        )  # 3 x 21 = 63, rounded up to nearest multiple of 17

    def test_item_hash(self):
        """Test BOM item hash encoding."""
        item = BomItem.objects.get(part=100, sub_part=50)

        h1 = item.get_item_hash()

        # Change data - the hash must change
        item.quantity += 1

        h2 = item.get_item_hash()

        item.validate_hash()

        self.assertNotEqual(h1, h2)

    def test_substitutes(self):
        """Tests for BOM item substitutes."""
        # We will make some substitute parts for the "orphan" part
        bom_item = BomItem.objects.get(part=self.bob, sub_part=self.orphan)

        # No substitute parts available
        self.assertEqual(bom_item.substitutes.count(), 0)

        subs = []

        for ii in range(5):
            # Create a new part
            sub_part = Part.objects.create(
                name=f'Orphan {ii}',
                description='A substitute part for the orphan part',
                component=True,
                is_template=False,
                assembly=False,
            )

            subs.append(sub_part)

            # Link it as a substitute part
            BomItemSubstitute.objects.create(bom_item=bom_item, part=sub_part)

            # Try to link it again (this should fail as it is a duplicate substitute)
            with self.assertRaises(django_exceptions.ValidationError):
                with transaction.atomic():
                    BomItemSubstitute.objects.create(bom_item=bom_item, part=sub_part)

        # There should be now 5 substitute parts available
        self.assertEqual(bom_item.substitutes.count(), 5)

        # Try to create a substitute which points to the same sub-part (should fail)
        with self.assertRaises(django_exceptions.ValidationError):
            BomItemSubstitute.objects.create(bom_item=bom_item, part=self.orphan)

        # Remove one substitute part
        bom_item.substitutes.last().delete()

        self.assertEqual(bom_item.substitutes.count(), 4)

        for sub in subs:
            sub.active = False
            sub.save()
            sub.delete()

        # The substitution links should have been automatically removed
        self.assertEqual(bom_item.substitutes.count(), 0)

    def test_consumable(self):
        """Tests for the 'consumable' BomItem field."""
        # Create an assembly part
        assembly = Part.objects.create(
            name='An assembly', description='Made with parts', assembly=True
        )

        # No BOM information initially
        self.assertEqual(assembly.can_build, 0)

        # Create some component items
        c1 = Part.objects.create(
            name='C1', description='Part C1 - this is just the part description'
        )
        c2 = Part.objects.create(
            name='C2', description='Part C2 - this is just the part description'
        )
        c3 = Part.objects.create(
            name='C3', description='Part C3 - this is just the part description'
        )
        c4 = Part.objects.create(
            name='C4', description='Part C4 - this is just the part description'
        )

        for p in [c1, c2, c3, c4]:
            # Ensure we have stock
            stock.models.StockItem.objects.create(part=p, quantity=1000)

        # Create some BOM items
        BomItem.objects.create(part=assembly, sub_part=c1, quantity=10)

        self.assertEqual(assembly.can_build, 100)

        BomItem.objects.create(part=assembly, sub_part=c2, quantity=50, consumable=True)

        # A 'consumable' BomItem does not alter the can_build calculation
        self.assertEqual(assembly.can_build, 100)

        BomItem.objects.create(part=assembly, sub_part=c3, quantity=50)

        self.assertEqual(assembly.can_build, 20)

        # Mark 'c4' as consumable at the *part* level (not the BOM line itself)
        c4.consumable = True
        c4.save()

        bom_item_c4 = BomItem.objects.create(part=assembly, sub_part=c4, quantity=200)

        # The raw BomItem field is unset, but the part is marked as consumable
        self.assertFalse(bom_item_c4.consumable)
        self.assertTrue(bom_item_c4.is_consumable)

        # A BomItem which is consumable via its part does not alter the can_build calculation
        self.assertEqual(assembly.can_build, 20)

    def test_consumable_filter(self):
        """Tests for the BomItem.consumable_filter() helper method."""
        assembly = Part.objects.create(
            name='Another assembly', description='Made with parts', assembly=True
        )

        c1 = Part.objects.create(name='D1', description='Not consumable')
        c2 = Part.objects.create(name='D2', description='Consumable BOM line')
        c3 = Part.objects.create(
            name='D3', description='Consumable part', consumable=True
        )

        bom_item_1 = BomItem.objects.create(part=assembly, sub_part=c1, quantity=1)
        bom_item_2 = BomItem.objects.create(
            part=assembly, sub_part=c2, quantity=1, consumable=True
        )
        bom_item_3 = BomItem.objects.create(part=assembly, sub_part=c3, quantity=1)

        consumable_items = set(
            BomItem.objects.filter(BomItem.consumable_filter(consumable=True))
        )
        non_consumable_items = set(
            BomItem.objects.filter(BomItem.consumable_filter(consumable=False))
        )

        self.assertIn(bom_item_2, consumable_items)
        self.assertIn(bom_item_3, consumable_items)
        self.assertNotIn(bom_item_1, consumable_items)

        self.assertIn(bom_item_1, non_consumable_items)
        self.assertNotIn(bom_item_2, non_consumable_items)
        self.assertNotIn(bom_item_3, non_consumable_items)

    def test_metadata(self):
        """Unit tests for the metadata field."""
        for model in [BomItem]:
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

    def test_invalid_bom(self):
        """Test that ValidationError is correctly raised for an invalid BOM item."""
        # First test: A BOM item which points to itself
        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=self.bob, sub_part=self.bob, quantity=1)

        # Second test: A recursive BOM
        part_a = Part.objects.create(
            name='Part A',
            description='A part which is called A',
            assembly=True,
            is_template=True,
            component=True,
        )
        part_b = Part.objects.create(
            name='Part B',
            description='A part which is called B',
            assembly=True,
            component=True,
        )
        part_c = Part.objects.create(
            name='Part C',
            description='A part which is called C',
            assembly=True,
            component=True,
        )

        BomItem.objects.create(part=part_a, sub_part=part_b, quantity=10)
        BomItem.objects.create(part=part_b, sub_part=part_c, quantity=10)

        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=part_c, sub_part=part_a, quantity=10)

        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=part_c, sub_part=part_b, quantity=10)

        # Third test: A recursive BOM with a variant part
        part_v = Part.objects.create(
            name='Part V',
            description='A part which is called V',
            variant_of=part_a,
            assembly=True,
            component=True,
        )

        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=part_a, sub_part=part_v, quantity=10)

        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=part_v, sub_part=part_a, quantity=10)

    def test_bom_unrelated_root_parts(self):
        """Unrelated top-level parts created in succession can be added to each other's BOM.

        Regression test: ordered (by name) insertion of a new root Part shifted the tree_id
        of following trees in the database, leaving instances held in memory with a stale
        tree_id - which could match the new part's tree_id, falsely flagging the BOM as recursive.
        """
        # Part 'Y' is inserted directly before Part 'Z' when ordered by name
        part_z = Part.objects.create(
            name='zzzz assembly', description='Z', assembly=True, component=True
        )
        part_y = Part.objects.create(
            name='zzzy assembly', description='Y', assembly=True, component=True
        )

        # In-memory tree_id values match the database
        self.assertEqual(part_z.tree_id, Part.objects.get(pk=part_z.pk).tree_id)
        self.assertNotEqual(part_z.tree_id, part_y.tree_id)

        # No refresh_from_db() required
        BomItem.objects.create(part=part_y, sub_part=part_z, quantity=1)

    def test_root_part_create_preserves_tree_ids(self):
        """Creating a new top-level part does not modify the tree_id of any other part."""
        tree_ids = dict(Part.objects.values_list('pk', 'tree_id'))

        # Name sorts before every existing part
        Part.objects.create(name='!!! first part', description='first')

        self.assertEqual(
            dict(Part.objects.filter(pk__in=tree_ids).values_list('pk', 'tree_id')),
            tree_ids,
        )

    def test_check_add_to_bom_stale_tree_id(self):
        """check_add_to_bom() uses database tree_id values, not stale in-memory values."""
        part_a = Part.objects.create(
            name='Stale A', description='A', assembly=True, is_template=True
        )
        part_b = Part.objects.create(name='Stale B', description='B', component=True)

        # Simulate a stale in-memory tree_id which matches the other part
        part_b.tree_id = part_a.tree_id

        self.assertTrue(part_b.check_add_to_bom(part_a, raise_error=True))

        # A genuine variant relationship is still detected
        part_v = Part.objects.create(
            name='Stale V', description='V', variant_of=part_a, component=True
        )

        self.assertFalse(part_v.check_add_to_bom(part_a))

    def test_locked_assembly(self):
        """Test that BomItem objects work correctly for a 'locked' assembly."""
        assembly = Part.objects.create(
            name='Assembly2', description='An assembly part', assembly=True
        )

        sub_part = Part.objects.create(
            name='SubPart1', description='A sub-part', component=True
        )

        # Initially, the assembly is not locked
        self.assertFalse(assembly.locked)

        # Create a BOM item for the assembly
        bom_item = BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)

        # Lock the assembly
        assembly.locked = True
        assembly.save()

        # Try to edit the BOM item
        with self.assertRaises(django_exceptions.ValidationError):
            bom_item.quantity = 10
            bom_item.save()

        # Try to delete the BOM item
        with self.assertRaises(django_exceptions.ValidationError):
            bom_item.delete()

        # Try to create a new BOM item
        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)

        # Unlock the part and try again
        assembly.locked = False
        assembly.save()

        # Create a new BOM item
        bom_item = BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)

        # Edit the new BOM item
        bom_item.quantity = 10
        bom_item.save()

        # Delete the new BOM item
        bom_item.delete()

    def test_locked_assembly_locking_disabled(self):
        """Test that a locked assembly is not enforced when PART_ENABLE_LOCKING is disabled."""
        assembly = Part.objects.create(
            name='Assembly3', description='An assembly part', assembly=True
        )
        sub_part = Part.objects.create(
            name='SubPart2', description='A sub-part', component=True
        )

        bom_item = BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)

        assembly.locked = True
        assembly.save()

        # With locking enabled (default), editing is blocked
        with self.assertRaises(django_exceptions.ValidationError):
            bom_item.quantity = 5
            bom_item.save()

        # Disable locking globally — all BOM operations should now be allowed
        set_global_setting('PART_ENABLE_LOCKING', False)

        bom_item.quantity = 5
        bom_item.save()

        BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=2)

        bom_item.delete()

        # Re-enable for other tests
        set_global_setting('PART_ENABLE_LOCKING', True)

        # Confirm locking is enforced again
        bom_item2 = BomItem.objects.get(part=assembly, sub_part=sub_part, quantity=2)
        with self.assertRaises(django_exceptions.ValidationError):
            bom_item2.quantity = 99
            bom_item2.save()

    def test_locked_assembly_substitutes(self):
        """BomItemSubstitute objects cannot be created, edited or deleted for a locked assembly."""
        assembly = Part.objects.create(
            name='Locked Assembly', description='An assembly part', assembly=True
        )
        other_assembly = Part.objects.create(
            name='Unlocked Assembly', description='An assembly part', assembly=True
        )

        sub_part = Part.objects.create(
            name='Sub Part', description='A sub-part', component=True
        )
        alt_1 = Part.objects.create(name='Alt 1', description='Alt', component=True)
        alt_2 = Part.objects.create(name='Alt 2', description='Alt', component=True)

        bom_item = BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)
        other_bom_item = BomItem.objects.create(
            part=other_assembly, sub_part=sub_part, quantity=1
        )

        substitute = BomItemSubstitute.objects.create(bom_item=bom_item, part=alt_1)
        other_substitute = BomItemSubstitute.objects.create(
            bom_item=other_bom_item, part=alt_1
        )

        # Lock the assembly
        assembly.locked = True
        assembly.save()

        n = BomItemSubstitute.objects.count()

        # Cannot create a new substitute
        with self.assertRaises(django_exceptions.ValidationError):
            BomItemSubstitute.objects.create(bom_item=bom_item, part=alt_2)

        # Cannot edit an existing substitute
        with self.assertRaises(django_exceptions.ValidationError):
            substitute.part = alt_2
            substitute.save()

        substitute.refresh_from_db()

        # Cannot move a substitute *away* from the locked assembly
        with self.assertRaises(django_exceptions.ValidationError):
            substitute.bom_item = other_bom_item
            substitute.part = alt_2
            substitute.save()

        substitute.refresh_from_db()

        # Cannot move a substitute *onto* the locked assembly
        with self.assertRaises(django_exceptions.ValidationError):
            other_substitute.bom_item = bom_item
            other_substitute.part = alt_2
            other_substitute.save()

        other_substitute.refresh_from_db()

        # Cannot delete a substitute
        with self.assertRaises(django_exceptions.ValidationError):
            substitute.delete()

        # Nothing has changed
        self.assertEqual(BomItemSubstitute.objects.count(), n)
        substitute.refresh_from_db()
        self.assertEqual(substitute.bom_item, bom_item)
        self.assertEqual(substitute.part, alt_1)
        self.assertEqual(other_substitute.bom_item, other_bom_item)

        # Substitutes for the unlocked assembly are unaffected
        other_substitute.part = alt_2
        other_substitute.save()
        other_substitute.delete()

        # With locking disabled, substitutes can be modified
        set_global_setting('PART_ENABLE_LOCKING', False)

        new_sub = BomItemSubstitute.objects.create(bom_item=bom_item, part=alt_2)
        new_sub.delete()

        set_global_setting('PART_ENABLE_LOCKING', True)

        # Unlock the assembly - substitutes can be modified again
        assembly.locked = False
        assembly.save()

        new_sub = BomItemSubstitute.objects.create(bom_item=bom_item, part=alt_2)
        substitute.delete()
        new_sub.delete()

        self.assertEqual(BomItemSubstitute.objects.filter(bom_item=bom_item).count(), 0)

    def test_locked_variant_substitutes(self):
        """Substitutes for an inherited BomItem cannot be modified if a variant assembly is locked."""
        template = Part.objects.create(
            name='Template Assembly',
            description='A template assembly',
            assembly=True,
            is_template=True,
        )
        variant = Part.objects.create(
            name='Variant Assembly',
            description='A variant assembly',
            assembly=True,
            variant_of=template,
        )

        sub_part = Part.objects.create(
            name='Sub Part', description='A sub-part', component=True
        )
        alt = Part.objects.create(name='Alt', description='Alt', component=True)

        bom_item = BomItem.objects.create(
            part=template, sub_part=sub_part, quantity=1, inherited=True
        )

        variant.locked = True
        variant.save()

        with self.assertRaises(django_exceptions.ValidationError):
            BomItemSubstitute.objects.create(bom_item=bom_item, part=alt)

        self.assertEqual(BomItemSubstitute.objects.filter(bom_item=bom_item).count(), 0)

    def test_bom_hash_order_consistency(self):
        """Regression test for BOM checksum instability due to non-deterministic item ordering.

        See: https://github.com/inventree/InvenTree/issues/12445

        get_bom_hash() must apply an explicit, stable ordering when iterating the BOM
        items - otherwise the resulting hash can differ purely because the underlying
        query returned rows in a different order (e.g. Postgres provides no ordering
        guarantee unless an ORDER BY clause is specified).
        """
        assembly = Part.objects.create(
            name='HashOrderAssembly', description='An assembly part', assembly=True
        )

        for ii in range(5):
            sub_part = Part.objects.create(
                name=f'HashOrderPart{ii}',
                description='A sub-part for hash ordering test',
                component=True,
            )
            BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=ii + 1)

        # Calling get_bom_hash() repeatedly must always return the same value
        h1 = assembly.get_bom_hash()
        h2 = assembly.get_bom_hash()
        self.assertEqual(h1, h2)

        def hash_items(items) -> str:
            """Replicate the hashing logic of get_bom_hash(), for a given item order."""
            result_hash = hashlib.md5(str(assembly.id).encode())

            for item in items:
                result_hash.update(str(item.get_item_hash()).encode())

            return str(result_hash.digest())

        items_forward = list(assembly.get_bom_items().order_by('pk'))
        items_reverse = list(assembly.get_bom_items().order_by('-pk'))
        self.assertEqual(items_forward, list(reversed(items_reverse)))

        # Sanity check: hashing the *same* items in a different order produces a
        # different result - so ordering genuinely matters here
        self.assertNotEqual(hash_items(items_forward), hash_items(items_reverse))

        # Simulate the underlying queryset returning BOM items in a non pk-ascending
        # order (as could occur against a real database with no ORDER BY applied).
        # get_bom_hash() must be unaffected, always normalizing to the same order.
        reversed_queryset = assembly.get_bom_items().order_by('-pk')
        with mock.patch.object(Part, 'get_bom_items', return_value=reversed_queryset):
            hash_from_reversed_source = assembly.get_bom_hash()

        self.assertEqual(hash_from_reversed_source, hash_items(items_forward))

    def test_bom_validated(self):
        """Test for caching of 'bom_validated' property."""
        from part.tasks import validate_bom

        assembly = Part.objects.create(
            name='Assembly1', description='An assembly part', assembly=True
        )

        assembly_2 = Part.objects.create(
            name='Assembly2', description='An assembly part', assembly=True
        )

        def check(valid: bool = True):
            """Helper function to check the BOM for this assembly."""
            nonlocal assembly
            assembly.refresh_from_db()
            self.assertEqual(assembly.bom_validated, valid)

        def validate(valid: bool = True):
            """Helper function to validate the BOM for this assembly."""
            nonlocal assembly
            validate_bom(assembly.pk, valid)
            check(valid)

        check(valid=False)
        validate()

        sub_part_1 = Part.objects.create(
            name='SubPart1', description='A sub-part', component=True
        )

        sub_part_2 = Part.objects.create(
            name='SubPart2', description='A sub-part', component=True
        )

        # Still valid at this stage - we have not made any changes to the BOM
        check(valid=True)

        # Creating a *new* BOM item should invalidate the bom_validated cache
        bom_item = BomItem.objects.create(
            part=assembly, sub_part=sub_part_1, quantity=1
        )

        check(valid=False)

        # Editing the BOM item should also invalidate the bom_validated cache
        validate()
        bom_item.set_quantity(2)
        bom_item.save()
        check(valid=False)

        # Editing the BOM item without changing any relevant fields should not invalidate the bom_validated cache
        validate()
        bom_item.description = 'This is a description'
        bom_item.save()
        check(valid=True)

        # Point the BOM item to a different component
        validate()
        bom_item.sub_part = sub_part_2
        bom_item.save()
        check(valid=False)

        # Point the BOM to a different assembly
        validate()
        bom_item.part = assembly_2
        bom_item.save()
        check(valid=False)

        # Check a partial restore - returning to previous state should re-validate
        bom_item.part = assembly
        bom_item.save()
        check(valid=True)

        # Now, delete the BomItem entirely
        bom_item.delete()
        check(valid=False)

        self.assertIsNotNone(assembly.bom_checked_date)

    def test_bom_hash_legacy_compatibility(self):
        """Regression test for BOM checksum drift caused by unrelated Part edits.

        get_bom_hash() / get_item_hash() used to include the string representation
        of the linked 'part' and 'sub_part' objects (which embeds the part's name
        and description). This meant that editing a component's name or
        description - with no change to the BOM itself - would silently
        invalidate every assembly which referenced it.

        The fix excludes part names from the *default* hash calculation, but must
        still recognize checksums calculated by the *old* algorithm (via the
        'include_part_names' fallback), so that BOMs validated before this change
        are not all instantly marked invalid.
        """
        assembly = Part.objects.create(
            name='LegacyHashAssembly', description='An assembly part', assembly=True
        )

        sub_part = Part.objects.create(
            name='LegacyHashSubPart', description='Original description', component=True
        )

        bom_item = BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)

        # The 'include_part_names' flag must actually change the calculated hash
        self.assertNotEqual(
            assembly.get_bom_hash(), assembly.get_bom_hash(include_part_names=True)
        )
        self.assertNotEqual(
            bom_item.get_item_hash(), bom_item.get_item_hash(include_part_names=True)
        )

        # Validate the BOM, then overwrite the stored checksums with the *legacy*
        # (part-name-inclusive) hash, to simulate a BOM which was validated
        # before this change was introduced
        assembly.validate_bom(user=None, valid=True)
        assembly.bom_checksum = assembly.get_bom_hash(include_part_names=True)
        assembly.save()

        bom_item.validate_hash(valid=True)
        bom_item.checksum = bom_item.get_item_hash(include_part_names=True)
        bom_item.save(check_lock=False)

        # A legacy checksum must still be recognized as valid, via the fallback
        self.assertTrue(assembly.is_bom_valid())
        self.assertTrue(BomItem.objects.get(pk=bom_item.pk).is_line_valid)

        # Re-validating a legacy BOM must store a new-format checksum, which no
        # longer depends on the part/sub_part string representation
        assembly.validate_bom(user=None, valid=True)
        self.assertEqual(assembly.bom_checksum, assembly.get_bom_hash())
        self.assertNotEqual(
            assembly.bom_checksum, assembly.get_bom_hash(include_part_names=True)
        )

        fresh_item = BomItem.objects.get(pk=bom_item.pk)
        self.assertEqual(fresh_item.checksum, fresh_item.get_item_hash())

        # Editing the sub-part's name/description must *not* invalidate a BOM
        # which has been validated under the new algorithm
        sub_part.name = 'A renamed sub-part'
        sub_part.description = 'An updated description'
        sub_part.save()

        self.assertTrue(assembly.is_bom_valid())
        self.assertTrue(BomItem.objects.get(pk=bom_item.pk).is_line_valid)

        # Sanity check: the fix must not mask a *genuine* BOM change
        bom_item.set_quantity(2)
        bom_item.save()

        self.assertFalse(assembly.is_bom_valid())
        self.assertFalse(BomItem.objects.get(pk=bom_item.pk).is_line_valid)

    def test_piece_count_default(self):
        """Test that piece_count defaults to 1 and does not change existing behavior."""
        item = BomItem.objects.get(part=100, sub_part=50)

        # Default value should be 1
        self.assertEqual(item.piece_count, 1)

        # With piece_count=1, get_required_quantity should behave as before
        item.set_quantity(10)
        item.attrition = 0
        item.setup_quantity = 0
        item.rounding_multiple = None
        item.save()

        # 10 * 1 (piece_count) * 5 (build_quantity) = 50
        self.assertEqual(item.get_required_quantity(5), 50)

    def test_piece_count_multiplier(self):
        """Test that piece_count correctly multiplies the required quantity.

        Example: Cutting wire into 200mm lengths, need 10 pieces per assembly.
        quantity=200 (mm per piece), piece_count=10, build_quantity=5
        Total = 200 * 10 * 5 = 10000 mm
        """
        item = BomItem.objects.get(part=100, sub_part=50)

        item.set_quantity(200)
        item.piece_count = 10
        item.attrition = 0
        item.setup_quantity = 0
        item.rounding_multiple = None
        item.save()

        # 200 * 10 * 5 = 10000
        self.assertEqual(item.get_required_quantity(5), 10000)

        # 200 * 10 * 1 = 2000
        self.assertEqual(item.get_required_quantity(1), 2000)

        # 200 * 10 * 10 = 20000
        self.assertEqual(item.get_required_quantity(10), 20000)

    def test_piece_count_unit_quantity(self):
        """Test that unit_quantity accounts for piece_count."""
        item = BomItem.objects.get(part=100, sub_part=50)

        item.set_quantity(2)
        item.piece_count = 1
        self.assertEqual(item.unit_quantity, 2)

        item.piece_count = 5
        self.assertEqual(item.unit_quantity, 10)

        # Attrition and setup quantity are not included
        item.attrition = 10
        item.setup_quantity = 3
        self.assertEqual(item.unit_quantity, 10)

    def test_piece_count_can_build_quantity(self):
        """Test that BomItem.can_build_quantity accounts for piece_count."""
        item = BomItem.objects.get(part=100, sub_part=50)

        item.set_quantity(2)
        item.piece_count = 5
        item.attrition = 0
        item.setup_quantity = 0

        # 20 / (2 * 5) = 2
        self.assertEqual(item.can_build_quantity(20), 2)

        # With setup quantity and attrition: (25 - 5) / (2 * 5 * 1.25) = 1.6
        item.setup_quantity = 5
        item.attrition = 25
        self.assertEqual(item.can_build_quantity(25), 1)

    def test_piece_count_can_build(self):
        """Test that the 'can_build' annotation accounts for piece_count."""
        assembly = Part.objects.create(
            name='Cable assembly', description='Made with wire', assembly=True
        )

        wire = Part.objects.create(name='Wire', description='Cut-to-length wire')
        stock.models.StockItem.objects.create(part=wire, quantity=20)

        bom_item = BomItem.objects.create(
            part=assembly, sub_part=wire, quantity=2, piece_count=5
        )

        # 20 / (2 * 5) = 2
        self.assertEqual(assembly.can_build, 2)

        item = part.filters.annotate_bom_item_can_build(
            BomItem.objects.filter(pk=bom_item.pk)
        ).first()
        assert item is not None

        self.assertAlmostEqual(item.can_build, 2)

        # Without piece_count, 10 assemblies could be built
        bom_item.piece_count = 1
        bom_item.save()

        self.assertEqual(assembly.can_build, 10)

    def test_piece_count_with_attrition(self):
        """Test piece_count combined with attrition percentage."""
        item = BomItem.objects.get(part=100, sub_part=50)

        item.set_quantity(100)
        item.piece_count = 5
        item.attrition = 10  # 10% attrition
        item.setup_quantity = 0
        item.rounding_multiple = None
        item.save()

        # Base: 100 * 5 * 2 = 1000
        # With 10% attrition: 1000 * 1.10 = 1100
        self.assertEqual(item.get_required_quantity(2), 1100)

    def test_piece_count_with_setup_quantity(self):
        """Test piece_count combined with setup_quantity."""
        item = BomItem.objects.get(part=100, sub_part=50)

        item.set_quantity(50)
        item.piece_count = 4
        item.attrition = 0
        item.setup_quantity = 20
        item.rounding_multiple = None
        item.save()

        # Base: 50 * 4 * 3 = 600
        # With setup_quantity: 600 + 20 = 620
        self.assertEqual(item.get_required_quantity(3), 620)

    def test_piece_count_with_rounding(self):
        """Test piece_count combined with rounding_multiple."""
        item = BomItem.objects.get(part=100, sub_part=50)

        item.set_quantity(7)
        item.piece_count = 3
        item.attrition = 0
        item.setup_quantity = 0
        item.rounding_multiple = 25
        item.save()

        # Base: 7 * 3 * 2 = 42
        # Rounded up to nearest multiple of 25: 50
        self.assertEqual(item.get_required_quantity(2), 50)

    def test_piece_count_validation(self):
        """Test that piece_count rejects invalid values (0, negative)."""
        item = BomItem.objects.get(part=100, sub_part=50)

        # piece_count = 0 should be rejected (MinValueValidator(1))
        item.piece_count = 0
        with self.assertRaises(django_exceptions.ValidationError):
            item.full_clean()

        # piece_count = -1 should also be rejected
        item.piece_count = -1
        with self.assertRaises(django_exceptions.ValidationError):
            item.full_clean()

        # piece_count = 1 is the minimum valid value
        item.piece_count = 1
        item.full_clean()  # Should not raise

        # piece_count = 100 is a valid value
        item.piece_count = 100
        item.full_clean()  # Should not raise

    def test_item_hash_piece_count_default(self):
        """Regression test: a default 'piece_count' must not affect the checksum.

        The 'piece_count' field is ignored by get_item_hash() when it holds its
        default value (1), so that checksums calculated before this field was
        added remain valid. Simulate a "legacy" checksum (calculated without
        'piece_count' in the hashed fields) and confirm it still matches the
        checksum calculated by the current code for a default piece_count.
        """
        item = BomItem.objects.get(part=100, sub_part=50)
        item.piece_count = 1
        item.save()

        current_hash = item.get_item_hash()

        legacy_fields = [f for f in item.hash_fields() if f != 'piece_count']

        with mock.patch.object(BomItem, 'hash_fields', return_value=legacy_fields):
            legacy_hash = item.get_item_hash()

        self.assertEqual(current_hash, legacy_hash)

        # A checksum validated under the "legacy" hashing scheme must still
        # validate correctly against the current (piece_count aware) scheme
        item.checksum = legacy_hash
        item.save()
        self.assertTrue(item.is_line_valid)

    def test_item_hash_piece_count_non_default(self):
        """A non-default 'piece_count' value must change the checksum hash."""
        item = BomItem.objects.get(part=100, sub_part=50)
        item.piece_count = 1
        item.save()

        # Validate the BOM item hash with the default piece_count
        item.validate_hash()
        self.assertTrue(item.is_line_valid)

        # Changing piece_count away from the default must invalidate the checksum
        item.piece_count = 5
        item.save()
        self.assertFalse(item.is_line_valid)

        h_non_default = item.get_item_hash()

        item.piece_count = 1
        h_default = item.get_item_hash()

        self.assertNotEqual(h_default, h_non_default)


class BomValidationPerformanceTest(TestCase):
    """Regression tests for the performance of BOM validation and BOM checks.

    BOM validation previously re-saved every BOM line individually, which ran the
    full set of model checks (including the recursive BOM check) and post_save
    signal handlers (offloading background tasks) for each line.
    """

    @classmethod
    def setUpTestData(cls):
        """Create a set of component parts for use in the tests."""
        super().setUpTestData()

        cls.components = [
            Part.objects.create(
                name=f'Component {idx}', description='A component', component=True
            )
            for idx in range(30)
        ]

    def make_assembly(self, name: str, components: list, **kwargs) -> Part:
        """Create an assembly, with a BOM line for each provided component."""
        assembly = Part.objects.create(
            name=name, description='An assembly', assembly=True, **kwargs
        )

        for component in components:
            BomItem.objects.create(part=assembly, sub_part=component, quantity=1)

        return assembly

    def count_queries(self, func, *args, **kwargs) -> int:
        """Return the number of database queries performed by the provided function."""
        with CaptureQueriesContext(connection) as ctx:
            func(*args, **kwargs)

        return len(ctx)

    def test_validate_bom_query_count(self):
        """The number of queries for validate_bom() does not scale with the BOM size."""
        small = self.make_assembly('Small assembly', self.components[:3])
        large = self.make_assembly('Large assembly', self.components)

        # Warm up any settings read during validation (created on first access),
        # so that one-off setup queries are not counted against the first assembly
        from common.settings import get_global_setting

        get_global_setting('PART_BOM_SNAPSHOT')

        n_small = self.count_queries(small.validate_bom, None)
        n_large = self.count_queries(large.validate_bom, None)

        self.assertEqual(n_small, n_large)

        for assembly in [small, large]:
            assembly.refresh_from_db()
            self.assertTrue(assembly.bom_validated)
            self.assertTrue(assembly.is_bom_valid())

            for item in assembly.get_bom_items():
                self.assertTrue(item.validated)
                self.assertTrue(item.is_line_valid)
                self.assertEqual(item.checksum, item.get_item_hash())

    def test_validate_bom_no_save_signals(self):
        """validate_bom() does not fire post_save handlers for the BOM lines."""
        from django.db.models.signals import post_save

        assembly = self.make_assembly('Assembly', self.components[:5])

        saved = []

        def receiver(sender, instance, **kwargs):
            saved.append(instance)

        post_save.connect(receiver, sender=BomItem, dispatch_uid='test_bom_validate')

        try:
            with mock.patch('InvenTree.tasks.offload_task') as offload:
                assembly.validate_bom(None)
        finally:
            post_save.disconnect(sender=BomItem, dispatch_uid='test_bom_validate')

        self.assertEqual(saved, [])

        # No build order line updates were offloaded
        for call in offload.call_args_list:
            self.assertNotEqual(
                getattr(call.args[0], '__name__', call.args[0]),
                'update_build_order_lines',
            )

    def test_validate_bom_skips_valid_lines(self):
        """Lines which are already validated are not updated again."""
        assembly = self.make_assembly('Assembly', self.components[:5])
        assembly.validate_bom(None)

        # Note: Table name quoting differs between database backends (e.g. MySQL uses backticks)
        update_prefix = f'UPDATE {connection.ops.quote_name(BomItem._meta.db_table)}'

        def bom_item_updates(ctx):
            return [
                q['sql']
                for q in ctx.captured_queries
                if q['sql'].lstrip().upper().startswith(update_prefix.upper())
            ]

        # Validate again - no BOM lines need updating
        with CaptureQueriesContext(connection) as ctx:
            assembly.validate_bom(None)

        self.assertEqual(bom_item_updates(ctx), [])

        # Change a single BOM line - which invalidates it
        item = assembly.get_bom_items().first()
        item.quantity = 5
        item.raw_amount = '5'
        item.save()

        item.refresh_from_db()
        self.assertFalse(item.validated)

        assembly.refresh_from_db()
        self.assertFalse(assembly.is_bom_valid())

        with CaptureQueriesContext(connection) as ctx:
            assembly.validate_bom(None)

        self.assertEqual(len(bom_item_updates(ctx)), 1)

        item.refresh_from_db()
        self.assertTrue(item.validated)

        assembly.refresh_from_db()
        self.assertTrue(assembly.is_bom_valid())

    def test_validate_bom_locked(self):
        """A locked assembly can still have its BOM validated."""
        set_global_setting('PART_ENABLE_LOCKING', True)

        assembly = self.make_assembly('Assembly', self.components[:3])
        assembly.locked = True
        assembly.save()

        assembly.validate_bom(None)

        assembly.refresh_from_db()
        self.assertTrue(assembly.is_bom_valid())

    def test_invalidate_bom(self):
        """Marking the BOM as invalid clears the stored checksum."""
        assembly = self.make_assembly('Assembly', self.components[:3])
        assembly.validate_bom(None)
        assembly.validate_bom(None, valid=False)

        assembly.refresh_from_db()
        self.assertFalse(assembly.bom_validated)
        self.assertEqual(assembly.bom_checksum, '')
        self.assertFalse(assembly.is_bom_valid())

    def test_validate_bom_task(self):
        """The background task validates the BOM."""
        import part.tasks

        assembly = self.make_assembly('Assembly', self.components[:3])

        part.tasks.validate_bom(assembly.pk, True)

        assembly.refresh_from_db()
        self.assertTrue(assembly.is_bom_valid())

        for item in assembly.get_bom_items():
            self.assertTrue(item.validated)

    def test_validate_hash(self):
        """Validating a single BOM line only updates the validation fields."""
        set_global_setting('PART_ENABLE_LOCKING', True)

        assembly = self.make_assembly('Assembly', self.components[:1])
        item = assembly.get_bom_items().first()

        assembly.locked = True
        assembly.save()

        with (
            mock.patch('InvenTree.tasks.offload_task') as offload,
            mock.patch.object(Part, 'schedule_pricing_update') as pricing,
            mock.patch.object(Part, 'check_add_to_bom') as check_add,
        ):
            # Note: Lock checks are bypassed for validation
            item.validate_hash(valid=True)

        offload.assert_not_called()
        pricing.assert_not_called()
        check_add.assert_not_called()

        item.refresh_from_db()
        self.assertTrue(item.validated)
        self.assertEqual(item.checksum, item.get_item_hash())

        item.validate_hash(valid=False)
        item.refresh_from_db()
        self.assertFalse(item.validated)
        self.assertEqual(item.checksum, '')

    def test_validation_fields_save_locked(self):
        """Saving only the validation fields still respects the assembly lock (unless bypassed)."""
        set_global_setting('PART_ENABLE_LOCKING', True)

        assembly = self.make_assembly('Assembly', self.components[:1])
        item = assembly.get_bom_items().first()

        assembly.locked = True
        assembly.save()

        # Reload the item, so that it references the locked assembly
        item = BomItem.objects.get(pk=item.pk)

        with self.assertRaises(django_exceptions.ValidationError):
            item.save(update_fields=BomItem.VALIDATION_FIELDS)

        item.save(update_fields=BomItem.VALIDATION_FIELDS, check_lock=False)

    def test_save_skips_unchanged_checks(self):
        """Saving a BOM line only runs the expensive checks for fields which have changed."""
        assembly = self.make_assembly('Assembly', self.components[:1])
        item = assembly.get_bom_items().first()

        with (
            mock.patch.object(Part, 'check_add_to_bom', return_value=True) as check_add,
            mock.patch.object(
                BomItem,
                'recalculate_quantity',
                autospec=True,
                side_effect=BomItem.recalculate_quantity,
            ) as recalculate,
        ):
            # Change a field which does not affect the BOM structure or quantity
            item.reference = 'R1'
            item.save()

            check_add.assert_not_called()
            recalculate.assert_not_called()

            # Change the quantity
            item.raw_amount = '7'
            item.save()

            check_add.assert_not_called()
            recalculate.assert_called_once()

            # Change the sub-part
            item.sub_part = self.components[1]
            item.save()

            check_add.assert_called_once()
            self.assertEqual(recalculate.call_count, 2)

        item.refresh_from_db()
        self.assertEqual(item.quantity, 7)
        self.assertEqual(item.reference, 'R1')
        self.assertEqual(item.sub_part, self.components[1])

    def test_clean_checks_new_items(self):
        """A new BOM line is always checked for recursion."""
        assembly = self.make_assembly('Assembly', [])

        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=assembly, sub_part=assembly, quantity=1)

    def test_get_field_deltas_db_instance(self):
        """get_field_deltas() reuses a provided database instance."""
        assembly = self.make_assembly('Assembly', self.components[:1])
        item = assembly.get_bom_items().first()
        db_instance = item.get_db_instance()

        item.reference = 'X1'

        with self.assertNumQueries(0):
            deltas = item.get_field_deltas(db_instance=db_instance)

        self.assertEqual(deltas, {'reference': {'old': '', 'new': 'X1'}})

    def test_check_add_to_bom_deep_cycle(self):
        """A circular reference deep within the BOM tree is detected."""
        # Construct a chain: A -> B -> C -> D
        d = self.make_assembly('D', self.components[:2])
        c = self.make_assembly('C', [d])
        b = self.make_assembly('B', [c, self.components[2]])
        a = self.make_assembly('A', [b])

        self.assertFalse(a.check_add_to_bom(d))
        self.assertFalse(a.check_add_to_bom(c))

        # A non-recursive check only considers the direct BOM lines
        self.assertTrue(a.check_add_to_bom(d, recursive=False))
        self.assertFalse(a.check_add_to_bom(b, recursive=False))

        with self.assertRaises(django_exceptions.ValidationError):
            BomItem.objects.create(part=d, sub_part=a, quantity=1)

        # Unrelated assemblies are fine
        other = self.make_assembly('Other', [])
        self.assertTrue(a.check_add_to_bom(other))

    def test_check_add_to_bom_inherited_cycle(self):
        """A circular reference via an inherited BOM line (below the top level) is detected."""
        sub = Part.objects.create(name='Sub', description='Sub', assembly=True)
        template = Part.objects.create(
            name='Template', description='Template', assembly=True, is_template=True
        )
        variant = Part.objects.create(
            name='Variant', description='Variant', assembly=True, variant_of=template
        )

        # The template BOM contains 'sub' - inherited by the variant
        item = BomItem.objects.create(
            part=template, sub_part=sub, quantity=1, inherited=True
        )

        # 'top' contains the variant (and thus 'sub', via inheritance)
        top = self.make_assembly('Top', [variant])

        self.assertFalse(top.check_add_to_bom(sub))

        # Without inheritance, there is no circular reference
        item.inherited = False
        item.save()

        self.assertTrue(top.check_add_to_bom(sub))

    def test_check_add_to_bom_variant_tree(self):
        """A part in the same variant tree as the parent, deep in the BOM tree, is detected."""
        template = Part.objects.create(
            name='Template', description='Template', assembly=True, is_template=True
        )
        variant = Part.objects.create(
            name='Variant', description='Variant', variant_of=template, component=True
        )

        b = self.make_assembly('B', [variant])
        a = self.make_assembly('A', [b])

        self.assertFalse(a.check_add_to_bom(template))

    def test_check_add_to_bom_query_count(self):
        """The number of queries for check_add_to_bom() scales with the BOM depth, not size."""
        shared = self.make_assembly('Shared', self.components[:3])

        def make_tree(name, n):
            subs = [
                self.make_assembly(
                    f'{name} sub {idx}', [*self.components[idx : idx + 3], shared]
                )
                for idx in range(n)
            ]
            return self.make_assembly(name, subs)

        small = make_tree('Small', 2)
        large = make_tree('Large', 10)

        parent = self.make_assembly('Parent', [])

        n_small = self.count_queries(small.check_add_to_bom, parent)
        n_large = self.count_queries(large.check_add_to_bom, parent)

        self.assertEqual(n_small, n_large)

    def test_copy_bom_batches_tasks(self):
        """Copying a BOM batches (and de-duplicates) the offloaded background tasks."""
        import part.tasks

        source = self.make_assembly('Source', self.components[:10])
        target = self.make_assembly('Target', [])

        # Note: The mock must still be active when the on_commit callbacks are executed
        with (
            mock.patch('InvenTree.tasks.bulk_offload_task') as bulk_offload,
            self.captureOnCommitCallbacks(execute=True),
        ):
            target.copy_bom_from(source)

        self.assertEqual(target.get_bom_items().count(), 10)

        entries = {call.args[0]: call.args[1] for call in bulk_offload.call_args_list}

        # A single BOM check for the target assembly
        self.assertEqual(entries[part.tasks.check_bom_valid], [((target.pk,), {})])
