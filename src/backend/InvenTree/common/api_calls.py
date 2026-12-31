"""Recording of outgoing API calls made by plugins (APICallMixin).

- record_call(): store an ApiCallRecord for a call (secrets masked, content truncated)
- track_failures(): add an error log entry after repeated failures
- delete_old_records(): delete records older than API_CALL_RETENTION_DAYS
"""

import hashlib
import json
import traceback
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import parse_qsl, urlencode

from django.core.cache import cache
from django.db import transaction
from django.utils.timezone import now

import structlog

from common.settings import get_global_setting

if TYPE_CHECKING:  # pragma: no cover
    from common.models import ApiCallRecord
    from plugin.base.integration.api.request import ApiCallResult

logger = structlog.get_logger('inventree')

# Number of records deleted per transaction by the retention task
DELETE_BATCH_SIZE = 1000

# Consecutive failures are counted for this long (since the last failure)
FAILURE_COUNT_TIMEOUT = 7 * 24 * 60 * 60

# Maximum length of a stored URL
MAX_URL_LENGTH = 4096

# HTTP status codes which indicate a problem with the API or the plugin's configuration
# (other 4xx responses usually depend on the request, e.g. 404 for an unknown part)
COUNTED_STATUS_CODES = {401, 403, 407, 429}


def recording_enabled() -> bool:
    """Return True if API calls should be recorded in the database."""
    return bool(get_global_setting('API_CALL_LOGGING', True, create=False))


def body_logging_mode() -> str:
    """Return the content logging mode: 'all', 'errors' or 'none'."""
    mode = str(get_global_setting('API_CALL_BODY_LOGGING', 'errors', create=False))
    return mode if mode in ('all', 'errors', 'none') else 'errors'


def max_body_size() -> int:
    """Return the maximum size of stored request / response content, in bytes."""
    try:
        size = int(get_global_setting('API_CALL_MAX_BODY_SIZE', 64, create=False))
    except (TypeError, ValueError):
        size = 64

    return max(size, 1) * 1024


def can_access_database() -> bool:
    """Return True if records can be written (not during migrations, data import, etc.)."""
    import InvenTree.ready

    return not any([
        InvenTree.ready.isImportingData(),
        InvenTree.ready.isRunningMigrations(),
        InvenTree.ready.isRunningBackup(),
        InvenTree.ready.isRebuildingData(),
    ])


# region Masking and truncation


def masked_keys(result: 'ApiCallResult') -> set[str]:
    """Return the (lower case) field names whose values are masked in stored content."""
    from plugin.base.integration.api.request import ALWAYS_MASKED_PARAMS

    return {k.lower() for k in ALWAYS_MASKED_PARAMS} | {
        k.lower() for k in result.request.masked_params
    }


def mask_data(data: Any, keys: set[str]) -> Any:
    """Recursively mask values of sensitive keys in JSON-like data."""
    from plugin.base.integration.api.request import MASK

    if isinstance(data, dict):
        return {
            key: (MASK if str(key).lower() in keys else mask_data(value, keys))
            for key, value in data.items()
        }

    if isinstance(data, list):
        return [mask_data(item, keys) for item in data]

    return data


