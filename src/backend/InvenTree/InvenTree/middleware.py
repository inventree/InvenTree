"""Middleware for InvenTree."""

import sys
from typing import Optional
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.middleware import PersistentRemoteUserMiddleware
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import resolve, reverse, reverse_lazy
from django.utils.deprecation import MiddlewareMixin
from django.utils.http import is_same_domain, url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _

import structlog
from error_report.middleware import ExceptionProcessor
from rest_framework.exceptions import AuthenticationFailed

import InvenTree.helpers
from InvenTree.cache import create_session_cache, delete_session_cache
from InvenTree.config import CONFIG_LOOKUPS, inventreeInstaller
from InvenTree.context import current_request
from InvenTree.version import (
    inventreeApiVersion,
    inventreePythonVersion,
    inventreeVersion,
)
from users.authentication import mfa_enforced, validate_api_token

logger = structlog.get_logger('inventree')


def get_token_from_request(request):
    """Extract token information from a request object."""
    auth_keys = ['Authorization', 'authorization']
    token_keys = ['token', 'bearer']

    for k in auth_keys:
        if auth_header := request.headers.get(k, None):
            # Only the scheme is case-insensitive - the token value must be preserved
            auth_header = auth_header.split()

            if len(auth_header) > 1:
                if auth_header[0].lower().replace(':', '') in token_keys:
                    token = auth_header[1]
                    return token

    return None


def get_api_token(request):
    """Return the validated ApiToken provided in the request headers, if any.

    A valid token is cached on the request as 'request.token'.
    This attribute is *only* set once the token has been fully validated.
    """
    if token := getattr(request, 'token', None):
        return token

    if not (raw_token := get_token_from_request(request)):
        return None

    try:
        token = validate_api_token(raw_token)
    except AuthenticationFailed as exc:
        logger.warning(
            'Access denied for token %s: %s',
            InvenTree.helpers.sanitize_token(str(raw_token)),
            exc.detail,
        )
        return None

    request.token = token
    return token


def ensure_slashes(path: str):
    """Ensure that slashes are surrounding the passed path."""
    if not path.startswith('/'):
        path = f'/{path}'
    if not path.endswith('/'):
        path = f'{path}/'
    return path


# List of target URL endpoints where *do not* want to redirect to
urls = [
    reverse_lazy('account_login'),
    reverse_lazy('admin:login'),
    reverse_lazy('admin:logout'),
]

paths_ignore_handling = [
    '/api/',
    '/plugin/',
    '/scim/',
    reverse('auth-check'),
    settings.MEDIA_URL,
    settings.STATIC_URL,
]
"""Paths that should not use InvenTrees own auth rejection behaviour, no host checking or redirecting. Security
 are still enforced."""
paths_own_security = [
    '/api/',  # DRF handles API
    '/o/',  # oAuth2 library - has its own auth model
    '/anymail/',  # Mails - webhooks etc
    '/accounts/',  # allauth account management - has its own auth model
    '/scim/',  # SCIM provisioning endpoint - authenticated via its own bearer secret
    '/assets/',  # Web assets - only used for testing, no security model needed
    '/.well-known/',
    ensure_slashes(
        settings.STATIC_URL
    ),  # Static files  - static files are considered safe to serve
    ensure_slashes(
        settings.FRONTEND_URL_BASE
    ),  # Frontend files - frontend paths have their own security model
]
"""Paths that handle their own security model."""
pages_mfa_bypass = [
    'api-user-meta',
    'api-user-me',
    'api-user-roles',
    'api-inventree-info',
    # web platform urls
    'password_reset_confirm',
    'index',
    'web',
    'web-wildcard',
    'web-assets',
]
"""Exact page names that bypass MFA enforcement - normal security model is still enforced."""
apps_mfa_bypass = [
    'headless'  # Headless allauth app - has its own security model
]
"""App namespaces that bypass MFA enforcement - normal security model is still enforced."""


