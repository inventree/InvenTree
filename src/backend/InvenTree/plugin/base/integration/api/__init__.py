"""Helpers for APICallMixin: authentication strategies, request / result types and errors.

Available to plugins as `plugin.mixins.api`, e.g.:

    from plugin.mixins import APICallMixin, api

    API_AUTH = api.QueryParamAuth('apiKey', api.Setting('API_KEY'))
"""

from plugin.base.integration.api.auth import (
    ApiAuth,
    BasicAuth,
    CallableAuth,
    HeaderAuth,
    NoAuth,
    OAuth2ClientCredentials,
    QueryParamAuth,
    Setting,
    TokenAuth,
)
from plugin.base.integration.api.errors import (
    ApiAuthError,
    ApiBlockedError,
    ApiCallError,
    ApiConfigError,
    ApiConnectionError,
    ApiDecodeError,
    ApiHttpError,
    ApiNotFoundError,
    ApiRateLimitedError,
    ApiResponseError,
    ApiServerError,
    ApiThrottledError,
    ApiTimeoutError,
)
from plugin.base.integration.api.request import (
    ApiCallResult,
    ApiCallStatus,
    ApiRequest,
    mask_headers,
    mask_url,
)

__all__ = [
    'ApiAuth',
    'ApiAuthError',
    'ApiBlockedError',
    'ApiCallError',
    'ApiCallResult',
    'ApiCallStatus',
    'ApiConfigError',
    'ApiConnectionError',
    'ApiDecodeError',
    'ApiHttpError',
    'ApiNotFoundError',
    'ApiRateLimitedError',
    'ApiRequest',
    'ApiResponseError',
    'ApiServerError',
    'ApiThrottledError',
    'ApiTimeoutError',
    'BasicAuth',
    'CallableAuth',
    'HeaderAuth',
    'NoAuth',
    'OAuth2ClientCredentials',
    'QueryParamAuth',
    'Setting',
    'TokenAuth',
    'mask_headers',
    'mask_url',
]
