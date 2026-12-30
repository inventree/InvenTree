"""Custom field validators for InvenTree."""

import ipaddress
import re
import tokenize
from urllib.parse import urlsplit

from django.conf import settings
from django.core import validators
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

import pint.errors
from moneyed import CURRENCIES

import InvenTree.conversion
import InvenTree.exceptions
from common.settings import get_global_setting


def validate_json_null_characters(value):
    """Ensure that a (decoded) JSON value does not contain any NUL characters.

    PostgreSQL cannot store a NUL character in a JSON field.
    All nested values are checked, including list items and object keys.
    """
    stack = [value]

    while stack:
        item = stack.pop()

        if isinstance(item, str):
            if '\x00' in item:
                raise ValidationError(
                    _('Null characters are not allowed.'),
                    code='null_characters_not_allowed',
                )
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)


def validate_regex(pattern: str):
    """Ensure that the provided pattern is a valid (python) regular expression.

    Note: The database may support a slightly different regex syntax to python,
    but this check is sufficient to reject malformed patterns.
    """
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError):
        raise ValidationError(_('Invalid regular expression'))


def validate_physical_units(unit):
    """Ensure that a given unit is a valid physical unit."""
    unit = unit.strip()

    # Ignore blank units
    if not unit:
        return

    ureg = InvenTree.conversion.get_unit_registry()

    try:
        ureg(unit)
    except (
        ArithmeticError,
        AssertionError,
        AttributeError,
        pint.errors.PintError,
        tokenize.TokenError,
    ):
        raise ValidationError(_('Invalid physical unit'))
    except Exception:
        # Pint parses unit expressions via the python tokenizer, so any
        # other unexpected exception type may be raised for malformed input
        InvenTree.exceptions.log_error('validate_physical_units', scope='validators')
        raise ValidationError(_('Invalid physical unit'))


def validate_currency_code(code):
    """Check that a given code is a valid currency code."""
    if code not in CURRENCIES:
        raise ValidationError(_('Not a valid currency code'))


def allowable_url_schemes():
    """Return the list of allowable URL schemes.

    In addition to the default schemes allowed by Django,
    the install configuration file (config.yaml) can specify
    extra schemas
    """
    # Default schemes
    schemes = ['http', 'https', 'ftp', 'ftps']

    extra = settings.EXTRA_URL_SCHEMES

    for e in extra:
        if e.lower() not in schemes:
            schemes.append(e.lower())

    return schemes


class AllowedURLValidator(validators.URLValidator):
    """Custom URL validator to allow for custom schemes."""

    def __call__(self, value):
        """Validate the URL."""
        self.schemes = allowable_url_schemes()

        # Determine if 'strict' URL validation is required (i.e. if the URL must have a schema prefix)
        strict_urls = get_global_setting('INVENTREE_STRICT_URLS', cache=False)

        if value is not None:
            value = str(value).strip()

        if value and not strict_urls:
            # Allow URLs which do not have a provided schema
            if '://' not in value:
                # Validate as if it were http
                value = 'http://' + value

        super().__call__(value)


def invalid_site_url_hint(site_url: str) -> str:
    """Return an extra hint for *why* a SITE_URL value failed validation.

    Django's URLValidator rejects any hostname that isn't 'localhost', an IP
    address, or a fully qualified (dotted) name - so a bare LAN hostname like
    'warehouse' fails with no indication of what's actually wrong. Returns an
    empty string when nothing more specific than "invalid URL" applies.
    """
    hostname = urlsplit(site_url).hostname

    if hostname is None and '//' not in site_url:
        # No scheme was given at all, e.g. SITE_URL=warehouse
        hostname = urlsplit(f'//{site_url}').hostname

    if not hostname or hostname == 'localhost':
        return ''

    try:
        ipaddress.ip_address(hostname)
        return ''
    except ValueError:
        pass

    if '.' not in hostname:
        return (
            f"INVE-E18: Top Level Domain Required.\n'{hostname}' has no top-level domain. InvenTree requires a fully "
            "qualified hostname (e.g. 'warehouse.local'), an IP address, or "
            "'localhost' - a bare hostname is rejected by Django's URL validator."
        )

    return ''


def validate_tree_name(value):
    """Placeholder for legacy function used in migrations."""
