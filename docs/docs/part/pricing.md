---
title: Pricing
---

## Part Pricing

!!! info "Pricing Support"
    Refer to the [Pricing Support](../concepts/pricing.md) documentation for more information on pricing support in InvenTree.

Pricing information can be determined from multiple sources:

| Pricing Source | Description | Linked to |
| --- | --- | ---|
| Internal Price | How much a part costs to make | [Part](../part/index.md) |
| Supplier Price | The price to theoretically purchase a part from a given supplier (with price-breaks) | [Supplier](../purchasing/supplier.md) |
| Purchase Cost | Historical cost information for parts purchased, and the recorded purchase cost of stock items | [Purchase Order](../purchasing/purchase_order.md), [Stock Item Costs](../stock/costs.md) |
| BOM Price | Total price for an assembly (total price of all component items) | [Part](../part/index.md) |

### Override Pricing

In addition to caching pricing data as documented in the above table, manual pricing overrides can be specified for a particular part. Both the *minimum price* and *maximum price* can be specified manually, independent of the calculated values. If an manual price is specified for a part, it overrides any calculated value.

### Sale Pricing

Additionally, the following information is stored for each part, in relation to sale pricing:

| Pricing Source | Description | Linked to |
| --- | --- | --- |
| Sale Price | How much a salable item is sold for (with price-breaks) | [Part](../part/index.md) |
| Sale Cost | How much an item was sold for | [Sales Order](../sales/sales_order.md) |

## Pricing Permissions

