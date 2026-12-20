---
title: Data Export Mixin
---

## DataExportMixin

The `DataExportMixin` class provides a plugin with the ability to customize the data export process. The [InvenTree API](../../api/index.md) provides an integrated method to export a dataset to a tabulated file. The default export process is generic, and simply exports the data presented via the API in a tabulated file format.

Custom data export plugins allow this process to be adjusted:

- Data columns can be added or removed
- Rows can be removed or added
- Custom calculations or annotations can be performed.

### Export Process

When a user requests a data export, the following steps are performed:

1. The list of available export plugins is determined, by calling `supports_export` on each plugin which implements the `DataExportMixin`.
2. The user selects a plugin, an export format, and any [custom export options](#custom-export-options) provided by the selected plugin.
3. The export options are validated, and the export is offloaded to the background worker. The API immediately returns a `DataOutput` object, which the user interface uses to track the progress of the export.
4. In the background worker, the plugin methods are called in this order:
    - `filter_queryset`
    - `generate_filename`
    - `export_data`
    - `update_headers`
5. The returned data is written to a file in the selected format, and attached to the `DataOutput` object.

!!! info "Background Worker"
    The plugin methods (other than `supports_export`) are run by the background worker, not in the original API request. The request object available in the serializer context is re-created by the worker, and only provides the `user` and `query_params` attributes of the original request.

!!! warning "Errors"
    If any of the plugin methods (other than `supports_export`) raise an exception, the error is logged, and the export fails with a generic error message.

### Supported Export Types

Each plugin can dictate which datasets are supported using the `supports_export` method. This allows a plugin to dynamically specify whether it can be selected by the user for a given export session.

::: plugin.base.integration.DataExport.DataExportMixin.supports_export
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

This method is called (in the API request) with the following arguments:

| Argument | Description |
| --- | --- |
| `model_class` | The model class being exported (e.g. `Part`) |
| `user` | The user requesting the export (keyword argument) |
| `serializer_class` | The serializer class used by the API endpoint (keyword argument) |
| `view_class` | The API view class (keyword argument) |

The default implementation returns `True` for all data types. If this method raises an exception, the error is logged and the plugin is treated as not supporting the export.

### Filename Generation

The `generate_filename` method constructs a filename for the exported file.

::: plugin.base.integration.DataExport.DataExportMixin.generate_filename
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

### Queryset Filtering

The `filter_queryset` method allows the plugin to provide custom filtering to the database query, before it is exported. The provided queryset has already been filtered according to the query parameters of the API request.

::: plugin.base.integration.DataExport.DataExportMixin.filter_queryset
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

### Export Data

The `export_data` method performs the step of transforming a [Django QuerySet]({% include "django.html" %}/ref/models/querysets/) into a list of rows. Each row is a `dict` object, which maps column names (matching the keys of the `headers`) to values. The returned rows are written to file using the [tablib](https://tablib.readthedocs.io/en/stable/) library.

::: plugin.base.integration.DataExport.DataExportMixin.export_data
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

The `context` argument is a `dict` which contains the validated [custom export options](#custom-export-options) (if any), plus the requesting user (under the `user` key).

!!! warning "Return Type"
    The `export_data` method *must* return a `list` of `dict` objects. Any other return type causes the export to fail.

The default implementation uses the builtin tabulation functionality of the provided serializer class. In most cases, this will be sufficient. It fetches rows from the database in chunks of `EXPORT_CHUNK_SIZE` (default: 250) rows, and updates the `progress` attribute of the `output` object after each chunk, so that the user can see the progress of the export. A plugin which overrides `export_data` should update `output.progress` in the same way (the `output.total` value is already set to the number of rows in the queryset).

### Adjust Columns

The `update_headers` method allows the plugin to adjust the columns selected to be exported to the file. It receives an ordered dict which maps column names to the column labels displayed in the exported file. It is called *after* `export_data`, so it can use information collected while exporting the data (e.g. to add a column for each parameter found).

::: plugin.base.integration.DataExport.DataExportMixin.update_headers
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

### User Permissions

The default export process only exports the data which the API endpoint itself provides, and the endpoint has already checked that the user has permission to view this data. A plugin which exports *additional* data (e.g. data from related models) must check that the requesting user has permission to view that data. Use the `get_export_user` method to determine which user requested the export:

::: plugin.base.integration.DataExport.DataExportMixin.get_export_user
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

```python
from users.permissions import check_user_permission

def export_data(self, queryset, serializer_class, headers, context, output, serializer_context=None, **kwargs):
    user = self.get_export_user(serializer_context, output)

    include_stock = user is not None and check_user_permission(user, StockItem, 'view')
    ...
```

## Custom Export Options

To provide the user with custom options to control the behavior of the export process *at the time of export*, the plugin can define a custom serializer class.

To enable this feature, set the `ExportOptionsSerializer` attribute of the plugin class to a DRF serializer class. The validated values are passed to the plugin methods via the `context` argument. To generate the serializer dynamically, override the `get_export_options_serializer` method instead:

::: plugin.base.integration.DataExport.DataExportMixin.get_export_options_serializer
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

!!! warning "Field Names"
    The name of each field in the options serializer *must* start with `export_` (e.g. `export_include_stock`). Any other fields are ignored - they are not shown to the user, and their values are not passed to the plugin.

```python
from rest_framework import serializers

class MyExportOptionsSerializer(serializers.Serializer):
    export_include_stock = serializers.BooleanField(
        default=True, label='Include Stock', help_text='Include stock data'
    )

class MyExporter(DataExportMixin, InvenTreePlugin):
    ExportOptionsSerializer = MyExportOptionsSerializer

    def export_data(self, queryset, serializer_class, headers, context, output, **kwargs):
        include_stock = context.get('export_include_stock', True)
        ...
```

Refer to the [BOM Exporter](#bom-exporter) source code below for a complete example.

## Builtin Exporter Classes

InvenTree provides the following builtin data exporter classes.

### InvenTreeExporter

A generic exporter class which simply serializes the API output into a data file.

::: plugin.builtin.exporter.inventree_exporter.InvenTreeExporter
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### BOM Exporter

A custom exporter which only supports [bill of materials](../../manufacturing/bom.md) exporting.

::: plugin.builtin.exporter.bom_exporter.BomExporterPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Parameter Exporter

A custom exporter which adds a column for each [parameter](../../concepts/parameters.md) to the exported data, for any model which supports parameters.

::: plugin.builtin.exporter.parameter_exporter.ParameterExporter
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Part Stocktake Exporter

A custom exporter which exports stocktake data (stock quantities and pricing) for parts.

::: plugin.builtin.exporter.stocktake_exporter.PartStocktakeExporter
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

## Source Code

The full source code of the `DataExportMixin` class:

{{ includefile("src/backend/InvenTree/plugin/base/integration/DataExport.py", title="DataExportMixin") }}
