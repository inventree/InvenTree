"""Tests for the Order API."""

import base64
import io
import json
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from unittest import mock

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from djmoney.money import Money
from icalendar import Calendar
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError

from common.currency import currency_codes
from common.models import InvenTreeCustomUserStateModel, InvenTreeSetting
from common.settings import set_global_setting
from company.models import Address, Company, Contact, SupplierPart, SupplierPriceBreak
from InvenTree.helpers_mfa import get_codes
from InvenTree.unit_test import InvenTreeAPITestCase, stock_history
from order import models
from order.models import SalesOrderAllocation, SalesOrderLineItem, SalesOrderShipment
from order.serializers import TransferOrderSerialAllocationSerializer
from order.status_codes import (
    PurchaseOrderStatus,
    ReturnOrderLineStatus,
    ReturnOrderStatus,
    SalesOrderStatus,
    SalesOrderStatusGroups,
    TransferOrderStatus,
    TransferOrderStatusGroups,
)
from part.models import Part
from stock.models import StockItem, StockLocation, StockSortOrder
from stock.status_codes import StockHistoryCode, StockStatus
from users.models import Owner


class OrderTest(InvenTreeAPITestCase):
    """Base class for order API unit testing."""

    fixtures = [
        'category',
        'part',
        'company',
        'location',
        'supplier_part',
        'stock',
        'order',
        'sales_order',
        'transfer_order',
    ]

    roles = [
        'purchase_order.change',
        'sales_order.change',
        'transfer_order.change',
        'part.view',
        'stock.view',
        'stock_location.view',
    ]

    def filter(self, filters, count):
        """Test API filters."""
        response = self.get(self.LIST_URL, filters)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), count)

        return response


