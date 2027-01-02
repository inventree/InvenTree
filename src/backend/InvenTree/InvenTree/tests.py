"""Test general functions and helpers."""

import base64
import os
from datetime import datetime, timedelta
from decimal import Decimal
from importlib import import_module
from io import BytesIO
from pathlib import Path
from unittest import mock
from unittest.mock import patch
from zoneinfo import ZoneInfo

import django.core.exceptions as django_exceptions
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db.migrations.recorder import MigrationRecorder
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

import pint.errors
import requests_mock
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from djmoney.contrib.exchange.exceptions import MissingRate
from djmoney.contrib.exchange.models import Rate, convert_money
from djmoney.money import Money
from maintenance_mode.core import get_maintenance_mode, set_maintenance_mode
from PIL import Image
from rest_framework import serializers
from sesame.utils import get_token, get_user
from stdimage.models import StdImageFieldFile

import InvenTree.conversion
import InvenTree.format
import InvenTree.helpers
import InvenTree.helpers_model
import InvenTree.tasks
from common.currency import currency_codes
from common.models import CustomUnit, InvenTreeSetting
from common.settings import get_global_setting, set_global_setting
from InvenTree import apps
from InvenTree.helpers_mixin import ClassProviderMixin, ClassValidationMixin
from InvenTree.sanitizer import sanitize_svg
from InvenTree.unit_test import InvenTreeTestCase, in_env_context
from InvenTree.validators import validate_physical_units
from part.models import Part, PartCategory
from stock.models import StockItem, StockLocation

from . import config, helpers, ready, schema, status, version
from .tasks import offload_task


class TreeFixtureTest(TestCase):
    """Unit testing for our MPTT fixture data."""

    fixtures = ['location', 'category', 'part', 'stock', 'build']

    def node_string(self, node):
        """Construct a string representation of a tree node."""
        return ':'.join([
            str(getattr(node, attr, None))
            for attr in ['parent', 'level', 'lft', 'rght']
        ])

    def run_tree_test(self, model):
        """Run MPTT test for a given model type.

        The intent here is to check that the MPTT tree structure
        does not change after rebuilding the tree.

        This ensures that the fixutre data is consistent.
        """
        nodes = {}

        for instance in model.objects.all():
            nodes[instance.pk] = self.node_string(instance)

        # Rebuild the tree structure
        model.objects.rebuild()

        faults = []

        # Check that no nodes have changed
        for instance in model.objects.all().order_by('pk'):
            ns = self.node_string(instance)
            if ns != nodes[instance.pk]:
                faults.append(
                    f'Node {instance.pk} changed: {nodes[instance.pk]} -> {ns}'
                )

        if len(faults) > 0:
            print(f'!!! Fixture data changed for: {model.__name__} !!!')

            for f in faults:
                print('-', f)

        assert len(faults) == 0

    def test_part(self):
        """Test MPTT tree structure for Part model."""
        from part.models import Part, PartCategory

        self.run_tree_test(Part)
        self.run_tree_test(PartCategory)

    def test_build(self):
        """Test MPTT tree structure for Build model."""
        from build.models import Build

        self.run_tree_test(Build)

    def test_stock(self):
        """Test MPTT tree structure for StockLocation model."""
        from stock.models import StockLocation

        self.run_tree_test(StockLocation)


class HostTest(InvenTreeTestCase):
    """Test for host configuration."""

    @override_settings(ALLOWED_HOSTS=['testserver'])
    def test_allowed_hosts(self):
        """Test that the ALLOWED_HOSTS functions as expected."""
        self.assertIn('testserver', settings.ALLOWED_HOSTS)

        response = self.client.get('/api/', headers={'host': 'testserver'})

        self.assertEqual(response.status_code, 200)

        response = self.client.get('/api/', headers={'host': 'invalidserver'})

        self.assertEqual(response.status_code, 400)

    @override_settings(ALLOWED_HOSTS=['invalidserver.co.uk'])
    def test_allowed_hosts_2(self):
        """Another test for ALLOWED_HOSTS functionality."""
        response = self.client.get('/api/', headers={'host': 'invalidserver.co.uk'})

        self.assertEqual(response.status_code, 200)


class CorsTest(TestCase):
    """Unit tests for CORS functionality."""

    def cors_headers(self):
        """Return a list of CORS headers."""
        return [
            'access-control-allow-origin',
            'access-control-allow-credentials',
            'access-control-allow-methods',
            'access-control-allow-headers',
        ]

    def preflight(self, url, origin, method='GET'):
        """Make a CORS preflight request to the specified URL."""
        headers = {'origin': origin, 'access-control-request-method': method}

        return self.client.options(url, headers=headers)

    def test_no_origin(self):
        """Test that CORS headers are not included for regular requests.

        - We use the /api/ endpoint for this test (it does not require auth)
        - By default, in debug mode *all* CORS origins are allowed
        """
        # Perform an initial response without the "origin" header
        response = self.client.get('/api/')
        self.assertEqual(response.status_code, 200)

        for header in self.cors_headers():
            self.assertNotIn(header, response.headers)

        # Now, perform a "preflight" request with the "origin" header
        response = self.preflight('/api/', origin='http://random-external-server.com')
        self.assertEqual(response.status_code, 200)

        for header in self.cors_headers():
            self.assertIn(header, response.headers)

        self.assertEqual(response.headers['content-length'], '0')
        self.assertEqual(
            response.headers['access-control-allow-origin'],
            'http://random-external-server.com',
        )

    @override_settings(
        CORS_ALLOW_ALL_ORIGINS=False,
        CORS_ALLOWED_ORIGINS=['http://my-external-server.com'],
        CORS_ALLOWED_ORIGIN_REGEXES=[],
    )
    def test_auth_view(self):
        """Test that CORS requests work for the /auth/ view.

        Here, we are not authorized by default,
        but the CORS headers should still be included.
        """
        url = reverse('auth-check')

        # First, a preflight request with a "valid" origin

        response = self.preflight(url, origin='http://my-external-server.com')

        self.assertEqual(response.status_code, 200)

        for header in self.cors_headers():
            self.assertIn(header, response.headers)

        # Next, a preflight request with an "invalid" origin
        response = self.preflight(url, origin='http://random-external-server.com')

        self.assertEqual(response.status_code, 200)

        for header in self.cors_headers():
            self.assertNotIn(header, response.headers)

        # Next, make a GET request (without a token)
        response = self.client.get(
            url, headers={'origin': 'http://my-external-server.com'}
        )

        # Unauthorized
        self.assertEqual(response.status_code, 401)

        self.assertIn('access-control-allow-origin', response.headers)
        self.assertNotIn('access-control-allow-methods', response.headers)

    @override_settings(
        CORS_ALLOW_ALL_ORIGINS=False,
        CORS_ALLOWED_ORIGINS=[],
        CORS_ALLOWED_ORIGIN_REGEXES=['http://.*myserver.com'],
    )
    def test_cors_regex(self):
        """Test that CORS regexes work as expected."""
        valid_urls = [
            'http://www.myserver.com',
            'http://test.myserver.com',
            'http://myserver.com',
            'http://www.myserver.com:8080',
        ]

        invalid_urls = [
            'http://myserver.org',
            'http://www.other-server.org',
            'http://google.com',
            'http://myserver.co.uk:8080',
        ]

        for url in valid_urls:
            response = self.preflight('/api/', origin=url)
            self.assertEqual(response.status_code, 200)
            self.assertIn('access-control-allow-origin', response.headers)

        for url in invalid_urls:
            response = self.preflight('/api/', origin=url)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('access-control-allow-origin', response.headers)


