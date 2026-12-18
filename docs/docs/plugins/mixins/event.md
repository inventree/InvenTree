---
title: Event Mixin
---

## EventMixin

The `EventMixin` class enables plugins to respond to certain triggered events.

When a certain (server-side) event occurs, the background worker passes the event information to any plugins which inherit from the `EventMixin` base class.

!!! tip "Enable Event Integration"
    The *Enable Event Integration* option must first be enabled to allow plugins to respond to events.

{{ image("plugin/enable_events.png", "Enable event integration") }}

!!! info "Worker debugging"
    As the events are offloaded to a background worker debugging the `process_event()` function need some extra consideration. Please see  the [Run background workers](../../develop/devcontainer.md#run-background-workers) section for further information.

## Events

Events are passed through using a string identifier, e.g. `build.completed`

The arguments (and keyword arguments) passed to the receiving function depend entirely on the type of event.

### Event Timestamp

Events are processed asynchronously by the background worker, so there may be a delay between when an event is triggered and when it is processed by a plugin. To account for this, the time at which the event was triggered is recorded, and passed through to the `process_event()` function as the `timestamp` keyword argument.

The `timestamp` is provided as an [ISO-8601](https://en.wikipedia.org/wiki/ISO_8601) formatted string, in UTC (e.g. `2026-01-01T12:34:56.789012+00:00`). It can be converted back into a `datetime` object as follows:

```python
from datetime import datetime

def process_event(self, event, *args, **kwargs):
    timestamp = datetime.fromisoformat(kwargs['timestamp'])
```

### Event ID

Each triggered event is assigned a unique identifier, which is passed through to the `process_event()` function as the `event_id` keyword argument. The `event_id` is a [UUID](https://en.wikipedia.org/wiki/Universally_unique_identifier) string (e.g. `'3f2b8c1e-6d4a-4c4e-9b7a-2e1d5f8a9c03'`).

The same `event_id` is provided to every plugin which processes the event, and it does not change if processing of the event is retried (e.g. because the `process_event()` function raised an exception). This allows a plugin to detect (and skip) an event which it has already processed:

```python
def process_event(self, event, *args, **kwargs):
    event_id = kwargs['event_id']

    if self.already_processed(event_id):
        return

    ...
```

!!! info "Duplicate Events"
    If an identical event (with the same event name and arguments) is already waiting in the queue for the background worker, a newly triggered event is merged with the queued event, rather than being processed separately. In this case, the `event_id` and `timestamp` of the queued (earlier) event are passed to the plugin.

### Event User

If an event is triggered as the result of an action by an authenticated user (e.g. via the API or web interface), the ID of that user is passed through to the `process_event()` function as the `user_id` keyword argument.

The `user_id` keyword argument is not provided if there is no authenticated user associated with the event - for example, events triggered by a background task or a management command. Some events explicitly provide the `user_id` (which may be `None`) - in this case the provided value is passed through unchanged.

```python
from django.contrib.auth.models import User

def process_event(self, event, *args, **kwargs):
    if user_id := kwargs.get('user_id'):
        user = User.objects.filter(pk=user_id).first()
```

!!! info "Read the Code"
    Implementing a response to a particular event requires a working knowledge of the InvenTree code base, especially related to that event being received. While the *available* events are documented here, to implement a response to a particular event you will need to read the code to understand what data is passed to the event handler.

## Generic Events

There are a number of *generic* events which are generated on certain database actions. Whenever a database object is created, updated, or deleted, a corresponding event is generated.

#### Object Created

When a new object is created in the database, an event is generated with the following event name: `<app>_<model>.created`, where `<model>` is the name of the model class (e.g. `part`, `stockitem`, etc).

The event is called with the following keywords arguments:

- `model`: The model class of the object that was created
- `id`: The primary key of the object that was created

**Example:**

A new `Part` object is created with primary key `123`, resulting in the following event being generated:

```python
trigger_event('part_part.created', model='part', id=123)
```

### Object Updated

When an object is updated in the database, an event is generated with the following event name: `<app>_<model>.saved`, where `<model>` is the name of the model class (e.g. `part`, `stockitem`, etc).

The event is called with the following keywords arguments:

- `model`: The model class of the object that was updated
- `id`: The primary key of the object that was updated

**Example:**

A `Part` object with primary key `123` is updated, resulting in the following event being generated:

```python
trigger_event('part_part.saved', model='part', id=123)
```

### Object Deleted

When an object is deleted from the database, an event is generated with the following event name: `<app>_<model>.deleted`, where `<model>` is the name of the model class (e.g. `part`, `stockitem`, etc).

The event is called with the following keywords arguments:

- `model`: The model class of the object that was deleted
- `id`: The primary key of the object that was deleted (if available)

**Example:**

A `Part` object with primary key `123` is deleted, resulting in the following event being generated:

```python
trigger_event('part_part.deleted', model='part', id=123)
```

!!! warning "Object Deleted"
    Note that the event is triggered *after* the object has been deleted from the database, so the object itself is no longer available.

### Excluded Tables

Generic events are not generated for some internal tables (such as user accounts, sessions, notifications and plugin configuration).

Generic events for audit log entries (the `audit_auditlogentry` table) are also excluded by default, as an audit log entry is written for almost every change in the database. To receive these events, enable the {{ globalsetting("AUDIT_LOG_ENABLE_EVENTS", short=True) }} setting.

## Specific Events

In addition to the *generic* events listed above, there are a number of other events which are triggered by *specific* actions within the InvenTree codebase.

The available events are provided in the enumerations listed below. Note that while the names of the events are documented here, the exact arguments passed to the event handler will depend on the specific event being triggered.

### Build Events

::: build.events.BuildEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Part Events

::: part.events.PartEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Stock Events

::: stock.events.StockEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Purchase Order Events

::: order.events.PurchaseOrderEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Sales Order Events

::: order.events.SalesOrderEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Return Order Events

::: order.events.ReturnOrderEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Plugin Events

::: plugin.events.PluginEvents
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

## Samples

### Sample Plugin - All events

Implementing classes must at least provide a `process_event` function:

::: plugin.samples.event.event_sample.EventPluginSample
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Sample Plugin - Specific Events

If you want to process just some specific events, you can also implement the `wants_process_event` function to decide if you want to process this event or not. This function will be executed synchronously, so be aware that it should contain simple logic.

Overall this function can reduce the workload on the background workers significantly since less events are queued to be processed.

::: plugin.samples.event.filtered_event_sample.FilteredEventPluginSample
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