class PurchaseOrderTest(OrderTest):
    """Tests for the PurchaseOrder API."""

    LIST_URL = reverse('api-po-list')

    def assert_available_transitions(self, po, available, unavailable):
        """Assert which transitions are available for a purchase order."""
        response = self.get(
            reverse('api-po-transitions', kwargs={'pk': po.pk}), expected_code=200
        )
        transitions = {transition['url_path'] for transition in response.json()}

        for transition in available:
            self.assertIn(transition, transitions)

        for transition in unavailable:
            self.assertNotIn(transition, transitions)

    def test_options(self):
        """Test the PurchaseOrder OPTIONS endpoint."""
        self.assignRole('purchase_order.add')

        response = self.options(self.LIST_URL, expected_code=200)

        data = response.data
        self.assertEqual(data['name'], 'Purchase Order List')

        post = data['actions']['POST']

        def check_options(data, field_name, spec):
            """Helper function to check that the options are configured correctly."""
            field_data = data[field_name]

            for k, v in spec.items():
                self.assertIn(k, field_data)
                self.assertEqual(field_data[k], v)

        # Checks for the 'address' field
        check_options(
            post,
            'address',
            {
                'type': 'related field',
                'label': 'Supplier Address',
                'help_text': 'Supplier address for this order',
            },
        )

        # Checks for the 'order_currency' field
        check_options(
            post,
            'order_currency',
            {
                'type': 'choice',
                'required': False,
                'read_only': False,
                'label': 'Order Currency',
                'help_text': 'Currency for this order (leave blank to use company default)',
            },
        )

        # Checks for the 'reference' field
        check_options(
            post,
            'reference',
            {
                'type': 'string',
                'required': True,
                'read_only': False,
                'label': 'Reference',
            },
        )

        # Checks for the 'supplier' field
        check_options(
            post,
            'supplier',
            {'type': 'related field', 'required': True, 'api_url': '/api/company/'},
        )

    def test_po_list(self):
        """Test the PurchaseOrder list API endpoint."""
        # List *ALL* PurchaseOrder items
        self.filter({}, 7)

        # Filter by assigned-to-me
        self.filter({'assigned_to_me': 1}, 0)
        self.filter({'assigned_to_me': 0}, 7)

        # Filter by supplier
        self.filter({'supplier': 1}, 1)
        self.filter({'supplier': 3}, 5)

        # Filter by "outstanding"
        self.filter({'outstanding': True}, 5)
        self.filter({'outstanding': False}, 2)

        # Filter by "status"
        self.filter({'status': PurchaseOrderStatus.PENDING.value}, 3)
        self.filter({'status': PurchaseOrderStatus.CANCELLED.value}, 1)

        # Filter by "reference"
        self.filter({'reference': 'PO-0001'}, 1)
        self.filter({'reference': 'PO-9999'}, 0)

        # Filter by "assigned_to_me"
        self.filter({'assigned_to_me': 1}, 0)
        self.filter({'assigned_to_me': 0}, 7)

        # Filter by "part"
        self.filter({'part': 1}, 2)
        self.filter({'part': 2}, 0)  # Part not assigned to any PO

        # Filter by "supplier_part"
        self.filter({'supplier_part': 1}, 1)
        self.filter({'supplier_part': 3}, 2)
        self.filter({'supplier_part': 4}, 0)

        # Filter by "tags"
        self.filter({'tags': True}, 7)

    def test_total_price(self):
        """Unit tests for the 'total_price' field."""
        # Ensure we have exchange rate data
        self.generate_exchange_rates()

        currencies = currency_codes()
        n = len(currencies)

        idx = 0

        new_orders = []

        # Let's generate some more orders
        for supplier in Company.objects.filter(is_supplier=True):
            for _idx in range(10):
                new_orders.append(
                    models.PurchaseOrder(supplier=supplier, reference=f'PO-{idx + 100}')
                )

                idx += 1

        models.PurchaseOrder.objects.bulk_create(new_orders)

        idx = 0

        # Create some purchase order line items
        lines = []

        for po in models.PurchaseOrder.objects.all():
            for sp in po.supplier.supplied_parts.all():
                lines.append(
                    models.PurchaseOrderLineItem(
                        order=po,
                        part=sp,
                        quantity=idx + 1,
                        purchase_price=Money((idx + 1) / 10, currencies[idx % n]),
                    )
                )

                idx += 1

        models.PurchaseOrderLineItem.objects.bulk_create(lines)

        # List all purchase orders
        for limit in [1, 5, 10, 100]:
            with CaptureQueriesContext(connection) as ctx:
                response = self.get(
                    self.LIST_URL, data={'limit': limit}, expected_code=200
                )

                # Total database queries must be below 25, independent of the number of results
                self.assertLess(len(ctx), 25)

                for result in response.data['results']:
                    self.assertIn('total_price', result)
                    self.assertIn('order_currency', result)

    def test_overdue(self):
        """Test "overdue" status."""
        self.filter({'overdue': True}, 0)
        self.filter({'overdue': False}, 7)

        order = models.PurchaseOrder.objects.get(pk=1)
        order.target_date = datetime.now().date() - timedelta(days=10)
        order.save()

        self.filter({'overdue': True}, 1)
        self.filter({'overdue': False}, 6)

    def test_po_detail(self):
        """Test the PurchaseOrder detail API endpoint."""
        url = '/api/order/po/1/'

        response = self.get(url)

        self.assertEqual(response.status_code, 200)

        data = response.data

        self.assertEqual(data['pk'], 1)
        self.assertEqual(data['description'], 'Ordering some screws')

    def test_po_status_custom_key_options(self):
        """Test that status_custom_key is exposed as writable in options."""
        self.assignRole('purchase_order.add')

        response = self.options(self.LIST_URL, expected_code=200)
        post = response.data['actions']['POST']

        self.assertIn('status_custom_key', post)
        self.assertEqual(post['status_custom_key']['required'], False)
        self.assertEqual(post['status_custom_key']['read_only'], False)

    def test_po_status_custom_key_patch_valid(self):
        """Test patching a valid custom status key for the current PO status."""
        self.assignRole('purchase_order.change')

        po = models.PurchaseOrder.objects.get(pk=1)
        self.assertEqual(po.status, PurchaseOrderStatus.PENDING.value)

        custom_status = InvenTreeCustomUserStateModel.objects.create(
            key=901,
            name='PO Pending Custom',
            label='PO Pending Custom',
            color='secondary',
            logical_key=PurchaseOrderStatus.PENDING.value,
            model=ContentType.objects.get_for_model(models.PurchaseOrder),
            reference_status='PurchaseOrderStatus',
        )

        url = reverse('api-po-detail', kwargs={'pk': po.pk})
        response = self.patch(
            url, {'status_custom_key': custom_status.key}, expected_code=200
        )

        self.assertEqual(response.data['status'], PurchaseOrderStatus.PENDING.value)
        self.assertEqual(response.data['status_custom_key'], custom_status.key)

    def test_po_status_custom_key_patch_invalid(self):
        """Test patching an invalid custom status key for a PO."""
        self.assignRole('purchase_order.change')

        po = models.PurchaseOrder.objects.get(pk=1)
        url = reverse('api-po-detail', kwargs={'pk': po.pk})

        response = self.patch(url, {'status_custom_key': 999999}, expected_code=400)

        self.assertIn('status_custom_key', response.data)

    def test_po_status_custom_key_patch_wrong_logical_status(self):
        """Test patching a custom key mapped to a different logical status."""
        self.assignRole('purchase_order.change')

        po = models.PurchaseOrder.objects.get(pk=1)
        self.assertEqual(po.status, PurchaseOrderStatus.PENDING.value)

        custom_status = InvenTreeCustomUserStateModel.objects.create(
            key=902,
            name='PO Placed Custom',
            label='PO Placed Custom',
            color='secondary',
            logical_key=PurchaseOrderStatus.PLACED.value,
            model=ContentType.objects.get_for_model(models.PurchaseOrder),
            reference_status='PurchaseOrderStatus',
        )

        url = reverse('api-po-detail', kwargs={'pk': po.pk})
        response = self.patch(
            url, {'status_custom_key': custom_status.key}, expected_code=400
        )

        self.assertIn('status_custom_key', response.data)

    def test_po_reference(self):
        """Test that a reference with a too big / small reference is handled correctly."""
        # get permissions
        self.assignRole('purchase_order.add')

        url = reverse('api-po-list')
        huge_number = 'PO-92233720368547758089999999999999999'

        response = self.post(
            url,
            {
                'supplier': 1,
                'reference': huge_number,
                'description': 'PO created via the API',
            },
            expected_code=201,
        )

        order = models.PurchaseOrder.objects.get(pk=response.data['pk'])

        # Check that the created_by field is set correctly
        self.assertEqual(order.created_by.username, 'testuser')

        self.assertEqual(order.reference, huge_number)
        self.assertEqual(order.reference_int, 0x7FFFFFFF)

    def test_po_reference_wildcard_default(self):
        """Test that a reference with a wildcard default."""
        # get permissions
        self.assignRole('purchase_order.add')

        # set PO reference setting
        set_global_setting('PURCHASEORDER_REFERENCE_PATTERN', '{?:PO}-{ref:04d}')

        url = reverse('api-po-list')

        # first, check that the default character is suggested by OPTIONS
        options = json.loads(self.options(url).content)
        suggested_reference = options['actions']['POST']['reference']['default']
        self.assertTrue(suggested_reference.startswith('PO-'))

        # next, check that certain variations of a provided reference are accepted
        test_accepted_references = ['PO-9991', 'P-9992', 'T-9993', 'ABC-9994']
        for ref in test_accepted_references:
            response = self.post(
                url,
                {
                    'supplier': 1,
                    'reference': ref,
                    'description': 'PO created via the API',
                },
                expected_code=201,
            )
            order = models.PurchaseOrder.objects.get(pk=response.data['pk'])
            self.assertEqual(order.reference, ref)

        # finally, check that certain provided referencees are rejected (because the wildcard character is required!)
        test_rejected_references = ['9995', '-9996']
        for ref in test_rejected_references:
            response = self.post(
                url,
                {
                    'supplier': 1,
                    'reference': ref,
                    'description': 'PO created via the API',
                },
                expected_code=400,
            )

    def test_po_attachments(self):
        """Test the list endpoint for the PurchaseOrderAttachment model."""
        url = reverse('api-attachment-list')

        response = self.get(url, {'model_type': 'purchaseorder'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_output_options(self):
        """Test the various output options for the PurchaseOrder detail endpoint."""
        self.run_output_test(
            reverse('api-po-detail', kwargs={'pk': 1}), ['supplier_detail']
        )

    def test_po_operations(self):
        """Test that we can create / edit and delete a PurchaseOrder via the API."""
        n = models.PurchaseOrder.objects.count()

        url = reverse('api-po-list')

        # Initially we do not have "add" permission for the PurchaseOrder model,
        # so this POST request should return 403
        response = self.post(
            url,
            {
                'supplier': 1,
                'reference': '123456789-xyz',
                'description': 'PO created via the API',
            },
            expected_code=403,
        )

        # And no new PurchaseOrder objects should have been created
        self.assertEqual(models.PurchaseOrder.objects.count(), n)

        # Ok, now let's give this user the correct permission
        self.assignRole('purchase_order.add')

        # Initially we do not have "add" permission for the PurchaseOrder model,
        # so this POST request should return 403
        response = self.post(
            url,
            {
                'supplier': 1,
                'reference': 'PO-123456789',
                'description': 'PO created via the API',
            },
            expected_code=201,
        )

        self.assertEqual(models.PurchaseOrder.objects.count(), n + 1)

        pk = response.data['pk']

        # Try to create a PurchaseOrder with identical reference (should fail!)
        response = self.post(
            url,
            {
                'supplier': 1,
                'reference': '123456789-xyz',
                'description': 'A different description',
            },
            expected_code=400,
        )

        self.assertEqual(models.PurchaseOrder.objects.count(), n + 1)

        url = reverse('api-po-detail', kwargs={'pk': pk})

        # Get detail info!
        response = self.get(url)
        self.assertEqual(response.data['pk'], pk)
        self.assertEqual(response.data['reference'], 'PO-123456789')

        # Try to alter (edit) the PurchaseOrder
        response = self.patch(url, {'reference': 'PO-12345'}, expected_code=200)

        # Reference should have changed
        self.assertEqual(response.data['reference'], 'PO-12345')

        # Now, let's try to delete it!
        # Initially, we do *not* have the required permission!
        response = self.delete(url, expected_code=403)

        # Now, add the "delete" permission!
        self.assignRole('purchase_order.delete')

        response = self.delete(url, expected_code=204)

        # Number of PurchaseOrder objects should have decreased
        self.assertEqual(models.PurchaseOrder.objects.count(), n)

        # And if we try to access the detail view again, it has gone
        response = self.get(url, expected_code=404)

    def test_po_create(self):
        """Test that we can create a new PurchaseOrder via the API."""
        self.assignRole('purchase_order.add')

        setting = 'PURCHASEORDER_REQUIRE_RESPONSIBLE'
        url = reverse('api-po-list')

        InvenTreeSetting.set_setting(setting, False)

        data = {
            'reference': 'PO-12345678',
            'supplier': 1,
            'description': 'A test purchase order',
        }

        self.post(url, data, expected_code=201)

        # Check the 'responsible required' field
        InvenTreeSetting.set_setting(setting, True)

        data['reference'] = 'PO-12345679'
        data['responsible'] = None

        response = self.post(url, data, expected_code=400)

        self.assertIn('Responsible user or group must be specified', str(response.data))

        owner = Owner.objects.first()
        assert owner
        data['responsible'] = owner.pk

        response = self.post(url, data, expected_code=201)

        # Revert the setting to previous value
        InvenTreeSetting.set_setting(setting, False)

    def test_po_create_default_destination(self):
        """Test that the PURCHASEORDER_DEFAULT_RECEIVE_LOCATION setting is applied on creation."""
        self.assignRole('purchase_order.add')

        url = reverse('api-po-list')
        location = StockLocation.objects.first()
        assert location

        # By default, no destination is set on the setting - so the field is left blank
        set_global_setting('PURCHASEORDER_DEFAULT_RECEIVE_LOCATION', '')

        data = {
            'reference': 'PO-99990001',
            'supplier': 1,
            'description': 'A test purchase order',
        }

        response = self.post(url, data, expected_code=201)
        self.assertIsNone(response.data['destination'])

        # Now, set the global default - newly created orders should inherit it
        set_global_setting('PURCHASEORDER_DEFAULT_RECEIVE_LOCATION', location.pk)

        # The OPTIONS metadata for the 'destination' field should reflect the default location
        response = self.options(url, expected_code=200)
        self.assertEqual(
            response.data['actions']['POST']['destination']['default'], location.pk
        )

        data['reference'] = 'PO-99990002'

        response = self.post(url, data, expected_code=201)
        self.assertEqual(response.data['destination'], location.pk)

        # An explicitly provided destination should always take priority
        other_location = StockLocation.objects.exclude(pk=location.pk).first()
        assert other_location

        data['reference'] = 'PO-99990003'
        data['destination'] = other_location.pk

        response = self.post(url, data, expected_code=201)
        self.assertEqual(response.data['destination'], other_location.pk)

        # Revert the setting to its previous value
        set_global_setting('PURCHASEORDER_DEFAULT_RECEIVE_LOCATION', '')

    def test_po_creation_date(self):
        """Test that we can create set the creation_date field of PurchaseOrder via the API."""
        self.assignRole('purchase_order.add')

        response = self.post(
            reverse('api-po-list'),
            {
                'reference': 'PO-19881110',
                'supplier': 1,
                'description': 'PO created on 1988-11-10',
                'creation_date': '1988-11-10',
            },
            expected_code=201,
        )

        po = models.PurchaseOrder.objects.get(pk=response.data['pk'])
        self.assertEqual(po.creation_date, datetime(1988, 11, 10).date())

        """Ensure if we do not pass the creation_date field than the current date will be saved"""
        creation_date = datetime.now().date()
        response = self.post(
            reverse('api-po-list'),
            {
                'reference': 'PO-11111111',
                'supplier': 1,
                'description': 'Check that the creation date is today',
            },
            expected_code=201,
        )

        po = models.PurchaseOrder.objects.get(pk=response.data['pk'])
        self.assertEqual(po.creation_date, creation_date)

        # Next, check that the creation_date is read-only on update
        po_pk = po.pk
        response = self.patch(
            reverse('api-po-detail', kwargs={'pk': po_pk}),
            {'creation_date': '2000-01-01'},
            expected_code=200,
        )
        po.refresh_from_db()
        self.assertEqual(po.creation_date, creation_date)

    def test_po_duplicate(self):
        """Test that we can duplicate a PurchaseOrder via the API."""
        self.assignRole('purchase_order.add')

        po = models.PurchaseOrder.objects.get(pk=1)

        self.assertGreater(po.lines.count(), 0)

        lines = []

        # Add some extra line items to this order
        for idx in range(5):
            lines.append(
                models.PurchaseOrderExtraLine(
                    order=po, quantity=idx + 10, reference='some reference'
                )
            )

        # bulk create orders
        models.PurchaseOrderExtraLine.objects.bulk_create(lines)

        data = self.get(reverse('api-po-detail', kwargs={'pk': 1})).data

        del data['pk']
        del data['reference']

        # Duplicate with non-existent PK to provoke error
        data['duplicate'] = {
            'original': 10000001,
            'copy_lines': True,
            'copy_extra_lines': False,
        }

        data['reference'] = 'PO-9999'

        # Duplicate via the API
        response = self.post(reverse('api-po-list'), data, expected_code=400)

        data['duplicate'] = {
            'original': 1,
            'copy_lines': True,
            'copy_extra_lines': False,
        }

        data['reference'] = 'PO-9999'

        # Duplicate via the API
        response = self.post(reverse('api-po-list'), data, expected_code=201)

        # Order is for the same supplier
        self.assertEqual(response.data['supplier'], po.supplier.pk)

        po_dup = models.PurchaseOrder.objects.get(pk=response.data['pk'])

        self.assertEqual(po_dup.extra_lines.count(), 0)
        self.assertEqual(po_dup.lines.count(), po.lines.count())

        data['reference'] = 'PO-9998'

        data['duplicate'] = {
            'original': 1,
            'copy_lines': False,
            'copy_extra_lines': True,
        }

        response = self.post(reverse('api-po-list'), data, expected_code=201)

        po_dup = models.PurchaseOrder.objects.get(pk=response.data['pk'])

        self.assertEqual(po_dup.extra_lines.count(), po.extra_lines.count())
        self.assertEqual(po_dup.lines.count(), 0)

    def test_po_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a PurchaseOrder via the API.

        PurchaseOrderSerializer declares its 'duplicate' options with
        copy_notes=True, so notes should be copied by default (i.e. without
        explicitly requesting it).
        """
        from common.models import Note

        self.assignRole('purchase_order.add')

        po = models.PurchaseOrder.objects.get(pk=1)

        Note.objects.create(
            model_type=ContentType.objects.get_for_model(models.PurchaseOrder),
            model_id=po.pk,
            title='Original Note',
            content='<p>Some purchase order notes</p>',
        )

        response = self.post(
            reverse('api-po-list'),
            {
                'supplier': po.supplier.pk,
                'reference': 'PO-9997',
                'description': po.description,
                'duplicate': {'original': po.pk},
            },
            expected_code=201,
        )

        po_dup = models.PurchaseOrder.objects.get(pk=response.data['pk'])
        assert po_dup is not None
        self.assertEqual(po_dup.notes.count(), 1)
        note = po_dup.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some purchase order notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            reverse('api-po-list'),
            {
                'supplier': po.supplier.pk,
                'reference': 'PO-9996',
                'description': po.description,
                'duplicate': {'original': po.pk, 'copy_notes': False},
            },
            expected_code=201,
        )

        po_no_notes = models.PurchaseOrder.objects.get(pk=response.data['pk'])
        self.assertEqual(po_no_notes.notes.count(), 0)

    def test_po_cancel(self):
        """Test the PurchaseOrderCancel API endpoint."""
        po = models.PurchaseOrder.objects.get(pk=1)

        self.assertEqual(po.status, PurchaseOrderStatus.PENDING)

        url = reverse('api-po-cancel', kwargs={'pk': po.pk})

        # Get an OPTIONS request from the endpoint
        self.options(url, data={'context': True}, expected_code=200)

        # Try to cancel the PO, but without required permissions
        self.post(url, {}, expected_code=403)

        self.assignRole('purchase_order.add')

        self.post(url, {}, expected_code=201)

        po.refresh_from_db()

        self.assertEqual(po.status, PurchaseOrderStatus.CANCELLED)

        # Try to cancel again (should fail)
        self.post(url, {}, expected_code=400)

    def test_po_complete(self):
        """Test the PurchaseOrderComplete API endpoint."""
        po = models.PurchaseOrder.objects.get(pk=3)

        url = reverse('api-po-complete', kwargs={'pk': po.pk})

        self.assertEqual(po.status, PurchaseOrderStatus.PLACED)

        # Try to complete the PO, without required permissions
        self.post(url, {}, expected_code=403)

        self.assignRole('purchase_order.add')

        # Add a line item
        sp = SupplierPart.objects.filter(supplier=po.supplier).first()

        models.PurchaseOrderLineItem.objects.create(part=sp, order=po, quantity=100)

        # Should fail due to incomplete lines
        response = self.post(url, {}, expected_code=400)

        self.assertIn(
            'Order has incomplete line items', str(response.data['accept_incomplete'])
        )

        # Post again, accepting incomplete line items
        self.post(url, {'accept_incomplete': True}, expected_code=201)

        po.refresh_from_db()

        self.assertEqual(po.status, PurchaseOrderStatus.COMPLETE)

        # Completing again must report the order as already complete,
        # rather than a generic "transition not available" message
        response = self.post(url, {'accept_incomplete': True}, expected_code=400)
        self.assertEqual(response.data['detail'], 'Purchase Order is already Complete')

    def test_po_complete_rejected_on_save(self):
        """A validation error raised while saving the completed order is reported as-is.

        Regression test: django-fsm sets the status to the target before the save, so a
        save-time rejection (e.g. from a validation plugin) was previously reported as
        "Transition 'complete_order' is not available from state '30'", hiding the cause.
        """
        po = models.PurchaseOrder.objects.get(pk=3)
        self.assertEqual(po.status, PurchaseOrderStatus.PLACED)

        url = reverse('api-po-complete', kwargs={'pk': po.pk})
        self.assignRole('purchase_order.add')

        with mock.patch.object(
            models.PurchaseOrder,
            'run_plugin_validation',
            side_effect=ValidationError('Rejected by plugin'),
        ):
            response = self.post(url, {'accept_incomplete': True}, expected_code=400)

        self.assertEqual(response.data['detail'], 'Rejected by plugin')
        self.assertEqual(response.data['state'], PurchaseOrderStatus.PLACED.value)

        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatus.PLACED)

    def test_po_complete_stale_instance_is_noop(self):
        """A second completion attempt with a stale order instance must be a no-op.

        Regression test: _action_complete() checked 'status' on the caller's
        (potentially stale) instance, so two concurrent completion requests could
        both run the completion side effects (duplicate COMPLETED events and
        duplicate pricing-update scheduling). The status is now re-read (under
        lock) from the database before the check.
        """
        po = models.PurchaseOrder.objects.get(pk=3)
        self.assertEqual(po.status, PurchaseOrderStatus.PLACED)

        # Two "concurrent" requests each hold their own instance of the order
        po_a = models.PurchaseOrder.objects.get(pk=po.pk)
        po_b = models.PurchaseOrder.objects.get(pk=po.pk)

        po_a.complete_order()

        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatus.COMPLETE)

        # The second (stale) instance still believes the order is PLACED -
        # completion must be skipped based on the database state
        self.assertEqual(po_b.status, PurchaseOrderStatus.PLACED)

        with self.assertRaises(ValidationError) as err:
            po_b.complete_order()

        self.assertIn('Purchase Order is already Complete', str(err.exception))

        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatus.COMPLETE)

    def test_po_hold(self):
        """Test the PurchaseOrderHold API endpoint."""
        po = models.PurchaseOrder.objects.get(pk=1)
        url = reverse('api-po-hold', kwargs={'pk': po.pk})

        # Try to hold the PO, without required permissions
        self.post(url, {}, expected_code=403)
        self.assignRole('purchase_order.add')
        self.post(url, {}, expected_code=201)
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatus.ON_HOLD)

    def test_po_issue(self):
        """Test the PurchaseOrderIssue API endpoint."""
        po = models.PurchaseOrder.objects.get(pk=2)

        url = reverse('api-po-issue', kwargs={'pk': po.pk})
        transitions_url = reverse('api-po-transitions', kwargs={'pk': po.pk})

        # Try to issue the PO, without required permissions
        self.clearRoles()
        self.post(url, {}, expected_code=403)
        # Check introspection endpoint too
        self.get(transitions_url, expected_code=403)

        self.assignRole('purchase_order.view')
        self.assignRole('purchase_order.add')
        self.get(transitions_url, expected_code=200)
        self.assert_available_transitions(
            po, available=['issue'], unavailable=['complete']
        )

        self.post(url, {}, expected_code=201)

        self.assert_available_transitions(
            po, available=['complete'], unavailable=['issue']
        )

        po.refresh_from_db()

        self.assertEqual(po.status, PurchaseOrderStatus.PLACED)

    def test_po_calendar(self):
        """Test the calendar export endpoint."""
        # Create required purchase orders
        self.assignRole('purchase_order.add')

        for i in range(1, 9):
            self.post(
                reverse('api-po-list'),
                {
                    'reference': f'PO-1100000{i}',
                    'supplier': 1,
                    'description': f'Calendar PO {i}',
                    'target_date': f'2024-12-{i:02d}',
                },
                expected_code=201,
            )

        # Get some of these orders with target date, complete or cancel them
        for po in models.PurchaseOrder.objects.filter(target_date__isnull=False):
            if po.reference in [
                'PO-11000001',
                'PO-11000002',
                'PO-11000003',
                'PO-11000004',
            ]:
                # Set issued status for these POs
                self.post(
                    reverse('api-po-issue', kwargs={'pk': po.pk}), {}, expected_code=201
                )

                if po.reference in ['PO-11000001', 'PO-11000002']:
                    # Set complete status for these POs
                    self.post(
                        reverse('api-po-complete', kwargs={'pk': po.pk}),
                        {'accept_incomplete': True},
                        expected_code=201,
                    )

            elif po.reference in ['PO-11000005', 'PO-11000006']:
                # Set cancel status for these POs
                self.post(
                    reverse('api-po-cancel', kwargs={'pk': po.pk}),
                    {'accept_incomplete': True},
                    expected_code=201,
                )

        url = reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'})

        # Test without completed orders
        response = self.get(url, expected_code=200, format=None)

        number_orders = len(
            models.PurchaseOrder.objects.filter(target_date__isnull=False).filter(
                status__lt=PurchaseOrderStatus.COMPLETE.value
            )
        )

        # Transform content to a Calendar object
        calendar = Calendar.from_ical(response.content)
        n_events = 0
        # Count number of events in calendar
        for component in calendar.walk():
            if component.name == 'VEVENT':
                n_events += 1

        self.assertGreaterEqual(n_events, 1)
        self.assertEqual(number_orders, n_events)

        # Test with completed orders
        response = self.get(
            url, data={'include_completed': 'True'}, expected_code=200, format=None
        )

        number_orders_incl_completed = len(
            models.PurchaseOrder.objects.filter(target_date__isnull=False)
        )

        self.assertGreater(number_orders_incl_completed, number_orders)

        # Transform content to a Calendar object
        calendar = Calendar.from_ical(response.content)
        n_events = 0
        # Count number of events in calendar
        for component in calendar.walk():
            if component.name == 'VEVENT':
                n_events += 1

        self.assertGreaterEqual(n_events, 1)
        self.assertEqual(number_orders_incl_completed, n_events)

    def test_po_calendar_noauth(self):
        """Test accessing calendar without authorization."""
        self.client.logout()
        response = self.client.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'}),
            format='json',
        )

        self.assertEqual(response.status_code, 401)

        resp_dict = response.json()
        self.assertEqual(
            resp_dict['detail'], 'Authentication credentials were not provided.'
        )

    @override_settings(BASIC_AUTH_ENABLED=True)
    def test_po_calendar_auth(self):
        """Test accessing calendar with header authorization."""
        self.client.logout()
        base64_token = base64.b64encode(
            f'{self.username}:{self.password}'.encode('ascii')
        ).decode('ascii')
        response = self.client.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'}),
            format='json',
            headers={'authorization': f'basic {base64_token}'},
        )
        self.assertEqual(response.status_code, 200)

    @override_settings(BASIC_AUTH_ENABLED=False)
    def test_po_calendar_auth_disabled(self):
        """Test that header authorization is rejected if basic auth is disabled."""
        self.client.logout()
        base64_token = base64.b64encode(
            f'{self.username}:{self.password}'.encode('ascii')
        ).decode('ascii')
        response = self.client.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'}),
            format='json',
            headers={'authorization': f'basic {base64_token}'},
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('WWW-Authenticate', response)

    @override_settings(BASIC_AUTH_ENABLED=True)
    def test_po_calendar_auth_password_colon(self):
        """Test header authorization with a password containing a colon."""
        password = 'pass:word:123'
        self.user.set_password(password)
        self.user.save()
        self.client.logout()

        base64_token = base64.b64encode(f'{self.username}:{password}'.encode()).decode(
            'ascii'
        )
        response = self.client.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'}),
            format='json',
            headers={'authorization': f'basic {base64_token}'},
        )
        self.assertEqual(response.status_code, 200)

    @override_settings(BASIC_AUTH_ENABLED=True)
    def test_po_calendar_auth_malformed(self):
        """Test that malformed basic authorization headers return 401, not 500."""
        self.client.logout()
        url = reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'})

        for token in [
            'not-base64!!',  # invalid base64
            base64.b64encode(b'\xff\xfe\xfd').decode('ascii'),  # invalid utf-8
            base64.b64encode(b'no-colon-here').decode('ascii'),  # no separator
        ]:
            response = self.client.get(
                url, format='json', headers={'authorization': f'basic {token}'}
            )
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response['WWW-Authenticate'], 'Basic realm="api"')

    @override_settings(BASIC_AUTH_ENABLED=True)
    def test_po_calendar_auth_mfa(self):
        """Test that header authorization creates no session, and is refused for users with MFA."""
        self.client.logout()
        url = reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'})
        base64_token = base64.b64encode(
            f'{self.username}:{self.password}'.encode('ascii')
        ).decode('ascii')
        headers = {'authorization': f'basic {base64_token}'}

        response = self.client.get(url, format='json', headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)

        get_codes(self.user)

        response = self.client.get(url, format='json', headers=headers)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Basic realm="api"')

    def test_po_calendar_no_permission(self):
        """Test that an authenticated user without purchase_order view permission is denied."""
        self.clearRoles()

        response = self.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'purchase-order'}),
            expected_code=403,
            format=None,
        )

        resp_dict = response.json()
        self.assertEqual(
            resp_dict['detail'], 'You do not have permission to view this resource.'
        )

    def test_po_custom_status_query_count(self):
        """Test that listing PurchaseOrders with custom statuses does not cause N+1 queries.

        Ensures that resolving the 'status_text' field for custom status values
        is O(1) in database queries, not O(N) relative to the number of results.
        """
        from django.contrib.contenttypes.models import ContentType

        po_content_type = ContentType.objects.get_for_model(models.PurchaseOrder)

        # 10 custom status values - different keys, labels, and logical_keys
        logical_keys = [
            PurchaseOrderStatus.PENDING.value,
            PurchaseOrderStatus.PLACED.value,
            PurchaseOrderStatus.ON_HOLD.value,
            PurchaseOrderStatus.COMPLETE.value,
            PurchaseOrderStatus.CANCELLED.value,
            PurchaseOrderStatus.LOST.value,
            PurchaseOrderStatus.RETURNED.value,
            PurchaseOrderStatus.PENDING.value,
            PurchaseOrderStatus.PLACED.value,
            PurchaseOrderStatus.ON_HOLD.value,
        ]

        custom_statuses = [
            InvenTreeCustomUserStateModel.objects.create(
                key=1000 + i,
                name=f'PoCustomStatus{i}',
                label=f'PO Custom Status Label {i}',
                color='secondary',
                logical_key=logical_keys[i],
                model=po_content_type,
                reference_status='PurchaseOrderStatus',
            )
            for i in range(10)
        ]

        # Create 100 purchase orders, cycling through the custom statuses
        supplier = Company.objects.filter(is_supplier=True).first()
        models.PurchaseOrder.objects.bulk_create([
            models.PurchaseOrder(
                supplier=supplier,
                reference=f'PO-QTEST-{i}',
                status=custom_statuses[i % 10].logical_key,
                status_custom_key=custom_statuses[i % 10].key,
            )
            for i in range(100)
        ])

        # Query count must stay below the fixed threshold for all limit values.
        # An N+1 bug would push limit=50 or limit=100 well over the threshold.
        for limit in [1, 5, 10, 25, 50, 100]:
            response = self.get(
                self.LIST_URL,
                data={'limit': limit},
                expected_code=200,
                max_query_count=50,
            )

            for result in response.data['results']:
                self.assertIn('status_text', result)
                self.assertIsNotNone(result['status_text'])

    def test_status_codes_endpoint(self):
        """The 'po/status/' endpoint must resolve to the status-codes view.

        Regression test: PurchaseOrder is served by a ViewSet router, whose
        generated detail route ('po/<pk>/') uses DRF's default, permissive pk
        lookup regex. That regex is happy to match the literal segment 'status'
        as a pk, so if the router is registered ahead of the 'po/status/' path in
        the urlconf, this endpoint gets swallowed by
        PurchaseOrderViewSet.retrieve(pk='status') instead of reaching StatusView -
        returning a 404 (no such PurchaseOrder) rather than the status code data.
        """
        response = self.get(reverse('api-po-status-codes'), expected_code=200)

        # A genuine StatusView response - not a PurchaseOrder-detail-shaped 404
        self.assertIn('status_class', response.data)
        self.assertIn('values', response.data)
        self.assertIn('PENDING', response.data['values'])
        self.assertEqual(
            response.data['values']['PENDING']['key'], PurchaseOrderStatus.PENDING.value
        )


class PurchaseOrderReceivingCompanyTest(OrderTest):
    """Unit tests for the 'receiving_company' and 'delivery_address' fields of the PurchaseOrder API."""

    LIST_URL = reverse('api-po-list')

    @classmethod
    def setUpTestData(cls):
        """Create internal companies and addresses for testing."""
        super().setUpTestData()

        cls.supplier = Company.objects.get(pk=1)

        cls.alpha = Company.objects.create(name='Alpha Internal', is_internal=True)
        cls.beta = Company.objects.create(name='Beta Internal', is_internal=True)

        cls.alpha_address = Address.objects.create(company=cls.alpha, title='Alpha HQ')
        cls.beta_address = Address.objects.create(company=cls.beta, title='Beta HQ')
        cls.supplier_address = Address.objects.create(
            company=cls.supplier, title='Supplier HQ'
        )

    def setUp(self):
        """Ensure the default internal company setting is configured for each test."""
        super().setUp()

        self.assignRole('purchase_order.add')
        self.assignRole('purchase_order.change')

        # Unless otherwise specified, 'beta' is the default internal company
        set_global_setting('INVENTREE_DEFAULT_INTERNAL_COMPANY', self.beta.pk)

        self.reference_idx = 0

    def tearDown(self):
        """Reset the default internal company setting."""
        set_global_setting('INVENTREE_DEFAULT_INTERNAL_COMPANY', '')
        super().tearDown()

    def order_data(self, **kwargs) -> dict:
        """Construct data for creating a new PurchaseOrder via the API."""
        self.reference_idx += 1

        return {
            'reference': f'PO-9999{self.reference_idx:04d}',
            'supplier': self.supplier.pk,
            'description': 'A test purchase order',
            **kwargs,
        }

    def create_order(self, **kwargs) -> models.PurchaseOrder:
        """Create a new PurchaseOrder (with the specified receiving company and address)."""
        self.reference_idx += 1

        return models.PurchaseOrder.objects.create(
            reference=f'PO-8888{self.reference_idx:04d}',
            supplier=self.supplier,
            **kwargs,
        )

    def options_default(self):
        """Return the default value for 'receiving_company' from an OPTIONS request."""
        response = self.options(self.LIST_URL, expected_code=200)
        field = response.data['actions']['POST']['receiving_company']

        # Only internal companies can be selected
        self.assertEqual(field['filters'], {'is_internal': True})

        return field.get('default')

    def test_options_default(self):
        """The default internal company is presented as the default in an OPTIONS request."""
        self.assertEqual(self.options_default(), self.beta.pk)

        # Changing the setting changes the presented default
        set_global_setting('INVENTREE_DEFAULT_INTERNAL_COMPANY', self.alpha.pk)
        self.assertEqual(self.options_default(), self.alpha.pk)

    def test_options_default_single_company(self):
        """A single internal company is presented as the default, even without the setting."""
        set_global_setting('INVENTREE_DEFAULT_INTERNAL_COMPANY', '')

        # Multiple internal companies, and no setting - no default
        self.assertIsNone(self.options_default())

        # Only a single internal company - it is the default
        self.beta.is_internal = False
        self.beta.save()

        self.assertEqual(self.options_default(), self.alpha.pk)

        # No internal companies - no default
        self.alpha.is_internal = False
        self.alpha.save()

        self.assertIsNone(self.options_default())

    def test_create_default(self):
        """The default internal company is used when no receiving company is specified."""
        response = self.post(self.LIST_URL, self.order_data(), expected_code=201)
        self.assertEqual(response.data['receiving_company'], self.beta.pk)

        po = models.PurchaseOrder.objects.get(pk=response.data['pk'])
        self.assertEqual(po.receiving_company, self.beta)

        # Without a default internal company, the field is left blank
        set_global_setting('INVENTREE_DEFAULT_INTERNAL_COMPANY', '')

        response = self.post(self.LIST_URL, self.order_data(), expected_code=201)
        self.assertIsNone(response.data['receiving_company'])

    def test_create_explicit(self):
        """A specified receiving company takes priority over the default."""
        response = self.post(
            self.LIST_URL,
            self.order_data(receiving_company=self.alpha.pk),
            expected_code=201,
        )
        self.assertEqual(response.data['receiving_company'], self.alpha.pk)

        po = models.PurchaseOrder.objects.get(pk=response.data['pk'])
        self.assertEqual(po.receiving_company, self.alpha)

        # An explicit null value is also respected
        response = self.post(
            self.LIST_URL, self.order_data(receiving_company=None), expected_code=201
        )
        self.assertIsNone(response.data['receiving_company'])

    def test_create_non_internal(self):
        """A non-internal company cannot be specified as the receiving company."""
        self.assertFalse(self.supplier.is_internal)

        response = self.post(
            self.LIST_URL,
            self.order_data(receiving_company=self.supplier.pk),
            expected_code=400,
        )
        self.assertIn('receiving_company', response.data)

    def test_create_delivery_address(self):
        """Regression test: the delivery address must match the receiving company on creation."""
        # Matching address (with the default receiving company)
        response = self.post(
            self.LIST_URL,
            self.order_data(delivery_address=self.beta_address.pk),
            expected_code=201,
        )
        self.assertEqual(response.data['receiving_company'], self.beta.pk)
        self.assertEqual(response.data['delivery_address'], self.beta_address.pk)
        self.assertEqual(
            response.data['delivery_address_detail']['pk'], self.beta_address.pk
        )

        # Matching address (with an explicit receiving company)
        response = self.post(
            self.LIST_URL,
            self.order_data(
                receiving_company=self.alpha.pk, delivery_address=self.alpha_address.pk
            ),
            expected_code=201,
        )
        self.assertEqual(response.data['delivery_address'], self.alpha_address.pk)

        # Address belongs to a different internal company
        n = models.PurchaseOrder.objects.count()

        for company, address in [
            (self.alpha, self.beta_address),
            (self.beta, self.alpha_address),
            (self.beta, self.supplier_address),
        ]:
            response = self.post(
                self.LIST_URL,
                self.order_data(
                    receiving_company=company.pk, delivery_address=address.pk
                ),
                expected_code=400,
            )
            self.assertIn(
                'Delivery address does not match selected receiving company',
                str(response.data['delivery_address']),
            )

        # Address specified without a receiving company
        response = self.post(
            self.LIST_URL,
            self.order_data(
                receiving_company=None, delivery_address=self.beta_address.pk
            ),
            expected_code=400,
        )
        self.assertIn(
            'Receiving company must be specified when a delivery address is provided',
            str(response.data['receiving_company']),
        )

        # No orders were created by the invalid requests
        self.assertEqual(models.PurchaseOrder.objects.count(), n)

    def test_update_delivery_address(self):
        """Regression test: the delivery address must match the receiving company on update."""
        po = self.create_order(receiving_company=self.alpha)
        url = reverse('api-po-detail', kwargs={'pk': po.pk})

        # Address belongs to a different company
        for address in [self.beta_address, self.supplier_address]:
            response = self.patch(
                url, {'delivery_address': address.pk}, expected_code=400
            )
            self.assertIn(
                'Delivery address does not match selected receiving company',
                str(response.data['delivery_address']),
            )

        # Matching address
        response = self.patch(
            url, {'delivery_address': self.alpha_address.pk}, expected_code=200
        )
        self.assertEqual(response.data['delivery_address'], self.alpha_address.pk)

        # Changing the receiving company without changing the address is rejected
        response = self.patch(
            url, {'receiving_company': self.beta.pk}, expected_code=400
        )
        self.assertIn(
            'Delivery address does not match selected receiving company',
            str(response.data['delivery_address']),
        )

        # Clearing the receiving company while an address is set is rejected
        response = self.patch(url, {'receiving_company': None}, expected_code=400)
        self.assertIn(
            'Receiving company must be specified when a delivery address is provided',
            str(response.data['receiving_company']),
        )

        # The order is unchanged by the rejected requests
        po.refresh_from_db()
        self.assertEqual(po.receiving_company, self.alpha)
        self.assertEqual(po.delivery_address, self.alpha_address)

        # Changing both the company and the address together is accepted
        response = self.patch(
            url,
            {
                'receiving_company': self.beta.pk,
                'delivery_address': self.beta_address.pk,
            },
            expected_code=200,
        )
        self.assertEqual(response.data['receiving_company'], self.beta.pk)
        self.assertEqual(response.data['delivery_address'], self.beta_address.pk)

        # Clearing both the company and the address together is accepted
        response = self.patch(
            url,
            {'receiving_company': None, 'delivery_address': None},
            expected_code=200,
        )
        self.assertIsNone(response.data['receiving_company'])
        self.assertIsNone(response.data['delivery_address'])


class PurchaseOrderLineItemTest(OrderTest):
    """Unit tests for PurchaseOrderLineItems."""

    LIST_URL = reverse('api-po-line-list')

    def test_po_line_list(self):
        """Test the PurchaseOrderLine list API endpoint."""
        # List *ALL* PurchaseOrderLine items
        self.filter({}, 5)

        # Filter by pending status
        self.filter({'pending': 1}, 5)
        self.filter({'pending': 0}, 0)

        # Filter by received status
        self.filter({'received': 1}, 0)
        self.filter({'received': 0}, 5)

        # Filter by has_pricing status
        self.filter({'has_pricing': 1}, 0)
        self.filter({'has_pricing': 0}, 5)

    def test_po_line_bulk_delete(self):
        """Test that we can bulk delete multiple PurchaseOrderLineItems via the API."""
        n = models.PurchaseOrderLineItem.objects.count()

        url = reverse('api-po-line-list')

        # Deletion should fail without the correct role
        self.delete(url, {'items': [1, 3]}, expected_code=403)

        self.assignRole('purchase_order.delete')

        # Try to delete a set of line items via their IDs
        self.delete(url, {'items': [1, 3]}, expected_code=200)

        # We should have 2 less PurchaseOrderLineItems after deleting them
        self.assertEqual(models.PurchaseOrderLineItem.objects.count(), n - 2)

    def test_po_line_delete_received(self):
        """Line items against which stock has been received cannot be deleted."""
        self.assignRole('purchase_order.delete')

        n = models.PurchaseOrderLineItem.objects.count()

        # Line item 2 is partially received (fixture data)
        self.assertGreater(models.PurchaseOrderLineItem.objects.get(pk=2).received, 0)

        # Single delete
        response = self.delete(
            reverse('api-po-line-detail', kwargs={'pk': 2}), expected_code=400
        )
        self.assertIn(
            'Cannot delete line items which have received stock', str(response.data)
        )

        # Bulk delete - received line item is mixed in with unreceived line items
        url = reverse('api-po-line-list')
        self.delete(url, {'items': [1, 2, 3]}, expected_code=400)

        # Bulk delete by filter
        self.delete(url, {'filters': {'order': 1}}, expected_code=400)

        # Nothing has been deleted
        self.assertEqual(models.PurchaseOrderLineItem.objects.count(), n)

        # Line items without received stock can still be deleted
        self.delete(url, {'items': [1, 3]}, expected_code=200)
        self.delete(reverse('api-po-line-detail', kwargs={'pk': 23}), expected_code=204)

        self.assertEqual(models.PurchaseOrderLineItem.objects.count(), n - 3)
        self.assertTrue(models.PurchaseOrderLineItem.objects.filter(pk=2).exists())

    def test_po_extra_line_bulk_delete(self):
        """Test that we can bulk delete multiple PurchaseOrderExtraLine items via the API."""
        po = models.PurchaseOrder.objects.get(pk=1)

        models.PurchaseOrderExtraLine.objects.bulk_create([
            models.PurchaseOrderExtraLine(
                order=po, quantity=idx + 1, reference=f'Extra line {idx}'
            )
            for idx in range(3)
        ])

        n = models.PurchaseOrderExtraLine.objects.count()
        items = list(
            models.PurchaseOrderExtraLine.objects.values_list('pk', flat=True)[:2]
        )

        url = reverse('api-po-extra-line-list')

        # Deletion should fail without the correct role
        self.delete(url, {'items': items}, expected_code=403)

        self.assignRole('purchase_order.delete')

        self.delete(url, {'items': items}, expected_code=200)

        self.assertEqual(models.PurchaseOrderExtraLine.objects.count(), n - 2)

    def test_po_line_merge_pricing(self):
        """Test that we can create a new PurchaseOrderLineItem via the API."""
        self.assignRole('purchase_order.add')
        self.generate_exchange_rates()

        su = Company.objects.get(pk=1)
        sp = SupplierPart.objects.get(pk=1)
        po = models.PurchaseOrder.objects.create(supplier=su, reference='PO-1234567890')
        SupplierPriceBreak.objects.create(part=sp, quantity=1, price=Money(1, 'USD'))
        SupplierPriceBreak.objects.create(part=sp, quantity=10, price=Money(0.5, 'USD'))

        li1 = self.post(
            reverse('api-po-line-list'),
            {
                'order': po.pk,
                'part': sp.pk,
                'quantity': 1,
                'auto_pricing': True,
                'merge_items': False,
            },
            expected_code=201,
        ).json()
        self.assertEqual(float(li1['purchase_price']), 1)

        li2 = self.post(
            reverse('api-po-line-list'),
            {
                'order': po.pk,
                'part': sp.pk,
                'quantity': 10,
                'auto_pricing': True,
                'merge_items': False,
            },
            expected_code=201,
        ).json()
        self.assertEqual(float(li2['purchase_price']), 0.5)

        # test that items where not merged
        self.assertNotEqual(li1['pk'], li2['pk'])

        li3 = self.post(
            reverse('api-po-line-list'),
            {
                'order': po.pk,
                'part': sp.pk,
                'quantity': 9,
                'auto_pricing': True,
                'merge_items': True,
            },
            expected_code=201,
        ).json()

        # test that items where merged
        self.assertEqual(li1['pk'], li3['pk'])

        # test that price was recalculated
        self.assertEqual(float(li3['purchase_price']), 0.5)

        # test that pricing will be not recalculated if auto_pricing is False
        li4 = self.post(
            reverse('api-po-line-list'),
            {
                'order': po.pk,
                'part': sp.pk,
                'quantity': 1,
                'auto_pricing': False,
                'purchase_price': 0.5,
                'merge_items': False,
            },
            expected_code=201,
        ).json()
        self.assertEqual(float(li4['purchase_price']), 0.5)

        # test that pricing is correctly recalculated if auto_pricing is True for update
        li5 = self.patch(
            reverse('api-po-line-detail', kwargs={'pk': li4['pk']}),
            {**li4, 'quantity': 5, 'auto_pricing': False},
            expected_code=200,
        ).json()
        self.assertEqual(float(li5['purchase_price']), 0.5)

        li5 = self.patch(
            reverse('api-po-line-detail', kwargs={'pk': li4['pk']}),
            {**li4, 'quantity': 5, 'auto_pricing': True},
            expected_code=200,
        ).json()
        self.assertEqual(float(li5['purchase_price']), 1)

    def test_po_line_merge_default_setting(self):
        """Test that merge_items defaults to the global setting value."""
        self.assignRole('purchase_order.add')

        su = Company.objects.get(pk=1)
        sp = SupplierPart.objects.get(pk=1)
        po = models.PurchaseOrder.objects.create(
            supplier=su, reference='PO-MERGE-DEFAULT'
        )

        set_global_setting('PURCHASEORDER_MERGE_LINE_ITEMS', False)

        li1 = self.post(
            reverse('api-po-line-list'),
            {'order': po.pk, 'part': sp.pk, 'quantity': 1},
            expected_code=201,
        ).json()

        li2 = self.post(
            reverse('api-po-line-list'),
            {'order': po.pk, 'part': sp.pk, 'quantity': 2},
            expected_code=201,
        ).json()

        self.assertNotEqual(li1['pk'], li2['pk'])

        set_global_setting('PURCHASEORDER_MERGE_LINE_ITEMS', True)

        li3 = self.post(
            reverse('api-po-line-list'),
            {'order': po.pk, 'part': sp.pk, 'quantity': 3},
            expected_code=201,
        ).json()

        self.assertEqual(li1['pk'], li3['pk'])

    def test_output_options(self):
        """Test PurchaseOrderLineItem output option endpoint."""
        self.run_output_test(
            reverse('api-po-line-detail', kwargs={'pk': 1}),
            ['part_detail', 'order_detail'],
        )


class PurchaseOrderDownloadTest(OrderTest):
    """Unit tests for downloading PurchaseOrder data via the API endpoint."""

    required_cols = [
        'ID',
        'Line Items',
        'Description',
        'Issue Date',
        'Order Currency',
        'Reference',
        'Order Status',
        'Supplier Reference',
    ]

    excluded_cols = ['metadata']

    def test_download_wrong_format(self):
        """Incorrect format should default raise an error."""
        url = reverse('api-po-list')

        response = self.export_data(url, export_format='xyz', expected_code=400)
        self.assertIn('is not a valid choice', str(response['export_format']))

    def test_download_csv(self):
        """Download PurchaseOrder data as .csv."""
        with self.export_data(
            reverse('api-po-list'),
            expected_code=200,
            expected_fn=r'InvenTree_PurchaseOrder_.+\.csv',
        ) as file:
            data = self.process_csv(
                file,
                required_cols=self.required_cols,
                excluded_cols=self.excluded_cols,
                required_rows=models.PurchaseOrder.objects.count(),
            )

            for row in data:
                order = models.PurchaseOrder.objects.get(pk=row['ID'])

                self.assertEqual(order.description, row['Description'])
                self.assertEqual(order.reference, row['Reference'])

    def test_download_line_items(self):
        """Test that the PurchaseOrderLineItems can be downloaded to a file."""
        with self.export_data(
            reverse('api-po-line-list'),
            export_format='xlsx',
            expected_code=200,
            expected_fn=r'InvenTree_PurchaseOrderLineItem.+\.xlsx',
            decode=False,
        ) as file:
            self.assertIsInstance(file, io.BytesIO)


class PurchaseOrderReceiveTest(OrderTest):
    """Unit tests for receiving items against a PurchaseOrder."""

    def setUp(self):
        """Init routines for this unit test class."""
        super().setUp()

        self.assignRole('purchase_order.add')

        self.url = reverse('api-po-receive', kwargs={'pk': 1})

        # Number of stock items which exist at the start of each test
        self.n = StockItem.objects.count()

        # Mark the order as "placed" so we can receive line items
        order = models.PurchaseOrder.objects.get(pk=1)
        order.status = PurchaseOrderStatus.PLACED.value
        order.save()

    def test_empty(self):
        """Test without any POST data."""
        data = self.post(self.url, {}, expected_code=400).data

        self.assertIn('This field is required', str(data['items']))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

    def test_no_items(self):
        """Test with an empty list of items."""
        data = self.post(
            self.url, {'items': [], 'location': None}, expected_code=400
        ).data

        self.assertIn('Line items must be provided', str(data))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

    def test_invalid_items(self):
        """Test than errors are returned as expected for invalid data."""
        data = self.post(
            self.url,
            {'items': [{'line_item': 12345, 'location': 12345}]},
            expected_code=400,
        ).data

        items = data['items'][0]

        self.assertIn('Invalid pk "12345"', str(items['line_item']))
        self.assertIn('object does not exist', str(items['location']))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

    def test_invalid_status(self):
        """Test with an invalid StockStatus value."""
        data = self.post(
            self.url,
            {
                'items': [
                    {'line_item': 22, 'location': 1, 'status': 99999, 'quantity': 5}
                ]
            },
            expected_code=400,
        ).data

        self.assertIn('"99999" is not a valid choice.', str(data))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

    def test_mismatched_items(self):
        """Test for supplier parts which *do* exist but do not match the order supplier."""
        data = self.post(
            self.url,
            {
                'items': [{'line_item': 22, 'quantity': 123, 'location': 1}],
                'location': None,
            },
            expected_code=400,
        ).data

        self.assertIn('Line item does not match purchase order', str(data))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

    def test_null_barcode(self):
        """Test than a "null" barcode field can be provided."""
        # Set stock item barcode
        item = StockItem.objects.get(pk=1)
        item.save()

        # Test with "null" value
        self.post(
            self.url,
            {
                'items': [{'line_item': 1, 'quantity': 50, 'barcode': None}],
                'location': 1,
            },
            expected_code=201,
        )

    def test_invalid_barcodes(self):
        """Tests for checking in items with invalid barcodes.

        - Cannot check in "duplicate" barcodes
        - Barcodes cannot match 'barcode_hash' field for existing StockItem
        """
        # Set stock item barcode
        item = StockItem.objects.get(pk=1)
        item.assign_barcode(barcode_data='MY-BARCODE-HASH')

        response = self.post(
            self.url,
            {
                'items': [
                    {'line_item': 1, 'quantity': 50, 'barcode': 'MY-BARCODE-HASH'}
                ],
                'location': 1,
            },
            expected_code=400,
        )

        self.assertIn('Barcode is already in use', str(response.data))

        response = self.post(
            self.url,
            {
                'items': [
                    {'line_item': 1, 'quantity': 5, 'barcode': 'MY-BARCODE-HASH-1'},
                    {'line_item': 1, 'quantity': 5, 'barcode': 'MY-BARCODE-HASH-1'},
                ],
                'location': 1,
            },
            expected_code=400,
        )

        self.assertIn('barcode values must be unique', str(response.data))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

    def test_valid(self):
        """Test receipt of valid data."""
        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        self.assertEqual(StockItem.objects.filter(supplier_part=line_1.part).count(), 0)
        self.assertEqual(StockItem.objects.filter(supplier_part=line_2.part).count(), 0)

        self.assertEqual(line_1.received, 0)
        self.assertEqual(line_2.received, 50)

        one_week_from_today = date.today() + timedelta(days=7)

        valid_data = {
            'items': [
                {
                    'line_item': 1,
                    'quantity': 50,
                    'expiry_date': one_week_from_today.strftime(r'%Y-%m-%d'),
                    'barcode': 'MY-UNIQUE-BARCODE-123',
                },
                {
                    'line_item': 2,
                    'quantity': 200,
                    'expiry_date': one_week_from_today.strftime(r'%Y-%m-%d'),
                    'location': 2,  # Explicit location
                    'barcode': 'MY-UNIQUE-BARCODE-456',
                },
            ],
            'location': 1,  # Default location
        }

        # Before posting "valid" data, we will mark the purchase order as "pending"
        # In this case we do expect an error!
        order = models.PurchaseOrder.objects.get(pk=1)
        order.status = PurchaseOrderStatus.PENDING.value
        order.save()

        response = self.post(self.url, valid_data, expected_code=400)

        self.assertIn('can only be received against', str(response.data))

        # Now, set the PurchaseOrder back to "PLACED" so the items can be received
        order.status = PurchaseOrderStatus.PLACED.value
        order.save()

        # Receive two separate line items against this order
        self.post(self.url, valid_data, expected_code=201)

        # There should be two newly created stock items
        self.assertEqual(self.n + 2, StockItem.objects.count())

        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        self.assertEqual(line_1.received, 50)
        self.assertEqual(line_2.received, 250)

        stock_1 = StockItem.objects.filter(supplier_part=line_1.part)
        assert stock_1 is not None
        stock_2 = StockItem.objects.filter(supplier_part=line_2.part)
        assert stock_2 is not None

        # 1 new stock item created for each supplier part
        self.assertEqual(stock_1.count(), 1)
        self.assertEqual(stock_2.count(), 1)

        # Check received locations
        received_1 = stock_1.last()
        received_2 = stock_2.last()
        assert received_1 is not None
        assert received_2 is not None
        self.assertEqual(received_1.location.pk, 1)
        self.assertEqual(received_2.location.pk, 2)

        # Expiry dates should be set
        self.assertEqual(received_1.expiry_date, one_week_from_today)
        self.assertEqual(received_2.expiry_date, one_week_from_today)

        # creation_date must be populated on both received items
        self.assertIsNotNone(received_1.creation_date)
        self.assertIsNotNone(received_2.creation_date)

        # Barcodes should have been assigned to the stock items
        self.assertTrue(
            StockItem.objects.filter(barcode_data='MY-UNIQUE-BARCODE-123').exists()
        )
        self.assertTrue(
            StockItem.objects.filter(barcode_data='MY-UNIQUE-BARCODE-456').exists()
        )

    def test_batch_code(self):
        """Test that we can supply a 'batch code' when receiving items."""
        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        self.assertEqual(StockItem.objects.filter(supplier_part=line_1.part).count(), 0)
        self.assertEqual(StockItem.objects.filter(supplier_part=line_2.part).count(), 0)

        data = {
            'items': [
                {'line_item': 1, 'quantity': 10, 'batch_code': 'B-abc-123'},
                {'line_item': 2, 'quantity': 10, 'batch_code': 'B-xyz-789'},
            ],
            'location': 1,
        }

        n = StockItem.objects.count()

        self.post(self.url, data, expected_code=201)

        # Check that two new stock items have been created!
        self.assertEqual(n + 2, StockItem.objects.count())

        item_1 = StockItem.objects.filter(supplier_part=line_1.part).first()
        assert item_1 is not None
        item_2 = StockItem.objects.filter(supplier_part=line_2.part).first()
        assert item_2 is not None

        self.assertEqual(item_1.batch, 'B-abc-123')
        self.assertEqual(item_2.batch, 'B-xyz-789')

    def test_field_max_length(self):
        """Test that overly long values are rejected with a validation error."""

        def stock_field(name):
            return StockItem._meta.get_field(name).max_length

        limits = {
            'batch_code': stock_field('batch'),
            'packaging': stock_field('packaging'),
            'barcode': stock_field('barcode_data'),
            'note': StockItem.TRACKING_NOTES_MAX_LENGTH,
        }

        line_data = {'line_item': 1, 'quantity': 10}

        for field, max_length in limits.items():
            line_data[field] = 'x' * (max_length + 1)

        data = {
            'items': [line_data],
            'location': 1,
            'batch_code': 'x' * (limits['batch_code'] + 1),
        }

        n = StockItem.objects.count()

        response = self.post(self.url, data, expected_code=400)

        expected = 'Ensure this field has no more than {} characters'

        self.assertIn(
            expected.format(limits['batch_code']), str(response.data['batch_code'])
        )

        for field, max_length in limits.items():
            self.assertIn(
                expected.format(max_length), str(response.data['items'][0][field])
            )

        # No stock items should have been created
        self.assertEqual(n, StockItem.objects.count())

    def test_top_level_batch_code(self):
        """Test the top-level 'batch_code' field.

        - Applied to any line item which does not specify its own batch code
        - A line item's own 'batch_code' value takes precedence
        """
        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        data = {
            'items': [
                {'line_item': 1, 'quantity': 10},
                {'line_item': 2, 'quantity': 10, 'batch_code': 'B-xyz-789'},
            ],
            'location': 1,
            'batch_code': 'B-top-level',
        }

        n = StockItem.objects.count()

        self.post(self.url, data, expected_code=201)

        self.assertEqual(n + 2, StockItem.objects.count())

        item_1 = StockItem.objects.filter(supplier_part=line_1.part).first()
        assert item_1 is not None
        item_2 = StockItem.objects.filter(supplier_part=line_2.part).first()
        assert item_2 is not None

        # Line item 1 did not specify its own batch code - falls back to top-level value
        self.assertEqual(item_1.batch, 'B-top-level')

        # Line item 2 specified its own batch code - takes precedence
        self.assertEqual(item_2.batch, 'B-xyz-789')

    def test_project_code(self):
        """Test project_code propagation and overrides when receiving PO line items."""
        from common.models import ProjectCode

        pc_po = ProjectCode.objects.create(
            code='PO-RCV-ORDER', description='PO project code'
        )
        pc_line = ProjectCode.objects.create(
            code='PO-RCV-LINE', description='Line item project code'
        )
        pc_override = ProjectCode.objects.create(
            code='PO-RCV-OVR', description='Override project code'
        )

        po = models.PurchaseOrder.objects.get(pk=1)
        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        # Case 1: Neither PO nor line has a project code -> received stock has None
        po.project_code = None
        po.save()
        line_1.project_code = None
        line_1.save()

        response = self.post(
            self.url,
            {'items': [{'line_item': line_1.pk, 'quantity': 2}], 'location': 1},
            expected_code=201,
        )
        self.assertIsNone(response.data[0]['project_code'])

        # Case 2: PO has pc_po, line_1 has None, line_2 has pc_line ->
        # line_1 inherits pc_po, line_2 gets pc_line
        po.project_code = pc_po
        po.save()
        line_2.project_code = pc_line
        line_2.save()

        response = self.post(
            self.url,
            {
                'items': [
                    {'line_item': line_1.pk, 'quantity': 2},
                    {'line_item': line_2.pk, 'quantity': 2},
                ],
                'location': 1,
            },
            expected_code=201,
        )
        by_supplier_part = {item['supplier_part']: item for item in response.data}
        self.assertEqual(by_supplier_part[line_1.part.pk]['project_code'], pc_po.pk)
        self.assertEqual(by_supplier_part[line_2.part.pk]['project_code'], pc_line.pk)

        # Case 3: Top-level project_code override applies to lines without explicit override,
        # while a line-level project_code in the payload takes precedence
        response = self.post(
            self.url,
            {
                'items': [
                    {'line_item': line_1.pk, 'quantity': 2},
                    {'line_item': line_2.pk, 'quantity': 2, 'project_code': pc_line.pk},
                ],
                'location': 1,
                'project_code': pc_override.pk,
            },
            expected_code=201,
        )
        by_supplier_part = {item['supplier_part']: item for item in response.data}
        self.assertEqual(
            by_supplier_part[line_1.part.pk]['project_code'], pc_override.pk
        )
        self.assertEqual(by_supplier_part[line_2.part.pk]['project_code'], pc_line.pk)

        # Case 4: Explicitly clearing top-level project_code to None leaves stock without project_code
        response = self.post(
            self.url,
            {
                'items': [{'line_item': line_1.pk, 'quantity': 2}],
                'location': 1,
                'project_code': None,
            },
            expected_code=201,
        )
        self.assertIsNone(response.data[0]['project_code'])

        # Case 5: Explicitly clearing line-level project_code to None without top-level project_code
        # leaves received stock without a project code (does not fall back to line or order)
        response = self.post(
            self.url,
            {
                'items': [
                    {'line_item': line_2.pk, 'quantity': 2, 'project_code': None}
                ],
                'location': 1,
            },
            expected_code=201,
        )
        self.assertIsNone(response.data[0]['project_code'])

        # Case 5: Serialized items inherit project_code properly
        base_part = line_1.part.part
        base_part.trackable = True
        base_part.save()

        response = self.post(
            self.url,
            {
                'items': [
                    {
                        'line_item': line_1.pk,
                        'quantity': 2,
                        'serial_numbers': 'PO-PC-SN-1,PO-PC-SN-2',
                    }
                ],
                'location': 1,
            },
            expected_code=201,
        )
        self.assertEqual(len(response.data), 2)
        for item in response.data:
            self.assertEqual(item['project_code'], pc_po.pk)

    def test_serial_numbers(self):
        """Test that we can supply a 'serial number' when receiving items."""
        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        self.assertEqual(StockItem.objects.filter(supplier_part=line_1.part).count(), 0)
        self.assertEqual(StockItem.objects.filter(supplier_part=line_2.part).count(), 0)

        data = {
            'items': [
                {
                    'line_item': 1,
                    'quantity': 10,
                    'batch_code': 'B-abc-123',
                    'serial_numbers': '100+',
                },
                {'line_item': 2, 'quantity': 10, 'batch_code': 'B-xyz-789'},
            ],
            'location': 1,
        }

        n = StockItem.objects.count()

        self.post(self.url, data, expected_code=201, max_query_count=275)

        # Check that the expected number of stock items has been created
        self.assertEqual(n + 11, StockItem.objects.count())

        # 10 serialized stock items created for the first line item
        self.assertEqual(
            StockItem.objects.filter(supplier_part=line_1.part).count(), 10
        )

        # Check that the correct serial numbers have been allocated
        for i in range(100, 110):
            item = StockItem.objects.get(serial_int=i)
            self.assertEqual(item.serial, str(i))
            self.assertEqual(item.quantity, 1)
            self.assertEqual(item.batch, 'B-abc-123')
            self.assertIsNotNone(item.creation_date)

        # A single stock item (quantity 10) created for the second line item
        items = StockItem.objects.filter(supplier_part=line_2.part)
        self.assertEqual(items.count(), 1)

        item = items.first()
        assert item is not None

        self.assertEqual(item.quantity, 10)
        self.assertEqual(item.batch, 'B-xyz-789')

    def test_require_serial(self):
        """Test receipt of a part which requires serial numbers."""
        line = models.PurchaseOrderLineItem.objects.get(pk=1)
        po = line.order
        base_part = line.part.part

        def enable(**kwargs):
            """Update the options for the part being received."""
            Part.objects.filter(pk=base_part.pk).update(**kwargs)

        def receive(expected_code, **kwargs):
            """Receive two line items, for different parts."""
            return self.post(
                self.url,
                {
                    'items': [
                        {'line_item': 1, 'quantity': 3, **kwargs},
                        {'line_item': 23, 'quantity': 5},
                    ],
                    'location': 1,
                },
                expected_code=expected_code,
            )

        # Option is ignored for a part which is not trackable
        enable(trackable=False, require_serial=True)
        receive(201)
        self.assertEqual(self.n + 2, StockItem.objects.count())

        # Option is not enabled
        enable(trackable=True, require_serial=False)
        receive(201)
        self.assertEqual(self.n + 4, StockItem.objects.count())

        # Option is enabled - the error is reported against the matching line
        enable(trackable=True, require_serial=True)

        for serial_numbers in ['', '   ']:
            response = receive(400, serial_numbers=serial_numbers)
            errors = response.data['items']
            self.assertEqual(list(errors), [0])
            self.assertIn(
                'Serial number is required for this part',
                str(errors[0]['serial_numbers']),
            )

        # The option is also enforced if the API is not used (e.g. barcode scan)
        po.refresh_from_db()
        line.refresh_from_db()
        received = line.received

        with self.assertRaises(ValidationError) as cm:
            po.receive_line_item(
                line, StockLocation.objects.get(pk=1), 3, self.user, barcode='abc'
            )

        self.assertIn('Serial number is required for this part', cm.exception.messages)

        # Nothing has been received
        line.refresh_from_db()
        self.assertEqual(line.received, received)
        self.assertEqual(self.n + 4, StockItem.objects.count())

        # Serial numbers provided
        receive(201, serial_numbers='100-102')
        self.assertEqual(self.n + 8, StockItem.objects.count())

        # Virtual parts are not received into stock, so do not require serial numbers
        enable(virtual=True)
        receive(201)
        self.assertEqual(self.n + 9, StockItem.objects.count())

    def test_duplicate_serial_numbers_across_items(self):
        """Duplicate serial numbers across line items in a single request are rejected.

        Regression test: each line's serials used to be validated against the
        database only, so two lines could claim the same serial number and create
        duplicate serialized stock items.
        """
        data = {
            'items': [
                {'line_item': 1, 'quantity': 3, 'serial_numbers': '100-102'},
                {'line_item': 1, 'quantity': 3, 'serial_numbers': '102-104'},
            ],
            'location': 1,
        }

        # Serial 102 is claimed by both entries - request must be rejected
        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Supplied serial numbers must be unique', str(response.data))

        # No new stock items have been created
        self.assertEqual(self.n, StockItem.objects.count())

        # Non-overlapping serial numbers are accepted
        data['items'][1]['serial_numbers'] = '103-105'

        self.post(self.url, data, expected_code=201, max_query_count=250)

        self.assertEqual(self.n + 6, StockItem.objects.count())

        for serial in range(100, 106):
            self.assertEqual(
                StockItem.objects.filter(serial=str(serial)).count(),
                1,
                f'Expected exactly one stock item with serial {serial}',
            )

    def test_receive_large_quantity(self):
        """Test receipt of a large number of items."""
        from stock.status_codes import StockStatus

        sp = SupplierPart.objects.first()
        assert sp is not None

        # Create a new order
        po = models.PurchaseOrder.objects.create(
            reference='PO-9999', supplier=sp.supplier
        )

        N_LINES = 250

        # Create some line items
        models.PurchaseOrderLineItem.objects.bulk_create([
            models.PurchaseOrderLineItem(order=po, part=sp, quantity=1000 + i)
            for i in range(N_LINES)
        ])

        # Place the order
        po.place_order()

        url = reverse('api-po-receive', kwargs={'pk': po.pk})

        lines = po.lines.all()
        location = StockLocation.objects.filter(structural=False).first()

        N_ITEMS = StockItem.objects.count()

        # Receive all items in a single request
        # Includes a fixed overhead (independent of N_LINES) for recording audit entries
        response = self.post(
            url,
            {
                'items': [
                    {
                        'line_item': line.pk,
                        'quantity': line.quantity,
                        'status': StockStatus.QUARANTINED.value,
                    }
                    for line in lines
                ],
                'location': location.pk,
            },
            max_query_count=124 + 3 * N_LINES,
        ).data

        # Check for expected response
        self.assertEqual(len(response), N_LINES)

        # Check that the expected number of stock items has been created
        self.assertEqual(N_ITEMS + N_LINES, StockItem.objects.count())

        for item in response:
            self.assertEqual(item['purchase_order'], po.pk)
            self.assertEqual(item['status'], StockStatus.QUARANTINED)

            stock_item = StockItem.objects.get(pk=item['pk'])
            # Check that the item has a single stock history entry (its creation)
            self.assertEqual(stock_history(stock_item).count(), 1)
            entry = stock_history(stock_item).first()
            self.assertEqual(
                Decimal(entry.changes_dict['quantity'][1]), stock_item.quantity
            )
            self.assertEqual(entry.actor, self.user)
            self.assertEqual(
                entry.event_type, StockHistoryCode.RECEIVED_AGAINST_PURCHASE_ORDER
            )

        # Check that the order has been completed
        po.refresh_from_db()
        self.assertEqual(po.status, PurchaseOrderStatus.COMPLETE)

        for line in lines:
            line.refresh_from_db()
            self.assertEqual(line.received, line.quantity)

    def test_receive_note_recorded_on_tracking_entry(self):
        """Test that a per-item 'note' is recorded on the tracking entry, not the StockItem.

        StockItem no longer has its own 'notes' field - the note supplied when
        receiving an item is expected to land on that item's
        RECEIVED_AGAINST_PURCHASE_ORDER tracking entry instead.
        """
        response = self.post(
            self.url,
            {
                'items': [
                    {
                        'line_item': 1,
                        'quantity': 50,
                        'note': 'Damaged box, 2 units short',
                    }
                ],
                'location': 1,
            },
            expected_code=201,
        ).data

        stock_item = StockItem.objects.get(pk=response[0]['pk'])

        self.assertEqual(stock_history(stock_item).count(), 1)
        entry = stock_history(stock_item).first()
        self.assertEqual(
            entry.event_type, StockHistoryCode.RECEIVED_AGAINST_PURCHASE_ORDER
        )
        self.assertEqual(entry.notes, 'Damaged box, 2 units short')

    def test_receive_note_recorded_on_tracking_entry_serialized(self):
        """Test that a per-item 'note' reaches the tracking entry for serialized items too.

        Serialized items are created via a different code path to non-serialized
        ones (StockItem._create_serial_numbers(), rather than a bulk_create()), so
        this is tested separately.
        """
        self.post(
            self.url,
            {
                'items': [
                    {
                        'line_item': 1,
                        'quantity': 3,
                        'serial_numbers': '200+',
                        'note': 'Received via serialized batch',
                    }
                ],
                'location': 1,
            },
            expected_code=201,
        )

        for i in range(200, 203):
            item = StockItem.objects.get(serial_int=i)
            self.assertEqual(stock_history(item).count(), 1)
            entry = stock_history(item).first()
            self.assertEqual(
                entry.event_type, StockHistoryCode.RECEIVED_AGAINST_PURCHASE_ORDER
            )
            self.assertEqual(entry.notes, 'Received via serialized batch')

    def test_receive_serialized_status(self):
        """Test that the selected status (including custom status values) is applied to received serialized items.

        Regression test: the status was previously only applied to the (already created)
        serialized items in memory, and was never saved to the database.
        """
        self.post(
            self.url,
            {
                'items': [
                    {
                        'line_item': 1,
                        'quantity': 3,
                        'serial_numbers': '300+',
                        'status': StockStatus.DAMAGED.value,
                    }
                ],
                'location': 1,
            },
            expected_code=201,
        )

        for i in range(300, 303):
            item = StockItem.objects.get(serial_int=i)
            self.assertEqual(item.status, StockStatus.DAMAGED.value)

            # The status is recorded against the creation of the item
            [entry] = stock_history(item)
            self.assertEqual(
                entry.changes_dict['status'], [None, StockStatus.DAMAGED.value]
            )

        # A custom status value is also applied (and recorded)
        custom_status = InvenTreeCustomUserStateModel.objects.create(
            key=1055,
            name='Damaged (cosmetic)',
            label='Damaged (cosmetic)',
            color='warning',
            logical_key=StockStatus.DAMAGED.value,
            model=ContentType.objects.get_for_model(StockItem),
            reference_status='StockStatus',
        )

        self.post(
            self.url,
            {
                'items': [
                    {
                        'line_item': 1,
                        'quantity': 3,
                        'serial_numbers': '400+',
                        'status': custom_status.key,
                    }
                ],
                'location': 1,
            },
            expected_code=201,
        )

        for i in range(400, 403):
            item = StockItem.objects.get(serial_int=i)
            self.assertEqual(item.status, StockStatus.DAMAGED.value)
            self.assertEqual(item.status_custom_key, custom_status.key)
            self.assertEqual(item.get_custom_status(), custom_status.key)

            [entry] = stock_history(item)
            self.assertEqual(
                entry.changes_dict['status'], [None, StockStatus.DAMAGED.value]
            )
            self.assertEqual(
                entry.changes_dict['status_custom_key'], [None, custom_status.key]
            )

    def test_bulk_receive_query_benchmark(self):
        """Benchmark: measure the number of DB queries required to receive 100 line items at once."""
        InvenTreeSetting.set_setting('ENABLE_PLUGINS_EVENTS', True, change_user=None)

        sp = SupplierPart.objects.first()
        assert sp is not None

        po = models.PurchaseOrder.objects.create(
            reference='PO-BENCHMARK-100', supplier=sp.supplier
        )

        N_LINES = 100

        models.PurchaseOrderLineItem.objects.bulk_create([
            models.PurchaseOrderLineItem(order=po, part=sp, quantity=10)
            for _ in range(N_LINES)
        ])

        po.place_order()

        url = reverse('api-po-receive', kwargs={'pk': po.pk})

        lines = po.lines.all()
        location = StockLocation.objects.filter(structural=False).first()

        data = {
            'items': [
                {'line_item': line.pk, 'quantity': line.quantity} for line in lines
            ],
            'location': location.pk,
        }

        # Includes a fixed overhead (independent of N_LINES) for recording audit entries
        with self.settings(
            PLUGIN_TESTING_EVENTS=True, PLUGIN_TESTING_EVENTS_ASYNC=True
        ):
            response = self.post(
                url, data, max_query_count=420, benchmark=True, format='json'
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data), N_LINES)

    def test_packaging(self):
        """Test that we can supply a 'packaging' value when receiving items."""
        line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        line_2 = models.PurchaseOrderLineItem.objects.get(pk=2)

        line_1.part.packaging = 'Reel'
        line_1.part.save()

        line_2.part.packaging = 'Tube'
        line_2.part.save()

        # Receive items without packaging data
        data = {
            'items': [
                {'line_item': line_1.pk, 'quantity': 1},
                {'line_item': line_2.pk, 'quantity': 1},
            ],
            'location': 1,
        }

        n = StockItem.objects.count()

        self.post(self.url, data, expected_code=201)

        item_1 = StockItem.objects.filter(supplier_part=line_1.part).first()
        assert item_1 is not None
        self.assertEqual(item_1.packaging, 'Reel')

        item_2 = StockItem.objects.filter(supplier_part=line_2.part).first()
        assert item_2 is not None
        self.assertEqual(item_2.packaging, 'Tube')

        # Receive items and override packaging data
        data = {
            'items': [
                {'line_item': line_1.pk, 'quantity': 1, 'packaging': 'Bag'},
                {'line_item': line_2.pk, 'quantity': 1, 'packaging': 'Box'},
            ],
            'location': 1,
        }

        self.post(self.url, data, expected_code=201)

        item_1 = StockItem.objects.filter(supplier_part=line_1.part).last()
        assert item_1 is not None
        self.assertEqual(item_1.packaging, 'Bag')

        item_2 = StockItem.objects.filter(supplier_part=line_2.part).last()
        assert item_2 is not None
        self.assertEqual(item_2.packaging, 'Box')

        # Check that the expected number of stock items has been created
        self.assertEqual(n + 4, StockItem.objects.count())

    def test_virtual(self):
        """Test receipt of "virtual" items (i.e. items which do not create a StockItem)."""
        line = models.PurchaseOrderLineItem.objects.get(pk=1)
        base_part = line.part.part
        base_part.virtual = True
        base_part.save()

        self.assertEqual(line.received, 0)

        N_ITEMS = base_part.stock_entries().count()
        N_STOCK = base_part.get_stock_count()

        # Try with serial numbers (expect to fail)
        data = {
            'items': [{'line_item': line.pk, 'quantity': 1, 'serial_numbers': '999'}],
            'location': 1,
        }

        response = self.post(self.url, data, expected_code=400)

        self.assertIn(
            'Serial numbers cannot be assigned to virtual parts',
            str(response.data['non_field_errors']),
        )

        # Try without serial numbers (expect to succeed)
        data = {
            'items': [{'line_item': line.pk, 'quantity': line.quantity}],
            'location': 1,
        }

        self.post(self.url, data, expected_code=201)

        # No new stock items should have been created
        self.assertEqual(base_part.stock_entries().count(), N_ITEMS)
        self.assertEqual(base_part.get_stock_count(), N_STOCK)

        # Check that the line item has been fully received
        line.refresh_from_db()
        self.assertEqual(line.received, line.quantity)


class PurchaseOrderReceivePluginTest(OrderTest):
    """Tests for plugin validation when receiving PurchaseOrder line items.

    Uses the 'RECEIVE_REQUIRE_BATCH_CODE' setting of the SampleValidatorPlugin,
    which rejects receipt of trackable parts without a batch code.
    """

    def setUp(self):
        """Enable the sample validation plugin and place the order."""
        from plugin import registry

        super().setUp()

        self.assignRole('purchase_order.add')

        self.url = reverse('api-po-receive', kwargs={'pk': 1})
        self.n = StockItem.objects.count()

        order = models.PurchaseOrder.objects.get(pk=1)
        order.status = PurchaseOrderStatus.PLACED.value
        order.save()

        self.ensurePluginsLoaded()
        registry.set_plugin_state('validator', True)
        self.plugin = registry.get_plugin('validator', active=True)
        self.assertIsNotNone(self.plugin)
        self.plugin.set_setting('RECEIVE_REQUIRE_BATCH_CODE', True)

        # Line 1 references a trackable part, line 2 does not
        self.line_1 = models.PurchaseOrderLineItem.objects.get(pk=1)
        self.line_2 = models.PurchaseOrderLineItem.objects.get(pk=23)

        part_1 = self.line_1.part.part
        part_1.trackable = True
        part_1.save()

        self.assertNotEqual(part_1.pk, self.line_2.part.part.pk)
        self.assertFalse(self.line_2.part.part.trackable)

    def tearDown(self):
        """Disable the sample validation plugin."""
        from plugin import registry

        self.plugin.set_setting('RECEIVE_REQUIRE_BATCH_CODE', False)
        registry.set_plugin_state('validator', False)

        super().tearDown()

    def test_api_error_against_row(self):
        """A rejected line item reports the error against its own row and field."""
        data = {
            'items': [
                {'line_item': 23, 'quantity': 10},
                {'line_item': 1, 'quantity': 10},
            ],
            'location': 1,
        }

        received_2 = self.line_2.received

        response = self.post(self.url, data, expected_code=400)

        errors = response.data['items']
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0], {})
        self.assertIn('A batch code is required', str(errors[1]['batch_code']))

        # Nothing has been received (including the *valid* line item)
        self.assertEqual(self.n, StockItem.objects.count())
        self.line_1.refresh_from_db()
        self.line_2.refresh_from_db()
        self.assertEqual(self.line_1.received, 0)
        self.assertEqual(self.line_2.received, received_2)

        # Supplying a batch code for the trackable line item allows receipt
        data['items'][1]['batch_code'] = 'B-001'
        self.post(self.url, data, expected_code=201)
        self.assertEqual(self.n + 2, StockItem.objects.count())

    def test_api_top_level_batch_code(self):
        """A top-level batch code is passed through to the plugin for each line."""
        data = {
            'items': [{'line_item': 1, 'quantity': 10}],
            'location': 1,
            'batch_code': 'B-TOP',
        }

        self.post(self.url, data, expected_code=201)

        item = StockItem.objects.filter(supplier_part=self.line_1.part).last()
        self.assertEqual(item.batch, 'B-TOP')

    def test_api_non_field_error(self):
        """A plain string error is reported against the row as a whole."""
        with mock.patch.object(
            self.plugin,
            'validate_purchase_order_receive',
            side_effect=ValidationError('Receiving is blocked'),
        ):
            response = self.post(
                self.url,
                {'items': [{'line_item': 23, 'quantity': 10}], 'location': 1},
                expected_code=400,
            )

        self.assertIn(
            'Receiving is blocked', str(response.data['items'][0]['non_field_errors'])
        )
        self.assertEqual(self.n, StockItem.objects.count())

    def test_plugin_failure_rejects(self):
        """An unexpected plugin exception rejects the receipt (fails closed)."""
        with mock.patch.object(
            self.plugin,
            'validate_purchase_order_receive',
            side_effect=RuntimeError('plugin bug'),
        ):
            response = self.post(
                self.url,
                {
                    'items': [{'line_item': 23, 'quantity': 10, 'batch_code': 'B1'}],
                    'location': 1,
                },
                expected_code=400,
            )

        self.assertIn('Error running plugin validation', str(response.data))
        self.assertEqual(self.n, StockItem.objects.count())

    def test_model_receive(self):
        """Plugin validation also runs when receiving via the model directly."""
        order = self.line_1.order
        location = StockLocation.objects.get(pk=1)

        with self.assertRaises(ValidationError) as ctx:
            order.receive_line_item(self.line_1, location, 10, user=None)

        self.assertIn('batch_code', ctx.exception.message_dict)
        self.assertEqual(self.n, StockItem.objects.count())

        order.receive_line_item(
            self.line_1, location, 10, user=None, batch_code='B-002'
        )
        self.assertEqual(self.n + 1, StockItem.objects.count())

    def test_plugin_disabled_setting(self):
        """With the setting disabled, items are received without a batch code."""
        self.plugin.set_setting('RECEIVE_REQUIRE_BATCH_CODE', False)

        self.post(
            self.url,
            {'items': [{'line_item': 1, 'quantity': 10}], 'location': 1},
            expected_code=201,
        )

        self.assertEqual(self.n + 1, StockItem.objects.count())


class SalesOrderTest(OrderTest):
    """Tests for the SalesOrder API."""

    LIST_URL = reverse('api-so-list')

    def test_so_list(self):
        """Test the SalesOrder list API endpoint."""
        # All orders
        self.filter({}, 6)

        # Filter by customer
        self.filter({'customer': 4}, 3)
        self.filter({'customer': 5}, 3)

        # Filter by outstanding
        self.filter({'outstanding': True}, 4)
        self.filter({'outstanding': False}, 2)

        # Filter by status
        self.filter({'status': SalesOrderStatus.PENDING.value}, 3)
        self.filter({'status': SalesOrderStatus.SHIPPED.value}, 1)
        self.filter({'status': SalesOrderStatus.COMPLETE.value}, 1)
        self.filter({'status': SalesOrderStatus.CANCELLED.value}, 0)
        self.filter({'status': 99}, 0)  # Invalid

        # Filter by "reference"
        self.filter({'reference': 'ABC123'}, 1)
        self.filter({'reference': 'XXX999'}, 0)

        # Filter by "assigned_to_me"
        self.filter({'assigned_to_me': 1}, 0)
        self.filter({'assigned_to_me': 0}, 6)

    def test_total_price(self):
        """Unit tests for the 'total_price' field."""
        # Ensure we have exchange rate data
        self.generate_exchange_rates()

        currencies = currency_codes()
        n = len(currencies)

        idx = 0
        new_orders = []

        # Generate some new SalesOrders
        for customer in Company.objects.filter(is_customer=True):
            for _idx in range(10):
                new_orders.append(
                    models.SalesOrder(customer=customer, reference=f'SO-{idx + 100}')
                )

                idx += 1

        models.SalesOrder.objects.bulk_create(new_orders)

        idx = 0

        # Create some new SalesOrderLineItem objects

        lines = []
        extra_lines = []

        for so in models.SalesOrder.objects.all():
            for p in Part.objects.filter(salable=True):
                lines.append(
                    models.SalesOrderLineItem(
                        order=so,
                        part=p,
                        quantity=idx + 1,
                        sale_price=Money((idx + 1) / 5, currencies[idx % n]),
                    )
                )

                idx += 1

            # Create some extra lines against this order
            for _ in range(3):
                extra_lines.append(
                    models.SalesOrderExtraLine(
                        order=so, quantity=(idx + 2) % 10, price=Money(10, 'CAD')
                    )
                )

        models.SalesOrderLineItem.objects.bulk_create(lines)
        models.SalesOrderExtraLine.objects.bulk_create(extra_lines)

        # List all SalesOrder objects and count queries
        for limit in [1, 5, 10, 100]:
            with CaptureQueriesContext(connection) as ctx:
                response = self.get(
                    self.LIST_URL, data={'limit': limit}, expected_code=200
                )

                # Total database queries must be less than 25
                self.assertLess(len(ctx), 25)

                n = len(response.data['results'])

                for result in response.data['results']:
                    self.assertIn('total_price', result)
                    self.assertIn('order_currency', result)

    def test_overdue(self):
        """Test "overdue" status."""
        self.filter({'overdue': True}, 0)
        self.filter({'overdue': False}, 6)

        for pk in [1, 2]:
            order = models.SalesOrder.objects.get(pk=pk)
            order.target_date = datetime.now().date() - timedelta(days=10)
            order.save()

        self.filter({'overdue': True}, 2)
        self.filter({'overdue': False}, 4)

    def test_so_detail(self):
        """Test the SalesOrder detail endpoint."""
        url = '/api/order/so/1/'

        response = self.get(url)

        data = response.data

        self.assertEqual(data['pk'], 1)

    def test_so_attachments(self):
        """Test the list endpoint for the SalesOrderAttachment model."""
        url = reverse('api-attachment-list')

        # Filter by 'salesorder'
        self.get(
            url, data={'model_type': 'salesorder', 'model_id': 1}, expected_code=200
        )

    def test_so_operations(self):
        """Test that we can create / edit and delete a SalesOrder via the API."""
        n = models.SalesOrder.objects.count()

        url = reverse('api-so-list')

        # Initially we do not have "add" permission for the SalesOrder model,
        # so this POST request should return 403 (denied)
        response = self.post(
            url,
            {'customer': 4, 'reference': '12345', 'description': 'Sales order'},
            expected_code=403,
        )

        self.assignRole('sales_order.add')

        # Now we should be able to create a SalesOrder via the API
        response = self.post(
            url,
            {'customer': 4, 'reference': 'SO-12345', 'description': 'Sales order'},
            expected_code=201,
        )

        # Check that the new order has been created
        self.assertEqual(models.SalesOrder.objects.count(), n + 1)

        # Grab the PK for the newly created SalesOrder
        pk = response.data['pk']

        # Basic checks against the newly created SalesOrder
        so = models.SalesOrder.objects.get(pk=pk)
        self.assertEqual(so.reference, 'SO-12345')
        self.assertEqual(so.created_by.username, 'testuser')

        # Try to create a SO with identical reference (should fail)
        response = self.post(
            url,
            {
                'customer': 4,
                'reference': 'SO-12345',
                'description': 'Another sales order',
            },
            expected_code=400,
        )

        url = reverse('api-so-detail', kwargs={'pk': pk})

        # Extract detail info for the SalesOrder
        response = self.get(url)
        self.assertEqual(response.data['reference'], 'SO-12345')

        # Try to alter (edit) the SalesOrder
        # Initially try with an invalid reference field value
        response = self.patch(url, {'reference': 'SO-12345-a'}, expected_code=400)

        response = self.patch(url, {'reference': 'SO-12346'}, expected_code=200)

        # Reference should have changed
        self.assertEqual(response.data['reference'], 'SO-12346')

        # Now, let's try to delete this SalesOrder
        # Initially, we do not have the required permission
        response = self.delete(url, expected_code=403)

        self.assignRole('sales_order.delete')

        response = self.delete(url, expected_code=204)

        # Check that the number of sales orders has decreased
        self.assertEqual(models.SalesOrder.objects.count(), n)

        # And the resource should no longer be available
        response = self.get(url, expected_code=404)

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_so_delete_shipped_stock(self):
        """A SalesOrder with shipped stock cannot be deleted (via the API, or the admin interface)."""
        customer = Company.objects.filter(is_customer=True).first()
        shipped, empty = [
            models.SalesOrder.objects.create(customer=customer, reference=ref)
            for ref in ['SO-8801', 'SO-8802']
        ]
        StockItem.objects.create(
            part=Part.objects.get(pk=25), quantity=5, consumed_by=shipped
        )

        self.assignRole('sales_order.delete')
        url = reverse('api-so-detail', kwargs={'pk': shipped.pk})

        response = self.delete(url, expected_code=400)
        self.assertIn('stock has been shipped', str(response.data))

        # Admin interface: single, and bulk deletion
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save()

        response = self.client.post(
            reverse('admin:order_salesorder_delete', args=[shipped.pk]), {'post': 'yes'}
        )
        self.assertContains(response, 'SO-8801')
        self.assertTrue(response.context['protected'])

        response = self.client.post(
            reverse('admin:order_salesorder_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [shipped.pk, empty.pk],
                'post': 'yes',
            },
        )
        self.assertEqual(len(response.context['protected']), 1)

        self.assertTrue(models.SalesOrder.objects.filter(pk=shipped.pk).exists())
        self.assertTrue(models.SalesOrder.objects.filter(pk=empty.pk).exists())

        # An order without shipped stock can be deleted
        self.client.post(
            reverse('admin:order_salesorder_delete', args=[empty.pk]), {'post': 'yes'}
        )
        self.assertFalse(models.SalesOrder.objects.filter(pk=empty.pk).exists())

    def test_so_create(self):
        """Test that we can create a new SalesOrder via the API."""
        self.assignRole('sales_order.add')

        url = reverse('api-so-list')

        # Will fail due to invalid reference field
        response = self.post(
            url,
            {
                'reference': '1234566778',
                'customer': 4,
                'description': 'A test sales order',
            },
            expected_code=400,
        )

        self.assertIn(
            'Reference must match required pattern', str(response.data['reference'])
        )

        self.post(
            url,
            {
                'reference': 'SO-12345',
                'customer': 4,
                'description': 'A better test sales order',
            },
            expected_code=201,
        )

    def test_so_duplicate(self):
        """Test SalesOrder duplication via the API."""
        from common.models import Parameter, ParameterTemplate

        url = reverse('api-so-list')

        self.assignRole('sales_order.add')

        so = models.SalesOrder.objects.get(pk=1)
        self.assertEqual(so.status, SalesOrderStatus.PENDING)

        # Add some parameters to the sales order
        for idx in range(5):
            template = ParameterTemplate.objects.create(name=f'Template {idx}')

            Parameter.objects.create(
                template=template,
                model_type=so.get_content_type(),
                model_id=so.pk,
                data=f'Value {idx}',
            )

        self.assertEqual(so.parameters.count(), 5)

        # Create a duplicate of this sales order
        # We explicitly specify "copy_parameters" as False, so the duplicated sales order should not have any parameters
        response = self.post(
            url,
            {
                'reference': 'SO-12345',
                'customer': so.customer.pk,
                'duplicate': {'original': so.pk, 'copy_parameters': False},
            },
        )

        duplicate_id = response.data['pk']
        duplicate_so = models.SalesOrder.objects.get(pk=duplicate_id)

        self.assertEqual(duplicate_so.reference, 'SO-12345')
        self.assertEqual(duplicate_so.customer, so.customer)
        self.assertEqual(duplicate_so.parameters.count(), 0)

        # Duplicate again, with default values for the "duplicate" options (which should result in parameters being copied)
        response = self.post(
            url,
            {
                'reference': 'SO-12346',
                'customer': so.customer.pk,
                'duplicate': {'original': so.pk},
            },
        )

        duplicate_id = response.data['pk']
        duplicate_so = models.SalesOrder.objects.get(pk=duplicate_id)

        self.assertEqual(duplicate_so.reference, 'SO-12346')
        self.assertEqual(duplicate_so.customer, so.customer)
        self.assertEqual(duplicate_so.parameters.count(), 5)

    def test_so_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a SalesOrder via the API.

        SalesOrderSerializer declares its 'duplicate' options with
        copy_notes=True, so notes should be copied by default (i.e. without
        explicitly requesting it).
        """
        from common.models import Note

        url = reverse('api-so-list')

        self.assignRole('sales_order.add')

        so = models.SalesOrder.objects.get(pk=1)

        Note.objects.create(
            model_type=ContentType.objects.get_for_model(models.SalesOrder),
            model_id=so.pk,
            title='Original Note',
            content='<p>Some sales order notes</p>',
        )

        response = self.post(
            url,
            {
                'reference': 'SO-12347',
                'customer': so.customer.pk,
                'duplicate': {'original': so.pk},
            },
            expected_code=201,
        )

        duplicate_so = models.SalesOrder.objects.get(pk=response.data['pk'])
        assert duplicate_so is not None
        self.assertEqual(duplicate_so.notes.count(), 1)
        note = duplicate_so.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some sales order notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            url,
            {
                'reference': 'SO-12348',
                'customer': so.customer.pk,
                'duplicate': {'original': so.pk, 'copy_notes': False},
            },
            expected_code=201,
        )

        no_notes_so = models.SalesOrder.objects.get(pk=response.data['pk'])
        self.assertEqual(no_notes_so.notes.count(), 0)

    def test_so_cancel(self):
        """Test API endpoint for cancelling a SalesOrder."""
        so = models.SalesOrder.objects.get(pk=1)

        self.assertEqual(so.status, SalesOrderStatus.PENDING)

        url = reverse('api-so-cancel', kwargs={'pk': so.pk})

        # Try to cancel, without permission ('view' only)
        self.clearRoles()
        self.assignRole('sales_order.view')
        self.post(url, {}, expected_code=403)

        # The 'change' role is sufficient (the 'add' role is not required)
        self.assignRole('sales_order.change')

        self.post(url, {}, expected_code=201)

        so.refresh_from_db()

        self.assertEqual(so.status, SalesOrderStatus.CANCELLED)

    def test_so_calendar(self):
        """Test the calendar export endpoint."""
        # Create required sales orders
        self.assignRole('sales_order.add')

        for i in range(1, 9):
            self.post(
                reverse('api-so-list'),
                {
                    'reference': f'SO-1100000{i}',
                    'customer': 4,
                    'description': f'Calendar SO {i}',
                    'target_date': f'2024-12-{i:02d}',
                },
                expected_code=201,
            )

        # Cancel a few orders - these will not show in incomplete view below
        for so in models.SalesOrder.objects.filter(target_date__isnull=False):
            if so.reference in [
                'SO-11000006',
                'SO-11000007',
                'SO-11000008',
                'SO-11000009',
            ]:
                self.post(
                    reverse('api-so-cancel', kwargs={'pk': so.pk}), expected_code=201
                )

        url = reverse('api-po-so-calendar', kwargs={'ordertype': 'sales-order'})

        # Test without completed orders
        response = self.get(url, expected_code=200, format=None)

        number_orders = len(
            models.SalesOrder.objects.filter(target_date__isnull=False).filter(
                status__lt=SalesOrderStatus.SHIPPED.value
            )
        )

        # Transform content to a Calendar object
        calendar = Calendar.from_ical(response.content)
        n_events = 0
        # Count number of events in calendar
        for component in calendar.walk():
            if component.name == 'VEVENT':
                n_events += 1

        self.assertGreaterEqual(n_events, 1)
        self.assertEqual(number_orders, n_events)

        # Test with completed orders
        response = self.get(
            url, data={'include_completed': 'True'}, expected_code=200, format=None
        )

        number_orders_incl_complete = len(
            models.SalesOrder.objects.filter(target_date__isnull=False)
        )
        self.assertGreater(number_orders_incl_complete, number_orders)

        # Transform content to a Calendar object
        calendar = Calendar.from_ical(response.content)
        n_events = 0
        # Count number of events in calendar
        for component in calendar.walk():
            if component.name == 'VEVENT':
                n_events += 1

        self.assertGreaterEqual(n_events, 1)
        self.assertEqual(number_orders_incl_complete, n_events)

    def test_so_calendar_no_permission(self):
        """Test that an authenticated user without sales_order view permission is denied."""
        self.clearRoles()

        response = self.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'sales-order'}),
            expected_code=403,
            format=None,
        )

        resp_dict = response.json()
        self.assertEqual(
            resp_dict['detail'], 'You do not have permission to view this resource.'
        )

    def test_export(self):
        """Test we can export the SalesOrder list."""
        set_global_setting(models.SalesOrder.UNLOCK_SETTING, True)

        n = models.SalesOrder.objects.count()

        # Check there are some sales orders
        self.assertGreater(n, 0)

        for order in models.SalesOrder.objects.all():
            # Reconstruct the total price
            order.save()

        # Download file, check we get a 200 response
        for fmt in ['csv', 'xlsx', 'tsv']:
            self.export_data(
                reverse('api-so-list'),
                export_format=fmt,
                decode=fmt == 'csv',
                expected_code=200,
                expected_fn=r'InvenTree_SalesOrder_.+',
            )

    def test_sales_order_complete(self):
        """Tests for marking a SalesOrder as complete."""
        self.assignRole('sales_order.add')

        # Let's create a SalesOrder
        customer = Company.objects.filter(is_customer=True).first()
        so = models.SalesOrder.objects.create(
            customer=customer, reference='SO-12345', description='Test SO'
        )

        self.assertEqual(so.status, SalesOrderStatus.PENDING.value)

        # Create a line item
        part = Part.objects.filter(salable=True).first()

        line = models.SalesOrderLineItem.objects.create(
            order=so, part=part, quantity=10, sale_price=Money(10, 'USD')
        )

        shipment = so.shipments.first()

        if shipment is None:
            shipment = models.SalesOrderShipment.objects.create(
                order=so, reference='SHIP-12345'
            )
        assert shipment

        # Allocate some stock
        item = StockItem.objects.create(part=part, quantity=100, location=None)
        models.SalesOrderAllocation.objects.create(
            quantity=10, line=line, item=item, shipment=shipment
        )

        # Ship the shipment
        shipment.complete_shipment(self.user)

        # Ok, now we should be able to "complete" the shipment via the API
        # The 'SALESORDER_SHIP_COMPLETE' setting determines if the outcome is "SHIPPED" or "COMPLETE"
        InvenTreeSetting.set_setting('SALESORDER_SHIP_COMPLETE', False)

        url = reverse('api-so-complete', kwargs={'pk': so.pk})
        self.post(url, {}, expected_code=201)

        so.refresh_from_db()
        self.assertEqual(so.status, SalesOrderStatus.SHIPPED.value)
        self.assertIsNotNone(so.shipment_date)
        self.assertIsNotNone(so.shipped_by)

        # Now, let's try to "complete" the shipment again
        # This time it should get marked as "COMPLETE"
        self.post(url, {}, expected_code=201)

        so.refresh_from_db()
        self.assertEqual(so.status, SalesOrderStatus.COMPLETE.value)

        # Now, let's try *again* (it should fail as the order is already complete)
        response = self.post(url, {}, expected_code=400)

        self.assertIn('Order is already complete', str(response.data))

        # Next, we'll change the setting so that the order status jumps straight to "complete"
        so.status = SalesOrderStatus.PENDING.value
        so.shipment_date = None
        so.shipped_by = None
        so.save()
        so.refresh_from_db()

        self.assertEqual(so.status, SalesOrderStatus.PENDING.value)
        self.assertIsNone(so.shipped_by)
        self.assertIsNone(so.shipment_date)

        InvenTreeSetting.set_setting('SALESORDER_SHIP_COMPLETE', True)

        self.post(url, {}, expected_code=201)

        # The orders status should now be "complete" (not "shipped")
        so.refresh_from_db()
        self.assertEqual(so.status, SalesOrderStatus.COMPLETE.value)

        self.assertIsNotNone(so.shipment_date)
        self.assertIsNotNone(so.shipped_by)

    def test_so_complete_incomplete_lines(self):
        """Test that an open order can be completed with incomplete line items.

        Regression test: The order could not be completed, even if 'accept_incomplete' was set.
        """
        set_global_setting('SALESORDER_SHIP_COMPLETE', False)

        part = Part.objects.filter(salable=True, virtual=False).first()
        customer = Company.objects.filter(is_customer=True).first()

        so = models.SalesOrder.objects.create(
            reference='SO-12399', customer=customer, description='Incomplete order'
        )

        line = models.SalesOrderLineItem.objects.create(
            order=so, part=part, quantity=10
        )

        so.issue_order()

        # Ship only part of the line item
        shipment = models.SalesOrderShipment.objects.create(
            order=so, reference='SHIP-PARTIAL'
        )
        item = StockItem.objects.create(part=part, quantity=100, location=None)
        models.SalesOrderAllocation.objects.create(
            quantity=4, line=line, item=item, shipment=shipment
        )

        # Remove any other (empty) shipments, so that only the line item is incomplete
        so.shipments.exclude(pk=shipment.pk).delete()

        url = reverse('api-so-complete', kwargs={'pk': so.pk})

        # A pending shipment prevents completion, even if incomplete lines are accepted
        response = self.post(url, {'accept_incomplete': True}, expected_code=400)
        self.assertIn('there are incomplete shipments', str(response.data))

        shipment.complete_shipment(self.user)

        so.refresh_from_db()
        self.assertFalse(so.is_completed())

        # Incomplete line items must be explicitly accepted
        for data in [{}, {'accept_incomplete': False}]:
            response = self.post(url, data, expected_code=400)
            self.assertIn(
                'Order has incomplete line items',
                str(response.data['accept_incomplete']),
            )

        with self.assertRaisesMessage(
            ValidationError,
            'Order cannot be completed as there are incomplete line items',
        ):
            so.can_complete(raise_error=True)

        so.refresh_from_db()
        self.assertEqual(so.status, SalesOrderStatus.IN_PROGRESS.value)

        # First call marks the order as "shipped", the second as "complete"
        self.post(url, {'accept_incomplete': True}, expected_code=201)
        so.refresh_from_db()
        self.assertEqual(so.status, SalesOrderStatus.SHIPPED.value)

        self.post(url, {'accept_incomplete': True}, expected_code=201)
        so.refresh_from_db()
        self.assertEqual(so.status, SalesOrderStatus.COMPLETE.value)

        # The shipped quantity is not changed by completing the order
        line.refresh_from_db()
        self.assertEqual(line.shipped, 4)

    def test_output_options(self):
        """Test the output options for the SalesOrder detail endpoint."""
        self.run_output_test(
            reverse('api-so-detail', kwargs={'pk': 1}), ['customer_detail']
        )

    def test_so_custom_status_query_count(self):
        """Test that listing SalesOrders with custom statuses does not cause N+1 queries.

        Ensures that resolving the 'status_text' field for custom status values
        is O(1) in database queries, not O(N) relative to the number of results.
        """
        so_content_type = ContentType.objects.get_for_model(models.SalesOrder)

        logical_keys = [
            SalesOrderStatus.PENDING.value,
            SalesOrderStatus.IN_PROGRESS.value,
            SalesOrderStatus.SHIPPED.value,
            SalesOrderStatus.ON_HOLD.value,
            SalesOrderStatus.COMPLETE.value,
            SalesOrderStatus.CANCELLED.value,
            SalesOrderStatus.PENDING.value,
            SalesOrderStatus.IN_PROGRESS.value,
            SalesOrderStatus.SHIPPED.value,
            SalesOrderStatus.ON_HOLD.value,
        ]

        custom_statuses = [
            InvenTreeCustomUserStateModel.objects.create(
                key=2000 + i,
                name=f'SoCustomStatus{i}',
                label=f'SO Custom Status Label {i}',
                color='secondary',
                logical_key=logical_keys[i],
                model=so_content_type,
                reference_status='SalesOrderStatus',
            )
            for i in range(10)
        ]

        customer = Company.objects.filter(is_customer=True).first()
        models.SalesOrder.objects.bulk_create([
            models.SalesOrder(
                customer=customer,
                reference=f'SO-QTEST-{i}',
                status=custom_statuses[i % 10].logical_key,
                status_custom_key=custom_statuses[i % 10].key,
            )
            for i in range(100)
        ])

        for limit in [1, 5, 10, 25, 50, 100]:
            response = self.get(
                self.LIST_URL,
                data={'limit': limit},
                expected_code=200,
                max_query_count=50,
            )

            for result in response.data['results']:
                self.assertIn('status_text', result)
                self.assertIsNotNone(result['status_text'])

    def test_status_codes_endpoint(self):
        """The 'so/status/' endpoint must resolve to the status-codes view.

        SalesOrder is not (yet) served by a ViewSet router - its detail route uses
        Django's '<int:pk>' path converter, which is not vulnerable to the
        router-based bug affecting PurchaseOrder (see PurchaseOrderTest for
        details). This is a coverage test guarding against a future regression,
        e.g. if SalesOrder is migrated to a router-based viewset without also
        restricting the pk lookup pattern.
        """
        response = self.get(reverse('api-so-status-codes'), expected_code=200)

        self.assertIn('status_class', response.data)
        self.assertIn('values', response.data)
        self.assertIn('PENDING', response.data['values'])
        self.assertEqual(
            response.data['values']['PENDING']['key'], SalesOrderStatus.PENDING.value
        )


