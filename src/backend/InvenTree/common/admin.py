"""Admin for the common app."""

from django.contrib import admin

import common.models
import common.validators
from common.admin_shared import (
    NoEditAdminMixin,
    ReadOnlyAdminMixin,
    SuperuserOnlyAdminMixin,
)


@admin.register(common.models.ParameterTemplate)
class ParameterTemplateAdmin(admin.ModelAdmin):
    """Admin interface for ParameterTemplate objects."""

    list_display = ('name', 'description', 'model_type', 'units', 'unique')
    search_fields = ('name', 'description')


@admin.register(common.models.Parameter)
class ParameterAdmin(admin.ModelAdmin):
    """Admin interface for Parameter objects."""

    list_display = (
        'template',
        'model_type',
        'model_id',
        'data',
        'updated',
        'updated_by',
    )

    autocomplete_fields = ('template', 'updated_by')
    list_filter = ('template', 'model_type', 'updated_by')
    search_fields = ('template__name', 'data', 'note')


class SelectionListEntryInlineAdmin(admin.StackedInline):
    """Inline admin class for the SelectionListEntry model."""

    model = common.models.SelectionListEntry
    extra = 0


@admin.register(common.models.SelectionList)
class SelectionListAdmin(admin.ModelAdmin):
    """Admin interface for SelectionList objects."""

    list_display = ('name', 'description', 'active', 'locked')
    search_fields = ('name', 'description')
    list_filter = ('active', 'locked')

    inlines = [SelectionListEntryInlineAdmin]


@admin.register(common.models.Note)
class NoteAdmin(admin.ModelAdmin):
    """Admin interface for Note objects."""

    list_display = ('title', 'template', 'model_type', 'model_id', 'primary')
    list_filter = ('template', 'model_type')
    search_fields = ('title', 'description', 'content')


