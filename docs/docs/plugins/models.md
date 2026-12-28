---
title: Defining Models
---

[App Mixins](./mixins/app.md) allow the usage of most Django features - amongst the most important use cases is the ability to freely design custom database models for a plugin. While almost all Django model features are supported, it is beneficial to use the built-in abstractions and generic features provided by InvenTree as those are well supported by the platform and come with good API integration.

## The apps module

The `apps` module in a plugin defines the general configuration of the registered Django app and its models.

A typical `apps.py` file in a plugin might look like this:

```python
from django.apps import AppConfig

class MyPluginConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'my_plugin'  # this is important for Django to identify the app correctly, ensure this name does not change once users have installed the plugin
    label = 'my_plugin'
```

This configuration ensures that Django recognizes the plugin as a valid application and allows it to integrate seamlessly with the InvenTree server. Adding any code in the AppConfig should be carefully considered as it can introduce significant startup overhead.

## Base classes

A typical Django model class is based on `django.db.models.Model`, which provides the core functionality for defining database models in Django.


Alternatively, `generic.models.base`contains a few base classes that plugins can also use.

### InvenTreeModel

Add support for content type association and [plugin validation](./mixins/validation.md).

### InvenTreeMetadataModel

Adds everything in InvenTreeModel, and adds support for [model metadata](./metadata.md).

### InvenTreeTree

For Tree models using django-mptt for hierarchies, also include content type association.

## Generic Model Mixins

Most common mechanisms contained in InvenTree's own models are exposed in the `generic.models` module as a set of mixins that often also have detection for frontend components to provide functions automatically.

### InvenTreeAttachmentMixin

Adds support for use of [generic attachments](../concepts/attachments.md) with a models instances.


### InvenTreeAuditMixin

