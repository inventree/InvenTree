"""Provides helper functions used throughout the InvenTree project."""

import datetime
import hashlib
import inspect
import io
import json
import os.path
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional, TypeVar
from urllib.parse import urlsplit
from wsgiref.util import FileWrapper
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.staticfiles.storage import StaticFilesStorage
from django.core.exceptions import FieldError, ValidationError
from django.core.files.storage import default_storage
from django.db.models.fields.files import FieldFile, ImageFieldFile
from django.http import StreamingHttpResponse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

import nh3
import structlog
from djmoney.money import Money
from PIL import Image
from stdimage.models import StdImageField, StdImageFieldFile

from common.currency import currency_code_default

logger = structlog.get_logger('inventree')

INT_CLIP_MAX = 0x7FFFFFFF


def extract_int(
    reference, clip=INT_CLIP_MAX, try_hex=False, allow_negative=False
) -> int:
    """Extract an integer out of provided string.

    Arguments:
        reference: Input string to extract integer from
        clip: Maximum value to return (default = 0x7FFFFFFF)
        try_hex: Attempt to parse as hex if integer conversion fails (default = False)
        allow_negative: Allow negative values (default = False)
    """
    # Default value if we cannot convert to an integer
    ref_int = 0

    def do_clip(value: int, clip: int, allow_negative: bool) -> int:
        """Perform clipping on the provided value.

        Arguments:
            value: Value to clip
            clip: Maximum value to clip to
            allow_negative: Allow negative values (default = False)
        """
        if clip is None:
            return value

        clip = min(clip, INT_CLIP_MAX)

        if value > clip:
            return clip
        elif value < -clip:
            return -clip

        if not allow_negative:
            value = abs(value)

        return value

    reference = str(reference).strip()

    # Ignore empty string
    if len(reference) == 0:
        return 0

    # Try naive integer conversion first
    try:
        ref_int = int(reference)
        return do_clip(ref_int, clip, allow_negative)
    except ValueError:
        pass

    # Hex?
    if try_hex or reference.startswith('0x'):
        try:
            ref_int = int(reference, base=16)
            return do_clip(ref_int, clip, allow_negative)
        except ValueError:
            pass

    # Look at the start of the string - can it be "integerized"?
    result = re.match(r'^(\d+)', reference)

    if result and len(result.groups()) == 1:
        ref = result.groups()[0]
        try:
            ref_int = int(ref)
        except Exception:
            ref_int = 0
    else:
        # Look at the "end" of the string
        result = re.search(r'(\d+)$', reference)

        if result and len(result.groups()) == 1:
            ref = result.groups()[0]
            try:
                ref_int = int(ref)
            except Exception:
                ref_int = 0

    # Ensure that the returned values are within the range that can be stored in an IntegerField
    # Note: This will result in large values being "clipped"
    ref_int = do_clip(ref_int, clip, allow_negative)

    if not allow_negative and ref_int < 0:
        ref_int = abs(ref_int)

    return ref_int


def generateTestKey(test_name: str | None) -> str:
    """Generate a test 'key' for a given test name. This must not have illegal chars as it will be used for dict lookup in a template.

    Tests must be named such that they will have unique keys.
    """
    if test_name is None:
        test_name = ''

    key = test_name.strip().lower()
    key = key.replace(' ', '')

    def valid_char(char: str):
        """Determine if a particular character is valid for use in a test key."""
        if not char.isprintable():
            return False

        if char.isidentifier():
            return True

        return bool(char.isalnum())

    # Remove any characters that cannot be used to represent a variable
    key = ''.join([c for c in key if valid_char(c)])

    # If the key starts with a non-identifier character, prefix with an underscore
    if len(key) > 0 and not key[0].isidentifier():
        key = '_' + key

    return key


def constructPathString(path: list[str], max_chars: int = 250) -> str:
    """Construct a 'path string' for the given path.

    Arguments:
        path: A list of strings e.g. ['path', 'to', 'location']
        max_chars: Maximum number of characters
    """
    pathstring = '/'.join(path)

    # Replace middle elements to limit the pathstring
    if len(pathstring) > max_chars:
        n = int(max_chars / 2 - 2)
        pathstring = pathstring[:n] + '...' + pathstring[-n:]

    return pathstring


def getMediaUrl(
    file: FieldFile | ImageFieldFile | StdImageFieldFile, name: str | None = None
):
    """Return the qualified access path for the given file, under the media directory."""
    if not isinstance(file, (FieldFile, ImageFieldFile, StdImageFieldFile)):
        raise TypeError(
            'file must be one of FileField, ImageFileField, StdImageFieldFile'
        )
    if name is not None:
        file = regenerate_imagefile(file, name)

    return get_media_url(file.name)


