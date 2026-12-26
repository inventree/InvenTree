"""Authentication strategies for APICallMixin.

A plugin selects a strategy with the API_AUTH class attribute, by overriding
get_api_auth(), or per call with api_call(..., auth=...):

    from plugin.mixins import APICallMixin, SettingsMixin, api

    class MyPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
        API_AUTH = api.HeaderAuth('X-Api-Key', api.Setting('API_KEY'))

Values may be given as:
- a literal value
- api.Setting('KEY'): the value of a plugin setting, read at call time
- a callable, called with the plugin instance at call time

Each strategy marks the headers / query parameters it adds as secret,
so they are masked whenever the call is logged.
"""

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Optional

import requests
from requests.auth import _basic_auth_str

from plugin.base.integration.api.errors import (
    ApiAuthError,
    ApiCallError,
    ApiConfigError,
    ApiTimeoutError,
)
from plugin.base.integration.api.request import ApiRequest

if TYPE_CHECKING:  # pragma: no cover
    from plugin.base.integration.APICallMixin import APICallMixin


class Setting:
    """Reference to a plugin setting, resolved when a call is made."""

    def __init__(self, key: str):
        """Reference the plugin setting with the given key."""
        self.key = key

    def __repr__(self) -> str:
        """Representation of the setting reference."""
        return f'Setting({self.key!r})'


def resolve(plugin: 'APICallMixin', value: Any) -> Any:
    """Resolve a configured value (literal, Setting reference or callable) for a plugin."""
    if isinstance(value, Setting):
        return plugin.get_setting(value.key)

    if callable(value):
        return value(plugin)

    return value


class ApiAuth:
    """Base class for authentication strategies.

    Subclasses implement apply(), which adds credentials to the request,
    and mark everything they add as secret (request.mask_header / request.mask_param).
    """

    def apply(self, plugin: 'APICallMixin', request: ApiRequest) -> None:
        """Add credentials to a request, before it is sent."""
        raise NotImplementedError  # pragma: no cover

    def invalidate(self, plugin: 'APICallMixin') -> bool:
        """Discard cached credentials, after the API rejected them (401).

        Returns:
            True if the request should be sent again (with fresh credentials)
        """
        return False


class NoAuth(ApiAuth):
    """Send no credentials."""

    def apply(self, plugin, request):
        """Add nothing."""


class HeaderAuth(ApiAuth):
    """Send a secret in a header, e.g. `X-Api-Key: <value>`.

    Arguments:
        name: Header name
        value: Header value (literal, Setting or callable)
        prefix: Optional prefix, e.g. 'Bearer' sends `<name>: Bearer <value>`
    """

    def __init__(self, name: str, value: Any, prefix: str = ''):
        """Configure the header."""
        self.name = name
        self.value = value
        self.prefix = prefix

    def apply(self, plugin, request):
        """Add the header (if a value is configured)."""
        request.mask_header(self.name)

        value = resolve(plugin, self.value)

        if value in (None, ''):
            return

        request.headers[self.name] = (
            f'{self.prefix} {value}' if self.prefix else str(value)
        )


class TokenAuth(HeaderAuth):
    """Send a token in the Authorization header: `Authorization: <prefix> <token>`.

    Arguments:
        token: The token (literal, Setting or callable)
        prefix: Token type, default 'Bearer'
        header: Header name, default 'Authorization'
    """

    def __init__(self, token: Any, prefix: str = 'Bearer', header='Authorization'):
        """Configure the token."""
        super().__init__(header, token, prefix=prefix)


class QueryParamAuth(ApiAuth):
    """Send a secret as a query parameter, e.g. `?apiKey=<value>`.

    Arguments:
        name: Parameter name
        value: Parameter value (literal, Setting or callable)
    """

    def __init__(self, name: str, value: Any):
        """Configure the parameter."""
        self.name = name
        self.value = value

    def apply(self, plugin, request):
        """Add the parameter (if a value is configured)."""
        request.mask_param(self.name)

        value = resolve(plugin, self.value)

        if value in (None, ''):
            return

        request.params[self.name] = value


class BasicAuth(ApiAuth):
    """HTTP Basic authentication.

    Arguments:
        username: Username (literal, Setting or callable)
        password: Password (literal, Setting or callable)
    """

    def __init__(self, username: Any, password: Any):
        """Configure the credentials."""
        self.username = username
        self.password = password

    def apply(self, plugin, request):
        """Add the Authorization header (if a username is configured)."""
        request.mask_header('Authorization')

        username = resolve(plugin, self.username)
        password = resolve(plugin, self.password)

        if not username:
            return

        request.headers['Authorization'] = _basic_auth_str(
            str(username), str(password or '')
        )


class CallableAuth(ApiAuth):
    """Authentication by a function: fn(plugin, request) adds whatever it needs.

    Arguments:
        fn: Called with (plugin, request) for every call
        masked_headers: Names of headers added by fn, masked when the call is logged
        masked_params: Names of query parameters added by fn, masked when the call is logged
    """

    def __init__(
        self,
        fn: Callable[['APICallMixin', ApiRequest], None],
        masked_headers=(),
        masked_params=(),
    ):
        """Configure the function."""
        self.fn = fn
        self.masked_headers = masked_headers
        self.masked_params = masked_params

    def apply(self, plugin, request):
        """Call the function."""
        for name in self.masked_headers:
            request.mask_header(name)
        for name in self.masked_params:
            request.mask_param(name)

        self.fn(plugin, request)


