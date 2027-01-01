"""Unit testing for the Stock API."""

import os
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import connection
from django.db.models import Model
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse

import pytest
from djmoney.money import Money
from rest_framework import status

import build.models
import company.models
import order.models
import part.models
from common.models import (
    InvenTreeCustomUserStateModel,
    InvenTreeSetting,
    Note,
    Parameter,
    ParameterTemplate,
    ProjectCode,
)
from common.settings import set_global_setting
from InvenTree.unit_test import (
    InvenTreeAPIPerformanceTestCase,
    InvenTreeAPITestCase,
    findOffloadedEvent,
    stock_events,
    stock_history,
)
from part.models import BomItem, Part, PartTestTemplate
from stock.models import (
    StockItem,
    StockItemTestResult,
    StockLocation,
    StockLocationType,
)
from stock.serializers import StockItemSerializer
from stock.status_codes import StockHistoryCode, StockStatus


class StockAPITestCase(InvenTreeAPITestCase):
    """Mixin for stock api tests."""

    fixtures = [
        'category',
        'part',
        'test_templates',
        'bom',
        'company',
        'location',
        'supplier_part',
        'stock',
        'stock_tests',
    ]

    roles = [
        'stock.change',
        'stock.add',
        'stock_location.change',
        'stock_location.add',
        'stock_location.delete',
        'stock.delete',
        'part.view',
    ]

    def allocate_to_sales_order(self, item: StockItem, quantity):
        """Allocate a quantity of the provided stock item against an open sales order."""
        n = order.models.SalesOrder.objects.count() + 1

        customer = company.models.Company.objects.create(
            name=f'Allocation Customer {n}', is_customer=True
        )
        so = order.models.SalesOrder.objects.create(
            customer=customer, reference=f'SO-ALLOC-{n}'
        )
        line = order.models.SalesOrderLineItem.objects.create(
            order=so, part=item.part, quantity=quantity
        )
        return order.models.SalesOrderAllocation.objects.create(
            line=line, item=item, quantity=quantity
        )


class StockLocationTest(StockAPITestCase):
    """Series of API tests for the StockLocation API."""

    list_url = reverse('api-location-list')

    @classmethod
    def setUpTestData(cls):
        """Setup for all tests."""
        super().setUpTestData()

        # Add some stock locations
        StockLocation.objects.create(name='top', description='top category')

    def test_ordering(self):
        """Test ordering options for the StockLocation list endpoint."""
        for ordering in ['name', 'pathstring', 'level', 'tree_id']:
            self.run_ordering_test(self.list_url, ordering)

    def test_bulk_set_parent(self):
        """Test that bulk re-parenting of locations correctly rebuilds the tree.

        Re-parenting multiple locations in a single 'bulk update' API call must
        leave the tree structure and the 'pathstring' values fully consistent.

        Ref: https://github.com/inventree/InvenTree/issues/12394
        """
        parent_a = StockLocation.objects.create(name='Parent A')
        parent_b = StockLocation.objects.create(name='Parent B')

        # Create a number of sub-locations under 'Parent A',
        # some of which have their own child locations
        locations = []

        for i in range(25):
            location = StockLocation.objects.create(name=f'Sub{i:02d}', parent=parent_a)
            locations.append(location)

            if i % 5 == 0:
                child = StockLocation.objects.create(
                    name=f'Sub{i:02d}-child', parent=location
                )
                StockLocation.objects.create(
                    name=f'Sub{i:02d}-grandchild', parent=child
                )

        # Move all sub-locations to 'Parent B' in a single bulk update.
        # The query count must scale linearly with the number of items.
        # Note: when the background worker is not running (e.g. in tests), each
        # item save runs the (de-duplicated) tree rebuild task synchronously
        self.patch(
            self.list_url,
            {'items': [location.pk for location in locations], 'parent': parent_b.pk},
            expected_code=200,
            max_query_count=60 * len(locations),
        )

        for location in locations:
            location.refresh_from_db()
            self.assertEqual(location.parent, parent_b)

        parent_a.refresh_from_db()
        parent_b.refresh_from_db()

        # Check *all* locations in the affected trees
        # (fixture data outside these trees does not have pathstring values set)
        affected_trees = StockLocation.objects.filter(
            tree_id__in=[parent_a.tree_id, parent_b.tree_id]
        )

        for location in affected_trees:
            # The stored pathstring must match the 'parent' chain for the node
            chain = []
            node = location

            while node is not None:
                chain.insert(0, node)
                node = node.parent

            self.assertEqual(location.pathstring, '/'.join(node.name for node in chain))

            # The MPTT tree data must match the 'parent' chain, too
            self.assertEqual(list(location.get_ancestors()), chain[:-1])

    def test_list(self):
        """Test the StockLocationList API endpoint."""
        test_cases = [
            ({}, 8, 'no parameters'),
            ({'parent': 1, 'cascade': False}, 2, 'Filter by parent, no cascading'),
            ({'parent': 1, 'cascade': True}, 2, 'Filter by parent, cascading'),
            ({'cascade': True, 'depth': 0}, 3, 'Cascade with no parent, depth=0'),
            ({'cascade': False, 'depth': 10}, 3, 'Cascade with no parent, depth=10'),
            (
                {'parent': 1, 'cascade': False, 'depth': 0},
                0,
                'Dont cascade with depth=0 and parent',
            ),
            (
                {'parent': 1, 'cascade': False, 'depth': 1},
                2,
                'Dont cascade even with depth=1 specified with parent',
            ),
            (
                {'parent': 1, 'cascade': True, 'depth': 1},
                2,
                'Cascade with depth=1 with parent',
            ),
            (
                {'exclude_tree': 1, 'cascade': True},
                8,
                'Should return everything except tree with pk=1',
            ),
        ]

        for params, res_len, description in test_cases:
            response = self.get(self.list_url, params, expected_code=200)
            self.assertEqual(len(response.data), res_len, description)

        # Check that the required fields are present
        fields = [
            'pk',
            'name',
            'description',
            'level',
            'parent',
            'items',
            'pathstring',
            'owner',
            'icon',
            'location_type',
            'location_type_detail',
        ]

        response = self.get(self.list_url, expected_code=200)
        for result in response.data:
            for f in fields:
                self.assertIn(
                    f, result, f'"{f}" is missing in result of StockLocation list'
                )

    def test_add(self):
        """Test adding StockLocation."""
        # Check that we can add a new StockLocation
        data = {
            'parent': 1,
            'name': 'Location',
            'description': 'Another location for stock',
        }

        self.post(self.list_url, data, expected_code=201)

    def test_stock_location_delete_blocked(self):
        """A location cannot be deleted (with its stock) if any stock item cannot be deleted."""
        part = Part.objects.filter(trackable=True).first()

        location = StockLocation.objects.create(name='To delete', description='Gone')
        child = StockLocation.objects.create(
            name='Child', description='Child location', parent=location
        )

        plain = StockItem.objects.create(part=part, location=location, quantity=5)
        serialized = StockItem.objects.create(
            part=part, location=child, quantity=1, serial='DEL-001'
        )

        url = reverse('api-location-detail', kwargs={'pk': location.pk})
        params = {'delete_stock_items': True, 'delete_sub_locations': True}

        # Serialized stock cannot be deleted - so neither can the location
        set_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', False)

        response = self.delete(url, params, expected_code=400)
        self.assertIn('Serialized stock items cannot be deleted', str(response.data))

        # Nothing has been deleted
        for obj in [location, child, plain, serialized]:
            obj.refresh_from_db()

        self.assertEqual(child.parent, location)
        self.assertEqual(serialized.location, child)

        # Once the setting allows it, the location can be deleted
        set_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', True)
        self.delete(url, params, expected_code=204)

        for obj in [location, child, plain, serialized]:
            with self.assertRaises(obj.__class__.DoesNotExist):
                obj.refresh_from_db()

    def test_stock_location_delete(self):
        """Test stock location deletion with different parameters."""
        # First, construct a set of template / variant parts
        part = Part.objects.create(
            name='Part for stock item creation',
            description='Part for stock item creation',
            category=None,
            is_template=False,
        )

        for delete_sub_locations in [False, True]:
            for delete_stock_items in [False, True]:
                # Create a parent stock location
                parent_stock_location = StockLocation.objects.create(
                    name='Parent stock location',
                    description='This is the parent stock location where the sub categories and stock items are moved to',
                    parent=None,
                )

                location_count_before = StockLocation.objects.count()
                item_count_before = StockItem.objects.count()

                # Create a stock location to be deleted
                location_to_delete = StockLocation.objects.create(
                    name='Stock location to delete',
                    description='This is the stock location to be deleted',
                    parent=parent_stock_location,
                )

                url = reverse(
                    'api-location-detail', kwargs={'pk': location_to_delete.id}
                )

                stock_items = []

                # Create stock items in the location to be deleted
                for jj in range(3):
                    stock_items.append(
                        StockItem.objects.create(
                            batch=f'Batch xyz {jj}',
                            location=location_to_delete,
                            part=part,
                        )
                    )

                child_locations = []
                child_locations_items = []

                # Create sub location under the stock location to be deleted
                for ii in range(3):
                    child = StockLocation.objects.create(
                        name=f'Sub-location {ii}',
                        description='A sub-location of the deleted stock location',
                        parent=location_to_delete,
                    )
                    child_locations.append(child)

                    # Create stock items in the sub locations
                    for jj in range(3):
                        child_locations_items.append(
                            StockItem.objects.create(
                                batch=f'B xyz {jj}', part=part, location=child
                            )
                        )

                # Delete the created stock location
                params = {
                    'delete_stock_items': delete_stock_items,
                    'delete_sub_locations': delete_sub_locations,
                }

                response = self.delete(url, data=params, expected_code=204)

                self.assertEqual(response.status_code, 204)

                # If we were deleting stock items, the count must not have changed
                if delete_stock_items:
                    extra_items = 0 if delete_sub_locations else 9
                    self.assertEqual(
                        StockItem.objects.count(), item_count_before + extra_items
                    )
                else:
                    # Stock items moved to the parent location
                    self.assertGreater(StockItem.objects.count(), item_count_before)

                    for stock_item in stock_items:
                        stock_item.refresh_from_db()
                        self.assertEqual(stock_item.location, parent_stock_location)

                if delete_sub_locations:
                    # Check if all sub-categories deleted
                    self.assertEqual(
                        StockLocation.objects.count(), location_count_before
                    )
                else:
                    # Check if all sub-categories moved to the parent category
                    for location in child_locations:
                        location.refresh_from_db()
                        self.assertEqual(location.parent, parent_stock_location)

    def test_output_options(self):
        """Test output options."""
        self.run_output_test(
            reverse('api-location-detail', kwargs={'pk': 1}), [('path_detail', 'path')]
        )

    def test_stock_location_structural(self):
        """Test the effectiveness of structural stock locations.

        Make sure:
        - Stock items cannot be created in structural locations
        - Stock items cannot be located to structural locations
        - Check that stock location change to structural fails if items located into it
        """
        # Create our structural stock location
        structural_location = StockLocation.objects.create(
            name='Structural stock location',
            description='This is the structural stock location',
            parent=None,
            structural=True,
        )

        stock_item_count_before = StockItem.objects.count()

        # Make sure that we get an error if we try to create a stock item in the structural location
        with self.assertRaises(ValidationError):
            item = StockItem.objects.create(
                batch='Stock item which shall not be created',
                location=structural_location,
            )

        # Ensure that the stock item really did not get created in the structural location
        self.assertEqual(stock_item_count_before, StockItem.objects.count())

        # Create a non-structural location for test stock location change
        non_structural_location = StockLocation.objects.create(
            name='Non-structural category',
            description='This is a non-structural category',
            parent=None,
            structural=False,
        )

        # Construct a part for stock item creation
        part = Part.objects.create(
            name='Part for stock item creation',
            description='Part for stock item creation',
            category=None,
            is_template=False,
        )

        # Create the test stock item located to a non-structural category
        item = StockItem.objects.create(
            batch='BBB', location=non_structural_location, part=part
        )

        # Try to relocate it to a structural location
        item.location = structural_location
        with self.assertRaises(ValidationError):
            item.save()

        # Ensure that the item did not get saved to the DB
        item.refresh_from_db()
        self.assertEqual(item.location.pk, non_structural_location.pk)

        # Try to change the non-structural location to structural while items located into it
        non_structural_location.structural = True
        with self.assertRaises(ValidationError):
            non_structural_location.full_clean()

    def test_stock_location_icon(self):
        """Test stock location icon inheritance from StockLocationType."""
        parent_location = StockLocation.objects.create(name='Parent location')

        location_type = StockLocationType.objects.create(
            name='Box', description='This is a very cool type of box', icon='fas fa-box'
        )
        location = StockLocation.objects.create(
            name='Test location',
            custom_icon='fas fa-microscope',
            location_type=location_type,
            parent=parent_location,
        )

        res = self.get(
            self.list_url, {'parent': str(parent_location.pk)}, expected_code=200
        ).json()
        self.assertEqual(
            res[0]['icon'],
            'fas fa-microscope',
            'Custom icon from location should be returned',
        )

        location.custom_icon = ''
        location.save()
        res = self.get(
            self.list_url, {'parent': str(parent_location.pk)}, expected_code=200
        ).json()
        self.assertEqual(
            res[0]['icon'],
            'fas fa-box',
            'Custom icon is None, therefore it should inherit the location type icon',
        )

        location_type.icon = ''
        location_type.save()
        res = self.get(
            self.list_url, {'parent': str(parent_location.pk)}, expected_code=200
        ).json()
        self.assertEqual(
            res[0]['icon'],
            '',
            'Custom icon and location type icon is None, None should be returned',
        )

    def test_stock_location_list_filter(self):
        """Test stock location list filters."""
        parent_location = StockLocation.objects.create(name='Parent location')

        location_type = StockLocationType.objects.create(
            name='Box', description='This is a very cool type of box', icon='fas fa-box'
        )
        location_type2 = StockLocationType.objects.create(
            name='Shelf',
            description='This is a very cool type of shelf',
            icon='fas fa-shapes',
        )
        StockLocation.objects.create(
            name='Test location w. type',
            location_type=location_type,
            parent=parent_location,
        )
        StockLocation.objects.create(
            name='Test location w. type 2',
            parent=parent_location,
            location_type=location_type2,
        )
        StockLocation.objects.create(
            name='Test location wo type', parent=parent_location
        )

        res = self.get(
            self.list_url,
            {'parent': str(parent_location.pk), 'has_location_type': '1'},
            expected_code=200,
        ).json()
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]['name'], 'Test location w. type')
        self.assertEqual(res[1]['name'], 'Test location w. type 2')

        res = self.get(
            self.list_url,
            {'parent': str(parent_location.pk), 'location_type': str(location_type.pk)},
            expected_code=200,
        ).json()
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]['name'], 'Test location w. type')

        res = self.get(
            self.list_url,
            {'parent': str(parent_location.pk), 'has_location_type': '0'},
            expected_code=200,
        ).json()
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]['name'], 'Test location wo type')

        res = self.get(
            self.list_url,
            {
                'parent': str(parent_location.pk),
                'has_location_type': '0',
                'cascade': False,
            },
            expected_code=200,
        ).json()

        self.assertEqual(len(res), 1)

        # top_level
        res = self.get(
            self.list_url, {'top_level': True, 'cascade': False}, expected_code=200
        ).json()
        self.assertEqual(len(res), 4)

    def test_stock_location_tree(self):
        """Test the StockLocationTree API endpoint."""
        # Create a number of new locations
        loc = None

        for idx in range(50):
            loc = StockLocation.objects.create(
                name=f'Location {idx}', description=f'Test location {idx}', parent=loc
            )

        with self.assertNumQueriesLessThan(15):
            response = self.get(reverse('api-location-tree'), expected_code=200)

        self.assertEqual(len(response.data), StockLocation.objects.count())

        for item in response.data:
            location = StockLocation.objects.get(pk=item['pk'])
            parent = location.parent.pk if location.parent else None
            sublocations = location.get_descendants(include_self=False).count()

            self.assertEqual(item['name'], location.name)
            self.assertEqual(item['parent'], parent)
            self.assertEqual(item['sublocations'], sublocations)


class StockLocationTypeTest(StockAPITestCase):
    """Tests for the StockLocationType API endpoints."""

    list_url = reverse('api-location-type-list')

    def test_list(self):
        """Test that the list endpoint works as expected."""
        location_types = [
            StockLocationType.objects.create(
                name='Type 1', description='Type 1 desc', icon='ti:package:outline'
            ),
            StockLocationType.objects.create(
                name='Type 2', description='Type 2 desc', icon='ti:package:outline'
            ),
            StockLocationType.objects.create(
                name='Type 3', description='Type 3 desc', icon='ti:package:outline'
            ),
        ]

        StockLocation.objects.create(name='Loc 1', location_type=location_types[0])
        StockLocation.objects.create(name='Loc 2', location_type=location_types[0])
        StockLocation.objects.create(name='Loc 3', location_type=location_types[1])

        res = self.get(self.list_url, expected_code=200).json()
        self.assertEqual(len(res), 3)
        self.assertCountEqual([r['location_count'] for r in res], [2, 1, 0])

    def test_delete(self):
        """Test that we can delete a location type via API."""
        location_type = StockLocationType.objects.create(
            name='Type 1', description='Type 1 desc', icon='ti:package:outline'
        )
        self.delete(
            reverse('api-location-type-detail', kwargs={'pk': location_type.pk}),
            expected_code=204,
        )
        self.assertEqual(StockLocationType.objects.count(), 0)

    def test_delete_rolls_back_parameters(self):
        """A failed location type deletion preserves its parameters and assignments."""
        location_type = StockLocationType.objects.create(name='Drawer')
        location = StockLocation.objects.create(
            name='Drawer A3', location_type=location_type
        )
        template = ParameterTemplate.objects.create(name='Internal width')
        parameter = Parameter.objects.create(
            model_type=ContentType.objects.get_for_model(StockLocationType),
            model_id=location_type.pk,
            template=template,
            data='120',
        )

        with (
            patch.object(Model, 'delete', side_effect=RuntimeError('Delete failed')),
            self.assertRaisesMessage(RuntimeError, 'Delete failed'),
        ):
            location_type.delete()

        location.refresh_from_db()
        self.assertEqual(location.location_type_id, location_type.pk)
        self.assertTrue(Parameter.objects.filter(pk=parameter.pk).exists())

    def test_create(self):
        """Test that we can create a location type via API."""
        self.post(
            self.list_url,
            {'name': 'Test Type 1', 'description': 'Test desc 1', 'icon': 'fas fa-box'},
            expected_code=400,
        )

        self.post(
            self.list_url,
            {
                'name': 'Test Type 1',
                'description': 'Test desc 1',
                'icon': 'ti:package:outline',
            },
            expected_code=201,
        )

        self.assertIsNotNone(
            StockLocationType.objects.filter(name='Test Type 1').first()
        )

    def test_update(self):
        """Test that we can update a location type via API."""
        location_type = StockLocationType.objects.create(
            name='Type 1', description='Type 1 desc', icon='ti:package:outline'
        )
        self.patch(
            reverse('api-location-type-detail', kwargs={'pk': location_type.pk}),
            {'icon': 'fas fa-shapes'},
            expected_code=400,
        )

        res = self.patch(
            reverse('api-location-type-detail', kwargs={'pk': location_type.pk}),
            {'icon': 'ti:tag:outline'},
            expected_code=200,
        ).json()
        self.assertEqual(res['icon'], 'ti:tag:outline')

    def test_update_does_not_load_parameters(self):
        """Editing a location type does not query or return its parameters."""
        location_type = StockLocationType.objects.create(name='Drawer')
        url = reverse('api-location-type-detail', kwargs={'pk': location_type.pk})
        self.patch(url, {'description': 'Initial description'})
        with self.assertNumQueriesLessThan(self.MAX_QUERY_COUNT) as queries:
            self.patch(url, {'description': 'Empty drawer type'})

        model_type = ContentType.objects.get_for_model(StockLocationType)
        for index in range(10):
            template = ParameterTemplate.objects.create(
                name=f'Width {index}', model_type=model_type
            )
            Parameter.objects.create(
                model_type=model_type,
                model_id=location_type.pk,
                template=template,
                data='120',
                updated_by=self.user,
            )

        for suffix in ['', '?parameters=true']:
            response = self.patch(
                url + suffix,
                {'description': 'Updated drawer type'},
                max_query_count=len(queries.captured_queries) + 1,
            )
            self.assertEqual(response.data['description'], 'Updated drawer type')
            self.assertNotIn('parameters', response.data)

    def test_parameters(self):
        """Type parameters are opt-in and independent of location parameters."""
        location_type = StockLocationType.objects.create(name='Drawer')
        location = StockLocation.objects.create(
            name='Drawer A3', location_type=location_type
        )
        template = ParameterTemplate.objects.create(name='Internal width', units='mm')
        location_parameter = Parameter.objects.create(
            model_type=ContentType.objects.get_for_model(StockLocation),
            model_id=location.pk,
            template=template,
            data='125 mm',
        )
        parameter = self.post(
            reverse('api-parameter-list'),
            {
                'model_type': 'stock.stocklocationtype',
                'model_id': location_type.pk,
                'template': template.pk,
                'data': '120 mm',
            },
        ).data

        detail_url = reverse(
            'api-location-type-detail', kwargs={'pk': location_type.pk}
        )
        for options in [{}, {'parameters': False}]:
            self.assertNotIn('parameters', self.get(self.list_url, options).data[0])
            self.assertNotIn('parameters', self.get(detail_url, options).data)

        options = {'parameters': True}
        for record in [
            self.get(self.list_url, options).data[0],
            self.get(detail_url, options).data,
        ]:
            self.assertEqual(record['location_count'], 1)
            self.assertEqual([p['pk'] for p in record['parameters']], [parameter['pk']])

        stock_location = self.get(
            reverse('api-location-detail', kwargs={'pk': location.pk}), options
        ).data
        self.assertEqual(
            [p['pk'] for p in stock_location['parameters']], [location_parameter.pk]
        )
        self.assertNotIn('parameters', stock_location['location_type_detail'])

        self.delete(detail_url, expected_code=204)
        location.refresh_from_db()
        self.assertIsNone(location.location_type_id)
        self.assertFalse(Parameter.objects.filter(pk=parameter['pk']).exists())
        self.assertTrue(Parameter.objects.filter(pk=location_parameter.pk).exists())

    def test_parameter_permissions(self):
        """Reading and changing a type's parameters uses stock location permissions."""
        location_type = StockLocationType.objects.create(name='Drawer')
        model_type = ContentType.objects.get_for_model(StockLocationType)
        template = ParameterTemplate.objects.create(
            name='Internal width', model_type=model_type
        )
        parameter = Parameter.objects.create(
            model_type=model_type,
            model_id=location_type.pk,
            template=template,
            data='120',
        )
        params = {'model_type': model_type.model, 'model_id': location_type.pk}
        parameter_list = reverse('api-parameter-list')
        type_detail = reverse(
            'api-location-type-detail', kwargs={'pk': location_type.pk}
        )

        self.clearRoles()
        self.assertEqual(self.get(parameter_list, params).data, [])
        self.get(type_detail, {'parameters': True}, expected_code=403)

        self.assignRole('stock_location.view')
        self.assertEqual(self.get(parameter_list, params).data[0]['pk'], parameter.pk)
        self.assertEqual(
            self.get(type_detail, {'parameters': True}).data['parameters'][0]['pk'],
            parameter.pk,
        )
        self.patch(
            reverse('api-parameter-detail', kwargs={'pk': parameter.pk}),
            {'data': '150'},
            expected_code=403,
        )

    def test_parameters_prefetch(self):
        """Including parameters does not add per-type or per-template queries."""
        model_type = ContentType.objects.get_for_model(StockLocationType)
        for index in range(5):
            location_type = StockLocationType.objects.create(name=f'Drawer {index}')
            template = ParameterTemplate.objects.create(
                name=f'Width {index}', model_type=model_type
            )
            Parameter.objects.create(
                model_type=model_type,
                model_id=location_type.pk,
                template=template,
                data='120',
            )

        options = {'parameters': True, 'search': 'Drawer 0'}
        self.get(self.list_url, options)
        with self.assertNumQueriesLessThan(self.MAX_QUERY_COUNT) as queries:
            self.assertEqual(len(self.get(self.list_url, options).data), 1)

        records = self.get(
            self.list_url,
            {'parameters': True, 'search': 'Drawer'},
            max_query_count=len(queries.captured_queries) + 1,
        ).data
        self.assertEqual(len(records), 5)
        self.assertTrue(all(len(record['parameters']) == 1 for record in records))


