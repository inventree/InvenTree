"""URL lookup for plugin app."""

from django.conf import settings
from django.http import JsonResponse
from django.urls import include, path, re_path
from django.urls.exceptions import Resolver404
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


def wellknownindexview(request):
    """Simple view that returns a list of all well-known URLs as JSON."""
    from plugin import registry

    well_known_urls = {}
    if registry.is_ready:
        for plugin in registry.with_mixin(PluginMixinEnum.WELLKNOWN):
            try:
                if urls := plugin.get_well_known_urls(request):
                    for name, url in urls:
                        well_known_urls[name] = request.build_absolute_uri(url)
            except Exception:  # pragma: no cover
                log_error('WellKnownView', plugin=plugin.slug)
                continue

    return JsonResponse({'well_known_urls': well_known_urls})


def get_wellknown_urls():
    """Returns a urlpattern that can be integrated into the global urls (as redirects)."""
    from plugin import registry

    urls = []

    if registry.is_ready:
        for plugin in registry.with_mixin(PluginMixinEnum.WELLKNOWN):
            try:
                if well_known_urls := plugin.get_well_known_urls(request=None):
                    for name, url in well_known_urls:
                        urls.append(
                            path(
                                name,
                                RedirectView.as_view(url=url, permanent=False),
                                name=name,
                            )
                        )
                        urls.append(
                            re_path(
                                f'^{name}/.*$',
                                RedirectView.as_view(url=url, permanent=False),
                                name=name,
                            )
                        )
            except Exception:  # pragma: no cover
                log_error('get_wellknown_urls', plugin=plugin.slug)
                continue

    # Add index page that lists all well-known URLs
    urls.append(path('', wellknownindexview, name='index'))

    return path('.well-known/', include((urls, 'well-known')))
