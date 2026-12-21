---
title: Locate Mixin
---

## LocateMixin

The `LocateMixin` class enables plugins to "locate" stock items (or stock locations) via an entirely custom method.

For example, a warehouse could be arranged with each individual 'parts bin' having an audio-visual indicator (e.g. RGB LED and buzzer). "Locating" a particular stock item causes the LED to flash and the buzzer to sound.

Another example might be a parts retrieval system, where "locating" a stock item causes the stock item to be "delivered" to the user via a conveyor.

The possibilities are endless!

### Locate Methods

A plugin can implement the following methods. Both methods receive the *primary key* of the object to locate (not the object itself):

| Method | Description |
| --- | --- |
| `locate_stock_item(item_pk)` | Locate a stock item. Optional - the default implementation locates the stock location of the item (if the item is in stock) |
| `locate_stock_location(location_pk)` | Locate a stock location. This method *must* be implemented by the plugin |

::: plugin.base.locate.mixins.LocateMixin.locate_stock_item
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

::: plugin.base.locate.mixins.LocateMixin.locate_stock_location
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### API Endpoint

A locate request is made via a `POST` request to the `/api/locate/` API endpoint, with the following parameters:

| Parameter | Description |
| --- | --- |
| `plugin` | The slug of the (active) locate plugin to use |
| `item` | The primary key of the stock item to locate |
| `location` | The primary key of the stock location to locate (ignored if `item` is provided) |

The user must have permission to *view* the stock item (or stock location) being located.

!!! info "Background Worker"
    The locate method is called by the background worker - the API returns a response as soon as the task has been queued. As a result, the return value of the locate method is ignored, and any errors raised by the method are not reported back to the user.

### Web Integration

{{ image("plugin/web_locate.png", "Locate stock item from web interface", maxheight="400px") }}

### App Integration

If a locate plugin is installed and activated, the [InvenTree mobile app](../../app/index.md) displays a button for locating a StockItem or StockLocation (see below):

{{ image("plugin/app_locate.png", "Locate stock item from app", maxheight="400px") }}

### Sample Plugin

A simple example is provided in the InvenTree code base. It does not *actually* locate anything - it writes a log message, and sets the `located` metadata key on the located object:

::: plugin.samples.locate.locate_sample.SampleLocatePlugin
    options:
        show_bases: False
        show_root_heading: False
        show_root_toc_entry: False
        show_source: True
        members: []
