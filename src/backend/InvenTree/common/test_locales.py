"""Tests for regional locale resolution and formatting isolation."""

from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import translation

from common.locales import (
    get_configured_locale,
    get_locale,
    get_regional_locale,
    get_regional_locale_info,
    normalize_locale,
    regional_locale_context,
)
from common.models import InvenTreeSetting
from common.settings import get_global_setting, set_global_setting
from InvenTree.unit_test import InvenTreeTestCase


class RegionalLocaleTest(InvenTreeTestCase):
    """Locale preferences must be independent of translation languages."""

    def test_normalization(self):
        """Accept supported BCP 47 and Babel tags, preserving scripts."""
        for value, expected in [
            (' en_nl ', 'en-NL'),
            ('EN-us', 'en-US'),
            ('sr-Latn-RS', 'sr-Latn-RS'),
            ('zh_Hant_TW', 'zh-Hant-TW'),
            ('de', 'de'),
            ('', ''),
        ]:
            with self.subTest(value=value):
                self.assertEqual(normalize_locale(value), expected)

        for value in [
            'xx-ZZ',
            'en-XX',
            'en-US-u-ca-buddhist',
            'en-x-private',
            'root',
            'en_US@euro',
            123,
            None,
        ]:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError) as error:
                    normalize_locale(value)
                self.assertEqual(error.exception.code, 'invalid_locale')

    def test_setting_validation(self):
        """Python setting writes validate and normalize before storing or caching."""
        for value, expected in [('en_NL', 'en-NL'), (' de_de ', 'de-DE'), ('', '')]:
            with self.subTest(value=value):
                set_global_setting('REGIONAL_LOCALE', value)
                self.assertEqual(get_global_setting('REGIONAL_LOCALE'), expected)
                self.assertEqual(
                    InvenTreeSetting.objects.get(key='REGIONAL_LOCALE').value, expected
                )

        set_global_setting('REGIONAL_LOCALE', 'en_NL')
        with self.assertRaises(ValidationError) as error:
            set_global_setting('REGIONAL_LOCALE', 'xx-ZZ')
        self.assertEqual(error.exception.code, 'invalid_locale')
        self.assertEqual(get_global_setting('REGIONAL_LOCALE'), 'en-NL')
        self.assertEqual(
            InvenTreeSetting.objects.get(key='REGIONAL_LOCALE').value, 'en-NL'
        )

    @override_settings(LANGUAGE_CODE='en')
    def test_resolution(self):
        """Resolve user, system, language and final fallback in order."""
        user = SimpleNamespace(
            profile=SimpleNamespace(regional_locale='de-DE', language='fr')
        )
        set_global_setting('REGIONAL_LOCALE', 'en-NL')
        self.assertEqual(get_regional_locale(user), 'de-DE')
        for value in [None, '', 'invalid']:
            user.profile.regional_locale = value
            self.assertEqual(get_regional_locale(user), 'en-NL')
        self.assertEqual(get_regional_locale(AnonymousUser()), 'en-NL')
        self.assertEqual(get_regional_locale(), 'en-NL')

        set_global_setting('REGIONAL_LOCALE', '')
        self.assertEqual(get_regional_locale(user), 'en-US')
        self.assertEqual(get_configured_locale(), '')
        with override_settings(LANGUAGE_CODE='de'):
            self.assertEqual(get_regional_locale(), 'de-DE')
        with override_settings(LANGUAGE_CODE='no'):
            self.assertEqual(get_regional_locale(), 'nb-NO')
        with override_settings(
            LANGUAGE_CODE='invalid',
            GLOBAL_SETTINGS_OVERRIDES={'REGIONAL_LOCALE': 'invalid'},
        ):
            self.assertEqual(get_regional_locale(), 'en-US')

    def test_calendar_metadata(self):
        """Calendar metadata uses regional conventions and JS weekday numbering."""
        for code, first_day, minimal_days in [('en-NL', 1, 4), ('en-US', 0, 1)]:
            set_global_setting('REGIONAL_LOCALE', code)
            self.assertEqual(
                get_regional_locale_info(),
                {
                    'code': code,
                    'first_day': first_day,
                    'weekend_days': [6, 0],
                    'minimal_days': minimal_days,
                },
            )

    def test_context_cleanup(self):
        """Nested renders and failed worker jobs must not leak preferences."""
        set_global_setting('REGIONAL_LOCALE', 'en-NL')
        user = SimpleNamespace(profile=SimpleNamespace(regional_locale='de-DE'))
        with translation.override('fr'), regional_locale_context(user):
            self.assertEqual(str(get_locale()), 'de_DE')
            self.assertEqual(str(get_locale('en-US')), 'en_US')
            self.assertEqual(translation.get_language(), 'fr')
            with self.assertRaises(ValueError), regional_locale_context():
                self.assertEqual(str(get_locale()), 'en_NL')
                raise ValueError('Failed rendering')
            self.assertEqual(str(get_locale()), 'de_DE')
        self.assertEqual(str(get_locale()), 'en_NL')
