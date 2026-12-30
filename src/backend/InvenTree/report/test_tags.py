"""Test for custom report tags."""

import base64
import hashlib
import io
import re
from decimal import Decimal
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django.utils.safestring import SafeString

from djmoney.money import Money
from PIL import Image

from common.models import InvenTreeSetting, Note, Parameter, ParameterTemplate
from common.settings import set_global_setting
from InvenTree.unit_test import InvenTreeTestCase
from part.models import Part
from part.test_api import PartImageTestMixin
from report.templatetags import barcode as barcode_tags
from report.templatetags import report as report_tags


class RaiseErrorTagTest(SimpleTestCase):
    """Test deliberate validation failures in templates."""

    def test_raise_error(self):
        """Literal and variable messages are preserved by the template tag."""
        message = 'Serial number is required for this label'

        for argument in [f'"{message}"', 'error_message']:
            with self.subTest(argument=argument):
                template = Template(
                    '{% load report %}{% raise_error ' + argument + ' %}'
                )
                with self.assertRaises(ValidationError) as raised:
                    template.render(Context({'error_message': message}))

                self.assertEqual(raised.exception.messages, [message])

    def test_conditional_failure(self):
        """A tag inside a false condition does not stop rendering."""
        template = Template(
            '{% load report %}'
            '{% if not stock_item.serial %}{% raise_error "Serial required" %}{% endif %}'
            '{{ stock_item.serial }}'
        )
        self.assertEqual(
            template.render(Context({'stock_item': {'serial': '123'}})), '123'
        )


