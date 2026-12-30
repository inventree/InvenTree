---
title: Purchase Order
---

## Purchase Orders

Purchase orders allow to track which parts are bought from suppliers and manufacturers, therefore converting externally bought items into stock items / inventory.

### View Purchase Orders

To navigate to the Purchase Order display, select *Purchasing* from the main navigation menu, and *Build Orders* from the sidebar:

{{ image("purchasing/po_display.png", "Purchase Order Display") }}

The following view modes are available:

#### Table View

*Table View* provides a list of Purchase Orders, which can be filtered to display a subset of orders according to user supplied parameters.

{{ image("purchasing/po_list.png", "Purchase Order List") }}

#### Calendar View

*Calendar View* shows a calendar display with outstanding purchase orders, based on the various dates specified for each order.

{{ image("purchasing/po_calendar.png", "Purchase Order Calendar") }}

### Purchase Order Status Codes

Each Purchase Order has a specific status code which indicates the current state of the order:

{{ statuscodes("PurchaseOrderStatus") }}

Purchase Order Status supports [custom states](../concepts/custom_states.md).

### Purchase Order Currency

The currency code can be specified for an individual purchase order. If not specified, the default currency specified against the [supplier](./supplier.md) will be used. Additionally, the currency can be specified separately for each line item.

So, when determining the cost of each line item in the purchase order, the following order of precedence is used:

1. Line item currency
2. Purchase order currency
3. Supplier currency
4. Default (base) currency

## Create Purchase Order

Once the purchase order page is loaded, click on <span class="badge inventree add">{{ icon("plus-circle") }} New Purchase Order</span> which opens the "Create Purchase Order" form.

A purchase order is linked to a specific supplier, select one in the list of existing suppliers.

!!! warning
	Only companies with the "Supplier" attribute enabled will be shown and can be selected

Fill out the rest of the form with the purchase order information then click on <span class="badge inventree confirm">Submit</span>

### Receiving Company and Delivery Address