def csrf_failure(request, reason=''):
    """Custom CSRF failure handler.

    Returns a JSON response for API/headless requests so the frontend can
    provide a meaningful error message to the user.

    This Includes Django's own message (e.g. "CSRF cookie not set.") alongside the generic hint.
    """
    from django.views.csrf import csrf_failure as django_default

    if (
        request.path.startswith('/_allauth/')
        or request.path.startswith('/api/')
        or 'application/json' in request.headers.get('Accept', '')
        or 'application/json' in request.headers.get('Content-Type', '')
    ):
        detail = _(
            'CSRF verification failed. Ensure INVENTREE_SITE_URL and INVENTREE_TRUSTED_ORIGINS are configured correctly.'
        )

        if reason:
            detail = f'{detail} ({reason})'

        return JsonResponse({'detail': detail}, status=403)

    return django_default(request, reason=reason)


class NullByteMiddleware:
    """Reject any request which contains a NUL byte in the URL path.

    A NUL byte (e.g. '%00') is never valid in an InvenTree URL. If passed through to a view,
    it can reach a database query, which PostgreSQL rejects - resulting in a server error.
    """

    def __init__(self, get_response):
        """Save response object."""
        self.get_response = get_response

    def __call__(self, request):
        """Return a 400 error if the (decoded) request path contains a NUL byte."""
        if '\x00' in request.path:
            return JsonResponse(
                {'detail': _('Null characters are not allowed in the URL')}, status=400
            )

        return self.get_response(request)


class AuthRequiredMiddleware:
    """Check for user to be authenticated."""

    def __init__(self, get_response):
        """Save response object."""
        self.get_response = get_response

    def check_token(self, request) -> bool:
        """Check if the user is authenticated via token."""
        if token := get_api_token(request):
            # Provide the user information to the request
            request.user = token.user
            return True

        return False

    def __call__(self, request):
        """Check if user needs to be authenticated and is.

        Redirects to login if not authenticated.
        """
        path: str = request.path_info
        # Code to be executed for each request before
        # the view (and later middleware) are called.

        assert hasattr(request, 'user')

        # API requests that are handled elsewhere
        if any(path.startswith(a) for a in paths_own_security):
            return self.get_response(request)

        # Is the function exempt from auth requirements?
        path_func = resolve(request.path).func
        if getattr(path_func, 'auth_exempt', False) is True:
            return self.get_response(request)

        if not request.user.is_authenticated and not (
            path == f'/{settings.FRONTEND_URL_BASE}' or self.check_token(request)
        ):
            """
            Normally, a web-based session would use csrftoken based authentication.

            However when running an external application (e.g. the InvenTree app or Python library),
            we must validate the user token manually.
            """
            if path not in urls and not any(
                path.startswith(p) for p in paths_ignore_handling
            ):
                # Validate next url is safe to redirect to
                next_url = request.path
                if not url_has_allowed_host_and_scheme(
                    url=next_url,
                    allowed_hosts=settings.ALLOWED_HOSTS,
                    require_https=request.is_secure(),
                ):
                    return redirect(str(reverse_lazy('account_login')))
                # Save the 'next' parameter to pass through to the login view
                return redirect(f'{reverse_lazy("account_login")}?next={next_url}')
            # Return a 401 (Unauthorized) response code for this request
            return HttpResponse('Unauthorized', status=401)

        response = self.get_response(request)
        return response


