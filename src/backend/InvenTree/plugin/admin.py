"""Admin for plugin app."""

from django.contrib import admin

from common.admin_shared import NoAddAdminMixin
from plugin import models
from plugin.registry import registry as pl_registry


def plugin_update(queryset, new_status: bool):
    """General function for bulk changing plugins."""
    apps_changed = False

    # Run through all plugins in the queryset as the save method needs to be overridden
    for plugin in queryset:
        if plugin.active is not new_status:
            plugin.active = new_status
            plugin.save(no_reload=True)
            apps_changed = True

    # Reload plugins if they changed
    if apps_changed:
        pl_registry.reload_plugins()


@admin.action(description='Activate plugin(s)', permissions=['activate'])
def plugin_activate(modeladmin, request, queryset):
    """Activate a set of plugins."""
    plugin_update(queryset, True)


@admin.action(description='Deactivate plugin(s)', permissions=['activate'])
def plugin_deactivate(modeladmin, request, queryset):
    """Deactivate a set of plugins."""
    plugin_update(queryset, False)


class PluginSettingInline(NoAddAdminMixin, admin.TabularInline):
    """Inline admin class for PluginSetting."""

    model = models.PluginSetting

    readonly_fields = ['key']


class PluginUserSettingInline(NoAddAdminMixin, admin.TabularInline):
    """Inline admin class for PluginUserSetting."""

    model = models.PluginUserSetting

    readonly_fields = ['key']


class PluginConfigAdmin(admin.ModelAdmin):
    """Custom admin with restricted id fields."""

    readonly_fields = ['key', 'name', 'package_name']
    list_display = [
        'name',
        'key',
        'active',
        'is_builtin',
        'is_sample',
        'is_installed',
        'is_package',
    ]
    list_filter = ['active']
    actions = [plugin_activate, plugin_deactivate]
    inlines = [PluginSettingInline, PluginUserSettingInline]
    exclude = ['metadata']
    search_fields = ['name', 'key']

    def has_activate_permission(self, request):
        """Only a superuser may activate or deactivate plugins (matches the API)."""
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        """Only a superuser may delete a plugin configuration (matches the API)."""
        return request.user.is_superuser

    def get_readonly_fields(self, request, obj=None):
        """Prevent the 'active' field from being edited by non-superusers."""
        fields = list(super().get_readonly_fields(request, obj))

        if not self.has_activate_permission(request):
            fields.append('active')

        return fields


admin.site.register(models.PluginConfig, PluginConfigAdmin)
