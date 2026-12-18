"""Tests for mechanisms in common."""

import io
import json
import os
import time
import uuid
from datetime import timedelta
from http import HTTPStatus
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import Client, TestCase, TransactionTestCase, skipUnlessDBFeature
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone

from PIL import Image

import common.validators
from common.notifications import trigger_notification
from common.settings import get_global_setting, set_global_setting
from InvenTree.helpers import str2bool
from InvenTree.unit_test import (
    AdminTestCase,
    InvenTreeAPITestCase,
    InvenTreeTestCase,
    PluginMixin,
    addUserPermission,
)
from part.models import Part
from plugin import registry

from .api import WebhookView
from .models import (
    Attachment,
    CustomUnit,
    InvenTreeCustomUserStateModel,
    InvenTreeSetting,
    InvenTreeUserSetting,
    Note,
    NotesImage,
    NotificationEntry,
    NotificationMessage,
    ParameterTemplate,
    ProjectCode,
    Reference,
    ReferenceSource,
    SelectionList,
    SelectionListEntry,
    WebhookEndpoint,
    WebhookMessage,
)
from .tasks import delete_old_notes_images

CONTENT_TYPE_JSON = 'application/json'


class AttachmentTest(InvenTreeAPITestCase):
    """Unit tests for the 'Attachment' model."""

    fixtures = ['part', 'category', 'location']

    def generate_file(self, fn: str):
        """Generate an attachment file object."""
        file_object = io.StringIO('Some dummy data')
        file_object.seek(0)

        return ContentFile(file_object.getvalue(), fn)

    def test_filename_validation(self):
        """Test that the filename validation works as expected.

        The django file-upload mechanism should sanitize filenames correctly.
        """
        part = Part.objects.first()

        filenames = {
            'test.txt': 'test.txt',
            'r####at.mp4': 'rat.mp4',
            '../../../win32.dll': 'win32.dll',
            'ABC!@#$%^&&&&&&&)-XYZ-(**&&&\\/QqQ.sqlite': 'QqQ.sqlite',
            '/var/log/inventree.log': 'inventree.log',
            'c:\\Users\\admin\\passwd.txt': 'cUsersadminpasswd.txt',
            '8&&&8.txt': '88.txt',
        }

        for fn, expected in filenames.items():
            expected_path = f'attachments/part/{part.pk}/{expected}'
            # Remove the file if it already exists (i.e. from a previous test run)
            if default_storage.exists(expected_path):
                default_storage.delete(expected_path)

            attachment = Attachment.objects.create(
                attachment=self.generate_file(fn),
                comment=f'Testing filename: {fn}',
                model_type='part',
                model_id=part.pk,
            )

            self.assertEqual(attachment.attachment.name, expected_path)
            self.assertEqual(attachment.file_size, 15)

        self.assertEqual(part.attachments.count(), len(filenames.keys()))

        # Delete any attachments after the test is completed
        for attachment in part.attachments.all():
            path = attachment.attachment.name
            attachment.delete()

            # Remove uploaded files to prevent them sticking around
            if default_storage.exists(path):
                default_storage.delete(path)

        self.assertEqual(
            Attachment.objects.filter(model_type='part', model_id=part.pk).count(), 0
        )

    def test_mixin(self):
        """Test that the mixin class works as expected."""
        part = Part.objects.first()

        self.assertEqual(part.attachments.count(), 0)

        part.create_attachment(
            attachment=self.generate_file('test.txt'), comment='Hello world'
        )

        self.assertEqual(part.attachments.count(), 1)

        attachment = part.attachments.first()

        self.assertEqual(attachment.comment, 'Hello world')
        self.assertIn(f'attachments/part/{part.pk}/test', attachment.attachment.name)

    def test_upload_via_api(self):
        """Test that we can upload attachments via the API."""
        part = Part.objects.first()
        url = reverse('api-attachment-list')

        data = {
            'model_type': 'part',
            'model_id': part.pk,
            'link': 'https://www.google.com',
            'comment': 'Some appropriate comment',
        }

        # Start without appropriate permissions
        # User must have 'part.change' to upload an attachment against a Part instance
        self.logout()
        self.user.is_staff = False
        self.user.is_superuser = False
        self.user.save()
        self.clearRoles()

        # Check without login (401)
        response = self.post(url, data, expected_code=401)

        self.login()

        response = self.post(url, data, expected_code=403)

        self.assertIn(
            'User does not have permission to create or edit attachments for this model',
            str(response.data['detail']),
        )

        # Add the required permission
        self.assignRole('part.change')

        # Upload should now work!
        response = self.post(url, data, expected_code=201)

        pk = response.data['pk']

        # Edit the attachment via API
        response = self.patch(
            reverse('api-attachment-detail', kwargs={'pk': pk}),
            {'comment': 'New comment'},
            expected_code=200,
        )

        self.assertEqual(response.data['comment'], 'New comment')

        attachment = Attachment.objects.get(pk=pk)
        self.assertEqual(attachment.comment, 'New comment')

        # And check that we cannot edit the attachment without the correct permissions
        self.clearRoles()

        self.patch(
            reverse('api-attachment-detail', kwargs={'pk': pk}),
            {'comment': 'New comment 2'},
            expected_code=403,
        )

        # Try to delete the attachment via API (should fail)
        attachment = part.attachments.first()
        url = reverse('api-attachment-detail', kwargs={'pk': attachment.pk})
        response = self.delete(url, expected_code=403)
        self.assertIn(
            'User does not have permission to delete this attachment',
            str(response.data['detail']),
        )

        # Assign 'delete' permission to 'part' model
        self.assignRole('part.delete')
        self.delete(url, expected_code=204)

    def test_fully_qualified_url(self):
        """Test that the fully qualified URL is returned correctly."""
        part = Part.objects.first()

        attachment = Attachment.objects.create(
            attachment=self.generate_file('test.txt'),
            comment='Testing filename: test.txt',
            model_type='part',
            model_id=part.pk,
        )

        url = attachment.fully_qualified_url()
        self.assertIs(type(url), str)
        self.assertIn(f'/media/attachments/part/{part.pk}/test', url)

    def test_generate_thumbnail_location(self):
        """Test that a generated thumbnail is stored alongside its attachment file.

        Regression test: thumbnails were previously saved to the top-level media
        root, rather than in the same directory as the attachment they belong to.
        """
        part = Part.objects.first()

        # Build a minimal valid PNG in memory
        img_obj = Image.new('RGB', (10, 10), color='blue')
        with io.BytesIO() as buf:
            img_obj.save(buf, format='PNG')
            png_bytes = buf.getvalue()

        attachment = Attachment.objects.create(
            attachment=ContentFile(png_bytes, 'thumbnail_location.png'),
            comment='Testing thumbnail location',
            model_type='part',
            model_id=part.pk,
        )

        # The 'create' call offloads a task which generates the thumbnail synchronously
        # (as no worker is running in the test environment), on a *separate* model
        # instance - refresh from the DB to pick up those changes
        attachment.refresh_from_db()

        self.assertTrue(attachment.is_image)
        self.assertTrue(attachment.thumbnail)
        self.assertTrue(default_storage.exists(attachment.thumbnail.name))

        attachment_dir = os.path.dirname(attachment.attachment.name)
        thumbnail_dir = os.path.dirname(attachment.thumbnail.name)

        self.assertEqual(attachment_dir, thumbnail_dir)
        self.assertEqual(
            os.path.basename(attachment.thumbnail.name),
            f'thumb_{os.path.basename(attachment.attachment.name)}',
        )

        # Cleanup uploaded files to prevent them sticking around
        attachment_path = attachment.attachment.name
        thumbnail_path = attachment.thumbnail.name
        attachment.delete()

        for path in (attachment_path, thumbnail_path):
            if default_storage.exists(path):
                default_storage.delete(path)

    def test_str_representation(self):
        """Test the __str__ method of the Attachment model.

        - If a file is attached, the string representation should be the file basename.
        - If only a link is provided (no file), the string representation should be the link.
        - If neither is set, fall back to the default django representation.
        """
        part = Part.objects.first()

        # Case 1: Attachment has an uploaded file - string is the file basename
        attachment = Attachment.objects.create(
            attachment=self.generate_file('test.txt'),
            comment='File attachment',
            model_type='part',
            model_id=part.pk,
        )

        self.assertTrue(str(attachment).startswith('test'))
        self.assertTrue(str(attachment).endswith('.txt'))
        self.assertEqual(str(attachment), os.path.basename(attachment.attachment.name))

        # Case 2: Attachment has only a link (no uploaded file) - string is the link
        link = 'https://www.example.org'
        attachment = Attachment.objects.create(
            link=link, comment='Link attachment', model_type='part', model_id=part.pk
        )

        self.assertEqual(str(attachment), link)

        # Case 3: Attachment has neither a file nor a link set
        # (bypass 'save' to skip the validation which requires one of these fields)
        attachment = Attachment(
            comment='Empty attachment', model_type='part', model_id=part.pk
        )

        self.assertFalse(attachment.attachment)
        self.assertFalse(attachment.link)
        self.assertEqual(str(attachment), super(Attachment, attachment).__str__())
        self.assertEqual(str(attachment), f'Attachment object ({attachment.pk})')