class SalesOrderLineItemTest(OrderTest):
    """Tests for the SalesOrderLineItem API."""

    LIST_URL = reverse('api-so-line-list')

    @classmethod
    def setUpTestData(cls):
        """Init routine for this unit test class."""
        super().setUpTestData()

        # List of salable parts
        parts = Part.objects.filter(salable=True)

        lines = []

        # Create a bunch of SalesOrderLineItems for each order
        for idx, so in enumerate(models.SalesOrder.objects.all()):
            for part in parts:
                lines.append(
                    models.SalesOrderLineItem(
                        order=so,
                        part=part,
                        quantity=(idx + 1) * 5,
                        reference=f'Order {so.reference} - line {idx}',
                    )
                )

        # Bulk create
        models.SalesOrderLineItem.objects.bulk_create(lines)

        cls.url = reverse('api-so-line-list')

    def test_so_line_list(self):
        """Test list endpoint."""
        response = self.get(self.url, {}, expected_code=200)

        n = models.SalesOrderLineItem.objects.count()

        # We should have received *all* lines
        self.assertEqual(len(response.data), n)

        # List *all* lines, but paginate
        response = self.get(self.url, {'limit': 5}, expected_code=200)

        self.assertEqual(response.data['count'], n)
        self.assertEqual(len(response.data['results']), 5)

        n_orders = models.SalesOrder.objects.count()
        n_parts = Part.objects.filter(salable=True).count()

        # List by part
        for part in Part.objects.filter(salable=True).order_by('pk')[:3]:
            response = self.get(self.url, {'part': part.pk, 'limit': 10})
            self.assertEqual(response.data['count'], n_orders)

        # List by order
        for order in models.SalesOrder.objects.order_by('pk')[:3]:
            response = self.get(self.url, {'order': order.pk, 'limit': 10})
            self.assertEqual(response.data['count'], n_parts)

        # Filter by has_pricing status
        self.filter({'has_pricing': 1}, 0)
        self.filter({'has_pricing': 0}, n)

        # Filter by 'completed' status
        self.filter({'completed': 1}, 0)
        self.filter({'completed': 0}, n)

        # Filter by 'allocated' status
        self.filter({'allocated': 'true'}, 1)
        self.filter({'allocated': 'false'}, n - 1)

    def test_so_line_ordering(self):
        """Test that the SalesOrderLineItem list can be ordered by order-related fields.

        Regression test for aliased ordering fields ('status', 'shipment_date')
        which are not present directly on the SalesOrderLineItem model,
        but rather on the linked SalesOrder.
        """
        # Orders 1-3 are 'pending' (status=10), order 4 is 'shipped' (status=20),
        # order 5 is 'returned' (status=60), order 6 is 'complete' (status=30)
        # (refer to the 'sales_order' fixture data)

        # Order by 'status' (aliased to 'order__status')
        response = self.get(
            self.url, {'ordering': 'status', 'order_detail': True}, expected_code=200
        )

        statuses = [item['order_detail']['status'] for item in response.data]
        self.assertEqual(statuses, sorted(statuses))
        self.assertEqual(statuses[0], SalesOrderStatus.PENDING.value)
        self.assertEqual(statuses[-1], SalesOrderStatus.RETURNED.value)

        # Reverse the ordering
        response = self.get(
            self.url, {'ordering': '-status', 'order_detail': True}, expected_code=200
        )

        statuses = [item['order_detail']['status'] for item in response.data]
        self.assertEqual(statuses, sorted(statuses, reverse=True))
        self.assertEqual(statuses[0], SalesOrderStatus.RETURNED.value)

        # Order by 'shipment_date' (aliased to 'order__shipment_date')
        order_a = models.SalesOrder.objects.get(pk=4)
        order_b = models.SalesOrder.objects.get(pk=5)

        order_a.shipment_date = date(2020, 1, 1)
        order_a.save()

        order_b.shipment_date = date(2024, 1, 1)
        order_b.save()

        response = self.get(self.url, {'ordering': 'shipment_date'}, expected_code=200)

        order_ids = [item['order'] for item in response.data]

        # Lines for 'order_a' (earlier shipment date) should sort before 'order_b'
        self.assertLess(order_ids.index(order_a.pk), order_ids.index(order_b.pk))

        # Reverse the ordering - 'order_b' should now come first
        response = self.get(self.url, {'ordering': '-shipment_date'}, expected_code=200)

        order_ids = [item['order'] for item in response.data]

        self.assertLess(order_ids.index(order_b.pk), order_ids.index(order_a.pk))

    def test_so_line_bulk_delete(self):
        """Test that we can bulk delete multiple SalesOrderLineItems via the API."""
        n = models.SalesOrderLineItem.objects.count()

        items = list(models.SalesOrderLineItem.objects.values_list('pk', flat=True)[:2])

        # Deletion should fail without the correct role
        self.delete(self.url, {'items': items}, expected_code=403)

        self.assignRole('sales_order.delete')

        self.delete(self.url, {'items': items}, expected_code=200)

        # We should have 2 less SalesOrderLineItems after deleting them
        self.assertEqual(models.SalesOrderLineItem.objects.count(), n - 2)

    def test_so_extra_line_bulk_delete(self):
        """Test that we can bulk delete multiple SalesOrderExtraLine items via the API."""
        so = models.SalesOrder.objects.first()

        models.SalesOrderExtraLine.objects.bulk_create([
            models.SalesOrderExtraLine(
                order=so, quantity=idx + 1, reference=f'Extra line {idx}'
            )
            for idx in range(3)
        ])

        n = models.SalesOrderExtraLine.objects.count()
        items = list(
            models.SalesOrderExtraLine.objects.values_list('pk', flat=True)[:2]
        )

        url = reverse('api-so-extra-line-list')

        # Deletion should fail without the correct role
        self.delete(url, {'items': items}, expected_code=403)

        self.assignRole('sales_order.delete')

        self.delete(url, {'items': items}, expected_code=200)

        self.assertEqual(models.SalesOrderExtraLine.objects.count(), n - 2)

    def test_so_line_allocated_filters(self):
        """Test filtering by allocation status for a SalesOrderLineItem."""
        self.assignRole('sales_order.add')

        # Crete a new SalesOrder via the API
        company = Company.objects.filter(is_customer=True).first()
        assert company

        response = self.post(
            reverse('api-so-list'),
            {
                'customer': company.pk,
                'reference': 'SO-12345',
                'description': 'Test Sales Order',
            },
        )

        order_id = response.data['pk']
        order = models.SalesOrder.objects.get(pk=order_id)

        so_line_url = reverse('api-so-line-list')

        # Initially, there should be no line items against this order
        response = self.get(so_line_url, {'order': order_id})

        self.assertEqual(len(response.data), 0)

        parts = [25, 50, 100]

        # Let's create some new line items
        for part_id in parts:
            self.post(so_line_url, {'order': order_id, 'part': part_id, 'quantity': 10})

        # Should be three items now
        response = self.get(so_line_url, {'order': order_id})

        self.assertEqual(len(response.data), 3)

        for item in response.data:
            # Check that the line item has been created
            self.assertEqual(item['order'], order_id)

            # Check that the line quantities are correct
            self.assertEqual(item['quantity'], 10)
            self.assertEqual(item['allocated'], 0)
            self.assertEqual(item['shipped'], 0)

        # Initial API filters should return no results
        self.filter({'order': order_id, 'allocated': 1}, 0)
        self.filter({'order': order_id, 'completed': 1}, 0)

        # Create a new shipment against this SalesOrder
        shipment = models.SalesOrderShipment.objects.create(
            order=order, reference='SHIP-12345'
        )

        # Next, allocate stock against 2 line items
        for item in parts[:2]:
            p = Part.objects.get(pk=item)
            s = StockItem.objects.create(part=p, quantity=100)
            l = models.SalesOrderLineItem.objects.filter(order=order, part=p).first()
            assert l

            # Allocate against the API
            self.post(
                reverse('api-so-allocate', kwargs={'pk': order.pk}),
                {
                    'items': [{'line_item': l.pk, 'stock_item': s.pk, 'quantity': 10}],
                    'shipment': shipment.pk,
                },
            )

        # Filter by 'fully allocated' status
        self.filter({'order': order_id, 'allocated': 1}, 2)
        self.filter({'order': order_id, 'allocated': 0}, 1)

        self.filter({'order': order_id, 'completed': 1}, 0)
        self.filter({'order': order_id, 'completed': 0}, 3)

        # Finally, mark this shipment as 'shipped'
        self.post(
            reverse('api-so-shipment-ship', kwargs={'pk': shipment.pk}),
            {},
            expected_code=200,
        )

        # Filter by 'completed' status
        self.filter({'order': order_id, 'completed': 1}, 2)
        self.filter({'order': order_id, 'completed': 0}, 1)

    def test_output_options(self):
        """Test the various output options for the SalesOrderLineItem detail endpoint."""
        self.run_output_test(
            reverse('api-so-line-detail', kwargs={'pk': 1}),
            ['part_detail', 'order_detail', 'customer_detail'],
        )