Adds support for [audit tracking](../concepts/audit.md) of model instances, including API and user interface generation. Refer to [Audit History](#audit-history) below for details.

### InvenTreeBarcodeMixin

Adds fields and functions for linking a [barcode](../barcodes/index.md) against model instances including lookup, assignment, and validation of barcodes against the API.

### InvenTreeImageMixin

Adds a `image` field to the model and automatic thumbnail generation for the uploaded images. This image can also be referenced in [reports](../report/report.md).

You must define a constant `IMAGE_RENAME` on the model class pointing to the function in your model that handles renaming uploaded images.

### InvenTreeMetadataMixin

Adds support for [model metadata](./metadata.md) support, allowing additional information to be attached to model instances. This metadata can be accessed and manipulated through the InvenTree API or by other plugins.

### InvenTreeNoteMixin

Adds support for defining and managing [notes](../concepts/notes.md) against model instances.

### InvenTreeParameterMixin

Adds support for [parameters](../concepts/parameters.md), allowing your models to use the parameter mechanism including proper permission checks and integration with the InvenTree API.


### InvenTreePathStringMixin

Adds a number of fields to support having hierarchical path strings persisted on model instances automatically. Used by parts and stock item.

!!! warning "Warning"
    Use only after understanding the added computational and database load overhead.


### InvenTreePluginValidationMixin

Adds functions that extend save and delete operations of the model to call [plugins for validation](./mixins/validation.md) before committing changes to the database.

### InvenTreeReferenceIndexingMixin


Adds support for generating, validating and parsing [instance references](../settings/reference.md). Also adds a `reference_int` field that stores a converted value for the reference for use in ordering and indexing operations.

An optional constant `REFERENCE_PATTERN_SETTING` on the model class can be pointed to a settings name that will be used to control the [reference pattern](../settings/reference.md).

### InvenTreeTagsMixin

Adds the required mechanism for defining [tags](../concepts/tags.md) for model instances.

## Audit History

Custom models can record their change history in the InvenTree [audit log](../concepts/audit.md), in the same way as the built-in models. To opt a model in to the audit log, inherit from `InvenTreeAuditMixin`:

```python
from django.db import models

from generic.models.modelmixins import InvenTreeAuditMixin


class MyModel(InvenTreeAuditMixin, models.Model):
    name = models.CharField(max_length=100)
    part = models.ForeignKey('part.Part', on_delete=models.CASCADE)
```

Every concrete model which inherits from `InvenTreeAuditMixin` is registered with the audit log when the plugin is loaded. No further registration is required. Once registered:

- Each create, update and delete operation against the model is recorded in the audit log
- The model is available as a model type filter in the audit log API and in the *Audit Log* panel of the [Admin Center](../settings/admin.md)
- The model reports the `history` [model feature](#generic-model-feature-mixins), which is used by the user interface to display a *History* panel for the model

!!! info "Audit Log Settings"
    Changes are only recorded while the audit log is enabled, and are subject to the same [settings](../concepts/audit.md#settings) as all other audit entries.

### Configuration

The behavior of the audit log for a model is configured using the following class attributes:

| Attribute | Description |
| --- | --- |
| `AUDIT_EXCLUDE_FIELDS` | Fields which are never recorded (e.g. derived or internally calculated values) |
| `AUDIT_INCLUDE_FIELDS` | If specified, *only* these fields are recorded |
| `AUDIT_MASK_FIELDS` | Fields whose values are masked - the change is recorded, but the value is not |
| `AUDIT_M2M_FIELDS` | Many-to-many fields which are tracked (these are not tracked by default) |
| `AUDIT_PARENT_FIELD` | Name of the field which links to a *parent* object (see [Parent Linkage](#parent-linkage)) |
| `AUDIT_REQUIRE_PARENT_PERMISSION` | If `True`, entries are only visible to users who may view the *parent* object |
| `AUDIT_VIEW_RESTRICTION` | Restrict the audit history to `'staff'` or `'superuser'` users |
| `AUDIT_EVENT_TYPES` | Enumeration of named event types which can be recorded against the model (see [Events](#events)) |
| `AUDIT_CONTEXT_FIELDS` | Fields whose current values are captured as a snapshot in *every* audit entry, even if they did not change |

Some fields are never recorded for any model, including `metadata`, the tree structure fields of `InvenTreeTree` models, and automatically updated timestamp fields (`updated`, `updated_at` and `last_updated`).

For finer control, the following methods can be overridden:

| Method | Description |
| --- | --- |
| `should_audit()` | Return `False` to skip recording audit entries for a particular instance |
| `is_audit_masked()` | Return `True` to mask *all* values recorded against a particular instance |
| `get_audit_parent_reference()` | Return a `(ContentType, pk)` reference to the parent object, where the parent is not linked by a foreign key |
| `get_audit_context(action, changes)` | Return a dict of values to record as a snapshot alongside each audit entry |

```python
class MyModel(InvenTreeAuditMixin, models.Model):

    # Cached values which are recalculated automatically
    AUDIT_EXCLUDE_FIELDS = ('cached_total',)

    # Record that the secret changed, but not its value
    AUDIT_MASK_FIELDS = ('api_secret',)
```

### Parent Linkage

If a model is a "child" of another object, the changes made to the model can be displayed in the history of the parent object. For example, changes to a purchase order line item are displayed in the history of the purchase order.

Set `AUDIT_PARENT_FIELD` to the name of a foreign key field which links to the parent object:

```python
class MyModel(InvenTreeAuditMixin, models.Model):
    AUDIT_PARENT_FIELD = 'part'

    part = models.ForeignKey('part.Part', on_delete=models.CASCADE)
```

Changes to `MyModel` instances will now appear in the *History* panel of the linked part. The parent may be a built-in model, or another model defined by the plugin.

If the parent is not linked by a foreign key (e.g. it is identified by a generic `model_type` / `model_id` pair), override `get_audit_parent_reference()` instead. The reference is resolved without fetching the parent object, so that it can still be recorded when the parent is deleted.

### Events

In addition to field changes, a model can record named *events* in the audit log - for example, to describe an operation which affects multiple fields or multiple items. Refer to the [audit log documentation](../concepts/audit.md#events) for more information on events.

The event types which can be recorded against a model are defined by the `AUDIT_EVENT_TYPES` attribute, which can be a Django `IntegerChoices` class:

```python
from django.db import models
from django.utils.translation import gettext_lazy as _

from audit.helpers import audit_event, log_event
from generic.models.modelmixins import InvenTreeAuditMixin


class CalibrationEvent(models.IntegerChoices):
    CALIBRATED = 10, _('Calibrated')
    FAILED = 20, _('Calibration failed')


class Instrument(InvenTreeAuditMixin, models.Model):
    AUDIT_EVENT_TYPES = CalibrationEvent

    calibration_date = models.DateField(null=True)

    def calibrate(self, date, notes=''):
        # The event is attached to the audit entry recorded when the instance is saved
        with audit_event(self, CalibrationEvent.CALIBRATED, notes=notes):
            self.calibration_date = date
            self.save()

    def report_failure(self, notes=''):
        # Record an event without saving the instance
        log_event(self, CalibrationEvent.FAILED, notes=notes, deltas={'reason': 'drift'})
```

The `audit_event` context manager attaches the event to the first audit entry recorded for the instance within the context. If no entry is recorded (e.g. no fields were changed), a separate entry is created for the event when the context exits. The `log_event` function records an event which does not involve saving the instance.

Both functions accept optional `notes`, `deltas` (a dict of additional information, which may include references to other model instances) and `actor` (the user who performed the event, which defaults to the user of the current request) arguments.

### Bulk Operations

Changes made with `QuerySet.update()`, `bulk_create()` or `bulk_update()` bypass the model signals which the audit log relies on, and so are **not** recorded. To record these changes, use the bulk helper functions provided by the `audit.helpers` module:

| Function | Replaces |
| --- | --- |
| `audited_update(queryset, **values)` | `queryset.update(**values)` |
| `audited_bulk_create(model, objs)` | `Model.objects.bulk_create(objs)` |
| `audited_bulk_update(model, objs, fields)` | `Model.objects.bulk_update(objs, fields)` |

### Permissions

A user can only view the audit history of a model which they have permission to *view*. As plugin models are not part of the InvenTree [role system](../concepts/permissions.md), the permission check falls back to the standard Django permission (e.g. `my_plugin.view_mymodel`), and then to the `check_user_permission` method of the model class (if defined). Refer to the [model permissions](./mixins/app.md#model-permissions) documentation for more information.

!!! warning "Superuser Only"
    Unless the model implements a custom `check_user_permission` method (or users are explicitly granted the Django model permission), the audit history of a plugin model is only visible to superusers.

When a model specifies a parent (see [Parent Linkage](#parent-linkage)), the history of the parent object includes entries for the model. These entries are still filtered by the permissions of the user against the model itself.

### User Interface

The *History* panel is displayed automatically on the detail pages of built-in models (such as parts and stock items), and includes entries for any linked child models - including those defined by plugins.

Pages which are rendered by a plugin (e.g. a custom detail page for a plugin model) do **not** display a *History* panel automatically. Use [parent linkage](#parent-linkage) to display the history of a plugin model against a built-in model, or query the audit log API directly to display the history within a custom panel.

!!! info "Deactivating a Plugin"
    When a plugin is deactivated, existing audit entries for its models are retained in the database. While the plugin is inactive, these entries are only visible to superusers.

## Generic Model Feature Mixins

These control how certain models are exposed in user interface components or behavior. This reduces the amount of custom frontend programming needed and provides the user with a more consistent experience across different models, be they provided by core or plugins.

These are provided by `generic.modelfeatures`


### ModelFeatureToggleMixin

Binds a role and / or a global setting to a model, so that they are taken into account automatically when the user interface checks whether the model (or role) should be displayed. InvenTree uses this to hide entire sections of the interface, such as build orders.

The binding is configured using the following class attributes:

| Attribute | Description |
| --- | --- |
| `FEATURE_ROLE` | Name of the role which is associated with the model. Users who do not have *view* permission for this role are not shown the built-in dashboard widgets for the model |
| `FEATURE_SETTING` | Key of a (boolean) [global setting](../settings/global.md) which enables the role specified by `FEATURE_ROLE` |

```python
from django.db import models

from generic.modelfeatures import ModelFeatureToggleMixin


class MyModel(ModelFeatureToggleMixin, models.Model):
    FEATURE_ROLE = 'build'
```

!!! danger "User Interface Only"
    These attributes only affect what is displayed in the user interface. They do not restrict access to the model via the API - any API endpoints provided by the plugin must implement their own permission checks.

!!! warning "Settings Apply to the Entire Role"
    `FEATURE_SETTING` has no effect unless `FEATURE_ROLE` is also specified, and it applies to the *role* rather than to the individual model. For example, if a plugin model specifies the `part` role along with a setting, then *all* parts of the user interface which require the `part` role are hidden while that setting is disabled. Do not specify `FEATURE_SETTING` alongside a built-in role, unless this is the intended outcome.

!!! info "Global Settings"
    `FEATURE_SETTING` must refer to a global InvenTree setting. Settings which are [defined by a plugin](./mixins/settings.md) are not supported - a setting which cannot be found is treated as disabled.