class SettingsTest(InvenTreeTestCase):
    """Tests for the 'settings' model."""

    fixtures = ['settings']

    def test_settings_objects(self):
        """Test fixture loading and lookup for settings."""
        # There should be two settings objects in the database
        settings = InvenTreeSetting.objects.all()

        self.assertGreaterEqual(settings.count(), 2)

        instance_name = InvenTreeSetting.objects.get(pk=1)
        self.assertEqual(instance_name.key, 'INVENTREE_INSTANCE')
        self.assertEqual(instance_name.value, 'My very first InvenTree Instance')

        # Check object lookup (case insensitive)
        self.assertEqual(
            InvenTreeSetting.get_setting_object('iNvEnTrEE_inSTanCE').pk, 1
        )

    def test_settings_functions(self):
        """Test settings functions and properties."""
        # define settings to check
        instance_ref = 'INVENTREE_INSTANCE'
        instance_obj = InvenTreeSetting.get_setting_object(instance_ref, cache=False)

        stale_ref = 'STOCK_STALE_DAYS'
        stale_days = InvenTreeSetting.get_setting_object(stale_ref, cache=False)

        report_size_obj = InvenTreeSetting.get_setting_object(
            'REPORT_DEFAULT_PAGE_SIZE'
        )

        # check settings base fields
        self.assertEqual(instance_obj.name, 'Server Instance Name')
        self.assertEqual(
            instance_obj.get_setting_name(instance_ref), 'Server Instance Name'
        )
        self.assertEqual(
            instance_obj.description, 'String descriptor for the server instance'
        )
        self.assertEqual(
            instance_obj.get_setting_description(instance_ref),
            'String descriptor for the server instance',
        )

        # check units
        self.assertEqual(instance_obj.units, '')
        self.assertEqual(instance_obj.get_setting_units(instance_ref), '')
        self.assertEqual(instance_obj.get_setting_units(stale_ref), 'days')

        # check as_choice
        self.assertEqual(instance_obj.as_choice(), 'My very first InvenTree Instance')
        self.assertEqual(report_size_obj.as_choice(), 'A4')

        # check is_choice
        self.assertEqual(instance_obj.is_choice(), False)
        self.assertEqual(report_size_obj.is_choice(), True)

        # check setting_type
        self.assertEqual(instance_obj.setting_type(), 'string')
        self.assertEqual(stale_days.setting_type(), 'integer')

        # check as_int
        self.assertEqual(stale_days.as_int(), 0)
        self.assertEqual(
            instance_obj.as_int(), 'InvenTree'
        )  # not an int -> return default

        # check to_native_value
        self.assertEqual(stale_days.to_native_value(), 0)

    def test_allValues(self):
        """Make sure that the allValues functions returns correctly."""
        # define testing settings

        # check a few keys
        result = InvenTreeSetting.allValues()
        self.assertIn('INVENTREE_INSTANCE', result)
        self.assertIn('PART_COPY_TESTS', result)
        self.assertIn('STOCK_ENABLE_EXPIRY', result)
        self.assertIn('SIGNUP_GROUP', result)
        self.assertIn('SERVER_RESTART_REQUIRED', result)

        result = InvenTreeSetting.allValues(exclude_hidden=True)
        self.assertNotIn('SERVER_RESTART_REQUIRED', result)

    def test_all_settings(self):
        """Make sure that the all_settings function returns correctly."""
        result = InvenTreeSetting.all_settings()
        self.assertIn('INVENTREE_INSTANCE', result)
        self.assertIsInstance(result['INVENTREE_INSTANCE'], InvenTreeSetting)

    @mock.patch('common.models.InvenTreeSetting.get_setting_definition')
    def test_check_all_settings(self, get_setting_definition):
        """Make sure that the check_all_settings function returns correctly."""
        # define partial schema
        settings_definition = {
            'AB': {  # key that's has not already been accessed
                'required': True
            },
            'CD': {'required': True, 'protected': True},
            'EF': {},
        }

        def mocked(key, **kwargs):
            return settings_definition.get(key, {})

        get_setting_definition.side_effect = mocked

        self.assertEqual(
            InvenTreeSetting.check_all_settings(
                settings_definition=settings_definition
            ),
            (False, ['AB', 'CD']),
        )
        InvenTreeSetting.set_setting('AB', 'hello', self.user)
        InvenTreeSetting.set_setting('CD', 'world', self.user)
        self.assertEqual(InvenTreeSetting.check_all_settings(), (True, []))

    @mock.patch('common.models.InvenTreeSetting.get_setting_definition')
    def test_settings_validator(self, get_setting_definition):
        """Make sure that the validator function gets called on set setting."""

        def validator(x):
            if x == 'hello':
                return x

            raise ValidationError(f'{x} is not valid')

        mock_validator = mock.Mock(side_effect=validator)

        # define partial schema
        settings_definition = {
            'AB': {  # key that's has not already been accessed
                'validator': mock_validator
            }
        }

        def mocked(key, **kwargs):
            return settings_definition.get(key, {})

        get_setting_definition.side_effect = mocked

        InvenTreeSetting.set_setting('AB', 'hello', self.user)
        mock_validator.assert_called_with('hello')

        with self.assertRaises(ValidationError):
            InvenTreeSetting.set_setting('AB', 'world', self.user)
        mock_validator.assert_called_with('world')

    def run_settings_check(self, key, setting):
        """Test that all settings are valid.

        - Ensure that a name is set and that it is translated
        - Ensure that a description is set
        - Ensure that every setting key is valid
        - Ensure that a validator is supplied
        """
        self.assertIs(type(setting), dict)

        name = setting.get('name', None)

        self.assertIsNotNone(name)
        self.assertIn('django.utils.functional.lazy', str(type(name)))

        description = setting.get('description', None)

        self.assertIsNotNone(description)
        self.assertIn('django.utils.functional.lazy', str(type(description)))

        if key != key.upper():
            raise ValueError(
                f"Setting key '{key}' is not uppercase"
            )  # pragma: no cover

        # Check that only allowed keys are provided
        allowed_keys = [
            'name',
            'description',
            'default',
            'validator',
            'hidden',
            'choices',
            'units',
            'model',
            'model_filters',
            'requires_restart',
            'after_save',
            'before_save',
            'confirm',
            'confirm_text',
            'flags',
        ]

        for k in setting:
            self.assertIn(k, allowed_keys)

        # Check default value for boolean settings
        validator = setting.get('validator', None)

        if validator is bool:
            default = setting.get('default', None)

            # Default value *must* be supplied for boolean setting!
            self.assertIsNotNone(default)

            # Default value for boolean must itself be a boolean
            self.assertIn(default, [True, False])

    def test_setting_data(self):
        """Test for settings data.

        - Ensure that every setting has a name, which is translated
        - Ensure that every setting has a description, which is translated
        """
        for key, setting in InvenTreeSetting.SETTINGS.items():
            try:
                self.run_settings_check(key, setting)
            except Exception as exc:  # pragma: no cover
                print(f"run_settings_check failed for global setting '{key}'")
                raise exc

        for key, setting in InvenTreeUserSetting.SETTINGS.items():
            try:
                self.run_settings_check(key, setting)
            except Exception as exc:  # pragma: no cover
                print(f"run_settings_check failed for user setting '{key}'")
                raise exc

    @override_settings(SITE_URL=None, PLUGIN_TESTING=True, PLUGIN_TESTING_SETUP=True)
    def test_defaults(self):
        """Populate the settings with default values."""
        for key in InvenTreeSetting.SETTINGS:
            value = InvenTreeSetting.get_setting_default(key)

            try:
                InvenTreeSetting.set_setting(key, value, change_user=self.user)
            except Exception as exc:  # pragma: no cover
                print(f"test_defaults: Failed to set default value for setting '{key}'")
                raise exc

            self.assertEqual(value, InvenTreeSetting.get_setting(key))

            # Any fields marked as 'boolean' must have a default value specified
            setting = InvenTreeSetting.get_setting_object(key)

            if setting.is_bool():
                if setting.default_value not in [True, False]:
                    raise ValueError(
                        f'Non-boolean default value specified for {key}'
                    )  # pragma: no cover

    @override_settings(
        GLOBAL_SETTINGS_OVERRIDES={'INVENTREE_INSTANCE': 'Overridden Instance Name'}
    )
    def test_override(self):
        """Test override of global settings."""
        self.assertEqual(
            get_global_setting('INVENTREE_INSTANCE'), 'Overridden Instance Name'
        )

    def test_global_setting_caching(self):
        """Test caching operations for the global settings class."""
        key = 'PART_NAME_FORMAT'

        cache_key = InvenTreeSetting.create_cache_key(key)
        self.assertEqual(cache_key, 'InvenTreeSetting:PART_NAME_FORMAT')

        cache.clear()

        self.assertIsNone(cache.get(cache_key))

        # First request should set cache
        val = InvenTreeSetting.get_setting(key, cache=True)
        self.assertEqual(cache.get(cache_key).value, val)

        for val in ['A', '{{ part.IPN }}', 'C']:
            # Check that the cached value is updated whenever the setting is saved
            InvenTreeSetting.set_setting(key, val, None)
            self.assertEqual(cache.get(cache_key).value, val)
            self.assertEqual(InvenTreeSetting.get_setting(key), val)

    def test_user_setting_caching(self):
        """Test caching operation for the user settings class."""
        cache.clear()

        # Generate a number of new users
        for idx in range(5):
            get_user_model().objects.create(
                username=f'User_{idx}', password='hunter42', email='email@dot.com'
            )

        key = 'SEARCH_PREVIEW_RESULTS'

        # Check that the settings are correctly cached for each separate user
        for user in get_user_model().objects.all():
            setting = InvenTreeUserSetting.get_setting_object(key, user=user)
            cache_key = setting.cache_key
            self.assertEqual(
                cache_key,
                f'InvenTreeUserSetting:SEARCH_PREVIEW_RESULTS_user:{user.username}',
            )
            InvenTreeUserSetting.set_setting(key, user.pk, None, user=user)
            self.assertIsNotNone(cache.get(cache_key))

        # Iterate through a second time, ensure the values have been cached correctly
        for user in get_user_model().objects.all():
            value = InvenTreeUserSetting.get_setting(key, user=user)
            self.assertEqual(value, user.pk)

    def test_set_global_warning(self):
        """Test set_global_warning function."""
        from common.setting.system import SystemSetId
        from common.settings import GlobalWarningCode, set_global_warning

        # Set a warning
        self.assertTrue(
            set_global_warning(GlobalWarningCode.TEST_KEY, {'test': 'value'})
        )

        # Check that the warning has been set
        self.assertIn(
            GlobalWarningCode.TEST_KEY,
            InvenTreeSetting.get_setting(SystemSetId.GLOBAL_WARNING),
        )

        # Check that the warning can be retrieved
        warning = InvenTreeSetting.get_setting_object(SystemSetId.GLOBAL_WARNING)
        warning_dict = json.loads(warning.value)
        self.assertEqual(warning_dict[GlobalWarningCode.TEST_KEY], {'test': 'value'})

        # Clear the warning
        self.assertTrue(set_global_warning(GlobalWarningCode.TEST_KEY, False))

        # Check that the warning has been cleared
        self.assertFalse(
            json.loads(InvenTreeSetting.get_setting(SystemSetId.GLOBAL_WARNING)).get(
                GlobalWarningCode.TEST_KEY
            )
        )

        # No key - warning
        with self.assertRaises(ValueError):
            set_global_warning(None)

        # Wrong structure
        self.assertTrue(set_global_warning(GlobalWarningCode.TEST_KEY, {'test': json}))


class GlobalSettingsApiTest(InvenTreeAPITestCase):
    """Tests for the global settings API."""

    def test_regional_locale_setting(self):
        """Validate a string locale without altering existing date/week defaults."""
        url = reverse('api-global-setting-detail', kwargs={'key': 'REGIONAL_LOCALE'})
        response = self.patch(url, {'value': 'en_NL'})
        self.assertEqual(response.data['value'], 'en-NL')
        self.assertFalse(response.data['choices'])
        self.patch(url, {'value': 'xx-ZZ'}, expected_code=400)
        self.assertEqual(self.get(url).data['value'], 'en-NL')
        self.assertEqual(InvenTreeSetting.get_setting('REGIONAL_LOCALE'), 'en-NL')
        self.assertEqual(self.patch(url, {'value': ''}).data['value'], '')
        self.assertEqual(self.patch(url, {'value': None}).data['value'], '')
        self.assertEqual(InvenTreeSetting.get_setting('WEEK_STARTS_ON'), '1')
        self.assertEqual(
            InvenTreeUserSetting.get_setting('DATE_DISPLAY_FORMAT', user=self.user),
            'YYYY-MM-DD',
        )

    def setUp(self):
        """Ensure cache is cleared as part of test setup."""
        cache.clear()
        return super().setUp()

    def test_global_settings_api_list(self):
        """Test list URL for global settings."""
        url = reverse('api-global-setting-list')

        # Read out each of the global settings value, to ensure they are instantiated in the database
        for key in InvenTreeSetting.SETTINGS:
            InvenTreeSetting.get_setting_object(key, cache=False)

        response = self.get(url, expected_code=200)

        n_public_settings = len([
            k for k in InvenTreeSetting.SETTINGS if not k.startswith('_')
        ])

        # Number of results should match the number of settings
        self.assertEqual(len(response.data), n_public_settings)

    def test_currency_settings(self):
        """Run tests for currency specific settings."""
        url = reverse('api-global-setting-detail', kwargs={'key': 'CURRENCY_CODES'})

        response = self.patch(url, data={'value': 'USD,XYZ'}, expected_code=400)

        self.assertIn("Invalid currency code: 'XYZ'", str(response.data))

        response = self.patch(
            url, data={'value': 'AUD,USD, AUD,AUD,'}, expected_code=400
        )

        self.assertIn("Duplicate currency code: 'AUD'", str(response.data))

        response = self.patch(url, data={'value': ',,,,,'}, expected_code=400)

        self.assertIn('No valid currency codes provided', str(response.data))

        response = self.patch(url, data={'value': 'AUD,USD,GBP'}, expected_code=200)

        codes = InvenTreeSetting.get_setting('CURRENCY_CODES')

        self.assertEqual(codes, 'AUD,USD,GBP')

    def test_company_name(self):
        """Test a settings object lifecycle e2e."""
        setting = InvenTreeSetting.get_setting_object('INVENTREE_COMPANY_NAME')

        # Check default value
        self.assertEqual(setting.value, 'My company name')

        url = reverse('api-global-setting-detail', kwargs={'key': setting.key})

        # Test getting via the API
        for val in ['test', '123', 'My company nam3']:
            setting.value = val
            setting.save()

            response = self.get(url, expected_code=200)

            self.assertEqual(response.data['value'], val)

        # Test setting via the API
        for val in ['cat', 'hat', 'bat', 'mat']:
            response = self.patch(url, {'value': val}, expected_code=200)

            self.assertEqual(response.data['value'], val)

            setting.refresh_from_db()
            self.assertEqual(setting.value, val)

    def test_mfa_change(self):
        """Test that changes in LOGIN_ENFORCE_MFA are handled correctly."""
        # Setup admin users
        self.user.usersession_set.create(ip='192.168.1.1')
        self.assertEqual(self.user.usersession_set.count(), 1)

        # Enable enforced MFA
        set_global_setting('LOGIN_ENFORCE_MFA', True)

        # There should be no user sessions now
        self.assertEqual(self.user.usersession_set.count(), 0)

    def test_model_filters(self):
        """Test that model-backed settings expose their model filters."""
        for key, model_name, filters in [
            (
                'INVENTREE_DEFAULT_INTERNAL_COMPANY',
                'company.company',
                {'is_internal': True},
            ),
            (
                'PURCHASEORDER_DEFAULT_RECEIVE_LOCATION',
                'stock.stocklocation',
                {'structural': False},
            ),
        ]:
            url = reverse('api-global-setting-detail', kwargs={'key': key})
            response = self.get(url, expected_code=200)

            self.assertEqual(response.data['model_name'], model_name)
            self.assertEqual(response.data['model_filters'], filters)

        # Settings without a model have no filters
        url = reverse('api-global-setting-detail', kwargs={'key': 'INVENTREE_INSTANCE'})
        self.assertIsNone(self.get(url, expected_code=200).data['model_filters'])

    def test_api_detail(self):
        """Test that we can access the detail view for a setting based on the <key>."""
        # These keys are invalid, and should return 404
        for key in ['apple', 'carrot', 'dog']:
            response = self.get(
                reverse('api-global-setting-detail', kwargs={'key': key}),
                expected_code=404,
            )

        key = 'INVENTREE_INSTANCE'
        url = reverse('api-global-setting-detail', kwargs={'key': key})

        InvenTreeSetting.objects.filter(key=key).delete()

        # Check that we can access a setting which has not previously been created
        self.assertFalse(InvenTreeSetting.objects.filter(key=key).exists())

        # Access via the API, and the default value should be received
        response = self.get(url, expected_code=200)

        self.assertEqual(response.data['value'], 'InvenTree')

        # Now, the object should have been created in the DB
        self.patch(url, {'value': 'My new title'}, expected_code=200)

        setting = InvenTreeSetting.objects.get(key=key)

        self.assertEqual(setting.value, 'My new title')

        # And retrieving via the API now returns the updated value
        response = self.get(url, expected_code=200)

        self.assertEqual(response.data['value'], 'My new title')

    def test_cast(self):
        """Test that values are cast to the correct type."""
        key = 'INVENTREE_RESTRICT_ABOUT'

        # Delete the associated setting object
        InvenTreeSetting.objects.filter(key=key).delete()

        # Fetch all settings
        response = self.get(reverse('api-global-setting-list'), max_query_count=50)

        # Find the associated setting
        setting = next((s for s in response.data if s['key'] == key), None)
        assert setting is not None

        # Check default value (should be False, not 'False')
        self.assertFalse(setting['value'])

        # Check that we can manually set the value
        for v in [True, False]:
            set_global_setting(key, v)

            # Check the 'detail' API endpoint
            response = self.get(
                reverse('api-global-setting-detail', kwargs={'key': key})
            )
            self.assertEqual(response.data['value'], v)


