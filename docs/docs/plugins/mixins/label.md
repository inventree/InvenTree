---
title: Label Printing Mixin
---

## LabelPrintingMixin

The `LabelPrintingMixin` class allows plugins to provide custom label printing functionality. The specific implementation of a label printing plugin is quite flexible, allowing for the following functions (as a starting point):

- Printing a single label to a file, and allowing user to download
- Combining multiple labels onto a single page
- Supporting proprietary label sheet formats
- Offloading label printing to an external printer

### Print Process

When a user prints labels (via the `/api/label/print/` API endpoint), the following steps are performed:

1. The printing options (if any) provided by the selected plugin are validated.
2. A `DataOutput` object is created, which is used to track the progress (and the result) of the print job. The API returns this object immediately.
3. The print job is offloaded to the background worker, which calls the following plugin methods in order:
    - `before_printing()`
    - `print_labels()`
    - `after_printing()`

If any of these methods raise an exception, the error is logged, and the print job is marked as failed (the error message is shown to the user). If the exception is a `ValidationError`, its message is shown to the user directly.

!!! info "Background Worker"
    As the print job is run by the background worker, there is no HTTP request available to the plugin: the `request` argument passed to `print_labels` is always `None`. Use the `user` keyword argument to determine which user printed the labels.

### Entry Point

When printing labels against a particular plugin, the entry point is the `print_labels` method. The default implementation of this method iterates over each of the provided items, renders a PDF, and calls the `print_label` method for each item, providing the rendered PDF data.

::: plugin.base.label.mixins.LabelPrintingMixin.print_labels
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The `print_labels` method does not return a value. Instead, the result of the print job is stored in the provided `output` object. If no items are provided, a `ValidationError` is raised.