The *receiving company* field specifies which [internal company](../concepts/company.md#internal-companies) is receiving the items in this order. Only companies marked as internal can be selected.

When a new purchase order is created, the receiving company defaults to the [default internal company](../concepts/company.md#default-internal-company), if one is configured. If no default is configured, and exactly one internal company exists, that company is selected automatically.

The *delivery address* field specifies where the items should be delivered. The selected address must belong to the receiving company.

### Purchase Order Reference

Each Purchase Order is uniquely identified by its *Reference* field. Read more about [reference fields](../settings/reference.md).

### Add Line Items

On the purchase order detail page, user can link parts to the purchase order selecting the <span class="badge inventree nav side">{{ icon("list") }} Order Items</span> tab then clicking on the <span class="badge inventree add">{{ icon("plus-circle") }} Add Line Item</span> button.


Once the "Add Line Item" form opens, select a supplier part in the list.

!!! warning
    Only parts from the supplier selected for the purchase order will be shown and can be selected

Fill out the rest of the form then click on <span class="badge inventree confirm">Submit</span>

!!! info "Auto Pricing"
    Enable the *Auto Pricing* option to automatically calculate the line item's *Unit Price* from the [supplier part pricing data](../part/pricing.md#supplier-pricing), based on the line item quantity. While enabled, the *Unit Price* field is calculated automatically and cannot be edited manually. This option is disabled by default.

!!! info "Discount"
    An optional [discount](../concepts/pricing.md#line-item-discount) percentage can be applied to each line item.

#### Upload File

It is possible to upload an exported purchase order from the supplier instead of manually entering each line item. To start the process, click on <span class="badge inventree confirm">{{ icon("upload") }} Upload File</span> button next to the <span class="badge inventree add">{{ icon("plus-circle") }} Add Line Item</span> button and follow the steps.

!!! info "Supported Formats"
	This process only supports tabular data and the following formats are supported: CSV, TSV, XLS, XLSX, JSON and YAML

### Extra Line Items

While [line items](#add-line-items) must reference a particular supplier part, extra line items are available for any other itemized information that needs to be conveyed with the order - for example freight charges or service fees. Extra line items support an optional [discount](../concepts/pricing.md#line-item-discount) percentage, the same as regular line items.

## Issue Order

Once all the line items were added, click on the {{ icon("send", title="Issue") }} button on the main purchase order detail panel and confirm the order has been submitted.

## Receive Line Items

After receiving all the items from the order, the purchase order will convert the line items into stock items / inventory.

There are two options to mark items as "received":

* either individually: click on {{ icon("clipboard-check") }} button on each line item
* or globally: click on the {{ icon("clipboard-check") }} button on the main purchase order detail panel and confirm all items in the order have been received.

!!! note "Permissions"
	Marking line items as received requires the "Purchase order" ADD permission.

### Item Location

When receiving items from a purchase order, the location of the items must be specified. There are multiple ways to specify the location:

* **Order Destination**: The *destination* field of the purchase order can be set to a specific location. When receiving items, the location will default to the destination location. If the [Default Receive Location](#purchase-order-settings) setting is configured, the *destination* field will be pre-filled with this location when creating a new purchase order.

* **Line Item Location**: Each line item can have a specific location set. When receiving items, the location will default to the line item location. *Note: A destination specified at the line item level will override the destination specified at the order level.*

### Fully Received Lines

Any selected lines which have already been fully received are displayed in the form with an initial quantity of zero. If more items are delivered than were ordered, enter a quantity to receive the additional stock. Lines with a quantity of zero are skipped when the form is submitted.

### Received Items

Each item marked as "received" is automatically converted into a stock item.

!!! info "Virtual Parts"
    Line items which reference a [virtual part](../part/virtual.md#purchase-orders) are marked as received, but no stock item is created.

To see the list of stock items created from the purchase order, click on the <span class="badge inventree nav side">{{ icon("arrow-right") }} Received Items</span> tab.

### Serial Numbers

If the part being received is [trackable](../part/trackable.md), serial numbers can optionally be entered at the point of receipt. If provided, an individual (serialized) stock item is created for each unit received.

Unless the part is configured to [require serial numbers](../part/trackable.md#require-serial-numbers), serial numbers are *not* required to receive a trackable part - if left blank, a single (non-serialized) stock item is created for the received quantity. This is useful, for example, when receiving a batch of units against an [external build order](../manufacturing/external.md) which will be [serialized later](../part/trackable.md#build-outputs-without-serial-numbers) in the manufacturing process.

### Custom Validation

Additional rules for receiving line items can be enforced by a [validation plugin](../plugins/mixins/validation.md#purchase-order-receive).

If a plugin rejects a line item, the error message is displayed against that line item in the receive form, and no items are received until the problem is corrected.

### Item Cost

When items are received against a purchase order line which has a price, a *purchase* [cost entry](../stock/costs.md) is recorded against each of the created stock items:

- The line price is per supplier pack, so it is divided by the [pack quantity](./supplier.md#supplier-part-pack-size) of the supplier part to give a cost per (base) unit of the stock item
- The cost is recorded in the currency of the purchase order line item
- The cost is also converted to the [default currency](../concepts/pricing.md#default-currency) of the system, at the exchange rate at the time of receipt. Both the original and the converted values are stored, and the unit cost of the stock item is calculated from the converted values

If the line has no price (or a price of zero), no cost is recorded against the received stock items - refer to the [stock item costs](../stock/costs.md#receiving-purchase-orders) documentation.

Recording these costs does not require the *pricing* role - users who can receive items against a purchase order can assign the incoming cost. Viewing stock item costs requires the *pricing* role.

Additional costs (such as freight charges, once the invoice arrives) can be added to the received stock items afterwards. Refer to the [stock item costs](../stock/costs.md) documentation for more information.

## Bundled Items

Some suppliers only sell a group of components as a single bundled or "kit" product, rather than as individual purchasable line items - for example, a fastener kit containing an assortment of different screws, or a "starter kit" containing several components required for a particular use case.

Rather than receiving the bundle as a single opaque stock quantity, InvenTree allows the bundle to be modelled as an assembly, so that it can be broken apart into its individual components once required:

1. Create a part to represent the bundle itself, and mark it as an [assembly](../part/index.md#assembly)
2. Link a [supplier part](./supplier.md#supplier-parts) to the bundle part, representing how it is purchased from the supplier
3. Define a [Bill of Materials](../manufacturing/bom.md) for the bundle part, listing each of the individual components and the quantity contained within a single bundle
4. Create and receive a purchase order against the bundle's supplier part, as normal - a single stock item is created for the bundle, retaining the purchase cost and source purchase order of the order as a whole

Once the individual components are actually required, the received bundle stock item can be [disassembled](../stock/disassemble.md) into its component parts. The cost and traceability data (batch code, source purchase order) of the original bundle are automatically apportioned across the newly generated component stock items.

!!! tip "Pack Size vs Bundled Items"
    A supplier part with a [pack size](./supplier.md#supplier-part-pack-size) greater than one still represents multiple units of the *same* part - the pack size simply determines how many physical units are added to stock per unit ordered. A *bundled* item is different: a single supplier part represents an assortment of *different* components, which must be disassembled before the individual components can be used or sold separately.

## Complete Order

Once the quantity of all __received__ items is equal or above the quantity of all line items, the order will be automatically marked as __complete__.

It is also possible to complete the order before all items were received (or if there were missing items).
To do so, click on the {{ icon("circle-check", color="green") }} button on the main purchase order detail panel and confirm the order was completed.

## Cancel Order

In the event that the order won't be processed, user has the option of cancelling the order instead.
To do so, simply click on the {{ icon("circle-x", color="red") }} button on the main purchase order detail panel and confirm the purchase order has been cancelled.

## Duplicate Purchase Order

Duplicating a Purchase Order allows the user to quickly create a new *copy* of an existing order, using the same supplier and line item information.

To duplicate an existing order, select the *Duplicate Order* action from the menu in the top-right of the screen (as shown below):

{{ image("purchasing/po_duplicate.png", "Duplicate Purchase Order") }}

This opens the following dialog, where you can adjust the parameters of the new order before proceeding to actually create the new order. You can see in the screenshot below that some extra options are provided in this form, to control duplication of individual line items.

{{ image("purchasing/po_duplicate_2.png", "Duplicate Purchase Order") }}

A new purchase order is then created based on the currently selected order:

{{ image("purchasing/po_duplicate_3.png", "Duplicate Purchase Order") }}

## Order Scheduling

Purchase orders can be scheduled for a future date, to allow for planning of future orders.

### Start Date

The *Start Date* of the purchase order is the date on which the order is scheduled to be issued to the supplier.

### Target Date

The *Target Date* of the purchase order is the date on which the order is expected to be completed / received from the supplier.

### Overdue Orders

If the *Target Date* of the purchase order is reached but the order has not been completed, the order will be marked as *overdue*.

## Calendar view

Using the button to the top right of the list of Purchase Orders, the view can be switched to a calendar view using the button {{ icon("calendar") }}. This view shows orders with a defined target date only.

This view can be accessed externally as an ICS calendar using a URL like the following:
`http://inventree.example.org/api/order/calendar/purchase-order/calendar.ics`

by default, completed orders are not exported. These can be included by appending `?include_completed=True` to the URL.

## Purchase Order Settings

The following [global settings](../settings/global.md) are available for purchase orders:

| Name | Description | Default | Units |
| ---- | ----------- | ------- | ----- |
{{ globalsetting("PURCHASEORDER_ENABLED") }}
{{ globalsetting("PURCHASEORDER_REFERENCE_PATTERN") }}
{{ globalsetting("PURCHASEORDER_REQUIRE_RESPONSIBLE") }}
{{ globalsetting("PURCHASEORDER_EDIT_COMPLETED_ORDERS") }}
{{ globalsetting("PURCHASEORDER_AUTO_COMPLETE") }}
{{ globalsetting("PURCHASEORDER_MERGE_LINE_ITEMS") }}
{{ globalsetting("PURCHASEORDER_DEFAULT_RECEIVE_LOCATION") }}