class ReportTagTest(PartImageTestMixin, InvenTreeTestCase):
    """Unit tests for the report template tags."""

    def test_regional_formatting(self):
        """User preferences apply to modern and legacy tags without changing data."""
        from datetime import datetime
        from types import SimpleNamespace

        from common.locales import regional_locale_context
        from InvenTree.templatetags import inventree_extras

        dt = datetime(2026, 6, 19, 15, 30, tzinfo=ZoneInfo('UTC'))
        set_global_setting('REGIONAL_LOCALE', '')
        self.assertEqual(inventree_extras.render_date(dt), '2026-06-19')
        self.assertEqual(inventree_extras.decimal('1234.50'), '1234.5')

        set_global_setting('REGIONAL_LOCALE', 'en-NL')
        user = SimpleNamespace(profile=SimpleNamespace(regional_locale='de-DE'))
        with regional_locale_context(user):
            self.assertEqual(
                report_tags.format_number('1234.5', separator=True), '1.234,5'
            )
            self.assertEqual(report_tags.format_date(dt), '19.06.2026')
            self.assertEqual(
                report_tags.format_datetime(dt, timezone='UTC'), '19.06.2026, 15:30:00'
            )
            self.assertEqual(inventree_extras.decimal('1234.50'), '1234,5')
            self.assertEqual(inventree_extras.render_date(dt), '19.06.2026')
            self.assertEqual(
                report_tags.format_number(1234.5, locale='en-US'), '1234.5'
            )
            self.assertEqual(report_tags.format_date(dt, fmt='%Y-%m-%d'), '2026-06-19')
            self.assertIn(
                '1.234,50',
                report_tags.render_currency(1234.5, currency='EUR', decimal_places=2),
            )

        self.assertEqual(report_tags.format_date(dt), '19 Jun 2026')

    def debug_mode(self, value: bool):
        """Enable or disable debug mode for reports."""
        InvenTreeSetting.set_setting('REPORT_DEBUG_MODE', value, change_user=None)

    def test_getindex(self):
        """Tests for the 'getindex' template tag."""
        fn = report_tags.getindex
        data = [1, 2, 3, 4, 5, 6]

        # Out of bounds or invalid
        self.assertEqual(fn(data, -1), None)
        self.assertEqual(fn(data, 99), None)
        self.assertEqual(fn(data, 'xx'), None)

        for idx in range(len(data)):
            self.assertEqual(fn(data, idx), data[idx])

    def test_getkey(self):
        """Tests for the 'getkey' template tag."""
        data = {'hello': 'world', 'foo': 'bar', 'with spaces': 'withoutspaces', 1: 2}

        # Valid case
        for k, v in data.items():
            self.assertEqual(report_tags.getkey(data, k), v)

        # Error case
        self.assertEqual(
            None, report_tags.getkey('not a container', 'not-a-key', 'a value')
        )

    def test_get_set_var(self):
        """Tests for the 'get_var' and 'set_var' template tags."""
        # Directly exercise the tag functions against a report-shaped context
        context = Context({'report_vars': {}})

        # Not yet set - should return the backup value
        self.assertIsNone(report_tags.get_var(context, 'foo'))
        self.assertEqual(report_tags.get_var(context, 'foo', 'backup'), 'backup')

        # set_var renders no output, and stores the value for later retrieval
        self.assertEqual(report_tags.set_var(context, 'foo', 'bar'), '')
        self.assertEqual(report_tags.get_var(context, 'foo'), 'bar')

        # Overwrite the value
        report_tags.set_var(context, 'foo', 'baz')
        self.assertEqual(report_tags.get_var(context, 'foo'), 'baz')

        # A non-string name is rejected
        report_tags.set_var(context, 123, 'nope')
        self.assertNotIn(123, context['report_vars'])

        # If the report context is missing (or malformed), fail safe rather than crash
        broken_context = Context({'report_vars': 'not-a-dict'})
        self.assertEqual(report_tags.set_var(broken_context, 'foo', 'bar'), '')
        self.assertEqual(report_tags.get_var(broken_context, 'foo', 'backup'), 'backup')

        missing_context = Context({})
        report_tags.set_var(missing_context, 'foo', 'bar')
        self.assertEqual(
            report_tags.get_var(missing_context, 'foo', 'backup'), 'backup'
        )

        # set_var / get_var must not expose or mutate other context variables
        full_context = Context({'report_vars': {}, 'user': 'sensitive-user-object'})
        report_tags.set_var(full_context, 'user', 'hijacked')
        self.assertEqual(full_context['user'], 'sensitive-user-object')
        self.assertEqual(full_context['report_vars']['user'], 'hijacked')

        # Exercise the tags via full template rendering, to confirm that a variable
        # set inside a {% for %} loop remains visible outside of the loop
        # (unlike Django's built-in scoping rules for block-local context changes),
        # which is what makes these tags useful for accumulating totals.
        template = Template(
            '{% load report %}'
            '{% set_var "total" 0 %}'
            '{% for value in values %}'
            '{% get_var "total" as total %}'
            '{% add total value as running_total %}'
            '{% set_var "total" running_total %}'
            '{% endfor %}'
            '{% get_var "total" as final_total %}'
            'Total: {{ final_total }}'
        )

        rendered = template.render(Context({'values': [1, 2, 3, 4], 'report_vars': {}}))
        self.assertIn('Total: 10', rendered)

        # Two separate renders must not share state
        context_a = Context({'report_vars': {}})
        context_b = Context({'report_vars': {}})
        report_tags.set_var(context_a, 'shared_name', 'value-a')
        report_tags.set_var(context_b, 'shared_name', 'value-b')
        self.assertEqual(report_tags.get_var(context_a, 'shared_name'), 'value-a')
        self.assertEqual(report_tags.get_var(context_b, 'shared_name'), 'value-b')

    def test_asset(self):
        """Tests for asset files."""
        # Test that an error is raised if the file does not exist
        for b in [True, False]:
            self.debug_mode(b)

            with self.assertRaises(FileNotFoundError):
                report_tags.asset('bad_file.txt', raise_error=True)

        # Test for missing file, no error
        self.assertIsNone(report_tags.asset('missing.txt'))

        self.assertIsNone(report_tags.asset(''))

        with self.assertRaises(ValueError):
            report_tags.asset('', raise_error=True)

        # Create an asset file
        asset_dir = settings.MEDIA_ROOT.joinpath('report', 'assets')
        asset_dir.mkdir(parents=True, exist_ok=True)
        asset_path = asset_dir.joinpath('test.txt')

        asset_path.write_text('dummy data')

        self.debug_mode(True)
        asset = report_tags.asset('test.txt')
        self.assertEqual(asset, '/media/report/assets/test.txt')

        # Ensure that a 'safe string' also works
        asset = report_tags.asset(SafeString('test.txt'))
        self.assertEqual(asset, '/media/report/assets/test.txt')

        self.debug_mode(False)
        asset = report_tags.asset('test.txt')
        assert asset is not None
        # Non-debug mode returns a base64 data: URI (no file:// URLs)
        self.assertIsNotNone(asset)
        self.assertTrue(asset.startswith('data:text/plain;base64,'))

        # Test for attempted path traversal
        with self.assertRaises(ValidationError):
            report_tags.asset('../../../report/assets/test.txt')

    def test_file_access(self):
        """Tests for media and static file access."""
        for fn in [None, '', '@@@@@@', 'fake_file.txt']:
            self.assertFalse(report_tags.media_file_exists(fn))
            self.assertFalse(report_tags.static_file_exists(fn))

        with self.assertRaises(FileNotFoundError):
            report_tags.get_media_file_contents('dummy_file.txt', raise_error=True)

        with self.assertRaises(ValueError):
            report_tags.get_static_file_contents(None, raise_error=True)

        # Try again, without throwing an error
        self.assertIsNone(
            report_tags.get_media_file_contents('dummy_file.txt', raise_error=False)
        )

    def test_uploaded_image(self):
        """Tests for retrieving uploaded images."""
        # Test for a missing image
        for b in [True, False]:
            self.debug_mode(b)

            with self.assertRaises(FileNotFoundError):
                report_tags.uploaded_image(
                    '/part/something/test.png', replace_missing=False
                )

            img = str(report_tags.uploaded_image('/part/something/other.png'))

            if b:
                self.assertIn('blank_image.png', img)
            else:
                self.assertIn('data:image/png;charset=utf-8;base64,', img)

        # Create a dummy image
        img_path = 'part/images/'
        img_path = settings.MEDIA_ROOT.joinpath(img_path)
        img_file = img_path.joinpath('test.jpg')

        img_path.mkdir(parents=True, exist_ok=True)
        img_file.write_text('dummy data')

        # Test in debug mode. Returns blank image as dummy file is not a valid image
        self.debug_mode(True)
        img = report_tags.uploaded_image('part/images/test.jpg')
        self.assertEqual(img, '/static/img/blank_image.png')

        # Now, let's create a proper image
        img = Image.new('RGB', (128, 128), color='RED')
        img.save(img_file)

        # Try again
        img = report_tags.uploaded_image('part/images/test.jpg')
        self.assertEqual(img, '/media/part/images/test.jpg')

        # Ensure that a 'safe string' also works
        img = report_tags.uploaded_image(SafeString('part/images/test.jpg'))
        self.assertEqual(img, '/media/part/images/test.jpg')

        self.debug_mode(False)
        img = report_tags.uploaded_image('part/images/test.jpg')
        self.assertTrue(img.startswith('data:image/png;charset=utf-8;base64,'))

        img = report_tags.uploaded_image(SafeString('part/images/test.jpg'))
        self.assertTrue(img.startswith('data:image/png;charset=utf-8;base64,'))

        # Check width, height, rotate
        img = report_tags.uploaded_image(
            'part/images/test.jpg', width=100, height=200, rotate=90
        )
        self.assertTrue(img.startswith('data:image/png;charset=utf-8;base64,'))

        img = report_tags.uploaded_image('part/images/test.jpg', width=100)
        self.assertTrue(img.startswith('data:image/png;charset=utf-8;base64,'))

        # Invalid args
        img = report_tags.uploaded_image(
            'part/images/test.jpg', width='a', height='b', rotate='c'
        )
        self.assertTrue(img.startswith('data:image/png;charset=utf-8;base64,'))

        # Attempted path traversal
        with self.assertRaises(ValidationError):
            report_tags.uploaded_image('../../../part/images/test.jpg')

    def test_part_image(self):
        """Unit tests for the 'part_image' tag."""
        with self.assertRaises(ValidationError):
            report_tags.part_image(None)

        obj = Part.objects.create(name='test', description='test')
        self.create_test_image()
        obj.refresh_from_db()

        r = report_tags.part_image(obj, preview=True)
        self.assertIn('data:image/png;charset=utf-8;base64,', r)
        r = report_tags.part_image(obj, thumbnail=True)
        self.assertIn('data:image/png;charset=utf-8;base64,', r)

    def test_company_image(self):
        """Unit tests for the 'company_image' tag."""
        with self.assertRaises(TypeError):
            report_tags.company_image(None)
        with self.assertRaises(TypeError):
            report_tags.company_image(None, preview=True)
        with self.assertRaises(TypeError):
            report_tags.company_image(None, thumbnail=True)

    def test_internal_link(self):
        """Unit tests for the 'internal_link' tag."""
        # Test with a valid object
        obj = Part.objects.create(name='test', description='test')
        self.assertEqual(report_tags.internal_link(obj, 'test123'), 'test123')
        link = report_tags.internal_link(obj.get_absolute_url(), 'test')

        # Test might return one of two results, depending on test env
        # If INVENTREE_SITE_URL is not set in the CI environment, the link will be relative
        options = [
            f'<a href="http://localhost:8000/web/part/{obj.pk}">test</a>',
            f'<a href="/web/part/{obj.pk}">test</a>',
        ]

        self.assertIn(link, options)

        # Test with an invalid object
        link = report_tags.internal_link(None, None)
        self.assertEqual(link, 'None')

        # Unsafe text content is escaped
        payload = '"><script>alert(1)</script>'
        escaped = '&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;'

        link = report_tags.internal_link(obj.get_absolute_url(), payload)
        self.assertIn(f'>{escaped}</a>', link)
        self.assertNotIn('<script>', link)

        # Unsafe text is also escaped when no link can be constructed
        self.assertEqual(report_tags.internal_link(None, payload), escaped)

    def test_logo_image(self):
        """Unit tests for the 'logo_image' tag."""
        # In debug mode, a web-accessible URL to the logo is returned
        self.debug_mode(True)
        logo = report_tags.logo_image()
        self.assertIn('inventree.png', logo)
        self.assertNotIn('file://', logo)

        # Outside of debug mode, an embeddable base64 data URI is returned instead
        # of a file:// URL, which is no longer permitted in report templates
        self.debug_mode(False)
        logo = report_tags.logo_image()
        self.assertNotIn('file://', logo)
        self.assertTrue(logo.startswith('data:image/png;base64,'))

    def test_string_tags(self):
        """Simple tests for the string manipulation tags."""
        self.assertEqual(report_tags.uppercase('hello world'), 'HELLO WORLD')
        self.assertEqual(report_tags.lowercase('HELLO WORLD'), 'hello world')
        self.assertEqual(report_tags.titlecase('hello world'), 'Hello World')

        self.assertEqual(report_tags.strip('  hello world  '), 'hello world')  # noqa: B005
        self.assertEqual(report_tags.strip('  hello world  ', chars=' hd'), 'ello worl')  # noqa: B005
        self.assertEqual(report_tags.strip('xxhelloxx', chars='xy'), 'hello')  # noqa: B005

        self.assertEqual(report_tags.lstrip('  hello world  '), 'hello world  ')  # noqa: B005
        self.assertEqual(report_tags.rstrip('  world  ', chars=' dl'), '  wor')  # noqa: B005

        self.assertEqual(report_tags.split('a,b,c', separator=','), ['a', 'b', 'c'])
        self.assertEqual(report_tags.split('a,|,b|c', separator='|'), ['a,', ',b', 'c'])

        self.assertEqual(report_tags.join(['a', 'b', 'c'], separator=','), 'a,b,c')
        self.assertEqual(report_tags.join(['a', 'b', 'c'], separator='|'), 'a|b|c')
        self.assertEqual(report_tags.join(None, separator=','), '')

        self.assertEqual(report_tags.replace('hello world', 'world'), 'hello ')
        self.assertEqual(
            report_tags.replace('hello world', 'world', 'there'), 'hello there'
        )

        self.assertEqual(report_tags.first('hello world'), 'h')
        self.assertEqual(report_tags.last('hello world'), 'd')
        self.assertEqual(report_tags.length('hello world'), 11)
        self.assertEqual(report_tags.truncate('hello world', length=3), 'hel')
        self.assertEqual(report_tags.reverse('hello world'), 'dlrow olleh')

    def test_list_tags(self):
        """Simple tests for list manipulation tags."""
        self.assertEqual(report_tags.first([1, 2, 3]), 1)
        self.assertEqual(report_tags.last([1, 2, 3]), 3)
        self.assertEqual(report_tags.length([1, 2, 3]), 3)
        self.assertEqual(report_tags.reverse([1, 2, 3]), [3, 2, 1])
        self.assertEqual(report_tags.truncate([1, 2, 3], 2), [1, 2])
        self.assertEqual(report_tags.join([1, 2, 3], separator=','), '1,2,3')
        self.assertEqual(report_tags.join(None, separator=','), '')

    def test_maths_tags(self):
        """Simple tests for mathematical operator tags."""
        self.assertEqual(report_tags.add(1, 2), 3)
        self.assertEqual(report_tags.add('-33', '33'), 0)
        self.assertEqual(report_tags.add(4.5, Decimal(4.5), cast=float), 9.0)
        self.assertEqual(report_tags.subtract(10, 4.2, cast=float), 5.8)
        self.assertEqual(report_tags.multiply(2.3, 4, cast=str), '9.2')
        self.assertEqual(report_tags.multiply('-2', 4), -8)
        self.assertEqual(report_tags.divide(100, 5), 20)

        self.assertEqual(report_tags.modulo(10, 3), 1)
        self.assertEqual(report_tags.modulo('10', '4'), 2)

        with self.assertRaises(ValidationError):
            report_tags.divide(100, 0)

    def test_maths_tags_with_strings(self):
        """Tests for mathematical operator tags with string inputs."""
        self.assertEqual(report_tags.add(Decimal('10'), '20'), 30)
        self.assertEqual(report_tags.subtract('50.5', '20.2'), Decimal('30.3'))
        self.assertEqual(report_tags.multiply(3.0000000000000, '7'), 21)

        result = report_tags.divide(100, Decimal('4'), cast=int)
        self.assertEqual(result, 25)
        self.assertIsInstance(result, int)

    def test_maths_tags_with_decimal(self):
        """Tests for mathematical operator tags with Decimal inputs."""
        from decimal import Decimal

        self.assertEqual(
            report_tags.add(Decimal('1.1'), Decimal('2.2')), Decimal('3.3')
        )
        self.assertEqual(
            report_tags.subtract(Decimal('5.5'), Decimal('2.2')), Decimal('3.3')
        )
        self.assertEqual(report_tags.multiply(Decimal('3.0'), 4), Decimal('12.0'))
        self.assertEqual(
            report_tags.divide(Decimal('10.0'), Decimal('2.000')), Decimal('5.0')
        )

        self.assertEqual(report_tags.multiply(3.3, Decimal('2.0')), Decimal('6.6'))

    def test_maths_tags_with_money(self):
        """Tests for mathematical operator tags with Money inputs."""
        m1 = Money(100, 'USD')
        m2 = Money(50, 'USD')

        self.assertEqual(report_tags.add(m1, m2), Money(150, 'USD'))
        self.assertEqual(report_tags.subtract(m1, m2), Money(50, 'USD'))
        self.assertEqual(report_tags.multiply(m2, 3), Money(150, 'USD'))
        self.assertEqual(report_tags.multiply(-3, m2), Money(-150, 'USD'))
        self.assertEqual(report_tags.divide(m1, '4'), Money(25, 'USD'))

        result = report_tags.divide(Money(1000, 'GBP'), 4)
        self.assertIsInstance(result, Money)

    def test_maths_tags_invalid(self):
        """Tests for mathematical operator tags with invalid inputs."""
        with self.assertRaises(ValidationError):
            report_tags.add('abc', 10)

        with self.assertRaises(ValidationError):
            report_tags.subtract(50, 'xyz')

        with self.assertRaises(ValidationError):
            report_tags.multiply('foo', 'bar')

        with self.assertRaises(ValidationError):
            report_tags.divide('100', 'baz')

    def test_number_tags(self):
        """Simple tests for number formatting tags."""
        fn = report_tags.format_number

        # Passing None should raise an error
        with self.assertRaises(ValidationError):
            fn(None)

        for i in [1, '1', '1.0000', '  1  ']:
            self.assertEqual(fn(i), '1')

        for x in ['10.000000', '  10  ', 10.000000, 10]:
            self.assertEqual(fn(x), '10')

        # Test with various formatting options
        self.assertEqual(fn(1234), '1234')
        self.assertEqual(fn(1234.5678, decimal_places=0), '1235')
        self.assertEqual(fn(1234.5678, decimal_places=0, separator=True), '1,235')
        self.assertEqual(fn(1234.5678, decimal_places=1), '1234.6')
        self.assertEqual(fn(1234.5678, decimal_places=2), '1234.57')
        self.assertEqual(
            fn(1234.5678, decimal_places=2, max_decimal_places=10), '1234.5678'
        )
        self.assertEqual(fn(1234.5678, decimal_places=3), '1234.568')
        self.assertEqual(fn(-9999.5678, decimal_places=2, locale='fr-fr'), '-9999,57')
        self.assertEqual(
            fn(-9999.5678, decimal_places=2, locale='fr-fr', separator=True),
            '-9\u202f999,57',
        )
        self.assertEqual(
            fn(9988776655.4321, integer=True, locale='de-de', separator=True),
            '9.988.776.655',
        )

        # Test with 'leading' option
        self.assertEqual(fn(5, leading=3), '005')
        self.assertEqual(fn(123, leading=5), '00123')
        self.assertEqual(fn(1234, leading=2, decimal_places=4), '1234.0000')

        # Test with custom 'fmt' format string (takes priority over decimal_places / separator)
        self.assertEqual(fn(1234.5678, fmt='0.00'), '1234.57')
        self.assertEqual(fn(1234.5678, fmt='#,##0.00'), '1,234.57')
        self.assertEqual(fn(1234.5678, fmt='0.00', locale='de-de'), '1234,57')
        self.assertEqual(fn(1234.5678, fmt='#,##0.00', locale='de-de'), '1.234,57')
        # fmt bypasses decimal_places and separator options
        self.assertEqual(
            fn(1234.5678, fmt='0.00', decimal_places=4, separator=True), '1234.57'
        )
        # integer conversion still applies before fmt is used
        self.assertEqual(
            fn(9988776655.4321, fmt='#,##0', integer=True), '9,988,776,655'
        )
        # multiplier is applied before fmt is used
        self.assertEqual(fn(100, fmt='0.00', multiplier=1.5), '150.00')

        # Test with multiplier
        self.assertEqual(fn(1000, multiplier=1.5), '1500')

        # Failure cases
        self.assertEqual(fn('abc'), 'abc')
        self.assertEqual(fn(1234.456, decimal_places='a'), '1234')
        self.assertEqual(
            fn(1234.456, decimal_places='a', separator=True, locale='en-au'), '1,234'
        )
        self.assertEqual(fn(1234.456, leading='a'), '1234.456')

    @override_settings(TIME_ZONE='America/New_York')
    def test_datetime_tags(self):
        """Test for date formatting tags.

        - Source timezone is Australia/Sydney
        - Server timezone is America/New York
        """
        time = timezone.datetime(
            year=2024,
            month=3,
            day=13,
            hour=12,
            minute=30,
            second=0,
            tzinfo=ZoneInfo('Australia/Sydney'),
        )

        # Format a set of tests: timezone, format, locale, expected
        tests = [
            (None, None, 'en-us', 'Mar 12, 2024, 9:30:00 PM'),  # noqa: RUF001
            (None, '%d-%m-%y', 'en-us', '12-03-24'),
            ('UTC', None, 'en-us', 'Mar 13, 2024, 1:30:00 AM'),  # noqa: RUF001
            ('UTC', '%d-%B-%Y', 'en-us', '13-March-2024'),
            ('Europe/Amsterdam', None, 'de-de', '13.03.2024, 02:30:00'),
            ('Europe/Amsterdam', '%y-%m-%d %H:%M', 'de-de', '24-03-13 02:30'),
        ]

        for tz, fmt, locale, expected in tests:
            result = report_tags.format_datetime(
                time, timezone=tz, fmt=fmt, locale=locale
            )
            self.assertEqual(result, expected)

    def test_icon(self):
        """Test the icon template tag."""
        for icon in [None, '', 'not:the-correct-format', 'any-non-existent-icon']:
            self.assertEqual(report_tags.icon(icon), '')

        self.assertEqual(
            report_tags.icon('ti:package:outline'),
            f'<i class="icon " style="font-family: inventree-icon-font-ti">{chr(int("eaff", 16))}</i>',
        )
        self.assertEqual(
            report_tags.icon(
                'ti:package:outline', **{'class': 'my-custom-class my-seconds-class'}
            ),
            f'<i class="icon my-custom-class my-seconds-class" style="font-family: inventree-icon-font-ti">{chr(int("eaff", 16))}</i>',
        )

    def test_include_icon_fonts(self):
        """Test the include_icon_fonts template tag."""
        # ttf
        style = report_tags.include_icon_fonts()

        self.assertIn('@font-face {', style)
        self.assertIn("font-family: 'inventree-icon-font-ti';", style)
        self.assertIn('tabler-icons/tabler-icons.ttf', style)
        self.assertIn('.icon {', style)

        # woff
        style = report_tags.include_icon_fonts(woff=True)
        self.assertIn('tabler-icons/tabler-icons.woff', style)

    def test_filter_queryset(self):
        """Test the filter_queryset template tag."""
        # Test with a valid queryset
        qs = Part.objects.all()
        self.assertEqual(
            list(report_tags.filter_queryset(qs, name='test')),
            list(qs.filter(name='test')),
        )

        # Test with an invalid queryset
        self.assertEqual(report_tags.filter_queryset(None, name='test'), None)

    def test_filter_db_model(self):
        """Test the filter_db_model template tag."""
        self.assertEqual(list(report_tags.filter_db_model('part.part')), [])

        part = Part.objects.create(name='test', description='test')
        self.assertEqual(
            list(report_tags.filter_db_model('part.part', name='test')), [part]
        )
        self.assertEqual(
            list(report_tags.filter_db_model('part.part', name='test1')), []
        )

        # Invalid model
        self.assertEqual(report_tags.filter_db_model('part.abcd'), None)
        self.assertEqual(report_tags.filter_db_model(''), None)

    def test_encode_svg_image(self):
        """Test the encode_svg_image template tag."""
        # Generate smallest possible SVG for testing
        # Store it in the media directory

        img_path = 'part_image_123abc.png'
        svg_path = settings.MEDIA_ROOT / img_path

        with open(svg_path, 'w', encoding='utf8') as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg>')

        # Test with a valid SVG file
        svg = report_tags.encode_svg_image(img_path)
        self.assertTrue(svg.startswith('data:image/svg+xml;charset=utf-8;base64,'))
        self.assertIn('svg', svg)
        self.assertEqual(
            'data:image/svg+xml;charset=utf-8;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmc+',
            svg,
        )

        # Test with a missing SVG file - default behavior is to return an empty string
        missing_path = 'missing_svg_image_123abc.svg'
        self.assertEqual(report_tags.encode_svg_image(missing_path), '')
        self.assertEqual(
            report_tags.encode_svg_image(missing_path, raise_error=False), ''
        )

        # Test with a missing SVG file, with raise_error=True
        with self.assertRaises(FileNotFoundError):
            report_tags.encode_svg_image(missing_path, raise_error=True)

    def test_part_parameter(self):
        """Test the part_parameter template tag."""
        # Test with a valid part
        part = Part.objects.create(name='test', description='test')
        t1 = ParameterTemplate.objects.create(name='Template 1', units='mm')

        content_type = ContentType.objects.get_for_model(Part)
        parameter = Parameter.objects.create(
            model_type=content_type, model_id=part.pk, template=t1, data='test'
        )

        # Note, use the 'parameter' and 'part_parameter' tags interchangeably here
        self.assertEqual(report_tags.part_parameter(part, 'name'), None)
        self.assertEqual(report_tags.parameter(part, 'Template 1'), parameter)

        # Test with a null part
        with self.assertRaises(ValidationError):
            report_tags.parameter(None, 'name')

        # Test with an invalid model type
        with self.assertRaises(ValidationError):
            report_tags.parameter(parameter, 'name')

    def test_note_instance(self):
        """Test the note_instance template tag."""
        part = Part.objects.create(name='test note part', description='test')
        content_type = ContentType.objects.get_for_model(Part)

        # No notes yet - returns None
        self.assertIsNone(report_tags.note_instance(part))

        note_a = Note.objects.create(
            model_type=content_type,
            model_id=part.pk,
            title='Note A',
            content='<p>A</p>',
        )

        # A single note is automatically promoted to 'primary', and is
        # returned when no title is provided
        self.assertEqual(report_tags.note_instance(part), note_a)

        note_b = Note.objects.create(
            model_type=content_type,
            model_id=part.pk,
            title='Note B',
            content='<p>B</p>',
        )

        # Exact title match
        self.assertEqual(report_tags.note_instance(part, 'Note A'), note_a)
        self.assertEqual(report_tags.note_instance(part, 'Note B'), note_b)

        # Case-insensitive title match
        self.assertEqual(report_tags.note_instance(part, 'note a'), note_a)
        self.assertEqual(report_tags.note_instance(part, 'NOTE B'), note_b)

        # Unmatched title - falls back to the primary note
        self.assertEqual(report_tags.note_instance(part, 'Does Not Exist'), note_a)

        # Null instance
        with self.assertRaises(ValueError):
            report_tags.note_instance(None)

        # Instance without a 'notes' attribute
        with self.assertRaises(TypeError):
            report_tags.note_instance(object())

    def test_note(self):
        """Test the note template tag."""
        part = Part.objects.create(name='test note part 2', description='test')
        content_type = ContentType.objects.get_for_model(Part)

        # No notes yet - empty string
        self.assertEqual(report_tags.note(part), '')

        Note.objects.create(
            model_type=content_type, model_id=part.pk, title='Empty Note', content=''
        )

        # Note exists, but has no content
        self.assertEqual(report_tags.note(part, 'Empty Note'), '')

        Note.objects.create(
            model_type=content_type,
            model_id=part.pk,
            title='Rich Note',
            content='<p>Handle with <strong>care</strong></p>',
        )

        html = report_tags.note(part, 'Rich Note')
        self.assertIsInstance(html, SafeString)
        self.assertIn('Handle with', html)
        self.assertIn('<strong>care</strong>', html)

        # An embedded image pointing at a media file should be inlined as
        # base64 image data, even though the referenced file does not exist
        # (falls back to the placeholder image, rather than erroring out)
        media_prefix = settings.MEDIA_URL
        Note.objects.create(
            model_type=content_type,
            model_id=part.pk,
            title='Image Note',
            content=f'<p><img src="{media_prefix}does_not_exist.png" width="16"></p>',
        )

        html = report_tags.note(part, 'Image Note')
        self.assertNotIn(media_prefix, html)
        self.assertIn('<img src="data:', html)

        # An image reference which does not point to the media directory
        # should be left untouched
        Note.objects.create(
            model_type=content_type,
            model_id=part.pk,
            title='External Image Note',
            content='<p><img src="https://example.com/foo.png"></p>',
        )

        html = report_tags.note(part, 'External Image Note')
        self.assertIn('src="https://example.com/foo.png"', html)

    def test_render_currency(self):
        """Test the render_currency template tag."""
        m = Money(1234.56, 'USD')
        exp_m = '$1,234.56'

        self.assertEqual(report_tags.render_currency(m), exp_m)
        self.assertEqual(report_tags.render_currency(m, currency='EUR'), exp_m)
        self.assertEqual(report_tags.render_currency(m, decimal_places=3), '$1,234.560')
        self.assertEqual(
            report_tags.render_currency(
                Money(1234, 'USD'), currency='EUR', decimal_places=3
            ),
            '$1,234.000',
        )

        set_global_setting('PRICING_DECIMAL_PLACES_MIN', 2)

        self.assertEqual(
            report_tags.render_currency(
                Money(1234, 'USD'), currency='EUR', max_decimal_places=1
            ),
            '$1,234.00',
        )

        # Test with non-currency values
        self.assertEqual(
            report_tags.render_currency(1234.45, currency='USD', decimal_places=5),
            '$1,234.45000',
        )

        # Test with an invalid amount
        with self.assertRaises(ValidationError):
            report_tags.render_currency('abc', currency='-')

        with self.assertRaises(ValidationError):
            report_tags.render_currency(m, multiplier='quork')

        self.assertEqual(report_tags.render_currency(m, decimal_places='a'), exp_m)
        self.assertEqual(report_tags.render_currency(m, max_decimal_places='a'), exp_m)

        # Test locale override — different locales render USD differently
        self.assertEqual(report_tags.render_currency(m, locale='en-us'), '$1,234.56')
        self.assertEqual(report_tags.render_currency(m, locale='en-gb'), 'US$1,234.56')
        self.assertEqual(report_tags.render_currency(m, locale='en-au'), 'USD1,234.56')

        # Test with custom fmt pattern
        # Pattern without currency placeholder — no symbol in output
        self.assertEqual(report_tags.render_currency(m, fmt='#,##0.00'), '1,234.56')
        # Pattern with currency placeholder — symbol rendered per locale
        self.assertEqual(
            report_tags.render_currency(m, fmt='¤#,##0.0000', locale='en-us'),
            '$1,234.5600',
        )
        # fmt + locale: de-de uses dot thousands, comma decimal
        self.assertEqual(
            report_tags.render_currency(m, fmt='#,##0.00', locale='de-de'), '1.234,56'
        )
        # fmt takes priority over decimal_places
        self.assertEqual(
            report_tags.render_currency(m, fmt='0.0000', decimal_places=2), '1234.5600'
        )

        # Test leading digits
        m_small = Money(1.23, 'USD')
        self.assertEqual(
            report_tags.render_currency(m_small, leading=4, locale='en-us'), '$0,001.23'
        )
        # leading=1 is the default — no change
        self.assertEqual(
            report_tags.render_currency(m_small, leading=1, locale='en-us'), '$1.23'
        )
        # invalid leading falls back gracefully
        self.assertEqual(
            report_tags.render_currency(m_small, leading='x', locale='en-us'), '$1.23'
        )
        # fmt takes priority over leading
        self.assertEqual(
            report_tags.render_currency(m_small, leading=6, fmt='#,##0.00'), '1.23'
        )

        # Test include_symbol
        # Default (True) — symbol present
        self.assertEqual(report_tags.render_currency(m, locale='en-us'), '$1,234.56')
        # Explicit False — symbol suppressed
        self.assertEqual(
            report_tags.render_currency(m, include_symbol=False, locale='en-us'),
            '1,234.56',
        )
        # include_symbol=False with fmt containing ¤ — ¤ renders as empty string
        self.assertEqual(
            report_tags.render_currency(
                m, include_symbol=False, fmt='¤#,##0.00', locale='en-us'
            ),
            '1,234.56',
        )
        # include_symbol=False with fmt lacking ¤ — no symbol either way
        self.assertEqual(
            report_tags.render_currency(
                m, include_symbol=False, fmt='#,##0.00', locale='en-us'
            ),
            '1,234.56',
        )

    def test_render_currency_locale_override(self):
        """Explicit locale= kwarg takes priority over global setting and system locale."""
        m = Money(1234.56, 'USD')

        # Explicit locale overrides system LANGUAGE_CODE
        with override_settings(LANGUAGE_CODE='en-au'):
            self.assertEqual(
                report_tags.render_currency(m, locale='en-us'), '$1,234.56'
            )
            self.assertEqual(
                report_tags.render_currency(m, locale='en-gb'), 'US$1,234.56'
            )

        # Invalid locale raises ValidationError regardless of other settings
        with self.assertRaises(ValidationError):
            report_tags.render_currency(m, locale='xx-zz')

    def test_render_currency_system_locale(self):
        """render_currency uses system LANGUAGE_CODE when no explicit locale= is passed."""
        m = Money(1234.56, 'USD')

        with override_settings(LANGUAGE_CODE='en-us'):
            self.assertEqual(report_tags.render_currency(m), '$1,234.56')

        with override_settings(LANGUAGE_CODE='en-gb'):
            self.assertEqual(report_tags.render_currency(m), 'US$1,234.56')

        with override_settings(LANGUAGE_CODE='en-au'):
            self.assertEqual(report_tags.render_currency(m), 'USD1,234.56')

    def test_create_currency(self):
        """Test the create_currency template tag."""
        m = report_tags.create_currency(1000, 'USD')
        self.assertIsInstance(m, Money)
        self.assertEqual(m.amount, Decimal('1000'))
        self.assertEqual(str(m.currency), 'USD')

        # Test with invalid currency code
        with self.assertRaises(ValidationError):
            report_tags.create_currency(1000, 'QWERTY')

        # Test with invalid amount
        with self.assertRaises(ValidationError):
            report_tags.create_currency('abc', 'USD')

    def test_convert_currency(self):
        """Test the convert_currency template tag."""
        from djmoney.contrib.exchange.models import ExchangeBackend, Rate

        # Generate some dummy exchange rates
        rates = {'AUD': 1.5, 'CAD': 1.7, 'GBP': 0.9, 'USD': 1.0}

        # Create a dummy backend
        ExchangeBackend.objects.create(name='InvenTreeExchange', base_currency='USD')

        backend = ExchangeBackend.objects.get(name='InvenTreeExchange')

        items = []

        for currency, rate in rates.items():
            items.append(Rate(currency=currency, value=rate, backend=backend))

        Rate.objects.bulk_create(items)

        m = report_tags.create_currency(1000, 'GBP')

        # Test with valid conversion
        converted = report_tags.convert_currency(m, 'CAD')
        self.assertIsInstance(converted, Money)
        self.assertEqual(str(converted.currency), 'CAD')

        # Test with invalid currency code
        with self.assertRaises(ValidationError):
            report_tags.convert_currency(m, 'QWERTY')

        # Test with missing exchange rate
        with self.assertRaises(ValidationError):
            report_tags.convert_currency(m, 'AFD')

    def test_render_html_text(self):
        """Test the render_html_text template tag."""
        # Test with a valid text
        self.assertEqual(report_tags.render_html_text('hello world'), 'hello world')
        self.assertEqual(
            report_tags.render_html_text('<b>hello world</b>'), '<b>hello world</b>'
        )
        self.assertEqual(
            report_tags.render_html_text('hello world', bold=True),
            '<strong>hello world</strong>',
        )
        self.assertEqual(
            report_tags.render_html_text('hello world', italic=True),
            '<em>hello world</em>',
        )
        self.assertEqual(
            report_tags.render_html_text('hello world', heading='h1'),
            '<h1>hello world</h1>',
        )

        # Unsafe HTML content is sanitized by default
        payload = (
            '<b>hello</b><script>alert(1)</script><img src="x" onerror="alert(1)">'
        )

        self.assertEqual(
            report_tags.render_html_text(payload, bold=True),
            '<strong><b>hello</b><img src="x"></strong>',
        )

        # Encoded HTML entities must not be decoded into live tags
        self.assertEqual(
            report_tags.render_html_text('&lt;script&gt;'), '&lt;script&gt;'
        )

        # Sanitization can be explicitly disabled
        self.assertEqual(report_tags.render_html_text(payload, sanitize=False), payload)

    def test_format_date(self):
        """Test the format_date template tag."""
        dt = timezone.datetime(year=2024, month=3, day=13)
        self.assertEqual(report_tags.format_date(dt, locale='de-de'), '13.03.2024')
        self.assertEqual(report_tags.format_date(dt, locale='en-us'), 'Mar 13, 2024')
        self.assertEqual(report_tags.format_date(dt, locale='en-au'), '13 Mar 2024')
        self.assertEqual(report_tags.format_date(dt, locale='fr-fr'), '13 mars 2024')
        self.assertEqual(report_tags.format_date(dt, fmt='%d-%m-%y'), '13-03-24')

        # Test with an invalid date
        self.assertEqual(report_tags.format_date('abc'), 'abc')
        self.assertEqual(report_tags.format_date(dt, fmt='a'), 'a')

        # Explicit fmt always wins over locale
        self.assertEqual(
            report_tags.format_date(dt, fmt='%Y-%m-%d', locale='de-de'), '2024-03-13'
        )

        # Falls back to LANGUAGE_CODE when no locale= arg
        with override_settings(LANGUAGE_CODE='en-us'):
            self.assertEqual(report_tags.format_date(dt), 'Mar 13, 2024')

        # date_format controls the Babel style
        self.assertEqual(
            report_tags.format_date(dt, locale='en-us', date_format='short'), '3/13/24'
        )
        self.assertEqual(
            report_tags.format_date(dt, locale='en-us', date_format='long'),
            'March 13, 2024',
        )
        self.assertEqual(
            report_tags.format_date(dt, locale='en-us', date_format='full'),
            'Wednesday, March 13, 2024',
        )

        # fmt= wins over date_format=
        self.assertEqual(
            report_tags.format_date(dt, fmt='%Y', locale='en-us', date_format='full'),
            '2024',
        )

        # Invalid locale raises ValidationError
        with self.assertRaises(ValidationError):
            report_tags.format_date(dt, locale='xx-zz')

    def test_format_datetime(self):
        """Test that format_datetime renders locale-aware output."""
        from zoneinfo import ZoneInfo

        dt = timezone.datetime(2026, 6, 19, 15, 30, 0, tzinfo=ZoneInfo('UTC'))

        self.assertEqual(
            report_tags.format_datetime(dt, locale='en-us'),
            'Jun 19, 2026, 3:30:00 PM',  # noqa: RUF001
        )
        self.assertEqual(
            report_tags.format_datetime(dt, locale='de-de'), '19.06.2026, 15:30:00'
        )

        # Explicit fmt still wins
        self.assertEqual(
            report_tags.format_datetime(dt, fmt='%Y-%m-%d', locale='de-de'),
            '2026-06-19',
        )

        # Falls back to LANGUAGE_CODE when no locale= arg
        with override_settings(LANGUAGE_CODE='de-de'):
            self.assertEqual(report_tags.format_datetime(dt), '19.06.2026, 15:30:00')

        # date_format controls the Babel style
        self.assertEqual(
            report_tags.format_datetime(dt, locale='de-de', date_format='short'),
            '19.06.26, 15:30',
        )
        self.assertEqual(
            report_tags.format_datetime(dt, locale='de-de', date_format='long'),
            '19. Juni 2026, 15:30:00 UTC',  # codespell:ignore "Juni"
        )

        # fmt= wins over date_format=
        self.assertEqual(
            report_tags.format_datetime(
                dt, fmt='%H:%M', locale='en-us', date_format='full'
            ),
            '15:30',
        )

        # Invalid locale raises ValidationError
        with self.assertRaises(ValidationError):
            report_tags.format_datetime(dt, locale='xx-zz')


