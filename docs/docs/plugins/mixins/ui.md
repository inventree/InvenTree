---
title: User Interface Mixin
---

## UserInterfaceMixin

The `UserInterfaceMixin` class provides a set of methods to implement custom functionality for the InvenTree web interface.

!!! tip "Enable Interface Integration"
    The {{ globalsetting("ENABLE_PLUGINS_INTERFACE", short=True) }} setting must be enabled in the [plugin settings](../../settings/global.md#plugin-settings), for plugins to provide custom user interface features. While it is disabled, no plugin features are loaded into the user interface.

### Custom UI Features

The InvenTree user interface functionality can be extended in various ways using plugins. Multiple types of user interface *features* can be added to the InvenTree user interface.

The entrypoint for user interface plugins is the `UserInterfaceMixin` class, which provides a number of methods which can be overridden to provide custom functionality. The `get_ui_features` method is used to extract available user interface features from the plugin:

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_features
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

Note here that the `get_ui_features` calls other methods to extract the available features from the plugin, based on the requested feature type. These methods can be overridden to provide custom functionality.

!!! info "Implementation"
    Your custom plugin does not need to override the `get_ui_features` method. Instead, override one of the other methods to provide custom functionality.

### UIFeature Return Type

The `get_ui_features` method should return a list of `UIFeature` objects, which define the available user interface features for the plugin. The `UIFeature` class is defined as follows:

::: plugin.base.ui.mixins.UIFeature
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

Note that the *options* field contains fields which may be specific to a particular feature type - read the documentation below on each feature type for more information.

### Feature API

The user interface loads the features for each feature type from the API endpoint `/api/plugins/ui/features/<feature_type>/`. For each request:

- The `get_ui_features` method of each active plugin is called, with the current `request`.
- The query parameters of the request are passed to the plugin as the `context` dict. All values are provided as strings. The parameters which are provided by the user interface for each feature type are listed below.
- The method must return a `list` of features. Any other return type (e.g. a tuple or generator) is ignored.
- The `plugin_name` (the plugin slug) and `feature_type` fields are added to each feature.
- If the method raises an exception, or a feature is invalid (e.g. it has no `key`), the error is logged to the [error log](../../settings/logs.md) and the plugin (or feature) is skipped.

### Dynamic Feature Loading

Each of the provided feature types can be loaded dynamically by the plugin, based on the information provided in the API request. For example, the plugin can choose to show or hide a particular feature based on the user permissions, or the current state of the system.

For examples of this dynamic feature loading, refer to the [sample plugin](#sample-plugin) implementation which demonstrates how to dynamically load custom panels based on the provided context.

### Javascript Source Files

The rendering function for the custom user interface features expect that the plugin provides a Javascript source file which contains the necessary code to render the custom content. The path to this file should be provided in the `source` field of the `UIFeature` object.

Note that the `source` field can include the name of the function to be called (if this differs from the expected default function name).

For example:

```
"source": "/static/plugins/my_plugin/my_plugin.js:my_custom_function"
```

#### Rendering Functions

Features which render content into the page (e.g. dashboard items, panels, action buttons) call the source function with a single argument - the [plugin context](#plugin-context) - and expect it to return a React element:

```js
export function renderPanel(context) {
    return React.createElement('div', null, `Hello ${context.user.username()}`);
}
```

A legacy form, in which the function accepts two arguments `(element, context)` and renders its content directly into the provided DOM element, is also supported.

Other feature types call their source function with different arguments, as described below.

### Available UI Feature Types

The following user interface feature types are available:

| Feature type | Method | Request context | Default function |
| --- | --- | --- | --- |
| `spotlight_action` | [get_ui_spotlight_actions](#spotlight-actions) | *None* | `executeAction` |
| `dashboard` | [get_ui_dashboard_items](#dashboard-items) | *None* | `renderDashboardItem` |
| `panel` | [get_ui_panels](#panels) | `target_model`, `target_id` | `renderPanel` |
| `template_editor` | [get_ui_template_editors](#template-editors) | `template_type`, `template_model` | `getFeature` |
| `template_preview` | [get_ui_template_previews](#template-previews) | `template_type`, `template_model` | `getFeature` |
| `navigation` | [get_ui_navigation_items](#navigation-items) | *None* | *No source* |
| `primary_action` | [get_ui_primary_actions](#primary-actions) | `location`, `target_model`, `target_id` | `getFeature` |
| `route` | [get_ui_routes](#routes) | *None* | `getFeature` |
| `table_action` | [get_ui_table_actions](#table-actions) | `location`, `model_type`, `table_url`, `table_id` | `getFeature` |
| `file_viewer` | [get_ui_file_viewers](#file-viewers) | *None* | `getFeature` |

#### Spotlight Actions

Inject custom actions into the InvenTree "spotlight" search functionality by implementing the `get_ui_spotlight_actions` method:

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_spotlight_actions
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Each action is displayed using its `title`, `description` and `icon`. When the action is selected, the `executeAction` function in the `source` file is called, with the [plugin context](#plugin-context) as its only argument. The server-provided `context` of the feature is available as `context.context`. The return value is ignored.

```js
export function executeAction(context) {
    context.navigate('/part/');
}
```

#### Dashboard Items

The InvenTree dashboard is a collection of "items" which are displayed on the main dashboard page. Custom dashboard items can be added to the dashboard by implementing the `get_ui_dashboard_items` method:

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_dashboard_items
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

##### Dashboard Item Options

The *options* field in the returned `UIFeature` object can contain the following properties:

::: plugin.base.ui.mixins.CustomDashboardItemOptions
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

##### Source Function

The frontend code expects a path to a javascript file containing a function named `renderDashboardItem` which will be called to [render](#rendering-functions) the custom dashboard item. Note that this function name can be overridden by appending the function name in the `source` field of the `UIFeature` object.

##### Example

Refer to the [sample plugin](#sample-plugin) for an example of how to implement server side rendering for custom dashboard items.

#### Panels

Many of the pages in the InvenTree web interface are built using a series of "panels" which are displayed on the page. Custom panels can be added to these pages, by implementing the `get_ui_panels` method:

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_panels
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The `context` dictionary provided to this method contains the following keys:

| Key | Description |
| --- | --- |
| `target_model` | The model type of the current page (e.g. `part`), or the page key for pages which are not associated with a model instance |
| `target_id` | The primary key of the instance displayed on the current page (if applicable) |

The panel is displayed using the `title` and `icon` fields of the returned `UIFeature` (if no icon is provided, a default icon is used).

##### Panel Options

::: plugin.base.ui.mixins.CustomPanelOptions
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

##### Source Function

The frontend code expects a path to a javascript file containing a function named `renderPanel` which will be called to [render](#rendering-functions) the custom panel. Note that this function name can be overridden by appending the function name in the `source` field of the `UIFeature` object.

In addition to the standard [plugin context](#plugin-context), the following fields are provided to the panel rendering function:

| Field | Description |
| --- | --- |
| `model` | The model type of the current page |
| `id` | The primary key of the instance displayed on the current page (if applicable) |
| `instance` | The model instance data (if available) |
| `reloadInstance` | A function which reloads the model instance |
| `context` | The server-provided `context` of the feature |

##### Example

Refer to the [sample plugin](#sample-plugin) for an example of how to implement server side rendering for custom panels.

##### Details Layout

Built-in pages display the details of an item in a standard grid of tables. A plugin can render item data in the same format, using the `layout.renderDetails` function provided in the plugin context:

```js
export function renderPanel(context) {
    return context.layout.renderDetails({
        tables: [
            {
                item: context.instance,
                fields: [
                    { type: 'string', name: 'name', label: 'Name', copy: true },
                    { type: 'link', name: 'category', label: 'Category', model: 'partcategory' },
                    { type: 'boolean', name: 'active', label: 'Active' },
                ],
            },
        ],
    });
}
```

Each table is defined by a `DetailsTableProps` object, and each field by a `DetailsField` object. Both types are exported by the `@inventreedb/ui` package. Fields are looked up in `item` by `name`, which can be a dot-separated path (e.g. `category_detail.name`). Fields marked as `hidden` are not displayed, and a table with no visible fields is omitted.

`layout` is not provided by older versions of InvenTree, so check that `context.layout` is defined before using it.

The source function must accept a single argument (the plugin context) and return the rendered content, as shown above. It cannot be used with the legacy two-argument form of the source function, which renders into a DOM element.

#### Template Editors

The `get_ui_template_editors` feature type can be used to provide custom template editors.

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_template_editors
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The `context` dictionary provided to this method contains the `template_type` (`labeltemplate` or `reporttemplate`) and the `template_model` (the model type which the template applies to, e.g. `part`).

When the editor is displayed, the `getFeature` function is called with a single object argument:

```js
export function getFeature({ featureContext, inventreeContext, serverContext }) {
    const { ref, registerHandlers, template } = featureContext;

    // Render the editor into the provided DOM element
    const textarea = document.createElement('textarea');
    ref.appendChild(textarea);

    // Register the functions which InvenTree uses to read and write the template code
    registerHandlers({
        setCode: (code) => { textarea.value = code; },
        getCode: () => textarea.value,
    });

    // Optionally, return a function which is called when the editor is unmounted
    return () => ref.removeChild(textarea);
}
```

| Field | Description |
| --- | --- |
| `featureContext.ref` | The DOM element into which the editor should be rendered |
| `featureContext.registerHandlers` | Call this with `setCode(code)` and `getCode()` functions, which InvenTree uses to load the template code into the editor, and to read it back when the template is saved or previewed |
| `featureContext.template` | The template instance being edited |
| `inventreeContext` | The [plugin context](#plugin-context) |
| `serverContext` | The server-provided `context` of the feature |

#### Template Previews

The `get_ui_template_previews` feature type can be used to provide custom template previews:

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_template_previews
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

The `context` dictionary provided to this method is the same as for [template editors](#template-editors).

The `getFeature` function is called with the same arguments as for template editors, except that `featureContext.registerHandlers` must be called with an `updatePreview(code, previewItem, saveTemplate, templateEditorProps)` function. InvenTree calls this function when the user requests a preview of the template:

| Argument | Description |
| --- | --- |
| `code` | The current template code, read from the editor |
| `previewItem` | The primary key of the item selected for the preview |
| `saveTemplate` | If `true`, the preview is responsible for saving `code` to the template on the server before rendering it |
| `templateEditorProps` | The properties of the template editor (including the template URL) |

The function should return a promise. If the promise is rejected, the error message is displayed to the user. If `saveTemplate` is `true`, InvenTree only treats the template as saved if a promise is returned (and resolves).

#### Navigation Items

The `get_ui_navigation_items` method can be used to add custom tabs to the main navigation bar, at the top of the page:

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_navigation_items
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Each navigation item is displayed as a tab with the provided `title`, which links to the path specified in `options['url']`. The path is relative to the base URL of the web interface, and should not start with a `/`. For example, `plugin/myplugin/page` links to `/web/plugin/myplugin/page`. A navigation item is typically used to link to a [custom route](#routes) provided by the same plugin.

Navigation items do not use a `source` function, and the `icon` field is not displayed.

```python
def get_ui_navigation_items(self, request, context, **kwargs):
    return [
        {
            'key': 'my-nav-item',
            'title': 'My Plugin',
            'options': {'url': 'plugin/myplugin/page'},
        }
    ]
```

#### Primary Actions

The `get_ui_primary_actions` method can be used to provide custom primary action, which are rendered in the header of the page, next to the title/name and any status indicators. These primary actions are typically used to provide quick access to common actions related to the current page.

The `context` dictionary provided to this method contains the following keys:

| Key | Description |
| --- | --- |
| `location` | The URL path of the current page |
| `target_model` | The model type of the current page (e.g. `part`), or the page key for index pages (e.g. `purchasing`). Not provided for all pages. |
| `target_id` | The primary key of the instance displayed on the current page. Not provided for all pages. |

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_primary_actions
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Each action is displayed as a button, using the `title` and `icon` fields. The following *options* are supported:

| Option | Description |
| --- | --- |
| `url` | If provided, clicking the button navigates to this path within the web interface |
| `color` | The color of the button |

If no `url` is provided, clicking the button calls the `getFeature` function in the `source` file, with a single object argument `{ featureContext, inventreeContext, serverContext }`. Here `inventreeContext` is the [plugin context](#plugin-context), and both `featureContext` and `serverContext` contain the server-provided `context` of the feature.

#### Routes

The `get_ui_routes` method can be used to provide custom routes (and therefore pages) within the InvenTree web interface.

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_routes
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      summary: False
      members: []
      extra:
        show_source: True

A route is defined by returning a list of route definitions:

```python
def get_ui_routes(self, request, context, **kwargs):
    return [
        {
            'key': 'my-plugin-page',
            'title': 'My Plugin Page',
            'source': self.plugin_static_file('my_page.js:getFeature'),
            'options': {
                'path': 'page/:pk',
            },
        },
    ]
```

Routes are exposed below `/web/plugin/<plugin-slug>/`. For example, if the plugin slug is `my-plugin`, the route above would be available at: `/web/plugin/my-plugin/page/<pk>`

The path is relative to the plugin's own URL namespace and uses React Router path syntax, so parameters can be specified using :parameter notation.

The `getFeature` function is called to [render](#rendering-functions) the page, with the [plugin context](#plugin-context) as its only argument.

!!! info "Route Context"
    For routes, `context.context` contains *only* the route parameters (see below). Any `context` data returned by the server for a route feature is not passed to the rendering function.

##### Route Parameters

The values of any route parameters are passed to the plugin function as `context.context.pathParams`:

```js
export function getFeature(context) {
    // For the route 'page/:pk', visiting /web/plugin/my-plugin/page/42 provides { pk: '42' }
    const pk = context.context?.pathParams?.pk;

    return React.createElement('div', null, `Item: ${pk}`);
}
```

Route parameters are provided as strings, and are taken directly from the URL. Validate them before use (e.g. check that a primary key is numeric), and rely on the server API to enforce permissions for any data which is loaded using them.

##### Nested Routes

A path ending in `/*` matches any URL below it, with the remainder of the URL provided as `pathParams['*']`. For example, the path `page/:pk/*` matches both `/web/plugin/my-plugin/page/42` and `/web/plugin/my-plugin/page/42/details`.

Use a nested route if the page renders its own sub-routes, such as a set of navigable panels. Be careful when combining a nested route with other routes in the same plugin: a nested route `page/*` also matches `page/42`, although React Router prefers the more specific route `page/:pk` if both are defined.

#### Table Actions

The `get_ui_table_actions` method can add additional actions to selectable table headers. The UI requests actions using the current `location` (pathname), `model_type`, `table_url`, and optional `table_id`. Use these fields to restrict which tables show your action. For tables without a model type, or to distinguish two tables with the same model and URL, the table should set a stable `pluginTableId` in its `InvenTreeTable` props (it is required when there is no model type). Do not use the table's changing refresh key as an identifier.

{{ image("plugin/table_actions.png", "Highlighted sample action with two stock items selected") }}

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_table_actions
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Each action provides a `key`, `title`, optional `icon` and `options` (`color` and `requires_selection`, which defaults to `true`), and a `source` pointing to a JavaScript function. Unlike primary actions, table actions require a source function (default name: `getFeature`). The source is called **when clicked**, with the current selection:

```js
export async function getFeature({ featureContext, inventreeContext, serverContext }) {
  const { selectedIds, modelType, tableId, tableUrl, refreshTable, clearSelectedRecords } = featureContext;
  // selectedIds use the table's idAccessor, not row positions; values may be numbers or strings.
  // Call your plugin API using inventreeContext.api, then optionally refreshTable().
}
```

`selectedIds` are not sent to the feature-discovery API. Client-side visibility and disabled state are not security checks: any API called by the action must validate the current user's permissions and each requested item. See the [sample UI plugin](#sample-plugin) for a working example.

#### File Viewers

The `get_ui_file_viewers` method registers viewers for file types. When the user opens an attachment, the viewer with the highest `priority` whose `extensions` or `mime_types` match the file is shown.

::: plugin.base.ui.mixins.UserInterfaceMixin.get_ui_file_viewers
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []


| Option | Description |
| --- | --- |
| `extensions` | File extensions, case-insensitive, with or without a leading `.` |
| `mime_types` | MIME types; `type/*` wildcards are allowed |
| `priority` | Default `100`. Built-in viewers use `0`-`50`, so plugin viewers take precedence |
| `max_size` | Optional, in bytes. Larger files are not offered to this viewer |

At least one of `extensions` or `mime_types` is required. Use the `getBlob` helper for data access.

### Plugin Context

When rendering certain content in the user interface, the rendering functions are passed a `context` object which contains information about the current page being rendered. The `InvenTreePluginContext` type is defined in the `Plugins.tsx` file (and is also exported by the [@inventreedb/ui](../frontend.md#npm-package) package):

{{ includefile("src/frontend/lib/types/Plugins.tsx", title="Plugin Context", fmt="javascript") }}

This context data can be used to provide additional information to the rendering functions, and can be used to dynamically render content based on the current state of the system.

#### Additional Context

Additional context can be passed to the rendering functions by adding key-value pairs to the `context` field in the `UIFeature` return type (provided by the backend via the API). For most feature types, this data is available in the rendering function as `context.context` (or as `serverContext`, for functions which receive a single object argument). This field is optional, and can be used at the discretion of the plugin developer.

!!! warning "Not Secret"
    The `context` data is sent to the browser. Do not include any data which the current user is not permitted to see.

Note that server-provided context is *not* passed to [routes](#routes).

### File Distribution

When distributing a custom UI plugin, the plugin should include the necessary frontend code to render the custom content. This frontend code should be included in the plugin package, and should be made available to the InvenTree frontend when the plugin is installed.

The simplest (and recommended) way to achieve this is to distribute the compiled javascript files with the plugin package, in a top-level `static` directory. This directory will be automatically collected by InvenTree when the plugin is installed, and the files will be copied to the appropriate location.

Read more about [static plugin files](../develop.md#static-files) for more information.

### Consistent Theming

When developing a custom UI plugin for InvenTree, the plugin should aim to match the existing InvenTree theme as closely as possible. This will help to ensure that the custom content fits seamlessly into the existing user interface.

To achieve this, we strongly recommend that you use the same framework as the InvenTree frontend - which is built using [React](https://react.dev) on top of the [Mantine](https://mantine.dev) UI component library.

#### Mantine

The Mantine UI component library is used throughout the InvenTree frontend, and provides a consistent look and feel to the user interface. By using Mantine components in your custom UI plugin, you can ensure that your custom content fits seamlessly into the existing InvenTree theme.

#### InvenTree Component Library

The [@inventreedb/ui](../frontend.md#npm-package) NPM package provides type definitions, functions and components which can be used to build custom UI plugins.

#### Examples

Refer to the plugins linked in the [sample plugin](#more-examples) section for examples of building custom UI plugins using the Mantine component library for seamless integration.

### Building a User Interface Plugin

The technology stack which allows custom plugins to hook into the InvenTree user interface utilizes the following components:

- [React](https://react.dev)
- [Mantine](https://mantine.dev)
- [TypeScript](https://www.typescriptlang.org/)
- [Vite](https://vitejs.dev/)

While you don't need to be an expert in all of these technologies, it is recommended that you have a basic understanding of how they work together to build the InvenTree user interface. To get started, you should familiarize yourself with the frontend code (at `./src/frontend/`) as well as the vite configuration for the [InvenTree plugin creator](https://github.com/inventree/plugin-creator).

#### Bundled with InvenTree

If a plugin is bundled with a separate copy of React libraries, issues may arise either due to version mismatches or because the React context is not shared between the InvenTree core and the plugin. This can lead to issues with rendering components, as the React context may not be shared between the two libraries.

To avoid issues, the InvenTree UI provides globally accessible modules, which can be used as external modules by the plugin. This allows the plugin to use the same React context as the InvenTree core, and ensures that the plugin is compatible with the InvenTree user interface.

The following modules are provided as global objects (on `window`) at runtime:

| Module | Global |
| --- | --- |
| `react` | `React` |
| `react-dom` | `ReactDOM` |
| `react-dom/client` | `ReactDOMClient` |
| `@mantine/core` | `MantineCore` |
| `@mantine/notifications` | `MantineNotifications` |
| `@lingui/core` | `LinguiCore` |
| `@lingui/react` | `LinguiReact` |

Other libraries (including `@mantine/hooks`) are not provided, and must be bundled with the plugin if required.

To use these modules in your plugin, they must be correctly *externalized* in the Vite configuration. Getting this right is crucial to ensure that the plugin is compatible with the InvenTree user interface. The [InvenTree plugin creator](https://github.com/inventree/plugin-creator) provides a good starting point for this configuration, and can be used to generate a new plugin with the correct configuration.

!!! info "Bundled Version"
    Keep in mind that the version of React and Mantine used in the InvenTree core may differ from the version used in your plugin. It is recommended to use the same version as the InvenTree core to avoid compatibility issues. The versions in use are provided to the plugin in `context.version`.

#### Plugin Creator

The [InvenTree plugin creator](https://github.com/inventree/plugin-creator) provides an out-of-the-box setup for creating InvenTree plugins which integrate into the user interface. This includes a pre-configured Vite setup, which allows you to quickly get started with building your own custom UI plugins.

Using the plugin creator tool is the recommended way to get started with building custom UI plugins for InvenTree, as it provides a solid foundation to build upon. It is also the only method which is officially supported by the InvenTree development team!

#### DIY

Of course, you can also build your own custom UI plugins from scratch. This is a more advanced option, and requires a good understanding of the InvenTree codebase, as well as the technologies used to build the user interface. You are free to use other web technologies, however if you choose to do this, don't expect any support from the InvenTree development team. We will only provide support for plugins which are built using the recommended stack, and which follow the guidelines outlined in this documentation.

### Sample Plugin

A (very simple) sample plugin which implements custom user interface functionality is provided in the InvenTree source code, which provides a full working example of how to implement custom user interface functionality.

::: plugin.samples.integration.user_interface_sample.SampleUserInterfacePlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []

#### More Examples

Some more complex examples of user interface plugins can be found on the InvenTree GitHub repository:

- [inventree-test-statistics](https://github.com/inventree/inventree-test-statistics)
- [inventree-order-history](https://github.com/inventree/inventree-order-history)