class StockItemListTest(StockAPITestCase):
    """Tests for the StockItem API LIST endpoint."""

    list_url = reverse('api-stock-list')

    def get_stock(self, **kwargs):
        """Filter stock and return JSON object."""
        response = self.client.get(self.list_url, format='json', data=kwargs)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Return JSON data
        return response.data

    def test_ordering(self):
        """Run ordering tests against the StockItem list endpoint."""
        for ordering in ['part', 'location', 'stock', 'status', 'IPN', 'MPN', 'SKU']:
            self.run_ordering_test(self.list_url, ordering)

    def test_creation_date_filter_and_ordering(self):
        """Test created_before / created_after filters and ordering by creation_date."""
        import datetime

        part = Part.objects.first()
        location = StockLocation.objects.first()

        # Create items with known, spread-out creation_dates via UPDATE after insert
        dates = [
            datetime.date(2020, 1, 1),
            datetime.date(2021, 6, 15),
            datetime.date(2023, 3, 30),
        ]
        pks = []
        for d in dates:
            item = StockItem.objects.create(part=part, location=location, quantity=1)
            StockItem.objects.filter(pk=item.pk).update(creation_date=d)
            pks.append(item.pk)

        # created_after=2020-12-31 should exclude the 2020 item
        result_pks = [r['pk'] for r in self.get_stock(created_after='2020-12-31')]
        self.assertNotIn(pks[0], result_pks)
        self.assertIn(pks[1], result_pks)
        self.assertIn(pks[2], result_pks)

        # created_before=2022-01-01 should exclude the 2023 item
        result_pks = [r['pk'] for r in self.get_stock(created_before='2022-01-01')]
        self.assertIn(pks[0], result_pks)
        self.assertIn(pks[1], result_pks)
        self.assertNotIn(pks[2], result_pks)

        # combined: only the 2021 item falls in the window
        result_pks = [
            r['pk']
            for r in self.get_stock(
                created_after='2020-12-31', created_before='2022-01-01'
            )
        ]
        self.assertNotIn(pks[0], result_pks)
        self.assertIn(pks[1], result_pks)
        self.assertNotIn(pks[2], result_pks)

        # ordering=creation_date: our three items must appear in ascending date order
        results = self.get(
            self.list_url, {'ordering': 'creation_date'}, expected_code=200
        ).data
        ordered_pks = [r['pk'] for r in results if r['pk'] in pks]
        self.assertEqual(ordered_pks, pks)

        # ordering=-creation_date: descending
        results = self.get(
            self.list_url, {'ordering': '-creation_date'}, expected_code=200
        ).data
        ordered_pks = [r['pk'] for r in results if r['pk'] in pks]
        self.assertEqual(ordered_pks, list(reversed(pks)))

    def test_pagination(self):
        """Test that pagination boundaries are observed correctly.

        Ref: https://github.com/inventree/InvenTree/issues/11442
        """
        location = StockLocation.objects.first()
        part = Part.objects.first()

        items = []

        # Delete all existing stock item objects
        for item in StockItem.objects.all():
            item.delete()

        for idx in range(1000):
            items.append(StockItem(part=part, location=location, quantity=idx % 10))

        StockItem.objects.bulk_create(items, batch_size=250)

        self.assertEqual(StockItem.objects.count(), 1000)

        url = reverse('api-stock-list')

        # Keep track of the unique PKs we have seen in the results
        unique_pks = set()

        for idx in range(0, 100, 10):
            data = self.get(url, {'limit': 10, 'offset': idx}).data
            self.assertEqual(data['count'], 1000)
            self.assertEqual(len(data['results']), 10)

            for item in data['results']:
                self.assertNotIn(
                    item['pk'],
                    unique_pks,
                    f'Duplicate PK {item["pk"]} found in paginated results @ page {idx // 10}',
                )
                unique_pks.add(item['pk'])

        self.assertEqual(
            len(unique_pks), 100, 'Expected to see 100 unique PKs in paginated results'
        )

        # Run same test again, with reverse ordering on part IPN
        unique_pks = set()

        for idx in range(0, 100, 10):
            data = self.get(url, {'limit': 10, 'offset': idx, 'ordering': '-IPN'}).data
            self.assertEqual(data['count'], 1000)
            self.assertEqual(len(data['results']), 10)

            for item in data['results']:
                self.assertNotIn(
                    item['pk'],
                    unique_pks,
                    f'Duplicate PK {item["pk"]} found in paginated results @ page {idx // 10} with reverse ordering',
                )
                unique_pks.add(item['pk'])

        self.assertEqual(
            len(unique_pks), 100, 'Expected to see 100 unique PKs in paginated results'
        )

    def test_top_level_filtering(self):
        """Test filtering against "top level" stock location."""
        # No filters, should return *all* items
        response = self.get(self.list_url, {}, expected_code=200)
        self.assertEqual(len(response.data), StockItem.objects.count())

        # Filter with "cascade=False" (but no location specified)
        # Should not result in any actual filtering
        response = self.get(self.list_url, {'cascade': False}, expected_code=200)
        self.assertEqual(len(response.data), StockItem.objects.count())

        # Filter with "cascade=False" for the top-level location
        response = self.get(
            self.list_url, {'location': 'null', 'cascade': False}, expected_code=200
        )
        self.assertLess(len(response.data), StockItem.objects.count())

        # Filter with "cascade=True"
        response = self.get(
            self.list_url, {'location': 'null', 'cascade': True}, expected_code=200
        )
        self.assertEqual(len(response.data), StockItem.objects.count())

    def test_get_stock_list(self):
        """List *all* StockItem objects."""
        response = self.get_stock()

        self.assertEqual(len(response), 29)

    def test_filter_manufacturer(self):
        """Filter StockItem by manufacturer."""
        response = self.get_stock(manufacturer='6')
        self.assertEqual(len(response), 0)

    def test_filter_by_part(self):
        """Filter StockItem by Part reference."""
        # 4 stock items associated with part 25
        response = self.get_stock(part=25)
        self.assertEqual(len(response), 4)

        # 3 stock items associated with part 10004
        response = self.get_stock(part=10004)
        self.assertEqual(len(response), 3)

    def test_filter_by_part_include_variants(self):
        """Filter StockItem list by part, with / without including variants.

        Regression test for https://github.com/inventree/InvenTree/issues/12232
        - The 'Install Stock Item' form relies on 'include_variants=false' to avoid
          surfacing variant stock which the BOM does not allow
        """
        category = part.models.PartCategory.objects.get(pk=3)

        master_part = part.models.Part.objects.create(
            name='Master Variant Part',
            description='Master part which has variants',
            category=category,
            is_template=True,
        )

        variant_part = part.models.Part.objects.create(
            name='Variant Part',
            description='A variant of the master part',
            category=category,
            variant_of=master_part,
        )

        StockItem.objects.create(part=master_part, quantity=5)
        StockItem.objects.create(part=variant_part, quantity=3)

        # By default, 'include_variants' defaults to True - stock for both parts is returned
        response = self.get_stock(part=master_part.pk)
        self.assertEqual(len(response), 2)

        response = self.get_stock(part=master_part.pk, include_variants=True)
        self.assertEqual(len(response), 2)

        # Exclude variants - only stock for the exact part is returned
        response = self.get_stock(part=master_part.pk, include_variants=False)
        self.assertEqual(len(response), 1)
        self.assertEqual(response[0]['part'], master_part.pk)

        # Filtering directly on the variant part is unaffected by 'include_variants'
        response = self.get_stock(part=variant_part.pk, include_variants=False)
        self.assertEqual(len(response), 1)
        self.assertEqual(response[0]['part'], variant_part.pk)

    def test_filter_by_ipn(self):
        """Filter StockItem by IPN reference."""
        response = self.get_stock(IPN='R.CH')
        self.assertEqual(len(response), 3)

    def test_filter_by_location(self):
        """Filter StockItem by StockLocation reference."""
        response = self.get_stock(location=5)
        self.assertEqual(len(response), 1)

        response = self.get_stock(location=1, cascade=0)
        self.assertEqual(len(response), 7)

        response = self.get_stock(location=1, cascade=1)
        self.assertEqual(len(response), 9)

        response = self.get_stock(location=7)
        self.assertEqual(len(response), 18)

    def test_filter_by_depleted(self):
        """Filter StockItem by depleted status."""
        response = self.get_stock(depleted=1)
        self.assertEqual(len(response), 1)

        response = self.get_stock(depleted=0)
        self.assertEqual(len(response), 28)

    def test_filter_by_in_stock(self):
        """Filter StockItem by 'in stock' status."""
        response = self.get_stock(in_stock=1)
        self.assertEqual(len(response), 26)

        response = self.get_stock(in_stock=0)
        self.assertEqual(len(response), 3)

    def test_filter_by_status(self):
        """Filter StockItem by 'status' field."""
        codes = {
            StockStatus.OK.value: 27,
            StockStatus.DESTROYED.value: 1,
            StockStatus.LOST.value: 1,
            StockStatus.DAMAGED.value: 0,
            StockStatus.REJECTED.value: 0,
        }

        for code in codes:
            num = codes[code]

            response = self.get_stock(status=code)
            self.assertEqual(len(response), num)

    def test_filter_by_batch(self):
        """Filter StockItem by batch code."""
        response = self.get_stock(batch='B123')
        self.assertEqual(len(response), 1)

    def test_filter_by_company(self):
        """Test that we can filter stock items by company."""
        for cmp in company.models.Company.objects.all():
            self.get_stock(company=cmp.pk)

    def test_filter_by_serialized(self):
        """Filter StockItem by serialized status."""
        response = self.get_stock(serialized=1)
        self.assertEqual(len(response), 12)

        for item in response:
            self.assertIsNotNone(item['serial'])

        response = self.get_stock(serialized=0)
        self.assertEqual(len(response), 17)

        for item in response:
            self.assertIsNone(item['serial'])

    def test_filter_by_has_batch(self):
        """Test the 'has_batch' filter, which tests if the stock item has been assigned a batch code."""
        with_batch = self.get_stock(has_batch=1)
        without_batch = self.get_stock(has_batch=0)

        n_stock_items = StockItem.objects.all().count()

        # Total sum should equal the total count of stock items
        self.assertEqual(n_stock_items, len(with_batch) + len(without_batch))

        for item in with_batch:
            self.assertNotIn(item['batch'], [None, ''])

        for item in without_batch:
            self.assertIn(item['batch'], [None, ''])

    def test_filter_by_tracked(self):
        """Test the 'tracked' filter.

        This checks if the stock item has either a batch code *or* a serial number
        """
        tracked = self.get_stock(tracked=True)
        untracked = self.get_stock(tracked=False)

        n_stock_items = StockItem.objects.all().count()

        self.assertEqual(n_stock_items, len(tracked) + len(untracked))

        blank = [None, '']

        for item in tracked:
            self.assertTrue(item['batch'] not in blank or item['serial'] not in blank)

        for item in untracked:
            self.assertTrue(item['batch'] in blank and item['serial'] in blank)

    def test_filter_by_expired(self):
        """Filter StockItem by expiry status."""
        # First, we can assume that the 'stock expiry' feature is disabled
        response = self.get_stock(expired=1)
        self.assertEqual(len(response), 29)

        self.user.is_staff = True
        self.user.save()

        # Now, ensure that the expiry date feature is enabled!
        InvenTreeSetting.set_setting('STOCK_ENABLE_EXPIRY', True, self.user)

        response = self.get_stock(expired=1)
        self.assertEqual(len(response), 1)

        for item in response:
            self.assertTrue(item['expired'])

        response = self.get_stock(expired=0)
        self.assertEqual(len(response), 28)

        for item in response:
            self.assertFalse(item['expired'])

        # Mark some other stock items as expired
        today = datetime.now().date()

        for pk in [510, 511, 512]:
            item = StockItem.objects.get(pk=pk)
            item.expiry_date = today - timedelta(days=pk)
            item.save()

        response = self.get_stock(expired=1)
        self.assertEqual(len(response), 4)

        response = self.get_stock(expired=0)
        self.assertEqual(len(response), 25)

    def test_filter_external(self):
        """Filter StockItem by external."""
        response = self.get_stock(external=True)
        self.assertEqual(len(response), 1)

        response = self.get_stock(external=False)
        self.assertEqual(len(response), 28)

    def test_filter_exclude_from_stock(self):
        """Filter StockItem by exclude_from_stock."""
        response = self.get_stock(exclude_from_stock=True)
        self.assertEqual(len(response), 0)

        response = self.get_stock(exclude_from_stock=False)
        self.assertEqual(len(response), 29)

    def test_filter_available(self):
        """Filter StockItem by available."""
        response = self.get_stock(available=True)
        self.assertEqual(len(response), 26)

        response = self.get_stock(available=False)
        self.assertEqual(len(response), 1)

    def test_filter_installed(self):
        """Filter StockItem by installed."""
        response = self.get_stock(installed=True)
        self.assertEqual(len(response), 1)

        response = self.get_stock(installed=False)
        self.assertEqual(len(response), 28)

    def test_filter_has_installed(self):
        """Filter StockItem by has_installed."""
        response = self.get_stock(has_installed_items=True)
        self.assertEqual(len(response), 1)

        response = self.get_stock(has_installed_items=False)
        self.assertEqual(len(response), 28)

    def test_filter_has_child_items(self):
        """Filter StockItem by has_child_items."""
        response = self.get_stock(has_child_items=True)
        self.assertEqual(len(response), 1)

        response = self.get_stock(has_child_items=False)
        self.assertEqual(len(response), 28)  # TODO: adjust test dataset (belongs_to)

    def test_filter_sent_to_customer(self):
        """Filter StockItem by sent_to_customer."""
        response = self.get_stock(sent_to_customer=True)
        self.assertEqual(len(response), 0)

        response = self.get_stock(sent_to_customer=False)
        self.assertEqual(len(response), 29)  # TODO: adjust test dataset

    def test_filter_has_purchase_price(self):
        """Filter StockItem by has_purchase_price."""
        response = self.get_stock(has_purchase_price=True)
        self.assertEqual(len(response), 1)

        response = self.get_stock(has_purchase_price=False)
        self.assertEqual(len(response), 28)

    def test_filter_stale(self):
        """Filter StockItem by stale, and check the 'stale' annotation."""

        def check_disabled():
            """When stale detection is disabled, no items are stale."""
            self.assertEqual(len(self.get_stock(stale=True)), 0)

            response = self.get_stock(stale=False)
            self.assertEqual(len(response), 29)
            self.assertFalse(any(item['stale'] for item in response))

        # Disabled by default (STOCK_STALE_DAYS = 0, STOCK_ENABLE_EXPIRY = False)
        check_disabled()

        # Stale days set, but stock expiry is disabled
        set_global_setting('STOCK_STALE_DAYS', 10)
        check_disabled()

        # Stock expiry enabled, but stale days is zero
        # Expired items must not be reported as stale (previously they were)
        set_global_setting('STOCK_ENABLE_EXPIRY', True)
        set_global_setting('STOCK_STALE_DAYS', 0)
        self.assertGreater(len(self.get_stock(expired=True)), 0)
        check_disabled()

        # Negative values are not allowed
        with self.assertRaises(ValidationError):
            set_global_setting('STOCK_STALE_DAYS', -1)

        # Enable the 'stale' feature
        set_global_setting('STOCK_STALE_DAYS', 10)

        stale = self.get_stock(stale=True)
        self.assertEqual(len(stale), 1)
        self.assertTrue(all(item['stale'] for item in stale))

        not_stale = self.get_stock(stale=False)
        self.assertEqual(len(not_stale), 28)
        self.assertFalse(any(item['stale'] for item in not_stale))

        # The model method agrees with the API
        for item in stale:
            self.assertTrue(StockItem.objects.get(pk=item['pk']).is_stale())

        set_global_setting('STOCK_STALE_DAYS', 0)
        set_global_setting('STOCK_ENABLE_EXPIRY', False)

    def test_paginate(self):
        """Test that we can paginate results correctly."""
        for n in [1, 5, 10]:
            response = self.get_stock(limit=n)

            self.assertIn('count', response)
            self.assertIn('results', response)

            self.assertEqual(len(response['results']), n)

    def test_export(self):
        """Test exporting of Stock data via the API."""
        required_headers = [
            'Part',
            'Customer',
            'Stock Location',
            'Parent Item',
            'Quantity',
            'Status',
            'Part.Name',
            'Part.Description',
            'Location.Name',
            'Location.Path',
            'Supplier Part.SKU',
            'Supplier Part.MPN',
        ]

        excluded_headers = ['metadata']

        filters = {
            'part_detail': True,
            'location_detail': True,
            'supplier_part_detail': True,
        }

        with self.export_data(self.list_url, params=filters) as data_file:
            self.process_csv(
                data_file,
                required_cols=required_headers,
                excluded_cols=excluded_headers,
                required_rows=StockItem.objects.count(),
            )

        # Now, add a filter to the results
        filters['location'] = 1
        filters['cascade'] = True

        with self.export_data(self.list_url, params=filters) as data_file:
            data = self.process_csv(data_file, required_rows=9)

            for row in data:
                item_id = int(row['ID'])
                loc_id = int(row['Stock Location'])

                item = StockItem.objects.get(pk=item_id)

                # Location should match ID
                self.assertEqual(loc_id, item.location.pk)

                # Location name should match
                self.assertEqual(row['Location.Name'], item.location.name)

                # Part name should match
                self.assertEqual(row['Part.Name'], item.part.name)

        parts = Part.objects.get(pk=25).get_descendants(include_self=True)
        self.assertEqual(parts.count(), 1)

        items = StockItem.objects.filter(part__in=parts)
        self.assertEqual(items.count(), 4)

        # Export stock items with a specific part
        with self.export_data(self.list_url, {'part': 25}) as data_file:
            self.process_csv(data_file, required_rows=items.count())

    def test_large_export(self):
        """Test export of very large dataset.

        - Ensure that the time taken to export a large dataset is reasonable.
        - Ensure that the number of DB queries is reasonable.
        """
        # Create a large number of stock items
        locations = list(StockLocation.objects.all())
        parts = list(Part.objects.filter(virtual=False))

        idx = 0

        N_LOCATIONS = len(locations)
        N_PARTS = len(parts)

        stock_items = []

        while idx < 2500:
            part = parts[idx % N_PARTS]
            location = locations[idx % N_LOCATIONS]

            item = StockItem(part=part, location=location, quantity=10)
            stock_items.append(item)
            idx += 1

        StockItem.objects.bulk_create(stock_items)

        self.assertGreaterEqual(StockItem.objects.count(), 2500)

        # Note: While the export is quick on pgsql, it is still quite slow on sqlite3
        with self.export_data(
            self.list_url,
            max_query_count=100,
            max_query_time=12.0,  # Test time increased due to worker variability
        ) as data_file:
            data = self.process_csv(data_file)

            self.assertGreaterEqual(len(data), 2500)

    def test_allocated_quantity(self):
        """The 'allocated' API field must match StockItem.allocation_count().

        Only active allocations are counted:
        - Build order allocations
        - Sales order allocations against open orders, which are not yet shipped
        - Transfer order allocations against open orders
        """
        from order.status_codes import SalesOrderStatus, TransferOrderStatus

        assembly = Part.objects.create(
            name='AQ Assembly', description='Allocated quantity test', assembly=True
        )
        component = Part.objects.create(
            name='AQ Component',
            description='Allocated quantity test',
            component=True,
            salable=True,
        )
        part.models.BomItem.objects.create(
            part=assembly, sub_part=component, quantity=1
        )

        item = StockItem.objects.create(part=component, quantity=100, location_id=1)

        url = reverse('api-stock-detail', kwargs={'pk': item.pk})

        def check(expected):
            self.assertEqual(item.allocation_count(), expected)
            self.assertEqual(self.get(url).data['allocated'], expected)

            response = self.get(reverse('api-stock-list'), {'part': component.pk})
            self.assertEqual(response.data[0]['allocated'], expected)

        check(0)

        # Build order allocation
        bo = build.models.Build.objects.create(part=assembly, quantity=10)
        build.models.BuildItem.objects.create(
            stock_item=item, build_line=bo.build_lines.first(), quantity=1
        )
        check(1)

        # Open sales order allocation
        self.allocate_to_sales_order(item, 2)
        check(3)

        # Sales order allocation against a shipped shipment is not counted
        allocation = self.allocate_to_sales_order(item, 4)
        allocation.shipment = order.models.SalesOrderShipment.objects.create(
            order=allocation.line.order,
            reference='AQ-1',
            shipment_date=datetime.now().date(),
        )
        allocation.save()
        check(3)

        # Sales order allocation against a closed order is not counted
        allocation = self.allocate_to_sales_order(item, 8)
        allocation.line.order.status = SalesOrderStatus.CANCELLED.value
        allocation.line.order.save()
        check(3)

        # Open transfer order allocation
        for idx, (to_status, quantity) in enumerate([
            (TransferOrderStatus.ISSUED, 16),
            (TransferOrderStatus.CANCELLED, 32),
        ]):
            to = order.models.TransferOrder.objects.create(
                reference=f'TO-AQ-{idx}', status=to_status.value
            )
            line = order.models.TransferOrderLineItem.objects.create(
                order=to, part=component, quantity=quantity
            )
            order.models.TransferOrderAllocation.objects.create(
                line=line, item=item, quantity=quantity
            )

        # Only the open transfer order is counted
        check(19)

    def test_filter_by_allocated(self):
        """Test that we can filter by "allocated" status.

        Rules:
        - Only return stock items which are 'allocated'
        - Either to a build order or sales order
        - Test that the results are "distinct" (no duplicated results)
        - Ref: https://github.com/inventree/InvenTree/pull/5916
        """
        # Create a build order to allocate to
        assembly = part.models.Part.objects.create(
            name='F Assembly', description='Assembly for filter test', assembly=True
        )
        component = part.models.Part.objects.create(
            name='F Component', description='Component for filter test', component=True
        )
        bom_item = part.models.BomItem.objects.create(
            part=assembly, sub_part=component, quantity=10
        )

        # Create two build orders
        bo_1 = build.models.Build.objects.create(part=assembly, quantity=10)
        bo_2 = build.models.Build.objects.create(part=assembly, quantity=20)

        # Test that two distinct build line items are created automatically
        self.assertEqual(bo_1.build_lines.count(), 1)
        self.assertEqual(bo_2.build_lines.count(), 1)
        self.assertEqual(
            build.models.BuildLine.objects.filter(bom_item=bom_item).count(), 2
        )

        build_line_1 = bo_1.build_lines.first()
        build_line_2 = bo_2.build_lines.first()

        # Allocate stock
        location = StockLocation.objects.first()
        stock_1 = StockItem.objects.create(
            part=component, quantity=100, location=location
        )
        stock_2 = StockItem.objects.create(
            part=component, quantity=100, location=location
        )
        stock_3 = StockItem.objects.create(
            part=component, quantity=100, location=location
        )

        # Allocate stock_1 to two build orders
        build.models.BuildItem.objects.create(
            stock_item=stock_1, build_line=build_line_1, quantity=5
        )

        build.models.BuildItem.objects.create(
            stock_item=stock_1, build_line=build_line_2, quantity=5
        )

        # Allocate stock_2 to 1 build orders
        build.models.BuildItem.objects.create(
            stock_item=stock_2, build_line=build_line_1, quantity=5
        )

        url = reverse('api-stock-list')

        # 3 items when just filtering by part
        response = self.get(
            url, {'part': component.pk, 'in_stock': True}, expected_code=200
        )
        self.assertEqual(len(response.data), 3)

        # 1 item when filtering by "not allocated"
        response = self.get(
            url,
            {'part': component.pk, 'in_stock': True, 'allocated': False},
            expected_code=200,
        )

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], stock_3.pk)

        # 2 items when filtering by "allocated"
        response = self.get(
            url,
            {'part': component.pk, 'in_stock': True, 'allocated': True},
            expected_code=200,
        )

        self.assertEqual(len(response.data), 2)

        ids = [item['pk'] for item in response.data]

        self.assertIn(stock_1.pk, ids)
        self.assertIn(stock_2.pk, ids)

    def test_consumed_by_detail(self):
        """Consuming build details are optional, nullable, and read-only."""
        self.assignRole('build.view')
        assembly = Part.objects.create(name='Reference assembly', assembly=True)
        part = Part.objects.first()
        parent = StockItem.objects.create(part=part, quantity=10)
        builds = [
            build.models.Build.objects.create(
                part=assembly, quantity=1, title=f'Consuming build {index}'
            )
            for index in range(2)
        ]
        consuming_builds = [*builds, None]
        children = [
            StockItem.objects.create(
                part=part, quantity=1, parent=parent, consumed_by=build_order
            )
            for build_order in consuming_builds
        ]
        params = {'parent': parent.pk}
        for options in [params, {**params, 'consumed_by_detail': False}]:
            for record in self.get(self.list_url, options).data:
                self.assertNotIn('consumed_by_detail', record)
                self.assertNotIn('consumed_by_reference', record)

        response = self.get(self.list_url, {**params, 'consumed_by_detail': True})
        records = {item['pk']: item for item in response.data}
        self.assertEqual(set(records), {item.pk for item in children})
        for item, build_order in zip(children, consuming_builds, strict=True):
            detail = records[item.pk]['consumed_by_detail']
            self.assertEqual(
                records[item.pk]['consumed_by'], build_order.pk if build_order else None
            )
            if build_order:
                self.assertEqual(detail['pk'], build_order.pk)
                self.assertEqual(detail['reference'], build_order.reference)
                self.assertEqual(detail['title'], build_order.title)
                self.assertEqual(detail['status'], build_order.status)
            else:
                self.assertIsNone(detail)

        detail_url = reverse('api-stock-detail', kwargs={'pk': children[0].pk})
        self.assertNotIn('consumed_by_detail', self.get(detail_url).data)
        detail = self.get(detail_url, {'consumed_by_detail': True}).data
        self.assertEqual(detail['consumed_by_detail']['reference'], builds[0].reference)

        original_reference = builds[0].reference
        self.patch(
            detail_url, {'consumed_by_detail': {'reference': 'Cannot overwrite'}}
        )
        builds[0].refresh_from_db()
        self.assertEqual(builds[0].reference, original_reference)
        self.assertEqual(
            StockItem.objects.get(pk=children[0].pk).consumed_by_id, builds[0].pk
        )

        # Requesting the field must not bypass build view permissions.
        self.clearRoles()
        self.assignRole('stock.view')
        response = self.get(self.list_url, {**params, 'consumed_by_detail': True})
        for record in response.data:
            self.assertNotIn('consumed_by_detail', record)
        self.assertNotIn(
            'consumed_by_detail',
            self.get(detail_url, {'consumed_by_detail': True}).data,
        )

    def test_consumed_by_detail_export(self):
        """Export consuming references only when requested and permitted."""
        self.assignRole('build.view')
        assembly = Part.objects.create(name='Export assembly', assembly=True)
        build_order = build.models.Build.objects.create(part=assembly, quantity=1)
        part = Part.objects.first()
        parent = StockItem.objects.create(part=part, quantity=10)
        consumed = StockItem.objects.create(
            part=part, quantity=1, parent=parent, consumed_by=build_order
        )
        unconsumed = StockItem.objects.create(part=part, quantity=1, parent=parent)
        filters = {'parent': parent.pk}
        params = {**filters, 'consumed_by_detail': True}
        header = 'Consumed By.Reference'

        with self.export_data(self.list_url, params=params) as data_file:
            rows = self.process_csv(data_file, required_cols=[header], required_rows=2)
        records = {int(row['ID']): row for row in rows}
        self.assertEqual(records[consumed.pk][header], build_order.reference)
        self.assertEqual(records[unconsumed.pk][header], '')

        for options in [filters, {**filters, 'consumed_by_detail': False}]:
            with self.export_data(self.list_url, params=options) as data_file:
                self.process_csv(data_file, excluded_cols=[header], required_rows=2)

        self.clearRoles()
        self.assignRole('stock.view')
        with self.export_data(self.list_url, params=params) as data_file:
            self.process_csv(data_file, excluded_cols=[header], required_rows=2)

    def test_consumed_by_detail_prefetch(self):
        """Optional details prefetch builds even without StockApiMixin annotations."""
        from stock.serializers import StockItemSerializer

        assembly = Part.objects.create(name='Prefetch assembly', assembly=True)
        builds = [
            build.models.Build.objects.create(part=assembly, quantity=1)
            for _ in range(10)
        ]
        StockItem.objects.bulk_create([
            StockItem(part=assembly, quantity=1, consumed_by=build_order)
            for build_order in builds
        ])
        queryset = StockItem.objects.filter(consumed_by__in=builds)
        serializer = StockItemSerializer(consumed_by_detail=True)
        self.assertIn('consumed_by', serializer.prefetch_list)
        self.assertNotIn('consumed_by', StockItemSerializer().prefetch_list)
        with self.assertNumQueries(2):
            prefetched = list(serializer.prefetch_queryset(queryset))
            references = [item.consumed_by.reference for item in prefetched]
        self.assertCountEqual(
            references, [build_order.reference for build_order in builds]
        )

    def test_query_count(self):
        """Test that the number of queries required to fetch stock items is reasonable."""
        # Create a bunch of StockItem objects
        prt = Part.objects.first()

        assembly = Part.objects.create(name='Query assembly', assembly=True)
        builds = [
            build.models.Build.objects.create(part=assembly, quantity=1)
            for _ in range(10)
        ]
        # Include consuming builds so missing prefetches exceed the query budget.
        StockItem.objects.bulk_create([
            StockItem(part=prt, quantity=1, consumed_by=bo)
            for bo in builds
            for _ in range(10)
        ])

        self.assignRole('build.view')
        self.get(self.list_url, {'consumed_by_detail': True}, max_query_count=35)

        # List *all* stock items
        self.get(self.list_url, {}, max_query_count=35)

        # List all stock items, with part detail
        self.get(self.list_url, {'part_detail': True}, max_query_count=35)

        # List all stock items, with supplier_part detail
        self.get(self.list_url, {'supplier_part_detail': True}, max_query_count=35)

        # List all stock items, with 'location' and 'tests' detail
        self.get(
            self.list_url, {'location_detail': True, 'tests': True}, max_query_count=35
        )

    def test_batch_generate_api(self):
        """Test helper API for batch management."""
        set_global_setting(
            'STOCK_BATCH_CODE_TEMPLATE', '{% if item %}{{ item.pk }}{% endif %}'
        )
        url = reverse('api-generate-batch-code')

        response = self.post(url)
        self.assertEqual(response.status_code, 201)
        self.assertIn('batch_code', response.data)
        self.assertEqual(len(response.data['batch_code']), 0)

        # With data
        response = self.post(url, {'item': 1})
        self.assertEqual(response.data['batch_code'], '1')

        # With full data
        response = self.post(url, {'item': 1, 'quantity': 2})
        self.assertEqual(response.data['batch_code'], '1')

        # A user without 'stock.view' cannot use this endpoint to read the batch template
        # rendering of a stock item they cannot otherwise access
        self.clearRoles()
        self.post(url, {'item': 1}, expected_code=403)

    def test_serial_generate_api(self):
        """Test helper API for serial management."""
        url = reverse('api-generate-serial-number')

        # Generate serial number
        response = self.post(url)
        self.assertIn('serial_number', response.data)

        # With full data
        response = self.post(url, {'part': 1, 'quantity': 1})
        self.assertEqual(response.data['serial_number'], '1')
        response = self.post(url, {'part': 1, 'quantity': 3})
        self.assertEqual(response.data['serial_number'], '1,2,3')

        # Wrong quantities
        response = self.post(url, {'part': 1, 'quantity': 'abc'}, expected_code=400)
        self.assertEqual(response.data['quantity'], ['A valid integer is required.'])

        response = self.post(url, {'part': 1, 'quantity': -2}, expected_code=400)
        self.assertEqual(
            response.data['quantity'], ['Quantity must be greater than zero']
        )

        # A user without 'part.view' cannot use this endpoint to read serial numbers
        # for a part they cannot otherwise access
        self.clearRoles()
        self.post(url, {'part': 1, 'quantity': 1}, expected_code=403)

    def test_child_items(self):
        """Test that the 'child_items' annotation works as expected."""
        # Create a trackable part
        my_part = Part.objects.create(
            name='Test Part', description='Test Part Description', trackable=True
        )

        # Create an initial stock item
        parent_item = StockItem.objects.create(
            part=my_part, quantity=10, location=StockLocation.objects.first()
        )

        # Serialize this stock item
        parent_item.serializeStock(
            5, [1, 2, 3, 4, 5], user=self.user, notes='Some notes'
        )

        parent_item.refresh_from_db()

        # Check that the parent item has 5 child items
        self.assertEqual(parent_item.get_children().count(), 5)
        self.assertEqual(my_part.stock_items.count(), 6)

        # Fetch stock list via API
        response = self.get(reverse('api-stock-list'), {'part': my_part.pk})

        self.assertEqual(len(response.data), 6)

        # Fetch stock detail
        response = self.get(reverse('api-stock-detail', kwargs={'pk': parent_item.pk}))

        self.assertEqual(response.data['child_items'], 5)

        for child in parent_item.get_children():
            response = self.get(reverse('api-stock-detail', kwargs={'pk': child.pk}))

            self.assertEqual(response.data['parent'], parent_item.pk)
            self.assertEqual(response.data['quantity'], 1)
            self.assertEqual(response.data['child_items'], 0)

    def test_project_code(self):
        """Test project_code field, optional details, filtering, searching, and ordering on StockItem API."""
        url = reverse('api-stock-list')

        # Check OPTIONS metadata for project_code
        response = self.options(url, expected_code=200)
        project_code_meta = response.data['actions']['POST']['project_code']
        self.assertFalse(project_code_meta['required'])
        self.assertFalse(project_code_meta['read_only'])
        self.assertEqual(project_code_meta['type'], 'related field')
        self.assertEqual(project_code_meta['label'], 'Project Code')
        self.assertEqual(project_code_meta['model'], 'projectcode')

        # Create test part and project codes
        test_part = Part.objects.create(
            name='Stock PC API Part',
            description='Part for StockItem project_code API test',
            trackable=True,
        )
        pc_a = ProjectCode.objects.create(code='STK-API-AAA', description='Project A')
        pc_b = ProjectCode.objects.create(code='STK-API-ZZZ', description='Project Z')

        # Create a StockItem with project_code
        response = self.post(
            url,
            data={'part': test_part.pk, 'quantity': 5, 'project_code': pc_a.pk},
            expected_code=201,
        )
        item_a = response.data[0]
        self.assertEqual(item_a['project_code'], pc_a.pk)
        self.assertEqual(item_a['project_code_label'], 'STK-API-AAA')
        self.assertEqual(item_a['project_code_detail']['pk'], pc_a.pk)
        self.assertEqual(item_a['project_code_detail']['code'], 'STK-API-AAA')

        # Create serialized StockItems with project_code
        response = self.post(
            url,
            data={
                'part': test_part.pk,
                'quantity': 2,
                'serial_numbers': 'PC-SN-1,PC-SN-2',
                'project_code': pc_b.pk,
            },
            expected_code=201,
        )
        self.assertEqual(len(response.data), 2)
        for item in response.data:
            self.assertEqual(item['project_code'], pc_b.pk)
            self.assertEqual(item['project_code_label'], 'STK-API-ZZZ')

        # Create a StockItem without project_code
        response = self.post(
            url, data={'part': test_part.pk, 'quantity': 3}, expected_code=201
        )
        item_none = response.data[0]
        self.assertIsNone(item_none['project_code'])
        self.assertIsNone(item_none['project_code_label'])
        self.assertIsNone(item_none['project_code_detail'])

        # Test project_code_detail query parameter toggle
        detail_url = reverse('api-stock-detail', kwargs={'pk': item_a['pk']})
        response = self.get(detail_url, {'project_code_detail': 'false'})
        self.assertIn('project_code', response.data)
        self.assertNotIn('project_code_detail', response.data)
        self.assertNotIn('project_code_label', response.data)

        response = self.get(detail_url, {'project_code_detail': 'true'})
        self.assertEqual(response.data['project_code_detail']['code'], 'STK-API-AAA')
        self.assertEqual(response.data['project_code_label'], 'STK-API-AAA')

        # Test filtering by project_code
        response = self.get(url, {'part': test_part.pk, 'project_code': pc_a.pk})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], item_a['pk'])

        response = self.get(url, {'part': test_part.pk, 'project_code': pc_b.pk})
        self.assertEqual(len(response.data), 2)

        # Test filtering by has_project_code
        response = self.get(url, {'part': test_part.pk, 'has_project_code': 'true'})
        self.assertEqual(len(response.data), 3)

        response = self.get(url, {'part': test_part.pk, 'has_project_code': 'false'})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], item_none['pk'])

        # Test searching by project_code__code
        response = self.get(url, {'part': test_part.pk, 'search': 'STK-API-AAA'})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], item_a['pk'])

        # Test ordering by project_code
        response = self.get(
            url,
            {
                'part': test_part.pk,
                'has_project_code': 'true',
                'ordering': 'project_code',
            },
        )
        codes_asc = [item['project_code_label'] for item in response.data]
        self.assertEqual(codes_asc, ['STK-API-AAA', 'STK-API-ZZZ', 'STK-API-ZZZ'])

        response = self.get(
            url,
            {
                'part': test_part.pk,
                'has_project_code': 'true',
                'ordering': '-project_code',
            },
        )
        codes_desc = [item['project_code_label'] for item in response.data]
        self.assertEqual(codes_desc, ['STK-API-ZZZ', 'STK-API-ZZZ', 'STK-API-AAA'])

        # Test updating and clearing project_code via PATCH
        response = self.patch(
            detail_url, data={'project_code': pc_b.pk}, expected_code=200
        )
        self.assertEqual(response.data['project_code'], pc_b.pk)
        self.assertEqual(response.data['project_code_label'], 'STK-API-ZZZ')

        response = self.patch(
            detail_url, data={'project_code': None}, expected_code=200
        )
        self.assertIsNone(response.data['project_code'])
        self.assertIsNone(response.data['project_code_label'])
        self.assertIsNone(response.data['project_code_detail'])

    def test_filter_and_order_by_parameter(self):
        """Test that stock items can be filtered and ordered by parameter value."""
        template = ParameterTemplate.objects.create(name='Length', units='mm')
        part = Part.objects.create(name='Parametric', description='Parametric stock')

        # Note: Sorting these values as text would give a different order
        values = ['10 cm', '9 mm', '2 cm', None]
        items = [StockItem.objects.create(part=part, quantity=1) for _ in values]
        long, short, medium, blank = [item.pk for item in items]

        for item, value in zip(items, values, strict=True):
            if value:
                Parameter.objects.create(
                    template=template, content_object=item, data=value
                )

        # A parameter for a different model type (with the same ID) must be ignored
        other = Part.objects.create(pk=blank, name='Other', description='Same ID')
        Parameter.objects.create(template=template, content_object=other, data='20 mm')

        key = f'parameter_{template.pk}'

        def get_items(**params):
            """Return the ID of each matching stock item."""
            response = self.get(self.list_url, {'part': part.pk, **params})
            return [item['pk'] for item in response.data]

        for params, expected in [
            ({key: '20'}, [medium]),
            ({key: '0.02 m'}, [medium]),
            ({f'{key}_gt': '1 cm'}, [long, medium]),
            ({f'{key}_lte': '20'}, [short, medium]),
            ({f'{key}_gt': '1 cm', f'{key}_lt': '5 cm'}, [medium]),
            ({f'{key}_ne': '20'}, [long, short, blank]),
            ({key: 'not a length'}, []),
        ]:
            with self.subTest(params=params):
                self.assertCountEqual(get_items(**params), expected)

        # Items without a value are always listed last
        self.assertEqual(get_items(ordering=key), [short, medium, long, blank])
        self.assertEqual(get_items(ordering=f'-{key}'), [long, medium, short, blank])