class UserSettingsApiTest(InvenTreeAPITestCase):
    """Tests for the user settings API."""

    def test_unauthenticated_user(self):
        """Test access with unauthenticated user."""
        self.client.logout()

        # Check list API endpoint
        url = reverse('api-user-setting-list')
        response = self.get(url, expected_code=401).data
        self.assertIn(
            'Authentication credentials were not provided', str(response['detail'])
        )

        # Check the detail API endpoint
        url = reverse(
            'api-user-setting-detail', kwargs={'key': 'SEARCH_PREVIEW_SHOW_PARTS'}
        )
        self.get(url, expected_code=401)

    def test_user_settings_api_list(self):
        """Test list URL for user settings."""
        url = reverse('api-user-setting-list')

        self.get(url, expected_code=200)

    def test_build_default_values_race(self):
        """Test that building default values tolerates keys created concurrently."""
        key = 'DISPLAY_HISTORY_TAB'

        InvenTreeUserSetting.objects.create(key=key, value='True', user=self.user)

        # Simulate another request creating the key after the existing keys are checked
        mock_qs = mock.Mock()
        mock_qs.values_list.return_value = []

        with (
            mock.patch.object(
                InvenTreeUserSetting.objects, 'filter', return_value=mock_qs
            ),
            self.assertNoLogs(logger='inventree', level='ERROR'),
        ):
            InvenTreeUserSetting.build_default_values(user=self.user)

        settings = InvenTreeUserSetting.objects.filter(user=self.user)

        self.assertEqual(settings.filter(key=key).count(), 1)
        self.assertEqual(
            set(settings.values_list('key', flat=True)),
            {k for k in InvenTreeUserSetting.SETTINGS if not k.startswith('_')},
        )

    def test_user_setting_invalid(self):
        """Test a user setting with an invalid key."""
        url = reverse('api-user-setting-detail', kwargs={'key': 'DONKEY'})

        self.get(url, expected_code=404)

    def test_user_setting_init(self):
        """Test we can retrieve a setting which has not yet been initialized."""
        key = 'SEARCH_PREVIEW_SHOW_PARTS'

        # Ensure it does not actually exist in the database
        self.assertFalse(InvenTreeUserSetting.objects.filter(key=key).exists())

        url = reverse('api-user-setting-detail', kwargs={'key': key})

        response = self.get(url, expected_code=200)

        self.assertEqual(response.data['value'], True)

        self.patch(url, {'value': 'False'}, expected_code=200)

        setting = InvenTreeUserSetting.objects.get(key=key, user=self.user)

        self.assertEqual(setting.value, 'False')
        self.assertEqual(setting.to_native_value(), False)

    def test_user_setting_boolean(self):
        """Test a boolean user setting value."""
        # Ensure we have a boolean setting available
        setting = InvenTreeUserSetting.get_setting_object(
            'SEARCH_PREVIEW_SHOW_PARTS', user=self.user
        )

        # Check default values
        self.assertEqual(setting.to_native_value(), True)

        # Fetch via API
        url = reverse('api-user-setting-detail', kwargs={'key': setting.key})

        response = self.get(url, expected_code=200)

        self.assertEqual(response.data['pk'], setting.pk)
        self.assertEqual(response.data['key'], 'SEARCH_PREVIEW_SHOW_PARTS')
        self.assertEqual(
            response.data['description'], 'Display parts in search preview window'
        )
        self.assertEqual(response.data['type'], 'boolean')
        self.assertEqual(len(response.data['choices']), 0)
        self.assertTrue(str2bool(response.data['value']))

        # Assign some truthy values
        for v in ['true', True, 1, 'y', 'TRUE']:
            self.patch(url, {'value': str(v)}, expected_code=200)

            response = self.get(url, expected_code=200)

            self.assertTrue(str2bool(response.data['value']))

        # Assign some false(ish) values
        for v in ['false', False, '0', 'n', 'FalSe']:
            self.patch(url, {'value': str(v)}, expected_code=200)

            response = self.get(url, expected_code=200)

            self.assertFalse(str2bool(response.data['value']))

        # Assign some invalid values
        for v in ['x', '', 'invalid', None, '-1', 'abcde']:
            response = self.patch(url, {'value': str(v)}, expected_code=200)

            # Invalid values evaluate to False
            self.assertFalse(str2bool(response.data['value']))

    def test_user_setting_choice(self):
        """Test a user setting with choices."""
        setting = InvenTreeUserSetting.get_setting_object(
            'DATE_DISPLAY_FORMAT', user=self.user
        )

        url = reverse('api-user-setting-detail', kwargs={'key': setting.key})

        # Check default value
        self.assertEqual(setting.value, 'YYYY-MM-DD')

        # Check that a valid option can be assigned via the API
        for opt in ['YYYY-MM-DD', 'DD-MM-YYYY', 'MM/DD/YYYY']:
            self.patch(url, {'value': opt}, expected_code=200)

            setting.refresh_from_db()
            self.assertEqual(setting.value, opt)

        # Send an invalid option
        for opt in ['cat', 'dog', 12345]:
            response = self.patch(url, {'value': opt}, expected_code=400)

            self.assertIn('Chosen value is not a valid option', str(response.data))

    def test_user_setting_integer(self):
        """Test a integer user setting value."""
        setting = InvenTreeUserSetting.get_setting_object(
            'SEARCH_PREVIEW_RESULTS', user=self.user, cache=False
        )

        url = reverse('api-user-setting-detail', kwargs={'key': setting.key})

        # Check default value for this setting
        self.assertEqual(setting.value, 10)

        for v in [1, 9, 99]:
            setting.value = v
            setting.save()

            response = self.get(url)

            self.assertEqual(response.data['value'], v)

        # Set valid options via the api
        for v in [5, 15, 25]:
            self.patch(url, {'value': v}, expected_code=200)

            setting.refresh_from_db()
            self.assertEqual(setting.to_native_value(), v)

        # Set invalid options via the API
        # Note that this particular setting has a MinValueValidator(1) associated with it
        for v in [0, -1, -5]:
            response = self.patch(url, {'value': v}, expected_code=400)

    def test_cast(self):
        """Test numerical typecast for user settings."""
        key = 'SEARCH_PREVIEW_RESULTS'

        # Delete the associated setting object
        InvenTreeUserSetting.objects.filter(key=key, user=self.user).delete()

        # Fetch all settings
        response = self.get(reverse('api-user-setting-list'))

        # Find the associated setting
        setting = next((s for s in response.data if s['key'] == key), None)
        assert setting is not None

        # Check default value (should be 10, not '10')
        self.assertEqual(setting['value'], 10)

        # Check that writing an invalid value returns an error
        url = reverse('api-user-setting-detail', kwargs={'key': key})

        self.patch(url, {'value': 'not a number'}, expected_code=400)
        self.patch(url, {'value': 0}, expected_code=400)

        # Check that we can manually set the value
        for v in [1, 2, 3]:
            InvenTreeUserSetting.set_setting(key, v, None, user=self.user)

            # Check the 'detail' API endpoint
            response = self.get(reverse('api-user-setting-detail', kwargs={'key': key}))
            self.assertEqual(response.data['value'], v)


class PluginSettingsApiTest(PluginMixin, InvenTreeAPITestCase):
    """Tests for the plugin settings API."""

    def test_plugin_list(self):
        """List installed plugins via API."""
        url = reverse('api-plugin-list')

        # Simple request
        self.get(url, expected_code=200)

        # Request with filter
        self.get(url, expected_code=200, data={'mixin': 'settings'})
        self.get(url, expected_code=200, data={'builtin': True})
        self.get(url, expected_code=200, data={'sample': True})
        self.get(url, expected_code=200, data={'installed': True})

    def test_api_list(self):
        """Test list URL."""
        url = reverse('api-plugin-setting-list')

        self.get(url, expected_code=200)

    def test_valid_plugin_slug(self):
        """Test that an valid plugin slug runs through."""
        # Activate plugin
        registry.set_plugin_state('sample', True)

        # get data
        url = reverse(
            'api-plugin-setting-detail', kwargs={'plugin': 'sample', 'key': 'API_KEY'}
        )
        response = self.get(url, expected_code=200)

        # check the right setting came through
        self.assertTrue(response.data['key'], 'API_KEY')
        self.assertTrue(response.data['plugin'], 'sample')
        self.assertTrue(response.data['type'], 'string')
        self.assertTrue(
            response.data['description'], 'Key required for accessing external API'
        )

        # Failure mode tests

        # Non-existent plugin
        url = reverse(
            'api-plugin-setting-detail',
            kwargs={'plugin': 'doesnotexist', 'key': 'doesnotmatter'},
        )
        response = self.get(url, expected_code=404)
        self.assertIn("Plugin 'doesnotexist' not installed", str(response.data))

        # Wrong key
        url = reverse(
            'api-plugin-setting-detail',
            kwargs={'plugin': 'sample', 'key': 'doesnotexist'},
        )
        response = self.get(url, expected_code=404)
        self.assertIn(
            "Plugin 'sample' has no setting matching 'doesnotexist'", str(response.data)
        )

    def test_uninitialized_setting(self):
        """Test that requesting an uninitialized setting creates the setting."""
        from plugin.models import PluginSetting

        slug = 'sample'
        key = 'PROTECTED_SETTING'

        registry.set_plugin_state(slug, True)

        plugin = registry.get_plugin(slug)

        # Ensure that the setting does not exist
        PluginSetting.objects.filter(plugin=plugin.pk, key=key).delete()
        self.assertFalse(
            PluginSetting.objects.filter(plugin=plugin.pk, key=key).exists()
        )

        url = reverse('api-plugin-setting-detail', kwargs={'plugin': slug, 'key': key})

        data = self.get(url, expected_code=200).data

        self.assertEqual(data['key'], key)
        self.assertEqual(data['plugin'], slug)
        self.assertEqual(data['value'], '***')  # Protected setting should return '***'

        # Check that the setting has been created
        self.assertTrue(
            PluginSetting.objects.filter(plugin=plugin.pk, key=key).exists()
        )

    def test_cast(self):
        """Test type casting for plugin settings."""
        slug = 'sample'
        key = 'NUMERICAL_SETTING'

        registry.set_plugin_state(slug, True)
        url = reverse('api-plugin-setting-detail', kwargs={'plugin': slug, 'key': key})

        for value in ['-1', '0', '7777']:
            response = self.patch(url, {'value': value}, expected_code=200)

            # Check that the returned response is correctly cast to an integer
            self.assertEqual(response.data['value'], int(value))


