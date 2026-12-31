---
title: API Mixin
---

## APICallMixin

The `APICallMixin` class provides a central helper for calling external APIs from a plugin. It wraps the [requests](https://requests.readthedocs.io/) library, and for every call:

- builds the request URL and headers from the plugin configuration (or from the arguments provided)
- adds authentication, using one of the [authentication strategies](#authentication) (or the plugin's own)
- refuses connections to private network addresses, unless the plugin [opts in](#local-network-apis)
- checks the response, and raises a [specific exception](#errors) for each kind of failure
- [records](#call-recording) the outcome of the call

```python
from plugin import InvenTreePlugin
from plugin.mixins import APICallMixin, SettingsMixin, api

class MyApiPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
    SETTINGS = {
        'API_URL': {'name': 'API URL', 'default': 'api.example.com'},
        'API_KEY': {'name': 'API Key', 'protected': True},
    }

    API_URL_SETTING = 'API_URL'
    API_AUTH = api.HeaderAuth('X-Api-Key', api.Setting('API_KEY'))

    def get_item(self, item_id):
        return self.api_call(f'items/{item_id}', key='items', raise_for_status=True)
```

The [SettingsMixin](./settings.md) is only required if the plugin reads its configuration from plugin settings. Add `APICallMixin` before (left of) `SettingsMixin` in the plugin class definition.

### Configuration

All configuration is optional: a plugin can also provide the URL and credentials dynamically, by overriding the [hooks](#hooks). Missing configuration is reported when a call is made (as an `ApiConfigError`).

| Attribute | Default | Description |
| --- | --- | --- |
| `API_URL_SETTING` | `None` | Key of the plugin setting which holds the API host (without the scheme, e.g. `api.example.com`) |
| `API_METHOD` | `https` | URL scheme used to construct the base URL from `API_URL_SETTING` |
| `API_AUTH` | `None` | [Authentication strategy](#authentication) used for every call |
| `API_TOKEN_SETTING` | `None` | Key of the plugin setting which holds a token, for [legacy token authentication](#legacy-token-authentication) |
| `API_TOKEN` | `Bearer` | Token type, for legacy token authentication |
| `API_TIMEOUT` | `10` | Default request timeout, in seconds (or a `(connect, read)` tuple). See [Request Timeout](#request-timeout). |
| `API_ALLOW_PRIVATE_NETWORK` | `False` | Allow calls to private network addresses. See [Local Network APIs](#local-network-apis). |
| `API_LOG_CALLS` | `True` | Store calls in the database. See [Call Recording](#call-recording). |
| `API_RATE_LIMITS` | `[]` | Limits on the number of calls, e.g. `['120/minute', '1000/day']`. See [Rate Limits](#rate-limits). |

#### Base URL

The `api_url` property returns the base URL for API calls. By default, it is constructed as `{API_METHOD}://{value of API_URL_SETTING}`, or `None` if no URL is configured. Override `api_url` (or `get_api_url()`) to construct the URL differently, e.g. a fixed URL:

```python
@property
def api_url(self):
    return 'https://api.frankfurter.app'
```

#### Request Headers

The `api_headers` property (or `get_api_headers()`) returns the default headers sent with each request. By default this is `Content-Type: application/json`, plus the [legacy token headers](#legacy-token-authentication) if configured.

### Making API Calls

Use the `api_call` method to make a request to the external API:

```python
# GET {api_url}/users/2 - returns the decoded JSON response
data = self.api_call('users/2')

# POST JSON data, and return the full response object
response = self.api_call(
    'users',
    method='POST',
    json={'name': 'Alice'},
    simple_response=False,
    timeout=10,
)

# Label the call, pass a model instance to the hooks, and raise an exception for error responses
data = self.api_call(
    'pricing',
    url_args={'sku': supplier_part.SKU},
    key='pricing',
    context=supplier_part,
    raise_for_status=True,
)
```

::: plugin.base.integration.APICallMixin.APICallMixin.api_call
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Note the following behaviour of `api_call`:

- With `simple_response=True` (the default), the response body is decoded as JSON. The HTTP status code is not checked unless `raise_for_status=True` is passed. A response which is not valid JSON raises an `ApiDecodeError`.
- Values passed via `url_args` are URL-encoded. Commas are not encoded (lists are sent as `a,b,c`), and `%` is not encoded, so values which are already encoded are not encoded twice.
- An empty `json` value (e.g. `{}` or `[]`) is not sent in the request body.
- Passing `headers` replaces the default `api_headers` entirely. Use `extra_headers` to add headers to the defaults instead. Authentication from `API_AUTH` is added in either case. Header names are case insensitive: a header in `extra_headers` (or one added by authentication) replaces a default header of the same name, e.g. `content-type` replaces `Content-Type`.
- When uploading files (`files=...`), or sending form data (`data=` as a dict, or a list of key / value pairs), the default JSON content type is not sent, so that `requests` can set the multipart or form content type. A content type provided via `headers` or `extra_headers` is always sent as-is. Other `data` values (e.g. a string) are sent with the default content type.

#### Request Timeout

Each request made by `api_call` uses a timeout, so that a slow or unresponsive external API cannot block the calling process (e.g. a web server worker) indefinitely. If no response is received within the timeout, an `ApiTimeoutError` (a subclass of `requests.exceptions.Timeout`) is raised.

- The default timeout is set by the `API_TIMEOUT` class attribute (10 seconds). Override it in the plugin class to change the timeout for all calls.
- Pass `timeout` to `api_call` to change the timeout for a single call, e.g. `self.api_call('users', timeout=30)`.
- Pass `timeout=None` to wait indefinitely - this is not recommended.

### Authentication

Select an authentication strategy with the `API_AUTH` class attribute. The strategies are available from `plugin.mixins.api`:

| Strategy | Sends |
| --- | --- |
| `api.TokenAuth(token, prefix='Bearer', header='Authorization')` | `Authorization: Bearer <token>` |
| `api.HeaderAuth(name, value, prefix='')` | `<name>: <value>`, e.g. `X-Api-Key: <key>` |
| `api.QueryParamAuth(name, value)` | `?<name>=<value>`, e.g. `?apiKey=<key>` |
| `api.BasicAuth(username, password)` | HTTP Basic authentication |
| `api.OAuth2ClientCredentials(token_url, client_id, client_secret, scope=None, client_auth='body')` | Fetches an access token (OAuth2 client credentials grant), and sends it as a bearer token |
| `api.CallableAuth(fn, masked_headers=(), masked_params=())` | Whatever `fn(plugin, request)` adds to the request |
| `api.NoAuth()` | Nothing |

Each value can be provided as:

- a literal value, e.g. `api.TokenAuth('abc123')`
- a reference to a plugin setting, read when the call is made, e.g. `api.TokenAuth(api.Setting('API_KEY'))`
- a callable, called with the plugin when the call is made, e.g. `api.TokenAuth(lambda plugin: plugin.get_token())`

Headers and query parameters added by a strategy are masked whenever the call is logged.

```python
class MyApiPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
    API_AUTH = api.OAuth2ClientCredentials(
        token_url='https://api.example.com/oauth2/token',
        client_id=api.Setting('CLIENT_ID'),
        client_secret=api.Setting('CLIENT_SECRET'),
    )
```

OAuth2 access tokens are cached in memory until shortly before they expire. If the API rejects a token (HTTP 401), a new token is fetched and the call is sent once more. Use `client_auth='basic'` if the token endpoint expects the client credentials in an HTTP Basic header, rather than in the request body.

To change the authentication for a single call, pass `auth` to `api_call`: an authentication strategy, a `requests` auth object (e.g. `requests.auth.HTTPBasicAuth`), or `None` for no authentication.

To select credentials dynamically, override `get_api_auth`:

```python
def get_api_auth(self, request):
    if request.key == 'orders':
        return api.TokenAuth(api.Setting('ORDERS_TOKEN'))
    return api.TokenAuth(api.Setting('API_TOKEN'))
```

#### Legacy Token Authentication

If `API_TOKEN_SETTING` is set and the setting has a value, the token is added to the default headers (`api_headers`), and sent *twice*: once in a header named after the `API_TOKEN` attribute, and once in the `Authorization` header as `{API_TOKEN} {token}`. This is kept for existing plugins; new plugins should use `API_AUTH` instead.

### Hooks

Override the following methods to change how calls are made:

| Method | Description |
| --- | --- |
| `get_api_url()` | Return the base URL (or `None`) |
| `get_api_headers()` | Return the default headers |
| `get_api_auth(request)` | Return the authentication strategy for a call |
| `get_api_rate_limits()` | Return the [rate limits](#rate-limits) for calls (defaults to `API_RATE_LIMITS`) |
| `prepare_api_request(request)` | Change anything about a request (URL, headers, params, body) after authentication was added, before it is sent. Mark secrets you add with `request.mask_header(name)` / `request.mask_param(name)`. |
| `check_api_response(response, request)` | Check a successful response for errors reported by the API. Return an error message, or `None`. |
| `record_api_call(result)` | Record the outcome of a call (see [Call Recording](#call-recording)) |

The request passed to the hooks is an `api.ApiRequest`, with the attributes `method`, `url`, `headers`, `params`, `data`, `timeout`, `auth`, `kwargs`, `key`, `context` and `allow_private`. The `context` attribute holds whatever was passed to `api_call` as `context` (e.g. the `SupplierPart` being priced), so that the hooks can use it. It is not recorded.

Some APIs report errors in a successful (HTTP 200) response. Use `check_api_response` to detect these, so that they are recorded as errors (and raised, with `raise_for_status=True`):

```python
def check_api_response(self, response, request):
    errors = response.json().get('Errors')
    if errors:
        return '; '.join(error['Message'] for error in errors)
```

### Errors

All exceptions raised by `api_call` are available from `plugin.mixins.api`. They subclass the matching `requests` exceptions, so existing code which catches e.g. `requests.exceptions.Timeout` or `requests.exceptions.RequestException` keeps working.

| Exception | Raised when | Subclass of |
| --- | --- | --- |
| `ApiCallError` | Base class of all errors below (each also subclasses `ApiCallError`) | `requests.RequestException` |
| `ApiConfigError` | No URL is available, or authentication is not configured | `ApiCallError` |
| `ApiTimeoutError` | No response within the timeout (including a request for an OAuth2 token) | `requests.Timeout` |
| `ApiConnectionError` | No connection could be made | `requests.ConnectionError` |
| `ApiBlockedError` | The destination is a private network address, and the plugin has not [opted in](#local-network-apis) | `ApiConnectionError` |
| `ApiDecodeError` | `simple_response=True`, and the response is not valid JSON | `requests.JSONDecodeError` |
| `ApiHttpError` | `raise_for_status=True`, and the response has a 4xx / 5xx status | `requests.HTTPError` |
| `ApiAuthError` | `raise_for_status=True`, and the response has a 401 / 403 status. Also raised whenever an OAuth2 token could not be obtained, whether or not `raise_for_status` is set. | `ApiHttpError` |
| `ApiNotFoundError` | 404 response | `ApiHttpError` |
| `ApiRateLimitedError` | 429 response (see the `retry_after` property) | `ApiHttpError` |
| `ApiThrottledError` | The plugin's [rate limit](#rate-limits) has been reached, so no request was sent (see the `retry_after` attribute). Raised whether or not `raise_for_status` is set. | `ApiCallError` |
| `ApiServerError` | 5xx response | `ApiHttpError` |
| `ApiResponseError` | `raise_for_status=True`, and `check_api_response` reported an error | `ApiCallError` |

Without `raise_for_status`, error responses are returned as before (and recorded as failed calls).

### Rate Limits

Many APIs limit how many calls a client can make (e.g. 1000 calls a day), and may block a client which makes too many. A plugin can declare its limits, so that calls over a limit are refused before they are sent:

```python
API_RATE_LIMITS = ['120/minute', '1000/day']
```

Each limit has the form `<calls>/<period>`, where the period is `second`, `minute`, `hour` or `day` (or `s`, `sec`, `m`, `min`, `h`, `d`), optionally with a multiplier (e.g. `10/5min`). A call must be allowed by every limit. A limit allows a burst of up to the full number of calls, after which calls are allowed at a steady rate (e.g. one call every 30 seconds, for `120/hour`).

A call over a limit raises an `ApiThrottledError`, without sending a request. Its `retry_after` attribute is the number of seconds until the call would be allowed:

```python
from plugin.mixins import api

try:
    data = self.api_call('pricing', key='pricing')
except (api.ApiThrottledError, api.ApiRateLimitedError) as exc:
    # Rate limited - either by the plugin's own limit, or by the API (429 response)
    logger.info('Rate limited: retry after %s seconds', exc.retry_after)
```

If a plugin has rate limits (its own, or the [maximum rate](#maximum-rate)), and the API responds with `429 Too Many Requests` and a `Retry-After` header, all calls from the plugin are also refused until that time has passed (for at most one hour).

#### Maximum Rate

An administrator can set a maximum rate for all plugins, with the *API Call Rate Limit* [global setting](../../settings/global.md#api-call-settings) (e.g. `120/minute`, or `120/minute, 1000/day`). The maximum applies to each plugin separately: every plugin may make calls up to this rate. It also applies to plugins which do not declare any rate limits of their own. The default maximum is `120/minute, 1000/day`. Clear the setting to remove the maximum.

A call must be allowed by both the maximum rate and the plugin's own limits. So a plugin can set a *lower* rate than the maximum, but not a higher one: a higher limit declared by the plugin has no effect.

#### Dynamic Limits

To provide the limits dynamically (e.g. from a plugin setting, so that an administrator can match them to their API subscription), override `get_api_rate_limits`:

```python
def get_api_rate_limits(self):
    return [f"{self.get_setting('CALLS_PER_DAY')}/day"]
```

An invalid limit raises an `ApiConfigError` when a call is made.

#### How Limits Are Stored

Limits are shared by every call the plugin makes, from every server process (including the background worker). A helper class with its `plugin` attribute set (see [Call Recording](#call-recording)) shares the limits of its plugin. A helper class without a plugin is not limited.

The state of each limit is stored in the [metadata](../../api/metadata.md) of the plugin's configuration, under the `inventree_api_rate_limit` key. Deleting this key resets the limits.

!!! info "Database Transactions"
    Checking the limits briefly locks the plugin's configuration in the database. If `api_call` is called inside a database transaction, the lock is held until the transaction ends, and other calls from the same plugin wait for it. Make calls to rate limited APIs outside of long-running transactions.

Calls refused by a rate limit are recorded with the `throttled` status. They are not counted as failures for the [error log](#error-log).

### Local Network APIs

To protect against [server-side request forgery](../../project/threat_model.md), calls to private, loopback, link-local and other reserved network addresses are refused with an `ApiBlockedError`. Every DNS lookup made while connecting is checked, including lookups for redirects, so a hostname cannot pass the check and then connect to a different address.

A plugin which needs to call an API on the local network must opt in, either for all calls:

```python
API_ALLOW_PRIVATE_NETWORK = True
```

or for a single call, with `self.api_call(..., allow_private=True)`.

If requests are sent through an HTTP proxy (e.g. with the `HTTPS_PROXY` environment variable), the proxy resolves the destination: the destination hostname is checked before the request is sent, but redirects followed by the proxy are not.

### Call Recording

Every call made with `api_call` is passed to `record_api_call`, whatever its outcome, as an `api.ApiCallResult` with the attributes:

| Attribute | Description |
| --- | --- |
| `request` | The request which was sent. Use `request.safe_url()` and `request.safe_headers()`, which mask secrets. |
| `status` | Outcome of the call: `success`, `http_error`, `api_error`, `decode_error`, `timeout`, `connection_error`, `blocked`, `throttled`, `config_error` or `exception` |
| `response` | The response (if any) |
| `error` | Error message (empty on success) |
| `exception` | The exception raised (if any) |
| `duration_ms` | Time taken, in milliseconds |
| `attempts` | Number of requests sent (e.g. 2, if an OAuth2 token was refreshed) |

By default, `record_api_call`:

- writes the call to the server log (failed calls as warnings, successful calls as debug messages)
- stores the call in the database, so it can be [reviewed by administrators](#viewing-stored-calls)
- adds an entry to the [error log](../../settings/logs.md) if the call keeps failing (see [Error Log](#error-log))

Override `record_api_call` to record calls differently (call `super().record_api_call(result)` to keep the default behaviour).

Calls are recorded against the plugin's slug. A helper class (e.g. an API client) can use `APICallMixin` without being a plugin itself: set its `plugin` attribute to the plugin which owns it, so that its calls are recorded (and shown) against that plugin. Otherwise, calls are recorded under the name of the class.

#### Stored Calls

Each call is stored with its URL, headers, status code, outcome, duration, and the user whose request triggered the call (if any). Secrets are masked before a call is stored:

- headers and query parameters added by the [authentication strategy](#authentication), or marked with `request.mask_header()` / `request.mask_param()`
- the `Authorization`, `Proxy-Authorization`, `Cookie` and `Set-Cookie` headers
- query parameters, and fields of JSON or form encoded content, with common secret names (e.g. `apikey`, `token`, `password`, `client_secret`)
- passwords included in the URL

Whether the request and response content is stored is set by the *Record API Call Content* setting:

| Option | Content stored |
| --- | --- |
| All calls | For every call |
| Failed calls only | Only for calls which failed (default) |
| Never | Never |

Stored content is truncated to the *API Call Content Size*. Where content was not stored, a note is stored instead (e.g. `[content not recorded: content is only logged for failed calls]`), so that it can be told apart from an empty response. File uploads and streamed responses (`stream=True`) are never stored.

Recording is configured by the [API call settings](../../settings/global.md#api-call-settings). Recording can also be switched off for a plugin (`API_LOG_CALLS = False`), or for a single call (`self.api_call(..., log=False)`) - e.g. for calls which transfer sensitive data.

Stored calls are deleted by a daily background task once they are older than the *API Call Retention* period (10 days by default; `0` keeps calls indefinitely).

#### Viewing Stored Calls

Stored calls may contain sensitive data, so they can only be viewed by staff users who also have the `admin` role:

- in the [Admin Center](../../settings/admin.md#admin-center), under *Logs* > *API Calls*, for all plugins - along with the API call settings
- in the *API Calls* section of a plugin's detail view, for that plugin only - with a summary of the calls made in the last 24 hours

Select a call to view its full details, including the (masked) headers and content.

Stored calls are also available from the `/api/admin/api-calls/` API endpoint (with the same permission requirements). They can be filtered by `plugin`, `key`, `method`, `status`, `status_code`, `failed`, `user`, `created_after` and `created_before`. The `/api/admin/api-calls/summary/` endpoint returns the number of calls (and failed calls) in total and in the last 24 hours, and the time of the last call, last successful call and last failed call. It accepts the same filters, e.g. `?plugin=<slug>`.

!!! info "Database Transactions"
    A call made inside a database transaction which is later rolled back is not stored, as the record is rolled back with the transaction. It is still written to the server log.

#### Error Log

An entry is added to the error log once a number of calls in a row have failed (the *API Call Error Threshold* setting, 5 by default), for the same plugin and call `key`. A successful call restarts the count. Only failures which indicate a problem with the external API, or with the plugin configuration, are counted: timeouts, connection errors, blocked calls, configuration errors, invalid responses, errors reported by `check_api_response`, and HTTP 5xx, 401, 403, 407 and 429 responses. Other HTTP errors (e.g. 404 for an item which does not exist) are not counted. Calls refused by the plugin's own [rate limit](#rate-limits) are not counted either.

An entry is added straight away:

- for a call made with `log_error=True`, if it fails
- if an unexpected exception (e.g. a bug in a plugin hook) is raised while making the call

### Sample Plugin

The following example demonstrates how to use the `APICallMixin` class to make a simple API call:

::: plugin.samples.integration.api_caller.SampleApiCallerPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