class ConversionTest(TestCase):
    """Tests for conversion of physical units."""

    def test_prefixes(self):
        """Test inputs where prefixes are used."""
        tests = {
            '3': 3,
            '3m': 3,
            '3mm': 0.003,
            '3k': 3000,
            '3u': 0.000003,
            '3 inch': 0.0762,
        }

        for val, expected in tests.items():
            q = InvenTree.conversion.convert_physical_value(val, 'm')
            self.assertAlmostEqual(q, expected, 3)

    def test_engineering_units(self):
        """Test that conversion works with engineering notation."""
        # Run some basic checks over the helper function
        tests = [
            ('3', '3'),
            ('3k3', '3.3k'),
            ('123R45', '123.45R'),
            ('10n5F', '10.5nF'),
        ]

        for val, expected in tests:
            self.assertEqual(
                InvenTree.conversion.from_engineering_notation(val), expected
            )

        # Now test the conversion function
        tests = [('33k3ohm', 33300), ('123kohm45', 123450), ('10n005', 0.000000010005)]

        for val, expected in tests:
            output = InvenTree.conversion.convert_physical_value(
                val, 'ohm', strip_units=True
            )
            self.assertAlmostEqual(output, expected, 12)

        # Test that 'R' is interpreted as ohms
        # Ref: https://github.com/inventree/InvenTree/issues/12063
        r_tests = [('8R6', 8.6), ('10R', 10), ('4R7', 4.7), ('100R', 100)]

        for val, expected in r_tests:
            output = InvenTree.conversion.convert_physical_value(
                val, 'ohm', strip_units=True
            )
            self.assertAlmostEqual(output, expected, 6)

    def test_scientific_notation(self):
        """Test that scientific notation is handled correctly."""
        tests = [
            ('3E2', 300),
            ('-12.3E-3', -0.0123),
            ('1.23E-3', 0.00123),
            ('99E9', 99000000000),
        ]

        for val, expected in tests:
            output = InvenTree.conversion.convert_physical_value(val, strip_units=True)
            self.assertAlmostEqual(output, expected, 6)

    def test_temperature_units(self):
        """Test conversion of temperature units.

        Ref: https://github.com/inventree/InvenTree/issues/6495
        """
        tests = [
            ('3.3°F', '°C', -15.944),
            ('273°K', '°F', 31.73),
            ('900', '°C', 900),
            ('900°F', 'degF', 900),
            ('900°K', '°C', 626.85),
            ('800', 'kelvin', 800),
            ('-100°C', 'fahrenheit', -148),
            ('-100 °C', 'Fahrenheit', -148),
            ('-100 Celsius', 'fahrenheit', -148),
            ('-123.45 fahrenheit', 'kelvin', 186.7888),
            ('-99Fahrenheit', 'Celsius', -72.7777),
        ]

        for val, unit, expected in tests:
            output = InvenTree.conversion.convert_physical_value(
                val, unit, strip_units=True
            )
            self.assertAlmostEqual(output, expected, 3)

    def test_base_units(self):
        """Test conversion to specified base units."""
        tests = {
            '3': 3,
            '3 dozen': 36,
            '50 dozen kW': 600000,
            '1 / 10': 0.1,
            '1/2 kW': 500,
            '1/2 dozen kW': 6000,
            '0.005 MW': 5000,
        }

        for val, expected in tests.items():
            q = InvenTree.conversion.convert_physical_value(val, 'W')
            self.assertAlmostEqual(q, expected, places=2)
            q = InvenTree.conversion.convert_physical_value(val, 'W', strip_units=False)
            self.assertAlmostEqual(float(q.magnitude), expected, places=2)

    def test_imperial_lengths(self):
        """Test support of imperial length measurements."""
        tests = [
            ('1 inch', 'mm', 25.4),
            ('1 "', 'mm', 25.4),
            ('2 "', 'inches', 2),
            ('3 feet', 'inches', 36),
            ("3'", 'inches', 36),
            ("7 '", 'feet', 7),
        ]

        for val, unit, expected in tests:
            output = InvenTree.conversion.convert_physical_value(
                val, unit, strip_units=True
            )

            self.assertAlmostEqual(output, expected, 3)

    def test_dimensionless_units(self):
        """Tests for 'dimensionless' unit quantities."""
        # Test some dimensionless units
        tests = {
            'ea': 1,
            'each': 1,
            '3 piece': 3,
            '5 dozen': 60,
            '3 hundred': 300,
            '2 thousand': 2000,
            '12 pieces': 12,
            '1 / 10': 0.1,
            '1/2': 0.5,
            '-1 / 16': -0.0625,
            '3/2': 1.5,
            '1/2 dozen': 6,
        }

        for val, expected in tests.items():
            # Convert, and leave units
            q = InvenTree.conversion.convert_physical_value(val, strip_units=False)
            self.assertAlmostEqual(float(q.magnitude), expected, 3)

            # Convert, and strip units
            q = InvenTree.conversion.convert_physical_value(val)
            self.assertAlmostEqual(q, expected, 3)

    def test_invalid_units(self):
        """Test conversion with bad units."""
        for unit in ['=2-2', '2+', 'm)', '(m', 'm/0', 'm**m', 'xyz']:
            with (
                self.subTest(unit=unit),
                mock.patch('InvenTree.exceptions.log_error') as mock_log,
            ):
                with self.assertRaises(ValidationError):
                    validate_physical_units(unit)

                mock_log.assert_not_called()

        tests = {'3': '10', '13': '-?-', '-3': 'xyz', '-12': '-12', '1/0': '1/0'}

        for val, unit in tests.items():
            with self.assertRaises(ValidationError):
                InvenTree.conversion.convert_physical_value(val, unit)

    def test_invalid_values(self):
        """Test conversion of invalid inputs."""
        inputs = ['-x', '1/0', 'xyz', '12B45C']

        for val in inputs:
            # Test with a provided unit
            with self.assertRaises(ValidationError):
                InvenTree.conversion.convert_physical_value(val, 'meter')

            # Test dimensionless
            with self.assertRaises(ValidationError):
                InvenTree.conversion.convert_physical_value(val)

    def test_large_exponents(self):
        """Large exponents must be rejected, rather than blocking the server process."""
        for val in ['9**9**9', '(9 each)**9**9', '((9**999)**999)**999', 'dozen^99999']:
            with self.subTest(val=val):
                with self.assertRaises(ValidationError):
                    InvenTree.conversion.convert_physical_value(val)

                with self.assertRaises(ValidationError):
                    validate_physical_units(val)

                with self.assertRaises(ValidationError):
                    CustomUnit(name='big_unit', definition=val).full_clean()

        # Regular exponents are not affected
        self.assertEqual(
            InvenTree.conversion.convert_physical_value('10**3 mm', 'm'), 1
        )
        validate_physical_units('kg * m^2 / s**-2')

    def test_custom_units(self):
        """Tests for custom unit conversion."""
        # Start with an empty set of units
        CustomUnit.objects.all().delete()
        InvenTree.conversion.reload_unit_registry()

        # Ensure that the custom unit does *not* exist to start with
        reg = InvenTree.conversion.get_unit_registry()

        with self.assertRaises(pint.errors.UndefinedUnitError):
            reg['hpmm']

        # Create a new custom unit
        CustomUnit.objects.create(
            name='fanciful_unit', definition='henry / mm', symbol='hpmm'
        )

        # Reload registry
        reg = InvenTree.conversion.get_unit_registry()

        # Ensure that the custom unit is now available
        reg['hpmm']

        # Convert some values
        tests = {
            '1': 1,
            '1 hpmm': 1000000,
            '1 / 10 hpmm': 100000,
            '1 / 100 hpmm': 10000,
            '0.3 hpmm': 300000,
            '-7hpmm': -7000000,
        }

        for val, expected in tests.items():
            # Convert, and leave units
            q = InvenTree.conversion.convert_physical_value(
                val, 'henry / km', strip_units=False
            )
            self.assertAlmostEqual(float(q.magnitude), expected, 2)

            # Convert and strip units
            q = InvenTree.conversion.convert_physical_value(val, 'henry / km')
            self.assertAlmostEqual(q, expected, 2)


class ValidatorTest(TestCase):
    """Simple tests for custom field validators."""

    def test_url_validation(self):
        """Test for AllowedURLValidator."""
        from common.models import InvenTreeSetting
        from part.models import Part, PartCategory

        # Without strict URL validation
        InvenTreeSetting.set_setting('INVENTREE_STRICT_URLS', False, None)

        n = Part.objects.count()
        cat = PartCategory.objects.first()

        # Should pass, even without a schema
        Part.objects.create(
            name=f'Part {n}',
            description='Link without schema',
            category=cat,
            link='www.google.com',
        )

        # Check that a blank URL is acceptable
        Part.objects.create(
            name=f'Part {n + 1}', description='Missing link', category=cat, link=''
        )

        # With strict URL validation
        InvenTreeSetting.set_setting('INVENTREE_STRICT_URLS', True, None)

        with self.assertRaises(ValidationError):
            Part.objects.create(
                name=f'Part {n + 2}',
                description='Link without schema',
                category=cat,
                link='www.google.com',
            )

        # Check that a blank URL is acceptable
        Part.objects.create(
            name=f'Part {n + 3}', description='Missing link', category=cat, link=''
        )


class FormatTest(TestCase):
    """Unit tests for custom string formatting functionality."""

    def test_parse(self):
        """Tests for the 'parse_format_string' function."""
        # Extract data from a valid format string
        fmt = 'PO-{abc:02f}-{ref:04d}-{date}-???'

        info = InvenTree.format.parse_format_string(fmt)

        self.assertIn('abc', info)
        self.assertIn('ref', info)
        self.assertIn('date', info)

        # Try with invalid strings
        for fmt in ['PO-{{xyz}', 'PO-{xyz}}', 'PO-{xyz}-{']:
            with self.assertRaises(ValueError):
                InvenTree.format.parse_format_string(fmt)

    def test_create_regex(self):
        """Test function for creating a regex from a format string."""
        tests = {
            'PO-123-{ref:04f}': r'^PO\-123\-(?P<ref>.+)$',
            '{PO}-???-{ref}-{date}-22': r'^(?P<PO>.+)\-...\-(?P<ref>.+)\-(?P<date>.+)\-22$',
            'ABC-123-###-{ref}': r'^ABC\-123\-\d\d\d\-(?P<ref>.+)$',
            'ABC-123': r'^ABC\-123$',
        }

        for fmt, reg in tests.items():
            self.assertEqual(InvenTree.format.construct_format_regex(fmt), reg)

    def test_validate_format(self):
        """Test that string validation works as expected."""
        # These tests should pass
        for value, pattern in {
            'ABC-hello-123': '???-{q}-###',
            'BO-1234': 'BO-{ref}',
            '111.222.fred.china': '???.###.{name}.{place}',
            'PO-1234': 'PO-{ref:04d}',
        }.items():
            self.assertTrue(InvenTree.format.validate_string(value, pattern))

        # These tests should fail
        for value, pattern in {
            'ABC-hello-123': '###-{q}-???',
            'BO-1234': 'BO.{ref}',
            'BO-####': 'BO-{pattern}-{next}',
            'BO-123d': 'BO-{ref:04d}',
        }.items():
            self.assertFalse(InvenTree.format.validate_string(value, pattern))

    def test_extract_value(self):
        """Test that we can extract named values based on a format string."""
        # Simple tests based on a straight-forward format string
        fmt = 'PO-###-{ref:04d}'

        tests = {'123': 'PO-123-123', '456': 'PO-123-456', '789': 'PO-123-789'}

        for k, v in tests.items():
            self.assertEqual(InvenTree.format.extract_named_group('ref', v, fmt), k)

        # However these ones should fail
        tests = {'abc': 'PO-123-abc', 'xyz': 'PO-123-xyz'}

        for v in tests.values():
            with self.assertRaises(ValueError):
                InvenTree.format.extract_named_group('ref', v, fmt)

        # More complex tests
        fmt = 'PO-{date}-{test}-???-{ref}-###'
        val = 'PO-2022-02-01-hello-ABC-12345-222'

        data = {'date': '2022-02-01', 'test': 'hello', 'ref': '12345'}

        for k, v in data.items():
            self.assertEqual(InvenTree.format.extract_named_group(k, val, fmt), v)

        # Test for error conditions

        # Raises a ValueError as the format string is bad
        with self.assertRaises(ValueError):
            InvenTree.format.extract_named_group('test', 'PO-1234-5', 'PO-{test}-{')

        # Raises a NameError as the named group does not exist in the format string
        with self.assertRaises(NameError):
            InvenTree.format.extract_named_group('missing', 'PO-12345', 'PO-{test}')

        # Raises a ValueError as the value does not match the format string
        with self.assertRaises(ValueError):
            InvenTree.format.extract_named_group('test', 'PO-1234', 'PO-{test}-1234')

        with self.assertRaises(ValueError):
            InvenTree.format.extract_named_group('test', 'PO-ABC-xyz', 'PO-###-{test}')


