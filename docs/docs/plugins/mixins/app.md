---
title: App Mixin
---

## AppMixin

If this mixin is added to a plugin, the plugin is registered as a Django app - the Python module which contains the plugin is added to the list of `INSTALLED_APPS` in the InvenTree server configuration. This allows the plugin to define its own [database models](../models.md), migrations and admin pages.

!!! tip "Enable App Integration"
    The {{ globalsetting("ENABLE_PLUGINS_APP", short=True) }} setting must be enabled in the [plugin settings](../../settings/global.md#plugin-settings), for plugins to be registered as apps. Changing this setting reloads the plugin registry.

!!! warning "Expert Mode"
    Only use this mixin if you have an understanding of Django's [app system]({% include "django.html" %}/ref/applications). Plugins with this mixin are deeply integrated into InvenTree and can cause difficult to reproduce or long-running errors. Use the built-in testing functions of Django to make sure your code does not cause unwanted behaviour in InvenTree before releasing.

### App Registration

The Django *app label* is derived from this module, so it must not change once the plugin has been installed - the app label is used to name the database tables for any models defined by the plugin. To set the app label explicitly, define an `AppConfig` class in the `apps.py` file of the plugin module - refer to the [models documentation](../models.md#the-apps-module).

Once registered, Django discovers the following from the app module, in the same way as for any other Django app:

- Database models from the `models.py` file
- Database migrations from the `migrations` directory
- Admin pages from the `admin.py` file (models registered with the Django admin site are available in the admin interface)

### Database Migrations

Database migrations for plugin models are *not* run automatically when a plugin is installed or updated. After installing or updating a plugin which adds or changes database models, run `{{ invoke("migrate") }}` and then restart the server - refer to [restart required](../install.md#restart-required).

Plugin migrations should be generated against the same version of InvenTree that the plugin targets, as migrations may depend on core InvenTree migrations.

### Custom Models

This mixin allows you to define [custom database models](../models.md) within your plugin. These models will be automatically registered with the InvenTree server, and will be available for use within your plugin code.

### File Fields

If a plugin model has any file fields, use the `InvenTreeSharedFileMixin` class, and list *every* file field on the model in `SHARED_FILE_FIELDS`. When an instance is deleted, or its file is replaced, the old file is deleted automatically - unless another instance of the same model is still using it.

```python
from django.db import models
from generic.models.modelmixins import InvenTreeSharedFileMixin

class MyCustomModel(InvenTreeSharedFileMixin, models.Model):
    SHARED_FILE_FIELDS = ['document']

    document = models.FileField(upload_to='my_plugin')
```

### Model Permissions

Some database operations within the InvenTree ecosystem may require custom permissions checks - to determine which actions a user can perform against a given model. As models defined by plugins are not part of the InvenTree [role system](../../concepts/permissions.md), you may need to implement a custom permission check method on your model class.

Each model class can implement a `check_user_permission` classmethod, which will be called by the InvenTree permission system when checking permissions for that model. This method should return `True` if the user has the required permission, and `False` otherwise.

```python
class MyCustomModel(models.Model):
    # model fields here

    @classmethod
    def check_user_permission(cls, user: User, permission: str) -> bool:
        # custom permission logic here
        return True  # or False
```

The `permission` argument is the name of the permission being checked (e.g. `view`, `add`, `change` or `delete`).

Permission checks against a plugin model are performed as follows:

1. Inactive users are denied permission
2. Superusers are always granted permission
3. The standard Django permission (e.g. `my_plugin.view_mycustommodel`) is checked with `user.has_perm()`. If the user has this permission, it is granted.
4. Otherwise, if the model implements `check_user_permission`, its return value is used

!!! warning "Default Permissions"
    If the `check_user_permission` method is not implemented, only superusers (and users who have been explicitly assigned the Django permission for the model) are granted permission. Note that `check_user_permission` can only *grant* additional permissions - it is not called if the user already has the Django permission, so it cannot be used to deny access.

!!! info "Permission Caching"
    The result of a permission check is cached for the duration of the current request. Within a single request, `check_user_permission` is called at most once for each user and permission.
