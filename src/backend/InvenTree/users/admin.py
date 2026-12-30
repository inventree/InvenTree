"""Admin classes for the 'users' app."""

import importlib

from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils.text import smart_split
from django.utils.translation import gettext_lazy as _

from common.admin_shared import NoEditAdminMixin
from users.models import ApiToken, Owner, RuleSet, TipResult
from users.permissions import can_modify_user
from users.ruleset import RULESET_CHOICES

User = get_user_model()


class SuperuserTargetAdminMixin:
    """Prevent non-superuser staff from accessing records which belong to a superuser account.

    Credential and identity records (API tokens, OAuth2 tokens, email addresses,
    MFA devices, linked social accounts, ...) are scoped to a particular user.
    A staff user with the *admin* role must not be able to create, view, modify
    or delete such a record for a superuser account, as that would allow
    them to take over (or lock out) the superuser account.

    This mirrors the restriction applied by can_modify_user() to the User admin.

    Attributes:
        superuser_target_field: Lookup path from the model to the "owning" user,
            e.g. 'user' or 'account__user'. The first component must be a ForeignKey.
    """

    superuser_target_field = 'user'

    def _target_fk_name(self) -> str:
        """Return the name of the ForeignKey field which leads to the target user."""
        return self.superuser_target_field.split('__')[0]

    def _target_user(self, obj):
        """Return the user account which owns the provided object (if any)."""
        target = obj

        for attr in self.superuser_target_field.split('__'):
            target = getattr(target, attr, None)

            if target is None:
                return None

        return target

    def _is_protected(self, request, obj) -> bool:
        """Return True if the requesting user may not access the provided object."""
        if obj is None:
            return False

        return not can_modify_user(request.user, self._target_user(obj))

    def get_queryset(self, request):
        """Hide records which belong to a superuser from non-superuser accounts."""
        queryset = super().get_queryset(request)

        if not request.user.is_superuser:
            queryset = queryset.exclude(**{
                f'{self.superuser_target_field}__is_superuser': True
            })

        return queryset

    def has_view_permission(self, request, obj=None):
        """Records which belong to a superuser can only be viewed by a superuser."""
        if self._is_protected(request, obj):
            return False

        return super().has_view_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        """Records which belong to a superuser can only be changed by a superuser."""
        if self._is_protected(request, obj):
            return False

        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        """Records which belong to a superuser can only be deleted by a superuser."""
        if self._is_protected(request, obj):
            return False

        return super().has_delete_permission(request, obj)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Prevent a non-superuser from assigning a record to a superuser account."""
        if db_field.name == self._target_fk_name() and not request.user.is_superuser:
            # Lookup path from the related model to the target user
            path = self.superuser_target_field.split('__')[1:]
            lookup = '__'.join([*path, 'is_superuser'])

            queryset = kwargs.get(
                'queryset', db_field.remote_field.model._default_manager.all()
            )
            kwargs['queryset'] = queryset.exclude(**{lookup: True})

        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        """Final check before saving: never save a record against a superuser account."""
        if self._is_protected(request, obj):
            raise PermissionDenied

        super().save_model(request, obj, form, change)


@admin.register(ApiToken)
class ApiTokenAdmin(SuperuserTargetAdminMixin, admin.ModelAdmin):
    """Admin class for the ApiToken model."""

    list_display = ('token', 'user', 'name', 'expiry', 'active')
    list_filter = ('user', 'revoked')
    search_fields = [
        'name',
        'user__username',
        'user__first_name',
        'user__last_name',
        'user__email',
    ]
    autocomplete_fields = ('user',)
    fields = (
        'token',
        'user',
        'name',
        'created',
        'last_seen',
        'revoked',
        'expiry',
        'metadata',
    )

    def get_fields(self, request, obj=None):
        """Return list of fields to display."""
        fields = ['token'] if obj else ['key']

        fields += [
            'user',
            'name',
            'created',
            'last_seen',
            'revoked',
            'expiry',
            'metadata',
        ]

        return fields

    def get_readonly_fields(self, request, obj=None):
        """Some fields are read-only after creation."""
        ro = ['created', 'last_seen']

        if obj:
            ro += ['token', 'user', 'expiry', 'name']

        return ro


class RuleSetInline(admin.TabularInline):
    """Class for displaying inline RuleSet data in the Group admin page."""

    model = RuleSet
    can_delete = False
    verbose_name = 'Ruleset'
    verbose_plural_name = 'Rulesets'
    fields = ['name', *list(RuleSet.RULE_OPTIONS)]
    readonly_fields = ['name']
    max_num = len(RULESET_CHOICES)
    min_num = 1
    extra = 0
    ordering = ['name']


class InvenTreeGroupAdminForm(forms.ModelForm):
    """Custom admin form for the Group model.

    Adds the ability for editing user membership directly in the group admin page.
    """

    class Meta:
        """Metaclass defines extra fields."""

        model = Group
        exclude = []
        fields = ['name', 'users']

    def __init__(self, *args, **kwargs):  # pragma: no cover
        """Populate the 'users' field with the users in the current group."""
        super().__init__(*args, **kwargs)

        if self.instance.pk:
            # Populate the users field with the current Group users.
            self.fields['users'].initial = self.instance.user_set.all()

    # Add the users field.
    users = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple('users', False),
        label=_('Users'),
        help_text=_('Select which users are assigned to this group'),
    )

    def save_m2m(self):  # pragma: no cover
        """Add the users to the Group."""
        self.instance.user_set.set(self.cleaned_data['users'])

    def save(self, *args, **kwargs):  # pragma: no cover
        """Custom save method for Group admin form."""
        # Default save
        instance = super().save()
        # Save many-to-many data
        self.save_m2m()
        return instance


class InvenTreeUserAdmin(UserAdmin):
    """Custom admin page for the User model.

    - Restrict user creation and editing to superuser accounts
    - Hides the "permissions" view as this is handled by RuleSets
    """

    list_display = (
        'username',
        'email',
        'first_name',
        'last_name',
        'is_staff',
        'last_login',
    )  # display last connection for each user in user admin panel.

    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        (_('Personal info'), {'fields': ('first_name', 'last_name', 'email')}),
        (
            _('Permissions'),
            {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups')},
        ),
        (_('Important dates'), {'fields': ('last_login', 'date_joined')}),
    )

    def get_readonly_fields(self, request, obj=None):
        """Make all fields read-only for non-superusers."""
        fields = super().get_readonly_fields(request, obj)

        if not request.user.is_superuser:
            fields += ('is_staff', 'is_superuser')

        return fields

    def has_change_permission(self, request, obj=None):
        """Only a superuser can modify a superuser account.

        This also covers the admin "change password" form for the user.
        """
        if obj is not None and not can_modify_user(request.user, obj):
            return False

        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        """Only a superuser can delete a superuser account."""
        if obj is not None and not can_modify_user(request.user, obj):
            return False

        return super().has_delete_permission(request, obj)


@admin.register(Owner)
class OwnerAdmin(admin.ModelAdmin):
    """Custom admin interface for the Owner model."""

    search_fields = ['name']
    ordering = ['owner_type', 'owner_id']

    def get_search_results(self, request, queryset, search_term):
        """Custom search implementation for Owner model.

        An Owner is a generic foreign key to either a User or a Group instance.
        Standard Django search_fields lookup fails because 'name' is a method,
        not a database field, on the Owner model.
        """
        # Call super with empty search term to avoid looking up non-existent 'name' field
        queryset, _ = super().get_search_results(request, queryset, '')

        if not search_term:
            return queryset, False

        user_type = ContentType.objects.get_for_model(User)
        group_type = ContentType.objects.get_for_model(Group)

        for bit in smart_split(search_term):
            if not bit:
                continue
            user_q = (
                Q(username__icontains=bit)
                | Q(first_name__icontains=bit)
                | Q(last_name__icontains=bit)
                | Q(email__icontains=bit)
            )
            matching_users = User.objects.filter(user_q).values_list('pk', flat=True)
            matching_groups = Group.objects.filter(name__icontains=bit).values_list(
                'pk', flat=True
            )

            bit_q = Q(owner_type=user_type, owner_id__in=matching_users) | Q(
                owner_type=group_type, owner_id__in=matching_groups
            )
            queryset = queryset.filter(bit_q)

        return queryset, True


@admin.register(TipResult)
class DataOutputAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Custom admin interface for the TipResult model."""