class PluginUserSettingsApiTest(PluginMixin, InvenTreeAPITestCase):
    """Tests for the plugin user settings API."""

    @classmethod
    def setUpTestData(cls):
        """Ensure plugin is activated (once for the whole class)."""
        super().setUpTestData()
        registry.set_plugin_state('sample', True)

    def test_user_setting_list(self):
        """Test the plugin user setting list API."""
        url = reverse('api-plugin-user-setting-list', kwargs={'plugin': 'sample'})

        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), 3)

    def test_cast(self):
        """Test the plugin values are cast appropriately."""
        slug = 'sample'
        key = 'USER_SETTING_2'

        url = reverse(
            'api-plugin-user-setting-detail', kwargs={'plugin': slug, 'key': key}
        )

        for value in [True, False]:
            response = self.patch(url, {'value': str(value)})

            self.assertEqual(response.data['value'], value)
            self.assertEqual(response.data['key'], key)
            self.assertEqual(response.data['name'], 'User Setting 2')


class ErrorReportTest(InvenTreeAPITestCase):
    """Unit tests for the error report API."""

    def test_error_list(self):
        """Test error list."""
        from InvenTree.exceptions import log_error

        url = reverse('api-error-list')
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), 0)

        # Throw an error!
        log_error(
            'test error', error_name='My custom error', error_info={'test': 'data'}
        )

        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), 1)

        err = response.data[0]
        for k in ['when', 'info', 'data', 'path']:
            self.assertIn(k, err)


class TaskListApiTests(InvenTreeAPITestCase):
    """Unit tests for the background task API endpoints."""

    def test_pending_tasks(self):
        """Test that the pending tasks endpoint is available."""
        # Schedule some tasks
        from django_q.models import OrmQ

        from InvenTree.tasks import offload_task

        n = OrmQ.objects.count()

        for i in range(3):
            offload_task(f'fake_module.test_{i}', force_async=True)

        self.assertEqual(OrmQ.objects.count(), 3)

        url = reverse('api-pending-task-list')
        response = self.get(url, expected_code=200)

        self.assertEqual(len(response.data), n + 3)

        for task in response.data:
            self.assertTrue(task['func'].startswith('fake_module.test_'))

    def test_scheduled_tasks(self):
        """Test that the scheduled tasks endpoint is available."""
        from django_q.models import Schedule

        for i in range(5):
            Schedule.objects.create(
                name='time.sleep', func='time.sleep', args=f'{i + 1}'
            )

        n = Schedule.objects.count()
        self.assertGreater(n, 0)

        url = reverse('api-scheduled-task-list')
        response = self.get(url, expected_code=200)

        for task in response.data:
            self.assertEqual(task['name'], 'time.sleep')

    def test_task_detail(self):
        """Test the BackgroundTaskDetail API endpoint."""
        from InvenTree.tasks import offload_task

        # Force run a task
        result = offload_task('fake_module.test_task', force_sync=True)
        self.assertFalse(result)
        self.assertEqual(type(result), bool)

        # Schedule a dummy task - and ensure it offloads to the worker
        task_id = offload_task('fake_module.test_task', force_async=True)
        self.assertIsNotNone(task_id)
        self.assertEqual(type(task_id), str)

        url = reverse('api-task-detail', kwargs={'task_id': task_id})

        data = self.get(url, expected_code=200).data

        self.assertEqual(data['task_id'], task_id)
        self.assertTrue(data['exists'])
        self.assertTrue(data['pending'])
        self.assertFalse(data['complete'])
        self.assertFalse(data['success'])

        # Perform a lookup for a non-existent task
        url = reverse('api-task-detail', kwargs={'task_id': 'doesnotexist'})

        data = self.get(url, expected_code=404).data

        self.assertEqual(data['task_id'], 'doesnotexist')
        self.assertFalse(data['exists'])
        self.assertFalse(data['pending'])
        self.assertFalse(data['complete'])
        self.assertFalse(data['success'])


