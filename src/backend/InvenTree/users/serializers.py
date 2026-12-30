"""DRF API serializers for the 'users' app."""

import secrets
import string

from django.contrib.auth.models import Group, Permission, User
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

import InvenTree.helpers
from common.locales import (
    RegionalLocaleInfo,
    get_regional_locale_info,
    normalize_locale,
)
from InvenTree.serializers import (
    FilterableSerializerMixin,
    InvenTreeModelSerializer,
    OptionalField,
)

from .models import (
    ApiToken,
    Owner,
    RuleSet,
    TipResult,
    UserProfile,
    default_token_expiry,
)
from .permissions import check_user_role, get_model_permission_key, prefetch_rule_sets
from .ruleset import RULESET_CHOICES, RULESET_PERMISSIONS, RuleSetEnum


class OwnerSerializer(InvenTreeModelSerializer):
    """Serializer for an "Owner" (either a "user" or a "group")."""

    class Meta:
        """Metaclass defines serializer fields."""

        model = Owner
        fields = ['pk', 'owner_id', 'owner_model', 'name', 'label']

    name = serializers.CharField(read_only=True)
    owner_model = serializers.CharField(read_only=True, source='owner._meta.model_name')

    label = serializers.CharField(read_only=True)


class RuleSetSerializer(InvenTreeModelSerializer):
    """Serializer for a RuleSet."""

    class Meta:
        """Metaclass defines serializer fields."""

        model = RuleSet
        fields = [
            'pk',
            'name',
            'label',
            'group',
            'can_view',
            'can_add',
            'can_change',
            'can_delete',
        ]
        read_only_fields = ['pk', 'name', 'label', 'group']


class RoleSerializer(InvenTreeModelSerializer):
    """Serializer for a roles associated with a given user."""

    class Meta:
        """Metaclass options."""

        model = User
        fields = [
            'user',
            'username',
            'roles',
            'permissions',
            'is_staff',
            'is_superuser',
        ]

    user = serializers.IntegerField(source='pk')
    roles = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField(allow_null=True)

    def get_roles(self, user: User) -> dict:
        """Roles associated with the user."""
        return get_user_roles(user)

    def get_permissions(self, user: User) -> dict:
        """Permissions associated with the user."""
        return get_user_permissions(user)


def get_user_roles(user: User) -> dict:
    """Return a dict of the roles associated with the given user."""
    roles = {}

    # Cache the 'groups' queryset for the user
    groups = prefetch_rule_sets(user)

    for ruleset in RULESET_CHOICES:
        role, _text = ruleset

        permissions = []

        for permission in RULESET_PERMISSIONS:
            if check_user_role(user, role, permission, groups=groups):
                permissions.append(permission)

        if len(permissions) > 0:
            roles[role] = permissions
        else:
            roles[role] = None  # pragma: no cover

    return roles


def get_user_permissions(user: User) -> dict:
    """Return a dict of the permissions associated with the given user."""
    if user.is_superuser:
        permissions = Permission.objects.all()
    else:
        permissions = Permission.objects.filter(
            Q(user=user) | Q(group__user=user)
        ).distinct()

    return generate_permission_dict(permissions)


def generate_permission_dict(permissions) -> dict:
    """Generate a dictionary of permissions for a given set of permissions.

    Arguments:
        permissions: A queryset of Permission objects

    Returns:
        A dict which maps each model to a list of actions (e.g. {'partcategory': ['view', 'add']})

    Models provided by plugins are identified by their full label (including plugin applabel)
    """
    perms = {}

    for permission in permissions.select_related('content_type'):
        content_type = permission.content_type

        # Note: A custom permission may have any codename, which does not necessarily include the model name
        action = permission.codename.removesuffix(f'_{content_type.model}')

        key = get_model_permission_key(content_type.app_label, content_type.model)
        perms.setdefault(key, []).append(action)

    return perms


class GetAuthTokenSerializer(serializers.Serializer):
    """Serializer for the GetAuthToken API endpoint."""

    class Meta:
        """Meta options for GetAuthTokenSerializer."""

        model = ApiToken
        fields = ['token', 'name', 'expiry', 'warning']

    token = serializers.CharField(read_only=True)
    name = serializers.CharField()
    expiry = serializers.DateField(read_only=True)
    warning = serializers.CharField(read_only=True, required=False)


class BriefUserProfileSerializer(InvenTreeModelSerializer):
    """Brief serializer for the UserProfile model."""

    class Meta:
        """Meta options for BriefUserProfileSerializer."""

        model = UserProfile
        fields = [
            'displayname',
            'position',
            'status',
            'location',
            'active',
            'contact',
            'type',
            'organisation',
            'primary_group',
        ]


