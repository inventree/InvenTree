---
title: Validation Mixin
---

## ValidationMixin

The `ValidationMixin` class enables plugins to perform custom validation of objects within the database.

Any of the methods described below can be implemented in a custom plugin to provide functionality as required.

!!! info "More Info"
    For more information on any of the methods described below, refer to the InvenTree source code. [A working example is available as a starting point]({{ sourcefile("src/backend/InvenTree/plugin/samples/integration/validation_sample.py") }}).

### Multiple Plugins

It is possible to have multiple plugins loaded simultaneously which implement validation methods. Plugins are queried in turn, and the result of each method determines whether the *next* plugin is queried:

| Method | Return value | Effect |
| --- | --- | --- |
| `validate_model_instance`, `validate_part_name`, `validate_part_ipn`, `validate_parameter`, `validate_serial_number`, `validate_purchase_order_receive` | `None` | The value is accepted by this plugin, and the next plugin is queried |
| | `True` | The value is accepted, and no further plugins are queried |
| `validate_model_deletion`, `validate_batch_code` | *Ignored* | Every plugin is always queried. Only a raised `ValidationError` has any effect |
| `generate_batch_code`, `get_latest_serial_number`, `increment_serial_number`, `convert_serial_to_int` | `None` | The next plugin is queried. If no plugin returns a value, the builtin behaviour is used |
| | Any other value | This value is used, and no further plugins are queried |

