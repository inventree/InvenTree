---
title: Stock Status
---

## Stock Status

Each [Stock Item](./index.md#stock-item) has a *status* attribute, which serves to identify the current condition of the individual stock item.

Certain stock item status codes will restrict the availability of the stock item.

Below is the list of available stock status codes and their meaning:

{{ statuscodes("StockStatus") }}

Of these, only *OK*, *Attention needed*, *Damaged* and *Returned* count as "available" stock - the remainder are excluded from availability calculations.

The *status* of a given stock item is displayed on the stock item detail page:

{{ image("stock/stock_status_label.png", title="Stock status label") }}

### Custom Status Codes

Stock Status supports [custom states](../concepts/custom_states.md).

### Default Status Code

The default status code for any newly created Stock Item is <span class='badge inventree success'>OK</span>

## Update Status

To update the status code for an individual stock item, open the *Edit Stock Item* dialog and then select the required status code in the *Status* field

{{ image("stock/stock_status_edit.png", title="Edit stock item status") }}

### Update Multiple Items

To update the status of multiple stock items at once, select the stock items in a stock table, and then select *Change Status* from the *Stock Actions* menu above the table. Select the new status (and optionally enter a note):

{{ image("stock/stock_status_edit_multiple.png", title="Change status of multiple stock items") }}

When the form is submitted, the status of each selected stock item is updated. Stock items which already have the selected status are not changed. Each change is recorded in the [stock tracking history](./tracking.md) of the stock item.

### Update Status During Stock Adjustment

The status of a stock item can also be changed as part of a [stock adjustment](./adjust.md#additional-row-options). When counting, adding, removing or transferring stock, each row of the adjustment form provides an option to set a new status for that stock item.

!!! info "Availability"
    Stock items located in a stock location marked as [Exclude from Stock](./index.md#exclude-from-stock) are not counted as available, regardless of their status.
