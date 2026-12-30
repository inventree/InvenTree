"""Unit tests for the various part API endpoints."""

import io
import os
from datetime import datetime
from decimal import Decimal
from random import randint

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse

import pytest
from djmoney.money import Money
from PIL import Image
from rest_framework.test import APIClient

import build.models
import company.models
import order.models
from build.status_codes import BuildStatus
from common.models import InvenTreeSetting, Note, ParameterTemplate
from common.settings import set_global_setting
from company.models import Company, SupplierPart
from InvenTree.config import get_testfolder_dir
from InvenTree.unit_test import (
    InvenTreeAPIPerformanceTestCase,
    InvenTreeAPITestCase,
    create_part_test,
    findOffloadedEvent,
    findOffloadedTask,
)
from order.status_codes import PurchaseOrderStatusGroups
from part.models import (
    BomItem,
    BomItemSubstitute,
    Part,
    PartCategory,
    PartCategoryParameterTemplate,
    PartRelated,
    PartStocktake,
    PartTestTemplate,
)
from pricing.models import PartSellPriceBreak
from stock.models import StockItem, StockLocation
from stock.status_codes import StockStatus


class PartImageTestMixin:
    """Mixin for testing part images."""

    roles = [
        'part.change',
        'part.add',
        'part.delete',
        'part_category.change',
        'part_category.add',
        'stock_location.view',
    ]

    @classmethod
    def setUpTestData(cls):
        """Custom setup routine for this class."""
        super().setUpTestData()

        # Create a custom APIClient for file uploads
        # Ref: https://stackoverflow.com/questions/40453947/how-to-generate-a-file-upload-test-request-with-django-rest-frameworks-apireq
        cls.upload_client = APIClient()
        cls.upload_client.force_authenticate(user=cls.user)

    def create_test_image(self):
        """Create a test image file."""
        p = Part.objects.first()

        fn = get_testfolder_dir() / 'part_image_123abc.png'

        img = Image.new('RGB', (128, 128), color='blue')
        img.save(fn)

        with open(fn, 'rb') as img_file:
            response = self.upload_client.patch(
                reverse('api-part-detail', kwargs={'pk': p.pk}),
                {'image': img_file},
                expected_code=200,
            )
            image_name = response.data['image']
            self.assertTrue(image_name.startswith('/media/part_images/part_image'))
        return image_name


class PartCategoryAPITest(InvenTreeAPITestCase):
    """Unit tests for the PartCategory API."""

    fixtures = [
        'category',
        'part',
        'params',
        'location',
        'bom',
        'company',
        'test_templates',
        'manufacturer_part',
        'supplier_part',
        'order',
        'stock',
    ]

    roles = [
        'part.change',
        'part.add',
        'part.delete',
        'part_category.change',
        'part_category.add',
        'part_category.delete',
    ]

    def test_bulk_set_parent(self):
        """Test that bulk re-parenting of categories correctly rebuilds the tree.

        Re-parenting multiple categories in a single 'bulk update' API call must
        leave the tree structure and the 'pathstring' values fully consistent.

        Ref: https://github.com/inventree/InvenTree/issues/12394
        """
        url = reverse('api-part-category-list')

        parent_a = PartCategory.objects.create(name='Parent A')
        parent_b = PartCategory.objects.create(name='Parent B')

        # Create a number of subcategories under 'Parent A',
        # some of which have their own child categories
        categories = []

        for i in range(50):
            category = PartCategory.objects.create(name=f'Cat{i:02d}', parent=parent_a)
            categories.append(category)

            if i % 5 == 0:
                child = PartCategory.objects.create(
                    name=f'Cat{i:02d}-child', parent=category
                )
                PartCategory.objects.create(name=f'Cat{i:02d}-grandchild', parent=child)

        # Move all subcategories to 'Parent B' in a single bulk update.
        # The query count must scale linearly with the number of items.
        # Note: when the background worker is not running (e.g. in tests), each
        # item save runs the (de-duplicated) tree rebuild task synchronously
        self.patch(
            url,
            {'items': [category.pk for category in categories], 'parent': parent_b.pk},
            expected_code=200,
            max_query_count=60 * len(categories),
            max_query_time=11,  # Note: in production this is offloaded to the background worker
        )

        for category in categories:
            category.refresh_from_db()
            self.assertEqual(category.parent, parent_b)

        parent_a.refresh_from_db()
        parent_b.refresh_from_db()

        # Check *all* categories in the affected trees
        # (fixture data outside these trees does not have pathstring values set)
        affected_trees = PartCategory.objects.filter(
            tree_id__in=[parent_a.tree_id, parent_b.tree_id]
        )

        for category in affected_trees:
            # The stored pathstring must match the 'parent' chain for the node
            chain = []
            node = category

            while node is not None:
                chain.insert(0, node)
                node = node.parent

            self.assertEqual(category.pathstring, '/'.join(node.name for node in chain))

            # The MPTT tree data must match the 'parent' chain, too
            self.assertEqual(list(category.get_ancestors()), chain[:-1])

    def test_category_list(self):
        """Test the PartCategoryList API endpoint."""
        url = reverse('api-part-category-list')

        # star categories manually for tests as it is not possible with fixures
        # because the current user is not fixtured itself and throws an invalid
        # foreign key constraint
        for pk in [3, 4]:
            PartCategory.objects.get(pk=pk).set_starred(self.user, True)

        test_cases = [
            ({}, 8, 'no parameters'),
            ({'parent': 1, 'cascade': False}, 3, 'Filter by parent, no cascading'),
            ({'parent': 1, 'cascade': True}, 5, 'Filter by parent, cascading'),
            ({'cascade': True, 'depth': 0}, 2, 'Cascade with no parent, depth=0'),
            ({'cascade': False, 'depth': 10}, 2, 'Cascade with no parent, depth=10'),
            (
                {'cascade': True, 'depth': 10},
                8,
                'Cascade with null parent and bigger depth',
            ),
            (
                {'parent': 1, 'cascade': False, 'depth': 1},
                3,
                'Dont cascade with depth=0 and parent',
            ),
            (
                {'parent': 1, 'cascade': True, 'depth': 0},
                0,
                'Cascade with depth=0 and parent',
            ),
            (
                {'parent': 1, 'cascade': True, 'depth': 2},
                5,
                'Cascade with depth=1 with parent',
            ),
            (
                {'parent': 1, 'starred': True, 'cascade': True},
                2,
                'Should return the starred categories for the current user within the pk=1 tree',
            ),
            (
                {'parent': 1, 'starred': False, 'cascade': True},
                3,
                'Should return the not starred categories for the current user within the pk=1 tree',
            ),
        ]

        for params, res_len, description in test_cases:
            response = self.get(url, params, expected_code=200)
            self.assertEqual(len(response.data), res_len, description)

        # The following tests should fail (return 400 code)
        test_cases = [
            {'parent': 1, 'cascade': True, 'depth': 'abcdefg'},  # Invalid depth value
            {'parent': -42},  # Invalid parent
        ]

        for params in test_cases:
            response = self.get(url, params, expected_code=400)

        # Check that the required fields are present
        fields = [
            'pk',
            'name',
            'description',
            'default_location',
            'level',
            'parent',
            'part_count',
            'pathstring',
        ]

        response = self.get(url, expected_code=200)
        for result in response.data:
            for f in fields:
                self.assertIn(
                    f, result, f'"{f}" is missing in result of PartCategory list'
                )

    def test_part_count(self):
        """Test that the 'part_count' field is annotated correctly."""
        url = reverse('api-part-category-list')

        # Create a parent category
        cat = PartCategory.objects.create(
            name='Parent Cat', description='Some name', parent=None
        )

        # Create child categories
        for ii in range(10):
            child = PartCategory.objects.create(
                name=f'Child cat {ii}', description='A child category', parent=cat
            )

            # Create parts in this category
            for jj in range(10):
                Part.objects.create(
                    name=f'Part xyz {jj}_{ii}',
                    description='A test part with a description',
                    category=child,
                )

        # Filter by parent category
        response = self.get(url, {'parent': cat.pk}, expected_code=200)

        # 10 child categories
        self.assertEqual(len(response.data), 10)

        for result in response.data:
            self.assertEqual(result['parent'], cat.pk)
            self.assertEqual(result['part_count'], 10)

        # Detail view for parent category
        response = self.get(f'/api/part/category/{cat.pk}/', expected_code=200)

        # Annotation should include parts from all sub-categories
        self.assertEqual(response.data['part_count'], 100)

    def test_category_parameters(self):
        """Test that the PartCategoryParameterTemplate API function work."""
        url = reverse('api-part-category-parameter-list')

        response = self.get(url, {}, expected_code=200)

        self.assertEqual(len(response.data), 2)

        # Add some more category templates via the API
        n = ParameterTemplate.objects.count()

        # Ensure validation of parameter values is disabled for these checks
        InvenTreeSetting.set_setting('PARAMETER_ENFORCE_UNITS', False, change_user=None)

        for template in ParameterTemplate.objects.all():
            response = self.post(
                url, {'category': 2, 'template': template.pk, 'default_value': '123'}
            )

        # Total number of category templates should have increased
        response = self.get(url, {}, expected_code=200)
        self.assertEqual(len(response.data), 2 + n)

        # Filter by category
        response = self.get(url, {'category': 2})

        self.assertEqual(len(response.data), n)

        # Test that we can retrieve individual templates via the API
        for template in PartCategoryParameterTemplate.objects.all():
            url = reverse(
                'api-part-category-parameter-detail', kwargs={'pk': template.pk}
            )

            data = self.get(url, {}, expected_code=200).data

            for key in [
                'pk',
                'category',
                'category_detail',
                'template',
                'template_detail',
                'default_value',
            ]:
                self.assertIn(key, data.keys())

            # Test that we can delete via the API also
            response = self.delete(url, expected_code=204)

        # There should not be any templates left at this point
        self.assertEqual(PartCategoryParameterTemplate.objects.count(), 0)

    def test_sanitizer(self):
        """Test that the data cleaning functionality is working.

        This helps to protect against XSS injection
        """
        url = reverse('api-part-category-detail', kwargs={'pk': 1})

        # Invalid values containing tags
        invalid_values = [
            '<img src="test"/>',
            '<a href="#">Link</a>',
            "<a href='#'>Link</a>",
            '<b>',
        ]

        for v in invalid_values:
            response = self.patch(url, {'description': v}, expected_code=400)

            self.assertIn('Remove HTML tags', str(response.data))

        # Raw characters should be allowed
        allowed = ['<< hello', 'Alpha & Omega', 'A > B > C']

        for val in allowed:
            response = self.patch(url, {'description': val}, expected_code=200)

            self.assertEqual(response.data['description'], val)

    def test_invisible_chars(self):
        """Test that invisible characters are removed from the input data."""
        url = reverse('api-part-category-detail', kwargs={'pk': 1})

        values = [
            'A part\n category\n\t',
            'A\t part\t category\t',
            'A pa\rrt cat\r\r\regory',
            'A part\u200e catego\u200fry\u202e',
            'A\u0000 part\u0000 category',
            'A part\u0007 category',
            'A\u001f part category',
            'A part\u007f category',
            '\u0001A part category',
            'A part\u0085 category',
            'A part category\u200e',
            'A part cat\u200fegory',
            'A\u0006 part\u007f categ\nory\r',
        ]

        for val in values:
            response = self.patch(url, {'description': val}, expected_code=200)

            self.assertEqual(response.data['description'], 'A part category')

    def test_category_delete_blocked(self):
        """A category cannot be deleted (with its parts) if any part cannot be deleted."""
        from common.settings import set_global_setting

        def setup_category():
            """Create a category, with a child category, each with an inactive part."""
            cat = PartCategory.objects.create(name='To delete', description='Delete me')
            child = PartCategory.objects.create(
                name='Child', description='Child category', parent=cat
            )
            parts = [
                Part.objects.create(
                    name=f'Part {c.pk}', description='A part', category=c, active=False
                )
                for c in [cat, child]
            ]
            return cat, child, parts

        def check_blocked(cat, child, parts, msg, cascade=True):
            """Attempt to delete the category, and check that nothing was changed."""
            url = reverse('api-part-category-detail', kwargs={'pk': cat.pk})
            response = self.delete(
                url,
                {'delete_parts': True, 'delete_child_categories': cascade},
                expected_code=400,
            )
            self.assertIn('cannot be deleted', str(response.data))
            self.assertIn(msg, str(response.data))

            # Nothing has been deleted or moved
            for obj in [cat, child, *parts]:
                obj.refresh_from_db()

            self.assertEqual(child.parent, cat)
            for p in parts:
                self.assertIn(p.category, [cat, child])

        set_global_setting('PART_ENABLE_LOCKING', True)
        set_global_setting('PART_ALLOW_DELETE_FROM_ASSEMBLY', False)

        # 1. An active part (in a child category) blocks deletion
        cat, child, parts = setup_category()
        Part.objects.filter(pk=parts[1].pk).update(active=True)
        check_blocked(cat, child, parts, 'still active')

        # ... unless the child category is not deleted (only direct parts are deleted)
        self.delete(
            reverse('api-part-category-detail', kwargs={'pk': cat.pk}),
            {'delete_parts': True, 'delete_child_categories': False},
            expected_code=204,
        )
        with self.assertRaises(Part.DoesNotExist):
            parts[0].refresh_from_db()
        parts[1].refresh_from_db()

        # 2. A locked part blocks deletion
        cat, child, parts = setup_category()
        Part.objects.filter(pk=parts[0].pk).update(locked=True)
        check_blocked(cat, child, parts, 'locked')

        # 3. A part which is used in an assembly blocks deletion
        cat, child, parts = setup_category()
        assembly = Part.objects.create(
            name='Assembly', description='An assembly', assembly=True
        )
        BomItem.objects.create(part=assembly, sub_part=parts[1], quantity=1)
        check_blocked(cat, child, parts, 'used in an assembly')

        # Once the assembly restriction is lifted, the category can be deleted
        set_global_setting('PART_ALLOW_DELETE_FROM_ASSEMBLY', True)

        self.delete(
            reverse('api-part-category-detail', kwargs={'pk': cat.pk}),
            {'delete_parts': True, 'delete_child_categories': True},
            expected_code=204,
        )

        for obj in [cat, child, *parts]:
            with self.assertRaises(obj.__class__.DoesNotExist):
                obj.refresh_from_db()

    def test_category_delete(self):
        """Test category deletion with different parameters."""
        for delete_child_categories in [False, True]:
            for delete_parts in [False, True]:
                # Create a parent category
                parent_category = PartCategory.objects.create(
                    name='Parent category',
                    description='This is the parent category where the child categories and parts are moved to',
                    parent=None,
                )

                category_count_before = PartCategory.objects.count()

                # Create a category to delete
                cat_to_delete = PartCategory.objects.create(
                    name='Category to delete',
                    description='This is the category to be deleted',
                    parent=parent_category,
                )

                url = reverse(
                    'api-part-category-detail', kwargs={'pk': cat_to_delete.id}
                )

                parts = []
                # Create parts in the category to be deleted
                for jj in range(3):
                    parts.append(
                        Part.objects.create(
                            name=f'Part {"A" if delete_child_categories else "B"}{"C" if delete_parts else "D"}-{jj}',
                            description='Child part of the deleted category',
                            category=cat_to_delete,
                            active=False,
                        )
                    )

                child_categories = []
                child_categories_parts = []
                # Create child categories under the category to be deleted
                for ii in range(3):
                    child = PartCategory.objects.create(
                        name=f'Child parent_cat {ii}',
                        description='A child category of the deleted category',
                        parent=cat_to_delete,
                    )
                    child_categories.append(child)

                    # Create parts in the child categories
                    for jj in range(3):
                        child_categories_parts.append(
                            Part.objects.create(
                                name=f'Part xyz {jj}_{ii}-{"E" if delete_child_categories else "F"}{"G" if delete_parts else "H"}',
                                description='Child part in the child category of the deleted category',
                                category=child,
                                active=False,
                            )
                        )

                # Delete the created category (sub categories and their parts will be moved under the parent)
                params = {
                    'delete_parts': delete_parts,
                    'delete_child_categories': delete_child_categories,
                }

                self.delete(url, params, expected_code=204)

                if delete_parts:
                    # Check if all parts deleted
                    for p in parts:
                        with self.assertRaises(Part.DoesNotExist):
                            p.refresh_from_db()
                else:
                    # parts moved to the parent category
                    for part in parts:
                        part.refresh_from_db()
                        self.assertEqual(part.category, parent_category)

                    if delete_child_categories:
                        for part in child_categories_parts:
                            part.refresh_from_db()
                            self.assertEqual(part.category, parent_category)

                if delete_child_categories:
                    # Check if all categories are deleted
                    self.assertEqual(
                        PartCategory.objects.count(), category_count_before
                    )
                else:
                    #  Check if all subcategories to parent moved to parent and all parts deleted
                    for child in child_categories:
                        child.refresh_from_db()
                        self.assertEqual(child.parent, parent_category)

    def test_structural(self):
        """Test the effectiveness of structural categories.

        Make sure:
        - Parts cannot be created in structural categories
        - Parts cannot be assigned to structural categories
        """
        # Create our structural part category
        structural_category = PartCategory.objects.create(
            name='Structural category',
            description='This is the structural category',
            parent=None,
            structural=True,
        )

        part_count_before = Part.objects.count()

        # Make sure that we get an error if we try to create part in the structural category
        with self.assertRaises(ValidationError):
            part = Part.objects.create(
                name='-',
                description='Part which shall not be created',
                category=structural_category,
            )

        # Ensure that the part really did not get created in the structural category
        self.assertEqual(part_count_before, Part.objects.count())

        # Create a non structural category for test part category change
        non_structural_category = PartCategory.objects.create(
            name='Non-structural category',
            description='This is a non-structural category',
            parent=None,
            structural=False,
        )

        # Create the test part assigned to a non-structural category
        part = Part.objects.create(
            name='-',
            description='Part which category will be changed to structural',
            category=non_structural_category,
        )

        # Assign the test part to a structural category and make sure it gives an error
        part.category = structural_category
        with self.assertRaises(ValidationError):
            part.save()

        # Ensure that the part did not get saved to the DB
        part.refresh_from_db()
        self.assertEqual(part.category.pk, non_structural_category.pk)

    def test_path_detail(self):
        """Test path_detail information."""
        url = reverse('api-part-category-detail', kwargs={'pk': 5})

        # First, request without path detail
        response = self.get(url, {'path_detail': False}, expected_code=200)

        # Check that the path detail information is not included
        self.assertNotIn('path', response.data.keys())

        # Now, request *with* path detail
        response = self.get(url, {'path_detail': True}, expected_code=200)

        self.assertIn('path', response.data.keys())

        path = response.data['path']

        self.assertEqual(len(path), 3)
        self.assertEqual(path[0]['name'], 'Electronics')
        self.assertEqual(path[1]['name'], 'IC')
        self.assertEqual(path[2]['name'], 'MCU')

    def test_part_category_tree(self):
        """Test the PartCategoryTree API endpoint."""
        # Create a number of new part categories
        loc = None

        for idx in range(50):
            loc = PartCategory.objects.create(
                name=f'Test Category {idx}',
                description=f'Test category {idx}',
                parent=loc,
            )

        with self.assertNumQueriesLessThan(15):
            response = self.get(reverse('api-part-category-tree'), expected_code=200)

        self.assertEqual(len(response.data), PartCategory.objects.count())

        for item in response.data:
            category = PartCategory.objects.get(pk=item['pk'])
            parent = category.parent.pk if category.parent else None
            subcategories = category.get_descendants(include_self=False).count()

            self.assertEqual(item['name'], category.name)
            self.assertEqual(item['parent'], parent)
            self.assertEqual(item['subcategories'], subcategories)

    def test_part_category_default_location(self):
        """Test default location propagation through location trees."""
        """Making a tree structure like this:
        main
        loc 2
            sub1
                sub2
                loc 3
                    sub3
                    loc 4
                        sub4
                    sub5
        Expected behaviour:
        main parent loc: Out of test scope. Parent category data not controlled by the test
        sub1 parent loc: loc 2
        sub2 parent loc: loc 2
        sub3 parent loc: loc 3
        sub4 parent loc: loc 4
        sub5 parent loc: loc 3
        """
        main = PartCategory.objects.create(
            name='main',
            parent=PartCategory.objects.first(),
            default_location=StockLocation.objects.get(id=2),
        )
        sub1 = PartCategory.objects.create(name='sub1', parent=main)
        sub2 = PartCategory.objects.create(
            name='sub2', parent=sub1, default_location=StockLocation.objects.get(id=3)
        )
        sub3 = PartCategory.objects.create(
            name='sub3', parent=sub2, default_location=StockLocation.objects.get(id=4)
        )
        sub4 = PartCategory.objects.create(name='sub4', parent=sub3)
        sub5 = PartCategory.objects.create(name='sub5', parent=sub2)
        Part.objects.create(name='test', category=sub4)

        # This query will trigger an internal server error if annotation results are not limited to 1
        url = reverse('api-part-list')
        response = self.get(url, expected_code=200)

        # sub1, expect main to be propagated
        url = reverse('api-part-category-detail', kwargs={'pk': sub1.pk})
        response = self.get(url, expected_code=200)
        self.assertEqual(
            response.data['parent_default_location'], main.default_location.pk
        )

        # sub2, expect main to be propagated
        url = reverse('api-part-category-detail', kwargs={'pk': sub2.pk})
        response = self.get(url, expected_code=200)
        self.assertEqual(
            response.data['parent_default_location'], main.default_location.pk
        )

        # sub3, expect sub2 to be propagated
        url = reverse('api-part-category-detail', kwargs={'pk': sub3.pk})
        response = self.get(url, expected_code=200)
        self.assertEqual(
            response.data['parent_default_location'], sub2.default_location.pk
        )

        # sub4, expect sub3 to be propagated
        url = reverse('api-part-category-detail', kwargs={'pk': sub4.pk})
        response = self.get(url, expected_code=200)
        self.assertEqual(
            response.data['parent_default_location'], sub3.default_location.pk
        )

        # sub5, expect sub2 to be propagated
        url = reverse('api-part-category-detail', kwargs={'pk': sub5.pk})
        response = self.get(url, expected_code=200)
        self.assertEqual(
            response.data['parent_default_location'], sub2.default_location.pk
        )


