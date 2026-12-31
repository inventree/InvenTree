"""Unit tests for the BuildOrder API."""

from datetime import datetime, timedelta
from typing import Optional

import django.core.exceptions as django_exceptions
from django.db import connection
from django.db.models import F, Sum
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from django_q.models import OrmQ
from rest_framework import status

from audit.models import AuditLogEntry
from build.models import Build, BuildItem, BuildLine, generate_next_build_reference
from build.status_codes import BuildStatus
from common.models import Note
from common.settings import set_global_setting
from InvenTree.unit_test import (
    InvenTreeAPITestCase,
    stock_events,
    stock_history,
    stock_history_count,
)
from part.models import BomItem, BomItemSubstitute, Part, PartTestTemplate
from stock.events import StockEvents
from stock.models import StockItem, StockLocation, StockSortOrder
from stock.status_codes import StockHistoryCode, StockStatus


class TestBuildAPI(InvenTreeAPITestCase):
    """Series of tests for the Build DRF API.

    - Tests for Build API
    - Tests for BuildItem API
    """

    fixtures = ['category', 'part', 'location', 'bom', 'build', 'build_line', 'stock']

    roles = ['build.change', 'build.add', 'build.delete']

    def test_get_build_list(self):
        """Test that we can retrieve list of build objects."""
        url = reverse('api-build-list')

        response = self.get(url, expected_code=200)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertEqual(len(response.data), 5)

        # Filter query by build status
        response = self.get(
            url, {'status': BuildStatus.COMPLETE.value}, expected_code=200
        )

        self.assertEqual(len(response.data), 4)

        # Filter by "active" status
        response = self.get(url, {'active': True}, expected_code=200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], 1)

        response = self.get(url, {'active': False}, expected_code=200)
        self.assertEqual(len(response.data), 4)

        # Filter by 'part' status
        response = self.get(url, {'part': 25}, expected_code=200)
        self.assertEqual(len(response.data), 1)

        # Filter by an invalid part
        response = self.get(url, {'part': 99999}, expected_code=400)
        self.assertIn('Select a valid choice', str(response.data))

        # Get a certain reference
        response = self.get(url, {'reference': 'BO-0001'}, expected_code=200)
        self.assertEqual(len(response.data), 1)

        # Get a certain reference
        response = self.get(url, {'reference': 'BO-9999XX'}, expected_code=200)
        self.assertEqual(len(response.data), 0)

        # Filter by 'issued_by'
        response = self.get(url)

        build = Build.objects.first()

        build.issued_by = self.user
        build.save()

        response = self.get(url, {'issued_by': self.user.pk}, expected_code=200)

        self.assertEqual(len(response.data), 1)

        item = response.data[0]

        self.assertEqual(item['pk'], build.pk)
        self.assertEqual(item['issued_by'], self.user.pk)

    def test_get_build_item_list(self):
        """Test retrieving BuildItem list and applying filters like 'part' and 'output'."""
        url = reverse('api-build-item-list')

        #   Retrieve the full list of BuildItem objects
        response = self.get(url, expected_code=200)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

        #  Filter by part ID (only items for part ID=1 expected)
        response = self.get(url, {'part': '1'}, expected_code=200)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

        # Filter: output=null (install_into=None)
        response = self.get(url, {'output': 'null'}, expected_code=200)
        ids = [item['pk'] for item in response.data]
        self.assertIn(1, ids)
        self.assertNotIn(2, ids)

        #  Filter: output=<id> (install_into specific ID)
        response = self.get(url, {'output': 100}, expected_code=200)
        ids = [item['pk'] for item in response.data]
        self.assertIn(2, ids)
        self.assertNotIn(1, ids)

        # test output options
        # Test cases: (parameter_name, response_field_name)
        test_cases = [
            ('part_detail', 'part_detail'),
            ('location_detail', 'location_detail'),
            ('stock_detail', 'stock_item_detail'),
            ('build_detail', 'build_detail'),
        ]

        for param, field in test_cases:
            # Test with parameter set to 'true'
            response = self.get(url, {param: 'true'}, expected_code=200)
            self.assertIn(field, response.data[0])

            # Test with parameter set to 'false'
            response = self.get(url, {param: 'false'}, expected_code=200)
            self.assertNotIn(field, response.data[0])


class BuildAPITest(InvenTreeAPITestCase):
    """Series of tests for the Build DRF API."""

    fixtures = ['category', 'part', 'location', 'bom', 'build', 'build_line', 'stock']

    # Required roles to access Build API endpoints
    roles = ['build.change', 'build.add']