Both the `print_labels` and `print_label` methods may be overridden by a plugin, allowing for complex functionality to be achieved. For example, the `print_labels` method could be reimplemented to [merge all labels](#merging-labels) into a single larger page.

### Print a Single Label

A plugin which does not override `print_labels` must implement the `print_label` method, which is called once for each label:

::: plugin.base.label.mixins.LabelPrintingMixin.print_label
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The *label* data are supplied to the plugin in both `PDF` and `PNG` formats. This provides compatibility with a great range of label printers "out of the box". Conversion to other formats, if required, is left as an exercise for the plugin developer.

### File Generation

If the label printing plugin generates a file (which the user can download), the default `print_labels` method calls the `get_generated_file` method after all labels have been printed. The returned file is attached to the `DataOutput` object.

::: plugin.base.label.mixins.LabelPrintingMixin.get_generated_file
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

A plugin which overrides `print_labels` must instead attach the file itself, by calling `output.mark_complete(output=generated_file)`.

The `before_printing` and `after_printing` methods can be used to prepare for (and clean up after) a print job. For example, the builtin `InvenTreeLabelPlugin` collects the rendered PDF data for each label in `print_label`, and stitches it together into a single PDF file in `get_generated_file`. It uses `before_printing` to reset the list of collected labels before each print job:

```python
def before_printing(self):
    """Reset the list of label outputs."""
    self.outputs = []

def print_label(self, **kwargs):
    """Print a single label."""
    self.outputs.append(kwargs['pdf_data'])

def get_generated_file(self, **kwargs):
    """Stitch together the individual label outputs."""
    ...
    return ContentFile(pdf_data, 'labels.pdf')
```

### Background Printing

The whole print job is already run by the background worker. By default (`BLOCKING_PRINT = True`), the `print_label` method is called for each label in turn, within the same task.

Setting `BLOCKING_PRINT = False` causes a *separate* background task to be queued for each label instead. This can be useful when printing to an external (networked) printer, so that each label is sent independently:

```python
class MyPrinterPlugin(LabelPrintingMixin, InvenTreePlugin):
    BLOCKING_PRINT = False
```

Note the following differences when `BLOCKING_PRINT = False`:

- The `context` keyword argument is not passed to `print_label` (it cannot be stored in the task queue).
- The print job is marked as complete once all labels have been *queued*, not printed.
- If `print_label` raises an exception, the print job is not marked as failed. Instead, the error is logged, and the user who printed the labels receives a *Label printing failed* notification. The task is not retried.

!!! info "Example Plugin"
    Check out the [inventree-brother-plugin](https://github.com/inventree/inventree-brother-plugin) which provides native support for the Brother QL and PT series of networked label printers

!!! tip "Custom Code"
    If your plugin overrides the `print_labels` method, the `BLOCKING_PRINT` attribute has no effect, unless your implementation uses it.

### Printing Options

A printing plugin can define custom options as a serializer class called `PrintingOptionsSerializer`. These options are shown to the user when printing, and are passed to the `print_labels` / `print_label` methods as a `dict`, in the `printing_options` keyword argument. This can be used to e.g. let the user dynamically select the orientation of the label, the color mode, ... for each print job.

The following simple example shows how to implement an orientation select. For more information about how to define fields, refer to the django rest framework (DRF) [documentation](https://www.django-rest-framework.org/api-guide/fields/).

```py
from rest_framework import serializers

class MyLabelPrinter(LabelPrintingMixin, InvenTreePlugin):
    ...

    class PrintingOptionsSerializer(serializers.Serializer):
        orientation = serializers.ChoiceField(choices=[
            ("landscape", "Landscape"),
            ("portrait", "Portrait"),
        ])

    def print_label(self, **kwargs):
        print(kwargs["printing_options"]) # -> {"orientation": "landscape"}
        ...
```

To expose options dynamically (e.g. based on the request), implement the `get_printing_options_serializer` method instead:

::: plugin.base.label.mixins.LabelPrintingMixin.get_printing_options_serializer
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

This method is called in the API request (not in the background worker), both when printing labels and when the user interface requests the available options.

### Helper Methods

The plugin class provides a number of additional helper methods which may be useful for generating labels:

| Method | Description |
| --- | --- |
| render_to_pdf | Render label template to an in-memory PDF object |
| render_to_html | Render label template to a raw HTML string |
| render_to_png | Convert PDF data to an in-memory PNG image |

!!! info "Use the Source"
    These methods are available for more complex implementations - refer to the source code for more information!

### Merging Labels

To merge (combine) multiple labels into a single output (for example printing multiple labels on a single sheet of paper), the plugin must override the `print_labels` method and implement the required functionality. Refer to the builtin [label sheet plugin](../builtin/inventree_label_sheet.md) (`InvenTreeLabelSheetPlugin`) for an example.

### Web Integration

If label printing plugins are enabled, they are able to be used directly from the InvenTree web interface:

{{ image("plugin/print_label_select_plugin.png", "Print label via plugin") }}

### App Integration

Label printing plugins also allow direct printing of labels via the [mobile app](../../app/stock.md#print-label)

### Simple Example

Plugins which implement the `LabelPrintingMixin` mixin class can be implemented by simply providing a `print_label` method:

```python
from dummy_printer import printer_backend

class MyLabelPrinter(LabelPrintingMixin, InvenTreePlugin):
    """
    A simple example plugin which provides support for a dummy printer.

    A more complex plugin would communicate with an actual printer!
    """

    NAME = "MyLabelPrinter"
    SLUG = "mylabel"
    TITLE = "A dummy printer"

    # Queue a separate background task for each label
    BLOCKING_PRINT = False

    def print_label(self, **kwargs):
        """Send the label to the printer."""
        png_file = kwargs['png_file']
        width = kwargs['width']
        height = kwargs['height']

        # This dummy printer supports printing of raw image files
        printer_backend.print(png_file, w=width, h=height)
```

### Default Plugin

InvenTree supplies the `InvenTreeLabelPlugin` out of the box, which generates a PDF file which is then available for immediate download by the user.

The default plugin also features a *DEBUG* mode which generates a raw HTML output, rather than PDF. This can be handy for tracking down any template rendering errors in your labels.

::: plugin.builtin.labels.inventree_label.InvenTreeLabelPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
