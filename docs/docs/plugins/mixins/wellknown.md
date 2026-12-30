---
title: Well-Known Mixin
---

## WellKnownMixin

The `WellKnownMixin` class can be used to define well-known endpoints, which are exposed under `/.well-known/` on the root of the instance. Well-Known endpoints are a common discovery mechanism for web services and were originally defined in [RFC 5785](https://www.rfc-editor.org/rfc/rfc5785). IANA runs [a registry](https://www.iana.org/assignments/well-known-uris) with commonly acknowledged endpoints but generally one can define their own (this is not recommended by the RFC and technically one needs to register a name to be considered well-known).

The mixin does not validate the endpoint names and does not enforce acceptable schemes or authorisation, as these details depend on the service being advertised. The RFC is very liberal about these details.

### Defining Endpoints

Endpoints are defined by implementing the `get_well_known_urls` method, which returns a list of `(name, target)` tuples. `name` is the well-known name, and `target` is either:

| Target | Behaviour |
| --- | --- |
| A URL (string, or lazy string such as `reverse_lazy(...)`) | Requests to `/.well-known/<name>` are redirected to the URL (`302` temporary redirect) |
| A view (callable) | The view is served directly at `/.well-known/<name>` |

```python
from django.http import JsonResponse
from django.urls import path, reverse_lazy

from plugin import InvenTreePlugin
from plugin.mixins import UrlsMixin, WellKnownMixin


class MyWellKnownPlugin(WellKnownMixin, UrlsMixin, InvenTreePlugin):

    NAME = "MyWellKnownPlugin"
    SLUG = "mywellknown"

    def view_config(self, request, *args, **kwargs):
        """Return some public configuration data."""
        return JsonResponse({"version": 1})

    def setup_urls(self):
        """Custom plugin URLs."""
        return [
            path('abc/', self.view_config, name='abc-view'),
        ]

    def get_well_known_urls(self, request=None):
        """Return well-known entries."""
        return [
            # Served directly at /.well-known/my-config
            ('my-config', self.view_config),
            # Redirects to /plugin/mywellknown/abc/
            ('abc-method', reverse_lazy('plugin:mywellknown:abc-view')),
        ]
```

The above example serves the `view_config` view at `/.well-known/my-config`, provides a redirect from `/.well-known/abc-method` to the plugin URL `/plugin/mywellknown/abc/`, and lists both entries in the public `/.well-known/` index.

!!! warning "Plugin URLs"
    Plugin URLs are registered in the `plugin:<slug>` namespace (refer to the [URL Mixin](./urls.md#url-paths-and-names)), so a lazy reference to a plugin URL must include this prefix. Plugin URLs are only available if the {{ globalsetting("ENABLE_PLUGINS_URL", short=True) }} setting is enabled. If the target cannot be resolved, the entry is left out of the index, and requests to it return a `404` response.

    Serving a view directly (rather than redirecting to a plugin URL) works regardless of this setting.

### Routing

- The routes are built when the plugins are loaded. At this point, `get_well_known_urls` is called with `request=None`, and only the entries returned *without* a request are routed.
- Routes also match any subpath of the name - e.g. `/.well-known/abc-method/extra/path` is handled by the `abc-method` entry. For redirects, the subpath is not passed on to the target URL.
- If more than one plugin provides the same name, the first plugin to claim it takes precedence. Entries with an empty name are ignored.

### Index

The index at `/.well-known/` lists the entries of all plugins, and is always available without authentication. It returns a JSON object which maps each name to an absolute URL:

```json
{
  "well_known_urls": {
    "my-config": "https://inventree.example.com/.well-known/my-config",
    "abc-method": "https://inventree.example.com/plugin/mywellknown/abc/"
  }
}
```

For each request to the index, `get_well_known_urls` is called again, with the current request. A plugin may use this to hide an entry from the index (e.g. for unauthenticated users). However the route itself is still registered, and must enforce any access restrictions on its own.

### Security Considerations

!!! warning "No Authentication"
    Everything under `/.well-known/` is outside the InvenTree authentication middleware. A view which is served directly (as a callable) is **always** available without authentication, whether or not it is decorated with `auth_exempt`. Do not assume that `request.user` is authenticated - if a view must be restricted, it must check the user itself. Exposing endpoints without authentication is a security risk and should be done with care and only for selected endpoints.

    A redirect target is subject to the authentication rules of the target URL. For example, a [plugin URL](./urls.md#authentication) requires authentication unless its view is decorated with `InvenTree.permissions.auth_exempt`.

Due to (D)DoS concerns it is recommended to keep the `get_well_known_urls` method as lightweight as possible, and especially to avoid database trips or other expensive operations. It is called on every request to the index, and default rate limits do not apply to the index as this is outside of the API surface!

### Sample Plugin

The following real world example demonstrates how to use the `WellKnownMixin` class to provide well-known endpoints. This plugin is shipped as part of InvenTree and is mandatory. It serves most of its entries directly as views, and provides a redirect for the `openid-configuration` entry.

::: plugin.builtin.integration.core_wellknown.InvenTreeWellKnown
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
