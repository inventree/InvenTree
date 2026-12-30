"""Helpers for controlling admin interface permissions."""


class NoAddAdminMixin:
    """Mixin to prevent addition of new objects via the admin interface."""

    def has_add_permission(self, request, obj=None):
        """Prevent addition of new objects via the admin interface."""
        return False


class NoEditAdminMixin(NoAddAdminMixin):
    """Base admin class that prevents editing of objects."""

    def has_change_permission(self, request, obj=None):
        """Prevent modification of objects via the admin interface."""
        return False


class ReadOnlyAdminMixin(NoEditAdminMixin):
    """Base admin class that prevents all modifications."""

    def has_delete_permission(self, request, obj=None):
        """Prevent deletion of objects via the admin interface."""
        return False


class SuperuserOnlyAdminMixin:
    """Mixin to restrict all access to an admin class to superuser accounts.

    Use this for models which hold sensitive information for *any* user account
    (e.g. logged emails, which may contain password reset links).

    A staff user is denied access, regardless of any assigned roles.
    This mixin must be listed before any other admin class.
    """

    def has_module_permission(self, request):
        """Hide the model from the admin index for non-superuser accounts."""
        return request.user.is_superuser and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        """Only a superuser can view these records."""
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        """Only a superuser can add new records."""
        return request.user.is_superuser and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        """Only a superuser can change these records."""
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        """Only a superuser can delete these records."""
        return request.user.is_superuser and super().has_delete_permission(request, obj)