class CustomStockItemStatusTest(StockAPITestCase):
    """Tests for custom stock item statuses."""

    list_url = reverse('api-stock-list')

    def setUp(self):
        """Setup for all tests."""
        super().setUp()
        self.status = InvenTreeCustomUserStateModel.objects.create(
            key=11,
            name='OK - advanced',
            label='OK - adv.',
            color='secondary',
            logical_key=StockStatus.OK.value,
            model=ContentType.objects.get(model='stockitem'),
            reference_status='StockStatus',
        )
        self.status2 = InvenTreeCustomUserStateModel.objects.create(
            key=51,
            name='attention 2',
            label='attention 2',
            color='secondary',
            logical_key=StockStatus.ATTENTION.value,
            model=ContentType.objects.get(model='stockitem'),
            reference_status='StockStatus',
        )

    def test_custom_status(self):
        """Tests interaction with states."""
        part = Part.objects.filter(virtual=False).first()

        # Try creating a new stock item with an invalid status code
        response = self.post(
            reverse('api-stock-list'),
            {'part': part.pk, 'quantity': 10, 'status_custom_key': 'xyz'},
        )

        data = response.data[0]

        # An invalid status value has been set to the default value
        self.assertEqual(data['status'], StockStatus.OK.value)

        # Create a stock item with a non-default, built-in status value
        response = self.post(
            reverse('api-stock-list'),
            {
                'part': part.pk,
                'quantity': 10,
                'status_custom_key': StockStatus.QUARANTINED.value,
            },
        )

        data = response.data[0]

        self.assertEqual(data['status'], StockStatus.QUARANTINED.value)
        self.assertEqual(data['status_custom_key'], StockStatus.QUARANTINED.value)
        self.assertEqual(data['status_text'], 'Quarantined')

        # Create a stock item with a custom status value
        response = self.post(
            reverse('api-stock-list'),
            {'part': part.pk, 'quantity': 10, 'status_custom_key': self.status2.key},
        )

        data = response.data[0]

        self.assertEqual(data['status'], StockStatus.ATTENTION.value)
        self.assertEqual(data['status_custom_key'], self.status2.key)

        # Create a stock item with the custom status code via the API
        # Note: We test with a string value here
        response = self.post(
            self.list_url,
            {
                'name': 'Test Type 1',
                'description': 'Test desc 1',
                'quantity': 1,
                'part': 1,
                'status_custom_key': str(self.status.key),
            },
            expected_code=201,
        )
        self.assertEqual(response.data[0]['status'], self.status.logical_key)
        self.assertEqual(response.data[0]['status_custom_key'], self.status.key)
        pk = response.data[0]['pk']

        # Update the stock item with another custom status code via the API
        response = self.patch(
            reverse('api-stock-detail', kwargs={'pk': pk}),
            {'status_custom_key': self.status2.key},
            expected_code=200,
        )
        self.assertEqual(response.data['status'], self.status2.logical_key)
        self.assertEqual(response.data['status_custom_key'], self.status2.key)

        # Try with custom status code
        response = self.patch(
            reverse('api-stock-detail', kwargs={'pk': pk}),
            {'status': self.status.logical_key},
            expected_code=200,
        )
        self.assertEqual(response.data['status'], self.status.logical_key)
        self.assertEqual(response.data['status_custom_key'], self.status.logical_key)

        # Create a stock item with a normal status code via the API
        response = self.post(
            self.list_url,
            {
                'name': 'Test Type 1',
                'description': 'Test desc 1',
                'quantity': 1,
                'part': 1,
                'status_key': self.status.key,
            },
            expected_code=201,
        )
        self.assertEqual(response.data[0]['status'], self.status.logical_key)
        self.assertEqual(response.data[0]['status_custom_key'], self.status.logical_key)

        # Test case with wrong key
        response = self.patch(
            reverse('api-stock-detail', kwargs={'pk': pk}),
            {'status_custom_key': 23456789},
            expected_code=400,
        )
        self.assertIn('Invalid choice', str(response.data))

    def test_options(self):
        """Test the StockItem OPTIONS endpoint to contain custom StockStatuses."""
        response = self.options(self.list_url)

        self.assertEqual(response.status_code, 200)

        # Check that the response contains the custom StockStatuses
        actions = response.data['actions']['POST']
        self.assertIn('status_custom_key', actions)
        status_custom_key = actions['status_custom_key']
        self.assertEqual(len(status_custom_key['choices']), 10)
        status = status_custom_key['choices'][1]
        self.assertEqual(status['value'], self.status.key)
        self.assertEqual(status['display_name'], self.status.label)

    def test_custom_status_query_count(self):
        """Test that listing StockItems with custom statuses does not cause N+1 queries.

        Ensures that resolving 'status_text' for custom status values is O(1)
        in database queries, not O(N) relative to the number of results.
        """
        stock_content_type = ContentType.objects.get(model='stockitem')

        # 10 custom status values - different keys, labels, and logical_keys
        logical_keys = [
            StockStatus.OK.value,
            StockStatus.ATTENTION.value,
            StockStatus.DAMAGED.value,
            StockStatus.DESTROYED.value,
            StockStatus.REJECTED.value,
            StockStatus.LOST.value,
            StockStatus.QUARANTINED.value,
            StockStatus.RETURNED.value,
            StockStatus.OK.value,
            StockStatus.ATTENTION.value,
        ]

        custom_statuses = [
            InvenTreeCustomUserStateModel.objects.create(
                key=2000 + i,
                name=f'StockCustomStatus{i}',
                label=f'Stock Custom Status Label {i}',
                color='secondary',
                logical_key=logical_keys[i],
                model=stock_content_type,
                reference_status='StockStatus',
            )
            for i in range(10)
        ]

        part = Part.objects.filter(active=True, virtual=False).first()

        # Create 500 stock items, cycling through the 10 custom statuses
        StockItem.objects.bulk_create([
            StockItem(
                part=part,
                quantity=1,
                status=custom_statuses[i % 10].logical_key,
                status_custom_key=custom_statuses[i % 10].key,
            )
            for i in range(500)
        ])

        # Lookup: custom_key -> custom_status_object, for quick per-row assertions
        custom_lookup = {cs.key: cs for cs in custom_statuses}

        # Query count must stay below the fixed threshold regardless of limit.
        # An N+1 bug would push limit=100 or limit=500 well over the threshold.
        for limit in [50, 100, 500]:
            response = self.get(
                self.list_url,
                data={'limit': limit},
                expected_code=200,
                max_query_count=50,
            )

            for result in response.data['results']:
                cs = custom_lookup.get(result['status_custom_key'])

                if cs is None:
                    # Item from fixtures - no custom status assigned
                    continue

                self.assertEqual(result['status'], cs.logical_key)
                self.assertEqual(result['status_custom_key'], cs.key)
                self.assertEqual(result['status_text'], cs.label)