# Request cache key for the default storage base URL (see get_media_url)
MEDIA_BASE_URL_CACHE_KEY = 'media_storage_base_url'

# Matches '.' or '..' path segments, which urljoin() would resolve
_DOT_SEGMENT_REGEX = re.compile(r'(^|/)\.\.?(/|$)')


def _get_filesystem_base_url() -> str:
    """Return the base URL of the default storage, if it is a plain FileSystemStorage.

    Returns an empty string for any other storage backend
    (e.g. S3, or a subclass which may override url()),
    or if the base URL is not in the expected format.

    The result is cached for the duration of the current request.
    """
    from django.core.files.storage import FileSystemStorage

    from InvenTree.cache import get_session_cache, set_session_cache

    base_url = get_session_cache(MEDIA_BASE_URL_CACHE_KEY)

    if base_url is None:
        base_url = ''

        # Note: default_storage is a LazyObject - __class__ is proxied to the wrapped storage
        if default_storage.__class__ is FileSystemStorage:
            storage_base_url = default_storage.base_url

            if isinstance(storage_base_url, str) and storage_base_url.endswith('/'):
                base_url = storage_base_url

        set_session_cache(MEDIA_BASE_URL_CACHE_KEY, base_url)

    return base_url


def get_media_url(name: str) -> str:
    """Return the URL for the named file in the default (media) storage.

    Equivalent to default_storage.url(name), but for the default FileSystemStorage
    backend the URL is constructed directly, which avoids the overhead of urljoin().
    This is significant when rendering URLs for large API list queries.

    Arguments:
        name: The name (path) of the file within the storage
    """
    if base_url := _get_filesystem_base_url():
        from django.utils.encoding import filepath_to_uri

        url = filepath_to_uri(name)

        if url is not None:
            url = url.lstrip('/')

            # urljoin() resolves '.' and '..' segments, and collapses empty segments ('//')
            # Defer to the storage backend for these (rare) cases
            if '//' not in url and not _DOT_SEGMENT_REGEX.search(url):
                return base_url + url

    return default_storage.url(name)


def regenerate_imagefile(_file, _name: str):
    """Regenerate a file object for a given variation name.

    Arguments:
        _file: Original file object
        _name: Name of the variation (e.g. 'thumbnail', 'preview')
    """
    name = _file.field.attr_class.get_variation_name(_file.name, _name)
    return ImageFieldFile(_file.instance, _file, name)


def image2name(img_obj: StdImageField, do_preview: bool, do_thumbnail: bool):
    """Convert an image object to a filename string.

    Arguments:
        img_obj: Image object
        do_preview: Return preview image name
        do_thumbnail: Return thumbnail image name
    """

    def extract(ref: str):
        return None if not hasattr(img_obj, ref) else getattr(img_obj, ref).name

    if not img_obj:
        return None
    elif do_preview:
        return extract('preview')
    elif do_thumbnail:
        return extract('thumbnail')
    else:
        return img_obj.name


def getStaticUrl(filename):
    """Return the qualified access path for the given file, under the static media directory."""
    return StaticFilesStorage().url(filename)


def TestIfImage(img) -> bool:
    """Test if an image file is indeed an image.

    Arguments:
        img: A file-like object

    Returns:
        True if the file is a valid image, False otherwise
    """
    try:
        Image.open(img).verify()
        return True
    except Exception:
        return False


def getBlankImage():
    """Return the qualified path for the 'blank image' placeholder."""
    return getStaticUrl('img/blank_image.png')


def getBlankThumbnail():
    """Return the qualified path for the 'blank image' thumbnail placeholder."""
    return getStaticUrl('img/blank_image.thumbnail.png')


def checkStaticFile(*args) -> bool:
    """Check if a file exists in the static storage."""
    static_storage = StaticFilesStorage()
    fn = Path(*args)
    return static_storage.exists(str(fn))