@admin.register(common.models.Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    """Admin interface for Attachment objects."""

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        """Provide custom choices for 'model_type' field."""
        if db_field.name == 'model_type':
            db_field.choices = common.validators.attachment_model_options()

        return super().formfield_for_dbfield(db_field, request, **kwargs)

    list_display = (
        'model_type',
        'model_id',
        'attachment',
        'link',
        'upload_user',
        'upload_date',
    )

    list_filter = ['model_type', 'upload_user']

    readonly_fields = ['file_size', 'upload_date', 'upload_user']

    search_fields = ('comment', 'link', 'upload_user__username')

    autocomplete_fields = ('upload_user',)


@admin.register(common.models.DataOutput)
class DataOutputAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Admin interface for DataOutput objects - view and delete only."""

    list_display = ('user', 'created', 'output_type', 'output')

    list_filter = ('user', 'output_type')

    search_fields = (
        'output_type',
        'output',
        'user__username',
        'user__first_name',
        'user__last_name',
    )

    autocomplete_fields = ('user',)


@admin.register(common.models.BarcodeScanResult)
class BarcodeScanResultAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Admin interface for BarcodeScanResult objects - read-only audit log."""

    list_display = ('data', 'timestamp', 'user', 'endpoint', 'result')

    list_filter = ('user', 'endpoint', 'result')

    search_fields = ('data', 'endpoint', 'result', 'user__username')

    autocomplete_fields = ('user',)


@admin.register(common.models.ProjectCode)
class ProjectCodeAdmin(admin.ModelAdmin):
    """Admin settings for ProjectCode."""

    list_display = ('code', 'description', 'active')
    list_filter = ('active',)

    search_fields = ('code', 'description')


@admin.register(common.models.InvenTreeSetting)
class SettingsAdmin(admin.ModelAdmin):
    """Admin settings for InvenTreeSetting."""

    list_display = ('key', 'value')

    search_fields = ('key', 'value')

    def get_readonly_fields(self, request, obj=None):  # pragma: no cover
        """Prevent the 'key' field being edited once the setting is created."""
        if obj:
            return ['key']
        return []


@admin.register(common.models.InvenTreeUserSetting)
class UserSettingsAdmin(admin.ModelAdmin):
    """Admin settings for InvenTreeUserSetting."""

    list_display = ('key', 'value', 'user')

    search_fields = (
        'key',
        'value',
        'user__username',
        'user__first_name',
        'user__last_name',
    )

    autocomplete_fields = ('user',)

    def get_readonly_fields(self, request, obj=None):  # pragma: no cover
        """Prevent the 'key' field being edited once the setting is created."""
        if obj:
            return ['key']
        return []


@admin.register(common.models.WebhookEndpoint)
class WebhookEndpointAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    """Read-only admin view for webhook endpoints (secrets are never shown)."""

    list_display = ('endpoint_id', 'plugin', 'key', 'name', 'active', 'last_received')

    list_filter = ('active', 'plugin')

    search_fields = ('endpoint_id', 'name', 'plugin', 'key')

    exclude = ('secrets',)


@admin.register(common.models.WebhookMessage)
class WebhookMessageAdmin(
    SuperuserOnlyAdminMixin, ReadOnlyAdminMixin, admin.ModelAdmin
):
    """Read-only admin view for webhook messages, only visible to superusers.

    Message headers and bodies can contain sensitive data.
    """

    list_display = ('message_id', 'endpoint', 'status', 'attempts', 'received_at')

    list_filter = ('status',)

    search_fields = ('message_id', 'delivery_id')

    exclude = ('raw_body',)


@admin.register(common.models.NotificationEntry)
class NotificationEntryAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Admin settings for NotificationEntry - view and delete only."""

    list_display = ('key', 'uid', 'updated')

    search_fields = ('key', 'uid')


@admin.register(common.models.NotificationMessage)
class NotificationMessageAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Admin settings for NotificationMessage - view and delete only."""

    list_display = (
        'age_human',
        'user',
        'category',
        'name',
        'read',
        'target_object',
        'source_object',
    )

    list_filter = ('category', 'read', 'user')

    search_fields = ('name', 'category', 'message', 'user__username')

    autocomplete_fields = ('user',)


@admin.register(common.models.NewsFeedEntry)
class NewsFeedEntryAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Admin settings for NewsFeedEntry - view and delete only."""

    list_display = ('title', 'author', 'published', 'summary')

    search_fields = ('title', 'author', 'summary')


class SuperuserReadOnlyAdmin(
    SuperuserOnlyAdminMixin, ReadOnlyAdminMixin, admin.ModelAdmin
):
    """Admin class that makes the model read-only, and only visible to superusers.

    Logged messages can contain credentials (e.g. password reset links),
    so access must match the (superuser only) email API endpoints.
    """


admin.site.register(common.models.EmailMessage, SuperuserReadOnlyAdmin)
admin.site.register(common.models.EmailThread, SuperuserReadOnlyAdmin)


@admin.register(common.models.ApiCallRecord)
class ApiCallRecordAdmin(NoEditAdminMixin, admin.ModelAdmin):
    """Admin settings for ApiCallRecord - view and delete only."""

    list_display = (
        'created',
        'plugin',
        'key',
        'method',
        'url',
        'status',
        'status_code',
        'duration_ms',
    )

    list_filter = ('status', 'plugin')

    search_fields = ('plugin', 'key', 'url', 'error')


def protect_mailbox_admins() -> None:
    """Restrict the (third-party) django_mailbox admin classes to superusers.

    The mailbox URI contains the mail server password in plain text,
    and received messages may contain sensitive information.

    django_mailbox is listed after the InvenTree apps in INSTALLED_APPS,
    so its admin module is imported here to ensure that it is registered first.
    """
    import django_mailbox.admin  # noqa: F401
    from django_mailbox.models import Mailbox, Message, MessageAttachment

    for model in [Mailbox, Message, MessageAttachment]:
        if not admin.site.is_registered(model):
            continue

        base = type(admin.site.get_model_admin(model))

        protected = type(
            f'SuperuserOnly{base.__name__}',
            (SuperuserOnlyAdminMixin, base),
            {'__module__': __name__},
        )

        admin.site.unregister(model)
        admin.site.register(model, protected)


protect_mailbox_admins()
