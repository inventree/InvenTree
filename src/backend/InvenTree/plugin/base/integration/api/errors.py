"""Exceptions raised by APICallMixin.api_call().

Every exception subclasses the matching `requests` exception, so existing plugin code
which catches e.g. `requests.Timeout` or `requests.RequestException` keeps working.
"""

from typing import Optional

import requests


class ApiCallError(requests.RequestException):
    """Base class for all errors raised by APICallMixin.api_call()."""


class ApiConfigError(ApiCallError):
    """The call could not be made, as the plugin is not (fully) configured.

    For example: no base URL is available, and the endpoint is not a full URL.
    """


class ApiTimeoutError(ApiCallError, requests.Timeout):
    """The external API did not respond in time."""


class ApiConnectionError(ApiCallError, requests.ConnectionError):
    """No connection could be made to the external API."""


class ApiBlockedError(ApiConnectionError):
    """The call was refused, as the destination is a private or reserved network address.

    Plugins which talk to an API on the local network must opt in:
    set API_ALLOW_PRIVATE_NETWORK = True on the plugin, or pass allow_private=True.
    """


class ApiThrottledError(ApiCallError):
    """The call was not sent, as the plugin's rate limit has been reached.

    Raised whether or not raise_for_status is set: no request was made, so there is
    no response to return. Also raised while the external API has asked for calls
    to stop (a 429 response with a Retry-After header).
    """

    def __init__(self, *args, retry_after: Optional[float] = None, **kwargs):
        """Store the number of seconds to wait before the call can be made."""
        super().__init__(*args, **kwargs)
        self.retry_after = retry_after


class ApiHttpError(ApiCallError, requests.HTTPError):
    """The external API returned an error status code (4xx / 5xx).

    Only raised if api_call() is called with raise_for_status=True.
    """

    @property
    def status_code(self) -> Optional[int]:
        """Return the HTTP status code of the response."""
        return getattr(self.response, 'status_code', None)


class ApiAuthError(ApiHttpError):
    """The external API refused the credentials (401 / 403), or no token could be obtained."""


class ApiNotFoundError(ApiHttpError):
    """The external API returned 404."""


class ApiRateLimitedError(ApiHttpError):
    """The external API returned 429 (too many requests)."""

    @property
    def retry_after(self) -> Optional[float]:
        """Return the number of seconds to wait before retrying (if provided by the server)."""
        value = getattr(self.response, 'headers', {}).get('Retry-After')

        try:
            return float(value)
        except (TypeError, ValueError):
            return None


class ApiServerError(ApiHttpError):
    """The external API returned a server error (5xx)."""


class ApiResponseError(ApiCallError):
    """The response was rejected by the plugin's check_api_response() hook.

    Used for APIs which report errors inside a successful (2xx) response.
    Only raised if api_call() is called with raise_for_status=True.
    """


class ApiDecodeError(ApiCallError, requests.JSONDecodeError):
    """The response body could not be decoded as JSON."""


def http_error_class(status_code: int) -> type[ApiHttpError]:
    """Return the exception class which matches an HTTP error status code."""
    if status_code in (401, 403):
        return ApiAuthError
    if status_code == 404:
        return ApiNotFoundError
    if status_code == 429:
        return ApiRateLimitedError
    if status_code >= 500:
        return ApiServerError
    return ApiHttpError