class StockItemTest(StockAPITestCase):
    """Series of API tests for the StockItem API."""

    list_url = reverse('api-stock-list')

    def setUp(self):
        """Setup for all tests."""
        super().setUp()
        # Create some stock locations
        top = StockLocation.objects.create(name='A', description='top')

        StockLocation.objects.create(name='B', description='location b', parent=top)
        StockLocation.objects.create(name='C', description='location c', parent=top)

        # Create a custom status
        self.inspect_custom_status = InvenTreeCustomUserStateModel.objects.create(
            key=150,
            name='INSPECT',
            label='Incoming goods inspection',
            color='warning',
            logical_key=50,
            model=ContentType.objects.get(model='stockitem'),
            reference_status='StockStatus',
        )

    def test_create_default_location(self):
        """Test the default location functionality, if a 'location' is not specified in the creation request."""
        # The part 'R_4K7_0603' (pk=4) has a default location specified

        # Create a new StockItem instance
        response = self.post(
            self.list_url, data={'part': 4, 'quantity': 10}, expected_code=201
        )

        self.assertEqual(response.data[0]['location'], 2)

        # Check that the item was associated with the correct user
        item = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertEqual(stock_events(item).count(), 1)
        tracking = stock_events(item).first()
        self.assertEqual(tracking.event_type, StockHistoryCode.CREATED)
        self.assertEqual(tracking.actor, self.user)

        # What if we explicitly set the location to a different value?

        response = self.post(
            self.list_url,
            data={'part': 4, 'quantity': 20, 'location': 1},
            expected_code=201,
        )
        self.assertEqual(response.data[0]['location'], 1)

        # And finally, what if we set the location explicitly to None?

        response = self.post(
            self.list_url,
            data={'part': 4, 'quantity': 20, 'location': ''},
            expected_code=201,
        )

        self.assertEqual(response.data[0]['location'], None)

    def test_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a StockItem via the API.

        StockItemSerializer declares its 'duplicate' options with copy_notes=True,
        so notes should be copied by default (i.e. without explicitly requesting it).
        """
        part = Part.objects.create(name='Duplicate Notes Part', description='x')

        original = StockItem.objects.create(part=part, quantity=10)

        Note.objects.create(
            model_type=ContentType.objects.get_for_model(StockItem),
            model_id=original.pk,
            title='Original Note',
            content='<p>Some stock item notes</p>',
        )

        response = self.post(
            self.list_url,
            data={
                'part': part.pk,
                'quantity': 5,
                'duplicate': {'original': original.pk},
            },
            expected_code=201,
        )

        new_item = StockItem.objects.get(pk=response.data[0]['pk'])
        assert new_item is not None
        self.assertEqual(new_item.notes.count(), 1)
        note = new_item.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some stock item notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            self.list_url,
            data={
                'part': part.pk,
                'quantity': 5,
                'duplicate': {'original': original.pk, 'copy_notes': False},
            },
            expected_code=201,
        )
        no_notes_item = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertEqual(no_notes_item.notes.count(), 0)

    def test_duplicate_copies_parameters(self):
        """Test that parameters are copied when duplicating a StockItem via the API."""
        part = Part.objects.create(
            name='Duplicate Parameters Part', description='x', trackable=True
        )
        original = StockItem.objects.create(part=part, quantity=10)
        content_type = ContentType.objects.get_for_model(StockItem)

        for name in ['Colour', 'Length']:
            Parameter.objects.create(
                template=ParameterTemplate.objects.create(name=name),
                model_type=content_type,
                model_id=original.pk,
                data=f'{name} value',
            )

        expected = {'Colour': 'Colour value', 'Length': 'Length value'}

        def duplicate(options=None, **kwargs):
            """Duplicate the original item, and return the parameters of each new item."""
            response = self.post(
                self.list_url,
                data={
                    'part': part.pk,
                    'quantity': 5,
                    'duplicate': {'original': original.pk, **(options or {})},
                    **kwargs,
                },
                expected_code=201,
            )

            return [
                StockItem.objects.get(pk=item['pk']).parameters_map()
                for item in response.data
            ]

        # Parameters are copied by default
        self.assertEqual(duplicate(), [expected])

        # Parameters are not copied if explicitly disabled
        self.assertEqual(duplicate({'copy_parameters': False}), [{}])

        # Parameters are copied to each new serialized item
        self.assertEqual(duplicate(quantity=3, serial_numbers='1,2,3'), [expected] * 3)

        # The original item is unchanged
        self.assertEqual(original.parameters_list.count(), 2)

    def test_duplicate_serialized_queries(self):
        """Duplicating into multiple serialized items copies data in bulk."""
        part = Part.objects.create(
            name='Bulk Part', description='x', trackable=True, testable=True
        )
        original = StockItem.objects.create(part=part, quantity=10)

        for idx in range(3):
            Parameter.objects.create(
                template=ParameterTemplate.objects.create(name=f'Template {idx}'),
                model_type=ContentType.objects.get_for_model(StockItem),
                model_id=original.pk,
                data=f'Value {idx}',
            )
            original.add_test_result(test_name=f'Test {idx}', value=f'Result {idx}')

        serial = 0

        def count_queries(quantity, copy):
            """Return the number of queries required to duplicate the original item."""
            nonlocal serial

            serials = ','.join(str(serial + n + 1) for n in range(quantity))
            serial += quantity

            with CaptureQueriesContext(connection) as context:
                response = self.post(
                    self.list_url,
                    {
                        'part': part.pk,
                        'quantity': quantity,
                        'serial_numbers': serials,
                        'duplicate': {
                            'original': original.pk,
                            'copy_parameters': copy,
                            'copy_tests': copy,
                        },
                    },
                    expected_code=201,
                )

            self.assertEqual(len(response.data), quantity)

            for data in response.data:
                item = StockItem.objects.get(pk=data['pk'])
                self.assertEqual(
                    item.parameters_map(), original.parameters_map() if copy else {}
                )
                self.assertCountEqual(
                    item.test_results.values_list('value', flat=True),
                    ['Result 0', 'Result 1', 'Result 2'] if copy else [],
                )

            # Ignore settings lookups, which are not cached during testing
            return len([
                query
                for query in context.captured_queries
                if 'common_inventreesetting' not in query['sql']
            ])

        # Warm up any cached lookups
        count_queries(1, True)

        # The number of queries must not scale with the number of new items.
        # Note: A few extra queries are allowed, as some databases (e.g. SQLite)
        # limit the size of a query, and split a bulk insert into multiple batches.
        # Any query performed for each new item would add (at least) 18 queries.
        for copy in [True, False]:
            with self.subTest(copy=copy):
                extra = count_queries(20, copy) - count_queries(2, copy)
                self.assertLess(extra, 5)

    def test_serialize_unique_parameters(self):
        """Test that a StockItem with 'unique' parameters cannot be serialized via the API."""
        part = Part.objects.create(name='Unique Part', description='x', trackable=True)
        item = StockItem.objects.create(part=part, quantity=3)

        Parameter.objects.create(
            template=ParameterTemplate.objects.create(
                name='Asset ID', unique=ParameterTemplate.UniqueOptions.GLOBAL
            ),
            model_type=ContentType.objects.get_for_model(StockItem),
            model_id=item.pk,
            data='A-1',
        )

        url = reverse('api-stock-item-serialize', kwargs={'pk': item.pk})

        # Serialize either part of the stock item, or the entire quantity
        for quantity, serials in [(2, '1,2'), (3, '1,2,3')]:
            data = {'quantity': quantity, 'serial_numbers': serials, 'destination': 1}

            response = self.post(url, data, expected_code=400)
            self.assertIn('Asset ID', str(response.data['skip_unique_parameters']))

            # The stock item (and the parameter) are unchanged
            item.refresh_from_db()
            self.assertEqual(item.quantity, 3)
            self.assertEqual(item.parameters_map(), {'Asset ID': 'A-1'})
            self.assertEqual(part.stock_items.count(), 1)

        # The unique parameters can be explicitly skipped
        self.post(url, {**data, 'skip_unique_parameters': True}, expected_code=201)

        serialized = part.stock_items.filter(serial__isnull=False)
        self.assertEqual(serialized.count(), 3)

        for new_item in serialized:
            self.assertEqual(new_item.parameters_map(), {})

    def test_split_unique_parameters(self):
        """Test API actions which split a StockItem with 'unique' parameters."""
        self.assignRole('stock.add')

        part = Part.objects.create(name='Unique Part', description='x', component=True)
        assembly = Part.objects.create(name='Assembly', description='x', assembly=True)
        BomItem.objects.create(part=assembly, sub_part=part, quantity=1)
        parent = StockItem.objects.create(part=assembly, quantity=1)
        customer = company.models.Company.objects.create(
            name='Customer', is_customer=True
        )
        location = StockLocation.objects.create(name='Destination')

        templates = [
            ParameterTemplate.objects.create(name='Colour'),
            ParameterTemplate.objects.create(
                name='Asset ID', unique=ParameterTemplate.UniqueOptions.GLOBAL
            ),
        ]

        def transfer(item, quantity, merge=False):
            return reverse('api-stock-transfer'), {
                'items': [{'pk': item.pk, 'quantity': quantity, 'merge': merge}],
                'location': location.pk,
            }

        def transfer_merge(item, quantity):
            # Provide an existing item to merge into
            StockItem.objects.create(part=part, quantity=1, location=location)
            return transfer(item, quantity, merge=True)

        def return_stock(item, quantity):
            StockItem.objects.filter(pk=item.pk).update(customer=customer)
            return reverse('api-stock-return'), {
                'items': [{'pk': item.pk, 'quantity': quantity}],
                'location': location.pk,
            }

        def install(item, quantity):
            url = reverse('api-stock-item-install', kwargs={'pk': parent.pk})
            return url, {'stock_item': item.pk, 'quantity': quantity}

        for idx, action in enumerate([transfer, transfer_merge, return_stock, install]):
            with self.subTest(action=action.__name__):
                item = StockItem.objects.create(part=part, quantity=10)
                values = {'Colour': 'Red', 'Asset ID': f'A-{idx}'}

                for template in templates:
                    Parameter.objects.create(
                        template=template,
                        model_type=ContentType.objects.get_for_model(StockItem),
                        model_id=item.pk,
                        data=values[template.name],
                    )

                # A partial quantity is blocked by default
                url, data = action(item, 4)
                count = StockItem.objects.count()

                response = self.post(url, data, expected_code=400)
                self.assertIn('Asset ID', str(response.data['skip_unique_parameters']))

                item.refresh_from_db()
                self.assertEqual(item.quantity, 10)
                self.assertEqual(StockItem.objects.count(), count)

                # The unique parameters can be skipped, and remain on the original item
                data['skip_unique_parameters'] = True
                self.post(url, data, expected_code=201)

                item.refresh_from_db()
                self.assertEqual(item.quantity, 6)
                self.assertEqual(item.parameters_map(), values)

                if action is not transfer_merge:
                    child = StockItem.objects.get(parent=item)
                    self.assertEqual(child.quantity, 4)
                    self.assertEqual(child.parameters_map(), {'Colour': 'Red'})

                # The entire quantity does not split the item, so is not blocked
                if action is not transfer_merge:
                    url, data = action(item, 6)
                    self.post(url, data, expected_code=201)

                    item.refresh_from_db()
                    self.assertEqual(item.quantity, 6)
                    self.assertEqual(item.parameters_map(), values)

    def test_stock_item_create(self):
        """Test creation of a StockItem via the API."""
        # POST with an empty part reference

        response = self.post(
            self.list_url,
            data={'quantity': 10, 'location': 1},
            max_query_count=2250,
            expected_code=400,
        )

        self.assertContains(
            response,
            'Valid part must be supplied',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

        # POST with an invalid part reference

        response = self.post(
            self.list_url,
            data={'quantity': 10, 'location': 1, 'part': 10000000},
            max_query_count=2250,
            expected_code=400,
        )

        self.assertContains(
            response,
            'Valid part must be supplied',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

        # POST without quantity
        response = self.post(
            self.list_url, {'part': 1, 'location': 1}, expected_code=400
        )

        self.assertIn('Quantity is required', str(response.data))

        # POST with quantity and part and location
        response = self.post(
            self.list_url,
            data={'part': 1, 'location': 1, 'quantity': 10},
            expected_code=201,
        )
        # creation_date must be populated on the newly created item
        item = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertIsNotNone(item.creation_date)

    def test_creation_date_is_readonly(self):
        """creation_date must not be modifiable via the API."""
        item = StockItem.objects.create(
            part=Part.objects.get(pk=1),
            location=StockLocation.objects.get(pk=1),
            quantity=1,
        )
        original_date = item.creation_date
        self.assertIsNotNone(original_date)

        url = reverse('api-stock-detail', kwargs={'pk': item.pk})
        self.patch(
            url, data={'creation_date': '2000-01-01T00:00:00Z'}, expected_code=200
        )
        # Field is read-only; the DB value must be unchanged
        item.refresh_from_db()
        self.assertEqual(item.creation_date, original_date)

    def test_creation_date_set_on_serialize(self):
        """creation_date must be set on items produced by the serialize endpoint."""
        # Stock item 100: part 25 (trackable), quantity 10, location 7
        item = StockItem.objects.get(pk=100)
        url = reverse('api-stock-item-serialize', kwargs={'pk': item.pk})

        self.post(
            url,
            data={
                'quantity': 3,
                'serial_numbers': '901,902,903',
                'destination': item.location.pk,
            },
            expected_code=201,
        )
        new_items = StockItem.objects.filter(
            part=item.part, serial__in=['901', '902', '903']
        )
        self.assertEqual(new_items.count(), 3)
        for new_item in new_items:
            self.assertIsNotNone(new_item.creation_date)

    def test_serialize_allocated(self):
        """Serialization must not take stock which is allocated."""
        # Stock item 100: part 25 (trackable), quantity 10
        item = StockItem.objects.get(pk=100)
        self.allocate_to_sales_order(item, 4)

        url = reverse('api-stock-item-serialize', kwargs={'pk': item.pk})

        response = self.post(
            url,
            {'quantity': 7, 'serial_numbers': '911-917', 'destination': 1},
            expected_code=400,
        )
        self.assertIn(
            'must not exceed the unallocated quantity (6)',
            str(response.data['quantity']),
        )

        self.post(
            url,
            {'quantity': 6, 'serial_numbers': '911-916', 'destination': 1},
            expected_code=201,
        )

        item.refresh_from_db()
        self.assertEqual(item.quantity, 4)
        self.assertEqual(item.allocation_count(), 4)

    def test_bulk_serialize_benchmark(self):
        """Benchmark: measure the number of DB queries required to serialize 100 stock items at once."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        part = Part.objects.create(
            name='Bulk serialize benchmark part',
            description='Created for the stock serialize query-count benchmark',
            trackable=True,
        )

        location = StockLocation.objects.create(
            name='Bulk serialize benchmark location'
        )

        item = StockItem.objects.create(part=part, location=location, quantity=100)

        url = reverse('api-stock-item-serialize', kwargs={'pk': item.pk})

        data = {'quantity': 100, 'serial_numbers': '1-100', 'destination': location.pk}

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url, data, max_query_count=150, benchmark=True, format='json'
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data), 100)

    def test_stock_item_create_with_supplier_part(self):
        """Test creation of a StockItem via the API, including SupplierPart data."""
        # POST with non-existent supplier part
        response = self.post(
            self.list_url,
            data={'part': 1, 'location': 1, 'quantity': 4, 'supplier_part': 1000991},
            expected_code=400,
        )

        self.assertIn('The given supplier part does not exist', str(response.data))

        # POST with valid supplier part, no pack size defined
        # Get current count of number of parts
        part_4 = part.models.Part.objects.get(pk=4)
        current_count = part_4.available_stock
        response = self.post(
            self.list_url,
            data={
                'part': 4,
                'location': 1,
                'quantity': 3,
                'supplier_part': 5,
                'purchase_price': 123.45,
                'purchase_price_currency': 'USD',
            },
            expected_code=201,
        )

        # Reload part, count stock again
        part_4 = part.models.Part.objects.get(pk=4)
        self.assertEqual(part_4.available_stock, current_count + 3)
        stock_4 = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertEqual(stock_4.purchase_price, Money('123.450000', 'USD'))

        # POST with valid supplier part, no pack size defined
        # Send use_pack_size along, make sure this doesn't break stuff
        # Get current count of number of parts
        part_4 = part.models.Part.objects.get(pk=4)
        current_count = part_4.available_stock
        response = self.post(
            self.list_url,
            data={
                'part': 4,
                'location': 1,
                'quantity': 12,
                'supplier_part': 5,
                'use_pack_size': True,
                'purchase_price': 123.45,
                'purchase_price_currency': 'USD',
            },
            expected_code=201,
        )
        # Reload part, count stock again
        part_4 = part.models.Part.objects.get(pk=4)
        self.assertEqual(part_4.available_stock, current_count + 12)
        stock_4 = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertEqual(stock_4.purchase_price, Money('123.450000', 'USD'))

        # POST with valid supplier part, WITH pack size defined - but ignore
        # Supplier part 6 is a 100-pack, otherwise same as SP 5
        current_count = part_4.available_stock
        response = self.post(
            self.list_url,
            data={
                'part': 4,
                'location': 1,
                'quantity': 3,
                'supplier_part': 6,
                'use_pack_size': False,
                'purchase_price': 123.45,
                'purchase_price_currency': 'USD',
            },
            expected_code=201,
        )
        # Reload part, count stock again
        part_4 = part.models.Part.objects.get(pk=4)
        self.assertEqual(part_4.available_stock, current_count + 3)
        stock_4 = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertEqual(stock_4.purchase_price, Money('123.450000', 'USD'))

        # POST with valid supplier part, WITH pack size defined and used
        # Supplier part 6 is a 100-pack, otherwise same as SP 5
        current_count = part_4.available_stock
        response = self.post(
            self.list_url,
            data={
                'part': 4,
                'location': 1,
                'quantity': 3,
                'supplier_part': 6,
                'use_pack_size': True,
                'purchase_price': 123.45,
                'purchase_price_currency': 'USD',
            },
            expected_code=201,
        )
        # Reload part, count stock again
        part_4 = part.models.Part.objects.get(pk=4)
        self.assertEqual(part_4.available_stock, current_count + 3 * 100)
        stock_4 = StockItem.objects.get(pk=response.data[0]['pk'])
        self.assertEqual(stock_4.purchase_price, Money('1.234500', 'USD'))

    def test_creation_with_serials(self):
        """Test that serialized stock items can be created via the API."""
        trackable_part = part.models.Part.objects.create(
            name='My part',
            description='A trackable part',
            trackable=True,
            default_location=StockLocation.objects.get(pk=1),
        )

        self.assertEqual(trackable_part.stock_entries().count(), 0)
        self.assertEqual(trackable_part.get_stock_count(), 0)

        # This should fail, incorrect serial number count
        self.post(
            self.list_url,
            data={'part': trackable_part.pk, 'quantity': 10, 'serial_numbers': '1-20'},
            expected_code=400,
        )

        response = self.post(
            self.list_url,
            data={'part': trackable_part.pk, 'quantity': 10, 'serial_numbers': '1-10'},
            expected_code=201,
        )

        data = response.data
        self.assertEqual(len(data), 10)
        serials = [item['serial'] for item in data]

        # Check that each serial number was created
        for i in range(1, 11):
            self.assertIn(str(i), serials)

            # Check the unique stock item has been created
        for item in data:
            item = StockItem.objects.get(pk=item['pk'])

            # Item location should have been set automatically
            self.assertIsNotNone(item.location)
            self.assertIn(item.serial, serials)
            self.assertIsNotNone(item.creation_date)

        # There now should be 10 unique stock entries for this part
        self.assertEqual(trackable_part.stock_entries().count(), 10)
        self.assertEqual(trackable_part.get_stock_count(), 10)

        # This should fail - wrong serial
        response = self.post(
            self.list_url,
            data={'part': trackable_part.pk, 'quantity': 1, 'serial_numbers': '1'},
            expected_code=400,
        )
        self.assertIn(
            'The following serial numbers already exist or are invalid : 1',
            str(response.data),
        )
        self.assertEqual(trackable_part.get_stock_count(), 10)

    def test_protected_fields(self):
        """Fields managed by stock operations cannot be changed via a direct update."""
        location = StockLocation.objects.first()
        item = StockItem.objects.create(
            part=Part.objects.filter(virtual=False, trackable=False).first(),
            quantity=10,
            location=location,
        )

        url = reverse('api-stock-detail', kwargs={'pk': item.pk})

        other_part = Part.objects.filter(virtual=False).exclude(pk=item.part.pk).first()
        other_location = StockLocation.objects.exclude(pk=location.pk).first()
        other_item = StockItem.objects.exclude(pk=item.pk).first()
        customer = company.models.Company.objects.filter(is_customer=True).first()
        supplier = company.models.Company.objects.filter(is_supplier=True).first()
        assembly = Part.objects.filter(assembly=True).first()

        sales_order = order.models.SalesOrder.objects.create(
            reference='SO-9901', customer=customer
        )
        purchase_order = order.models.PurchaseOrder.objects.create(
            reference='PO-9901', supplier=supplier
        )
        build_order = build.models.Build.objects.create(
            reference='BO-9901', part=assembly, quantity=1, title='Test build'
        )

        new_values = {
            'part': other_part.pk,
            'quantity': 5,
            'location': other_location.pk,
            'belongs_to': other_item.pk,
            'customer': customer.pk,
            'sales_order': sales_order.pk,
            'purchase_order': purchase_order.pk,
            'consumed_by': build_order.pk,
        }

        for field, value in new_values.items():
            response = self.patch(url, {field: value}, expected_code=400)
            self.assertIn(field, response.data)

        # Changing several protected fields at once reports each of them
        response = self.patch(
            url, {'location': other_location.pk, 'quantity': 3}, expected_code=400
        )
        self.assertIn('location', response.data)
        self.assertIn('quantity', response.data)

        # Nothing was changed
        item.refresh_from_db()
        self.assertEqual(item.part, Part.objects.get(pk=item.part.pk))
        self.assertEqual(item.quantity, 10)
        self.assertEqual(item.location, location)
        self.assertIsNone(item.belongs_to)
        self.assertIsNone(item.customer)
        self.assertIsNone(item.sales_order)
        self.assertIsNone(item.purchase_order)
        self.assertIsNone(item.consumed_by)

        # Sending the existing values back is allowed (e.g. a full object update)
        self.patch(
            url,
            {
                'part': item.part.pk,
                'quantity': '10.00000',
                'location': location.pk,
                'belongs_to': None,
                'customer': None,
                'batch': 'B-123',
            },
            expected_code=200,
        )

        item.refresh_from_db()
        self.assertEqual(item.batch, 'B-123')

        # Protected fields can still be set when a stock item is created
        response = self.post(
            self.list_url,
            {'part': item.part.pk, 'quantity': 3, 'location': other_location.pk},
            expected_code=201,
        )
        self.assertEqual(response.data[0]['location'], other_location.pk)

        # ... and changed via the dedicated stock operations
        self.post(
            reverse('api-stock-transfer'),
            {'items': [{'pk': item.pk, 'quantity': 10}], 'location': other_location.pk},
            expected_code=201,
        )
        item.refresh_from_db()
        self.assertEqual(item.location, other_location)

    def test_edit_serial(self):
        """Test that we can edit serial numbers via the API."""
        item = StockItem.objects.create(
            part=Part.objects.filter(trackable=True).first(),
            quantity=1,
            location=StockLocation.objects.first(),
        )

        set_global_setting('STOCK_ALLOW_EDIT_SERIAL', False)

        url = reverse('api-stock-detail', kwargs={'pk': item.pk})

        # Edit the serial number
        # This should succeed, as the initial serial number is blank
        response = self.patch(url, {'serial': '54321'}, expected_code=200)
        self.assertEqual(response.data['serial'], '54321')

        # Edit it again - this time, should fail as the serial number is already set
        response = self.patch(url, {'serial': '98765'}, expected_code=400)
        self.assertIn('Editing of serial numbers is not allowed', str(response.data))

        # Ensure that changing a different field does not cause an error
        response = self.patch(url, {'batch': 'abcde'}, expected_code=200)
        self.assertEqual(response.data['batch'], 'abcde')

        # Adjust the setting to allow serial editing
        set_global_setting('STOCK_ALLOW_EDIT_SERIAL', True)
        response = self.patch(url, {'serial': '98765'}, expected_code=200)
        self.assertEqual(response.data['serial'], '98765')

    def test_default_expiry(self):
        """Test that the "default_expiry" functionality works via the API.

        - If an expiry_date is specified, use that
        - Otherwise, check if the referenced part has a default_expiry defined
            - If so, use that!
            - Otherwise, no expiry

        - The default expiry is only applied if STOCK_ENABLE_EXPIRY is enabled

        Notes:
            - Part <25> has a default_expiry of 10 days
        """
        # With the expiry feature disabled, the default expiry is not applied
        set_global_setting('STOCK_ENABLE_EXPIRY', False)

        response = self.post(
            self.list_url, {'part': 25, 'quantity': 10}, expected_code=201
        )
        self.assertIsNone(response.data[0]['expiry_date'])

        set_global_setting('STOCK_ENABLE_EXPIRY', True)

        # First test - create a new StockItem without an expiry date
        data = {'part': 4, 'quantity': 10}

        response = self.post(self.list_url, data, expected_code=201)

        self.assertIsNone(response.data[0]['expiry_date'])

        # Second test - create a new StockItem with an explicit expiry date
        data['expiry_date'] = '2022-12-12'

        response = self.post(self.list_url, data, expected_code=201)

        self.assertIsNotNone(response.data[0]['expiry_date'])
        self.assertEqual(response.data[0]['expiry_date'], '2022-12-12')

        # Third test - create a new StockItem for a Part which has a default expiry time
        data = {'part': 25, 'quantity': 10}

        response = self.post(self.list_url, data, expected_code=201)

        # Expected expiry date is 10 days in the future
        expiry = datetime.now().date() + timedelta(10)

        self.assertEqual(response.data[0]['expiry_date'], expiry.isoformat())

        # Test result when sending a blank value
        data['expiry_date'] = None

        response = self.post(self.list_url, data, expected_code=201)
        self.assertEqual(response.data[0]['expiry_date'], expiry.isoformat())

    def test_purchase_price(self):
        """Test that we can correctly read and adjust purchase price information via the API."""
        url = reverse('api-stock-detail', kwargs={'pk': 1})

        data = self.get(url, expected_code=200).data

        # Check fixture values
        self.assertAlmostEqual(data['purchase_price'], 123, 3)
        self.assertEqual(data['purchase_price_currency'], 'AUD')

        # Update just the amount
        data = self.patch(url, {'purchase_price': 456}, expected_code=200).data

        self.assertAlmostEqual(data['purchase_price'], 456, 3)
        self.assertEqual(data['purchase_price_currency'], 'AUD')

        # Update the currency
        data = self.patch(
            url, {'purchase_price_currency': 'NZD'}, expected_code=200
        ).data

        self.assertEqual(data['purchase_price_currency'], 'NZD')

        # Clear the price field
        data = self.patch(url, {'purchase_price': None}, expected_code=200).data

        self.assertEqual(data['purchase_price'], None)

        # Invalid currency code
        data = self.patch(url, {'purchase_price_currency': 'xyz'}, expected_code=400)

        data = self.get(url).data
        self.assertEqual(data['purchase_price_currency'], 'NZD')

    def test_build_fields_read_only(self):
        """The 'is_building' and 'build' fields cannot be changed via the generic stock item API.

        Build outputs must be completed (or scrapped) via the build order endpoints,
        otherwise the build order 'completed' count, stock allocations and
        tracking history are bypassed.
        """
        assembly = Part.objects.filter(assembly=True).first()
        self.assertIsNotNone(assembly)

        bo = build.models.Build.objects.create(
            part=assembly, reference=build.models.Build.generate_reference(), quantity=5
        )

        output = bo.create_build_output(5).first()
        self.assertTrue(output.is_building)

        url = reverse('api-stock-detail', kwargs={'pk': output.pk})

        # Attempting to mark the output as complete is silently ignored
        data = self.patch(url, {'is_building': False}, expected_code=200).data
        self.assertTrue(data['is_building'])

        output.refresh_from_db()
        self.assertTrue(output.is_building)

        bo.refresh_from_db()
        self.assertEqual(bo.completed, 0)

        # The source build cannot be changed or removed
        other_bo = build.models.Build.objects.create(
            part=assembly, reference=build.models.Build.generate_reference(), quantity=5
        )

        for value in [other_bo.pk, None]:
            data = self.patch(url, {'build': value}, expected_code=200).data
            self.assertEqual(data['build'], bo.pk)

        output.refresh_from_db()
        self.assertEqual(output.build, bo)

        # Nor can a new stock item be created as "in production" or against a build
        response = self.post(
            reverse('api-stock-list'),
            {
                'part': assembly.pk,
                'quantity': 3,
                'location': 1,
                'is_building': True,
                'build': bo.pk,
            },
            expected_code=201,
        )

        for item in response.data:
            item = StockItem.objects.get(pk=item['pk'])
            self.assertFalse(item.is_building)
            self.assertIsNone(item.build)

        # And an existing stock item cannot be assigned to a build
        item_url = reverse('api-stock-detail', kwargs={'pk': 1})
        data = self.patch(item_url, {'build': bo.pk}, expected_code=200).data
        self.assertIsNone(data['build'])

    def test_output_options(self):
        """Test the output options for StockItemt detail."""
        self.assignRole('build.view')
        self.run_output_test(
            reverse('api-stock-detail', kwargs={'pk': 1}),
            [
                'part_detail',
                ('path_detail', 'location_path'),
                'supplier_part_detail',
                'location_detail',
                'tests',
                'consumed_by_detail',
            ],
        )

    def test_part_detail_permissions(self):
        """Test that the part_detail output option is only available to users with permission."""
        url = reverse('api-stock-detail', kwargs={'pk': 1})

        # User has permission to view parts
        response = self.get(url, {'part_detail': True}, expected_code=200)

        self.assertIn('pk', response.data)
        self.assertIn('part', response.data)
        self.assertIn('part_detail', response.data)

        # Remove 'part view' permission from user
        self.clearRoles()
        response = self.get(url, {'part_detail': True}, expected_code=403)

        self.assignRole('stock.view')

        response = self.get(url, {'part_detail': True}, expected_code=200)
        self.assertIn('pk', response.data)
        self.assertIn('part', response.data)
        self.assertNotIn('part_detail', response.data)

    def test_serial_numbers_permissions(self):
        """Nested 'next' / 'previous' stock items must respect part and pricing roles.

        These are declared directly as nested serializer fields,
        and so do not receive the request at construction time.
        """
        trackable = Part.objects.create(
            name='Serial permission part', description='Hidden', trackable=True
        )

        items = [
            StockItem.objects.create(part=trackable, quantity=1, serial=str(sn))
            for sn in range(1, 4)
        ]

        url = reverse('api-stock-item-serial-numbers', kwargs={'pk': items[1].pk})

        def check(part_detail: bool, pricing: bool):
            data = self.get(url, expected_code=200).data

            self.assertEqual(data['previous']['pk'], items[0].pk)
            self.assertEqual(data['next']['pk'], items[2].pk)

            for key in ['previous', 'next']:
                item = data[key]
                self.assertEqual(item['part'], trackable.pk)
                self.assertEqual('part_detail' in item, part_detail)

                if part_detail:
                    self.assertEqual(item['part_detail']['pk'], trackable.pk)
                    self.assertEqual('pricing_min' in item['part_detail'], pricing)
                    self.assertEqual('pricing_max' in item['part_detail'], pricing)

        # Stock view only: no part data at all
        self.clearRoles()
        self.assignRole('stock.view')
        check(part_detail=False, pricing=False)

        # Part view, but no pricing view: part data without pricing
        self.assignRole('part.view')
        check(part_detail=True, pricing=False)

        # Pricing view: full part data
        self.assignRole('pricing.view')
        check(part_detail=True, pricing=True)

    def test_note_max_length(self):
        """Test that overly long transaction notes are rejected with a validation error."""
        max_length = StockItem.TRACKING_NOTES_MAX_LENGTH
        note = 'x' * (max_length + 1)

        for url, data in [
            (reverse('api-stock-item-install', kwargs={'pk': 1}), {'stock_item': 2}),
            (reverse('api-stock-item-uninstall', kwargs={'pk': 1}), {'location': 1}),
            (
                reverse('api-stock-change-status'),
                {'items': [1], 'status': StockStatus.DAMAGED.value},
            ),
        ]:
            response = self.post(url, {**data, 'note': note}, expected_code=400)
            self.assertIn(
                f'Ensure this field has no more than {max_length} characters',
                str(response.data['note']),
            )

    def test_install(self):
        """Test that stock item can be installed into another item, via the API."""
        # Select the "parent" stock item
        parent_part = part.models.Part.objects.get(pk=100)

        item = StockItem.objects.create(
            part=parent_part, serial='12345688-1230', quantity=1
        )

        sub_part = part.models.Part.objects.get(pk=50)
        sub_item = StockItem.objects.create(part=sub_part, serial='xyz-123', quantity=1)

        n_entries = stock_events(sub_item).count()

        self.assertIsNone(sub_item.belongs_to)

        url = reverse('api-stock-item-install', kwargs={'pk': item.pk})

        # Try to install an item that is *not* in the BOM for this part!
        response = self.post(
            url,
            {
                'stock_item': 520,
                'note': 'This should fail, as Item #522 is not in the BOM',
            },
            expected_code=400,
        )

        self.assertIn(
            'Selected part is not in the Bill of Materials', str(response.data)
        )

        # Now, try to install an item which *is* in the BOM for the parent part
        response = self.post(
            url,
            {'stock_item': sub_item.pk, 'note': 'This time, it should be good!'},
            expected_code=201,
        )

        sub_item.refresh_from_db()

        self.assertEqual(sub_item.belongs_to, item)

        self.assertEqual(n_entries + 1, stock_events(sub_item).count())
        self.assertEqual(
            stock_events(sub_item).last().event_type,
            StockHistoryCode.INSTALLED_INTO_ASSEMBLY,
        )

        # Try to install again - this time, should fail because the StockItem is not available!
        response = self.post(
            url,
            {'stock_item': sub_item.pk, 'note': 'Expectation: failure!'},
            expected_code=400,
        )

        self.assertIn('Stock item is unavailable', str(response.data))

        # Now, try to uninstall via the API

        url = reverse('api-stock-item-uninstall', kwargs={'pk': sub_item.pk})

        # An uninstalled item cannot be moved into a structural location
        structural = StockLocation.objects.create(
            name='Structural location', structural=True
        )

        response = self.post(url, {'location': structural.pk}, expected_code=400)

        self.assertIn(
            'Structural locations cannot be assigned stock items', str(response.data)
        )

        sub_item.refresh_from_db()
        self.assertEqual(sub_item.belongs_to, item)

        self.post(url, {'location': 1}, expected_code=201)

        sub_item.refresh_from_db()

        self.assertIsNone(sub_item.belongs_to)
        self.assertEqual(sub_item.location.pk, 1)

    def test_install_allocated(self):
        """Installation must not take stock which is allocated."""
        parent = StockItem.objects.create(
            part=part.models.Part.objects.get(pk=100), serial='ALLOC-1', quantity=1
        )
        sub_part = part.models.Part.objects.get(pk=50)

        url = reverse('api-stock-item-install', kwargs={'pk': parent.pk})

        # Partially allocated item: install up to the unallocated quantity
        sub_item = StockItem.objects.create(part=sub_part, quantity=10, location_id=1)
        self.allocate_to_sales_order(sub_item, 4)

        response = self.post(
            url, {'stock_item': sub_item.pk, 'quantity': 7}, expected_code=400
        )
        self.assertIn(
            'must not exceed the unallocated quantity (6)',
            str(response.data['quantity']),
        )

        self.post(url, {'stock_item': sub_item.pk, 'quantity': 6}, expected_code=201)

        sub_item.refresh_from_db()
        self.assertEqual(sub_item.quantity, 4)
        self.assertIsNone(sub_item.belongs_to)

        # Fully allocated (serialized) item cannot be installed
        serialized = StockItem.objects.create(
            part=sub_part, serial='ALLOC-2', quantity=1, location_id=1
        )
        self.allocate_to_sales_order(serialized, 1)

        response = self.post(url, {'stock_item': serialized.pk}, expected_code=400)
        self.assertIn('unallocated quantity (0)', str(response.data['quantity']))

    def test_return_from_customer(self):
        """Test that we can return a StockItem from a customer, via the API."""
        # Assign item to customer
        item = StockItem.objects.get(pk=521)
        customer = company.models.Company.objects.get(pk=4)

        item.customer = customer
        item.save()

        n_entries = stock_events(item).count()

        url = reverse('api-stock-return')

        # Empty POST will fail
        response = self.post(url, {}, expected_code=400)

        self.assertIn('This field is required', str(response.data['items']))
        self.assertIn('This field is required', str(response.data['location']))

        # Test condition where provided quantity is zero
        response = self.post(
            url,
            {'items': [{'pk': item.pk, 'quantity': 0}], 'location': '1'},
            expected_code=400,
        )

        self.assertIn(
            'Quantity must be greater than zero',
            str(response.data['items'][0]['quantity']),
        )

        response = self.post(
            url,
            {
                'items': [{'pk': item.pk, 'quantity': item.quantity}],
                'location': '1',
                'notes': 'Returned from this customer for testing',
            },
            expected_code=201,
        )

        item.refresh_from_db()

        # A new stock tracking event should have been recorded
        self.assertEqual(n_entries + 1, stock_events(item).count())

        entry = stock_events(item).last()
        self.assertEqual(entry.event_type, StockHistoryCode.RETURNED_TO_STOCK)
        self.assertEqual(entry.notes, 'Returned from this customer for testing')

        # The item is now in stock
        self.assertIsNone(item.customer)

    def test_convert_to_variant(self):
        """Test that we can convert a StockItem to a variant part via the API."""
        category = part.models.PartCategory.objects.get(pk=3)

        # First, construct a set of template / variant parts
        master_part = part.models.Part.objects.create(
            name='Master',
            description='Master part which has variants',
            category=category,
            is_template=True,
        )

        variants = []

        # Construct a set of variant parts
        for color in ['Red', 'Green', 'Blue', 'Yellow', 'Pink', 'Black']:
            variants.append(
                part.models.Part.objects.create(
                    name=f'{color} Variant',
                    description='Variant part with a specific color',
                    variant_of=master_part,
                    category=category,
                )
            )

        stock_item = StockItem.objects.create(part=master_part, quantity=1000)

        url = reverse('api-stock-item-convert', kwargs={'pk': stock_item.pk})

        # Attempt to convert to a part which does not exist
        response = self.post(url, {'part': 999999}, expected_code=400)

        self.assertIn('object does not exist', str(response.data['part']))

        # Attempt to convert to a part which is not a valid option
        response = self.post(url, {'part': 1}, expected_code=400)

        self.assertIn('Selected part is not a valid option', str(response.data['part']))

        for variant in variants:
            response = self.post(url, {'part': variant.pk}, expected_code=201)

            stock_item.refresh_from_db()
            self.assertEqual(stock_item.part, variant)

    def status_change(self, item):
        """Return the most recent audit entry for the provided stock item."""
        from audit.models import AuditLogEntry

        return (
            AuditLogEntry.objects
            .get_for_object(item)
            .filter(action=AuditLogEntry.Action.UPDATE)
            .order_by('pk')
            .last()
        )

    def test_set_status(self):
        """Test API endpoint for setting StockItem status."""
        url = reverse('api-stock-change-status')

        prt = Part.objects.first()

        # Number of items to create
        N_ITEMS = 10

        # Create a bunch of items
        items = [
            StockItem.objects.create(part=prt, quantity=10) for _ in range(N_ITEMS)
        ]

        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.status, StockStatus.OK.value)
            self.assertIsNone(self.status_change(item))

        data = {
            'items': [item.pk for item in items],
            'status': StockStatus.DAMAGED.value,
            'note': 'Damaged in transit',
        }

        self.post(url, data, expected_code=201)

        # Check that the item has been updated correctly
        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.status, StockStatus.DAMAGED.value)

            # The status change is recorded as a regular update
            entry = self.status_change(item)
            self.assertIsNone(entry.event_type)
            self.assertEqual(entry.actor, self.user)
            self.assertEqual(entry.notes, 'Damaged in transit')
            self.assertEqual(
                entry.changes_dict['status'],
                [StockStatus.OK.value, StockStatus.DAMAGED.value],
            )

        # Same test, but with one item unchanged
        items[0].set_status(StockStatus.ATTENTION.value)
        items[0].save()

        unchanged = self.status_change(items[0])

        data['status'] = StockStatus.ATTENTION.value

        self.post(url, data, expected_code=201)

        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.status, StockStatus.ATTENTION.value)

        # No entry is recorded for the unchanged item
        self.assertEqual(self.status_change(items[0]).pk, unchanged.pk)

        for item in items[1:]:
            self.assertEqual(
                self.status_change(item).changes_dict['status'],
                [StockStatus.DAMAGED.value, StockStatus.ATTENTION.value],
            )

    def test_set_custom_status(self):
        """Test API endpoint for setting StockItem custom status."""
        url = reverse('api-stock-change-status')

        prt = Part.objects.first()

        # Number of items to create
        N_ITEMS = 10

        # Create a bunch of items
        items = [
            StockItem.objects.create(part=prt, quantity=10) for _ in range(N_ITEMS)
        ]

        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.status, StockStatus.OK.value)

        # Test tracking with custom status
        # *from* standard *to* custom
        data = {
            'items': [item.pk for item in items],
            'status': self.inspect_custom_status.key,
        }

        self.post(url, data, expected_code=201)

        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.status, self.inspect_custom_status.logical_key)
            self.assertEqual(item.get_custom_status(), self.inspect_custom_status.key)

            changes = self.status_change(item).changes_dict

            self.assertEqual(
                changes['status'],
                [StockStatus.OK.value, self.inspect_custom_status.logical_key],
            )
            self.assertEqual(
                changes['status_custom_key'], [None, self.inspect_custom_status.key]
            )

        # reverse case
        # *from* custom *to* standard
        data['status'] = StockStatus.OK.value
        self.post(url, data, expected_code=201)

        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.status, StockStatus.OK.value)
            self.assertIsNone(item.get_custom_status())

            changes = self.status_change(item).changes_dict

            self.assertEqual(
                changes['status'],
                [self.inspect_custom_status.logical_key, StockStatus.OK.value],
            )
            self.assertEqual(
                changes['status_custom_key'], [self.inspect_custom_status.key, None]
            )

    def test_bulk_batch_change(self):
        """Test that we can bulk-change batch code for a set of stock items."""
        url = reverse('api-stock-list')

        # Find the first 10 stock items
        items = StockItem.objects.all()[:10]
        self.assertEqual(len(items), 10)

        response = self.patch(
            url,
            data={'items': [item.pk for item in items], 'batch': 'NEW-BATCH-CODE'},
            max_query_count=300,
        )

        data = response.data

        self.assertEqual(data['success'], 'Updated multiple items')
        self.assertEqual(len(data['items']), 10)

        for item in data['items']:
            self.assertEqual(item['batch'], 'NEW-BATCH-CODE')

        # Check database items also
        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.batch, 'NEW-BATCH-CODE')

    def test_status_codes_endpoint(self):
        """The 'stock/status/' endpoint must resolve to the status-codes view.

        Regression test: ensures the literal 'status/' path is not shadowed by the
        'stock/<pk>/' detail route it sits alongside in the same urlconf.
        """
        response = self.get(reverse('api-stock-status-codes'), expected_code=200)

        self.assertIn('status_class', response.data)
        self.assertIn('values', response.data)
        self.assertIn('OK', response.data['values'])
        self.assertEqual(response.data['values']['OK']['key'], StockStatus.OK.value)