class PartOptionsAPITest(InvenTreeAPITestCase):
    """Tests for the various OPTIONS endpoints in the /part/ API.

    Ensure that the required field details are provided!
    """

    roles = ['part.add', 'part_category.view']

    def test_part(self):
        """Test the Part API OPTIONS."""
        actions = self.getActions(reverse('api-part-list'))['POST']

        # Check that a bunch o' fields are contained
        for f in ['assembly', 'component', 'description', 'image', 'IPN']:
            self.assertIn(f, actions.keys())

        # Active is a 'boolean' field
        active = actions['active']

        self.assertTrue(active['default'])
        self.assertEqual(active['help_text'], 'Is this part active?')
        self.assertEqual(active['type'], 'boolean')
        self.assertEqual(active['read_only'], False)

        # String field
        ipn = actions['IPN']
        self.assertEqual(ipn['type'], 'string')
        self.assertFalse(ipn['required'])
        self.assertEqual(ipn['max_length'], 100)
        self.assertEqual(ipn['help_text'], 'Internal Part Number')

        # Related field
        category = actions['category']

        self.assertEqual(category['type'], 'related field')
        self.assertFalse(category['required'])
        self.assertFalse(category['read_only'])
        self.assertEqual(category['label'], 'Category')
        self.assertEqual(category['model'], 'partcategory')
        self.assertEqual(category['api_url'], reverse('api-part-category-list'))
        self.assertEqual(category['help_text'], 'Part category')

    def test_part_label_translation(self):
        """Test that 'label' values are correctly translated."""
        response = self.options(reverse('api-part-list'))

        labels = {
            'IPN': 'IPN',
            'category': 'Category',
            'assembly': 'Assembly',
            'ordering': 'On Order',
            'stock_item_count': 'Stock Items',
        }

        help_text = {
            'IPN': 'Internal Part Number',
            'active': 'Is this part active?',
            'barcode_hash': 'Unique hash of barcode data',
            'category': 'Part category',
        }

        # Check basic return values
        for field, value in labels.items():
            self.assertEqual(response.data['actions']['POST'][field]['label'], value)

        for field, value in help_text.items():
            self.assertEqual(
                response.data['actions']['POST'][field]['help_text'], value
            )

        # Check again, with a different locale
        response = self.options(
            reverse('api-part-list'), headers={'Accept-Language': 'de'}
        )

        translated = {
            'IPN': 'IPN (Interne Produktnummer)',
            'category': 'Kategorie',
            'assembly': 'Baugruppe',
            'ordering': 'Bestellt',
            'stock_item_count': 'Lagerartikel',
        }

        for field, value in translated.items():
            label = response.data['actions']['POST'][field]['label']
            self.assertEqual(label, value)

    def test_category(self):
        """Test the PartCategory API OPTIONS endpoint."""
        actions = self.getActions(reverse('api-part-category-list'))

        # actions should *not* contain 'POST' as we do not have the correct role
        self.assertNotIn('POST', actions)

        self.assignRole('part_category.add')

        actions = self.getActions(reverse('api-part-category-list'))['POST']

        name = actions['name']

        self.assertTrue(name['required'])
        self.assertEqual(name['label'], 'Name')

        loc = actions['default_location']
        self.assertEqual(loc['api_url'], reverse('api-location-list'))

    def test_bom_item(self):
        """Test the BomItem API OPTIONS endpoint."""
        actions = self.getActions(reverse('api-bom-list'))['POST']

        inherited = actions['inherited']

        self.assertEqual(inherited['type'], 'boolean')

        # 'part' reference
        part = actions['part']

        self.assertTrue(part['required'])
        self.assertFalse(part['read_only'])
        self.assertTrue(part['filters']['assembly'])

        # 'sub_part' reference
        sub_part = actions['sub_part']

        self.assertTrue(sub_part['required'])
        self.assertEqual(sub_part['type'], 'related field')
        self.assertTrue(sub_part['filters']['component'])


class PartAPITestBase(InvenTreeAPITestCase):
    """Base class for running tests on the Part API endpoints."""

    fixtures = [
        'category',
        'part',
        'location',
        'bom',
        'build',
        'company',
        'test_templates',
        'manufacturer_part',
        'params',
        'supplier_part',
        'order',
        'stock',
    ]

    roles = [
        'part.change',
        'part.add',
        'part.delete',
        'part_category.change',
        'part_category.add',
        'pricing.view',
        'stock_location.view',
    ]


