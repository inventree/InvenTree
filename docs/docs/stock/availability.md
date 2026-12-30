---
title: Stock Availability
---

## Stock Availability

Each stock item represents a physical quantity of a particular part in a specific location. Given the complexities of tracking stock across multiple locations, reservations, and allocations, it is important to understand whether a stock item is actually available for use.

There are multiple terms used in InvenTree to describe stock availability:

### Required

The *Required* quantity indicates the total number of a certain [part](../part/index.md) that is needed to fulfill all current orders, builds, or other commitments. This is independent of the actual stock levels.

### In Stock

The *In Stock* quantity represents the total number of items physically present in the stock location, regardless of their allocation or reservation status.

For example, if a stock item has a quantity of 100, it means there are 100 units of that part physically present in the specified location.

#### Stock Which Is Not "In Stock"

Not every stock item counts towards the *In Stock* quantity. A stock item is **not** considered to be *in stock* if any of the following apply:

- Its [status](./status.md) is not one of the *available* status codes (for example, *Destroyed*, *Lost* or *Quarantined*)
- Its quantity is zero
- It has been assigned to a customer, or shipped against a sales order
- It is [installed](./tracking.md#installed-stock-items) inside another stock item
- It has been consumed by a build order
- It is a build output which is still in production
- It is located in a stock location which is marked as [Exclude from Stock](./index.md#exclude-from-stock)

Stock items which are not *in stock* are not counted towards the stock levels of the part, and cannot be allocated to orders.

When calculating the total stock for a [template part](../part/template.md), stock for all of its variant parts is included.

### Allocated

The *Allocated* quantity indicates the number of stock items that have been reserved for specific orders, builds, or other commitments. This number is specified against each stock item when it is allocated.

For example, if a stock item has an *In Stock* quantity of 100, and 30 units have been allocated to fulfill orders, then the *Allocated* quantity is 30. In this case the *In Stock* quantity remains 100, until the allocated quantity is actually consumed.

The *Allocated* quantity is normally less than or equal to the *In Stock* quantity. However, it is possible for a stock item to become *over-allocated* - for example, if the stock quantity is reduced by a [stock count](./adjust.md#count-stock) after the stock has been allocated. In this case, the *Allocated* quantity is greater than the *In Stock* quantity.

### Available

The *Available* quantity for a given stock item is the difference between the *In Stock* quantity and the *Allocated* quantity.

For example, if a stock item has an *In Stock* quantity of 100, and 30 units have been allocated, then the *Available* quantity is 70.

The *Available* quantity is never less than zero. If a stock item is over-allocated, the *Available* quantity is zero.

## Consumed or Depleted Stock

Stock leaves inventory in one of two ways:

- **Consumed** - the stock is used by another object, for example when a build order is completed, a sales order shipment is completed, a stock item is installed into another item, or stock is assigned to a customer. The consumed quantity is split off into a separate stock item, which is retained (for traceability) but is no longer *In Stock*. Refer to [Stock Consumption](./consumption.md) for further information.
- **Depleted** - the stock quantity is reduced (e.g. by removing stock), without recording what it was used for.

In either case, the *In Stock* (and *Available*) quantity for the part is reduced accordingly.

### Delete on Deplete

Stock items can be designated with the `Delete on Deplete` flag. When this flag is set, if the stock quantity of the item reaches zero, the stock item will be automatically deleted from the system.

The default value of this flag for new stock items is set by the {{ globalsetting("STOCK_DELETE_DEPLETED_DEFAULT", short=True) }} setting.

A depleted stock item is **not** deleted (even if the flag is set) if:

- The stock item is serialized (serialized stock items are never deleted on depletion)
- Other stock items are installed inside it
- It has been assigned to a sales order
- It is allocated to a build order, or has active allocations against a sales order or transfer order
- It is referenced by a return order line item

In these cases, the stock item is retained with a quantity of zero.

## Part Stock Levels

There are multiple ways to view the overall stock levels for a given part across all stock items and locations.

### Stock Overview

Each [part](../part/index.md) page displays an overview of the stocktotal stock levels across all locations. This page shows the total *In Stock*, *Allocated*, and *Available* quantities for the part, aggregated across all stock items:

{{ image("stock/stock_overview.png", title="Stock overview") }}

In the example above, the "Red Widget" part has the following stock levels:

| Metric | Quantity | Description |
| ------ | -------- | ----------- |
| In Stock | 138 | There are 138 physical units of the Red Widget part across all stock locations. |
| Available | 123 | Only 123 units are available for allocation, as 15 units have already been allocated to fulfill orders. |
| Required | 657 | A total of 657 units of the Red Widget part are needed to fulfill all current orders and builds. |
| Deficit | 519 | There is a deficit of 519 units, meaning that the current available stock is insufficient to meet the required quantity. |

### Stock Details

The *Part Detail* view displays additional information regarding the stock levels for the part:

{{ image("stock/stock_detail.png", title="Stock detail") }}

Here we can see that:

- There are 138 units of the Red Widget part physically in stock across all locations.
- Of this quantity, 15 units have been allocated to fulfill orders, leaving 123 units available for allocation.
- A total of 657 units are required to fulfill all current orders and builds.
- 645 units are required to fulfil outstanding build orders, of which 15 units have already been allocated.
- 12 units are required to fulfil outstanding sales orders, none of which have been allocated yet.

### Allocations Tab

To view further details regarding which stock items have been allocated, the *Allocations* tab on the part view can be used.

This tab displays a complete overview of where the stock items for this part are allocated, against any open orders:

#### Build Order Allocations

{{ image("stock/build_order_allocations.png", title="Build order allocations") }}

#### Sales Order Allocations

{{ image("stock/sales_order_allocations.png", title="Sales order allocations") }}
