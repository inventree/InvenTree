"""Unit tests for the SampleValidatorPlugin class."""

from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse

import build.models
import part.models
import stock.models
from InvenTree.unit_test import InvenTreeAPITestCase, InvenTreeTestCase
from plugin import registry


class SampleValidatorPluginTest(InvenTreeAPITestCase, InvenTreeTestCase):
    """Tests for the SampleValidatonPlugin class."""

    fixtures = ['part', 'category', 'location', 'build', 'stock']

    roles = ['part.view', 'build.view']

    def setUp(self):
        """Set up the test environment."""
        super().setUp()

        cat = part.models.PartCategory.objects.first()
        self.part = part.models.Part.objects.create(
            name='TestPart', category=cat, description='A test part', component=True
        )

        self.assembly = part.models.Part.objects.create(
            name='TestAssembly',
            category=cat,
            description='A test assembly',
            component=False,
            assembly=True,
        )

    def get_plugin(self):
        """Return the SampleValidatorPlugin instance."""
        return registry.get_plugin('validator', active=True)

    def enable_plugin(self, en: bool):
        """Enable or disable the SampleValidatorPlugin."""
        registry.set_plugin_state('validator', en)

    def test_validate_model_instance(self):
        """Test the validate_model_instance function."""
        # First, ensure that the plugin is disabled

        # Create a BomItem to run tests on
        # We need to refresh the part
        self.part.refresh_from_db()
        self.assembly.refresh_from_db()

        self.bom_item = part.models.BomItem.objects.create(
            part=self.assembly, sub_part=self.part, raw_amount=1, quantity=1
        )

        self.enable_plugin(False)

        plg = self.get_plugin()
        self.assertIsNone(plg)

        # Set the BomItem quantity to a non-integer value
        # This should pass, as the plugin is currently disabled
        self.bom_item.quantity = 3.14159
        self.bom_item.save()

        # Next, check that we can make a part instance description shorter
        prt = part.models.Part.objects.first()
        prt.description = prt.description[:-1]
        prt.save()

        # Now, enable the plugin
        self.enable_plugin(True)

        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        plg.set_setting('BOM_ITEM_INTEGER', True)

        self.bom_item.raw_amount = 3.14159
        with self.assertRaises(ValidationError):
            self.bom_item.save()

        # Now, disable the plugin setting
        plg.set_setting('BOM_ITEM_INTEGER', False)

        self.bom_item.set_quantity(3.14159)
        self.bom_item.save()

        # With the setting disabled, the description can still be shortened
        plg.set_setting('PREVENT_DESCRIPTION_SHORTENING', False)
        prt.description = prt.description[:-1]
        prt.save()

        # Test that we *cannot* set a part description to a shorter value
        plg.set_setting('PREVENT_DESCRIPTION_SHORTENING', True)
        prt.description = prt.description[:-1]
        with self.assertRaises(ValidationError):
            prt.save()

        plg.set_setting('PREVENT_DESCRIPTION_SHORTENING', False)
        self.enable_plugin(False)

    def test_validate_part_name(self):
        """Test the validate_part_name function."""
        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        # Set the part description short
        self.part.description = 'x'

        # The rule is disabled by default
        plg.set_setting('PART_NAME_SHORTER_THAN_DESCRIPTION', False)
        self.part.save()

        plg.set_setting('PART_NAME_SHORTER_THAN_DESCRIPTION', True)

        with self.assertRaises(ValidationError):
            self.part.save()

        plg.set_setting('PART_NAME_SHORTER_THAN_DESCRIPTION', False)
        self.enable_plugin(False)
        self.part.save()

    def test_illegal_part_chars(self):
        """Test the ILLEGAL_PART_CHARS setting."""
        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        # No illegal characters by default
        self.part.name = 'Test Part (assembled)'
        self.part.save()

        plg.set_setting('ILLEGAL_PART_CHARS', '()')

        with self.assertRaises(ValidationError):
            self.part.save()

        plg.set_setting('ILLEGAL_PART_CHARS', '')
        self.enable_plugin(False)

    def test_default_settings(self):
        """With default settings, the plugin does not reject or alter anything.

        This allows the plugin to be safely activated on a shared (test) server.
        """
        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        # Part with a name longer than the description, and "illegal" characters
        self.part.name = 'A long part name (with brackets) & symbols!'
        self.part.description = 'x'
        self.part.save()

        # Shorten the description
        self.part.description = ''
        self.part.save()

        # Batch codes and serial numbers are not restricted
        plg.validate_batch_code('X123', None)
        plg.validate_serial_number('10', self.part)

        # Default serial number incrementing and batch code generation is used
        self.assertIsNone(plg.increment_serial_number('9'))
        self.assertIsNone(plg.generate_batch_code())

        self.enable_plugin(False)

    def test_serial_multiple_of_5(self):
        """Test the SERIAL_SKIP_MULTIPLE_OF_5 setting."""
        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        plg.set_setting('SERIAL_SKIP_MULTIPLE_OF_5', True)

        with self.assertRaises(ValidationError):
            plg.validate_serial_number('10', self.part)

        plg.validate_serial_number('11', self.part)
        plg.validate_serial_number('ABC', self.part)

        self.assertEqual(plg.increment_serial_number('9'), '11')
        self.assertEqual(plg.increment_serial_number('11'), '12')
        self.assertIsNone(plg.increment_serial_number('ABC'))

        plg.set_setting('SERIAL_SKIP_MULTIPLE_OF_5', False)
        self.enable_plugin(False)

    def test_validate_ipn(self):
        """Test the validate_ipn function."""
        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        self.part.IPN = 'LMNOP'
        plg.set_setting('IPN_MUST_CONTAIN_Q', False)
        self.part.save()

        plg.set_setting('IPN_MUST_CONTAIN_Q', True)

        with self.assertRaises(ValidationError):
            self.part.save()

        self.part.IPN = 'LMNOPQ'

        self.part.save()

    def test_get_current_user(self):
        """Test the get_current_user helper method."""
        from django.contrib.auth.models import AnonymousUser
        from django.test import RequestFactory

        from InvenTree.context import current_request

        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        # No request context (e.g. background task)
        self.assertIsNone(plg.get_current_user())

        request = RequestFactory().get('/')

        # Unauthenticated request
        request.user = AnonymousUser()

        with current_request(request):
            self.assertIsNone(plg.get_current_user())

        # Authenticated request
        request.user = self.user

        with current_request(request):
            self.assertEqual(plg.get_current_user(), self.user)

        # Context is cleared after the request
        self.assertIsNone(plg.get_current_user())

    def test_ipn_change_staff_only(self):
        """Test validation which depends on the current user."""
        self.assignRole('part.change')

        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        url = reverse('api-part-detail', kwargs={'pk': self.part.pk})

        # Setting disabled - any user can change the IPN
        plg.set_setting('IPN_CHANGE_STAFF_ONLY', False)
        self.user.is_staff = False
        self.user.save()

        self.patch(url, {'IPN': 'IPN-001'}, expected_code=200)

        plg.set_setting('IPN_CHANGE_STAFF_ONLY', True)

        # Non-staff user cannot change the IPN
        response = self.patch(url, {'IPN': 'IPN-002'}, expected_code=400)
        self.assertIn('Only staff users can change the IPN', str(response.data))

        # Other fields can still be edited
        self.patch(url, {'description': 'A longer test part'}, expected_code=200)

        # The current user does not depend on the audit log middleware
        middleware = [
            m
            for m in settings.MIDDLEWARE
            if m != 'audit.middleware.InvenTreeAuditlogMiddleware'
        ]

        with override_settings(MIDDLEWARE=middleware):
            self.patch(url, {'IPN': 'IPN-002'}, expected_code=400)

        # Staff user can change the IPN
        self.user.is_staff = True
        self.user.save()

        response = self.patch(url, {'IPN': 'IPN-003'}, expected_code=200)
        self.assertEqual(response.data['IPN'], 'IPN-003')

        # Outside of a request, there is no user - the change is rejected
        self.part.refresh_from_db()
        self.part.IPN = 'IPN-004'

        with self.assertRaises(ValidationError):
            self.part.save()

        # Setting disabled - change is allowed again
        plg.set_setting('IPN_CHANGE_STAFF_ONLY', False)
        self.part.save()

    def test_validate_serial_number_unique(self):
        """A plugin which accepts a serial number does not bypass the uniqueness check."""
        self.part.trackable = True
        self.part.save()

        stock.models.StockItem.objects.create(part=self.part, quantity=1, serial='123')

        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        with patch.object(plg, 'validate_serial_number', return_value=True) as mock:
            # A duplicate serial number is still rejected
            self.assertFalse(self.part.validate_serial_number('123'))

            with self.assertRaises(ValidationError):
                self.part.validate_serial_number('123', raise_error=True)

            item = stock.models.StockItem(part=self.part, quantity=1, serial='123')

            with self.assertRaises(ValidationError):
                item.save()

            # A unique serial number is accepted
            self.assertTrue(self.part.validate_serial_number('456'))

            self.assertTrue(mock.called)

        self.enable_plugin(False)

    def test_validate_generate_batch_code(self):
        """Test the generate_batch_code function."""
        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)
        plg.set_setting('SAMPLE_BATCH_CODE', True)

        code = plg.generate_batch_code()
        self.assertIsInstance(code, str)
        self.assertTrue(code.startswith('SAMPLE-BATCH'))

    def test_api_batch(self):
        """Test the batch code validation API."""
        self.enable_plugin(True)
        self.get_plugin().set_setting('SAMPLE_BATCH_CODE', True)
        url = reverse('api-generate-batch-code')

        response = self.post(url)
        self.assertIn('batch_code', response.data)
        self.assertTrue(response.data['batch_code'].startswith('SAMPLE-BATCH'))

        # Use part code
        part_itm = part.models.Part.objects.first()
        response = self.post(url, {'part': part_itm.pk})
        self.assertIn('batch_code', response.data)
        self.assertTrue(
            response.data['batch_code'].startswith(part_itm.name + '-SAMPLE-BATCH')
        )

        # Use build_order
        build_itm = build.models.Build.objects.first()
        response = self.post(url, {'build_order': build_itm.pk})
        self.assertIn('batch_code', response.data)
        self.assertTrue(
            response.data['batch_code'].startswith(
                build_itm.reference + '-SAMPLE-BATCH'
            )
        )

    def test_field_error_formats(self):
        """Field validation hooks may raise a ValidationError in any form (regression test).

        Previously, the core code read 'exc.message', which only exists for a
        ValidationError with a single message - a list or dict error caused a 500.
        """
        from InvenTree.exceptions import field_validation_error

        self.enable_plugin(True)
        plg = self.get_plugin()
        self.assertIsNotNone(plg)

        errors = [
            # A single message, with parameters
            (
                ValidationError('Invalid value: %(value)s', params={'value': 'X'}),
                ['Invalid value: X'],
            ),
            # A list of messages
            (
                ValidationError(['First error', 'Second error']),
                ['First error', 'Second error'],
            ),
            # A dict of field errors
            (
                ValidationError({'other': 'Dict error', 'more': ['Another']}),
                ['Dict error', 'Another'],
            ),
        ]

        for error, expected in errors:
            # The helper reports all messages against the requested field
            self.assertEqual(
                field_validation_error(error, 'name').message_dict, {'name': expected}
            )

            # Part name
            with patch.object(type(plg), 'validate_part_name', side_effect=error):
                with self.assertRaises(ValidationError) as cm:
                    self.part.validate_name()
                self.assertEqual(cm.exception.message_dict, {'name': expected})

            # Part IPN
            with patch.object(type(plg), 'validate_part_ipn', side_effect=error):
                with self.assertRaises(ValidationError) as cm:
                    self.part.validate_ipn()
                self.assertEqual(cm.exception.message_dict, {'IPN': expected})

            item = stock.models.StockItem(part=self.part, quantity=1, batch='B-001')

            # Batch code
            with patch.object(type(plg), 'validate_batch_code', side_effect=error):
                with self.assertRaises(ValidationError) as cm:
                    item.validate_batch_code()
                self.assertEqual(cm.exception.message_dict, {'batch': expected})

            # Serial number
            item.serial = 'SN-001'
            with patch.object(type(plg), 'validate_serial_number', side_effect=error):
                with self.assertRaises(ValidationError) as cm:
                    item.validate_unique()
                self.assertEqual(cm.exception.message_dict, {'serial': expected})

        self.enable_plugin(False)
