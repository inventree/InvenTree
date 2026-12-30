"""Rate limits for calls made to external APIs by plugins.

Limits are declared per plugin (e.g. '120/minute') and enforced across every process
(web server and background workers), so the state is stored in the database: in the
metadata of the plugin's PluginConfig, under RATE_LIMIT_METADATA_KEY.

Each limit is enforced with the generic cell rate algorithm (GCRA): a single timestamp
per limit (the "theoretical arrival time") is stored, and updated under a row lock.
A limit of N calls per period allows a burst of up to N calls, then one call per
period / N - equivalent to a sliding window, without storing a history of calls.

The lock is held only while the limits are checked and updated - not while the call
is made. If the check is made inside a longer database transaction, the lock is held
until that transaction ends.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from django.db import transaction

import structlog

from plugin.base.integration.api.errors import ApiThrottledError

logger = structlog.get_logger('inventree')

# Key under which the rate limit state is stored in the PluginConfig metadata
RATE_LIMIT_METADATA_KEY = 'inventree_api_rate_limit'

# The longest block honored from a Retry-After header (a guard against bad values)
MAX_RETRY_AFTER = timedelta(hours=1)

PERIODS = {
    's': 1,
    'sec': 1,
    'second': 1,
    'm': 60,
    'min': 60,
    'minute': 60,
    'h': 3600,
    'hour': 3600,
    'd': 86400,
    'day': 86400,
}

RATE_PATTERN = re.compile(r'^\s*(\d+)\s*/\s*(\d*)\s*([a-z]+?)s?\s*$')


@dataclass(frozen=True)
class RateLimit:
    """A limit of `count` calls per `period` seconds.

    Attributes:
        rate (str): The limit as declared (e.g. '120/minute'), used to store its state
        count (int): Number of calls allowed per period
        period (float): Length of the period, in seconds
    """

    rate: str
    count: int
    period: float

    @property
    def interval(self) -> float:
        """Return the time each call uses up from the limit, in seconds."""
        return self.period / self.count


def parse_rate(rate: str) -> RateLimit:
    """Parse a rate limit such as '120/minute', '1000/day' or '10/5min'.

    The format is '<calls>/<period>', where the period is a unit (second, minute,
    hour or day - or s, sec, m, min, h, d), optionally preceded by a multiplier.

    Raises:
        ValueError: If the rate is not valid
    """
    match = RATE_PATTERN.match(str(rate).lower())

    if not match or match.group(3) not in PERIODS:
        raise ValueError(f'Invalid rate limit: {rate!r}')

    count = int(match.group(1))
    multiplier = int(match.group(2) or 1)

    if count < 1 or multiplier < 1:
        raise ValueError(f'Invalid rate limit: {rate!r}')

    return RateLimit(
        rate=str(rate).strip(),
        count=count,
        period=float(multiplier * PERIODS[match.group(3)]),
    )


def parse_rates(value: Any) -> list[RateLimit]:
    """Parse a list of rate limits, or a comma separated string (e.g. '120/minute, 1000/day').

    Blank values are ignored. Raises ValueError if any rate is not valid.
    """
    if not value:
        return []

    if isinstance(value, str):
        value = value.split(',')

    return [parse_rate(rate) for rate in value if str(rate).strip()]


def validate_rate_limit_setting(value: Any) -> None:
    """Validate the API_CALL_RATE_LIMIT setting.

    Raises:
        ValidationError: If the value is not a comma separated list of rate limits
    """
    from django.core.exceptions import ValidationError

    try:
        parse_rates(value)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def parse_retry_after(value: Any) -> Optional[float]:
    """Return the number of seconds to wait, from a Retry-After header value.

    The value can be a number of seconds, or an HTTP date. Returns None if the value
    is missing or invalid; the result is limited to MAX_RETRY_AFTER.
    """
    if value is None:
        return None

    value = str(value).strip()

    try:
        seconds = float(value)
    except ValueError:
        try:
            retry_at = _as_utc(parsedate_to_datetime(value))
            seconds = (retry_at - _now()).total_seconds()
        except (TypeError, ValueError, IndexError, OverflowError):
            return None

    if seconds != seconds or seconds <= 0:  # NaN, or nothing to wait for
        return None

    return min(seconds, MAX_RETRY_AFTER.total_seconds())


def acquire(plugin, limits: list[RateLimit]) -> None:
    """Use up one call from each of the plugin's rate limits.

    Either every limit allows the call (and each is updated), or none is changed.

    Arguments:
        plugin: The plugin making the call
        limits: The plugin's rate limits

    Raises:
        ApiThrottledError: If any limit has been reached, or the external API asked
            for calls to stop (see block()). `retry_after` gives the seconds to wait.
    """
    if not limits:
        return

    with transaction.atomic():
        config, metadata, state = _lock_state(plugin)

        if config is None:
            return

        now = _now()
        wait = 0.0

        blocked_until = _parse_time(state.get('blocked_until'))

        if blocked_until and blocked_until > now:
            wait = (blocked_until - now).total_seconds()

        stored = state.get('limits')
        stored = stored if isinstance(stored, dict) else {}
        updated = {}

        for limit in limits:
            tat = max(_parse_time(stored.get(limit.rate)) or now, now)
            new_tat = tat + timedelta(seconds=limit.interval)
            excess = (new_tat - now).total_seconds() - limit.period

            if excess > 0:
                wait = max(wait, excess)

            updated[limit.rate] = new_tat.isoformat()

        if wait > 0:
            raise ApiThrottledError(
                f"Rate limit reached for plugin '{plugin.slug}': retry after {wait:.1f} seconds",
                retry_after=wait,
            )

        # Limits which are no longer declared are dropped
        state['limits'] = updated
        state.pop('blocked_until', None)

        _save_state(config, metadata, state)


def block(plugin, seconds: float) -> None:
    """Refuse further calls from the plugin for the given number of seconds.

    Used when the external API responds with 429 (too many requests) and a
    Retry-After header. An existing, longer block is kept.
    """
    seconds = min(float(seconds), MAX_RETRY_AFTER.total_seconds())

    if not seconds > 0:
        return

    with transaction.atomic():
        config, metadata, state = _lock_state(plugin)

        if config is None:
            return

        until = _now() + timedelta(seconds=seconds)
        current = _parse_time(state.get('blocked_until'))

        if current and current >= until:
            return

        state['blocked_until'] = until.isoformat()
        _save_state(config, metadata, state)

    logger.info(
        "API calls from plugin '%s' paused for %.1f seconds (requested by the API)",
        plugin.slug,
        seconds,
    )


def reset(plugin) -> None:
    """Clear the rate limit state for a plugin (e.g. after its limits change)."""
    with transaction.atomic():
        config, metadata, _state = _lock_state(plugin)

        if config is not None and RATE_LIMIT_METADATA_KEY in metadata:
            metadata.pop(RATE_LIMIT_METADATA_KEY)
            type(config).objects.filter(pk=config.pk).update(metadata=metadata)


def _now() -> datetime:
    """Return the current time, in UTC (separate, so that tests can control it).

    Always timezone-aware, whatever the USE_TZ setting: the stored state is
    compared across processes, so it must not depend on local time.
    """
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """Return a datetime in UTC (a naive value is taken to be UTC already)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def _parse_time(value: Any) -> Optional[datetime]:
    """Parse a stored timestamp, ignoring invalid values."""
    if not isinstance(value, str):
        return None

    try:
        return _as_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _lock_state(plugin) -> tuple[Any, dict, dict]:
    """Lock the plugin's PluginConfig row, and return (config, metadata, state).

    Must be called inside a transaction. The row is re-read under the lock, so the
    metadata stored by other plugins (or users) since it was cached is kept.
    Returns (None, {}, {}) if the plugin has no PluginConfig.
    """
    from plugin.models import PluginConfig

    cached = plugin.plugin_config()

    # Note: PluginConfig.__init__ reads other fields, so they must not be deferred
    config = (
        PluginConfig.objects
        .select_for_update()
        .filter(pk=getattr(cached, 'pk', None))
        .first()
    )

    if config is None:
        logger.warning(
            "Rate limits for plugin '%s' not applied: no plugin configuration found",
            getattr(plugin, 'slug', plugin),
        )
        return None, {}, {}

    metadata = config.metadata if isinstance(config.metadata, dict) else {}
    state = metadata.get(RATE_LIMIT_METADATA_KEY)

    return config, metadata, dict(state) if isinstance(state, dict) else {}


def _save_state(config, metadata: dict, state: dict) -> None:
    """Store the rate limit state, without calling PluginConfig.save().

    Only the metadata field is written, so this does not trigger a plugin reload,
    or any other side effects of saving the plugin configuration.
    """
    metadata[RATE_LIMIT_METADATA_KEY] = state
    type(config).objects.filter(pk=config.pk).update(metadata=metadata)
