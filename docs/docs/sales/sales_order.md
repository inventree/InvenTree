---
title: Sales Orders
---

## Sales Orders

Sales orders allow tracking of which stock items are sold to [customers](./customer.md), therefore converting stock items / inventory into externally sold items.

### View Sales Orders

To navigate to the Sales Order display, select *Sales* from the main navigation menu, and *Sales Orders* from the sidebar:

{{ image("sales/so_display.png", "Sales Order display") }}

The following view modes are available:

#### Table View

*Table View* provides a list of Sales Orders, which can be filtered to display a subset of orders according to user supplied parameters.

{{ image("sales/so_list.png", "Sales Order list") }}

#### Calendar View

*Calendar View* shows a calendar display with outstanding sales orders.

{{ image("sales/so_calendar.png", "Sales Order calendar") }}

### Sales Order Status Codes

Each Sales Order has a specific status code, which represents the state of the order:

{{ statuscodes("SalesOrderStatus") }}

Sales Order Status supports [custom states](../concepts/custom_states.md).

### Sales Order Currency

The currency code can be specified for an individual sales order. If not specified, the default currency specified against the [customer](./customer.md) will be used.

### Sales Order Address

A sales order can have a specific shipping address assigned to it. The shipping address can be selected from the list of addresses assigned to the [customer](./customer.md) which is linked to the sales order.

## Create a Sales Order

Once the sales order page is loaded, click on <span class="badge inventree add">{{ icon("plus-circle") }} New Sales Order</span> which opens the "Create Sales Order" form.

A Sales Order is linked to a specific customer, select one in the list of existing customers.

!!! warning "Customers Only"
	Only companies with the "Customer" attribute enabled will be shown and can be selected

Fill out the rest of the form with the sales order information then click on <span class="badge inventree confirm">Submit</span> to create the order.

### Sales Order Reference

Each Sales Order is uniquely identified by its *Reference* field. Read more about [reference fields](../settings/reference.md).

### Add Line Items

On the sales order detail page, user can link parts to the sales order selecting the <span class="badge inventree nav side">{{ icon("list") }}</span> Line Items</span> tab then clicking on the <span class="badge inventree add">{{ icon("plus-circle") }} Add Line Item</span> button.

Once the "Add Line Item" form opens, select a part in the list.

!!! warning
    Only parts that have the "Salable" attribute enabled will be shown and can be selected

Fill out the rest of the form then click on <span class="badge inventree confirm">Submit</span>

