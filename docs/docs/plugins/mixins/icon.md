---
title: Icon Pack Mixin
---

## IconPackMixin

The `IconPackMixin` class provides basic functionality for letting plugins expose custom icon packs that are available in the InvenTree UI. This is especially useful to provide a custom crafted icon pack with icons for different location types, e.g. different sizes and styles of drawers, bags, ESD bags, ... which are not available in the standard [Tabler icons](https://tabler.io/icons) library.

Icons are provided as an *icon font*: each icon is a character in a font file, and is identified by its unicode code point.

### Icon Packs

A plugin must implement the `icon_packs` method, which returns a list of `IconPack` objects:

::: plugin.base.icons.mixins.IconPackMixin.icon_packs
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

Each `IconPack` has the following attributes:

| Attribute | Description |
| --- | --- |
| `name` | The display name of the icon pack |
| `prefix` | A short, unique prefix for the icon pack (e.g. `my`) |
| `fonts` | A dict which maps a CSS font format (`woff2`, `woff`, `truetype`) to the URL of the font file |
| `icons` | A dict which maps an icon name to an `Icon` definition (see below) |

Each `Icon` is a dict with the following keys:

| Key | Description |
| --- | --- |
| `name` | The display name of the icon |
| `category` | The category of the icon (may be an empty string) |
| `tags` | A list of tags, used when searching for an icon |
| `variants` | A dict which maps a variant name (e.g. `filled`, `outline`) to the unicode code point of the icon in the font file, as a hex string (e.g. `'f0a5'`) |

!!! warning "Unique Prefix"
    The `prefix` of each icon pack must be unique. If two icon packs use the same prefix, one silently replaces the other. This includes the builtin Tabler icon pack, which uses the `ti` prefix.

### Icon Names

An icon is referenced using the format `<prefix>:<name>:<variant>`, for example `ti:bookmark:outline`, or `my:my-icon:filled` for the sample plugin below. This is the value which is stored when an icon is selected (e.g. for a [stock location](../../stock/index.md#icons) or a part category), and which is used with the [icon](../../report/helpers.md#icons) template tag in reports.

The list of all available icon packs (including the builtin Tabler icon pack) is provided by the `/api/icons/` API endpoint.

!!! info "Caching"
    The list of available icon packs is built when the plugins are loaded, and is cached by the server. The `icon_packs` method is not called for each request, so any changes to the icon packs only take effect when the plugins are reloaded (e.g. when a plugin is activated, or the server is restarted).

### Font Files

The font files must be served as static files by the InvenTree server. A plugin ships its font files in the `static` directory of the plugin package - these files are [collected automatically](../develop.md#static-files) when the plugin is installed. Use the `plugin_static_file` method to construct the URL to each font file:

```python
def icon_packs(self):
    return [
        IconPack(
            name='My Custom Icons',
            prefix='my',
            fonts={
                'woff2': self.plugin_static_file('fonts', 'my-icons.woff2'),
                'woff': self.plugin_static_file('fonts', 'my-icons.woff'),
                'truetype': self.plugin_static_file('fonts', 'my-icons.ttf'),
            },
            icons={...},
        )
    ]
```

!!! tip "Font Formats"
    The `woff2` format is preferred by web browsers, but is not supported when rendering icons in [reports](../../report/helpers.md#icons). Provide a `truetype` (or `woff`) font file as well, so that the icons can be used in reports.

### Sample Plugin

The following example demonstrates how to use the `IconPackMixin` class to add a custom icon pack. To keep the sample self-contained, it reuses the font files of the builtin Tabler icon pack, rather than shipping its own font files:

::: plugin.samples.icons.icon_sample.SampleIconPlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