class Check2FAMiddleware(MiddlewareMixin):
    """Ensure that users have two-factor authentication enabled before they have access restricted endpoints.

    Adapted from https://github.com/pennersr/django-allauth/issues/3649
    """

    require_2fa_message = _(
        'You must enable two-factor authentication before doing anything else.'
    )

    def on_require_2fa(self, request: HttpRequest) -> HttpResponse:
        """Force user to mfa activation."""
        return JsonResponse(
            {'id': 'mfa_register', 'error': self.require_2fa_message}, status=401
        )

    def is_allowed_page(self, request: HttpRequest) -> bool:
        """Check if the current page can be accessed without mfa."""
        match = request.resolver_match
        return (
            False
            if match is None
            else any(ref in apps_mfa_bypass for ref in match.app_names)
            or match.url_name in pages_mfa_bypass
            or match.route == 'favicon.ico'
        )

    def is_multifactor_logged_in(self, request: HttpRequest) -> bool:
        """Check if the user is logged in with multifactor authentication.

        A login from a browser the user previously marked as trusted
        ("remember this device") skips the MFA stage in allauth, so no 'mfa'
        authentication record is written to the session. allauth treats a valid
        trust cookie as equivalent to completing MFA - the cookie is signed,
        expires, and is bound to the user's current authenticator configuration.
        """
        from allauth.account.authentication import get_authentication_records
        from allauth.mfa.internal.flows.trust import is_trusted_browser
        from allauth.mfa.utils import is_mfa_enabled
        from allauth.mfa.webauthn.internal.flows import did_use_passwordless_login

        if not is_mfa_enabled(request.user):
            return False

        authns = get_authentication_records(request, request.user)

        return (
            did_use_passwordless_login(request, request.user)
            or any(record.get('method') == 'mfa' for record in authns)
            or is_trusted_browser(request, request.user)
        )

    def process_view(
        self, request: HttpRequest, view_func, view_args, view_kwargs
    ) -> Optional[HttpResponse]:
        """Determine if the server is set up enforce 2fa registration."""
        from django.conf import settings

        # Exit early if MFA is not enabled
        if not settings.MFA_ENABLED:
            return None

        if request.user.is_anonymous:
            return None
        if self.is_allowed_page(request):
            return None
        # Nothing to enforce - avoid the (database backed) MFA checks below
        if not self.enforce_2fa(request):
            return None
        if self.is_multifactor_logged_in(request):
            return None
        # Token based login can not do MFA - but the token must be valid,
        # and belong to the same user (otherwise a junk header bypasses MFA)
        if (token := get_api_token(request)) and token.user_id == request.user.pk:
            return None

        return self.on_require_2fa(request)

    def enforce_2fa(self, request):
        """Use setting to check if MFA should be enforced."""
        return mfa_enforced()


class InvenTreeRemoteUserMiddleware(PersistentRemoteUserMiddleware):
    """Middleware to check if HTTP-header based auth is enabled and to set it up."""

    header = settings.REMOTE_LOGIN_HEADER

    def process_request(self, request):
        """Check if proxy login is enabled."""
        if not settings.REMOTE_LOGIN:
            return

        return super().process_request(request)


class InvenTreeExceptionProcessor(ExceptionProcessor):
    """Custom exception processor that respects blocked errors."""

    def process_exception(self, request, exception):
        """Check if kind is ignored before processing."""
        kind, _info, _data = sys.exc_info()

        # Check if the error is on the ignore list
        if kind in settings.IGNORED_ERRORS:
            return

        from error_report.settings import ERROR_DETAIL_SETTINGS

        # Error reporting is disabled
        if not ERROR_DETAIL_SETTINGS.get('ERROR_DETAIL_ENABLE', True):
            return

        path = request.build_absolute_uri()

        # Truncate the path to a reasonable length
        # Otherwise we get a database error,
        # because the path field is limited to 200 characters
        if len(path) > 200:
            path = path[:195] + '...'

        # Pass off to the exception reporter
        from InvenTree.exceptions import log_error

        log_error(path)


class InvenTreeCurrentRequestMiddleware:
    """Track the current request, so that the current user can be determined without access to the request object.

    Refer to InvenTree.context.get_current_user
    """

    def __init__(self, get_response):
        """Initialize the middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Process the request within the current request context."""
        with current_request(request):
            return self.get_response(request)