!!! info "Discount"
    An optional [discount](../concepts/pricing.md#line-item-discount) percentage can be applied to each line item.

### Extra Line Items

While [line items](#add-line-items) must reference a particular part, extra line items are available for any other itemized information that needs to be conveyed with the order - for example freight charges or service fees. Extra line items support an optional [discount](../concepts/pricing.md#line-item-discount) percentage, the same as regular line items.

## Shipments

After all line items were added to the sales order, user needs to create one or more [shipments](#sales-order-shipments) in order to allocate stock for those parts.

In order to create a new shipment:

1. Click on the <span class="badge inventree nav side">{{ icon("truck-loading") }} Pending Shipments</span> tab
2. Click on <span class="badge inventree add">{{ icon("plus-circle") }} New Shipment</span> button, fill out the form with the shipment number (tracking number can be added but is optional) then click on <span class="badge inventree confirm">Submit</span>

Repeat the two steps above to create more shipments.

### Allocate Stock Items

After shipments were created, user can either:

* Allocate stock items for that part to the sales order (click on {{ icon("arrow-right") }} button)
* Create a build order for that part to cover the quantity of the sales order (click on {{ icon("tools") }} button)

During the allocation process, user is required to select the desired shipment that will contain the stock items.

!!! info "Variant Stock"
    If the line item references a [template part](../part/template.md), stock items for any variant of that part can also be allocated against the line item. Stock for a different [revision](../part/revision.md) of the part cannot be allocated.

!!! info "Fully Allocated Lines"
    When allocating stock against multiple selected lines, any lines which are already fully allocated are displayed with an initial quantity of zero. Enter a quantity to allocate additional stock - lines with a quantity of zero are skipped when the form is submitted.

### Auto Allocate Stock

To speed up the allocation process, use the *Auto Allocate Stock* button ({{ icon("wand") }}) available in the *Line Items* tab. This automatically finds available stock and creates the required allocations with minimal user interaction.

!!! info "Background Task"
    Auto-allocation runs as a background task. The UI will display a progress indicator while the task is running.

#### Selecting Lines to Allocate

By default, auto-allocation processes **all unallocated line items** on the order. To restrict allocation to a subset of lines, select the desired rows in the *Line Items* table before pressing the button — the dialog will indicate how many lines are selected.

#### Auto Allocation Options

The auto-allocation dialog provides the following options:

**Source Location**

Restrict stock to a specific location (and all of its sub-locations). Leave blank to consider stock from any location.

**Exclude Location**

Exclude stock from a specific location (and all of its sub-locations). Useful for reserving stock in a particular area.

**Shipment**

Optionally assign all new allocations to a specific pending shipment. Only shipments that have not yet been completed are shown.

**Interchangeable Stock**

When enabled (default), stock may be drawn from multiple stock items or locations to fulfil a single line item. When disabled, a line item is only allocated if a single stock item can cover the entire remaining quantity.

!!! warning "Take Care"
    Enabling *Interchangeable Stock* means the auto-allocation routine will combine stock from different batches or locations. Review the resulting allocations if traceability is important.

**Stock Priority**

Controls the order in which matching stock items are consumed:

| Option | Description |
| --- | --- |
| Oldest stock first (FIFO) | Stock items updated least recently are consumed first *(default)* |
| Newest stock first (LIFO) | Stock items updated most recently are consumed first |
| Smallest quantity first | Stock items with the lowest available quantity are consumed first |
| Largest quantity first | Stock items with the highest available quantity are consumed first |
| Soonest expiry date first | Stock items expiring earliest are consumed first; items with no expiry date are used last |

**Serialized Stock**

Controls whether serialized stock items are included in the auto-allocation:

| Option | Description |
| --- | --- |
| Allow any stock | Both serialized and unserialized stock items are considered *(default)* |
| Serialized stock only | Only stock items that carry a serial number are allocated |
| Unserialized stock only | Only stock items without a serial number are allocated |

#### Allocation Behaviour

The auto-allocation routine performs the following steps for each eligible line item:

1. Skips line items for *virtual* parts.
2. Skips line items that are already fully allocated.
3. Queries available stock for the line's part, applying any location and serialized-stock filters.
4. Sorts the candidates according to the chosen *Stock Priority*.
5. Greedily allocates from each stock item in turn until the remaining quantity for the line is satisfied.

#### Removing Allocations

Individual or multiple allocations can be removed from the *Allocated Stock* tab. Select the allocations to remove and use the *Delete* action.

!!! warning "Shipped Allocations Protected"
    Allocations that belong to a completed (shipped) shipment cannot be deleted.

### Check Shipment

Shipments can be marked as "checked" to indicate that the items in the shipment has been verified. To mark a shipment as "checked", open the shipment actions menu, and select the "Check" action:

{{ image("sales/so_shipment_check.png", "Check shipment") }}

The shipment will be marked as checked by the current user.

### Uncheck Shipment

If the shipment requires further verification after being marked as "checked", it can be marked as "unchecked" in a similar manner.

### Complete Shipment

To complete a shipment, click on the <span class="badge inventree nav side">{{ icon("truck-loading") }} Pending Shipments</span> tab then click on {{ icon("truck-delivery") }} button shown in the shipment table.

Fill out the "Complete Shipment" form then click on <span class="badge inventree confirm">Submit</span>.

When a shipment is completed, the allocated stock items are [consumed](../stock/consumption.md) by the sales order: they are removed from stock, and are linked to the sales order (and so to its customer). If only part of a stock item was allocated, the shipped quantity is split off into a new stock item, and the remainder stays in stock.

To view all the completed shipment, click on the <span class="badge inventree nav side">{{ icon("truck-delivery") }} Completed Shipments</span> tab. In the completed shipments table, click on each shipment to view the shipment details.

## Complete Order

Once all items in the sales order have been shipped, click on <span class="badge inventree add">{{ icon("circle-check", color="green") }} Complete Order</span> to mark the sales order as shipped. Confirm then click on <span class="badge inventree confirm">Submit</span> to complete the order.

## Cancel Order

To cancel the order, click on the {{ icon("tools") }} menu button next to the <span class="badge inventree add">{{ icon("circle-check", color="green") }} Complete Order</span> button, then click on the "{{ icon("tools") }} Cancel Order" menu option. Confirm then click on the <span class="badge inventree confirm">Submit</span> to cancel the order.

## Delete Order

A sales order cannot be deleted while any stock is shipped against it, as the order records which customer the stock was sent to. Any shipped stock must first be [returned](../stock/consumption.md#returning-consumed-stock).

## Order Scheduling

Sales orders can be scheduled for a future date, to allow for order scheduling.

### Start Date

The *Start Date* of the sales order is the date on which the order is scheduled to be issued, allowing work to begin on the order.

### Target Date

The *Target Date* of the sales order is the date on which the order is scheduled to be completed and shipped.

### Overdue Orders

If the *Target Date* of the sales order has passed, the order will be marked as *overdue*.

## Calendar view

Using the button to the top right of the list of Sales Orders, the view can be switched to a calendar view using the button {{ icon("calendar") }}. This view shows orders with a defined target date only.

This view can be accessed externally as an ICS calendar using a URL like the following:
`http://inventree.example.org/api/order/calendar/sales-order/calendar.ics`

By default, completed orders are not exported. These can be included by appending `?include_completed=True` to the URL.

## Sales Order Shipments

Shipments are used to track sales items when they are shipped to customers. Multiple shipments can be created against a [Sales Order](./sales_order.md), allowing line items to be sent to customers in multiple deliveries.

On the main Sales Order detail page, the order shipments are split into two categories, *Pending Shipments* and *Completed Shipments*:

### Pending Shipments

The *Pending Shipments* panel displays the shipments which have not yet been sent to the customer.

- Each shipment displays the items which have been allocated to it
- Pending sales order items can be allocated to these shipments
- New shipments can be created if the order is still open

{{ image("sales/pending_shipments.png", "Pending shipments") }}

#### Creating a new Shipment

To create a new shipment for a sales order, press the *New Shipment* button above the pending shipments table.

#### Completing a Shipment

To complete a shipment, press the *Complete Shipment* button associated with the particular shipment:

{{ image("sales/complete_shipment.png", "Complete shipment") }}

### Completed Shipments

{{ image("sales/completed_shipments.png", "Completed shipments") }}

### Shipment Data

Each shipment provides the following data fields:

#### Reference

A unique number for the shipment, used to identify each shipment within a sales order. By default, this value starts at `1` for the first shipment (for each order) and automatically increments for each new shipment.

#### Shipment Address

A shipping address can be optionally specified for an individual shipment. If not specified, the [shipping address assigned to the sales order](#sales-order-address) will be used.

#### Shipment Contact

An optional point of contact for the shipment (for example, the person receiving the delivery). The contact must be one of the [contacts](../concepts/company.md#contacts) assigned to the [customer](./customer.md) linked to the sales order.

#### Tracking Number

An optional field used to store tracking number information for the shipment.

#### Invoice Number

An optional field used to store an invoice reference for the shipment.

#### Link

An optional URL field which can be used to provide a link to an external URL.


All these fields can be edited by the user:

{{ image("sales/edit_shipment.png", "Edit shipment") }}

## Sales Order Settings

The following [global settings](../settings/global.md) are available for sales orders:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ globalsetting("SALESORDER_ENABLED") }}
{{ globalsetting("SALESORDER_REFERENCE_PATTERN") }}
{{ globalsetting("SALESORDER_REQUIRE_RESPONSIBLE") }}
{{ globalsetting("SALESORDER_DEFAULT_SHIPMENT") }}
{{ globalsetting("SALESORDER_EDIT_COMPLETED_ORDERS") }}
{{ globalsetting("SALESORDER_SHIP_COMPLETE") }}
{{ globalsetting("SALESORDER_SHIPMENT_REQUIRES_CHECK") }}
{{ globalsetting("SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS")}}
