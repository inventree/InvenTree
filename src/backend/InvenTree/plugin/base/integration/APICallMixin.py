"""Mixin class for making calls to an external API."""

import contextlib
import json as json_pkg
import time
from collections.abc import Iterable
from typing import Any, Optional
from urllib.parse import quote, urlsplit

import requests
import requests.auth
import requests.utils
import structlog
from requests.structures import CaseInsensitiveDict

from plugin import PluginMixinEnum
from plugin.base.integration.api.auth import ApiAuth
from plugin.base.integration.api.errors import (
    ApiBlockedError,
    ApiCallError,
    ApiConfigError,
    ApiConnectionError,
    ApiDecodeError,
    ApiResponseError,
    ApiThrottledError,
    ApiTimeoutError,
    http_error_class,
)
from plugin.base.integration.api.request import ApiCallResult, ApiCallStatus, ApiRequest

logger = structlog.get_logger('inventree')

# Sentinel: use the plugin's default authentication (get_api_auth)
DEFAULT_AUTH: Any = object()

# Characters which are not escaped in url_args values
# Commas are kept so that lists ('a,b,c') are sent exactly as before;
# '%' is kept so that values which were already escaped are not escaped twice.
URL_ARG_SAFE = ",/:@!$'()*;%"

# requests exceptions which indicate a problem with the request itself, not the network
CONFIG_EXCEPTIONS = (
    requests.exceptions.InvalidURL,
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidSchema,
)