class PartAPITest(PartAPITestBase):
    """Series of tests for the Part DRF API."""

    fixtures = [
        'category',
        'part',
        'location',
        'bom',
        'company',
        'test_templates',
        'manufacturer_part',
        'params',
        'supplier_part',
        'order',
    ]

    def test_get_categories(self):
        """Test that we can retrieve list of part categories, with various filtering options."""
        url = reverse('api-part-category-list')

        # Request *all* part categories
        response = self.get(url)

        self.assertEqual(len(response.data), 8)

        # Request top-level part categories only
        response = self.get(url, {'cascade': False})

        self.assertEqual(len(response.data), 2)

        # Children of PartCategory<1>, cascade
        response = self.get(url, {'parent': 1, 'cascade': 'true'})

        self.assertEqual(len(response.data), 5)

        # Children of PartCategory<1>, do not cascade
        response = self.get(url, {'parent': 1, 'cascade': 'false'})
        self.assertEqual(len(response.data), 3)

        # Children of PartCategory<7>, with or without cascade
        # Only 1 child in either case
        for cascade in ['true', 'false']:
            response = self.get(url, {'parent': 7, 'cascade': cascade})
            self.assertEqual(len(response.data), 1)

    def test_add_categories(self):
        """Check that we can add categories."""
        data = {'name': 'Animals', 'description': 'All animals go here'}

        url = reverse('api-part-category-list')
        response = self.post(url, data)

        parent = response.data['pk']

        # Add some sub-categories to the top-level 'Animals' category
        for animal in ['cat', 'dog', 'zebra']:
            data = {'name': animal, 'description': 'A sort of animal', 'parent': parent}
            response = self.post(url, data)
            self.assertEqual(response.data['parent'], parent)
            self.assertEqual(response.data['name'], animal)
            self.assertEqual(response.data['pathstring'], 'Animals/' + animal)

        # There should be now 8 categories
        response = self.get(url)
        self.assertEqual(len(response.data), 12)

    def test_cat_detail(self):
        """Test the PartCategoryDetail API endpoint."""
        url = reverse('api-part-category-detail', kwargs={'pk': 4})
        response = self.get(url)

        # Test that we have retrieved the category
        self.assertEqual(response.data['description'], 'Integrated Circuits')
        self.assertEqual(response.data['parent'], 1)

        # Change some data and post it back
        data = response.data
        data['name'] = 'Changing category'
        data['parent'] = None
        data['description'] = 'Changing the description'
        response = self.patch(url, data)
        self.assertEqual(response.data['description'], 'Changing the description')
        self.assertIsNone(response.data['parent'])

    def test_filter_parts(self):
        """Test part filtering using the API."""
        url = reverse('api-part-list')
        data = {'cascade': True}
        response = self.get(url, data)
        self.assertEqual(len(response.data), Part.objects.count())

        # Test filtering parts by category
        data = {'category': 2}
        response = self.get(url, data)

        # There should only be 2 objects in category C
        self.assertEqual(len(response.data), 2)

        for part in response.data:
            self.assertEqual(part['category'], 2)

    def test_filter_by_in_bom(self):
        """Test that we can filter part list by the 'in_bom_for' parameter."""
        url = reverse('api-part-list')

        response = self.get(url, {'in_bom_for': 100}, expected_code=200)

        self.assertEqual(len(response.data), 4)

    def test_filter_by_related(self):
        """Test that we can filter by the 'related' status."""
        url = reverse('api-part-list')

        # Initially there are no relations, so this should return zero results
        response = self.get(url, {'related': 1}, expected_code=200)
        self.assertEqual(len(response.data), 0)

        # Add some relationships
        PartRelated.objects.create(
            part_1=Part.objects.get(pk=1), part_2=Part.objects.get(pk=2)
        )

        PartRelated.objects.create(
            part_2=Part.objects.get(pk=1), part_1=Part.objects.get(pk=3)
        )

        response = self.get(url, {'related': 1}, expected_code=200)
        self.assertEqual(len(response.data), 2)

    def test_exclude_related(self):
        """Test that we can exclude parts related to a specific part ID."""
        url = reverse('api-part-list')

        # Get initial count of all parts
        response = self.get(url, {}, expected_code=200)
        initial_count = len(response.data)

        # Add some relationships
        PartRelated.objects.create(
            part_1=Part.objects.get(pk=1), part_2=Part.objects.get(pk=2)
        )

        PartRelated.objects.create(
            part_2=Part.objects.get(pk=1), part_1=Part.objects.get(pk=3)
        )

        # Test excluding parts related to part 1
        # Parts 2 and 3 are related to part 1, so they should be excluded
        response = self.get(url, {'exclude_related': 1}, expected_code=200)
        self.assertEqual(len(response.data), initial_count - 2)

        # Verify that parts 2 and 3 are not in the results
        part_ids = [part['pk'] for part in response.data]
        self.assertNotIn(2, part_ids)
        self.assertNotIn(3, part_ids)

        self.assertIn(1, part_ids)

        # Test excluding with a part that has no relations
        # This should return all parts
        response = self.get(url, {'exclude_related': 99}, expected_code=200)
        self.assertEqual(len(response.data), initial_count)

    def test_related_pricing_permissions(self):
        """Nested part detail for a PartRelated record must respect the pricing role.

        The part detail serializers are declared directly as nested fields,
        and so do not receive the request at construction time.
        """
        relation = PartRelated.objects.create(
            part_1=Part.objects.get(pk=1), part_2=Part.objects.get(pk=2)
        )

        url = reverse('api-part-related-detail', kwargs={'pk': relation.pk})

        def check(pricing: bool):
            data = self.get(url, expected_code=200).data

            for key, pk in [('part_1_detail', 1), ('part_2_detail', 2)]:
                self.assertEqual(data[key]['pk'], pk)

                for field in ['pricing_min', 'pricing_max', 'pricing_updated']:
                    self.assertEqual(field in data[key], pricing)

        self.clearRoles()
        self.assignRole('part.view')
        check(pricing=False)

        self.assignRole('pricing.view')
        check(pricing=True)

    def test_exclude_id(self):
        """Test that we can exclude parts by ID using the exclude_id parameter."""
        url = reverse('api-part-list')

        # Get initial count of all parts
        response = self.get(url, {}, expected_code=200)
        initial_count = len(response.data)
        all_part_ids = {part['pk'] for part in response.data}

        #  Exclude a single valid part ID
        response = self.get(url, {'exclude_id': '1'}, expected_code=200)
        self.assertEqual(len(response.data), initial_count - 1)
        part_ids = {part['pk'] for part in response.data}
        self.assertNotIn(1, part_ids)

        # Exclude multiple valid part IDs (comma-separated)
        response = self.get(url, {'exclude_id': '1,2,3'}, expected_code=200)
        self.assertEqual(len(response.data), initial_count - 3)
        part_ids = {part['pk'] for part in response.data}
        self.assertNotIn(1, part_ids)
        self.assertNotIn(2, part_ids)
        self.assertNotIn(3, part_ids)

        #  Exclude non-existent part ID (should not affect results)
        non_existent_id = max(all_part_ids) + 1000
        response = self.get(
            url, {'exclude_id': str(non_existent_id)}, expected_code=200
        )
        self.assertEqual(len(response.data), initial_count)

        # Exclude with empty string (should return all parts)
        response = self.get(url, {'exclude_id': ''}, expected_code=200)
        self.assertEqual(len(response.data), initial_count)

        # Invalid input - non-numeric value (should raise ValidationError)
        response = self.get(url, {'exclude_id': 'abc'}, expected_code=400)

        # Zero as ID
        response = self.get(url, {'exclude_id': '0'}, expected_code=200)
        # Assuming 0 is not a valid part ID in the system
        self.assertEqual(len(response.data), initial_count)

    def test_filter_by_bom_valid(self):
        """Test the 'bom_valid' Part API filter."""
        url = reverse('api-part-list')

        # Create a new assembly
        assembly = Part.objects.create(
            name='Test Assembly',
            description='A test assembly with a valid BOM',
            category=PartCategory.objects.first(),
            assembly=True,
            active=True,
        )

        sub_part = Part.objects.create(
            name='Sub Part',
            description='A sub part for the assembly',
            category=PartCategory.objects.first(),
            component=True,
            assembly=False,
            active=True,
        )

        assembly.refresh_from_db()
        sub_part.refresh_from_db()

        # Link the sub part to the assembly via a BOM
        bom_item = BomItem.objects.create(
            part=assembly, sub_part=sub_part, raw_amount='10', quantity=10
        )

        filters = {'active': True, 'assembly': True, 'bom_valid': True}

        # Initially, there are no parts with a valid BOM
        response = self.get(url, filters, expected_code=200)

        self.assertEqual(len(response.data), 0)

        # Validate the BOM assembly
        assembly.validate_bom(self.user)

        response = self.get(url, filters)

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], assembly.pk)

        # Adjust the 'quantity' of the BOM item to make it invalid
        bom_item.set_quantity(15)
        bom_item.save()

        response = self.get(url, filters)
        self.assertEqual(len(response.data), 0)

        # Adjust it back again - should be valid again
        bom_item.set_quantity(10)
        bom_item.save()

        response = self.get(url, filters)
        self.assertEqual(len(response.data), 1)

        # Test the BOM validation API endpoint
        bom_url = reverse('api-part-bom-validate', kwargs={'pk': assembly.pk})

        # Initially, we do not have the required role permissions
        self.get(bom_url, expected_code=403)

        # Add required role
        self.assignRole('bom.add')

        # Now we should be able to validate the BOM via the API
        data = self.get(bom_url, expected_code=200).data

        self.assertEqual(data['bom_validated'], True)
        self.assertEqual(data['bom_checked_by'], self.user.pk)
        self.assertEqual(data['bom_checked_by_detail']['username'], self.user.username)
        self.assertIsNotNone(data['bom_checked_date'])

        # Now, let's try to validate and invalidate the assembly BOM via the API
        bom_item.raw_amount = '  99'
        bom_item.save()

        data = self.get(bom_url, expected_code=200).data
        self.assertEqual(data['bom_validated'], False)

        self.patch(bom_url, {'valid': True}, expected_code=200)
        data = self.get(bom_url, expected_code=200).data
        self.assertEqual(data['bom_validated'], True)

        assembly.refresh_from_db()
        self.assertTrue(assembly.bom_validated)

        # And, we can also invalidate the BOM via the API
        self.patch(bom_url, {'valid': False}, expected_code=200)
        data = self.get(bom_url, expected_code=200).data
        self.assertEqual(data['bom_validated'], False)

        assembly.refresh_from_db()
        self.assertFalse(assembly.bom_validated)

    def test_filter_by_starred(self):
        """Test by 'starred' filter."""
        url = reverse('api-part-list')

        # All parts
        n = Part.objects.count()

        # Initially, there are no starred parts
        response = self.get(url, {'starred': True}, expected_code=200)
        self.assertEqual(len(response.data), 0)

        response = self.get(url, {'starred': False, 'limit': 1}, expected_code=200)
        self.assertEqual(response.data['count'], n)

        # Star a part
        part = Part.objects.first()
        part.set_starred(self.user, True)

        # Fetch data again
        response = self.get(url, {'starred': True}, expected_code=200)
        self.assertEqual(len(response.data), 1)

        response = self.get(url, {'starred': False, 'limit': 1}, expected_code=200)
        self.assertEqual(response.data['count'], n - 1)

    def test_filter_by_convert(self):
        """Test that we can correctly filter the Part list by conversion options."""
        category = PartCategory.objects.get(pk=3)

        # First, construct a set of template / variant parts
        master_part = Part.objects.create(
            name='Master',
            description='Master part which has some variants',
            category=category,
            is_template=True,
        )

        # Construct a set of variant parts
        variants = []

        for color in ['Red', 'Green', 'Blue', 'Yellow', 'Pink', 'Black']:
            variants.append(
                Part.objects.create(
                    name=f'{color} Variant',
                    description='Variant part with a specific color',
                    variant_of=master_part,
                    category=category,
                )
            )

        url = reverse('api-part-list')

        # An invalid part ID will return an error
        response = self.get(url, {'convert_from': 999999}, expected_code=400)

        self.assertIn('Select a valid choice', str(response.data['convert_from']))

        for variant in variants:
            response = self.get(url, {'convert_from': variant.pk}, expected_code=200)

            # There should be the same number of results for each request
            self.assertEqual(len(response.data), 6)

            id_values = [p['pk'] for p in response.data]

            self.assertIn(master_part.pk, id_values)

            for v in variants:
                # Check that all *other* variants are included also
                if v == variant:
                    continue

                self.assertIn(v.pk, id_values)

    def test_filter_is_variant(self):
        """Test the is_variant filter."""
        url = reverse('api-part-list')

        all_count = Part.objects.all().count()
        no_var_count = Part.objects.filter(variant_of__isnull=True).count()

        response = self.get(url, {'is_variant': False}, expected_code=200)
        self.assertEqual(no_var_count, len(response.data))

        response = self.get(url, {'is_variant': True}, expected_code=200)
        self.assertEqual(all_count - no_var_count, len(response.data))

    def test_include_children(self):
        """Test the special 'include_child_categories' flag.

        If provided, parts are provided for ANY child category (recursive)
        """
        url = reverse('api-part-list')
        data = {'category': 1, 'cascade': True}

        # Now request to include child categories
        response = self.get(url, data)

        # Now there should be 5 total parts
        self.assertEqual(len(response.data), 3)

    def test_get_thumbs(self):
        """Return list of part thumbnails."""
        url = reverse('api-part-thumbs')

        self.get(url)

    def test_thumbs_permission(self):
        """The part thumbnail list requires the 'part.view' role."""
        url = reverse('api-part-thumbs')

        part = Part.objects.get(pk=1)
        Part.objects.filter(pk=part.pk).update(image='part_images/thumb_perm_test.png')

        def matches(response):
            """Return the thumbnail entries which reference the test image."""
            return [
                row
                for row in response.data
                if 'thumb_perm_test' in str(row.get('image', ''))
            ]

        # With the 'part.view' role, the image is returned (control)
        response = self.get(url, {'search': part.name}, expected_code=200)
        self.assertEqual(len(matches(response)), 1)

        # Without any roles, the thumbnail list (and search) is denied
        self.clearRoles()

        for params in [{}, {'search': part.name}]:
            response = self.get(url, params, expected_code=403)
            self.assertNotIn('thumb_perm_test', str(response.data))

        # Restore the 'part.view' role - access is granted again
        self.assignRole('part.view')

        response = self.get(url, {'search': part.name}, expected_code=200)
        self.assertEqual(len(matches(response)), 1)

    def test_paginate(self):
        """Test pagination of the Part list API."""
        for n in [1, 5, 10]:
            response = self.get(reverse('api-part-list'), {'limit': n})

            data = response.data

            self.assertIn('count', data)
            self.assertIn('results', data)

            self.assertEqual(len(data['results']), n)

    def test_template_filters(self):
        """Unit tests for API filters related to template parts.

        Test:
        - variant_of : Return children of specified part
        - ancestor : Return descendants of specified part

        Uses the 'chair template' part (pk=10000)
        """
        url = reverse('api-part-list')

        response = self.get(url, {'variant_of': 10000}, expected_code=200)

        # 3 direct children of template part
        self.assertEqual(len(response.data), 3)

        response = self.get(url, {'ancestor': 10000}, expected_code=200)

        # 4 total descendants
        self.assertEqual(len(response.data), 4)

        # Use the 'green chair' as our reference
        response = self.get(url, {'variant_of': 10003}, expected_code=200)

        self.assertEqual(len(response.data), 1)

        response = self.get(url, {'ancestor': 10003}, expected_code=200)

        self.assertEqual(len(response.data), 1)

        # Add some more variants

        p = Part.objects.get(pk=10004)

        for i in range(100):
            Part.objects.create(
                name=f'Chair variant {i}',
                description='A new chair variant',
                variant_of=p,
            )

        # There should still be only one direct variant
        response = self.get(url, {'variant_of': 10003}, expected_code=200)

        self.assertEqual(len(response.data), 1)

        # However, now should be 101 descendants
        response = self.get(url, {'ancestor': 10003}, expected_code=200)

        self.assertEqual(len(response.data), 101)

    def test_variant_stock(self):
        """Unit tests for the 'variant_stock' annotation, which provides a stock count for *variant* parts."""
        # Ensure the MPTT structure is in a known state before running tests

        # Initially, there are no "chairs" in stock,
        # so each 'chair' template should report variant_stock=0
        url = reverse('api-part-list')

        # Look at the "detail" URL for the master chair template
        response = self.get('/api/part/10000/', {}, expected_code=200)

        # This part should report 'zero' as variant stock
        self.assertEqual(response.data['variant_stock'], 0)

        # Grab a list of all variant chairs *under* the master template
        response = self.get(url, {'ancestor': 10000}, expected_code=200)

        # 4 total descendants
        self.assertEqual(len(response.data), 4)

        for variant in response.data:
            self.assertEqual(variant['variant_stock'], 0)

        # Now, let's make some variant stock
        for variant in Part.objects.get(pk=10000).get_descendants(include_self=False):
            StockItem.objects.create(part=variant, quantity=100)

        response = self.get('/api/part/10000/', {}, expected_code=200)

        self.assertEqual(response.data['in_stock'], 0)
        self.assertEqual(response.data['variant_stock'], 400)

        # Check that each variant reports the correct stock quantities
        response = self.get(url, {'ancestor': 10000}, expected_code=200)

        expected_variant_stock = {10001: 0, 10002: 0, 10003: 100, 10004: 0}

        for variant in response.data:
            self.assertEqual(variant['in_stock'], 100)
            self.assertEqual(
                variant['variant_stock'], expected_variant_stock[variant['pk']]
            )

        # Add some 'sub variants' for the green chair variant
        green_chair = Part.objects.get(pk=10004)

        for i in range(10):
            gcv = Part.objects.create(
                name=f'GC Var {i}',
                description='Green chair variant',
                variant_of=green_chair,
            )

            StockItem.objects.create(part=gcv, quantity=50)

        # Spot check of some values
        response = self.get('/api/part/10000/', {})
        self.assertEqual(response.data['variant_stock'], 900)

        response = self.get('/api/part/10004/', {})
        self.assertEqual(response.data['variant_stock'], 500)

    def test_part_download(self):
        """Test download of part data via the API."""
        url = reverse('api-part-list')

        required_cols = [
            'ID',
            'Name',
            'Description',
            'Total Stock',
            'Category Name',
            'Keywords',
            'Is Template',
            'Virtual',
            'Trackable',
            'Active',
            'Creation Date',
            'On Order',
            'In Stock',
            'Link',
        ]

        excluded_cols = ['lft', 'rght', 'level', 'tree_id', 'metadata']

        with self.export_data(url, export_format='csv') as data_file:
            data = self.process_csv(
                data_file,
                excluded_cols=excluded_cols,
                required_cols=required_cols,
                required_rows=Part.objects.count(),
            )

            for row in data:
                part = Part.objects.get(pk=row['ID'])

                if part.IPN:
                    self.assertEqual(part.IPN, row['IPN'])

                self.assertEqual(part.name, row['Name'])
                self.assertEqual(part.description, row['Description'])

                if part.category:
                    self.assertEqual(part.category.name, row['Category Name'])

    def test_date_filters(self):
        """Test that the creation date filters work correctly."""
        url = reverse('api-part-list')

        response = self.get(url)

        n = len(response.data)

        date_compare = datetime.fromisoformat('2019-01-01')

        # Filter by creation date
        response = self.get(url, {'created_before': '2019-01-01'}, expected_code=200)

        self.assertLess(len(response.data), n)
        self.assertGreater(len(response.data), 0)

        for item in response.data:
            self.assertIsNotNone(item['creation_date'])

            date = datetime.fromisoformat(item['creation_date'])
            self.assertLessEqual(date, date_compare)

        response = self.get(url, {'created_after': '2019-01-01'}, expected_code=200)

        self.assertLess(len(response.data), n)
        self.assertGreater(len(response.data), 0)

        for item in response.data:
            self.assertIsNotNone(item['creation_date'])

            date = datetime.fromisoformat(item['creation_date'])
            self.assertGreaterEqual(date, date_compare)

    def test_output_options(self):
        """Test the output options for PartList list."""
        self.run_output_test(
            reverse('api-part-list'),
            [
                ('location_detail', 'default_location_detail'),
                'parameters',
                ('path_detail', 'category_path'),
                ('pricing', 'pricing_min'),
                ('pricing', 'pricing_updated'),
            ],
            assert_subset=True,
        )

    def test_pricing_info(self):
        """Test annotation of 'pricing' detail against a Part instance."""
        part = Part.objects.first()
        url = reverse('api-part-detail', kwargs={'pk': part.pk})

        pricing_fields = ['pricing_min', 'pricing_max', 'pricing_updated']

        for included in [True, False]:
            response = self.get(url, {'pricing': included}, expected_code=200)

            for field in pricing_fields:
                if included:
                    self.assertIn(field, response.data)
                else:
                    self.assertNotIn(field, response.data)

        # Without the 'pricing' role, pricing fields are never included
        self.clearRoles()
        self.assignRole('part.view')

        response = self.get(url, {'pricing': True}, expected_code=200)

        for field in pricing_fields:
            self.assertNotIn(field, response.data)

    def test_parameters_info(self):
        """Test annotation of 'parameters' detail against a Part instance."""
        part = Part.objects.first()
        url = reverse('api-part-detail', kwargs={'pk': part.pk})

        for included in [True, False]:
            response = self.get(url, {'parameters': included}, expected_code=200)

            if included:
                self.assertIn('parameters', response.data)
            else:
                self.assertNotIn('parameters', response.data)

    def test_category_detail(self):
        """Test annotation of 'category_detail' against a Part instance."""
        part = Part.objects.get(pk=1)
        url = reverse('api-part-detail', kwargs={'pk': part.pk})

        for included in [True, False]:
            response = self.get(url, {'category_detail': included}, expected_code=200)

            if not included:
                self.assertNotIn('category_detail', response.data)
                continue

            self.assertIn('category_detail', response.data)
            category = response.data['category_detail']

            for field in ['name', 'description', 'structural']:
                self.assertIn(field, category)

    @override_settings(
        TESTING_TABLE_EVENTS=True,
        PLUGIN_TESTING_EVENTS=True,
        PLUGIN_TESTING_EVENTS_ASYNC=True,
    )
    def test_bulk_update(self):
        """Test that we can bulk-update a set of parts via the API.

        Test that:
            - All parts are updated correctly
            - Instance saved events are offloaded to the background worker
        """
        from django_q.models import OrmQ

        self.assignRole('part.change')

        set_global_setting('ENABLE_PLUGINS_EVENTS', True)

        # Create a bunch of parts
        parts = [
            Part.objects.create(
                name=f'Bulk part {i}',
                description='A part for bulk update testing',
                category=PartCategory.objects.first(),
                active=True,
            )
            for i in range(10)
        ]

        for part in parts:
            self.assertTrue(part.active)

        # Clear out event registry
        OrmQ.objects.all().delete()

        # Bulk update all parts to be inactive
        response = self.patch(
            reverse('api-part-list'),
            {'active': False, 'items': [part.pk for part in parts]},
            expected_code=200,
            benchmark=True,
            max_query_count=250,
            max_query_time=2.0,
        )

        self.assertEqual(len(response.data['items']), len(parts))

        # Check that events have been registered
        self.assertGreaterEqual(OrmQ.objects.count(), 2 * len(parts))

        # Check that 'active' parameter has been updated for all parts
        for part in parts:
            part.refresh_from_db()
            self.assertFalse(part.active)

            self.assertIsNotNone(
                findOffloadedEvent('part_part.saved', matching_kwargs={'id': part.pk}),
                f'part_part.saved event not found for part {part.pk} not found in offloaded events',
            )

            self.assertIsNotNone(
                findOffloadedTask(
                    'part.tasks.rebuild_supplier_parts', matching_args=[part.pk]
                ),
                f'rebuild_supplier_parts task not found for part {part.pk} not found in offloaded tasks',
            )

        set_global_setting('ENABLE_PLUGINS_EVENTS', False)


