"""Admin classes for the 'users' app."""

from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils.text import smart_split
from django.utils.translation import gettext_lazy as _

from common.admin_shared import NoEditAdminMixin
from users.models import ApiToken, Owner, RuleSet, TipResult
from users.permissions import can_modify_user
from users.ruleset import RULESET_CHOICES

User = get_user_model()


@admin.register(ApiToken)
class ApiTokenAdmin(admin.ModelAdmin):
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
