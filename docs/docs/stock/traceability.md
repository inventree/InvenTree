---
title: Stock Traceability
---

## Stock Traceability

It may be desirable to track individual stock items, or groups of stock items, with unique identifier values. Stock items may be *tracked* using either *Batch Codes* or *Serial Numbers*.

Individual stock items can be assigned a batch code, or a serial number, or both, or neither, as requirements dictate. Note that serial numbers are only available for stock items of [trackable parts](../part/index.md#trackable), and a serialized stock item must have a quantity of 1.

{{ image("stock/batch_and_serial.png", title="Batch and Serial Number Tracking") }}

Out of the box, the default implementations for both batch codes and serial numbers are (intentionally) simplistic.

As the particular requirements for serial number or batch code conventions may vary significantly from one application to another, InvenTree provides the ability for custom plugins to determine exactly how batch codes and serial numbers are implemented.

### Batch Codes

Batch codes can be used to specify a particular "group" of items, and can be assigned to any stock item without restriction. Batch codes are tracked even as stock items are split into separate items.

Multiple stock items may share the same batch code without restriction, even across different parts.

#### Generating Batch Codes

Batch codes can be generated automatically based on a provided pattern, using the `STOCK_BATCH_CODE_TEMPLATE` setting. By default this pattern is empty, and no batch code is generated. The pattern uses the Django template language, and can make use of the context variables listed below.

For example, the pattern `{% raw %}B{{ year }}-{{ week }}{% endraw %}` would generate a batch code such as `B2024-51`.

If the pattern is invalid, it cannot be saved. If an error occurs while a batch code is being generated, the error is logged and no batch code is assigned. Generated batch codes are truncated to a maximum of 100 characters.

{{ image("stock/batch_code_template.png", title="Batch code pattern") }}

#### Context Variables

The following context variables are available by default when generating a batch code using the builtin generation functionality:

| Variable | Description |
| --- | --- |
| year | The current year e.g. `2024` |
| month | The current month number, e.g. `5` |
| day | The current day of month, e.g. `21` |
| hour | The current hour of day, in 24-hour format, e.g. `23` |
| minute | The current minute of hour, e.g. `17` |
| week | The current week of year, e.g. `51` |

#### Plugin Support

To implement custom batch code functionality, refer to the details on the [Validation Plugin Mixin](../plugins/mixins/validation.md#batch-codes).

### Serial Numbers

A serial "number" is used to uniquely identify a single, unique stock item. Note that while *number* is used throughout the documentation, these values are not required to be numeric.

#### Uniqueness Requirements

By default, serial numbers must be unique within the *variant tree* of a [Part](../part/index.md). This includes the part itself, any [variants](../part/template.md) of the part, its template part(s), and any other variants of those templates.

However, it is also possible to specify that serial numbers must be globally unique across all types of parts. This is configurable in the settings display (see below):

{{ image("stock/serial_numbers_unique.png", title="Serial number uniqueness") }}

#### Generating Serial Numbers

When creating a group of serialized stock items, it can be very useful for the user to be able to generate a group of unique serial numbers, with one serial number for each serialized stock item.

{{ image("stock/serial_next.png", title="Serial number entry") }}

For a given serial number *schema* (either the in-built schema or a custom schema defined by a plugin), a group (or *range*) of serial numbers can be generated using a number of possible patterns:

##### Comma Separated Values

Individual serial numbers can be specified by separating using a comma character (`,`).

| Pattern | Serial Numbers |
| --- | --- |
| `1, 2, 45, 99, 101` | `1, 2, 45, 99, 101` |

##### Hyphen Separated Range

Use a hyphen character (`-`) to specify a *range* of sequential values, inclusive of the two values separated by the hyphen.

| Pattern | Serial Numbers |
| --- | --- |
| `10-15` | `10, 11, 12, 13, 14, 15` |

!!! warning "Ranges For A Single Item"
    A range is only expanded if more than one serial number is required. If the number of values entered matches the quantity exactly, each value is used *as entered*. For example, entering `10-15` when creating a single stock item creates one item with the serial number `10-15` - no warning is shown. Refer to the [rules](#rules) below.

##### Starting Value Range

A *starting value* can be supplied, followed by the plus (`+`) character to indicate a number of sequential values following the provided starting value. The `+` character should be followed by an integer value to indicate the number of serial numbers which will be generated.

| Pattern | Serial Numbers |
| --- | --- |
| `10+3` | `10, 11, 12, 13` |
| `100+2` | `100, 101, 102` |

!!! warning "No Spaces"
	Range patterns must not contain spaces. Spaces (like commas) separate individual serial numbers, so `100 + 2` is read as three separate serial numbers (`100`, `+` and `2`) rather than a range. Write ranges as `100+2` or `10-15`.

##### Next Value

When specifying serial numbers, the tilde (`~`) character is replaced with the next available serial number. It can be used in combination with the available patterns specified above.

For example, if the *next* available serial number is `100`, the following patterns can be used:

| Pattern | Serial Numbers |
| --- | --- |
| `~` | `100` |
| `~, ~, ~` | `100, 101, 102` |
| `800, ~, 900` | `800, 100, 900` |
| `~+5` | `100, 101, 102, 103, 104, 105` |

##### Combination Groups

Any of the above patterns can be combined using multiple groups separated by the comma (`,`) character:

| Pattern | Serial Numbers |
| --- | --- |
| `1, 2, 4-7, 10` | `1, 2, 4, 5, 6, 7, 10` |
| `40+4, 50+4` | `40, 41, 42, 43, 44, 50, 51, 52, 53, 54` |
| `10, 14, 20+3, 30-35` | `10, 14, 20, 21, 22, 23, 30, 31, 32, 33, 34, 35` |

##### Rules

The following rules apply when serial numbers are entered:

- The total number of serial numbers must match the quantity of stock items being created. For example, the pattern `1-5` cannot be used to create 3 items.
- Each serial number must be unique - duplicate values (e.g. `1, 1, 2`) are rejected.
- A *starting value* followed by `+` without a count (e.g. `5+`) generates as many sequential values as are needed to fill the quantity. For example, `5+` for a quantity of 3 generates `5, 6, 7`.
- If the number of separate values provided (separated by commas or spaces) is exactly equal to the quantity, each value is used *as entered*, and is not interpreted as a range. For example, `10-15` for a quantity of 1 creates a single item with the serial number `10-15`, rather than a range of values.
- A maximum of 1000 serial numbers can be generated in a single operation.

In the default implementation, InvenTree assumes that serial "numbers" are integer values in a simple incrementing sequence e.g. `{1, 2, 3, 4, 5, 6}`. When generating the *next* value for a serial number, the algorithm looks for the *highest* existing serial number (within the variant tree of the part, or across all parts if serial numbers are globally unique), and increments the number at the end of that value. Any prefix and zero-padding is retained, for example `001` becomes `002`, and `AB01` becomes `AB02`.

While this approach is reasonably robust, it is definitely simplistic and is not expected to meet the requirements of every installation. For this reason, more complex serial number management is intended to be implemented using a custom plugin (see below).

#### Serial Number Errors

If a provided serial number (or group of numbers) is not considered valid, an error message is provided to the user.

##### Example: Invalid Quantity

{{ image("stock/serial_error_quantity.png", title="Serial number - invalid quantity") }}

##### Example: Duplicate Serial Numbers

{{ image("stock/serial_error_unique.png", title="Serial number - duplicate values") }}

##### Example: Invalid Serial Numbers

!!! tip "Serial Number Validation"
    Custom serial number validation can be implemented using an external plugin

#### Adjusting Serial Numbers

Once a stock item has been created with a serial number, it is possible to adjust that serial number value if required. This can be achieved by navigating to the stock item's detail page, and selecting the "Edit" option from the actions menu. Here, the serial number value can be modified as required:

{{ image("stock/serial_edit.png", title="Editing a serial number") }}

Note that any serial number adjustments are subject to the same validation rules as when the stock item was created. If the new serial number value is not valid, an error message will be displayed to the user:

{{ image("stock/serial_edit_error.png", title="Error while editing a serial number") }}

!!! info "Disable Serial Number Editing"
    If you wish to prevent users from editing serial numbers, this can be achieved by disabling the {{ globalsetting("STOCK_ALLOW_EDIT_SERIAL", short=True) }} setting. When this setting is disabled, the serial number of a stock item cannot be changed once it has been assigned. A serial number can still be assigned to a stock item which does not yet have one.

#### Plugin Support

Custom serial number functionality, with any arbitrary requirements or level of complexity, can be implemented using the [Validation Plugin Mixin class](../plugins/mixins/validation.md#serial-numbers). Refer to the documentation for this plugin for technical details.

A custom plugin allows the user to determine how a "valid" serial number is defined, and (crucially) how any given serial number value is incremented to provide the next value in the sequence.

!!! info "Uniqueness Checks"
    Custom serial number validation is performed *in addition to* the builtin [uniqueness requirements](#uniqueness-requirements) - a plugin can reject a serial number, but cannot allow a duplicate serial number. Refer to the [plugin documentation](../plugins/mixins/validation.md#serial-number-validation) for details.

Implementing custom methods for these two considerations allows for complex serial number schema to be supported with minimal effort.
