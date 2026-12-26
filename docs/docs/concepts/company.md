---
title: Companies
---

## Companies

External companies are represented by the *Company* database model. Each company may be classified into the following categories:

- [Customer](../sales/customer.md)
- [Supplier](#suppliers)
- [Manufacturer](#manufacturers)

!!! tip "Multi Purpose"
    A company may be allocated to multiple categories, for example, a company may be both a supplier and a customer.

### Internal Companies

A company can also be marked as *internal*, meaning that it represents your own organization rather than an external business. Internal companies can have their own [contacts](#contacts) and [addresses](#addresses), just like any other company.

More than one internal company can be defined - for example, if your organization operates as multiple legal entities, or from multiple sites.

Internal companies are managed from the *Internal Companies* panel in the [Admin Center](../settings/admin.md). To mark an existing company as internal, edit the company and set the `is_internal` attribute to `True`.

#### Default Internal Company

The `INVENTREE_DEFAULT_INTERNAL_COMPANY` [global setting](../settings/global.md#server-settings) selects which internal company represents your organization by default. Only companies marked as internal can be selected.

If this setting is not specified, and exactly one internal company exists, that company is used as the default.

The default internal company is available to all [report and label templates](../report/context_variables.md) as the `internal_company` context variable. For example, to render your organization's name and primary address in a report header:

```html
{% raw %}
{% if internal_company %}
<h3>{{ internal_company.name }}</h3>
<p>{{ internal_company.primary_address }}</p>
{% endif %}
{% endraw %}
```

### Edit Company

To edit a company, click on the {{ icon("edit", color="blue", title="Edit Company") }} icon in the actions menu. Edit the company information, and then click on <span class='badge inventree confirm'>Submit</span>.

!!! warning "Permission Required"
    The edit button will not be available to users who do not have the required permissions to edit the company

### Disable Company

Rather than deleting a company, it is possible to disable it. This will prevent the company from being used in new orders, but will not remove it from the database. Additionally, any existing orders associated with the company (and other linked items such as supplier parts, for a supplier) will remain intact. Unless the company is re-enabled, it will not be available for selection in new orders.

It is recommended to disable a company rather than deleting it, as this will preserve the integrity of historical data.

To disable a company, simply edit the company details and set the `active` attribute to `False`:

{{ image("purchasing/company_disable.png", "Disable Company") }}

To re-enable a company, simply follow the same process and set the `active` attribute to `True`.

### Delete Company

To delete a company, click on the {{ icon("trash", color="red", title="Delete") }} icon under the actions menu. Confirm the deletion using the checkbox then click on <span class="badge inventree confirm">Submit</span>

!!! warning "Permission Required"
    The delete button will not be available to users who do not have the required permissions to delete the company

!!! danger "Take Care"
    Deleting a company instance will also remove any orders or supplied parts associated with that company!

### Contacts

Each company can have multiple assigned *Contacts*. A contact identifies an individual who is associated with the company, including information such as name, email address, phone number, etc.

The list of contacts associated with a particular company is available in the <span class='badge inventree nav main'>{{ icon("users") }} Contacts</span> navigation tab:

{{ image("purchasing/contact_list.png", "Company Contacts") }}

A *contact* can be assigned to orders, (such as [purchase orders](../purchasing/purchase_order.md) or [sales orders](../sales/sales_order.md)), and to individual [sales order shipments](../sales/sales_order.md#shipment-contact).

### Addresses

A company can have multiple registered addresses for use with all types of orders.
An address is broken down to internationally recognised elements that are designed to allow for formatting an address according to user needs.
Addresses are composed differently across the world, and InvenTree reflects this by splitting addresses into components:

| Field | Description |
| ----- | ----------- |
| Title | A descriptive name for the address (e.g. "Head Office", "Warehouse", etc)
| Line 1 | Main street address |
| Line 2 | Extra street address line |
| Postal Code | Also known as ZIP code, this is normally a number 3-5 digits in length |
| City | The city/region tied to the postal code |
| Province | The larger region the address is located in. Also known as State in some countries |
| Country | Country the address is located in |
| Phone | Phone number for this address (optional) |
| Email | Email address for this address (optional) |

Here are a couple of examples of how the address structure differs by country, but these components can construct a correctly formatted address for any given country.

**UK Address Format:**

```
Recipient
Line 1
Line 2
City
Postal Code
Country
```

**US Address Format:**
```
Recipient
Line 1
Line 2
City State Postal Code
Country
```

#### Primary Address

Each company can have exactly one (1) primary address.
This address is the default shown on the company profile, and the one that is automatically suggested when creating an order.
Marking a new address as primary will remove the mark from the old primary address.

#### Managing Addresses

Addresses can be accessed by the <span class='badge inventree nav main'>{{ icon("map-2") }} Addresses</span> navigation tab, from the company detail page.

Here, the addresses associated with the company are listed, and can be added, edited, or deleted.

{{ image("concepts/edit_address.png", "Edit Address") }}

## Suppliers and Manufacturers

!!! info "Permissions"
    **Viewing**, **adding**, **editing** and **deleting** suppliers, manufacturers, supplier parts and manufacturer parts requires the corresponding [Purchase Orders user permissions](./permissions.md)

### Suppliers

A supplier is a company which acts as an external vendor of parts and raw materials.

To access the list of suppliers, click on the <span class="badge inventree nav main">{{ icon("shopping-cart") }} Buy</span> navigation tab and click on <span class="badge inventree nav main">{{ icon("building") }} Suppliers</span> option in the dropdown list.

{{ image("purchasing/supplier_list.png", "Supplier List") }}

### Manufacturers

A manufacturer is a company which acts as an external producer of parts and raw materials.

To access the list of manufacturers, click on the <span class="badge inventree nav main">{{ icon("shopping-cart") }} Buy</span> navigation tab and click on <span class="badge inventree nav main">{{ icon("building-factory-2") }} Manufacturers</span> option in the dropdown list.

{{ image("purchasing/manufacturer_list.png", "Manufacturer List") }}

### Add Supplier or Manufacturer

From the list of suppliers (or manufacturers), click on the <span class="badge inventree add">{{ icon("plus-circle") }} New Supplier</span> (or <span class="badge inventree add">{{ icon("plus-circle") }} New Manufacturer</span>) button. Fill in the company information (`Company name` and `Company description` are required) then click on <span class="badge inventree confirm">Submit</span>

!!! info "Supplier vs Manufacturer"
    If a manufacturer sells directly to customers, enable both the `is supplier` and `is manufacturer` options. Purchase orders rely exclusively on [supplier parts](#supplier-parts), so parts can only be ordered from a company which is marked as a supplier. These options can also be changed later on.

## Supplier Parts

Supplier parts are linked to a supplier and defined as purchasable items. Refer to [managing supplier and manufacturer parts](#manage-supplier-and-manufacturer-parts) for instructions on adding, editing and deleting supplier parts.

### Disable Supplier Part

Supplier parts can be individually disabled - for example, if a supplier part is no longer available for purchase. By disabling the part in the InvenTree system, it will no longer be available for selection in new purchase orders. However, any existing purchase orders which reference the supplier part will remain intact.

The "active" status of a supplier part is clearly visible within the user interface:

{{ image("purchasing/disable_supplier_part.png", "Disable Supplier Part") }}

To change the "active" status of a supplier part, simply edit the supplier part details and set the `active` attribute:

{{ image("purchasing/disable_supplier_part_edit.png", "Disable Supplier Part Edit") }}

It is recommended to disable a supplier part rather than deleting it, as this will preserve the integrity of historical data.

### Supplier Part Availability

InvenTree supports tracking 'availability' information for supplier parts. While this information can be updated manually, it is more useful when used in conjunction with the InvenTree plugin system.

A custom plugin can periodically request availability information (via a supplier API), and update this availability information for each supplier part.

If provided, availability information is displayed on the Supplier Part detail page.

{{ image("purchasing/supplier_part_availability.png", "Supplier Part Availability") }}

Availability information can be manually updated via the user interface:

{{ image("purchasing/update_availability.png", "Update Availability") }}

### Supplier Part Lead Time

Each supplier part can record the supplier's lead time: the number of days between placing an order and the supplier dispatching the parts. Lead times often differ between suppliers of the same part, so the lead time is stored against each supplier part rather than against the part itself.

To set the lead time, [edit the supplier part](#edit-part) and enter a whole number of days in the *Lead Time* field:

| Value | Meaning |
| --- | --- |
| *(blank)* | The lead time is not known |
| `0` | The supplier can dispatch the part immediately |
| `1` or more | The number of days before the supplier dispatches the part |

Enter lead times quoted in weeks or months as days: for example, enter "6 weeks" as `42`. Ranges and descriptive text (such as "4-6 weeks") are not accepted. Where a supplier quotes a range, enter the value you plan around, which is usually the upper end.

If a lead time is set, it is displayed in the availability section of the Supplier Part detail page.

## Supplier Part Pack Size

Supplier parts can have a pack size defined, using the *Pack Quantity* field. This value is defined when creating or editing a supplier part. If left blank, the pack size is 1 - each item purchased from the supplier is a single unit of the base part.

The pack quantity describes how much of the base part is contained in a single pack, as sold by the supplier. For example:

| Base Part | Base Part Units | Supplier Sells | Pack Quantity |
| --- | --- | --- | --- |
| Screw | *(none)* | Bag of 100 screws | `100` |
| Wire | metres | 100 foot reel | `100 ft` |
| Paint | litres | 250 millilitre tin | `250 ml` |

### Pack Quantity Units

If the base part has a [unit of measure](../part/index.md#units-of-measure), the pack quantity can be specified in any *compatible* unit. The value is automatically converted into the units of the base part - in the examples above, a `100 ft` reel is equivalent to 30.48 metres of wire, and a `250 ml` tin is equivalent to 0.25 litres of paint.

If no units are provided, the pack quantity is assumed to be in the same units as the base part. If the base part does not have a unit of measure, the pack quantity must be a plain number.

The pack quantity must be greater than zero. An incompatible unit (e.g. specifying `250 ml` for a part tracked in metres) will result in an error.

!!! info "Read More"
    Read more about [supplier part units](../part/index.md#supplier-part-units) and [physical units of measure](./units.md)

### Quantities are Counted in Packs

When dealing with a supplier part, quantities are counted in *packs*, and prices are specified *per pack*. This matches how the supplier sells the item, and applies to:

- [Supplier price breaks](#supplier-part-pricing) - the quantity is the number of packs, and the price is the cost of a single pack
- [Purchase order](../purchasing/purchase_order.md) line items - the quantity is the number of packs ordered, and the purchase price is the cost of a single pack

InvenTree converts these values into the units of the base part where required:

- When a purchase order line item is received, the quantity added to stock is the number of packs multiplied by the pack quantity. The purchase price recorded against the new stock item is the pack price divided by the pack quantity, i.e. the price per unit of the base part.
- When calculating [part pricing](../part/pricing.md), supplier price breaks and purchase history are divided by the pack quantity, so that prices from supplier parts with different pack sizes can be compared directly.

### Adding Stock Manually

When adding stock manually against a supplier part which has a pack size other than 1, the quantity can be specified in packs or in base part units. This is to allow the addition of items in opened packages.

Set the flag "Use pack size" (`use_pack_size` in the API) to True in order to add parts in packs. In this case, both the quantity *and* the purchase price are treated as values per pack, and converted to base part units when the stock item is created. If the flag is False, the quantity and purchase price are used as provided.

!!! warning "API Usage"
    When creating a stock item via the API against a supplier part with a pack size other than 1, the `use_pack_size` flag must be provided - otherwise the request will be rejected.

### Example

Consider a *Blue Paint* part, which is tracked in `litres`. A supplier sells this paint in 250ml tins, so the supplier part has a pack quantity of `250 ml`.

The supplier offers a price of €8.50 per tin, when buying 10 or more tins. This is entered as a supplier price break with a quantity of `10` and a price of `€8.50`.

- The price per litre of paint is €8.50 / 0.25 = €34.00, which is displayed in the *Unit Price* column of the supplier pricing table, and used for [part pricing](../part/pricing.md#supplier-pricing) calculations.
- A purchase order line for this supplier part, with a quantity of `12` and a purchase price of `€8.50`, represents twelve tins at €8.50 each.
- When the line item is received, 3 litres of paint are added to stock (12 x 0.25), with a purchase price of €34.00 per litre.

!!! tip "Bundled Items"
    A pack size only ever represents multiple units of the *same* part. If a supplier instead sells a kit or assortment of *different* components as a single purchasable item, refer to the [bundled items](../purchasing/purchase_order.md#bundled-items) documentation instead.

## Supplier Part Pricing

Pricing information for a supplier part is specified as a set of *price breaks*, which are displayed on the <span class="badge inventree nav side">{{ icon("currency-dollar") }} Supplier Pricing</span> tab of the supplier part detail page:

{{ image("purchasing/supplier_price_breaks.png", "Supplier price breaks") }}

Each price break defines the price of the supplier part when purchasing at least the specified quantity. The table displays:

| Column | Description |
| --- | --- |
| Quantity | The minimum number of packs which must be purchased for this price break to apply |
| Supplier Price | The price of a single pack, as entered |
| Unit Price | The price per unit of the base part (the supplier price divided by the [pack quantity](#supplier-part-pack-size)) |

### Add Price Break

To add a new price break, click on the <span class="badge inventree add">{{ icon("plus-circle") }}</span> button above the pricing table. If the supplier part has a pack size other than 1, the form displays a reminder of the pack size, and how the quantity and price values are interpreted:

{{ image("purchasing/supplier_price_break_form.png", "Add supplier price break") }}

!!! warning "Price Per Pack"
    The price entered for a supplier price break is the price of a *single pack* - not the total price for the specified quantity, and not the price for a single unit of the base part.

Supplier price breaks are used to:

- Suggest a purchase price when adding a supplier part to a [purchase order](../purchasing/purchase_order.md)
- Calculate [supplier pricing](../part/pricing.md#supplier-pricing) for the base part

## Manufacturer Parts

Manufacturer parts are linked to a manufacturer and defined as manufacturable items. A manufacturer part may be available from multiple suppliers.

## Manage Supplier and Manufacturer Parts

Supplier parts and manufacturer parts are managed in the same way, from the following locations:

| Location | Supplier Parts | Manufacturer Parts |
| --- | --- | --- |
| Part detail page | <span class="badge inventree nav side">{{ icon("building") }} Suppliers</span> tab, *Part Suppliers* table | <span class="badge inventree nav side">{{ icon("building") }} Suppliers</span> tab, *Part Manufacturers* table |
| Supplier detail page | <span class="badge inventree nav side">{{ icon("building") }} Supplied Parts</span> tab | - |
| Manufacturer detail page | <span class="badge inventree nav side">{{ icon("building") }} Supplied Parts</span> tab | <span class="badge inventree nav side">{{ icon("building-factory-2") }} Manufactured Parts</span> tab |

### Add Part

From any of the locations above, click on the <span class="badge inventree add">{{ icon("plus-circle") }} New Supplier Part</span> or <span class="badge inventree add">{{ icon("plus-circle") }} New Manufacturer Part</span> button. Fill out the form with the part information then click on <span class="badge inventree confirm">Submit</span>

### Edit Part

From any of the locations above, click on the supplier part or manufacturer part in the table to open the detail page. Click on the {{ icon("edit", color="blue", title="Edit") }} icon next to the image, edit the information, then click on <span class="badge inventree confirm">Submit</span>

### Delete Part

Open the detail page of the supplier part or manufacturer part, then click on the {{ icon("trash", color="red", title="Delete") }} icon next to the image. Review the information for the part to be deleted, confirm the deletion using the checkbox, then click on <span class="badge inventree confirm">Submit</span>

!!! tip "Disable Instead"
    We recommend that you [disable a supplier part](#disable-supplier-part) rather than deleting it.
