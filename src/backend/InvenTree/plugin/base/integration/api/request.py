"""Request and result types used by APICallMixin."""

import enum
from collections.abc import MutableMapping
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests
import requests.auth
from requests.structures import CaseInsensitiveDict

# Replacement value for masked secrets
MASK = '********'

# Headers which are always masked when a request or response is logged
ALWAYS_MASKED_HEADERS = frozenset({
    'authorization',
    'proxy-authorization',
    'cookie',
    'set-cookie',
})

# Query parameters which are always masked when a URL is logged
ALWAYS_MASKED_PARAMS = frozenset({
    'access_token',
    'api_key',
    'apikey',
    'client_secret',
    'key',
    'id_token',
    'password',
    'refresh_token',
    'secret',
    'token',
})


class ApiCallStatus(str, enum.Enum):
    """Outcome of an API call."""

    SUCCESS = 'success'
    HTTP_ERROR = 'http_error'
    API_ERROR = 'api_error'
    DECODE_ERROR = 'decode_error'
    TIMEOUT = 'timeout'
    CONNECTION_ERROR = 'connection_error'
    BLOCKED = 'blocked'
    THROTTLED = 'throttled'
    CONFIG_ERROR = 'config_error'
    EXCEPTION = 'exception'


@dataclass
class ApiRequest:
    """An outgoing API call, before it is sent.

    Built by APICallMixin.build_api_request(), then passed through the plugin's
    get_api_auth() and prepare_api_request() hooks before it is sent.
    A plugin may change any attribute in those hooks.

    Attributes:
        method: HTTP method (upper case)
        url: Full URL, including any query string built from url_args
        headers: Request headers (case insensitive names)
        params: Extra query parameters (encoded by requests, merged with any query string in url)
        data: Request body (already serialized for JSON requests)
        timeout: Timeout passed to requests (None = wait forever)
        auth: A requests auth object (e.g. requests.auth.HTTPBasicAuth), applied by requests
        kwargs: Any other keyword arguments passed through to requests.request()
        key: Optional label for this call (e.g. 'pricing'), used when recording the call
        context: Optional object this call relates to (e.g. a SupplierPart), for use by the hooks (not recorded)
        allow_private: Allow calls to private / reserved network addresses
        masked_headers: Header names (lower case) whose values are masked when the call is logged
        masked_params: Query parameter names (lower case) whose values are masked when the call is logged
        log: Record this call in the database (subject to the API_CALL_LOGGING setting)
        log_error: Add an entry to the error log straight away if this call fails
    """

    method: str
    url: str
    headers: MutableMapping = field(default_factory=CaseInsensitiveDict)
    params: dict = field(default_factory=dict)
    data: Any = None
    timeout: Any = None
    auth: Optional[requests.auth.AuthBase] = None
    kwargs: dict = field(default_factory=dict)
    key: Optional[str] = None
    context: Any = None
    allow_private: bool = False
    masked_headers: set = field(default_factory=set)
    masked_params: set = field(default_factory=set)
    log: bool = True
    log_error: bool = False

    def mask_header(self, name: str) -> None:
        """Mask the value of a header when this request is logged."""
        self.masked_headers.add(name.lower())

    def mask_param(self, name: str) -> None:
        """Mask the value of a query parameter when this request is logged."""
        self.masked_params.add(name.lower())

    def safe_headers(self) -> dict:
        """Return the request headers, with secret values masked."""
        return mask_headers(self.headers, self.masked_headers)

    def safe_url(self) -> str:
        """Return the full URL (including params), with secret query values masked."""
        url = self.url

        if self.params:
            separator = '&' if urlsplit(url).query else '?'
            url = f'{url}{separator}{urlencode(self.params, doseq=True)}'

        return mask_url(url, self.masked_params)


@dataclass
class ApiCallResult:
    """The outcome of an API call, as passed to APICallMixin.record_api_call().

    Attributes:
        request: The request which was (or would have been) sent
        status: Outcome of the call
        response: The response (None if no response was received)
        error: Error message (empty on success)
        exception: The exception raised by the call (if any)
        duration_ms: Time taken for the call, in milliseconds
        attempts: Number of requests sent (e.g. 2 if a token was refreshed after a 401)
    """

    request: ApiRequest
    status: ApiCallStatus
    response: Optional[requests.Response] = None
    error: str = ''
    exception: Optional[BaseException] = None
    duration_ms: int = 0
    attempts: int = 1

    @property
    def ok(self) -> bool:
        """Return True if the call succeeded."""
        return self.status == ApiCallStatus.SUCCESS

    @property
    def status_code(self) -> Optional[int]:
        """Return the HTTP status code of the response (if any)."""
        return getattr(self.response, 'status_code', None)


def mask_headers(headers, masked=()) -> dict:
    """Return headers as a dict, with sensitive values masked.

    Arguments:
        headers: Mapping of header names to values
        masked: Extra header names to mask (case insensitive)
    """
    masked_lower = ALWAYS_MASKED_HEADERS | {str(h).lower() for h in masked}

    return {
        key: (MASK if str(key).lower() in masked_lower else value)
        for key, value in (headers or {}).items()
    }


def mask_url(url: str, masked=()) -> str:
    """Return a URL with sensitive query parameter values masked.

    Arguments:
        url: The URL
        masked: Extra parameter names to mask (case insensitive)
    """
    parts = urlsplit(url)

    if parts.password:
        # Credentials embedded in the URL (https://user:password@host/)
        host = parts.netloc.rsplit('@', 1)[-1]
        parts = parts._replace(netloc=f'{parts.username}:{MASK}@{host}')

    if not parts.query:
        return urlunsplit(parts)

    masked_lower = ALWAYS_MASKED_PARAMS | {str(p).lower() for p in masked}

    query = [
        (key, MASK if key.lower() in masked_lower else value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    ]

    return urlunsplit(parts._replace(query=urlencode(query, safe=',*')))