Returning `True` only skips other *plugins*. Builtin checks which run after the plugins (such as the [IPN pattern](#part-ipn) and serial number [uniqueness](#serial-number-validation) checks) are still performed.

### Error Handling

A validation method rejects a value by raising a `ValidationError`. The `ValidationMixin` class provides the `raise_error` method, which is a simple wrapper which raises a `ValidationError` with the provided message.

Exceptions *other than* `ValidationError` (i.e. a bug in the plugin) are logged to the [error log](../../settings/logs.md), and then handled differently depending on the method:

| Method | Unexpected exception |
| --- | --- |
| `validate_model_instance`, `validate_purchase_order_receive` | The operation is rejected with the message "Error running plugin validation" |
| All other methods | The error is ignored, and the next plugin is queried |

!!! warning "Field Error Format"
    For the field-specific methods (`validate_part_name`, `validate_part_ipn`, `validate_parameter`, `validate_batch_code` and `validate_serial_number`), InvenTree attaches the error to the relevant field for you. Raise a `ValidationError` with a single message (or a list of messages). If a dict of field errors is raised, all of its messages are attached to the relevant field - the dict keys are ignored.

    The dict format described under [Error Messages](#error-messages), which targets particular fields, only applies to `validate_model_instance`, `validate_model_deletion` and `validate_purchase_order_receive`.

### When Validation Runs

- Plugin validation is skipped while certain management commands are running - including data import and export (`loaddata`, `dumpdata`, and the `invoke` tasks which use them), migrations, backup and restore, and the Django `shell`.
- Plugin validation is triggered from the model `save()`, `clean()` and `delete()` methods. Bulk database operations (such as `QuerySet.update()`, `QuerySet.delete()` and `bulk_create()`) bypass these methods, and are *not* validated by plugins.

### Current User

Validation methods are called whenever a model instance is saved or deleted, and are not passed any information about the user who initiated the change. If a validation rule depends on *who* is making the change, the plugin can call the `get_current_user` method from within any validation method:

::: plugin.base.integration.ValidationMixin.ValidationMixin.get_current_user
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

This method returns the authenticated user associated with the current request (including requests authenticated via an API token or OAuth2).

If there is no authenticated user, the method returns `None`. This is the case for operations which are not performed as part of a request, such as:

- Background tasks (e.g. data import sessions, scheduled tasks)
- Management commands and the Django shell
- Database migrations

!!! warning "No User is not a Trusted User"
    A return value of `None` means that the user is *unknown*. It does not mean that the change was initiated by the system, or that it can be trusted. If your plugin uses the current user to *restrict* an action, it should treat `None` as "not permitted".

!!! info "Permission Checks"
    Plugin validation runs *in addition* to the standard [user permission](../../settings/permissions.md) checks. A validation plugin can be used to reject changes which the user would otherwise be allowed to make, but it cannot grant additional permissions.

#### Example

The following example prevents non-staff users from changing the IPN of an existing part:

```python
from plugin import InvenTreePlugin
from plugin.mixins import ValidationMixin

import part.models


class StaffIPNPlugin(ValidationMixin, InvenTreePlugin):
    """Only staff users can change part IPN values."""

    def validate_model_instance(self, instance, deltas=None):
        """Prevent non-staff users from changing the IPN of an existing part."""
        if isinstance(instance, part.models.Part) and deltas and 'IPN' in deltas:
            user = self.get_current_user()

            if user is None or not user.is_staff:
                self.raise_error({"IPN": "Only staff users can change the IPN"})
```

### Model Deletion

Any model which inherits the `PluginValidationMixin` class is exposed to the plugin system for custom deletion validation. Before the model is deleted from the database, it is first passed to the plugin ecosystem to check if it really should be deleted.

A custom plugin may implement the `validate_model_deletion` method to perform custom validation on the model instance before it is deleted.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_model_deletion
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

To prevent deletion, raise a `ValidationError`. The return value of this method is ignored - returning `True` does *not* prevent other plugins from being queried.

### Model Validation

Any model which inherits the `PluginValidationMixin` mixin class is exposed to the plugin system for custom validation. Before the model is saved to the database (either when created, or updated), it is first passed to the plugin ecosystem for validation.

Any plugin which inherits the `ValidationMixin` can implement the `validate_model_instance` method, and run a custom validation routine.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_model_instance
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The `deltas` argument is a dict of the fields which have changed, compared to the copy of the instance stored in the database. Each entry has the form `{'old': <old value>, 'new': <new value>}`. When a new instance is being created, `deltas` is an empty dict (`{}`).

!!! info "Multiple Calls"
    This method is called from both the model `full_clean()` and `save()` methods. When an instance is saved via the API, it is typically validated (`full_clean()`) and then saved, so this method may be called *twice* for a single change. It should not have side effects, and should not assume that it will only be called once.

#### Error Messages

Any error messages must be raised as a `ValidationError`.

##### Instance Errors

To indicate an *instance* validation error (i.e. the validation error applies to the entire model instance), the body of the error should be either a string, or a list of strings.

##### Field Errors

To indicate a *field* validation error (i.e. the validation error applies only to a single field on the model instance), the body of the error should be a dict, where the key(s) of the dict correspond to the model fields.

Note that a single error can correspond to multiple model instance fields.

#### Example Plugin

Presented below is a simple working example for a plugin which implements the `validate_model_instance` method:

```python
from plugin import InvenTreePlugin
from plugin.mixins import ValidationMixin

import part.models


class MyValidationMixin(ValidationMixin, InvenTreePlugin):
    """Custom validation plugin."""

    def validate_model_instance(self, instance, deltas=None):
        """Custom model validation example.

        - A part name and category name must have the same starting letter
        - A PartCategory description field cannot be shortened after it has been created
        """

        if isinstance(instance, part.models.Part):
            if category := instance.category:
                if category.name[0] != instance.name[0]:
                    self.raise_error({
                        "name": "Part name and category name must start with the same letter"
                    })

        if isinstance(instance, part.models.PartCategory):
            if deltas and 'description' in deltas:
                d_new = deltas['description']['new']
                d_old = deltas['description']['old']

                if len(d_new) < len(d_old):
                    self.raise_error({
                        "description": "Description cannot be shortened"
                    })

```

### Field Validation

In addition to the general purpose model instance validation routine provided above, the following fields support custom validation routines.

#### Part Name

By default, part names are not subject to any particular naming conventions or requirements. However if custom validation is required, the `validate_part_name` method can be implemented to ensure that a part name conforms to a required convention.

If the custom method determines that the part name is *objectionable*, it should raise a `ValidationError`, which is reported against the `name` field.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_part_name
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### Part IPN

Validation of the Part IPN (Internal Part Number) field is exposed to custom plugins via the `validate_part_ipn` method. Any plugins which extend the `ValidationMixin` class can implement this method, and raise a `ValidationError` (reported against the `IPN` field) if the IPN value does not match a required convention.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_part_ipn
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! info "IPN Pattern"
    After the plugins have been queried, the IPN is also checked against the {{ globalsetting("PART_IPN_REGEX", short=True) }} setting (if configured). This check is performed even if a plugin returns `True`.

#### Parameter Values

[Parameters](../../concepts/parameters.md) can also have custom validation rules applied, by implementing the `validate_parameter` method. A plugin which implements this method should raise a `ValidationError` with an appropriate message (reported against the `data` field) if the parameter value does not match a required convention.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_parameter
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Batch Codes

[Batch codes](../../stock/traceability.md#batch-codes) can be generated and/or validated by custom plugins.

#### Validate Batch Code

The `validate_batch_code` method allows plugins to raise an error if a batch code input by the user does not meet a particular pattern. The error is reported against the `batch` field of the stock item.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_batch_code
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! info "Return Value"
    The return value of `validate_batch_code` is ignored. Every loaded plugin is queried, and returning `True` does *not* skip any remaining plugins.

#### Generate Batch Code

The `generate_batch_code` method can be implemented to generate a new batch code, based on a set of provided information. The first plugin to return a value other than `None` provides the batch code. If no plugin returns a value, the batch code is generated from the {{ globalsetting("STOCK_BATCH_CODE_TEMPLATE", short=True) }} setting.

::: plugin.base.integration.ValidationMixin.ValidationMixin.generate_batch_code
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The following keyword arguments are always provided: `date`, `year`, `month`, `day`, `hour`, `minute` and `week`. When a batch code is requested via the API (e.g. from a form in the user interface), any of the following may also be provided, depending on the context: `batch_code`, `build_order`, `item`, `location`, `part`, `purchase_order` and `quantity`.

!!! warning "Keyword Arguments"
    These arguments are only passed to the plugin if the method signature declares a parameter named exactly `kwargs` (i.e. `def generate_batch_code(self, **kwargs)`). If the method uses a different name (e.g. `**data`), it is called with no arguments.

### Serial Numbers

Requirements for serial numbers can vary greatly depending on the application. Rather than attempting to provide a "one size fits all" serial number implementation, InvenTree allows custom serial number schemes to be implemented via plugins.

The default InvenTree [serial numbering system](../../stock/traceability.md#serial-numbers) uses a simple algorithm to validate and increment serial numbers. More complex behaviors can be implemented using the `ValidationMixin` plugin class and the following custom methods:

#### Serial Number Validation

Custom serial number validation can be implemented using the `validate_serial_number` method. A *proposed* serial number is passed to this method, which then has the opportunity to raise a `ValidationError` to indicate that the serial number is not valid.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_serial_number
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! info "Return Value"
    If the `validate_serial_number` method returns `True`, the serial number is accepted by the plugin, and any remaining validation plugins are not run. If the method returns `None`, the next validation plugin (if any) is checked.

    In either case, the builtin uniqueness check is always performed afterwards - a plugin cannot bypass the requirement for serial numbers to be [unique](../../stock/traceability.md#uniqueness-requirements).

!!! info "Stock Item"
    If the `stock_item` argument is provided, then this stock item has already been assigned with the provided serial number. This stock item should be excluded from any subsequent checks for *uniqueness*. The `stock_item` parameter is optional, and may be `None` if the serial number is being validated in a context where no stock item is available.

##### Example

A plugin which requires all serial numbers to be valid hexadecimal values may implement this method as follows:

```python
def validate_serial_number(self, serial: str, part: Part, stock_item: StockItem = None):
    """Validate the supplied serial number

    Arguments:
        serial: The proposed serial number (string)
        part: The Part instance for which this serial number is being validated
        stock_item: The StockItem instance for which this serial number is being validated
    """

    try:
        # Attempt integer conversion
        int(serial, 16)
    except ValueError:
        raise ValidationError("Serial number must be a valid hex value")
```

#### Serial Number Sorting

While InvenTree supports arbitrary text values in the serial number fields, behind the scenes it attempts to "coerce" these values into an integer representation for more efficient sorting.

A custom plugin can implement the `convert_serial_to_int` method to determine how a particular serial number is converted to an integer representation.

::: plugin.base.integration.ValidationMixin.ValidationMixin.convert_serial_to_int
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! info "Not Required"
    If this method is not implemented, or the serial number cannot be converted to an integer, then the sorting algorithm falls back to the text (string) value

#### Latest Serial Number

To determine the *next* serial number for a part, InvenTree first finds the *latest* serial number which has been assigned. By default, this is the serial number of the stock item (within the same part tree, or across all parts if serial numbers are globally unique) with the highest integer representation.

A custom plugin can implement the `get_latest_serial_number` method to override this. The first plugin which returns a value other than `None` provides the latest serial number (the value is converted to a string). If no plugin returns a value, the default query is used.

```python
def get_latest_serial_number(self, part, **kwargs) -> Optional[str]:
    """Return the 'latest' serial number for the provided Part instance, or None."""
```

The method is called with the `Part` instance as its only argument. If it raises an exception, the error is logged and the next plugin is queried.

#### Serial Number Incrementing

A core component of the InvenTree serial number system is the ability to *increment* serial numbers - to determine the *next* serial number value in a sequence.

For custom serial number schemes, it is important to provide a method to generate the *next* serial number given a current value. The `increment_serial_number` method can be implemented by a plugin to achieve this.

::: plugin.base.integration.ValidationMixin.ValidationMixin.increment_serial_number
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! info "First Serial Number"
    If no serial numbers have yet been assigned, this method is called with `serial=None`. The plugin should either return the *first* serial number in its sequence, or return `None` to let the builtin logic provide it.

!!! info "Invalid Increment"
    If the provided number cannot be incremented (or an error occurs) the method should return `None`

##### Example

Continuing with the hexadecimal example as above, the method may be implemented as follows:

```python
def increment_serial_number(self, serial: str, part: Part = None, **kwargs):
    """Provide the next hexadecimal number in sequence"""

    if serial is None:
        # No serial numbers assigned yet - start the sequence
        return "1"

    try:
        val = int(serial, 16) + 1
        val = hex(val).upper()[2:]
    except ValueError:
        val = None

    return val
```

### Purchase Order Receive

When line items are [received against a purchase order](../../purchasing/purchase_order.md#receive-line-items), each line item is passed to the `validate_purchase_order_receive` method *before* any stock items are created. A plugin can implement this method to reject the receipt of a particular line item - for example, to require that a batch code is supplied for certain parts.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_purchase_order_receive
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

This method is called for line items received via the API (including the user interface), and when receiving items by [scanning a barcode](../../barcodes/index.md). If any line item is rejected, *no* items are received - the entire receive operation is cancelled.

#### Error Messages

Errors raised by this method are reported back to the user against the line item which was rejected. To associate the error with a particular input field in the receive form, raise the error as a dict, using one of the following keys:

| Key | Field |
| --- | --- |
| `quantity` | Quantity |
| `location` | Destination location |
| `batch_code` | Batch code |
| `serial_numbers` | Serial numbers |
| `expiry_date` | Expiry date |
| `packaging` | Packaging |
| `status` | Stock status |
| `note` | Note |
| `project_code` | Project code |

An error raised as a plain string (or list of strings) is reported against the line item as a whole.

!!! warning "Plugin Errors"
    If the method raises any exception *other than* a `ValidationError`, the error is logged and the receive operation is rejected. A broken plugin cannot be used to bypass the validation check.

#### Example

The following example requires a batch code to be supplied when receiving any part which is marked as [trackable](../../part/trackable.md):

```python
from plugin import InvenTreePlugin
from plugin.mixins import ValidationMixin


class RequireBatchCodePlugin(ValidationMixin, InvenTreePlugin):
    """Require a batch code when receiving trackable parts."""

    NAME = "RequireBatchCode"

    def validate_purchase_order_receive(self, line_item, data):
        """Reject receipt of a trackable part without a batch code."""
        part = line_item.part.part

        if part.trackable and not data.get("batch_code"):
            self.raise_error({
                "batch_code": f"A batch code is required to receive '{part.name}'"
            })
```

### Sample Plugin

A sample plugin which implements custom validation routines is provided in the InvenTree source code:

::: plugin.samples.integration.validation_sample.SampleValidatorPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