class SalesOrderDownloadTest(OrderTest):
    """Unit tests for downloading SalesOrder data via the API endpoint."""

    def test_download_fail(self):
        """Test that downloading without the 'export' option fails."""
        url = reverse('api-so-list')

        response = self.export_data(url, export_plugin='no-plugin', expected_code=400)
        self.assertIn('is not a valid choice', str(response['export_plugin']))

    def test_download_xlsx(self):
        """Test xlsx file download."""
        url = reverse('api-so-list')

        # Download .xls file
        with self.export_data(
            url, export_format='xlsx', expected_code=200, decode=False
        ) as file:
            self.assertIsInstance(file, io.BytesIO)

    def test_download_csv(self):
        """Test that the list of sales orders can be downloaded as a .csv file."""
        url = reverse('api-so-list')

        required_cols = [
            'Line Items',
            'ID',
            'Reference',
            'Customer',
            'Order Status',
            'Shipment Date',
            'Description',
            'Project Code',
            'Responsible',
        ]

        excluded_cols = ['metadata']

        # Download .xls file
        with self.export_data(url, export_format='csv') as file:
            data = self.process_csv(
                file,
                required_cols=required_cols,
                excluded_cols=excluded_cols,
                required_rows=models.SalesOrder.objects.count(),
            )

            for line in data:
                order = models.SalesOrder.objects.get(pk=line['ID'])

                self.assertEqual(line['Description'], order.description)
                self.assertEqual(line['Order Status'], str(order.status))

        # Download only outstanding sales orders
        with self.export_data(url, {'outstanding': True}, export_format='tsv') as file:
            self.process_csv(
                file,
                required_cols=required_cols,
                excluded_cols=excluded_cols,
                required_rows=models.SalesOrder.objects.filter(
                    status__in=SalesOrderStatusGroups.OPEN
                ).count(),
                delimiter='\t',
            )


