---
title: Stock
---

## Stock Item

A *Stock Item* is an actual instance of a [*Part*](../part/index.md) item. It represents a physical quantity of the *Part* in a specific location.

Each Part instance may have multiple stock items associated with it, in various quantities and locations. Additionally, each stock item may have a serial number (if the part is tracked by serial number) and may be associated with a particular supplier part (if the item was purchased from a supplier).

### Stock Item Details

Each *Stock Item* is linked to the following information:

**Part** - Which *Part* this stock item is an instance of

**Location** - Where is this stock item located?

**Quantity** - How many items are in stock?

**Supplier** - If this part was purchased from a *Supplier*, which *Supplier* did it come from?

**Supplier Part** - Link to the particular *Supplier Part*, if appropriate.

**Last Updated** - Date that the stock quantity was last updated

**Last Stocktake** - Date that this stock item was last counted

**Status** - Status of this stock item

**Serial Number** - If the part is tracked by serial number, the unique serial number of this stock item

**Batch Code** - If the part is tracked by batch code, the batch code of this stock item

**Expiry Date** - The date on which this stock item expires (if [stock expiry](./expiry.md) is enabled)

**Packaging** - Description of how the stock item is packaged (e.g. reel, tray, box)

**Purchase Price** - The unit purchase price of this stock item

**Customer** - If the stock item has been assigned to (or shipped to) a customer, which customer it was sent to

**Owner** - The user or group responsible for this stock item. Refer to the [stock owner](./owner.md) documentation

**Project Code** - The [project code](../concepts/project_codes.md) associated with this stock item (if project codes are enabled).

**Link** - Link to an external URL

**Delete on Deplete** - Whether the stock item is automatically deleted when its quantity reaches zero. Refer to [delete on deplete](./availability.md#delete-on-deplete)

In addition, stock items support [attachments](../concepts/attachments.md) and markdown *Notes*, which are displayed in separate panels on the stock item detail page.

## Stock Availability

InvenTree has a number of different mechanisms to determine whether stock is available for use. See the [Stock Availability](./availability.md) page for more information.

## Traceability

Stock items can be associated with a unique serial number and / or a batch code, which allows for traceability of individual stock items. This is particularly useful for tracking the history of specific items, and for ensuring that items can be traced back to their source (e.g. supplier, purchase order, etc).

Refer to the [traceability](./traceability.md) page for more information on how serial numbers and batch codes work in InvenTree.

## Stock Tracking

Every time a *Stock Item* is adjusted, a stock tracking event is automatically recorded in the [audit log](../concepts/audit.md). This ensures a complete history of the *Stock Item* is maintained.

Each stock tracking event records the user who performed the action. [Read more about stock tracking here](./tracking.md).

## Stock Locations

A stock location represents a physical real-world location where *Stock Items* are stored. Locations are arranged in a cascading manner and each location may contain multiple sub-locations, or stock, or both.

### Icons

Stock locations can be assigned custom icons (either directly or through [Stock Location Types](#stock-location-type)). The stock location form provides an icon picker, which can be used to search for and select the right icon. A default icon for all locations which do not have an icon set can be specified using the {{ globalsetting("STOCK_LOCATION_DEFAULT_ICON", short=True) }} setting.

By default, the tabler icons package (with prefix: `ti`) is available. To manually select an item, search on the [tabler icons](https://tabler.io/icons) page for an icon and copy its name e.g. `bookmark`. Some icons have a filled and an outline version (if no variants are specified, it's an outline variant). Now these values can be put into the format: `<package-prefix>:<icon-name>:<variant>`. E.g. `ti:bookmark:outline` or `ti:bookmark:filled`.

If there are some icons missing in the tabler icons package, users can even install their own custom icon packs through a plugin. See [`IconPackMixin`](../plugins/mixins/icon.md).

## Stock Location Type

A stock location type describes a kind of location, such as a drawer, shelf, or box. Multiple stock locations can share a type and use its default icon.

Open a type from **Admin Center → Location Types** or from the **Location Type** link in a stock location's details. Use the **Parameters** tab to record shared properties such as the internal dimensions of a drawer. Values are stored on the type, so you can update them in one place. Individual locations can also have their own parameters.

## External Stock Location

It may be useful to mark certain stock locations as *external*. An external stock location can be used to indicate that items in there might not be available for immediate usage. In the *Required Parts* table of a build order, hovering over the {{ icon("info-circle") }} icon in the *Available* column shows a breakdown of the available stock, including the quantity which is located in external locations (*External stock*):

{{ image("stock/stock_external_icon.png", title="External stock indication") }}

The external flag does not get inherited to sublocations.

## Exclude from Stock

A stock location may be marked as *Exclude from Stock*. Stock items in such a location are not considered to be *in stock*, so they are not counted in the stock levels of the part, are not shown as available, and cannot be allocated to orders. This can be used for locations which hold stock that should not be used, for example a quarantine or scrap area.

!!! warning "Not Inherited"
    The *Exclude from Stock* flag applies only to stock items located directly in the location. It is **not** inherited by sublocations - each sublocation must be marked separately.

Stock tables can be filtered using the *Exclude from Stock* filter, to show (or hide) items in such locations. Refer to the [stock availability](./availability.md#stock-which-is-not-in-stock) documentation for more information.

### Structural Locations

A stock location may be optionally marked as *structural*. Structural locations are used to represent physical locations which are not directly associated with stock items, but rather serve as a means of organizing the stock location hierarchy. For example, a structural location might represent a particular shelf or drawer within a warehouse, while the actual stock items are stored in sub-locations within that location.

### Default Parts

A part can be assigned a *default location*, which is the location suggested when new stock is created for that part. The *Default Parts* panel on the stock location detail page lists all parts which have this location set as their default location.

### Scanning Into a Location

If [barcode support](../barcodes/index.md) is enabled, the barcode menu on the stock location detail page provides the following actions:

- **Scan in stock items** - scan the barcode of a stock item to move it into this location
- **Scan in container** - scan the barcode of another stock location, to move that location (and everything in it) inside this location

### Delete Stock Location

When a stock location is deleted, the delete form requires a choice of what happens to its contents:

- **Items Action** - either move the stock items in the location to the parent location, or delete the stock items
- **Location Actions** - either move the child locations to the parent location, or delete the child locations

!!! warning "Deleting Stock"
    Selecting *Delete items* permanently deletes all stock items in the location. This cannot be undone.
