"""URL lookup for plugin app."""

import re

from django.conf import settings
from django.http import Http404, JsonResponse
from django.urls import include, path, re_path
from django.urls.exceptions import NoReverseMatch, Resolver404
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_exempt
from django.views.generic.base import RedirectView

from common.validators import get_global_setting
from InvenTree.exceptions import log_error
from plugin import PluginMixinEnum

PLUGIN_BASE = 'plugin'  # Constant for links


def plugin_urls_enabled() -> bool:
    """Return True if custom plugin URLs are enabled."""
    return bool(
        settings.PLUGIN_TESTING_SETUP or get_global_setting('ENABLE_PLUGINS_URL', False)
    )


@csrf_exempt
def plugin_url_not_found(request, *args, **kwargs):
    """Catch-all view for any URL under /plugin/ which does not match a plugin route.

    This view is exempt from CSRF checks: otherwise a non-GET request (e.g. a
    token-authenticated POST from an API client) to an unmatched plugin URL
    is rejected with a misleading 403 CSRF failure, instead of a 404.

    If custom plugin URLs are disabled, the error message informs the user of this.
    """
    if plugin_urls_enabled():
        detail = _('Plugin URL not found')
    else:
        detail = _('Plugin URL not found - custom plugin URLs are not enabled')

    return JsonResponse({'detail': str(detail)}, status=404)


def get_plugin_urls():
    """Returns a urlpattern that can be integrated into the global urls."""
    from plugin import registry

    urls = []

    if registry.is_ready and plugin_urls_enabled():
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

    # Anything else under /plugin/ is not found
    urls.append(re_path(r'^.*$', plugin_url_not_found, name='index'))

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
        """Resolve the target URL, raising a 404 if it cannot be resolved.

        Note: The default RedirectView implementation applies '%' string
        interpolation to the URL, which raises an exception for any URL that
        contains a literal '%' character (e.g. percent-encoded values).
        The URL is used verbatim here.
        """
        try:
            url = str(self.url) if self.url else None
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
                urls = plugin.get_well_known_urls(request) or []
            except Exception:  # pragma: no cover
                log_error('WellKnownView', plugin=plugin.slug)
                continue

            for name, target in urls:
                if not name or name in well_known_urls:
                    # Match the URL routing: empty names are ignored,
                    # and the first entry for a given name takes precedence
                    continue

                try:
                    # Callable views are served directly under /.well-known/
                    url = _wellknown_path(name) if callable(target) else str(target)
                except NoReverseMatch:
                    # Target URL cannot be resolved (e.g. plugin URLs not mounted)
                    continue

                well_known_urls[name] = request.build_absolute_uri(url)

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
                        if not name:
                            # An empty name would shadow the index view
                            continue

                        if callable(target):
                            view = target
                        else:
                            view = WellKnownRedirectView.as_view(url=target)

                        # Use an escaped regex (rather than path()) so that the
                        # name is matched literally, and not parsed for <converters>
                        urls.append(
                            re_path(rf'^{re.escape(name)}(?:/.*)?$', view, name=name)
                        )
            except Exception:  # pragma: no cover
                log_error('get_wellknown_urls', plugin=plugin.slug)
                continue

    # Add index page that lists all well-known URLs
    urls.append(path('', wellknownindexview, name='index'))

    return path('.well-known/', include((urls, 'well-known')))
