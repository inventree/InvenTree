---
title: URL Mixin
---

## UrlsMixin

The `UrlsMixin` class allows a plugin to add custom URL endpoints (Django views) to the InvenTree server.

!!! tip "Enable URL Integration"
    The {{ globalsetting("ENABLE_PLUGINS_URL", short=True) }} setting must be enabled in the [plugin settings](../../settings/global.md#plugin-settings), for plugin URLs to be registered. While it is disabled, any request under `/plugin/` returns a 404 response.

### Defining URLs

A plugin defines its URLs either by setting the `URLS` class attribute, or by overriding the `setup_urls` method (which by default returns `URLS`). Either must provide a list of valid URL patterns, as defined in the [django documentation]({% include "django.html" %}/topics/http/urls/).

As the views are usually methods of the plugin class, implementing `setup_urls` is the most common approach:

```python
from django.http import JsonResponse
from django.urls import re_path

from plugin import InvenTreePlugin
from plugin.mixins import UrlsMixin


class MyUrlsPlugin(UrlsMixin, InvenTreePlugin):

    NAME = "MyUrlsPlugin"
    SLUG = "myurls"

    def view_increase(self, request, location, pk):
        """Custom view function."""
        return JsonResponse({"location": location, "pk": pk})

    def setup_urls(self):
        """Return the URL patterns for this plugin."""
        return [
            re_path(r'^increase/(?P<location>\d+)/(?P<pk>\d+)/', self.view_increase, name='increase-level'),
        ]
```

In this example, when an HTTP request is made to `/plugin/myurls/increase/<location>/<pk>/`, the `view_increase` method is called and returns the response.

!!! info "Evaluated Once"
    `setup_urls` is called once, when the plugin is loaded. The returned URL patterns cannot change at runtime - if they depend on plugin settings, the plugins must be reloaded for any changes to take effect.

### URL Paths and Names

The URLs are exposed under `/plugin/<slug>/`, and are registered in the URL namespace `plugin:<slug>` (for use with [reverse]({% include "django.html" %}/ref/urlresolvers/#reverse) or the [url tag]({% include "django.html" %}/ref/templates/builtins/#url)). For the example above:

```python
from django.urls import reverse

reverse('plugin:myurls:increase-level', kwargs={'location': 1, 'pk': 2})
# -> '/plugin/myurls/increase/1/2/'
```

The plugin also provides the following properties:

| Property | Description | Example |
| --- | --- | --- |
| `base_url` | Base URL path for the plugin | `plugin/myurls/` |
| `internal_name` | Prefix for URL pattern names | `plugin:myurls:` |
| `urls` | URL patterns returned by `setup_urls` | |
| `has_urls` | `True` if the plugin defines any URLs | |

### Authentication

Requests to plugin URLs pass through the standard InvenTree middleware:

- **Login required**: Unauthenticated requests are rejected with a `401` response. A user may authenticate with a browser session, or with an [API token](../../api/index.md#tokens) in the `Authorization` header.
- **Opt out**: A view decorated with `InvenTree.permissions.auth_exempt` is available *without* authentication. Use this with care, and only for endpoints which do not expose any sensitive data.
- **CSRF**: Django [CSRF protection]({% include "django.html" %}/ref/csrf/) applies to all unsafe requests (e.g. `POST`, `PUT`, `DELETE`), including token-authenticated requests from external clients. A view which needs to accept such requests from outside the browser must be decorated with `csrf_exempt`.
- **No role checks**: Plugin views do not apply any [role or permission](../../concepts/permissions.md) checks - *any* authenticated user can access them. A view which reads or modifies data must check the permissions of `request.user` itself.

!!! warning "Security"
    Plugin views are not part of the InvenTree API. The plugin is responsible for checking that the user is allowed to perform the requested action.

!!! tip "Receiving webhooks"
    To receive webhooks from an external service, use the [WebhookMixin](./webhook.md), which handles secrets, signature verification, storage and retries. A custom view from the `UrlsMixin` is only needed for calls which do not fit that model, such as a service which expects InvenTree data in a synchronous response. Such a view is responsible for its own authentication and verification.

### Views

If your plugin will implement and host another webpage, familiarize yourself with Django views. Implementation is exactly the same.
A good place to start is the [django documentation]({% include "django.html" %}/topics/http/views/).

### Rendering Templates

### API Views

Plugins can also expose API endpoints using [Django REST Framework](https://www.django-rest-framework.org/) views. By default, these use InvenTree's role-based permission checks, which work out the required user role from the model of the view's serializer.

If the serializer is not a `ModelSerializer` (i.e. it has no `Meta.model`), the required role cannot be determined, and access is denied for all users except superusers. In this case, declare the required role on the view with the `role_required` attribute:

```python
from rest_framework import serializers
from rest_framework.generics import GenericAPIView


class MySerializer(serializers.Serializer):
    value = serializers.IntegerField()


class MyApiView(GenericAPIView):
    serializer_class = MySerializer

    # Requires the 'part' role, e.g. GET requires 'part.view' and POST requires 'part.add'
    role_required = 'part'

    # Or require a specific permission, regardless of the request method
    # role_required = 'part.change'
```

### Rendering Views
Rendering templated views is also supported. Templated HTML files should be placed inside your plugin folder in a sub folder called `templates`.

Templates from all plugins (and InvenTree itself) share a single namespace. To avoid name clashes, place your templates in a subdirectory named after the plugin - e.g. `templates/myurls/test.html` - and refer to them by that path:

```python
from django.shortcuts import render
from django.urls import path


def view_test(self, request):
    return render(request, 'myurls/test.html', {'plugin': self})

def setup_urls(self):
    return [
        path('test/', self.view_test, name='test')
    ]
```

### User Interface

The URL mixin only provides server-side views. To add custom content to the InvenTree user interface (such as panels, dashboard items or custom pages), use the [User Interface Mixin](./ui.md). A UI plugin can fetch data from the URLs which are provided by the `UrlsMixin`.