def getLogoImage(as_file: bool = False, custom: bool = True) -> str:
    """Return the InvenTree logo image, or a custom logo if available.

    Arguments:
        as_file: If True, return a base64-encoded data URI of the image contents,
                 suitable for embedding directly into a generated report (default = False)
        custom: If True, return a custom logo if one has been provided (default = True)
    """
    # Note: Imported here to avoid circular imports, as the 'report' app also imports from this module
    import report.helpers
    from report.templatetags.report import (
        get_media_file_contents,
        get_static_file_contents,
    )

    if custom and settings.CUSTOM_LOGO:
        static_storage = StaticFilesStorage()

        if static_storage.exists(settings.CUSTOM_LOGO):
            if as_file:
                return report.helpers.encode_file_base64(
                    settings.CUSTOM_LOGO, get_static_file_contents(settings.CUSTOM_LOGO)
                )
            return static_storage.url(settings.CUSTOM_LOGO)
        elif default_storage.exists(settings.CUSTOM_LOGO):
            if as_file:
                return report.helpers.encode_file_base64(
                    settings.CUSTOM_LOGO, get_media_file_contents(settings.CUSTOM_LOGO)
                )
            return default_storage.url(settings.CUSTOM_LOGO)

    # If we have got to this point, return the default logo
    if as_file:
        return report.helpers.encode_file_base64(
            'img/inventree.png', get_static_file_contents('img/inventree.png')
        )
    return getStaticUrl('img/inventree.png')


def getSplashScreen(custom=True):
    """Return the InvenTree splash screen, or a custom splash if available."""
    static_storage = StaticFilesStorage()

    if custom and settings.CUSTOM_SPLASH:
        if static_storage.exists(settings.CUSTOM_SPLASH):
            return static_storage.url(settings.CUSTOM_SPLASH)

    # No custom splash screen
    return static_storage.url('img/inventree_splash.jpg')


def getCustomOption(reference: str):
    """Return the value of a custom option from settings.CUSTOMIZE.

    Args:
        reference: Reference key for the custom option
    """
    return settings.CUSTOMIZE.get(reference, None)


def TestIfImageURL(url):
    """Test if an image URL (or filename) looks like a valid image format.

    Simply tests the extension against a set of allowed values
    """
    return os.path.splitext(os.path.basename(url))[-1].lower() in [
        '.jpg',
        '.jpeg',
        '.j2k',
        '.png',
        '.bmp',
        '.tif',
        '.tiff',
        '.webp',
        '.gif',
    ]


def build_trusted_absolute_uri(request, path: str) -> str:
    """Build an absolute URL for a link that is sent out of band (e.g. by email).

    The scheme and host are taken from settings.SITE_URL, never from the request,
    because the Host header is supplied by the client. Trusting it would let an
    anonymous user get password reset or login links pointing at their own server.

    If SITE_URL is not configured, fall back to the request. In that case the
    server relies on ALLOWED_HOSTS to reject forged Host headers.

    Arguments:
        request: The current request (used only if SITE_URL is not set)
        path: Absolute path (starting with '/') to append to the host
    """
    if site_url := getattr(settings, 'SITE_URL', None):
        parts = urlsplit(site_url)
        return f'{parts.scheme}://{parts.netloc}{path}'

    return request.build_absolute_uri(path)


def str2bool(text, test=True) -> bool:
    """Test if a string 'looks' like a boolean value.

    Args:
        text: Input text
        test (default = True): Set which boolean value to look for

    Returns:
        True if the text looks like the selected boolean value
    """
    if test:
        return str(text).lower() in ['1', 'y', 'yes', 't', 'true', 'ok', 'on']
    return str(text).lower() in ['0', 'n', 'no', 'none', 'f', 'false', 'off']


def is_bool(text: str) -> bool:
    """Determine if a string value 'looks' like a boolean."""
    return str2bool(text, True) or str2bool(text, False)


def isNull(text: str) -> bool:
    """Test if a string 'looks' like a null value. This is useful for querying the API against a null key.

    Args:
        text: Input text

    Returns:
        True if the text looks like a null value
    """
    return str(text).strip().lower() in [
        'top',
        'null',
        'none',
        'empty',
        'false',
        '-1',
        '',
    ]


def normalize(d, rounding: Optional[int] = None) -> Decimal:
    """Normalize a decimal number, and remove exponential formatting."""
    if type(d) is not Decimal:
        d = Decimal(d)

    if rounding is not None:
        d = round(d, rounding)

    d = d.normalize()

    # Ref: https://docs.python.org/3/library/decimal.html
    return d.quantize(Decimal(1)) if d == d.to_integral() else d.normalize()


def increment(value):
    """Attempt to increment an integer (or a string that looks like an integer).

    e.g.

    001 -> 002
    2 -> 3
    AB01 -> AB02
    QQQ -> QQQ

    """
    # Ignore empty strings
    if value in ['', None]:
        # Provide a default value if provided with a null input
        return '1'

    value = str(value).strip()

    pattern = r'(.*?)(\d+)?$'

    result = re.search(pattern, value)

    # No match!
    if result is None:
        return value

    groups = result.groups()

    # If we cannot match the regex, then simply return the provided value
    if len(groups) != 2:
        return value

    prefix, number = groups

    # No number extracted? Simply return the prefix (without incrementing!)
    if not number:
        return prefix

    # Record the width of the number
    width = len(number)

    try:
        number = int(number) + 1
        number = str(number)
    except ValueError:
        pass

    return prefix + str(number).zfill(width)


