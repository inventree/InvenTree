---
title: Action Mixin
---

## ActionMixin

The `ActionMixin` class allows a plugin to perform an arbitrary custom "action", when requested via the API.

Actions are triggered by POSTing data to the `/api/action/` endpoint. The POST request must include the name of the action to be performed, and a plugin which provides a matching action must be active. Arbitrary data can also be provided to the plugin via the `data` field:

```
POST /api/action/
{
    "action": "MyCustomAction",
    "data": {
        "foo": "bar"
    }
}
```

!!! warning "Permission Checks"
    The `/api/action/` endpoint only requires that the user is authenticated - no role or permission checks are performed. If the action reads or modifies data, the plugin is responsible for checking that the `user` has the required permissions.

    The `data` value is passed through to the plugin as provided by the client, without any validation. The plugin must validate this data before using it.

### Action Name

The action provided by the plugin is identified by the `ACTION_NAME` attribute. If `ACTION_NAME` is not set, the plugin `NAME` is used instead.

When an action request is received, each active plugin which implements the `ActionMixin` is checked in turn. The first plugin with a matching action name handles the request.

::: plugin.base.action.mixins.ActionMixin.action_name
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Performing the Action

The `perform_action` method is called when a matching action request is received. The plugin should override this method to implement the custom action.

::: plugin.base.action.mixins.ActionMixin.perform_action
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Response Data

After `perform_action` has completed, the `get_response` method is called to construct the data which is returned to the client. The default implementation returns the following data:

| Key | Description |
| --- | --- |
| `action` | The name of the action (as returned by `action_name`) |
| `result` | The value returned by `get_result` |
| `info` | The value returned by `get_info` |

A plugin can override `get_result` and `get_info` to customize these values, or override `get_response` to return entirely custom data. The returned data must be JSON serializable.

::: plugin.base.action.mixins.ActionMixin.get_result
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

::: plugin.base.action.mixins.ActionMixin.get_info
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

::: plugin.base.action.mixins.ActionMixin.get_response
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### API Responses

The `/api/action/` endpoint returns the following responses:

| Status | Response | Description |
| --- | --- | --- |
| 200 | Data returned by `get_response` | A matching plugin performed the action |
| 400 | `{"error": "No action specified"}` | The `action` field was not provided |
| 404 | `{"error": "No matching action found", "action": "..."}` | No active plugin provides the requested action |

!!! warning "Error Handling"
    If `perform_action` (or `get_response`) raises an exception, the error is logged to the [error log](../../settings/logs.md), and the next plugin is checked. If no other plugin handles the action, the client receives a 404 "No matching action found" response - the error itself is not returned to the client.

### Sample Plugin

A sample action plugin is provided in the `InvenTree` source code, which can be used as a template for creating custom action plugins:

::: plugin.samples.integration.simpleactionplugin.SimpleActionPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
