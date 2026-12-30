"""Helper functions for converting between units."""

import logging
import re
from hashlib import md5
from typing import Optional

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

import pint
import pint.pint_eval
import structlog

from common.settings import get_global_setting, set_global_setting
from InvenTree.cache import get_session_cache, set_session_cache

_UNIT_REG_CACHE_KEY = 'unit_registry_hash'
_unit_registry = None
_unit_registry_hash: str = ''

# Registry of built-in units only (never modified after construction)
_base_unit_registry = None

# Relative tolerance used when comparing converted (floating point) numeric values
NUMERIC_RELATIVE_TOLERANCE = 1e-9

logger = structlog.get_logger('inventree')

# Disable log output for Pint library
logging.getLogger('pint').setLevel(logging.ERROR)


# Limits for the power operator in a unit expression (see safe_power)
MAX_UNIT_EXPONENT = 1000
MAX_POWER_BASE = 1e300

_pint_power = pint.pint_eval._BINARY_OPERATOR_MAP['**']


def safe_power(left, right):
    """Power operator for pint expressions, which rejects excessively large operands.

    Pint evaluates integer powers exactly, so a short user-provided string
    (e.g. '9**9**9') could otherwise block the server process indefinitely.
    """
    exponent = right

    if isinstance(right, pint.Quantity):
        exponent = right.to_base_units().magnitude

    # Pint may provide a plain number, a Quantity, or a ParserHelper (which has a 'scale')
    base = getattr(left, 'magnitude', getattr(left, 'scale', left))
    units = getattr(left, '_units', left if hasattr(left, 'scale') else {})

    if isinstance(exponent, (int, float)):
        # Existing unit exponents are multiplied by the new exponent
        largest = max([1, *(abs(value) for value in units.values())])

        if abs(exponent) * largest > MAX_UNIT_EXPONENT or abs(base) > MAX_POWER_BASE:
            raise pint.DefinitionSyntaxError('Exponent is too large')

    return _pint_power(left, right)


# The operator map is shared by every pint registry, and by the unit definition parser
pint.pint_eval._BINARY_OPERATOR_MAP['**'] = safe_power


def can_cache_registry() -> bool:
    """Return True if it is appropriate to cache the unit registry.

    Prevent caching under certain conditions (such as database migration)
    to prevent database access.
    """
    import InvenTree.ready

    return not any([
        InvenTree.ready.isImportingData(),
        InvenTree.ready.isRunningBackup(),
        InvenTree.ready.isRunningMigrations(),
        InvenTree.ready.isInTestMode(),
    ])


def get_unit_registry_hash():
    """Return a hash representing the current state of the unit registry.

    We use this to determine if we need to reload the unit registry,
    due to changes in the database.
    """
    # Look in the session cache first (faster, and potentially newer)
    registry_hash = get_session_cache(_UNIT_REG_CACHE_KEY)

    if registry_hash is None:
        registry_hash = get_global_setting(
            '_UNIT_REGISTRY_HASH', create=False, backup_value=''
        )

        if registry_hash:
            set_session_cache(_UNIT_REG_CACHE_KEY, registry_hash)

    return registry_hash


def set_unit_registry_hash(registry_hash: str):
    """Save the hash representing the current state of the unit registry.

    Because most of the registry is static, we only need to consider the
    CustomUnit entries in the database.
    """
    global _unit_registry_hash
    _unit_registry_hash = registry_hash

    if not can_cache_registry():
        return

    # Save to both the global settings and the session cache
    set_global_setting('_UNIT_REGISTRY_HASH', registry_hash)
    set_session_cache(_UNIT_REG_CACHE_KEY, registry_hash)


def get_unit_registry():
    """Return a custom instance of the Pint UnitRegistry."""
    global _unit_registry
    global _unit_registry_hash

    # Cache the unit registry for speedier access
    if _unit_registry is None:
        return reload_unit_registry()

    # Check if the unit registry has changed
    if can_cache_registry() and _unit_registry_hash != get_unit_registry_hash():
        logger.info('Unit registry hash has changed, reloading unit registry')
        return reload_unit_registry()

    return _unit_registry


