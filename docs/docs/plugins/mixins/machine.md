---
title: Machine Mixin
---

## MachineDriverMixin

The `MachineDriverMixin` class is used to implement custom machine drivers (or machine types) in InvenTree.

InvenTree supports integration with [external machines](../machines/overview.md), through the use of plugin-supplied device drivers.

### get_machine_drivers

To register custom machine driver(s), the `get_machine_drivers` method must be implemented. This method should return a list of machine driver *classes* (not instances) that the plugin supports. Each driver class must inherit from the base driver of the machine type it supports (e.g. `LabelPrinterBaseDriver` for [label printers](../machines/label_printer.md)).

::: plugin.base.integration.MachineMixin.MachineDriverMixin.get_machine_drivers
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

The default implementation returns an empty list, meaning no custom machine drivers are registered.

### get_machine_types

To register custom machine type(s), the `get_machine_types` method must be implemented. This method should return a list of machine type *classes* (not instances) that the plugin supports. Each machine type class must inherit from `BaseMachineType`.

::: plugin.base.integration.MachineMixin.MachineDriverMixin.get_machine_types
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

The default implementation returns an empty list, meaning no custom machine types are registered.

### Validation

Both methods are called (for each active plugin) when the machine registry is loaded. Each returned class is checked before it is registered:

- A class which does not inherit from `BaseMachineType` (or `BaseDriver`) is rejected, and an `INVE-E12` error is logged.
- A class which does not define all of the required attributes (e.g. `SLUG`, `NAME`, `DESCRIPTION`), or does not override all of the required methods, is rejected.
- A class with the same `SLUG` as an already registered machine type (or driver) is rejected.

If either method raises an exception (or returns an instance rather than a class), the error is logged and shown in the machine registry status, and no further classes from that plugin are registered.

### Sample Plugin

A sample plugin is provided which implements a simple [label printing](../machines/label_printer.md) machine driver:

::: plugin.samples.machines.sample_printer.SamplePrinterMachine
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