class StockItemRequireSerialTest(StockAPITestCase):
    """Tests for the 'require_serial' option of the Part model."""

    list_url = reverse('api-stock-list')

    ERROR_MSG = 'Serial number is required for this part'

    def setUp(self):
        """Create a trackable part, with an existing (unserialized) stock item."""
        super().setUp()

        self.location = StockLocation.objects.get(pk=1)

        self.part = Part.objects.create(
            name='Tracked part', description='A trackable part', trackable=True
        )

        # This item is created *before* the option is enabled
        self.item = StockItem.objects.create(
            part=self.part, quantity=10, location=self.location
        )

        self.item_url = reverse('api-stock-detail', kwargs={'pk': self.item.pk})

    def require_serial(self, **kwargs):
        """Enable the 'require_serial' option for the part."""
        Part.objects.filter(pk=self.part.pk).update(require_serial=True, **kwargs)
        self.part.refresh_from_db()

    def create_stock(self, expected_code, **kwargs):
        """Create stock for the part, via the API."""
        return self.post(
            self.list_url,
            {'part': self.part.pk, 'quantity': 3, 'location': 1, **kwargs},
            expected_code=expected_code,
        )

    def test_option_disabled(self):
        """By default, a serial number is not required for a trackable part."""
        self.assertFalse(self.part.require_serial)

        response = self.create_stock(201)
        self.assertEqual(len(response.data), 1)
        self.assertIsNone(response.data[0]['serial'])

        response = self.create_stock(201, serial_numbers='1-3')
        self.assertEqual(len(response.data), 3)

    def test_create(self):
        """New stock must have serial numbers, if the option is enabled."""
        self.require_serial()

        for serial_numbers in [None, '', '   ']:
            response = self.create_stock(400, serial_numbers=serial_numbers)
            self.assertIn(self.ERROR_MSG, str(response.data['serial_numbers']))

        # Only the original stock item exists
        self.assertEqual(self.part.stock_items.count(), 1)

        response = self.create_stock(201, serial_numbers='1-3')
        self.assertEqual([item['serial'] for item in response.data], ['1', '2', '3'])

    def test_create_model(self):
        """The option is enforced by the StockItem model, not only by the API."""
        self.require_serial()

        for serial in [None, '', '   ']:
            with self.assertRaises(ValidationError) as cm:
                StockItem.objects.create(part=self.part, quantity=1, serial=serial)

            self.assertIn(self.ERROR_MSG, cm.exception.message_dict['serial'])

        StockItem.objects.create(part=self.part, quantity=1, serial='1')

    def test_not_trackable(self):
        """The option is ignored if the part is not trackable."""
        self.require_serial(trackable=False)

        response = self.create_stock(201)
        self.assertIsNone(response.data[0]['serial'])

    def test_edit_existing(self):
        """Existing stock without a serial number can still be edited."""
        self.require_serial()

        response = self.patch(self.item_url, {'batch': 'B-123'}, expected_code=200)
        self.assertEqual(response.data['batch'], 'B-123')
        self.assertIsNone(response.data['serial'])

        # Send the existing (empty) serial number back
        self.patch(self.item_url, {'serial': '', 'batch': 'B-456'}, expected_code=200)

    def test_split_existing(self):
        """Existing stock without a serial number can still be moved and split."""
        self.require_serial()

        self.post(
            reverse('api-stock-transfer'),
            {'items': [{'pk': self.item.pk, 'quantity': 4}], 'location': 2},
            expected_code=201,
        )

        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 6)

        child = self.item.children.get()
        self.assertEqual(child.quantity, 4)
        self.assertFalse(child.serialized)

    def test_serialize_existing(self):
        """Serial numbers can be assigned to existing stock."""
        self.require_serial()

        self.post(
            reverse('api-stock-item-serialize', kwargs={'pk': self.item.pk}),
            {'quantity': 4, 'serial_numbers': '1-4', 'destination': 1},
            expected_code=201,
        )

        self.assertEqual(self.part.stock_items.filter(serial__isnull=False).count(), 4)

    def test_remove_serial(self):
        """An existing serial number can be changed, but not removed."""
        set_global_setting('STOCK_ALLOW_EDIT_SERIAL', True)

        item = StockItem.objects.create(part=self.part, quantity=1, serial='1')
        url = reverse('api-stock-detail', kwargs={'pk': item.pk})

        self.require_serial()

        for serial in [None, '']:
            response = self.patch(url, {'serial': serial}, expected_code=400)
            self.assertIn(self.ERROR_MSG, str(response.data['serial']))

        self.patch(url, {'serial': '2'}, expected_code=200)
        self.patch(url, {'batch': 'B-123'}, expected_code=200)

        # The serial number can be removed if the option is not enabled
        Part.objects.filter(pk=self.part.pk).update(require_serial=False)
        self.patch(url, {'serial': ''}, expected_code=200)

    def test_import(self):
        """Imported stock must have a serial number, if the option is enabled.

        Each imported row is validated against the StockItemSerializer.
        """
        self.require_serial()

        data = {'part': self.part.pk, 'quantity': 1, 'location': 1}

        serializer = StockItemSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn(self.ERROR_MSG, str(serializer.errors['serial']))

        serializer = StockItemSerializer(data={**data, 'serial': '1'})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.save().serial, '1')

    def test_disassemble(self):
        """Components can be broken out of an assembly without a serial number.

        There is no opportunity to provide serial numbers when disassembling stock.
        """
        self.require_serial()

        assembly = Part.objects.create(
            name='Assembly', description='An assembly', assembly=True
        )
        bom_item = part.models.BomItem.objects.create(
            part=assembly, sub_part=self.part, quantity=2
        )
        item = StockItem.objects.create(
            part=assembly, quantity=5, location=self.location
        )

        self.post(
            reverse('api-stock-item-disassemble', kwargs={'pk': item.pk}),
            {'items': [{'bom_item': bom_item.pk, 'quantity': 2}], 'quantity': 1},
            expected_code=201,
        )

        component = item.children.get()
        self.assertEqual(component.part, self.part)
        self.assertEqual(component.quantity, 2)