def decimal2string(d):
    """Format a Decimal number as a string, stripping out any trailing zeroes or decimal points. Essentially make it look like a whole number if it is one.

    Args:
        d: A python Decimal object

    Returns:
        A string representation of the input number
    """
    if type(d) is Decimal:
        d = normalize(d)

    try:
        # Ensure that the provided string can actually be converted to a float
        float(d)
    except ValueError:
        # Not a number
        return str(d)

    s = str(d)

    # Return entire number if there is no decimal place
    if '.' not in s:
        return s

    return s.rstrip('0').rstrip('.')


def decimal2money(d, currency=None):
    """Format a Decimal number as Money.

    Args:
        d: A python Decimal object
        currency: Currency of the input amount, defaults to default currency in settings

    Returns:
        A Money object from the input(s)
    """
    if not currency:
        currency = currency_code_default()
    return Money(d, currency)


def WrapWithQuotes(text, quote='"'):
    """Wrap the supplied text with quotes.

    Args:
        text: Input text to wrap
        quote: Quote character to use for wrapping (default = "")

    Returns:
        Supplied text wrapped in quote char
    """
    if not text.startswith(quote):
        text = quote + text

    if not text.endswith(quote):
        text = text + quote

    return text


def GetExportOptions() -> list:
    """Return a set of allowable import / export file formats."""
    return [['csv', 'CSV'], ['xlsx', 'Excel'], ['tsv', 'TSV']]


def GetExportFormats() -> list:
    """Return a list of allowable file formats for importing or exporting tabular data."""
    return [opt[0] for opt in GetExportOptions()]


def escape_export_value(value):
    """Escape a value for export to a tabular data file, to prevent formula injection.

    String values which start with a character that a spreadsheet application
    may interpret as a formula are prefixed with a single quote character.
    Non-string values are returned unchanged, as are strictly numeric
    strings (e.g. "-222", "+1.5", "12e6"), which are not a formula risk.

    Ref: https://owasp.org/www-community/attacks/CSV_Injection
    """
    if not isinstance(value, str):
        return value

    if value.startswith(('+', '-')) and re.fullmatch(
        r'[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?', value
    ):
        return value

    if value.startswith(('=', '+', '-', '@', '\t', '\r')):
        return "'" + value

    return value


def DownloadFile(
    data, filename, content_type='application/text', inline=False
) -> StreamingHttpResponse:
    """Create a dynamic file for the user to download.

    Args:
        data: Raw file data (string or bytes)
        filename: Filename for the file download
        content_type: Content type for the download
        inline: Download "inline" or as attachment? (Default = attachment)

    Return:
        A StreamingHttpResponse object wrapping the supplied data
    """
    filename = WrapWithQuotes(filename)
    length = len(data)

    if isinstance(data, str):
        wrapper = FileWrapper(io.StringIO(data))
    else:
        wrapper = FileWrapper(io.BytesIO(data))

    response = StreamingHttpResponse(wrapper, content_type=content_type)
    if isinstance(data, str):
        length = len(bytes(data, response.charset))
    response['Content-Length'] = length

    if inline:
        disposition = f'inline; filename={filename}'
    else:
        disposition = f'attachment; filename={filename}'

    response['Content-Disposition'] = disposition
    return response


def increment_serial_number(serial, part=None):
    """Given a serial number, (attempt to) generate the *next* serial number.

    Note: This method is exposed to custom plugins.

    Arguments:
        serial: The serial number which should be incremented
        part: Optional part object to provide additional context for incrementing the serial number

    Returns:
        incremented value, or None if incrementing could not be performed.
    """
    from InvenTree.exceptions import log_error
    from InvenTree.ready import isReadOnlyCommand
    from plugin import PluginMixinEnum, registry

    # Ensure we start with a string value
    if serial is not None:
        serial = str(serial).strip()

    if not isReadOnlyCommand():
        # First, let any plugins attempt to increment the serial number
        for plugin in registry.with_mixin(PluginMixinEnum.VALIDATION):
            try:
                if not hasattr(plugin, 'increment_serial_number'):
                    continue

                signature = inspect.signature(plugin.increment_serial_number)

                # Note: 2024-08-21 - The 'part' parameter has been added to the signature
                if 'part' in signature.parameters:
                    result = plugin.increment_serial_number(serial, part=part)
                else:
                    result = plugin.increment_serial_number(serial)
                if result is not None:
                    return str(result)
            except Exception:
                log_error('increment_serial_number', plugin=plugin.slug)

    # If we get to here, no plugins were able to "increment" the provided serial value
    # Attempt to perform increment according to some basic rules
    return increment(serial)