class PartCreationTests(PartAPITestBase):
    """Tests for creating new Part instances via the API."""

    def test_default_values(self):
        """Tests for 'default' values.

        Ensure that unspecified fields revert to "default" values
        (as specified in the model field definition)
        """
        url = reverse('api-part-list')

        response = self.post(
            url,
            {'name': 'all defaults', 'description': 'my test part', 'category': 1},
            expected_code=201,
        )

        data = response.data

        # Check that the un-specified fields have used correct default values
        self.assertTrue(data['active'])
        self.assertFalse(data['virtual'])

        # By default, parts are purchaseable
        self.assertTrue(data['purchaseable'])

        # Set the default 'purchaseable' status to True
        InvenTreeSetting.set_setting('PART_PURCHASEABLE', True, self.user)

        response = self.post(
            url,
            {'name': 'all defaults 2', 'description': 'my test part 2', 'category': 1},
            expected_code=201,
        )

        # Part should now be purchaseable by default
        self.assertTrue(response.data['purchaseable'])

        # "default" values should not be used if the value is specified
        response = self.post(
            url,
            {
                'name': 'all defaults 3',
                'description': 'my test part 3',
                'category': 1,
                'active': False,
                'purchaseable': False,
            },
            expected_code=201,
        )

        self.assertFalse(response.data['active'])
        self.assertFalse(response.data['purchaseable'])

    def test_create_duplicate_no_ipn_revision(self):
        """Test that creating a duplicate part (same name, no IPN/revision) returns a 400.

        Regression test for a bug where the duplicate-name check was skipped
        whenever IPN and revision were both blank, letting the request fall
        through to an unhandled database IntegrityError (500) instead of a
        proper validation error (400).
        """
        url = reverse('api-part-list')

        data = {
            'name': 'TEST1',
            'category': 1,
            'assembly': True,
            'component': True,
            'consumable': False,
            'is_template': False,
            'purchaseable': False,
            'salable': False,
            'testable': False,
            'trackable': False,
            'virtual': False,
        }

        self.post(url, data, expected_code=201)

        # Attempting to create the exact same part again must be rejected cleanly
        response = self.post(url, data, expected_code=400)
        self.assertIn('non_field_errors', response.data)

    def test_initial_stock(self):
        """Tests for initial stock quantity creation."""
        self.assignRole('stock.add')

        def submit(stock_data, expected_code=None):
            """Helper function for submitting with initial stock data."""
            data = {
                'category': 1,
                'name': "My lil' test part",
                'description': 'A part with which to test',
            }

            data['initial_stock'] = stock_data

            response = self.post(
                reverse('api-part-list'), data, expected_code=expected_code
            )

            return response.data

        # Track how many parts exist at the start of this test
        n = Part.objects.count()

        # Submit with empty data
        response = submit({}, expected_code=400)
        self.assertIn(
            'This field is required', str(response['initial_stock']['quantity'])
        )

        # Submit with invalid quantity
        response = submit({'quantity': 'ax'}, expected_code=400)
        self.assertIn(
            'A valid number is required', str(response['initial_stock']['quantity'])
        )

        # Submit with valid data
        response = submit({'quantity': 50, 'location': 1}, expected_code=201)

        part = Part.objects.get(pk=response['pk'])
        self.assertEqual(part.total_stock, 50)
        self.assertEqual(n + 1, Part.objects.count())

    def test_initial_stock_permission(self):
        """Creating initial stock for a new Part requires the 'stock' role."""

        def submit(name: str, quantity: int, expected_code: int):
            """Helper function for creating a part with initial stock."""
            return self.post(
                reverse('api-part-list'),
                {
                    'category': 1,
                    'name': name,
                    'description': 'A part with initial stock',
                    'initial_stock': {'quantity': quantity, 'location': 1},
                },
                expected_code=expected_code,
            )

        self.clearRoles()
        self.assignRole('part.add')

        n_part = Part.objects.count()
        n_stock = StockItem.objects.count()

        response = submit('no_stock_role', 10, 403)
        self.assertIn('permission to create initial stock', str(response.data))

        # The ability to view stock is not sufficient
        self.assignRole('stock.view')
        submit('stock_view_role', 10, 403)

        # Neither the part nor the stock item have been created
        self.assertEqual(Part.objects.count(), n_part)
        self.assertEqual(StockItem.objects.count(), n_stock)

        # A quantity of zero does not create any stock, so is still allowed
        submit('zero_stock', 0, 201)
        self.assertEqual(Part.objects.count(), n_part + 1)
        self.assertEqual(StockItem.objects.count(), n_stock)

        self.assignRole('stock.add')
        response = submit('with_stock_role', 10, 201)
        self.assertEqual(Part.objects.get(pk=response.data['pk']).total_stock, 10)

    def test_initial_stock_require_serial(self):
        """Initial stock cannot be created if the part requires serial numbers."""
        self.assignRole('stock.add')

        url = reverse('api-part-list')

        data = {
            'category': 1,
            'name': 'Serialized part',
            'description': 'A part which requires serial numbers',
            'trackable': True,
            'require_serial': True,
            'initial_stock': {'quantity': 50, 'location': 1},
        }

        n = Part.objects.count()

        response = self.post(url, data, expected_code=400)
        self.assertIn(
            'Serial number is required for this part',
            str(response.data['initial_stock']),
        )

        # The part itself has not been created
        self.assertEqual(n, Part.objects.count())

        # The part can be created without any initial stock
        data['initial_stock']['quantity'] = 0
        response = self.post(url, data, expected_code=201)
        self.assertTrue(response.data['require_serial'])

        # The option is ignored if the part is not trackable
        data['name'] = 'Untracked part'
        data['trackable'] = False
        data['initial_stock']['quantity'] = 50
        response = self.post(url, data, expected_code=201)
        self.assertEqual(Part.objects.get(pk=response.data['pk']).total_stock, 50)

    def test_initial_supplier_data(self):
        """Tests for initial creation of supplier / manufacturer data."""

        def submit(supplier_data, expected_code=400):
            """Helper function for submitting with supplier data."""
            data = {
                'name': 'My test part',
                'description': 'A test part thingy',
                'category': 1,
            }

            data['initial_supplier'] = supplier_data

            response = self.post(
                reverse('api-part-list'), data, expected_code=expected_code
            )

            return response.data

        n_part = Part.objects.count()
        n_mp = company.models.ManufacturerPart.objects.count()
        n_sp = company.models.SupplierPart.objects.count()

        # Submit with an invalid manufacturer
        response = submit({'manufacturer': 99999})

        self.assertIn(
            'object does not exist', str(response['initial_supplier']['manufacturer'])
        )

        response = submit({'manufacturer': 8})

        self.assertIn(
            'Selected company is not a valid manufacturer',
            str(response['initial_supplier']['manufacturer']),
        )

        # Submit with an invalid supplier
        response = submit({'supplier': 8})

        self.assertIn(
            'Selected company is not a valid supplier',
            str(response['initial_supplier']['supplier']),
        )

        # Test for duplicate MPN
        response = submit({'manufacturer': 6, 'mpn': 'MPN123'})

        self.assertIn(
            'Manufacturer part matching this MPN already exists', str(response)
        )

        # Test for duplicate SKU
        response = submit({'supplier': 2, 'sku': 'MPN456-APPEL'})

        self.assertIn('Supplier part matching this SKU already exists', str(response))

        # Test fields which are too long
        response = submit({'sku': 'abc' * 100, 'mpn': 'xyz' * 100})

        too_long = 'Ensure this field has no more than 100 characters'

        self.assertIn(too_long, str(response['initial_supplier']['sku']))
        self.assertIn(too_long, str(response['initial_supplier']['mpn']))

        # Finally, submit a valid set of information
        response = submit(
            {'supplier': 2, 'sku': 'ABCDEFG', 'manufacturer': 6, 'mpn': 'QWERTY'},
            expected_code=201,
        )

        self.assertEqual(n_part + 1, Part.objects.count())
        self.assertEqual(n_sp + 1, company.models.SupplierPart.objects.count())
        self.assertEqual(n_mp + 1, company.models.ManufacturerPart.objects.count())

    def test_strange_chars(self):
        """Test that non-standard ASCII chars are accepted."""
        url = reverse('api-part-list')

        name = 'KaltgerÃ¤testecker'
        description = 'Gerät KaltgerÃ¤testecker strange chars should get through'

        data = {'name': name, 'description': description, 'category': 2}

        response = self.post(url, data, expected_code=201)

        self.assertEqual(response.data['name'], name)
        self.assertEqual(response.data['description'], description)

    def test_duplication(self):
        """Test part duplication options."""
        # Copying the BOM requires the 'bom' role
        self.assignRole('bom.add')

        base_part = Part.objects.get(pk=100)
        base_part.testable = True
        base_part.save()

        # Create some test templates against this part
        for key in ['A', 'B', 'C']:
            create_part_test(
                base_part,
                f'Test {key}',
                description=f'Test template {key} for duplication',
            )

        # Attach a note to the base part
        Note.objects.create(
            model_type=ContentType.objects.get_for_model(Part),
            model_id=base_part.pk,
            title='Duplication test note',
            content='Some note content',
        )

        for do_copy in [True, False]:
            response = self.post(
                reverse('api-part-list'),
                {
                    'name': f'thing_{do_copy}',
                    'description': 'Some long description text for this part',
                    'category': 1,
                    'testable': do_copy,
                    'assembly': do_copy,
                    'duplicate': {
                        'original': 100,
                        'copy_bom': do_copy,
                        'copy_notes': do_copy,
                        'copy_image': do_copy,
                        'copy_parameters': do_copy,
                        'copy_tests': do_copy,
                    },
                },
                expected_code=201,
            )

            part = Part.objects.get(pk=response.data['pk'])

            # Check new part
            self.assertEqual(part.bom_items.count(), 4 if do_copy else 0)
            self.assertEqual(part.notes.count(), 1 if do_copy else 0)
            self.assertEqual(part.parameters.count(), 2 if do_copy else 0)
            self.assertEqual(part.tests.count(), 3 if do_copy else 0)

    def test_category_parameters(self):
        """Test that category parameters are correctly applied."""
        cat = PartCategory.objects.get(pk=1)

        # Add some parameter template to the parent category
        for pk in [1, 2, 3]:
            PartCategoryParameterTemplate.objects.create(
                template=ParameterTemplate.objects.get(pk=pk),
                category=cat,
                default_value=f'Value {pk}',
            )

        self.assertEqual(cat.parameter_templates.count(), 3)

        # Create a new Part, without copying category parameters
        data = self.post(
            reverse('api-part-list'),
            {
                'category': 1,
                'name': 'Some new part',
                'description': 'A new part without parameters',
                'copy_category_parameters': False,
            },
            expected_code=201,
        ).data

        prt = Part.objects.get(pk=data['pk'])
        self.assertEqual(prt.parameters.count(), 0)

        # Create a new part, this time copying category parameters
        data = self.post(
            reverse('api-part-list'),
            {
                'category': 1,
                'name': 'Another new part',
                'description': 'A new part with parameters',
                'copy_category_parameters': True,
            },
            expected_code=201,
        ).data

        prt = Part.objects.get(pk=data['pk'])
        self.assertEqual(prt.parameters.count(), 3)

    def test_category_parameters_unique(self):
        """Test that category parameters with a uniqueness requirement are not applied.

        Applying the same default value to every part created in a category
        would immediately conflict with a 'unique' parameter template.
        """
        cat = PartCategory.objects.get(pk=1)

        normal_template = ParameterTemplate.objects.get(pk=1)

        unique_template = ParameterTemplate.objects.create(
            name='Serial Number',
            description='A globally unique parameter',
            unique=ParameterTemplate.UniqueOptions.GLOBAL,
        )

        PartCategoryParameterTemplate.objects.create(
            template=normal_template, category=cat, default_value='Normal Value'
        )

        PartCategoryParameterTemplate.objects.create(
            template=unique_template, category=cat, default_value='Fixed Value'
        )

        # Create two parts in this category, copying category parameters
        for name in ['Part A', 'Part B']:
            data = self.post(
                reverse('api-part-list'),
                {
                    'category': cat.pk,
                    'name': name,
                    'description': 'A part for testing unique category parameters',
                    'copy_category_parameters': True,
                },
                expected_code=201,
            ).data

            prt = Part.objects.get(pk=data['pk'])

            # The 'normal' parameter should have been copied for each part
            self.assertIsNotNone(prt.get_parameter(normal_template.name))

            # The 'unique' parameter template should *not* have been applied
            self.assertIsNone(prt.get_parameter(unique_template.name))

    def test_duplicate_bom_permission(self):
        """Copying the BOM when duplicating a Part requires the 'bom' role."""
        url = reverse('api-part-list')

        self.assertGreater(Part.objects.get(pk=100).bom_items.count(), 0)

        def duplicate(name: str, expected_code: int):
            return self.post(
                url,
                {
                    'name': name,
                    'description': 'Duplicated assembly',
                    'category': 1,
                    'assembly': True,
                    'duplicate': {'original': 100, 'copy_bom': True},
                },
                expected_code=expected_code,
            )

        self.clearRoles()
        self.assignRole('part.add')

        n = Part.objects.count()
        response = duplicate('no_bom_role', 403)
        self.assertIn('permission to copy the bill of materials', str(response.data))

        # No part was created
        self.assertEqual(Part.objects.count(), n)

        # Without copy_bom, duplication is still allowed
        response = self.post(
            url,
            {
                'name': 'no_bom_copy',
                'description': 'Duplicated assembly',
                'category': 1,
                'assembly': True,
                'duplicate': {'original': 100, 'copy_bom': False},
            },
            expected_code=201,
        )
        self.assertEqual(Part.objects.get(pk=response.data['pk']).bom_items.count(), 0)

        self.assignRole('bom.add')
        response = duplicate('with_bom_role', 201)
        self.assertEqual(Part.objects.get(pk=response.data['pk']).bom_items.count(), 4)


class PartStocktakeAPITest(InvenTreeAPITestCase):
    """Tests for the PartStocktake API endpoints."""

    fixtures = ['category', 'part', 'location', 'stock']

    roles = ['part.view', 'part.add', 'pricing.view']

    COST_FIELDS = ['cost_min', 'cost_min_currency', 'cost_max', 'cost_max_currency']

    def setUp(self):
        """Create a stocktake entry with cost information."""
        super().setUp()

        self.part = Part.objects.get(pk=1)

        self.stocktake = PartStocktake.objects.create(
            part=self.part,
            quantity=10,
            item_count=1,
            cost_min=Money(123, 'USD'),
            cost_max=Money(456, 'USD'),
        )

    def check_cost_fields(self, data: dict, expected: bool):
        """Check whether cost fields are present in the provided data."""
        for field in self.COST_FIELDS:
            self.assertEqual(field in data, expected, field)

    def test_cost_fields_require_pricing_role(self):
        """Stocktake cost data is only returned to users with the 'pricing' role."""
        list_url = reverse('api-part-stocktake-list')
        detail_url = reverse(
            'api-part-stocktake-detail', kwargs={'pk': self.stocktake.pk}
        )

        for has_pricing in [True, False]:
            self.clearRoles()
            self.assignRole('part.view')
            self.assignRole('part.add')

            if has_pricing:
                self.assignRole('pricing.view')

            data = self.get(list_url, {'part': self.part.pk}, expected_code=200).data
            self.assertEqual(len(data), 1)
            self.check_cost_fields(data[0], has_pricing)

            data = self.get(detail_url, expected_code=200).data
            self.check_cost_fields(data, has_pricing)

            # The OPTIONS metadata does not advertise the cost fields either
            data = self.options(list_url, expected_code=200).data
            self.check_cost_fields(data['actions']['POST'], has_pricing)

    def test_create(self):
        """Create a stocktake entry via the API."""
        url = reverse('api-part-stocktake-list')

        for has_pricing in [True, False]:
            self.clearRoles()
            self.assignRole('part.add')

            if has_pricing:
                self.assignRole('pricing.view')

            response = self.post(
                url,
                {
                    'part': self.part.pk,
                    'quantity': 5,
                    'item_count': 2,
                    'cost_min': 99,
                    'cost_min_currency': 'USD',
                    'cost_max': 99,
                    'cost_max_currency': 'USD',
                },
                expected_code=201,
            )

            self.check_cost_fields(response.data, has_pricing)

            entry = PartStocktake.objects.get(pk=response.data['pk'])
            self.assertEqual(entry.part, self.part)
            self.assertEqual(entry.quantity, 5)
            self.assertEqual(entry.item_count, 2)

            # Cost data is only written by a user with the 'pricing' role
            if has_pricing:
                self.assertEqual(entry.cost_min, Money(99, 'USD'))
                self.assertEqual(entry.cost_max, Money(99, 'USD'))
            else:
                self.assertIsNone(entry.cost_min)
                self.assertIsNone(entry.cost_max)

    def test_update_ignores_cost_without_pricing_role(self):
        """A user without the 'pricing' role cannot write stocktake cost data."""
        self.clearRoles()
        self.assignRole('part.change')

        response = self.patch(
            reverse('api-part-stocktake-detail', kwargs={'pk': self.stocktake.pk}),
            {'quantity': 5, 'cost_min': 99, 'cost_max': 99},
            expected_code=200,
        )

        self.check_cost_fields(response.data, False)

        self.stocktake.refresh_from_db()
        self.assertEqual(self.stocktake.quantity, 5)
        self.assertEqual(self.stocktake.cost_min, Money(123, 'USD'))
        self.assertEqual(self.stocktake.cost_max, Money(456, 'USD'))

    def test_report_respects_pricing_role(self):
        """The generated stocktake report only includes costs for users with the 'pricing' role."""
        from common.models import DataOutput
        from part.serializers import PartStocktakeSerializer
        from part.stocktake import perform_stocktake

        set_global_setting('STOCKTAKE_ENABLE', True)

        headers = PartStocktakeSerializer(exclude_pk=True).generate_headers()
        cost_headers = [str(headers[field]) for field in ['cost_min', 'cost_max']]

        for has_pricing in [True, False]:
            self.clearRoles()
            self.assignRole('part.add')

            if has_pricing:
                self.assignRole('pricing.view')

            output = DataOutput.objects.create(user=self.user, output_type='stocktake')

            perform_stocktake(
                part_id=self.part.pk, generate_entry=False, report_output_id=output.pk
            )

            output.refresh_from_db()
            header_row = output.output.read().decode().splitlines()[0]

            for header in cost_headers:
                self.assertEqual(header in header_row, has_pricing, header)

    def test_generate_report_api(self):
        """Generate a stocktake report via the API, without the 'pricing' role."""
        from common.models import DataOutput
        from part.serializers import PartStocktakeSerializer

        set_global_setting('STOCKTAKE_ENABLE', True)

        self.clearRoles()
        self.assignRole('part.add')

        response = self.post(
            reverse('api-part-stocktake-generate'),
            {'part': self.part.pk, 'generate_entry': False, 'generate_report': True},
            expected_code=200,
        )

        output = DataOutput.objects.get(pk=response.data['output']['pk'])
        self.assertTrue(output.complete)

        headers = PartStocktakeSerializer(exclude_pk=True).generate_headers()
        header_row = output.output.read().decode().splitlines()[0]

        self.assertIn(str(headers['quantity']), header_row)
        self.assertNotIn(str(headers['cost_min']), header_row)
        self.assertNotIn(str(headers['cost_max']), header_row)


