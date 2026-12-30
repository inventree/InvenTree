"""Regional formatting preferences, independent of translation languages."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypedDict

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from babel import Locale
from babel.core import UnknownLocaleError, get_global

from common.settings import get_global_setting

_regional_locale: ContextVar[str | None] = ContextVar('regional_locale', default=None)


class RegionalLocaleInfo(TypedDict):
    """Formatting locale and calendar conventions shared with API clients."""

    code: str
    first_day: int
    weekend_days: list[int]
    minimal_days: int


def normalize_locale(value: str) -> str:
    """Validate a Babel-supported locale and return its canonical BCP 47 tag."""
    if not isinstance(value, str):
        raise ValidationError(
            _('Regional locale must be a string'), code='invalid_locale'
        )
    value = value.strip().replace('_', '-')
    if not value:
        return ''

    try:
        if not re.fullmatch(r'[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*', value):
            raise ValueError(value)
        locale = Locale.parse(value, sep='-', resolve_likely_subtags=False)
    except (UnknownLocaleError, ValueError, TypeError):
        raise ValidationError(
            _('Invalid regional locale: %(locale)s'),
            code='invalid_locale',
            params={'locale': value},
        )

    return str(locale).replace('_', '-')


def get_regional_locale(user=None, *, fallback: bool = True) -> str:
    """Resolve the user override, system preference, and legacy language fallback."""
    profile = getattr(user, 'profile', None)
    candidates = [
        getattr(profile, 'regional_locale', None),
        get_global_setting('REGIONAL_LOCALE', create=False),
    ]
    if fallback:
        candidates.extend([settings.LANGUAGE_CODE, 'en-US'])

    for value in candidates:
        if not value:
            continue
        try:
            locale = Locale.parse(normalize_locale(value), sep='-')
        except (ValidationError, ValueError, TypeError):
            continue

        if not locale.territory:
            likely = get_global('likely_subtags').get(str(locale))
            if likely:
                try:
                    locale = Locale.parse(likely)
                except UnknownLocaleError:
                    # Some CLDR languages (e.g. Norwegian) share another locale's data.
                    locale = Locale.parse(likely.replace('no_', 'nb_', 1))

        return str(locale).replace('_', '-')

    return ''


def get_configured_locale() -> str:
    """Return the explicit render or system preference, without a language fallback."""
    locale = _regional_locale.get()
    return locale if locale is not None else get_regional_locale(fallback=False)


def get_locale(locale: str | None = None) -> Locale:
    """Return the Babel locale for an explicit argument or the current rendering."""
    if locale:
        return Locale.parse(normalize_locale(locale), sep='-')

    configured = get_configured_locale()
    if configured:
        return Locale.parse(configured, sep='-')

    for value in [settings.LANGUAGE_CODE, 'en-US']:
        try:
            return Locale.parse(normalize_locale(value), sep='-')
        except (ValidationError, ValueError, TypeError):
            continue

    return Locale('en', 'US')


def get_regional_locale_info(user=None) -> RegionalLocaleInfo:
    """Return calendar metadata without exposing the entire locale catalogue."""
    code = get_regional_locale(user)
    locale = Locale.parse(code, sep='-')
    weekend = []
    day = locale.weekend_start
    while True:
        weekend.append((day + 1) % 7)
        if day == locale.weekend_end:
            break
        day = (day + 1) % 7

    return {
        'code': code,
        'first_day': (locale.first_week_day + 1) % 7,
        'weekend_days': weekend,
        'minimal_days': locale.min_week_days,
    }


@contextmanager
def regional_locale_context(user=None):
    """Keep report and label formatting isolated between users and worker jobs."""
    token = _regional_locale.set(get_regional_locale(user, fallback=False))
    try:
        yield
    finally:
        _regional_locale.reset(token)
