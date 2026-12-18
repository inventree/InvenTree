---
title: Validation Mixin
---

## ValidationMixin

The `ValidationMixin` class enables plugins to perform custom validation of objects within the database.

Any of the methods described below can be implemented in a custom plugin to provide functionality as required.

!!! info "More Info"
    For more information on any of the methods described below, refer to the InvenTree source code. [A working example is available as a starting point]({{ sourcefile("src/backend/InvenTree/plugin/samples/integration/validation_sample.py") }}).

!!! info "Multi Plugin Support"
    It is possible to have multiple plugins loaded simultaneously which support validation methods. For example when validating a field, if one plugin returns a null value (`None`) then the *next* plugin (if available) will be queried.

## Current User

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

### Example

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

## Model Deletion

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

## Model Validation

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

### Error Messages

Any error messages must be raised as a `ValidationError`. The `ValidationMixin` class provides the `raise_error` method, which is a simple wrapper method which raises a `ValidationError`

#### Instance Errors

To indicate an *instance* validation error (i.e. the validation error applies to the entire model instance), the body of the error should be either a string, or a list of strings.

#### Field Errors

To indicate a *field* validation error (i.e. the validation error applies only to a single field on the model instance), the body of the error should be a dict, where the key(s) of the dict correspond to the model fields.

Note that an error can be which corresponds to multiple model instance fields.

### Example Plugin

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
                if category.name[0] != part.name[0]:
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

## Field Validation

In addition to the general purpose model instance validation routine provided above, the following fields support custom validation routines:

### Part Name

By default, part names are not subject to any particular naming conventions or requirements. However if custom validation is required, the `validate_part_name` method can be implemented to ensure that a part name conforms to a required convention.

If the custom method determines that the part name is *objectionable*, it should throw a `ValidationError` which will be handled upstream by parent calling methods.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_part_name
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Part IPN

Validation of the Part IPN (Internal Part Number) field is exposed to custom plugins via the `validate_part_ipn` method. Any plugins which extend the `ValidationMixin` class can implement this method, and raise a `ValidationError` if the IPN value does not match a required convention.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_part_ipn
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Parameter Values

[Parameters](../../concepts/parameters.md) can also have custom validation rules applied, by implementing the `validate_parameter` method. A plugin which implements this method should raise a `ValidationError` with an appropriate message if the parameter value does not match a required convention.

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

The `validate_batch_code` method allows plugins to raise an error if a batch code input by the user does not meet a particular pattern.

::: plugin.base.integration.ValidationMixin.ValidationMixin.validate_batch_code
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### Generate Batch Code

The `generate_batch_code` method can be implemented to generate a new batch code, based on a set of provided information.

::: plugin.base.integration.ValidationMixin.ValidationMixin.generate_batch_code
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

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

!!! info "Invalid Increment"
    If the provided number cannot be incremented (or an error occurs) the method should return `None`

##### Example

Continuing with the hexadecimal example as above, the method may be implemented as follows:

```python
def increment_serial_number(self, serial: str):
    """Provide the next hexadecimal number in sequence"""

    try:
        val = int(serial, 16) + 1
        val = hex(val).upper()[2:]
    except ValueError:
        val = None

    return val
```

## Purchase Order Receive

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

### Error Messages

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

### Example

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

## Sample Plugin

A sample plugin which implements custom validation routines is provided in the InvenTree source code:

::: plugin.samples.integration.validation_sample.SampleValidatorPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
