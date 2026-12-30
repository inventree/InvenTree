"""Configuration for Sentry.io error reporting."""

from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404
from django.template.exceptions import TemplateSyntaxError

import rest_framework.exceptions
import sentry_sdk
import structlog
from djmoney.contrib.exchange.exceptions import MissingRate
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.logging import ignore_logger

import InvenTree.version

logger = structlog.get_logger('inventree')


def default_sentry_dsn():
    """Return the default Sentry.io DSN for InvenTree."""
    return 'https://3928ccdba1d34895abde28031fd00100@o378676.ingest.sentry.io/6494600'


def sentry_ignore_errors():  # pragma: no cover
    """Return a list of error types to ignore.

    These error types will *not* be reported to sentry.io.
    """
    from InvenTree.exceptions import ResourceLockedError

    return [
        Http404,
        ResourceLockedError,
        MissingRate,
        TemplateSyntaxError,
        ValidationError,
        rest_framework.exceptions.AuthenticationFailed,
        rest_framework.exceptions.NotAuthenticated,
        rest_framework.exceptions.NotFound,
        rest_framework.exceptions.PermissionDenied,
        rest_framework.exceptions.MethodNotAllowed,
        rest_framework.exceptions.NotAcceptable,
        rest_framework.exceptions.ParseError,
        rest_framework.exceptions.UnsupportedMediaType,
        rest_framework.exceptions.ValidationError,
    ]


def sentry_ignore_loggers():
    """Return a list of logger names (fnmatch patterns) to ignore.

    Log records from these loggers will *not* be reported to sentry.io
    (neither as events nor as breadcrumbs).

    The OpenTelemetry exporters log at ERROR level whenever the configured
    OTLP collector is slow or unreachable (e.g. "Failed to export spans batch
    due to timeout, max retries or shutdown."). These are deployment /
    network issues with the telemetry backend, not InvenTree errors.
    """
    return [
        # OTLP exporters (http + grpc; traces, metrics, logs)
        'opentelemetry.exporter.*',
        # Batch span / log processors ("Exception while exporting ...")
        'opentelemetry.sdk._shared_internal',
        # Periodic metric reader
        'opentelemetry.sdk.metrics._internal.export',
    ]


def is_ignored_error(exc) -> bool:
    """Return True if the provided object is an instance of an ignored error type."""
    return isinstance(exc, tuple(sentry_ignore_errors()))


def sentry_before_send(event, hint):
    """Filter events before they are sent to sentry.io.

    The 'ignore_errors' option only applies to events which carry exception info.
    Ignored error types can also reach sentry.io via other paths, for example:

    - Logged via the logging integration (e.g. log_error() calls logger.error(exc)),
      where structlog passes the exception object as the 'event' key of the record
    - Captured without the original exception object attached to the hint

    Returns None (drop the event) if it relates to an ignored error type.
    """
    # Exception info attached directly to the event
    exc_info = hint.get('exc_info')

    if exc_info and is_ignored_error(exc_info[1]):
        return None

    # Log record from the logging integration
    record = hint.get('log_record')

    if record is not None:
        msg = getattr(record, 'msg', None)

        # structlog passes the event dict as the log message
        if isinstance(msg, dict) and is_ignored_error(msg.get('event')):
            return None

        if is_ignored_error(msg):
            return None

        if any(is_ignored_error(arg) for arg in getattr(record, 'args', None) or ()):
            return None

    # Fallback: match against the exception types recorded in the event payload
    ignored_names = {
        f'{err.__module__}.{err.__qualname__}' for err in sentry_ignore_errors()
    }

    for value in (event.get('exception') or {}).get('values') or []:
        name = f'{value.get("module")}.{value.get("type")}'

        if name in ignored_names:
            return None

    return event


def init_sentry(dsn, sample_rate, tags, send_pii=False):  # pragma: no cover
    """Initialize sentry.io error reporting."""
    logger.info('Initializing sentry.io integration')

    for name in sentry_ignore_loggers():
        ignore_logger(name)

    sentry_sdk.init(
        dsn=dsn,
        integrations=[DjangoIntegration()],
        traces_sample_rate=sample_rate,
        send_default_pii=send_pii,
        ignore_errors=sentry_ignore_errors(),
        before_send=sentry_before_send,
        release=InvenTree.version.INVENTREE_SW_VERSION,
        environment='development'
        if InvenTree.version.isInvenTreeDevelopmentVersion()
        else 'production',
    )

    for key, val in tags.items():
        sentry_sdk.set_tag(f'inventree_{key}', val)

    sentry_sdk.set_tag('api', InvenTree.version.inventreeApiVersion())
    sentry_sdk.set_tag('platform', InvenTree.version.inventreePlatform())
    sentry_sdk.set_tag('git_branch', InvenTree.version.inventreeBranch())
    sentry_sdk.set_tag('git_commit', InvenTree.version.inventreeCommitHash())
    sentry_sdk.set_tag('git_date', InvenTree.version.inventreeCommitDate())


def report_exception(exc, scope: Optional[dict] = None):  # pragma: no cover
    """Report an exception to sentry.io."""
    assert settings.TESTING == False, (
        'report_exception should not be called in testing mode'
    )

    # Skip if sentry not enabled, or not configured
    if not settings.SENTRY_ENABLED or not settings.SENTRY_DSN:
        return

    # Skip if this error type is in the ignore list
    if any(isinstance(exc, e) for e in sentry_ignore_errors()):
        return

    # Error may also be passed in from the logging context
    if hasattr(exc, 'event'):
        event = getattr(exc, 'event', None)

        if any(isinstance(event, e) for e in sentry_ignore_errors()):
            return

    try:
        sentry_sdk.capture_exception(exc, scope=scope)
    except Exception:
        logger.warning('Failed to report exception to sentry.io')
