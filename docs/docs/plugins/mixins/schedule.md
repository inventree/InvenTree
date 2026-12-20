---
title: Schedule Mixin
---

## ScheduleMixin

The ScheduleMixin class provides a plugin with the ability to call functions at regular intervals.

- Functions are registered with the InvenTree worker which runs as a background process.
- Scheduled functions do not accept any arguments
- Plugin member functions can be called
- Global functions can be specified using dotted notation

!!! tip "Enable Schedule Integration"
    The {{ globalsetting("ENABLE_PLUGINS_SCHEDULE", short=True) }} setting must be enabled in the [plugin settings](../../settings/global.md#plugin-settings), for scheduled plugin tasks to be activated.

{{ image("plugin/enable_schedule.png", "Enable schedule integration") }}

### Scheduled Tasks

A plugin defines its scheduled tasks using the `SCHEDULED_TASKS` class attribute. This is a dict, where each key is the name of a task, and each value is a dict which defines the task:

```python
SCHEDULED_TASKS = {
    'member': {
        'func': 'my_member_function',
        'schedule': 'I',
        'minutes': 30,
    },
    'global': {
        'func': 'my_plugin.tasks.my_global_function',
        'schedule': 'D',
        'repeats': 5,
    },
}
```

Each task supports the following options:

| Option | Required | Description |
| --- | --- | --- |
| `func` | Yes | The function to call. See [Task Functions](#task-functions) below |
| `schedule` | Yes | The schedule type - see [Schedule Types](#schedule-types) below |
| `minutes` | For `I` only | The interval (in minutes) between task runs. This is required if the schedule type is `I` |
| `repeats` | No | The number of times the task is run. If not specified, the task repeats forever |

!!! info "Dynamic Tasks"
    To define the scheduled tasks dynamically (for example, based on the value of a plugin setting), override the `get_scheduled_tasks` method instead. This method returns a dict in the same format as `SCHEDULED_TASKS`.

    The tasks are only read when the plugin is activated (for example, at server startup, or when the plugin registry is reloaded). Changing a setting does not change the registered tasks until the plugins are reloaded.

#### Schedule Types

The `schedule` option must be one of the following values:

| Value | Schedule |
| --- | --- |
| `I` | Every `minutes` minutes |
| `H` | Hourly |
| `D` | Daily |
| `W` | Weekly |
| `M` | Monthly |
| `Q` | Quarterly |
| `Y` | Yearly |

Other schedule types (such as *once* or *cron*) are not supported, and are rejected. The value should be specified in upper case.

#### Task Functions

The `func` option can take two different forms:

- **Member function**: A name without any dots (e.g. `'my_member_function'`) calls the member function of that name, on the plugin instance.
- **Global function**: A dotted path (e.g. `'my_plugin.tasks.my_global_function'`) calls the global function at that import path.

The function is called by the background worker, with no arguments. Any exception raised by the function is reported by the background worker as a failed task.

### Task Registration

When the plugin is activated, each task is registered with the background worker, with the name `plugin.<slug>.<key>` (where `<slug>` is the plugin slug and `<key>` is the key of the task in `SCHEDULED_TASKS`). If a task with the same name already exists, it is updated.

- If the task definitions are invalid (e.g. a missing `func` or `schedule` option, an unsupported schedule type, or an `I` task without `minutes`), an error is logged and none of the tasks for that plugin are registered.
- Any existing `plugin.*` tasks which are not registered by an active plugin are deleted. This removes the tasks of plugins which have been disabled or uninstalled, and tasks which have been removed from a plugin. If the {{ globalsetting("ENABLE_PLUGINS_SCHEDULE", short=True) }} setting is disabled, all plugin tasks are deleted.

### Sample Plugin

An example of a plugin which supports scheduled tasks:

::: plugin.samples.integration.scheduled_task.ScheduledTaskPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