admin.site.unregister(User)
admin.site.register(User, InvenTreeUserAdmin)


def protect_superuser_records(model, target_field: str = 'user') -> None:
    """Re-register the admin class for a (third-party) model with SuperuserTargetAdminMixin.

    Arguments:
        model: The model class whose admin registration should be wrapped
        target_field: Lookup path from the model to the "owning" user account
    """
    if not admin.site.is_registered(model):
        return

    base = type(admin.site.get_model_admin(model))

    protected = type(
        f'SuperuserProtected{base.__name__}',
        (SuperuserTargetAdminMixin, base),
        {'superuser_target_field': target_field, '__module__': __name__},
    )

    admin.site.unregister(model)
    admin.site.register(model, protected)


def protect_third_party_admins() -> None:
    """Apply SuperuserTargetAdminMixin to third-party credential / identity models.

    These apps are listed after the InvenTree apps in INSTALLED_APPS,
    so their admin modules are imported here to ensure that they are registered first.
    """
    for module in [
        'allauth.account.admin',
        'allauth.mfa.admin',
        'allauth.socialaccount.admin',
        'django_otp.plugins.otp_static.admin',
        'django_otp.plugins.otp_totp.admin',
        'oauth2_provider.admin',
    ]:
        importlib.import_module(module)

    from allauth.account.models import EmailAddress, EmailConfirmation
    from allauth.mfa.models import Authenticator
    from allauth.socialaccount.models import SocialAccount, SocialToken
    from django_otp.plugins.otp_static.models import StaticDevice
    from django_otp.plugins.otp_totp.models import TOTPDevice
    from oauth2_provider.models import (
        get_access_token_model,
        get_application_model,
        get_grant_model,
        get_id_token_model,
        get_refresh_token_model,
    )

    # Email addresses (password reset, login by email)
    protect_superuser_records(EmailAddress)
    protect_superuser_records(EmailConfirmation, 'email_address__user')

    # SSO identities and provider tokens
    protect_superuser_records(SocialAccount)
    protect_superuser_records(SocialToken, 'account__user')

    # MFA devices
    protect_superuser_records(Authenticator)
    protect_superuser_records(TOTPDevice)
    protect_superuser_records(StaticDevice)

    # OAuth2 provider
    protect_superuser_records(get_application_model())
    protect_superuser_records(get_access_token_model())
    protect_superuser_records(get_refresh_token_model())
    protect_superuser_records(get_grant_model())
    protect_superuser_records(get_id_token_model())


protect_third_party_admins()