class TestHelpers(TestCase):
    """Tests for InvenTree helper functions."""

    def test_absolute_url(self):
        """Test helper function for generating an absolute URL."""
        base = InvenTreeSetting.get_setting('INVENTREE_BASE_URL')

        tests = {
            '': base,
            'api/': base + '/api/',
            '/api/': base + '/api/',
            'api': base + '/api',
            'media/label/output/': base + '/media/label/output/',
            'static/logo.png': base + '/static/logo.png',
            'https://www.google.com': 'https://www.google.com',
            'https://demo.inventree.org:12345/out.html': 'https://demo.inventree.org:12345/out.html',
            'https://demo.inventree.org/test.html': 'https://demo.inventree.org/test.html',
            'http://www.cwi.nl:80/%7Eguido/Python.html': 'http://www.cwi.nl:80/%7Eguido/Python.html',
            'test.org': base + '/test.org',
        }

        for url, expected in tests.items():
            # Test with supplied base URL
            self.assertEqual(
                InvenTree.helpers_model.construct_absolute_url(url, base_url=base),
                expected,
            )

            # Test without supplied base URL
            self.assertEqual(
                InvenTree.helpers_model.construct_absolute_url(url), expected
            )

    def test_image_url(self):
        """Test if a filename looks like an image."""
        for name in ['ape.png', 'bat.GiF', 'apple.WeBP', 'BiTMap.Bmp']:
            self.assertTrue(helpers.TestIfImageURL(name))

        for name in ['no.doc', 'nah.pdf', 'whatpng']:
            self.assertFalse(helpers.TestIfImageURL(name))

    def test_str2bool(self):
        """Test string to boolean conversion."""
        for s in ['yes', 'Y', 'ok', '1', 'OK', 'Ok', 'tRuE', 'oN']:
            self.assertTrue(helpers.str2bool(s))
            self.assertFalse(helpers.str2bool(s, test=False))

        for s in ['nO', '0', 'none', 'noNE', None, False, 'falSe', 'off']:
            self.assertFalse(helpers.str2bool(s))
            self.assertTrue(helpers.str2bool(s, test=False))

        for s in ['wombat', '', 'xxxx']:
            self.assertFalse(helpers.str2bool(s))
            self.assertFalse(helpers.str2bool(s, test=False))

    def test_isnull(self):
        """Test isNull."""
        for s in ['null', 'none', '', '-1', 'false']:
            self.assertTrue(helpers.isNull(s))

        for s in ['yes', 'frog', 'llama', 'true']:
            self.assertFalse(helpers.isNull(s))

    def testStaticUrl(self):
        """Test static URL helpers."""
        self.assertEqual(helpers.getStaticUrl('test.jpg'), '/static/test.jpg')
        self.assertEqual(helpers.getBlankImage(), '/static/img/blank_image.png')
        self.assertEqual(
            helpers.getBlankThumbnail(), '/static/img/blank_image.thumbnail.png'
        )

        self.assertFalse(helpers.checkStaticFile('dummy', 'dir', 'test.jpg'))
        self.assertTrue(helpers.checkStaticFile('img', 'blank_image.png'))

    def testMediaUrl(self):
        """Test getMediaUrl."""
        # Str should not work
        with self.assertRaises(TypeError):
            helpers.getMediaUrl('xx/yy.png')

        # Correct usage
        part = Part().image
        self.assertEqual(
            helpers.getMediaUrl(StdImageFieldFile(part, part, 'xx/yy.png')),
            '/media/xx/yy.png',
        )

    def testDecimal2String(self):
        """Test decimal2string."""
        self.assertEqual(helpers.decimal2string(Decimal('1.2345000')), '1.2345')
        self.assertEqual(helpers.decimal2string('test'), 'test')

    def test_logo_image(self):
        """Test for retrieving logo image."""
        # By default, there is no custom logo provided - return the default InvenTree logo
        logo = helpers.getLogoImage()
        self.assertEqual(logo, '/static/img/inventree.png')

        # When requested 'as_file', the logo must be returned as an embeddable
        # base64 data URI - file:// URIs are no longer permitted in reports
        logo = helpers.getLogoImage(as_file=True)
        self.assertNotIn('file://', logo)
        self.assertTrue(logo.startswith('data:image/png;base64,'))

        # Ensure the encoded data actually represents a valid image
        decoded = base64.b64decode(logo.removeprefix('data:image/png;base64,'))
        Image.open(BytesIO(decoded)).verify()

    def test_logo_image_custom_static(self):
        """Test retrieval of a custom logo which lives in the static storage backend."""
        with override_settings(CUSTOM_LOGO='img/inventree.png'):
            logo = helpers.getLogoImage()
            self.assertEqual(logo, '/static/img/inventree.png')

            logo = helpers.getLogoImage(as_file=True)
            self.assertNotIn('file://', logo)
            self.assertTrue(logo.startswith('data:image/png;base64,'))

            # Disabling 'custom' must fall back to the default logo, even if set
            logo = helpers.getLogoImage(custom=False)
            self.assertEqual(logo, '/static/img/inventree.png')

    def test_logo_image_custom_media(self):
        """Test retrieval of a custom logo which lives in the media (uploaded) storage backend."""
        custom_logo_path = 'custom/test_logo.png'

        img = Image.new('RGB', (16, 16), color='blue')
        buffer = BytesIO()
        img.save(buffer, 'PNG')
        image_data = buffer.getvalue()

        default_storage.save(custom_logo_path, ContentFile(image_data))

        try:
            with override_settings(CUSTOM_LOGO=custom_logo_path):
                logo = helpers.getLogoImage()
                self.assertEqual(logo, default_storage.url(custom_logo_path))

                logo = helpers.getLogoImage(as_file=True)
                self.assertNotIn('file://', logo)
                self.assertTrue(logo.startswith('data:image/png;base64,'))

                # The decoded data must exactly match the uploaded image
                decoded = base64.b64decode(logo.removeprefix('data:image/png;base64,'))
                self.assertEqual(decoded, image_data)
        finally:
            default_storage.delete(custom_logo_path)

    def test_download_image(self):
        """Test function for downloading image from remote URL."""
        # Run check with a sequence of bad URLs
        for url in ['blog', 'htp://test.com/?', 'google', '\\invalid-url']:
            with self.assertRaises(django_exceptions.ValidationError):
                InvenTree.helpers_model.download_image_from_url(url)

        large_img = 'https://github.com/inventree/InvenTree/raw/master/src/backend/InvenTree/InvenTree/static/img/paper_splash_large.jpg'

        # Download a valid image (should not throw an error)
        InvenTree.helpers_model.download_image_from_url(
            large_img, timeout=10, max_size=10 * 1024 * 1024
        )

    def test_download_image_dns_rebind_blocked(self):
        """A hostname that resolves safely for validation but privately for the real fetch must be blocked.

        Regression test: `validate_url_no_ssrf()` used to resolve the hostname once,
        validate that result, and then discard it - the actual `requests.get()` call
        resolved the same hostname again independently. An attacker controlling DNS
        for their own domain could answer the first ("check") lookup with a public IP
        and every subsequent ("use") lookup with a private/internal one (DNS
        rebinding), so the real connection went somewhere the validator never saw.
        """
        public_addrinfo = [(2, 1, 6, '', ('93.184.216.34', 0))]
        private_addrinfo = [(2, 1, 6, '', ('127.0.0.1', 0))]

        calls = {'n': 0}

        def rebinding_getaddrinfo(host, *args, **kwargs):
            calls['n'] += 1
            return public_addrinfo if calls['n'] == 1 else private_addrinfo

        with mock.patch.object(
            InvenTree.helpers_model,
            '_real_getaddrinfo',
            side_effect=rebinding_getaddrinfo,
        ):
            # The pre-check sees the safe public IP and passes; the *actual*
            # connection attempt made by requests.get() must be independently
            # guarded and must fail once it resolves to the private IP.
            with self.assertRaisesRegex(Exception, 'Connection error'):
                InvenTree.helpers_model.download_image_from_url(
                    'http://rebind.example.com/image.png'
                )

        # Both the validation-time and connection-time lookups must have happened.
        self.assertEqual(calls['n'], 2)

    def test_unsafe_ip_ranges(self):
        """Non-globally-routable and special-use addresses must be treated as unsafe."""
        unsafe = [
            '127.0.0.1',
            '10.0.0.1',
            '172.16.0.1',
            '192.168.1.1',
            '169.254.169.254',
            '0.0.0.0',
            # RFC 6598 shared address space (CGNAT / Tailscale / Alibaba Cloud metadata)
            '100.64.0.1',
            '100.100.100.200',
            '100.127.255.255',
            '::ffff:100.64.0.1',
            # Multicast
            '224.0.0.1',
            # IPv6
            '::1',
            '::',
            'fe80::1',
            'fd00:ec2::254',
            '::ffff:127.0.0.1',
            # NAT64 embeddings of link-local / loopback (reported as global by Python)
            '64:ff9b::a9fe:a9fe',
            '64:ff9b::7f00:1',
        ]

        safe = ['8.8.8.8', '93.184.216.34', '100.63.255.255', '100.128.0.1']

        for addr in unsafe:
            with self.subTest(addr=addr):
                self.assertTrue(InvenTree.helpers_model._is_unsafe_ip(addr))

        for addr in safe:
            with self.subTest(addr=addr):
                self.assertFalse(InvenTree.helpers_model._is_unsafe_ip(addr))

    def test_validate_url_cgnat_blocked(self):
        """A URL resolving into 100.64.0.0/10 must be rejected by the SSRF validator."""
        for addr in ['100.64.0.10', '100.100.100.200']:
            with self.subTest(addr=addr):
                with self.assertRaises(ValueError):
                    InvenTree.helpers_model.validate_url_no_ssrf(f'http://{addr}/x.png')

    def test_model_mixin(self):
        """Test the getModelsWithMixin function."""
        from generic.models.modelmixins import InvenTreeBarcodeMixin

        models = InvenTree.helpers_model.getModelsWithMixin(InvenTreeBarcodeMixin)

        self.assertIn(Part, models)
        self.assertIn(StockLocation, models)
        self.assertIn(StockItem, models)

        self.assertNotIn(PartCategory, models)
        self.assertNotIn(InvenTreeSetting, models)

    def test_test_key(self):
        """Test for the generateTestKey function."""
        tests = {
            ' Hello World ': 'helloworld',
            ' MY NEW TEST KEY ': 'mynewtestkey',
            ' 1234 5678': '_12345678',
            ' 100 percenT': '_100percent',
            ' MY_NEW_TEST': 'my_new_test',
            ' 100_new_tests': '_100_new_tests',
        }

        for name, key in tests.items():
            self.assertEqual(helpers.generateTestKey(name), key)


class TestTimeFormat(TestCase):
    """Unit test for time formatting functionality."""

    @override_settings(TIME_ZONE='UTC')
    def test_tz_utc(self):
        """Check UTC timezone."""
        self.assertEqual(InvenTree.helpers.server_timezone(), 'UTC')

    @override_settings(TIME_ZONE='Europe/London')
    def test_tz_london(self):
        """Check London timezone."""
        self.assertEqual(InvenTree.helpers.server_timezone(), 'Europe/London')

    @override_settings(TIME_ZONE='Australia/Sydney')
    def test_to_local_time(self):
        """Test that the local time conversion works as expected."""
        source_time = timezone.datetime(
            year=2000,
            month=1,
            day=1,
            hour=0,
            minute=1,
            second=0,
            tzinfo=ZoneInfo('Europe/London'),
        )

        tests = [
            ('UTC', '2000-01-01 00:01:00+00:00'),
            ('Europe/London', '2000-01-01 00:01:00+00:00'),
            ('America/New_York', '1999-12-31 19:01:00-05:00'),
            # All following tests should result in the same value
            ('Australia/Sydney', '2000-01-01 11:01:00+11:00'),
            (None, '2000-01-01 11:01:00+11:00'),
            ('', '2000-01-01 11:01:00+11:00'),
        ]

        for tz, expected in tests:
            local_time = InvenTree.helpers.to_local_time(source_time, tz)
            self.assertEqual(str(local_time), expected)


class TestQuoteWrap(TestCase):
    """Tests for string wrapping."""

    def test_single(self):
        """Test WrapWithQuotes."""
        self.assertEqual(helpers.WrapWithQuotes('hello'), '"hello"')
        self.assertEqual(helpers.WrapWithQuotes('hello"'), '"hello"')