class BuildTest(BuildAPITest):
    """Unit testing for the build complete API endpoint."""

    def setUp(self):
        """Basic setup for this test suite."""
        super().setUp()

        self.build = Build.objects.get(pk=1)

        self.url = reverse('api-build-output-complete', kwargs={'pk': self.build.pk})

    def test_invalid(self):
        """Test with invalid data."""
        # Test with an invalid build ID
        self.post(
            reverse('api-build-output-complete', kwargs={'pk': 99999}),
            {},
            expected_code=404,
        )

        data = self.post(self.url, {}, expected_code=400).data

        self.assertIn('This field is required', str(data['outputs']))
        self.assertIn('This field is required', str(data['location']))

        # Test with an invalid location
        data = self.post(
            self.url, {'outputs': [], 'location': 999999}, expected_code=400
        ).data

        self.assertIn('Invalid pk', str(data['location']))

        data = self.post(
            self.url, {'outputs': [], 'location': 1}, expected_code=400
        ).data

        self.assertIn('A list of build outputs must be provided', str(data))

        stock_item = StockItem.objects.create(part=self.build.part, quantity=100)

        post_data = {'outputs': [{'output': stock_item.pk}], 'location': 1}

        # Post with a stock item that does not match the build
        data = self.post(self.url, post_data, expected_code=400).data

        self.assertIn(
            'Build output does not match the parent build', str(data['outputs'][0])
        )

        # Now, ensure that the stock item *does* match the build
        stock_item.build = self.build
        stock_item.save()

        data = self.post(self.url, post_data, expected_code=400).data

        self.assertIn(
            'This build output has already been completed',
            str(data['outputs'][0]['output']),
        )

    def test_part_read_only_on_update(self):
        """The 'part' field cannot be changed on an existing build order."""
        self.assignRole('build.change')

        url = reverse('api-build-detail', kwargs={'pk': self.build.pk})

        other_part = (
            Part.objects.filter(assembly=True).exclude(pk=self.build.part.pk).first()
        )

        self.assertIsNotNone(other_part)

        # Attempting to change the 'part' field is silently ignored
        self.patch(url, {'part': other_part.pk}, expected_code=200)

        self.build.refresh_from_db()
        self.assertNotEqual(self.build.part.pk, other_part.pk)

    def test_complete(self):
        """Test build order completion."""
        # Initially, build should not be able to be completed
        self.assertFalse(self.build.can_complete)

        # We start without any outputs assigned against the build
        self.assertEqual(self.build.incomplete_outputs.count(), 0)

        # Create some more build outputs
        for _ in range(10):
            self.build.create_build_output(10)

        # Check that we are in a known state
        self.assertEqual(self.build.incomplete_outputs.count(), 10)
        self.assertEqual(self.build.incomplete_count, 100)
        self.assertEqual(self.build.completed, 0)

        # We shall complete 4 of these outputs
        outputs = self.build.incomplete_outputs.all()

        # TODO: (2025-07-15) Try to optimize this API query to reduce DB hits
        self.post(
            self.url,
            {
                'outputs': [{'output': output.pk} for output in outputs],
                'location': 1,
                'status': StockStatus.ATTENTION.value,
            },
            expected_code=200,
            max_query_count=450,
        )

        self.assertEqual(self.build.incomplete_outputs.count(), 0)

        # And there should be 10 completed outputs
        outputs = self.build.complete_outputs
        self.assertEqual(outputs.count(), 10)

        for output in outputs:
            self.assertFalse(output.is_building)
            self.assertEqual(output.build, self.build)

        self.build.refresh_from_db()
        self.assertEqual(self.build.completed, 100)

        # Try to complete the build (it should fail)
        finish_url = reverse('api-build-finish', kwargs={'pk': self.build.pk})

        response = self.post(finish_url, {}, expected_code=400)

        self.assertIn('accept_unallocated', response.data)

        # Accept unallocated stock
        self.post(finish_url, {'accept_unallocated': True}, expected_code=201)

        self.build.refresh_from_db()

        # Build should have been marked as complete
        self.assertTrue(self.build.is_complete)

    def test_cancel(self):
        """Test that we can cancel a BuildOrder via the API.

        - First test that all stock is returned to stock
        - Second test that stock is consumed by the build order
        """

        def make_new_build(ref):
            """Make a new build order, and allocate stock to it."""
            data = self.post(
                reverse('api-build-list'),
                {'part': 100, 'quantity': 10, 'title': 'Test build', 'reference': ref},
                expected_code=201,
            ).data

            build = Build.objects.get(pk=data['pk'])

            build.auto_allocate_stock()

            self.assertGreater(build.build_lines.count(), 0)

            return build

        bo = make_new_build('BO-12345')

        url = reverse('api-build-cancel', kwargs={'pk': bo.pk})

        self.assertEqual(bo.status, BuildStatus.PENDING)

        self.post(url, {}, expected_code=201)

        bo.refresh_from_db()

        self.assertEqual(bo.status, BuildStatus.CANCELLED)

        # No items were "consumed" by this build
        self.assertEqual(bo.consumed_stock.count(), 0)

        # Make another build, this time we will *consume* the allocated stock
        bo = make_new_build('BO-12346')

        url = reverse('api-build-cancel', kwargs={'pk': bo.pk})

        self.post(url, {'remove_allocated_stock': True}, expected_code=201)

        bo.refresh_from_db()

        self.assertEqual(bo.status, BuildStatus.CANCELLED)

        # This time, there should be *consumed* stock
        self.assertGreater(bo.consumed_stock.count(), 0)

    def test_delete(self):
        """Test that we can delete a BuildOrder via the API."""
        bo = Build.objects.get(pk=1)

        url = reverse('api-build-detail', kwargs={'pk': bo.pk})

        # At first we do not have the required permissions
        self.delete(url, expected_code=403)

        self.assignRole('build.delete')

        # As build is currently not 'cancelled', it cannot be deleted
        self.delete(url, expected_code=400)

        bo.status = BuildStatus.CANCELLED.value
        bo.save()

        # Now, we should be able to delete
        self.delete(url, expected_code=204)

        with self.assertRaises(Build.DoesNotExist):
            Build.objects.get(pk=1)

    def test_create_output_batch_code_max_length(self):
        """Test that an overly long batch code is rejected with a validation error."""
        url = reverse('api-build-output-create', kwargs={'pk': 1})

        max_length = int(StockItem._meta.get_field('batch').max_length)

        response = self.post(
            url,
            {'quantity': 1, 'batch_code': 'x' * (max_length + 1)},
            expected_code=400,
        )

        self.assertIn(
            f'Ensure this field has no more than {max_length} characters',
            str(response.data['batch_code']),
        )

    def test_create_delete_output(self):
        """Test that we can create and delete build outputs via the API."""
        self.assignRole('build.delete')

        bo = Build.objects.get(pk=1)

        n_outputs = bo.output_count

        create_url = reverse('api-build-output-create', kwargs={'pk': 1})

        # Attempt to create outputs with invalid data
        response = self.post(
            create_url, {'quantity': 'not a number'}, expected_code=400
        )

        self.assertIn('A valid number is required', str(response.data))

        for q in [-100, -10.3, 0]:
            response = self.post(create_url, {'quantity': q}, expected_code=400)

            if q == 0:
                self.assertIn('Quantity must be greater than zero', str(response.data))
            else:
                self.assertIn(
                    'Ensure this value is greater than or equal to 0',
                    str(response.data),
                )

        # Mark the part being built as 'trackable' (requires integer quantity)
        bo.part.trackable = True
        bo.part.save()

        response = self.post(create_url, {'quantity': 12.3}, expected_code=400)

        self.assertIn(
            'Integer quantity required for trackable parts', str(response.data)
        )

        # Erroneous serial numbers
        response = self.post(
            create_url,
            {'quantity': 5, 'serial_numbers': '1, 2, 3, 4, 5, 6', 'batch': 'my-batch'},
            expected_code=400,
        )

        self.assertIn(
            'Number of unique serial numbers (6) must match quantity (5)',
            str(response.data),
        )

        # At this point, no new build outputs should have been created
        self.assertEqual(n_outputs, bo.output_count)

        # Now, create with *good* data
        self.post(
            create_url,
            {'quantity': 5, 'serial_numbers': '1, 2, 3, 4, 5', 'batch': 'my-batch'},
            expected_code=201,
        )

        # 5 new outputs have been created
        self.assertEqual(n_outputs + 5, bo.output_count)

        # Attempt to create with identical serial numbers
        response = self.post(
            create_url, {'quantity': 3, 'serial_numbers': '1-3'}, expected_code=400
        )

        self.assertIn(
            'The following serial numbers already exist or are invalid : 1,2,3',
            str(response.data),
        )

        # Double check no new outputs have been created
        self.assertEqual(n_outputs + 5, bo.output_count)

        # Now, let's delete each build output individually via the API
        outputs = bo.build_outputs.all()

        # Assert that each output is currently in production
        for output in outputs:
            self.assertTrue(output.is_building)

        delete_url = reverse('api-build-output-delete', kwargs={'pk': 1})

        response = self.post(delete_url, {'outputs': []}, expected_code=400)

        self.assertIn('A list of build outputs must be provided', str(response.data))

        # Mark 1 build output as complete
        bo.complete_build_output(outputs[0], self.user)

        self.assertEqual(n_outputs + 5, bo.output_count)
        self.assertEqual(1, bo.complete_count)

        # Delete all outputs at once
        # Note: One has been completed, so this should fail!
        response = self.post(
            delete_url,
            {'outputs': [{'output': output.pk} for output in outputs]},
            expected_code=400,
        )

        self.assertIn(
            'This build output has already been completed', str(response.data)
        )

        # No change to the build outputs
        self.assertEqual(n_outputs + 5, bo.output_count)
        self.assertEqual(1, bo.complete_count)

        # Let's delete 2 build outputs
        self.post(
            delete_url,
            {'outputs': [{'output': output.pk} for output in outputs[1:3]]},
            expected_code=200,
        )

        # Two build outputs have been removed
        self.assertEqual(n_outputs + 3, bo.output_count)
        self.assertEqual(1, bo.complete_count)

        # Tests for BuildOutputComplete serializer
        complete_url = reverse('api-build-output-complete', kwargs={'pk': 1})

        # Let's mark the remaining outputs as complete
        response = self.post(
            complete_url, {'outputs': [], 'location': 4}, expected_code=400
        )

        self.assertIn('A list of build outputs must be provided', str(response.data))

        for output in outputs[3:]:
            output.refresh_from_db()
            self.assertTrue(output.is_building)

        self.post(
            complete_url,
            {
                'outputs': [{'output': output.pk} for output in outputs[3:]],
                'location': 4,
            },
            expected_code=200,
        )

        # Check that the outputs have been completed
        self.assertEqual(3, bo.complete_count)

        for output in outputs[3:]:
            output.refresh_from_db()
            self.assertEqual(output.location.pk, 4)
            self.assertFalse(output.is_building)

        # Try again, with an output which has already been completed
        response = self.post(
            complete_url,
            {'outputs': [{'output': outputs.last().pk}]},
            expected_code=400,
        )

        self.assertIn(
            'This build output has already been completed', str(response.data)
        )

    def test_complete_build_output_structural_location(self):
        """Test that a structural location is rejected by the BuildOutputComplete API.

        Ref: this validation must happen synchronously in the serializer,
        before the completion is offloaded to the background worker.
        """
        bo = Build.objects.get(pk=1)

        # Create a new build output
        create_url = reverse('api-build-output-create', kwargs={'pk': bo.pk})
        response = self.post(create_url, {'quantity': 1}, expected_code=201)
        output = StockItem.objects.get(pk=response.data[0]['pk'])

        structural_location = StockLocation.objects.create(
            name='Structural location', structural=True
        )

        complete_url = reverse('api-build-output-complete', kwargs={'pk': bo.pk})

        response = self.post(
            complete_url,
            {'outputs': [{'output': output.pk}], 'location': structural_location.pk},
            expected_code=400,
        )

        self.assertIn(
            'Structural locations cannot be assigned stock items', str(response.data)
        )

        # None of the outputs should have been completed
        output.refresh_from_db()
        self.assertTrue(output.is_building)

    def test_download_build_orders(self):
        """Test that we can download a list of build orders via the API."""
        required_cols = [
            'Reference',
            'Build Status',
            'Completed items',
            'Batch Code',
            'Description',
            'Part',
            'Part Name',
            'ID',
            'Quantity',
        ]

        excluded_cols = ['lft', 'rght', 'tree_id', 'level', 'metadata']

        with self.export_data(reverse('api-build-list')) as data_file:
            data = self.process_csv(
                data_file,
                required_cols=required_cols,
                excluded_cols=excluded_cols,
                required_rows=Build.objects.count(),
            )

            for row in data:
                build = Build.objects.get(pk=row['ID'])

                self.assertEqual(str(build.part.pk), row['Part'])
                self.assertEqual(build.part.name, row['Part Name'])

                self.assertEqual(build.reference, row['Reference'])
                self.assertEqual(build.title, row['Description'])

    def test_create(self):
        """Test creation of new build orders via the API."""
        url = reverse('api-build-list')

        # First, we'll create a tree of part assemblies
        part_a = Part.objects.create(
            name='Part A', description='Part A description', assembly=True
        )
        part_b = Part.objects.create(
            name='Part B', description='Part B description', assembly=True
        )
        part_c = Part.objects.create(
            name='Part C', description='Part C description', assembly=True
        )

        # Create a BOM for Part A
        BomItem.objects.create(part=part_a, sub_part=part_b, quantity=5)

        # Create a BOM for Part B
        BomItem.objects.create(part=part_b, sub_part=part_c, quantity=7)

        n = Build.objects.count()

        # Create a build order for Part A, with a quantity of 10
        response = self.post(
            url,
            {
                'reference': 'BO-9876',
                'part': part_a.pk,
                'quantity': 10,
                'title': 'A build',
            },
            expected_code=201,
        )

        self.assertEqual(n + 1, Build.objects.count())

        bo = Build.objects.get(pk=response.data['pk'])

        self.assertEqual(bo.children.count(), 0)

        self.assertIsNotNone(bo.issued_by)
        self.assertEqual(bo.issued_by, self.user)

    def test_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a Build via the API.

        BuildSerializer declares its 'duplicate' options with copy_notes=True,
        so notes should be copied by default (i.e. without explicitly requesting it).
        """
        from django.contrib.contenttypes.models import ContentType

        url = reverse('api-build-list')

        part = Part.objects.create(
            name='Duplicate Notes Assembly', description='x', assembly=True
        )

        original = Build.objects.create(
            part=part, reference='BO-9001', title='Original build', quantity=5
        )

        Note.objects.create(
            model_type=ContentType.objects.get_for_model(Build),
            model_id=original.pk,
            title='Original Note',
            content='<p>Some build notes</p>',
        )

        response = self.post(
            url,
            {
                'reference': 'BO-9002',
                'part': part.pk,
                'quantity': 5,
                'title': 'Duplicate build',
                'duplicate': {'original': original.pk},
            },
            expected_code=201,
        )

        new_build = Build.objects.get(pk=response.data['pk'])
        self.assertEqual(new_build.notes.count(), 1)
        self.assertEqual(new_build.notes.first().content, '<p>Some build notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            url,
            {
                'reference': 'BO-9003',
                'part': part.pk,
                'quantity': 5,
                'title': 'Duplicate build without notes',
                'duplicate': {'original': original.pk, 'copy_notes': False},
            },
            expected_code=201,
        )
        no_notes_build = Build.objects.get(pk=response.data['pk'])
        self.assertEqual(no_notes_build.notes.count(), 0)


class BuildAllocationTest(BuildAPITest):
    """Unit tests for allocation of stock items against a build order.

    For this test, we will be using Build ID=1;

    - This points to Part 100 (see fixture data in part.yaml)
    - This Part already has a BOM with 4 items (see fixture data in bom.yaml)
    - There are no BomItem objects yet created for this build
    """

    def setUp(self):
        """Basic operation as part of test suite setup."""
        super().setUp()

        self.assignRole('build.add')
        self.assignRole('build.change')

        self.url = reverse('api-build-allocate', kwargs={'pk': 1})

        self.build = Build.objects.get(pk=1)

        # Regenerate BuildLine objects
        self.build.create_build_line_items()

        # Record number of build items which exist at the start of each test
        self.n = BuildItem.objects.count()

    def test_build_data(self):
        """Check that our assumptions about the particular BuildOrder are correct."""
        self.assertEqual(self.build.part.pk, 100)

        # There should be 4x BOM items we can use
        self.assertEqual(self.build.part.bom_items.count(), 4)

        # No items yet allocated to this build
        self.assertEqual(
            BuildItem.objects.filter(build_line__build=self.build).count(), 0
        )

    def test_get(self):
        """A GET request to the endpoint should return an error."""
        self.get(self.url, expected_code=405)

    def test_options(self):
        """An OPTIONS request to the endpoint should return information about the endpoint."""
        response = self.options(self.url, expected_code=200)

        self.assertIn(
            'API endpoint to allocate stock items to a build order', str(response.data)
        )

    def test_empty(self):
        """Test without any POST data."""
        # Initially test with an empty data set
        data = self.post(self.url, {}, expected_code=400).data

        self.assertIn('This field is required', str(data['items']))

        # Now test but with an empty items list
        data = self.post(self.url, {'items': []}, expected_code=400).data

        self.assertIn('Allocation items must be provided', str(data))

        # No new BuildItem objects have been created during this test
        self.assertEqual(self.n, BuildItem.objects.count())

    def test_missing(self):
        """Test with missing data."""
        # Missing quantity
        data = self.post(
            self.url,
            {
                'items': [
                    {
                        'build_line': 1,  # M2x4 LPHS
                        'stock_item': 2,  # 5,000 screws available
                    }
                ]
            },
            expected_code=400,
        ).data

        self.assertIn('This field is required', str(data['items'][0]['quantity']))

        # Missing bom_item
        data = self.post(
            self.url,
            {'items': [{'stock_item': 2, 'quantity': 5000}]},
            expected_code=400,
        ).data

        self.assertIn('This field is required', str(data['items'][0]['build_line']))

        # Missing stock_item
        data = self.post(
            self.url,
            {'items': [{'build_line': 1, 'quantity': 5000}]},
            expected_code=400,
        ).data

        self.assertIn('This field is required', str(data['items'][0]['stock_item']))

        # No new BuildItem objects have been created during this test
        self.assertEqual(self.n, BuildItem.objects.count())

    def test_invalid_bom_item(self):
        """Test by passing an invalid BOM item."""
        # Find the right (in this case, wrong) BuildLine instance
        si = StockItem.objects.get(pk=11)
        lines = self.build.build_lines.all()

        wrong_line = None

        for line in lines:
            if line.bom_item.sub_part.pk != si.part.pk:
                wrong_line = line
                break

        if not wrong_line:
            raise self.fail(
                'No matching BuildLine found for the given stock item'
            )  # pragma: no cover

        data = self.post(
            self.url,
            {
                'items': [
                    {'build_line': wrong_line.pk, 'stock_item': 11, 'quantity': 500}
                ]
            },
            expected_code=400,
        ).data

        self.assertIn('Selected stock item does not match BOM line', str(data))

    def test_valid_data(self):
        """Test with valid data.

        This should result in creation of a new BuildItem object
        """
        # Find the correct BuildLine
        si = StockItem.objects.get(pk=2)

        right_line = None

        for line in self.build.build_lines.all():
            if line.bom_item.sub_part.pk == si.part.pk:
                right_line = line
                break

        if not right_line:
            raise self.fail(
                'No matching BuildLine found for the given stock item'
            )  # pragma: no cover

        self.post(
            self.url,
            {
                'items': [
                    {'build_line': right_line.pk, 'stock_item': 2, 'quantity': 5000}
                ]
            },
            expected_code=201,
        )

        # A new BuildItem should have been created
        self.assertEqual(self.n + 1, BuildItem.objects.count())

        allocation = BuildItem.objects.last()
        assert allocation is not None

        self.assertEqual(allocation.quantity, 5000)
        self.assertEqual(allocation.bom_item.pk, 1)
        self.assertEqual(allocation.stock_item.pk, 2)

    def test_reallocate(self):
        """Test reallocating an existing built item with the same stock item.

        This should increment the quantity of the existing BuildItem object
        """
        # Find the correct BuildLine
        si = StockItem.objects.get(pk=2)

        right_line: Optional[BuildLine] = None
        for line in self.build.build_lines.all():
            if line.bom_item.sub_part.pk == si.part.pk:
                right_line: BuildLine = line
                break
        if not right_line:
            raise self.fail(
                'No matching BuildLine found for the given stock item'
            )  # pragma: no cover

        self.post(
            self.url,
            {
                'items': [
                    {'build_line': right_line.pk, 'stock_item': 2, 'quantity': 3000}
                ]
            },
            expected_code=201,
        )

        # A new BuildItem should have been created
        self.assertEqual(self.n + 1, BuildItem.objects.count())

        allocation = BuildItem.objects.last()
        assert allocation is not None

        self.assertEqual(allocation.quantity, 3000)
        self.assertEqual(allocation.bom_item.pk, 1)
        self.assertEqual(allocation.stock_item.pk, 2)

        # Try to allocate more than the required quantity (this should fail)
        self.post(
            self.url,
            {
                'items': [
                    {'build_line': right_line.pk, 'stock_item': 2, 'quantity': 2001}
                ]
            },
            expected_code=400,
        )

        allocation.refresh_from_db()
        self.assertEqual(allocation.quantity, 3000)

        # Try to allocate the remaining items
        self.post(
            self.url,
            {
                'items': [
                    {'build_line': right_line.pk, 'stock_item': 2, 'quantity': 2000}
                ]
            },
            expected_code=201,
        )

        allocation.refresh_from_db()
        self.assertEqual(allocation.quantity, 5000)

    def test_fractional_allocation(self):
        """Test allocation of a fractional quantity of stock items.

        Ref: https://github.com/inventree/InvenTree/issues/6508
        """
        si = StockItem.objects.get(pk=2)

        # Find line item
        line = self.build.build_lines.all().filter(bom_item__sub_part=si.part).first()

        # Test a fractional quantity when the *available* quantity is greater than 1
        si.quantity = 100
        si.save()

        self.post(
            self.url,
            {
                'items': [
                    {'build_line': line.pk, 'stock_item': si.pk, 'quantity': 0.1616}
                ]
            },
            expected_code=201,
        )

        # Test a fractional quantity when the *available* quantity is less than 1
        si = StockItem.objects.create(part=si.part, quantity=0.3159)

        self.post(
            self.url,
            {
                'items': [
                    {'build_line': line.pk, 'stock_item': si.pk, 'quantity': 0.1616}
                ]
            },
            expected_code=201,
        )

    def test_auto_allocate(self):
        """Test the allocation of tracked items against a Build."""
        N_BUILD_ITEMS = BuildItem.objects.count()

        assembly = Part.objects.create(
            name='Test Assembly',
            description='Test Assembly Description',
            assembly=True,
            trackable=True,
        )

        component = Part.objects.create(
            name='Test Component',
            description='Test Component Description',
            trackable=True,
            component=True,
        )

        # Create a BOM item for the assembly
        BomItem.objects.create(part=assembly, sub_part=component, quantity=1)

        # Create a build order for the assembly
        build = Build.objects.create(part=assembly, reference='BO-12347', quantity=10)

        serials = [str(x) for x in range(100, 110)]

        # Create serialized component items
        for sn in serials:
            StockItem.objects.create(part=component, quantity=1, serial=str(sn))

        self.assertEqual(N_BUILD_ITEMS, BuildItem.objects.count())

        # Generate build outputs via API
        url = reverse('api-build-output-create', kwargs={'pk': build.pk})

        response = self.post(
            url,
            {
                'quantity': 10,
                'serial_numbers': ', '.join(serials),
                'auto_allocate': True,
            },
            expected_code=201,
        )

        # 10 new build item objects should have been created
        self.assertEqual(N_BUILD_ITEMS + 10, BuildItem.objects.count())

        self.assertEqual(len(response.data), 10)

        # Check that the tracked items have been auto-allocated based on serial number
        for entry in response.data:
            self.assertIn(entry['serial'], serials)

            # Find the matching output
            output = StockItem.objects.filter(
                part=assembly, serial=entry['serial']
            ).first()

            self.assertIsNotNone(output)

            # Find the matching component
            c = StockItem.objects.filter(part=component, serial=entry['serial']).first()
            self.assertIsNotNone(c)

            # Find the matching BuildItem object
            bi = BuildItem.objects.filter(
                stock_item=c, quantity=1, install_into=output
            ).first()
            assert bi is not None

            self.assertIsNotNone(bi)
            self.assertEqual(bi.build, build)

    def test_auto_allocate_tracked(self):
        """Test manual auto-allocation of tracked items against a Build."""
        # Create a base assembly
        assembly = Part.objects.create(
            name='Test Assembly',
            description='Test Assembly Description',
            assembly=True,
            trackable=True,
        )

        component = Part.objects.create(
            name='Test Component',
            description='Test Component Description',
            trackable=True,
            component=True,
        )

        # Create a BOM item for the assembly
        BomItem.objects.create(part=assembly, sub_part=component, quantity=1)

        # Create a build order for the assembly
        build = Build.objects.create(part=assembly, reference='BO-12347', quantity=10)

        SN = '123456'

        # Create serialized component item
        c = StockItem.objects.create(part=component, quantity=1, serial=SN)

        N = BuildItem.objects.count()

        # Create a new build output
        response = self.post(
            reverse('api-build-output-create', kwargs={'pk': build.pk}),
            {'quantity': 1, 'serial_numbers': SN, 'auto_allocate': False},
            expected_code=201,
        )

        output = response.data[0]

        self.assertIsNotNone(output)
        self.assertIsNotNone(output['pk'])
        self.assertEqual(output['serial'], SN)

        # No new build items (allocations) have been created yet
        self.assertEqual(N, BuildItem.objects.count())

        # Let's auto-allocate via the API now
        url = reverse('api-build-auto-allocate', kwargs={'pk': build.pk})

        # Allocate only 'untracked' items - this should not allocate our tracked item
        self.post(url, data={'item_type': 'untracked'}, expected_code=200)

        self.assertEqual(N, BuildItem.objects.count())

        # Allocate 'tracked' items - this should allocate our tracked item
        self.post(url, data={'item_type': 'tracked'}, expected_code=200)

        # A new BuildItem should have been created
        self.assertEqual(N + 1, BuildItem.objects.count())

        line = build.build_lines.first()

        self.assertIsNotNone(line)
        allocations = line.allocations.filter(install_into_id=output['pk'])
        self.assertEqual(allocations.count(), 1)

        allocation = allocations.first()

        self.assertEqual(allocation.stock_item, c)
        self.assertEqual(allocation.quantity, 1)


class BuildItemTest(BuildAPITest):
    """Unit tests for build items.

    For this test, we will be using Build ID=1;

    - This points to Part 100 (see fixture data in part.yaml)
    - This Part already has a BOM with 4 items (see fixture data in bom.yaml)
    - There are no BomItem objects yet created for this build
    """

    def setUp(self):
        """Basic operation as part of test suite setup."""
        super().setUp()

        self.assignRole('build.add')
        self.assignRole('build.change')

        self.build = Build.objects.get(pk=1)

        # Regenerate BuildLine objects
        self.build.create_build_line_items()

        # Record number of build items which exist at the start of each test
        self.n = BuildItem.objects.count()

    def test_update_overallocated(self):
        """Test update of overallocated stock items."""
        si = StockItem.objects.get(pk=2)

        # Find line item
        line = self.build.build_lines.all().filter(bom_item__sub_part=si.part).first()

        # Set initial stock item quantity
        si.quantity = 100
        si.save()

        # Create build item
        bi = BuildItem(build_line=line, stock_item=si, quantity=100)
        bi.save()

        # Reduce stock item quantity
        si.quantity = 50
        si.save()

        # Reduce build item quantity
        url = reverse('api-build-item-detail', kwargs={'pk': bi.pk})

        self.patch(url, {'quantity': 50}, expected_code=200)


class BuildOverallocationTest(BuildAPITest):
    """Unit tests for over allocation of stock items against a build order.

    Using same Build ID=1 as allocation test above.
    """

    @classmethod
    def setUpTestData(cls):
        """Basic operation as part of test suite setup."""
        super().setUpTestData()

        cls.assignRole('build.add')
        cls.assignRole('build.change')

        cls.build = Build.objects.get(pk=1)
        cls.url = reverse('api-build-finish', kwargs={'pk': cls.build.pk})

        StockItem.objects.create(part=Part.objects.get(pk=50), quantity=30)

        # Keep some state for use in later assertions, and then overallocate
        cls.state = {}
        cls.allocation = {}

        items_to_create = []

        for idx, build_line in enumerate(cls.build.build_lines.all()):
            required = build_line.quantity + idx + 1
            sub_part = build_line.bom_item.sub_part
            si = StockItem.objects.filter(part=sub_part, quantity__gte=required).first()
            assert si is not None

            cls.state[sub_part] = (si, si.quantity, required)

            items_to_create.append(
                BuildItem(build_line=build_line, stock_item=si, quantity=required)
            )

        BuildItem.objects.bulk_create(items_to_create)

        # create and complete outputs
        cls.build.create_build_output(cls.build.quantity)
        outputs = cls.build.build_outputs.all()
        cls.build.complete_build_output(outputs[0], cls.user)

    def setUp(self):
        """Basic operation as part of test suite setup."""
        super().setUp()

        self.generate_exchange_rates()

    def test_setup(self):
        """Validate expected state after set-up."""
        self.assertEqual(self.build.incomplete_outputs.count(), 0)
        self.assertEqual(self.build.complete_outputs.count(), 1)
        self.assertEqual(self.build.completed, self.build.quantity)

    def test_overallocated_requires_acceptance(self):
        """Test build order cannot complete with overallocated items."""
        # Try to complete the build (it should fail due to overallocation)
        response = self.post(self.url, {}, expected_code=400)
        self.assertIn('accept_overallocated', response.data)

        # Check stock items have not reduced at all
        for si, oq, _ in self.state.values():
            si.refresh_from_db()
            self.assertEqual(si.quantity, oq)

        # Accept overallocated stock
        # TODO: (2025-07-16) Look into optimizing this API query to reduce DB hits
        self.post(
            self.url,
            {'accept_overallocated': 'accept'},
            expected_code=201,
            max_query_count=400,
        )

        self.build.refresh_from_db()

        # Build should have been marked as complete
        self.assertTrue(self.build.is_complete)

        # Check stock items have reduced in-line with the overallocation
        for si, oq, rq in self.state.values():
            si.refresh_from_db()
            self.assertEqual(si.quantity, oq - rq)

    def test_overallocated_can_trim(self):
        """Test build order will trim/de-allocate overallocated stock when requested."""
        # TODO: (2025-07-16) Look into optimizing this API query to reduce DB hits
        self.post(
            self.url,
            {'accept_overallocated': 'trim'},
            expected_code=201,
            max_query_count=450,
        )

        # Note: Large number of queries is due to pricing recalculation for each stock item

        self.build.refresh_from_db()

        # Build should have been marked as complete
        self.assertTrue(self.build.is_complete)

        # Check stock items have reduced only by bom requirement (overallocation trimmed)
        for line in self.build.build_lines.all():
            si, oq, _ = self.state[line.bom_item.sub_part]
            assert si is not None
            rq = line.quantity
            si.refresh_from_db()
            self.assertEqual(si.quantity, oq - rq)


class BuildListTest(BuildAPITest):
    """Tests for the BuildOrder LIST API."""

    url = reverse('api-build-list')

    def test_api_options(self):
        """Test OPTIONS endpoint for the Build list API."""
        data = self.options(self.url, expected_code=200).data

        self.assertEqual(data['name'], 'Build List')
        actions = data['actions']['GET']

        for field_name in ['pk', 'title', 'part', 'project_code', 'quantity']:
            # Fields should exist in both GET and POST actions
            self.assertIn(field_name, actions)
            self.assertIn(field_name, data['actions']['POST'])

        # Specific checks for certain fields
        for field_name in ['part', 'project_code', 'take_from']:
            field = actions[field_name]
            self.assertEqual(field['type'], 'related field')

            for key in ['model', 'api_url', 'pk_field']:
                self.assertIn(key, field)

        # Default values are provided for the (writable) top-level serializer
        post = data['actions']['POST']
        self.assertEqual(post['reference']['default'], generate_next_build_reference())
        self.assertEqual(post['issued_by']['default'], self.user.pk)

    def test_detail_fields(self):
        """Test inclusion of detail fields."""
        # Test without extra detail fields
        for val in [True, False]:
            response = self.get(
                self.url,
                data={'part_detail': val, 'project_code_detail': val, 'limit': 1},
                expected_code=200,
            )

            data = response.data['results'][0]

            if val:
                self.assertIn('part_detail', data)
                self.assertIn('project_code_detail', data)
            else:
                self.assertNotIn('part_detail', data)
                self.assertNotIn('project_code_detail', data)

    def test_get_all_builds(self):
        """Retrieve *all* builds via the API."""
        builds = self.get(self.url)

        self.assertEqual(len(builds.data), 5)

        builds = self.get(self.url, data={'active': True})
        self.assertEqual(len(builds.data), 1)

        builds = self.get(self.url, data={'status': BuildStatus.COMPLETE.value})
        self.assertEqual(len(builds.data), 4)

        builds = self.get(self.url, data={'overdue': False})
        self.assertEqual(len(builds.data), 5)

        builds = self.get(self.url, data={'overdue': True})
        self.assertEqual(len(builds.data), 0)

    def test_overdue(self):
        """Create a new build, in the past."""
        in_the_past = datetime.now().date() - timedelta(days=50)

        part = Part.objects.get(pk=50)

        Build.objects.create(
            part=part,
            reference='BO-0006',
            quantity=10,
            title='Just some thing',
            status=BuildStatus.PRODUCTION.value,
            target_date=in_the_past,
        )

        response = self.get(self.url, data={'overdue': True})

        builds = response.data

        self.assertEqual(len(builds), 1)

    def test_sub_builds(self):
        """Test the build / sub-build relationship."""
        parent = Build.objects.get(pk=5)

        part = Part.objects.get(pk=50)

        n = Build.objects.count()

        # Make some sub builds
        for i in range(5):
            Build.objects.create(
                part=part,
                quantity=10,
                reference=f'BO-{i + 10}',
                title=f'Sub build {i}',
                parent=parent,
            )

        # And some sub-sub builds
        for ii, sub_build in enumerate(Build.objects.filter(parent=parent)):
            for i in range(3):
                x = ii * 10 + i + 50
                Build.objects.create(
                    part=part,
                    reference=f'BO-{x}',
                    title=f'{sub_build.reference}-00{i}-sub',
                    quantity=40,
                    parent=sub_build,
                )

        # 20 new builds should have been created!
        self.assertEqual(Build.objects.count(), (n + 20))

        parent.refresh_from_db()

        # There should be 5 sub-builds
        self.assertEqual(parent.get_children().count(), 5)

        # Check tree structure for direct children
        for sub_build in parent.get_children():
            self.assertEqual(sub_build.parent, parent)
            self.assertLess(sub_build.rght, parent.rght)
            self.assertGreater(sub_build.lft, parent.lft)
            self.assertEqual(sub_build.level, parent.level + 1)
            self.assertEqual(sub_build.tree_id, parent.tree_id)
            self.assertEqual(sub_build.get_children().count(), 3)

        # And a total of 20 descendants
        self.assertEqual(parent.get_descendants().count(), 20)

        # Search by parent
        response = self.get(self.url, data={'parent': parent.pk})

        builds = response.data

        self.assertEqual(len(builds), 5)

        # Search by ancestor
        response = self.get(self.url, data={'ancestor': parent.pk})

        builds = response.data

        self.assertEqual(len(builds), 20)

    def test_output_options(self):
        """Test the output options for BuildOrderList list."""
        self.run_output_test(
            self.url,
            [
                'part_detail',
                'project_code_detail',
                ('user_detail', 'responsible_detail'),
                ('user_detail', 'issued_by_detail'),
            ],
            additional_params={'limit': 1},
            assert_fnc=lambda x: x.data['results'][0],
        )

    def test_status_codes_endpoint(self):
        """The 'build/status/' endpoint must resolve to the status-codes view.

        Regression test: ensures the literal 'status/' path is not shadowed by the
        'build/<pk>/' detail route it sits alongside in the same urlconf.
        """
        response = self.get(reverse('api-build-status-codes'), expected_code=200)

        self.assertIn('status_class', response.data)
        self.assertIn('values', response.data)
        self.assertIn('PENDING', response.data['values'])
        self.assertEqual(
            response.data['values']['PENDING']['key'], BuildStatus.PENDING.value
        )


class BuildOutputCreateTest(BuildAPITest):
    """Unit test for creating build output via API."""

    def test_create_serialized_output(self):
        """Create a serialized build output via the API."""
        build_id = 1

        url = reverse('api-build-output-create', kwargs={'pk': build_id})

        build = Build.objects.get(pk=build_id)
        part = build.part

        n_outputs = build.output_count
        n_items = part.stock_items.count()

        # Post with invalid data
        response = self.post(
            url, data={'quantity': 10, 'serial_numbers': '1-100'}, expected_code=400
        )

        self.assertIn(
            'Group range 1-100 exceeds allowed quantity (10)',
            str(response.data['serial_numbers']),
        )

        # Build outputs have not increased
        self.assertEqual(n_outputs, build.output_count)

        # Stock items have not increased
        self.assertEqual(n_items, part.stock_items.count())

        response = self.post(
            url, data={'quantity': 5, 'serial_numbers': '1,2,3-5'}, expected_code=201
        )

        # Build outputs have increased
        self.assertEqual(n_outputs + 5, build.output_count)

        # Stock items have increased
        self.assertEqual(n_items + 5, part.stock_items.count())

        # Serial numbers have been created, each with a creation_date
        for sn in range(1, 6):
            self.assertTrue(part.stock_items.filter(serial=sn).exists())
            self.assertIsNotNone(part.stock_items.get(serial=sn).creation_date)

    def test_create_unserialized_output(self):
        """Create an unserialized build output via the API."""
        build_id = 1
        url = reverse('api-build-output-create', kwargs={'pk': build_id})

        build = Build.objects.get(pk=build_id)
        part = build.part

        n_outputs = build.output_count
        n_items = part.stock_items.count()

        # Create a single new output
        self.post(url, data={'quantity': 10}, expected_code=201)

        # Build outputs have increased
        self.assertEqual(n_outputs + 1, build.output_count)

        # Stock items have increased
        self.assertEqual(n_items + 1, part.stock_items.count())

        # The new output must have a creation_date set
        self.assertIsNotNone(part.stock_items.order_by('-pk').first().creation_date)

    def test_create_unserialized_output_trackable_part(self):
        """A build output for a trackable part may be created without serial numbers.

        This allows a batch quantity to be created (e.g. from an external build order)
        which can be serialized at some later stage in the process.
        """
        build_id = 1
        url = reverse('api-build-output-create', kwargs={'pk': build_id})

        build = Build.objects.get(pk=build_id)
        part = build.part

        part.trackable = True
        part.save()

        n_outputs = build.output_count
        n_items = part.stock_items.count()

        # Create a single non-serialized output, even though the part is trackable
        self.post(url, data={'quantity': 10}, expected_code=201)

        # A single build output has been created (not one per unit of quantity)
        self.assertEqual(n_outputs + 1, build.output_count)
        self.assertEqual(n_items + 1, part.stock_items.count())

        output = part.stock_items.order_by('-pk').first()
        self.assertIsNone(output.serial)
        self.assertEqual(output.quantity, 10)

    def test_create_output_require_serial(self):
        """Test creation of build outputs for a part which requires serial numbers."""
        build = Build.objects.get(pk=1)
        part = build.part
        url = reverse('api-build-output-create', kwargs={'pk': build.pk})

        n_items = part.stock_items.count()

        # Option is ignored for a part which is not trackable
        Part.objects.filter(pk=part.pk).update(trackable=False, require_serial=True)
        self.post(url, data={'quantity': 3}, expected_code=201)
        self.assertEqual(n_items + 1, part.stock_items.count())

        # Option is enabled
        Part.objects.filter(pk=part.pk).update(trackable=True)

        for data in [{}, {'serial_numbers': ''}, {'serial_numbers': '   '}]:
            response = self.post(url, data={'quantity': 3, **data}, expected_code=400)
            self.assertIn(
                'Serial number is required for this part',
                str(response.data['serial_numbers']),
            )

        # The option is also enforced if the API is not used
        build = Build.objects.get(pk=1)

        with self.assertRaises(django_exceptions.ValidationError):
            build.create_build_output(3, user=self.user)

        self.assertEqual(n_items + 1, part.stock_items.count())

        # Serial numbers provided
        self.post(url, data={'quantity': 3, 'serial_numbers': '1-3'}, expected_code=201)
        self.assertEqual(n_items + 4, part.stock_items.count())

        # An existing output (without a serial number) can still be completed
        output = part.stock_items.get(is_building=True, serial=None)

        self.post(
            reverse('api-build-output-complete', kwargs={'pk': build.pk}),
            {'outputs': [{'output': output.pk, 'quantity': 1}], 'location': 1},
            expected_code=200,
        )

        output.refresh_from_db()
        self.assertEqual(output.quantity, 2)


class BuildOutputScrapTest(BuildAPITest):
    """Unit tests for scrapping build outputs."""

    def scrap(self, build_id, data, expected_code=None):
        """Helper method to POST to the scrap API."""
        url = reverse('api-build-output-scrap', kwargs={'pk': build_id})

        response = self.post(url, data, expected_code=expected_code)

        return response.data

    def test_invalid_scraps(self):
        """Test that invalid scrap attempts are rejected."""
        # Test with missing required fields
        response = self.scrap(1, {}, expected_code=400)

        for field in ['outputs', 'location', 'notes']:
            self.assertIn('This field is required', str(response[field]))

        # Scrap with no outputs specified
        response = self.scrap(1, {'outputs': [], 'location': 1, 'notes': 'Should fail'})

        self.assertIn('A list of build outputs must be provided', str(response))

        # Scrap with an invalid output ID
        response = self.scrap(
            1,
            {'outputs': [{'output': 9999}], 'location': 1, 'notes': 'Should fail'},
            expected_code=400,
        )

        self.assertIn('object does not exist', str(response['outputs']))

        # Create a build output, for a different build
        build = Build.objects.get(pk=2)
        output = StockItem.objects.create(
            part=build.part,
            quantity=10,
            batch='BATCH-TEST',
            is_building=True,
            build=build,
        )

        response = self.scrap(
            1,
            {'outputs': [{'output': output.pk}], 'location': 1, 'notes': 'Should fail'},
            expected_code=400,
        )

        self.assertIn(
            'Build output does not match the parent build', str(response['outputs'])
        )

    def test_valid_scraps(self):
        """Test that valid scrap attempts succeed."""
        # Create a build output
        build = Build.objects.get(pk=1)

        for _ in range(3):
            build.create_build_output(2)

        outputs = build.build_outputs.all()

        self.assertEqual(outputs.count(), 3)
        self.assertEqual(StockItem.objects.filter(build=build).count(), 3)

        for output in outputs:
            self.assertEqual(output.status, StockStatus.OK)
            self.assertTrue(output.is_building)

        # Scrap all three outputs
        self.scrap(
            1,
            {
                'outputs': [
                    {'output': outputs[0].pk, 'quantity': outputs[0].quantity},
                    {'output': outputs[1].pk, 'quantity': outputs[1].quantity},
                    {'output': outputs[2].pk, 'quantity': outputs[2].quantity},
                ],
                'location': 1,
                'notes': 'Should succeed',
            },
            expected_code=200,
        )

        # There should still be three outputs associated with this build
        self.assertEqual(StockItem.objects.filter(build=build).count(), 3)

        for output in outputs:
            output.refresh_from_db()
            self.assertEqual(output.status, StockStatus.REJECTED)
            self.assertFalse(output.is_building)

    def add_unique_parameter(self, item):
        """Add a parameter with a uniqueness requirement to the provided stock item."""
        from common.models import Parameter, ParameterTemplate

        Parameter.objects.create(
            template=ParameterTemplate.objects.create(
                name='Asset ID', unique=ParameterTemplate.UniqueOptions.GLOBAL
            ),
            model_type=StockItem.get_content_type(),
            model_id=item.pk,
            data='A-1',
        )

    def test_partial_scrap(self):
        """Test partial scrapping of a build output."""
        # Create a build output
        build = Build.objects.get(pk=1)
        output = build.create_build_output(10).first()
        self.add_unique_parameter(output)

        self.assertEqual(build.build_outputs.count(), 1)

        data = {
            'outputs': [{'output': output.pk, 'quantity': 3}],
            'location': 1,
            'notes': 'Invalid scrap',
        }

        # Ensure that an invalid quantity raises an error
        for q in [-3, 0, 99]:
            data['outputs'][0]['quantity'] = q
            self.scrap(build.pk, data, expected_code=400)

        # Partially scrap the output (with a valid quantity)
        data['outputs'][0]['quantity'] = 3
        self.scrap(build.pk, data)

        self.assertEqual(build.build_outputs.count(), 2)
        output.refresh_from_db()
        self.assertEqual(output.quantity, 7)
        self.assertTrue(output.is_building)

        scrapped = output.children.first()
        self.assertEqual(scrapped.quantity, 3)
        self.assertEqual(scrapped.status, StockStatus.REJECTED)
        self.assertFalse(scrapped.is_building)

        # Unique parameters do not block the split, and remain with the original item
        self.assertEqual(output.parameters_map(), {'Asset ID': 'A-1'})
        self.assertEqual(scrapped.parameters_map(), {})

    def test_partial_complete(self):
        """Test partial completion of a build output."""
        build = Build.objects.get(pk=1)
        output = build.create_build_output(10).first()
        self.add_unique_parameter(output)
        self.assertEqual(build.build_outputs.count(), 1)
        self.assertEqual(output.quantity, 10)
        self.assertTrue(output.is_building)
        self.assertEqual(build.completed, 0)

        url = reverse('api-build-output-complete', kwargs={'pk': build.pk})

        data = {
            'outputs': [{'output': output.pk, 'quantity': 4}],
            'location': 1,
            'notes': 'Partial complete',
        }

        # Ensure that an invalid quantity raises an error, with the expected message
        for q, expected_message in [
            (-4, 'Ensure this value is greater than or equal to 0'),
            (0, 'Quantity must be greater than zero'),
            (999, 'Quantity cannot be greater than the output quantity'),
        ]:
            data['outputs'][0]['quantity'] = q
            response = self.post(url, data, expected_code=400)
            self.assertIn(expected_message, str(response.data))

        # Partially complete the output (with a valid quantity)
        data['outputs'][0]['quantity'] = 4
        self.post(url, data, expected_code=200)

        build.refresh_from_db()
        output.refresh_from_db()
        self.assertEqual(build.completed, 4)
        self.assertEqual(build.build_outputs.count(), 2)
        self.assertEqual(output.quantity, 6)
        self.assertTrue(output.is_building)

        completed_output = output.children.first()
        self.assertEqual(completed_output.quantity, 4)
        self.assertEqual(completed_output.status, StockStatus.OK)
        self.assertFalse(completed_output.is_building)

        # Unique parameters do not block the split, and remain with the original item
        self.assertEqual(output.parameters_map(), {'Asset ID': 'A-1'})
        self.assertEqual(completed_output.parameters_map(), {})

    def test_complete_with_required_tests(self):
        """Test that build output completion is blocked if required tests have not passed."""
        build = Build.objects.get(pk=1)
        output = build.create_build_output(1).first()

        template = PartTestTemplate.objects.create(
            part=build.part, test_name='Required test', required=True
        )

        set_global_setting(
            'PREVENT_BUILD_COMPLETION_HAVING_INCOMPLETED_TESTS', True, change_user=None
        )

        url = reverse('api-build-output-complete', kwargs={'pk': build.pk})

        data = {'outputs': [{'output': output.pk}], 'location': 1}

        response = self.post(url, data, expected_code=400)

        self.assertIn(
            'Build output has not passed all required tests', str(response.data)
        )

        # Add a passing test result - the output should now be able to be completed
        output.add_test_result(template=template, result=True)

        self.post(url, data, expected_code=200)

    def test_complete_still_in_production(self):
        """Test that build output completion is blocked if an allocated item is still in production."""
        build = Build.objects.get(pk=1)
        output = build.create_build_output(1).first()

        build.create_build_line_items()
        line = build.build_lines.first()

        sub_build = Build.objects.create(
            part=line.bom_item.sub_part,
            quantity=1,
            title='Sub-build',
            reference='BO-9998',
        )

        in_production = StockItem.objects.create(
            part=line.bom_item.sub_part, quantity=1, is_building=True, build=sub_build
        )

        BuildItem.objects.create(
            build_line=line, stock_item=in_production, quantity=1, install_into=output
        )

        url = reverse('api-build-output-complete', kwargs={'pk': build.pk})

        response = self.post(
            url, {'outputs': [{'output': output.pk}], 'location': 1}, expected_code=400
        )

        self.assertIn(
            'Allocated stock items are still in production', str(response.data)
        )

    def test_partial_complete_with_allocated_items(self):
        """Test that a build output with allocated items cannot be partially completed."""
        build = Build.objects.get(pk=1)
        output = build.create_build_output(10).first()

        build.create_build_line_items()
        line = build.build_lines.first()

        stock_item = StockItem.objects.create(part=line.bom_item.sub_part, quantity=10)

        BuildItem.objects.create(
            build_line=line, stock_item=stock_item, quantity=1, install_into=output
        )

        url = reverse('api-build-output-complete', kwargs={'pk': build.pk})

        response = self.post(
            url,
            {'outputs': [{'output': output.pk, 'quantity': 4}], 'location': 1},
            expected_code=400,
        )

        self.assertIn(
            'Cannot partially complete a build output with allocated items',
            str(response.data),
        )

    def test_complete_required_tests_per_output(self):
        """Test that required test results are checked against each output individually.

        Only the *most recent* result for each test is considered.
        """
        build = Build.objects.get(pk=1)
        outputs = list(
            build.create_build_output(4, serials=['A1', 'A2', 'A3', 'A4']).all()
        )

        tests = [
            PartTestTemplate.objects.create(
                part=build.part, test_name=f'Required test {idx}', required=True
            )
            for idx in range(2)
        ]

        set_global_setting(
            'PREVENT_BUILD_COMPLETION_HAVING_INCOMPLETED_TESTS', True, change_user=None
        )

        now = datetime.now()
        earlier = now - timedelta(days=1)

        # Output 0: All tests passed
        for test in tests:
            outputs[0].add_test_result(template=test, result=True)

        # Output 1: Only one test passed
        outputs[1].add_test_result(template=tests[0], result=True)

        # Output 2: Test failed, then passed (most recent result is a pass)
        for test in tests:
            outputs[2].add_test_result(template=test, result=False, date=earlier)
            outputs[2].add_test_result(template=test, result=True, date=now)

        # Output 3: Test passed, then failed (most recent result is a fail)
        outputs[3].add_test_result(template=tests[0], result=True)
        outputs[3].add_test_result(template=tests[1], result=True, date=earlier)
        outputs[3].add_test_result(template=tests[1], result=False, date=now)

        url = reverse('api-build-output-complete', kwargs={'pk': build.pk})

        response = self.post(
            url,
            {'outputs': [{'output': output.pk} for output in outputs], 'location': 1},
            expected_code=400,
        )

        errors = response.data['outputs']
        msg = 'Build output has not passed all required tests'

        # Errors are reported against the failing outputs only
        self.assertNotIn(0, errors)
        self.assertIn(msg, str(errors[1]))
        self.assertNotIn(2, errors)
        self.assertIn(msg, str(errors[3]))

    def test_complete_validation_query_count(self):
        """The number of queries to validate output completion must not scale with the number of outputs."""
        from types import SimpleNamespace

        from build.serializers import BuildOutputCompleteSerializer

        build = Build.objects.get(pk=1)

        set_global_setting(
            'PREVENT_BUILD_COMPLETION_HAVING_INCOMPLETED_TESTS', True, change_user=None
        )

        template = PartTestTemplate.objects.create(
            part=build.part, test_name='Required test', required=True
        )

        # Add some tracked BOM items, so that allocation checks are performed
        for idx in range(3):
            sub_part = Part.objects.create(
                name=f'Tracked component {idx}',
                description='A tracked component',
                trackable=True,
                component=True,
            )
            BomItem.objects.create(part=build.part, sub_part=sub_part, quantity=1)

        build.create_build_line_items()

        query_counts = []

        for idx, count in enumerate([5, 25]):
            outputs = build.create_build_output(
                count, serials=[f'{idx}-{n}' for n in range(count)]
            )

            for output in outputs:
                output.add_test_result(template=template, result=True)

            data = {
                'outputs': [{'output': output.pk} for output in outputs],
                'location': 1,
                'accept_incomplete_allocation': False,
            }

            serializer = BuildOutputCompleteSerializer(
                data=data,
                context={
                    'build': build,
                    'to_complete': True,
                    'request': SimpleNamespace(data=data),
                },
            )

            with CaptureQueriesContext(connection) as ctx:
                valid = serializer.is_valid()

            # Outputs are not allocated, so each output should be rejected
            self.assertFalse(valid)
            self.assertEqual(len(serializer.errors['outputs']), count)
            self.assertIn('not fully allocated', str(serializer.errors['outputs']))

            query_counts.append(len(ctx.captured_queries))

        self.assertEqual(query_counts[0], query_counts[1])


class BuildOutputCancelTest(BuildAPITest):
    """Test cancellation of build outputs."""

    def test_cancel_output(self):
        """Test cancellation of a build output."""
        self.assignRole('build.delete')

        build = Build.objects.get(pk=1)
        build.part.trackable = True
        build.part.save()

        N = build.build_outputs.count()

        # Create outputs
        outputs = build.create_build_output(2, serials=['101', '202'])
        self.assertEqual(outputs.count(), 2)
        self.assertEqual(build.build_outputs.count(), N + 2)

        output_ids = list(outputs.values_list('pk', flat=True))

        # Let's cancel one of the outputs
        set_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', True)
        url = reverse('api-build-output-delete', kwargs={'pk': build.pk})

        self.post(url, data={'outputs': [{'output': output_ids[0]}]}, expected_code=200)

        # Prevent deletion of serialized stock items, and try again
        # Note that this should still succeed, independent of the global setting
        set_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', False)

        response = self.post(
            url, data={'outputs': [{'output': output_ids[1]}]}, expected_code=200
        )

        # Response should be the task info - the cancellation is performed asynchronously
        self.assertIn('task_id', response.data)
        self.assertFalse(response.data['exists'])
        self.assertFalse(response.data['pending'])
        self.assertTrue(response.data['complete'])
        self.assertTrue(response.data['success'])

        # The outputs should have been scrapped
        self.assertEqual(build.build_outputs.count(), N)

        for pk in output_ids:
            self.assertFalse(StockItem.objects.filter(pk=pk).exists())
            self.get(reverse('api-stock-detail', kwargs={'pk': pk}), expected_code=404)


class BuildLineTests(BuildAPITest):
    """Unit tests for the BuildLine API endpoints."""

    def test_options_nested_defaults(self):
        """Nested read-only serializers do not report (expensive) default values.

        Computing the default 'reference' for each nested Build serializer
        previously required multiple database queries per nested instance.
        """
        url = reverse('api-build-line-list')

        data = self.options(
            url,
            data={'allocations': True, 'part_detail': True, 'bom_item_detail': True},
            expected_code=200,
            max_query_count=40,
        ).data

        build_detail = data['actions']['GET']['build_detail']
        self.assertEqual(build_detail['type'], 'nested object')

        # Model-derived defaults (Build.api_defaults / model field defaults) are skipped
        for name in ['reference', 'issued_by', 'status', 'priority']:
            self.assertIn(name, build_detail['children'])
            self.assertNotIn('default', build_detail['children'][name])

        # Nested serializers within a read-only list serializer are also excluded
        allocation = data['actions']['GET']['allocations']['child']['children']

        for name in ['quantity']:
            self.assertIn(name, allocation)
            self.assertNotIn('default', allocation[name])

    def test_available_variant_stock(self):
        """Test the 'available_variant_stock' annotation for BuildLine objects."""
        # Select a BuildLine whose BOM item belongs to the part being built
        # (not every fixture BuildLine is consistent with its build),
        # and whose sub_part is not trackable (allocations would require a build output)
        line = (
            BuildLine.objects
            .filter(
                bom_item__sub_part__isnull=False,
                bom_item__sub_part__trackable=False,
                bom_item__part=F('build__part'),
            )
            .order_by('pk')
            .first()
        )
        assert line is not None

        # Variant stock can only be allocated if the BOM item allows variants
        line.bom_item.allow_variants = True
        line.bom_item.save()

        url = reverse('api-build-line-detail', kwargs={'pk': line.pk})

        sub_part = line.bom_item.sub_part
        initial = self.get(url, expected_code=200).data['available_variant_stock']

        # Create some variants of the referenced sub_part, with stock
        sub_part.is_template = True
        sub_part.save()

        variant_stock = []

        for idx in range(3):
            variant = Part.objects.create(
                name=f'Variant {idx}',
                description='A variant part',
                variant_of=sub_part,
                component=True,
            )

            variant_stock.append(StockItem.objects.create(part=variant, quantity=100))

        data = self.get(url, expected_code=200).data
        self.assertEqual(data['available_variant_stock'], initial + 300)

        # Allocate some variant stock - this reduces the available variant stock
        BuildItem.objects.create(
            build_line=line, stock_item=variant_stock[0], quantity=40
        )

        data = self.get(url, expected_code=200).data
        self.assertEqual(data['available_variant_stock'], initial + 260)

        # Stock for a variant-of-a-variant is also counted
        parent_variant = variant_stock[1].part
        parent_variant.is_template = True
        parent_variant.save()

        nested = Part.objects.create(
            name='Nested variant',
            description='A variant of a variant',
            variant_of=variant_stock[1].part,
            component=True,
        )
        StockItem.objects.create(part=nested, quantity=7)

        data = self.get(url, expected_code=200).data
        self.assertEqual(data['available_variant_stock'], initial + 267)

    def test_available_substitute_stock_location(self):
        """Substitute stock allocated outside the source location is ignored."""
        source = StockLocation.objects.create(name='Source', description='Source')
        other = StockLocation.objects.create(name='Other', description='Other')

        assembly = Part.objects.create(
            name='Assembly', description='An assembly', assembly=True
        )
        component = Part.objects.create(
            name='Component', description='A component', component=True
        )
        substitute = Part.objects.create(
            name='Substitute', description='A substitute', component=True
        )

        bom_item = BomItem.objects.create(part=assembly, sub_part=component, quantity=1)
        BomItemSubstitute.objects.create(bom_item=bom_item, part=substitute)

        build = Build.objects.create(
            part=assembly, reference='BO-9998', quantity=10, take_from=source
        )
        build.create_build_line_items()
        line = build.build_lines.get()

        in_source = StockItem.objects.create(
            part=substitute, quantity=100, location=source
        )
        in_other = StockItem.objects.create(
            part=substitute, quantity=50, location=other
        )

        url = reverse('api-build-line-list')

        def available():
            response = self.get(url, {'build': build.pk}, expected_code=200)
            return response.data[0]['available_substitute_stock']

        self.assertEqual(available(), 100)

        # Stock in the other location was never counted, so allocating it has no effect
        BuildItem.objects.create(build_line=line, stock_item=in_other, quantity=30)
        self.assertEqual(available(), 100)

        # Allocating stock from the source location does reduce the available quantity
        BuildItem.objects.create(build_line=line, stock_item=in_source, quantity=10)
        self.assertEqual(available(), 90)

    def test_consumed_read_only(self):
        """The 'consumed' quantity cannot be changed via the BuildLine API.

        Stock must be consumed via the build order endpoints, otherwise
        the consumed quantity does not match the stock which was actually consumed.
        """
        line = BuildLine.objects.first()
        assert line is not None
        self.assertEqual(line.consumed, 0)

        url = reverse('api-build-line-detail', kwargs={'pk': line.pk})

        # The 'consumed' value is ignored, other fields are updated
        data = self.patch(
            url, {'consumed': 5, 'quantity': line.quantity + 1}, expected_code=200
        ).data

        self.assertEqual(data['consumed'], 0)
        self.assertEqual(data['quantity'], line.quantity + 1)

        line.refresh_from_db()
        self.assertEqual(line.consumed, 0)

    def test_filter_available(self):
        """Filter BuildLine objects by 'available' status."""
        url = reverse('api-build-line-list')

        # First *all* BuildLine objects
        response = self.get(url)
        self.assertEqual(len(response.data), BuildLine.objects.count())

        # Filter by 'available' status
        response = self.get(url, data={'available': True}, max_query_time=11)
        n_t = len(response.data)
        self.assertGreater(n_t, 0)

        response = self.get(url, data={'available': False}, max_query_time=11)
        n_f = len(response.data)
        self.assertGreater(n_f, 0)

        self.assertEqual(n_t + n_f, BuildLine.objects.count())

    def test_filter_available_allocated_consumed_mixed(self):
        """Filter BuildLine objects with mixed allocated / consumed / stock states."""
        assembly = Part.objects.create(
            name='Available Filter Assembly',
            description='Assembly for advanced available filter tests',
            assembly=True,
        )

        components = [
            Part.objects.create(
                name=f'Available Filter Component {idx}',
                description=f'Component {idx}',
                component=True,
            )
            for idx in range(4)
        ]

        # The assembly uses 10x of each component
        for component in components:
            BomItem.objects.create(part=assembly, sub_part=component, quantity=10)

        # Create a new Build, requiring 100x of each component
        build = Build.objects.create(
            part=assembly,
            reference='BO-9999',
            quantity=10,
            title='Available Filter Mixed',
        )

        lines = list(build.build_lines.order_by('pk'))
        self.assertEqual(len(lines), 4)

        # Build line quantity is 100 for each line (10 * build quantity 10)
        for line in lines:
            self.assertEqual(line.quantity, 100)

        # Stock allocation baseline for each component
        # Note: Quantity values will be updated later
        stock_items = [
            StockItem.objects.create(part=component, quantity=1)
            for component in components
        ]

        # Line 0: AVAILABLE = True
        # allocated = 30
        # consumed = 0
        # available = 70
        BuildItem.objects.create(
            build_line=lines[0], stock_item=stock_items[0], quantity=30
        )

        stock_items[0].quantity = 30 + 70
        stock_items[0].save()

        # Line 1: allocated 20 + consumed 30 + available stock 50 => available (100)
        BuildItem.objects.create(
            build_line=lines[1], stock_item=stock_items[1], quantity=20
        )
        lines[1].consumed = 30
        lines[1].save()
        stock_items[1].quantity = 20 + 50
        stock_items[1].save()

        # Line 2: allocated 0 + consumed 10 + available stock 50 => not available (60)
        lines[2].consumed = 10
        lines[2].save()
        stock_items[2].quantity = 50
        stock_items[2].save()

        # Line 3: allocated 40 + consumed 0 + available stock 20 => not available (60)
        BuildItem.objects.create(
            build_line=lines[3], stock_item=stock_items[3], quantity=40
        )
        stock_items[3].quantity = 40 + 20
        stock_items[3].save()

        url = reverse('api-build-line-list')

        response_true = self.get(url, {'build': build.pk, 'available': True})

        response_false = self.get(url, {'build': build.pk, 'available': False})

        true_ids = {item['pk'] for item in response_true.data}
        false_ids = {item['pk'] for item in response_false.data}

        self.assertSetEqual(true_ids, {lines[0].pk, lines[1].pk})
        self.assertSetEqual(false_ids, {lines[2].pk, lines[3].pk})
        self.assertSetEqual(true_ids | false_ids, {line.pk for line in lines})

    def test_filter_available_substitute_and_variant_stock(self):
        """Filter BuildLine objects where availability comes from substitute or variant stock."""
        assembly = Part.objects.create(
            name='Available Filter Sub/Var Assembly',
            description='Assembly for substitute and variant availability tests',
            assembly=True,
        )

        # Substitute path: line should pass via substitute stock
        sub_master_ok = Part.objects.create(name='Sub Master OK', component=True)
        sub_alt_ok = Part.objects.create(name='Sub Alt OK', component=True)

        # Substitute path: line should fail (insufficient substitute stock)
        sub_master_low = Part.objects.create(name='Sub Master Low', component=True)
        sub_alt_low = Part.objects.create(name='Sub Alt Low', component=True)

        # Variant path: line should pass via variant stock
        var_parent_ok = Part.objects.create(
            name='Variant Parent OK', component=True, is_template=True
        )
        var_child_ok = Part.objects.create(
            name='Variant Child OK', component=True, variant_of=var_parent_ok
        )

        # Variant path: line should fail (insufficient variant stock)
        var_parent_low = Part.objects.create(
            name='Variant Parent Low', component=True, is_template=True
        )
        var_child_low = Part.objects.create(
            name='Variant Child Low', component=True, variant_of=var_parent_low
        )

        bom_sub_ok = BomItem.objects.create(
            part=assembly, sub_part=sub_master_ok, quantity=10, allow_variants=False
        )
        bom_sub_low = BomItem.objects.create(
            part=assembly, sub_part=sub_master_low, quantity=10, allow_variants=False
        )
        bom_var_ok = BomItem.objects.create(
            part=assembly, sub_part=var_parent_ok, quantity=10, allow_variants=True
        )
        bom_var_low = BomItem.objects.create(
            part=assembly, sub_part=var_parent_low, quantity=10, allow_variants=True
        )

        BomItemSubstitute.objects.create(bom_item=bom_sub_ok, part=sub_alt_ok)
        BomItemSubstitute.objects.create(bom_item=bom_sub_low, part=sub_alt_low)

        # Build quantity 10 => each line requires 100 units
        build = Build.objects.create(
            part=assembly, reference='BO-0987', quantity=10, title='Available Sub/Var'
        )

        lines = list(build.build_lines.order_by('pk'))
        self.assertEqual(len(lines), 4)

        # Keep master parts at zero stock so only substitute/variant paths contribute
        StockItem.objects.create(part=sub_alt_ok, quantity=100)
        StockItem.objects.create(part=sub_alt_low, quantity=40)
        StockItem.objects.create(part=var_child_ok, quantity=100)
        StockItem.objects.create(part=var_child_low, quantity=40)

        url = reverse('api-build-line-list')

        response_true = self.get(url, {'build': build.pk, 'available': True})

        response_false = self.get(url, {'build': build.pk, 'available': False})

        pk_by_bom = {line.bom_item_id: line.pk for line in lines}

        expected_true = {pk_by_bom[bom_sub_ok.pk], pk_by_bom[bom_var_ok.pk]}
        expected_false = {pk_by_bom[bom_sub_low.pk], pk_by_bom[bom_var_low.pk]}

        true_ids = {item['pk'] for item in response_true.data}
        false_ids = {item['pk'] for item in response_false.data}

        self.assertSetEqual(true_ids, expected_true)
        self.assertSetEqual(false_ids, expected_false)
        self.assertSetEqual(true_ids | false_ids, {line.pk for line in lines})

    def test_substitutes(self):
        """Test the 'substitutes' field and 'has_substitutes' filter for BuildLine objects."""
        assembly = Part.objects.create(
            name='Substitutes Assembly', description='Assembly', assembly=True
        )

        master_a = Part.objects.create(name='Sub Field Master A', component=True)
        master_b = Part.objects.create(name='Sub Field Master B', component=True)
        alt_1 = Part.objects.create(name='Sub Field Alt 1', component=True)
        alt_2 = Part.objects.create(name='Sub Field Alt 2', component=True)

        bom_a = BomItem.objects.create(part=assembly, sub_part=master_a, quantity=1)
        bom_b = BomItem.objects.create(part=assembly, sub_part=master_b, quantity=1)

        BomItemSubstitute.objects.create(bom_item=bom_a, part=alt_1)
        BomItemSubstitute.objects.create(bom_item=bom_a, part=alt_2)

        build = Build.objects.create(
            part=assembly, reference='BO-0988', quantity=1, title='Substitutes'
        )

        pk_by_bom = {line.bom_item_id: line.pk for line in build.build_lines.all()}

        url = reverse('api-build-line-list')

        # Substitutes are not included by default
        response = self.get(url, {'build': build.pk})
        self.assertEqual(len(response.data), 2)
        self.assertNotIn('substitutes', response.data[0])

        response = self.get(url, {'build': build.pk, 'substitutes': True})
        subs = {item['pk']: item['substitutes'] for item in response.data}

        self.assertEqual(len(subs[pk_by_bom[bom_b.pk]]), 0)
        self.assertSetEqual(
            {sub['part'] for sub in subs[pk_by_bom[bom_a.pk]]}, {alt_1.pk, alt_2.pk}
        )
        self.assertSetEqual(
            {sub['part_detail']['name'] for sub in subs[pk_by_bom[bom_a.pk]]},
            {'Sub Field Alt 1', 'Sub Field Alt 2'},
        )

        # Filter by 'has_substitutes' (no duplicate rows for multiple substitutes)
        response = self.get(url, {'build': build.pk, 'has_substitutes': True})
        self.assertEqual([item['pk'] for item in response.data], [pk_by_bom[bom_a.pk]])

        response = self.get(url, {'build': build.pk, 'has_substitutes': False})
        self.assertEqual([item['pk'] for item in response.data], [pk_by_bom[bom_b.pk]])

    def test_filter_consumable_via_part(self):
        """Filter BuildLine objects by 'consumable' status, accounting for the underlying part.

        A BuildLine should be treated as 'consumable' if either the BOM line
        itself is marked as consumable, or the underlying part is marked as consumable.
        """
        assembly = Part.objects.create(
            name='Consumable Filter Assembly',
            description='Assembly for consumable filter tests',
            assembly=True,
        )

        plain = Part.objects.create(
            name='Consumable Filter Plain Component',
            description='A regular component',
            component=True,
        )

        consumable_part = Part.objects.create(
            name='Consumable Filter Consumable Part',
            description='A part marked as consumable',
            component=True,
            consumable=True,
        )

        consumable_line_part = Part.objects.create(
            name='Consumable Filter Consumable BOM Line',
            description='A part which is consumable only via its BOM line',
            component=True,
        )

        bom_item_plain = BomItem.objects.create(
            part=assembly, sub_part=plain, quantity=1
        )
        bom_item_part_consumable = BomItem.objects.create(
            part=assembly, sub_part=consumable_part, quantity=1
        )
        bom_item_line_consumable = BomItem.objects.create(
            part=assembly, sub_part=consumable_line_part, quantity=1, consumable=True
        )

        build = Build.objects.create(
            part=assembly,
            reference='BO-9997',
            quantity=1,
            title='Consumable Filter Build',
        )

        url = reverse('api-build-line-list')

        response = self.get(url, data={'build': build.pk, 'consumable': True})
        returned_bom_items = {item['bom_item'] for item in response.data}

        self.assertIn(bom_item_part_consumable.pk, returned_bom_items)
        self.assertIn(bom_item_line_consumable.pk, returned_bom_items)
        self.assertNotIn(bom_item_plain.pk, returned_bom_items)

        response = self.get(url, data={'build': build.pk, 'consumable': False})
        returned_bom_items = {item['bom_item'] for item in response.data}

        self.assertIn(bom_item_plain.pk, returned_bom_items)
        self.assertNotIn(bom_item_part_consumable.pk, returned_bom_items)
        self.assertNotIn(bom_item_line_consumable.pk, returned_bom_items)

        # Check that the serialized 'consumable' field reflects the combined status
        response = self.get(
            url, data={'build': build.pk, 'bom_item': bom_item_part_consumable.pk}
        )
        self.assertEqual(len(response.data), 1)
        self.assertTrue(response.data[0]['consumable'])

    def test_output_options(self):
        """Test output options  for the BuildLine endpoint."""
        self.run_output_test(
            reverse('api-build-line-detail', kwargs={'pk': 2}),
            [
                'bom_item_detail',
                'assembly_detail',
                'part_detail',
                'build_detail',
                'allocations',
            ],
        )

    def test_filter_consumed(self):
        """Filter for the 'consumed' status."""
        # Create a new build order
        assembly = Part.objects.create(
            name='Test Assembly',
            description='Test Assembly Description',
            assembly=True,
            trackable=True,
        )

        for idx in range(3):
            component = Part.objects.create(
                name=f'Test Component {idx}',
                description=f'Test Component Description {idx}',
                trackable=True,
                component=True,
            )

            # Create a BOM item for the assembly
            BomItem.objects.create(part=assembly, sub_part=component, quantity=10)

        build = Build.objects.create(
            part=assembly, reference='BO-12348', quantity=10, title='Test Build'
        )

        lines = list(build.build_lines.all())
        self.assertEqual(len(lines), 3)

        for line in lines:
            self.assertEqual(line.quantity, 100)
            self.assertEqual(line.consumed, 0)

        # Artificially "consume" some of the build lines
        lines[0].consumed = 1
        lines[0].save()

        lines[1].consumed = 50
        lines[1].save()

        lines[2].consumed = 100
        lines[2].save()

        url = reverse('api-build-line-list')

        response = self.get(url, {'build': build.pk, 'consumed': True})

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], lines[2].pk)
        self.assertEqual(response.data[0]['consumed'], 100)
        self.assertEqual(response.data[0]['quantity'], 100)

        response = self.get(url, {'build': build.pk, 'consumed': False})

        self.assertEqual(len(response.data), 2)
        self.assertEqual(response.data[0]['pk'], lines[0].pk)
        self.assertEqual(response.data[0]['consumed'], 1)
        self.assertEqual(response.data[0]['quantity'], 100)
        self.assertEqual(response.data[1]['pk'], lines[1].pk)
        self.assertEqual(response.data[1]['consumed'], 50)
        self.assertEqual(response.data[1]['quantity'], 100)

        # Check that the 'available' filter works correctly also when lines are partially consumed
        for line in lines:
            StockItem.objects.create(part=line.bom_item.sub_part, quantity=60)

        response = self.get(
            url, {'build': build.pk, 'available': True}, max_query_time=11
        )

        # We expect 2 lines to have "available" stock
        self.assertEqual(len(response.data), 2)

        response = self.get(
            url, {'build': build.pk, 'available': False}, max_query_time=11
        )

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['pk'], lines[0].pk)

    def test_list_unfiltered_count_query_has_no_group_by(self):
        """Regression test for a bug where the (unfiltered) BuildLine list endpoint was catastrophically slow.

        The specific trigger: a plain GET against the list endpoint with no 'build'
        filter (BuildLineMixin.get_source_build() then returns None, so
        BuildLineSerializer.annotate_queryset() runs across *every* BuildLine in the
        database, unscoped) - e.g. an external API client just paging through results.
        """
        # Build line with a genuine stock allocation, to also confirm the 'allocated'
        # value itself is still computed correctly after the Sum -> SubquerySum swap.
        assembly = Part.objects.create(
            name='Regression Test Assembly',
            description='Assembly for BuildLine count() regression test',
            assembly=True,
        )
        component = Part.objects.create(
            name='Regression Test Component',
            description='Component for BuildLine count() regression test',
            component=True,
        )
        BomItem.objects.create(part=assembly, sub_part=component, quantity=1)

        build = Build.objects.create(
            part=assembly,
            reference='BO-9996',
            quantity=1,
            title='BuildLine count() regression build',
        )

        line = build.build_lines.first()
        stock_item = StockItem.objects.create(part=component, quantity=10)
        BuildItem.objects.create(build_line=line, stock_item=stock_item, quantity=1)

        url = reverse('api-build-line-list')

        # Deliberately *no* 'build' filter - see docstring above
        with CaptureQueriesContext(connection) as ctx:
            response = self.get(url, {'limit': 1}, expected_code=200)

        self.assertEqual(response.data['count'], BuildLine.objects.count())

        count_queries = [
            q
            for q in ctx.captured_queries
            if 'build_buildline' in q['sql'].lower()
            and 'select count(' in q['sql'].lower()
        ]
        self.assertTrue(count_queries, 'Expected a COUNT query for list pagination')

        for query in count_queries:
            self.assertNotIn(
                'GROUP BY',
                query['sql'].upper(),
                'BuildLine count() query should not require a GROUP BY',
            )

        # Confirm the 'allocated' value is still computed correctly
        response = self.get(url, {'build': build.pk}, expected_code=200)
        line_data = next(item for item in response.data if item['pk'] == line.pk)
        self.assertEqual(line_data['allocated'], 1)

    def test_ordering_unit_quantity_piece_count(self):
        """Ordering by 'unit_quantity' must account for the BOM piece_count."""
        assembly = Part.objects.create(
            name='Unit Quantity Assembly',
            description='Assembly for unit quantity ordering',
            assembly=True,
        )

        wire = Part.objects.create(
            name='Wire', description='Cut-to-length wire', component=True
        )
        screw = Part.objects.create(name='Screw', description='A screw', component=True)

        # 2 x 5 = 10 units of wire per assembly
        BomItem.objects.create(part=assembly, sub_part=wire, quantity=2, piece_count=5)

        # 3 x 1 = 3 screws per assembly
        BomItem.objects.create(part=assembly, sub_part=screw, quantity=3)

        build = Build.objects.create(
            part=assembly, reference='BO-9998', quantity=1, title='Unit quantity'
        )

        url = reverse('api-build-line-list')

        response = self.get(
            url, {'build': build.pk, 'ordering': 'unit_quantity'}, expected_code=200
        )

        self.assertEqual([line['part'] for line in response.data], [screw.pk, wire.pk])

        response = self.get(
            url, {'build': build.pk, 'ordering': '-unit_quantity'}, expected_code=200
        )

        self.assertEqual([line['part'] for line in response.data], [wire.pk, screw.pk])


class BuildConsumeTest(BuildAPITest):
    """Test consuming allocated stock."""

    def setUp(self):
        """Set up test data."""
        super().setUp()

        self.assembly = Part.objects.create(
            name='Test Assembly', description='Test Assembly Description', assembly=True
        )

        self.components = [
            Part.objects.create(
                name=f'Test Component {i}',
                description=f'Test Component Description {i}',
                component=True,
            )
            for i in range(3)
        ]

        self.stock_items = [
            StockItem.objects.create(part=component, quantity=1000)
            for component in self.components
        ]

        self.bom_items = [
            BomItem.objects.create(part=self.assembly, sub_part=component, quantity=10)
            for component in self.components
        ]

        self.build = Build.objects.create(
            part=self.assembly, reference='BO-12349', quantity=10, title='Test Build'
        )

    def allocate_stock(self):
        """Allocate stock items to the build."""
        data = {
            'items': [
                {'build_line': line.pk, 'stock_item': si.pk, 'quantity': 100}
                for line, si in zip(
                    self.build.build_lines.all(), self.stock_items, strict=False
                )
            ]
        }

        self.post(
            reverse('api-build-allocate', kwargs={'pk': self.build.pk}),
            data,
            expected_code=201,
        )

    def test_consume_lines(self):
        """Test consuming against build lines."""
        self.allocate_stock()

        self.assertEqual(self.build.allocated_stock.count(), 3)
        self.assertEqual(self.build.consumed_stock.count(), 0)
        url = reverse('api-build-consume', kwargs={'pk': self.build.pk})

        data = {
            'lines': [{'build_line': line.pk} for line in self.build.build_lines.all()]
        }

        self.post(url, data, expected_code=200)

        self.assertEqual(self.build.allocated_stock.count(), 0)
        self.assertEqual(self.build.consumed_stock.count(), 3)

        for line in self.build.build_lines.all():
            self.assertEqual(line.consumed, 100)

    def test_consume_items(self):
        """Test consuming against build items."""
        self.allocate_stock()

        self.assertEqual(self.build.allocated_stock.count(), 3)
        self.assertEqual(self.build.consumed_stock.count(), 0)
        url = reverse('api-build-consume', kwargs={'pk': self.build.pk})

        data = {
            'items': [
                {'build_item': item.pk, 'quantity': item.quantity}
                for item in self.build.allocated_stock.all()
            ]
        }

        self.post(url, data, expected_code=200)

        self.assertEqual(self.build.allocated_stock.count(), 0)
        self.assertEqual(self.build.consumed_stock.count(), 3)

        for line in self.build.build_lines.all():
            self.assertEqual(line.consumed, 100)

    def test_consume_copies_parameters(self):
        """Parameters are copied when a stock item is split on consumption."""
        from common.models import Parameter, ParameterTemplate

        template = ParameterTemplate.objects.create(name='Colour')
        unique = ParameterTemplate.objects.create(
            name='Asset ID', unique=ParameterTemplate.UniqueOptions.GLOBAL
        )

        for idx, item in enumerate(self.stock_items):
            Parameter.objects.create(
                template=template,
                model_type=StockItem.get_content_type(),
                model_id=item.pk,
                data=f'Colour {idx}',
            )
            Parameter.objects.create(
                template=unique,
                model_type=StockItem.get_content_type(),
                model_id=item.pk,
                data=f'ID {idx}',
            )

        self.allocate_stock()

        self.post(
            reverse('api-build-consume', kwargs={'pk': self.build.pk}),
            {
                'lines': [
                    {'build_line': line.pk} for line in self.build.build_lines.all()
                ]
            },
            expected_code=200,
        )

        self.assertEqual(self.build.consumed_stock.count(), 3)

        for idx, item in enumerate(self.stock_items):
            # Each consumed item receives the parameters of the item it was split from
            consumed = self.build.consumed_stock.get(parent=item)
            self.assertEqual(consumed.parameters_map(), {'Colour': f'Colour {idx}'})

            # Unique parameters do not block the build, and remain with the original item
            self.assertEqual(
                item.parameters_map(),
                {'Colour': f'Colour {idx}', 'Asset ID': f'ID {idx}'},
            )

    def test_consume_copies_test_results(self):
        """Test results are copied when a stock item is split on consumption.

        Regression test: splitting stock in bulk did not copy the test results.
        """
        for idx, item in enumerate(self.stock_items):
            item.part.testable = True
            item.part.save()

            for value in range(idx):
                item.add_test_result(
                    test_name='Voltage', result=True, value=f'{idx}-{value}'
                )

        self.allocate_stock()

        self.post(
            reverse('api-build-consume', kwargs={'pk': self.build.pk}),
            {
                'lines': [
                    {'build_line': line.pk} for line in self.build.build_lines.all()
                ]
            },
            expected_code=200,
        )

        for idx, item in enumerate(self.stock_items):
            consumed = self.build.consumed_stock.get(parent=item)

            # The original item retains its own test results
            for stock_item in [item, consumed]:
                self.assertEqual(
                    list(
                        stock_item.test_results.order_by('pk').values_list(
                            'value', flat=True
                        )
                    ),
                    [f'{idx}-{value}' for value in range(idx)],
                )

    def consume_snapshot(self) -> dict:
        """Return the {BuildItem pk: quantity} snapshot which the consume API passes to the task."""
        return dict(self.build.allocated_stock.values_list('pk', 'quantity'))

    def test_consume_items_redelivery(self):
        """A redelivered partial-quantity consume task must not consume stock twice."""
        from build.tasks import consume_build_stock

        self.allocate_stock()

        items = {item.pk: 30 for item in self.build.allocated_stock.all()}
        expected = self.consume_snapshot()

        consume_build_stock(self.build.pk, items=items, expected=expected)

        n_tracking = stock_history_count()
        n_stock = StockItem.objects.count()

        # Simulate redelivery of the exact same task payload
        consume_build_stock(self.build.pk, items=items, expected=expected)

        self.assertEqual(stock_history_count(), n_tracking)
        self.assertEqual(StockItem.objects.count(), n_stock)
        self.assertEqual(self.build.consumed_stock.count(), 3)

        for item in self.build.allocated_stock.all():
            self.assertEqual(item.quantity, 70)

        for line in self.build.build_lines.all():
            self.assertEqual(line.consumed, 30)

        for si in self.stock_items:
            si.refresh_from_db()
            self.assertEqual(si.quantity, 970)

    def test_consume_lines_redelivery(self):
        """A redelivered line consume task must not consume stock twice.

        The consumed quantity is clamped by the stock item quantity here, so a
        (partially consumed) build item remains after the first run.
        """
        from build.tasks import consume_build_stock

        self.allocate_stock()

        # Reduce the first stock item below the allocated quantity
        StockItem.objects.filter(pk=self.stock_items[0].pk).update(quantity=40)

        lines = list(self.build.build_lines.values_list('pk', flat=True))
        expected = self.consume_snapshot()

        consume_build_stock(self.build.pk, lines=lines, expected=expected)

        remaining = self.build.allocated_stock.get()
        self.assertEqual(remaining.quantity, 60)

        n_tracking = stock_history_count()

        # Simulate redelivery of the exact same task payload
        consume_build_stock(self.build.pk, lines=lines, expected=expected)

        self.assertEqual(stock_history_count(), n_tracking)

        remaining.refresh_from_db()
        self.assertEqual(remaining.quantity, 60)
        self.assertEqual(remaining.build_line.consumed, 40)

    def test_consume_without_snapshot(self):
        """Tasks queued without an 'expected' snapshot retain the previous behavior."""
        from build.tasks import consume_build_stock

        self.allocate_stock()

        items = {item.pk: 30 for item in self.build.allocated_stock.all()}

        consume_build_stock(self.build.pk, items=items)
        consume_build_stock(self.build.pk, items=items)

        for line in self.build.build_lines.all():
            self.assertEqual(line.consumed, 60)

    def test_consume_stale_snapshot(self):
        """A build item modified after the request was made is not consumed."""
        from build.tasks import consume_build_stock

        self.allocate_stock()

        items = {item.pk: 30 for item in self.build.allocated_stock.all()}
        expected = self.consume_snapshot()

        # Another user modifies one allocation before the task runs
        stale = self.build.allocated_stock.first()
        BuildItem.objects.filter(pk=stale.pk).update(quantity=50)

        consume_build_stock(self.build.pk, items=items, expected=expected)

        stale.refresh_from_db()
        self.assertEqual(stale.quantity, 50)
        self.assertEqual(stale.build_line.consumed, 0)

        # The other (unmodified) build items are still consumed
        for item in self.build.allocated_stock.exclude(pk=stale.pk):
            self.assertEqual(item.quantity, 70)
            self.assertEqual(item.build_line.consumed, 30)

    def test_consume_items_repeated_requests(self):
        """Separate API requests for partial quantities are each applied."""
        self.allocate_stock()

        url = reverse('api-build-consume', kwargs={'pk': self.build.pk})

        for _ in range(2):
            data = {
                'items': [
                    {'build_item': item.pk, 'quantity': 30}
                    for item in self.build.allocated_stock.all()
                ]
            }

            self.post(url, data, expected_code=200)

        for item in self.build.allocated_stock.all():
            self.assertEqual(item.quantity, 40)

        for line in self.build.build_lines.all():
            self.assertEqual(line.consumed, 60)

    def test_consume_many_lines(self):
        """Test consuming stock against a build order with a large number of BOM lines.

        - Create 100 sub-components for a new assembly
        - Create a build order against the assembly
        - Create a stock item for each component - some with exactly the required
          quantity, others with more than required (to test stock splitting)
        - Every 10th line is instead allocated from *two* different stock items,
          whose quantities combined equal the required quantity (to test multiple
          BuildItems being allocated against a single BuildLine)
        - Allocate stock against each build line
        - Complete the build order (via output creation, output completion, and finish)
        - Check that every build line is fully consumed
        - Check that stock items are reduced (and split) correctly
        - Check that associated events are triggered
        - Check that required low-stock checks are triggered for each component
        - Check that the correct stock tracking entries are created for each split stock item
        """
        N = 100
        bom_quantity = 5
        build_quantity = 10
        required_quantity = bom_quantity * build_quantity

        # Every MULTI_ITEM_STRIDE'th line is allocated from two stock items instead of one
        MULTI_ITEM_STRIDE = 10

        assembly = Part.objects.create(
            name='Large Test Assembly',
            description='Assembly with a large number of BOM lines',
            assembly=True,
        )

        components = [
            Part.objects.create(
                name=f'Large Test Component {i}',
                description=f'Large Test Component Description {i}',
                component=True,
            )
            for i in range(N)
        ]

        for component in components:
            BomItem.objects.create(
                part=assembly, sub_part=component, quantity=bom_quantity
            )

        build = Build.objects.create(
            part=assembly,
            reference='BO-12350',
            quantity=build_quantity,
            title='Large Test Build',
        )

        self.assertEqual(build.build_lines.count(), N)

        # Create stock item(s) for each component:
        # - Every MULTI_ITEM_STRIDE'th line gets *two* stock items, whose quantities
        #   combined equal the required quantity (no splitting needed for either)
        # - Of the rest, odd-indexed components get more stock than is required (to
        #   test splitting), even-indexed components get exactly the required quantity
        stock_items = []

        for idx, component in enumerate(components):
            if idx % MULTI_ITEM_STRIDE == 0:
                first_quantity = required_quantity * 3 // 5
                stock_items.append([
                    StockItem.objects.create(part=component, quantity=first_quantity),
                    StockItem.objects.create(
                        part=component, quantity=required_quantity - first_quantity
                    ),
                ])
            else:
                stock_items.append([
                    StockItem.objects.create(
                        part=component,
                        quantity=required_quantity + (25 if idx % 2 else 0),
                    )
                ])

        # Starting point (before splitting stock)
        N_STOCK_ITEMS = StockItem.objects.count()

        # Allocate stock against each build line - lines with multiple stock items get
        # one allocation entry per stock item, with quantities summing to the required amount
        allocation_items = []

        for line, items in zip(build.build_lines.all(), stock_items, strict=True):
            if len(items) > 1:
                for si in items:
                    allocation_items.append({
                        'build_line': line.pk,
                        'stock_item': si.pk,
                        'quantity': si.quantity,
                    })
            else:
                allocation_items.append({
                    'build_line': line.pk,
                    'stock_item': items[0].pk,
                    'quantity': required_quantity,
                })

        data = {'items': allocation_items}

        self.post(
            reverse('api-build-allocate', kwargs={'pk': build.pk}),
            data,
            expected_code=201,
            benchmark=True,
            max_query_time=2.0,
            max_query_count=50,
        )

        n_multi_item_lines = len(range(0, N, MULTI_ITEM_STRIDE))
        self.assertEqual(build.allocated_stock.count(), N + n_multi_item_lines)
        self.assertTrue(build.are_untracked_parts_allocated)

        # Create (and complete) a single build output for the full build quantity
        build.create_build_output(build_quantity)
        output = build.incomplete_outputs.first()

        self.post(
            reverse('api-build-output-complete', kwargs={'pk': build.pk}),
            {
                'outputs': [{'output': output.pk}],
                'location': 1,
                'status': StockStatus.OK.value,
            },
            expected_code=200,
            benchmark=True,
            max_query_time=1.0,
            max_query_count=200,
        )

        build.refresh_from_db()
        self.assertEqual(build.completed, build_quantity)
        self.assertTrue(build.can_complete)

        # Enable plugin events, and queue them (rather than firing synchronously),
        # so we can inspect exactly what was queued once the build is finished
        set_global_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        # Start with a fresh slate for the OrmQ queue, so we can inspect exactly what is queued during the build finish
        OrmQ.objects.all().delete()

        # Finish the build order - this consumes all allocated stock
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            self.post(
                reverse('api-build-finish', kwargs={'pk': build.pk}),
                {},
                expected_code=201,
                benchmark=True,
                max_query_count=180,
                max_query_time=4.5,
            )

        build.refresh_from_db()
        self.assertTrue(build.is_complete)

        queued_tasks = list(OrmQ.objects.all())

        # register_event tasks queued for StockEvents.ITEM_SPLIT, one per split component
        split_event_tasks = [
            task
            for task in queued_tasks
            if task.func() == 'plugin.base.event.events.register_event'
            and task.args() == (StockEvents.ITEM_SPLIT,)
        ]
        self.assertEqual(len(split_event_tasks), N // 2)

        # 'notify_low_stock_if_required' should be queued once per distinct part touched -
        # every one of the N components here is a distinct part
        low_stock_tasks = [
            task
            for task in queued_tasks
            if task.func() == 'part.tasks.notify_low_stock_if_required'
        ]
        self.assertEqual(
            {task.args()[0] for task in low_stock_tasks},
            {component.pk for component in components},
        )

        # All lines should be fully consumed, and no allocations should remain
        self.assertEqual(build.allocated_stock.count(), 0)
        self.assertEqual(build.build_lines.count(), N)

        for line in build.build_lines.all():
            self.assertEqual(line.consumed, required_quantity)

        # Check that each original stock item was correctly reduced / split
        for idx, (component, items) in enumerate(
            zip(components, stock_items, strict=True)
        ):
            for si in items:
                si.refresh_from_db()

            if idx % MULTI_ITEM_STRIDE == 0:
                # Two different stock items were allocated against this line - each
                # should be fully consumed directly (no splitting), and combined they
                # should cover the full required quantity
                self.assertEqual(len(items), 2)

                consumed_total = sum(si.quantity for si in items)
                self.assertEqual(consumed_total, required_quantity)

                for si in items:
                    self.assertEqual(si.consumed_by, build)

                    self.assertFalse(
                        stock_events(
                            si, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
                        ).exists()
                    )
                    self.assertTrue(
                        stock_events(
                            si,
                            event_type=StockHistoryCode.BUILD_CONSUMED,
                            additional_data__deltas__buildorder__pk=build.pk,
                        ).exists()
                    )

                # Total quantity of stock for this component is unchanged
                total_quantity = StockItem.objects.filter(part=component).aggregate(
                    total=Sum('quantity')
                )['total']
                self.assertEqual(total_quantity, required_quantity)

                continue

            stock_item = items[0]

            if idx % 2:
                # Excess stock - original item should be split, retaining the remainder
                self.assertEqual(stock_item.quantity, 25)
                self.assertIsNone(stock_item.consumed_by)

                # A new stock item should have been split off, and consumed by the build
                consumed_items = StockItem.objects.filter(
                    part=component, consumed_by=build
                )
                self.assertEqual(consumed_items.count(), 1)
                consumed_item = consumed_items.first()
                assert consumed_item is not None
                self.assertEqual(consumed_item.quantity, required_quantity)
                self.assertNotEqual(consumed_item.pk, stock_item.pk)

                # The new (split-off) item records its creation (as a child of the original)
                created = stock_history(consumed_item).first()
                self.assertEqual(created.action, AuditLogEntry.Action.CREATE)
                self.assertEqual(created.changes_dict['parent'], [None, stock_item.pk])

                # The original item records the split
                self.assertTrue(
                    stock_events(
                        stock_item, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
                    ).exists()
                )

                # The ITEM_SPLIT event should reference the new item as 'id' and the
                # original item as 'parent'
                self.assertTrue(
                    any(
                        {
                            k: v
                            for k, v in task.kwargs().items()
                            if k not in {'timestamp', 'event_id'}
                        }
                        == {
                            'id': consumed_item.pk,
                            'parent': stock_item.pk,
                            'user_id': self.user.pk,
                        }
                        for task in split_event_tasks
                    )
                )

                # Consumption is recorded against the new (split-off) item
                self.assertTrue(
                    stock_events(
                        consumed_item,
                        event_type=StockHistoryCode.BUILD_CONSUMED,
                        additional_data__deltas__buildorder__pk=build.pk,
                    ).exists()
                )
            else:
                # Exact stock - original item should be consumed directly (no split)
                self.assertEqual(stock_item.quantity, required_quantity)
                self.assertEqual(stock_item.consumed_by, build)

                # No split occurred - consumption is recorded directly against this item
                self.assertFalse(
                    stock_events(
                        stock_item, event_type=StockHistoryCode.SPLIT_CHILD_ITEM
                    ).exists()
                )
                self.assertTrue(
                    stock_events(
                        stock_item,
                        event_type=StockHistoryCode.BUILD_CONSUMED,
                        additional_data__deltas__buildorder__pk=build.pk,
                    ).exists()
                )

            # In either case, total quantity of stock for this component is unchanged
            total_quantity = StockItem.objects.filter(part=component).aggregate(
                total=Sum('quantity')
            )['total']
            self.assertEqual(total_quantity, required_quantity + (25 if idx % 2 else 0))

        # The total number of StockItem instances in the DB has also increased
        self.assertEqual(StockItem.objects.count(), N_STOCK_ITEMS + 1 + (N // 2))

    def test_consume_tracked_allocations(self):
        """Test consuming of tracked allocations against a BuildOrder."""
        set_global_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        tracked_assembly = Part.objects.create(
            name='Tracked Test Assembly',
            description='Trackable assembly for install-path testing',
            assembly=True,
            trackable=True,
        )

        tracked_component = Part.objects.create(
            name='Tracked Test Component',
            description='Trackable component for install-path testing',
            trackable=True,
            component=True,
        )

        BomItem.objects.create(
            part=tracked_assembly, sub_part=tracked_component, quantity=1
        )

        tracked_build = Build.objects.create(
            part=tracked_assembly,
            reference='BO-99002',
            quantity=2,
            title='Tracked Test Build',
        )

        serials = ['901', '902']

        for sn in serials:
            StockItem.objects.create(part=tracked_component, quantity=1, serial=sn)

        # Auto-allocate serialized outputs against matching component serial numbers
        response = self.post(
            reverse('api-build-output-create', kwargs={'pk': tracked_build.pk}),
            {
                'quantity': 2,
                'serial_numbers': ', '.join(serials),
                'auto_allocate': True,
            },
            expected_code=201,
        )

        outputs = {
            entry['serial']: StockItem.objects.get(
                part=tracked_assembly, serial=entry['serial']
            )
            for entry in response.data
        }
        tracked_components = {
            sn: StockItem.objects.get(part=tracked_component, serial=sn)
            for sn in serials
        }

        OrmQ.objects.all().delete()

        # Consume the tracked allocations directly (rather than completing the output),
        # to route them through Build.complete_allocations() and exercise the install path
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            self.post(
                reverse('api-build-consume', kwargs={'pk': tracked_build.pk}),
                {
                    'lines': [
                        {'build_line': line.pk}
                        for line in tracked_build.build_lines.all()
                    ]
                },
                expected_code=200,
            )

        self.assertEqual(tracked_build.allocated_stock.count(), 0)

        install_event_tasks = [
            task
            for task in OrmQ.objects.all()
            if task.func() == 'plugin.base.event.events.register_event'
            and task.args() == (StockEvents.ITEM_INSTALLED_INTO_ASSEMBLY,)
        ]
        self.assertEqual(len(install_event_tasks), len(serials))

        for sn in serials:
            component_item = tracked_components[sn]
            output_item = outputs[sn]

            component_item.refresh_from_db()

            # The component is now installed into (and consumed by) the output
            self.assertEqual(component_item.belongs_to, output_item)
            self.assertEqual(component_item.consumed_by, tracked_build)

            self.assertTrue(
                any(
                    {
                        k: v
                        for k, v in task.kwargs().items()
                        if k not in {'timestamp', 'event_id'}
                    }
                    == {
                        'id': component_item.pk,
                        'assembly_id': output_item.pk,
                        'user_id': self.user.pk,
                    }
                    for task in install_event_tasks
                )
            )

            self.assertTrue(
                stock_events(
                    component_item,
                    event_type=StockHistoryCode.INSTALLED_INTO_ASSEMBLY,
                    additional_data__deltas__stockitem__pk=output_item.pk,
                ).exists()
            )
            self.assertTrue(
                stock_events(
                    output_item,
                    event_type=StockHistoryCode.INSTALLED_CHILD_ITEM,
                    additional_data__deltas__stockitem__pk=component_item.pk,
                ).exists()
            )


class BuildCustomStatusTest(BuildAPITest):
    """Tests for custom status values on Build orders."""

    url = reverse('api-build-list')

    def test_custom_status_query_count(self):
        """Test that listing Build orders with custom statuses does not cause N+1 queries.

        Ensures that resolving 'status_text' for custom status values is O(1)
        in database queries, not O(N) relative to the number of results.
        """
        from django.contrib.contenttypes.models import ContentType

        from common.models import InvenTreeCustomUserStateModel

        build_content_type = ContentType.objects.get_for_model(Build)

        # 10 custom status values - different keys, labels, and logical_keys
        logical_keys = [
            BuildStatus.PENDING.value,
            BuildStatus.PRODUCTION.value,
            BuildStatus.ON_HOLD.value,
            BuildStatus.CANCELLED.value,
            BuildStatus.COMPLETE.value,
            BuildStatus.PENDING.value,
            BuildStatus.PRODUCTION.value,
            BuildStatus.ON_HOLD.value,
            BuildStatus.CANCELLED.value,
            BuildStatus.COMPLETE.value,
        ]

        custom_statuses = [
            InvenTreeCustomUserStateModel.objects.create(
                key=3000 + i,
                name=f'BuildCustomStatus{i}',
                label=f'Build Custom Status Label {i}',
                color='secondary',
                logical_key=logical_keys[i],
                model=build_content_type,
                reference_status='BuildStatus',
            )
            for i in range(10)
        ]

        part = Part.objects.filter(assembly=True).first()

        # Build is an MPTT tree model; bulk_create requires tree fields to be
        # populated manually. All new orders are root nodes (no parent) so each
        # gets its own unique tree_id.
        from django.db.models import Max

        next_tree_id = (Build.objects.aggregate(m=Max('tree_id'))['m'] or 0) + 1

        # Create 100 build orders, cycling through the 10 custom statuses
        Build.objects.bulk_create([
            Build(
                part=part,
                reference=f'BO-QTEST-{i}',
                quantity=1,
                status=custom_statuses[i % 10].logical_key,
                status_custom_key=custom_statuses[i % 10].key,
                lft=1,
                rght=2,
                level=0,
                tree_id=next_tree_id + i,
            )
            for i in range(100)
        ])

        # Lookup: custom_key -> custom_status_object, for quick per-row assertions
        custom_lookup = {cs.key: cs for cs in custom_statuses}

        # Query count must stay below the fixed threshold regardless of limit.
        # An N+1 bug would push limit=50 or limit=100 well over the threshold.
        for limit in [1, 10, 50, 100]:
            response = self.get(
                self.url, data={'limit': limit}, expected_code=200, max_query_count=50
            )

            for result in response.data['results']:
                cs = custom_lookup.get(result['status_custom_key'])

                if cs is None:
                    # Build from fixtures - no custom status assigned
                    continue

                self.assertEqual(result['status'], cs.logical_key)
                self.assertEqual(result['status_custom_key'], cs.key)
                self.assertEqual(result['status_text'], cs.label)


class BuildAutoAllocateAPITest(InvenTreeAPITestCase):
    """API integration tests for BuildAutoAllocate endpoint back-ports (stock_sort_by, build_lines)."""

    fixtures = ['company', 'users']

    roles = ['build.add', 'build.change']

    @classmethod
    def setUpTestData(cls):
        """Create shared parts, locations and build data for all tests."""
        super().setUpTestData()

        cls.assembly = Part.objects.create(
            name='AutoAlloc Assembly', description='', assembly=True
        )
        cls.component = Part.objects.create(
            name='AutoAlloc Component', description='', component=True
        )
        cls.component_b = Part.objects.create(
            name='AutoAlloc Component B', description='', component=True
        )

        cls.loc_a = StockLocation.objects.create(name='BuildShelf A')
        cls.loc_b = StockLocation.objects.create(name='BuildShelf B')

    def _next_ref(self):
        """Return a valid Build reference using the system-generated next value."""
        return Build.generate_batch_code()  # ty: ignore[invalid-attribute-access]

    def _make_build(self, quantity=10):
        """Create a fresh Build with one untracked BOM line (component only)."""
        build = Build.objects.create(
            part=self.assembly,
            reference=f'BO-{9000 + Build.objects.count():04d}',
            quantity=quantity,
        )
        BomItem.objects.create(part=self.assembly, sub_part=self.component, quantity=1)
        build.create_build_line_items()
        return build

    def _url(self, pk):
        return reverse('api-build-auto-allocate', kwargs={'pk': pk})

    def _create_build_two_lines(self, quantity=5):
        """Create a Build with two untracked BOM lines (component + component_b)."""
        build = Build.objects.create(
            part=self.assembly,
            reference=f'BO-{9000 + Build.objects.count():04d}',
            quantity=quantity,
        )
        BomItem.objects.create(part=self.assembly, sub_part=self.component, quantity=1)
        BomItem.objects.create(
            part=self.assembly, sub_part=self.component_b, quantity=1
        )
        build.create_build_line_items()
        return build

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def test_invalid_stock_sort_by_rejected(self):
        """An unrecognised stock_sort_by value is rejected with 400."""
        build = self._make_build()
        self.post(
            self._url(build.pk), {'stock_sort_by': 'not_valid'}, expected_code=400
        )

    # ------------------------------------------------------------------
    # stock_sort_by behaviour
    # ------------------------------------------------------------------

    def test_stock_sort_by_quantity_asc(self):
        """stock_sort_by=QUANTITY_ASC consumes the smallest lot first."""
        build = self._make_build(quantity=15)
        small = StockItem.objects.create(part=self.component, quantity=5)
        StockItem.objects.create(part=self.component, quantity=100)

        self.post(
            self._url(build.pk),
            {
                'stock_sort_by': str(StockSortOrder.QUANTITY_ASC),
                'interchangeable': True,
            },
            expected_code=200,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)
        self.assertTrue(any(a.stock_item == small and a.quantity == 5 for a in allocs))

    def test_stock_sort_by_quantity_desc(self):
        """stock_sort_by=QUANTITY_DESC consumes the largest lot first, covering requirement in one allocation."""
        build = self._make_build(quantity=15)
        StockItem.objects.create(part=self.component, quantity=5)
        large = StockItem.objects.create(part=self.component, quantity=100)

        self.post(
            self._url(build.pk),
            {
                'stock_sort_by': str(StockSortOrder.QUANTITY_DESC),
                'interchangeable': True,
            },
            expected_code=200,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.stock_item, large)
        self.assertEqual(allocation.quantity, 15)

    # ------------------------------------------------------------------
    # build_lines filtering
    # ------------------------------------------------------------------

    def test_build_lines_subset_only_allocates_selected_lines(self):
        """When build_lines is specified only those lines are allocated."""
        build = self._create_build_two_lines()

        StockItem.objects.create(part=self.component, quantity=50)
        StockItem.objects.create(part=self.component_b, quantity=50)

        line_a = build.build_lines.filter(bom_item__sub_part=self.component).first()

        self.post(
            self._url(build.pk),
            {'build_lines': [line_a.pk], 'interchangeable': True},
            expected_code=200,
        )

        alloc_a = BuildItem.objects.filter(
            build_line__build=build, stock_item__part=self.component
        )
        alloc_b = BuildItem.objects.filter(
            build_line__build=build, stock_item__part=self.component_b
        )

        self.assertTrue(alloc_a.exists())
        self.assertFalse(alloc_b.exists())

    def test_build_lines_empty_allocates_all(self):
        """When build_lines is omitted, all untracked lines are allocated."""
        build = self._create_build_two_lines()

        StockItem.objects.create(part=self.component, quantity=50)
        StockItem.objects.create(part=self.component_b, quantity=50)

        self.post(self._url(build.pk), {'interchangeable': True}, expected_code=200)

        alloc_a = BuildItem.objects.filter(
            build_line__build=build, stock_item__part=self.component
        )
        alloc_b = BuildItem.objects.filter(
            build_line__build=build, stock_item__part=self.component_b
        )

        self.assertTrue(alloc_a.exists())
        self.assertTrue(alloc_b.exists())

    # ------------------------------------------------------------------
    # Variant stock / sort priority
    # ------------------------------------------------------------------

    def test_direct_match_preferred_over_variant_stock(self):
        """Direct part matches are allocated ahead of variant stock (sort priority 1 vs 2)."""
        build = self._make_build(quantity=5)

        bom_item = BomItem.objects.get(part=self.assembly, sub_part=self.component)
        bom_item.allow_variants = True
        bom_item.save()

        self.component.is_template = True
        self.component.save()

        variant = Part.objects.create(
            name='AutoAlloc Component Variant',
            description='',
            component=True,
            variant_of=self.component,
        )

        direct_stock = StockItem.objects.create(part=self.component, quantity=5)
        StockItem.objects.create(part=variant, quantity=100)

        self.post(self._url(build.pk), {'interchangeable': True}, expected_code=200)

        allocs = BuildItem.objects.filter(build_line__build=build)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.stock_item, direct_stock)

    # ------------------------------------------------------------------
    # Location filtering
    # ------------------------------------------------------------------

    def test_location_filters_allocation(self):
        """The 'location' filter restricts allocation to stock within that location."""
        build = self._make_build(quantity=5)

        in_location = StockItem.objects.create(
            part=self.component, quantity=5, location=self.loc_a
        )
        StockItem.objects.create(part=self.component, quantity=100, location=self.loc_b)

        self.post(
            self._url(build.pk),
            {'location': self.loc_a.pk, 'interchangeable': True},
            expected_code=200,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.stock_item, in_location)

    def test_exclude_location_filters_allocation(self):
        """The 'exclude_location' filter excludes stock within that location."""
        build = self._make_build(quantity=5)

        StockItem.objects.create(part=self.component, quantity=100, location=self.loc_a)
        allowed = StockItem.objects.create(
            part=self.component, quantity=5, location=self.loc_b
        )

        self.post(
            self._url(build.pk),
            {'exclude_location': self.loc_a.pk, 'interchangeable': True},
            expected_code=200,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.stock_item, allowed)

    # ------------------------------------------------------------------
    # Large number of build lines (performance / bulk allocation)
    # ------------------------------------------------------------------

    def test_many_build_lines_allocated_correctly(self):
        """A build with 100 BOM lines, each with sufficient dedicated stock, is fully auto-allocated.

        This test is a performance benchmark for the auto-allocate endpoint,
        to ensure that auto-allocating 100x items does not cause an excessive amount of DB hits.
        """
        assembly = Part.objects.create(
            name='AutoAlloc Big Assembly', description='', assembly=True
        )
        build = Build.objects.create(
            part=assembly,
            reference=f'BO-{9000 + Build.objects.count():04d}',
            quantity=10,
        )

        components = [
            Part.objects.create(
                name=f'AutoAlloc Bulk Component {i}',
                description='',
                component=True,
                tree_id=0,
                level=0,
                lft=0,
                rght=0,
            )
            for i in range(100)
        ]

        # Create BomItem for each component, and a stock item with sufficient quantity to cover the build
        bom_items = [
            BomItem(part=assembly, sub_part=component, quantity=13)
            for component in components
        ]

        BomItem.objects.bulk_create(bom_items)

        # Create multiple stock items for each component, with a total sufficient stock to fulfil each line
        stock_items = []

        for _i in range(4):
            for component in components:
                # Total of 160 stock for each component
                stock_items.append(StockItem(part=component, quantity=40))

        StockItem.objects.bulk_create(stock_items)

        build.create_build_line_items()

        self.assertEqual(build.build_lines.count(), 100)

        self.post(
            self._url(build.pk),
            {'interchangeable': True},
            expected_code=200,
            benchmark=True,
            max_query_count=150,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)

        # Every line should have received exactly one allocation, covering the full requirement.
        self.assertEqual(allocs.count(), 400)

        for component in components:
            fa = allocs.filter(stock_item__part=component)
            self.assertEqual(fa.count(), 4)
            allocated = sum(a.quantity for a in fa)
            self.assertEqual(allocated, 130)  # 130 allocated to each line

    # ------------------------------------------------------------------
    # Partial allocation (build quantity)
    # ------------------------------------------------------------------

    def _make_build_with_bom(self, build_quantity=10, **bom_kwargs):
        """Create a Build with a single untracked BOM line, using custom BOM options."""
        build = Build.objects.create(
            part=self.assembly,
            reference=f'BO-{9000 + Build.objects.count():04d}',
            quantity=build_quantity,
        )
        BomItem.objects.create(
            part=self.assembly, sub_part=self.component, **bom_kwargs
        )
        build.create_build_line_items()
        return build

    def _allocated(self, build):
        """Return the total quantity allocated against the provided build."""
        return sum(
            a.quantity for a in BuildItem.objects.filter(build_line__build=build)
        )

    def test_quantity_validation(self):
        """The 'quantity' field must be positive, and only for untracked items."""
        build = self._make_build()

        for qty in [0, -1]:
            response = self.post(
                self._url(build.pk), {'quantity': qty}, expected_code=400
            )
            self.assertIn('quantity', response.data)

        for item_type in ['tracked', 'all']:
            response = self.post(
                self._url(build.pk),
                {'quantity': 1, 'item_type': item_type},
                expected_code=400,
            )
            self.assertIn(
                'Build quantity can only be specified for untracked items',
                str(response.data),
            )

        self.assertEqual(BuildItem.objects.filter(build_line__build=build).count(), 0)

    def test_quantity_partial_allocation(self):
        """Specifying a quantity allocates for that many *additional* outputs.

        - Setup quantity is ignored when a quantity is specified
        - Repeated calls allocate additional stock
        - Allocation is capped at the outstanding requirement for the line
        """
        # Full requirement = (2 x 10) + 3 (setup) = 23
        build = self._make_build_with_bom(
            build_quantity=10, quantity=2, setup_quantity=3
        )
        StockItem.objects.create(part=self.component, quantity=1000)

        url = self._url(build.pk)

        # Allocate for 3 outputs: 2 x 3 = 6 (setup quantity ignored)
        self.post(url, {'quantity': 3}, expected_code=200)
        self.assertEqual(self._allocated(build), 6)

        # Allocate for 3 *more* outputs: total = 12
        self.post(url, {'quantity': 3}, expected_code=200)
        self.assertEqual(self._allocated(build), 12)

        # Allocate for many more outputs - capped at the line requirement (23)
        self.post(url, {'quantity': 100}, expected_code=200)
        self.assertEqual(self._allocated(build), 23)

    def test_quantity_attrition_rounding(self):
        """Attrition and rounding multiple are still applied for a partial quantity."""
        # 1 x 3 outputs = 3, +10% attrition = 3.3, rounded up to multiple of 5 = 5
        build = self._make_build_with_bom(
            build_quantity=10, quantity=1, attrition=10, rounding_multiple=5
        )
        StockItem.objects.create(part=self.component, quantity=1000)

        self.post(self._url(build.pk), {'quantity': 3}, expected_code=200)
        self.assertEqual(self._allocated(build), 5)

    def test_quantity_blank_allocates_fully(self):
        """A blank (null) quantity allocates the full requirement, including setup."""
        build = self._make_build_with_bom(
            build_quantity=10, quantity=2, setup_quantity=3
        )
        StockItem.objects.create(part=self.component, quantity=1000)

        self.post(self._url(build.pk), {'quantity': None}, expected_code=200)
        self.assertEqual(self._allocated(build), 23)

    def test_auto_allocate_no_over_allocation(self):
        """The auto-allocate endpoint does not support over-allocation.

        The 'allow_over_allocation' option is only available when completing outputs.
        """
        build = self._make_build_with_bom(build_quantity=10, quantity=2)
        StockItem.objects.create(part=self.component, quantity=1000)

        url = self._url(build.pk)

        response = self.options(url, expected_code=200)
        self.assertNotIn('allow_over_allocation', response.data['actions']['POST'])

        # The option is ignored if provided - allocation is capped at the requirement
        self.post(
            url, {'quantity': 100, 'allow_over_allocation': True}, expected_code=200
        )
        self.assertEqual(self._allocated(build), 20)

    def test_quantity_with_build_lines(self):
        """The 'quantity' option can be combined with the 'build_lines' option."""
        build = self._create_build_two_lines(quantity=10)
        StockItem.objects.create(part=self.component, quantity=1000)
        StockItem.objects.create(part=self.component_b, quantity=1000)

        line = build.build_lines.get(bom_item__sub_part=self.component)

        self.post(
            self._url(build.pk),
            {'quantity': 4, 'build_lines': [line.pk]},
            expected_code=200,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)
        self.assertEqual(sum(a.quantity for a in allocs), 4)
        self.assertFalse(allocs.filter(stock_item__part=self.component_b).exists())

    # ------------------------------------------------------------------
    # Auto-allocation when completing build outputs
    # ------------------------------------------------------------------

    def _complete_url(self, pk):
        return reverse('api-build-output-complete', kwargs={'pk': pk})

    def test_complete_output_auto_allocate(self):
        """Completing outputs with 'auto_allocate_stock' allocates for the completed quantity."""
        build = self._make_build_with_bom(
            build_quantity=10, quantity=2, setup_quantity=3
        )
        StockItem.objects.create(
            part=self.component, quantity=1000, location=self.loc_b
        )

        output = build.create_build_output(5).first()

        # Partially complete the output (3 of 5)
        self.post(
            self._complete_url(build.pk),
            {
                'outputs': [{'output': output.pk, 'quantity': 3}],
                'location': self.loc_a.pk,
                'auto_allocate_stock': True,
                'allocation_options': {'interchangeable': True},
            },
            expected_code=200,
        )

        build.refresh_from_db()
        self.assertEqual(build.completed, 3)

        # 2 x 3 = 6 (setup quantity ignored)
        self.assertEqual(self._allocated(build), 6)

    def test_complete_output_no_auto_allocate(self):
        """By default, completing outputs does not allocate any stock."""
        build = self._make_build_with_bom(build_quantity=10, quantity=2)
        StockItem.objects.create(part=self.component, quantity=1000)

        output = build.create_build_output(5).first()

        self.post(
            self._complete_url(build.pk),
            {
                'outputs': [{'output': output.pk}],
                'location': self.loc_a.pk,
                # These options are ignored unless 'auto_allocate_stock' is set
                'allocation_options': {'interchangeable': True},
            },
            expected_code=200,
        )

        build.refresh_from_db()
        self.assertEqual(build.completed, 5)
        self.assertEqual(self._allocated(build), 0)

    def test_complete_output_auto_allocate_location(self):
        """The nested 'location' option restricts the source of allocated stock."""
        build = self._make_build_with_bom(build_quantity=10, quantity=1)
        in_location = StockItem.objects.create(
            part=self.component, quantity=100, location=self.loc_a
        )
        StockItem.objects.create(part=self.component, quantity=100, location=self.loc_b)

        output = build.create_build_output(4).first()

        self.post(
            self._complete_url(build.pk),
            {
                'outputs': [{'output': output.pk}],
                'location': self.loc_a.pk,
                'auto_allocate_stock': True,
                'allocation_options': {
                    'location': self.loc_a.pk,
                    'interchangeable': True,
                },
            },
            expected_code=200,
        )

        allocs = BuildItem.objects.filter(build_line__build=build)
        self.assertEqual(allocs.count(), 1)
        self.assertEqual(allocs.first().stock_item, in_location)
        self.assertEqual(allocs.first().quantity, 4)

    def test_complete_output_auto_allocate_default_options(self):
        """If no allocation options are provided, the default options are used."""
        build = self._make_build_with_bom(build_quantity=10, quantity=2)

        # Default options: stock is *not* interchangeable, so two stock items
        # for the same part would prevent allocation. Provide a single item.
        stock_item = StockItem.objects.create(part=self.component, quantity=1000)

        output = build.create_build_output(3).first()

        for options in [{}, {'allocation_options': None}]:
            output.refresh_from_db()

            self.post(
                self._complete_url(build.pk),
                {
                    'outputs': [{'output': output.pk, 'quantity': 1}],
                    'location': self.loc_a.pk,
                    'auto_allocate_stock': True,
                    **options,
                },
                expected_code=200,
            )

        allocs = BuildItem.objects.filter(build_line__build=build)
        self.assertEqual(allocs.first().stock_item, stock_item)
        self.assertEqual(self._allocated(build), 4)

    def test_complete_output_invalid_allocation_options(self):
        """Invalid nested allocation options are rejected."""
        build = self._make_build_with_bom(build_quantity=10, quantity=2)
        output = build.create_build_output(3).first()

        response = self.post(
            self._complete_url(build.pk),
            {
                'outputs': [{'output': output.pk}],
                'location': self.loc_a.pk,
                'auto_allocate_stock': True,
                'allocation_options': {'stock_sort_by': 'not_valid'},
            },
            expected_code=400,
        )

        self.assertIn('stock_sort_by', response.data['allocation_options'])

        output.refresh_from_db()
        self.assertTrue(output.is_building)

    def test_complete_output_over_allocation(self):
        """Completing outputs can over-allocate stock, if specified."""
        build = self._make_build_with_bom(build_quantity=10, quantity=2)
        StockItem.objects.create(part=self.component, quantity=1000)

        # Fully allocate the build order
        self.post(self._url(build.pk), {}, expected_code=200)
        self.assertEqual(self._allocated(build), 20)

        output = build.create_build_output(5).first()

        for allow, expected in [(False, 20), (True, 26)]:
            output.refresh_from_db()

            self.post(
                self._complete_url(build.pk),
                {
                    'outputs': [{'output': output.pk, 'quantity': 3 if allow else 1}],
                    'location': self.loc_a.pk,
                    'auto_allocate_stock': True,
                    'allocation_options': {'allow_over_allocation': allow},
                },
                expected_code=200,
            )

            self.assertEqual(self._allocated(build), expected)

    def test_complete_output_over_allocation_limited_by_stock(self):
        """Over-allocation is still limited by the available stock."""
        build = self._make_build_with_bom(build_quantity=10, quantity=2)
        StockItem.objects.create(part=self.component, quantity=25)

        # Fully allocate the build order (20 of 25 items)
        self.post(self._url(build.pk), {}, expected_code=200)

        output = build.create_build_output(10).first()

        self.post(
            self._complete_url(build.pk),
            {
                'outputs': [{'output': output.pk}],
                'location': self.loc_a.pk,
                'auto_allocate_stock': True,
                'allocation_options': {'allow_over_allocation': True},
            },
            expected_code=200,
        )

        # Only the remaining 5 items are available for over-allocation
        self.assertEqual(self._allocated(build), 25)

    def test_complete_output_options_metadata(self):
        """The allocation options are exposed as a nested object in the API metadata."""
        build = self._make_build_with_bom(build_quantity=10, quantity=2)

        response = self.options(self._complete_url(build.pk), expected_code=200)
        field = response.data['actions']['POST']['allocation_options']

        self.assertEqual(field['type'], 'nested object')

        for name in [
            'location',
            'exclude_location',
            'interchangeable',
            'substitutes',
            'optional_items',
            'stock_sort_by',
            'allow_over_allocation',
        ]:
            self.assertIn(name, field['children'])

    def test_complete_output_auto_allocate_duplicate_task(self):
        """A duplicated completion task does not allocate stock twice."""
        from build.tasks import complete_build_outputs

        build = self._make_build_with_bom(build_quantity=10, quantity=2)
        StockItem.objects.create(part=self.component, quantity=1000)

        output = build.create_build_output(3).first()

        for _ in range(2):
            complete_build_outputs(
                build.pk,
                outputs=[{'output_id': output.pk, 'quantity': None}],
                location_id=self.loc_a.pk,
                status=StockStatus.OK.value,
                auto_allocate={'interchangeable': True},
            )

        build.refresh_from_db()
        self.assertEqual(build.completed, 3)
        self.assertEqual(self._allocated(build), 6)


class BuildActionMissingPkTest(InvenTreeAPITestCase):
    """Regression tests for a class of bugs in the Build action endpoints.

    BuildOrderContextMixin looks up the target Build in get_serializer_context(), but
    silently swallows a not-found result (needed so schema/OPTIONS introspection
    doesn't break). Without an explicit check elsewhere, a POST against a
    non-existent pk fell through to the action serializer's save(), which
    unconditionally reads self.context['build'] - an unhandled KeyError (HTTP 500)
    rather than a clean 404. Fixed by BuildOrderContextMixin.create().
    """

    roles = ['build.add', 'build.change', 'build.delete']

    def test_actions_404_for_missing_build(self):
        """Every BuildOrderContextMixin-based action should 404, not 500, for a bad pk."""
        for url_name in [
            'api-build-issue',
            'api-build-hold',
            'api-build-cancel',
            'api-build-finish',
            'api-build-allocate',
            'api-build-unallocate',
        ]:
            url = reverse(url_name, kwargs={'pk': 999999})
            self.post(url, {}, expected_code=404)

    def test_output_actions_already_safe(self):
        """The build-output actions already guard against a missing build themselves.

        (BuildOutputScrap/Complete/Delete/AutoAllocate/Consume all call
        self.get_build() explicitly at the top of a custom post() override, which
        already raises NotFound correctly - this test just locks that in.)
        """
        for url_name in [
            'api-build-output-scrap',
            'api-build-output-complete',
            'api-build-output-delete',
            'api-build-auto-allocate',
            'api-build-consume',
        ]:
            url = reverse(url_name, kwargs={'pk': 999999})
            self.post(url, {}, expected_code=404)


class BuildActionRoleTest(InvenTreeAPITestCase):
    """Build action endpoints must require the correct role action.

    These endpoints use plain serializers, so the required role is declared
    explicitly via 'role_required'. Previously only the Django 'add' model
    permission was checked, so users with 'change' (but not 'add') were rejected.
    """

    fixtures = ['category', 'part', 'location', 'bom', 'build', 'build_line', 'stock']

    roles = ['build.view']

    def test_cancel_requires_change(self):
        """Cancelling a build requires 'change', and does not require 'add'."""
        bo = Build.objects.get(pk=1)
        status = bo.status
        url = reverse('api-build-cancel', kwargs={'pk': bo.pk})

        self.post(url, {}, expected_code=403)
        bo.refresh_from_db()
        self.assertEqual(bo.status, status)

        # Grant 'change' only (no 'add')
        self.assignRole('build.change')
        self.assertFalse(self.group.rule_sets.get(name='build').can_add)

        self.post(url, {}, expected_code=201)
        bo.refresh_from_db()
        self.assertEqual(bo.status, BuildStatus.CANCELLED)

    def test_output_delete_requires_delete(self):
        """Deleting build outputs requires the 'delete' role."""
        url = reverse('api-build-output-delete', kwargs={'pk': 1})

        self.assignRole('build.change')
        self.post(url, {'outputs': []}, expected_code=403)

        # Request now passes the permission check (and fails validation)
        self.assignRole('build.delete')
        self.post(url, {'outputs': []}, expected_code=400)


class CrossBuildAllocationTest(BuildAPITest):
    """Stock cannot be allocated spanning different build orders."""

    def setUp(self):
        """Create two builds of the same tracked assembly."""
        super().setUp()

        self.assembly = Part.objects.create(
            name='Cross Assembly',
            description='A tracked assembly',
            assembly=True,
            trackable=True,
        )

        self.component = Part.objects.create(
            name='Cross Component',
            description='A tracked component',
            component=True,
            trackable=True,
        )

        BomItem.objects.create(part=self.assembly, sub_part=self.component, quantity=1)

        self.b1 = Build.objects.create(
            part=self.assembly, reference='BO-7001', quantity=1
        )
        self.b2 = Build.objects.create(
            part=self.assembly, reference='BO-7002', quantity=1
        )

        self.b1_line = self.b1.build_lines.get()
        self.b2_line = self.b2.build_lines.get()

        self.b1_output = self.b1.create_build_output(1, serials=['7001']).first()
        self.b2_output = self.b2.create_build_output(1, serials=['7002']).first()

        self.location = StockLocation.objects.get(pk=1)

        self.s1 = StockItem.objects.create(
            part=self.component, quantity=1, serial='C-1', location=self.location
        )
        self.s2 = StockItem.objects.create(
            part=self.component, quantity=1, serial='C-2', location=self.location
        )

        self.n = BuildItem.objects.count()

    def test_build_item_api(self):
        """The BuildItem API rejects a build line and output from different builds."""
        url = reverse('api-build-item-list')

        # B2's line, installed into B1's output
        response = self.post(
            url,
            {
                'build_line': self.b2_line.pk,
                'stock_item': self.s1.pk,
                'install_into': self.b1_output.pk,
                'quantity': 1,
            },
            expected_code=400,
        )

        self.assertIn(
            'Build output does not match the parent build', str(response.data)
        )
        self.assertEqual(BuildItem.objects.count(), self.n)

        # Allocating against the matching build is still allowed
        self.post(
            url,
            {
                'build_line': self.b1_line.pk,
                'stock_item': self.s1.pk,
                'install_into': self.b1_output.pk,
                'quantity': 1,
            },
            expected_code=201,
        )

        self.assertEqual(BuildItem.objects.count(), self.n + 1)

    def test_build_item_model(self):
        """BuildItem model validation rejects a cross-build allocation."""
        with self.assertRaises(django_exceptions.ValidationError):
            BuildItem.objects.create(
                build_line=self.b2_line,
                stock_item=self.s1,
                install_into=self.b1_output,
                quantity=1,
            )

        self.assertEqual(BuildItem.objects.count(), self.n)

    def test_allocate_api(self):
        """The build allocation API rejects lines and outputs from a different build."""
        url = reverse('api-build-allocate', kwargs={'pk': self.b1.pk})

        # A build line from B2
        response = self.post(
            url,
            {
                'items': [
                    {
                        'build_line': self.b2_line.pk,
                        'stock_item': self.s1.pk,
                        'output': self.b1_output.pk,
                        'quantity': 1,
                    }
                ]
            },
            expected_code=400,
        )

        self.assertIn('Build line does not match the parent build', str(response.data))

        # An output from B2
        response = self.post(
            url,
            {
                'items': [
                    {
                        'build_line': self.b1_line.pk,
                        'stock_item': self.s1.pk,
                        'output': self.b2_output.pk,
                        'quantity': 1,
                    }
                ]
            },
            expected_code=400,
        )

        self.assertIn(
            'Build output does not match the parent build', str(response.data)
        )

        self.assertEqual(BuildItem.objects.count(), self.n)

        # Matching line and output is allowed
        self.post(
            url,
            {
                'items': [
                    {
                        'build_line': self.b1_line.pk,
                        'stock_item': self.s1.pk,
                        'output': self.b1_output.pk,
                        'quantity': 1,
                    }
                ]
            },
            expected_code=201,
        )

        self.assertEqual(BuildItem.objects.count(), self.n + 1)

    def create_legacy_cross_allocation(self):
        """Simulate a cross-build allocation created before validation was added."""
        BuildItem.objects.bulk_create([
            BuildItem(
                build_line=self.b2_line,
                stock_item=self.s1,
                install_into=self.b1_output,
                quantity=1,
            ),
            BuildItem(
                build_line=self.b1_line,
                stock_item=self.s2,
                install_into=self.b1_output,
                quantity=1,
            ),
        ])

    def test_complete_with_cross_allocation(self):
        """A build output with stock allocated from another build cannot be completed."""
        self.create_legacy_cross_allocation()

        url = reverse('api-build-output-complete', kwargs={'pk': self.b1.pk})

        response = self.post(
            url,
            {'outputs': [{'output': self.b1_output.pk}], 'location': self.location.pk},
            expected_code=400,
        )

        self.assertIn('allocated from a different build order', str(response.data))

        # Nothing has been consumed
        self.s1.refresh_from_db()
        self.b1_output.refresh_from_db()
        self.b2_line.refresh_from_db()

        self.assertTrue(self.s1.in_stock)
        self.assertIsNone(self.s1.consumed_by)
        self.assertTrue(self.b1_output.is_building)
        self.assertEqual(self.b2_line.consumed, 0)

    def test_scrap_with_cross_allocation(self):
        """A build output with stock allocated from another build cannot be scrapped."""
        self.create_legacy_cross_allocation()

        url = reverse('api-build-output-scrap', kwargs={'pk': self.b1.pk})

        response = self.post(
            url,
            {
                'outputs': [{'output': self.b1_output.pk}],
                'location': self.location.pk,
                'notes': 'Scrap',
            },
            expected_code=400,
        )

        self.assertIn('allocated from a different build order', str(response.data))

        self.s1.refresh_from_db()
        self.b1_output.refresh_from_db()

        self.assertTrue(self.s1.in_stock)
        self.assertTrue(self.b1_output.is_building)
