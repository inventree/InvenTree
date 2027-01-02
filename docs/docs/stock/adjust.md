---
title: Stock Adjustments
---

## Stock Adjustments

InvenTree provides simple yet powerful management of stock levels. Multiple stock adjustment options are available, and each type of adjustment is automatically tracked to maintain a complete stock history.

Stock adjustments can be accessed in any stock items table, by selecting one or more stock items and then using the *Stock Actions* menu above the table. Most actions are also available from the *Stock Actions* menu on the stock item detail page.

{{ image("stock/stock_options.png", "Stock Actions") }}

### Transfer Stock

Multiple stock items can be transferred (moved) to a new location in a single operation. Each item is moved to the selected location, and a [stock tracking](./tracking.md) event is recorded against each stock item.

{{ image("stock/stock_move.png", "Transfer Stock") }}

- If the quantity to transfer is less than the quantity of the stock item, the stock item is *split*: a new stock item is created at the destination location with the transferred quantity, and the original stock item retains the remaining quantity. The [parameters](../concepts/parameters.md) of the original stock item are copied to the new stock item. If the stock item has any [parameters which must be unique](../concepts/parameters.md#copying-caveats), it can only be split if the *Skip Unique Parameters* option is selected. These parameters are not copied, and remain with the original stock item.
- Stock cannot be transferred into a [structural](./index.md#structural-locations) location.
- By default, only stock items which are *in stock* can be transferred. Stock items which are installed in another item, consumed by a build order, or assigned to a customer or sales order cannot be moved. If the {{ globalsetting("STOCK_ALLOW_OUT_OF_STOCK_TRANSFER", short=True) }} setting is enabled, this check is skipped and such items can also be moved - use this setting with care.

#### Merge Into Existing Stock

Each row in the transfer form has a *Merge* option. When selected, the transferred stock is merged into an existing stock item at the destination location (if a suitable one exists), rather than creating a new stock item. A suitable stock item must be for the same part, and must meet the [merge conditions](#merge-stock) (for example, matching status, and no [conflicting parameters](#merging-parameters)). Stock items with the same batch code are preferred. If no suitable stock item exists, the stock is transferred as normal.

If the entire quantity of a stock item is transferred, it is only merged if none of its [test results](#merging-test-results) would be lost. Otherwise, it is transferred as a separate stock item.

!!! warning "Data Loss"
    [Notes](#merging-notes) recorded against a stock item are lost if the entire item is merged into an existing stock item.

The default value of the *Merge* option is set by the {{ globalsetting("STOCK_MERGE_ON_TRANSFER", short=True) }} setting.

### Allocated Stock

Stock which is allocated to a build order, sales order or transfer order is reserved for that order, and the adjustment actions protect these allocations:

- **Remove Stock** cannot remove more than the *unallocated* quantity of a stock item.
- **Transfer Stock** can either transfer the *entire* stock item (in which case the allocations move with the stock item), or a quantity no greater than the *unallocated* quantity (in which case the unallocated stock is split off and moved, and the allocated stock remains in place).

Refer to the [stock availability](./availability.md) documentation for more information on allocated and available quantities.

### Additional Row Options

When counting, adding, removing or transferring stock, each row in the adjustment form provides additional options which can be used to update the stock item in the same operation:

- **Status** - set a new [status](./status.md) for the stock item
- **Batch** - set a new [batch code](./traceability.md#batch-codes) for the stock item
- **Packaging** - set new packaging information for the stock item

Note that serialized stock items are not shown in the *Add Stock*, *Remove Stock* or *Merge Stock* forms (as the quantity of a serialized item cannot be changed), and stock items with a quantity of zero are not shown in the *Remove Stock* form.

### Add Stock

Add parts to a stock item record - for example putting parts back into stock. The in-stock quantity for each selected item is increased by the given amount.

{{ image("stock/stock_add.png", "Stock Add") }}

### Remove Stock

Use *Remove Stock* to record parts taken from stock for use.

!!! note "Stock removal API"
    Starting with API version 605, each item in a successful response to `POST /api/stock/remove/` includes the requested `quantity` and the read-only `removed_quantity`. Use `removed_quantity` to determine how many units were actually removed.

    For example, if you request 8 units from an unallocated stock item with only 3 units remaining, the response shows `"quantity": "8.00000"` and `"removed_quantity": "3.00000"`. If the item is already empty and still exists, `removed_quantity` is `"0.00000"`.

{{ image("stock/stock_remove.png", "Stock Remove") }}

### Count Stock

Count stock items (stocktake) to record the number of items in stock at a given point of time. The count for each stock item is pre-filled with its current quantity.

An optional **Location** field allows all counted items to be moved to a new location in the same operation. If all of the selected items are in the same location, this field is pre-filled with that location. If left blank, each item retains its current location.

{{ image("stock/stock_count.png", "Stock Count") }}

### Merge Stock

Users can merge two or more stock items together.

The conditions for merging stock items are the following:

- a stock item cannot be merged with itself
- only stock items referring to the same part can be merged
- supplier parts between all items have to match, unless user explicitly allows supplier parts to be different (see below)
- stock status between all items have to match, unless user explicitly allows stock status to be different (see below)
- [parameter](../concepts/parameters.md) values must not conflict between any of the items, unless user explicitly allows mismatched parameters (see [merging parameters](#merging-parameters)).
- test results must not be lost from any of the items, unless user explicitly allows test results to be discarded (see [merging test results](#merging-test-results)).

Moreover, if one of the item:

- is assigned to a sale order
- or is installed in another item
- or contains other items
- or is assigned to a customer
- or is currently in production
- or is serialized

then the merge would not be possible.

To merge stock items, select them in a stock table and choose the *Merge Stock* action:

{{ image("stock/stock_item_merge.png", "Stock Item Merge") }}

- Select the **Location** for the merged stock item
- If required, allow items with mismatched suppliers, status or parameters to be merged, or allow test results to be discarded. These options are disabled by default. Allowing [mismatched parameters](#merging-parameters) or [discarding test results](#merging-test-results) can result in data loss.
- Click on <span class="badge inventree confirm">Submit</span> to process the merge

If the conditions are met, the other stock items are merged *into* the first item in the merge form. No new stock item is created:

- The quantity of the first item is increased by the quantity of each of the other items
- The first item is moved to the selected **Location** (a location must be selected)
- Any build order and sales order allocations against the other items are moved to the first item
- Any parameters which the first item does not have are moved across from the other items
- All [attachments](../concepts/attachments.md) from the other items are moved to the first item
- The purchase price of the first item is updated to the quantity-weighted average of all merged items (prices in a different currency are converted, where an exchange rate is available)
- The other stock items are deleted. Their history is retained in the history of the part, but they no longer exist as separate stock items
- A *Merged stock items* event is recorded in the [stock tracking history](./tracking.md) of the first item

To merge stock items, check two or more items in a stock table and click on the {{ icon("packages", title="Stock Actions") }} icon above the table, then click on {{ icon("arrow-merge", title="Merge") }} menu option.

#### Merging Test Results

[Test results](./test.md) are not moved when stock items are merged. The first item keeps its own test results, and the test results of the other items are deleted along with those items.

By default, stock items cannot be merged if any test results would be lost. Test results which are identical to those of the first item (for example, results which were copied when a stock item was split) do not prevent the items from being merged.

!!! warning "Data Loss"
    If the *Discard test results* option is selected, the test results of the other items are **permanently deleted**, and cannot be restored by splitting the stock again.

After merging, the test results of the first item apply to the *entire* merged quantity, including stock which came from the other items. Check that this is appropriate before merging stock items which have been tested individually.

#### Merging Notes

!!! warning "Data Loss"
    Any notes recorded against the other items are **permanently deleted** when stock items are merged. They are not moved to the first item, and no warning is displayed. If this information must be kept, copy it to the first item before merging. This does not affect attachments, which are always kept.

#### Merging Parameters

When stock items are merged, the first item always keeps its own [parameters](../concepts/parameters.md). Parameters from the other items are only added if the first item does not have a value for that parameter.

Parameters *conflict* if any two of the items being merged have different values for the same parameter. By default, conflicting parameters prevent the items from being merged. Values which are equivalent (for example `1 m` and `100 cm`, for a parameter with units) do not conflict.

!!! warning "Data Loss"
    If the *Allow mismatched parameters* option is selected, items with conflicting parameters can be merged. The conflicting values from the other items are **permanently discarded** when those items are deleted, and cannot be restored by splitting the stock again. Check the parameters of each item before selecting this option.

    Notes recorded against a discarded parameter are also lost. This applies even if the parameter *values* match, as only the parameter from the first item is kept.

If the first item does not have a particular parameter, and the other items have conflicting values, the value is taken from whichever of those items is listed first.

### Change Status

The status of multiple stock items can be changed in a single operation, using the *Change Status* action. Select the new status (and optionally provide a note), and the status of each selected stock item is updated. Stock items which already have the selected status are not changed. Refer to the [stock status](./status.md) documentation for more information.

### Change Batch Code

The batch code of multiple stock items can be changed in a single operation, using the *Change Batch Code* action.

### Assign Stock to Customer

Stock items can be assigned directly to a [customer](../sales/customer.md) using the *Assign Stock* action, without creating a [sales order](../sales/sales_order.md). This is useful for recording stock which has been supplied to a customer outside of the normal sales order process.

The following conditions must be met:

- The selected company must be a *customer*
- Each stock item must be *in stock*
- The part must be *salable*
- The stock item must not be allocated to any build order, sales order or transfer order

The entire quantity of each selected stock item is assigned to the customer. Once assigned, the stock item is no longer *in stock* - it is removed from its location, and a *Sent to customer* event is recorded in the [stock tracking history](./tracking.md).

### Return Stock

A stock item which has been assigned to a customer, or consumed by a [build order](../manufacturing/build.md), can be returned into stock using the *Return Stock* action on the stock item detail page. Select the location to return the stock item to (which cannot be a structural location), and optionally a new status for the returned stock.

- If a quantity less than the full quantity of the stock item is returned, the stock item is split, and only the returned quantity is placed back into stock. The [parameters](../concepts/parameters.md) of the original stock item are copied to the new stock item. If the stock item has any [parameters which must be unique](../concepts/parameters.md#copying-caveats), it can only be split if the *Skip Unique Parameters* option is selected. These parameters are not copied, and remain with the original stock item.
- If the *Merge* option is selected, and the stock item was originally split from another stock item which is in the same location, the returned stock is merged back into that original stock item. If the items have [conflicting parameters](#merging-parameters), or any [test results](#merging-test-results) would be lost, the returned stock is kept as a separate stock item.

Once returned, the stock item is *in stock* again, and is no longer assigned to the customer (or build order).

!!! info "Return Orders"
    To manage returns from customers using a formal process, refer to the [return order](../sales/return_order.md) documentation.

### Serialize Stock

A stock item for a [trackable part](../part/index.md#trackable) can be *serialized*, which splits some (or all) of its quantity into individual stock items, each with a quantity of 1 and a unique [serial number](./traceability.md#serial-numbers). [Parameters](../concepts/parameters.md) are copied to each of the new stock items.

If the stock item has any [parameters which must be unique](../concepts/parameters.md#copying-caveats), it can only be serialized if the *Skip Unique Parameters* option is selected.

!!! warning "Data Loss"
    Skipped parameters are not copied to the new stock items. If the *entire* quantity is serialized, and the original stock item is deleted when depleted, the skipped parameters are **permanently lost**. Record these values before serializing the stock item.

### Convert Stock Item

A stock item can be converted to a different part within the same [template / variant](../part/template.md) tree, using the *Convert* action on the stock item detail page. This is useful when a stock item was recorded against the wrong variant, or against the template part rather than a specific variant.

A stock item can be converted to:

- Any variant of its current part
- The template part (direct parent) of its current part
- Any other variant of that template part (i.e. a "sibling" variant)

Only *active* parts which are not *virtual* are available as conversion options. A stock item which is linked to a [supplier part](../purchasing/supplier.md#supplier-parts) cannot be converted. The *Convert* action is only displayed for stock items of a template part, or of a variant part.

### Delete Stock

Multiple stock items can be deleted in a single operation, using the *Delete Stock* action. This action requires the *delete* permission for the [stock role](../concepts/permissions.md#roles).

Serialized stock items can only be deleted if the {{ globalsetting("STOCK_ALLOW_DELETE_SERIALIZED", short=True) }} setting is enabled.

!!! warning "Deleting Stock"
    Deleting a stock item permanently removes it from the system. To record that stock has been used or is no longer available, consider using the *Remove Stock* action (to reduce the quantity), or changing the status of the stock item, instead.