def new_base_registry() -> pint.UnitRegistry:
    """Construct a new pint UnitRegistry, with InvenTree's default (non-custom) unit definitions."""
    reg = pint.UnitRegistry(autoconvert_offset_to_baseunit=True)

    # Aliases for temperature units
    reg.define('@alias degC = Celsius')
    reg.define('@alias degF = Fahrenheit')
    reg.define('@alias degK = Kelvin')

    # Override R as ohm (pint defines R as an SI prefix by default)
    reg.define('R = ohm')

    # Define some "standard" additional units
    reg.define('piece = 1')
    reg.define('each = 1 = ea')
    reg.define('dozen = 12 = dz')
    reg.define('hundred = 100')
    reg.define('thousand = 1000')

    return reg


def is_base_unit_name(name: str) -> bool:
    """Return True if the provided name resolves to a built-in (non-custom) unit.

    This includes prefixed and plural forms (e.g. 'kpound', 'meters'),
    as pint would resolve these to the existing unit definition.
    """
    global _base_unit_registry

    if not name:
        return False

    if _base_unit_registry is None:
        _base_unit_registry = new_base_registry()

    # Note: 'name in registry' cannot be used here, as it evaluates expressions (e.g. 'm/A')
    try:
        return len(_base_unit_registry.parse_unit_name(name)) > 0
    except Exception:
        return False


def reload_unit_registry():
    """Reload the unit registry from the database.

    This function is called at startup, and whenever the database is updated.
    """
    import time

    t_start = time.time()

    global _unit_registry

    _unit_registry = None

    reg = new_base_registry()

    # Allow for custom units to be defined in the database
    # Calculate a hash of all custom units
    hash_md5 = md5()

    try:
        from common.models import CustomUnit

        custom_units = list(CustomUnit.objects.all())
    except Exception:
        # Database is likely not ready
        custom_units = []

    for cu in custom_units:
        try:
            fmt = cu.fmt_string()
            reg.define(fmt)

            hash_md5.update(fmt.encode('utf-8'))

        except Exception as e:
            logger.exception('Failed to load custom unit: %s - %s', cu.fmt_string(), e)

    # Once custom units are loaded, save registry
    _unit_registry = reg

    # Update the unit registry hash
    set_unit_registry_hash(hash_md5.hexdigest())

    dt = time.time() - t_start
    logger.debug('Loaded unit registry in %.3f s', dt)

    return reg


def build_candidate_unit_registry(
    pending_fmt_string: str, exclude_pk: Optional[int] = None
) -> pint.UnitRegistry:
    """Build a throwaway unit registry, to validate a pending (not yet saved) custom unit definition.

    This constructs the registry that *would* result from saving the pending custom unit,
    without touching the shared, cached unit registry. This allows us to detect issues
    (such as a circular reference between two custom units) which only appear once every
    custom unit definition is loaded together.

    Arguments:
        pending_fmt_string: The pint format string for the (not yet saved) custom unit
        exclude_pk: If provided, exclude the CustomUnit with this primary key from the
            existing database records (used when validating an update to an existing unit)

    Returns:
        A new pint.UnitRegistry instance, with all custom units (including the pending one) loaded
    """
    from common.models import CustomUnit

    reg = new_base_registry()

    custom_units = CustomUnit.objects.all()

    if exclude_pk is not None:
        custom_units = custom_units.exclude(pk=exclude_pk)

    for cu in custom_units:
        reg.define(cu.fmt_string())

    reg.define(pending_fmt_string)

    return reg


def from_engineering_notation(value):
    """Convert a provided value to 'natural' representation from 'engineering' notation.

    Ref: https://en.wikipedia.org/wiki/Engineering_notation

    In "engineering notation", the unit (or SI prefix) is often combined with the value,
    and replaces the decimal point.

    Examples:
    - 1K2 -> 1.2K
    - 3n05 -> 3.05n
    - 8R6 -> 8.6R

    And, we should also take into account any provided trailing strings:

    - 1K2 ohm -> 1.2K ohm
    - 10n005F -> 10.005nF
    """
    value = str(value).strip()

    pattern = r'(\d+)([a-zA-Z]+)(\d+)(.*)'

    if match := re.match(pattern, value):
        left, prefix, right, suffix = match.groups()
        return f'{left}.{right}{prefix}{suffix}'

    return value