def extract_serial_numbers(
    input_string, expected_quantity: int, starting_value=None, part=None
):
    """Extract a list of serial numbers from a provided input string.

    The input string can be specified using the following concepts:

    - Individual serials are separated by comma (or whitespace): 1, 2, 3, 6,22
    - Sequential ranges with provided limits are separated by hyphens: 1-5, 20-40
    - Ranges must not contain whitespace (e.g. "20 - 40" is read as three separate values)
    - If the number of supplied values matches the expected quantity, each value is used as-is
      (i.e. "10-15" with an expected quantity of 1 yields the single serial "10-15")
    - The "next" available serial number can be specified with the tilde (~) character
    - Serial numbers can be supplied as <start>+ for getting all expected numbers starting from <start>
    - Serial numbers can be supplied as <start>+<length> for getting <length> numbers starting from <start>

    Actual generation of sequential serials is passed to the 'validation' plugin mixin,
    allowing custom plugins to determine how serial values are incremented.

    Arguments:
        input_string: Input string with specified serial numbers (string, or integer)
        expected_quantity: The number of (unique) serial numbers we expect
        starting_value: Provide a starting value for the sequence (or None)
        part: Part that should be used as context
    """
    if starting_value is None:
        starting_value = increment_serial_number(None, part=part)

    try:
        expected_quantity = int(expected_quantity)
    except ValueError:
        raise ValidationError([_('Invalid quantity provided')])

    if expected_quantity > 1000:
        raise ValidationError({
            'quantity': [_('Cannot serialize more than 1000 items at once')]
        })

    input_string = str(input_string).strip() if input_string else ''

    if len(input_string) == 0:
        raise ValidationError([_('Empty serial number string')])

    next_value = increment_serial_number(starting_value, part=part)

    # Substitute ~ character with latest value
    while '~' in input_string and next_value:
        input_string = input_string.replace('~', str(next_value), 1)
        next_value = increment_serial_number(next_value, part=part)

    from stock.models import StockItem

    serial_max_length = int(StockItem._meta.get_field('serial').max_length)

    # Split input string by whitespace or comma (,) characters
    groups = [group for group in re.split(r'[\s,]+', input_string) if group]

    serials = []
    errors = []

    def add_error(error: str):
        """Helper function for adding an error message."""
        if error not in errors:
            errors.append(error)

    def add_serial(serial):
        """Helper function to check for duplicated values."""
        serial = serial.strip()

        # Ignore blank / empty serials
        if len(serial) == 0:
            return

        if len(serial) > serial_max_length:
            add_error(
                _('Serial number exceeds maximum length')
                + f' ({serial_max_length}): {serial[:20]}...'
            )
        elif serial in serials:
            add_error(_('Duplicate serial') + f': {serial}')
        else:
            serials.append(serial)

    # If the user has supplied the correct number of serials, do not split into groups
    if groups and len(groups) == expected_quantity:
        for group in groups:
            add_serial(group)

        if len(errors) > 0:
            raise ValidationError(errors)
        else:
            return serials

    for group in groups:
        # Calculate the "remaining" quantity of serial numbers
        remaining = expected_quantity - len(serials)

        group = group.strip()

        if '-' in group:
            """Hyphen indicates a range of values:
            e.g. 10-20
            """
            items = group.split('-')

            if len(items) == 2:
                a = items[0]
                b = items[1]

                if a == b:
                    # Invalid group
                    add_error(_(f'Invalid group: {group}'))
                    continue

                group_items = []

                count = 0

                a_next = a

                while a_next is not None and a_next not in group_items:
                    group_items.append(a_next)
                    count += 1

                    # Progress to the 'next' sequential value
                    a_next = str(increment_serial_number(a_next))

                    if a_next == b:
                        # Successfully got to the end of the range
                        group_items.append(b)
                        break

                    elif count > remaining:
                        # More than the allowed number of items
                        break

                    elif a_next is None:
                        break

                if len(group_items) > remaining:
                    add_error(
                        _(
                            f'Group range {group} exceeds allowed quantity ({expected_quantity})'
                        )
                    )
                elif (
                    len(group_items) > 0
                    and group_items[0] == a
                    and group_items[-1] == b
                ):
                    # In this case, the range extraction looks like it has worked
                    for item in group_items:
                        add_serial(item)
                else:
                    add_error(_(f'Invalid group: {group}'))

            else:
                # In the case of a different number of hyphens, simply add the entire group
                add_serial(group)

        elif '+' in group:
            """Plus character (+) indicates either:
            - <start>+ - Expected number of serials, beginning at the specified 'start' character
            - <start>+<num> - Specified number of serials, beginning at the specified 'start' character
            """
            items = group.split('+')

            sequence_items = []
            counter = 0
            sequence_count = max(0, expected_quantity - len(serials))

            if len(items) > 2 or len(items) == 0:
                add_error(_(f'Invalid group: {group}'))
                continue
            elif len(items) == 2:
                try:
                    if items[1]:
                        sequence_count = int(items[1]) + 1
                except ValueError:
                    add_error(_(f'Invalid group: {group}'))
                    continue

            value = items[0]

            # Keep incrementing up to the specified quantity
            while (
                value is not None
                and value not in sequence_items
                and counter < sequence_count
            ):
                sequence_items.append(value)
                value = increment_serial_number(value)
                counter += 1

            if len(sequence_items) == sequence_count:
                for item in sequence_items:
                    add_serial(item)
            else:
                add_error(_(f'Invalid group: {group}'))

        else:
            # At this point, we assume that the 'group' is just a single serial value
            add_serial(group)

    if len(errors) > 0:
        raise ValidationError(errors)

    if len(serials) == 0:
        raise ValidationError([_('No serial numbers found')])

    if len(errors) == 0 and len(serials) != expected_quantity:
        n = len(serials)
        q = expected_quantity

        raise ValidationError([
            _(f'Number of unique serial numbers ({n}) must match quantity ({q})')
        ])

    return serials