class APICallMixin:
    """Mixin that enables easier API calls for a plugin.

    The core of this mixin is `api_call()`. It builds the request from the plugin
    configuration (or from the arguments passed), adds authentication, sends it,
    checks the response, and records the outcome.

    Configuration (all optional - a plugin can also provide everything dynamically):
    - `API_URL_SETTING`: Key of the setting which holds the API host (or base URL)
    - `API_METHOD`: URL scheme prepended to the API_URL_SETTING value - defaults to `https`
    - `API_TOKEN_SETTING`: Key of the setting which holds a token (legacy token authentication)
    - `API_TOKEN`: Token type for legacy token authentication - defaults to `Bearer`
    - `API_AUTH`: Authentication strategy (see `plugin.mixins.api`), e.g. `api.HeaderAuth('X-Api-Key', api.Setting('API_KEY'))`
    - `API_TIMEOUT`: Request timeout in seconds - defaults to 10
    - `API_ALLOW_PRIVATE_NETWORK`: Allow calls to private / local network addresses - defaults to False
    - `API_LOG_CALLS`: Record calls in the database - defaults to True (subject to the API_CALL_LOGGING setting)
    - `API_RATE_LIMITS`: Limits on the number of calls, e.g. `['120/minute', '1000/day']` - defaults to no limit

    Hooks (override in the plugin to change behaviour):
    - `api_url` / `get_api_url()`: Base URL for calls
    - `api_headers` / `get_api_headers()`: Default headers
    - `get_api_auth(request)`: Authentication strategy for a call
    - `get_api_rate_limits()`: Rate limits for calls (e.g. read from a setting)
    - `prepare_api_request(request)`: Change anything about a request before it is sent
    - `check_api_response(response, request)`: Detect errors reported inside a successful response
    - `record_api_call(result)`: Record the outcome of a call

    Example:
    ```
    from plugin import InvenTreePlugin
    from plugin.mixins import APICallMixin, SettingsMixin, api


    class SampleApiCallerPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
        '''
        A small api call sample
        '''
        NAME = "Sample API Caller"

        SETTINGS = {
            'API_KEY': {
                'name': 'API Key',
                'protected': True,
            },
            'API_URL': {
                'name': 'External URL',
                'description': 'Where is your API located?',
                'default': 'api.example.com',
            },
        }
        API_URL_SETTING = 'API_URL'
        API_AUTH = api.HeaderAuth('X-Api-Key', api.Setting('API_KEY'))

        def get_external_url(self):
            '''
            returns data from the sample endpoint
            '''
            return self.api_call('api/users/2', key='users')
    ```
    """

    API_METHOD = 'https'
    API_URL_SETTING = None
    API_TOKEN_SETTING = None

    API_TOKEN = 'Bearer'

    # Authentication strategy (see plugin.base.integration.api.auth)
    API_AUTH: Optional[ApiAuth] = None

    # Default timeout for API calls (in seconds) - see `requests.request`
    # Can be overridden per plugin, or per call (pass timeout=...)
    API_TIMEOUT: float | tuple[float, float] = 10

    # Allow calls to private, loopback and link-local addresses (e.g. an API on the local network)
    API_ALLOW_PRIVATE_NETWORK: bool = False

    # Record calls made by this plugin in the database (subject to the API_CALL_LOGGING setting)
    API_LOG_CALLS: bool = True

    # Limits on the number of calls made by this plugin, e.g. ['120/minute', '1000/day']
    # Enforced across all processes. See plugin.base.integration.api.ratelimit
    API_RATE_LIMITS: list[str] = []

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'API calls'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.API_CALL, 'has_api_call', __class__)

    @property
    def has_api_call(self) -> bool:
        """Is the mixin ready to call external APIs?

        No configuration is required up front: a plugin may provide the URL and
        credentials dynamically. Missing configuration is reported when a call is made.
        """
        return True

    # region Configuration hooks

    def get_api_url(self) -> Optional[str]:
        """Return the base URL for API calls, or None if no base URL is configured.

        By default: `{API_METHOD}://{value of the API_URL_SETTING setting}`.
        """
        if not self.API_URL_SETTING:
            return None

        value = self.get_setting(self.API_URL_SETTING)

        if not value:
            return None

        return f'{self.API_METHOD}://{value}'

    @property
    def api_url(self) -> Optional[str]:
        """Base URL for API calls.

        Override this property (or get_api_url) if the URL needs to be constructed differently.
        """
        return self.get_api_url()

    def get_api_headers(self) -> dict:
        """Return the default headers for API calls.

        - `Content-Type: application/json`
        - If the `API_TOKEN_SETTING` setting has a value, the token is sent twice (legacy behaviour):
          as a header named `API_TOKEN` (e.g. `Bearer: <token>`), and as
          `Authorization: <API_TOKEN> <token>`
        """
        headers = {'Content-Type': 'application/json'}

        if getattr(self, 'API_TOKEN_SETTING', None):
            token = self.get_setting(self.API_TOKEN_SETTING)

            if token:
                headers[self.API_TOKEN] = token
                headers['Authorization'] = f'{self.API_TOKEN} {token}'

        return headers

    @property
    def api_headers(self) -> dict:
        """Returns the default headers for requests with api_call.

        Override this property (or get_api_headers) to change the default headers.
        """
        return self.get_api_headers()

    @property
    def api_allow_private(self) -> bool:
        """May this plugin call private / local network addresses?"""
        return bool(getattr(self, 'API_ALLOW_PRIVATE_NETWORK', False))

    def get_api_auth(self, request: ApiRequest) -> Any:
        """Return the authentication strategy for a call.

        Override to select credentials dynamically. May return:
        - an ApiAuth instance (see plugin.mixins.api)
        - a requests auth object (e.g. requests.auth.HTTPBasicAuth)
        - None, for no (additional) authentication

        Default: the API_AUTH class attribute.
        """
        return getattr(self, 'API_AUTH', None)

    def prepare_api_request(self, request: ApiRequest) -> ApiRequest:
        """Change a request before it is sent (after authentication was added).

        Override to change the URL, headers, params or body of every call.
        Mark any secrets you add with request.mask_header() / request.mask_param().

        Returns:
            The request to send
        """
        return request

    def check_api_response(
        self, response: requests.Response, request: ApiRequest
    ) -> Optional[str]:
        """Check a successful (non 4xx / 5xx) response for errors reported by the API.

        Override for APIs which report errors inside a 2xx response.

        Returns:
            An error message if the response reports an error, otherwise None
        """
        return None

    def record_api_call(self, result: ApiCallResult) -> None:
        """Record the outcome of an API call.

        Called once for every call made with api_call(), whatever its outcome.
        Secrets in result.request must be read via safe_url() / safe_headers().

        By default, the call is:
        - written to the server log (failures as warnings)
        - stored as an ApiCallRecord (unless disabled by API_LOG_CALLS, log=False or the API_CALL_LOGGING setting)
        - counted towards the error log threshold (API_CALL_ERROR_THRESHOLD)
        """
        import common.api_calls

        self._log_api_call(result)

        slug = self.api_call_source()

        if result.request.log and getattr(self, 'API_LOG_CALLS', True):
            common.api_calls.record_call(slug, result)

        common.api_calls.track_failures(slug, result)

    def get_api_rate_limits(self) -> list[str]:
        """Return the rate limits for calls made by this plugin.

        Each limit is a string such as '120/minute', '1000/day' or '10/5min'.
        Every call must be allowed by all of the limits. Defaults to API_RATE_LIMITS.

        Override to provide the limits dynamically, e.g. from a plugin setting.
        Limits are shared by all calls made by the plugin.

        The maximum rate set by the API_CALL_RATE_LIMIT global setting is applied
        as well: a plugin can set a lower rate, but not a higher one.
        """
        return list(getattr(self, 'API_RATE_LIMITS', None) or [])

    def api_call_source(self) -> str:
        """Return the name under which API calls are recorded.

        This is the plugin slug. A helper class which uses this mixin but is not
        itself a plugin (e.g. an API client owned by a plugin) can set `self.plugin`,
        so that its calls are recorded against the owning plugin. Otherwise the class name is used.
        """
        if slug := getattr(self, 'slug', None):
            return str(slug)

        if slug := getattr(getattr(self, 'plugin', None), 'slug', None):
            return str(slug)

        return self.__class__.__name__

    def _log_api_call(self, result: ApiCallResult) -> None:
        """Write the outcome of an API call to the server log."""
        log_data = {
            'plugin': self.api_call_source(),
            'key': result.request.key,
            'method': result.request.method,
            'url': result.request.safe_url(),
            'status': result.status.value,
            'status_code': result.status_code,
            'duration_ms': result.duration_ms,
        }

        if result.ok:
            logger.debug('API call succeeded', **log_data)
        else:
            logger.warning('API call failed', error=result.error, **log_data)

    # endregion

    def api_build_url_args(self, arguments: dict) -> str:
        """Returns a query string for the provided dict.

        Iterable values (other than strings) are joined with commas.
        Keys and values are URL-encoded, except for commas and characters
        which are valid in a query (so already-encoded values are not encoded twice).
        """
        groups = []
        for key, val in arguments.items():
            if isinstance(val, Iterable) and not isinstance(val, str):
                val = ','.join([str(a) for a in val])
            groups.append(
                f'{quote(str(key), safe=URL_ARG_SAFE)}={quote(str(val), safe=URL_ARG_SAFE)}'
            )
        return f'?{"&".join(groups)}'

    def build_api_request(
        self,
        endpoint: str,
        method: str = 'GET',
        url_args: Optional[dict] = None,
        data=None,
        json=None,
        headers: Optional[dict] = None,
        endpoint_is_url: bool = False,
        extra_headers: Optional[dict] = None,
        key: Optional[str] = None,
        context: Any = None,
        allow_private: Optional[bool] = None,
        log: bool = True,
        log_error: bool = False,
        **kwargs,
    ) -> ApiRequest:
        """Build a request from the plugin configuration and the provided arguments.

        Arguments are as for api_call(). Authentication is not added here.

        Raises:
            ValueError: If both `data` and `json` are provided
        """
        if data and json:
            raise ValueError('You can either pass `data` or `json` to this function.')

        if url_args:
            endpoint += self.api_build_url_args(url_args)

        # A content type provided by the caller is sent as-is
        default_content_type = headers is None and not any(
            name.lower() == 'content-type' for name in extra_headers or {}
        )

        # Header names are case insensitive: an extra header (or one added later,
        # e.g. by authentication) replaces a default header of the same name
        request_headers = CaseInsensitiveDict(
            self.api_headers if headers is None else (headers or {})
        )

        if extra_headers:
            request_headers.update(extra_headers)

        if endpoint_is_url:
            url = endpoint
        else:
            base_url = self.api_url

            if endpoint.startswith('/'):
                endpoint = endpoint[1:]

            # No base URL: reported as a configuration error when the request is sent
            url = f'{base_url}/{endpoint}' if base_url else ''

        kwargs.pop('url', None)

        # Never wait forever for an external API: a slow (or unresponsive) server
        # would otherwise block the calling thread (e.g. a web worker) indefinitely
        timeout = kwargs.pop('timeout', self.API_TIMEOUT)

        body = None

        if json:
            body = json_pkg.dumps(json)

        elif data:
            body = data

        # Form data (a dict, or a list of key / value pairs) is form-encoded by requests
        form_data = bool(data) and not json and isinstance(data, (dict, list, tuple))

        if 'files' in kwargs or (form_data and default_content_type):
            # Do not send the default JSON content type with a non-JSON body:
            # let requests set the form (or multipart, with its boundary) content type
            if str(request_headers.get('Content-Type', '')).startswith(
                'application/json'
            ):
                del request_headers['Content-Type']

        request = ApiRequest(
            method=str(method).upper(),
            url=url,
            headers=request_headers,
            data=body,
            timeout=timeout,
            kwargs=kwargs,
            key=key,
            context=context,
            allow_private=(
                self.api_allow_private if allow_private is None else allow_private
            ),
            log=log,
            log_error=log_error,
        )

        # Legacy token headers (added by api_headers)
        if getattr(self, 'API_TOKEN_SETTING', None):
            request.mask_header(self.API_TOKEN)

        return request

    def api_call(
        self,
        endpoint: str,
        method: str = 'GET',
        url_args: Optional[dict] = None,
        data=None,
        json=None,
        headers: Optional[dict] = None,
        simple_response: bool = True,
        endpoint_is_url: bool = False,
        *,
        extra_headers: Optional[dict] = None,
        auth: Any = DEFAULT_AUTH,
        key: Optional[str] = None,
        context: Any = None,
        raise_for_status: bool = False,
        allow_private: Optional[bool] = None,
        log: bool = True,
        log_error: bool = False,
        **kwargs,
    ) -> Any:
        """Do an API call.

        Simplest call example:
        ```python
        self.api_call('hello')
        ```
        Will call the `{api_url}/hello` with a GET request and - if set - the credentials for this plugin.

        Args:
            endpoint (str): Path to the endpoint, relative to `api_url` (or the full URL, if `endpoint_is_url` is set)
            method (str, optional): HTTP method that should be used. Defaults to 'GET'.
            url_args (dict, optional): Arguments that should be appended to the url as a query string. Defaults to None.
            data (Any, optional): Data that should be transmitted in the body. Defaults to None.
            json (Any, optional): Data that should be transmitted in the body - must be JSON serializable. An empty value (e.g. `{}`) is not sent. Defaults to None.
            headers (dict, optional): Headers that should be used for the request. Replaces (rather than extends) self.api_headers. Defaults to self.api_headers.
            simple_response (bool, optional): Return the decoded JSON response body. The HTTP status code is not checked (unless raise_for_status is set). Defaults to True.
            endpoint_is_url (bool, optional): The provided endpoint is the full url - do not use self.api_url as base. Defaults to False.
            extra_headers (dict, optional): Headers added to (rather than replacing) the default headers.
            auth (optional): Authentication for this call - an ApiAuth strategy, a requests auth object, or None for no authentication. Defaults to get_api_auth().
            key (str, optional): Label for this call (e.g. 'pricing'), used when the call is recorded.
            context (Any, optional): Object this call relates to (e.g. a SupplierPart), made available to the hooks as `request.context`. Not recorded.
            raise_for_status (bool, optional): Raise an ApiHttpError for 4xx / 5xx responses, and ApiResponseError if check_api_response() reports an error. Defaults to False.
            allow_private (bool, optional): Allow calls to private / local network addresses. Defaults to API_ALLOW_PRIVATE_NETWORK.
            log (bool, optional): Record this call in the database. Defaults to True.
            log_error (bool, optional): Add an entry to the error log straight away if this call fails (rather than after repeated failures). Defaults to False.
            **kwargs (Any): Any other keyword arguments are passed through to `requests.request`. If `timeout` is not provided, `API_TIMEOUT` is used (pass `timeout=None` to wait indefinitely).

        Returns:
            The decoded JSON response (if `simple_response` is True), otherwise the `requests.Response` object

        Raises:
            ValueError: If both `data` and `json` are provided
            ApiConfigError: If no URL is available (no base URL configured, and endpoint is not a full URL)
            ApiTimeoutError: If the API did not respond in time (subclass of requests.Timeout)
            ApiConnectionError: If no connection could be made (subclass of requests.ConnectionError)
            ApiBlockedError: If the destination is a private / reserved address, and private addresses are not allowed
            ApiDecodeError: If simple_response is set, and the response is not valid JSON (subclass of requests.JSONDecodeError)
            ApiHttpError: If raise_for_status is set, and the API returned a 4xx / 5xx status
            ApiResponseError: If raise_for_status is set, and check_api_response() reported an error
        """
        request = self.build_api_request(
            endpoint,
            method=method,
            url_args=url_args,
            data=data,
            json=json,
            headers=headers,
            endpoint_is_url=endpoint_is_url,
            extra_headers=extra_headers,
            key=key,
            context=context,
            allow_private=allow_private,
            log=log,
            log_error=log_error,
            **kwargs,
        )

        return self.send_api_request(
            request,
            auth=auth,
            simple_response=simple_response,
            raise_for_status=raise_for_status,
        )

    def send_api_request(
        self,
        request: ApiRequest,
        auth: Any = DEFAULT_AUTH,
        simple_response: bool = False,
        raise_for_status: bool = False,
    ) -> Any:
        """Authenticate, send and check a request, and record the outcome.

        Use this to send a request built by build_api_request() (or constructed directly).
        Arguments and return value are as for api_call().
        """
        started = time.monotonic()
        result = ApiCallResult(
            request=request, status=ApiCallStatus.SUCCESS, attempts=0
        )

        try:
            strategy = self.get_api_auth(request) if auth is DEFAULT_AUTH else auth
            self._apply_api_auth(strategy, request)

            request = self.prepare_api_request(request) or request
            result.request = request

            if not request.url:
                raise ApiConfigError(
                    'No URL for API call: the API URL is not configured for this plugin'
                )

            response = self._send_api_request(request, result)

            # Expired or revoked credentials: refresh once, and try again
            if (
                getattr(response, 'status_code', None) == 401
                and isinstance(strategy, ApiAuth)
                and strategy.invalidate(self)
            ):
                self._apply_api_auth(strategy, request)
                response = self._send_api_request(request, result)

            result.response = response

            return self._handle_api_response(
                request, response, result, simple_response, raise_for_status
            )
        except BaseException as exc:
            result.exception = exc

            if result.status == ApiCallStatus.SUCCESS:
                result.status = self._api_status_for_exception(exc)

            message = str(exc) or exc.__class__.__name__
            result.error = f'{result.error}; {message}' if result.error else message

            raise
        finally:
            result.duration_ms = int((time.monotonic() - started) * 1000)

            try:
                self.record_api_call(result)
            except Exception:  # pragma: no cover
                # Recording must never break the call
                logger.exception('Failed to record API call')

    # region Internals

    def _apply_api_auth(self, strategy: Any, request: ApiRequest) -> None:
        """Add authentication to a request."""
        if strategy is None:
            return

        if isinstance(strategy, ApiAuth):
            strategy.apply(self, request)
        elif isinstance(strategy, requests.auth.AuthBase) or (
            isinstance(strategy, tuple) and len(strategy) == 2
        ):
            # Applied by requests itself
            request.auth = strategy
            request.mask_header('Authorization')
        else:
            raise TypeError(
                f'Unsupported authentication for API call: {type(strategy).__name__}'
            )

    def _send_api_request(
        self, request: ApiRequest, result: ApiCallResult
    ) -> requests.Response:
        """Send a request (one attempt), translating network errors."""
        # Every request sent uses up the rate limit - including a retry
        self._check_api_rate_limit()

        result.attempts += 1

        kwargs = dict(request.kwargs)

        try:
            with self.api_network_guard(
                request.url,
                allow_private=request.allow_private,
                proxies=kwargs.get('proxies'),
            ):
                return requests.request(
                    request.method,
                    url=request.url,
                    headers=request.headers,
                    params=request.params or None,
                    data=request.data,
                    timeout=request.timeout,
                    auth=request.auth,
                    **kwargs,
                )
        except ApiCallError:
            raise
        except requests.Timeout as exc:
            raise ApiTimeoutError(
                str(exc), request=exc.request, response=exc.response
            ) from exc
        except requests.ConnectionError as exc:
            raise self.api_connection_error(exc) from exc

    def _handle_api_response(
        self,
        request: ApiRequest,
        response: requests.Response,
        result: ApiCallResult,
        simple_response: bool,
        raise_for_status: bool,
    ) -> Any:
        """Check a response, and return the result for api_call()."""
        status_code = getattr(response, 'status_code', None)

        if status_code == 429:
            self._pause_api_calls(response)

        if isinstance(status_code, int) and status_code >= 400:
            reason = getattr(response, 'reason', '') or ''
            result.status = ApiCallStatus.HTTP_ERROR
            result.error = f'HTTP {status_code} {reason}'.strip()

            if raise_for_status:
                raise http_error_class(status_code)(
                    result.error, request=response.request, response=response
                )
        else:
            message = self.check_api_response(response, request)

            if message:
                result.status = ApiCallStatus.API_ERROR
                result.error = str(message)

                if raise_for_status:
                    raise ApiResponseError(str(message), response=response)

        if not simple_response:
            return response

        try:
            return response.json()
        except requests.JSONDecodeError as exc:
            raise ApiDecodeError(
                f'Response is not valid JSON: {exc.msg}',
                exc.doc,
                exc.pos,
                request=getattr(response, 'request', None),
                response=response,
            ) from exc

    @staticmethod
    def _api_status_for_exception(exc: BaseException) -> ApiCallStatus:
        """Return the call status for an exception raised while making a call."""
        if isinstance(exc, (ApiConfigError, *CONFIG_EXCEPTIONS)):
            return ApiCallStatus.CONFIG_ERROR
        if isinstance(exc, ApiBlockedError):
            return ApiCallStatus.BLOCKED
        if isinstance(exc, ApiThrottledError):
            return ApiCallStatus.THROTTLED
        if isinstance(exc, ApiTimeoutError):
            return ApiCallStatus.TIMEOUT
        if isinstance(exc, ApiConnectionError):
            return ApiCallStatus.CONNECTION_ERROR
        if isinstance(exc, ApiDecodeError):
            return ApiCallStatus.DECODE_ERROR
        if isinstance(exc, ApiResponseError):
            return ApiCallStatus.API_ERROR
        if isinstance(exc, requests.HTTPError):
            return ApiCallStatus.HTTP_ERROR
        return ApiCallStatus.EXCEPTION

    def _api_rate_limit_plugin(self):
        """Return the plugin whose rate limits apply (self, or the owning plugin of a helper class)."""
        for candidate in (self, getattr(self, 'plugin', None)):
            if callable(getattr(candidate, 'plugin_config', None)):
                return candidate

        return None

    def _api_rate_limits(self) -> list:
        """Return the rate limits which apply to this plugin.

        These are the plugin's own limits, plus the maximum rate set by the
        API_CALL_RATE_LIMIT global setting. Every call must be allowed by all of them,
        so a plugin can set a lower rate than the global maximum, but not a higher one.

        Raises:
            ApiConfigError: If a rate limit is not valid
        """
        from common.settings import get_global_setting
        from plugin.base.integration.api import ratelimit

        try:
            limits = ratelimit.parse_rates(self.get_api_rate_limits())
        except ValueError as exc:
            raise ApiConfigError(str(exc)) from exc

        try:
            limits += ratelimit.parse_rates(
                # No backup value, so that the setting's default applies until it is saved
                get_global_setting('API_CALL_RATE_LIMIT', create=False)
            )
        except ValueError as exc:
            raise ApiConfigError(f'API_CALL_RATE_LIMIT setting: {exc}') from exc

        # The same rate declared twice is a single limit (with a single stored state)
        return list({limit.rate: limit for limit in limits}.values())

    def _check_api_rate_limit(self) -> None:
        """Use up one call from the rate limits, before a request is sent.

        Raises:
            ApiThrottledError: If a rate limit has been reached
            ApiConfigError: If a rate limit is not valid
        """
        limits = self._api_rate_limits()

        if not limits:
            return

        plugin = self._api_rate_limit_plugin()

        if plugin is None:
            logger.warning(
                "Rate limits for '%s' not applied: not a plugin, and no owning plugin set",
                self.api_call_source(),
            )
            return

        from plugin.base.integration.api import ratelimit

        ratelimit.acquire(plugin, limits)

    def _pause_api_calls(self, response) -> None:
        """Honor a Retry-After header on a 429 response, for a plugin with rate limits.

        Further calls are refused (ApiThrottledError) until the time has passed.
        Never raises: the response is still returned (or raised) as usual.
        """
        from plugin.base.integration.api import ratelimit

        try:
            headers = getattr(response, 'headers', None) or {}
            seconds = ratelimit.parse_retry_after(headers.get('Retry-After'))
            plugin = self._api_rate_limit_plugin()

            if seconds and plugin is not None and self._api_rate_limits():
                ratelimit.block(plugin, seconds)
        except Exception:
            logger.exception('Failed to record Retry-After for API calls')

    @contextlib.contextmanager
    def api_network_guard(
        self, url: str, allow_private: bool = False, proxies: Optional[dict] = None
    ):
        """Refuse connections to private / reserved network addresses (SSRF protection).

        Without a proxy, every DNS resolution made while connecting (including for
        redirects) is checked, so a hostname cannot be validated with one address
        and then connected to via another.

        With a proxy, the proxy resolves the destination: the hostname is checked
        here before the request is sent (best effort - redirects followed by the
        proxy are not checked).

        Raises:
            ApiBlockedError: If the destination is a private or reserved address
        """
        if allow_private:
            yield
            return

        from InvenTree.helpers_model import hostname_is_unsafe, ssrf_safe_context

        all_proxies = {**requests.utils.get_environ_proxies(url), **(proxies or {})}
        proxy = requests.utils.select_proxy(url, all_proxies)

        if proxy:
            hostname = urlsplit(url).hostname

            if hostname and hostname_is_unsafe(hostname):
                raise ApiBlockedError(
                    f'Host {hostname!r} resolves to a private or reserved address'
                )

            yield
            return

        with ssrf_safe_context():
            yield

    @staticmethod
    def api_connection_error(exc: requests.RequestException) -> ApiConnectionError:
        """Translate a requests connection error into ApiBlockedError or ApiConnectionError."""
        from InvenTree.helpers_model import SSRFBlockedError

        seen = set()
        pending = [exc]

        while pending:
            current = pending.pop()

            if current is None or id(current) in seen:
                continue

            seen.add(id(current))

            if isinstance(current, SSRFBlockedError):
                return ApiBlockedError(
                    str(current),
                    request=getattr(exc, 'request', None),
                    response=getattr(exc, 'response', None),
                )

            pending.extend([
                getattr(current, '__cause__', None),
                getattr(current, '__context__', None),
                getattr(current, 'reason', None),
            ])
            pending.extend(
                arg
                for arg in getattr(current, 'args', ())
                if isinstance(arg, BaseException)
            )

        return ApiConnectionError(
            str(exc),
            request=getattr(exc, 'request', None),
            response=getattr(exc, 'response', None),
        )

    # endregion