class TestIncrement(TestCase):
    """Tests for increment function."""

    def tests(self):
        """Test 'intelligent' incrementing function."""
        tests = [
            ('', '1'),
            (1, '2'),
            ('001', '002'),
            ('1001', '1002'),
            ('ABC123', 'ABC124'),
            ('XYZ0', 'XYZ1'),
            ('123Q', '123Q'),
            ('QQQ', 'QQQ'),
        ]

        for test in tests:
            a, b = test

            result = helpers.increment(a)
            self.assertEqual(result, b)


class TestDownloadFile(TestCase):
    """Tests for DownloadFile."""

    def test_download(self):
        """Tests for DownloadFile."""
        helpers.DownloadFile('hello world', 'out.txt')
        helpers.DownloadFile(b'hello world', 'out.bin')


class TestMPTT(TestCase):
    """Tests for the MPTT tree models."""

    fixtures = ['location']

    def test_self_as_parent(self):
        """Test that we cannot set self as parent."""
        loc = StockLocation.objects.get(pk=4)
        loc.parent = loc

        with self.assertRaises(ValidationError):
            loc.save()

    def test_child_as_parent(self):
        """Test that we cannot set a child as parent."""
        parent = StockLocation.objects.get(pk=4)
        child = StockLocation.objects.get(pk=5)

        parent.parent = child

        with self.assertRaises(ValidationError):
            parent.save()

    def test_move(self):
        """Move an item to a different tree."""
        drawer = StockLocation.objects.get(name='Drawer_1')

        # Record the tree ID
        tree = drawer.tree_id

        home = StockLocation.objects.get(name='Home')

        drawer.parent = home
        drawer.save()

        self.assertNotEqual(tree, drawer.tree_id)


class TestSerialNumberExtraction(TestCase):
    """Tests for serial number extraction code.

    Note that while serial number extraction is made available to custom plugins,
    only simple integer-based extraction is tested here.
    """

    def test_simple(self):
        """Test simple serial numbers."""
        e = helpers.extract_serial_numbers

        # Test a range of numbers
        sn = e('1-5', 5, 1)
        self.assertEqual(len(sn), 5)
        for i in range(1, 6):
            self.assertIn(str(i), sn)

        sn = e('11-30', 20, 1)
        self.assertEqual(len(sn), 20)

        sn = e('1, 2, 3, 4, 5', 5, 1)
        self.assertEqual(len(sn), 5)

        # Test partially specifying serials
        sn = e('1, 2, 4+', 5, 1)
        self.assertEqual(len(sn), 5)
        self.assertEqual(sn, ['1', '2', '4', '5', '6'])

        # Test groups are not interpolated if enough serials are supplied
        sn = e('1, 2, 3, AF5-69H, 5', 5, 1)
        self.assertEqual(len(sn), 5)
        self.assertEqual(sn, ['1', '2', '3', 'AF5-69H', '5'])

        # Test groups are not interpolated with more than one hyphen in a word
        sn = e('1, 2, TG-4SR-92, 4+', 5, 1)
        self.assertEqual(len(sn), 5)
        self.assertEqual(sn, ['1', '2', 'TG-4SR-92', '4', '5'])

        # Test multiple placeholders
        sn = e('1 2 ~ ~ ~', 5, 2)
        self.assertEqual(len(sn), 5)
        self.assertEqual(sn, ['1', '2', '3', '4', '5'])

        sn = e('1-5, 10-15', 11, 1)
        self.assertIn('3', sn)
        self.assertIn('13', sn)

        sn = e('1+', 10, 1)
        self.assertEqual(len(sn), 10)
        self.assertEqual(sn, [str(_) for _ in range(1, 11)])

        sn = e('4, 1+2', 4, 1)
        self.assertEqual(len(sn), 4)
        self.assertEqual(sn, ['4', '1', '2', '3'])

        sn = e('~', 1, 1)
        self.assertEqual(len(sn), 1)
        self.assertEqual(sn, ['2'])

        sn = e('~', 1, 3)
        self.assertEqual(len(sn), 1)
        self.assertEqual(sn, ['4'])

        sn = e('~+', 2, 4)
        self.assertEqual(len(sn), 2)
        self.assertEqual(sn, ['5', '6'])

        sn = e('~+3', 4, 4)
        self.assertEqual(len(sn), 4)
        self.assertEqual(sn, ['5', '6', '7', '8'])

    def test_empty_serial_groups(self):
        """Ignore empty groups when counting supplied serial numbers."""
        e = helpers.extract_serial_numbers

        for value in ('101,', ',101'):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValidationError, 'must match quantity'),
            ):
                e(value, 2)

        with self.assertRaisesRegex(ValidationError, 'No serial numbers found'):
            e(',', 2)

        self.assertEqual(e('1-2,', 2), ['1', '2'])
        self.assertEqual(e('101,102,', 2), ['101', '102'])

    def test_failures(self):
        """Test wrong serial numbers."""
        e = helpers.extract_serial_numbers

        # Test duplicates
        with self.assertRaises(ValidationError):
            e('1,2,3,3,3', 5, 1)

        # Test invalid length
        with self.assertRaises(ValidationError):
            e('1,2,3', 5, 1)

        # Test serial number exceeding maximum length
        with self.assertRaises(ValidationError) as exc:
            e('1,' + 'x' * 101, 2, 1)

        self.assertIn('Serial number exceeds maximum length', str(exc.exception))

        # Generated serials are also checked
        with self.assertRaises(ValidationError):
            e('x' * 100 + '9+', 2, 1)

        # Test empty string
        with self.assertRaises(ValidationError):
            e(', , ,', 0, 1)

        # Test incorrect sign in group
        with self.assertRaises(ValidationError):
            e('10-2', 8, 1)

        # Test invalid group
        with self.assertRaises(ValidationError):
            e('1-5-10', 10, 1)

        with self.assertRaises(ValidationError):
            e('10, a, 7-70j', 4, 1)

        # Test groups are not interpolated with word characters
        with self.assertRaises(ValidationError):
            e('1, 2, 3, E-5', 5, 1)

        # Extract a range of values with a smaller range
        with self.assertRaises(ValidationError) as exc:
            e('11-50', 10, 1)
        self.assertIn(
            'Group range 11-50 exceeds allowed quantity (10)', str(exc.exception)
        )

        # Test groups are not interpolated with alpha characters
        with self.assertRaises(ValidationError) as exc:
            e('1, A-2, 3+', 5, 1)
        self.assertIn('Invalid group: A-2', str(exc.exception))

    def test_combinations(self):
        """Test complex serial number combinations."""
        e = helpers.extract_serial_numbers

        sn = e('1 3-5 9+2', 7, 1)
        self.assertEqual(len(sn), 7)
        self.assertEqual(sn, ['1', '3', '4', '5', '9', '10', '11'])

        sn = e('1,3-5,9+2', 7, 1)
        self.assertEqual(len(sn), 7)
        self.assertEqual(sn, ['1', '3', '4', '5', '9', '10', '11'])

        sn = e('~+2', 3, 13)
        self.assertEqual(len(sn), 3)
        self.assertEqual(sn, ['14', '15', '16'])

        sn = e('~+', 2, 13)
        self.assertEqual(len(sn), 2)
        self.assertEqual(sn, ['14', '15'])

        # Test multiple increment groups
        sn = e('~+4, 20+4, 30+4', 15, 10)
        self.assertEqual(len(sn), 15)

        for v in [14, 24, 34]:
            self.assertIn(str(v), sn)

        # Test multiple range groups
        sn = e('11-20, 41-50, 91-100', 30, 1)
        self.assertEqual(len(sn), 30)

        for v in range(11, 21):
            self.assertIn(str(v), sn)
        for v in range(41, 51):
            self.assertIn(str(v), sn)
        for v in range(91, 101):
            self.assertIn(str(v), sn)


class TestVersionNumber(TestCase):
    """Unit tests for version number functions."""

    def test_tuple(self):
        """Test inventreeVersionTuple."""
        v = version.inventreeVersionTuple()
        self.assertEqual(len(v), 3)

        s = '.'.join([str(i) for i in v])

        self.assertIn(s, version.inventreeVersion())

    def test_comparison(self):
        """Test direct comparison of version numbers."""
        v_a = version.inventreeVersionTuple('1.2.0')
        v_b = version.inventreeVersionTuple('1.2.3')
        v_c = version.inventreeVersionTuple('1.2.4')
        v_d = version.inventreeVersionTuple('2.0.0')

        self.assertGreater(v_b, v_a)
        self.assertGreater(v_c, v_b)
        self.assertGreater(v_d, v_c)
        self.assertGreater(v_d, v_a)

    def test_commit_info(self):
        """Test that the git commit information is extracted successfully."""
        envs = {
            'INVENTREE_COMMIT_HASH': 'abcdef',
            'INVENTREE_COMMIT_DATE': '2022-12-31',
        }

        # Check that the environment variables take priority

        with mock.patch.dict(os.environ, envs):
            self.assertEqual(version.inventreeCommitHash(), 'abcdef')
            self.assertEqual(version.inventreeCommitDate(), '2022-12-31')

        import subprocess

        # Check that the current .git values work too

        git_hash = str(
            subprocess.check_output(['git', 'rev-parse', '--short', 'HEAD']), 'utf-8'
        ).strip()

        # On some systems the hash is a different length, so just check the first 6 characters
        self.assertEqual(git_hash[:6], version.inventreeCommitHash()[:6])

        d = (
            str(subprocess.check_output(['git', 'show', '-s', '--format=%ci']), 'utf-8')
            .strip()
            .split(' ')[0]
        )
        self.assertEqual(d, version.inventreeCommitDate())


class CurrencyTests(TestCase):
    """Unit tests for currency / exchange rate functionality."""

    RATES = {
        'AUD': 1.5,
        'CAD': 1.35,
        'CNY': 7.2,
        'EUR': 0.9,
        'GBP': 0.8,
        'JPY': 150.0,
        'NZD': 1.65,
        'USD': 1.0,
    }

    @requests_mock.Mocker()
    def test_rates(self, requests_mocker):
        """Test exchange rate update."""
        # Patch setting for remote url
        response_rates = [
            {'base': 'USD', 'quote': code, 'rate': self.RATES.get(code, 1.0)}
            for code in currency_codes()
        ]
        requests_mocker.get('https://api.frankfurter.dev/v2/rates', json=response_rates)

        # Initially, there will not be any exchange rate information
        rates = Rate.objects.all()

        self.assertEqual(rates.count(), 0)

        # Without rate information, we cannot convert anything...
        with self.assertRaises(MissingRate):
            convert_money(Money(100, 'USD'), 'AUD')

        with self.assertRaises(MissingRate):
            convert_money(Money(100, 'AUD'), 'USD')

        InvenTree.tasks.update_exchange_rates()

        rates = Rate.objects.all()
        self.assertEqual(rates.count(), len(currency_codes()))

        # Now that we have some exchange rate information, we can perform conversions

        # Forwards
        convert_money(Money(100, 'USD'), 'AUD')

        # Backwards
        convert_money(Money(100, 'AUD'), 'USD')

        # Convert between non base currencies
        convert_money(Money(100, 'CAD'), 'NZD')

        # Convert to a symbol which is not covered
        with self.assertRaises(MissingRate):
            convert_money(Money(100, 'GBP'), 'ZWL')