class BarcodeTagTest(TestCase):
    """Unit tests for the barcode template tags."""

    def test_datamatrix_raster_geometry(self):
        """Raster output preserves modules, borders, colors, and scaling."""
        # Pixel digests captured before extracting the raster renderer.
        for rectangular, border, scale, fmt, size, digest in [
            (
                False,
                0,
                1,
                'PNG',
                (16, 16),
                'df39de36e5926c66d156d7984876a5c6a1493211b2cc324548317da363589da2',
            ),
            (
                True,
                3,
                2,
                'PNG',
                (76, 28),
                'ae64b12a2a1e30aa886aeb5abfd61eec9499da6101eee9b8a0476de98cfd551c',
            ),
            (
                False,
                -2,
                1,
                'BMP',
                (16, 16),
                'df39de36e5926c66d156d7984876a5c6a1493211b2cc324548317da363589da2',
            ),
            (
                True,
                'abc',
                2.5,
                'PNG',
                (85, 25),
                '58006f73ca9b70eec4ed7090ed0f28455a5bb93507fdf60320d1e62a7f1e259b',
            ),
        ]:
            with self.subTest(
                rectangular=rectangular, border=border, scale=scale, fmt=fmt
            ):
                data = barcode_tags.datamatrix(
                    'hello world',
                    rectangular=rectangular,
                    border=border,
                    scale=scale,
                    fill_color='red',
                    back_color='blue',
                    fmt=fmt,
                )
                prefix, payload = data.split(',', 1)
                self.assertEqual(
                    prefix, f'data:image/{fmt.lower()};charset=utf-8;base64'
                )
                with Image.open(io.BytesIO(base64.b64decode(payload))) as image:
                    self.assertEqual(image.size, size)
                    self.assertEqual(
                        hashlib.sha256(image.tobytes()).hexdigest(), digest
                    )

    def test_barcode(self):
        """Test the barcode generation tag."""
        barcode = barcode_tags.barcode('12345')

        self.assertIsInstance(barcode, str)
        self.assertTrue(barcode.startswith('data:image/png;'))

        # Try with a different format
        barcode = barcode_tags.barcode('99999', format='BMP')
        self.assertIsInstance(barcode, str)
        self.assertTrue(barcode.startswith('data:image/bmp;'))

        # Test empty tag
        with self.assertRaises(ValidationError):
            barcode_tags.barcode('')

    def test_qrcode(self):
        """Test the qrcode generation tag."""
        # Test with default settings
        qrcode = barcode_tags.qrcode('hello world')
        self.assertIsInstance(qrcode, str)
        self.assertTrue(qrcode.startswith('data:image/png;'))
        self.assertEqual(len(qrcode), 700)

        # Generate a much larger qrcode
        qrcode = barcode_tags.qrcode(
            'hello_world', version=2, box_size=50, format='BMP'
        )
        self.assertIsInstance(qrcode, str)
        self.assertTrue(qrcode.startswith('data:image/bmp;'))
        self.assertEqual(len(qrcode), 309720)

        # Test empty tag
        with self.assertRaises(ValidationError):
            barcode_tags.qrcode('')

    def test_clean_barcode(self):
        """Test clean_barcode tag."""
        self.assertEqual(barcode_tags.clean_barcode('hello world'), 'hello world')
        self.assertEqual(barcode_tags.clean_barcode('`hello world`'), 'hello world')

        with self.assertRaises(ValidationError):
            self.assertEqual(
                barcode_tags.clean_barcode('<b>hello world</b>'), 'hello world'
            )

    def test_datamatrix(self):
        """Test the datamatrix generation tag."""
        # Test with default settings
        datamatrix = barcode_tags.datamatrix('hello world')
        self.assertEqual(
            datamatrix,
            'data:image/png;charset=utf-8;base64,iVBORw0KGgoAAAANSUhEUgAAABIAAAASCAIAAADZrBkAAAAAlElEQVR4nJ1TQQ7AIAgri///cncw6wroEseBgEFbCgZJnNsFICKOPAAIjeSM5T11IznK5f5WRMgnkhP9JfCcTC/MxFZ5hxLOgqrn3o/z/OqtsNpdSL31Iu9W4Dq8Sulu+q5Nuqa3XYOdnuidlICPpXhZVBruyzAKSZehT+yNlzvZQcq6JiW7Ni592swf/43kdlDfdgMk1eOtR7kWpAAAAABJRU5ErkJggg==',
        )

        datamatrix = barcode_tags.datamatrix(
            'hello world', border=3, fill_color='red', back_color='blue'
        )
        self.assertEqual(
            datamatrix,
            'data:image/png;charset=utf-8;base64,iVBORw0KGgoAAAANSUhEUgAAABYAAAAWCAIAAABL1vtsAAAAqElEQVR4nN1UQQ6AMAgrxv9/GQ9mpJYSY/QkBxM3KLUUA0i8i+1l/dcQiXj09CwSEU2aQJ7nE8ou2faVUXoPZSEkq+dZKVxWg4UqxUHnVdkp6IdwMXMulGvzNBDMk4WwPSrUF3LNnQNZBJmOsZaVXa44QSEKnvWb5mIgKon1E1H6aPyOcIa15uhONP9aR4hSCiGmYAoYpj4uO+vK4+ybMhr8Nkjmn/z4Dvoldi8uJu4iAAAAAElFTkSuQmCC',
        )

        # Test empty tag
        with self.assertRaises(ValidationError):
            barcode_tags.datamatrix('')

        # Failure cases with wrong args
        datamatrix = barcode_tags.datamatrix(
            'hello world', border='abc', fill_color='aaaaaaa', back_color='aaaaaaa'
        )
        self.assertEqual(
            datamatrix,
            'data:image/png;charset=utf-8;base64,iVBORw0KGgoAAAANSUhEUgAAABIAAAASCAIAAADZrBkAAAAAlElEQVR4nJ1TQQ7AIAgri///cncw6wroEseBgEFbCgZJnNsFICKOPAAIjeSM5T11IznK5f5WRMgnkhP9JfCcTC/MxFZ5hxLOgqrn3o/z/OqtsNpdSL31Iu9W4Dq8Sulu+q5Nuqa3XYOdnuidlICPpXhZVBruyzAKSZehT+yNlzvZQcq6JiW7Ni592swf/43kdlDfdgMk1eOtR7kWpAAAAABJRU5ErkJggg==',
        )

    def test_2d_barcode_svg_renderer(self):
        """Test vector rendering of a two-dimensional barcode matrix."""
        svg_data = barcode_tags._render_2d_barcode(
            [[True, False], [False, True]],
            fill_color='red',
            back_color='blue',
            scale=2,
            border=1,
            fmt='SVG',
        )

        prefix, payload = svg_data.split(',', 1)
        self.assertEqual(prefix, 'data:image/svg+xml;charset=utf-8;base64')

        root = ElementTree.fromstring(base64.b64decode(payload))
        namespace = '{http://www.w3.org/2000/svg}'

        self.assertEqual(root.attrib['width'], '8')
        self.assertEqual(root.attrib['height'], '8')
        self.assertEqual(root.attrib['viewBox'], '0 0 4 4')
        self.assertEqual(root.attrib['shape-rendering'], 'crispEdges')

        background = root.find(f'{namespace}rect')
        assert background is not None
        path = root.find(f'{namespace}path')
        assert path is not None
        self.assertIsNotNone(background)
        self.assertIsNotNone(path)
        self.assertEqual(background.attrib['fill'], '#0000ff')
        self.assertEqual(path.attrib['fill'], '#ff0000')
        self.assertEqual(path.attrib['d'], 'M1 1h1v1h-1z M2 2h1v1h-1z')

    def test_datamatrix_svg(self):
        """Test SVG output from the Data Matrix template tag."""
        datamatrix = barcode_tags.datamatrix(
            'hello world',
            rectangular=True,
            border='abc',
            fill_color='aaaaaaa',
            back_color='aaaaaaa',
            fmt='svg',
        )

        prefix, payload = datamatrix.split(',', 1)
        self.assertEqual(prefix, 'data:image/svg+xml;charset=utf-8;base64')

        root = ElementTree.fromstring(base64.b64decode(payload))
        namespace = '{http://www.w3.org/2000/svg}'
        _, _, width, height = root.attrib['viewBox'].split()

        self.assertNotEqual(width, height)

        background = root.find(f'{namespace}rect')
        assert background is not None
        path = root.find(f'{namespace}path')
        assert path is not None
        self.assertIsNotNone(background)
        self.assertIsNotNone(path)
        self.assertEqual(background.attrib['fill'], '#ffffff')
        self.assertEqual(path.attrib['fill'], '#000000')

    def test_datamatrix_svg_geometry(self):
        """SVG modules retain the encoded matrix geometry at different scales."""
        from ppf.datamatrix.datamatrix import DataMatrix

        namespace = '{http://www.w3.org/2000/svg}'
        for rectangular, border, scale in [
            (False, 0, 1),
            (True, 3, 2.5),
            (False, -2, 2),
        ]:
            with self.subTest(rectangular=rectangular, border=border, scale=scale):
                matrix = DataMatrix('hello world', rect=rectangular).matrix
                padding = max(0, border)
                width = len(matrix[0]) + 2 * padding
                height = len(matrix) + 2 * padding
                data = barcode_tags.datamatrix(
                    'hello world',
                    rectangular=rectangular,
                    border=border,
                    scale=scale,
                    fmt='SVG',
                )
                root = ElementTree.fromstring(base64.b64decode(data.split(',', 1)[1]))
                assert root is not None
                self.assertEqual(root.attrib['viewBox'], f'0 0 {width} {height}')
                self.assertEqual(root.attrib['width'], str(int(width * scale)))
                self.assertEqual(root.attrib['height'], str(int(height * scale)))
                background = root.find(f'{namespace}rect')
                assert background is not None
                self.assertEqual(background.attrib['width'], str(width))
                self.assertEqual(background.attrib['height'], str(height))

                path_element = root.find(f'{namespace}path')
                assert path_element is not None
                path = path_element.attrib['d']
                modules = re.findall(r'M(\d+) (\d+)h1v1h-1z', path)
                self.assertEqual(len(modules), sum(map(sum, matrix)))
                self.assertEqual(
                    {(int(x), int(y)) for x, y in modules},
                    {
                        (x + padding, y + padding)
                        for y, row in enumerate(matrix)
                        for x, dark in enumerate(row)
                        if dark
                    },
                )

    def test_datamatrix_svg_template(self):
        """The template tag produces embeddable SVG and rejects empty data."""
        template = Template(
            '{% load barcode %}<img src="{% datamatrix data fmt="SVG" %}"/>'
        )
        html = template.render(Context({'data': 'hello world'}))
        image = ElementTree.fromstring(html)
        self.assertEqual(
            image.attrib['src'], barcode_tags.datamatrix('hello world', fmt='SVG')
        )

        for data in ['', '   ']:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                template.render(Context({'data': data}))

    def test_datamatrix_svg_pdf(self):
        """PDF output contains painted vector modules, not a missing image."""
        from ppf.datamatrix.datamatrix import DataMatrix
        from pypdf import PdfReader
        from weasyprint import HTML

        template = Template(
            '{% load barcode %}'
            '<img src="{% datamatrix data fmt="SVG" fill_color="red" %}">'
        )
        html = template.render(Context({'data': 'hello world'}))
        with self.assertNoLogs('weasyprint', level='WARNING'):
            pdf = HTML(string=html).write_pdf()

        reader = PdfReader(io.BytesIO(pdf))
        self.assertEqual(len(reader.pages), 1)
        page = reader.pages[0]
        assert page is not None
        self.assertEqual(len(page.images), 0)

        # Count closed module outlines painted in the selected foreground color.
        # A valid PDF header also occurs when WeasyPrint omits a broken image.
        color = None
        closed_paths = 0
        painted_modules = 0
        content_stream = page.get_contents()
        assert content_stream is not None
        for operands, operator in content_stream.operations:
            if operator == b'rg':
                color = tuple(operands)
            elif operator == b'h':
                closed_paths += 1
            elif operator in (b'f', b'f*'):
                if color == (1, 0, 0):
                    painted_modules += closed_paths
                closed_paths = 0
            elif operator == b'n':
                closed_paths = 0

        matrix = DataMatrix('hello world').matrix
        self.assertEqual(painted_modules, sum(map(sum, matrix)))