class StockItemDisassembleTest(StockAPITestCase):
    """Series of API tests for the StockItem disassembly endpoint."""

    def setUp(self):
        """Create a stock item of an assembly part, ready for disassembly."""
        super().setUp()

        # Part 100 ("Bob") is an assembly with 4 BOM lines
        self.assembly = part.models.Part.objects.get(pk=100)

        self.item = StockItem.objects.create(
            part=self.assembly,
            quantity=10,
            location=StockLocation.objects.get(pk=1),
            purchase_price=Money(100, 'USD'),
        )

        self.url = reverse('api-stock-item-disassemble', kwargs={'pk': self.item.pk})

    def test_validation(self):
        """Test validation checks for the disassembly endpoint."""
        # Empty request
        response = self.post(self.url, {}, expected_code=400)

        self.assertIn('This field is required', str(response.data['items']))
        self.assertIn('This field is required', str(response.data['quantity']))

        # No line items provided
        response = self.post(self.url, {'items': [], 'quantity': 1}, expected_code=400)

        self.assertIn('Line items must be provided', str(response.data))

        # Quantity exceeds available stock
        response = self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 10}], 'quantity': 100},
            expected_code=400,
        )

        self.assertIn(
            'Quantity must not exceed available stock quantity', str(response.data)
        )

        # BOM item which points to a different part (BomItem pk=5 -> part 1)
        response = self.post(
            self.url,
            {'items': [{'bom_item': 5, 'quantity': 1}], 'quantity': 1},
            expected_code=400,
        )

        self.assertIn(
            'BOM item is not valid for the selected stock item', str(response.data)
        )

        # Duplicated BOM items
        response = self.post(
            self.url,
            {
                'items': [
                    {'bom_item': 1, 'quantity': 10},
                    {'bom_item': 1, 'quantity': 5},
                ],
                'quantity': 1,
            },
            expected_code=400,
        )

        self.assertIn('Duplicate BOM items provided', str(response.data))

        # A part which is not (or is no longer) an assembly cannot be disassembled,
        # even if it still has BOM items
        self.assembly.assembly = False
        self.assembly.save()

        response = self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 10}], 'quantity': 1},
            expected_code=400,
        )

        self.assertIn(
            'Only stock items for assembly parts can be disassembled',
            str(response.data),
        )

    def test_disassemble_allocated(self):
        """Disassembly must not take stock which is allocated."""
        self.allocate_to_sales_order(self.item, 4)

        response = self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 70}], 'quantity': 7},
            expected_code=400,
        )
        self.assertIn(
            'must not exceed the unallocated quantity (6)',
            str(response.data['quantity']),
        )

        self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 60}], 'quantity': 6},
            expected_code=201,
        )

        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 4)

    def test_consumable_and_virtual_excluded(self):
        """Consumable BOM lines, and lines pointing to a virtual part, cannot be disassembled."""
        # BOM line marked as consumable directly
        consumable_line = part.models.BomItem.objects.create(
            part=self.assembly,
            sub_part=part.models.Part.objects.get(pk=2),
            quantity=1,
            consumable=True,
        )

        # BOM line whose sub_part is marked as consumable
        consumable_part = part.models.Part.objects.get(pk=3)
        consumable_part.consumable = True
        consumable_part.save()

        # BOM line whose sub_part is marked as virtual
        virtual_part = part.models.Part.objects.get(pk=5)
        virtual_part.virtual = True
        virtual_part.save()

        for bom_item_pk in [consumable_line.pk, 2, 3]:
            response = self.post(
                self.url,
                {'items': [{'bom_item': bom_item_pk, 'quantity': 1}], 'quantity': 1},
                expected_code=400,
            )

            self.assertIn(
                'BOM item is not valid for the selected stock item', str(response.data)
            )

    def test_disassemble(self):
        """Test a valid disassembly operation, using a subset of the BOM lines."""
        n = StockItem.objects.count()

        # Disassemble 4 assemblies, but only break out 2 of the 4 BOM lines
        # The second line specifies a custom location and status
        response = self.post(
            self.url,
            {
                'items': [
                    {'bom_item': 1, 'quantity': 40},
                    {
                        'bom_item': 4,
                        'quantity': 12,
                        'location': 2,
                        'status': StockStatus.DAMAGED.value,
                    },
                ],
                'quantity': 4,
                'notes': 'Breaking apart',
            },
            expected_code=201,
        )

        self.assertEqual(len(response.data), 2)
        self.assertEqual(StockItem.objects.count(), n + 2)

        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 6)

        items = {entry['part']: entry for entry in response.data}

        # Check the generated component items
        item_1 = StockItem.objects.get(pk=items[1]['pk'])
        item_50 = StockItem.objects.get(pk=items[50]['pk'])

        self.assertEqual(item_1.quantity, 40)
        self.assertEqual(item_50.quantity, 12)

        # Components inherit the location of the disassembled item by default
        self.assertEqual(item_1.location, self.item.location)
        self.assertEqual(item_1.status, StockStatus.OK.value)

        # A custom location and status can be specified per line
        self.assertEqual(item_50.location.pk, 2)
        self.assertEqual(item_50.status, StockStatus.DAMAGED.value)

        # Components are linked to the disassembled item
        self.assertEqual(item_1.parent.pk, self.item.pk)
        self.assertEqual(item_50.parent.pk, self.item.pk)

        # Total cost (4 x 100 USD) is allocated evenly across 52 units
        self.assertAlmostEqual(float(item_1.purchase_price.amount), 400 / 52, places=4)
        self.assertAlmostEqual(float(item_50.purchase_price.amount), 400 / 52, places=4)
        self.assertEqual(str(item_1.purchase_price.currency), 'USD')

        # Check stock tracking entries have been created
        self.assertTrue(
            stock_events(self.item, event_type=StockHistoryCode.DISASSEMBLED).exists()
        )

        for item in [item_1, item_50]:
            entry = stock_events(
                item, event_type=StockHistoryCode.CREATED_FROM_DISASSEMBLY
            ).first()

            self.assertIsNotNone(entry)
            self.assertEqual(
                entry.additional_data['deltas']['stockitem']['pk'], self.item.pk
            )

    def test_full_disassembly(self):
        """Test that a fully disassembled item is retained at zero quantity."""
        self.post(
            self.url,
            {'items': [{'bom_item': 2, 'quantity': 400}], 'quantity': 10},
            expected_code=201,
        )

        self.item.refresh_from_db()

        self.assertEqual(self.item.quantity, 0)
        self.assertFalse(self.item.in_stock)

    def test_traceability_inheritance(self):
        """Test that traceability data is passed down to the generated components."""
        po = order.models.PurchaseOrder.objects.create(
            supplier=company.models.Company.objects.get(pk=1), reference='PO-9999'
        )

        bo = build.models.Build.objects.create(
            part=self.assembly, quantity=10, reference='BO-9999'
        )

        self.item.batch = 'ABC-123'
        self.item.purchase_order = po
        self.item.build = bo
        self.item.save()

        response = self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 10}], 'quantity': 1},
            expected_code=201,
        )

        component = StockItem.objects.get(pk=response.data[0]['pk'])

        # Batch code and source purchase order are inherited directly
        self.assertEqual(component.batch, 'ABC-123')
        self.assertEqual(component.purchase_order, po)

        # The source build order cannot be copied across (the component is not
        # an output of the build) - instead it is recorded in the stock history
        self.assertIsNone(component.build)

        entry = stock_events(
            component, event_type=StockHistoryCode.CREATED_FROM_DISASSEMBLY
        ).first()

        self.assertIsNotNone(entry)
        self.assertEqual(entry.additional_data['deltas']['buildorder']['pk'], bo.pk)
        self.assertEqual(entry.additional_data['deltas']['purchaseorder']['pk'], po.pk)

    def test_explicit_pricing(self):
        """Test that automatic cost allocation is skipped if explicit pricing is provided."""
        response = self.post(
            self.url,
            {
                'items': [
                    {
                        'bom_item': 1,
                        'quantity': 10,
                        'purchase_price': 5,
                        'purchase_price_currency': 'NZD',
                    },
                    {'bom_item': 4, 'quantity': 3},
                ],
                'quantity': 1,
            },
            expected_code=201,
        )

        prices = {entry['part']: entry['purchase_price'] for entry in response.data}

        self.assertAlmostEqual(prices[1], 5, places=3)
        self.assertIsNone(prices[50])

    def install_item(self, part_pk: int, quantity, **kwargs) -> StockItem:
        """Install a new stock item into the assembly under test."""
        return StockItem.objects.create(
            part=part.models.Part.objects.get(pk=part_pk),
            quantity=quantity,
            belongs_to=self.item,
            location=None,
            **kwargs,
        )

    def test_installed_items_partial(self):
        """Installed items are uninstalled, and only the remainder is created afresh."""
        sub_1 = self.install_item(1, 12)
        sub_2 = self.install_item(1, 8)

        n = StockItem.objects.count()

        # Disassemble all 10 assemblies - the line requires 100 units in total
        response = self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 100}], 'quantity': 10},
            expected_code=201,
        )

        # Two uninstalled items, plus a single new item for the remainder
        self.assertEqual(len(response.data), 3)
        self.assertEqual(StockItem.objects.count(), n + 1)

        pks = {entry['pk'] for entry in response.data}
        self.assertIn(sub_1.pk, pks)
        self.assertIn(sub_2.pk, pks)

        for sub in [sub_1, sub_2]:
            sub.refresh_from_db()
            self.assertIsNone(sub.belongs_to)
            self.assertEqual(sub.location, self.item.location)

        new_item = StockItem.objects.get(pk=(pks - {sub_1.pk, sub_2.pk}).pop())
        self.assertEqual(new_item.part.pk, 1)
        self.assertEqual(new_item.quantity, 80)

        # Uninstalled items are updated, not created afresh
        self.assertTrue(
            stock_events(
                sub_1, event_type=StockHistoryCode.REMOVED_FROM_ASSEMBLY
            ).exists()
        )
        self.assertFalse(
            stock_events(
                sub_1, event_type=StockHistoryCode.CREATED_FROM_DISASSEMBLY
            ).exists()
        )
        self.assertTrue(
            stock_events(
                self.item, event_type=StockHistoryCode.REMOVED_CHILD_ITEM
            ).exists()
        )
        self.assertTrue(
            stock_events(
                new_item, event_type=StockHistoryCode.CREATED_FROM_DISASSEMBLY
            ).exists()
        )

    def test_installed_items_full_coverage(self):
        """No new stock item is created for a line fully covered by installed items."""
        sub = self.install_item(1, 120, purchase_price=Money(3, 'USD'))

        n = StockItem.objects.count()

        response = self.post(
            self.url,
            {
                'items': [
                    {'bom_item': 1, 'quantity': 100},
                    {'bom_item': 4, 'quantity': 30},
                ],
                'quantity': 10,
            },
            expected_code=201,
        )

        # The first line is fully covered by the uninstalled item
        self.assertEqual(len(response.data), 2)
        self.assertEqual(StockItem.objects.count(), n + 1)

        sub.refresh_from_db()
        self.assertIsNone(sub.belongs_to)

        # The uninstalled item retains its own purchase price
        self.assertEqual(sub.purchase_price, Money(3, 'USD'))

        # The total cost (10 x 100 USD) is spread only across newly created units
        new_item = StockItem.objects.get(part=50, parent=self.item)
        self.assertEqual(new_item.quantity, 30)
        self.assertAlmostEqual(
            float(new_item.purchase_price.amount), 1000 / 30, places=4
        )

    def test_installed_items_leftover(self):
        """Installed items which do not match a BOM line are still uninstalled."""
        # Part 2 is not a component of the assembly
        sub = self.install_item(2, 5, status=StockStatus.ATTENTION.value)

        response = self.post(
            self.url,
            {
                'items': [{'bom_item': 2, 'quantity': 400}],
                'quantity': 10,
                'location': 2,
            },
            expected_code=201,
        )

        self.assertEqual(len(response.data), 2)

        sub.refresh_from_db()
        self.assertIsNone(sub.belongs_to)

        # Uninstalled to the top-level destination, retaining its own status
        self.assertEqual(sub.location.pk, 2)
        self.assertEqual(sub.status, StockStatus.ATTENTION.value)

        # The BOM line quantity is not reduced by the unmatched item
        new_item = StockItem.objects.get(part=3, parent=self.item)
        self.assertEqual(new_item.quantity, 400)

    def test_installed_items_require_full_disassembly(self):
        """Partial disassembly is rejected while items are installed."""
        self.install_item(1, 1)

        response = self.post(
            self.url,
            {'items': [{'bom_item': 1, 'quantity': 50}], 'quantity': 5},
            expected_code=400,
        )

        self.assertIn('must be disassembled in its entirety', str(response.data))

    def test_installed_items_status_and_location(self):
        """Explicit per-line status and location values are applied to uninstalled items."""
        sub_1 = self.install_item(1, 10)
        sub_2 = self.install_item(50, 4, status=StockStatus.ATTENTION.value)

        self.post(
            self.url,
            {
                'items': [
                    {
                        'bom_item': 1,
                        'quantity': 100,
                        'location': 2,
                        'status': StockStatus.DAMAGED.value,
                    },
                    {'bom_item': 4, 'quantity': 30},
                ],
                'quantity': 10,
            },
            expected_code=201,
        )

        sub_1.refresh_from_db()
        self.assertEqual(sub_1.location.pk, 2)
        self.assertEqual(sub_1.status, StockStatus.DAMAGED.value)

        # No explicit status provided for the second line - item status is retained
        sub_2.refresh_from_db()
        self.assertEqual(sub_2.location, self.item.location)
        self.assertEqual(sub_2.status, StockStatus.ATTENTION.value)

    def test_installed_items_variants_and_substitutes(self):
        """Installed variant and substitute parts are matched against BOM lines."""
        # Designate part 2 as a substitute for BOM line 4
        part.models.BomItemSubstitute.objects.create(
            bom_item=part.models.BomItem.objects.get(pk=4),
            part=part.models.Part.objects.get(pk=2),
        )

        # New BOM line against a template part, allowing variants
        bom_line = part.models.BomItem.objects.create(
            part=self.assembly,
            sub_part=part.models.Part.objects.get(pk=10000),
            quantity=5,
            allow_variants=True,
        )

        substitute_item = self.install_item(2, 10)
        variant_item = self.install_item(10001, 20)

        response = self.post(
            self.url,
            {
                'items': [
                    {'bom_item': 4, 'quantity': 30},
                    {'bom_item': bom_line.pk, 'quantity': 50},
                ],
                'quantity': 10,
            },
            expected_code=201,
        )

        self.assertEqual(len(response.data), 4)

        for sub in [substitute_item, variant_item]:
            sub.refresh_from_db()
            self.assertIsNone(sub.belongs_to)

        # Line quantities are reduced by the matched installed items
        new_50 = StockItem.objects.get(part=50, parent=self.item)
        self.assertEqual(new_50.quantity, 20)

        new_chair = StockItem.objects.get(part=10000, parent=self.item)
        self.assertEqual(new_chair.quantity, 30)

    def test_serialized(self):
        """Test disassembly of a serialized stock item."""
        item = StockItem.objects.create(
            part=self.assembly, quantity=1, serial='SN-DISASSEMBLE-1'
        )

        url = reverse('api-stock-item-disassemble', kwargs={'pk': item.pk})

        self.post(
            url,
            {'items': [{'bom_item': 1, 'quantity': 10}], 'quantity': 1},
            expected_code=201,
        )

        item.refresh_from_db()

        # A serialized item cannot be "depleted" - it is marked as destroyed instead
        self.assertEqual(item.status, StockStatus.DESTROYED.value)
        self.assertFalse(item.in_stock)


class StocktakeTest(StockAPITestCase):
    """Series of tests for the Stocktake API."""

    def test_action(self):
        """Test each stocktake action endpoint, for validation."""
        target = {
            'api-stock-count': '10.00000',
            'api-stock-add': '10.00000',
            'api-stock-remove': '10.00000',
        }
        for endpoint in ['api-stock-count', 'api-stock-add', 'api-stock-remove']:
            url = reverse(endpoint)

            data = {}

            # POST with a valid action
            response = self.post(url, data, expected_code=400)

            self.assertIn('This field is required', str(response.data['items']))

            data['items'] = [{'no': 'aa'}]

            # POST without a PK
            response = self.post(url, data, expected_code=400)

            self.assertIn('This field is required', str(response.data))

            # POST with an invalid PK
            data['items'] = [{'pk': 10}]

            response = self.post(url, data, expected_code=400)

            self.assertContains(
                response,
                'object does not exist',
                status_code=status.HTTP_400_BAD_REQUEST,
            )

            # POST with missing quantity value
            data['items'] = [{'pk': 1234}]

            response = self.post(url, data, expected_code=400)
            self.assertContains(
                response,
                'This field is required',
                status_code=status.HTTP_400_BAD_REQUEST,
            )

            # POST with an invalid quantity value
            data['items'] = [{'pk': 1234, 'quantity': '10x0d'}]

            response = self.post(url, data, expected_code=400)
            self.assertContains(
                response,
                'A valid number is required',
                status_code=status.HTTP_400_BAD_REQUEST,
            )

            data['items'] = [{'pk': 1234, 'quantity': '-1.234'}]

            response = self.post(url, data, expected_code=400)

            self.assertContains(
                response,
                'Ensure this value is greater than or equal to 0',
                status_code=status.HTTP_400_BAD_REQUEST,
            )

            # Valid POST
            data = {'items': [{'pk': 1234, 'quantity': 10}]}
            response = self.post(url, data, expected_code=201)
            self.assertEqual(response.data['items'][0]['pk'], 1234)
            self.assertEqual(response.data['items'][0]['quantity'], target[endpoint])

            if endpoint == 'api-stock-remove':
                self.assertEqual(
                    response.data['items'][0]['removed_quantity'], '10.00000'
                )
            else:
                self.assertNotIn('removed_quantity', response.data['items'][0])

    def test_removed_quantity(self):
        """Report each actual removal, preserving the requested quantity."""
        item = StockItem.objects.create(
            part=Part.objects.create(name='Removal test'),
            quantity=3,
            delete_on_deplete=False,
        )
        response = self.post(
            reverse('api-stock-remove'),
            {
                'items': [
                    {'pk': item.pk, 'quantity': '0.125', 'removed_quantity': 99},
                    {'pk': item.pk, 'quantity': 8},
                    {'pk': item.pk, 'quantity': 1},
                    {'pk': item.pk, 'quantity': 0},
                ]
            },
            expected_code=201,
            format='json',
        )
        self.assertEqual(
            [
                (row['quantity'], row['removed_quantity'])
                for row in response.data['items']
            ],
            [
                ('0.12500', '0.12500'),
                ('8.00000', '2.87500'),
                ('1.00000', '0.00000'),
                ('0.00000', '0.00000'),
            ],
        )
        item.refresh_from_db()
        self.assertEqual(item.quantity, 0)

    def test_removed_quantity_on_depletion(self):
        """Return the actual removal even when the depleted item is deleted."""
        item = StockItem.objects.create(
            part=Part.objects.create(name='Depletion test'),
            quantity=3,
            delete_on_deplete=True,
        )
        response = self.post(
            reverse('api-stock-remove'),
            {'items': [{'pk': item.pk, 'quantity': 8}]},
            expected_code=201,
        )
        self.assertEqual(response.data['items'][0]['quantity'], '8.00000')
        self.assertEqual(response.data['items'][0]['removed_quantity'], '3.00000')
        self.assertFalse(StockItem.objects.filter(pk=item.pk).exists())

    def test_notes_max_length(self):
        """Test that overly long notes are rejected with a validation error."""
        max_length = StockItem.TRACKING_NOTES_MAX_LENGTH

        for endpoint in [
            'api-stock-count',
            'api-stock-add',
            'api-stock-remove',
            'api-stock-transfer',
        ]:
            url = reverse(endpoint)
            data = {
                'items': [{'pk': 1234, 'quantity': 10}],
                'location': 1,
                'notes': 'x' * (max_length + 1),
            }

            response = self.post(url, data, expected_code=400)
            self.assertIn(
                f'Ensure this field has no more than {max_length} characters',
                str(response.data['notes']),
            )

            # Notes at the maximum length are accepted
            data['notes'] = 'x' * max_length
            self.post(url, data, expected_code=201)

    def test_count_serialized(self):
        """Test that counting a serialized stock item correctly updates stocktake_date."""
        import datetime

        # Fixture item pk=501 is a serialized item (serial=1)
        item = StockItem.objects.get(pk=501)
        self.assertTrue(item.serialized)
        self.assertEqual(item.quantity, 1)

        # Clear any existing stocktake date so we can verify it gets set
        item.stocktake_date = None
        item.save()

        url = reverse('api-stock-count')

        # Count the serialized item — quantity must be 1
        data = {'items': [{'pk': item.pk, 'quantity': 1}]}
        response = self.post(url, data, expected_code=201)

        self.assertEqual(response.data['items'][0]['pk'], item.pk)
        self.assertEqual(response.data['items'][0]['quantity'], '1.00000')

        # stocktake_date must have been set to today
        item.refresh_from_db()
        self.assertEqual(item.stocktake_date, datetime.date.today())

    def test_transfer(self):
        """Test stock transfers."""
        stock_item = StockItem.objects.get(pk=1234)

        # Mark the item as 'out of stock' by assigning a customer
        stock_item.customer = company.models.Company.objects.first()
        stock_item.save()

        InvenTreeSetting.set_setting('STOCK_ALLOW_OUT_OF_STOCK_TRANSFER', False)

        data = {
            'items': [{'pk': 1234, 'quantity': 10}],
            'location': 1,
            'notes': 'Moving to a new location',
        }

        url = reverse('api-stock-transfer')

        # First attempt should *fail* - stock item is quarantined
        response = self.post(url, data, expected_code=400)

        self.assertIn('Stock item is not in stock', str(response.data))

        # Now, allow transfer of "out of stock" items
        InvenTreeSetting.set_setting('STOCK_ALLOW_OUT_OF_STOCK_TRANSFER', True)

        # This should succeed
        response = self.post(url, data, expected_code=201)

        # Now try one which will fail due to a bad location
        data['location'] = 'not a location'

        response = self.post(url, data, expected_code=400)

        self.assertContains(
            response,
            'Incorrect type. Expected pk value',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    def test_transfer_more_than_available(self):
        """Transferring more than the available quantity moves the entire item.

        The tracking entry must record the quantity which was actually moved,
        not the (larger) quantity which was requested.
        """
        item = StockItem.objects.create(
            part=Part.objects.get(pk=1),
            location=StockLocation.objects.get(pk=5),
            quantity=10,
        )

        url = reverse('api-stock-transfer')

        # Move to a different location
        self.post(
            url,
            {'items': [{'pk': item.pk, 'quantity': 25}], 'location': 1},
            expected_code=201,
        )

        item.refresh_from_db()
        self.assertEqual(item.location.pk, 1)
        self.assertEqual(item.quantity, 10)

        entry = stock_events(item, event_type=StockHistoryCode.STOCK_MOVE).last()
        self.assertEqual(entry.additional_data['deltas']['quantity'], 10)

        # "Move" into the same location (records a stock update)
        self.post(
            url,
            {'items': [{'pk': item.pk, 'quantity': 25}], 'location': 1},
            expected_code=201,
        )

        entry = stock_events(item, event_type=StockHistoryCode.STOCK_UPDATE).last()
        self.assertEqual(entry.additional_data['deltas']['quantity'], 10)

    def test_transfer_allocated(self):
        """A partial transfer must not split stock across an allocation boundary.

        An allocated item can be transferred in full (allocations move with it),
        or partially up to the unallocated quantity - but not in between.
        """
        assembly = Part.objects.create(
            name='TA Assembly', description='Transfer allocation test', assembly=True
        )
        component = Part.objects.create(
            name='TA Component', description='Transfer allocation test', component=True
        )
        part.models.BomItem.objects.create(
            part=assembly, sub_part=component, quantity=1
        )
        bo = build.models.Build.objects.create(part=assembly, quantity=10)
        build_line = bo.build_lines.first()

        location = StockLocation.objects.get(pk=5)

        item = StockItem.objects.create(part=component, location=location, quantity=10)
        other = StockItem.objects.create(part=component, location=location, quantity=10)

        allocation = build.models.BuildItem.objects.create(
            stock_item=item, build_line=build_line, quantity=4
        )

        url = reverse('api-stock-transfer')

        def transfer(*rows, expected_code=201):
            return self.post(
                url,
                {'items': [{'pk': pk, 'quantity': q} for pk, q in rows], 'location': 1},
                expected_code=expected_code,
            )

        # Crossing the allocation boundary is rejected - error is on the offending row
        for q in [7, 9]:
            response = transfer((other.pk, 1), (item.pk, q), expected_code=400)
            errors = response.data['items']
            self.assertNotIn(0, errors)
            self.assertIn('unallocated quantity (6)', str(errors[1]['quantity']))

        # Repeated rows which cumulatively cross the boundary are also rejected
        response = transfer((item.pk, 4), (item.pk, 3), expected_code=400)
        errors = response.data['items']
        self.assertNotIn(0, errors)
        self.assertIn('unallocated quantity (2)', str(errors[1]['quantity']))

        # A full move relocates the entire item - a later row is still checked against it
        response = transfer((item.pk, 10), (item.pk, 7), expected_code=400)
        errors = response.data['items']
        self.assertNotIn(0, errors)
        self.assertIn('unallocated quantity (6)', str(errors[1]['quantity']))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 10)
        self.assertEqual(item.location.pk, 5)

        # Transfer of the unallocated quantity is allowed - allocated stock stays put
        transfer((item.pk, 6))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 4)
        self.assertEqual(item.location.pk, 5)

        allocation.refresh_from_db()
        self.assertEqual(allocation.stock_item, item)

        # Now fully allocated: any partial transfer is rejected
        transfer((item.pk, 1), expected_code=400)

        # Transfer of the entire item is allowed - allocation moves with it
        transfer((item.pk, 4))

        item.refresh_from_db()
        self.assertEqual(item.quantity, 4)
        self.assertEqual(item.location.pk, 1)

        allocation.refresh_from_db()
        self.assertEqual(allocation.stock_item, item)

        # Partial transfer of an unallocated item is unaffected
        transfer((other.pk, 3))

    def test_count_with_location(self):
        """Test that the stock count endpoint correctly handles the optional location field."""
        url = reverse('api-stock-count')

        # Stock item pk=1234 starts at location 5; pk=1 starts at location 3
        item_a = StockItem.objects.get(pk=1234)
        item_b = StockItem.objects.get(pk=1)

        self.assertEqual(item_a.location.pk, 5)
        self.assertEqual(item_b.location.pk, 3)

        # --- location is updated when provided (single item) ---
        response = self.post(
            url,
            {'items': [{'pk': item_a.pk, 'quantity': 10}], 'location': 1},
            expected_code=201,
        )
        self.assertEqual(response.data['items'][0]['pk'], item_a.pk)

        item_a.refresh_from_db()
        self.assertEqual(item_a.location.pk, 1)

        # The stocktake event records the location change
        entry = stock_events(item_a, event_type=StockHistoryCode.STOCK_COUNT).last()
        self.assertEqual(entry.changes_dict['location'], [5, 1])

        # --- location is updated for multiple items simultaneously ---
        response = self.post(
            url,
            {
                'items': [
                    {'pk': item_a.pk, 'quantity': 5},
                    {'pk': item_b.pk, 'quantity': 20},
                ],
                'location': 2,
            },
            expected_code=201,
        )
        self.assertEqual(len(response.data['items']), 2)

        item_a.refresh_from_db()
        item_b.refresh_from_db()
        self.assertEqual(item_a.location.pk, 2)
        self.assertEqual(item_b.location.pk, 2)

        # Both items have a stocktake event with the new location
        for item, old_loc in [(item_a, 1), (item_b, 3)]:
            entry = stock_events(item, event_type=StockHistoryCode.STOCK_COUNT).last()
            self.assertEqual(entry.changes_dict['location'], [old_loc, 2])

        # --- location is unchanged when not provided ---
        response = self.post(
            url, {'items': [{'pk': item_a.pk, 'quantity': 7}]}, expected_code=201
        )

        item_a.refresh_from_db()
        # Location should still be 2 (unchanged from the previous count)
        self.assertEqual(item_a.location.pk, 2)

        # No location change is recorded when location was not provided
        entry = stock_events(item_a, event_type=StockHistoryCode.STOCK_COUNT).last()
        self.assertNotIn('location', entry.changes_dict)
        self.assertNotIn('location', (entry.additional_data or {}).get('deltas', {}))

        # --- structural location is rejected ---
        structural = StockLocation.objects.create(name='Structural', structural=True)

        response = self.post(
            url,
            {'items': [{'pk': item_a.pk, 'quantity': 1}], 'location': structural.pk},
            expected_code=400,
        )
        self.assertIn(
            'Structural locations cannot be assigned stock items',
            str(response.data['location']),
        )

    def test_count_unchanged_quantity_saves_field_changes(self):
        """Location / status changes are saved even if the counted quantity is unchanged.

        Regression test: counting an item to its *existing* quantity used to skip
        the model save entirely, losing any location / status change while still
        recording the change in stock history.
        """
        item = StockItem.objects.get(pk=1234)

        quantity = item.quantity
        self.assertEqual(item.location.pk, 5)
        self.assertEqual(item.status, StockStatus.OK.value)

        # Clear any existing stocktake date so we can verify it gets set
        item.stocktake_date = None
        item.save()

        self.post(
            reverse('api-stock-count'),
            {
                'items': [
                    {
                        'pk': item.pk,
                        'quantity': float(quantity),
                        'status': StockStatus.DAMAGED.value,
                    }
                ],
                'location': 1,
            },
            expected_code=201,
        )

        item.refresh_from_db()

        # Quantity is unchanged, but the location and status changes must be saved
        self.assertEqual(item.quantity, quantity)
        self.assertEqual(item.location.pk, 1)
        self.assertEqual(item.status, StockStatus.DAMAGED.value)
        self.assertIsNotNone(item.stocktake_date)

        # The stock history entry must agree with the saved state
        entry = stock_events(item, event_type=StockHistoryCode.STOCK_COUNT).last()
        self.assertEqual(entry.additional_data['deltas']['quantity'], float(quantity))
        self.assertEqual(entry.changes_dict['location'], [5, 1])
        self.assertEqual(
            entry.changes_dict['status'],
            [StockStatus.OK.value, StockStatus.DAMAGED.value],
        )

    def test_bulk_count_query_benchmark(self):
        """Benchmark: measure the number of DB queries required to count 100 stock items at once."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        part = Part.objects.create(
            name='Bulk count benchmark part',
            description='Created for the stock count query-count benchmark',
        )

        location = StockLocation.objects.create(name='Bulk count benchmark location')

        items = [
            StockItem.objects.create(part=part, location=location, quantity=idx + 1)
            for idx in range(100)
        ]

        url = reverse('api-stock-count')

        data = {
            'items': [
                {'pk': item.pk, 'quantity': idx + 100} for idx, item in enumerate(items)
            ]
        }

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url, data, max_query_count=950, benchmark=True, format='json'
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data['items']), 100)

    def test_bulk_add_query_benchmark(self):
        """Benchmark: measure the number of DB queries required to add stock to 100 items at once."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        part = Part.objects.create(
            name='Bulk add benchmark part',
            description='Created for the stock add query-count benchmark',
        )

        location = StockLocation.objects.create(name='Bulk add benchmark location')

        items = [
            StockItem.objects.create(part=part, location=location, quantity=idx + 1)
            for idx in range(100)
        ]

        url = reverse('api-stock-add')

        data = {'items': [{'pk': item.pk, 'quantity': 5} for item in items]}

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url, data, max_query_count=950, benchmark=True, format='json'
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data['items']), 100)

    def test_bulk_remove_query_benchmark(self):
        """Benchmark: measure the number of DB queries required to remove stock from 100 items at once."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        part = Part.objects.create(
            name='Bulk remove benchmark part',
            description='Created for the stock remove query-count benchmark',
        )

        location = StockLocation.objects.create(name='Bulk remove benchmark location')

        items = [
            StockItem.objects.create(part=part, location=location, quantity=idx + 100)
            for idx in range(100)
        ]

        url = reverse('api-stock-remove')

        data = {'items': [{'pk': item.pk, 'quantity': 5} for item in items]}

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url, data, max_query_count=950, benchmark=True, format='json'
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data['items']), 100)

    def test_bulk_move_query_benchmark(self):
        """Benchmark: measure the number of DB queries required to move 100 stock items at once."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        part = Part.objects.create(
            name='Bulk move benchmark part',
            description='Created for the stock move query-count benchmark',
        )

        source = StockLocation.objects.create(name='Bulk move benchmark source')
        destination = StockLocation.objects.create(
            name='Bulk move benchmark destination'
        )

        items = [
            StockItem.objects.create(part=part, location=source, quantity=idx + 1)
            for idx in range(100)
        ]

        url = reverse('api-stock-transfer')

        data = {
            'items': [{'pk': item.pk, 'quantity': item.quantity} for item in items],
            'location': destination.pk,
        }

        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url, data, max_query_count=850, benchmark=True, format='json'
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data['items']), 100)


