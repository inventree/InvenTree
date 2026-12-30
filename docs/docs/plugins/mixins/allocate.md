---
title: Allocate Mixin
---

## AllocateMixin

The `AllocateMixin` class enables plugins to customize how stock items are automatically allocated against [build orders](../../manufacturing/build.md) and [sales orders](../../sales/sales_order.md).

When a user triggers "auto allocation" of stock against an order, InvenTree first determines a list of candidate stock items for each line, using the default allocation rules (e.g. in-stock, matching part / variant / substitute, location, serialization, etc). Before this candidate list is used to actually create the stock allocations, it is passed through any active plugins which implement the `AllocateMixin` class - allowing a plugin to filter, reorder, or otherwise adjust which stock items are used.

!!! info "Multi Plugin Support"
    If multiple plugins are active which implement the `AllocateMixin` methods, they are called in turn - each plugin receives the (possibly already adjusted) output of the previous plugin.

!!! info "Default Behavior"
    Neither method needs to be implemented by a plugin. If a method is not overridden - or if it returns `None` - the provided list of stock items is passed through unmodified.

!!! warning "Error Handling"
    If a plugin method raises an exception, or returns a value which cannot be converted to a list, the error is logged to the [error log](../../settings/logs.md) and the plugin's result is ignored. The candidate list is passed unmodified to the next plugin.

Auto-allocation requested via the "Auto Allocate" action runs in the [background worker](../../start/processes.md#background-worker), not in the web request which triggered it. The exception is tracked stock which is auto-allocated when new serialized build outputs are created - this runs within the web request, and only the `location` option is provided.

### Allocation Options

Both methods receive the options which the user selected when auto-allocation was triggered, as keyword arguments. The available options depend on the order type, and on how auto-allocation was triggered - so a plugin should use `kwargs.get(...)` to access them, and must accept `**kwargs`.

| Option | Build Order | Sales Order | Description |
| --- | --- | --- | --- |
| `location` | Yes | - | Only stock within this location (or its sublocations) is considered |
| `exclude_location` | Yes | - | Stock within this location (or its sublocations) is excluded |
| `interchangeable` | Yes | Yes | Stock may be taken from multiple stock items to satisfy a line |
| `substitutes` | Yes | - | Substitute parts may be allocated |
| `optional_items` | Yes | - | Optional BOM items are allocated |
| `stock_sort_by` | Yes | Yes | The ordering applied to candidate stock items |
| `serialized_stock` | - | Yes | Whether serialized, unserialized or all stock items are considered |
| `line_ids` | Yes | - | Only these line items are allocated |
| `quantity` | Yes | - | Allocate stock for this build quantity |
| `allow_over_allocation` | Yes | - | Allocate stock for the build quantity, even if this exceeds the outstanding requirement (only when completing build outputs) |

The location and line item options for sales orders are applied before the plugin is called, but are not passed through to the plugin.

### Build Order Allocation

The `filter_build_allocation` method is called when automatically allocating stock against a [build order](../../manufacturing/build.md) - for both "tracked" and "untracked" stock items.

Note that this method is called *once per candidate list*:

- **Untracked stock:** Called once for each `BuildLine` which is not yet fully allocated. The candidate list is sorted by match type (direct part matches first, then variants, then substitutes), and then according to the `stock_sort_by` option within each group.
- **Tracked stock:** Called once for each combination of serialized build output and tracked `BuildLine`. The build output itself is *not* passed to the method. The candidate list contains only stock items with the same serial number as the build output.

The returned list affects the allocation as follows:

- **Untracked stock:** Stock is allocated from the returned items, in order, until the line is fully allocated. If more than one stock item is returned, and the `interchangeable` option is not set, no stock is allocated against the line.
- **Tracked stock:** A stock item is only allocated if *exactly one* stock item is returned.

::: plugin.base.integration.AllocateMixin.AllocateMixin.filter_build_allocation
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Sales Order Allocation

The `filter_sales_order_allocation` method is called when automatically allocating stock against a [sales order](../../sales/sales_order.md). It is called once for each line item which is not yet fully allocated. The candidate list is sorted according to the `stock_sort_by` option.

Stock is allocated from the returned items, in order, until the line is fully allocated. If more than one stock item is returned, and the `interchangeable` option is not set, stock is only allocated from the first item which can cover the entire outstanding quantity.

::: plugin.base.integration.AllocateMixin.AllocateMixin.filter_sales_order_allocation
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Sample Plugin

A sample plugin which implements custom allocation filtering is provided in the InvenTree source code. It excludes any stock item with a batch code of `REJECT` from being automatically allocated:

::: plugin.samples.integration.allocate_sample.SampleAllocatePlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