class WebhookMessageTests(TestCase):
    """Tests for webhooks."""

    def setUp(self):
        """Setup for all tests."""
        self.endpoint_def = WebhookEndpoint.objects.create()
        self.url = f'/api/webhook/{self.endpoint_def.endpoint_id}/'
        self.client = Client(enforce_csrf_checks=True)

    def test_bad_method(self):
        """Test that a wrong HTTP method does not work."""
        response = self.client.get(self.url)
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED

    def test_missing_token(self):
        """Tests that token checks work."""
        response = self.client.post(self.url, content_type=CONTENT_TYPE_JSON)

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert (
            json.loads(response.content)['detail']
            == WebhookView.model_class.MESSAGE_TOKEN_ERROR
        )

    def test_bad_token(self):
        """Test that a wrong token is not working."""
        response = self.client.post(
            self.url, content_type=CONTENT_TYPE_JSON, headers={'token': '1234567fghj'}
        )

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert (
            json.loads(response.content)['detail']
            == WebhookView.model_class.MESSAGE_TOKEN_ERROR
        )

    def test_bad_url(self):
        """Test that a wrongly formed url is not working."""
        response = self.client.post(
            '/api/webhook/1234/', content_type=CONTENT_TYPE_JSON
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_bad_json(self):
        """Test that malformed JSON is not accepted."""
        response = self.client.post(
            self.url,
            data="{'this': 123}",
            content_type=CONTENT_TYPE_JSON,
            headers={'token': str(self.endpoint_def.token)},
        )

        assert response.status_code == HTTPStatus.NOT_ACCEPTABLE
        assert (
            json.loads(response.content)['detail']
            == 'Expecting property name enclosed in double quotes'
        )

    def test_success_no_token_check(self):
        """Test that a endpoint without a token set does not require one."""
        # delete token
        self.endpoint_def.token = ''
        self.endpoint_def.save()

        # check
        response = self.client.post(self.url, content_type=CONTENT_TYPE_JSON)

        assert response.status_code == HTTPStatus.OK
        assert str(response.content, 'utf-8') == WebhookView.model_class.MESSAGE_OK

    def test_bad_hmac(self):
        """Test that a malformed HMAC does not pass."""
        # delete token
        self.endpoint_def.token = ''
        self.endpoint_def.secret = '123abc'
        self.endpoint_def.save()

        # check
        response = self.client.post(self.url, content_type=CONTENT_TYPE_JSON)

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert (
            json.loads(response.content)['detail']
            == WebhookView.model_class.MESSAGE_TOKEN_ERROR
        )

    def test_success_hmac(self):
        """Test with a valid HMAC provided."""
        # delete token
        self.endpoint_def.token = ''
        self.endpoint_def.secret = '123abc'
        self.endpoint_def.save()

        # check
        response = self.client.post(
            self.url,
            content_type=CONTENT_TYPE_JSON,
            headers={'token': '68MXtc/OiXdA5e2Nq9hATEVrZFpLb3Zb0oau7n8s31I='},
        )

        assert response.status_code == HTTPStatus.OK
        assert str(response.content, 'utf-8') == WebhookView.model_class.MESSAGE_OK

    def test_success(self):
        """Test full e2e webhook call.

        The message should go through and save the json payload.
        """
        response = self.client.post(
            self.url,
            data={'this': 'is a message'},
            content_type=CONTENT_TYPE_JSON,
            headers={'token': str(self.endpoint_def.token)},
        )

        assert response.status_code == HTTPStatus.OK
        assert str(response.content, 'utf-8') == WebhookView.model_class.MESSAGE_OK
        message = WebhookMessage.objects.get()
        assert message.body == {'this': 'is a message'}


class NotificationTest(InvenTreeAPITestCase):
    """Tests for NotificationEntry."""

    fixtures = ['users']
    roles = ['admin.view']

    def test_check_notification_entries(self):
        """Test that notification entries can be created."""
        # Create some notification entries

        self.assertEqual(NotificationEntry.objects.count(), 0)

        NotificationEntry.notify('test.notification', 1)

        self.assertEqual(NotificationEntry.objects.count(), 1)

        delta = timedelta(days=1)

        self.assertFalse(NotificationEntry.check_recent('test.notification', 2, delta))
        self.assertFalse(NotificationEntry.check_recent('test.notification2', 1, delta))

        self.assertTrue(NotificationEntry.check_recent('test.notification', 1, delta))

    def test_uuid_notification_entry(self):
        """Notification entries support objects with UUID primary keys."""
        notification_uid = uuid.uuid4()

        NotificationEntry.notify('test.uuid_notification', notification_uid)

        self.assertTrue(
            NotificationEntry.check_recent(
                'test.uuid_notification', notification_uid, timedelta(days=1)
            )
        )

    def test_api_list(self):
        """Test list URL."""
        url = reverse('api-notifications-list')

        self.get(url, expected_code=200)

        # Test the OPTIONS endpoint for the 'api-notification-list'
        # Ref: https://github.com/inventree/InvenTree/pull/3154
        response = self.options(url)

        self.assertIn('DELETE', response.data['actions'])
        self.assertIn('GET', response.data['actions'])
        self.assertNotIn('POST', response.data['actions'])

        self.assertEqual(
            response.data['description'],
            'Notifications for the current user.\n\n- User can only view / delete their own notification objects',
        )

        # POST action should fail (not allowed)
        response = self.post(url, {}, expected_code=405)

    def test_api_read(self):
        """Test that NotificationMessage can be marked as read."""
        # Create a notification message
        NotificationMessage.objects.create(
            user=self.user,
            category='test',
            message='This is a test notification',
            target_object=self.user,
        )
        user2 = get_user_model().objects.get(pk=2)
        NotificationMessage.objects.create(
            user=user2,
            category='test',
            message='This is a second test notification',
            target_object=user2,
        )

        url = reverse('api-notifications-list')
        self.assertEqual(NotificationMessage.objects.filter(read=True).count(), 0)
        self.assertEqual(len(self.get(url, expected_code=200).data), 1)

        # Read with readall endpoint
        self.post(reverse('api-notifications-readall'), {}, expected_code=200)

        self.assertEqual(NotificationMessage.objects.filter(read=True).count(), 1)
        self.assertEqual(len(self.get(url, expected_code=200).data), 1)
        # filtered by read status should be 0
        self.assertEqual(len(self.get(url, {'read': False}, expected_code=200).data), 0)

    def test_bulk_delete(self):
        """Tests for bulk deletion of user notifications."""
        from error_report.models import Error

        # Ensure *this* user has permission to view error reports
        addUserPermission(self.user, 'error_report', 'error', 'view')

        # Create some notification messages by throwing errors
        for _ii in range(10):
            Error.objects.create()

        # Check that messages have been created
        messages = NotificationMessage.objects.all()

        # As there are three staff users (including the 'test' user) we expect 30 notifications
        # However, one user is marked as inactive
        self.assertEqual(messages.count(), 20)

        # Only messages related to *this* user
        my_notifications = messages.filter(user=self.user)
        self.assertEqual(my_notifications.count(), 10)

        # Get notification via the API
        url = reverse('api-notifications-list')
        response = self.get(url, {}, expected_code=200)
        self.assertEqual(len(response.data), 10)

        # Mark some as read
        for ntf in my_notifications[0:3]:
            ntf.read = True
            ntf.save()

        # Read out via API again
        response = self.get(url, {'read': True}, expected_code=200)

        # Check validity of returned data
        self.assertEqual(len(response.data), 3)
        for ntf in response.data:
            self.assertTrue(ntf['read'])

        # Now, let's bulk delete all 'unread' notifications via the API,
        # but only associated with the logged in user
        read_notifications = NotificationMessage.objects.filter(read=True)
        response = self.delete(
            url, {'items': [ntf.pk for ntf in read_notifications]}, expected_code=200
        )

        # Only 3 notifications should have been deleted,
        # as the notifications associated with other users must remain untouched
        self.assertEqual(NotificationMessage.objects.count(), 17)
        self.assertEqual(NotificationMessage.objects.filter(user=self.user).count(), 7)
        self.assertEqual(
            NotificationMessage.objects.filter(user=self.user, read=True).count(), 0
        )

    def test_simple(self):
        """Test that a simple notification can be created."""
        trigger_notification(
            Group.objects.get(name='Sales'),
            user=self.user,
            data={'message': 'This is a test notification'},
        )

    def test_with_group(self):
        """Test that a notification can be created with a group."""
        grp = Group.objects.get(name='Sales')
        trigger_notification(
            grp,
            user=self.user,
            data={'message': 'This is a test notification with group'},
            targets=[grp],
        )

    def test_wrong_target(self):
        """Test that a notification with an invalid target raises an error."""
        with self.assertLogs() as cm:
            trigger_notification(
                Group.objects.get(name='Sales'),
                user=self.user,
                data={'message': 'This is a test notification'},
                targets=['invalid_target'],
            )
        self.assertIn('Unknown target passed to t', str(cm[1]))

    def test_wrong_obj(self):
        """Test that a object without a reference is raising an issue."""

        class SampleObj:
            pass

        with self.assertRaises(KeyError) as cm:
            trigger_notification(
                SampleObj(),
                user=self.user,
                data={'message': 'This is a test notification'},
            )
        self.assertIn('Could not resolve an object reference for', str(cm.exception))

        # Without reference, it should not raise an error
        trigger_notification(
            Group.objects.get(name='Sales'),
            user=self.user,
            data={'message': 'This is a test notification'},
        )

    def test_recent(self):
        """Test that a notification is not created if it was already sent recently."""
        grp = Group.objects.get(name='Sales')
        trigger_notification(  #
            grp, category='core', context={'name': 'test'}, targets=[self.user]
        )
        self.assertEqual(NotificationMessage.objects.count(), 1)

        # Should not create a new notification
        with self.assertLogs(logger='inventree') as cm:
            trigger_notification(
                grp, category='core', context={'name': 'test'}, targets=[self.user]
            )
        self.assertEqual(NotificationMessage.objects.count(), 1)
        self.assertIn('as recently been sent for', str(cm[1]))


class CommonTest(InvenTreeAPITestCase):
    """Tests for the common config."""

    def test_restart_flag(self):
        """Test that the restart flag is reset on start."""
        from plugin import registry

        # set flag true
        set_global_setting('SERVER_RESTART_REQUIRED', True, None)

        # reload the app
        registry.reload_plugins()

        # now it should be false again
        self.assertFalse(get_global_setting('SERVER_RESTART_REQUIRED'))

    def test_config_api(self):
        """Test config URLs."""
        # Not superuser
        self.get(reverse('api-config-list'), expected_code=403)

        # Turn into superuser
        self.user.is_superuser = True
        self.user.save()

        # Successful checks
        data = [
            self.get(reverse('api-config-list'), expected_code=200).data[
                0
            ],  # list endpoint
            self.get(
                reverse('api-config-detail', kwargs={'key': 'INVENTREE_DEBUG'}),
                expected_code=200,
            ).data,  # detail endpoint
        ]

        for item in data:
            self.assertEqual(item['key'], 'INVENTREE_DEBUG')
            self.assertEqual(item['env_var'], 'INVENTREE_DEBUG')
            self.assertEqual(item['config_key'], 'debug')

        # Turn into normal user again
        self.user.is_superuser = False
        self.user.save()

    def test_flag_api(self):
        """Test flag URLs."""
        # Not superuser
        response = self.get(reverse('api-flag-list'), expected_code=200)
        self.assertEqual(len(response.data), len(settings.FLAGS))
        self.assertEqual(response.data[0]['key'], 'EXPERIMENTAL')

        # Turn into superuser
        self.user.is_superuser = True
        self.user.save()

        # Successful checks
        response = self.get(reverse('api-flag-list'), expected_code=200)
        self.assertEqual(len(response.data), len(settings.FLAGS))
        self.assertEqual(response.data[0]['key'], 'EXPERIMENTAL')
        self.assertTrue(response.data[0]['conditions'])

        response = self.get(
            reverse('api-flag-detail', kwargs={'key': 'EXPERIMENTAL'}),
            expected_code=200,
        )
        self.assertEqual(len(response.data), 3)
        self.assertEqual(response.data['key'], 'EXPERIMENTAL')
        self.assertTrue(response.data['conditions'])

        # Try without param -> false
        response = self.get(
            reverse('api-flag-detail', kwargs={'key': 'NEXT_GEN'}), expected_code=200
        )
        self.assertFalse(response.data['state'])

        # Try with param -> true
        response = self.get(
            reverse('api-flag-detail', kwargs={'key': 'NEXT_GEN'}),
            {'ngen': ''},
            expected_code=200,
        )
        self.assertTrue(response.data['state'])

        # Try non existent flag
        response = self.get(
            reverse('api-flag-detail', kwargs={'key': 'NON_EXISTENT'}),
            expected_code=404,
        )

        # Turn into normal user again
        self.user.is_superuser = False
        self.user.save()

    def test_health_api(self):
        """Test health check URL."""
        from plugin import registry

        # Fully started system - ok
        response_data = self.get(reverse('api-system-health'), expected_code=200).json()
        self.assertIn('status', response_data)
        self.assertEqual(response_data['status'], 'ok')

        # Simulate plugin reloading - Not ready
        try:
            registry.plugins_loaded = False
            response_data = self.get(
                reverse('api-system-health'), expected_code=503
            ).json()
            self.assertIn('status', response_data)
            self.assertEqual(response_data['status'], 'loading')
        finally:
            registry.plugins_loaded = True

        # No plugins enabled - still ok
        with self.settings(PLUGINS_ENABLED=False):
            self.assertEqual(
                self.get(reverse('api-system-health'), expected_code=200).json()[
                    'status'
                ],
                'ok',
            )


class CurrencyAPITests(InvenTreeAPITestCase):
    """Unit tests for the currency exchange API endpoints."""

    def test_exchange_endpoint(self):
        """Test that the currency exchange endpoint works as expected."""
        response = self.get(reverse('api-currency-exchange'), expected_code=200)

        self.assertIn('base_currency', response.data)
        self.assertIn('exchange_rates', response.data)

    def test_refresh_endpoint(self):
        """Call the 'refresh currencies' endpoint."""
        from djmoney.contrib.exchange.models import Rate

        # Delete any existing exchange rate data
        Rate.objects.all().delete()

        # Updating via the external exchange may not work every time
        for _idx in range(5):
            try:
                self.post(
                    reverse('api-currency-refresh'),
                    expected_code=200,
                    max_query_time=30,
                )
            except Exception:
                continue

            # There should be some new exchange rate objects now
            if Rate.objects.all().exists():
                # Exit early
                return

            # Delay and try again - might have problems with exchange rate endpoint
            time.sleep(10)  # pragma: no cover

        raise TimeoutError(
            'Could not refresh currency exchange data after 5 attempts'
        )  # pragma: no cover


class NotesImageTest(InvenTreeAPITestCase):
    """Tests for uploading images to be used in markdown notes."""

    def test_rollback_preserves_image_files(self):
        """Rolled-back note edits and cascaded deletions preserve image files."""
        for action in ['edit', 'delete_note', 'delete_part']:
            with self.subTest(action=action):
                part = Part.objects.create(name=f'Rollback {action}', active=False)
                note = Note.objects.create(
                    model_type=ContentType.objects.get_for_model(Part),
                    model_id=part.pk,
                    title='Rollback image cleanup',
                )
                with io.BytesIO() as buf:
                    Image.new('RGB', (2, 2)).save(buf, format='PNG')
                    image = NotesImage.objects.create(
                        note=note,
                        image=ContentFile(
                            buf.getvalue(), name=f'rollback_{action}.png'
                        ),
                    )
                note.content = f'<p>Image</p><img src="{image.image.url}">'
                note.save()
                part_pk, note_pk, image_pk = part.pk, note.pk, image.pk
                original_content = note.content
                image_name = image.image.name

                with self.captureOnCommitCallbacks(execute=True):
                    with self.assertRaisesMessage(ValueError, 'Abort transaction'):
                        with transaction.atomic():
                            if action == 'edit':
                                note.content = '<p>Image removed</p>'
                                note.save()
                            elif action == 'delete_note':
                                note.delete()
                            else:
                                part.delete()
                            self.assertFalse(
                                NotesImage.objects.filter(pk=image_pk).exists()
                            )
                            raise ValueError('Abort transaction')

                self.assertTrue(Part.objects.filter(pk=part_pk).exists())
                self.assertEqual(Note.objects.get(pk=note_pk).content, original_content)
                self.assertEqual(
                    NotesImage.objects.get(pk=image_pk).image.name, image_name
                )
                self.assertTrue(default_storage.exists(image_name))

    def test_invalid_files(self):
        """Test that invalid files are rejected."""
        n = NotesImage.objects.count()

        # Test upload of a simple text file
        response = self.post(
            reverse('api-notes-image-list'),
            data={
                'image': SimpleUploadedFile(
                    'test.txt', b'this is not an image file', content_type='text/plain'
                )
            },
            format='multipart',
            expected_code=400,
        )

        self.assertIn('Upload a valid image', str(response.data['image']))

        # Test upload of an invalid image file
        response = self.post(
            reverse('api-notes-image-list'),
            data={
                'image': SimpleUploadedFile(
                    'test.png', b'this is not an image file', content_type='image/png'
                )
            },
            format='multipart',
            expected_code=400,
        )

        self.assertIn('Upload a valid image', str(response.data['image']))

        # Check that no extra database entries have been created
        self.assertEqual(NotesImage.objects.count(), n)

    def test_image_cleanup(self):
        """Images no longer referenced in note content are deleted when the note is saved.

        Specifically:
        - An image removed from the content is deleted (DB record and file on disk)
        - An image still referenced in the content is preserved (DB record and file on disk)
        """
        part = Part.objects.create(
            name='Note Cleanup Test Part', description='Part for image-cleanup test'
        )
        part_ct = ContentType.objects.get_for_model(Part)

        note = Note(
            model_type=part_ct,
            model_id=part.pk,
            title='Image Cleanup Test Note',
            content='initial',
        )
        note.save()

        # Build a minimal valid PNG in memory
        img_obj = Image.new('RGB', (10, 10), color='blue')
        with io.BytesIO() as buf:
            img_obj.save(buf, format='PNG')
            png_bytes = buf.getvalue()

        # Attach two images to the note
        ni1 = NotesImage(note=note)
        ni1.image.save('cleanup_keep.png', ContentFile(png_bytes))

        ni2 = NotesImage(note=note)
        ni2.image.save('cleanup_remove.png', ContentFile(png_bytes))

        url1, url2 = ni1.image.url, ni2.image.url
        name1, name2 = ni1.image.name, ni2.image.name

        # Both records and files exist before any content-driven cleanup
        self.assertEqual(note.images.count(), 2)
        self.assertTrue(default_storage.exists(name1))
        self.assertTrue(default_storage.exists(name2))

        # Save with content that references both images — nothing should be removed
        note.content = f'<img src="{url1}"><img src="{url2}">'
        note.save()
        self.assertEqual(note.images.count(), 2)
        self.assertTrue(default_storage.exists(name1))
        self.assertTrue(default_storage.exists(name2))

        # Remove the second image from the content and save
        note.content = f'<img src="{url1}">'
        with self.captureOnCommitCallbacks(execute=True):
            note.save()

        # The removed image must be gone from both the DB and the file system
        self.assertFalse(NotesImage.objects.filter(pk=ni2.pk).exists())
        self.assertFalse(default_storage.exists(name2))

        # The retained image must still exist in both the DB and the file system
        self.assertTrue(NotesImage.objects.filter(pk=ni1.pk).exists())
        self.assertTrue(default_storage.exists(name1))

    def test_image_cleanup_on_cascade_delete(self):
        """Images are removed from storage when their note is deleted via a cascade.

        InvenTreeNoteMixin.delete() (and Note.delete()'s own cascade to its images) delete
        notes/images via Django's deletion Collector, not by calling NotesImage.delete() on
        each instance directly - the collector never invokes an overridden Model.delete()
        on cascaded objects, only its pre_delete/post_delete signals. This exercises that
        path specifically, rather than test_image_cleanup's direct note.save()-driven cleanup.
        """
        part = Part.objects.create(
            name='Cascade Delete Cleanup Test Part',
            description='Part for cascade-delete image-cleanup test',
            active=False,  # Part.delete() refuses to delete an active part
        )
        part_ct = ContentType.objects.get_for_model(Part)

        note = Note(
            model_type=part_ct, model_id=part.pk, title='Cascade Test Note', content=''
        )
        note.save()

        img_obj = Image.new('RGB', (10, 10), color='red')
        with io.BytesIO() as buf:
            img_obj.save(buf, format='PNG')
            png_bytes = buf.getvalue()

        ni = NotesImage(note=note)
        ni.image.save('cascade_cleanup.png', ContentFile(png_bytes))
        image_name = ni.image.name

        self.assertTrue(default_storage.exists(image_name))

        # Delete the *part*, not the note or image directly - this cascades
        # Part -> InvenTreeNoteMixin.delete() -> Note -> NotesImage
        with self.captureOnCommitCallbacks(execute=True):
            part.delete()

        self.assertFalse(NotesImage.objects.filter(pk=ni.pk).exists())
        self.assertFalse(Note.objects.filter(pk=note.pk).exists())
        self.assertFalse(default_storage.exists(image_name))

    def test_copy_notes_with_images(self):
        """Images are duplicated (file + DB record) when copy_notes_from is called.

        Specifically:
        - New NotesImage records are created pointing to the new notes
        - The image files are physically copied (independent from the source)
        - The new note content references the new image URLs, not the old ones
        - Deleting the source note does not affect the copied note's images
        """
        # Build a minimal valid PNG in memory
        img_obj = Image.new('RGB', (10, 10), color='green')
        with io.BytesIO() as buf:
            img_obj.save(buf, format='PNG')
            png_bytes = buf.getvalue()

        part_ct = ContentType.objects.get_for_model(Part)

        src_part = Part.objects.create(
            name='Copy Notes Source Part',
            description='Source part for copy_notes_from test',
        )
        dst_part = Part.objects.create(
            name='Copy Notes Dest Part',
            description='Destination part for copy_notes_from test',
        )

        src_note = Note(
            model_type=part_ct, model_id=src_part.pk, title='Src Note', content=''
        )
        src_note.save()

        ni = NotesImage(note=src_note)
        ni.image.save('copy_test.png', ContentFile(png_bytes))
        old_url = ni.image.url
        old_name = ni.image.name

        src_note.content = f'![img]({old_url})'
        src_note.save()

        dst_part.copy_notes_from(src_part)

        dst_note = dst_part.notes_list.get(title='Src Note')

        # A new NotesImage must exist for the destination note
        self.assertEqual(dst_note.images.count(), 1)
        new_img = dst_note.images.first()

        # The file must be a distinct copy
        self.assertNotEqual(new_img.image.name, old_name)
        self.assertTrue(default_storage.exists(new_img.image.name))

        # The new note content must reference the new URL, not the old one
        self.assertIn(new_img.image.url, dst_note.content)
        self.assertNotIn(old_url, dst_note.content)

        # Deleting the source NotesImage must not remove the copied image
        # (files are independent; Django cascade does not call Python delete())
        with self.captureOnCommitCallbacks(execute=True):
            ni.delete()
        self.assertFalse(default_storage.exists(old_name))
        self.assertTrue(default_storage.exists(new_img.image.name))
        self.assertTrue(NotesImage.objects.filter(pk=new_img.pk).exists())


class DeleteOldNotesImagesTaskTest(InvenTreeAPITestCase):
    """Tests for the delete_old_notes_images scheduled task."""

    def setUp(self):
        """Create a Note to attach images to."""
        super().setUp()

        part = Part.objects.create(name='Notes Image Task Test Part', description='x')
        part_ct = ContentType.objects.get_for_model(Part)
        self.note = Note.objects.create(
            model_type=part_ct, model_id=part.pk, title='N', content=''
        )

    def _generate_image_bytes(self) -> bytes:
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color='blue').save(buf, format='PNG')
        return buf.getvalue()

    def _create_image(
        self, name: str, age_days: int = 0, referenced: bool = False
    ) -> NotesImage:
        image = NotesImage.objects.create(note=self.note)
        image.image.save(name, ContentFile(self._generate_image_bytes()))

        if referenced:
            self.note.content = f'<img src="{image.image.url}">'
            self.note.save()

        if age_days:
            NotesImage.objects.filter(pk=image.pk).update(
                date=timezone.now() - timedelta(days=age_days)
            )

        return image

    def test_old_unreferenced_image_is_removed(self):
        """An old image no longer referenced by its note's content is removed."""
        image = self._create_image('old_unreferenced.png', age_days=100)
        delete_old_notes_images()
        self.assertFalse(NotesImage.objects.filter(pk=image.pk).exists())

    def test_old_referenced_image_is_kept(self):
        """An old image still referenced by its note's content is kept."""
        image = self._create_image('old_referenced.png', age_days=100, referenced=True)
        delete_old_notes_images()
        self.assertTrue(NotesImage.objects.filter(pk=image.pk).exists())

    def test_recent_unreferenced_image_is_kept(self):
        """A recently-uploaded, unreferenced image is kept - not yet old enough."""
        image = self._create_image('recent_unreferenced.png')
        delete_old_notes_images()
        self.assertTrue(NotesImage.objects.filter(pk=image.pk).exists())

    def test_missing_file_is_removed_regardless_of_age(self):
        """An image whose file no longer exists in storage is removed, even if recent."""
        image = self._create_image('missing_file.png')
        default_storage.delete(image.image.name)
        delete_old_notes_images()
        self.assertFalse(NotesImage.objects.filter(pk=image.pk).exists())


