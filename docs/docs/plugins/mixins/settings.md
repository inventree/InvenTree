---
title: Settings Mixin
---

## SettingsMixin

The *SettingsMixin* allows the plugin to save and load persistent settings to the database.

- Plugin settings are stored against the individual plugin, and thus do not have to be unique
- Plugin settings are stored using a "key:value" pair
- Values are stored in the database as strings

### Plugin Settings

Use the class attribute `SETTINGS` for a dict of settings that should be added as global database settings.

Each key in the dict is the name of a setting, and each value is a dict of [options](#setting-options) which define that setting. Refer to the [example plugin](#example-plugin) below.

!!! warning "Upper Case Keys"
    Setting keys **must** be upper case. Setting keys are converted to upper case when they are looked up, so the definition of a setting with a lower case key is never found - the setting silently loses its name, default value, validators and other options.

### Setting Options

The following options are available for each setting:

| Option | Description | Default |
| --- | --- | --- |
| `name` | Display name of the setting (required) | |
| `description` | Description of the setting (required) | |
| `default` | Default value, or a function which returns the default value | *Empty* |
| `validator` | Validator (or list of validators) for the value. Use `bool`, `int` or `float` to specify the type of the setting. See [Value Types](#value-types) | *None* |
| `choices` | List of `(value, label)` options, or a function which returns a list of options. See [Choices](#choices) | *None* |
| `units` | Units to display alongside the value | *None* |
| `model` | Select an instance of the specified database model, written as `app.model` - e.g. `part.part`. See [Model Settings](#model-settings) | *None* |
| `model_filters` | Dict of API filters to apply when selecting a `model` instance | *None* |
| `required` | The setting must have a value for [`check_settings`](#check_settings) to pass | `False` |
| `protected` | Mask the value of the setting in the API and user interface | `False` |
| `confirm` | Require confirmation before the setting is changed | `False` |
| `confirm_text` | Custom text to display in the confirmation dialog | *None* |
| `flags` | List of `SettingFlag` values (from `common.setting.type`), which are used to highlight the purpose of the setting in the user interface - e.g. `SettingFlag.SECURITY` or `SettingFlag.TOGGLE` | *None* |
| `before_save` | Function to call before the setting is saved. It is called with the setting object (a `PluginSetting` instance) as its only argument | *None* |
| `after_save` | Function to call after the setting is saved. It is called with the setting object (a `PluginSetting` instance) as its only argument | *None* |

!!! tip "Protected Settings"
    Mark sensitive settings (such as API keys) as 'protected' to mask their value in the API. If a plugin is inactive or not installed, *all* of its stored settings are masked.

#### Value Types

Setting values are stored in the database as strings. When a setting is read using `get_setting`:

- Settings with a `bool` validator are returned as a `bool`
- Settings with an `int` validator are returned as an `int`
- All other settings are returned as a `str` - **including** settings with a `float` validator. Convert these values in the plugin code, e.g. `float(self.get_setting('MY_FLOAT'))`

The `float` validator still checks that a valid number is entered. The [`get_settings_dict`](#get_settings_dict) method converts `float` values (as well as `bool` and `int` values).

#### Choices

If `choices` is a function, it is called each time the list of choices is required. InvenTree first tries to call it with keyword arguments which identify the setting - for a plugin setting, `plugin` (the `PluginConfig` instance); for a user setting, `plugin` and `user`. If the function does not accept these arguments, it is called with no arguments.

The choices are displayed as a drop-down list in the user interface. A value which is not one of the choices is rejected with a *Chosen value is not a valid option* error.

#### Model Settings

A setting with the `model` option allows the user to select an instance of a database model. The `model` value must be written as `app.model` (e.g. `part.part`, `company.company`, `auth.user` or `auth.group`).

The stored value is the primary key of the selected instance - `get_setting` returns this as a string, and the plugin must look up the instance itself:

```python
from part.models import Part

pk = self.get_setting('ASSEMBLY')
part = Part.objects.filter(pk=pk).first() if pk else None
```

### Override Settings

A system administrator can override (and lock) plugin settings from the server configuration, using the `INVENTREE_PLUGIN_SETTINGS` option. Refer to the [configuration documentation](../../start/config.md#override-plugin-settings) for more information.

### Setting Methods

This mixin provides the following methods to access the settings of the plugin. Note that these methods cannot be used in the `__init__` function of your plugin.

```python
api_url = self.get_setting('API_URL', cache=False)
self.set_setting('API_URL', 'some value')
is_valid, missing_settings = self.check_settings()
```

#### get_setting

Use the `get_setting` method to retrieve a setting value based on the provided key.

The `cache` argument controls whether the value may be read from the global cache. By default (`cache=False`) the value is read from the database - however, a value which has already been read during the current request is always returned from the request cache.

::: plugin.base.integration.SettingsMixin.SettingsMixin.get_setting
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### set_setting

Use the `set_setting` method to set a value for a specific setting key. The value is validated before it is saved - if validation fails, a `ValidationError` is raised.

!!! info "User Argument"
    The `user` argument is currently ignored - it is not recorded against the change.

::: plugin.base.integration.SettingsMixin.SettingsMixin.set_setting
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### check_settings

Use the `check_settings` method to check that all settings marked with `'required': True` have a value. A setting is missing if both its value and its default value are empty (`''`). Only the settings in `SETTINGS` are checked - user settings are ignored.

::: plugin.base.integration.SettingsMixin.SettingsMixin.check_settings
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### get_settings_dict

Use the `get_settings_dict` method to retrieve the values of all plugin settings (defined in `SETTINGS`) in a single database query.

::: plugin.base.integration.SettingsMixin.SettingsMixin.get_settings_dict
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### User Settings

Plugins may also define user-specific settings, which allow users to customize the behavior of the plugin on a per-user basis.

To add user-specific settings, use the `USER_SETTINGS` class attribute in a similar way to the `SETTINGS` attribute. The same [setting options](#setting-options) are available.

#### get_user_setting

Use the `get_user_setting` method to retrieve a user-specific setting value based on the provided key and user.

::: plugin.base.integration.SettingsMixin.SettingsMixin.get_user_setting
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

#### set_user_setting

Use the `set_user_setting` method to set a value for a specific user setting key.

::: plugin.base.integration.SettingsMixin.SettingsMixin.set_user_setting
    options:
      show_bases: False
      show_root_heading: False
      show_root_toc_entry: False
      extra:
        show_source: True
      summary: False
      members: []

### Example Plugin

Below is a simple example of how a plugin can implement settings:

``` python
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils.translation import gettext_lazy as _

from common.setting.type import SettingFlag
from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin


class PluginWithSettings(SettingsMixin, InvenTreePlugin):

    NAME = "PluginWithSettings"

    SETTINGS = {
        'API_ENABLE': {
            'name': 'API Functionality',
            'description': 'Enable remote API queries',
            'validator': bool,
            'default': True,
        },
        'API_KEY': {
            'name': 'API Key',
            'description': 'Security key for accessing remote API',
            'default': '',
            'required': True,
            'protected': True,
            'flags': [SettingFlag.SECURITY],
        },
        'API_URL': {
            'name': _('API URL'),
            'description': _('Base URL for remote server'),
            'default': 'http://remote.url/api',
        },
        'CONNECTION': {
            'name': _('Printer Interface'),
            'description': _('Select local or network printer'),
            'choices': [('local','Local printer e.g. USB'),('network','Network printer with IP address')],
            'default': 'local',
        },
        'NUMBER': {
            'name': _('A Name'),
            'description': _('Describe me here'),
            'default': 6,
            'validator': [
                int,
                MinValueValidator(2),
                MaxValueValidator(25)
            ]
        },
        'ASSEMBLY': {
            'name': _('Assembled Part'),
            'description': _('Settings can point to internal database models'),
            'model': 'part.part',
            'model_filters': {
                'active': True,
                'assembly': True
            }
        },
        'GROUP': {
            'name': _('User Group'),
            'description': _('Select a group of users'),
            'model': 'auth.group'
        },
    }
```