class SalesOrderAllocateTest(OrderTest):
    """Unit tests for allocating stock items against a SalesOrder."""

    @classmethod
    def setUpTestData(cls):
        """Init routine for this unit test class."""
        super().setUpTestData()

    def setUp(self):
        """Init routines for this unit testing class."""
        super().setUp()

        self.assignRole('sales_order.add')

        self.url = reverse('api-so-allocate', kwargs={'pk': 1})

        self.order = models.SalesOrder.objects.get(pk=1)

        # Create some line items for this purchase order
        parts = Part.objects.filter(salable=True)

        for part in parts:
            # Create a new line item
            models.SalesOrderLineItem.objects.create(
                order=self.order, part=part, quantity=5
            )

            # Ensure we have stock!
            StockItem.objects.create(part=part, quantity=100)

        # Create a new shipment against this SalesOrder
        self.shipment = models.SalesOrderShipment.objects.create(order=self.order)

    def test_invalid(self):
        """Test POST with invalid data."""
        # No data
        response = self.post(self.url, {}, expected_code=400)

        self.assertIn('This field is required', str(response.data['items']))

        # Test with a single line items
        line = self.order.lines.first()
        part = line.part

        # Valid stock_item, but quantity is invalid
        data = {
            'items': [
                {
                    'line_item': line.pk,
                    'stock_item': part.stock_items.last().pk,
                    'quantity': 0,
                }
            ]
        }

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Quantity must be positive', str(response.data['items']))

        # Valid stock item, too much quantity
        data['items'][0]['quantity'] = 250

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Available quantity (100) exceeded', str(response.data['items']))

        # Valid stock item, valid quantity
        data['items'][0]['quantity'] = 50

        # Invalid shipment!
        data['shipment'] = 9999

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('does not exist', str(response.data['shipment']))

        # Valid shipment, but points to the wrong order
        shipment = models.SalesOrderShipment.objects.create(
            order=models.SalesOrder.objects.get(pk=2)
        )

        data['shipment'] = shipment.pk

        response = self.post(self.url, data, expected_code=400)

        self.assertIn(
            'Shipment is not associated with this order', str(response.data['shipment'])
        )

    def test_allocate(self):
        """Test that the allocation endpoint acts as expected, when provided with valid data!"""
        # First, check that there are no line items allocated against this SalesOrder
        self.assertEqual(self.order.stock_allocations.count(), 0)

        data = {'items': [], 'shipment': self.shipment.pk}

        for line in self.order.lines.all():
            for stock_item in line.part.stock_items.all():
                # Find a non-serialized stock item to allocate
                if not stock_item.serialized:
                    break

            # Fully-allocate each line
            data['items'].append({
                'line_item': line.pk,
                'stock_item': stock_item.pk,
                'quantity': 5,
            })

        self.post(self.url, data, expected_code=201)

        # There should have been 1 stock item allocated against each line item
        n_lines = self.order.lines.count()

        self.assertEqual(self.order.stock_allocations.count(), n_lines)

        for line in self.order.lines.all():
            self.assertEqual(line.allocations.count(), 1)

    def test_allocate_variant(self):
        """Test that the allocation endpoint acts as expected, when provided with variant."""
        # First, check that there are no line items allocated against this SalesOrder
        self.assertEqual(self.order.stock_allocations.count(), 0)

        data = {'items': [], 'shipment': self.shipment.pk}

        def check_template(line_item):
            return line_item.part.is_template

        for line in filter(check_template, self.order.lines.all()):
            stock_item: Optional[StockItem] = None

            stock_item = None

            # Allocate a matching variant
            parts: list[Part] = Part.objects.filter(salable=True).filter(
                variant_of=line.part.pk
            )
            for part in parts:
                stock_item = part.stock_items.last()

                for item in part.stock_items.all():
                    if item.serialized:
                        continue

                    stock_item = item
                    break

                if stock_item is not None:
                    break

            if stock_item is None:
                raise self.fail('No stock item found for part')  # pragma: no cover

            # Fully-allocate each line
            data['items'].append({
                'line_item': line.pk,
                'stock_item': stock_item.pk,
                'quantity': 5,
            })

        self.post(self.url, data, expected_code=201)

        # At least one item should be allocated, and all should be variants
        self.assertGreater(self.order.stock_allocations.count(), 0)
        for allocation in self.order.stock_allocations.all():
            self.assertNotEqual(allocation.item.part.pk, allocation.line.part.pk)

    def test_shipment_complete(self):
        """Test that we can complete a shipment via the API."""
        url = reverse('api-so-shipment-ship', kwargs={'pk': self.shipment.pk})

        self.assertFalse(self.shipment.is_complete())
        self.assertFalse(self.shipment.check_can_complete(raise_error=False))

        with self.assertRaises(ValidationError):
            self.shipment.check_can_complete()

        # Attempting to complete this shipment via the API should fail
        response = self.post(url, {}, expected_code=400)

        self.assertIn('Shipment has no allocated stock items', str(response.data))

        # Allocate stock against this shipment
        line = self.order.lines.first()
        part = line.part

        models.SalesOrderAllocation.objects.create(
            shipment=self.shipment, line=line, item=part.stock_items.last(), quantity=5
        )

        # Shipment should now be able to be completed
        self.assertTrue(self.shipment.check_can_complete())

        # Attempt with an invalid date
        response = self.post(url, {'shipment_date': 'asfasd'}, expected_code=400)

        self.assertIn('Date has wrong format', str(response.data))

        response = self.post(
            url,
            {
                'invoice_number': 'INV01234',
                'link': 'http://test.com/link.html',
                'tracking_number': 'TRK12345',
                'shipment_date': '2020-12-05',
                'delivery_date': '2023-12-05',
            },
            expected_code=200,
        )

        self.shipment.refresh_from_db()

        self.assertTrue(self.shipment.is_complete())
        self.assertEqual(self.shipment.tracking_number, 'TRK12345')
        self.assertEqual(self.shipment.invoice_number, 'INV01234')
        self.assertEqual(self.shipment.link, 'http://test.com/link.html')
        self.assertEqual(self.shipment.delivery_date, datetime(2023, 12, 5).date())
        self.assertTrue(self.shipment.is_delivered())

    def test_shipment_barcode_hash_read_only(self):
        """The 'barcode_hash' field cannot be changed via the SalesOrderShipment API."""
        url = reverse('api-so-shipment-detail', kwargs={'pk': self.shipment.pk})

        self.assertEqual(self.shipment.barcode_hash, '')

        # The 'barcode_hash' value is ignored, other fields are updated
        data = self.patch(
            url,
            {'barcode_hash': 'abc123', 'tracking_number': 'TRK999'},
            expected_code=200,
        ).data

        self.assertEqual(data['barcode_hash'], '')
        self.assertEqual(data['tracking_number'], 'TRK999')

        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.barcode_hash, '')

    def test_shipment_delivery_date(self):
        """Test delivery date functions via API."""
        url = reverse('api-so-shipment-detail', kwargs={'pk': self.shipment.pk})

        # Attempt remove delivery_date from shipment
        response = self.patch(url, {'delivery_date': None}, expected_code=200)

        # Shipment should not be marked as delivered
        self.assertFalse(self.shipment.is_delivered())

        # Attempt to set delivery date
        response = self.patch(url, {'delivery_date': 'asfasd'}, expected_code=400)

        self.assertIn('Date has wrong format', str(response.data))

        response = self.patch(url, {'delivery_date': '2023-05-15'}, expected_code=200)
        self.shipment.refresh_from_db()

        # Shipment should now be marked as delivered
        self.assertTrue(self.shipment.is_delivered())
        self.assertEqual(self.shipment.delivery_date, datetime(2023, 5, 15).date())

    def test_shipment_contact(self):
        """Test setting the 'contact' field for a shipment via the API."""
        url = reverse('api-so-shipment-detail', kwargs={'pk': self.shipment.pk})

        customer = self.shipment.order.customer
        other_company = Company.objects.exclude(pk=customer.pk).first()

        contact = Contact.objects.create(company=customer, name='Shipment Contact')
        other_contact = Contact.objects.create(
            company=other_company, name='Other Contact'
        )

        # No contact set by default
        response = self.get(url, expected_code=200)
        self.assertIsNone(response.data['contact'])
        self.assertIsNone(response.data['contact_detail'])

        # A contact for a different company is rejected
        response = self.patch(url, {'contact': other_contact.pk}, expected_code=400)
        self.assertIn('Contact does not match the customer', str(response.data))

        self.shipment.refresh_from_db()
        self.assertIsNone(self.shipment.contact)

        # A contact for the customer is accepted
        response = self.patch(url, {'contact': contact.pk}, expected_code=200)
        self.assertEqual(response.data['contact'], contact.pk)
        self.assertEqual(response.data['contact_detail']['name'], contact.name)

        self.shipment.refresh_from_db()
        self.assertEqual(self.shipment.contact, contact)

        # The contact can be cleared
        response = self.patch(url, {'contact': None}, expected_code=200)
        self.assertIsNone(response.data['contact'])

        # Deleting the contact clears the reference
        self.shipment.contact = contact
        self.shipment.save()
        contact.delete()
        self.shipment.refresh_from_db()
        self.assertIsNone(self.shipment.contact)

    def test_sales_order_shipment_list(self):
        """Test the SalesOrderShipment list API endpoint."""
        url = reverse('api-so-shipment-list')

        # Count before creation
        count_before = models.SalesOrderShipment.objects.count()

        # Create some new shipments via the API
        for order in models.SalesOrder.objects.all():
            for idx in range(3):
                self.post(
                    url,
                    {
                        'order': order.pk,
                        'reference': f'SH{idx + 1}',
                        'tracking_number': f'TRK_{order.pk}_{idx}',
                    },
                    expected_code=201,
                )

            # Filter API by order
            response = self.get(url, {'order': order.pk}, expected_code=200)

            # 3 shipments returned for each SalesOrder instance
            self.assertGreaterEqual(len(response.data), 3)

        # List *all* shipments
        response = self.get(url, expected_code=200)

        self.assertEqual(
            len(response.data), count_before + 3 * models.SalesOrder.objects.count()
        )

    def test_shipment_duplicate_copies_notes(self):
        """Test that notes are copied when duplicating a SalesOrderShipment via the API.

        SalesOrderShipmentSerializer declares its 'duplicate' options with
        copy_notes=True, so notes should be copied by default (i.e. without
        explicitly requesting it).
        """
        from common.models import Note

        url = reverse('api-so-shipment-list')

        Note.objects.create(
            model_type=ContentType.objects.get_for_model(models.SalesOrderShipment),
            model_id=self.shipment.pk,
            title='Original Note',
            content='<p>Some shipment notes</p>',
        )

        response = self.post(
            url,
            {
                'order': self.order.pk,
                'reference': 'SH-DUP',
                'duplicate': {'original': self.shipment.pk},
            },
            expected_code=201,
        )

        duplicate = models.SalesOrderShipment.objects.get(pk=response.data['pk'])
        assert duplicate is not None
        self.assertEqual(duplicate.notes.count(), 1)
        note = duplicate.notes.first()
        assert note is not None
        self.assertEqual(note.content, '<p>Some shipment notes</p>')

        # Explicitly disabling copy_notes must not copy any notes
        response = self.post(
            url,
            {
                'order': self.order.pk,
                'reference': 'SH-DUP-NO-NOTES',
                'duplicate': {'original': self.shipment.pk, 'copy_notes': False},
            },
            expected_code=201,
        )

        no_notes_duplicate = models.SalesOrderShipment.objects.get(
            pk=response.data['pk']
        )
        self.assertEqual(no_notes_duplicate.notes.count(), 0)

    def test_output_options(self):
        """Test the various output options for the SalesOrderAllocation detail endpoint."""
        self.run_output_test(
            reverse('api-so-allocation-list'),
            [
                'part_detail',
                'item_detail',
                'order_detail',
                'location_detail',
                'customer_detail',
            ],
            assert_subset=True,
        )

    def test_block_on_required_tests(self):
        """Test the SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS setting."""
        from part.models import PartTestTemplate

        line = self.order.lines.first()
        part = line.part

        # Make this a testable part
        part.testable = True
        part.save()

        # Create a required test
        PartTestTemplate.objects.create(
            part=part, test_name='A required test', required=True
        )

        data = {
            'items': [
                {
                    'line_item': line.pk,
                    'stock_item': part.stock_items.last().pk,
                    'quantity': line.quantity,
                }
            ]
        }

        set_global_setting('SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS', True)

        response = self.post(self.url, data, expected_code=400)
        self.assertIn(
            'Stock item has not passed all required tests', str(response.data)
        )

        set_global_setting('SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS', False)

        response = self.post(self.url, data, expected_code=201)


class SalesOrderAllocationDownloadTest(OrderTest):
    """Unit tests for downloading SalesOrderAllocation data via the API endpoint."""

    def test_download_csv(self):
        """Test that SalesOrderAllocation data can be downloaded as a .csv file.

        Regression test for a bug where the SalesOrderAllocation list endpoint
        did not support data export.
        """
        url = reverse('api-so-allocation-list')

        required_cols = ['ID', 'Item', 'Quantity', 'Shipment', 'Line', 'Part', 'Order']

        with self.export_data(url, export_format='csv', expected_code=200) as file:
            data = self.process_csv(
                file,
                required_cols=required_cols,
                required_rows=SalesOrderAllocation.objects.count(),
            )

            for row in data:
                allocation = SalesOrderAllocation.objects.get(pk=row['ID'])

                self.assertEqual(row['Item'], str(allocation.item.pk))
                self.assertEqual(float(row['Quantity']), float(allocation.quantity))
                self.assertEqual(row['Line'], str(allocation.line.pk))
                self.assertEqual(row['Part'], str(allocation.item.part.pk))
                self.assertEqual(row['Order'], str(allocation.line.order.pk))


class SalesOrderAllocateSerialsTest(OrderTest):
    """Unit tests for allocating stock items against a SalesOrder, by serial number."""

    @classmethod
    def setUpTestData(cls):
        """Init routine for this unit test class."""
        super().setUpTestData()

    def setUp(self):
        """Init routines for this unit testing class."""
        super().setUp()

        self.assignRole('sales_order.add')

        self.url = reverse('api-so-allocate-serials', kwargs={'pk': 1})

        self.order = models.SalesOrder.objects.get(pk=1)

        self.part = Part.objects.create(
            name='Serial Allocation Part',
            salable=True,
            trackable=True,
            description='A trackable part for serial allocation tests',
        )

        self.line = models.SalesOrderLineItem.objects.create(
            order=self.order, part=self.part, quantity=5
        )

        # Create some serialized stock items for this part
        self.stock_items = [
            StockItem.objects.create(part=self.part, quantity=1, serial=str(n))
            for n in range(1, 6)
        ]

        self.shipment = models.SalesOrderShipment.objects.create(order=self.order)

    def test_allocate(self):
        """Test that we can allocate stock items to a SalesOrder line, by serial number."""
        self.assertEqual(self.order.stock_allocations.count(), 0)

        data = {'line_item': self.line.pk, 'quantity': 3, 'serial_numbers': '1,2,3'}

        self.post(self.url, data, expected_code=201)

        self.assertEqual(self.order.stock_allocations.count(), 3)

        allocated_serials = {
            allocation.item.serial for allocation in self.order.stock_allocations.all()
        }
        self.assertEqual(allocated_serials, {'1', '2', '3'})

        for allocation in self.order.stock_allocations.all():
            self.assertEqual(allocation.quantity, 1)
            self.assertIsNone(allocation.shipment)

    def test_allocate_with_shipment(self):
        """Test that allocations are correctly assigned to a provided shipment."""
        data = {
            'line_item': self.line.pk,
            'quantity': 2,
            'serial_numbers': '4,5',
            'shipment': self.shipment.pk,
        }

        self.post(self.url, data, expected_code=201)

        for allocation in self.order.stock_allocations.all():
            self.assertEqual(allocation.shipment, self.shipment)

    def test_invalid_line_item(self):
        """Test that a line item belonging to a different order is rejected."""
        other_order = models.SalesOrder.objects.exclude(pk=self.order.pk).first()
        other_line = models.SalesOrderLineItem.objects.create(
            order=other_order, part=self.part, quantity=5
        )

        data = {'line_item': other_line.pk, 'quantity': 1, 'serial_numbers': '1'}

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Line item is not associated with this order', str(response.data))

        self.assertEqual(self.order.stock_allocations.count(), 0)

    def test_shipment_already_shipped(self):
        """Test that a shipment which has already been shipped is rejected."""
        self.shipment.shipment_date = date.today()
        self.shipment.save()

        data = {
            'line_item': self.line.pk,
            'quantity': 1,
            'serial_numbers': '1',
            'shipment': self.shipment.pk,
        }

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Shipment has already been shipped', str(response.data))

        self.assertEqual(self.order.stock_allocations.count(), 0)

    def test_shipment_wrong_order(self):
        """Test that a shipment belonging to a different order is rejected."""
        other_order = models.SalesOrder.objects.exclude(pk=self.order.pk).first()
        other_shipment = models.SalesOrderShipment.objects.create(order=other_order)

        data = {
            'line_item': self.line.pk,
            'quantity': 1,
            'serial_numbers': '1',
            'shipment': other_shipment.pk,
        }

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Shipment is not associated with this order', str(response.data))

        self.assertEqual(self.order.stock_allocations.count(), 0)

    def test_serial_not_exist(self):
        """Test that non-existent serial numbers are rejected."""
        data = {'line_item': self.line.pk, 'quantity': 1, 'serial_numbers': '999'}

        response = self.post(self.url, data, expected_code=400)

        self.assertIn(
            'No match found for the following serial numbers', str(response.data)
        )
        self.assertIn('999', str(response.data))

        self.assertEqual(self.order.stock_allocations.count(), 0)

    def test_serial_unavailable(self):
        """Test that an already-allocated serial number is rejected as unavailable."""
        # Fully allocate stock item with serial '1' against some other line
        models.SalesOrderAllocation.objects.create(
            line=self.line, item=self.stock_items[0], quantity=1
        )

        data = {'line_item': self.line.pk, 'quantity': 1, 'serial_numbers': '1'}

        response = self.post(self.url, data, expected_code=400)

        self.assertIn(
            'The following serial numbers are unavailable', str(response.data)
        )
        self.assertIn('1', str(response.data))

        # No *additional* allocation should have been created
        self.assertEqual(self.order.stock_allocations.count(), 1)

    def test_block_on_required_tests(self):
        """Test the SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS setting."""
        from part.models import PartTestTemplate

        self.part.testable = True
        self.part.save()

        PartTestTemplate.objects.create(
            part=self.part, test_name='A required test', required=True
        )

        data = {'line_item': self.line.pk, 'quantity': 1, 'serial_numbers': '1'}

        set_global_setting('SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS', True)

        response = self.post(self.url, data, expected_code=400)
        self.assertIn(
            'The following serial numbers are unavailable', str(response.data)
        )

        set_global_setting('SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS', False)

        self.post(self.url, data, expected_code=201)