class PartDetailTests(PartImageTestMixin, PartAPITestBase):
    """Test that we can create / edit / delete Part objects via the API."""

    @classmethod
    def setUpTestData(cls):
        """Custom setup routine for this class."""
        super().setUpTestData()

        # Create a custom APIClient for file uploads
        # Ref: https://stackoverflow.com/questions/40453947/how-to-generate-a-file-upload-test-request-with-django-rest-frameworks-apireq
        cls.upload_client = APIClient()
        cls.upload_client.force_authenticate(user=cls.user)

    def test_part_operations(self):
        """Test that Part instances can be adjusted via the API."""
        n = Part.objects.count()

        # Create a part
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'my test api part',
                'description': 'a part created with the API',
                'category': 1,
                'tags': '["tag1", "tag2"]',
            },
        )

        pk = response.data['pk']

        # Check that a new part has been added
        self.assertEqual(Part.objects.count(), n + 1)

        part = Part.objects.get(pk=pk)

        self.assertEqual(part.name, 'my test api part')
        self.assertEqual(part.tags.count(), 2)
        self.assertEqual([a.name for a in part.tags.order_by('slug')], ['tag1', 'tag2'])

        # Edit the part
        url = reverse('api-part-detail', kwargs={'pk': pk})

        # Let's change the name of the part

        response = self.patch(url, {'name': 'a new better name'})

        self.assertEqual(response.data['pk'], pk)
        self.assertEqual(response.data['name'], 'a new better name')

        part = Part.objects.get(pk=pk)

        # Name has been altered
        self.assertEqual(part.name, 'a new better name')

        # Part count should not have changed
        self.assertEqual(Part.objects.count(), n + 1)

        # Now, try to set the name to the *same* value
        # 2021-06-22 this test is to check that the "duplicate part" checks don't do strange things
        response = self.patch(url, {'name': 'a new better name'})
        response = self.patch(url, {'tags': ['tag1']})
        self.assertEqual(response.data['tags'], ['tag1'])

        # Try to remove the part
        response = self.delete(url, expected_code=400)

        # So, let's make it not active
        response = self.patch(url, {'active': False}, expected_code=200)

        response = self.delete(url)

        # Part count should have reduced
        self.assertEqual(Part.objects.count(), n)

    def test_min_max_stock(self):
        """Test that decimal values can be set for minimum_stock and maximum_stock.

        Ref: https://github.com/inventree/InvenTree/issues/12925
        """
        part = Part.objects.get(pk=1)
        url = reverse('api-part-detail', kwargs={'pk': part.pk})

        for value in [0.1, 0.35, 1.6, 12.123456, '0.1', '7.25']:
            response = self.patch(
                url, {'minimum_stock': value, 'maximum_stock': value}, expected_code=200
            )

            self.assertAlmostEqual(response.data['minimum_stock'], float(value))
            self.assertAlmostEqual(response.data['maximum_stock'], float(value))

            part.refresh_from_db()
            self.assertEqual(part.minimum_stock, Decimal(str(value)))
            self.assertEqual(part.maximum_stock, Decimal(str(value)))

        # Too many decimal places should still be rejected
        response = self.patch(url, {'minimum_stock': '0.1234567'}, expected_code=400)
        self.assertIn('minimum_stock', response.data)

    def test_duplicates(self):
        """Check that trying to create 'duplicate' parts results in errors."""
        # Create a part
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'part',
                'description': 'description',
                'IPN': 'IPN-123',
                'category': 1,
                'revision': 'A',
            },
        )

        n = Part.objects.count()

        # Check that we cannot create a duplicate in a different category
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'part',
                'description': 'description',
                'IPN': 'IPN-123',
                'category': 2,
                'revision': 'A',
            },
            expected_code=400,
        )

        # Check that only 1 matching part exists
        parts = Part.objects.filter(
            name='part', description='description', IPN='IPN-123'
        )

        self.assertEqual(parts.count(), 1)

        # A new part should *not* have been created
        self.assertEqual(Part.objects.count(), n)

        # But a different 'revision' *can* be created
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'part',
                'description': 'description',
                'IPN': 'IPN-123',
                'category': 2,
                'revision': 'B',
            },
            expected_code=201,
        )

        self.assertEqual(Part.objects.count(), n + 1)

        # Now, check that we cannot *change* an existing part to conflict
        pk = response.data['pk']

        url = reverse('api-part-detail', kwargs={'pk': pk})

        # Attempt to alter the revision code
        response = self.patch(url, {'revision': 'A'}, expected_code=400)

        # But we *can* change it to a unique revision code
        response = self.patch(url, {'revision': 'C'}, expected_code=200)

    def test_image_upload(self):
        """Test that we can upload an image to the part API."""
        self.assignRole('part.add')

        # Create a new part
        response = self.post(
            reverse('api-part-list'),
            {'name': 'imagine', 'description': 'All the people', 'category': 1},
            expected_code=201,
        )

        pk = response.data['pk']

        url = reverse('api-part-detail', kwargs={'pk': pk})

        p = Part.objects.get(pk=pk)

        # Part should not have an image!
        with self.assertRaises(ValueError):
            _x = p.image.file

        # Try to upload a non-image file
        test_path = get_testfolder_dir() / 'dummy_image'
        with open(f'{test_path}.txt', 'w', encoding='utf-8') as dummy_image:
            dummy_image.write('hello world')

        with open(f'{test_path}.txt', 'rb') as dummy_image:
            response = self.upload_client.patch(
                url, {'image': dummy_image}, format='multipart', expected_code=400
            )

            self.assertIn('Upload a valid image', str(response.data))

        # Now try to upload a valid image file, in multiple formats
        for fmt in ['jpg', 'j2k', 'png', 'bmp', 'webp']:
            fn = f'{test_path}.{fmt}'

            img = Image.new('RGB', (128, 128), color='red')
            img.save(fn)

            with open(fn, 'rb') as dummy_image:
                response = self.upload_client.patch(
                    url, {'image': dummy_image}, format='multipart', expected_code=200
                )

            # And now check that the image has been set
            p = Part.objects.get(pk=pk)
            self.assertIsNotNone(p.image)

    def test_image_upload_size_limit(self):
        """Part images which exceed INVENTREE_UPLOAD_MAX_SIZE are rejected."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from common.settings import set_global_setting

        p = Part.objects.filter(active=True).first()
        url = reverse('api-part-detail', kwargs={'pk': p.pk})

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 1, change_user=None)

        def png(size: int) -> SimpleUploadedFile:
            """Generate a PNG image (random noise does not compress)."""
            buf = io.BytesIO()
            Image.frombytes('RGB', (size, size), os.urandom(size * size * 3)).save(
                buf, format='PNG'
            )
            return SimpleUploadedFile('image.png', buf.getvalue(), 'image/png')

        # A small image is accepted
        self.upload_client.patch(
            url, {'image': png(64)}, format='multipart', expected_code=200
        )

        # An image larger than 1 MB is rejected
        large = png(700)
        self.assertGreater(large.size, 1024 * 1024)

        response = self.upload_client.patch(
            url, {'image': large}, format='multipart', expected_code=400
        )
        self.assertIn('exceeds maximum upload limit of 1 MB', str(response.data))

        # The previously uploaded image is retained, and the part is still editable
        p.refresh_from_db()
        self.assertTrue(p.image)
        self.patch(url, {'description': 'Still editable'}, expected_code=200)

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 10, change_user=None)

    def test_existing_image(self):
        """Test that we can allocate an existing uploaded image to a new Part."""
        # First, upload an image for an existing part
        image_name = self.create_test_image()

        # Attempt to create, but with an invalid image name
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'New part',
                'description': 'New Part description',
                'category': 1,
                'existing_image': 'does_not_exist.png',
            },
            expected_code=400,
        )

        # Now, create a new part and assign the same image
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'New part',
                'description': 'New part description',
                'category': 1,
                'existing_image': image_name.split(os.path.sep)[-1],
            },
            expected_code=201,
        )

        self.assertEqual(response.data['image'], image_name)

    def test_update_existing_image(self):
        """Test that we can update the image of an existing part with an already existing image."""
        # First, upload an image for an existing part
        p = Part.objects.first()

        fn = get_testfolder_dir() / 'part_image_123abc.png'

        img = Image.new('RGB', (128, 128), color='blue')
        img.save(fn)

        # Upload the image to a part
        with open(fn, 'rb') as img_file:
            response = self.upload_client.patch(
                reverse('api-part-detail', kwargs={'pk': p.pk}),
                {'image': img_file},
                expected_code=200,
            )

            image_name = response.data['image']
            self.assertTrue(image_name.startswith('/media/part_images/part_image'))

        # Create a new part without an image
        response = self.post(
            reverse('api-part-list'),
            {
                'name': 'Some New Part',
                'description': 'Description of the part',
                'category': 1,
            },
            expected_code=201,
        )

        self.assertEqual(response.data['image'], None)
        part_pk = response.data['pk']

        # Add image from the first part to the new part
        response = self.patch(
            reverse('api-part-detail', kwargs={'pk': part_pk}),
            {'existing_image': image_name},
            expected_code=200,
        )

        self.assertEqual(response.data['image'], image_name)

        # Attempt to add a non-existent image to an existing part
        last_p = Part.objects.last()
        response = self.patch(
            reverse('api-part-detail', kwargs={'pk': last_p.pk}),
            {'existing_image': 'bogus_image.jpg'},
            expected_code=400,
        )

    def test_details(self):
        """Test that the required details are available."""
        p = Part.objects.get(pk=1)

        url = reverse('api-part-detail', kwargs={'pk': 1})

        data = self.get(url, expected_code=200).data

        # How many parts are 'on order' for this part?
        lines = order.models.PurchaseOrderLineItem.objects.filter(
            part__part__pk=1, order__status__in=PurchaseOrderStatusGroups.OPEN
        )

        on_order = 0

        # Calculate the "on_order" quantity by hand,
        # to check it matches the API value
        for line in lines:
            on_order += line.quantity
            on_order -= line.received

        self.assertEqual(on_order, data['ordering'])
        self.assertEqual(on_order, p.on_order)

        # Some other checks
        self.assertEqual(data['in_stock'], 9000)
        self.assertEqual(data['unallocated_stock'], 9000)

    def test_path_detail(self):
        """Check that path_detail can be requested against the serializer."""
        response = self.get(
            reverse('api-part-detail', kwargs={'pk': 1}),
            {'path_detail': True},
            expected_code=200,
        )

        self.assertIn('category_path', response.data)
        self.assertEqual(len(response.data['category_path']), 2)

    def test_location_detail(self):
        """Check that location_detail can be requested against the serializer."""
        response = self.get(
            reverse('api-part-detail', kwargs={'pk': 1}),
            {'location_detail': True},
            expected_code=200,
        )

        self.assertIn('default_location_detail', response.data)

    def test_part_requirements(self):
        """Unit test for the "PartRequirements" API endpoint."""
        url = reverse('api-part-requirements', kwargs={'pk': Part.objects.first().pk})

        # Get the requirements for part 1
        response = self.get(url, expected_code=200)

        # Check that the response contains the expected fields
        expected_fields = [
            'total_stock',
            'unallocated_stock',
            'can_build',
            'ordering',
            'building',
            'scheduled_to_build',
            'required_for_build_orders',
            'allocated_to_build_orders',
            'required_for_sales_orders',
            'allocated_to_sales_orders',
        ]

        for field in expected_fields:
            self.assertIn(field, response.data)


class PartListTests(PartAPITestBase):
    """Unit tests for the Part List API endpoint."""

    def test_query_count(self):
        """Test that the query count is unchanged, independent of query results."""
        queries = [
            {'limit': 1},
            {'limit': 10},
            {'limit': 50},
            {'category': 1},
            {},
            # Parametric queries (template 1 is defined in the 'params' fixture)
            {'parameters': True},
            {'parameters': True, 'ordering': '-parameter_1'},
            {'parameters': True, 'parameter_1_gt': '1', 'limit': 10},
            {'parameters': True, 'parameter_1_ne': '4', 'category': 1},
        ]

        url = reverse('api-part-list')

        # Create a bunch of extra parts (efficiently)
        parts = []

        for ii in range(100):
            parts.append(
                Part(
                    name=f'Extra part {ii}',
                    description='A new part which will appear via the API',
                    level=0,
                    tree_id=0,
                    lft=0,
                    rght=0,
                )
            )

        Part.objects.bulk_create(parts)

        for query in queries:
            with CaptureQueriesContext(connection) as ctx:
                self.get(url, query, expected_code=200)

            self.assertLess(len(ctx), 30)

        # Test 'category_detail' annotation
        for b in [False, True]:
            with CaptureQueriesContext(connection) as ctx:
                results = self.get(
                    reverse('api-part-list'), {'category_detail': b}, expected_code=200
                )

                for result in results.data:
                    if b and result['category'] is not None:
                        self.assertIn('category_detail', result)

            self.assertLessEqual(len(ctx), 30)

    def test_price_breaks(self):
        """Test that price_breaks parameter works correctly and efficiently."""
        url = reverse('api-part-list')

        # Create some parts with sale price breaks
        for i in range(5):
            part = Part.objects.create(
                name=f'Part with breaks {i}',
                description='A part with sale price breaks',
                category=PartCategory.objects.first(),
                salable=True,
            )

            # Create multiple price breaks for each part
            for qty, price in [(1, 10 + i), (10, 9 + i), (100, 8 + i)]:
                PartSellPriceBreak.objects.create(
                    part=part, quantity=qty, price=price, price_currency='USD'
                )

        # Test 1: Without price_breaks parameter (default is False, field should not be included)
        response = self.get(
            url, {'limit': 5, 'search': 'Part with breaks'}, expected_code=200
        )

        self.assertEqual(len(response.data['results']), 5)
        first_result = response.data['results'][0]
        self.assertNotIn('price_breaks', first_result)

        # Test 2: Explicitly with price_breaks=false
        with CaptureQueriesContext(connection) as ctx:
            response = self.get(
                url,
                {'limit': 5, 'price_breaks': False, 'search': 'Part with breaks'},
                expected_code=200,
            )

        first_result = response.data['results'][0]
        self.assertNotIn('price_breaks', first_result)

        query_count_without_price_breaks = len(ctx)

        # Test 3: Explicitly with price_breaks=true
        with CaptureQueriesContext(connection) as ctx:
            response = self.get(
                url,
                {'limit': 5, 'price_breaks': True, 'search': 'Part with breaks'},
                expected_code=200,
            )

        # Should have price_breaks field with data
        for result in response.data['results']:
            self.assertIn('price_breaks', result)
            self.assertIsInstance(result['price_breaks'], list)
            self.assertEqual(len(result['price_breaks']), 3)

            for pb in result['price_breaks']:
                self.assertIn('pk', pb)
                self.assertIn('quantity', pb)
                self.assertIn('price', pb)
                self.assertIn('price_currency', pb)

        # Make sure there's no n+1 query problem
        query_count_with_price_breaks = len(ctx)
        query_difference = (
            query_count_with_price_breaks - query_count_without_price_breaks
        )

        # There are 4 additional queries: 1 for the salepricebreak subselect, 1 for
        # Currency codes because of InvenTreeCurrencySerializer, and 2 for the one-off
        # permission check (fetch groups + rule sets) gating the price_breaks field's
        # embedded PartSellPriceBreak model - this cost is fixed per-request, not per-row.
        self.assertLessEqual(
            query_difference,
            4,
            f'Query count difference too high: {query_difference} (with: {query_count_with_price_breaks}, without: {query_count_without_price_breaks})',
        )


class PartNotesTests(InvenTreeAPITestCase):
    """Tests for the 'notes' field (markdown field)."""

    fixtures = ['category', 'part', 'location', 'company']

    roles = ['part.change', 'part.add']

    def test_long_notes(self):
        """Test that a very long note content field is rejected.

        Notes are no longer stored directly on the Part model - they are stored
        as generic 'Note' instances, linked via a generic foreign key.
        """
        # Ensure that we cannot upload a very long piece of text
        url = reverse('api-note-list')

        response = self.post(
            url,
            {
                'model_type': 'part',
                'model_id': 1,
                'title': 'Test Note',
                'content': 'abcde' * 10001,
            },
            expected_code=400,
        )

        self.assertIn(
            'Ensure this field has no more than 50000 characters',
            str(response.data['content']),
        )

    def test_multiline_formatting(self):
        """Ensure that markdown formatting is retained in a note's content."""
        url = reverse('api-note-list')

        notes = """
        ### Title

        1. Numbered list
        2. Another item
        3. Another item again

        [A link](http://link.com.go)

        """

        response = self.post(
            url,
            {
                'model_type': 'part',
                'model_id': 1,
                'title': 'Test Note',
                'content': notes,
            },
            expected_code=201,
        )

        # Ensure that newline chars have not been removed
        self.assertIn('\n', response.data['content'])

        # Entire note content should match original value
        self.assertEqual(response.data['content'], notes.strip())


