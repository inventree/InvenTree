"""Various Views which provide extra functionality over base Django Views.

In particular these views provide base functionality for rendering Django forms
as JSON objects and passing them to modal forms (using jQuery / bootstrap).
"""

from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse
from django.views.generic import RedirectView

from InvenTree.helpers import pui_url
from InvenTree.permissions import auth_exempt


class AccountLoginRedirectView(RedirectView):
    """Redirect ``/accounts/login/`` into the SPA, keeping the ``next`` target.

    The target is recovered by LoggedIn.tsx after login; only relative
    in-app paths are forwarded, to prevent open redirects.
    """

    permanent = False

    def get_redirect_url(self, *args, **kwargs):
        """Return the URL to redirect to."""
        next_url = self.request.GET.get('next', '')

        if next_url.startswith('/') and not next_url.startswith('//'):
            parts = next_url.strip('/').split('/')
            if len(parts) == 2 and parts[0] == 'build' and parts[1].isdigit():
                next_url = f'/manufacturing/build-order/{parts[1]}/'
            return f'{pui_url("logged-in/")}?next={quote(next_url, safe="")}'

        return f'/{settings.FRONTEND_URL_BASE}'


def get_oauth2_user(request):
    """Return the user for a valid OAuth2 access token in the request, if any.

    The token must hold the general read scope. As for API tokens, the token
    is refused for inactive users, and for users without MFA while MFA is enforced.
    """
    from allauth.mfa.utils import is_mfa_enabled
    from oauth2_provider.oauth2_backends import get_oauthlib_core

    from InvenTree.middleware import get_token_from_request
    from users.authentication import mfa_enforced
    from users.oauth2_scopes import DEFAULT_READ

    if not get_token_from_request(request):
        return None

    valid, oauth_request = get_oauthlib_core().verify_request(
        request, scopes=[DEFAULT_READ]
    )

    user = getattr(oauth_request, 'user', None) if valid else None

    if user is None or not user.is_active:
        return None

    if mfa_enforced() and not is_mfa_enabled(user):
        return None

    return user


@auth_exempt
def auth_request(request):
    """Simple 'auth' endpoint used to determine if the user is authenticated.

    Useful for (for example) redirecting authentication requests through django's permission framework,
    such as the reverse proxy check which guards the /media/ files.

    Accepted credentials:
    - An authenticated session
    - An InvenTree API token
    - An OAuth2 access token holding the general read scope
    """
    from InvenTree.middleware import get_api_token

    user = request.user if request.user.is_authenticated else None

    if user is None:
        user = get_oauth2_user(request)

    if user is None and (token := get_api_token(request)):
        user = token.user

    if user is None:
        return HttpResponse('Unauthorized', status=401)

    if not user.is_active:
        return HttpResponse(status=403)

    # User is authenticated and active
    return HttpResponse(status=200)
