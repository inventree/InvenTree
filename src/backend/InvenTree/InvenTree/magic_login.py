"""Functions for magic login."""

from django.conf import settings
from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

import sesame.utils
import structlog
from allauth.mfa.utils import is_mfa_enabled
from rest_framework import serializers
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from sesame.backends import ModelBackend as SesameModelBackend

import InvenTree.version
from InvenTree.helpers import build_trusted_absolute_uri
from InvenTree.helpers_email import send_email

logger = structlog.get_logger('inventree')


class InvenTreeSesameBackend(SesameModelBackend):
    """Sesame backend with Inven-Tree-tweaked features."""

    def authenticate(self, request, sesame, scope='', max_age=None):
        """Reject the logins if required settings of conditions are not met.

        Note: This signature must match the parent class exactly (do not use *args / **kwargs).
        django.contrib.auth.authenticate() inspects it to decide which backends accept the
        provided credentials - a catch-all signature means this backend is also called for
        username/password logins, which then raise a TypeError instead of failing cleanly.
        """
        if not settings.MAGIC_LINK_ENABLED:
            logger.warning('Magic login attempted while disabled')
            return None

        user = super().authenticate(
            request, sesame=sesame, scope=scope, max_age=max_age
        )

        if user is not None and is_mfa_enabled(user):
            logger.warning('Magic login refused for MFA-enabled user: %s', user.pk)
            return None

        return user


def send_simple_login_email(user, link):
    """Send an email with the login link to this user."""
    site_name = InvenTree.version.inventreeInstanceName()

    context = {'username': user.username, 'site_name': site_name, 'link': link}
    email_plaintext_message = render_to_string(
        'InvenTree/user_simple_login.txt', context
    )

    send_email(
        f'[{site_name}] ' + _('Log in to the app'),
        email_plaintext_message,
        [user.email],
        settings.DEFAULT_FROM_EMAIL,
    )


class GetSimpleLoginSerializer(serializers.Serializer):
    """Serializer for the simple login view."""

    email = serializers.CharField(label=_('Email'))


class GetSimpleLoginView(GenericAPIView):
    """View to send a simple login link."""

    permission_classes = ()
    serializer_class = GetSimpleLoginSerializer

    def post(self, request, *args, **kwargs):
        """Get the token for the current user or fail."""
        if settings.MAGIC_LINK_ENABLED is False:
            return Response({'status': 'error'}, status=403)

        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.email_submitted(email=serializer.data['email'])
        return Response({'status': 'ok'})

    def email_submitted(self, email):
        """Notify user about link."""
        user = self.get_user(email)
        if user is None:
            logger.warning('User email not found: %s', email)
            return
        link = self.create_link(user)
        send_simple_login_email(user, link)

    def get_user(self, email):
        """Find the user with this email address.

        If multiple users share the address, only the user who has verified it is returned.
        """
        try:
            return User.objects.get(email=email)
        except User.DoesNotExist:
            return None
        except User.MultipleObjectsReturned:
            # Note: allauth ensures that an address can only be verified by a single user
            verified = User.objects.filter(
                email=email,
                emailaddress__email__iexact=email,
                emailaddress__verified=True,
            ).distinct()

            if len(verified) == 1:
                return verified[0]

            logger.warning('Multiple users found with email: %s', email)
            return None

    def create_link(self, user):
        """Create a login link for this user."""
        link = build_trusted_absolute_uri(self.request, reverse('sesame-login'))
        link += sesame.utils.get_query_string(user)
        return link
