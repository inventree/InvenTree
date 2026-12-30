"""Base plugin which defines the built-in well-known entries."""

from typing import Any

from django.http import HttpRequest, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

from flags.state import flag_enabled

import InvenTree.helpers
from InvenTree.permissions import auth_exempt
from plugin import InvenTreePlugin
from plugin.mixins import WellKnownMixin


class InvenTreeWellKnown(WellKnownMixin, InvenTreePlugin):
    """Plugin which provides built-in well-known URLs."""

    NAME = 'InvenTreeWellKnown'
    SLUG = 'inventree-well-known'
    TITLE = _('InvenTree Well-Known URLs')
    DESCRIPTION = _('Built-in well-known URLs for InvenTree')
    AUTHOR = _('InvenTree contributors')
    VERSION = '1.0.0'

    def get_well_known_urls(
        self, request: 'HttpRequest | None' = None
    ) -> list[tuple[str, Any]]:
        """Return all built-in well-known entries.

        The built-in entries are provided as views (served directly under /.well-known/),
        rather than as redirects to plugin URLs. This ensures they work regardless of
        whether plugin support (or custom plugin URLs) are enabled.
        """
        data = []

        # See https://www.w3.org/TR/passkey-endpoints/
        data.append(('passkey-endpoints', self.view_passkey))

        # Check if OIDC is enabled, and if so, add the relevant entries
        try:
            if flag_enabled('OIDC', request=request):
                data.append((
                    'openid-configuration',
                    str(reverse_lazy('oauth2_provider:oidc-connect-discovery-info')),
                ))
        except Exception:  # pragma: no cover
            # If the flag is not evaluated successfully, we can ignore it
            pass

        # change password to help pwd managers - see https://adamj.eu/tech/2026/09/16/django-change-password-url/
        data.append(('change-password', self.view_change_password))
        # dead url (for change-password)
        data.append((
            'resource-that-should-not-exist-whose-status-code-should-not-be-200',
            self.view_dead,
        ))

        return data

    @auth_exempt
    def view_passkey(self, request, *args, **kwargs):
        """Return the passkey well-known entry."""
        passkey_web = request.build_absolute_uri(
            InvenTree.helpers.pui_url('/settings/user/security')
        )
        return JsonResponse({'enroll': passkey_web, 'manage': passkey_web})

    @auth_exempt
    def view_change_password(self, request, *args, **kwargs):
        """Redirect to the change-password web page."""
        return redirect(
            request.build_absolute_uri(InvenTree.helpers.pui_url('/change-password'))
        )

    @auth_exempt
    def view_dead(self, request, *args, **kwargs):
        """Return a 404 for the dead well-known entry."""
        return JsonResponse({'error': 'Not found'}, status=404)