class TestStatus(TestCase):
    """Unit tests for status functions."""

    def test_check_system_health(self):
        """Test that the system health check is false in testing -> background worker not running."""
        self.assertEqual(status.check_system_health(), False)

    def test_TestMode(self):
        """Test isInTestMode check."""
        self.assertTrue(ready.isInTestMode())

    def test_Importing(self):
        """Test isImportingData check."""
        self.assertEqual(ready.isImportingData(), False)

    def test_GeneratingSchema(self):
        """Test isGeneratingSchema check."""
        self.assertEqual(ready.isGeneratingSchema(), False)


class TestSettings(InvenTreeTestCase):
    """Unit tests for settings."""

    superuser = True

    def run_reload(self, envs=None):
        """Helper function to reload InvenTree."""
        # Set default - see B006
        if envs is None:
            envs = {}

        from plugin import registry

        with in_env_context(envs):
            settings.USER_ADDED = False
            registry.reload_plugins()

    @override_settings(TESTING_ENV=True)
    def test_set_user_to_few(self):
        """Test adding an admin user via env variables."""
        user_model = get_user_model()
        # add shortcut
        user_count = user_model.objects.count
        # enable testing mode
        with self.settings(TESTING_ENV=True):
            # nothing set
            self.run_reload()
            self.assertEqual(user_count(), 1)

            # not enough set
            self.run_reload({'INVENTREE_ADMIN_USER': 'admin'})
            self.assertEqual(user_count(), 1)

            # enough set
            self.run_reload({
                'INVENTREE_ADMIN_USER': 'admin',  # set username
                'INVENTREE_ADMIN_EMAIL': 'info@example.com',  # set email
                'INVENTREE_ADMIN_PASSWORD': 'password123',  # set password
            })
            self.assertEqual(user_count(), 2)

            username2 = 'testuser1'
            email2 = 'test1@testing.com'
            password2 = 'password1'

            # create user manually
            user_model.objects.create_user(username2, email2, password2)
            self.assertEqual(user_count(), 3)
            # check it will not be created again
            self.run_reload({
                'INVENTREE_ADMIN_USER': username2,
                'INVENTREE_ADMIN_EMAIL': email2,
                'INVENTREE_ADMIN_PASSWORD': password2,
            })
            self.assertEqual(user_count(), 3)

    def test_initial_install(self):
        """Test if install of plugins on startup works."""
        from common.settings import get_global_setting, set_global_setting
        from plugin import registry

        set_global_setting('PLUGIN_ON_STARTUP', True)

        registry.reload_plugins(full_reload=True, collect=True)
        self.assertGreater(
            len(get_global_setting('_PLUGIN_FILE_HASH', '', create=False)), 0
        )

        set_global_setting('PLUGIN_ON_STARTUP', False)

    def test_social_backends(self):
        """Test that social backends are normalized and de-duplicated."""
        prefix = 'allauth.socialaccount.providers.'
        defaults = ['saml', 'openid_connect']

        # Full module path for a default backend must not produce a duplicate
        self.assertEqual(
            config.get_social_backends(defaults, [f'{prefix}openid_connect']),
            [f'{prefix}openid_connect', f'{prefix}saml'],
        )

        # Mixed short and full names, with duplicates, are sorted alphabetically
        self.assertEqual(
            config.get_social_backends(
                defaults, ['github', f'{prefix}github', 'saml', f'{prefix}google']
            ),
            [
                f'{prefix}github',
                f'{prefix}google',
                f'{prefix}openid_connect',
                f'{prefix}saml',
            ],
        )

        # No extra backends
        self.assertEqual(
            config.get_social_backends(defaults, []),
            [f'{prefix}openid_connect', f'{prefix}saml'],
        )

        # The running configuration must not contain duplicate apps
        self.assertEqual(
            len(settings.INSTALLED_APPS), len(set(settings.INSTALLED_APPS))
        )

    def test_helpers_cfg_file(self):
        """Test get_config_file."""
        # normal run - not configured

        valid = ['config/config.yaml', 'inventree/data/config.yaml']

        trgt_path = str(config.get_config_file()).lower()
        self.assertTrue(
            any(opt in trgt_path for opt in valid), f'Path {trgt_path} not in {valid}'
        )

        # with env set
        test_file = config.get_testfolder_dir() / 'my_special_conf.yaml'
        with in_env_context({'INVENTREE_CONFIG_FILE': str(test_file)}):
            self.assertEqual(
                str(test_file).lower(), str(config.get_config_file()).lower()
            )

        # LEGACY - old path
        if settings.DOCKER:  # pragma: no cover
            # In Docker, the legacy path is not used
            return
        legacy_path = config.get_base_dir().joinpath('config.yaml')
        assert not legacy_path.exists(), (
            'Legacy config file does exist, stopping as a percaution!'
        )
        self.assertTrue(test_file.exists(), f'Test file {test_file} does not exist!')
        test_file.rename(legacy_path)
        self.assertIn(
            'src/backend/inventree/config.yaml', str(config.get_config_file()).lower()
        )
        # Clean up again
        legacy_path.unlink(missing_ok=True)

    def test_helpers_plugin_file(self):
        """Test get_plugin_file."""
        # normal run - not configured

        valid = ['config/plugins.txt', 'inventree/data/plugins.txt']

        trgt_path = str(config.get_plugin_file()).lower()
        self.assertTrue(
            any(opt in trgt_path for opt in valid), f'Path {trgt_path} not in {valid}'
        )

        # with env set
        test_file = config.get_testfolder_dir() / 'my_special_plugins.txt'
        with in_env_context({'INVENTREE_PLUGIN_FILE': str(test_file)}):
            self.assertIn(str(test_file), str(config.get_plugin_file()))

    def test_helpers_secret_key(self):
        """Test get_secret_key."""
        # Normal file behavior - not configured
        valid = ['config/secret_key.txt', 'inventree/data/secret_key.txt']
        trgt_path = str(config.get_secret_key(return_path=True)).lower()
        self.assertTrue(
            any(opt in trgt_path for opt in valid), f'Path {trgt_path} not in {valid}'
        )

        # with env set
        test_file = config.get_testfolder_dir() / 'my_secret_test.txt'
        with in_env_context({'INVENTREE_SECRET_KEY_FILE': str(test_file)}):
            self.assertIn(str(test_file), str(config.get_secret_key(return_path=True)))

        # LEGACY - old path
        if settings.DOCKER:  # pragma: no cover
            # In Docker, the legacy path is not used
            return
        legacy_path = config.get_base_dir().joinpath('secret_key.txt')
        assert not legacy_path.exists(), (
            'Legacy secret key file does exist, stopping as a percaution!'
        )
        test_file.rename(legacy_path)
        self.assertIn(
            'src/backend/inventree/secret_key.txt',
            str(config.get_secret_key(return_path=True)).lower(),
        )
        # Clean up again
        legacy_path.unlink(missing_ok=True)

        # Test with content set per environment
        with in_env_context({'INVENTREE_SECRET_KEY': '123abc123'}):
            self.assertEqual(config.get_secret_key(), '123abc123')

    def test_helpers_get_oidc_private_key(self):
        """Test get_oidc_private_key."""
        # Normal file behavior - not configured
        valid = ['config/oidc.pem', 'inventree/data/oidc.pem']
        trgt_path = config.get_oidc_private_key(return_path=True)
        self.assertTrue(
            any(opt in str(trgt_path) for opt in valid),
            f'Path {trgt_path} not in {valid}',
        )

        # with env set
        test_file = config.get_testfolder_dir() / 'my_oidc_private_key.pem'
        with in_env_context({'INVENTREE_OIDC_PRIVATE_KEY_FILE': str(test_file)}):
            self.assertIn(
                str(test_file), str(config.get_oidc_private_key(return_path=True))
            )

        # Override with environment variable
        with in_env_context({'INVENTREE_OIDC_PRIVATE_KEY': '123abc123'}):
            self.assertEqual(config.get_oidc_private_key(), '123abc123')

        # LEGACY - old path
        if settings.DOCKER:  # pragma: no cover
            # In Docker, the legacy path is not used
            return
        legacy_path = config.get_base_dir().joinpath('oidc.pem')
        assert not legacy_path.exists(), (
            'Legacy OIDC private key file does exist, stopping as a precaution!'
        )
        test_file.rename(legacy_path)
        assert isinstance(trgt_path, Path)
        new_path = trgt_path.rename(
            trgt_path.parent / '_oidc.pem'
        )  # move out current config
        self.assertIn(
            'src/backend/inventree/oidc.pem',
            str(config.get_oidc_private_key(return_path=True)).lower(),
        )
        # Clean up again
        legacy_path.unlink(missing_ok=True)
        new_path.rename(trgt_path)  # restore original path for current config

    def test_helpers_setting(self):
        """Test get_setting."""
        TEST_ENV_NAME = '123TEST'
        # check that default gets returned if not present
        self.assertEqual(config.get_setting(TEST_ENV_NAME, None, '123!'), '123!')

        # with env set
        with in_env_context({TEST_ENV_NAME: '321'}):
            self.assertEqual(config.get_setting(TEST_ENV_NAME, None), '321')

        # test typecasting to dict - None should be mapped to empty dict
        self.assertEqual(
            config.get_setting(TEST_ENV_NAME, None, None, typecast=dict), {}
        )

        # test typecasting to dict - valid JSON string should be mapped to corresponding dict
        with in_env_context({TEST_ENV_NAME: '{"a": 1}'}):
            self.assertEqual(
                config.get_setting(TEST_ENV_NAME, None, typecast=dict), {'a': 1}
            )

        # test typecasting to dict - invalid JSON string should be mapped to empty dict
        with in_env_context({TEST_ENV_NAME: "{'a': 1}"}):
            self.assertEqual(config.get_setting(TEST_ENV_NAME, None, typecast=dict), {})

    def test_auth_methods(self):
        """Test that authentication methods are never enabled unintentionally."""
        env_name = 'INVENTREE_AUTH_METHODS'
        disabled = {'basic': False, 'magic_link': False}

        def check(file_value, env_value, expected):
            """Check the result for the given config file and environment values."""
            with (
                self.subTest(file=file_value, env=env_value),
                mock.patch.object(
                    config,
                    'load_config_data',
                    return_value={'auth_methods': file_value},
                ),
                in_env_context({} if env_value is None else {env_name: env_value}),
            ):
                if env_value is None:
                    os.environ.pop(env_name, None)

                if expected is ValueError:
                    with self.assertRaises(ValueError):
                        config.get_auth_methods()
                else:
                    self.assertEqual(config.get_auth_methods(), expected)

        # Default values
        check(None, None, {'basic': True, 'magic_link': False})

        # Values from the config file
        check(disabled, None, disabled)
        check({'basic': 'false'}, None, disabled)

        # The environment only overrides the methods which it specifies
        check(disabled, '', disabled)
        check(disabled, '{}', disabled)
        check(disabled, '{"magic_link": true}', {'basic': False, 'magic_link': True})
        check(disabled, '{"basic": true}', {'basic': True, 'magic_link': False})
        check({'basic': True}, '{"basic": false}', disabled)
        check(disabled, '{"basic": "false"}', disabled)

        # Invalid values must not fall back to the defaults
        for value in ['{basic: false}', "{'basic': false}", 'false', '["basic"]']:
            check(disabled, value, ValueError)

        check(['basic'], None, ValueError)

    def test_instance_id(self):
        """Test get_instance_id."""
        val = get_global_setting('INVENTREE_INSTANCE_ID')
        self.assertGreater(len(val), 10)

        # version helper
        self.assertIsNone(version.inventree_identifier())

        # with env set
        for enabled in ['True', 'true', '1', 'yes']:
            with in_env_context({'INVENTREE_ANNOUNCE_ID': enabled}):
                self.assertEqual(val, version.inventree_identifier())

        # "False-y" environment values must not announce the ID
        for disabled in ['False', 'false', '0', 'no']:
            with in_env_context({'INVENTREE_ANNOUNCE_ID': disabled}):
                self.assertIsNone(version.inventree_identifier())

        # Database setting (no environment override)
        set_global_setting('INVENTREE_ANNOUNCE_ID', True)
        self.assertEqual(val, version.inventree_identifier())
        set_global_setting('INVENTREE_ANNOUNCE_ID', False)
        self.assertIsNone(version.inventree_identifier())

        # Override always returns the ID
        self.assertEqual(val, version.inventree_identifier(override_announce=True))

    def test_install_type_matches_tasks(self):
        """The install type detection in tasks.py must match the backend (config.inventreeInstaller)."""
        import importlib.util

        tasks_file = config.get_root_dir().joinpath('tasks.py')

        if not tasks_file.exists():
            self.skipTest('tasks.py is not available')

        spec = importlib.util.spec_from_file_location(
            'inventree_root_tasks', tasks_file
        )
        tasks = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tasks)

        flags = [
            'INVENTREE_PKG_INSTALLER',
            'INVENTREE_DEVCONTAINER',
            'INVENTREE_DOCKER',
            'READTHEDOCS',
        ]

        cases = [
            ({'INVENTREE_PKG_INSTALLER': 'PKG'}, 'PKG'),
            ({'INVENTREE_PKG_INSTALLER': 'PKG', 'INVENTREE_DOCKER': 'True'}, 'PKG'),
            ({'INVENTREE_DEVCONTAINER': 'True'}, 'DEV'),
            ({'INVENTREE_DEVCONTAINER': 'True', 'INVENTREE_DOCKER': 'True'}, 'DEV'),
            ({'INVENTREE_DOCKER': 'True'}, 'DOC'),
        ]

        for envs, expected in cases:
            with (
                in_env_context({}),
                mock.patch.object(tasks, 'get_version_vals', return_value={}),
                mock.patch.object(config, 'load_version_file'),
            ):
                for flag in flags:
                    os.environ.pop(flag, None)
                os.environ.update(envs)

                self.assertEqual(tasks.get_install_type(), expected, envs)
                self.assertEqual(config.inventreeInstaller(), expected, envs)

        # Bare metal / unknown: tasks.py reports None, the backend None or 'GIT' (for a git checkout)
        with (
            in_env_context({}),
            override_settings(DOCKER=False),
            mock.patch.object(tasks, 'get_version_vals', return_value={}),
            mock.patch.object(config, 'load_version_file'),
        ):
            for flag in flags:
                os.environ.pop(flag, None)
            self.assertIsNone(tasks.get_install_type())
            self.assertIn(config.inventreeInstaller(), [None, 'GIT'])

        # ReadTheDocs is only reported by tasks.py
        with (
            in_env_context({'READTHEDOCS': 'True'}),
            mock.patch.object(tasks, 'get_version_vals', return_value={}),
        ):
            for flag in flags[:-1]:
                os.environ.pop(flag, None)
            self.assertEqual(tasks.get_install_type(), 'RTD')

        # Package installs mark themselves in the VERSION file
        with (
            in_env_context({}),
            mock.patch.object(
                tasks,
                'get_version_vals',
                return_value={'INVENTREE_PKG_INSTALLER': 'PKG'},
            ),
        ):
            for flag in flags:
                os.environ.pop(flag, None)
            self.assertEqual(tasks.get_install_type(), 'PKG')

            # ...which is required for path based detection
            with mock.patch.object(
                tasks.sys, 'argv', ['/opt/inventree/env/bin/invoke', 'version']
            ):
                self.assertTrue(tasks.is_pkg_installer_by_path())

        # A bare metal install at the package installer's path is not a package install
        with (
            in_env_context({}),
            mock.patch.object(tasks, 'get_version_vals', return_value={}),
            mock.patch.object(
                tasks.sys, 'argv', ['/opt/inventree/env/bin/invoke', 'version']
            ),
        ):
            for flag in flags:
                os.environ.pop(flag, None)
            self.assertIsNone(tasks.get_install_type())
            self.assertFalse(tasks.is_pkg_installer_by_path())