def validateFilterString(value: str, model=None) -> dict:
    """Validate that a provided filter string looks like a list of comma-separated key=value pairs.

    These should nominally match to a valid database filter based on the model being filtered.

    e.g. "category=6, IPN=12"
    e.g. "part__name=widget"
    e.g. "item=[1,2,3], status=active"

    The ReportTemplate class uses the filter string to work out which items a given report applies to.
    For example, an acceptance test report template might only apply to stock items with a given IPN,
    so the string could be set to:

    filters = "IPN = ACME0001"

    Returns a map of key:value pairs
    """
    # Empty results map
    results = {}

    value = str(value).strip()

    if not value or len(value) == 0:
        return results

    # Split by comma, but ignore commas within square brackets
    groups = re.split(r',(?![^\[]*\])', value)

    for group in groups:
        group = group.strip()

        pair = group.split('=')

        if len(pair) != 2:
            raise ValidationError(f'Invalid group: {group}')

        k, v = pair

        k = k.strip()
        v = v.strip()

        if not k or not v:
            raise ValidationError(f'Invalid group: {group}')

        # Account for 'list' support
        if v.startswith('[') and v.endswith(']'):
            try:
                v = json.loads(v)
            except json.JSONDecodeError:
                raise ValidationError(f'Invalid list value: {v}')

            if not isinstance(v, list):
                raise ValidationError(f'Expected a list for key "{k}", got {type(v)}')

        results[k] = v

    # If a model is provided, verify that the provided filters can be used against it
    if model is not None:
        try:
            model.objects.filter(**results)
        except FieldError as e:
            raise ValidationError(str(e))

    return results


def clean_decimal(number):
    """Clean-up decimal value."""
    # Check if empty
    if number is None or number == '' or number == 0:
        return Decimal(0)

    # Convert to string and remove spaces
    number = str(number).replace(' ', '')

    # Guess what type of decimal and thousands separators are used
    count_comma = number.count(',')
    count_point = number.count('.')

    if count_comma == 1:
        # Comma is used as decimal separator
        if count_point > 0:
            # Points are used as thousands separators: remove them
            number = number.replace('.', '')
        # Replace decimal separator with point
        number = number.replace(',', '.')
    elif count_point == 1:
        # Point is used as decimal separator
        if count_comma > 0:
            # Commas are used as thousands separators: remove them
            number = number.replace(',', '')

    # Convert to Decimal type
    try:
        clean_number = Decimal(number)
    except InvalidOperation:
        # Number cannot be converted to Decimal (eg. a string containing letters)
        return Decimal(0)

    return (
        clean_number.quantize(Decimal(1))
        if clean_number == clean_number.to_integral()
        else clean_number.normalize()
    )