class UserProfileSerializer(BriefUserProfileSerializer):
    """Serializer for the UserProfile model."""

    regional_locale_info = serializers.SerializerMethodField()

    def get_regional_locale_info(self, obj) -> RegionalLocaleInfo:
        """Return the resolved preference and its calendar conventions."""
        return get_regional_locale_info(obj.user)

    def validate_regional_locale(self, value):
        """Accept canonical tags and underscore aliases without a large choice enum."""
        return normalize_locale(value) if value is not None else None

    class Meta(BriefUserProfileSerializer.Meta):
        """Meta options for UserProfileSerializer."""

        fields = [
            'language',
            'regional_locale',
            'regional_locale_info',
            'theme',
            'widgets',
            *BriefUserProfileSerializer.Meta.fields,
        ]


class TipResultSerializer(InvenTreeModelSerializer):
    """Serializer for the TipResult model."""

    class Meta:
        """Meta options for TipResultSerializer."""

        model = TipResult
        fields = ['pk', 'tip_id', 'shown', 'finished', 'updated']
        read_only_fields = ['pk', 'tip_id', 'updated']


class UserSerializer(InvenTreeModelSerializer):
    """Serializer for a User."""

    class Meta:
        """Metaclass defines serializer fields."""

        model = User
        fields = ['pk', 'username', 'first_name', 'last_name', 'email']
        read_only_fields = ['username', 'email']

    username = serializers.CharField(label=_('Username'), help_text=_('Username'))

    first_name = serializers.CharField(
        label=_('First Name'), help_text=_('First name of the user'), allow_blank=True
    )

    last_name = serializers.CharField(
        label=_('Last Name'), help_text=_('Last name of the user'), allow_blank=True
    )

    email = serializers.EmailField(
        label=_('Email'), help_text=_('Email address of the user'), allow_blank=True
    )


class ApiTokenSerializer(InvenTreeModelSerializer):
    """Serializer for the ApiToken model."""

    in_use = serializers.SerializerMethodField(read_only=True)
    user = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), required=False
    )

    def get_in_use(self, token: ApiToken) -> bool:
        """Return True if the token is currently used to call the endpoint."""
        from InvenTree.middleware import get_token_from_request

        request = self.context.get('request')
        rq_token = get_token_from_request(request)
        return token.match(rq_token)

    class Meta:
        """Meta options for ApiTokenSerializer."""

        model = ApiToken
        fields = [
            'created',
            'expiry',
            'id',
            'last_seen',
            'name',
            'token',
            'active',
            'revoked',
            'user',
            'user_detail',
            'in_use',
            'revoked_by',
            'revoked_by_detail',
            'issued_by',
            'issued_by_detail',
            'token_version',
            'revocation_reason',
            'warning',
        ]
        read_only_fields = [
            'last_seen',
            'revoked',
            'revoked_by',
            'issued_by',
            'token_version',
            'revocation_reason',
            'warning',
        ]

    def validate_expiry(self, expiry):
        """Ensure that the expiry date is within the allowed token lifetime."""
        if expiry < InvenTree.helpers.current_date():
            raise serializers.ValidationError(_('Expiry date cannot be in the past'))

        if expiry > default_token_expiry():
            raise serializers.ValidationError(
                _('Expiry date cannot be more than 365 days in the future')
            )

        return expiry

    def validate(self, data):
        """Validate the data for the serializer."""
        request_user = self.context['request'].user
        if not request_user:
            raise serializers.ValidationError(
                _('User must be authenticated')
            )  # pragma: no cover

        if 'user' not in data:
            data['user'] = request_user

        # Only superusers can create tokens for other users
        if data['user'] != request_user and not request_user.is_superuser:
            raise serializers.ValidationError(
                _('Only a superuser can create a token for another user')
            )

        return super().validate(data)

    user_detail = UserSerializer(source='user', read_only=True)
    revoked_by_detail = UserSerializer(
        source='revoked_by', read_only=True, allow_null=True
    )
    issued_by_detail = UserSerializer(
        source='issued_by', read_only=True, allow_null=True
    )
    warning = serializers.CharField(read_only=True, allow_null=True)