class PartAPIAggregationTest(InvenTreeAPITestCase):
    """Tests to ensure that the various aggregation annotations are working correctly."""

    fixtures = [
        'category',
        'company',
        'part',
        'location',
        'bom',
        'test_templates',
        'build',
        'location',
        'stock',
        'sales_order',
    ]

    roles = ['part.view', 'part.change']

    @classmethod
    def setUpTestData(cls):
        """Create test data as part of setup routine."""
        super().setUpTestData()

        # Add a new part
        cls.part = Part.objects.create(
            name='Banana',
            description='This is a banana',
            category=PartCategory.objects.get(pk=1),
        )

        # Create some stock items associated with the part

        # First create 600 units which are OK
        StockItem.objects.create(part=cls.part, quantity=100)
        StockItem.objects.create(part=cls.part, quantity=200)
        StockItem.objects.create(part=cls.part, quantity=300)

        # Now create another 400 units which are LOST
        StockItem.objects.create(
            part=cls.part, quantity=400, status=StockStatus.LOST.value
        )

    def get_part_data(self):
        """Helper function for retrieving part data."""
        url = reverse('api-part-list')

        response = self.get(url)

        for part in response.data:
            if part['pk'] == self.part.pk:
                return part

        # We should never get here!
        self.assertTrue(False)  # pragma: no cover

    def test_stock_quantity(self):
        """Simple test for the stock quantity."""
        data = self.get_part_data()

        self.assertEqual(data['in_stock'], 600)
        self.assertEqual(data['stock_item_count'], 4)

        # Add some more stock items!!
        for _ in range(100):
            StockItem.objects.create(part=self.part, quantity=5)

        # Add another stock item which is assigned to a customer (and shouldn't count)
        customer = Company.objects.get(pk=4)
        StockItem.objects.create(part=self.part, quantity=9999, customer=customer)

        data = self.get_part_data()

        self.assertEqual(data['in_stock'], 1100)
        self.assertEqual(data['stock_item_count'], 105)

    def test_allocation_annotations(self):
        """Tests for query annotations which add allocation information.

        Ref: https://github.com/inventree/InvenTree/pull/2797
        """
        # We are looking at Part ID 100 ("Bob")
        url = reverse('api-part-detail', kwargs={'pk': 100})

        part = Part.objects.get(pk=100)

        response = self.get(url, expected_code=200)

        # Check that the expected annotated fields exist in the data
        data = response.data
        self.assertEqual(data['allocated_to_build_orders'], 0)
        self.assertEqual(data['allocated_to_sales_orders'], 0)

        # The unallocated stock count should equal the 'in stock' count
        in_stock = data['in_stock']
        self.assertEqual(in_stock, 126)
        self.assertEqual(data['unallocated_stock'], in_stock)

        # Check that model functions return the same values
        self.assertEqual(part.build_order_allocation_count(), 0)
        self.assertEqual(part.sales_order_allocation_count(), 0)
        self.assertEqual(part.total_stock, in_stock)
        self.assertEqual(part.available_stock, in_stock)

        # Now, let's create a sales order, and allocate some stock
        so = order.models.SalesOrder.objects.create(
            reference='001', customer=Company.objects.get(pk=1)
        )

        # We wish to send 50 units of "Bob" against this sales order
        line = order.models.SalesOrderLineItem.objects.create(
            quantity=50, order=so, part=part
        )

        # Create a shipment against the order
        shipment_1 = order.models.SalesOrderShipment.objects.create(
            order=so, reference='001'
        )

        shipment_2 = order.models.SalesOrderShipment.objects.create(
            order=so, reference='002'
        )

        # Allocate stock items to this order, against multiple shipments
        order.models.SalesOrderAllocation.objects.create(
            line=line,
            shipment=shipment_1,
            item=StockItem.objects.get(pk=1007),
            quantity=17,
        )

        order.models.SalesOrderAllocation.objects.create(
            line=line,
            shipment=shipment_1,
            item=StockItem.objects.get(pk=1008),
            quantity=18,
        )

        order.models.SalesOrderAllocation.objects.create(
            line=line,
            shipment=shipment_2,
            item=StockItem.objects.get(pk=1006),
            quantity=15,
        )

        # Submit the API request again - should show us the sales order allocation
        data = self.get(url, expected_code=200).data

        self.assertEqual(data['allocated_to_sales_orders'], 50)
        self.assertEqual(data['in_stock'], 126)
        self.assertEqual(data['unallocated_stock'], 76)

        # Now, "ship" the first shipment (so the stock is not 'in stock' any more)
        shipment_1.complete_shipment(None)

        # Refresh the API data
        data = self.get(url, expected_code=200).data

        self.assertEqual(data['allocated_to_build_orders'], 0)
        self.assertEqual(data['allocated_to_sales_orders'], 15)
        self.assertEqual(data['in_stock'], 91)
        self.assertEqual(data['unallocated_stock'], 76)

        # Next, we create a build order and allocate stock against it
        bo = build.models.Build.objects.create(
            part=Part.objects.get(pk=101),
            quantity=10,
            title='Making some assemblies',
            reference='BO-9999',
            status=BuildStatus.PRODUCTION.value,
        )

        bom_item = BomItem.objects.get(pk=6)

        line = build.models.BuildLine.objects.get(bom_item=bom_item, build=bo)

        # Allocate multiple stock items against this build order
        build.models.BuildItem.objects.create(
            build_line=line, stock_item=StockItem.objects.get(pk=1000), quantity=10
        )

        # Request data once more
        data = self.get(url, expected_code=200).data

        self.assertEqual(data['allocated_to_build_orders'], 10)
        self.assertEqual(data['allocated_to_sales_orders'], 15)
        self.assertEqual(data['in_stock'], 91)
        self.assertEqual(data['unallocated_stock'], 66)

        # Again, check that the direct model functions return the same values
        self.assertEqual(part.build_order_allocation_count(), 10)
        self.assertEqual(part.sales_order_allocation_count(), 15)
        self.assertEqual(part.total_stock, 91)
        self.assertEqual(part.available_stock, 66)

        # Allocate further stock against the build
        build.models.BuildItem.objects.create(
            build_line=line, stock_item=StockItem.objects.get(pk=1001), quantity=10
        )

        # Request data once more
        data = self.get(url, expected_code=200).data

        self.assertEqual(data['allocated_to_build_orders'], 20)
        self.assertEqual(data['allocated_to_sales_orders'], 15)
        self.assertEqual(data['in_stock'], 91)
        self.assertEqual(data['unallocated_stock'], 56)

        # Again, check that the direct model functions return the same values
        self.assertEqual(part.build_order_allocation_count(), 20)
        self.assertEqual(part.sales_order_allocation_count(), 15)
        self.assertEqual(part.total_stock, 91)
        self.assertEqual(part.available_stock, 56)

    def test_on_order(self):
        """Test that the 'on_order' queryset annotation works as expected.

        This queryset annotation takes into account any outstanding line items for active orders,
        and should also use the 'pack_size' of the supplier part objects.
        """
        supplier = Company.objects.create(
            name='Paint Supplies', description='A supplier of paints', is_supplier=True
        )

        # First, create some parts
        paint = PartCategory.objects.create(
            parent=None, name='Paint', description='Paints and such'
        )

        for color in ['Red', 'Green', 'Blue', 'Orange', 'Yellow']:
            p = Part.objects.create(
                category=paint,
                units='litres',
                name=f'{color} Paint',
                description=f'Paint which is {color} in color',
            )

            # Create multiple supplier parts in different sizes
            for pk_sz in [1, 10, 25, 100]:
                sp = SupplierPart.objects.create(
                    part=p,
                    supplier=supplier,
                    SKU=f'PNT-{color}-{pk_sz}L',
                    pack_quantity=str(pk_sz),
                )

            self.assertEqual(p.supplier_parts.count(), 4)

        # Check that we have the right base data to start with
        self.assertEqual(paint.parts.count(), 5)
        self.assertEqual(supplier.supplied_parts.count(), 20)

        supplier_parts = supplier.supplied_parts.all()

        # Create multiple orders
        for _ii in range(5):
            po = order.models.PurchaseOrder.objects.create(
                supplier=supplier, description='ordering some paint'
            )

            # Order an assortment of items
            for sp in supplier_parts:
                # Generate random quantity to order
                quantity = randint(10, 20)

                # Mark up to half of the quantity as received
                received = randint(0, quantity // 2)

                # Add a line item
                item = order.models.PurchaseOrderLineItem.objects.create(
                    part=sp, order=po, quantity=quantity, received=received
                )

        # Now grab a list of parts from the API
        response = self.get(
            reverse('api-part-list'), {'category': paint.pk}, expected_code=200
        )

        # Check that the correct number of items have been returned
        self.assertEqual(len(response.data), 5)

        for item in response.data:
            # Calculate the 'ordering' quantity from first principles
            p = Part.objects.get(pk=item['pk'])

            on_order = 0

            for sp in p.supplier_parts.all():
                for line_item in sp.purchase_order_line_items.all():
                    po = line_item.order

                    if po.status in PurchaseOrderStatusGroups.OPEN:
                        remaining = line_item.quantity - line_item.received

                        if remaining > 0:
                            on_order += sp.base_quantity(remaining)

            # The annotated quantity must be equal to the hand-calculated quantity
            self.assertEqual(on_order, item['ordering'])

            # The annotated quantity must also match the part.on_order quantity
            self.assertEqual(on_order, p.on_order)

        # Test the 'on_order' filter
        response = self.get(
            reverse('api-part-list'),
            {'category': paint.pk, 'on_order': True},
            expected_code=200,
        )

        for item in response.data:
            self.assertGreater(item['ordering'], 0)

        response = self.get(
            reverse('api-part-list'),
            {'category': paint.pk, 'on_order': False},
            expected_code=200,
        )

        for item in response.data:
            self.assertLessEqual(item['ordering'], 0)

    def test_building(self):
        """Test the 'building' quantity annotations."""
        # Create a new "buildable" part
        part = Part.objects.create(
            name='Buildable Part',
            description='A part which can be built',
            category=PartCategory.objects.get(pk=1),
            assembly=True,
        )

        url = reverse('api-part-detail', kwargs={'pk': part.pk})

        # Initially, no quantity in production
        data = self.get(url).data

        self.assertEqual(data['building'], 0)
        self.assertEqual(data['scheduled_to_build'], 0)

        # Create some builds for this part
        builds = []
        for idx in range(3):
            builds.append(
                build.models.Build.objects.create(
                    part=part,
                    quantity=10 * (idx + 1),
                    title=f'Build {idx + 1}',
                    reference=f'BO-{idx + 999}',
                )
            )

        data = self.get(url).data

        # There should now be 60 "scheduled", but nothing currently "building"
        self.assertEqual(data['building'], 0)
        self.assertEqual(data['scheduled_to_build'], 60)

        # Update the "completed" count for the first build
        # Even though this build will be "negative" it should not affect the other builds
        # The "scheduled_to_build" count should reduce by 10, not 9999
        builds[0].completed = 9999
        builds[0].save()

        data = self.get(url).data

        self.assertEqual(data['building'], 0)
        self.assertEqual(data['scheduled_to_build'], 50)

        # Create some "in production" items against the third build
        for idx in range(10):
            StockItem.objects.create(
                part=part, build=builds[2], quantity=(1 + idx), is_building=True
            )

        # Let's also update the "completeed" count
        builds[1].completed = 5
        builds[1].save()
        builds[2].completed = 13
        builds[2].save()

        data = self.get(url).data

        self.assertEqual(data['building'], 55)
        self.assertEqual(data['scheduled_to_build'], 32)

    def test_low_stock(self):
        """Test the 'low_stock' filter."""
        part = Part.objects.create(
            name='Low Stock Part',
            description='A part which is low on stock',
            category=PartCategory.objects.get(pk=1),
            minimum_stock=10,
        )

        response = self.get(
            reverse('api-part-list'), {'low_stock': True}, expected_code=200
        )

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], part.pk)

        StockItem.objects.create(part=part, quantity=20)

        response = self.get(
            reverse('api-part-list'), {'low_stock': True}, expected_code=200
        )

        # No results should be returned, as the part is no longer low on stock
        self.assertEqual(len(response.data), 0)

    def test_high_stock(self):
        """Test the 'high_stock' filter."""
        part = Part.objects.create(
            name='High Stock Part',
            description='A part which is high on stock',
            category=PartCategory.objects.get(pk=1),
        )

        StockItem.objects.create(part=part, quantity=100)

        response = self.get(
            reverse('api-part-list'), {'high_stock': True}, expected_code=200
        )

        self.assertEqual(len(response.data), 0)

        # Set a "maximum stock" threshold for the part
        part.maximum_stock = 50
        part.save()

        response = self.get(
            reverse('api-part-list'), {'high_stock': True}, expected_code=200
        )

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], part.pk)


