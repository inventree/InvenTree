"""Mixin class for making calls to an external API."""

import json as json_pkg
from collections.abc import Iterable
from typing import Any, Optional

import requests
import structlog

from plugin import MixinNotImplementedError, PluginMixinEnum

logger = structlog.get_logger('inventree')


class APICallMixin:
    """Mixin that enables easier API calls for a plugin.

    Steps to set up:
    1. Add this mixin before (left of) SettingsMixin and PluginBase
    2. Add two settings for the required url and token/password (use `SettingsMixin`)
    3. Save the references to keys of the settings in `API_URL_SETTING` and `API_TOKEN_SETTING`
    4. (Optional) Set `API_TOKEN` to the name required for the token by the external API - Defaults to `Bearer`
    5. (Optional) Set `API_METHOD` to the URL scheme - Defaults to `https`
    5a. (Optional) Set `API_TIMEOUT` to the request timeout in seconds - Defaults to 10
    6. (Optional) Override the `api_url` property method if the setting needs to be extended
    7. (Optional) Override `api_headers` to add extra headers (by default the token and Content-Type are contained)
    8. Access the API in your plugin code via `api_call`

    Example:
    ```
    from plugin import InvenTreePlugin
    from plugin.mixins import APICallMixin, SettingsMixin


    class SampleApiCallerPlugin(APICallMixin, SettingsMixin, InvenTreePlugin):
        '''
        A small api call sample
        '''
        NAME = "Sample API Caller"

        SETTINGS = {
            'API_TOKEN': {
                'name': 'API Token',
                'protected': True,
            },
            'API_URL': {
                'name': 'External URL',
                'description': 'Where is your API located?',
                'default': 'reqres.in',
            },
        }
        API_URL_SETTING = 'API_URL'
        API_TOKEN_SETTING = 'API_TOKEN'

        def get_external_url(self):
            '''
            returns data from the sample endpoint
            '''
            return self.api_call('api/users/2')
    ```
    """

    API_METHOD = 'https'
    API_URL_SETTING = None
    API_TOKEN_SETTING = None

    API_TOKEN = 'Bearer'

    # Default timeout for API calls (in seconds) - see `requests.request`
    # Can be overridden per plugin, or per call (pass timeout=...)
    API_TIMEOUT: float | tuple[float, float] = 10

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'API calls'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.API_CALL, 'has_api_call', __class__)

    @property
    def has_api_call(self):
        """Is the mixin ready to call external APIs?

        Raises:
            MixinNotImplementedError: If `API_URL_SETTING` or `API_TOKEN_SETTING` is not defined
        """
        if not bool(self.API_URL_SETTING):
            raise MixinNotImplementedError('API_URL_SETTING must be defined')
        if not bool(self.API_TOKEN_SETTING):
            raise MixinNotImplementedError('API_TOKEN_SETTING must be defined')
        return True

    @property
    def api_url(self):
        """Base URL for API calls.

        Constructed as `{API_METHOD}://{value of the API_URL_SETTING setting}`.
        Override this property if the URL needs to be constructed differently.
        """
        return f'{self.API_METHOD}://{self.get_setting(self.API_URL_SETTING)}'

    @property
    def api_headers(self):
        """Returns the default headers for requests with api_call.

        - `Content-Type: application/json`
        - If the `API_TOKEN_SETTING` setting has a value, the token is sent twice:
          as a header named `API_TOKEN` (e.g. `Bearer: <token>`), and as
          `Authorization: <API_TOKEN> <token>`

        Check the mixin class docstring for a full example.
        """
        headers = {'Content-Type': 'application/json'}
        if getattr(self, 'API_TOKEN_SETTING', None):
            token = self.get_setting(self.API_TOKEN_SETTING)

            if token:
                headers[self.API_TOKEN] = token
                headers['Authorization'] = f'{self.API_TOKEN} {token}'

        return headers

    def api_build_url_args(self, arguments: dict) -> str:
        """Returns a query string for the provided dict.

        Iterable values (other than strings) are joined with commas.

        Note: Keys and values are *not* URL-encoded.
        """
        groups = []
        for key, val in arguments.items():
            if isinstance(val, Iterable) and not isinstance(val, str):
                val = ','.join([str(a) for a in val])
            groups.append(f'{key}={val}')
        return f'?{"&".join(groups)}'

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
        **kwargs,
    ) -> Any:
        """Do an API call.

        Simplest call example:
        ```python
        self.api_call('hello')
        ```
        Will call the `{api_url}/hello` with a GET request and - if set - the token for this plugin.

        Args:
            endpoint (str): Path to the endpoint, relative to `api_url` (or the full URL, if `endpoint_is_url` is set)
            method (str, optional): HTTP method that should be used - capitalized. Defaults to 'GET'.
            url_args (dict, optional): Arguments that should be appended to the url as a query string. These are *not* URL-encoded. Defaults to None.
            data (Any, optional): Data that should be transmitted in the body. Defaults to None.
            json (Any, optional): Data that should be transmitted in the body - must be JSON serializable. An empty value (e.g. `{}`) is not sent. Defaults to None.
            headers (dict, optional): Headers that should be used for the request. Replaces (rather than extends) self.api_headers. Defaults to self.api_headers.
            simple_response (bool, optional): Return the decoded JSON response body. The HTTP status code is not checked. Defaults to True.
            endpoint_is_url (bool, optional): The provided endpoint is the full url - do not use self.api_url as base. Defaults to False.
            **kwargs (Any): Any other keyword arguments are passed through to `requests.request`. If `timeout` is not provided, `API_TIMEOUT` is used (pass `timeout=None` to wait indefinitely).

        Returns:
            The decoded JSON response (if `simple_response` is True), otherwise the `requests.Response` object

        Raises:
            ValueError: If both `data` and `json` are provided

        """
        if url_args:
            endpoint += self.api_build_url_args(url_args)

        if headers is None:
            headers = self.api_headers

        if endpoint_is_url:
            url = endpoint
        else:
            if endpoint.startswith('/'):
                endpoint = endpoint[1:]

            url = f'{self.api_url}/{endpoint}'

        # build kwargs for call
        kwargs.update({'headers': headers})

        # Never wait forever for an external API: a slow (or unresponsive) server
        # would otherwise block the calling thread (e.g. a web worker) indefinitely
        kwargs.setdefault('timeout', self.API_TIMEOUT)
        kwargs.pop('url', None)

        if data and json:
            raise ValueError('You can either pass `data` or `json` to this function.')

        if json:
            kwargs['data'] = json_pkg.dumps(json)

        if data:
            kwargs['data'] = data

        # run command
        response = requests.request(method, url=url, **kwargs)

        # return
        if simple_response:
            return response.json()
        return response