class InvenTreeRequestCacheMiddleware(MiddlewareMixin):
    """Middleware to perform caching against the request object.

    This middleware is used to cache data against the request object,
    which can be used to store data for the duration of the request.

    In this fashion, we can avoid hitting the external cache multiple times,
    much less the database!
    """

    def process_request(self, request):
        """Create a request-specific cache object."""
        create_session_cache(request)

    def process_response(self, request, response):
        """Clear the cache object."""
        delete_session_cache()
        return response


class InvenTreeHostSettingsMiddleware(MiddlewareMixin):
    """Middleware to check the host settings.

    Especially SITE_URL, trusted_origins.
    """

    def process_request(self, request):
        """Check the host settings."""
        # Debug setups do not enforce these checks so we ignore that case
        if settings.DEBUG:
            return None

        # Handle commonly ignored paths that might also work without a correct setup (api, auth)
        path = request.path_info
        if path in urls or any(path.startswith(p) for p in paths_ignore_handling):
            return None

        # treat the accessed scheme and host
        accessed_scheme = request._current_scheme_host
        referrer = urlsplit(accessed_scheme)

        site_url = urlsplit(settings.SITE_URL)

        # Check if the accessed URL matches the SITE_URL setting
        site_url_match = (
            (
                # Exact match on domain
                is_same_domain(referrer.netloc, site_url.netloc)
                and referrer.scheme == site_url.scheme
            )
            or (
                # Lax protocol match, accessed URL starts with SITE_URL
                settings.SITE_LAX_PROTOCOL_CHECK
                and accessed_scheme.startswith(settings.SITE_URL)
            )
            or (
                # Lax protocol match, same domain
                settings.SITE_LAX_PROTOCOL_CHECK
                and referrer.hostname == site_url.hostname
            )
        )

        if not site_url_match:
            # The accessed URL does not match the SITE_URL setting
            if (
                isinstance(settings.CSRF_TRUSTED_ORIGINS, list)
                and len(settings.CSRF_TRUSTED_ORIGINS) > 1
            ):
                # The used url might not be the primary url - next check determines if in a trusted origins
                pass
            else:
                source = CONFIG_LOOKUPS.get('INVENTREE_SITE_URL', {}).get(
                    'source', 'unknown'
                )
                dpl_method = inventreeInstaller()
                msg = f'INVE-E7: The visited path `{accessed_scheme}` does not match the SITE_URL `{settings.SITE_URL}`. The INVENTREE_SITE_URL is set via `{source}` config method - deployment method `{dpl_method}`'
                logger.error(msg)
                return render(
                    request, 'config_error.html', {'error_message': msg}, status=500
                )

        trusted_origins_match = (
            # Matching domain found in allowed origins
            any(
                is_same_domain(referrer.netloc, host)
                for host in [
                    urlsplit(origin).netloc.lstrip('*')
                    for origin in settings.CSRF_TRUSTED_ORIGINS
                ]
            )
        ) or (
            # Lax protocol match allowed
            settings.SITE_LAX_PROTOCOL_CHECK
            and any(
                referrer.hostname == urlsplit(origin).hostname
                for origin in settings.CSRF_TRUSTED_ORIGINS
            )
        )

        # Check trusted origins
        if not trusted_origins_match:
            msg = f'INVE-E7: The used path `{accessed_scheme}` is not in the TRUSTED_ORIGINS'
            logger.error(msg)
            return render(
                request, 'config_error.html', {'error_message': msg}, status=500
            )

        # All checks passed
        return None


class InvenTreeVersionHeaderMiddleware(MiddlewareMixin):
    """Middleware to add the InvenTree version header to all responses."""

    def process_response(self, request, response):
        """Add the InvenTree version header to the response."""
        response['X-InvenTree-Version'] = inventreeVersion()
        response['X-InvenTree-API'] = inventreeApiVersion()
        response['X-InvenTree-Python'] = inventreePythonVersion()
        response['X-InvenTree-Installer'] = inventreeInstaller()
        return response