class StockAdjustmentCustomStatusTest(StockAPITestCase):
    """Tests for applying custom status values via the stock adjustment endpoints.

    Regression tests for https://github.com/inventree/InvenTree/issues/13191
    The available status choices for stock adjustment items were evaluated once
    (at import time), so custom states created afterwards were rejected as invalid.
    """

    def setUp(self):
        """Create a custom stock status *after* the serializer module has been imported."""
        super().setUp()

        self.custom_status = InvenTreeCustomUserStateModel.objects.create(
            key=160,
            name='Custom attention',
            label='Custom attention',
            color='warning',
            logical_key=StockStatus.ATTENTION.value,
            model=ContentType.objects.get(model='stockitem'),
            reference_status='StockStatus',
        )

        self.part = Part.objects.get(pk=1)
        self.source = StockLocation.objects.get(pk=5)
        self.dest = StockLocation.objects.get(pk=2)

    def test_serializer_choices(self):
        """The adjustment item serializer must offer the runtime custom state."""
        from stock.serializers import StockAdjustmentItemSerializer

        choices = StockAdjustmentItemSerializer().fields['status'].choices

        self.assertIn(None, choices)
        self.assertIn(StockStatus.OK.value, choices)
        self.assertIn(self.custom_status.key, choices)

        # A state created later must also be picked up by a new serializer instance
        later_status = InvenTreeCustomUserStateModel.objects.create(
            key=170,
            name='Custom later',
            label='Custom later',
            color='info',
            logical_key=StockStatus.OK.value,
            model=ContentType.objects.get(model='stockitem'),
            reference_status='StockStatus',
        )

        choices = StockAdjustmentItemSerializer().fields['status'].choices
        self.assertIn(later_status.key, choices)

    def test_adjust_with_custom_status(self):
        """Each stock adjustment endpoint must accept a custom status."""
        # Note: transfer the full quantity, so that the original item is moved
        for endpoint, quantity, extra in [
            ('api-stock-transfer', 10, {'location': self.dest.pk}),
            ('api-stock-count', 5, {}),
            ('api-stock-add', 5, {}),
            ('api-stock-remove', 5, {}),
        ]:
            with self.subTest(endpoint=endpoint):
                item = StockItem.objects.create(
                    part=self.part, location=self.source, quantity=10
                )

                self.assertEqual(item.status, StockStatus.OK.value)

                self.post(
                    reverse(endpoint),
                    {
                        'items': [
                            {
                                'pk': item.pk,
                                'quantity': quantity,
                                'status': self.custom_status.key,
                            }
                        ],
                        'notes': 'Custom status adjustment',
                        **extra,
                    },
                    expected_code=201,
                )

                item.refresh_from_db()
                self.assertEqual(item.status_custom_key, self.custom_status.key)
                self.assertEqual(item.status, StockStatus.ATTENTION.value)

    def test_partial_transfer_with_custom_status(self):
        """A partial transfer applies the custom status to the split item only."""
        item = StockItem.objects.create(
            part=self.part, location=self.source, quantity=10
        )

        self.post(
            reverse('api-stock-transfer'),
            {
                'items': [
                    {'pk': item.pk, 'quantity': 4, 'status': self.custom_status.key}
                ],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        item.refresh_from_db()
        self.assertEqual(item.quantity, 6)
        self.assertEqual(item.location, self.source)
        self.assertEqual(item.status, StockStatus.OK.value)
        self.assertIsNone(item.status_custom_key)

        new_item = StockItem.objects.get(
            part=self.part, location=self.dest, parent=item
        )
        self.assertEqual(new_item.quantity, 4)
        self.assertEqual(new_item.location, self.dest)
        self.assertEqual(new_item.status_custom_key, self.custom_status.key)
        self.assertEqual(new_item.status, StockStatus.ATTENTION.value)

    def test_invalid_status_rejected(self):
        """Unknown status values must still be rejected."""
        item = StockItem.objects.create(
            part=self.part, location=self.source, quantity=10
        )

        response = self.post(
            reverse('api-stock-transfer'),
            {
                'items': [{'pk': item.pk, 'quantity': 5, 'status': 999}],
                'location': self.dest.pk,
            },
            expected_code=400,
        )

        self.assertIn('is not a valid choice', str(response.data))

        item.refresh_from_db()
        self.assertEqual(item.location, self.source)
        self.assertEqual(item.quantity, 10)

    def test_no_status_change(self):
        """Omitting the status (or passing a blank value) leaves the status unchanged."""
        item = StockItem.objects.create(
            part=self.part, location=self.source, quantity=10
        )
        item.set_status(self.custom_status.key)
        item.save()

        for idx, line in enumerate([{}, {'status': ''}]):
            with self.subTest(line=line):
                self.post(
                    reverse('api-stock-count'),
                    {'items': [{'pk': item.pk, 'quantity': 8 - idx, **line}]},
                    expected_code=201,
                )

                item.refresh_from_db()
                self.assertEqual(item.status_custom_key, self.custom_status.key)

    def test_remove_allocated_stock_rejected(self):
        """Stock removal must not reduce quantity below active allocations."""
        item = StockItem.objects.create(
            part=self.part, location=self.source, quantity=10
        )

        customer = company.models.Company.objects.create(
            name='Allocation test customer', is_customer=True
        )
        sales_order = order.models.SalesOrder.objects.create(
            customer=customer, reference='SO-ALLOCATION-TEST'
        )
        shipment = order.models.SalesOrderShipment.objects.create(
            order=sales_order, reference='SHIP-ALLOCATION-TEST'
        )
        line = order.models.SalesOrderLineItem.objects.create(
            order=sales_order, part=self.part, quantity=10
        )

        order.models.SalesOrderAllocation.objects.create(
            line=line, shipment=shipment, item=item, quantity=10
        )

        other = StockItem.objects.create(
            part=self.part, location=self.source, quantity=10
        )

        response = self.post(
            reverse('api-stock-remove'),
            {
                'items': [
                    {'pk': other.pk, 'quantity': 1},
                    {'pk': item.pk, 'quantity': 2},
                ],
                'notes': 'Remove allocated stock',
            },
            expected_code=400,
        )

        # The error is reported against the offending row
        errors = response.data['items']
        self.assertNotIn(0, errors)
        self.assertIn('unallocated quantity (0)', str(errors[1]['quantity']))

        item.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(item.quantity, 10)
        self.assertEqual(other.quantity, 10)

        # Partially allocated: repeated rows which cumulatively cross the boundary
        partial = StockItem.objects.create(
            part=self.part, location=self.source, quantity=10
        )
        order.models.SalesOrderAllocation.objects.create(
            line=line, shipment=shipment, item=partial, quantity=4
        )

        response = self.post(
            reverse('api-stock-remove'),
            {
                'items': [
                    {'pk': partial.pk, 'quantity': 4},
                    {'pk': partial.pk, 'quantity': 3},
                ]
            },
            expected_code=400,
        )
        self.assertIn(
            'unallocated quantity (2)', str(response.data['items'][1]['quantity'])
        )

        # Removing up to the unallocated quantity is permitted
        self.post(
            reverse('api-stock-remove'),
            {'items': [{'pk': partial.pk, 'quantity': 6}]},
            expected_code=201,
        )
        partial.refresh_from_db()
        self.assertEqual(partial.quantity, 4)


class StockTransferMergeTest(StockAPITestCase):
    """Tests for optional merge-on-transfer behavior."""

    def setUp(self):
        """Set up stock items for merge transfer tests."""
        super().setUp()

        self.part = Part.objects.get(pk=1)
        self.dest = StockLocation.objects.get(pk=2)
        self.source_loc = StockLocation.objects.get(pk=5)
        self.url = reverse('api-stock-transfer')

        # Remove fixture stock at the destination so merge targets are deterministic
        StockItem.objects.filter(part=self.part, location=self.dest).delete()

    def test_transfer_without_merge_creates_separate_lot(self):
        """Transfer without merge leaves multiple stock rows at destination."""
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=100
        )
        incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=50
        )

        self.post(
            self.url,
            {
                'items': [{'pk': incoming.pk, 'quantity': 50, 'merge': False}],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        self.assertEqual(
            StockItem.objects.filter(part=self.part, location=self.dest).count(), 2
        )

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 100)

    def test_transfer_with_merge_combines_lots(self):
        """Transfer with merge combines into an existing compatible lot."""
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=100
        )
        incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=50
        )

        self.post(
            self.url,
            {
                'items': [{'pk': incoming.pk, 'quantity': 50, 'merge': True}],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        self.assertEqual(
            StockItem.objects.filter(part=self.part, location=self.dest).count(), 1
        )

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 150)
        self.assertFalse(StockItem.objects.filter(pk=incoming.pk).exists())

    def test_transfer_mixed_merge_per_item(self):
        """Each transfer line can merge or move independently."""
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=100
        )
        merge_incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=30
        )
        separate_incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=20
        )

        self.post(
            self.url,
            {
                'items': [
                    {'pk': merge_incoming.pk, 'quantity': 30, 'merge': True},
                    {'pk': separate_incoming.pk, 'quantity': 20, 'merge': False},
                ],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        self.assertEqual(
            StockItem.objects.filter(part=self.part, location=self.dest).count(), 2
        )

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 130)
        self.assertFalse(StockItem.objects.filter(pk=merge_incoming.pk).exists())
        self.assertTrue(StockItem.objects.filter(pk=separate_incoming.pk).exists())

    def test_transfer_merge_does_not_copy_source_tracking(self):
        """Transfer merge keeps destination history and adds a single merge entry."""
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=100
        )
        incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=50
        )

        incoming.add_tracking_entry(
            StockHistoryCode.STOCK_UPDATE, self.user, notes='Source tracking entry'
        )

        incoming_pk = incoming.pk
        tracking_count = stock_events(existing).count()

        self.post(
            self.url,
            {
                'items': [{'pk': incoming.pk, 'quantity': 50, 'merge': True}],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        existing.refresh_from_db()

        # The history of the incoming item is not copied to the existing item
        self.assertFalse(
            stock_history(existing, notes='Source tracking entry').exists()
        )
        self.assertEqual(stock_events(existing).count(), tracking_count + 1)

        merge_entry = stock_events(
            existing, event_type=StockHistoryCode.MERGED_STOCK_ITEMS
        ).first()

        self.assertIsNotNone(merge_entry)
        self.assertEqual(
            [Decimal(value) for value in merge_entry.changes_dict['quantity']],
            [100, 150],
        )

        deltas = merge_entry.additional_data['deltas']
        self.assertEqual(deltas['added'], 50.0)
        self.assertEqual(deltas['stockitem']['pk'], incoming_pk)
        self.assertEqual(deltas['location']['pk'], self.dest.pk)

        # Ensure the expected events were recorded (in order)
        self.assertEqual(
            list(stock_events(existing).values_list('event_type', flat=True)),
            [StockHistoryCode.CREATED, StockHistoryCode.MERGED_STOCK_ITEMS],
        )
        self.assertEqual(
            list(stock_events(incoming_pk).values_list('event_type', flat=True)),
            [StockHistoryCode.CREATED, StockHistoryCode.STOCK_UPDATE],
        )

        # The incoming item was deleted (as part of the merge)
        self.assertTrue(stock_history(incoming_pk, action=2).exists())

    def test_transfer_merge_partial_reuses_split_transfer_deltas(self):
        """Partial merge reuses split transfer deltas on the merge tracking entry."""
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=100
        )
        incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=100
        )

        self.post(
            self.url,
            {
                'items': [{'pk': incoming.pk, 'quantity': 30, 'merge': True}],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        incoming.refresh_from_db()
        self.assertEqual(incoming.quantity, 70)

        merge_entry = stock_events(
            existing, event_type=StockHistoryCode.MERGED_STOCK_ITEMS
        ).first()

        deltas = merge_entry.additional_data['deltas']
        self.assertEqual(deltas['stockitem']['pk'], incoming.pk)
        self.assertEqual(deltas['location']['pk'], self.dest.pk)

        # No split event is recorded against the source item
        self.assertFalse(
            stock_events(
                incoming, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
            ).exists()
        )

    def test_transfer_merge_skips_protected_source(self):
        """Merge-on-transfer must not absorb items in a protected state.

        Regression test: only the *target* item used to be validated, so a
        transfer with merge=True could absorb (and delete) an in-production
        build output. Such items must be moved as a separate lot instead.
        """
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=100
        )

        # An "in production" build output
        self.part.assembly = True
        self.part.save()

        bo = build.models.Build.objects.create(
            reference='BO-9999', part=self.part, title='Merge test build', quantity=50
        )

        building = StockItem.objects.create(
            part=self.part,
            location=self.source_loc,
            quantity=50,
            build=bo,
            is_building=True,
        )

        self.post(
            self.url,
            {
                'items': [{'pk': building.pk, 'quantity': 50, 'merge': True}],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        # The build output must survive - transferred as a separate lot instead
        building.refresh_from_db()
        self.assertTrue(building.is_building)
        self.assertEqual(building.location, self.dest)
        self.assertEqual(building.quantity, 50)

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 100)

    def test_transfer_merge_conflicting_parameters(self):
        """Stock with conflicting parameters is transferred as a separate stock item."""
        existing, incoming = [
            StockItem.objects.create(part=self.part, location=location, quantity=10)
            for location in [self.dest, self.source_loc]
        ]
        template = ParameterTemplate.objects.create(name='Colour')

        for item, data in [(existing, 'Red'), (incoming, 'Blue')]:
            Parameter.objects.create(
                template=template,
                model_type=StockItem.get_content_type(),
                model_id=item.pk,
                data=data,
            )

        def transfer(quantity):
            self.post(
                self.url,
                {
                    'items': [{'pk': incoming.pk, 'quantity': quantity, 'merge': True}],
                    'location': self.dest.pk,
                },
                expected_code=201,
            )

        # Partial transfer - a new stock item is split off
        transfer(4)
        piece = StockItem.objects.get(parent=incoming)
        self.assertEqual(piece.location, self.dest)
        self.assertEqual(piece.parameters_map(), {'Colour': 'Blue'})

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 10)

        # Transfer the remainder - merged into the item with matching parameters
        transfer(6)
        self.assertFalse(StockItem.objects.filter(pk=incoming.pk).exists())

        piece.refresh_from_db()
        existing.refresh_from_db()
        self.assertEqual(piece.quantity, 10)
        self.assertEqual(existing.quantity, 10)
        self.assertEqual(existing.parameters_map(), {'Colour': 'Red'})

    def test_transfer_merge_with_status_change(self):
        """Merge-on-transfer must match against the *requested* status.

        Regression test for https://github.com/inventree/InvenTree/issues/13086
        The merge target used to be selected using the current status of the item,
        so a full transfer with a new status was merged into stock with the old status.
        """
        damaged = StockStatus.DAMAGED.value

        # Full quantity transfer, with no matching target at the destination
        existing = StockItem.objects.create(
            part=self.part, location=self.dest, quantity=10
        )
        incoming = StockItem.objects.create(
            part=self.part, location=self.source_loc, quantity=5
        )

        self.post(
            self.url,
            {
                'items': [
                    {'pk': incoming.pk, 'quantity': 5, 'status': damaged, 'merge': True}
                ],
                'location': self.dest.pk,
            },
            expected_code=201,
        )

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 10)
        self.assertEqual(existing.status, StockStatus.OK.value)

        incoming.refresh_from_db()
        self.assertEqual(incoming.location, self.dest)
        self.assertEqual(incoming.quantity, 5)
        self.assertEqual(incoming.status, damaged)

        # Subsequent damaged stock should merge into the damaged item (not the OK item)
        # Check both a full quantity (3 of 3) and a partial (2 of 5) transfer
        for quantity, available in [(3, 3), (2, 5)]:
            source = StockItem.objects.create(
                part=self.part, location=self.source_loc, quantity=available
            )

            self.post(
                self.url,
                {
                    'items': [
                        {
                            'pk': source.pk,
                            'quantity': quantity,
                            'status': damaged,
                            'merge': True,
                        }
                    ],
                    'location': self.dest.pk,
                },
                expected_code=201,
            )

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 10)
        self.assertEqual(existing.status, StockStatus.OK.value)

        incoming.refresh_from_db()
        self.assertEqual(incoming.quantity, 10)
        self.assertEqual(incoming.status, damaged)

        self.assertEqual(
            StockItem.objects.filter(part=self.part, location=self.dest).count(), 2
        )


class StockItemDeletionTest(StockAPITestCase):
    """Tests for stock item deletion via the API."""

    def test_delete(self):
        """Test stock item deletion."""
        n = StockItem.objects.count()

        # Create and then delete a bunch of stock items
        for idx in range(10):
            # Create new StockItem via the API
            response = self.post(
                reverse('api-stock-list'),
                {'part': 1, 'location': 1, 'quantity': idx},
                expected_code=201,
            )

            pk = response.data[0]['pk']

            self.assertEqual(StockItem.objects.count(), n + 1)

            # Request deletion via the API
            self.delete(
                reverse('api-stock-detail', kwargs={'pk': pk}), expected_code=204
            )

        self.assertEqual(StockItem.objects.count(), n)

    def test_delete_serialized(self):
        """Test deletion of serialized stock items."""
        trackable_part = part.models.Part.objects.create(
            name='My part',
            description='A trackable part',
            trackable=True,
            default_location=StockLocation.objects.get(pk=1),
        )

        stock_item = StockItem.objects.create(
            part=trackable_part, quantity=1, serial='12345'
        )

        set_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', False)

        response = self.delete(
            reverse('api-stock-detail', kwargs={'pk': stock_item.pk}), expected_code=400
        )

        self.assertIn('Serialized stock items cannot be deleted', str(response.data))

        set_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', True)

        response = self.delete(
            reverse('api-stock-detail', kwargs={'pk': stock_item.pk}), expected_code=204
        )

        self.get(
            reverse('api-stock-detail', kwargs={'pk': stock_item.pk}), expected_code=404
        )


