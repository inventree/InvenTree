"""Plugin mixin class for SettingsMixin."""

from typing import TYPE_CHECKING, Any, Optional

from django.db.utils import OperationalError, ProgrammingError

import structlog

from InvenTree.exceptions import log_error
from InvenTree.helpers import str2bool
from plugin import PluginMixinEnum

logger = structlog.get_logger('inventree')

# import only for typechecking, otherwise this throws a model is unready error
if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from common.models import SettingsKeyType
else:

    class User:
        """Dummy class, so that python throws no error."""

    class SettingsKeyType:
        """Dummy class, so that python throws no error."""


class SettingsMixin:
    """Mixin that enables global settings for the plugin."""

    SETTINGS: dict[str, SettingsKeyType] = {}
    USER_SETTINGS: dict[str, SettingsKeyType] = {}

    class MixinMeta:
        """Meta for mixin."""

        MIXIN_NAME = 'Settings'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.SETTINGS, 'has_settings', __class__)
        self.settings = getattr(self, 'SETTINGS', {})
        self.user_settings = getattr(self, 'USER_SETTINGS', {})

    @classmethod
    def _activate_mixin(cls, registry, plugins, *args, **kwargs):
        """Activate plugin settings.

        Add all defined settings form the plugins to a unified dict in the registry.
        This dict is referenced by the PluginSettings for settings definitions.
        """
        logger.debug('Activating plugin settings')

        registry.mixins_settings = {}
        registry.mixins_user_settings = {}

        for slug, plugin in plugins:
            # A single broken plugin must not prevent activation of the others
            try:
                if plugin.mixin_enabled(PluginMixinEnum.SETTINGS):
                    plugin_setting = plugin.settings or {}
                    plugin_user_setting = plugin.user_settings or {}

                    registry.mixins_settings[slug] = plugin_setting
                    registry.mixins_user_settings[slug] = plugin_user_setting
            except Exception:
                log_error('activate_settings', plugin=slug)

    @classmethod
    def _deactivate_mixin(cls, registry, **kwargs):
        """Deactivate all plugin settings."""
        logger.debug('Deactivating plugin settings')
        # clear settings cache
        registry.mixins_settings = {}

    @property
    def has_settings(self):
        """Does this plugin use custom global settings."""
        return bool(self.settings) or bool(self.user_settings)

    def get_setting(
        self, key: str, cache: bool = False, backup_value: Any = None
    ) -> Any:
        """Return the 'value' of the setting associated with this plugin.

        Arguments:
            key: The 'name' of the setting value to be retrieved
            cache: Whether to use the global cache (default = False).
                Note that a value which has already been read during the current request
                is always returned from the request cache.
            backup_value: A backup value to return if the setting is not found

        Returns:
            The setting value. Values for settings with a `bool` or `int` validator are
            converted to that type; all other values (including `float` settings) are returned as strings.
        """
        from plugin.models import PluginSetting

        return PluginSetting.get_setting(
            key, plugin=self.plugin_config(), cache=cache, backup_value=backup_value
        )

    def set_setting(
        self, key: str, value: Any, user: Optional[User] = None, **kwargs
    ) -> None:
        """Set plugin setting value by key.

        Arguments:
            key: The 'name' of the setting value to be set
            value: The value to be set for the setting
            user: The user who is making the change (optional).
                Note: This argument is currently ignored.

        Raises:
            ValidationError: If the value does not pass the setting's validation checks
        """
        from plugin import registry
        from plugin.models import PluginSetting

        try:
            plugin = registry.get_plugin_config(self.plugin_slug(), self.plugin_name())
        except (OperationalError, ProgrammingError):  # pragma: no cover
            plugin = None

        if not plugin:  # pragma: no cover
            # Cannot find associated plugin model, return
            logger.error("Plugin configuration not found for plugin '%s'", self.slug)
            return

        PluginSetting.set_setting(key, value, plugin=plugin)

    def get_user_setting(
        self, key: str, user: User, cache: bool = False, backup_value: Any = None
    ) -> Any:
        """Return the 'value' of the user setting associated with this plugin.

        Arguments:
            key: The 'name' of the user setting value to be retrieved
            user: The user for which the setting is to be retrieved
            cache: Whether to use the global cache (default = False)
            backup_value: A backup value to return if the setting is not found

        Returns:
            The setting value, converted in the same way as for `get_setting`.
        """
        from plugin.models import PluginUserSetting

        return PluginUserSetting.get_setting(
            key,
            plugin=self.plugin_config(),
            user=user,
            cache=cache,
            backup_value=backup_value,
            settings=self.user_settings,
        )

    def set_user_setting(self, key: str, value: Any, user: User) -> None:
        """Set user setting value by key.

        Arguments:
            key: The 'name' of the user setting value to be set
            value: The value to be set for the user setting
            user: The user for which the setting is to be set
        """
        from plugin import registry
        from plugin.models import PluginUserSetting

        try:
            plugin = registry.get_plugin_config(self.plugin_slug(), self.plugin_name())
        except (OperationalError, ProgrammingError):
            plugin = None

        if not plugin:  # pragma: no cover
            # Cannot find associated plugin model, return
            logger.error("Plugin configuration not found for plugin '%s'", self.slug)
            return

        # Note: The user is *not* passed as the 'change_user' (positional argument),
        # as that would prevent non-staff users from saving their own settings
        PluginUserSetting.set_setting(key, value, user=user, plugin=plugin)

    def check_settings(self) -> tuple[bool, list[str]]:
        """Check if all required settings for this plugin are defined.

        A setting is "missing" if it is marked as `required`, and its value (or default value) is empty.
        Only the settings defined in `SETTINGS` are checked - `USER_SETTINGS` are ignored.

        Warning: This method cannot be used in the __init__ function of the plugin

        Returns:
            is_valid: Are all required settings defined
            missing_settings: List of all settings that are missing (empty if is_valid is 'True')
        """
        from plugin.models import PluginSetting

        return PluginSetting.check_all_settings(
            settings_definition=self.settings, plugin=self.plugin_config()
        )

    def get_settings_dict(self, include_protected: bool = False) -> dict:
        """Return a dictionary of all settings for this plugin.

        - For each setting, return <key>: <value> pair.
        - Values are converted to the native type of the setting (e.g. bool / int / float).
        - If the setting is not defined, return the default value (if defined).
        - Any values which are overridden by the server configuration are respected.

        Arguments:
            include_protected: If True, include the (unmasked) values of protected settings.
                Do not enable this if the result is made available to users, e.g. as context data for a UI feature.

        Returns:
            dict: Dictionary of all settings for this plugin
        """
        from common.settings import plugin_setting_overrides
        from plugin.models import PluginSetting

        config = self.plugin_config()
        overrides = plugin_setting_overrides(config.key) if config else {}

        stored_values = dict(
            PluginSetting.objects.filter(plugin=config).values_list('key', 'value')
        )

        settings_dict = {}

        for key, definition in self.settings.items():
            if definition.get('protected', False) and not include_protected:
                continue

            default = definition.get('default')

            if callable(default):
                default = default()

            value = overrides.get(key, stored_values.get(key.upper(), default))
            validator = definition.get('validator')

            if value is None:
                pass
            elif PluginSetting.validator_is_bool(validator):
                value = str2bool(value)
            elif PluginSetting.validator_is_int(validator):
                value = self._cast_setting(value, int, default)
            elif PluginSetting.validator_is_float(validator):
                value = self._cast_setting(value, float, default)

            settings_dict[key] = value

        return settings_dict

    @staticmethod
    def _cast_setting(value: Any, cast: type, default: Any) -> Any:
        """Cast a setting value to the specified type, or return the default value."""
        try:
            return cast(value)
        except (ValueError, TypeError):
            return default