class ProjectCodesTest(InvenTreeAPITestCase):
    """Units tests for the ProjectCodes model and API endpoints."""

    @property
    def url(self):
        """Return the URL for the project code list endpoint."""
        return reverse('api-project-code-list')

    @classmethod
    def setUpTestData(cls):
        """Create some initial project codes."""
        super().setUpTestData()

        codes = [
            ProjectCode(code='PRJ-001', description='Test project code'),
            ProjectCode(code='PRJ-002', description='Test project code'),
            ProjectCode(code='PRJ-003', description='Test project code'),
            ProjectCode(code='PRJ-004', description='Test project code'),
        ]

        ProjectCode.objects.bulk_create(codes)

    def test_list(self):
        """Test that the list endpoint works as expected."""
        response = self.get(self.url, expected_code=200)
        self.assertEqual(len(response.data), ProjectCode.objects.count())

    def test_delete(self):
        """Test we can delete a project code via the API."""
        n = ProjectCode.objects.count()

        # Get the first project code
        code = ProjectCode.objects.first()
        assert code is not None and code.pk

        # Delete it
        self.delete(
            reverse('api-project-code-detail', kwargs={'pk': code.pk}),
            expected_code=204,
        )

        # Check it is gone
        self.assertEqual(ProjectCode.objects.count(), n - 1)

    def test_duplicate_code(self):
        """Test that we cannot create two project codes with the same code."""
        # Create a new project code
        response = self.post(
            self.url,
            data={'code': 'PRJ-001', 'description': 'Test project code'},
            expected_code=400,
        )

        self.assertIn(
            'Project Code with this Project Code already exists',
            str(response.data['code']),
        )

    def test_filter_active(self):
        """Test that the 'active' field can be filtered via the API."""
        # Mark one code as inactive
        code = ProjectCode.objects.first()
        assert code is not None
        code.active = False
        code.save()

        active_count = ProjectCode.objects.filter(active=True).count()
        inactive_count = ProjectCode.objects.filter(active=False).count()

        response = self.get(self.url, data={'active': True}, expected_code=200)
        self.assertEqual(len(response.data), active_count)

        response = self.get(self.url, data={'active': False}, expected_code=200)
        self.assertEqual(len(response.data), inactive_count)

    def test_write_access(self):
        """Test that non-staff users have read-only access."""
        # By default user has staff access, can create a new project code
        response = self.post(
            self.url,
            data={'code': 'PRJ-xxx', 'description': 'Test project code'},
            expected_code=201,
        )

        pk = response.data['pk']

        # Test we can edit, also
        response = self.patch(
            reverse('api-project-code-detail', kwargs={'pk': pk}),
            data={'code': 'PRJ-999'},
            expected_code=200,
        )

        self.assertEqual(response.data['code'], 'PRJ-999')

        # Restrict user access to non-staff
        self.user.is_staff = False
        self.user.save()

        # As user does not have staff access, should return 403 for list endpoint
        response = self.post(
            self.url,
            data={'code': 'PRJ-123', 'description': 'Test project code'},
            expected_code=403,
        )

        # Should also return 403 for detail endpoint
        response = self.patch(
            reverse('api-project-code-detail', kwargs={'pk': pk}),
            data={'code': 'PRJ-999'},
            expected_code=403,
        )


class CustomUnitAPITest(InvenTreeAPITestCase):
    """Unit tests for the CustomUnit API."""

    @property
    def url(self):
        """Return the API endpoint for the CustomUnit list."""
        return reverse('api-custom-unit-list')

    @classmethod
    def setUpTestData(cls):
        """Construct some initial test fixture data."""
        super().setUpTestData()

        units = [
            CustomUnit(
                name='metres_per_amp', definition='meter / ampere', symbol='m/A'
            ),
            CustomUnit(
                name='hectares_per_second',
                definition='hectares per second',
                symbol='ha/s',
            ),
        ]

        CustomUnit.objects.bulk_create(units)

    def test_list(self):
        """Test API list functionality."""
        response = self.get(self.url, expected_code=200)
        self.assertEqual(len(response.data), CustomUnit.objects.count())

    def test_edit(self):
        """Test edit permissions for CustomUnit model."""
        unit = CustomUnit.objects.first()
        assert unit is not None and unit.pk

        # Try to edit without permission
        self.user.is_staff = False
        self.user.save()

        self.patch(
            reverse('api-custom-unit-detail', kwargs={'pk': unit.pk}),
            {'name': 'new_unit_name'},
            expected_code=403,
        )

        # Ok, what if we have permission?
        self.user.is_staff = True
        self.user.save()

        self.patch(
            reverse('api-custom-unit-detail', kwargs={'pk': unit.pk}),
            {'name': 'new_unit_name'},
            # expected_code=200
        )

        unit.refresh_from_db()
        self.assertEqual(unit.name, 'new_unit_name')

    def test_validation(self):
        """Test that validation works as expected."""
        unit = CustomUnit.objects.first()
        assert unit is not None and unit.pk

        self.user.is_staff = True
        self.user.save()

        # Test invalid 'name' values (must be valid identifier)
        invalid_name_values = ['1', '1abc', 'abc def', 'abc-def', 'abc.def']

        url = reverse('api-custom-unit-detail', kwargs={'pk': unit.pk})

        for name in invalid_name_values:
            self.patch(url, {'name': name}, expected_code=400)

    def test_validation_circular(self):
        """Test that circular / recursive unit definitions are rejected.

        Ref: https://github.com/inventree/InvenTree/issues/12813
        """
        self.user.is_staff = True
        self.user.save()

        a = CustomUnit.objects.create(name='circular_a', definition='meter')
        b = CustomUnit.objects.create(name='circular_b', definition='3 * circular_a')

        # Editing 'a' to reference 'b' introduces a circular reference
        response = self.patch(
            reverse('api-custom-unit-detail', kwargs={'pk': a.pk}),
            {'definition': '2 * circular_b'},
            expected_code=400,
        )

        self.assertIn('non_field_errors', response.data)

        # Ensure the original (non-circular) definition was not overwritten
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.definition, 'meter')
        self.assertEqual(b.definition, '3 * circular_a')

    def test_validation_builtin_clash(self):
        """Test that custom units cannot override built-in unit definitions."""
        import InvenTree.conversion as conversion

        self.user.is_staff = True
        self.user.save()

        url = reverse('api-custom-unit-list')

        # Names which resolve to a built-in unit (including prefixed / plural forms)
        for name in ['pound', 'gram', 'kpound', 'meters', 'piece', 'R']:
            response = self.post(
                url, {'name': name, 'definition': '2 * kilogram'}, expected_code=400
            )
            self.assertIn('name', response.data)

        # Symbols which resolve to a built-in unit
        for symbol in ['lb', 'kg', 'ea']:
            response = self.post(
                url,
                {'name': 'custom_mass', 'definition': '2 * kilogram', 'symbol': symbol},
                expected_code=400,
            )
            self.assertIn('symbol', response.data)

        self.assertFalse(CustomUnit.objects.filter(name='custom_mass').exists())

        # Built-in conversions are unaffected
        self.assertAlmostEqual(
            float(conversion.convert_physical_value('1 lb', 'kg')), 0.45359237
        )

        # A non-clashing unit is accepted
        self.post(
            url,
            {'name': 'custom_mass', 'definition': '2 * kilogram', 'symbol': 'cm2kg'},
            expected_code=201,
        )

    def test_api(self):
        """Test the CustomUnit API."""
        response = self.get(reverse('api-custom-unit-all'))
        self.assertIn('default_system', response.data)
        self.assertIn('available_systems', response.data)
        self.assertIn('available_units', response.data)
        self.assertEqual(len(response.data['available_units']) > 100, True)

    def test_api_circular_unit(self):
        """Test that a pre-existing circular unit definition does not break the 'all units' endpoint.

        It is not possible to *create* a circular definition via the API (refer to
        test_validation_circular), but this test guards against any other way such
        a definition could end up in the database (e.g. a direct DB edit, or a bug
        in some other validation path).

        Ref: https://github.com/inventree/InvenTree/issues/12813
        """
        import InvenTree.conversion as conversion

        a = CustomUnit.objects.create(name='circular_c', definition='meter')
        b = CustomUnit.objects.create(name='circular_d', definition='3 * circular_c')

        # Bypass model validation entirely, to simulate a pre-existing bad definition
        CustomUnit.objects.filter(pk=a.pk).update(definition='2 * circular_d')
        conversion.reload_unit_registry()

        try:
            response = self.get(reverse('api-custom-unit-all'), expected_code=200)

            # The broken units are excluded, but the endpoint does not crash
            self.assertNotIn('circular_c', response.data['available_units'])
            self.assertNotIn('circular_d', response.data['available_units'])
            self.assertGreater(len(response.data['available_units']), 100)
        finally:
            CustomUnit.objects.filter(pk__in=[a.pk, b.pk]).delete()
            conversion.reload_unit_registry()


