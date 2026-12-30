---
title: Transfer Orders
---

## Transfer Orders

Transfer orders provide a method for requesting stock to be moved from one location to another. It does not replace the existing on-demand stock transaction options, but lets you "document" many transactions from a single view.

### Enabling Transfer Orders

Transfer orders are **disabled by default**. To use transfer orders, enable the {{ globalsetting("TRANSFERORDER_ENABLED", short=True) }} setting (see [Transfer Order Settings](#transfer-order-settings) below).

Access to transfer orders is controlled by the *Transfer Order* [role](../concepts/permissions.md#roles). Users without the *view* permission for this role cannot see transfer orders, and the *change* permission is required to issue, complete, hold or cancel an order, and to allocate stock against it.

### View Transfer Orders

To navigate to the Transfer Order display, select *Stock* from the main navigation menu, and *Transfer Orders* from the sidebar:

{{ image("stock/transfer_order_display.png", "Transfer Order display") }}

The following view modes are available:

#### Table View

*Table View* provides a list of Transfer Orders, which can be filtered to display a subset of orders according to user supplied parameters.

{{ image("stock/transfer_order_list.png", "Transfer Order list") }}

#### Calendar View

*Calendar View* shows a calendar display with outstanding transfer orders.

{{ image("stock/transfer_order_calendar.png", "Transfer Order calendar") }}

#### Parametric View

*Parametric View* displays a table of transfer orders along with their [parameters](../concepts/parameters.md), which can be used to filter and sort the orders by parameter value.

### Transfer Order Status Codes

Each Transfer Order has a specific status code, which represents the state of the order:

{{ statuscodes("TransferOrderStatus") }}

Transfer Order Status supports [custom states](../concepts/custom_states.md).

### Transfer Order Parameters

The following parameters are available for each Transfer Order, and can be edited by the user:

| Parameter | Description |
| --- | --- |
| Reference | Transfer Order reference e.g. '001' |
| Description | Description of the Transfer Order |
| Project Code | Project Code of the Transfer Order |
| Source Location | Default stock location to allocate stock items from. This pre-fills the location filter when allocating stock, but does not restrict which stock items can be allocated |
| Destination Location | Stock location where the stock will be transferred |
| Consume Stock | Rather than transfer the stock to the destination, "consume" it by removing the specified quantity from the allocated stock item. Note that this *depletes* the stock quantity - it is not [consumed](./consumption.md) by another object |
| Start Date | The scheduled start date for the transfer |
| Target Date | Target date for transfer completion |
| External Link | Link to external webpage |
| Responsible | User (or group of users) who is responsible for the transfer |
| Notes | Transfer notes, supports markdown |

## Create a Transfer Order

Once the transfer order page is loaded, click on <span class="badge inventree add">{{ icon("plus-circle") }} New Transfer Order</span> which opens the "Create Transfer Order" form.

Fill out the rest of the form with the transfer order information then click on <span class="badge inventree confirm">Submit</span> to create the order.

### Transfer Order Reference

Each Transfer Order is uniquely identified by its *Reference* field. Read more about [reference fields](../settings/reference.md).

### Add Line Items

On the transfer order detail page, user can link parts to the transfer order selecting the <span class="badge inventree nav side">{{ icon("list") }}</span> Line Items</span> tab then clicking on the <span class="badge inventree add">{{ icon("plus-circle") }} Add Line Item</span> button.

Once the "Add Line Item" form opens, select a part in the list.

!!! warning
    Only parts which are *active* and not *virtual* will be shown and can be selected.

Fill out the rest of the form then click on <span class="badge inventree confirm">Submit</span>

### Allocate Stock Items

After line items have been created, the following actions are available for each line item:

* **Allocate Stock**: allocate stock items for that part to the transfer order
* **Allocate serials**: allocate serialized stock items by entering serial numbers (trackable parts only)
* **Build stock**: create a build order for that part, to cover the quantity of the transfer order (assembly parts only)
* **Order stock**: order the part from a supplier (purchaseable parts only)

!!! info "Fully Allocated Lines"
    When allocating stock against multiple selected lines, any lines which are already fully allocated are displayed with an initial quantity of zero. Enter a quantity to allocate additional stock - lines with a quantity of zero are skipped when the form is submitted.

Stock allocated against the order is displayed in the *Allocated Stock* panel.

### Issue Order

A new transfer order has the *Pending* status. Once the order is ready to proceed, click on the <span class="badge inventree confirm">Issue Order</span> button to issue it. The order must be issued before it can be completed.

### Hold Order

A pending or issued order can be placed on hold, by selecting *Hold* from the *Order Actions* menu. An order which is on hold can be issued again using the <span class="badge inventree confirm">Issue Order</span> button.

### Complete Order

Once the order has been issued, click on <span class="badge inventree add">{{ icon("circle-check", color="green") }} Complete Order</span> to complete the transfer. Confirm then click on <span class="badge inventree confirm">Submit</span> to complete the order.

The order can only be completed if:

* A *Destination Location* is set (unless the order is set to *Consume Stock*)
* All line items are fully allocated, unless the *Accept Incomplete Allocation* option is selected in the completion form

When the order is completed, each allocated stock item is transferred to the destination location (or consumed). If the quantity of an allocated stock item has been reduced since it was allocated, only the remaining quantity is transferred. Allocated stock items which have since been fully depleted are skipped.

### Transferred Stock

After the transfer order is completed, the *Allocated Stock* panel is renamed to <span class="badge inventree nav side">{{ icon("list") }}</span> Transferred Stock</span>, showing which stock was affected.

!!! warning
    Similar to received stock on purchase orders, this tab will only be accurate while the affected stock items still exist. Furthermore, if the stock item is depleted while using the "consume" parameter, it will not appear here unless "delete on deplete" is turned off for this stock item

### Cancel Order

A transfer order which is pending, issued or on hold can be cancelled. To cancel the order, select *Cancel* from the *Order Actions* menu. Confirm then click on the <span class="badge inventree confirm">Submit</span> to cancel the order.

Cancelling an order removes all stock allocations against the order.

## Notifications

When a transfer order is issued or cancelled, a [notification](../part/notification.md) is sent to:

- The *Responsible* owner of the order (excluding the user who created the order)
- Any users who are subscribed to notifications for the parts in the order's line items

## Order Scheduling

Transfer orders can be scheduled for a future date, to allow for order scheduling.

### Start Date

The *Start Date* of the transfer order is the date on which the order is scheduled to be issued, allowing work to begin on the order.

### Target Date

The *Target Date* of the transfer order is the date on which the order is scheduled to be completed.

### Overdue Orders

If the *Target Date* of the transfer order has passed, the order will be marked as *overdue*.

## Calendar view

Using the button to the top right of the list of Transfer Orders, the view can be switched to a calendar view using the button {{ icon("calendar") }}. This view shows orders with a defined target date only.

This view can be accessed externally as an ICS calendar using a URL like the following:
`http://inventree.example.org/api/order/calendar/transfer-order/calendar.ics`

By default, completed orders are not exported. These can be included by appending `?include_completed=True` to the URL.

## Transfer Order Settings

The following [global settings](../settings/global.md) are available for transfer orders:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ globalsetting("TRANSFERORDER_ENABLED") }}
{{ globalsetting("TRANSFERORDER_REFERENCE_PATTERN") }}
{{ globalsetting("TRANSFERORDER_REQUIRE_RESPONSIBLE") }}
{{ globalsetting("TRANSFERORDER_EDIT_COMPLETED_ORDERS") }}
