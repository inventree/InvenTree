---
title: Stock Item Costs
---

## Stock Item Costs

InvenTree records what each individual [stock item](./index.md) actually *cost*. Where [part pricing](../part/pricing.md) describes what a part *should* cost (from supplier price breaks, BOM data, etc.), stock item costs track the real costs associated with a particular batch of stock - such as the price paid to the supplier, freight and import duty, or fees.

!!! info "Cost vs. Price"
    Refer to the [pricing terminology](../concepts/pricing.md#terminology) documentation for the distinction between *cost* and *price* within InvenTree.

A stock item can have any number of *cost entries*, each of which records a single contribution to the cost of the stock item. The cost entries are added together to give the [unit cost](#unit-cost) of the stock item.

!!! info "Per Unit Costs"
    All stock item costs are recorded *per unit* of the stock item. For example, a freight charge of $50 for a delivery of 100 units is recorded as a cost of $0.50 per unit. This ensures that the costs remain correct when a stock item is [split](./adjust.md) into multiple items.

## Cost Entries

Each cost entry has the following attributes:

| Attribute | Description |
| --- | --- |
| Cost Type | The category of the cost (see [below](#cost-types)) |
| Currency | The currency in which the cost is specified |
| Unit Cost | The cost per unit of the stock item. An [estimated](#estimated-costs) cost is specified as a range (minimum and maximum unit cost) |
| Source | Who (or what) created the cost entry (see [below](#cost-sources)) |
| Notes | Optional notes - for example, a reference to an invoice, or the original (lump sum) amount |
| User | The user who last created or updated the cost entry |
| Converted Unit Cost | The unit cost, converted to the [default currency](../concepts/pricing.md#default-currency) (see [currency conversion](#currency-conversion)) |

Negative costs are allowed, to record rebates, credits or other corrections.

### Cost Types

The *cost type* describes *what* a cost is for:

{{ statuscodes("CostType") }}

### Estimated Costs

If the exact cost is not known, a cost can be recorded as an *estimate* by specifying a range of costs (a minimum and a maximum unit cost). For example, freight charges may be estimated when stock is received, and corrected once the freight invoice arrives.

A cost range is carried through to the [unit cost](#unit-cost) of the stock item, which is then also displayed as a range.

### Cost Sources

The *source* of a cost entry identifies who (or what) created it:

| Source | Displayed As | Description |
| --- | --- | --- |
| `manual` | Manual | Entered manually by a user (via the user interface or the API). All cost entries created via the API are recorded as `manual` entries |
| `purchase_order` | Purchase Order | Recorded when the item was [received against a purchase order](#receiving-purchase-orders) |
| `merge` | Merge | Recorded when stock items were [merged](#merging-stock-items) |
| `disassembly` | Disassembly | Recorded when the item was created by [disassembling](#disassembly) another stock item |
| `build` | Build Order | Reserved for costs recorded by build orders |
| `legacy` | Legacy Purchase Price | Migrated from the *purchase price* of the stock item, from an earlier version of InvenTree (see [legacy purchase prices](#legacy-purchase-prices)) |
| `plugin:<slug>` | Plugin: *name* | Created by the [plugin](#plugin-support) with the specified slug. The name of the plugin is displayed (or the slug, if the plugin is not installed) |

The *Item Costs* panel displays the human readable name of each source. The stored value (as listed above) is used when filtering cost entries via the API, and is available as the `source` field - the displayed name is available as the `source_text` field.

## Unit Cost

The *unit cost* of a stock item is the sum of all its cost entries, calculated in the [default currency](../concepts/pricing.md#default-currency). The unit cost is recalculated automatically whenever a cost entry is added, edited or removed.

The unit cost is displayed on the *Stock Details* panel of the stock item, along with the *Total Cost* of the stock item (the unit cost multiplied by the stock quantity):

{{ image("stock/stock_unit_cost.png", "Stock item unit cost") }}

If any of the cost entries could not be included in the unit cost (for example, if no [exchange rate](#currency-conversion) is available for its currency), the unit cost is marked as *Incomplete*.

### Stock Tables

Stock tables display the *Unit Cost* of each stock item (this column is hidden by default, and can be enabled via the column selector), and the *Stock Value* of each stock item:

{{ image("stock/stock_table_unit_cost.png", "Stock table unit cost") }}

The *Stock Value* is calculated from the unit cost of the stock item (in the [default currency](../concepts/pricing.md#default-currency)), multiplied by the stock quantity. If the stock item does not have any recorded costs, the stock value is instead estimated from the [pricing data](../part/pricing.md) of the part.

!!! warning "Incomplete Costs"
    If any cost entry of a stock item could not be [converted](#currency-conversion) to the default currency (for example, no exchange rate is available), the unit cost of the stock item only covers part of its cost, and is marked as *Incomplete* (in the stock tables, and on the *Stock Details* panel). An incomplete unit cost is treated as unknown: the *Stock Value* is estimated from the part pricing data instead (and also marked as *Incomplete*). The costs are [re-converted](#re-converting-costs) automatically when the exchange rates are next updated.

Stock tables can also be filtered by the *Has Unit Cost* and *Incomplete Cost* filters, and sorted by *Unit Cost*. These filters are only available to users with *view* permission for the *Pricing* role.

## Item Costs Panel

The cost entries for a stock item are displayed in the *Item Costs* panel on the stock item detail page:

{{ image("stock/stock_costs_panel.png", "Stock item costs panel") }}

From this panel, cost entries can be added, edited and removed (subject to the [required permissions](#permissions)).

### Adding a Cost

To add a cost to a stock item, click on the {{ icon("plus", color="green") }} button in the *Item Costs* panel. Select the *Cost Type* and *Currency*, and enter the *Unit Cost*:

{{ image("stock/stock_cost_form.png", "Add stock item cost") }}

To record an [estimated cost](#estimated-costs), enable the *Estimate* option, and enter the minimum and maximum unit cost:

{{ image("stock/stock_cost_form_estimate.png", "Add estimated stock item cost") }}

When editing an existing cost entry, the *Estimate* option is automatically enabled if the cost is specified as a range.

### Importing Costs

Multiple cost entries can be [imported](../concepts/data_import.md) from a file (e.g. a CSV or Excel spreadsheet):

- **From the Item Costs panel:** Click on the {{ icon("file-upload") }} button in the *Item Costs* panel. Every imported cost is recorded against *this* stock item, so the file does not need a stock item column
- **From the Admin Center:** Create a new import session and select the *Stock Item Cost Entry* type. The file must include a *Stock Item* column, so costs can be imported for many stock items at once

The following columns can be imported:

| Column | Description |
| --- | --- |
| Stock Item | The ID of the stock item (Admin Center only) |
| Cost Type | The [cost type](#cost-types) - either the name (e.g. *Landed*) or the numeric value |
| Minimum Cost | The unit cost (or the minimum unit cost, for an [estimate](#estimated-costs)) |
| Maximum Cost | The maximum unit cost, for an estimate (optional) |
| Currency | The currency of the cost (defaults to the [default currency](../concepts/pricing.md#default-currency) when importing from the *Item Costs* panel) |
| Notes | Optional notes |

Imported costs are recorded with the `manual` [source](#cost-sources), and are attributed to the user who imported them. Each cost is [converted](#currency-conversion) to the default currency when it is imported. As with any data import, importing cost entries is not recorded in the [history](#history) of the stock item.

!!! tip "Serial Numbers"
    A value in the *Stock Item* column is matched against both the ID and the serial number of each stock item. If a value matches both (e.g. the ID of one stock item is the serial number of another), the row is rejected as ambiguous. To avoid this, select the *ID* lookup field for the *Stock Item* column when mapping the data columns.

Importing new cost entries requires the same [permissions](#permissions) as adding them. Updating existing cost entries from a file requires the same permissions as editing them.

## How Costs are Recorded

In addition to costs entered manually, InvenTree records stock item costs automatically as stock is received, created and modified.

### Receiving Purchase Orders

When items are received against a [purchase order](../purchasing/purchase_order.md#item-cost) line item which has a price, a *Purchase* cost is recorded against each of the created stock items:

- The line item price is per supplier pack, so it is divided by the [pack quantity](../purchasing/supplier.md#supplier-part-pack-size) of the supplier part, to give a cost per unit of the stock item
- The cost is recorded in the currency of the purchase order line item

!!! info "Line Items Without a Price"
    If the purchase order line item has no price, or a price of zero, no cost is recorded against the received stock items. These items have no unit cost (rather than a zero cost) - so they are not included in the stock-based purchase cost of the part, and they are valued using the part [pricing data](../part/pricing.md) (for example, in the *Stock Value* column). If the items were genuinely free of charge, [add a cost](#adding-a-cost) of zero to them manually.

### Duplicating Stock Items

When a stock item is duplicated, the cost entries of the original stock item are copied to the new stock item(s), unless the *Copy Costs* option is disabled:

{{ image("stock/stock_duplicate_copy_costs.png", "Copy costs when duplicating a stock item") }}

The *Copy Costs* option is only displayed for users who can view stock item costs - for any other user, costs are always copied.

### Splitting Stock

As costs are recorded per unit, any operation which creates a new stock item from part of an existing stock item copies the cost entries of the original stock item to the new stock item. This includes:

- [Splitting or moving](./adjust.md) part of a stock item
- [Serializing](../part/trackable.md) a stock item
- Consuming part of a stock item in a [build order](../manufacturing/build.md)
- Shipping part of a stock item against a [sales order](../sales/sales_order.md)
- Transferring or returning part of a stock item (via a [transfer order](./transfer_order.md) or [return order](../sales/return_order.md))

### Merging Stock Items

When stock items are merged, the costs of the merged stock items are combined into one cost entry per [cost type](#cost-types) and currency, calculated as the average unit cost weighted by the quantity of each stock item:

- Stock items which do not have *any* recorded costs have an unknown cost, and are excluded from the calculation
- Each currency is averaged separately, in that currency - so no currency conversion is required, and the total cost of the merged stock items is preserved exactly. For example, merging a stock item with a purchase cost in USD and another with a purchase cost in AUD gives two *Purchase* cost entries, one in each currency
- Each new cost entry is [converted](#currency-conversion) to the default currency when it is created. If no exchange rate is available for a currency, that cost entry is still kept, and the unit cost of the merged stock item is marked as *Incomplete*
- The original cost entries are recorded in the *source data* of the new cost entries

### Disassembly

When a stock item is [disassembled](./disassemble.md), *Material* cost entries are recorded against the generated component stock items - either the unit cost entered for each component, or a share of the remaining cost of the disassembled item (allocated using part pricing data). If pricing data is not available for every component without an entered unit cost, no cost is recorded for those components. Refer to the [disassembly documentation](./disassemble.md#component-costs) for more information.

### Legacy Purchase Prices

Earlier versions of InvenTree recorded a single *purchase price* against each stock item. When upgrading, any existing purchase price is converted into a *Purchase* cost entry with the `legacy` source.

A purchase price of zero is *not* converted, as a zero cost is never recorded automatically (the same rule applies when [receiving a purchase order](#receiving-purchase-orders) line item without a price). Stock items which had a zero purchase price have no recorded cost after upgrading, and are valued using the part [pricing data](../part/pricing.md).

## Currency Conversion

Each cost entry is converted to the [default currency](../concepts/pricing.md#default-currency) when it is recorded, using the [exchange rates](../concepts/pricing.md#exchange-rate-data) available at that time. Both the original and the converted values are stored against the cost entry.

The [unit cost](#unit-cost) is calculated from the stored converted values, so that the cost of a stock item does not change with subsequent changes in exchange rates.

!!! warning "Missing Exchange Rates"
    If no exchange rate is available for the currency of a cost entry, the cost entry is excluded from the unit cost, and the unit cost is marked as *Incomplete*. Such cost entries are displayed as *Not converted* in the [Item Costs](#item-costs-panel) panel.

!!! warning "Changing the Default Currency"
    If the default currency is changed, existing cost entries remain converted to the previous default currency, and are excluded from the unit cost (which is marked as *Incomplete*) until they are converted to the new default currency.

### Re-Converting Costs

Whenever the [exchange rates](../concepts/pricing.md#exchange-rate-data) are updated (including when the default currency is changed), any cost entries which have not been converted to the current default currency are converted again, using the new exchange rates. The unit cost of each affected stock item is then recalculated.

This means that a cost entry which could not be converted when it was recorded (for example, because no exchange rate was available for its currency) is included in the unit cost of the stock item once an exchange rate becomes available.

A cost entry is also converted again if it is edited, or if the stock item is [merged](#merging-stock-items) with other stock items.

!!! info "Existing Conversions"
    Cost entries which have already been converted to the default currency are *not* converted again when the exchange rates change - the cost of a stock item reflects the exchange rate at the time the cost was recorded.

## How Stock Costs are Used

### Part Pricing

If the {{ globalsetting("PRICING_USE_STOCK_PRICING", short=True) }} setting is enabled, the *Purchase* costs of the stock items for a part are included in the [purchase history](../part/pricing.md#purchase-history) of the part. Refer to the [part pricing](../part/pricing.md#stock-item-costs) documentation for more information.

### Stocktake

The unit cost of each stock item is used to calculate the value of stock on hand, when performing a [stocktake](../part/stocktake.md). A stock item with an [incomplete](#stock-tables) unit cost is valued using the part pricing data instead, as its unit cost only covers part of its cost.

## Permissions

Stock item costs are covered by the *Pricing* [user role](../concepts/permissions.md#roles), in addition to the *Stock Items* role:

| Action | Required Permissions |
| --- | --- |
| View costs | *Pricing* (view) and *Stock Items* (view) |
| Add a cost entry | *Pricing* (add) and *Stock Items* (change) |
| Edit a cost entry | *Pricing* (change) and *Stock Items* (change) |
| Delete a cost entry | *Pricing* (delete) and *Stock Items* (change) |

If a user does not have *view* permission for the *Pricing* role, the *Item Costs* panel, the unit cost of the stock item, and the *Unit Cost* column in stock tables are hidden. The *Has Unit Cost* filter and *Unit Cost* sorting options are also ignored for such users.

!!! info "Automatically Recorded Costs"
    Costs which are recorded automatically, as part of another operation, do not require the *Pricing* role. For example, a user who can receive items against a purchase order records the cost of the received items, and a user who can disassemble a stock item can enter the unit cost of the generated components.

### History

Changes to stock item costs are recorded in the [history](../concepts/audit.md) of the stock item. These entries are only visible to users with *view* permission for both the *Pricing* role and the *Stock Items* role - the same permissions required to [view the costs](#permissions) themselves.

## Report Templates

The cost data of a stock item can be accessed in [report and label templates](../report/index.md):

| Attribute | Description |
| --- | --- |
| `item.cost` | The unit cost of the stock item (does not exist if the stock item has no costs) |
| `item.cost.min_cost` | Minimum unit cost (in the default currency) |
| `item.cost.max_cost` | Maximum unit cost (in the default currency) |
| `item.cost.currency` | The currency of the unit cost |
| `item.cost.incomplete` | True if any cost entry could not be included |
| `item.cost_entries.all` | The individual cost entries of the stock item |

For example:

```html
{% raw %}
{% load report %}

{% if item.cost %}
Unit cost: {% render_currency item.cost.min_cost_money %}
{% endif %}

{% for entry in item.cost_entries.all %}
{{ entry.get_cost_type_display }}: {% render_currency entry.min_cost_money %}
{% endfor %}
{% endraw %}
```

!!! warning "Purchase Price Removed"
    The `purchase_price` attribute of the stock item has been removed. Any template (or [plugin](../plugins/index.md)) which still references `item.purchase_price` (or `item.purchase_price_currency`) raises an error, and must be updated to use the cost data described above.

## API Access

Stock item costs are available via the following API endpoints:

| Endpoint | Description |
| --- | --- |
| `/api/pricing/stock-cost-entry/` | List, create, edit, delete and export cost entries |
| `/api/pricing/stock-cost/` | The (read-only) unit cost of each stock item |

Additionally, the stock item API (`/api/stock/`) supports:

- The optional `pricing_detail` field, which includes the unit cost of each stock item
- The `has_unit_cost` and `incomplete_cost` filters, and the `unit_cost` ordering option
- The `copy_costs` option, when [duplicating](#duplicating-stock-items) a stock item

!!! info "Read Only Fields"
    The `source` and `source_data` fields of a cost entry are read-only via the API. Cost entries created via the API are always recorded with the `manual` source, and the source of an existing cost entry cannot be changed.

Refer to the [API schema](../api/schema.md) documentation for more information.

## Limitations

The following are not currently supported:

- **Setting a cost when creating stock:** A cost cannot be entered when creating a new stock item (via the user interface or the API). Add the cost via the [Item Costs](#item-costs-panel) panel (or the `/api/pricing/stock-cost-entry/` API endpoint) once the stock item has been created
- **Stock item import and export:** Costs are not included when [importing](../concepts/data_import.md) or [exporting](../concepts/data_export.md) stock item *data* - import the [cost entries](#importing-costs) separately, once the stock items have been created. The cost entries of a single stock item can be exported from the [Item Costs](#item-costs-panel) panel

!!! warning "Importing Older Database Backups"
    Database backups created by an earlier version of InvenTree contain the (removed) `purchase_price` field of each stock item, and cannot be imported directly into this version. Instead, import the backup into the *same* version of InvenTree which created it, and then [update](../start/migrate.md#migrating-data-to-newer-version) to this version - the purchase prices are then migrated to [legacy](#legacy-purchase-prices) cost entries.

## Plugin Support

[Plugins](../plugins/index.md) can record stock item costs - for example, to calculate landed costs from an external freight system. Cost entries created by a plugin should use the `plugin:<slug>` [source](#cost-sources), so that they can be identified (and replaced) by the plugin:

```python
from djmoney.money import Money

from pricing.models import CostSource, StockItemCostEntry
from pricing.status_codes import CostType

# Replace any previous cost entries created by this plugin, for this stock item
StockItemCostEntry.objects.replace_costs(
    stock_item,
    CostSource.plugin(self.slug),
    [
        {
            'cost_type': CostType.LANDED,
            'min_cost': Money(1.50, 'USD'),
            'max_cost': Money(2.25, 'USD'),
            'notes': 'Estimated freight',
        }
    ],
)
```

The unit cost of the stock item is recalculated automatically.
