---
title: Parameters
---

## Parameters

A *parameter* describes a particular "attribute" or "property" of a specific object in InvenTree. Parameters allow for flexible and customizable data to be stored against various InvenTree models.

!!! note "Business Logic"
    Parameters are not used for any core business logic within InvenTree. They are intended to provide additional metadata for objects, which can be useful for documentation, filtering, or reporting purposes.

Parameters can be associated with the following types of object:

| Category | Supported Objects |
| --- | --- |
| Parts | Parts, part categories |
| Stock | Stock items, stock locations, stock location types |
| Manufacturing | Build orders |
| Companies | Companies, supplier parts, manufacturer parts |
| Orders | Purchase orders, sales orders, sales order shipments, return orders, transfer orders |

### Parameter Tab

Any model which supports parameters will have a "Parameters" tab on its detail page. This tab displays all parameters associated with that object:

{{ image("concepts/parameter-tab.png", "Parameters Example") }}

## Parameter Templates

Parameter templates are used to define the different types of parameters which are available for use. The following attributes are defined for a parameter template:

| Attribute | Description |
| --- | --- |
| Name | The name of the parameter template (*must be unique*) |
| Description | Optional description for the template |
| Units | Optional units field (*must be a valid [physical unit](#parameter-units)*) |
| Model Type | The InvenTree model to which this parameter template applies (e.g. Part, Company, etc). If this is left blank, the template can be used for any model type. |
| Choices | A comma-separated list of valid choices for parameter values linked to this template. |
| Checkbox | If set, parameters linked to this template can only be assigned values *true* or *false* |
| Selection List | If set, parameters linked to this template can only be assigned values from the linked [selection list](#selection-lists) |
| Unique | Enforce a [uniqueness requirement](#parameter-uniqueness) on parameter values linked to this template |

{{ image("concepts/parameter-template.png", "Parameters Template") }}

### Create Template

Parameter templates are created and edited via the [Admin Center](../settings/admin.md#admin-center).

To create a template:

- Navigate to the "Settings" page
- Click on the "Parameters" tab
- Click on the "New Parameter" button
- Fill out the `Create Parameter Template` form: `Name` (required) and `Units` (optional) fields
- Click on the "Submit" button.

An existing template can be edited by clicking on the "Edit" button associated with that template:

{{ image("part/parameter_template_edit.png", "Edit Parameter Template") }}

### Create Parameter

After [creating a template](#create-template) or using the existing templates, you can add parameters to any object which [supports parameters](#parameters).

To add a parameter, navigate to the detail page of the object (for example, a part or a stock item) and click on the "Parameters" tab. Click on the "Add Parameters" button and select "Create Parameter" to display the `Add Parameter` form:

{{ image("part/create_part_parameter.png", "Create Parameter Form") }}

Select the parameter `Template` you would like to use for this parameter, fill-out the `Data` field (value of this specific parameter) and click the "Submit" button.

### Parameter Uniqueness

A parameter template can be configured to enforce a uniqueness requirement on the values of any parameters linked to it. This is useful for parameters which are expected to act as a unique identifier and prevents duplicate values from being entered by mistake.

The `Unique` attribute on a parameter template supports the following options:

| Option | Description |
| --- | --- |
| No uniqueness required | The default option - no restriction is placed on parameter values |
| Unique for model type | A parameter value must be unique amongst all other parameters (linked to this template) which are assigned to the *same* model type. For example, a template with this option enabled could be used to enforce unique serial numbers across all `Part` instances, without preventing the same value from also being used against a `Company` instance |
| Globally unique | A parameter value must be unique amongst *all* other parameters linked to this template, regardless of the model type to which they are assigned |

!!! info "Case Insensitive"
    Uniqueness checks are case-insensitive - for example, the values `ABC123` and `abc123` are considered to be duplicates of each other.

If a parameter value is entered which does not satisfy the uniqueness requirement of its template, it will be rejected and an error message displayed.

#### Validation Against Numeric Value

If a parameter template defines a set of [units](#parameter-units), uniqueness is checked against the *normalized numeric value* of the parameter, rather than the raw text entered. This ensures that equivalent values expressed in different (but compatible) units are correctly detected as duplicates.

For example, if a *Resistance* template (with base units of `ohm`) enforces uniqueness, then a value of `1k` would be rejected as a duplicate of an existing value of `1000`, as they both represent the same physical quantity.

Templates which do not define a set of units are compared using a direct (case-insensitive) text comparison of the raw parameter value.

#### Copying Caveats

Some workflows in InvenTree allow parameters to be copied from one object to another - for example, when duplicating a part, stock item, build order, or other object which supports parameters.

A parameter which is linked to a template with a uniqueness requirement **cannot be copied**, as the new object would have the same (duplicate) value. By default, any operation which would copy a unique parameter is blocked, and an error message lists the parameters which cannot be copied.

To continue, select the *Skip Unique Parameters* option. All other parameters are copied, and the new object does not have a value for the unique parameters - these can be added manually (with a distinct value) afterwards.

| Operation | If the original object has a unique parameter |
| --- | --- |
| Duplicate any type of object, with *Copy Parameters* enabled | Blocked, unless *Skip Unique Parameters* is selected |
| Duplicate any type of object, with *Copy Parameters* disabled | Allowed - no parameters are copied |
| [Serialize](../stock/adjust.md#serialize-stock) a stock item | Blocked, unless *Skip Unique Parameters* is selected |
| [Transfer](../stock/adjust.md#transfer-stock), [return](../stock/adjust.md#return-stock) or [install](../stock/tracking.md#how-items-become-installed) *part* of the quantity of a stock item | Blocked, unless *Skip Unique Parameters* is selected |
| Split a stock item while processing an order (for example, when shipping a sales order, or consuming stock against a build order) | Allowed - unique parameters are always skipped |

When a stock item is split or serialized, all other parameters are copied to each new stock item. Any unique parameters which are skipped remain with the original stock item.

!!! info "API Requests"
    When duplicating an object via the API, the `copy_parameters` option is enabled by default, and the `skip_unique_parameters` option is disabled by default. If the original object has a unique parameter, one of these options must be changed - otherwise the request is rejected.

#### Merging Caveats

!!! warning "Data Loss"
    Merging stock items can discard parameter values. The stock item which the others are merged into keeps its own parameters, and only receives parameters which it does not already have. Merging items with conflicting values is blocked by default, but if this check is overridden the conflicting values are permanently lost. Refer to [merging parameters](../stock/adjust.md#merging-parameters) for more information.

#### Category Parameter Caveats

A parameter template can be linked to a part category, along with a default value which is automatically applied to any new parts created within that category (or a sub-category).

This default value system is not compatible with a template which enforces a uniqueness requirement - applying the *same* default value to every part in a category would immediately conflict with the "unique" requirement, as soon as more than one part exists in that category.

For this reason, a category-based default value is *not* applied for any parameter template which has a uniqueness requirement configured. If you need to assign values for such parameters, this must be done manually (or via the API) on a per-part basis.

## Parametric Tables

Parametric tables gather all parameters from all objects of a particular type, to be sorted and filtered.

Tables views which support parametric filtering and sorting will have a "Parametric View" button above the table:

{{ image("concepts/parametric-parts.png", "Parametric Parts Table") }}

Parametric tables are available for parts, stock items, stock locations, build orders, companies, supplier parts, manufacturer parts, purchase orders, sales orders, return orders and transfer orders. The examples below use the parts table, but the same features are available in each parametric table.

### Sorting by Parameter Value

A parametric table can be sorted by particular parameter values. Click on the header of a particular parameter column to sort results by that parameter:

{{ image("part/part_sort_by_param.png", "Sort by Parameter") }}

### Filtering by Parameter Value

A parametric table can be filtered by particular parameter values. Click on the {{ icon("filter") }} button associated with the particular parameter, and enter the value you wish to filter against:

{{ image("part/filter_by_param.png", "Filter by Parameter") }}

The available filter options depend on the type of parameter being filtered. For example, a parameter with a limited set of choices will allow you to filter by those choices, while a numeric parameter will allow you to filter against a specific value and operator (e.g. greater than, less than, etc.).

#### Filtering by Multiple Parameters

Multiple parameters can be used to filter the parametric table. Simply add a new filter for each parameter you wish to filter against. The results will be filtered to include only items which match *all* of the specified filters.

Each parameter column indicates whether a filter is currently applied:

{{ image("part/multiple_param_filters.png", "Multiple Parameter Filters") }}

#### Multiple Filters Against the Same Parameter

It is possible to apply multiple filters against the same parameter. For example, you can filter for parts with a *Resistance* parameter greater than 10kΩ and less than 100kΩ by adding two filters for the *Resistance* parameter:

{{ image("part/multiple_filters_same_param.png", "Multiple Filters on Same Parameter") }}

#### Unit-Aware Filtering

When filtering against a parameter which has a unit defined, you can specify the value in any compatible unit. The system will automatically convert the value to the base unit defined for that parameter template.

For example, to show all parts with a *Resistance* parameter of greater than 10kΩ, you can enter `10k` or `10000` in the filter field, and the system will correctly interpret this as 10,000 ohms.

{{ image("part/filter_with_unit.png", "Unit Aware Filters") }}

#### Removing Filters

To remove a filter against a given parameter, click on the {{ icon("circle-x", color='red') }} button associated with that filter:

{{ image("part/remove_param_filter.png", "Remove Parameter Filter") }}

#### Available Filter Operators

The following filter operators are available for parameter filtering:

- `=`: Equal to
- `>`: Greater than
- `>=`: Greater than or equal to
- `<`: Less than
- `<=`: Less than or equal to
- `!=`: Not equal to
- `~`: Contains (for text parameters)

## Parameter Units

The *units* field (which is defined against a [parameter template](#parameter-templates)) defines the base unit of that template. Any parameters which are created against that unit *must* be specified in compatible units.

The in-built conversion functionality means that parameter values can be input in different dimensions - *as long as the dimension is compatible with the base template units*.

!!! info "Read Mode"
    Read more about how InvenTree supports [physical units of measure](../concepts/units.md)

### Incompatible Units

If a parameter is created with a value which is incompatible with the units specified for the template, it will be rejected:

{{ image("part/part_invalid_units.png", "Invalid Parameter Units") }}

This behaviour can be disabled if required, so that any parameter value is accepted.

### Parameter Unit Sorting

Parameter sorting takes unit conversion into account, meaning that values provided in different (but compatible) units are sorted correctly:

{{ image("part/part_sorting_units.png", "Sort by Parameter Units") }}

## Selection Lists

A *selection list* is a reusable, centrally managed set of allowed values which can be linked to one or more [parameter templates](#parameter-templates). Any parameter created against a linked template must take one of the values in the list.

Selection lists are useful when:

- The set of allowed values is large (e.g. a list of standardized color codes, package types or material grades). The `Choices` field on a parameter template is limited to 5000 characters, whereas a selection list has no limit on the number of entries.
- The same set of values is shared by multiple parameter templates, and should be maintained in a single place.
- Each value needs a human-readable label or description, in addition to the stored value.
- The values are maintained by an external system (via the API or a plugin), rather than by hand.

### Selection List Attributes

Each selection list has the following attributes:

| Attribute | Description |
| --- | --- |
| Name | The name of the selection list (*must be unique*) |
| Description | Optional description of the selection list |
| Active | Inactive lists cannot be selected when creating or editing a parameter template |
| Locked | A locked list (and its entries) cannot be modified via the API or the user interface. Refer to [locked selection lists](#locked-selection-lists) |
| Source Plugin | Optional link to the plugin which provides (and maintains) this list |
| Source String | Optional free-text string identifying the source of the list data (for example, an external URL or identifier used by a plugin) |

### Selection List Entries

Each selection list contains a number of *entries*, which define the allowed values. Each entry has the following attributes:

| Attribute | Description |
| --- | --- |
| Value | The value which is stored against a parameter when this entry is selected. Values must be unique within a given list |
| Label | The human-readable label which is displayed when selecting this entry |
| Description | Optional description of the entry, displayed alongside the label |
| Active | Only active entries are valid choices for a parameter value |

!!! info "Value vs Label"
    When a parameter value is selected from a selection list, the entry *value* (not the label) is stored as the parameter data. The label and description are used only to help the user pick the correct entry. Parameter tables, parametric filtering, exports and reports all operate on the stored value.

### Managing Selection Lists

Selection lists are managed via the *Selection Lists* panel (in the *Data Management* group) of the [Admin Center](../settings/admin.md#admin-center). Only staff users can create, edit or delete selection lists and their entries - all other users have read-only access.

- To create a new list, click the {{ icon("plus") }} button above the table and fill out the list attributes.
- Click on a list to open it. From here, the list attributes can be edited, and entries can be added, edited and deleted.
- Entries can be searched (by label or description), and multiple entries can be selected and deleted at once.

### Linking to a Parameter Template

To restrict a parameter template to the values in a selection list, edit the template and select the list in the `Selection List` field. Only *active* selection lists are available for selection. A single selection list can be linked to any number of parameter templates.

!!! warning "Choices and Selection Lists"
    A parameter template should use *either* the `Choices` field *or* a `Selection List`, not both. Leave the `Choices` field empty when linking a selection list to a template.

### Entering Parameter Values

When creating or editing a parameter whose template is linked to a selection list, the value field is displayed as a searchable dropdown, listing the *active* entries in the list by label (and description). The selected entry's value is saved as the parameter data.

The same dropdown is used when setting a default value for a [category parameter template](../settings/global.md#category-parameters).

Parameter values are validated against the selection list on the server, so the same restriction applies to values entered via the API or the [data importer](./data_import.md). A value which does not match the `value` of an active entry in the list is rejected with an *"Invalid choice for parameter value"* error. Note that this comparison is exact (and case-sensitive) and is made against the entry *value*, not its label.

### Changing a Selection List

Existing parameter values are stored as plain text, and are *not* updated when a selection list changes. In particular:

- **Editing an entry value** does not change any parameters which already use the old value.
- **Deactivating or deleting an entry** does not remove or change existing parameters which use that value. However, those parameters will fail validation the next time they are edited, until a valid value is selected.
- **Editing an entry label or description** is safe, as these are not stored against parameters.
- **Deleting a selection list** deletes all of its entries, and unlinks it from any parameter templates. The templates (and any existing parameters) are retained, but parameter values are no longer restricted to the values from the list.

To retire a value without affecting existing data, mark the entry as *inactive* rather than deleting it. Inactive entries are no longer offered when entering new values, but remain visible in the list for reference.

### Locked Selection Lists

A selection list can be marked as *locked*. This is intended for lists whose contents are maintained by a plugin or an external system, where manual changes would be overwritten or cause the list to drift from its source.

When a list is locked:

- The list attributes cannot be edited via the API or user interface (including unlocking the list)
- Entries cannot be added, edited or deleted via the API or user interface
- A *Locked* notice is displayed when viewing the list in the Admin Center

The `locked` flag is not available in the user interface. A list can only be locked (or unlocked) by a plugin, or by a system administrator via the Django admin interface.

### Plugin Provided Lists

A plugin can create and maintain its own selection lists, for example to synchronize a list of values from an external data source. Such a list typically sets the `Source Plugin` field to the providing plugin, uses the `Source String` field to record where the data came from, and is marked as [locked](#locked-selection-lists) so that it is not modified manually.

As a plugin operates directly on the database models, it can update the entries of a locked list (for example, from a [scheduled task](../plugins/mixins/schedule.md)).