class ReturnOrderTests(InvenTreeAPITestCase):
    """Unit tests for ReturnOrder API endpoints."""

    fixtures = [
        'category',
        'company',
        'return_order',
        'part',
        'location',
        'supplier_part',
        'stock',
    ]
    roles = ['return_order.view']

    def test_receive_note_max_length(self):
        """Test that an overly long 'note' value is rejected with a validation error."""
        self.assignRole('return_order.add')

        rma = models.ReturnOrder.objects.first()
        assert rma is not None
        url = reverse('api-return-order-receive', kwargs={'pk': rma.pk})

        max_length = StockItem.TRACKING_NOTES_MAX_LENGTH

        response = self.post(
            url,
            {'items': [], 'location': 1, 'note': 'x' * (max_length + 1)},
            expected_code=400,
        )

        self.assertIn(
            f'Ensure this field has no more than {max_length} characters',
            str(response.data['note']),
        )

    def test_options(self):
        """Test the OPTIONS endpoint."""
        self.assignRole('return_order.add')
        data = self.options(reverse('api-return-order-list'), expected_code=200).data

        self.assertEqual(data['name'], 'Return Order List')

        # Some checks on the 'reference' field
        post = data['actions']['POST']
        reference = post['reference']

        self.assertEqual(reference['default'], 'RMA-0007')
        self.assertEqual(reference['label'], 'Reference')
        self.assertEqual(reference['help_text'], 'Return Order reference')
        self.assertEqual(reference['required'], True)
        self.assertEqual(reference['type'], 'string')

    def test_project_code(self):
        """Test the 'project_code' serializer field."""
        self.assignRole('return_order.add')
        response = self.options(reverse('api-return-order-list'), expected_code=200)
        project_code = response.data['actions']['POST']['project_code']

        self.assertFalse(project_code['required'])
        self.assertFalse(project_code['read_only'])
        self.assertEqual(project_code['type'], 'related field')
        self.assertEqual(project_code['label'], 'Project Code')
        self.assertEqual(project_code['model'], 'projectcode')

    def test_list(self):
        """Tests for the list endpoint."""
        url = reverse('api-return-order-list')

        response = self.get(url, expected_code=200)

        self.assertEqual(len(response.data), 6)

        # Paginated query
        data = self.get(
            url,
            {'limit': 1, 'ordering': 'reference', 'customer_detail': True},
            expected_code=200,
        ).data

        self.assertEqual(data['count'], 6)
        self.assertEqual(len(data['results']), 1)
        result = data['results'][0]
        self.assertEqual(result['reference'], 'RMA-001')
        self.assertEqual(result['customer_detail']['name'], 'A customer')

        # Reverse ordering
        data = self.get(url, {'ordering': '-reference'}, expected_code=200).data

        self.assertEqual(data[0]['reference'], 'RMA-006')

        # Filter by customer
        for cmp_id in [4, 5]:
            data = self.get(url, {'customer': cmp_id}, expected_code=200).data

            self.assertEqual(len(data), 3)

            for result in data:
                self.assertEqual(result['customer'], cmp_id)

        # Filter by status
        data = self.get(
            url, {'status': ReturnOrderStatus.IN_PROGRESS.value}, expected_code=200
        ).data

        self.assertEqual(len(data), 2)

        for result in data:
            self.assertEqual(result['status'], 20)

    def test_create(self):
        """Test creation of ReturnOrder via the API."""
        url = reverse('api-return-order-list')

        # Do not have required permissions yet
        self.post(
            url, {'customer': 1, 'description': 'a return order'}, expected_code=403
        )

        self.assignRole('return_order.add')

        data = self.post(
            url,
            {
                'customer': 4,
                'customer_reference': 'cr',
                'description': 'a return order',
            },
            expected_code=201,
        ).data

        # Reference automatically generated
        self.assertEqual(data['reference'], 'RMA-0007')
        self.assertEqual(data['customer_reference'], 'cr')

    def test_update(self):
        """Test that we can update a ReturnOrder via the API."""
        url = reverse('api-return-order-detail', kwargs={'pk': 1})

        # Test detail endpoint
        data = self.get(url, expected_code=200).data

        self.assertEqual(data['reference'], 'RMA-001')

        # Attempt to update, incorrect permissions
        self.patch(
            url, {'customer_reference': 'My customer reference'}, expected_code=403
        )

        self.assignRole('return_order.change')

        self.patch(url, {'customer_reference': 'customer ref'}, expected_code=200)

        rma = models.ReturnOrder.objects.get(pk=1)
        self.assertEqual(rma.customer_reference, 'customer ref')

    def test_ro_issue(self):
        """Test the 'issue' order for a ReturnOrder."""
        order = models.ReturnOrder.objects.get(pk=1)
        self.assertEqual(order.status, ReturnOrderStatus.PENDING)
        self.assertIsNone(order.issue_date)

        url = reverse('api-return-order-issue', kwargs={'pk': 1})

        # POST without required permissions
        self.post(url, expected_code=403)

        self.assignRole('return_order.add')

        self.post(url, expected_code=201)
        order.refresh_from_db()
        self.assertEqual(order.status, ReturnOrderStatus.IN_PROGRESS)
        self.assertIsNotNone(order.issue_date)

    def test_receive(self):
        """Test that we can receive items against a ReturnOrder."""
        customer = Company.objects.get(pk=4)

        # Create an order
        rma = models.ReturnOrder.objects.create(
            customer=customer, description='A return order'
        )

        self.assertEqual(rma.reference, 'RMA-0007')

        # Create some line items
        part = Part.objects.get(pk=25)
        for idx in range(3):
            stock_item = StockItem.objects.create(
                part=part, consumed_by=customer, quantity=1, serial=idx
            )

            line_item = models.ReturnOrderLineItem.objects.create(
                order=rma, item=stock_item
            )

            self.assertEqual(line_item.outcome, ReturnOrderLineStatus.PENDING)
            self.assertIsNone(line_item.received_date)
            self.assertFalse(line_item.received)

        self.assertEqual(rma.lines.count(), 3)

        def receive(items, location=None, expected_code=400):
            """Helper function to receive items against this ReturnOrder."""
            url = reverse('api-return-order-receive', kwargs={'pk': rma.pk})

            response = self.post(
                url, {'items': items, 'location': location}, expected_code=expected_code
            )

            return response.data

        # Receive without required permissions
        receive([], expected_code=403)

        self.assignRole('return_order.add')

        # Receive, without any location
        data = receive([], expected_code=400)
        self.assertIn('This field may not be null', str(data['location']))

        # Receive, with incorrect order code
        data = receive([], 1, expected_code=400)
        self.assertIn(
            'Items can only be received against orders which are in progress', str(data)
        )

        # Issue the order (via the API)
        self.assertIsNone(rma.issue_date)
        self.post(
            reverse('api-return-order-issue', kwargs={'pk': rma.pk}), expected_code=201
        )

        rma.refresh_from_db()
        self.assertIsNotNone(rma.issue_date)
        self.assertEqual(rma.status, ReturnOrderStatus.IN_PROGRESS)

        # Receive, without any items
        data = receive([], 1, expected_code=400)
        self.assertIn('Line items must be provided', str(data))

        # Get a reference to one of the stock items
        stock_item = rma.lines.first().item

        n_tracking = stock_history(stock_item).count()

        # Receive items successfully
        data = receive(
            [{'item': line.pk} for line in rma.lines.all()], 1, expected_code=201
        )

        # Check that all line items have been received
        for line in rma.lines.all():
            self.assertTrue(line.received)
            self.assertIsNotNone(line.received_date)

        # A single audit entry should have been added to the item
        self.assertEqual(stock_history(stock_item).count(), n_tracking + 1)

        entry = stock_history(stock_item).last()
        self.assertEqual(
            entry.event_type, StockHistoryCode.RETURNED_AGAINST_RETURN_ORDER
        )

        # Field changes are recorded as such (and not duplicated in the deltas)
        self.assertEqual(entry.changes_dict['status'][1], StockStatus.QUARANTINED)
        self.assertEqual(
            entry.changes_dict['consumed_by_model_id'], [customer.pk, None]
        )
        self.assertEqual(entry.changes_dict['location'][1], 1)
        self.assertEqual(entry.additional_data['deltas']['customer']['pk'], customer.pk)
        self.assertEqual(entry.additional_data['deltas']['returnorder']['pk'], rma.pk)

    def test_receive_untracked(self):
        """Test that we can receive untracked items against a ReturnOrder.

        Ref: https://github.com/inventree/InvenTree/pull/8590
        """
        self.assignRole('return_order.add')
        company = Company.objects.get(pk=4)

        # Create a new ReturnOrder
        rma = models.ReturnOrder.objects.create(
            customer=company, description='A return order'
        )

        rma.issue_order()

        # Create some new line items
        part = Part.objects.get(pk=25)

        n_items = part.stock_entries().count()

        for idx in range(2):
            stock_item = StockItem.objects.create(
                part=part, consumed_by=company, quantity=10
            )

            models.ReturnOrderLineItem.objects.create(
                order=rma, item=stock_item, quantity=(idx + 1) * 5
            )

        self.assertEqual(part.stock_entries().count(), n_items + 2)

        line_items = rma.lines.all()

        # Receive items against the order
        url = reverse('api-return-order-receive', kwargs={'pk': rma.pk})

        LOCATION_ID = 1

        self.post(
            url,
            {
                'items': [
                    {'item': line.pk, 'status': StockStatus.DAMAGED.value}
                    for line in line_items
                ],
                'location': LOCATION_ID,
            },
            expected_code=201,
        )

        # Due to the quantities received, we should have created 1 new stock item
        self.assertEqual(part.stock_entries().count(), n_items + 3)

        rma.refresh_from_db()

        for line in rma.lines.all():
            self.assertTrue(line.received)
            self.assertIsNotNone(line.received_date)

            # Check that the associated StockItem has been updated correctly
            self.assertEqual(line.item.status, StockStatus.DAMAGED)
            self.assertIsNone(line.item.customer)
            self.assertIsNone(line.item.sales_order)
            self.assertEqual(line.item.location.pk, LOCATION_ID)

    def test_receive_stale_line_instance(self):
        """A second receipt attempt with a stale line instance must be a no-op.

        Regression test: receive_line_item() checked received_date on the
        caller's (potentially stale) instance, so two concurrent receipt
        requests could both process the same line - splitting the source stock
        item twice and orphaning one of the splits. The line is now re-read
        (under lock) from the database before the check.
        """
        company = Company.objects.get(pk=4)

        rma = models.ReturnOrder.objects.create(
            customer=company, description='A return order'
        )
        rma.issue_order()

        part = Part.objects.get(pk=25)

        # An untracked item, where only part of the quantity is returned
        # (forces the stock item to be split on receipt)
        stock_item = StockItem.objects.create(
            part=part, consumed_by=company, quantity=10
        )
        line = models.ReturnOrderLineItem.objects.create(
            order=rma, item=stock_item, quantity=4
        )

        location = StockLocation.objects.get(pk=1)

        # Two "concurrent" requests each hold their own instance of the line
        line_a = models.ReturnOrderLineItem.objects.get(pk=line.pk)
        line_b = models.ReturnOrderLineItem.objects.get(pk=line.pk)

        n_items = StockItem.objects.count()

        rma.receive_line_item(line_a, location, None)

        # The stock item has been split: 4 returned, 6 remain with the customer
        self.assertEqual(StockItem.objects.count(), n_items + 1)

        stock_item.refresh_from_db()
        self.assertEqual(stock_item.quantity, 6)

        line.refresh_from_db()
        self.assertIsNotNone(line.received_date)
        self.assertEqual(line.item.quantity, 4)
        self.assertEqual(line.item.location, location)

        # The second (stale) instance still believes the line is unreceived -
        # the receipt must be skipped based on the database state
        self.assertIsNone(line_b.received_date)

        rma.receive_line_item(line_b, location, None)

        # No further stock item has been created, and the source is unchanged
        self.assertEqual(StockItem.objects.count(), n_items + 1)

        stock_item.refresh_from_db()
        self.assertEqual(stock_item.quantity, 6)

    def test_line_item_customer_mismatch(self):
        """Stock not assigned to the order's customer cannot be added to a return.

        Regression test: ReturnOrderLineItem.clean() did not check that the
        stock item belonged to the return order customer, so any stock could
        be added to a return order and quarantined on receipt.
        """
        customer = Company.objects.get(pk=4)
        other = Company.objects.get(pk=5)

        rma = models.ReturnOrder.objects.create(
            customer=customer, description='A return order'
        )

        part = Part.objects.get(pk=25)

        own_item = StockItem.objects.create(
            part=part, consumed_by=customer, quantity=10
        )
        other_item = StockItem.objects.create(part=part, consumed_by=other, quantity=10)
        warehouse_item = StockItem.objects.create(part=part, quantity=10)

        self.assignRole('return_order.add')
        self.assignRole('return_order.change')

        url = reverse('api-return-order-line-list')

        n = models.ReturnOrderLineItem.objects.count()

        # Stock belonging to a different customer, or to no customer, is rejected
        for item in [other_item, warehouse_item]:
            response = self.post(
                url,
                {'order': rma.pk, 'item': item.pk, 'quantity': 1},
                expected_code=400,
            )
            self.assertIn(
                'Stock item is not assigned to the return order customer',
                str(response.data['item']),
            )

        self.assertEqual(models.ReturnOrderLineItem.objects.count(), n)

        # Stock belonging to the order's customer is accepted
        line_pk = self.post(
            url,
            {'order': rma.pk, 'item': own_item.pk, 'quantity': 1},
            expected_code=201,
        ).data['pk']

        # The line cannot be changed to point at unrelated stock
        detail_url = reverse('api-return-order-line-detail', kwargs={'pk': line_pk})
        self.patch(detail_url, {'item': warehouse_item.pk}, expected_code=400)

        line = models.ReturnOrderLineItem.objects.get(pk=line_pk)
        self.assertEqual(line.item, own_item)

        # Other fields can still be edited
        self.patch(detail_url, {'reference': 'Updated'}, expected_code=200)

    def test_receive_customer_changed(self):
        """Receipt is refused if the stock item no longer belongs to the customer."""
        customer = Company.objects.get(pk=4)
        other = Company.objects.get(pk=5)

        rma = models.ReturnOrder.objects.create(
            customer=customer, description='A return order'
        )
        rma.issue_order()

        part = Part.objects.get(pk=25)
        location = StockLocation.objects.get(pk=1)

        stock_item = StockItem.objects.create(
            part=part, consumed_by=customer, quantity=10
        )
        line = models.ReturnOrderLineItem.objects.create(
            order=rma, item=stock_item, quantity=4
        )

        # The stock item is reassigned after the line was added
        stock_item.consumed_by = other
        stock_item.save()

        n_items = StockItem.objects.count()

        self.assignRole('return_order.add')

        url = reverse('api-return-order-receive', kwargs={'pk': rma.pk})

        response = self.post(
            url, {'items': [{'item': line.pk}], 'location': 1}, expected_code=400
        )
        self.assertIn(
            'Stock item is not assigned to the return order customer',
            str(response.data),
        )

        # The model method refuses too
        with self.assertRaises(ValidationError):
            rma.receive_line_item(line, location, None)

        # Nothing was split, moved or quarantined
        self.assertEqual(StockItem.objects.count(), n_items)

        stock_item.refresh_from_db()
        self.assertEqual(stock_item.quantity, 10)
        self.assertEqual(stock_item.customer, other)
        self.assertIsNone(stock_item.location)

        line.refresh_from_db()
        self.assertIsNone(line.received_date)

    def test_receive_line_from_other_order(self):
        """A line item from a different return order cannot be received."""
        customer = Company.objects.get(pk=4)

        rma_a = models.ReturnOrder.objects.create(customer=customer, description='A')
        rma_b = models.ReturnOrder.objects.create(customer=customer, description='B')
        rma_a.issue_order()
        rma_b.issue_order()

        part = Part.objects.get(pk=25)
        stock_item = StockItem.objects.create(
            part=part, consumed_by=customer, quantity=1
        )
        line = models.ReturnOrderLineItem.objects.create(order=rma_b, item=stock_item)

        self.assignRole('return_order.add')

        url = reverse('api-return-order-receive', kwargs={'pk': rma_a.pk})

        response = self.post(
            url, {'items': [{'item': line.pk}], 'location': 1}, expected_code=400
        )
        self.assertIn('Line item does not match return order', str(response.data))

        line.refresh_from_db()
        self.assertIsNone(line.received_date)

    def test_complete_stale_instance_is_noop(self):
        """A second completion attempt with a stale instance must be a no-op.

        Regression test: _action_complete() checked 'status' on the caller's
        (potentially stale) instance, so two concurrent completion requests
        could both run the completion side effects (duplicate COMPLETED events).
        The status is now re-read (under lock) from the database before the check.
        """
        company = Company.objects.get(pk=4)

        rma = models.ReturnOrder.objects.create(
            customer=company, description='A return order'
        )
        rma.issue_order()

        # Two "concurrent" requests each hold their own instance of the order
        order_a = models.ReturnOrder.objects.get(pk=rma.pk)
        order_b = models.ReturnOrder.objects.get(pk=rma.pk)

        order_a.complete_order()

        rma.refresh_from_db()
        self.assertEqual(rma.status, ReturnOrderStatus.COMPLETE.value)

        # The second (stale) instance still believes the order is IN_PROGRESS -
        # completion must be skipped based on the database state
        self.assertEqual(order_b.status, ReturnOrderStatus.IN_PROGRESS.value)

        with self.assertRaises(ValidationError) as err:
            order_b.complete_order()

        self.assertIn('Return Order is already Complete', str(err.exception))

        rma.refresh_from_db()
        self.assertEqual(rma.status, ReturnOrderStatus.COMPLETE.value)

    def test_ro_calendar(self):
        """Test the calendar export endpoint."""
        # Full test is in test_po_calendar. Since these use the same backend, test only
        # that the endpoint is available
        url = reverse('api-po-so-calendar', kwargs={'ordertype': 'return-order'})

        # Test without completed orders
        response = self.get(url, expected_code=200, format=None)
        calendar = Calendar.from_ical(response.content)
        self.assertIsInstance(calendar, Calendar)

    def test_ro_calendar_no_permission(self):
        """Test that an authenticated user without return_order view permission is denied."""
        self.clearRoles()

        response = self.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'return-order'}),
            expected_code=403,
            format=None,
        )

        resp_dict = response.json()
        self.assertEqual(
            resp_dict['detail'], 'You do not have permission to view this resource.'
        )

    def test_export(self):
        """Test data export for the ReturnOrder API endpoints."""
        # Export return orders
        data = self.export_data(
            reverse('api-return-order-list'),
            export_format='csv',
            decode=True,
            expected_code=200,
        )

        self.process_csv(
            data,
            required_cols=['Reference', 'Customer'],
            required_rows=models.ReturnOrder.objects.count(),
        )

        N = models.ReturnOrderLineItem.objects.count()
        self.assertGreater(N, 0, 'No ReturnOrderLineItems found!')

        # Export return order lines
        data = self.export_data(
            reverse('api-return-order-line-list'),
            export_format='csv',
            decode=True,
            expected_code=200,
        )

        self.process_csv(
            data, required_rows=N, required_cols=['Order', 'Reference', 'Target Date']
        )

        # Export again, with a search term
        data = self.export_data(
            reverse('api-return-order-line-list'),
            params={'search': 'xyz'},
            export_format='csv',
            decode=True,
            expected_code=200,
        )

        self.process_csv(
            data, required_rows=0, required_cols=['Order', 'Reference', 'Target Date']
        )

    def test_output_options(self):
        """Test the various output options for the ReturnOrder detail endpoint."""
        self.run_output_test(
            reverse('api-return-order-detail', kwargs={'pk': 1}), ['customer_detail']
        )

    def test_status_codes_endpoint(self):
        """The 'ro/status/' endpoint must resolve to the status-codes view.

        ReturnOrder is not (yet) served by a ViewSet router - its detail route uses
        Django's '<int:pk>' path converter, which is not vulnerable to the
        router-based bug affecting PurchaseOrder (see PurchaseOrderTest for
        details). This is a coverage test guarding against a future regression.
        """
        response = self.get(reverse('api-return-order-status-codes'), expected_code=200)

        self.assertIn('status_class', response.data)
        self.assertIn('values', response.data)
        self.assertIn('PENDING', response.data['values'])
        self.assertEqual(
            response.data['values']['PENDING']['key'], ReturnOrderStatus.PENDING.value
        )


class OrderDateReadOnlyTests(InvenTreeAPITestCase):
    """The 'issue_date' and 'complete_date' fields are set by issuing / completing an order."""

    fixtures = [
        'category',
        'part',
        'company',
        'location',
        'supplier_part',
        'stock',
        'order',
        'sales_order',
        'return_order',
        'transfer_order',
    ]

    superuser = True

    def test_dates_read_only(self):
        """The 'issue_date' and 'complete_date' fields cannot be changed via the order API."""
        orders = [
            (models.PurchaseOrder, 'api-po-detail', ['issue_date', 'complete_date']),
            (models.SalesOrder, 'api-so-detail', ['issue_date']),
            (
                models.ReturnOrder,
                'api-return-order-detail',
                ['issue_date', 'complete_date'],
            ),
            (
                models.TransferOrder,
                'api-transfer-order-detail',
                ['issue_date', 'complete_date'],
            ),
        ]

        for model, url_name, fields in orders:
            with self.subTest(model=model.__name__):
                # Select a "pending" order, which can be freely edited
                order = model.objects.filter(status=10).first()
                assert order is not None
                self.assertIsNotNone(order)

                # Start from a known state, without going via the API
                # (some fixture orders do not have a valid reference)
                model.objects.filter(pk=order.pk).update(
                    reference=model.generate_reference(), **dict.fromkeys(fields)
                )

                url = reverse(url_name, kwargs={'pk': order.pk})

                # The date values are ignored, other fields are updated
                data = self.patch(
                    url,
                    {**dict.fromkeys(fields, '2024-01-01'), 'description': 'Updated'},
                    expected_code=200,
                ).data

                self.assertEqual(data['description'], 'Updated')

                order.refresh_from_db()

                for field in fields:
                    self.assertIsNone(data[field])
                    self.assertIsNone(getattr(order, field))


class ReturnOrderLineItemTests(InvenTreeAPITestCase):
    """Unit tests for ReturnOrderLineItem API endpoints."""

    def test_received_date_read_only(self):
        """The 'received_date' field cannot be changed via the ReturnOrderLineItem API.

        Line items must be received via the return order 'receive' endpoint,
        otherwise the returned stock item is never actually received into stock.
        """
        self.assignRole('return_order.change')

        line = models.ReturnOrderLineItem.objects.filter(received_date=None).first()
        assert line is not None
        self.assertIsNotNone(line)

        url = reverse('api-return-order-line-detail', kwargs={'pk': line.pk})

        # The 'received_date' value is ignored, other fields are updated
        data = self.patch(
            url,
            {'received_date': '2024-01-01', 'reference': 'Updated'},
            expected_code=200,
        ).data

        self.assertIsNone(data['received_date'])
        self.assertEqual(data['reference'], 'Updated')

        line.refresh_from_db()
        self.assertIsNone(line.received_date)

    fixtures = [
        'category',
        'company',
        'return_order',
        'part',
        'location',
        'supplier_part',
        'stock',
    ]
    roles = ['return_order.view', 'part.view', 'stock.view']

    def test_options(self):
        """Test the OPTIONS endpoint."""
        self.assignRole('return_order.add')
        data = self.options(
            reverse('api-return-order-line-list'), expected_code=200
        ).data

        self.assertEqual(data['name'], 'Return Order Line Item List')

        # Check POST fields
        post = data['actions']['POST']
        self.assertIn('order', post)
        self.assertIn('item', post)
        self.assertIn('quantity', post)
        self.assertIn('outcome', post)

    def test_list(self):
        """Test list endpoint."""
        url = reverse('api-return-order-line-list')

        response = self.get(url, expected_code=200)
        self.assertGreater(len(response.data), 0)

        # Test with pagination
        data = self.get(
            url, {'limit': 1, 'ordering': 'reference'}, expected_code=200
        ).data

        self.assertIn('count', data)
        self.assertIn('results', data)
        self.assertEqual(len(data['results']), 1)

    def test_detail(self):
        """Test detail endpoint."""
        url = reverse('api-return-order-line-detail', kwargs={'pk': 1})

        response = self.get(url, expected_code=200)
        data = response.data

        self.assertIn('order', data)
        self.assertIn('item', data)
        self.assertIn('quantity', data)
        self.assertIn('outcome', data)

    def test_output_options(self):
        """Test output options for detail endpoint."""
        self.run_output_test(
            reverse('api-return-order-line-detail', kwargs={'pk': 1}),
            ['part_detail', 'item_detail', 'order_detail'],
        )

    def test_update(self):
        """Test updating ReturnOrderLineItem."""
        url = reverse('api-return-order-line-detail', kwargs={'pk': 1})

        # Without permissions
        self.patch(url, {'price': '10.50'}, expected_code=403)

        self.assignRole('return_order.change')

        self.patch(url, {'price': '15.75'}, expected_code=200)

        line = models.ReturnOrderLineItem.objects.get(pk=1)
        self.assertEqual(float(line.price.amount), 15.75)

    def test_bulk_delete(self):
        """Test that we can bulk delete multiple ReturnOrderLineItems via the API."""
        n = models.ReturnOrderLineItem.objects.count()
        self.assertGreater(n, 0)

        items = list(
            models.ReturnOrderLineItem.objects.values_list('pk', flat=True)[:1]
        )

        url = reverse('api-return-order-line-list')

        # Deletion should fail without the correct role
        self.delete(url, {'items': items}, expected_code=403)

        self.assignRole('return_order.delete')

        self.delete(url, {'items': items}, expected_code=200)

        self.assertEqual(models.ReturnOrderLineItem.objects.count(), n - 1)

    def test_bulk_update(self):
        """Test that we can bulk update the 'outcome' field for multiple ReturnOrderLineItems via the API."""
        ro = models.ReturnOrder.objects.get(pk=6)

        # Create some extra line items against the same order, so we have multiple to update
        models.ReturnOrderLineItem.objects.bulk_create([
            models.ReturnOrderLineItem(order=ro, item_id=1006, quantity=1),
            models.ReturnOrderLineItem(order=ro, item_id=1007, quantity=1),
        ])

        items = list(
            models.ReturnOrderLineItem.objects.filter(order=ro).values_list(
                'pk', flat=True
            )
        )

        self.assertEqual(len(items), 3)

        for line in models.ReturnOrderLineItem.objects.filter(pk__in=items):
            self.assertEqual(line.outcome, ReturnOrderLineStatus.PENDING)

        url = reverse('api-return-order-line-list')

        data = {'items': items, 'outcome': ReturnOrderLineStatus.REPAIR.value}

        # Update should fail without the correct role
        self.patch(url, data, expected_code=403)

        self.assignRole('return_order.change')

        response = self.patch(url, data, expected_code=200).data
        self.assertEqual(len(response['items']), 3)

        for line in models.ReturnOrderLineItem.objects.filter(pk__in=items):
            self.assertEqual(line.outcome, ReturnOrderLineStatus.REPAIR.value)

    def test_extra_line_bulk_delete(self):
        """Test that we can bulk delete multiple ReturnOrderExtraLine items via the API."""
        ro = models.ReturnOrder.objects.first()

        models.ReturnOrderExtraLine.objects.bulk_create([
            models.ReturnOrderExtraLine(
                order=ro, quantity=idx + 1, reference=f'Extra line {idx}'
            )
            for idx in range(3)
        ])

        n = models.ReturnOrderExtraLine.objects.count()
        items = list(
            models.ReturnOrderExtraLine.objects.values_list('pk', flat=True)[:2]
        )

        url = reverse('api-return-order-extra-line-list')

        # Deletion should fail without the correct role
        self.delete(url, {'items': items}, expected_code=403)

        self.assignRole('return_order.delete')

        self.delete(url, {'items': items}, expected_code=200)

        self.assertEqual(models.ReturnOrderExtraLine.objects.count(), n - 2)

    def test_status_codes_endpoint(self):
        """The 'ro-line/status/' endpoint must resolve to the status-codes view.

        ReturnOrderLineItem is not (yet) served by a ViewSet router - its detail
        route uses Django's '<int:pk>' path converter, which is not vulnerable to
        the router-based bug affecting PurchaseOrder (see PurchaseOrderTest for
        details). This is a coverage test guarding against a future regression.
        """
        response = self.get(
            reverse('api-return-order-line-status-codes'), expected_code=200
        )

        self.assertIn('status_class', response.data)
        self.assertIn('values', response.data)
        self.assertIn('PENDING', response.data['values'])
        self.assertEqual(
            response.data['values']['PENDING']['key'],
            ReturnOrderLineStatus.PENDING.value,
        )


class ExtraLineTotalPriceTest(InvenTreeAPITestCase):
    """Unit tests for the 'total_price' field on ExtraLine API endpoints.

    Covers PurchaseOrderExtraLine, SalesOrderExtraLine and ReturnOrderExtraLine,
    which all share the same 'total_price' field via AbstractExtraLineSerializer.
    """

    fixtures = [
        'category',
        'part',
        'company',
        'location',
        'supplier_part',
        'stock',
        'order',
        'sales_order',
        'return_order',
    ]

    roles = ['purchase_order.change', 'sales_order.change', 'return_order.change']

    def check_total_price(
        self, order, extra_line_model, list_url_name, detail_url_name
    ):
        """Create an ExtraLine with a known price/quantity/discount, and check total_price."""
        line = extra_line_model.objects.create(
            order=order, quantity=5, price=Money(10, 'USD'), discount=20
        )

        # 5 * 10 = 50, less 20% discount = 40
        expected = 40

        # List endpoint
        response = self.get(
            reverse(list_url_name), {'order': order.pk}, expected_code=200
        )
        result = next(r for r in response.data if r['pk'] == line.pk)
        self.assertEqual(float(result['total_price']), expected)

        # Detail endpoint
        response = self.get(
            reverse(detail_url_name, kwargs={'pk': line.pk}), expected_code=200
        )
        self.assertEqual(float(response.data['total_price']), expected)

    def test_po_extra_line_total_price(self):
        """Check 'total_price' for a PurchaseOrderExtraLine."""
        self.check_total_price(
            models.PurchaseOrder.objects.get(pk=1),
            models.PurchaseOrderExtraLine,
            'api-po-extra-line-list',
            'api-po-extra-line-detail',
        )

    def test_so_extra_line_total_price(self):
        """Check 'total_price' for a SalesOrderExtraLine."""
        self.check_total_price(
            models.SalesOrder.objects.get(pk=1),
            models.SalesOrderExtraLine,
            'api-so-extra-line-list',
            'api-so-extra-line-detail',
        )

    def test_return_order_extra_line_total_price(self):
        """Check 'total_price' for a ReturnOrderExtraLine."""
        self.check_total_price(
            models.ReturnOrder.objects.get(pk=1),
            models.ReturnOrderExtraLine,
            'api-return-order-extra-line-list',
            'api-return-order-extra-line-detail',
        )