Access to part pricing data is controlled by the dedicated *Pricing* [user role](../concepts/permissions.md#roles). This role is separate from the *Parts* role, allowing pricing information to be restricted (or granted) independently of general part data. For example, a group may be allowed to view and edit parts, without being able to see what those parts cost.

The *Pricing* role covers the following data:

| Data | Description |
| --- | --- |
| Cached Pricing | The calculated [pricing overview](#pricing-overview) data for each part, including any [pricing overrides](#override-pricing) |
| Sale Price Breaks | The [sale pricing](#sale-pricing) defined for a salable part |
| Internal Price Breaks | The [internal pricing](#internal-pricing) defined for a part |
| Stock Item Costs | The [costs](../stock/costs.md) recorded against individual stock items (refer to the [stock item cost permissions](../stock/costs.md#permissions)) |

The permissions within the *Pricing* role apply as follows:

| Permission | Effect |
| --- | --- |
| **View** | View the *Pricing* tab on the part detail page, and see pricing information (e.g. minimum / maximum price) displayed against parts and BOM items |
| **Change** | Edit pricing overrides, manually [refresh](#manual-updates) pricing data, and edit existing price breaks |
| **Add** | Create new sale and internal price breaks |
| **Delete** | Delete sale and internal price breaks |

If a user does not have *view* permission for the *Pricing* role, the *Pricing* tab is hidden on the part detail page, and cached pricing fields are omitted from part and BOM data returned via the API.

!!! info "Other Pricing Sources"
    Some of the data used to calculate part pricing is covered by other roles. [Supplier price breaks](../purchasing/supplier.md#supplier-part-pricing) are covered by the *Purchase Orders* role. Within the *Pricing* tab, the *Purchase History* and *Supplier Pricing* sections are only displayed if the user also has *view* permission for the *Purchase Orders* role, and the *Sale Pricing* and *Sale History* sections are only displayed if the user also has *view* permission for the *Sales Orders* role.


## Pricing Tab

The pricing tab for a given Part provides all available pricing information for that part. It shows all price ranges and provides tools to calculate them.

The pricing tab is divided into different sections, based on the available pricing data.

!!! info "Pricing Data"
    As not all parts have the same pricing data available, the pricing tab display may be different from one part to the next

### Pricing Overview

At the top of the pricing tab, an *Overview* section shows a synopsis of the available pricing data:

{{ image("part/pricing_overview.png", "Pricing Overview") }}

This overview tab provides information on the *range* of pricing data available within each category. Only categories which have pricing data available are displayed.

Each price range is calculated in the [Default Currency](../concepts/pricing.md#default-currency), independent of the currency in which the original pricing information is stored. This is necessary for operations such as data sorting, price comparison, etc. Note that while the *overview* information is calculated in a single currency, the original pricing information is still available in the original currency.

Price range data is [cached in the database](#price-data-caching) when underlying pricing information changes.

!!! tip "Refresh Pricing"
    While pricing data is [automatically updated](#pricing-updates), the user can also manually refresh the pricing calculations manually, by selecting *Refresh* from the *Pricing Actions* menu in the overview section. This requires the *change* permission for the *Pricing* role.

#### Overall Pricing

The *overall pricing* range is calculated based on the minimum and maximum of available pricing data. Note that *overall pricing* is the primary source of pricing data used in other pricing calculations (such as cumulative BOM costing, for example).

### Internal Pricing

A particular Part may have a set of *Internal Price Breaks* which denote quantity pricing set by the user. Internal pricing is set independent of any external pricing or BOM data - it is determined entirely by the user. If a part is purchased from external suppliers, then internal pricing may well be left blank.

If desired, price breaks can be specified based on particular quantities.

{{ image("part/pricing_internal.png", "Internal Pricing") }}

#### Pricing Override

If the **Internal Price Override** setting is enabled, then internal pricing data overrides any other available pricing (if present).

### Purchase History

If the Part is designated as *purchaseable*, then historical purchase cost information is displayed (and used to calculate overall pricing). Purchase history data is collected from *completed* [purchase orders](../purchasing/purchase_order.md).

{{ image("part/pricing_purchase_history.png", "Purchase History") }}

#### Stock Item Costs

If the {{ globalsetting("PRICING_USE_STOCK_PRICING", short=True) }} setting is enabled, the [costs recorded against individual stock items](../stock/costs.md) are also included in the purchase cost range of the part:

- Only *Purchase* type costs are included - other costs (such as landed costs or fees) are excluded
- If a stock item has multiple *Purchase* cost entries, these are added together
- An [estimated](../stock/costs.md#estimated-costs) cost contributes its minimum and maximum unit cost to the purchase cost range
- Costs which could not be [converted](../stock/costs.md#currency-conversion) to the default currency are excluded

The {{ globalsetting("PRICING_STOCK_ITEM_AGE_DAYS", short=True) }} setting can be used to exclude older stock item costs. If set, only cost entries which were recorded (or updated) within the specified number of days are included.

### Supplier Pricing

If supplier pricing information is available, this can be also used to determine price range data.

Supplier price breaks are specified *per pack* of the supplier part. When calculating supplier pricing for a part, the price of each supplier price break is divided by the [pack quantity](../purchasing/supplier.md#supplier-part-pack-size) of the supplier part, so that the resulting price is expressed per unit of the base part. This allows pricing from supplier parts with different pack sizes to be compared directly.

!!! info "Example"
    If a supplier sells a part in packs of 100, at a price of $11.55 per pack, the supplier pricing for the part is $0.1155 per unit.

Refer to the [supplier part pricing](../purchasing/supplier.md#supplier-part-pricing) documentation for more information.

{{ image("part/pricing_supplier.png", "Supplier Pricing") }}

### BOM Pricing

If a Part is designated as an *assembly*, then the [Bill of Materials](../manufacturing/bom.md) (BOM) can be used to determine the price of the assembly. The price of each component in the BOM is used to calculate the overall price of the assembly.

{{ image("part/pricing_bom.png", "BOM Pricing") }}

#### BOM Pricing Chart

The BOM *Pricing Chart* can be displayed as either a *Pie Chart* or a *Bar Chart*. The pie chart shows the maximum total price of each item in the BOM, while the bar chart shows both the minimum and maximum total price. Note that prices are only shown for BOM items which have available pricing information.

!!! info "Complete Pricing Required"
    If pricing data is not available for all items in the BOM, the assembly pricing will be incomplete

### Variant Pricing

For *template* parts, the price of any *variants* of the template is taken into account:

{{ image("part/pricing_variants.png", "Variant Pricing") }}

### Sale Pricing

If the Part is designated as *Salable* then sale price breaks are made available. These can be configured as desired by the user, to define the desired sale price at various quantities.

{{ image("part/pricing_sale_price_breaks.png", "Sale Pricing") }}

### Sale History

If the Part is designated as *Salable* then historical sale cost information is available. Sale history data is collected from *completed* [sales orders](../sales/sales_order.md).

{{ image("part/pricing_sale_history.png", "Sale History") }}

### Price Data Caching

Pricing calculations (and conversions) can be expensive to perform. This can make pricing data for complex Bills of Material time consuming to retrieve from the server, if not handled correctly.

For this reason, all information displayed in the [pricing overview](#pricing-overview) section is pre-calculated and *cached* in the database. This ensures that when it needs to be retrieved (e.g. viewing pricing for an entire BOM) it can be accessed immediately.

Pricing data is cached in the [default currency](../concepts/pricing.md#default-currency), which ensures that pricing can be compared across multiple parts in a consistent format.

## Pricing Updates

If automated pricing updates are enabled, the pricing data updated *automatically*, and will generally be up-to-date without user interaction. Pricing data is re-calculated and cached by the [background worker](../settings/tasks.md) in the following ways:

### Response to Data Changes

When underlying pricing data changes, the cached pricing data is automatically updated. This includes (but is not limited to):

- Stock items being received against a [Purchase Order](../purchasing/purchase_order.md) with provided pricing
- [Stock item costs](../stock/costs.md) being added, edited or removed
- Stock items being sold against a [Sales Order](../sales/sales_order.md) with provided pricing
- [Bills of Material](../manufacturing//bom.md) being created or modified, which may change the pricing of an assembly

### Periodic Updates

A periodic task runs in the background to ensure that any outdated or missing pricing data is kept up-to-date. This task runs at a scheduled regular interval, as controlled via the {{ globalsetting("PRICING_UPDATE_DAYS", short=True) }} setting. The default value is 30 days, meaning that pricing data is updated at least once every 30 days. Setting this value to zero disables periodic updates.

### Manual Updates

Additionally, the user can manually recalculate pricing for a given part. This can be done from the [pricing overview](#pricing-overview) display, by pressing the "Recalculate" button.

### Disable Automatic Updates

Automatic pricing updates are enabled by default. If desired, this functionality can be disabled (via the {{ globalsetting("PRICING_AUTO_UPDATE", short=True) }} setting). If this is done, then pricing data will not be automatically updated, and the user must manually recalculate pricing data as required.

Disabling automatic pricing updates may be prudent in systems where pricing data changes frequently, but the user wants to control when the pricing data is updated. In this case, the user can manually recalculate pricing data as required.