class OAuth2ClientCredentials(ApiAuth):
    """OAuth2 client credentials grant: fetch an access token, then send it as a bearer token.

    The token is cached in memory (per plugin and client id) until shortly before
    it expires, and fetched again if the API rejects it with 401.
    Tokens are never written to the database, the cache or the call log.

    Arguments:
        token_url: URL of the token endpoint (literal, Setting or callable)
        client_id: Client ID (literal, Setting or callable)
        client_secret: Client secret (literal, Setting or callable)
        scope: Optional scope (literal, Setting or callable)
        client_auth: How the client credentials are sent to the token endpoint:
            'body' (form fields, default) or 'basic' (HTTP Basic header)
        extra: Extra form fields sent to the token endpoint
        timeout: Timeout for the token request (default: the plugin's API_TIMEOUT)
    """

    # Refresh tokens this many seconds before they expire
    EXPIRY_MARGIN = 30

    # Lifetime assumed for tokens without expires_in
    DEFAULT_LIFETIME = 300

    def __init__(
        self,
        token_url: Any,
        client_id: Any,
        client_secret: Any,
        scope: Any = None,
        client_auth: str = 'body',
        extra: Optional[dict] = None,
        timeout: Any = None,
    ):
        """Configure the grant."""
        if client_auth not in ('body', 'basic'):
            raise ValueError("client_auth must be 'body' or 'basic'")

        self.token_url = token_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.scope = scope
        self.client_auth = client_auth
        self.extra = extra or {}
        self.timeout = timeout

        self._lock = threading.Lock()
        self._tokens: dict[tuple, tuple[str, float]] = {}

    def _cache_key(self, plugin, token_url, client_id) -> tuple:
        return (getattr(plugin, 'slug', None), token_url, client_id)

    def apply(self, plugin, request):
        """Add the bearer token, fetching a new one if required."""
        request.mask_header('Authorization')
        request.headers['Authorization'] = f'Bearer {self.get_token(plugin, request)}'

    def invalidate(self, plugin) -> bool:
        """Discard the cached token for this plugin, so the next call fetches a new one."""
        slug = getattr(plugin, 'slug', None)

        with self._lock:
            stale = [key for key in self._tokens if key[0] == slug]

            for key in stale:
                del self._tokens[key]

        return bool(stale)

    def get_token(self, plugin, request: Optional[ApiRequest] = None) -> str:
        """Return a valid access token, fetching a new one if required."""
        token_url = resolve(plugin, self.token_url)
        client_id = resolve(plugin, self.client_id)
        client_secret = resolve(plugin, self.client_secret)

        if not token_url or not client_id or not client_secret:
            raise ApiConfigError(
                'OAuth2 token URL, client ID and client secret must be configured'
            )

        key = self._cache_key(plugin, token_url, client_id)

        with self._lock:
            cached = self._tokens.get(key)

            if cached and cached[1] > time.monotonic():
                return cached[0]

            token, lifetime = self.fetch_token(
                plugin, token_url, client_id, client_secret, request
            )

            expires = time.monotonic() + max(lifetime - self.EXPIRY_MARGIN, 0)
            self._tokens[key] = (token, expires)

            return token

    def fetch_token(
        self,
        plugin,
        token_url: str,
        client_id: str,
        client_secret: str,
        request: Optional[ApiRequest] = None,
    ) -> tuple[str, float]:
        """Request a new access token from the token endpoint.

        Returns:
            Tuple of (access token, lifetime in seconds)
        """
        data = {'grant_type': 'client_credentials', **self.extra}
        headers = {'Accept': 'application/json'}

        scope = resolve(plugin, self.scope)

        if scope:
            data['scope'] = scope

        if self.client_auth == 'basic':
            headers['Authorization'] = _basic_auth_str(
                str(client_id), str(client_secret)
            )
        else:
            data['client_id'] = client_id
            data['client_secret'] = client_secret

        timeout = self.timeout if self.timeout is not None else plugin.API_TIMEOUT
        allow_private = request.allow_private if request else plugin.api_allow_private

        try:
            with plugin.api_network_guard(token_url, allow_private=allow_private):
                response = requests.post(
                    token_url, data=data, headers=headers, timeout=timeout
                )
        except ApiCallError:
            raise
        except requests.Timeout as exc:
            raise ApiTimeoutError(f'OAuth2 token request timed out: {exc}') from exc
        except requests.RequestException as exc:
            raise plugin.api_connection_error(exc) from exc

        if response.status_code >= 400:
            raise ApiAuthError(
                f'OAuth2 token request failed with status {response.status_code}',
                response=response,
            )

        try:
            payload = response.json()
            token = payload['access_token']
        except (ValueError, KeyError, TypeError) as exc:
            raise ApiAuthError(
                'OAuth2 token response did not contain an access token',
                response=response,
            ) from exc

        try:
            lifetime = float(payload.get('expires_in', self.DEFAULT_LIFETIME))
        except (TypeError, ValueError):
            lifetime = self.DEFAULT_LIFETIME

        return str(token), lifetime


__all__ = [
    'ApiAuth',
    'BasicAuth',
    'CallableAuth',
    'HeaderAuth',
    'NoAuth',
    'OAuth2ClientCredentials',
    'QueryParamAuth',
    'Setting',
    'TokenAuth',
    'resolve',
]
