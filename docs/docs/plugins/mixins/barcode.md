---
title: Barcode Mixin
---

## BarcodeMixin

InvenTree supports decoding of arbitrary barcode data and generation of internal barcode formats via a **Barcode Plugin** interface. Barcode data POSTed to the `/api/barcode/` endpoint will be supplied to all active barcode plugins, and the first plugin to successfully interpret the barcode data will return a response to the client.

InvenTree can generate native QR codes to represent database objects (e.g. a single StockItem). This barcode can then be used to perform quick lookup of a stock item or location in the database. A client application (for example the InvenTree mobile app) scans a barcode, and sends the barcode data to the InvenTree server. The server then uses the builtin **InvenTreeInternalBarcodePlugin** (found at `src/backend/InvenTree/plugin/builtin/barcodes/inventree_barcode.py`) to decode the supplied barcode data.

Any third-party barcodes can be decoded by writing a matching plugin to decode the barcode data. These plugins could then perform a server-side action or render a JSON response back to the client for further action.

Some examples of possible uses for barcode integration:

- Stock lookup by scanning a barcode on a box of items
- Receiving goods against a PurchaseOrder by scanning a supplier barcode
- Perform a stock adjustment action (e.g. take 10 parts from stock whenever a barcode is scanned)

Barcode data are POSTed to the server as follows:

```
POST /api/barcode/
{
    "barcode": "[(>someBarcodeDataWhichThePluginKnowsHowToDealWith"
}
```

### Barcode Priority

When a barcode is scanned, the active barcode plugins are queried in order of their `BARCODE_PRIORITY` attribute (highest first), and the first plugin to return a successful match is used. Plugins with equal priority are queried in the order they are loaded.

The default priority is `0`. A plugin which should only be used as a *fallback* (when no other plugin can match the barcode) should set a negative priority:

```python
class MyFallbackBarcodePlugin(BarcodeMixin, InvenTreePlugin):
    BARCODE_PRIORITY = -10
```

The builtin plugins use the following priorities:

| Plugin | Priority |
| --- | --- |
| [InvenTree Barcode](../builtin/inventree_barcode.md) | `100` |
| [Supplier barcode plugins](../builtin/barcode_index.md) | `0` |
| [Manufacturer Barcode](../builtin/barcode_manufacturer.md) | `-100` |

A plugin which should take precedence over the builtin InvenTree barcode plugin must set a priority greater than `100`. Note that a higher priority plugin may prevent other plugins (including the builtin InvenTree barcode plugin) from matching a barcode.

### Scanning Barcodes

To decode barcode data, a plugin implements the `scan` method:

::: plugin.base.barcodes.mixins.BarcodeMixin.scan
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### Return Value

The value returned by the `scan` method determines what happens next:

| Return Value | Result |
| --- | --- |
| `None` or `{}` | The barcode does not match - the next plugin is queried |
| A dict containing an `error` key | The barcode was recognized, but could not be processed. The next plugin is queried - if no other plugin returns a successful match, this response is returned to the client. |
| Any other dict | A successful match. No further plugins are queried, and the data is returned to the client. |

A successful match should contain the matched object(s), keyed by model type, so that the client (and the other barcode endpoints) can identify the matched object. The `format_matched_response` method of the model instance returns the data in the expected format, and checks that the user has permission to view the object:

```python
{
    Part.barcode_model_type(): part.format_matched_response(user=user),
    'success': 'Found matching part',
}
```

The server adds the `plugin`, `barcode_data` and `barcode_hash` keys to the response.

!!! warning "Error Handling"
    If the `scan` method raises a `PermissionDenied` exception, the error is returned to the client and no further plugins are queried. Any other exception is logged to the [error log](../../settings/logs.md), and the next plugin is queried.

#### Barcode Endpoints

The `scan` method is called by several API endpoints. Any additional (validated) fields provided to the endpoint are passed to the `scan` method as keyword arguments:

| Endpoint | Hook | Keyword Arguments |
| --- | --- | --- |
| `/api/barcode/` | `scan` | *None* |
| `/api/barcode/po-allocate/` | `scan` | `purchase_order` |
| `/api/barcode/so-allocate/` | `scan` | `sales_order`, `line`, `shipment`, `quantity` (if provided) |
| `/api/barcode/po-receive/` | `scan_receive_item` | See [SupplierBarcodeMixin](#supplierbarcodemixin) |
| `/api/barcode/link/` | - | Only the builtin InvenTree barcode plugin is queried, to check that the barcode is not already assigned |
| `/api/barcode/generate/` | `generate` | See [barcode generation](#custom-internal-format) |

Note that the `po-allocate` endpoint expects a match against a `part`, `supplierpart` or `manufacturerpart`, and the `so-allocate` endpoint expects a match against a `stockitem`.

### Builtin Plugin

The InvenTree server includes a builtin barcode plugin which can generate and decode the QR codes. This plugin is mandatory, and cannot be disabled.

::: plugin.builtin.barcodes.inventree_barcode.InvenTreeInternalBarcodePlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Example Plugin

Please find below a very simple example that is used to return a part if the barcode starts with `PART-`

```python
from plugin import InvenTreePlugin
from plugin.mixins import BarcodeMixin
from part.models import Part

class MyBarcodePlugin(BarcodeMixin, InvenTreePlugin):

    NAME = "MyBarcode"
    TITLE = "My Barcodes"
    DESCRIPTION = "support for barcodes"
    VERSION = "0.0.1"
    AUTHOR = "Michael"

    def scan(self, barcode_data, user, **kwargs):
        if barcode_data.startswith("PART-"):
            try:
                pk = int(barcode_data.split("PART-")[1])
                instance = Part.objects.get(pk=pk)
                label = Part.barcode_model_type()

                return {label: instance.format_matched_response(user=user)}
            except (ValueError, Part.DoesNotExist):
                pass
```

To try it, [install the plugin](../install.md) (for example, by copying the file into the plugin directory), restart the server and activate the plugin. Then open the barcode scanning dialog, and scan a barcode (or type in the barcode data manually).

### Custom Internal Format

To implement a custom internal barcode format, the `generate(...)` method from the Barcode Mixin needs to be overridden. Then the plugin can be selected via the {{ globalsetting("BARCODE_GENERATION_PLUGIN", short=True) }} setting, in the [barcode settings](../../settings/global.md#barcodes).

::: plugin.base.barcodes.mixins.BarcodeMixin.generate
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Only plugins which support barcode generation are available for selection. A plugin supports barcode generation if calling `generate(None)` does *not* raise a `NotImplementedError`. Note that this check calls `generate` with a `None` argument - raising any other exception in this case is acceptable. If the selected plugin is not available (e.g. it has been deactivated), the builtin InvenTree barcode plugin is used instead.

```python
from generic.models.modelmixins import InvenTreeBarcodeMixin
from plugin import InvenTreePlugin
from plugin.mixins import BarcodeMixin

class MyInternalBarcodePlugin(BarcodeMixin, InvenTreePlugin):
    NAME = "MyInternalBarcode"
    TITLE = "My Internal Barcodes"
    DESCRIPTION = "support for custom internal barcodes"
    VERSION = "0.0.1"
    AUTHOR = "InvenTree contributors"

    def generate(self, model_instance: InvenTreeBarcodeMixin):
        return f'{model_instance.barcode_model_type()}: {model_instance.pk}'
```

!!! info "Scanning implementation required"
    The parsing of the custom format needs to be implemented too, so that the scanning of the generated QR codes resolves to the correct part.

## SupplierBarcodeMixin

The `SupplierBarcodeMixin` class extends the `BarcodeMixin`, and provides a framework for decoding barcodes printed by part suppliers (e.g. on the packaging of received parts). The [builtin supplier barcode plugins](../builtin/barcode_index.md) (DigiKey, LCSC, Mouser and TME) are implemented using this mixin.

A supplier barcode plugin only needs to extract the data fields from the barcode - the mixin then provides default implementations for matching the barcode against parts and purchase orders, and for receiving purchase order line items.

A supplier barcode plugin should also implement the [SettingsMixin](./settings.md), and define a `SUPPLIER_ID` setting (see [below](#supplier-company)):

```python
from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin, SupplierBarcodeMixin

class MySupplierPlugin(SupplierBarcodeMixin, SettingsMixin, InvenTreePlugin):

    NAME = "MySupplierBarcode"
    DEFAULT_SUPPLIER_NAME = "My Supplier"

    SETTINGS = {
        'SUPPLIER_ID': {
            'name': 'Supplier',
            'description': "The Supplier which acts as 'My Supplier'",
            'model': 'company.company',
            'model_filters': {'is_supplier': True},
        }
    }

    def extract_barcode_fields(self, barcode_data: str) -> dict[str, str]:
        return self.parse_ecia_barcode2d(barcode_data)
```

### Extracting Barcode Fields

Each supplier barcode plugin *must* implement the `extract_barcode_fields` method, which extracts the data fields from the raw barcode data:

::: plugin.base.barcodes.mixins.SupplierBarcodeMixin.extract_barcode_fields
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The extracted fields are stored on the plugin instance (as `barcode_fields`), and can be read with `get_field_value(key)`.

#### Barcode Parsers

The mixin provides helper methods for parsing common barcode formats:

| Method | Description |
| --- | --- |
| `parse_ecia_barcode2d(barcode_data)` | Parse an [ECIA](https://www.ecianow.org/assets/docs/ECIA_Specifications.pdf) 2D barcode (ISO/IEC 15434 format) into standard field names, using the mapping returned by `ecia_field_map()` |
| `parse_isoiec_15434_barcode2d(barcode_data)` | Split an ISO/IEC 15434 barcode into its data fields. Returns an empty list if the barcode header does not match. |
| `split_fields(barcode_data, delimiter, header, trailer)` | Generic helper to strip a header and trailer, and split the barcode data into fields |

If a supplier uses non-standard ECIA data identifiers, override the `ecia_field_map()` class method.

### Supplier Company

Each supplier barcode plugin is associated with a supplier [company](../../purchasing/supplier.md), which is used to filter the matching parts and purchase orders. The supplier is read from the `SUPPLIER_ID` plugin setting.

If the `SUPPLIER_ID` setting is not set, and the plugin defines a `DEFAULT_SUPPLIER_NAME` attribute, the plugin searches for a single supplier company whose name contains this value. If exactly one match is found, the `SUPPLIER_ID` setting is set automatically.

If the plugin does not implement the `SettingsMixin`, no supplier is used, and matching is not filtered by supplier.

### Matching Barcodes

The default `scan` implementation calls `extract_barcode_fields`, and then attempts to match the extracted fields against the following objects. Each of the following methods can be overridden by the plugin, to customize the matching:

| Method | Default Behaviour |
| --- | --- |
| `get_part()` | Not implemented - returns `None` |
| `get_supplier_part()` | Matches a SupplierPart (for the supplier) by SKU, and then by MPN if there are multiple matches |
| `get_manufacturer_part()` | Matches a ManufacturerPart by MPN, which is manufactured or supplied by the supplier |
| `get_purchase_order()` | Matches a PurchaseOrder (for the supplier) by the customer order number (against the order reference), or else by the supplier order number (against the supplier reference) |
| `get_supplier()` | Returns the supplier company (see [above](#supplier-company)) |

Each method must return a single matching object, or `None` if no unique match is found. If none of the methods return a match, `scan` returns `None`.

### Receiving Items

The `/api/barcode/po-receive/` endpoint receives purchase order line items by scanning a supplier barcode. Only plugins which implement the `SupplierBarcodeMixin` are queried (in order of `BARCODE_PRIORITY`), via the `scan_receive_item` method:

::: plugin.base.barcodes.mixins.SupplierBarcodeMixin.scan_receive_item
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The default implementation matches the barcode against a purchase order line item, and receives the scanned quantity into stock (if `auto_allocate` is set, and the location and quantity are known). If a plugin overrides this method, it must return a dict:

| Key | Description |
| --- | --- |
| `no_match` | `True` if the barcode could not be fully matched against a purchase order and supplier part. Set to `False` once a line item has been matched. |
| `error` | An error message, if the item could not be received. The next plugin is queried - if no other plugin succeeds, the first error is returned to the client. |
| `success` | A success message, if the item was received |
| `action_required` | A message, if further information is required from the user to receive the item |
| `lineitem` | Details of the matched line item (`pk`, `quantity`, `supplier_part`, `purchase_order`, `location`) |

When `no_match` is `True`, the `supplier`, `PO` and `supplier_part` keys should also be provided (or `None`), to describe the partial match:

- If `supplier` is `None`, or both `PO` and `supplier_part` are `None`, the next plugin is queried.
- Otherwise (the supplier and *either* the purchase order or the supplier part was found), no further plugins are queried, and an error describing the partial match is returned to the client.

If `scan_receive_item` raises an exception, or does not return a dict, the error is logged and the next plugin is queried.

### Sample Plugin

The builtin DigiKey plugin is a minimal example of a supplier barcode plugin:

::: plugin.builtin.suppliers.digikey.DigiKeyPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