class TestInstanceName(InvenTreeTestCase):
    """Unit tests for instance name."""

    def test_instance_name(self):
        """Test instance name settings."""
        # default setting
        self.assertEqual(version.inventreeInstanceTitle(), 'InvenTree')

        # set up required setting
        InvenTreeSetting.set_setting('INVENTREE_INSTANCE_TITLE', True, self.user)
        InvenTreeSetting.set_setting('INVENTREE_INSTANCE', 'Testing title', self.user)

        self.assertEqual(version.inventreeInstanceTitle(), 'Testing title')

        try:
            from django.contrib.sites.models import Site
        except (ImportError, RuntimeError):
            # Multi-site support not enabled
            return

        # The site should also be changed
        site_obj = Site.objects.all().order_by('id').first()
        assert site_obj is not None
        self.assertEqual(site_obj.name, 'Testing title')

    @override_settings(SITE_URL=None)
    def test_instance_url(self):
        """Test instance url settings."""
        # Set up required setting
        InvenTreeSetting.set_setting(
            'INVENTREE_BASE_URL', 'http://127.1.2.3', self.user
        )

        # No further tests if multi-site support is not enabled
        if not settings.SITE_MULTI:
            return

        # The site should also be changed
        try:
            from django.contrib.sites.models import Site

            site_obj = Site.objects.all().order_by('id').first()
            assert site_obj is not None
            self.assertEqual(site_obj.domain, 'http://127.1.2.3')
        except Exception:
            pass


class TestOffloadTask(InvenTreeTestCase):
    """Tests for offloading tasks to the background worker."""

    fixtures = ['category', 'part', 'location', 'stock']

    def test_offload_tasks(self):
        """Test that we can offload various tasks to the background worker thread.

        This set of tests also ensures that various types of objects
        can be encoded by the django-q serialization layer!

        Note that as the background worker is not actually running for the tests,
        the call to 'offload_task' won't really *do* anything!

        However, it serves as a validation that object serialization works!

        Ref: https://github.com/inventree/InvenTree/pull/3273
        """
        self.assertTrue(
            offload_task(
                'dummy_tasks.stock',
                item=StockItem.objects.get(pk=1),
                loc=StockLocation.objects.get(pk=1),
                force_async=True,
            )
        )

        self.assertTrue(
            offload_task('dummy_task.numbers', 1, 2, 3, 4, 5, force_async=True)
        )

        # Offload a dummy task, but force sync
        # This should fail, because the function does not exist
        with self.assertLogs(logger='inventree', level='WARNING') as log:
            self.assertFalse(
                offload_task('dummy_task.numbers', 1, 1, 1, force_sync=True)
            )

            self.assertIn("No module named \\'dummy_task\\'", str(log.output))

        # Offload dummy task with a Part instance
        # This should succeed, ensuring that the Part instance is correctly pickled
        self.assertTrue(
            offload_task(
                'dummy_tasks.parts',
                part=Part.objects.get(pk=1),
                cat=PartCategory.objects.get(pk=1),
                force_async=True,
            )
        )

    def test_daily_holdoff(self):
        """Tests for daily task holdoff helper functions."""
        import InvenTree.tasks

        with self.assertLogs(logger='inventree', level='INFO') as cm:
            # With a non-positive interval, task will not run
            result = InvenTree.tasks.check_daily_holdoff('some_task', 0)
            self.assertFalse(result)
            self.assertIn('Specified interval', str(cm.output))

        with self.assertLogs(logger='inventree', level='INFO') as cm:
            # First call should run without issue
            result = InvenTree.tasks.check_daily_holdoff('dummy_task')
            self.assertTrue(result)
            self.assertIn(
                'Logging task attempt for dummy_task', str(cm.output).replace("\\'", '')
            )

        with self.assertLogs(logger='inventree', level='INFO') as cm:
            # An attempt has been logged, but it is too recent
            result = InvenTree.tasks.check_daily_holdoff('dummy_task')
            self.assertFalse(result)
            self.assertIn(
                'Last attempt for dummy_task was too recent',
                str(cm.output).replace("\\'", ''),
            )

        # Mark last attempt a few days ago - should now return True
        t_old = datetime.now() - timedelta(days=3)
        t_old = t_old.isoformat()
        InvenTreeSetting.set_setting('_dummy_task_ATTEMPT', t_old, None)

        result = InvenTree.tasks.check_daily_holdoff('dummy_task', 5)
        self.assertTrue(result)

        # Last attempt should have been updated
        self.assertNotEqual(
            t_old, InvenTreeSetting.get_setting('_dummy_task_ATTEMPT', '', cache=False)
        )

        # Last attempt should prevent us now
        with self.assertLogs(logger='inventree', level='INFO') as cm:
            result = InvenTree.tasks.check_daily_holdoff('dummy_task')
            self.assertFalse(result)
            self.assertIn(
                'Last attempt for dummy_task was too recent',
                str(cm.output).replace("\\'", ''),
            )

        # Configure so a task was successful too recently
        InvenTreeSetting.set_setting('_dummy_task_ATTEMPT', t_old, None)
        InvenTreeSetting.set_setting('_dummy_task_SUCCESS', t_old, None)

        with self.assertLogs(logger='inventree', level='INFO') as cm:
            result = InvenTree.tasks.check_daily_holdoff('dummy_task', 7)
            self.assertFalse(result)
            self.assertIn('Last successful run for', str(cm.output))

            result = InvenTree.tasks.check_daily_holdoff('dummy_task', 2)
            self.assertTrue(result)