class TransferOrderTest(OrderTest):
    """Tests for the TransferOrder API."""

    LIST_URL = reverse('api-transfer-order-list')

    def test_transfer_order_list(self):
        """Test the TransferOrder list API endpoint."""
        # all orders
        self.filter({}, 5)

        # filter by outstanding
        self.filter({'outstanding': True}, 3)
        self.filter({'outstanding': False}, 2)

        # Filter by status
        self.filter({'status': TransferOrderStatus.PENDING.value}, 1)
        self.filter({'status': SalesOrderStatus.COMPLETE.value}, 1)
        self.filter({'status': 99}, 0)  # Invalid

        # Filter by "reference"
        self.filter({'reference': 'TO-123'}, 1)
        self.filter({'reference': 'TO-999'}, 0)

        # Filter by "assigned_to_me"
        self.filter({'assigned_to_me': 1}, 0)
        self.filter({'assigned_to_me': 0}, 5)

    def test_overdue(self):
        """Test "overdue" status."""
        self.filter({'overdue': True}, 0)
        self.filter({'overdue': False}, 5)

        # pick two orders that are still open (not cancelled or complete)
        for pk in [1, 4]:
            order = models.TransferOrder.objects.get(pk=pk)
            order.target_date = datetime.now().date() - timedelta(days=10)
            order.save()

        self.filter({'overdue': True}, 2)
        self.filter({'overdue': False}, 3)

    def test_transfer_order_detail(self):
        """Test the TransferOrder detail endpoint."""
        url = '/api/order/transfer-order/1/'

        response = self.get(url)

        data = response.data

        self.assertEqual(data['pk'], 1)

    def test_transfer_order_attachments(self):
        """Test the list endpoint for the Transfer Order Attachments."""
        url = reverse('api-attachment-list')

        # Filter by 'transferorder'
        self.get(
            url, data={'model_type': 'transferorder', 'model_id': 1}, expected_code=200
        )

    def test_transfer_order_operations(self):
        """Test that we can create / edit and delete a TransferOrder via the API."""
        n = models.TransferOrder.objects.count()

        url = reverse('api-transfer-order-list')

        # Initially we do not have "add" permission for the TransferOrder model,
        # so this POST request should return 403 (denied)
        response = self.post(
            url,
            {'reference': 'TO-43245', 'description': 'Transfer order'},
            expected_code=403,
        )

        self.assignRole('transfer_order.add')

        # Now we should be able to create a TransferOrder via the API
        response = self.post(
            url,
            {'reference': 'TO-12345', 'description': 'Transfer order'},
            expected_code=201,
        )

        # Check that the new order has been created
        self.assertEqual(models.TransferOrder.objects.count(), n + 1)

        # Grab the PK for the newly created TransferOrder
        pk = response.data['pk']

        # Basic checks against the newly created TransferOrder
        so = models.TransferOrder.objects.get(pk=pk)
        self.assertEqual(so.reference, 'TO-12345')
        self.assertEqual(so.created_by.username, 'testuser')

        # Try to create a TO with identical reference (should fail)
        response = self.post(
            url,
            {
                'customer': 4,
                'reference': 'TO-12345',
                'description': 'Another transfer order',
            },
            expected_code=400,
        )

        url = reverse('api-transfer-order-detail', kwargs={'pk': pk})

        # Extract detail info for the TransferOrder
        response = self.get(url)
        self.assertEqual(response.data['reference'], 'TO-12345')

        # Try to alter (edit) the TransferOrder
        # Initially try with an invalid reference field value
        response = self.patch(url, {'reference': 'TO-12345-a'}, expected_code=400)

        response = self.patch(url, {'reference': 'TO-12346'}, expected_code=200)

        # Reference should have changed
        self.assertEqual(response.data['reference'], 'TO-12346')

        # Now, let's try to delete this TransferOrder
        # Initially, we do not have the required permission
        response = self.delete(url, expected_code=403)

        self.assignRole('transfer_order.delete')

        response = self.delete(url, expected_code=204)

        # Check that the number of transfer orders has decreased
        self.assertEqual(models.TransferOrder.objects.count(), n)

        # And the resource should no longer be available
        response = self.get(url, expected_code=404)

    def test_transfer_order_create(self):
        """Test that we can create a new TransferOrder via the API."""
        self.assignRole('transfer_order.add')

        url = reverse('api-transfer-order-list')

        # Will fail due to invalid reference field
        response = self.post(
            url,
            {'reference': '1234566778', 'description': 'A test transfer order'},
            expected_code=400,
        )

        self.assertIn(
            'Reference must match required pattern', str(response.data['reference'])
        )

        self.post(
            url,
            {'reference': 'TO-12345', 'description': 'A better test transfer order'},
            expected_code=201,
        )

    def test_transfer_order_cancel(self):
        """Test API endpoint for cancelling a TransferOrder."""
        to = models.TransferOrder.objects.get(pk=1)

        self.assertEqual(to.status, TransferOrderStatus.PENDING)

        url = reverse('api-transfer-order-cancel', kwargs={'pk': to.pk})

        # Try to cancel, without permission ('view' only)
        self.clearRoles()
        self.assignRole('transfer_order.view')
        self.post(url, {}, expected_code=403)

        # The 'change' role is sufficient (the 'add' role is not required)
        self.assignRole('transfer_order.change')

        self.post(url, {}, expected_code=201)

        to.refresh_from_db()

        self.assertEqual(to.status, TransferOrderStatus.CANCELLED)

    def test_transfer_order_cancel_stale_instance_is_noop(self):
        """A second cancellation attempt with a stale order instance must be a no-op.

        Regression test: _action_cancel() checked 'can_cancel' (derived from
        'status') on the caller's (potentially stale) instance, so two concurrent
        cancellation requests could both run the cancellation side effects
        (duplicate CANCELLED events). The status is now re-read (under lock)
        from the database before the check.
        """
        to = models.TransferOrder.objects.get(pk=1)
        self.assertEqual(to.status, TransferOrderStatus.PENDING)

        # Two "concurrent" requests each hold their own instance of the order
        instance_a = models.TransferOrder.objects.get(pk=to.pk)
        instance_b = models.TransferOrder.objects.get(pk=to.pk)

        instance_a.cancel_order()

        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.CANCELLED)

        # The second (stale) instance still believes the order is PENDING -
        # cancellation must be skipped based on the database state
        self.assertEqual(instance_b.status, TransferOrderStatus.PENDING)

        with mock.patch('order.models.trigger_event') as trigger:
            with self.assertRaises(ValidationError):
                instance_b.cancel_order()
            trigger.assert_not_called()

        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.CANCELLED)

    def test_transfer_order_hold(self):
        """Test API endpoint for holdling a TransferOrder."""
        to = models.TransferOrder.objects.get(pk=1)

        self.assertEqual(to.status, TransferOrderStatus.PENDING)

        url = reverse('api-transfer-order-hold', kwargs={'pk': to.pk})

        # Try to hold, without permission ('view' only)
        self.clearRoles()
        self.assignRole('transfer_order.view')
        self.post(url, {}, expected_code=403)

        # The 'change' role is sufficient (the 'add' role is not required)
        self.assignRole('transfer_order.change')

        self.post(url, {}, expected_code=201)

        to.refresh_from_db()

        self.assertEqual(to.status, TransferOrderStatus.ON_HOLD)

    def test_transfer_order_calendar(self):
        """Test the calendar export endpoint."""
        # Create required transfer orders
        self.assignRole('transfer_order.add')

        for i in range(1, 9):
            self.post(
                reverse('api-transfer-order-list'),
                {
                    'reference': f'TO-1100000{i}',
                    'description': f'Calendar SO {i}',
                    'target_date': f'2024-12-{i:02d}',
                },
                expected_code=201,
            )

        # Cancel a few orders - these will not show in incomplete view below
        for to in models.TransferOrder.objects.filter(target_date__isnull=False):
            if to.reference in [
                'TO-11000006',
                'TO-11000007',
                'TO-11000008',
                'TO-11000009',
            ]:
                self.post(
                    reverse('api-transfer-order-cancel', kwargs={'pk': to.pk}),
                    expected_code=201,
                )

        url = reverse('api-po-so-calendar', kwargs={'ordertype': 'transfer-order'})

        # Test without completed orders
        response = self.get(url, expected_code=200, format=None)

        number_orders = len(
            models.TransferOrder.objects.filter(target_date__isnull=False).filter(
                status__lt=TransferOrderStatus.COMPLETE.value
            )
        )

        # Transform content to a Calendar object
        calendar = Calendar.from_ical(response.content)
        n_events = 0
        # Count number of events in calendar
        for component in calendar.walk():
            if component.name == 'VEVENT':
                n_events += 1

        self.assertGreaterEqual(n_events, 1)
        self.assertEqual(number_orders, n_events)

        # Test with completed orders
        response = self.get(
            url, data={'include_completed': 'True'}, expected_code=200, format=None
        )

        number_orders_incl_complete = len(
            models.TransferOrder.objects.filter(target_date__isnull=False)
        )
        self.assertGreater(number_orders_incl_complete, number_orders)

        # Transform content to a Calendar object
        calendar = Calendar.from_ical(response.content)
        n_events = 0
        # Count number of events in calendar
        for component in calendar.walk():
            if component.name == 'VEVENT':
                n_events += 1

        self.assertGreaterEqual(n_events, 1)
        self.assertEqual(number_orders_incl_complete, n_events)

    def test_transfer_order_calendar_no_permission(self):
        """Test that an authenticated user without transfer_order view permission is denied."""
        self.clearRoles()

        response = self.get(
            reverse('api-po-so-calendar', kwargs={'ordertype': 'transfer-order'}),
            expected_code=403,
            format=None,
        )

        resp_dict = response.json()
        self.assertEqual(
            resp_dict['detail'], 'You do not have permission to view this resource.'
        )

    def test_export(self):
        """Test we can export the TransferOrder list."""
        n = models.TransferOrder.objects.count()

        # Check there are some sales orders
        self.assertGreater(n, 0)

        # Download file, check we get a 200 response
        for fmt in ['csv', 'xlsx', 'tsv']:
            self.export_data(
                reverse('api-transfer-order-list'),
                export_format=fmt,
                decode=fmt == 'csv',
                expected_code=200,
                expected_fn=r'InvenTree_TransferOrder_.+',
            )

    def test_transfer_order_complete(self):
        """Tests for marking a TransferOrder as complete."""
        self.assignRole('transfer_order.add')
        destination = StockLocation.objects.first()
        # Let's create a TransferOrder
        to = models.TransferOrder.objects.create(
            reference='TO-12345', description='Test TO'
        )

        self.assertEqual(to.status, TransferOrderStatus.PENDING.value)

        # Create a line item
        part = Part.objects.exclude(virtual=True).first()

        line = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=10
        )

        # issue the order
        url = reverse('api-transfer-order-issue', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)
        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.ISSUED.value)

        # Allocate some stock
        item = StockItem.objects.create(
            part=part, quantity=100, location=None, batch='transfer-order-test'
        )
        short_allocation = models.TransferOrderAllocation.objects.create(
            quantity=5, line=line, item=item
        )

        # attempt to complete the order, but fail because there are incomplete allocations
        url = reverse('api-transfer-order-complete', kwargs={'pk': to.pk})
        response = self.post(url, {}, expected_code=400)
        self.assertIn('has incomplete allocations', str(response.data))
        # allocate more stock
        short_allocation.delete()
        models.TransferOrderAllocation.objects.create(quantity=10, line=line, item=item)

        # attempt to complete the order, but fail because there is no destination yet
        url = reverse('api-transfer-order-complete', kwargs={'pk': to.pk})
        response = self.post(url, {}, expected_code=400)
        self.assertIn('until a destination location is set', str(response.data))
        # add destination
        to.destination = destination
        to.save()

        # Ok, now we should be able to "complete" the transfer via the API
        url = reverse('api-transfer-order-complete', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)

        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.COMPLETE.value)
        self.assertIsNotNone(to.complete_date)

        # Now, let's try *again* (it should fail as the order is already complete)
        response = self.post(url, {}, expected_code=400)
        self.assertIn('Order is already complete', str(response.data))

        # Now, we make sure the affected stock was transferred to the correct location
        StockItem.objects.get(
            part=part, quantity=10, batch='transfer-order-test', location=destination
        )

    def test_transfer_order_consume(self):
        """Tests for marking a TransferOrder consume the stock it 'transfers'."""
        self.assignRole('transfer_order.add')
        destination = StockLocation.objects.first()
        # Let's create a TransferOrder
        to = models.TransferOrder.objects.create(
            reference='TO-12345',
            description='Test TO',
            consume=True,
            destination=destination,
        )

        self.assertEqual(to.status, TransferOrderStatus.PENDING.value)

        # Create a line item
        part = Part.objects.exclude(virtual=True).first()

        line = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=10
        )

        # issue the order
        url = reverse('api-transfer-order-issue', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)
        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.ISSUED.value)

        # Allocate some stock
        item = StockItem.objects.create(
            part=part, quantity=100, location=None, batch='transfer-order-test'
        )
        models.TransferOrderAllocation.objects.create(quantity=10, line=line, item=item)

        # Ok, now we should be able to "complete" the transfer via the API
        url = reverse('api-transfer-order-complete', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)

        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.COMPLETE.value)
        self.assertIsNotNone(to.complete_date)

        # Now, we make sure the affected stock was 'consumed', reducing available quantity
        item.refresh_from_db()
        self.assertEqual(item.quantity, 90)
        self.assertFalse(item.is_consumed)

        # The consumed quantity is retained as a separate item, consumed by the order
        consumed = to.get_consumed_stock().get()
        self.assertEqual(consumed.quantity, 10)
        self.assertEqual(consumed.parent, item)
        self.assertIsNone(consumed.location)
        self.assertFalse(consumed.in_stock)

        # The allocation is retained, and refers to the consumed item
        self.assertEqual(to.allocations().get().item, consumed)

        line.refresh_from_db()
        self.assertEqual(line.transferred, 10)

        # The consumer is available via the API
        self.assignRole('stock.view')
        response = self.get(
            reverse('api-stock-list'),
            {
                'consumed_by_model_type': 'transferorder',
                'consumed_by_model_id': to.pk,
                'consumed_by_detail': True,
            },
            expected_code=200,
        )
        self.assertEqual([row['pk'] for row in response.data], [consumed.pk])
        detail = response.data[0]['consumed_by_detail']
        self.assertEqual(detail['name'], to.reference)
        self.assertEqual(detail['url'], to.get_absolute_url())

        # and that it wasn't transferred to the destination
        with self.assertRaises(StockItem.DoesNotExist):
            StockItem.objects.get(
                part=part,
                quantity=10,
                batch='transfer-order-test',
                location=destination,
            )

    def test_transfer_order_depleted_allocation(self):
        """Completion handles allocations whose stock was reduced after allocation.

        Regression test: the 'transferred' quantity used to be incremented by the
        *allocated* quantity even when less (or no) stock was actually moved.
        """
        self.assignRole('transfer_order.add')
        destination = StockLocation.objects.first()

        to = models.TransferOrder.objects.create(
            reference='TO-54321', description='Test TO', destination=destination
        )

        part = Part.objects.exclude(virtual=True).first()

        line_a = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=10
        )
        line_b = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=10
        )

        url = reverse('api-transfer-order-issue', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)

        item_a = StockItem.objects.create(part=part, quantity=10, batch='to-reduced')
        item_b = StockItem.objects.create(part=part, quantity=10, batch='to-depleted')

        models.TransferOrderAllocation.objects.create(
            quantity=10, line=line_a, item=item_a
        )
        models.TransferOrderAllocation.objects.create(
            quantity=10, line=line_b, item=item_b
        )

        # Reduce the available stock *after* the allocations have been made
        item_a.quantity = 6
        item_a.save()

        item_b.quantity = 0
        item_b.save()

        url = reverse('api-transfer-order-complete', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)

        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.COMPLETE.value)

        # Only the quantity which was actually available has been transferred
        line_a.refresh_from_db()
        item_a.refresh_from_db()
        self.assertEqual(line_a.transferred, 6)
        self.assertEqual(item_a.location, destination)
        self.assertEqual(item_a.quantity, 6)

        # The depleted allocation was skipped, without error
        line_b.refresh_from_db()
        item_b.refresh_from_db()
        self.assertEqual(line_b.transferred, 0)
        self.assertIsNone(item_b.location)

    def test_transfer_order_consume_depleted_allocation(self):
        """Consume-type completion only records the quantity actually consumed."""
        self.assignRole('transfer_order.add')

        to = models.TransferOrder.objects.create(
            reference='TO-54322', description='Test TO', consume=True
        )

        part = Part.objects.exclude(virtual=True).first()

        line = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=10
        )

        url = reverse('api-transfer-order-issue', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)

        item = StockItem.objects.create(
            part=part, quantity=100, batch='to-consume', delete_on_deplete=True
        )

        models.TransferOrderAllocation.objects.create(quantity=10, line=line, item=item)

        # Reduce the available stock *after* the allocation has been made
        item.quantity = 4
        item.save()

        url = reverse('api-transfer-order-complete', kwargs={'pk': to.pk})
        self.post(url, {}, expected_code=201)

        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.COMPLETE.value)

        # Only the quantity which was actually available has been consumed
        line.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(line.transferred, 4)

        # The entire item is consumed by the order (and is not deleted)
        self.assertEqual(item.quantity, 4)
        self.assertEqual(item.consumed_by, to)

    def test_transfer_order_partial_allocation_stale_item_instance(self):
        """A partial allocation must not fail completion if stock is reduced concurrently.

        Regression test: transfer_quantity (and the choice between the "move" and
        "split" branches) was computed from self.item.quantity as cached in memory
        on the allocation instance. If the stock item's quantity was reduced by a
        concurrent operation after the allocation was loaded, the stale value could
        select the "split" branch when only a "move" of the entire (now-reduced)
        item is actually possible - causing splitStock() to reject the now-oversized
        split, and the whole order completion to fail. The stock item's row is now
        locked and its quantity refreshed before the branch is chosen.
        """
        self.assignRole('transfer_order.add')
        destination = StockLocation.objects.first()

        to = models.TransferOrder.objects.create(
            reference='TO-STALE-ITEM', description='Test TO', destination=destination
        )

        part = Part.objects.exclude(virtual=True).first()

        line = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=6
        )

        to.issue_order()

        item = StockItem.objects.create(part=part, quantity=10, batch='to-stale-item')

        # A partial allocation - less than the full stock item quantity
        allocation = models.TransferOrderAllocation.objects.create(
            quantity=6, line=line, item=item
        )

        # Load a second copy of the allocation, caching the item's original quantity
        stale_allocation = models.TransferOrderAllocation.objects.get(pk=allocation.pk)
        self.assertEqual(stale_allocation.item.quantity, 10)

        # Reduce the available stock *after* the stale copy was loaded
        # (simulating a concurrent stock adjustment)
        item.quantity = 4
        item.save()

        # Completing the (stale) allocation must not raise, and must transfer
        # only the quantity which is actually available
        stale_allocation.complete_allocation(None)

        item.refresh_from_db()
        line.refresh_from_db()

        self.assertEqual(item.location, destination)
        self.assertEqual(item.quantity, 4)
        self.assertEqual(line.transferred, 4)

    def test_transfer_order_complete_stale_instance(self):
        """A second completion attempt with a stale instance must be rejected.

        Regression test: _action_complete() only checked the *in-memory* status,
        so two concurrent completion requests (each holding its own instance of
        the order) could both observe status=ISSUED and each process every
        allocation - duplicating all stock movements and double-counting the
        'transferred' quantity. The status is now re-read (under lock) from the
        database before the allocations are processed.
        """
        self.assignRole('transfer_order.add')
        destination = StockLocation.objects.first()

        to = models.TransferOrder.objects.create(
            reference='TO-54323', description='Test TO', destination=destination
        )

        part = Part.objects.exclude(virtual=True).first()

        line = models.TransferOrderLineItem.objects.create(
            order=to, part=part, quantity=10
        )

        to.issue_order()
        to.refresh_from_db()
        self.assertEqual(to.status, TransferOrderStatus.ISSUED.value)

        item = StockItem.objects.create(part=part, quantity=10, batch='to-stale')
        models.TransferOrderAllocation.objects.create(quantity=10, line=line, item=item)

        # Two "concurrent" requests each hold their own instance of the order
        instance_a = models.TransferOrder.objects.get(pk=to.pk)
        instance_b = models.TransferOrder.objects.get(pk=to.pk)

        self.assertTrue(instance_a.complete_order(None))

        line.refresh_from_db()
        self.assertEqual(line.transferred, 10)

        # The second (stale) instance still believes the order is ISSUED,
        # but completion must be rejected based on the database state
        self.assertEqual(instance_b.status, TransferOrderStatus.ISSUED.value)

        with self.assertRaises(ValidationError) as err:
            instance_b.complete_order(None)

        self.assertIn('Transfer Order is already Complete', str(err.exception))

        # The transferred quantity has not been double-counted
        line.refresh_from_db()
        self.assertEqual(line.transferred, 10)

        # check that the wrong starting point also triggers an error
        instance_b.status = TransferOrderStatus.CANCELLED.value
        instance_b.save()
        with self.assertRaises(ValidationError) as err:
            instance_b.complete_order(None)
        self.assertIn(
            'Invalid transition on Transfer Order.status (source value should be 20, is 40)',
            str(err.exception),
        )

    def test_output_options(self):
        """Test the output options for the TransferOrder detail endpoint."""
        self.run_output_test(
            reverse('api-transfer-order-detail', kwargs={'pk': 1}),
            ['take_from_detail', 'destination_detail'],
        )


class TransferOrderLineItemTest(OrderTest):
    """Tests for the TransferOrderLineItem API."""

    LIST_URL = reverse('api-transfer-order-line-list')

    # adjust counts in asserts based on those created in setUpTestData
    # plus those in fixtures
    NUM_LINE_ITEMS_IN_FIXTURES = 2

    @classmethod
    def setUpTestData(cls):
        """Init routine for this unit test class."""
        super().setUpTestData()

        # List of 'transferrable' parts
        parts = Part.objects.exclude(virtual=True)

        lines = []

        # Create a bunch of TransferOrderLineItems for each order
        for idx, to in enumerate(models.TransferOrder.objects.all()):
            for part in parts:
                lines.append(
                    models.TransferOrderLineItem(
                        order=to,
                        part=part,
                        quantity=(idx + 1) * 5,
                        reference=f'Order {to.reference} - line {idx}',
                    )
                )

        # Bulk create
        models.TransferOrderLineItem.objects.bulk_create(lines)

        cls.url = reverse('api-transfer-order-line-list')

    def test_transfer_order_line_list(self):
        """Test list endpoint."""
        response = self.get(self.url, {}, expected_code=200)

        n = models.TransferOrderLineItem.objects.count()

        # We should have received *all* lines
        self.assertEqual(len(response.data), n)

        # List *all* lines, but paginate
        response = self.get(self.url, {'limit': 5}, expected_code=200)

        self.assertEqual(response.data['count'], n)
        self.assertEqual(len(response.data['results']), 5)

        n_orders = models.TransferOrder.objects.count()
        n_parts = Part.objects.exclude(virtual=True).count()

        # List by part
        # fixures add line items, avoid those here with [:3] for predictable counts
        for part in Part.objects.exclude(virtual=True)[:3]:
            response = self.get(self.url, {'part': part.pk, 'limit': 10})
            self.assertEqual(response.data['count'], n_orders)

        # List by order
        # fixures add line items, avoid those here with [:3] for predictable counts
        for order in models.TransferOrder.objects.all()[:3]:
            response = self.get(self.url, {'order': order.pk, 'limit': 10})
            # count of line items equal to number of parts because
            # we created a line item per part on each order in setUpTestData
            self.assertEqual(response.data['count'], n_parts)

        # Filter by 'completed' status
        self.filter({'completed': 1}, 1)
        self.filter({'completed': 0}, n - 1)

        # Filter by 'allocated' status
        self.filter({'allocated': 'true'}, 2)
        self.filter({'allocated': 'false'}, n - 2)

    def test_transfer_order_line_bulk_delete(self):
        """Test that we can bulk delete multiple TransferOrderLineItems via the API."""
        n = models.TransferOrderLineItem.objects.count()

        # Select lines from orders which are not completed (and thus not locked)
        items = list(
            models.TransferOrderLineItem.objects.exclude(
                order__status__in=TransferOrderStatusGroups.COMPLETE
            ).values_list('pk', flat=True)[:2]
        )

        # Deletion should fail without the correct role
        self.delete(self.url, {'items': items}, expected_code=403)

        self.assignRole('transfer_order.delete')

        self.delete(self.url, {'items': items}, expected_code=200)

        # We should have 2 less TransferOrderLineItems after deleting them
        self.assertEqual(models.TransferOrderLineItem.objects.count(), n - 2)

    def test_completed_order_locked(self):
        """Test that line items cannot be deleted from a completed TransferOrder."""
        self.assignRole('transfer_order.delete')

        set_global_setting(models.TransferOrder.UNLOCK_SETTING, False)

        order = models.TransferOrder.objects.filter(
            status=TransferOrderStatus.PENDING.value, lines__isnull=False
        ).first()
        assert order

        # Mark the order as complete
        order.status = TransferOrderStatus.COMPLETE.value
        order.save()

        n = order.lines.count()
        self.assertGreater(n, 1)

        line = order.lines.first()
        detail_url = reverse('api-transfer-order-line-detail', kwargs={'pk': line.pk})

        # Single deletion of a line item should fail
        self.delete(detail_url, expected_code=400)

        # Bulk deletion should also fail (and roll back atomically)
        items = list(order.lines.values_list('pk', flat=True))
        self.delete(self.url, {'items': items}, expected_code=400)

        self.assertEqual(order.lines.count(), n)

        # Unlocking completed orders should allow deletion again
        set_global_setting(models.TransferOrder.UNLOCK_SETTING, True)

        self.delete(detail_url, expected_code=204)
        self.assertEqual(order.lines.count(), n - 1)

    def test_transfer_order_line_allocated_filters(self):
        """Test filtering by allocation status for a TransferOrderLineItem."""
        self.assignRole('transfer_order.add')

        destination = StockLocation.objects.first()
        assert destination

        response = self.post(
            reverse('api-transfer-order-list'),
            {
                'reference': 'TO-12345',
                'description': 'Test Transfer Order',
                'destination': destination.pk,
            },
        )

        order_id = response.data['pk']
        order = models.TransferOrder.objects.get(pk=order_id)

        transfer_order_line_url = reverse('api-transfer-order-line-list')

        # Initially, there should be no line items against this order
        response = self.get(transfer_order_line_url, {'order': order_id})

        self.assertEqual(len(response.data), 0)

        parts = [25, 50, 100]

        # Let's create some new line items
        for part_id in parts:
            self.post(
                transfer_order_line_url,
                {'order': order_id, 'part': part_id, 'quantity': 10},
            )

        # Should be three items now
        response = self.get(transfer_order_line_url, {'order': order_id})

        self.assertEqual(len(response.data), 3)

        for item in response.data:
            # Check that the line item has been created
            self.assertEqual(item['order'], order_id)

            # Check that the line quantities are correct
            self.assertEqual(item['quantity'], 10)
            self.assertEqual(item['allocated'], 0)
            self.assertEqual(item['transferred'], 0)

        # Initial API filters should return no results
        self.filter({'order': order_id, 'allocated': 1}, 0)
        self.filter({'order': order_id, 'completed': 1}, 0)

        # issue the order
        order_issue_url = reverse('api-transfer-order-issue', kwargs={'pk': order.pk})
        self.post(order_issue_url, {}, expected_code=201)

        # Next, allocate stock against 2 line items
        for item in parts[:2]:
            p = Part.objects.get(pk=item)
            s = StockItem.objects.create(part=p, quantity=100)
            l = models.TransferOrderLineItem.objects.filter(order=order, part=p).first()
            assert l

            # Allocate against the API
            self.post(
                reverse('api-transfer-order-allocate', kwargs={'pk': order.pk}),
                {'items': [{'line_item': l.pk, 'stock_item': s.pk, 'quantity': 10}]},
            )

        # Filter by 'fully allocated' status
        self.filter({'order': order_id, 'allocated': 1}, 2)
        self.filter({'order': order_id, 'allocated': 0}, 1)

        self.filter({'order': order_id, 'completed': 1}, 0)
        self.filter({'order': order_id, 'completed': 0}, 3)

        # Finally, attempt to transfer this line item
        # we have incomplete allocations, so must specify arg
        self.post(
            reverse('api-transfer-order-complete', kwargs={'pk': order.pk}),
            {'accept_incomplete_allocation': 'true'},
        )

        # Filter by 'completed' status
        self.filter({'order': order_id, 'completed': 1}, 2)
        self.filter({'order': order_id, 'completed': 0}, 1)

    def test_output_options(self):
        """Test the various output options for the TransferOrderLineItem detail endpoint."""
        self.run_output_test(
            reverse('api-transfer-order-line-detail', kwargs={'pk': 1}),
            ['part_detail', 'order_detail'],
        )


