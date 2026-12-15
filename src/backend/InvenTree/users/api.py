"""DRF API definition for the 'users' app."""

from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import password_changed, validate_password
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.urls import include, path
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic.base import RedirectView

import django_filters.rest_framework.filters as rest_filters
import structlog
from allauth.account.internal.flows.reauthentication import (
    did_recently_authenticate,
    get_reauthentication_flows,
)
from allauth.mfa.utils import is_mfa_enabled
from django_filters.rest_framework.filterset import FilterSet
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import exceptions, permissions, status
from rest_framework.generics import DestroyAPIView, GenericAPIView
from rest_framework.response import Response

import InvenTree.helpers
import InvenTree.permissions
import users.permissions
from InvenTree.fields import InvenTreeOutputOption, OutputConfiguration
from InvenTree.filters import SEARCH_ORDER_FILTER
from InvenTree.mixins import (
    CleanBase,
    ListAPI,
    ListCreateAPI,
    OutputOptionsMixin,
    RetrieveAPI,
    RetrieveUpdateAPI,
    RetrieveUpdateDestroyAPI,
    SerializerContextMixin,
    UpdateAPI,
)
from InvenTree.schema import exclude_from_schema
from InvenTree.settings import FRONTEND_URL_BASE
from users.models import (
    ApiToken,
    Owner,
    RuleSet,
    TipResult,
    UserProfile,
    check_email_warning,
)
from users.serializers import (
    ApiTokenSerializer,
    ExtendedUserSerializer,
    GetAuthTokenSerializer,
    GroupSerializer,
    MeUserSerializer,
    OwnerSerializer,
    RoleSerializer,
    RuleSetSerializer,
    TipResultSerializer,
    UserCreateSerializer,
    UserProfileSerializer,
    UserSetPasswordSerializer,
)

logger = structlog.get_logger('inventree')


class OwnerFilter(FilterSet):
    """filter set for OwnerList."""

    is_active = rest_filters.BooleanFilter(method='filter_is_active')

    class Meta:
        """Meta class for owner filter."""

        model = Owner
        fields = ['is_active']

    def filter_is_active(self, queryset, name, value):
        """Filter by active status."""
        if value is None:
            return queryset

        # Get ContentType for User model
        user_content_type = ContentType.objects.get_for_model(User)

        active_user_ids = list(
            User.objects.filter(is_active=value).values_list('pk', flat=True)
        )

        # Filter based on owner type
        q_filter = Q()

        # If owner_type is not 'user', include all
        q_filter |= ~Q(owner_type=user_content_type)

        # If owner_type is 'user', only include active/inactive users
        if active_user_ids:
            q_filter |= Q(owner_type=user_content_type, owner_id__in=active_user_ids)
        elif value is False:
            # If value is False and we want inactive users
            # Get all user IDs that are NOT in active_user_ids
            all_user_ids = list(User.objects.values_list('pk', flat=True))
            inactive_user_ids = [
                uid for uid in all_user_ids if uid not in active_user_ids
            ]
            if inactive_user_ids:
                q_filter |= Q(
                    owner_type=user_content_type, owner_id__in=inactive_user_ids
                )

        return queryset.filter(q_filter)


class OwnerList(ListAPI):
    """List API endpoint for Owner model.

    Cannot create a new Owner object via the API, but can view existing instances.
    """

    queryset = Owner.objects.all()
    serializer_class = OwnerSerializer
    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    filterset_class = OwnerFilter
    filter_backends = SEARCH_ORDER_FILTER

    def filter_queryset(self, queryset):
        """Implement text search for the "owner" model.

        Note that an "owner" can be either a group, or a user,
        so we cannot do a direct text search.

        A "hack" here is to post-process the queryset and simply
        remove any values which do not match.

        It is not necessarily "efficient" to do it this way,
        but until we determine a better way, this is what we have...
        """
        search_term = str(self.request.query_params.get('search', '')).lower()

        queryset = queryset.select_related('owner_type').prefetch_related('owner')
        queryset = super().filter_queryset(queryset)

        results = []

        for result in queryset.all():
            name = str(result.name()).lower().strip()
            search_match = True

            # Extract search term f
            if search_term:
                for entry in search_term.strip().split(' '):
                    if entry not in name:
                        search_match = False
                        break

            if not search_match:
                continue

            # If we get here, there is no reason *not* to include this result
            results.append(result)

        return results