class BarcodeMixinTest(InvenTreeTestCase):
    """Tests for the InvenTreeBarcodeMixin mixin class."""

    def test_barcode_model_type(self):
        """Test that the barcode_model_type property works for each class."""
        from part.models import Part
        from stock.models import StockItem, StockLocation

        self.assertEqual(Part.barcode_model_type(), 'part')
        self.assertEqual(StockItem.barcode_model_type(), 'stockitem')
        self.assertEqual(StockLocation.barcode_model_type(), 'stocklocation')

    def test_barcode_hash(self):
        """Test that the barcode hashing function provides correct results."""
        # Test multiple values for the hashing function
        # This is to ensure that the hash function is always "backwards compatible"
        hashing_tests = {
            'abcdefg': '7ac66c0f148de9519b8bd264312c4d64',
            'ABCDEFG': 'bb747b3df3130fe1ca4afa93fb7d97c9',
            '1234567': 'fcea920f7412b5da7be0cf42b8c93759',
            '{"part": 17, "stockitem": 12}': 'c88c11ed0628eb7fef0d59b098b96975',
        }

        for barcode, expected in hashing_tests.items():
            self.assertEqual(InvenTree.helpers.hash_barcode(barcode), expected)


class SanitizerTest(TestCase):
    """Simple tests for sanitizer functions."""

    def test_sanitize_token(self):
        """Test that sanitize_token never exposes a full (or near-full) value."""
        sanitize = InvenTree.helpers.sanitize_token

        # Long values keep the front and back sections
        value = 'inv-2-' + 'a' * 20 + '.' + 'b' * 40 + '-20261101'
        result = sanitize(value)
        self.assertEqual(len(result), len(value))
        self.assertTrue(result.startswith(value[:8]))
        self.assertTrue(result.endswith(value[-12:]))
        self.assertIn('*' * (len(value) - 20), result)

        # Short values are almost entirely masked
        for value in ['', 'a', 'abcd123', 'x' * 20, 'y' * 21]:
            result = sanitize(value)
            self.assertEqual(len(result), len(value))
            if value:
                self.assertNotEqual(result, value)

        self.assertEqual(sanitize('abcd123'), 'a******')
        self.assertEqual(sanitize('0123456789abcdefghij'), '01234*' + '*' * 14)

    def test_svg_sanitizer(self):
        """Test that SVGs are sanitized accordingly."""
        valid_string = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" id="svg2" height="400" width="400">{0}
        <path id="path1" d="m -151.78571,359.62883 v 112.76373 l 97.068507,-56.04253 V 303.14815 Z" style="fill:#ddbc91"></path>
        </svg>"""
        dangerous_string = valid_string.format('<script>alert();</script>')

        # Test that valid string passes through unchanged
        self.assertEqual(valid_string, sanitize_svg(valid_string))

        # Test that invalid string is cleaned
        self.assertNotEqual(dangerous_string, sanitize_svg(dangerous_string))

    def test_svg_sanitizer_smil_bypass(self):
        """Test that SMIL animation elements cannot be used to smuggle a javascript: URL.

        A <set>/<animate>/<animateTransform> element can assign a `javascript:` value to
        another element's `href`/`xlink:href` at render time via its `to`/`from`/`values`
        attribute. These attributes are not treated as URLs by the sanitizer, so simply
        stripping `javascript:` from `href`-like attributes is not sufficient - the
        elements themselves must not be permitted.
        """
        malicious_string = """<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">
        <a xlink:href="https://example.com">
        <set attributeName="xlink:href" to="javascript:alert(document.domain)" />
        <text x="10" y="20">Click me</text>
        </a>
        </svg>"""

        cleaned = sanitize_svg(malicious_string)

        self.assertNotIn('javascript:', cleaned)
        self.assertNotIn('<set', cleaned)


class MagicLoginTest(InvenTreeTestCase):
    """Test magic login token generation."""

    @override_settings(MAGIC_LINK_ENABLED=True)
    def test_generation(self):
        """Test that magic login tokens are generated correctly."""
        # User does not exists
        resp = self.client.post(reverse('sesame-generate'), {'email': 1})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {'status': 'ok'})
        self.assertEqual(len(mail.outbox), 0)

        # User exists
        resp = self.client.post(reverse('sesame-generate'), {'email': self.user.email})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {'status': 'ok'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, '[InvenTree] Log in to the app')

        # Check that the token is in the email
        self.assertIn(f'{settings.SITE_URL}/api/email/login/', mail.outbox[0].body)
        token = mail.outbox[0].body.split('/')[-1].split('\n')[0][8:]
        # Note: Do not update the last login time, as this would invalidate the token
        self.assertEqual(get_user(token, update_last_login=False), self.user)

        # Log user off
        self.client.logout()

        # Check that the login works
        resp = self.client.get(reverse('sesame-login') + '?sesame=' + token)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, '/api/auth/login-redirect/')
        # And we should be logged in again
        self.assertEqual(resp.wsgi_request.user, self.user)

    @override_settings(MAGIC_LINK_ENABLED=True)
    def test_single_use(self):
        """Test that a magic login link can only be used once."""

        def request_token():
            mail.outbox.clear()
            self.client.post(reverse('sesame-generate'), {'email': self.user.email})
            return mail.outbox[0].body.split('/')[-1].split('\n')[0][8:]

        def magic_login(token, expected_code):
            self.client.logout()
            resp = self.client.get(reverse('sesame-login') + '?sesame=' + token)
            self.assertEqual(resp.status_code, expected_code)
            self.assertEqual(
                resp.wsgi_request.user.is_authenticated, expected_code == 302
            )

        # Request multiple links - using one of them invalidates them all
        first = request_token()
        second = request_token()

        magic_login(first, 302)
        magic_login(first, 403)
        magic_login(second, 403)

        # A link is also invalidated if the user logs in by other means
        token = request_token()
        self.assertTrue(
            self.client.login(username=self.username, password=self.password)
        )
        magic_login(token, 403)

        # A new link can be used
        magic_login(request_token(), 302)

        # Links can be used multiple times, if the restriction is disabled
        with self.settings(SESAME_ONE_TIME=False):
            token = request_token()
            magic_login(token, 302)
            magic_login(token, 302)

    def test_disabled_magic_link(self):
        """Test that magic login generation and login are rejected when disabled."""
        with self.settings(MAGIC_LINK_ENABLED=True):
            resp = self.client.post(
                reverse('sesame-generate'), {'email': self.user.email}
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data, {'status': 'ok'})
            self.assertEqual(len(mail.outbox), 1)
            token = mail.outbox[0].body.split('/')[-1].split('\n')[0][8:]

        # not login
        resp = self.client.get(reverse('sesame-login') + '?sesame=' + token)
        self.assertEqual(resp.status_code, 403)

        # no generation by default
        resp = self.client.post(reverse('sesame-generate'), {'email': self.user.email})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data, {'status': 'error'})
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(MAGIC_LINK_ENABLED=True)
    def test_duplicate_email(self):
        """Test that duplicate email addresses do not raise a server error."""
        User = get_user_model()
        User.objects.create_user(
            username='duplicate', email=self.user.email, password='password'
        )

        resp = self.client.post(reverse('sesame-generate'), {'email': self.user.email})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {'status': 'ok'})
        self.assertEqual(len(mail.outbox), 0)

        # The link is sent to the user who has verified the address
        EmailAddress.objects.update_or_create(
            user=self.user, email=self.user.email, defaults={'verified': True}
        )

        resp = self.client.post(reverse('sesame-generate'), {'email': self.user.email})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        token = mail.outbox[0].body.split('/')[-1].split('\n')[0][8:]
        self.assertEqual(get_user(token, update_last_login=False), self.user)

    @override_settings(MAGIC_LINK_ENABLED=True)
    def test_forged_host_header(self):
        """Emailed login and password reset links must not use the request Host header.

        With a permissive ALLOWED_HOSTS, an anonymous user could otherwise send a
        forged Host and have the token mailed inside a link to their own server.
        """
        self.client.logout()
        site_url = 'https://inventree.example.com'
        requests = [
            (reverse('sesame-generate'), '/api/email/login/?sesame='),
            ('/api/auth/v1/auth/password/request', '/web/set-password?key='),
        ]

        # CustomAccountAdapter only sends mail if EMAIL_HOST is configured
        with self.settings(
            ALLOWED_HOSTS=['*'],
            SITE_URL=site_url,
            EMAIL_HOST='localhost',
            TESTING_BYPASS_MAILCHECK=True,
        ):
            for url, path in requests:
                mail.outbox.clear()
                resp = self.client.post(
                    url,
                    {'email': self.user.email},
                    content_type='application/json',
                    HTTP_HOST='attacker.example',
                )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(len(mail.outbox), 1)

                body = mail.outbox[0].body
                self.assertIn(site_url + path, body)
                self.assertNotIn('attacker.example', body)

    @override_settings(MAGIC_LINK_ENABLED=True)
    def test_mfa_user_rejected(self):
        """Test that a magic login link is rejected for MFA-enabled users."""

        def magic_login():
            self.client.logout()
            mail.outbox.clear()
            self.client.post(reverse('sesame-generate'), {'email': self.user.email})
            token = mail.outbox[0].body.split('/')[-1].split('\n')[0][8:]
            return self.client.get(reverse('sesame-login') + '?sesame=' + token)

        # default works
        resp = magic_login()
        self.assertTrue(resp.wsgi_request.user.is_authenticated)

        # now enroll the user in MFA
        Authenticator.objects.create(
            user=self.user,
            type=Authenticator.Type.TOTP,
            data={'secret': 'JBSWY3DPEHPK3PXP'},
        )
        resp = magic_login()
        self.assertFalse(resp.wsgi_request.user.is_authenticated)
        self.assertIn(self.client.get(reverse('api-user-me')).status_code, (401, 403))

    def test_failed_password_login(self):
        """A failed username/password login must not raise an exception."""
        from django.contrib.auth import authenticate
        from django.contrib.auth.signals import user_login_failed

        failed = []

        def on_failed(sender, credentials, **kwargs):
            failed.append(credentials.get('username'))

        user_login_failed.connect(on_failed)

        try:
            for username, password in [
                (self.username, 'wrong-password'),
                ('no-such-user', 'any-password'),
            ]:
                with self.subTest(username=username):
                    self.assertIsNone(
                        authenticate(None, username=username, password=password)
                    )
        finally:
            user_login_failed.disconnect(on_failed)

        self.assertEqual(failed, [self.username, 'no-such-user'])

        # Correct credentials still authenticate
        self.assertEqual(
            authenticate(None, username=self.username, password=self.password),
            self.user,
        )

        # A failed login through the client is a normal failure, not an exception
        self.client.logout()
        self.assertFalse(
            self.client.login(username=self.username, password='wrong-password')
        )

    @override_settings(MAGIC_LINK_ENABLED=True)
    def test_backend_token_login(self):
        """The magic login backend still authenticates a valid sesame token."""
        from django.contrib.auth import authenticate

        # The token depends on the last login time, which was updated in setUp
        self.user.refresh_from_db()
        token = get_token(self.user)

        self.assertEqual(authenticate(None, sesame=token), self.user)
        self.assertIsNone(authenticate(None, sesame='not-a-valid-token'))


class MaintenanceModeTest(InvenTreeTestCase):
    """Unit tests for maintenance mode."""

    def test_basic(self):
        """Test basic maintenance mode operation."""
        for value in [False, True, False]:
            set_maintenance_mode(value)
            self.assertEqual(get_maintenance_mode(), value)

        # API request is blocked in maintenance mode
        set_maintenance_mode(True)

        response = self.client.get('/api/')
        self.assertEqual(response.status_code, 503)

        set_maintenance_mode(False)

        response = self.client.get('/api/')
        self.assertEqual(response.status_code, 200)

    def test_timestamp(self):
        """Test that the timestamp value is interpreted correctly."""
        KEY = '_MAINTENANCE_MODE'

        # Deleting the setting means maintenance mode is off
        InvenTreeSetting.objects.filter(key=KEY).delete()

        self.assertFalse(get_maintenance_mode())

        def set_timestamp(value):
            InvenTreeSetting.set_setting(KEY, value, None)

        # Test blank value
        set_timestamp('')
        self.assertFalse(get_maintenance_mode())

        # Test timestamp in the past
        ts = datetime.now() - timedelta(minutes=10)
        set_timestamp(ts.isoformat())
        self.assertFalse(get_maintenance_mode())

        # Test timestamp in the future
        ts = datetime.now() + timedelta(minutes=10)
        set_timestamp(ts.isoformat())
        self.assertTrue(get_maintenance_mode())

        # Set to false, check for empty string
        set_maintenance_mode(False)
        self.assertFalse(get_maintenance_mode())
        self.assertEqual(InvenTreeSetting.get_setting(KEY, None), '')


class ClassValidationMixinTest(TestCase):
    """Tests for the ClassValidationMixin class."""

    class BaseTestClass(ClassValidationMixin):
        """A valid class that inherits from ClassValidationMixin."""

        NAME: str

        def test(self):
            """Test function."""

        def test1(self):
            """Test function."""

        def test2(self):
            """Test function."""

        required_attributes = ['NAME']
        required_overrides = [test, [test1, test2]]

    class InvalidClass:
        """An invalid class that does not inherit from ClassValidationMixin."""

    def test_valid_class(self):
        """Test that a valid class passes the validation."""

        class TestClass(self.BaseTestClass):  # ty: ignore[unsupported-base]
            """A valid class that inherits from BaseTestClass."""

            NAME = 'Test'

            def test(self):
                """Test function."""

            def test2(self):
                """Test function."""

        TestClass.validate()

    def test_invalid_class(self):
        """Test that an invalid class fails the validation."""

        class TestClass1(self.BaseTestClass):  # ty: ignore[unsupported-base]
            """A bad class that inherits from BaseTestClass."""

        with self.assertRaisesRegex(
            NotImplementedError,
            r'\'<.*TestClass1\'>\' did not provide the following attributes: NAME and did not override the required attributes: test, one of test1 or test2',
        ):
            TestClass1.validate()

        class TestClass2(self.BaseTestClass):  # ty: ignore[unsupported-base]
            """A bad class that inherits from BaseTestClass."""

            NAME = 'Test'

            def test2(self):
                """Test function."""

        with self.assertRaisesRegex(
            NotImplementedError,
            r'\'<.*TestClass2\'>\' did not override the required attributes: test',
        ):
            TestClass2.validate()


class ClassProviderMixinTest(TestCase):
    """Tests for the ClassProviderMixin class."""

    class TestClass(ClassProviderMixin):
        """This class is a dummy class to test the ClassProviderMixin."""

    def test_get_provider_file(self):
        """Test the get_provider_file function."""
        self.assertEqual(self.TestClass.get_provider_file(), __file__)

    def test_provider_plugin(self):
        """Test the provider_plugin function."""
        self.assertEqual(self.TestClass.get_provider_plugin(), None)

    def test_get_is_builtin(self):
        """Test the get_is_builtin function."""
        self.assertTrue(self.TestClass.get_is_builtin())


class SchemaPostprocessingTest(TestCase):
    """Tests for schema postprocessing functions."""

    def create_result_structure(self):
        """Create a schema dict structure representative of the spectacular-generated on."""
        return {
            'openapi': {},
            'info': {},
            'paths': {},
            'components': {
                'examples': {},
                'parameters': {},
                'requestBodies': {},
                'responses': {},
                'schemas': {},
                'securitySchemes': {},
            },
            'servers': {},
            'externalDocs': {},
        }

    def test_postprocess_required_nullable(self):
        """Verify that only selected elements are removed from required list."""
        result_in = self.create_result_structure()
        schemas_in = result_in.get('components').get('schemas')

        schemas_in['SalesOrder'] = {
            'properties': {
                'pk': {'type': 'integer', 'readOnly': True, 'title': 'ID'},
                'customer_detail': {
                    'allOf': [{'$ref': '#/components/schemas/CompanyBrief'}],
                    'readOnly': True,
                    'nullable': True,
                },
            },
            'required': ['customer_detail', 'pk'],
        }

        schemas_in['SalesOrderShipment'] = {
            'properties': {
                'order_detail': {
                    'allOf': [{'$ref': '#/components/schemas/SalesOrder'}],
                    'readOnly': True,
                    'nullable': True,
                }
            },
            'required': ['order_detail'],
        }

        result_out = schema.postprocess_required_nullable(result_in, {}, {}, {})
        schemas_out = result_out.get('components').get('schemas')

        # only intended elements removed (read-only, required, and object type)
        self.assertIn('pk', schemas_out.get('SalesOrder')['required'])
        self.assertNotIn('customer_detail', schemas_out.get('SalesOrder')['required'])
        # required key removed when empty
        self.assertNotIn('required', schemas_out.get('SalesOrderShipment'))

    def test_file_field_request_schema_binary(self):
        """Verify only request file fields are exposed as binary."""
        auto_schema = object.__new__(schema.ExtendedAutoSchema)

        mapped_schemas = [
            {'type': 'string', 'format': 'uri', 'nullable': True},
            {'type': 'string', 'format': 'uri'},
            {'type': 'string', 'format': 'uri', 'nullable': True},
        ]

        with mock.patch(
            'drf_spectacular.openapi.AutoSchema._map_serializer_field',
            side_effect=mapped_schemas,
        ):
            file_request = auto_schema._map_serializer_field(
                serializers.FileField(allow_null=True), 'request'
            )
            url_request = auto_schema._map_serializer_field(
                serializers.URLField(), 'request'
            )
            file_response = auto_schema._map_serializer_field(
                serializers.FileField(allow_null=True), 'response'
            )

        self.assertEqual(file_request['format'], 'binary')
        self.assertTrue(file_request['nullable'])
        self.assertEqual(url_request['format'], 'uri')
        self.assertEqual(file_response['format'], 'uri')


class URLCompatibilityTest(InvenTreeTestCase):
    """Unit test for legacy URL compatibility."""

    URL_MAPPINGS = [
        ('/index/', '/web'),
        ('/part/1/', '/web/part/1/'),
        ('/company/customers/', '/web/sales/index/customers'),
        ('/build/3/', '/web/manufacturing/build-order/3'),
        ('/stock/item/1/', '/web/stock/item/1/'),
    ]

    @override_settings(
        SITE_URL='http://testserver', CSRF_TRUSTED_ORIGINS=['http://testserver']
    )
    def test_legacy_urls(self):
        """Test legacy URLs."""
        for old_url, new_url in self.URL_MAPPINGS:
            response = self.client.get(old_url)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response['Location'], new_url)


class InvenTreeAppConfigTests(TestCase):
    """Tests the app configuration setup stuff."""

    def test_check_pre_migration(self):
        """Test all startup checks for partially applied pre-1.0.0 migrations."""
        apps.PRE_1_0_0_CHECK_DONE = True
        self.config = apps.InvenTreeConfig('InvenTree', import_module('InvenTree'))

        with self.subTest('already checked'):
            with patch.object(
                apps.InvenTree.ready, 'canAppAccessDatabase'
            ) as can_access:
                self.config.check_pre_1_0_0_upgrade()

            can_access.assert_not_called()

        apps.PRE_1_0_0_CHECK_DONE = False
        with self.subTest('database unavailable'):
            with patch.object(
                apps.InvenTree.ready, 'canAppAccessDatabase', return_value=False
            ) as can_access:
                self.config.check_pre_1_0_0_upgrade()

            can_access.assert_called_once_with(allow_plugins=True)

        with self.subTest('no stuck apps'):
            with patch.object(
                apps.InvenTree.ready, 'canAppAccessDatabase', return_value=True
            ):
                self.config.check_pre_1_0_0_upgrade()

            self.assertTrue(apps.PRE_1_0_0_CHECK_DONE)

        apps.PRE_1_0_0_CHECK_DONE = False
        with self.subTest('stuck apps'):
            with (
                patch.object(
                    apps.InvenTree.ready, 'canAppAccessDatabase', return_value=True
                ),
                patch.object(
                    MigrationRecorder,
                    'applied_migrations',
                    return_value={('part', '0003_auto_20190525_2226')},
                ),
            ):
                with self.assertRaises(SystemExit) as raised:
                    self.config.check_pre_1_0_0_upgrade()

            self.assertEqual(raised.exception.code, 1)
            self.assertFalse(apps.PRE_1_0_0_CHECK_DONE)


class LegacyModelImportTest(TestCase):
    """Tests for model classes which have been moved out of the InvenTree.models module."""

    def test_legacy_imports(self):
        """Classes which were previously defined in InvenTree.models must remain importable.

        Migration files generated by plugins refer to these classes by their old path,
        so a missing class prevents any database migrations from being run.
        """
        import InvenTree.models

        for name in [
            'ContentTypeMixin',
            'DiffMixin',
            'InvenTreeAttachmentMixin',
            'InvenTreeAuditMixin',
            'InvenTreeBarcodeMixin',
            'InvenTreeImageMixin',
            'InvenTreeMetadataModel',
            'InvenTreeModel',
            'InvenTreeNoteMixin',
            'InvenTreeParameterMixin',
            'InvenTreePermissionCheckMixin',
            'InvenTreeTagsMixin',
            'InvenTreeTree',
            'MetadataMixin',
            'PathStringMixin',
            'PluginValidationMixin',
            'ReferenceIndexingMixin',
        ]:
            with self.subTest(name=name):
                self.assertTrue(hasattr(InvenTree.models, name))

    def test_legacy_migration_bases(self):
        """A model state which uses the old base class paths can be rendered."""
        from django.db import models
        from django.db.migrations.state import ModelState, ProjectState

        import InvenTree.models

        state = ProjectState()
        state.add_model(
            ModelState(
                app_label='legacy_plugin',
                name='LegacyModel',
                fields=[('id', models.AutoField(primary_key=True))],
                bases=(
                    InvenTree.models.ContentTypeMixin,
                    InvenTree.models.PluginValidationMixin,
                    models.Model,
                ),
            )
        )

        model = state.apps.get_model('legacy_plugin', 'LegacyModel')
        self.assertTrue(issubclass(model, InvenTree.models.ContentTypeMixin))