class ContentTypeAPITest(InvenTreeAPITestCase):
    """Unit tests for the ContentType API."""

    def test_list(self):
        """Test API list functionality."""
        response = self.get(reverse('api-contenttype-list'), expected_code=200)
        self.assertEqual(len(response.data), ContentType.objects.count())

    def test_detail(self):
        """Test API detail functionality."""
        ct = ContentType.objects.first()
        assert ct

        response = self.get(
            reverse('api-contenttype-detail', kwargs={'pk': ct.pk}), expected_code=200
        )

        self.assertEqual(response.data['app_label'], ct.app_label)
        self.assertEqual(response.data['model'], ct.model)

        # Test with model name
        response = self.get(
            reverse('api-contenttype-detail-modelname', kwargs={'model': ct.model}),
            expected_code=200,
        )
        self.assertEqual(response.data['app_label'], ct.app_label)
        self.assertEqual(response.data['model'], ct.model)

        # Test non-existent model
        self.get(
            reverse(
                'api-contenttype-detail-modelname', kwargs={'model': 'nonexistent'}
            ),
            expected_code=404,
        )

        # PK should not work on model name endpoint
        self.get(
            reverse('api-contenttype-detail-modelname', kwargs={'model': None}),
            expected_code=404,
        )


class IconAPITest(InvenTreeAPITestCase):
    """Unit tests for the Icons API."""

    def test_list(self):
        """Test API list functionality."""
        response = self.get(reverse('api-icon-list'), expected_code=200)
        self.assertEqual(len(response.data), 1)

        self.assertEqual(response.data[0]['prefix'], 'ti')
        self.assertEqual(response.data[0]['name'], 'Tabler Icons')
        for font_format in ['woff2', 'woff', 'truetype']:
            self.assertIn(font_format, response.data[0]['fonts'])

        self.assertGreater(len(response.data[0]['icons']), 1000)


class ValidatorsTest(TestCase):
    """Unit tests for the custom validators."""

    def test_validate_icon(self):
        """Test the validate_icon function."""
        common.validators.validate_icon('')
        common.validators.validate_icon(None)

        with self.assertRaises(ValidationError):
            common.validators.validate_icon('invalid')

        with self.assertRaises(ValidationError):
            common.validators.validate_icon('my:package:non-existing')

        with self.assertRaises(ValidationError):
            common.validators.validate_icon(
                'ti:my-non-existing-icon:non-existing-variant'
            )

        with self.assertRaises(ValidationError):
            common.validators.validate_icon('ti:package:non-existing-variant')

        common.validators.validate_icon('ti:package:outline')


class CustomStatusTest(TestCase):
    """Unit tests for the custom status model."""

    def setUp(self):
        """Setup for all tests."""
        self.data = {
            'key': 11,
            'name': 'OK - advanced',
            'label': 'OK - adv.',
            'color': 'secondary',
            'logical_key': 10,
            'model': ContentType.objects.get(model='stockitem'),
            'reference_status': 'StockStatus',
        }

    def test_validation_model(self):
        """Test that model is present."""
        data = self.data
        data.pop('model')
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_key(self):
        """Tests Model must have a key."""
        data = self.data
        data.pop('key')
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_logicalkey(self):
        """Tests Logical key must be present."""
        data = self.data
        data.pop('logical_key')
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_reference(self):
        """Tests Reference status must be present."""
        data = self.data
        data.pop('reference_status')
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_logical_unique(self):
        """Tests Logical key must be unique."""
        data = self.data
        data['logical_key'] = data['key']
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_reference_exsists(self):
        """Tests Reference status set not found."""
        data = self.data
        data['reference_status'] = 'abcd'
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_key_unique(self):
        """Tests Key must be different from the logical keys of the reference."""
        data = self.data
        data['key'] = 50
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation_logical_key_exsists(self):
        """Tests Logical key must be in the logical keys of the reference status."""
        data = self.data
        data['logical_key'] = 12
        with self.assertRaises(ValidationError):
            InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 0)

    def test_validation(self):
        """Tests Valid run."""
        data = self.data
        instance = InvenTreeCustomUserStateModel.objects.create(**data)
        self.assertEqual(data['key'], instance.key)
        self.assertEqual(InvenTreeCustomUserStateModel.objects.count(), 1)
        self.assertEqual(
            instance.__str__(), 'Stock Item (StockStatus): OK - advanced | 11 (10)'
        )


class SelectionListTest(InvenTreeAPITestCase):
    """Tests for the SelectionList and SelectionListEntry model and API endpoints."""

    fixtures = ['category', 'part', 'location', 'params', 'test_templates']

    def setUp(self):
        """Setup for all tests."""
        super().setUp()

        self.list = SelectionList.objects.create(name='Test List')
        self.entry1 = SelectionListEntry.objects.create(
            list=self.list,
            value='test1',
            label='Test Entry',
            description='Test Description',
        )
        self.entry2 = SelectionListEntry.objects.create(
            list=self.list,
            value='test2',
            label='Test Entry 2',
            description='Test Description 2',
            active=False,
        )
        self.list2 = SelectionList.objects.create(name='Test List 2', active=False)

        # Urls
        self.list_url = reverse('api-selectionlist-detail', kwargs={'pk': self.list.pk})
        self.entry_url = reverse(
            'api-selectionlistentry-detail',
            kwargs={'entrypk': self.entry1.pk, 'pk': self.list.pk},
        )

    def test_api(self):
        """Test the SelectionList and SelctionListEntry API endpoints."""
        url = reverse('api-selectionlist-list')
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), 2)

        response = self.get(self.list_url, expected_code=200)
        self.assertEqual(response.data['name'], 'Test List')
        self.assertEqual(len(response.data['choices']), 2)
        self.assertEqual(response.data['choices'][0]['value'], 'test1')
        self.assertEqual(response.data['choices'][0]['label'], 'Test Entry')

        response = self.get(self.entry_url, expected_code=200)
        self.assertEqual(response.data['value'], 'test1')
        self.assertEqual(response.data['label'], 'Test Entry')
        self.assertEqual(response.data['description'], 'Test Description')

    def test_api_update(self):
        """Test adding and editing via the SelectionList."""
        # Test adding a new list via the API
        response = self.post(
            reverse('api-selectionlist-list'),
            {'name': 'New List', 'active': True},
            expected_code=201,
        )
        list_pk = response.data['pk']
        self.assertEqual(response.data['name'], 'New List')
        self.assertTrue(response.data['active'])

        entry_list_url = reverse('api-selectionlistentry-list', kwargs={'pk': list_pk})

        # Add an entry via the entry API
        response = self.post(
            entry_list_url,
            {'list': list_pk, 'value': '1', 'label': 'Test Entry'},
            expected_code=201,
        )
        entry_pk = response.data['id']
        self.assertEqual(response.data['value'], '1')
        self.assertEqual(response.data['label'], 'Test Entry')

        # Verify the entry appears in the list's choices
        response = self.get(
            reverse('api-selectionlist-detail', kwargs={'pk': list_pk}),
            data={'choices': True},
            expected_code=200,
        )
        self.assertEqual(len(response.data['choices']), 1)
        self.assertEqual(response.data['choices'][0]['value'], '1')

        # Edit the entry via the entry detail API
        entry_url = reverse(
            'api-selectionlistentry-detail', kwargs={'pk': list_pk, 'entrypk': entry_pk}
        )
        response = self.patch(entry_url, {'label': 'Updated Label'}, expected_code=200)
        self.assertEqual(response.data['value'], '1')
        self.assertEqual(response.data['label'], 'Updated Label')

        # Add a second entry, then delete the first via the entry detail API
        self.post(
            entry_list_url,
            {'list': list_pk, 'value': '2', 'label': 'Second Entry'},
            expected_code=201,
        )
        self.delete(entry_url, expected_code=204)

        # Verify only the second entry remains
        response = self.get(
            reverse('api-selectionlist-detail', kwargs={'pk': list_pk}),
            data={'choices': True},
            expected_code=200,
        )
        self.assertEqual(len(response.data['choices']), 1)
        self.assertEqual(response.data['choices'][0]['value'], '2')

    def test_api_locked(self):
        """Test editing with locked/unlocked list."""
        # Lock list
        self.list.locked = True
        self.list.save()
        response = self.patch(self.entry_url, {'label': 'New Label'}, expected_code=400)
        self.assertIn('Selection list is locked', response.data['list'])
        response = self.patch(self.list_url, {'name': 'New Name'}, expected_code=400)
        self.assertIn('Selection list is locked', response.data['locked'])

        # Unlock the list
        self.list.locked = False
        self.list.save()
        response = self.patch(self.entry_url, {'label': 'New Label'}, expected_code=200)
        self.assertEqual(response.data['label'], 'New Label')
        response = self.patch(self.list_url, {'name': 'New Name'}, expected_code=200)
        self.assertEqual(response.data['name'], 'New Name')

    def test_model_meta(self):
        """Test model meta functions."""
        # Models str
        self.assertEqual(str(self.list), 'Test List')
        self.assertEqual(str(self.list2), 'Test List 2 (Inactive)')
        self.assertEqual(str(self.entry1), 'Test Entry')
        self.assertEqual(str(self.entry2), 'Test Entry 2 (Inactive)')

        # API urls
        self.assertEqual(self.list.get_api_url(), '/api/selection/')

    def test_parameter(self):
        """Test the SelectionList parameter."""
        self.assertEqual(self.list.get_choices(), ['test1'])
        self.user.is_superuser = True
        self.user.save()

        # Add to parameter
        part = Part.objects.get(pk=1)
        template = ParameterTemplate.objects.create(
            name='test_parameter', units='', selectionlist=self.list
        )
        rsp = self.get(
            reverse('api-parameter-template-detail', kwargs={'pk': template.pk})
        )
        self.assertEqual(rsp.data['name'], 'test_parameter')
        self.assertEqual(rsp.data['choices'], '')

        # Add to part
        url = reverse('api-parameter-list')
        response = self.post(
            url,
            {
                'model_id': part.pk,
                'model_type': 'part.part',
                'template': template.pk,
                'data': 70,
            },
            expected_code=400,
        )
        self.assertIn('Invalid choice for parameter value', response.data['data'])

        response = self.post(
            url,
            {
                'model_id': part.pk,
                'model_type': 'part.part',
                'template': template.pk,
                'data': self.entry1.value,
            },
            expected_code=201,
        )
        self.assertEqual(response.data['data'], self.entry1.value)