class GroupSerializer(FilterableSerializerMixin, InvenTreeModelSerializer):
    """Serializer for a 'Group'."""

    class Meta:
        """Metaclass defines serializer fields."""

        model = Group
        fields = ['pk', 'name', 'permissions', 'roles', 'users']

    permissions = OptionalField(
        serializer_class=serializers.SerializerMethodField,
        serializer_kwargs={'allow_null': True, 'read_only': True},
        filter_name='permission_detail',
    )

    def get_permissions(self, group: Group) -> dict:
        """Return a list of permissions associated with the group."""
        return generate_permission_dict(group.permissions.all())

    roles = OptionalField(
        serializer_class=RuleSetSerializer,
        serializer_kwargs={
            'source': 'rule_sets',
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        filter_name='role_detail',
        prefetch_fields=['rule_sets'],
    )

    users = OptionalField(
        serializer_class=UserSerializer,
        serializer_kwargs={
            'source': 'user_set',
            'many': True,
            'read_only': True,
            'allow_null': True,
        },
        filter_name='user_detail',
        prefetch_fields=['user_set'],
    )


class ExtendedUserSerializer(UserSerializer):
    """Serializer for a User with a bit more info."""

    # from users.serializers import GroupSerializer

    class Meta(UserSerializer.Meta):
        """Metaclass defines serializer fields."""

        fields = [
            *UserSerializer.Meta.fields,
            'groups',
            'group_ids',
            'is_staff',
            'is_superuser',
            'is_active',
            'profile',
            'tips',
        ]

        read_only_fields = [*UserSerializer.Meta.read_only_fields, 'groups', 'tips']

    # 'group_ids' is a write-only serializer field which does not exist on the model
    SKIP_CREATE_FIELDS = ['group_ids']

    groups = GroupSerializer(many=True, read_only=True)

    # Write-only field, for updating the groups associated with the user
    group_ids = serializers.PrimaryKeyRelatedField(
        queryset=Group.objects.all(), many=True, write_only=True, required=False
    )

    is_staff = serializers.BooleanField(
        label=_('Administrator'),
        help_text=_('Does this user have administrative permissions'),
        required=False,
    )

    is_superuser = serializers.BooleanField(
        label=_('Superuser'), help_text=_('Is this user a superuser'), required=False
    )

    is_active = serializers.BooleanField(
        label=_('Active'), help_text=_('Is this user account active'), required=False
    )

    profile = BriefUserProfileSerializer(many=False, read_only=True)

    tips = serializers.SerializerMethodField()

    def get_tips(self, user: User) -> list[dict]:
        """Return the user's known tip results, creating missing records first."""
        TipResult.backfill(user)
        return TipResultSerializer(
            user.tip_results.all(), many=True, context=self.context
        ).data

    def validate_is_superuser(self, value):
        """Only a superuser account can adjust this value!"""
        request_user = self.context['request'].user

        if 'is_superuser' in self.context['request'].data:
            if not request_user.is_superuser:
                raise PermissionDenied({
                    'is_superuser': _('Only a superuser can adjust this field')
                })

        return value

    def validate_email(self, value):
        """Ensure that the email address is not already in use by another user.

        Email-based flows (password reset, login link) look users up by email,
        and fail silently if more than one user has the same address.
        """
        if not value:
            return value

        from allauth.account.models import EmailAddress

        users = User.objects.filter(email__iexact=value)
        addresses = EmailAddress.objects.filter(email__iexact=value)

        # Ignore addresses which already belong to the user being updated
        if self.instance is not None:
            users = users.exclude(pk=self.instance.pk)
            addresses = addresses.exclude(user=self.instance)

        if users.exists() or addresses.exists():
            raise serializers.ValidationError(
                _('A user with this email address already exists')
            )

        return value

    def update(self, instance, validated_data):
        """Update the user instance with the provided data."""
        # Update the groups associated with the user
        groups = validated_data.pop('group_ids', None)

        instance = super().update(instance, validated_data)

        if groups is not None:
            instance.groups.set(groups)

        return instance


class UserSetPasswordSerializer(serializers.Serializer):
    """Serializer for setting a password for a user."""

    class Meta:
        """Meta options for UserSetPasswordSerializer."""

        model = User
        fields = ['password', 'override_warning']

    password = serializers.CharField(
        label=_('Password'),
        help_text=_('Password for the user'),
        write_only=True,
        required=True,
        style={'input_type': 'password'},
    )
    override_warning = serializers.BooleanField(
        label=_('Override warning'),
        help_text=_('Override the warning about password rules'),
        write_only=True,
        required=False,
    )


class MeUserSerializer(FilterableSerializerMixin, ExtendedUserSerializer):
    """API serializer specifically for the 'me' endpoint."""

    class Meta(ExtendedUserSerializer.Meta):
        """Metaclass options.

        Extends the ExtendedUserSerializer.Meta options,
        but ensures that certain fields are read-only.
        """

        # Remove the 'group_ids' field, as this is not relevant for the 'me' endpoint
        fields = [
            *(f for f in ExtendedUserSerializer.Meta.fields if f != 'group_ids'),
            'roles',
            'permissions',
            'tips',
        ]

        read_only_fields = [
            *ExtendedUserSerializer.Meta.read_only_fields,
            'is_active',
            'is_staff',
            'is_superuser',
        ]

    profile = UserProfileSerializer(many=False, read_only=True)

    # Roles and permissions are only computed (and included) when the
    # request explicitly asks for them via '?roles=true' - they require
    # extra queries, and most callers of this endpoint only want basic
    # user details. Shares a filter_name so both come back together, since
    # they were previously served as a single '/user/me/roles/' response.
    roles = OptionalField(
        serializer_class=serializers.SerializerMethodField,
        serializer_kwargs={'allow_null': True, 'read_only': True},
        filter_name='roles',
    )

    permissions = OptionalField(
        serializer_class=serializers.SerializerMethodField,
        serializer_kwargs={'allow_null': True, 'read_only': True},
        filter_name='roles',
    )

    def get_roles(self, user: User) -> dict:
        """Roles associated with the user."""
        return get_user_roles(user)

    def get_permissions(self, user: User) -> dict:
        """Permissions associated with the user."""
        return get_user_permissions(user)

    # Redefine the fields from ExtendedUserSerializer, to ensure they are marked as read-only.
    # Note: Meta.read_only_fields has no effect on explicitly declared fields.

    # Username is used as the identity key by LDAP / remote-user login,
    # so a user must not be able to change their own username.
    username = serializers.CharField(
        label=_('Username'), help_text=_('Username'), read_only=True
    )

    # Email changes must not bypass email verification or the uniqueness checks
    # relied upon by email-based flows (password reset, login link)
    email = serializers.EmailField(
        label=_('Email'), help_text=_('Email address of the user'), read_only=True
    )

    is_staff = serializers.BooleanField(
        label=_('Staff'),
        help_text=_('Does this user have staff permissions'),
        required=False,
        read_only=True,
    )

    is_superuser = serializers.BooleanField(
        label=_('Superuser'),
        help_text=_('Is this user a superuser'),
        required=False,
        read_only=True,
    )

    is_active = serializers.BooleanField(
        label=_('Active'),
        help_text=_('Is this user account active'),
        required=False,
        read_only=True,
    )


def make_random_password(length=14):
    """Generate a random password of given length."""
    alphabet = string.ascii_letters + string.digits
    while True:
        password = ''.join(secrets.choice(alphabet) for i in range(length))
        if (
            any(c.islower() for c in password)
            and any(c.isupper() for c in password)
            and sum(c.isdigit() for c in password) >= 3
        ):
            break
    return password


class UserCreateSerializer(ExtendedUserSerializer):
    """Serializer for creating a new User."""

    class Meta(ExtendedUserSerializer.Meta):
        """Metaclass options for the UserCreateSerializer."""

        # Prevent creation of users with superuser or staff permissions
        read_only_fields = ['groups', 'is_staff', 'is_superuser']

    def validate(self, attrs):
        """Expanded valiadation for auth."""
        user = self.context['request'].user

        # Check that the user trying to create a new user is a superuser
        if not user.is_staff or not check_user_role(user, RuleSetEnum.ADMIN, 'add'):
            raise serializers.ValidationError(  # pragma: no cover # Handled by permissions already
                _('You do not have permission to create users')
            )

        # Note: duplicate email addresses are rejected by ExtendedUserSerializer.validate_email

        # Generate a random password
        password = make_random_password(length=14)
        attrs.update({'password': password})
        return super().validate(attrs)

    def create(self, validated_data):
        """Send an e email to the user after creation."""
        from allauth.account.models import EmailAddress

        from InvenTree.helpers_model import get_base_url
        from InvenTree.tasks import email_user, offload_task

        base_url = get_base_url()

        # Extract the groups to assign to the new user
        groups = validated_data.pop('group_ids', None)

        instance = super().create(validated_data)

        if groups is not None:
            instance.groups.set(groups)

        # Create the EmailAddress entry for the user
        if instance.email:
            EmailAddress.objects.create(
                user=instance, email=instance.email, primary=True, verified=False
            )

        # Make sure the user cannot login until they have set a password
        instance.set_unusable_password()
        instance.save(update_fields=['password'])

        message = (
            _('Your account has been created.')
            + '\n\n'
            + _('Please use the password reset function to login')
        )

        if base_url:
            message += f'\n\nURL: {base_url}'

        subject = _('Welcome to InvenTree')

        # Send the user an onboarding email (from current site)
        offload_task(
            email_user, instance.pk, str(subject), str(message), force_async=True
        )

        return instance