class OwnerDetail(RetrieveAPI):
    """Detail API endpoint for Owner model.

    Cannot edit or delete
    """

    queryset = Owner.objects.all()
    serializer_class = OwnerSerializer
    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]


class RoleDetails(RetrieveAPI):
    """API endpoint which lists the available role permissions for the current user."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]
    serializer_class = RoleSerializer

    def get_object(self):
        """Overwritten to always return current user."""
        return self.request.user


class UserDetail(RetrieveUpdateDestroyAPI):
    """Detail endpoint for a single user.

    Permissions:
    - Staff users (who also have the 'admin' role) can perform write operations
    - Otherwise authenticated users have read-only access
    """

    queryset = User.objects.all()
    serializer_class = ExtendedUserSerializer
    permission_classes = [InvenTree.permissions.StaffRolePermissionOrReadOnly]

    def check_object_permissions(self, request, obj):
        """Prevent non-superuser accounts from modifying a superuser account.

        A staff user with the 'admin' role may edit other users, but must not be
        able to change (e.g. the email address), deactivate or delete a superuser.
        Otherwise they could take over the superuser account.
        """
        super().check_object_permissions(request, obj)

        if request.method in permissions.SAFE_METHODS:
            return

        if not users.permissions.can_modify_user(request.user, obj):
            raise exceptions.PermissionDenied(
                _('Only a superuser can modify a superuser account')
            )

    def perform_destroy(self, instance):
        """Override destroy method to ensure sessions are deleted first."""
        # Remove all sessions for this user
        if sessions := instance.usersession_set.all():
            for session in sessions:
                session.end()
            sessions.delete()
        # Normally delete the user
        return super().perform_destroy(instance)


class UserDetailSetPassword(UpdateAPI):
    """Allows superusers to set the password for a user."""

    queryset = User.objects.all()
    serializer_class = UserSetPasswordSerializer
    permission_classes = [InvenTree.permissions.IsSuperuserOrSuperScope]

    def get_object(self):
        """Return the user object for this endpoint."""
        return self.get_queryset().get(pk=self.kwargs['pk'])

    def perform_update(self, serializer):
        """Set the password for the user."""
        user: User = serializer.instance

        password: str = serializer.validated_data.get('password', None)
        overwrite: bool = serializer.validated_data.get('override_warning', False)

        if password:
            if not overwrite:
                try:
                    validate_password(password=password, user=user)
                except ValidationError as e:
                    raise exceptions.ValidationError({'password': str(e)})

            user.set_password(password)
            password_changed(password=password, user=user)
            user.save()


class MeUserDetail(RetrieveUpdateAPI, UserDetail):
    """Detail endpoint for current user.

    Permissions:
    - User can edit their own details via this endpoint
    - Only a subset of fields are available here
    """

    serializer_class = MeUserSerializer
    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]

    rolemap = {'POST': 'view', 'PUT': 'view', 'PATCH': 'view'}

    # Prevent 'delete' operations on this endpoint
    http_method_names = ['get', 'put', 'patch', 'head', 'options', 'trace']

    def get_object(self):
        """Always return the current user object."""
        return self.request.user

    def get_permission_model(self):
        """Return the model for the permission check.

        Note that for this endpoint, the current user can *always* edit their own details.
        """
        return None

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='roles',
                type=bool,
                location=OpenApiParameter.QUERY,
                description='Include the roles and permissions associated with the current user in the response',
            )
        ]
    )
    def get(self, request, *args, **kwargs):
        """Retrieve details for the current user.

        Pass '?roles=true' to also include the user's roles and permissions
        (previously only available via the separate '/user/me/roles/' endpoint).
        """
        return super().get(request, *args, **kwargs)


class UserList(ListCreateAPI):
    """List endpoint for detail on all users.

    Permissions:
    - Staff users (who also have the 'admin' role) can perform write operations
    - Otherwise authenticated users have read-only access
    """

    queryset = User.objects.all().prefetch_related('groups')
    serializer_class = UserCreateSerializer

    # User must have the right role, AND be a staff user, else read-only
    permission_classes = [InvenTree.permissions.StaffRolePermissionOrReadOnly]

    filter_backends = SEARCH_ORDER_FILTER

    search_fields = ['first_name', 'last_name', 'username', 'email']

    ordering_fields = [
        'email',
        'username',
        'first_name',
        'last_name',
        'is_staff',
        'is_superuser',
        'is_active',
    ]

    filterset_fields = ['is_staff', 'is_active', 'is_superuser']


class GroupMixin(SerializerContextMixin):
    """Mixin for Group API endpoints to add permissions filter.

    Permissions:
    - Staff users (who also have the 'admin' role) can perform write operations
    - Otherwise authenticated users have read-only access
    """

    queryset = Group.objects.all()
    serializer_class = GroupSerializer
    permission_classes = [InvenTree.permissions.StaffRolePermissionOrReadOnly]


class GroupOutputOptions(OutputConfiguration):
    """Holds all available output options for Group views."""

    OPTIONS = [
        InvenTreeOutputOption('user_detail', description='Include user details'),
        InvenTreeOutputOption(
            'permission_detail', description='Include permission details'
        ),
        InvenTreeOutputOption(
            'role_detail', description='Include role details', default=True
        ),
    ]


class GroupDetail(GroupMixin, OutputOptionsMixin, RetrieveUpdateDestroyAPI):
    """Detail endpoint for a particular auth group."""

    output_options = GroupOutputOptions


class GroupList(GroupMixin, OutputOptionsMixin, ListCreateAPI):
    """List endpoint for all auth groups."""

    output_options = GroupOutputOptions
    filter_backends = SEARCH_ORDER_FILTER
    search_fields = ['name']
    ordering_fields = ['name']


class RuleSetMixin:
    """Mixin for RuleSet API endpoints."""

    queryset = RuleSet.objects.all()
    serializer_class = RuleSetSerializer
    permission_classes = [InvenTree.permissions.StaffRolePermissionOrReadOnly]


class RuleSetList(RuleSetMixin, ListAPI):
    """List endpoint for all RuleSet instances."""

    filter_backends = SEARCH_ORDER_FILTER

    search_fields = ['name']
    ordering_fields = ['name']
    filterset_fields = ['group', 'name']


class RuleSetDetail(RuleSetMixin, RetrieveUpdateDestroyAPI):
    """Detail endpoint for a particular RuleSet instance."""


def check_token_reauthentication(request) -> Response | None:
    """Check that a user is allowed to be issued a new API token.

    If the user has MFA enabled, they must have recently (re)authenticated
    before a new token can be issued. Otherwise a stolen (or aged) session
    could be converted into a long-lived API token without the second factor.

    This check must be applied to *every* API endpoint which issues new tokens.

    Returns:
        None if the user may be issued a token, or a 401 response
        describing the required reauthentication flows.
    """
    user = request.user

    if is_mfa_enabled(user) and not did_recently_authenticate(request):
        return Response(
            {
                'id': 'reauthentication_required',
                'detail': _('Reauthentication is required to generate a token'),
                'data': {'flows': get_reauthentication_flows(user)},
            },
            status=status.HTTP_401_UNAUTHORIZED,
        )

    return None


class GetAuthToken(GenericAPIView):
    """Return authentication token for an authenticated user."""

    permission_classes = [InvenTree.permissions.IsAuthenticatedNotOAuth2]
    serializer_class = GetAuthTokenSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='name',
                type=str,
                location=OpenApiParameter.QUERY,
                description='Name of the token',
            )
        ],
        responses={200: OpenApiResponse(response=GetAuthTokenSerializer())},
    )
    def get(self, request, *args, **kwargs):
        """Return an API token if the user is authenticated.

        - If the user already has a matching token, delete it and create a new one
        - Existing tokens are *never* exposed again via the API
        - Once the token is provided, it can be used for auth until it expires
        """
        user = request.user
        name = request.query_params.get('name', '')

        if not user.is_authenticated:
            raise exceptions.NotAuthenticated()  # pragma: no cover

        if reauth_response := check_token_reauthentication(request):
            return reauth_response

        name = ApiToken.sanitize_name(name)

        today = InvenTree.helpers.current_date()
        reissue_token = request.resolver_match.url_name == 'api-token'

        token = ApiToken.objects.filter(
            user=user, name=name, revoked=False, expiry__gte=today
        ).first()

        if token and reissue_token:
            token.revoked = True
            token.revoked_by = user
            token.revocation_reason = (
                're-issued due to new token request to API with same name'
            )
            token.save(update_fields=['revoked', 'revoked_by', 'revocation_reason'])

        if not token or reissue_token:
            # User is authenticated, and requesting a token against the provided name.
            token = ApiToken.objects.create(user=user, name=name, issued_by=user)

            logger.info(
                "Created new API token for user '%s' (name='%s')", user.username, name
            )

        if token.token_version == 2 and token.hmac_digest and not token._raw_secret:
            raise exceptions.ValidationError(
                'Token is not newly created.'
            )  # pragma: no cover

        # Add some metadata about the request
        token.set_metadata('user_agent', request.headers.get('user-agent', ''))
        token.set_metadata('remote_addr', request.META.get('REMOTE_ADDR', ''))
        token.set_metadata('remote_host', request.META.get('REMOTE_HOST', ''))
        token.set_metadata('remote_user', request.META.get('REMOTE_USER', ''))
        token.set_metadata('server_name', request.META.get('SERVER_NAME', ''))
        token.set_metadata('server_port', request.META.get('SERVER_PORT', ''))

        data = {
            'token': token.token if token.token_version == 2 else token.key,
            'name': token.name,
            'expiry': token.expiry,
        }

        if warning := check_email_warning():
            data['warning'] = warning

        return Response(data)


class TokenMixin:
    """Mixin for API token endpoints."""

    permission_classes = (InvenTree.permissions.IsAuthenticatedNotOAuth2,)
    serializer_class = ApiTokenSerializer

    def get_queryset(self):
        """Only return data for current user."""
        if self.request.user.is_superuser and self.request.query_params.get(
            'all_users', False
        ):
            return ApiToken.objects.all()
        return ApiToken.objects.filter(user=self.request.user)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='all_users',
                type=bool,
                location=OpenApiParameter.QUERY,
                description='Display tokens for all users (superuser only)',
            )
        ]
    )
    def get(self, request, *args, **kwargs):
        """Details for a user token."""
        return super().get(request, *args, **kwargs)


class TokenListView(TokenMixin, ListCreateAPI):
    """List of user tokens for current user."""

    filter_backends = SEARCH_ORDER_FILTER
    search_fields = [
        'name',
        'user__username',
        'user__first_name',
        'user__last_name',
        'user__email',
        'revocation_reason',
    ]
    ordering_fields = [
        'created',
        'expiry',
        'last_seen',
        'user',
        'name',
        'revoked',
        'revoked_by',
        'issued_by',
        'token_version',
        'revocation_reason',
    ]
    filterset_fields = ['revoked', 'user', 'issued_by', 'revoked_by']
    queryset = ApiToken.objects.none()

    def perform_create(self, serializer):
        """Save the new token and keep the secret (only available immediately after creation)."""
        serializer.save(issued_by=self.request.user)
        self._created_token = serializer.instance

    def create(self, request, *args, **kwargs):
        """Create token and show key to user."""
        if reauth_response := check_token_reauthentication(request):
            return reauth_response

        resp = super().create(request, *args, **kwargs)
        resp.data['token'] = self._created_token.token

        if warning := check_email_warning():
            resp.data['warning'] = warning

        return resp

    def get(self, request, *args, **kwargs):
        """List of user tokens for current user."""
        return super().get(request, *args, **kwargs)


class TokenDetailView(CleanBase, TokenMixin, DestroyAPIView, RetrieveAPI):
    """Details for a user token."""

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='revocation_reason',
                type=str,
                description='Reason for revoking the token.',
                default='',
            )
        ]
    )
    def delete(self, request, *args, **kwargs):
        """Revoke this specific user token."""
        return super().delete(request, *args, **kwargs)

    def perform_destroy(self, instance):
        """Revoke token."""
        # Do not overwrite the record of an earlier revocation
        if instance.revoked:
            return

        instance.revoked = True
        instance.revoked_by = self.request.user
        request_data = getattr(self.request, 'data', {})
        instance.revocation_reason = self.clean_string(
            'revocation_reason', str(request_data.get('revocation_reason', ''))
        )
        instance.save(update_fields=['revoked', 'revoked_by', 'revocation_reason'])


class LoginRedirect(RedirectView):
    """Redirect to the correct starting page after backend login."""

    def get_redirect_url(self, *args, **kwargs):
        """Return the URL to redirect to."""
        return f'/{FRONTEND_URL_BASE}/logged-in/'


class UserProfileDetail(RetrieveUpdateAPI):
    """Detail endpoint for the user profile.

    Permissions:
    - Any authenticated user has write access against this endpoint
    - The endpoint always returns the profile associated with the current user
    """

    queryset = UserProfile.objects.all()
    serializer_class = UserProfileSerializer
    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]

    def get_object(self):
        """Return the profile of the current user."""
        return self.request.user.profile


class TipResultDetail(RetrieveUpdateAPI):
    """Detail endpoint for tip result manipulation."""

    queryset = TipResult.objects.all()
    serializer_class = TipResultSerializer
    permission_classes = [InvenTree.permissions.IsAuthenticatedOrReadScope]

    def get_queryset(self):
        """Limit retrieval and updates to results owned by the current user."""
        TipResult.backfill(self.request.user)
        return super().get_queryset().filter(user=self.request.user)


user_urls = [
    # Legacy endpoints (to avoid breaking existing API clients)
    # TODO @matmair - remove these legacy endpoints in the next breaking release
    path(
        'roles/',
        exclude_from_schema(RoleDetails, '/api/user/me/roles/').as_view(),
        name='api-user-roles_legacy',
    ),
    path(
        'token/',
        ensure_csrf_cookie(
            exclude_from_schema(GetAuthToken, '/api/user/me/token/').as_view()
        ),
        name='api-token_legacy',
    ),
    path(
        'profile/',
        exclude_from_schema(UserProfileDetail, '/api/user/me/profile/').as_view(),
        name='api-user-profile_legacy',
    ),
    # Individual user endpoints
    path(
        'me/',
        include([
            path('profile/', UserProfileDetail.as_view(), name='api-user-profile'),
            path('roles/', RoleDetails.as_view(), name='api-user-roles'),
            path(
                'token/', ensure_csrf_cookie(GetAuthToken.as_view()), name='api-token'
            ),
            path('tips/<int:pk>/', TipResultDetail.as_view(), name='api-user-tip'),
            path('', MeUserDetail.as_view(), name='api-user-me'),
        ]),
    ),
    # User related endpoints
    path(
        'tokens/',
        include([
            path('<int:pk>/', TokenDetailView.as_view(), name='api-token-detail'),
            path('', TokenListView.as_view(), name='api-token-list'),
        ]),
    ),
    path(
        'owner/',
        include([
            path('<int:pk>/', OwnerDetail.as_view(), name='api-owner-detail'),
            path('', OwnerList.as_view(), name='api-owner-list'),
        ]),
    ),
    path(
        'group/',
        include([
            path('<int:pk>/', GroupDetail.as_view(), name='api-group-detail'),
            path('', GroupList.as_view(), name='api-group-list'),
        ]),
    ),
    path(
        'ruleset/',
        include([
            path('<int:pk>/', RuleSetDetail.as_view(), name='api-ruleset-detail'),
            path('', RuleSetList.as_view(), name='api-ruleset-list'),
        ]),
    ),
    path(
        '<int:pk>/',
        include([
            path(
                'set-password/',
                UserDetailSetPassword.as_view(),
                name='api-user-set-password',
            ),
            path('', UserDetail.as_view(), name='api-user-detail'),
        ]),
    ),
    path('', UserList.as_view(), name='api-user-list'),
]