def mask_text(text: str, keys: set[str]) -> str:
    """Mask sensitive values in text content (JSON or form encoded)."""
    from plugin.base.integration.api.request import MASK

    stripped = text.strip()

    if stripped[:1] in ('{', '['):
        try:
            return json.dumps(mask_data(json.loads(stripped), keys))
        except ValueError:
            return text

    if '=' in stripped and '\n' not in stripped and ' ' not in stripped:
        try:
            fields = parse_qsl(stripped, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            return text

        return urlencode(
            [(k, MASK if k.lower() in keys else v) for k, v in fields], safe='*'
        )

    return text


def truncate(content: bytes, limit: int) -> str:
    """Decode content as text, truncated to the given number of bytes."""
    if len(content) <= limit:
        return content.decode('utf-8', errors='replace')

    text = content[:limit].decode('utf-8', errors='ignore')
    return f'{text}\n[truncated: {len(content) - limit} more bytes]'


def request_content(result: 'ApiCallResult', limit: int) -> str:
    """Return the request body as text (masked and truncated)."""
    request = result.request

    if request.kwargs.get('files'):
        return '[multipart content not recorded]'

    data = request.data

    if data is None or data in (b'', ''):
        return ''

    keys = masked_keys(result)

    if isinstance(data, dict | list | tuple):
        try:
            data = json.dumps(mask_data(dict(data), keys), default=str)
        except (TypeError, ValueError):
            return f'[{type(data).__name__} content not recorded]'

        return truncate(data.encode(), limit)

    if isinstance(data, bytes):
        data = data.decode('utf-8', errors='replace')

    if not isinstance(data, str):
        return f'[{type(data).__name__} content not recorded]'

    return truncate(mask_text(data, keys).encode(), limit)


def response_content(result: 'ApiCallResult', limit: int) -> str:
    """Return the response body as text (masked and truncated)."""
    response = result.response

    if response is None:
        return ''

    if result.request.kwargs.get('stream'):
        # Reading the content would consume the stream before the plugin reads it
        return '[streamed content not recorded]'

    content = getattr(response, 'content', b'')

    if not isinstance(content, bytes) or not content:
        return ''

    # Mask before truncating (truncated JSON can not be parsed)
    if len(content) <= limit * 4:
        text = content.decode('utf-8', errors='replace')
        content = mask_text(text, masked_keys(result)).encode()

    return truncate(content, limit)


def not_recorded_note(mode: str) -> str:
    """Return the note stored in place of content which the body logging setting excludes."""
    if mode == 'none':
        return '[content not recorded: content logging is disabled]'

    return '[content not recorded: content is only logged for failed calls]'


def unrecorded_request_content(result: 'ApiCallResult', mode: str) -> str:
    """Return the note for request content excluded by the logging setting.

    Empty if the request had no content, so that 'no content' stays distinguishable.
    """
    request = result.request

    if request.kwargs.get('files') or request.data not in (None, b'', ''):
        return not_recorded_note(mode)

    return ''


def unrecorded_response_content(result: 'ApiCallResult', mode: str) -> str:
    """Return the note for response content excluded by the logging setting.

    Empty if the response had no content, so that 'no content' stays distinguishable.
    """
    response = result.response

    if response is None:
        return ''

    if result.request.kwargs.get('stream'):
        # Do not touch .content: that would consume the stream
        return '[streamed content not recorded]'

    content = getattr(response, 'content', b'')

    if isinstance(content, bytes) and content:
        return not_recorded_note(mode)

    return ''


def response_headers(result: 'ApiCallResult') -> dict:
    """Return the response headers (masked)."""
    from plugin.base.integration.api.request import mask_headers

    headers = getattr(result.response, 'headers', None)

    if not headers:
        return {}

    try:
        return mask_headers(dict(headers), result.request.masked_headers)
    except (TypeError, ValueError):
        return {}


# endregion


def current_user():
    """Return the user whose request is being processed (if any)."""
    from django.contrib.auth.models import User

    from InvenTree.context import get_current_user

    user = get_current_user()

    return user if isinstance(user, User) and user.pk else None


def build_record(plugin: str, result: 'ApiCallResult') -> 'ApiCallRecord':
    """Build (but do not save) a record for an API call."""
    from common.models import ApiCallRecord

    request = result.request
    response = result.response

    mode = body_logging_mode()
    store_content = mode == 'all' or (mode == 'errors' and not result.ok)
    limit = max_body_size()

    status_code = getattr(response, 'status_code', None)

    if not isinstance(status_code, int):
        status_code = None

    content_type = ''

    if response is not None:
        content_type = str(
            getattr(response, 'headers', {}).get('Content-Type', '') or ''
        )

    return ApiCallRecord(
        plugin=str(plugin or '')[:255],
        key=str(request.key or '')[:100],
        method=str(request.method or '')[:10],
        url=request.safe_url()[:MAX_URL_LENGTH],
        request_headers=request.safe_headers(),
        request_body=request_content(result, limit)
        if store_content
        else unrecorded_request_content(result, mode),
        status_code=status_code,
        response_headers=response_headers(result),
        response_body=response_content(result, limit)
        if store_content
        else unrecorded_response_content(result, mode),
        content_type=content_type[:255],
        status=result.status.value,
        error=result.error or '',
        duration_ms=max(int(result.duration_ms or 0), 0),
        attempts=max(int(result.attempts or 0), 0),
        user=current_user(),
    )


def record_call(plugin: str, result: 'ApiCallResult') -> Optional['ApiCallRecord']:
    """Store a record of an API call.

    Never raises: a call must not fail because it could not be recorded.

    Note: if the call is made inside a database transaction which is later
    rolled back, the record is rolled back too.

    Returns:
        The stored record, or None if the call was not recorded
    """
    try:
        if not can_access_database() or not recording_enabled():
            return None

        record = build_record(plugin, result)

        # Savepoint: a failed insert must not break the caller's transaction
        with transaction.atomic():
            record.save()

        return record
    except Exception:
        logger.warning(
            'Failed to record API call',
            plugin=plugin,
            url=result.request.safe_url(),
            exc_info=True,
        )
        return None


# region Failure tracking


def counts_as_failure(result: 'ApiCallResult') -> bool:
    """Does this result count towards the consecutive failure threshold?

    HTTP errors only count if they indicate a problem with the API itself, or with
    the plugin's configuration (5xx, authentication, rate limits) - not e.g. a 404
    for an item which does not exist.
    """
    from plugin.base.integration.api.request import ApiCallStatus

    if result.ok or result.status == ApiCallStatus.THROTTLED:
        return False

    if result.status == ApiCallStatus.HTTP_ERROR:
        code = result.status_code
        return code is None or code >= 500 or code in COUNTED_STATUS_CODES

    return True


def failure_cache_key(plugin: str, key: Optional[str]) -> str:
    """Return the cache key for the consecutive failure count of a plugin and call key."""
    digest = hashlib.sha256(f'{plugin}:{key or ""}'.encode()).hexdigest()[:32]
    return f'api_call_failures:{digest}'


def failure_details(plugin: str, result: 'ApiCallResult') -> str:
    """Return a description of a failed call, for the error log."""
    request = result.request

    lines = [
        f'Plugin: {plugin}',
        f'Key: {request.key or "-"}',
        f'Request: {request.method} {request.safe_url()}',
        f'Status: {result.status.value}',
        f'Status code: {result.status_code or "-"}',
        f'Attempts: {result.attempts}',
        f'Duration: {result.duration_ms} ms',
        f'Error: {result.error}',
    ]

    if result.exception is not None:
        lines.append('')
        lines.extend(
            traceback.format_exception(
                type(result.exception), result.exception, result.exception.__traceback__
            )
        )

    return '\n'.join(lines)


def log_failure(plugin: str, result: 'ApiCallResult', summary: str) -> None:
    """Add an entry to the error log for a failed call."""
    from InvenTree.exceptions import log_error

    log_error(
        'api_call',
        error_name='ApiCallFailed',
        error_info=summary,
        error_data=failure_details(plugin, result),
        plugin=plugin,
    )


def track_failures(plugin: str, result: 'ApiCallResult') -> None:
    """Add an error log entry for failed calls which need attention.

    - An unexpected exception (a bug in the plugin, or in a hook) is logged straight away
    - A failure is logged straight away if the call was made with log_error=True
    - Otherwise, failures are counted per plugin and call key; once
      API_CALL_ERROR_THRESHOLD calls in a row have failed, one entry is logged.
      The count restarts after a successful call.

    Never raises.
    """
    from plugin.base.integration.api.request import ApiCallStatus

    try:
        cache_key = failure_cache_key(plugin, result.request.key)
        target = result.request.key or result.request.safe_url()

        if result.ok:
            cache.delete(cache_key)
            return

        # Refused by the plugin's own rate limit: no request was sent, and the
        # limit is working as intended - so this is not a failure of the API
        if result.status == ApiCallStatus.THROTTLED:
            return

        if result.status == ApiCallStatus.EXCEPTION or result.request.log_error:
            log_failure(plugin, result, f"API call '{target}' failed: {result.error}")
            return

        if not counts_as_failure(result):
            return

        threshold = int(
            get_global_setting('API_CALL_ERROR_THRESHOLD', 5, create=False) or 0
        )

        if threshold <= 0:
            return

        try:
            count = cache.incr(cache_key)
            cache.touch(cache_key, FAILURE_COUNT_TIMEOUT)
        except ValueError:
            # No count yet
            cache.set(cache_key, 1, FAILURE_COUNT_TIMEOUT)
            count = 1

        if count == threshold:
            log_failure(
                plugin,
                result,
                f"API call '{target}' failed {count} times in a row: {result.error}",
            )
    except Exception:
        logger.warning('Failed to track API call failures', exc_info=True)


# endregion


def delete_old_records() -> int:
    """Delete records older than API_CALL_RETENTION_DAYS, in batches.

    Returns:
        The number of records deleted
    """
    from common.models import ApiCallRecord

    try:
        days = int(get_global_setting('API_CALL_RETENTION_DAYS', 10, create=False))
    except (TypeError, ValueError):
        days = 10

    if days <= 0:
        return 0

    threshold = now() - timedelta(days=days)
    deleted = 0

    while True:
        batch = list(
            ApiCallRecord.objects.filter(created__lt=threshold).values_list(
                'pk', flat=True
            )[:DELETE_BATCH_SIZE]
        )

        if not batch:
            break

        with transaction.atomic():
            count, _ = ApiCallRecord.objects.filter(pk__in=batch).delete()

        deleted += count

    if deleted:
        logger.info('Deleted %s old API call records', deleted)

    return deleted
