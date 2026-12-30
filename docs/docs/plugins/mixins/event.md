---
title: Event Mixin
---

## EventMixin

The `EventMixin` class enables plugins to respond to certain triggered events.

When a certain (server-side) event occurs, the background worker passes the event information to any plugins which inherit from the `EventMixin` base class.

!!! tip "Enable Event Integration"
    The {{ globalsetting("ENABLE_PLUGINS_EVENTS", short=True) }} setting must be enabled (in the [plugin settings](../../settings/global.md#plugin-settings)) to allow plugins to respond to events. While it is disabled, no events are triggered at all.

{{ image("plugin/enable_events.png", "Enable event integration") }}

!!! info "Worker debugging"
    As the events are offloaded to a background worker, debugging the `process_event()` function needs some extra consideration. Please see the [Run background workers](../../develop/devcontainer.md#run-background-workers) section for further information.

### Event Processing

When an event is triggered, it is processed in the following steps:

1. The event is queued for the background worker. Plugins are not called in the request which triggered the event.
2. The background worker calls `wants_process_event()` for each active plugin which implements the `EventMixin`.
3. For each plugin which wants the event, a separate task is queued, which calls the plugin's `process_event()` method.

### Process Event

A plugin must implement the `process_event` method:

::: plugin.base.event.mixins.EventMixin.process_event
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! warning "Errors and Retries"
    If `process_event()` raises an exception, the error is logged and the task is retried by the background worker (up to the configured maximum number of attempts). The `process_event()` method may therefore be called more than once for the same event - see [Event ID](#event-id) below.

### Filter Events

A plugin may optionally implement the `wants_process_event` method, to select which events it wants to process:

::: plugin.base.event.mixins.EventMixin.wants_process_event
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Filtering events here can significantly reduce the workload on the background worker, as no processing task is queued for events which the plugin does not want.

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
    If an identical event (with the same event name and arguments) is already waiting in the queue to be processed by a plugin, a newly triggered event is merged with the queued event, rather than being processed separately. In this case, the `event_id` and `timestamp` of the queued (earlier) event are passed to the plugin.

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

The event name is formed from the name of the database table for the model (e.g. `part_part`, `stock_stockitem`), followed by the action. The table name is usually `<app>_<model>`, but some models use a different table name - for example, `SupplierPart` objects generate `part_supplierpart.*` events, and `Parameter` objects generate `part_partparameter.*` events.

Each generic event is called with the following keyword arguments:

| Argument | Description |
| --- | --- |
| `model` | The name of the model class, as a string (e.g. `'Part'`, `'StockItem'`) |
| `id` | The primary key of the object |

### Object Created

When a new object is created in the database, an event is generated with the name `<table>.created`.

**Example:**

A new `Part` object is created with primary key `123`, resulting in the following event being generated:

```python
trigger_event('part_part.created', model='Part', id=123)
```

### Object Updated

When an object is updated in the database, an event is generated with the name `<table>.saved`.

**Example:**

A `Part` object with primary key `123` is updated, resulting in the following event being generated:

```python
trigger_event('part_part.saved', model='Part', id=123)
```

### Object Deleted

When an object is deleted from the database, an event is generated with the name `<table>.deleted`. The `id` argument may be `None` if the primary key of the deleted object is not available.

**Example:**

A `Part` object with primary key `123` is deleted, resulting in the following event being generated:

```python
trigger_event('part_part.deleted', model='Part', id=123)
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

The arguments passed with the `stockitem.consumed` event are described in the [stock consumption](../../stock/consumption.md#plugin-events) documentation.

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

### Transfer Order Events

::: order.events.TransferOrderEvents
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

## Custom Events

A plugin (or any other code) can trigger its own events, using the `trigger_event` function. Any positional and keyword arguments are passed through to the `process_event()` method of each plugin which processes the event. Arguments must be serializable, as the event is stored in the database until the background worker processes it.

```python
from plugin.events import trigger_event

trigger_event('myplugin.something_happened', id=123, status='ok')
```

To trigger many events at once (for example, inside a loop), wrap the calls in the `batch_events` context manager. Events triggered within this context are queued together when the current database transaction is committed, and are discarded if the transaction is rolled back:

```python
from plugin.events import batch_events, trigger_event

with batch_events():
    for item in items:
        trigger_event('myplugin.item_updated', id=item.pk)
```

## Sample Plugins

### Sample Plugin - All Events

Implementing classes must at least provide a `process_event` function:

::: plugin.samples.event.event_sample.EventPluginSample
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

### Sample Plugin - Specific Events

If you want to process just some specific events, you can also implement the `wants_process_event` function to decide whether to process each event:

::: plugin.samples.event.filtered_event_sample.FilteredEventPluginSample
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
