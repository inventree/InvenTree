---
title: Transition Mixin
---

## TransitionMixin

The `TransitionMixin` allows plugins to provide custom state transition logic for InvenTree models.

Model types which support transition between different "states" (e.g. orders), can be extended to support custom transition logic by implementing the `TransitionMixin` class.

This allows for custom functionality to be executed when a state transition occurs, such as sending notifications, updating related models, or performing other actions.

Additionally, the mixin can be used to prevent certain transitions from occurring, or to replace the default transition logic based on custom conditions.

### Supported Models

The transition handlers are called for each status change which is performed by a transition method of models which support state transitions - for example, placing, completing, cancelling or holding an order.

### Transition Handlers

A plugin provides its transition logic as a list of *transition handlers*. Each handler is an instance of a class which inherits from `TransitionMethod` (from `generic.states`), and implements the `transition` method.

The list of handlers is provided by the `TRANSITION_HANDLERS` class attribute. To provide the handlers dynamically, override the `get_transition_handlers` method instead:

::: plugin.base.integration.TransitionMixin.TransitionMixin.get_transition_handlers
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

If `get_transition_handlers` raises an exception, or does not return a list, an error is logged ([INVE-E9](../../settings/error_codes.md#inve-e9)) and the handlers of that plugin are skipped. Any item in the list which is not a `TransitionMethod` instance is also logged and skipped.

### Transition Method

The `transition` method of each handler is called when a state transition is requested:

- Handlers are called in turn - for each active plugin, and each handler of that plugin.
- Handlers are called inside the database transaction of the state transition, *before* the transition is performed. They are called before InvenTree checks that the transition is allowed from the current state.
- The handler can choose to *ignore*, *veto* or *handle* the transition - see the method documentation below.

::: generic.states.transition.TransitionMethod.transition
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

!!! warning "Exceptions"
    Any exception raised by a handler (not just `ValidationError`) cancels the transition, and the exception is passed back to the caller.

!!! warning "Handled Transitions"
    If a handler returns a truthy value, InvenTree does not change the status of the instance, does not save it, and does not trigger the transition event. The handler is responsible for any changes which it makes.

### Target State

The `target_state` argument is usually a status value (e.g. `ReturnOrderStatus.COMPLETE`). However, some transitions do not have a single fixed target state. In these cases, `target_state` is a *state proxy* object, and does not compare equal to any status value:

| Transition | Target State |
| --- | --- |
| Build Order - complete / cancel | A `DEFERRABLE` proxy. The real target state is available as `target_state.target` |
| Sales Order - ship / complete | A `RETURN_VALUE` proxy. The possible target states are available as `target_state.allowed_states` |

To handle these transitions, resolve the target state before comparing it:

```python
target = getattr(target_state, 'target', target_state)

if target == BuildStatus.COMPLETE:
    ...
```

### Sample Plugin

A sample plugin is provided, which prevents a return order from being completed unless it has a responsible owner:

::: plugin.samples.integration.transition.SampleTransitionPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