class TransferOrderDownloadTest(OrderTest):
    """Unit tests for downloading TransferOrder data via the API endpoint."""

    def test_download_fail(self):
        """Test that downloading without the 'export' option fails."""
        url = reverse('api-transfer-order-list')

        response = self.export_data(url, export_plugin='no-plugin', expected_code=400)
        self.assertIn('is not a valid choice', str(response['export_plugin']))

    def test_download_xlsx(self):
        """Test xlsx file download."""
        url = reverse('api-transfer-order-list')

        # Download .xls file
        with self.export_data(
            url, export_format='xlsx', expected_code=200, decode=False
        ) as file:
            self.assertIsInstance(file, io.BytesIO)

    def test_download_csv(self):
        """Test that the list of transfer orders can be downloaded as a .csv file."""
        url = reverse('api-transfer-order-list')

        required_cols = [
            'Line Items',
            'Completed Lines',
            'ID',
            'Reference',
            'Order Status',
            'Description',
            'Project Code',
            'Responsible',
            'Consume Stock',
        ]

        excluded_cols = ['metadata']

        # Download .xls file
        with self.export_data(url, export_format='csv') as file:
            data = self.process_csv(
                file,
                required_cols=required_cols,
                excluded_cols=excluded_cols,
                required_rows=models.TransferOrder.objects.count(),
            )

            for line in data:
                order = models.TransferOrder.objects.get(pk=line['ID'])

                self.assertEqual(line['Description'], order.description)
                self.assertEqual(line['Order Status'], str(order.status))

        # Download only outstanding transfer orders
        with self.export_data(url, {'outstanding': True}, export_format='tsv') as file:
            self.process_csv(
                file,
                required_cols=required_cols,
                excluded_cols=excluded_cols,
                required_rows=models.TransferOrder.objects.filter(
                    status__in=TransferOrderStatusGroups.OPEN
                ).count(),
                delimiter='\t',
            )


class TransferOrderAllocateTest(OrderTest):
    """Unit tests for allocating stock items against a TransferOrder."""

    @classmethod
    def setUpTestData(cls):
        """Init routine for this unit test class."""
        super().setUpTestData()

    def setUp(self):
        """Init routines for this unit testing class."""
        super().setUp()

        self.assignRole('transfer_order.add')

        self.url = reverse('api-transfer-order-allocate', kwargs={'pk': 1})
        self.url_serialized = reverse(
            'api-transfer-order-allocate-serials', kwargs={'pk': 1}
        )

        self.order = models.TransferOrder.objects.get(pk=1)

        # Create some line items for this transfer order
        parts = Part.objects.exclude(virtual=True)

        for part in parts:
            # Create a new line item
            models.TransferOrderLineItem.objects.create(
                order=self.order, part=part, quantity=5
            )

            # Ensure we have stock!
            StockItem.objects.create(part=part, quantity=100)

        # Create a new shipment against this TransferOrder
        # self.shipment = models.TransferOrderShipment.objects.create(order=self.order)

    def test_invalid(self):
        """Test POST with invalid data."""
        # No data
        response = self.post(self.url, {}, expected_code=400)

        self.assertIn('This field is required', str(response.data['items']))

        # Test with a single line items
        line = self.order.lines.first()
        part = line.part

        # Valid stock_item, but quantity is invalid
        data = {
            'items': [
                {
                    'line_item': line.pk,
                    'stock_item': part.stock_items.last().pk,
                    'quantity': 0,
                }
            ]
        }

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Quantity must be positive', str(response.data['items']))

        # Valid stock item, too much quantity
        data['items'][0]['quantity'] = 250

        response = self.post(self.url, data, expected_code=400)

        self.assertIn('Available quantity (100) exceeded', str(response.data['items']))

    def test_allocate(self):
        """Test that the allocation endpoint acts as expected, when provided with valid data!"""
        # First, check that there are no line items allocated against this TransferOrder
        self.assertEqual(self.order.stock_allocations.count(), 0)

        data = {'items': []}

        for line in self.order.lines.all():
            for stock_item in line.part.stock_items.filter(quantity__gt=5):
                # Find a non-serialized stock item to allocate
                if not stock_item.serialized:
                    break

            # Fully-allocate each line
            data['items'].append({
                'line_item': line.pk,
                'stock_item': stock_item.pk,
                'quantity': 5,
            })

        self.post(self.url, data, expected_code=201)

        # There should have been 1 stock item allocated against each line item
        n_lines = self.order.lines.count()

        self.assertEqual(self.order.stock_allocations.count(), n_lines)

        for line in self.order.lines.all():
            self.assertEqual(line.allocations.count(), 1)

    def test_allocate_serials(self):
        """Test that the allocation endpoint acts as expected, when provided with serials."""
        self.assertEqual(self.order.stock_allocations.count(), 0)

        trackable_lines = self.order.lines.filter(part__trackable=True)
        for line in trackable_lines:
            stock_item = (
                line.part.stock_items
                .exclude(serial=None)
                .filter(StockItem.IN_STOCK_FILTER)
                .first()
            )

            # Allocate this serialized item to the transfer order
            data = {
                'line_item': line.pk,
                'quantity': 1,
                'serial_numbers': stock_item.serial,
            }

            self.post(self.url_serialized, data, expected_code=201)

        # There should have been 1 stock item allocated against each line item
        n_lines = trackable_lines.count()
        self.assertEqual(self.order.stock_allocations.count(), n_lines)

        for line in trackable_lines.all():
            self.assertEqual(line.allocations.count(), 1)

    def test_allocate_variant(self):
        """Test that the allocation endpoint acts as expected, when provided with variant."""
        # First, check that there are no line items allocated against this TransferOrder
        self.assertEqual(self.order.stock_allocations.count(), 0)

        data = {'items': []}

        def check_template(line_item):
            return line_item.part.is_template

        for line in filter(check_template, self.order.lines.all()):
            stock_item: Optional[StockItem] = None

            stock_item = None

            # Allocate a matching variant
            parts: list[Part] = (
                Part.objects
                .exclude(virtual=True)
                .exclude(is_template=True)
                .filter(variant_of=line.part.pk)
            )
            # if we don't have a matching variant, continue
            if not parts.exists():
                continue
            for part in parts:
                # ensure we have the quantity necessary to allocate
                if not part.stock_items.filter(quantity__gt=5).exists():
                    continue

                stock_item = part.stock_items.last()

                for item in part.stock_items.filter(quantity__gt=5):
                    if item.serialized:
                        continue

                    stock_item = item
                    break

                if stock_item is not None:
                    break

            if stock_item is None:
                raise self.fail('No stock item found for part')  # pragma: no cover

            # Fully-allocate each line
            data['items'].append({
                'line_item': line.pk,
                'stock_item': stock_item.pk,
                'quantity': 5,
            })

        self.post(self.url, data, expected_code=201)

        # At least one item should be allocated, and all should be variants
        self.assertGreater(self.order.stock_allocations.count(), 0)
        for allocation in self.order.stock_allocations.all():
            self.assertNotEqual(allocation.item.part.pk, allocation.line.part.pk)

    def test_output_options(self):
        """Test the various output options for the SalesOrderAllocation detail endpoint."""
        self.run_output_test(
            reverse('api-transfer-order-allocation-list'),
            ['part_detail', 'item_detail', 'order_detail', 'location_detail'],
            assert_subset=True,
        )


@skipUnlessDBFeature('has_select_for_update')
class TransferOrderSerialAllocateConcurrencyTest(TransactionTestCase):
    """Genuine cross-transaction regression test for serial-based transfer order allocation.

    Uses two real threads (each with its own database connection) to reproduce
    the reported race: two concurrent requests to allocate the *same* serial
    number (against two different TransferOrder line items) could both resolve
    and validate the serialized StockItem as available before either had
    committed its bulk_create - allocating the same physical unit twice.

    TransferOrderSerialAllocationSerializer.save() now locks each resolved
    StockItem (select_for_update, via StockItem.lock_quantity()) and
    re-validates its unallocated quantity under that lock before it is added
    to the batch that gets created, so only one of two concurrent requests for
    the same serial number may succeed.
    """

    fixtures = ['users']

    def setUp(self):
        """Create two TransferOrder lines which both request the same serial number."""
        super().setUp()

        self.part = Part.objects.create(
            name='Concurrency trackable part',
            description='Part for serial allocation concurrency test',
            trackable=True,
        )

        self.order_a = models.TransferOrder.objects.create(reference='TO-CONC-A')
        self.order_b = models.TransferOrder.objects.create(reference='TO-CONC-B')

        self.line_a = models.TransferOrderLineItem.objects.create(
            order=self.order_a, part=self.part, quantity=1
        )
        self.line_b = models.TransferOrderLineItem.objects.create(
            order=self.order_b, part=self.part, quantity=1
        )

        # Only a single physical unit exists for this serial number
        self.stock_item = StockItem.objects.create(
            part=self.part, quantity=1, serial='1'
        )

    def test_concurrent_allocation_does_not_duplicate_serial(self):
        """Two concurrent requests for the same serial number must not both succeed."""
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
                serializer = TransferOrderSerialAllocationSerializer(
                    data={
                        'line_item': line_item.pk,
                        'quantity': 1,
                        'serial_numbers': '1',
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

        # Exactly one request must have been rejected as unavailable
        self.assertEqual(sorted(results), ['ok', 'rejected'])

        # The serial number must only have been allocated once
        self.assertEqual(
            models.TransferOrderAllocation.objects.filter(item=self.stock_item).count(),
            1,
        )


class SalesOrderAutoAllocateAPITest(InvenTreeAPITestCase):
    """API integration tests for the SalesOrder auto-allocate endpoint."""

    fixtures = ['company', 'users']

    roles = ['sales_order.add', 'sales_order.change', 'sales_order.delete']

    @classmethod
    def setUpTestData(cls):
        """Create shared order, parts, locations and stock for all tests."""
        super().setUpTestData()

        cls.customer = Company.objects.create(
            name='Test Customer', is_customer=True, description=''
        )
        cls.part = Part.objects.create(
            name='AutoAlloc Part', salable=True, description=''
        )

        cls.loc_a = StockLocation.objects.create(name='Shelf A')
        cls.loc_b = StockLocation.objects.create(name='Shelf B')

    def _make_order(self, qty=50):
        """Create a fresh SalesOrder with one line item and one shipment."""
        order = models.SalesOrder.objects.create(
            customer=self.customer,
            reference=f'SO-TEST-{models.SalesOrder.objects.count()}',
        )
        line = SalesOrderLineItem.objects.create(
            order=order, part=self.part, quantity=qty
        )
        shipment = SalesOrderShipment.objects.create(order=order)
        return order, line, shipment

    def _url(self, pk):
        return reverse('api-so-auto-allocate', kwargs={'pk': pk})

    # ------------------------------------------------------------------
    # Permission and basic response tests
    # ------------------------------------------------------------------

    def test_requires_authentication(self):
        """POST without authentication returns 401."""
        self.client.logout()
        order, _, _ = self._make_order()
        self.post(self._url(order.pk), {}, expected_code=401)

    def test_basic_post_returns_200(self):
        """POST with defaults runs synchronously in tests and returns 200."""
        order, line, _ = self._make_order()
        StockItem.objects.create(part=self.part, quantity=100)

        response = self.post(self._url(order.pk), {}, expected_code=200)

        self.assertIn('task_id', response.data)
        self.assertTrue(response.data['complete'])
        self.assertTrue(response.data['success'])

        # Task ran synchronously — allocations are already committed
        self.assertTrue(line.is_fully_allocated())

    def test_invalid_order_pk_returns_404(self):
        """POST to a non-existent order pk returns 404."""
        self.post(self._url(999999), {}, expected_code=404)

    # ------------------------------------------------------------------
    # Field validation
    # ------------------------------------------------------------------

    def test_invalid_stock_sort_by_rejected(self):
        """An unrecognised stock_sort_by value is rejected with 400."""
        order, _, _ = self._make_order()
        self.post(
            self._url(order.pk),
            {'stock_sort_by': 'not_a_valid_sort'},
            expected_code=400,
        )

    def test_invalid_serialized_stock_rejected(self):
        """An unrecognised serialized_stock value is rejected with 400."""
        order, _, _ = self._make_order()
        self.post(self._url(order.pk), {'serialized_stock': 'maybe'}, expected_code=400)

    def test_shipment_from_another_order_rejected(self):
        """A shipment that belongs to a different order is rejected with 400."""
        order, _, _ = self._make_order()
        _other_order, _, other_shipment = self._make_order()

        self.post(
            self._url(order.pk), {'shipment': other_shipment.pk}, expected_code=400
        )

    def test_shipped_shipment_rejected(self):
        """A shipment that has already been marked as shipped is rejected with 400."""
        from datetime import date

        order, _, shipment = self._make_order()
        shipment.shipment_date = date.today()
        shipment.save()

        self.post(self._url(order.pk), {'shipment': shipment.pk}, expected_code=400)

    def test_line_items_from_another_order_rejected(self):
        """line_items belonging to a different order are rejected with 400."""
        order, _, _ = self._make_order()
        _, other_line, _ = self._make_order()

        self.post(
            self._url(order.pk), {'line_items': [other_line.pk]}, expected_code=400
        )

    # ------------------------------------------------------------------
    # Allocation behaviour
    # ------------------------------------------------------------------

    def test_allocates_available_stock(self):
        """Stock is allocated to the line item after a successful POST."""
        order, line, _ = self._make_order(qty=30)
        item = StockItem.objects.create(part=self.part, quantity=100)

        self.post(self._url(order.pk), {}, expected_code=200)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.item, item)
        self.assertEqual(allocation.quantity, 30)

    def test_line_items_subset_only_allocates_selected_lines(self):
        """When line_items is specified only those lines are allocated."""
        order = models.SalesOrder.objects.create(
            customer=self.customer,
            reference=f'SO-SUBSET-{models.SalesOrder.objects.count()}',
        )
        line_a = SalesOrderLineItem.objects.create(
            order=order, part=self.part, quantity=10
        )
        part_b = Part.objects.create(name='Part B', salable=True, description='')
        line_b = SalesOrderLineItem.objects.create(
            order=order, part=part_b, quantity=10
        )

        StockItem.objects.create(part=self.part, quantity=50)
        StockItem.objects.create(part=part_b, quantity=50)

        self.post(self._url(order.pk), {'line_items': [line_a.pk]}, expected_code=200)

        self.assertTrue(line_a.is_fully_allocated())
        self.assertFalse(line_b.is_fully_allocated())

    def test_serialized_stock_only(self):
        """serialized_stock='serialized' allocates only serialized items."""
        order, line, _ = self._make_order(qty=1)
        # Unserialized item
        StockItem.objects.create(part=self.part, quantity=50)
        # Serialized item
        serial_item = StockItem.objects.create(
            part=self.part, quantity=1, serial='SN-001'
        )

        self.post(
            self._url(order.pk), {'serialized_stock': 'serialized'}, expected_code=200
        )

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.item, serial_item)

    def test_unserialized_stock_only(self):
        """serialized_stock='unserialized' skips serialized items."""
        order, line, _ = self._make_order(qty=10)
        # Serialized items only
        for sn in range(10):
            StockItem.objects.create(part=self.part, quantity=1, serial=f'SN-{sn}')

        self.post(
            self._url(order.pk), {'serialized_stock': 'unserialized'}, expected_code=200
        )

        self.assertFalse(line.is_fully_allocated())
        self.assertEqual(SalesOrderAllocation.objects.filter(line=line).count(), 0)

    def test_stock_sort_by_quantity_asc(self):
        """stock_sort_by=QUANTITY_ASC consumes the smallest lot first."""
        order, line, _ = self._make_order(qty=15)
        small = StockItem.objects.create(part=self.part, quantity=5)
        StockItem.objects.create(part=self.part, quantity=100)

        self.post(
            self._url(order.pk),
            {
                'stock_sort_by': str(StockSortOrder.QUANTITY_ASC),
                'interchangeable': True,
            },
            expected_code=200,
        )

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(any(a.item == small and a.quantity == 5 for a in allocs))

    def test_stock_sort_by_quantity_desc(self):
        """stock_sort_by=QUANTITY_DESC consumes the largest lot first, covering the requirement in one allocation."""
        order, line, _ = self._make_order(qty=15)
        StockItem.objects.create(part=self.part, quantity=5)
        StockItem.objects.create(part=self.part, quantity=100)

        self.post(
            self._url(order.pk),
            {
                'stock_sort_by': str(StockSortOrder.QUANTITY_DESC),
                'interchangeable': True,
            },
            expected_code=200,
        )

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.quantity, 15)

    def test_location_filter(self):
        """Only stock within the specified location is used."""
        order, line, _ = self._make_order(qty=10)
        StockItem.objects.create(part=self.part, quantity=50, location=self.loc_a)
        StockItem.objects.create(part=self.part, quantity=50, location=self.loc_b)

        self.post(self._url(order.pk), {'location': self.loc_a.pk}, expected_code=200)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.item.location, self.loc_a)

    def test_exclude_location_filter(self):
        """Stock in the excluded location is not used."""
        order, line, _ = self._make_order(qty=10)
        StockItem.objects.create(part=self.part, quantity=50, location=self.loc_a)
        StockItem.objects.create(part=self.part, quantity=50, location=self.loc_b)

        self.post(
            self._url(order.pk), {'exclude_location': self.loc_a.pk}, expected_code=200
        )

        allocs = SalesOrderAllocation.objects.filter(line=line)
        assert allocs is not None
        self.assertEqual(allocs.count(), 1)
        allocation = allocs.first()
        assert allocation is not None
        self.assertEqual(allocation.item.location, self.loc_b)

    def test_shipment_assigned_to_allocations(self):
        """When a shipment is specified, all allocations are assigned to it."""
        order, line, shipment = self._make_order(qty=20)
        StockItem.objects.create(part=self.part, quantity=100)

        self.post(self._url(order.pk), {'shipment': shipment.pk}, expected_code=200)

        allocs = SalesOrderAllocation.objects.filter(line=line)
        self.assertTrue(allocs.exists())
        for alloc in allocs:
            self.assertEqual(alloc.shipment, shipment)

    def test_interchangeable_false_skips_split_stock(self):
        """With interchangeable=False, allocation is skipped when no single item covers the full quantity."""
        order, line, _ = self._make_order(qty=50)
        StockItem.objects.create(part=self.part, quantity=20)
        StockItem.objects.create(part=self.part, quantity=20)

        self.post(self._url(order.pk), {'interchangeable': False}, expected_code=200)

        self.assertFalse(line.is_fully_allocated())
        self.assertEqual(SalesOrderAllocation.objects.filter(line=line).count(), 0)


class SalesOrderAllocationBulkDeleteAPITest(InvenTreeAPITestCase):
    """API integration tests for bulk-delete of SalesOrderAllocation, verifying shipped allocations are protected."""

    fixtures = ['company', 'users']

    roles = ['sales_order.add', 'sales_order.change', 'sales_order.delete']

    @classmethod
    def setUpTestData(cls):
        """Create shared order, part and stock for all tests."""
        super().setUpTestData()

        cls.customer = models.Company.objects.create(
            name='BulkDelete Customer', is_customer=True, description=''
        )
        cls.part = Part.objects.create(
            name='BulkDelete Part', salable=True, description=''
        )

    def _make_order_with_allocations(self, n_unshipped=2, n_shipped=1):
        """Return (order, unshipped_allocations, shipped_allocations)."""
        order = models.SalesOrder.objects.create(
            customer=self.customer,
            reference=f'SO-BD-{models.SalesOrder.objects.count()}',
        )
        line = SalesOrderLineItem.objects.create(
            order=order, part=self.part, quantity=100
        )
        unshipped_shipment = models.SalesOrderShipment.objects.create(
            order=order, reference='1'
        )

        shipped_shipment = models.SalesOrderShipment.objects.create(
            order=order, reference='2'
        )
        shipped_shipment.shipment_date = date.today()
        shipped_shipment.save()

        unshipped = []
        for _ in range(n_unshipped):
            item = StockItem.objects.create(part=self.part, quantity=10)
            alloc = SalesOrderAllocation.objects.create(
                line=line, item=item, quantity=10, shipment=unshipped_shipment
            )
            unshipped.append(alloc)

        shipped = []
        for _ in range(n_shipped):
            item = StockItem.objects.create(part=self.part, quantity=10)
            alloc = SalesOrderAllocation.objects.create(
                line=line, item=item, quantity=10, shipment=shipped_shipment
            )
            shipped.append(alloc)

        return order, unshipped, shipped

    def _url(self):
        return reverse('api-so-allocation-list')

    # ------------------------------------------------------------------
    # Basic bulk-delete
    # ------------------------------------------------------------------

    def test_bulk_delete_unshipped_allocations(self):
        """Unshipped allocations can be bulk-deleted."""
        _, unshipped, _ = self._make_order_with_allocations(n_unshipped=2, n_shipped=0)
        ids = [a.pk for a in unshipped]

        self.delete(self._url(), {'items': ids}, expected_code=200)

        self.assertFalse(SalesOrderAllocation.objects.filter(pk__in=ids).exists())

    # ------------------------------------------------------------------
    # Shipped allocation protection
    # ------------------------------------------------------------------

    def test_shipped_allocations_are_not_deleted(self):
        """Shipped allocations are silently skipped when included in a bulk-delete request."""
        _, _, shipped = self._make_order_with_allocations(n_unshipped=0, n_shipped=2)
        ids = [a.pk for a in shipped]

        self.delete(self._url(), {'items': ids}, expected_code=200)

        # All shipped allocations should still exist
        self.assertEqual(SalesOrderAllocation.objects.filter(pk__in=ids).count(), 2)

    def test_mixed_delete_removes_only_unshipped(self):
        """A bulk-delete of mixed shipped/unshipped allocations removes only the unshipped ones."""
        _, unshipped, shipped = self._make_order_with_allocations(
            n_unshipped=2, n_shipped=2
        )
        all_ids = [a.pk for a in unshipped] + [a.pk for a in shipped]

        self.delete(self._url(), {'items': all_ids}, expected_code=200)

        # Unshipped should be gone
        for alloc in unshipped:
            self.assertFalse(SalesOrderAllocation.objects.filter(pk=alloc.pk).exists())

        # Shipped should remain
        shipped_ids = [a.pk for a in shipped]
        self.assertEqual(
            SalesOrderAllocation.objects.filter(pk__in=shipped_ids).count(), 2
        )


class OrderActionMissingPkTest(InvenTreeAPITestCase):
    """Regression tests for a class of bugs in the order-app action endpoints.

    Each order type's *ContextMixin looks up the target order in
    get_serializer_context(), but silently swallows a not-found result (needed so
    schema/OPTIONS introspection doesn't break). Without an explicit check
    elsewhere, a POST against a non-existent pk fell through to the action
    serializer's save(), which unconditionally reads self.context['order'] - an
    unhandled KeyError (HTTP 500) rather than a clean 404.

    Fixed by SalesOrderContextMixin/ReturnOrderContextMixin/TransferOrderContextMixin
    .create(), and (since PurchaseOrderViewSet's actions are plain ViewSet @action
    methods rather than CreateAPI subclasses) an explicit check at the top of each
    PurchaseOrderViewSet action method.
    """

    roles = [
        'purchase_order.add',
        'sales_order.add',
        'return_order.add',
        'transfer_order.add',
    ]

    def test_purchase_order_actions_404(self):
        """Each PurchaseOrderViewSet action should 404, not 500, for a bad pk.

        Note: PurchaseOrderViewSet.get_order() is a deliberate raw lookup rather
        than self.get_object() - the latter routes through
        ParameterListMixin.filter_queryset(), which assumes
        self.serializer_class.Meta.model exists. That's true for the default
        PurchaseOrderSerializer, but not for the plain-Serializer action classes
        used here, so self.get_object() would raise an unrelated AttributeError.
        """
        for url_name in [
            'api-po-hold',
            'api-po-cancel',
            'api-po-complete',
            'api-po-issue',
            'api-po-receive',
        ]:
            url = reverse(url_name, kwargs={'pk': 999999})
            self.post(url, {}, expected_code=404)

    def test_sales_order_actions_404(self):
        """Each SalesOrderContextMixin-based action should 404, not 500, for a bad pk."""
        for url_name in [
            'api-so-hold',
            'api-so-cancel',
            'api-so-issue',
            'api-so-complete',
            'api-so-allocate',
            'api-so-allocate-serials',
        ]:
            url = reverse(url_name, kwargs={'pk': 999999})
            self.post(url, {}, expected_code=404)

    def test_sales_order_auto_allocate_already_safe(self):
        """SalesOrderAutoAllocate overrides post() and already calls get_object() itself."""
        url = reverse('api-so-auto-allocate', kwargs={'pk': 999999})
        self.post(url, {}, expected_code=404)

    def test_return_order_actions_404(self):
        """Each ReturnOrderContextMixin-based action should 404, not 500, for a bad pk."""
        for url_name in [
            'api-return-order-cancel',
            'api-ro-hold',
            'api-return-order-complete',
            'api-return-order-issue',
            'api-return-order-receive',
        ]:
            url = reverse(url_name, kwargs={'pk': 999999})
            self.post(url, {}, expected_code=404)

    def test_transfer_order_actions_404(self):
        """Each TransferOrderContextMixin-based action should 404, not 500, for a bad pk."""
        for url_name in [
            'api-transfer-order-cancel',
            'api-transfer-order-hold',
            'api-transfer-order-complete',
            'api-transfer-order-issue',
            'api-transfer-order-allocate',
            'api-transfer-order-allocate-serials',
        ]:
            url = reverse(url_name, kwargs={'pk': 999999})
            self.post(url, {}, expected_code=404)


class OrderAllocationValidationTest(InvenTreeAPITestCase):
    """Unit tests for SalesOrderAllocation and TransferOrderAllocation validation."""

    fixtures = ['company', 'users', 'location']

    roles = [
        'sales_order.add',
        'sales_order.change',
        'transfer_order.add',
        'transfer_order.change',
    ]

    @classmethod
    def setUpTestData(cls):
        """Set up test data with base parts, variant parts, and unrelated parts."""
        super().setUpTestData()

        cls.customer = models.Company.objects.create(
            name='Alloc Customer', is_customer=True, description=''
        )
        cls.base_part = Part.objects.create(
            name='Base Widget', salable=True, is_template=True, description=''
        )
        cls.variant_part = Part.objects.create(
            name='Variant Widget A',
            salable=True,
            variant_of=cls.base_part,
            description='',
        )
        cls.base_part.refresh_from_db()
        cls.unrelated_part = Part.objects.create(
            name='Unrelated Gadget', salable=True, description=''
        )
        cls.trackable_part = Part.objects.create(
            name='Serialized Widget', salable=True, trackable=True, description=''
        )

        cls.location = StockLocation.objects.first()

    def _check_allocation_validation(
        self, order, line_model, alloc_model, serial, **alloc_kwargs
    ):
        """Exercise valid variant allocation and common invalid allocation cases."""
        line = line_model.objects.create(order=order, part=self.base_part, quantity=10)
        line_2 = line_model.objects.create(
            order=order, part=self.base_part, quantity=10
        )
        serial_line = line_model.objects.create(
            order=order, part=self.trackable_part, quantity=2
        )

        variant_stock = StockItem.objects.create(
            part=self.variant_part, quantity=10, location=self.location
        )
        unrelated_stock = StockItem.objects.create(
            part=self.unrelated_part, quantity=10, location=self.location
        )
        serial_stock = StockItem.objects.create(
            part=self.trackable_part, quantity=1, serial=serial, location=self.location
        )

        # Valid variant allocation succeeds
        valid = alloc_model(line=line, item=variant_stock, quantity=5, **alloc_kwargs)
        valid.full_clean()
        valid.save()

        invalid_cases = [
            ('unrelated part', line, unrelated_stock, 5),
            ('exceeds stock', line, variant_stock, 11),
            ('over-allocated', line_2, variant_stock, 6),
            ('zero quantity', line_2, variant_stock, 0),
            ('fractional serial', serial_line, serial_stock, 0.5),
        ]
        for label, target_line, stock_item, qty in invalid_cases:
            with self.subTest(case=label), self.assertRaises(ValidationError):
                alloc_model(
                    line=target_line, item=stock_item, quantity=qty, **alloc_kwargs
                ).full_clean()

    def test_sales_order_allocation_validation(self):
        """Test validation when allocating stock to a SalesOrder."""
        order = models.SalesOrder.objects.create(
            customer=self.customer, reference='SO-ALLOC-TEST-1'
        )
        shipment = models.SalesOrderShipment.objects.create(order=order, reference='1')
        self._check_allocation_validation(
            order,
            models.SalesOrderLineItem,
            models.SalesOrderAllocation,
            'SO-SER-1',
            shipment=shipment,
        )

    def test_transfer_order_allocation_validation(self):
        """Test validation when allocating stock to a TransferOrder."""
        dest_loc = StockLocation.objects.create(name='Dest Location')
        order = models.TransferOrder.objects.create(
            destination=dest_loc, reference='TO-ALLOC-TEST-1'
        )
        self._check_allocation_validation(
            order,
            models.TransferOrderLineItem,
            models.TransferOrderAllocation,
            'TO-SER-1',
        )
