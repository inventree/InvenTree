---
title: Report Mixin
---

## ReportMixin

The `ReportMixin` class provides a plugin with the ability to extend the functionality of custom [report templates](../../report/report.md). A plugin which implements the ReportMixin mixin class can add custom context data to a report template for rendering, and can also receive a callback when a report is generated.

!!! info "Default Behavior"
    None of the methods described below need to be implemented by a plugin. The default implementation of each method does nothing.

!!! info "Error Handling"
    If any of these methods raises an exception, the error is logged and report (or label) generation continues as normal. The context data from that plugin may be missing or incomplete.

### Add Report Context

A plugin which implements the ReportMixin mixin can define the `add_report_context` method, allowing custom context data to be added to a report template at time of printing.

This method is called each time the context for a report is generated, and is passed the following arguments:

| Argument | Description |
| --- | --- |
| `report_instance` | The report template instance which is being rendered |
| `model_instance` | The model instance against which the report is being generated |
| `user` | The user who initiated the report generation. This may be `None` |
| `context` | The context dictionary, which can be modified in-place |

Any data added to the provided `context` dictionary is made available to the report template, and can be rendered using standard django template syntax:

```python
def add_report_context(self, report_instance, model_instance, user, context):
    """Add extra context data to the report template."""
    context['my_custom_data'] = self.calculate_custom_data(model_instance)
```

!!! warning "Called Multiple Times"
    The context for each item may be generated more than once while printing a report (for example, once to generate the output filename, and again to render the report). The `add_report_context` method should therefore be idempotent - calling it again with the same arguments should produce the same result, and should not have side effects.

#### Merged Reports

If the report template has the *merge* option enabled, a single report is generated for all of the selected items:

- `add_report_context` is called once for each item, with that item as `model_instance`.
- The `context` passed to the plugin is the context of that single item, which is stored in the `instances` list of the report context. Data added by the plugin is therefore accessed in the template via `instances`, and is *not* available at the top level of the report context.

```html
{% raw %}
{% for item in instances %}
{{ item.my_custom_data }}
{% endfor %}
{% endraw %}
```

### Add Label Context

Similarly, the `add_label_context` method allows custom context data to be added to a [label template](../../report/labels.md) at time of printing. This method is called each time the context for a label is generated:

| Argument | Description |
| --- | --- |
| `label_instance` | The label template instance which is being rendered |
| `model_instance` | The model instance against which the label is being generated |
| `user` | The user who initiated the label generation. This may be `None` |
| `context` | The context dictionary, which can be modified in-place |

```python
def add_label_context(self, label_instance, model_instance, user, context):
    """Add extra context data to the label template."""
    context['my_label_data'] = self.calculate_label_data(model_instance)
```

!!! info "No Label Callback"
    There is no callback method for generated labels. To process the output of a label template, implement a [label printing plugin](./label.md) instead.

### Report Callback

The `report_callback` method is called after a report has been generated, and allows the plugin to perform custom actions with the generated report - for example, forwarding the report to an external system, or performing custom post-processing.

| Argument | Description |
| --- | --- |
| `template` | The report template instance which was used to generate the report |
| `instance` | The model instance against which the report was generated |
| `report` | The generated report. This is the PDF file data (`bytes`), or the rendered HTML (`str`) if the {{ globalsetting("REPORT_DEBUG_MODE", short=True) }} setting is enabled |
| `user` | The user who initiated the report generation. This may be `None` |

```python
def report_callback(self, template, instance, report, user, **kwargs):
    """Custom callback function - called after a report is generated."""
    # For example, forward the generated report to an external service
    self.upload_to_external_service(report)
```

The callback is called once for each item which is printed. If the report template has the *merge* option enabled, the callback is called only once, for the merged report - and the `instance` argument is the *last* item in the list of selected items.

### Sample Plugin

A sample plugin which provides additional context data to the report templates is available:

::: plugin.samples.integration.report_plugin_sample.SampleReportPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
