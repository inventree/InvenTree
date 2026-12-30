"""Custom exception handling for the DRF API."""

# -*- coding: utf-8 -*-

import sys
import traceback
from typing import Optional

from django.conf import settings
from django.core.exceptions import AppRegistryNotReady
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext_lazy as _

import structlog
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, ParseError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

logger = structlog.get_logger('inventree')


class ResourceLockedError(APIException):
    """The requested object is locked by another operation, and cannot be modified right now.

    Returned (as HTTP 409) when a database row could not be locked within a reasonable
    time, e.g. because a background task is updating the same object.
    The request has not been applied, and can safely be retried.
    """

    status_code = status.HTTP_409_CONFLICT
    default_detail = _(
        'INVE-E21: This item is currently being updated by another process - please try again'
    )
    default_code = 'resource_locked'


def field_validation_error(
    exc: DjangoValidationError, field: str
) -> DjangoValidationError:
    """Return a ValidationError which reports all messages of the provided error against a single field.

    A validator (e.g. a validation plugin) may raise a ValidationError with a single message,
    a list of messages, or a dict of field errors. Reading 'exc.message' only works for
    the first form (and does not substitute message parameters), so use this function
    to re-raise such an error against a particular model field.

    Arguments:
        exc: The ValidationError which was raised
        field: The name of the field to report the error(s) against

    Returns:
        A ValidationError of the form {field: [messages]}
    """
    return DjangoValidationError({field: exc.messages})


def log_error(
    path: Optional[str] = None,
    error_name: Optional[str] = None,
    error_info: Optional[str] = None,
    error_data: Optional[str] = None,
    scope: Optional[str] = None,
    plugin: Optional[str] = None,
    user_id: Optional[int] = None,
):
    """Log an error to the database.

    - Uses python exception handling to extract error details

    Arguments:
        path: The 'path' (most likely a URL) associated with this error (optional)
        error_name: The name of the error (optional, overrides 'kind')
        error_info: The error information (optional, overrides 'info')
        error_data: The error data (optional, overrides 'data')
        scope: The scope of the error (optional)
        plugin: The plugin name associated with this error (optional)
        user_id: The user ID associated with this error (optional)
    """
    import InvenTree.ready

    if any([
        InvenTree.ready.isImportingData(),
        InvenTree.ready.isRunningMigrations(),
        InvenTree.ready.isRunningBackup(),
    ]):
        logger.exception('Exception occurred during import, migration, or backup')
        return

    if not path:
        path = ''

    kind, info, data = sys.exc_info()

    # Check if the error is on the ignore list
    if kind in settings.IGNORED_ERRORS:
        return

    kind = error_name or getattr(kind, '__name__', 'Unknown Error')

    if error_info:
        info = error_info

    if error_data:
        data = error_data
    else:
        try:
            formatted_exception = traceback.format_exception(kind, info, data)
            data = '\n'.join(formatted_exception)
        except AttributeError:
            data = 'No traceback information available'

    if user_id:
        data = f'User ID: {user_id}\n{data}'

    # Log error to stderr
    logger.error(info)

    if plugin:
        # If a plugin is specified, prepend it to the path
        path = f'plugin.{plugin}.{path}'

    if scope:
        # If a scope is specified, prepend it to the path
        path = f'{scope}:{path}'

    try:
        # Escape NUL bytes, which cannot be stored in a PostgreSQL text field
        path, kind, info, data = (
            str(value or '').replace('\x00', '\\x00')
            for value in (path, kind, info, data)
        )

        # Ensure the error information does not exceed field size limits
        path = path[:200]
        kind = kind[:128]

        from error_report.models import Error

        Error.objects.create(kind=kind, info=info, data=data, path=path)
    except Exception:
        # Not much we can do if logging the error throws a db exception
        logger.exception('Failed to log exception to database')


def exception_handler(exc, context):
    """Custom exception handler for DRF framework.

    Ref: https://www.django-rest-framework.org/api-guide/exceptions/#custom-exception-handling
    Catches any errors not natively handled by DRF, and re-throws as an error DRF can handle.

    If sentry error reporting is enabled, we will also provide the original exception to sentry.io
    """
    import rest_framework.views as drfviews

    import InvenTree.sentry

    response = None

    # The Django app registry can be transiently un-ready while the plugin
    # registry is reloading apps (see plugin.registry.PluginsRegistry._reload_apps).
    # Any request handled by another thread/worker during that window can trip
    # this - it is not a real server error, so ask the client to retry shortly
    # rather than surfacing a 500.
    if isinstance(exc, AppRegistryNotReady):
        response = Response(
            {
                'error': 'AppRegistryNotReady',
                'detail': _(
                    'Server is temporarily reloading, please retry the request'
                ),
            },
            status=503,
        )
        response['Retry-After'] = '1'
        return response

    # Catch any django validation error, and re-throw a DRF validation error
    elif isinstance(exc, DjangoValidationError):
        exc = DRFValidationError(detail=serializers.as_serializer_error(exc))

    # Malformed request data (e.g. invalid JSON) is a client error, not a server error.
    # The message is kept under the 'detail' key, so the response format is unchanged
    elif isinstance(exc, ParseError):
        exc = DRFValidationError(detail={'detail': exc.detail})

    else:
        # Pass any other (unhandled) exception to sentry.io handler
        try:
            InvenTree.sentry.report_exception(exc)
        except Exception:
            # If sentry.io fails, we don't want to crash the server!
            pass

    # Default to the built-in DRF exception handler
    response = drfviews.exception_handler(exc, context)

    if response is None:
        # DRF handler did not provide a default response for this exception

        if settings.TESTING:
            # If in TESTING mode, re-throw the exception for traceback
            raise exc
        elif settings.DEBUG:
            # If in DEBUG mode, provide error information in the response
            error_detail = str(exc)
        else:
            error_detail = _('Error details can be found in the admin panel')

        request = context.get('request')
        path = request.path if request else ''

        response_data = {
            'error': type(exc).__name__,
            'error_class': str(type(exc)),
            'detail': error_detail,
            'path': path,
            'status_code': 500,
        }

        response = Response(response_data, status=500)
        log_error(path)

    if response is not None:
        # Convert errors returned under the label '__all__' to 'non_field_errors'
        data = response.data

        if data and '__all__' in data:
            data['non_field_errors'] = data['__all__']
            del data['__all__']

    return response
