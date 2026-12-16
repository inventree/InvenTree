"""URL lookup for plugin app."""

import re

from django.conf import settings
from django.http import Http404, JsonResponse
from django.urls import include, path, re_path
from django.urls.exceptions import NoReverseMatch, Resolver404
from django.views.generic.base import RedirectView

from common.validators import get_global_setting
from InvenTree.exceptions import log_error
from plugin import PluginMixinEnum

PLUGIN_BASE = 'plugin'  # Constant for links


def get_plugin_urls():
    """Returns a urlpattern that can be integrated into the global urls."""
    from plugin import registry

    urls = []

    if registry.is_ready and (
        settings.PLUGIN_TESTING_SETUP or get_global_setting('ENABLE_PLUGINS_URL', False)
    ):
        for plugin in registry.with_mixin(PluginMixinEnum.URLS):
            try:
                if plugin_urls := plugin.urlpatterns:
                    # Check if the plugin has a custom URL pattern
                    for url in plugin_urls:
                        # Attempt to resolve against the URL pattern as a validation check
                        try:
                            url.resolve('')
                        except Resolver404:
                            pass

                    urls.append(
                        re_path(
                            f'^{plugin.slug}/',
                            include((plugin_urls, plugin.slug)),
                            name=plugin.slug,
                        )
                    )
            except Exception:
                log_error('get_plugin_urls', plugin=plugin.slug)
                continue

    # Redirect anything else to the root index
    urls.append(
        re_path(
            r'^.*$',
            RedirectView.as_view(url=f'/{settings.FRONTEND_URL_BASE}', permanent=False),
            name='index',
        )
    )

    return re_path(f'^{PLUGIN_BASE}/', include((urls, 'plugin')))


def _wellknown_path(name: str) -> str:
    """Return the relative path for a well-known entry."""
    return f'/.well-known/{name}'


class WellKnownRedirectView(RedirectView):
    """Redirect view for well-known URLs.

    If the target URL cannot be resolved (e.g. it points to a plugin URL which
    is not currently mounted), a 404 is returned instead of raising a 500 error.
    """

    permanent = False

    def get_redirect_url(self, *args, **kwargs):
        """Resolve the target URL, raising a 404 if it cannot be resolved."""
        try:
            url = super().get_redirect_url(*args, **kwargs)
        except NoReverseMatch:
            url = None

        if not url:
            raise Http404

        return url


def wellknownindexview(request):
    """Simple view that returns a list of all well-known URLs as JSON."""
    from plugin import registry

    well_known_urls = {}
    if registry.is_ready:
        for plugin in registry.with_mixin(PluginMixinEnum.WELLKNOWN):
            try:
                if urls := plugin.get_well_known_urls(request):
                    for name, target in urls:
                        # Callable views are served directly under /.well-known/
                        url = _wellknown_path(name) if callable(target) else str(target)
                        well_known_urls[name] = request.build_absolute_uri(url)
            except Exception:  # pragma: no cover
                log_error('WellKnownView', plugin=plugin.slug)
                continue

    return JsonResponse({'well_known_urls': well_known_urls})


def get_wellknown_urls():
    """Returns a urlpattern that can be integrated into the global urls.

    Each well-known entry provided by a plugin can either be:
    - A URL (string or lazy string), in which case a redirect is provided
    - A view callable, in which case the view is served directly
    """
    from plugin import registry

    urls = []

    if registry.is_ready:
        for plugin in registry.with_mixin(PluginMixinEnum.WELLKNOWN):
            try:
                if well_known_urls := plugin.get_well_known_urls(request=None):
                    for name, target in well_known_urls:
                        if callable(target):
                            view = target
                        else:
                            view = WellKnownRedirectView.as_view(url=target)

                        urls.append(path(name, view, name=name))
                        urls.append(re_path(f'^{re.escape(name)}/.*$', view, name=name))
            except Exception:  # pragma: no cover
                log_error('get_wellknown_urls', plugin=plugin.slug)
                continue

    # Add index page that lists all well-known URLs
    urls.append(path('', wellknownindexview, name='index'))

    return path('.well-known/', include((urls, 'well-known')))
