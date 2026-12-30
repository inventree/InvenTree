"""Plugin mixin classes for icon pack plugin."""

import structlog

from common.icons import IconPack, reload_icon_packs
from plugin import MixinNotImplementedError, PluginMixinEnum

logger = structlog.get_logger('inventree')


class IconPackMixin:
    """Mixin that add custom icon packs."""

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'icon_pack'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.ICON_PACK, True, __class__)

    @classmethod
    def _activate_mixin(cls, registry, plugins, *args, **kwargs):
        """Activate icon pack plugins."""
        logger.debug('Reloading icon packs')
        reload_icon_packs()

    def icon_packs(self) -> list[IconPack]:
        """Return a list of custom icon packs provided by this plugin.

        Must be overridden by the plugin. This method is called when the list of
        available icon packs is (re)built - i.e. when the plugin registry is loaded,
        not for each request. The result is cached by the server.

        If this method raises an exception, the error is logged and the icon packs
        of this plugin are not loaded. Icon packs of other plugins are unaffected.

        Returns:
            list[IconPack]: The icon packs provided by this plugin.
                Each pack must use a unique prefix.
        """
        raise MixinNotImplementedError(
            f"{__class__} is missing the 'icon_packs' method"
        )