class BomItemTest(InvenTreeAPITestCase):
    """Unit tests for the BomItem API."""

    fixtures = ['category', 'part', 'location', 'stock', 'bom', 'company']

    roles = ['part.add', 'part.change', 'part.delete', 'stock.view']

    def setUp(self):
        """Set up the test case."""
        super().setUp()

    def test_bom_list(self):
        """Tests for the BomItem list endpoint."""
        # How many BOM items currently exist in the database?
        n = BomItem.objects.count()

        url = reverse('api-bom-list')
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), n)

        # Now, filter by part
        response = self.get(url, data={'part': 100}, expected_code=200)

        # Filter by "validated"
        response = self.get(url, data={'validated': True}, expected_code=200)

        # Should be zero validated results
        self.assertEqual(len(response.data), 0)

        # Now filter by "not validated"
        response = self.get(url, data={'validated': False}, expected_code=200)

        # There should be at least one non-validated item
        self.assertGreater(len(response.data), 0)

        # Now, let's validate an item
        bom_item = BomItem.objects.first()
        assert bom_item

        bom_item.validate_hash()

        response = self.get(url, data={'validated': True}, expected_code=200)

        # Check that the expected response is returned
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], bom_item.pk)

        # Each item in response should contain expected keys
        for el in response.data:
            for key in ['available_stock', 'available_substitute_stock']:
                self.assertIn(key, el)

    def test_bom_list_has_substitutes(self):
        """Test the 'has_substitutes' filter for the BomItem list endpoint."""
        url = reverse('api-bom-list')

        bom_item = BomItem.objects.first()
        other = Part.objects.exclude(pk=bom_item.sub_part.pk).filter(component=True)

        # Add multiple substitutes, to ensure no duplicate rows are returned
        for part in other[:2]:
            BomItemSubstitute.objects.create(bom_item=bom_item, part=part)

        with_subs = set(
            BomItemSubstitute.objects.values_list('bom_item', flat=True).distinct()
        )

        response = self.get(url, {'has_substitutes': True})
        ids = [item['pk'] for item in response.data]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertSetEqual(set(ids), with_subs)

        response = self.get(url, {'has_substitutes': False})
        ids = {item['pk'] for item in response.data}
        self.assertEqual(len(ids), BomItem.objects.count() - len(with_subs))
        self.assertFalse(ids & with_subs)

    def test_bom_list_search(self):
        """Test that we can search the BOM list API endpoint."""
        url = reverse('api-bom-list')

        response = self.get(url, expected_code=200)

        self.assertEqual(len(response.data), 6)

        # Limit the results with a search term
        response = self.get(url, {'search': '0805'}, expected_code=200)

        self.assertEqual(len(response.data), 3)

        # Search by 'reference' field
        for q in ['ABCDE', 'LMNOP', 'VWXYZ']:
            response = self.get(url, {'search': q}, expected_code=200)

            self.assertEqual(len(response.data), 1)
            self.assertEqual(response.data[0]['reference'], q)

        # Search by nonsense data
        response = self.get(url, {'search': 'xxxxxxxxxxxxxxxxx'}, expected_code=200)

        self.assertEqual(len(response.data), 0)

    def test_bom_list_ordering(self):
        """Test that the BOM list results can be ordered."""
        url = reverse('api-bom-list')

        # Order by increasing quantity
        response = self.get(f'{url}?ordering=+quantity', expected_code=200)

        self.assertEqual(len(response.data), 6)

        q1 = response.data[0]['quantity']
        q2 = response.data[-1]['quantity']

        self.assertLess(q1, q2)

        # Order by decreasing quantity
        response = self.get(f'{url}?ordering=-quantity', expected_code=200)

        self.assertEqual(q1, response.data[-1]['quantity'])
        self.assertEqual(q2, response.data[0]['quantity'])

        # Now test ordering by 'sub_part' (which is actually 'sub_part__name')
        response = self.get(
            url, {'ordering': 'sub_part', 'sub_part_detail': True}, expected_code=200
        )

        n1 = response.data[0]['sub_part_detail']['name']
        n2 = response.data[-1]['sub_part_detail']['name']

        response = self.get(
            url, {'ordering': '-sub_part', 'sub_part_detail': True}, expected_code=200
        )

        self.assertEqual(n1, response.data[-1]['sub_part_detail']['name'])
        self.assertEqual(n2, response.data[0]['sub_part_detail']['name'])

    def test_get_bom_detail(self):
        """Get the detail view for a single BomItem object."""
        from part.models import BomItemSubstitute

        # Viewing 'substitutes' requires the 'bom' role (BomItemSubstitute is not
        # covered by the part->bomitem RULESET_CHANGE_INHERIT fallback)
        self.assignRole('bom.view')

        bom_item = BomItem.objects.get(pk=3)

        # Create some substitutes for this BomItem
        substitute_parts = Part.objects.filter(component=True).exclude(
            pk=bom_item.sub_part.pk
        )[:3]

        for part in substitute_parts:
            BomItemSubstitute.objects.create(bom_item=bom_item, part=part)

        self.assertEqual(bom_item.substitutes.count(), 3)

        url = reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk})

        # First, get without substitutes
        response = self.get(url, expected_code=200)

        self.assertNotIn('substitutes', response.data)

        # Now, get with substitutes
        response = self.get(url, {'substitutes': True}, expected_code=200)

        expected_values = [
            'allow_variants',
            'inherited',
            'note',
            'optional',
            'setup_quantity',
            'attrition',
            'rounding_multiple',
            'pk',
            'part',
            'raw_amount',
            'quantity',
            'reference',
            'sub_part',
            'substitutes',
            'validated',
            'available_stock',
            'available_substitute_stock',
        ]

        for key in expected_values:
            self.assertIn(key, response.data)

        self.assertEqual(int(float(response.data['quantity'])), 25)

        # Look at the substitutes data
        subs = response.data['substitutes']

        self.assertEqual(len(subs), 3)

        for sub in subs:
            for field in ['pk', 'part', 'bom_item', 'part_detail']:
                self.assertIn(field, sub)

        # Increase the quantity
        data = response.data
        del data['raw_amount']
        data['quantity'] = 57
        data['note'] = 'Added a note'

        response = self.patch(url, data, expected_code=200)

        self.assertEqual(int(float(response.data['quantity'])), 57)
        self.assertEqual(response.data['note'], 'Added a note')

        # Provide a conflicting "raw_amount" and "quantity" field
        data['raw_amount'] = '   123.45  '
        data['quantity'] = 99.99
        response = self.patch(url, data, expected_code=200)

        self.assertEqual(response.data['raw_amount'], '123.45')
        self.assertAlmostEqual(response.data['quantity'], 123.45, places=2)

    def test_output_options(self):
        """Test that various output options work as expected."""
        # Viewing 'substitutes' requires the 'bom' role
        self.assignRole('bom.view')

        # Viewing cached pricing data requires the 'pricing' role
        self.assignRole('pricing.view')

        self.run_output_test(
            reverse('api-bom-item-detail', kwargs={'pk': 3}),
            [
                'can_build',
                'part_detail',
                'sub_part_detail',
                'substitutes',
                ('pricing', 'pricing_min'),
            ],
        )

    def test_add_bom_item(self):
        """Test that we can create a new BomItem via the API."""
        url = reverse('api-bom-list')

        # Test with legacy format (only the 'quantity' field is supplied)
        data = {'part': 100, 'sub_part': 4, 'quantity': 777}
        response = self.post(url, data, expected_code=201)
        self.assertEqual(response.data['raw_amount'], '777')
        self.assertEqual(response.data['quantity'], 777)

        # Test with the 'modern' format (accepts a raw_amount field)
        data = {'part': 100, 'sub_part': 4, 'raw_amount': '123.45'}
        response = self.post(url, data, expected_code=201)
        self.assertEqual(response.data['raw_amount'], '123.45')
        self.assertEqual(response.data['quantity'], 123.45)

        # First, let's assign some units to the sub_part
        sub_part = Part.objects.get(pk=4)
        sub_part.units = 'metres'
        sub_part.save()

        # Test with a bunch of invalid 'raw_amount' values
        for value in [
            '3 ampere',
            '17 degrees',
            '1 kg',
            '-4',
            'yak',
            '*****',
            '$$$$$',
            '',
        ]:
            data = {'part': 100, 'sub_part': 4, 'raw_amount': value}
            self.post(url, data, expected_code=400)

        # Test with a bunch of valid 'raw_amount' values
        test_values = [
            (5, 5),
            ('3.14cm', 0.0314),
            ('10 metres   ', 10),
            ('2 inches', 0.0508),
            ('1/7', 0.142857),
            ('14 ', 14),
        ]

        for raw_amount, quantity in test_values:
            data = {'part': 100, 'sub_part': 4, 'raw_amount': raw_amount}
            response = self.post(url, data, expected_code=201)
            self.assertEqual(response.data['raw_amount'], str(raw_amount).strip())
            self.assertAlmostEqual(response.data['quantity'], quantity, places=4)

        # Now try to create a BomItem which references itself
        data = {'part': 100, 'sub_part': 100, 'quantity': 1}
        response = self.post(url, data, expected_code=400)
        self.assertIn('(recursive)', str(response.data))

    def test_variants(self):
        """Tests for BomItem use with variants."""
        stock_url = reverse('api-stock-list')

        # BOM item we are interested in
        bom_item = BomItem.objects.get(pk=1)

        bom_item.allow_variants = True
        bom_item.save()

        # sub part that the BOM item points to
        sub_part = bom_item.sub_part

        sub_part.is_template = True
        sub_part.save()

        # How many stock items are initially available for this part?
        response = self.get(stock_url, {'bom_item': bom_item.pk}, expected_code=200)

        n_items = len(response.data)
        self.assertEqual(n_items, 2)

        loc = StockLocation.objects.get(pk=1)

        # Now we will create some variant parts and stock
        for ii in range(5):
            # Create a variant part!
            variant = Part.objects.create(
                name=f'Variant_{ii}',
                description='A variant part, with a description',
                component=True,
                variant_of=sub_part,
            )

            variant.save()

            # Create some stock items for this new part
            for _ in range(ii):
                StockItem.objects.create(part=variant, location=loc, quantity=100)

            # Keep track of running total
            n_items += ii

            # Now, there should be more stock items available!
            response = self.get(stock_url, {'bom_item': bom_item.pk}, expected_code=200)

            self.assertEqual(len(response.data), n_items)

        # Now, disallow variant parts in the BomItem
        bom_item.allow_variants = False
        bom_item.save()

        # There should now only be 2 stock items available again
        response = self.get(stock_url, {'bom_item': bom_item.pk}, expected_code=200)

        self.assertEqual(len(response.data), 2)

    def test_substitutes_locked_assembly(self):
        """Substitutes cannot be created, edited or deleted via the API for a locked assembly."""
        self.assignRole('bom.view')
        self.assignRole('bom.add')
        self.assignRole('bom.change')
        self.assignRole('bom.delete')

        list_url = reverse('api-bom-substitute-list')

        assembly = Part.objects.create(
            name='Locked API Assembly', description='An assembly', assembly=True
        )
        sub_part = Part.objects.create(
            name='API Sub Part', description='A sub-part', component=True
        )
        alt_1 = Part.objects.create(name='API Alt 1', description='Alt', component=True)
        alt_2 = Part.objects.create(name='API Alt 2', description='Alt', component=True)

        bom_item = BomItem.objects.create(part=assembly, sub_part=sub_part, quantity=1)
        substitute = BomItemSubstitute.objects.create(bom_item=bom_item, part=alt_1)

        # Validate, then lock the assembly
        assembly.validate_bom(self.user)
        assembly.locked = True
        assembly.save()

        assembly.refresh_from_db()
        checksum = assembly.bom_checksum
        self.assertTrue(assembly.is_bom_valid())

        detail_url = reverse('api-bom-substitute-detail', kwargs={'pk': substitute.pk})

        # Adding a new BOM item is blocked (control)
        self.post(
            reverse('api-bom-list'),
            {'part': assembly.pk, 'sub_part': alt_2.pk, 'quantity': 1},
            expected_code=400,
        )

        # Adding a substitute is blocked
        response = self.post(
            list_url, {'bom_item': bom_item.pk, 'part': alt_2.pk}, expected_code=400
        )
        self.assertIn('assembly is locked', str(response.data))

        # Editing a substitute is blocked
        response = self.patch(detail_url, {'part': alt_2.pk}, expected_code=400)
        self.assertIn('assembly is locked', str(response.data))

        # Deleting a substitute is blocked
        response = self.delete(detail_url, expected_code=400)
        self.assertIn('assembly is locked', str(response.data))

        # Nothing has changed
        self.assertEqual(
            list(
                BomItemSubstitute.objects.filter(bom_item=bom_item).values_list(
                    'part', flat=True
                )
            ),
            [alt_1.pk],
        )

        assembly.refresh_from_db()
        self.assertTrue(assembly.locked)
        self.assertEqual(assembly.bom_checksum, checksum)
        self.assertTrue(assembly.is_bom_valid())

        # Unlock the assembly - changes are now allowed
        assembly.locked = False
        assembly.save()

        self.post(
            list_url, {'bom_item': bom_item.pk, 'part': alt_2.pk}, expected_code=201
        )
        self.delete(detail_url, expected_code=204)

    def test_substitutes(self):
        """Tests for BomItem substitutes."""
        url = reverse('api-bom-substitute-list')
        stock_url = reverse('api-stock-list')

        # Initially we may have substitute parts
        # Count first, operate directly on Model
        countbefore = BomItemSubstitute.objects.count()

        # Initially, the user does not have the required permissions
        self.get(url, expected_code=403)

        # Assign the permission to view the substitute list
        self.assignRole('bom.add')

        # Now, make sure API returns the same count
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), countbefore)

        # BOM item we are interested in
        bom_item = BomItem.objects.get(pk=1)

        # Filter stock items which can be assigned against this stock item
        response = self.get(stock_url, {'bom_item': bom_item.pk}, expected_code=200)

        n_items = len(response.data)

        loc = StockLocation.objects.get(pk=1)

        # Let's make some!
        for ii in range(5):
            sub_part = Part.objects.create(
                name=f'Substitute {ii}',
                description='A substitute part',
                component=True,
                is_template=False,
                assembly=False,
            )

            # Create a new StockItem for this Part
            StockItem.objects.create(part=sub_part, quantity=1000, location=loc)

            # Now, create an "alternative" for the BOM Item
            BomItemSubstitute.objects.create(bom_item=bom_item, part=sub_part)

            # We should be able to filter the API list to just return this new part
            response = self.get(url, data={'part': sub_part.pk}, expected_code=200)
            self.assertEqual(len(response.data), 1)

            # We should also have more stock available to allocate against this BOM item!
            response = self.get(stock_url, {'bom_item': bom_item.pk}, expected_code=200)

            self.assertEqual(len(response.data), n_items + ii + 1)

        # There should now be 5 more substitute parts available in the database
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), countbefore + 5)

        # The BomItem detail endpoint should now also reflect the substitute data
        data = self.get(
            reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk}),
            data={'substitutes': True},
            expected_code=200,
        ).data

        # 5 substitute parts
        self.assertEqual(len(data['substitutes']), 5)

        # 5 x 1,000 stock quantity
        self.assertEqual(data['available_substitute_stock'], 5000)

        # 9,000 stock directly available
        self.assertEqual(data['available_stock'], 9000)

    def test_bom_copy_permissions(self):
        """Test that copying a BOM requires the correct 'bom' role permissions."""
        url = reverse('api-part-bom-copy', kwargs={'pk': 101})

        target = Part.objects.get(pk=101)
        n_target = target.bom_items.count()
        n_total = BomItem.objects.count()

        self.assertGreater(n_target, 0)

        data = {'part': 100, 'skip_invalid': True}

        # No 'bom' role permissions - request is rejected
        self.post(url, data, expected_code=403)
        self.post(url, {**data, 'remove_existing': False}, expected_code=403)

        self.assertEqual(target.bom_items.count(), n_target)
        self.assertEqual(BomItem.objects.count(), n_total)

        # 'bom.add' allows copying, but not removal of existing BOM items
        self.assignRole('bom.add')

        self.post(url, data, expected_code=403)
        self.assertEqual(target.bom_items.count(), n_target)

        self.post(url, {**data, 'remove_existing': False}, expected_code=201)
        self.assertGreater(target.bom_items.count(), n_target)

        # 'bom.delete' allows existing BOM items to be removed
        self.assignRole('bom.delete')

        self.post(url, data, expected_code=201)

        # Existing BOM item (sub_part=100) was removed
        self.assertFalse(target.bom_items.filter(sub_part=100).exists())

    def test_bom_item_uses(self):
        """Tests for the 'uses' field."""
        url = reverse('api-bom-list')

        # Test that the direct 'sub_part' association works

        assemblies = []

        for i in range(5):
            assy = Part.objects.create(
                name=f'Assy_{i}',
                description='An assembly made of other parts',
                active=True,
                assembly=True,
            )

            assemblies.append(assy)

        components = []

        # Create some sub-components
        for i in range(5):
            cmp = Part.objects.create(
                name=f'Component_{i}',
                description='A sub component',
                active=True,
                component=True,
            )

            for j in range(i):
                # Create a BOM item
                BomItem.objects.create(quantity=10, part=assemblies[j], sub_part=cmp)

            components.append(cmp)

            response = self.get(url, {'uses': cmp.pk}, expected_code=200)

            self.assertEqual(len(response.data), i)

    def test_bom_variant_stock(self):
        """Test for 'available_variant_stock' annotation."""
        # BOM item we are interested in
        bom_item = BomItem.objects.get(pk=1)

        response = self.get('/api/bom/1/', {}, expected_code=200)

        # Initially, no variant stock available
        self.assertEqual(response.data['available_variant_stock'], 0)

        # Create some 'variants' of the referenced sub_part
        bom_item.sub_part.is_template = True
        bom_item.sub_part.save()

        for i in range(10):
            # Create a variant part
            vp = Part.objects.create(
                name=f'Var {i}',
                description='Variant part description field',
                variant_of=bom_item.sub_part,
            )

            # Create a stock item
            StockItem.objects.create(part=vp, quantity=100)

        # There should now be variant stock available
        response = self.get('/api/bom/1/', {}, expected_code=200)

        self.assertEqual(response.data['available_variant_stock'], 1000)

    def test_bom_list_stock_scaling(self):
        """BOM list queries must not scale with the amount of stock for each component.

        Stock quantities are provided via queryset annotations,
        so stock items (and their allocations) must not be prefetched.
        """
        url = reverse('api-bom-list')

        params = {
            'part': 100,
            'substitutes': True,
            'sub_part_detail': True,
            'part_detail': True,
            'pricing': True,
        }

        bom_items = list(BomItem.objects.filter(part=100))
        self.assertGreater(len(bom_items), 0)

        # Warm up any caches
        self.get(url, params, expected_code=200)

        with CaptureQueriesContext(connection) as ctx:
            response = self.get(url, params, expected_code=200)

        initial_stock = {row['pk']: row['available_stock'] for row in response.data}

        # Create a large number of additional stock items for each component
        StockItem.objects.bulk_create([
            StockItem(part=item.sub_part, quantity=5)
            for item in bom_items
            for _ in range(25)
        ])

        with CaptureQueriesContext(connection) as ctx2:
            response = self.get(url, params, expected_code=200)

        self.assertEqual(len(ctx2), len(ctx))

        for query in ctx2.captured_queries:
            self.assertFalse(
                query['sql'].startswith('SELECT "stock_stockitem"'),
                f'Unexpected stock item query: {query["sql"][:200]}',
            )

        # The annotated stock quantities reflect the new stock items
        for row in response.data:
            self.assertEqual(row['available_stock'], initial_stock[row['pk']] + 125)

    def test_bom_export(self):
        """Test for exporting BOM data."""
        url = reverse('api-bom-list')

        required_cols = [
            'Assembly',
            'Component',
            'Reference',
            'Quantity',
            'Component.Name',
            'Component.Description',
            'Available Stock',
        ]

        excluded_cols = ['BOM Level', 'Supplier 1']

        # First, download *all* BOM data, with the default exporter
        with self.export_data(url, expected_code=200) as data_file:
            self.process_csv(
                data_file,
                required_cols=required_cols,
                excluded_cols=excluded_cols,
                required_rows=BomItem.objects.all().count(),
            )

        # Check that the correct exporter plugin has been used
        required_cols.extend(['BOM Level', 'Total Quantity'])

        # Next, download BOM data for a specific sub-assembly, and use the BOM exporter
        with self.export_data(
            url, {'part': 100}, export_plugin='bom-exporter'
        ) as data_file:
            data = self.process_csv(
                data_file, required_cols=required_cols, required_rows=4
            )

            for row in data:
                self.assertEqual(str(row['Assembly']), '100')
                self.assertEqual(str(row['BOM Level']), '1')

    def test_bom_export_related_permissions(self):
        """BOM exporter must not leak related model data the user cannot view.

        The BOM exporter includes supplier, manufacturer, substitute and parameter
        data which is not part of the BomItem serializer. Each of these must be
        gated on the exporting user's view permission for the related models.
        """
        from common.models import Parameter
        from company.models import ManufacturerPart
        from part.models import BomItemSubstitute

        url = reverse('api-bom-list')

        sub_part = Part.objects.get(pk=1)
        bom_item = BomItem.objects.get(pk=1)

        supplier = Company.objects.create(
            name='Restricted Supplier Co', is_supplier=True
        )
        manufacturer = Company.objects.create(
            name='Restricted Manufacturer Co', is_manufacturer=True
        )
        mp = ManufacturerPart.objects.create(
            part=sub_part, manufacturer=manufacturer, MPN='RESTRICTED-MPN'
        )
        SupplierPart.objects.create(
            part=sub_part, supplier=supplier, manufacturer_part=mp, SKU='SECRET-SKU'
        )

        template = ParameterTemplate.objects.create(name='Restricted Param')
        Parameter.objects.create(
            content_object=sub_part, template=template, data='RESTRICTED-VALUE'
        )

        substitute = Part.objects.create(
            name='Restricted Substitute', description='A substitute', component=True
        )
        BomItemSubstitute.objects.create(bom_item=bom_item, part=substitute)

        restricted_values = [
            'Restricted Supplier Co',
            'Restricted Manufacturer Co',
            'RESTRICTED-MPN',
            'RESTRICTED-VALUE',
            'Restricted Substitute',
        ]

        def do_export():
            """Export the BOM for part 100, and return the raw CSV text."""
            with self.export_data(
                url,
                {'part': 100},
                export_plugin='bom-exporter',
                export_supplier_data=True,
                export_manufacturer_data=True,
                export_parameter_data=True,
                export_substitute_data=True,
            ) as data_file:
                text = data_file.read()
                if isinstance(text, bytes):
                    text = text.decode()
                return text

        # BOM view only: no Part, Company, SupplierPart or ManufacturerPart access
        self.clearRoles()
        self.assignRole('bom.view')

        text = do_export()

        for value in [*restricted_values, 'SECRET-SKU']:
            self.assertNotIn(value, text)

        self.assertNotIn('Supplier 1', text)
        self.assertNotIn('Manufacturer 1', text)
        self.assertNotIn('Substitute 1', text)
        self.assertNotIn('Restricted Param', text)

        # Part view grants SupplierPart / ManufacturerPart access, but not Company
        self.assignRole('part.view')

        text = do_export()

        # Part-scoped data is now available
        self.assertIn('RESTRICTED-VALUE', text)
        self.assertIn('Restricted Substitute', text)

        # Company-scoped data is still restricted
        self.assertNotIn('Restricted Supplier Co', text)
        self.assertNotIn('Restricted Manufacturer Co', text)
        self.assertNotIn('Supplier 1', text)
        self.assertNotIn('Manufacturer 1', text)

        # With purchase order view permission, company data is now available
        self.assignRole('purchase_order.view')

        text = do_export()

        for value in [*restricted_values, 'SECRET-SKU']:
            self.assertIn(value, text)

    def test_can_build(self):
        """Test that the 'can_build' annotation works as expected."""
        # Create an assembly part
        assembly = Part.objects.create(
            name='Assembly Part',
            description='A part which can be built',
            assembly=True,
            component=False,
        )

        component = Part.objects.create(
            name='Component Part',
            description='A component part',
            assembly=False,
            component=True,
        )

        # Create a BOM item for the assembly
        bom_item = BomItem.objects.create(
            part=assembly,
            sub_part=component,
            quantity=10,
            setup_quantity=26,
            attrition=3,
            rounding_multiple=15,
        )

        # Create some stock items for the component part
        StockItem.objects.create(part=component, quantity=5000)

        # expected "can build" quantity
        N = bom_item.get_required_quantity(1)
        self.assertEqual(N, 45)

        # Fetch from API
        response = self.get(
            reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk}),
            expected_code=200,
        )

        can_build = response.data['can_build']
        self.assertAlmostEqual(can_build, 482.9, places=1)

    def test_piece_count_can_build(self):
        """Test that the 'can_build' annotation accounts for piece_count."""
        assembly = Part.objects.create(
            name='Cable Assembly', description='A cable assembly', assembly=True
        )

        wire = Part.objects.create(
            name='Wire', description='Cut-to-length wire', component=True
        )

        bom_item = BomItem.objects.create(
            part=assembly, sub_part=wire, quantity=2, piece_count=5
        )

        StockItem.objects.create(part=wire, quantity=20)

        response = self.get(
            reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk}),
            expected_code=200,
        )

        # 20 / (2 * 5) = 2
        self.assertEqual(response.data['piece_count'], 5)
        self.assertAlmostEqual(response.data['can_build'], 2)

        # The part requirements endpoint also accounts for piece_count
        response = self.get(
            reverse('api-part-requirements', kwargs={'pk': assembly.pk}),
            expected_code=200,
        )

        self.assertEqual(response.data['can_build'], 2)

    def test_piece_count_pricing(self):
        """Test that BOM pricing totals account for piece_count."""
        assembly = Part.objects.create(
            name='Cable Assembly', description='A cable assembly', assembly=True
        )

        wire = Part.objects.create(
            name='Wire', description='Cut-to-length wire', component=True
        )

        pricing = wire.pricing
        pricing.internal_cost_min = Money(2, 'USD')
        pricing.internal_cost_max = Money(3, 'USD')
        pricing.save()

        bom_item = BomItem.objects.create(
            part=assembly, sub_part=wire, quantity=4, piece_count=5
        )

        self.assignRole('pricing.view')

        response = self.get(
            reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk}),
            {'pricing': True},
            expected_code=200,
        )

        # 4 x 5 = 20 units required per assembly
        self.assertAlmostEqual(float(response.data['pricing_min_total']), 40)
        self.assertAlmostEqual(float(response.data['pricing_max_total']), 60)

    def test_piece_count_bom_export(self):
        """Test that the BOM exporter total quantity accounts for piece_count."""
        assembly = Part.objects.create(
            name='Top Assembly', description='Top level assembly', assembly=True
        )

        sub_assembly = Part.objects.create(
            name='Sub Assembly',
            description='A sub-assembly',
            assembly=True,
            component=True,
        )

        wire = Part.objects.create(
            name='Wire', description='Cut-to-length wire', component=True
        )

        BomItem.objects.create(
            part=assembly, sub_part=sub_assembly, quantity=2, piece_count=3
        )
        BomItem.objects.create(
            part=sub_assembly, sub_part=wire, quantity=4, piece_count=5
        )

        with self.export_data(
            reverse('api-bom-list'),
            {'part': assembly.pk, 'export_levels': 0},
            export_plugin='bom-exporter',
        ) as data_file:
            data = self.process_csv(
                data_file,
                required_cols=['BOM Level', 'Total Quantity'],
                required_rows=2,
            )

        totals = {str(row['BOM Level']): Decimal(row['Total Quantity']) for row in data}

        # Level 1: 2 x 3 = 6 sub-assemblies
        self.assertEqual(totals['1'], 6)

        # Level 2: (4 x 5) x 6 = 120 units of wire
        self.assertEqual(totals['2'], 120)

    def test_piece_count_get(self):
        """Test that piece_count is returned in GET response for BomItem."""
        bom_item = BomItem.objects.first()
        assert bom_item

        url = reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk})
        response = self.get(url, expected_code=200)

        # piece_count should be present in the response
        self.assertIn('piece_count', response.data)
        # Default value is 1
        self.assertEqual(response.data['piece_count'], 1)

    def test_piece_count_post(self):
        """Test creating a BomItem with piece_count via POST."""
        url = reverse('api-bom-list')

        # Create a BomItem with piece_count specified
        data = {'part': 100, 'sub_part': 4, 'quantity': 200, 'piece_count': 10}
        response = self.post(url, data, expected_code=201)

        self.assertEqual(response.data['piece_count'], 10)
        self.assertEqual(response.data['quantity'], 200)

    def test_piece_count_post_default(self):
        """Test that piece_count defaults to 1 when not specified in POST."""
        url = reverse('api-bom-list')

        data = {'part': 100, 'sub_part': 4, 'quantity': 50}
        response = self.post(url, data, expected_code=201)

        self.assertEqual(response.data['piece_count'], 1)

    def test_piece_count_patch(self):
        """Test updating piece_count via PATCH."""
        bom_item = BomItem.objects.first()
        assert bom_item

        url = reverse('api-bom-item-detail', kwargs={'pk': bom_item.pk})

        # Update piece_count
        response = self.patch(url, {'piece_count': 7}, expected_code=200)
        self.assertEqual(response.data['piece_count'], 7)

        # Verify the change persisted
        response = self.get(url, expected_code=200)
        self.assertEqual(response.data['piece_count'], 7)

    def test_piece_count_invalid_values(self):
        """Test that invalid piece_count values are rejected via API."""
        url = reverse('api-bom-list')

        # piece_count = 0 should be rejected
        data = {'part': 100, 'sub_part': 4, 'quantity': 10, 'piece_count': 0}
        self.post(url, data, expected_code=400)

        # piece_count = -1 should be rejected
        data = {'part': 100, 'sub_part': 4, 'quantity': 10, 'piece_count': -1}
        self.post(url, data, expected_code=400)


