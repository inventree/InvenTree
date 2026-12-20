---
title: API Mixin
---

## APICallMixin

The `APICallMixin` class provides basic functionality for integration with an external API. It provides a simple wrapper around the [requests](https://requests.readthedocs.io/) library, which builds the request URL and authentication headers from the plugin settings.

The `APICallMixin` requires the [SettingsMixin](./settings.md) - the URL and token for the external API are stored as plugin settings. Add `APICallMixin` before (left of) `SettingsMixin` in the plugin class definition:

```python
from plugin import InvenTreePlugin
from plugin.mixins import APICallMixin, SettingsMixin

class MyApiPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
    ...
```

### Configuration

The following class attributes configure the mixin:

| Attribute | Required | Default | Description |
| --- | --- | --- | --- |
| `API_URL_SETTING` | Yes | `None` | Key of the plugin setting which holds the base URL of the external API (without the scheme, e.g. `api.example.com`) |
| `API_TOKEN_SETTING` | Yes | `None` | Key of the plugin setting which holds the API token |
| `API_METHOD` | No | `https` | URL scheme used to construct the base URL |
| `API_TOKEN` | No | `Bearer` | Name used for the token in the request headers (see below) |
| `API_TIMEOUT` | No | `10` | Default request timeout, in seconds (or a `(connect, read)` tuple). See [Request Timeout](#request-timeout). |

!!! warning "Required Settings"
    Both `API_URL_SETTING` and `API_TOKEN_SETTING` must be defined. If either is missing, the mixin is not considered "ready", and the plugin is silently excluded when InvenTree looks up plugins which implement the `api_call` mixin. Calling `api_call` directly still works.

#### Base URL

The `api_url` property returns the base URL for API calls, constructed as `{API_METHOD}://{value of API_URL_SETTING}`. Override this property if the URL needs to be constructed differently (e.g. a fixed URL which is not user configurable).

#### Request Headers

The `api_headers` property returns the default headers which are sent with each request:

| Header | Value |
| --- | --- |
| `Content-Type` | `application/json` |
| *`API_TOKEN`* | The token (from the `API_TOKEN_SETTING` setting) |
| `Authorization` | `{API_TOKEN} {token}` |

Note that the token is sent *twice* - once in a header named after the `API_TOKEN` attribute, and once in the `Authorization` header. The token headers are only added if the token setting has a value. Override `api_headers` to send different headers.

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

- With `simple_response=True` (the default), the response body is decoded as JSON without checking the HTTP status code. An error response which is not valid JSON raises an exception. Use `simple_response=False` to check the status code yourself.
- Values passed via `url_args` are not URL-encoded. Encode any values which may contain special characters (e.g. with `urllib.parse.quote`).
- An empty `json` value (e.g. `{}` or `[]`) is not sent in the request body.
- Passing `headers` replaces the default `api_headers` entirely - include the authentication headers yourself if they are required.
- Exceptions raised by `requests` (e.g. connection errors) are not caught.

#### Request Timeout

Each request made by `api_call` uses a timeout, so that a slow or unresponsive external API cannot block the calling process (e.g. a web server worker) indefinitely. If no response is received within the timeout, `requests` raises a `requests.exceptions.Timeout` exception.

- The default timeout is set by the `API_TIMEOUT` class attribute (10 seconds). Override it in the plugin class to change the timeout for all calls.
- Pass `timeout` to `api_call` to change the timeout for a single call, e.g. `self.api_call('users', timeout=30)`.
- Pass `timeout=None` to wait indefinitely - this is not recommended.

### Sample Plugin

The following example demonstrates how to use the `APICallMixin` class to make a simple API call:

::: plugin.samples.integration.api_caller.SampleApiCallerPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