def strip_html_tags(value: str, raise_error=True, field_name=None):
    """Strip HTML tags from an input string using the nh3 library.

    If raise_error is True, a ValidationError will be thrown if HTML tags are detected
    """
    value = str(value).strip()

    cleaned = nh3.clean(value, tags=frozenset())

    # Add escaped characters back in
    replacements = {'&gt;': '>', '&lt;': '<', '&amp;': '&'}

    for o, r in replacements.items():
        cleaned = cleaned.replace(o, r)

    # If the length changed, it means that HTML tags were removed!
    if len(cleaned) != len(value) and raise_error:
        field = field_name or 'non_field_errors'
        raise ValidationError({field: [_('Remove HTML tags from this value')]})

    return cleaned


def remove_non_printable_characters(value: str, remove_newline=True) -> str:
    """Remove non-printable / control characters from the provided string."""
    cleaned = value

    # Remove ASCII control characters
    # Note that we do not sub out 0x0A (\n) here, it is done separately below
    regex = re.compile(r'[\u0000-\u0009\u000B-\u001F\u007F-\u009F]')
    cleaned = regex.sub('', cleaned)

    # Remove Unicode control characters
    regex = re.compile(r'[\u200E\u200F\u202A-\u202E]')
    cleaned = regex.sub('', cleaned)

    if remove_newline:
        regex = re.compile(r'[\x0A]')
        cleaned = regex.sub('', cleaned)

    return cleaned


def hash_barcode(barcode_data: str) -> str:
    """Calculate a 'unique' hash for a barcode string.

    This hash is used for comparison / lookup.

    We first remove any non-printable characters from the barcode data,
    as some browsers have issues scanning characters in.
    """
    barcode_data = str(barcode_data).strip()
    barcode_data = remove_non_printable_characters(barcode_data)

    barcode_hash = hashlib.md5(str(barcode_data).encode())

    return str(barcode_hash.hexdigest())


def current_time(local=True):
    """Return the current date and time as a datetime object.

    - If timezone support is active, returns a timezone aware time
    - If timezone support is not active, returns a timezone naive time

    Arguments:
        local: Return the time in the local timezone, otherwise UTC (default = True)

    """
    if settings.USE_TZ:
        now = timezone.now()
        now = to_local_time(now, target_tz_str=server_timezone() if local else 'UTC')
        return now
    else:
        return datetime.datetime.now()


def current_date(local=True):
    """Return the current date."""
    return current_time(local=local).date()


def server_timezone() -> str:
    """Return the timezone of the server as a string.

    e.g. "UTC" / "Australia/Sydney" etc
    """
    return settings.TIME_ZONE


def to_local_time(time, target_tz_str: Optional[str] = None):
    """Convert the provided time object to the local timezone.

    Arguments:
        time: The time / date to convert
        target_tz_str: The desired timezone (string) - defaults to server time

    Returns:
        A timezone aware datetime object, with the desired timezone

    Raises:
        TypeError: If the provided time object is not a datetime or date object
    """
    if isinstance(time, datetime.datetime):
        pass
    elif isinstance(time, datetime.date):
        time = timezone.datetime(year=time.year, month=time.month, day=time.day)
    else:
        raise TypeError(
            f'Argument must be a datetime or date object (found {type(time)}'
        )

    # Extract timezone information from the provided time
    source_tz = getattr(time, 'tzinfo', None)

    if not source_tz:
        # Default to UTC if not provided
        source_tz = ZoneInfo('UTC')

    if not target_tz_str:
        target_tz_str = server_timezone()

    try:
        target_tz = ZoneInfo(str(target_tz_str))
    except ZoneInfoNotFoundError:
        target_tz = ZoneInfo('UTC')

    target_time = time.replace(tzinfo=source_tz).astimezone(target_tz)

    return target_time


def get_objectreference(
    obj, type_ref: str = 'content_type', object_ref: str = 'object_id'
):
    """Lookup method for the GenericForeignKey fields.

    Attributes:
    - obj: object that will be resolved
    - type_ref: field name for the contenttype field in the model
    - object_ref: field name for the object id in the model

    Example implementation in the serializer:
    ```
    target = serializers.SerializerMethodField()
    def get_target(self, obj):
        return get_objectreference(obj, 'target_content_type', 'target_object_id')
    ```

    The method name must always be the name of the field prefixed by 'get_'
    """
    model_cls = getattr(obj, type_ref)
    obj_id = getattr(obj, object_ref)

    # check if references are set -> return nothing if not
    if model_cls is None or obj_id is None:
        return None

    # resolve referenced data into objects
    model_cls = model_cls.model_class()

    try:
        item = model_cls.objects.get(id=obj_id)
    except model_cls.DoesNotExist:
        return None

    url_fnc = getattr(item, 'get_absolute_url', None)

    # create output
    ret = {}
    if url_fnc:
        ret['link'] = url_fnc()

    return {
        'name': str(item),
        'model_name': str(model_cls._meta.verbose_name),
        'model_type': str(model_cls._meta.model_name),
        'model_id': getattr(item, 'pk', None),
        **ret,
    }