class AttachmentTest(InvenTreeAPITestCase):
    """Unit tests for the Attachment API endpoint."""

    fixtures = ['category', 'part', 'location']

    def test_add_attachment(self):
        """Test that we can create a new Attachment instances via the API."""
        url = reverse('api-attachment-list')

        # Upload without permission
        response = self.post(
            url, {'model_id': 1, 'model_type': 'part'}, expected_code=403
        )

        # Add required permission
        self.assignRole('part.add')
        self.assignRole('part.change')

        # Upload without specifying part (will fail)
        response = self.post(url, {'comment': 'Hello world'}, expected_code=400)

        self.assertIn('This field is required', str(response.data['model_id']))
        self.assertIn('This field is required', str(response.data['model_type']))

        # Upload without file OR link (will fail)
        response = self.post(
            url,
            {'model_id': 1, 'model_type': 'part', 'comment': 'Hello world'},
            expected_code=400,
        )

        self.assertIn('Missing file', str(response.data['attachment']))
        self.assertIn('Missing external link', str(response.data['link']))

        # Upload an invalid link (will fail)
        response = self.post(
            url,
            {'model_id': 1, 'model_type': 'part', 'link': 'not-a-link.py'},
            expected_code=400,
        )

        self.assertIn('Enter a valid URL', str(response.data['link']))

        link = 'https://www.google.com/test'

        # Upload a valid link (will pass)
        response = self.post(
            url,
            {
                'model_id': 1,
                'model_type': 'part',
                'link': link,
                'comment': 'Hello world',
            },
            expected_code=201,
        )

        data = response.data

        self.assertEqual(data['model_type'], 'part')
        self.assertEqual(data['model_id'], 1)
        self.assertEqual(data['link'], link)
        self.assertEqual(data['comment'], 'Hello world')


class PartTestTemplateTest(PartAPITestBase):
    """API unit tests for the PartTestTemplate model."""

    def test_test_templates(self):
        """Test the PartTestTemplate API."""
        url = reverse('api-part-test-template-list')

        # List ALL items
        response = self.get(url)
        self.assertEqual(len(response.data), 9)

        # Request for a particular part (includes inherited templates)
        response = self.get(url, data={'part': 10000})
        self.assertEqual(len(response.data), 5)

        response = self.get(url, data={'part': 10004})
        self.assertEqual(len(response.data), 6)

        response = self.get(url, data={'part': 10004, 'include_inherited': False})
        self.assertEqual(len(response.data), 0)

        # Try to post a new object (missing description)
        response = self.post(
            url, data={'test_name': 'My very first test'}, expected_code=400
        )

        # Try to post a new object (should succeed)
        response = self.post(
            url,
            data={'test_name': 'New Test', 'description': 'a test description'},
            expected_code=201,
        )

        # Try to post a new test with the same key (should fail)
        response = self.post(
            url,
            data={'test_name': '   newtest', 'description': 'dafsdf'},
            expected_code=400,
        )

        # The error message should only be reported once
        self.assertEqual(
            response.data['test_name'],
            ['Test template with the same key already exists'],
        )

        # Legacy fields are no longer supported for ordering
        self.get(url, data={'ordering': 'test_name'}, expected_code=200)

    def test_part_tests(self):
        """Test the PartTest API."""
        url = reverse('api-part-test-list')

        # List ALL items
        response = self.get(url)
        self.assertEqual(len(response.data), 9)

        for key in ['pk', 'template', 'part', 'enabled', 'required']:
            self.assertIn(key, response.data[0])

        self.assertIn('test_name', response.data[0]['template_detail'])
        self.assertIn('name', response.data[0]['part_detail'])

        # Direct filter by part
        response = self.get(url, data={'part': 10004})
        self.assertEqual(len(response.data), 0)

        # Filter by tests which apply to a part (including inherited tests)
        response = self.get(url, data={'for_part': 10004})
        self.assertEqual(len(response.data), 6)

        response = self.get(url, data={'for_part': 10004, 'required': True})
        self.assertEqual(len(response.data), 5)

        response = self.get(url, data={'for_part': 10003, 'include_inherited': False})
        self.assertEqual(len(response.data), 1)

        # Override an inherited test for the variant part
        template = PartTestTemplate.objects.get(key='applypaint')

        response = self.post(
            url,
            data={'template': template.pk, 'part': 10004, 'enabled': False},
            expected_code=201,
        )

        test_id = response.data['pk']

        # Only the most specific test is returned for each template
        response = self.get(url, data={'for_part': 10004})
        self.assertEqual(len(response.data), 6)

        response = self.get(url, data={'for_part': 10004, 'enabled': True})
        self.assertEqual(len(response.data), 5)

        # The parent part is unaffected
        response = self.get(url, data={'for_part': 10000, 'enabled': True})
        self.assertEqual(len(response.data), 5)

        # Cannot link the same template to the same part twice
        self.post(url, data={'template': template.pk, 'part': 10004}, expected_code=400)

        # Cannot create a test for a non-testable part
        part = Part.objects.get(pk=1)
        part.testable = False
        part.save()

        self.post(url, data={'template': template.pk, 'part': 1}, expected_code=400)

        # Edit and delete the test
        detail_url = reverse('api-part-test-detail', kwargs={'pk': test_id})

        response = self.patch(detail_url, data={'required': False}, expected_code=200)
        self.assertFalse(response.data['required'])

        self.delete(detail_url, expected_code=204)

        response = self.get(url, data={'for_part': 10004, 'enabled': True})
        self.assertEqual(len(response.data), 6)

    def test_category_tests(self):
        """Test the PartTest API with category-level tests."""
        url = reverse('api-part-test-list')

        template = PartTestTemplate.objects.create(
            test_name='Category test', description='Applies to a category'
        )

        # Create a category-level test via the API
        response = self.post(
            url, data={'template': template.pk, 'category': 7}, expected_code=201
        )

        self.assertIsNone(response.data['part'])
        self.assertEqual(response.data['category'], 7)
        self.assertEqual(response.data['category_detail']['name'], 'Mechanical')

        # Cannot link the same template to the same category twice
        self.post(url, data={'template': template.pk, 'category': 7}, expected_code=400)

        # Cannot link to both a part and a category
        self.post(
            url,
            data={'template': template.pk, 'category': 8, 'part': 10004},
            expected_code=400,
        )

        # Must link to either a part or a category
        self.post(url, data={'template': template.pk}, expected_code=400)

        # Direct filter by category
        response = self.get(url, data={'category': 7})
        self.assertEqual(len(response.data), 1)

        # Tests which apply to a category (including parent categories)
        response = self.get(url, data={'for_category': 8})
        self.assertEqual(len(response.data), 1)

        response = self.get(url, data={'for_category': 8, 'include_inherited': False})
        self.assertEqual(len(response.data), 0)

        # The category test is inherited by parts in the category
        response = self.get(url, data={'for_part': 10004})
        self.assertEqual(len(response.data), 7)

        response = self.get(url, data={'for_part': 10004, 'include_inherited': False})
        self.assertEqual(len(response.data), 0)

    def test_part_test_permissions(self):
        """Test that the PartTest API requires part permissions."""
        url = reverse('api-part-test-list')

        template = PartTestTemplate.objects.get(key='applypaint')

        self.clearRoles()
        self.assignRole('part.view')

        self.get(url, expected_code=200)
        self.post(url, data={'template': template.pk, 'part': 10004}, expected_code=403)

    def test_choices(self):
        """Test the 'choices' field for the PartTestTemplate model."""
        template = PartTestTemplate.objects.first()
        assert template

        url = reverse('api-part-test-template-detail', kwargs={'pk': template.pk})

        # Check OPTIONS response
        response = self.options(url)
        options = response.data['actions']['PUT']

        self.assertTrue(options['pk']['read_only'])
        self.assertFalse(options['pk']['required'])
        self.assertTrue(options['test_name']['required'])
        self.assertFalse(options['test_name']['read_only'])
        self.assertFalse(options['choices']['required'])
        self.assertFalse(options['choices']['read_only'])
        self.assertEqual(
            options['choices']['help_text'],
            'Valid choices for this test (comma-separated)',
        )

        # Check data endpoint
        response = self.get(url)
        data = response.data

        for key in ['pk', 'key', 'test_name', 'description', 'results', 'choices']:
            self.assertIn(key, data)

        # Patch with invalid choices
        response = self.patch(url, {'choices': 'a,b,c,d,e,f,f'}, expected_code=400)

        self.assertIn('Choices must be unique', str(response.data['choices']))


class ParameterTests(PartAPITestBase):
    """Unit test for Parameter API endpoints."""

    def test_export_data(self):
        """Test data export functionality for Parameter objects."""
        url = reverse('api-parameter-list')

        response = self.options(
            url,
            data={
                'export': True,
                'export_plugin': 'inventree-exporter',
                'part_detail': True,
                'template_detail': True,
            },
            expected_code=200,
        )

        fields = response.data['actions']['GET'].keys()

        self.assertIn('export_format', fields)
        self.assertIn('export_plugin', fields)


class PartApiPerformanceTest(PartAPITestBase, InvenTreeAPIPerformanceTestCase):
    """Performance tests for the Part API."""

    @pytest.mark.django_db
    @pytest.mark.benchmark
    def test_api_part_list(self):
        """Test that Part API queries are performant."""
        url = reverse('api-part-list')
        response = self.get(url, expected_code=200)
        self.assertGreater(len(response.data), 13)


class PartIPNEditTest(InvenTreeAPITestCase):
    """Tests for the PART_ALLOW_EDIT_IPN setting."""

    roles = ['part.add', 'part.change', 'part.view', 'part_category.view']

    def setUp(self):
        """Create a part with an IPN."""
        super().setUp()
        self.part = Part.objects.create(name='IPN Widget', IPN='IPN-001')
        self.url = reverse('api-part-detail', kwargs={'pk': self.part.pk})

    def test_edit_allowed(self):
        """The IPN can be changed when permitted (the default)."""
        set_global_setting('PART_ALLOW_EDIT_IPN', True)

        self.patch(self.url, {'IPN': 'IPN-002'}, expected_code=200)
        self.part.refresh_from_db()
        self.assertEqual(self.part.IPN, 'IPN-002')

    def test_edit_blocked(self):
        """The IPN of an existing part cannot be changed when not permitted."""
        set_global_setting('PART_ALLOW_EDIT_IPN', False)

        response = self.patch(self.url, {'IPN': 'IPN-002'}, expected_code=400)
        self.assertIn('cannot be changed', str(response.data['IPN']))

        self.part.refresh_from_db()
        self.assertEqual(self.part.IPN, 'IPN-001')

        # Other fields can still be edited, and re-submitting the same IPN is fine
        self.patch(
            self.url, {'IPN': 'IPN-001', 'description': 'Updated'}, expected_code=200
        )

        # A new part can still be created with an IPN
        self.post(
            reverse('api-part-list'),
            {'name': 'IPN Widget 2', 'IPN': 'IPN-003', 'description': 'New part'},
            expected_code=201,
        )