@override_settings(
    FLAGS={'REFERENCE_SOURCES': [{'condition': 'boolean', 'value': True}]}
)
class ReferenceStuffTest(InvenTreeAPITestCase):
    """Test Reference and ReferenceSource things."""

    def setUp(self):
        """Setup for all tests."""
        self.source1 = ReferenceSource.objects.create(name='Test Source')
        return super().setUp()

    @override_settings(
        FLAGS={'REFERENCE_SOURCES': [{'condition': 'boolean', 'value': False}]}
    )
    def test_disabled(self):
        """Hide both endpoints when the feature is disabled."""
        for name in ('api-reference-source-list', 'api-reference-list'):
            self.get(reverse(name), expected_code=404)

    def test_generic_metadata_access(self):
        """The generic endpoint must not bypass reference access controls."""
        link = Reference.objects.create(
            source=self.source1, value='example', target=self.source1
        )
        self.user.is_staff = True
        self.user.save()
        for obj in (self.source1, link):
            url = reverse(
                'api-generic-metadata',
                kwargs={'model': obj._meta.model_name, 'pk': obj.pk},
            )
            self.get(url, expected_code=403)
            self.patch(url, {'metadata': {'x': 1}}, expected_code=403)

    def test_policy_switch(self):
        """Never leave a source half converted when duplicates exist."""
        args = {'value': 'A', 'source': self.source1, 'target': self.source1}
        a = Reference.objects.create(**args)
        b = Reference.objects.create(**args)
        self.source1.reference_is_unique_global = True
        with self.assertRaises(ValidationError):
            self.source1.save()
        self.source1.refresh_from_db()
        self.assertFalse(self.source1.reference_is_unique_global)
        b.delete()
        self.source1.reference_is_unique_global = True
        self.source1.save()
        a.refresh_from_db()
        self.assertTrue(a.unique_guard)
        with self.assertRaises(ValidationError):
            Reference.objects.create(**args)
        self.source1.reference_is_unique_global = False
        self.source1.save()
        Reference.objects.create(**args)

    def test_unique_update(self):
        """Editing a reference must not count that same row as a duplicate."""
        self.source1.reference_is_unique_global = True
        self.source1.save()
        ref = Reference.objects.create(
            source=self.source1, target=self.source1, value='C1'
        )
        ref.checked = True
        ref.full_clean()
        ref.save()
        with self.assertRaises(ValidationError):
            Reference.objects.create(
                source=self.source1, target=self.source1, value='C1'
            )
        Reference.objects.create(source=self.source1, target=self.source1, value='C2')
        self.assertEqual(Reference.objects.count(), 2)

    def test_deleted_source(self):
        """A stale source must produce a field error on every database."""
        source = ReferenceSource.objects.create(name='Temporary')
        link = Reference(source=source, target=self.source1, value='D1')
        ReferenceSource.objects.filter(pk=source.pk).delete()
        with self.assertRaises(ValidationError) as error:
            link.save()
        self.assertIn('source', error.exception.message_dict)

    def test_change_source(self):
        """A partial update must apply the destination source's uniqueness policy."""
        strict = ReferenceSource.objects.create(
            name='Strict', reference_is_unique_global=True
        )
        link = Reference.objects.create(
            source=self.source1, target=self.source1, value='A1'
        )
        link.source = strict
        link.save(update_fields=['source'])
        link.refresh_from_db()
        self.assertTrue(link.unique_guard)
        link.source = self.source1
        link.save(update_fields=['source'])
        link.refresh_from_db()
        self.assertIsNone(link.unique_guard)

    def test_index_enforcement(self):
        """Exercise the database constraint independently of form validation."""
        from django.db import IntegrityError

        self.source1.reference_is_unique_global = True
        self.source1.save()
        args = {'source': self.source1, 'value': 'K', 'target': self.source1}
        Reference.objects.create(**args)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reference.objects.bulk_create([Reference(**args)])

    def test_ReferenceSource_lock_api(self):
        """Test that the reference source can be locked."""
        self.assertEqual(self.source1.name, str(self.source1))

        url = reverse('api-reference-source-detail', kwargs={'pk': self.source1.pk})
        response = self.patch(url, {'locked': True, 'active': False}, expected_code=200)
        self.assertTrue(response.data['locked'])
        self.source1.refresh_from_db()
        self.assertEqual(self.source1.name + ' (Inactive)', str(self.source1))

        # Should not be able to edit
        response = self.patch(url, {'name': 'New Name'}, expected_code=400)
        self.assertIn('Reference source is locked', response.data['locked'])

        # Unlock
        response = self.patch(url, {'locked': False}, expected_code=400)
        self.assertIn('Reference source is locked', response.data['locked'])
        self.source1.locked = False
        self.source1.save()

        # Should be able to edit
        response = self.patch(
            url, {'name': 'New Name', 'active': False}, expected_code=200
        )
        self.assertEqual(response.data['name'], 'New Name')

    def test_ReferenceSource_api(self):
        """Test the ReferenceSource API."""
        url = reverse('api-reference-source-list')
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), 1)

        url = reverse('api-reference-source-detail', kwargs={'pk': self.source1.pk})
        response = self.get(url, expected_code=200)
        self.assertEqual(response.data['name'], 'Test Source')
        self.assertEqual(response.data['pk'], self.source1.pk)

    def test_Reference_api(self):
        """Test the Reference API."""
        url = reverse('api-reference-list')
        response = self.get(url, expected_code=200)
        self.assertEqual(len(response.data), 0)

        # Add reference
        response = self.post(
            url,
            {
                'source': self.source1.pk,
                'value': 'Test Reference',
                'target_content_type': 'referencesource',
                'target_object_id': self.source1.pk,
            },
            expected_code=201,
        )
        self.assertEqual(response.data['value'], 'Test Reference')
        self.assertEqual(response.data['source'], self.source1.pk)

        # Edit reference
        url = reverse('api-reference-detail', kwargs={'pk': response.data['pk']})
        response = self.patch(url, {'value': 'New Reference'}, expected_code=200)
        self.assertEqual(response.data['value'], 'New Reference')

    def test_reference_lifecycle(self):
        """Prevent editing a locked link or deleting an in-use source."""
        ref = Reference.objects.create(
            source=self.source1, target=self.source1, value='C1', locked=True
        )
        source = reverse('api-reference-source-detail', kwargs={'pk': self.source1.pk})
        url = reverse('api-reference-detail', kwargs={'pk': ref.pk})
        self.delete(source, expected_code=400)
        self.patch(url, {'value': 'C2'}, expected_code=400)
        self.delete(url, expected_code=400)
        ref.locked = False
        ref.save()
        self.source1.active = False
        self.source1.save()
        self.patch(url, {'value': 'C2'}, expected_code=400)
        self.delete(url, expected_code=204)
        self.delete(source, expected_code=204)

    def test_part_reference_permissions(self):
        """Staff need part change permission even when they can read the part."""
        part = Part.objects.create(name='Reference test part')
        self.user.is_staff = True
        self.user.is_superuser = False
        self.user.save()
        self.assignRole('part.view')
        url = reverse('api-reference-list')
        data = {
            'source': self.source1.pk,
            'value': 'CAD-001',
            'target_content_type': 'part.part',
            'target_object_id': part.pk,
        }
        self.post(url, data, expected_code=403)
        self.assertFalse(Reference.objects.filter(source=self.source1).exists())

        self.assignRole('part.change')
        response = self.post(url, data, expected_code=201)
        self.assertEqual(response.data['target']['model_id'], part.pk)
        self.assertEqual(response.data['target']['link'], part.get_absolute_url())

    def test_deleted_target(self):
        """A missing target must not prevent the API from listing other links."""
        target = ReferenceSource.objects.create(name='Temporary')
        Reference.objects.create(source=self.source1, target=target, value='A1')
        target.delete()
        result = self.get(reverse('api-reference-list'), expected_code=200)
        self.assertIsNone(result.data[0]['target'])

    def test_target_filter(self):
        """Return references to one specific target only."""
        Reference.objects.create(source=self.source1, target=self.source1, value='C1')
        url = reverse('api-reference-list')
        query = f'{url}?target_model=common.referencesource&target_id='
        result = self.get(query + str(self.source1.pk), expected_code=200)
        self.assertEqual(len(result.data), 1)
        self.assertEqual(self.get(query + '999999', expected_code=200).data, [])
        self.get(url + '?target_id=1', expected_code=400)

    def test_page_search(self):
        """Filter before paginating and preserve target details."""
        for value in ('A1', 'A2', 'B1'):
            Reference.objects.create(
                source=self.source1, target=self.source1, value=value
            )
        result = self.get(
            reverse('api-reference-list') + '?search=A&ordering=pk&limit=1&offset=1',
            expected_code=200,
        ).data
        self.assertEqual(result['count'], 2)
        self.assertEqual(result['results'][0]['value'], 'A2')
        self.assertEqual(result['results'][0]['target']['model_id'], self.source1.pk)

    def test_Reference_validation(self):
        """Test the Reference validation."""
        url = reverse('api-reference-list')
        # Default target, used for the remaining sub-tests
        dflt_args = {
            'source': self.source1.pk,
            'target_content_type': 'referencesource',
            'target_object_id': self.source1.pk,
        }

        # Valid reference
        response = self.post(
            url, {'value': 'Test Reference', **dflt_args}, expected_code=201
        )
        self.assertEqual(response.data['value'], 'Test Reference')
        ref = Reference.objects.get(pk=response.data['pk'])
        self.assertEqual(ref.value, 'Test Reference')
        self.assertTrue(str(ref))

        # No empty value
        response = self.post(url, {'value': '', **dflt_args}, expected_code=400)
        self.assertIn('This field may not be blank.', response.data['value'])

        # Test max_length
        self.source1.max_length = 10
        self.source1.save()
        response = self.post(url, {'value': 'a' * 100, **dflt_args}, expected_code=400)
        self.assertIn(
            'Ensure this field has no more than 10 characters.', response.data['value']
        )
        self.source1.max_length = 100

        # Test validation_pattern
        self.source1.validation_pattern = '[0-9]+'
        self.source1.save()
        response = self.post(url, {'value': 'abc', **dflt_args}, expected_code=400)
        self.assertIn(
            'Value does not match validation pattern.', response.data['value']
        )
        # Broken validation pattern
        with self.assertRaises(ValidationError):
            self.source1.validation_pattern = '['
            self.source1.full_clean()
        self.source1.validation_pattern = ''

        # Test reference_is_link
        self.source1.reference_is_link = True
        self.source1.save()
        response = self.post(url, {'value': 'abc', **dflt_args}, expected_code=400)
        self.assertIn('Value is not a valid URL.', response.data['value'])
        # Test valid URL
        response = self.post(
            url, {'value': 'https://www.example.com', **dflt_args}, expected_code=201
        )
        self.assertEqual(response.data['value'], 'https://www.example.com')
        self.source1.reference_is_link = False

        # Test reference_is_unique_global
        self.source1.reference_is_unique_global = True
        self.source1.save()
        response = self.post(
            url, {'value': 'Test Reference', **dflt_args}, expected_code=400
        )
        self.assertIn(
            'Value and Source are not unique globally.', response.data['value']
        )

        # Wrong target reference
        response = self.post(
            url,
            {'value': 'Test Reference', **dflt_args, 'target_object_id': 999999},
            expected_code=400,
        )
        self.assertIn('Target object does not exist', response.data['target_object_id'])


class ReferenceConcurrencyTest(TransactionTestCase):
    """Use independent database sessions to exercise simultaneous saves."""

    @skipUnlessDBFeature('has_select_for_update')
    def test_same_key(self):
        """Only one writer can claim a unique identifier on a source."""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from django.db import connections

        source = ReferenceSource.objects.create(
            name='Example library', reference_is_unique_global=True
        )
        barrier = Barrier(2)

        def write():
            try:
                instance = Reference(source=source, value='C1', target=source)
                instance.full_clean()
                barrier.wait(timeout=15)
                try:
                    instance.save()
                except ValidationError as error:
                    self.assertIn('value', error.message_dict)
                    return False
                return True
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(write) for _ in range(2)]
            self.assertEqual(sum(task.result(timeout=30) for task in tasks), 1)
        self.assertEqual(Reference.objects.filter(source=source, value='C1').count(), 1)


class AdminTest(AdminTestCase):
    """Tests for the admin interface integration."""

    def test_admin(self):
        """Test the admin URL."""
        self.helper(
            model=Attachment,
            model_kwargs={'link': 'https://aa.example.org', 'model_id': 1},
        )


class UploadValidatorTest(TestCase):
    """Unit tests for the validate_uploaded_file helper."""

    def test_size_limit(self):
        """Uploaded files must not exceed the INVENTREE_UPLOAD_MAX_SIZE setting."""
        from django.core.exceptions import ValidationError
        from django.core.files.uploadedfile import SimpleUploadedFile

        from common.settings import set_global_setting
        from common.validators import validate_attachment_file, validate_uploaded_file

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 1, change_user=None)
        limit = 1024 * 1024

        # Empty values are ignored
        validate_uploaded_file(None)

        # A file exactly at the limit is accepted
        validate_uploaded_file(SimpleUploadedFile('ok.txt', b'\x00' * limit))

        # A file over the limit is rejected, with the limit in the message
        large = SimpleUploadedFile('big.txt', b'\x00' * (limit + 1))

        for validator in [validate_uploaded_file, validate_attachment_file]:
            with self.assertRaises(ValidationError) as err:
                validator(large)

            self.assertIn(
                'File size exceeds maximum upload limit of 1 MB',
                str(err.exception.messages),
            )

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 10, change_user=None)

    def test_stored_files_skipped(self):
        """Files which are already stored are not re-validated."""
        from common.settings import set_global_setting
        from common.validators import validate_uploaded_file

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 1, change_user=None)

        class StoredFile:
            """A file which is already saved to storage."""

            _committed = True
            name = 'stored.txt'

            @property
            def size(self):
                raise AssertionError('Size of stored file should not be accessed')

            def __bool__(self):
                return True

        # No exception (and no storage access) for a stored file
        validate_uploaded_file(StoredFile())

        set_global_setting('INVENTREE_UPLOAD_MAX_SIZE', 10, change_user=None)
