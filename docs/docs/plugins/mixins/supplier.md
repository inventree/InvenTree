---
title: Supplier Mixin
---

## SupplierMixin

The `SupplierMixin` class enables plugins to integrate with external suppliers, enabling seamless creation of parts, supplier parts, and manufacturer parts with just a few clicks from the supplier. The import process is split into multiple phases:

- Search supplier
- Select InvenTree category
- Match Part Parameters
- Create initial Stock

!!! info "Updating Supplier Parts"
    To update *existing* supplier parts with live stock, lead time and pricing data from a supplier, use the [SupplierDataMixin](./supplier_data.md).

!!! info "Supplier Setting"
    The `SupplierMixin` inherits from the [SettingsMixin](./settings.md), and automatically adds a required `SUPPLIER` setting to the plugin. This setting selects the supplier [company](../../purchasing/supplier.md) in InvenTree which the plugin integrates with, and is available to the plugin via the `supplier_company` property. A plugin which uses the `SupplierMixin` does not need to add the `SettingsMixin` itself.

### Import Process

A plugin can connect to multiple suppliers. The `get_suppliers` method should return a list of available supplier connections (e.g. using different credentials), each identified by a unique slug.

The import process works as follows:

1. When a user initiates a search through the UI, the `get_search_results` method is called with the supplier slug (returned by `get_suppliers`) and the search term. It returns a list of search results.
2. If the user decides to import a specific search result, the `id` of that result (which defaults to its `sku`) is passed to `get_import_data`, along with the supplier slug. This method should return all of the data which is needed for the import process. The data can be any object - it is passed to each of the following methods.
3. If the user is importing a new part, the `import_part` method is called to create the part. If the user is adding a supplier to an existing part, this step is skipped.
4. The `import_manufacturer_part` and `import_supplier_part` methods are called to create the manufacturer part and supplier part. If the part does not yet have a default supplier, the new supplier part is marked as the primary supplier part.
5. The `get_pricing_data` and `get_parameters` methods are called. The price breaks are used when creating initial stock through the UI in the part import wizard. The parameters can then be matched to InvenTree [parameter templates](../../concepts/parameters.md) by the user, with some provided guidance.

Steps 3 to 5 are run inside a single database transaction. If any of these methods raises an exception, the transaction is rolled back, and no parts are created.

!!! info "Error Handling"
    - If `get_import_data` (or any of the following methods) raises `PartNotFoundError`, the API returns a `404` error.
    - If any other exception is raised by `get_search_results`, `get_import_data` or the import methods, the API returns a `500` error, with the exception message as the error detail.

### Supplier Methods

The following methods must be overridden by the plugin:

::: plugin.base.supplier.mixins.SupplierMixin
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members:
        - get_suppliers
        - get_search_results
        - get_import_data
        - get_pricing_data
        - get_parameters
        - import_part
        - import_manufacturer_part
        - import_supplier_part
      extra:
        show_sources: True

### Sample Plugin

A simple example is provided in the InvenTree code base. Note that this uses some static data, but this can be extended in a real world plugin to e.g. call the supplier's API:

::: plugin.samples.supplier.supplier_sample.SampleSupplierPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