Inheritors_T = TypeVar('Inheritors_T')


def inheritors(
    cls: type[Inheritors_T], subclasses: bool = True
) -> set[type[Inheritors_T]]:
    """Return all classes that are subclasses from the supplied cls.

    Args:
        cls: The class to search for subclasses
        subclasses: Include subclasses of subclasses (default = True)
    """
    subcls = set()
    work = [cls]

    while work:
        parent = work.pop()
        for child in parent.__subclasses__():
            if child not in subcls:
                subcls.add(child)
                if subclasses:
                    work.append(child)
    return subcls


def pui_url(subpath: str) -> str:
    """Return the URL for a web subpath."""
    if not subpath.startswith('/'):
        subpath = '/' + subpath
    return f'/{settings.FRONTEND_URL_BASE}{subpath}'


def plugins_info(*args, **kwargs):
    """Return information about activated plugins."""
    from plugin import PluginMixinEnum, registry

    # Check if plugins are even enabled
    if not settings.PLUGINS_ENABLED:
        return False

    # Fetch active plugins
    plugins = registry.with_mixin(PluginMixinEnum.BASE)

    # Format list
    return [
        {'name': plg.name, 'slug': plg.slug, 'version': plg.version} for plg in plugins
    ]


def plugins_disabled_mixins() -> list[dict]:
    """Return information about active plugins which rely on a globally disabled integration.

    Some plugin mixins only have an effect if the matching global setting is enabled
    (e.g. a plugin which uses the UrlsMixin requires the 'ENABLE_PLUGINS_URL' setting).
    If the setting is disabled, the plugin silently "does nothing" for that mixin -
    which is hard to diagnose for an administrator.

    Returns:
        list: One entry for each (plugin, mixin) combination which is not operational
    """
    from common.settings import get_global_setting
    from plugin import PluginMixinEnum, registry

    # Check if plugins are even enabled
    if not settings.PLUGINS_ENABLED:
        return []

    # Map each "gated" mixin to the global setting which enables it
    mixin_settings = {
        PluginMixinEnum.APP: 'ENABLE_PLUGINS_APP',
        PluginMixinEnum.EVENTS: 'ENABLE_PLUGINS_EVENTS',
        PluginMixinEnum.MAIL: 'ENABLE_PLUGINS_MAILS',
        PluginMixinEnum.SCHEDULE: 'ENABLE_PLUGINS_SCHEDULE',
        PluginMixinEnum.URLS: 'ENABLE_PLUGINS_URL',
        PluginMixinEnum.USER_INTERFACE: 'ENABLE_PLUGINS_INTERFACE',
        PluginMixinEnum.WEBHOOK: 'ENABLE_PLUGINS_WEBHOOK',
    }

    # Use the "effective" setting value (which respects any overrides),
    # to match the value which is used when the mixins are activated
    enabled_settings = {
        setting
        for setting in mixin_settings.values()
        if str2bool(get_global_setting(setting, False, create=False))
    }

    disabled_mixins = {
        mixin: setting
        for mixin, setting in mixin_settings.items()
        if setting not in enabled_settings
    }

    if not disabled_mixins:
        return []

    results = []

    # Only active plugins which actually make use of the mixin are reported
    for plg in registry.with_mixin(PluginMixinEnum.BASE, active=True):
        for mixin, setting in disabled_mixins.items():
            try:
                if not plg.mixin_enabled(mixin):
                    continue
            except Exception:
                continue

            results.append({
                'plugin': plg.slug,
                # The plugin name may be a lazily translated string
                'name': str(plg.name),
                'mixin': str(mixin.value),
                'setting': setting,
            })

    return results


def sanitize_token(token_value: str, front=8, back=12) -> str:
    """Sanitize a token by replacing the middle characters with asterisks.

    Args:
        token_value: The token string to sanitize
        front: Number of characters to show at the start of the token (default = 8)
        back: Number of characters to show at the end of the token (default = 12)

    Returns:
        The sanitized token string

    Note:
        Values too short to keep the 'front' and 'back' sections visible
        are almost entirely masked, so that the full value is never exposed.
    """
    length = len(token_value)

    if length <= front + back:
        visible = min(front, length // 4)
        return token_value[:visible] + '*' * (length - visible)

    middle = length - (front + back)
    return token_value[:front] + '*' * middle + token_value[-back:]


def get_api_token_pepper() -> str:
    """Return the secret 'pepper' used to compute v2 tokens."""
    return settings.SECRET_KEY