def convert_value(value, unit=None):
    """Attempt to convert a value to a specified unit.

    Arguments:
        value: The value to convert
        unit: The target unit to convert to

    Returns:
        The converted value (ideally a pint.Quantity value)

    Raises:
        Exception if the value cannot be converted to the specified unit
    """
    ureg = get_unit_registry()

    # Convert the provided value to a pint.Quantity object
    value = ureg.Quantity(value)

    # Convert to the specified unit
    if unit:
        if is_dimensionless(value):
            magnitude = value.to_base_units().magnitude
            value = ureg.Quantity(magnitude, unit)
        else:
            value = value.to(unit)

    return value


def convert_physical_value(value: str, unit: Optional[str] = None, strip_units=True):
    """Validate that the provided value is a valid physical quantity.

    Arguments:
        value: Value to validate (str)
        unit: Optional unit to convert to, and validate against
        strip_units: If True, strip units from the returned value, and return only the dimension

    Returns:
        The converted quantity, in the specified units

    Raises:
        ValidationError: If the value is invalid or cannot be converted to the specified unit
    """
    ureg = get_unit_registry()

    # Check that the provided unit is available in the unit registry
    if unit:
        try:
            valid = unit in ureg
        except Exception:
            valid = False

        if not valid:
            raise ValidationError(_(f'Invalid unit provided ({unit})'))

    original = str(value).strip()

    # Ensure that the value is a string
    value = str(value).strip() if value else ''
    unit = str(unit).strip() if unit else ''

    # Handle imperial length measurements
    if value.count("'") == 1 and value.endswith("'"):
        value = value.replace("'", ' feet')

    if value.count('"') == 1 and value.endswith('"'):
        value = value.replace('"', ' inches')

    # Error on blank values
    if not value:
        raise ValidationError(_('No value provided'))

    # Construct a list of values to "attempt" to convert
    attempts = [value]

    # Attempt to convert from engineering notation
    eng = from_engineering_notation(value)
    attempts.append(eng)

    # Append the unit, if provided
    # These are the "final" attempts to convert the value, and *must* appear after previous attempts
    if unit:
        attempts.append(f'{value}{unit}')
        attempts.append(f'{eng}{unit}')

    value: Optional[str] = None

    # Run through the available "attempts", take the first successful result
    for attempt in attempts:
        try:
            value = convert_value(attempt, unit)
            break
        except Exception:
            value = None

    if value is None:
        if unit:
            raise ValidationError(_(f'Could not convert {original} to {unit}'))
        else:
            raise ValidationError(_('Invalid quantity provided'))

    # Calculate the "magnitude" of the value, as a float
    # If the value is specified strangely (e.g. as a fraction or a dozen), this can cause issues
    # So, we ensure that it is converted to a floating point value
    # If we wish to return a "raw" value, some trickery is required
    try:
        if unit:
            magnitude = ureg.Quantity(value.to(ureg.Unit(unit))).magnitude
        else:
            magnitude = ureg.Quantity(value.to_base_units()).magnitude

        magnitude = float(ureg.Quantity(magnitude).to_base_units().magnitude)
    except Exception as exc:
        raise ValidationError(_('Invalid quantity provided') + f': ({exc})')

    if strip_units:
        return magnitude
    elif unit or value.units:
        return ureg.Quantity(magnitude, unit or value.units)
    return ureg.Quantity(magnitude)


def is_dimensionless(value):
    """Determine if the provided value is 'dimensionless'.

    A dimensionless value might look like:

    0.1
    1/2 dozen
    three thousand
    1.2 dozen
    (etc)
    """
    ureg = get_unit_registry()

    # Ensure the provided value is in the right format
    value = ureg.Quantity(value)

    if value.units == ureg.dimensionless:
        return True

    return value.to_base_units().units == ureg.dimensionless


def numeric_tolerance(value: float) -> float:
    """Return the tolerance to use when comparing the provided numeric value.

    Unit conversion (e.g. '100nF' vs '0.1uF') can produce floating point values which
    differ in the last few bits, so an exact equality comparison is not reliable.
    The tolerance scales with the magnitude of the value (a zero value is compared exactly).
    """
    return abs(value) * NUMERIC_RELATIVE_TOLERANCE


def numeric_range(value: float) -> tuple[float, float]:
    """Return the (min, max) range within which a numeric value is considered equal."""
    epsilon = numeric_tolerance(value)
    return (value - epsilon, value + epsilon)