class StockTestResultTest(StockAPITestCase):
    """Tests for StockTestResult APIs."""

    def get_url(self):
        """Helper function to get test-result api url."""
        return reverse('api-stock-test-result-list')

    def test_list(self):
        """Test list endpoint."""
        url = self.get_url()
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 4)

        response = self.client.get(url, data={'stock_item': 105})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 4)

    def test_stock_item_and_include_installed_filters(self):
        """Test stock_item filter with and without include_installed option."""
        url = self.get_url()

        # Filter by stock_item without include_installed
        response = self.client.get(url, data={'stock_item': 105})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        initial_count = len(response.data)
        self.assertGreaterEqual(initial_count, 4)

        # Verify all results belong to stock_item 105
        for result in response.data:
            self.assertEqual(result['stock_item'], 105)

        # Filter by stock_item with include_installed=True
        response = self.client.get(
            url, data={'stock_item': 105, 'include_installed': True}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        installed_count = len(response.data)
        self.assertGreaterEqual(installed_count, initial_count)

        # Filter by stock_item with include_installed=False (explicit)
        response = self.client.get(
            url, data={'stock_item': 105, 'include_installed': False}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), initial_count)

        # Invalid stock_item ID (does not exist) - should return 400
        response = self.client.get(url, data={'stock_item': 999999})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Non-numeric stock_item ID - should return 400
        response = self.client.get(url, data={'stock_item': 'invalid'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Filter by another stock_item (522)
        response = self.client.get(url, data={'stock_item': 522})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        item_522_count = len(response.data)
        self.assertGreaterEqual(item_522_count, 4)

        # Verify all results belong to stock_item 522
        for result in response.data:
            self.assertEqual(result['stock_item'], 522)

        # include_installed without stock_item (should be ignored)
        response_all = self.client.get(url)
        response_with_flag = self.client.get(url, data={'include_installed': True})
        self.assertEqual(len(response_all.data), len(response_with_flag.data))

    def test_post_fail(self):
        """Test failing posts."""
        # Attempt to post a new test result without specifying required data

        url = self.get_url()

        self.post(url, data={'test': 'A test', 'result': True}, expected_code=400)

        # This one should fail (no matching test template)
        self.post(
            url,
            data={'test': 'A test', 'stock_item': 105, 'result': True},
            expected_code=400,
        )

    def test_post(self):
        """Test creation of a new test result."""
        url = self.get_url()

        item = StockItem.objects.get(pk=105)
        part = item.part

        # Create a new test template for this part
        test_template = PartTestTemplate.objects.create(
            part=part,
            test_name='Checked Steam Valve',
            description='Test to check the steam valve pressure',
        )

        # Test upload using test name (legacy method)
        data = {
            'stock_item': 105,
            'test': 'checkedsteamvalve',
            'result': False,
            'value': '150kPa',
            'notes': 'I guess there was just too much pressure?',
        }

        data = self.post(url, data, expected_code=201).data

        self.assertEqual(data['result'], False)
        self.assertEqual(data['stock_item'], 105)
        self.assertEqual(data['template'], test_template.pk)

        # Test upload using template reference
        data = {
            'stock_item': 105,
            'template': test_template.pk,
            'result': True,
            'value': '75kPa',
        }

        response = self.post(url, data, expected_code=201)

        # Check that a new test result has been created
        self.assertEqual(test_template.test_results.all().count(), 2)

        # List test results against the template
        response = self.client.get(url, data={'template': test_template.pk})

        self.assertEqual(len(response.data), 2)

        for item in response.data:
            self.assertEqual(item['template'], test_template.pk)

    def test_bulk_create(self):
        """Test bulk creation of test results against the API."""
        url = self.get_url()

        test_template = PartTestTemplate.objects.get(pk=9)
        part = test_template.part

        N = test_template.test_results.count()

        location = StockLocation.objects.filter(structural=False).first()

        stock_items = [
            StockItem.objects.create(part=part, quantity=1, location=location)
            for _ in range(10)
        ]

        # Generate data to bulk-create test results
        test_data = [
            {
                'stock_item': item.pk,
                'template': test_template.pk,
                'result': True,
                'value': f'Test value: {item.pk}',
            }
            for item in stock_items
        ]

        data = self.post(url, data=test_data, expected_code=201).data

        self.assertEqual(len(data), 10)
        self.assertEqual(test_template.test_results.count(), N + 10)

        for item in data:
            item_id = item['stock_item']
            self.assertEqual(item['template'], test_template.pk)
            self.assertEqual(item['value'], f'Test value: {item_id}')

    def test_post_bitmap(self):
        """2021-08-25.

        For some (unknown) reason, prior to fix https://github.com/inventree/InvenTree/pull/2018
        uploading a bitmap image would result in a failure.

        This test has been added to ensure that there is no regression.

        As a bonus this also tests the file-upload component
        """
        here = os.path.dirname(__file__)

        image_file = os.path.join(here, 'fixtures', 'test_image.bmp')

        with open(image_file, 'rb') as bitmap:
            data = {
                'stock_item': 105,
                'test': 'Temperature Test',
                'result': False,
                'value': '550C',
                'notes': 'I guess there was just too much heat?',
                'attachment': bitmap,
            }

            response = self.client.post(self.get_url(), data)

            self.assertEqual(response.status_code, 201)

            # Check that an attachment has been uploaded
            self.assertIsNotNone(response.data['attachment'])

    @override_settings(
        TESTING_TABLE_EVENTS=True,
        PLUGIN_TESTING_EVENTS=True,
        PLUGIN_TESTING_EVENTS_ASYNC=True,
    )
    def test_bulk_delete(self):
        """Test that the BulkDelete endpoint works for this model."""
        from django_q.models import OrmQ

        n = StockItemTestResult.objects.count()

        tests = []

        set_global_setting('ENABLE_PLUGINS_EVENTS', True)

        url = reverse('api-stock-test-result-list')

        stock_item = StockItem.objects.get(pk=1)

        # Ensure the part is marked as "testable"
        p = stock_item.part
        p.testable = True
        p.save()

        # Create a test template to record test results against
        test_template = PartTestTemplate.objects.create(
            part=p, test_name='Test Template', description='A test template for testing'
        )

        # Create some objects (via the API)
        for _ii in range(50):
            response = self.post(
                url,
                {
                    'stock_item': stock_item.pk,
                    'test': test_template.key,
                    'result': True,
                    'value': 'Test result value',
                },
            )

            self.assertEqual(response.data['template'], test_template.pk)

            tests.append(response.data['pk'])

        self.assertEqual(StockItemTestResult.objects.count(), n + 50)

        # Filter test results by part
        response = self.get(url, {'part': p.pk}, expected_code=200)
        self.assertEqual(len(response.data), 50)

        # Attempt a delete without providing items
        self.delete(url, {}, expected_code=400)

        OrmQ.objects.all().delete()

        # Now, let's delete all the newly created items with a single API request
        response = self.delete(
            url,
            {'items': tests},
            expected_code=200,
            max_query_count=100,
            benchmark=True,
            max_query_time=0.5,
        )

        self.assertEqual(StockItemTestResult.objects.count(), n)

        self.assertGreaterEqual(OrmQ.objects.count(), len(tests))

        # Ensure that an associated 'deleted' event has been offloaded
        for test in tests:
            self.assertIsNotNone(
                findOffloadedEvent(
                    'stock_stockitemtestresult.deleted', matching_kwargs={'id': test}
                )
            )

        set_global_setting('ENABLE_PLUGINS_EVENTS', False)

    def test_value_choices(self):
        """Test that the 'value' field is correctly validated."""
        url = reverse('api-stock-test-result-list')

        test_template = PartTestTemplate.objects.first()
        assert test_template

        test_template.choices = 'AA, BB, CC'
        test_template.save()

        stock_item = StockItem.objects.create(
            part=test_template.part, quantity=1, location=StockLocation.objects.first()
        )

        # Create result with invalid choice
        response = self.post(
            url,
            {
                'template': test_template.pk,
                'stock_item': stock_item.pk,
                'result': True,
                'value': 'DD',
            },
            expected_code=400,
        )

        self.assertIn('Invalid value for this test', str(response.data['value']))

        # Create result with valid choice
        response = self.post(
            url,
            {
                'template': test_template.pk,
                'stock_item': stock_item.pk,
                'result': True,
                'value': 'BB',
            },
            expected_code=201,
        )

        # Create result with unrestricted choice
        test_template.choices = ''
        test_template.save()

        response = self.post(
            url,
            {
                'template': test_template.pk,
                'stock_item': stock_item.pk,
                'result': False,
                'value': '12345',
            },
            expected_code=201,
        )

    def test_output_options(self):
        """Test output options for single item retrieval."""
        self.run_output_test(
            reverse('api-stock-test-result-detail', kwargs={'pk': 1}),
            ['user_detail', 'template_detail'],
        )


class StockAssignTest(StockAPITestCase):
    """Unit tests for the stock assignment API endpoint, where stock items are manually assigned to a customer."""

    URL = reverse('api-stock-assign')

    def test_invalid(self):
        """Test invalid assign."""
        # Test with empty data
        response = self.post(self.URL, data={}, expected_code=400)

        self.assertIn('This field is required', str(response.data['items']))
        self.assertIn('This field is required', str(response.data['customer']))

        # Test with an invalid customer
        response = self.post(self.URL, data={'customer': 999}, expected_code=400)

        self.assertIn('object does not exist', str(response.data['customer']))

        # Test with a company which is *not* a customer
        response = self.post(self.URL, data={'customer': 3}, expected_code=400)

        self.assertIn('company is not a customer', str(response.data['customer']))

        # Test with an empty items list
        response = self.post(
            self.URL, data={'items': [], 'customer': 4}, expected_code=400
        )

        self.assertIn('A list of stock items must be provided', str(response.data))

        stock_item = StockItem.objects.create(
            part=part.models.Part.objects.get(pk=1),
            status=StockStatus.DESTROYED.value,
            quantity=5,
        )

        response = self.post(
            self.URL,
            data={'items': [{'item': stock_item.pk}], 'customer': 4},
            expected_code=400,
        )

        self.assertIn('Item must be in stock', str(response.data['items'][0]))

    def test_valid(self):
        """Test valid assign."""
        stock_items = []

        for i in range(5):
            stock_item = StockItem.objects.create(
                part=part.models.Part.objects.get(pk=25), quantity=i + 5
            )

            stock_items.append({'item': stock_item.pk})

        customer = company.models.Company.objects.get(pk=4)

        self.assertEqual(customer.assigned_stock.count(), 0)

        response = self.post(
            self.URL, data={'items': stock_items, 'customer': 4}, expected_code=201
        )

        self.assertEqual(response.data['customer'], 4)

        # 5 stock items should now have been assigned to this customer
        self.assertEqual(customer.assigned_stock.count(), 5)


class StockMergeTest(StockAPITestCase):
    """Unit tests for merging stock items via the API."""

    URL = reverse('api-stock-merge')

    @classmethod
    def setUpTestData(cls):
        """Setup for all tests."""
        super().setUpTestData()

        cls.part = part.models.Part.objects.get(pk=25)
        cls.loc = StockLocation.objects.get(pk=1)
        cls.sp_1 = company.models.SupplierPart.objects.get(pk=100)
        cls.sp_2 = company.models.SupplierPart.objects.get(pk=101)

        cls.item_1 = StockItem.objects.create(
            part=cls.part, supplier_part=cls.sp_1, quantity=100
        )

        cls.item_2 = StockItem.objects.create(
            part=cls.part, supplier_part=cls.sp_2, quantity=100
        )

        cls.item_3 = StockItem.objects.create(
            part=cls.part, supplier_part=cls.sp_2, quantity=50
        )

    def test_missing_data(self):
        """Test responses which are missing required data."""
        # Post completely empty

        data = self.post(self.URL, {}, expected_code=400).data

        self.assertIn('This field is required', str(data['items']))
        self.assertIn('This field is required', str(data['location']))

        # Post with a location and empty items list
        data = self.post(self.URL, {'items': [], 'location': 1}, expected_code=400).data

        self.assertIn('At least two stock items', str(data))

    def test_invalid_data(self):
        """Test responses which have invalid data."""
        # Serialized stock items should be rejected
        data = self.post(
            self.URL,
            {'items': [{'item': 501}, {'item': 502}], 'location': 1},
            expected_code=400,
        ).data

        self.assertIn('Serialized stock cannot be merged', str(data))

        # Prevent item duplication

        data = self.post(
            self.URL,
            {'items': [{'item': 11}, {'item': 11}], 'location': 1},
            expected_code=400,
        ).data

        self.assertIn('Duplicate stock items', str(data))

        # Check for mismatching stock items
        data = self.post(
            self.URL,
            {'items': [{'item': 1234}, {'item': 11}], 'location': 1},
            expected_code=400,
        ).data

        self.assertIn('Stock items must refer to the same part', str(data))

        # Check for mismatching supplier parts
        payload = {
            'items': [{'item': self.item_1.pk}, {'item': self.item_2.pk}],
            'location': 1,
        }

        data = self.post(self.URL, payload, expected_code=400).data

        self.assertIn('Stock items must refer to the same supplier part', str(data))

    def test_valid_merge(self):
        """Test valid merging of stock items."""
        # Check initial conditions
        n = StockItem.objects.filter(part=self.part).count()
        self.assertEqual(self.item_1.quantity, 100)

        payload = {
            'items': [
                {'item': self.item_1.pk},
                {'item': self.item_2.pk},
                {'item': self.item_3.pk},
            ],
            'location': 1,
            'allow_mismatched_suppliers': True,
        }

        self.post(self.URL, payload, expected_code=201)

        self.item_1.refresh_from_db()

        # Stock quantity should have been increased!
        self.assertEqual(self.item_1.quantity, 250)

        # Total number of stock items has been reduced!
        self.assertEqual(StockItem.objects.filter(part=self.part).count(), n - 2)

    def add_parameters(self, item, **values):
        """Add parameters to the provided stock item."""
        for name, data in values.items():
            template, _created = ParameterTemplate.objects.get_or_create(
                name=name,
                defaults={
                    'units': 'm' if name == 'Length' else '',
                    'unique': ParameterTemplate.UniqueOptions.GLOBAL
                    if name == 'Asset'
                    else ParameterTemplate.UniqueOptions.NONE,
                },
            )
            Parameter.objects.create(
                template=template,
                model_type=StockItem.get_content_type(),
                model_id=item.pk,
                data=data,
            )

    def merge(self, expected_code=201, **options):
        """Merge the stock items (into the first item)."""
        return self.post(
            self.URL,
            {
                'items': [
                    {'item': item.pk}
                    for item in [self.item_1, self.item_2, self.item_3]
                ],
                'location': 1,
                'allow_mismatched_suppliers': True,
                **options,
            },
            expected_code=expected_code,
        ).data

    def test_merge_parameters(self):
        """Parameters which the target item does not have are added to it."""
        self.add_parameters(self.item_1, Colour='Red', Length='1 m')
        # Equivalent values do not conflict
        self.add_parameters(self.item_2, Colour='Red', Length='100 cm', Asset='A-1')
        self.add_parameters(self.item_3, Grade='B')

        # No override required, as there are no conflicts
        self.merge()

        self.assertEqual(
            self.item_1.parameters_map(),
            {'Colour': 'Red', 'Length': '1 m', 'Asset': 'A-1', 'Grade': 'B'},
        )

        # No parameters remain for the items which have been deleted
        self.assertEqual(
            Parameter.objects.filter(
                model_type=StockItem.get_content_type(),
                model_id__in=[self.item_2.pk, self.item_3.pk],
            ).count(),
            0,
        )

    def test_merge_conflicting_parameters(self):
        """Conflicting parameters block the merge, unless overridden."""
        self.add_parameters(self.item_1, Colour='Red', Length='1 m')
        self.add_parameters(self.item_2, Colour='Blue', Length='1 m', Grade='B')

        for options in [{}, {'allow_mismatched_parameters': False}]:
            data = self.merge(expected_code=400, **options)
            self.assertIn('conflicting parameters: Colour', str(data))

        # Nothing has changed
        self.item_1.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 100)
        self.assertEqual(self.item_1.parameters_list.count(), 2)
        self.assertEqual(self.item_2.parameters_list.count(), 3)

        self.merge(allow_mismatched_parameters=True)

        # The target item retains its own parameters
        self.item_1.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 250)
        self.assertEqual(
            self.item_1.parameters_map(),
            {'Colour': 'Red', 'Length': '1 m', 'Grade': 'B'},
        )

    def test_merge_conflict_between_sources(self):
        """Merged items may conflict with each other, but not with the target item."""
        self.add_parameters(self.item_2, Colour='Blue')
        self.add_parameters(self.item_3, Colour='Green')

        data = self.merge(expected_code=400)
        self.assertIn('conflicting parameters: Colour', str(data))

        # If overridden, the first item takes precedence
        self.merge(allow_mismatched_parameters=True)
        self.assertEqual(self.item_1.parameters_map(), {'Colour': 'Blue'})

    def add_test_result(self, item, name, value):
        """Record a test result against the provided stock item."""
        part.models.Part.objects.filter(pk=item.part.pk).update(testable=True)
        item.part.refresh_from_db()
        item.add_test_result(test_name=name, value=value)

    def test_merge_test_results(self):
        """Test results which would be lost block the merge, unless overridden."""
        # Results recorded against the first item are retained, so do not block the merge
        self.add_test_result(self.item_1, 'Voltage', '5V')
        self.add_test_result(self.item_3, 'Current', '1A')

        for options in [{}, {'discard_test_results': False}]:
            data = self.merge(expected_code=400, **options)
            self.assertIn('Current', str(data['discard_test_results']))
            self.assertNotIn('Voltage', str(data['discard_test_results']))

        # Nothing has changed
        self.item_1.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 100)
        self.assertEqual(self.item_3.test_results.count(), 1)

        self.merge(discard_test_results=True)

        self.item_1.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 250)
        self.assertEqual(self.item_1.test_results.get().value, '5V')
        self.assertFalse(StockItem.objects.filter(pk=self.item_3.pk).exists())

    def test_merge_target_test_results(self):
        """Test results recorded against the first item do not block the merge."""
        self.add_test_result(self.item_1, 'Voltage', '5V')
        self.merge()
        self.assertEqual(self.item_1.test_results.count(), 1)

    def test_merge_identical_test_results(self):
        """Test results which were copied from the target item do not block the merge."""
        self.add_test_result(self.item_1, 'Voltage', '5V')
        child = self.item_1.splitStock(10, None, self.user)
        self.assertEqual(child.test_results.count(), 1)

        payload = {
            'items': [{'item': self.item_1.pk}, {'item': child.pk}],
            'location': 1,
        }

        # A further result, for the same test, has been recorded against the child item
        self.add_test_result(child, 'Voltage', '4V')
        data = self.post(self.URL, payload, expected_code=400).data
        self.assertIn('Voltage', str(data['discard_test_results']))

        child.test_results.filter(value='4V').delete()
        self.post(self.URL, payload, expected_code=201)

        self.item_1.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 100)
        self.assertEqual(self.item_1.test_results.count(), 1)

    def test_transfer_merge_test_results(self):
        """Test results are never discarded when merging stock on transfer."""
        target = StockItem.objects.create(
            part=self.part, supplier_part=self.sp_1, quantity=5, location=self.loc
        )
        self.add_test_result(self.item_1, 'Voltage', '5V')

        def transfer(quantity):
            self.post(
                reverse('api-stock-transfer'),
                {
                    'items': [
                        {'pk': self.item_1.pk, 'quantity': quantity, 'merge': True}
                    ],
                    'location': self.loc.pk,
                },
                expected_code=201,
            )
            self.item_1.refresh_from_db()
            target.refresh_from_db()
            self.assertEqual(self.item_1.test_results.count(), 1)
            self.assertEqual(target.test_results.count(), 0)

        # A partial quantity is merged, as the original item retains the test result
        transfer(40)
        self.assertEqual(self.item_1.quantity, 60)
        self.assertEqual(target.quantity, 45)

        # The entire item is not merged, as the test result would be lost
        transfer(60)
        self.assertEqual(self.item_1.quantity, 60)
        self.assertEqual(self.item_1.location, self.loc)
        self.assertEqual(target.quantity, 45)

    def test_return_merge_test_results(self):
        """Test results are never discarded when merging stock on return."""
        self.item_1.location = self.loc
        self.item_1.save()

        customer = company.models.Company.objects.filter(is_customer=True).first()
        child = self.item_1.allocateToCustomer(customer, quantity=30, user=self.user)
        self.add_test_result(child, 'Voltage', '5V')

        # A partial quantity is merged, as the child item retains the test result
        child.return_to_stock(self.loc, user=self.user, quantity=10, merge=True)
        self.item_1.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 80)
        self.assertEqual(child.quantity, 20)
        self.assertEqual(child.test_results.count(), 1)

        # The entire item is returned, but not merged
        child.return_to_stock(self.loc, user=self.user, merge=True)
        self.item_1.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(self.item_1.quantity, 80)
        self.assertEqual(child.location, self.loc)
        self.assertIsNone(child.customer)
        self.assertEqual(child.test_results.count(), 1)

    def test_merge_attachments(self):
        """All attachments are moved to the target item."""
        from audit.models import AuditLogEntry

        for item in [self.item_1, self.item_2, self.item_3]:
            item.create_attachment(
                # Each item has a file with the same name
                attachment=ContentFile(f'File {item.pk}'.encode(), name='report.txt'),
                comment=f'File {item.pk}',
            )

        self.item_2.create_attachment(link='https://example.com', comment='Link')

        expected = {
            attachment.pk: (attachment.comment, attachment.attachment.name)
            for item in [self.item_1, self.item_2, self.item_3]
            for attachment in item.attachments
        }
        self.assertEqual(len(expected), 4)

        self.merge()

        self.assertFalse(
            StockItem.objects.filter(pk__in=[self.item_2.pk, self.item_3.pk]).exists()
        )

        # The existing attachments are retained, and now linked to the target item
        attachments = list(self.item_1.attachments)
        self.assertEqual(
            {a.pk: (a.comment, a.attachment.name) for a in attachments}, expected
        )

        # The uploaded files have not been deleted, or mixed up
        for attachment in attachments:
            if attachment.attachment:
                with default_storage.open(attachment.attachment.name) as f:
                    self.assertEqual(f.read().decode(), attachment.comment)

            # Each attachment is available via the API
            data = self.get(
                reverse('api-attachment-detail', kwargs={'pk': attachment.pk})
            ).data
            self.assertEqual(data['model_id'], self.item_1.pk)

        # Moving the attachment is recorded in the audit log
        moved = next(a for a in attachments if a.comment == 'Link')
        entry = AuditLogEntry.objects.get_for_object(moved).first()
        self.assertEqual(entry.changes['model_id'], [self.item_2.pk, self.item_1.pk])

    def test_merge_blocked_attachments(self):
        """Attachments are not moved if the merge is blocked."""
        self.add_parameters(self.item_1, Colour='Red')
        self.add_parameters(self.item_2, Colour='Blue')
        self.item_2.create_attachment(link='https://example.com')

        self.merge(expected_code=400)
        self.item_1.merge_stock_items(
            [self.item_2], user=self.user, allow_mismatched_suppliers=True
        )

        self.assertEqual(self.item_1.attachments.count(), 0)
        self.assertEqual(self.item_2.attachments.count(), 1)

    def test_transfer_merge_attachments(self):
        """Attachments are moved only if the entire item is merged on transfer."""
        target = StockItem.objects.create(
            part=self.part, supplier_part=self.sp_1, quantity=5, location=self.loc
        )
        self.item_1.create_attachment(link='https://example.com')

        # (quantity, expected attachments: source, target)
        for quantity, n_source, n_target in [(40, 1, 0), (60, 0, 1)]:
            self.post(
                reverse('api-stock-transfer'),
                {
                    'items': [
                        {'pk': self.item_1.pk, 'quantity': quantity, 'merge': True}
                    ],
                    'location': self.loc.pk,
                },
                expected_code=201,
            )
            self.assertEqual(self.item_1.attachments.count(), n_source)
            self.assertEqual(target.attachments.count(), n_target)

        target.refresh_from_db()
        self.assertEqual(target.quantity, 105)
        self.assertFalse(StockItem.objects.filter(pk=self.item_1.pk).exists())

    def test_return_merge_attachments(self):
        """Attachments are moved when stock is merged on return."""
        self.item_1.location = self.loc
        self.item_1.save()

        customer = company.models.Company.objects.filter(is_customer=True).first()
        child = self.item_1.allocateToCustomer(customer, quantity=30, user=self.user)
        child.create_attachment(link='https://example.com')

        child.return_to_stock(self.loc, user=self.user, merge=True)

        self.assertFalse(StockItem.objects.filter(pk=child.pk).exists())
        self.assertEqual(self.item_1.attachments.count(), 1)

    def test_internal_merge(self):
        """Conflicting parameters are checked when merging outside of the merge endpoint."""
        self.add_parameters(self.item_2, Colour='Blue')
        self.add_parameters(self.item_3, Colour='Green')

        # The merge is refused
        self.item_2.merge_stock_items([self.item_3], user=self.user)
        self.assertTrue(StockItem.objects.filter(pk=self.item_3.pk).exists())

        with self.assertRaises(ValidationError):
            self.item_2.merge_stock_items(
                [self.item_3], user=self.user, raise_error=True
            )


class StockMetadataAPITest(InvenTreeAPITestCase):
    """Unit tests for the various metadata endpoints of API."""

    fixtures = [
        'category',
        'part',
        'test_templates',
        'bom',
        'company',
        'location',
        'supplier_part',
        'stock',
        'stock_tests',
    ]

    roles = ['stock.change', 'stock_location.change']

    def metatester(self, raw_url: str, model):
        """Generic tester."""
        modeldata = model.objects.first()

        # Useless test unless a model object is found
        self.assertIsNotNone(modeldata)

        url = raw_url.format(pk=modeldata.pk)

        # Metadata is initially null
        self.assertIsNone(modeldata.metadata)

        numstr = f'12{len(raw_url)}'
        target_key = f'abc-{numstr}'
        target_value = f'xyz-{raw_url}-{numstr}'

        # Create / update metadata entry (first try via old addresses)
        data = {'metadata': {target_key: target_value}}
        rsp = self.patch(url, data, expected_code=301)
        self.patch(rsp.url, data, expected_code=200)

        # Refresh and check that metadata has been updated
        modeldata.refresh_from_db()
        self.assertEqual(modeldata.get_metadata(target_key), target_value)

    def test_metadata(self):
        """Test all endpoints."""
        for raw_url, model in {
            '/api/stock/location/{pk}/metadata/': StockLocation,
            '/api/stock/test/{pk}/metadata/': StockItemTestResult,
            '/api/stock/{pk}/metadata/': StockItem,
        }.items():
            self.metatester(raw_url, model)


class StockApiPerformanceTest(StockAPITestCase, InvenTreeAPIPerformanceTestCase):
    """Performance tests for the Stock API."""

    @pytest.mark.django_db
    @pytest.mark.benchmark
    def test_api_stock_list(self):
        """Test that Stock API queries are performant."""
        url = reverse('api-stock-list')
        response = self.get(url, expected_code=200)
        self.assertGreater(len(response.data), 13)


class StockAdjustRoleTest(StockAPITestCase):
    """Stock adjustment endpoints must require the 'stock.change' role.

    These endpoints use plain serializers, so the required role is declared
    explicitly via 'role_required'. Previously only the Django 'add' model
    permission was checked, so users with 'change' (but not 'add') were rejected.
    """

    roles = ['stock.view']

    ENDPOINTS = [
        'api-stock-count',
        'api-stock-add',
        'api-stock-remove',
        'api-stock-transfer',
        'api-stock-return',
        'api-stock-change-status',
        'api-stock-merge',
        'api-stock-assign',
    ]

    def test_adjust_requires_change(self):
        """Stock adjustments require 'change', and do not require 'add'."""
        item = StockItem.objects.get(pk=1234)
        quantity = item.quantity
        data = {'items': [{'pk': item.pk, 'quantity': 1}]}

        for name in self.ENDPOINTS:
            self.post(reverse(name), data, expected_code=403, msg=name)

        item.refresh_from_db()
        self.assertEqual(item.quantity, quantity)

        # Grant 'change' only (no 'add')
        self.assignRole('stock.change')
        self.assertFalse(self.group.rule_sets.get(name='stock').can_add)

        self.post(reverse('api-stock-count'), data, expected_code=201)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 1)
