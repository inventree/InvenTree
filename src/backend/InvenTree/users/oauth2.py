"""Custom OAuth2 validation with InvenTree's MFA and account policies."""

from oauth2_provider.oauth2_validators import OAuth2Validator

from users.authentication import oauth_user_allowed, password_auth_allowed


class InvenTreeOAuth2Validator(OAuth2Validator):
    """Enforce user policy when OAuth credentials are used or issued."""

    def validate_bearer_token(self, token, scopes, request):
        """Reject bearer tokens belonging to inactive or unenrolled users."""
        if not super().validate_bearer_token(token, scopes, request):
            return False
        return request.user is None or oauth_user_allowed(request.user)

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        """Recheck the user before exchanging an existing refresh token."""
        return super().validate_refresh_token(
            refresh_token, client, request, *args, **kwargs
        ) and oauth_user_allowed(request.user)

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        """Recheck the user before exchanging an authorization code."""
        return super().validate_code(
            client_id, code, client, request, *args, **kwargs
        ) and oauth_user_allowed(request.user)

    def validate_device_code(self, client_id, code, request, *args, **kwargs):
        """Recheck the user before exchanging an approved device code."""
        result = super().validate_device_code(client_id, code, request, *args, **kwargs)
        if result == self.DEVICE_CODE_AUTHORIZED and not oauth_user_allowed(
            request.user
        ):
            return 'access_denied'
        return result

    def validate_user(self, username, password, client, request, *args, **kwargs):
        """Apply the same password-only policy as Basic authentication."""
        return super().validate_user(
            username, password, client, request, *args, **kwargs
        ) and password_auth_allowed(request.user)
