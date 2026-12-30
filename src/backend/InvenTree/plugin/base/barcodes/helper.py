"""Helper functions for barcode generation."""

from typing import cast

import structlog

import InvenTree.helpers_model
from generic.models.modelmixins import InvenTreeBarcodeMixin

logger = structlog.get_logger('inventree')


def cache(func):
    """Cache the result of a function, but do not cache falsy results."""
    cache = {}

    def wrapper():
        """Wrapper function for caching."""
        if 'default' not in cache:
            res = func()

            if res:
                cache['default'] = res

            return res

        return cache['default']

    return wrapper


# Builtin (mandatory) barcode plugin, used as a fallback for barcode generation
DEFAULT_BARCODE_GENERATION_PLUGIN = 'inventreebarcode'

# Configured plugin slugs which have already been reported as unavailable
_unavailable_barcode_plugins: set[str] = set()


def get_barcode_generation_plugin():
    """Return the plugin used for barcode generation.

    Uses the plugin selected via the BARCODE_GENERATION_PLUGIN setting.
    If that plugin is not available (e.g. it has been deactivated or uninstalled),
    falls back to the builtin barcode plugin.
    """
    from common.settings import get_global_setting
    from plugin import PluginMixinEnum, registry

    slug = get_global_setting('BARCODE_GENERATION_PLUGIN', create=False)

    if slug and (
        plugin := registry.get_plugin(slug, with_mixin=PluginMixinEnum.BARCODE)
    ):
        return plugin

    if slug != DEFAULT_BARCODE_GENERATION_PLUGIN:
        # Warn only once per process for each slug, as this is called per-item
        if slug not in _unavailable_barcode_plugins:
            _unavailable_barcode_plugins.add(slug)
            logger.warning(
                "Barcode generation plugin '%s' is not available - falling back to '%s'",
                slug,
                DEFAULT_BARCODE_GENERATION_PLUGIN,
            )

    return registry.get_plugin(
        DEFAULT_BARCODE_GENERATION_PLUGIN, with_mixin=PluginMixinEnum.BARCODE
    )


def generate_barcode(model_instance: InvenTreeBarcodeMixin):
    """Generate a barcode for a given model instance."""
    from plugin.mixins import BarcodeMixin

    plugin = cast(BarcodeMixin, get_barcode_generation_plugin())

    return plugin.generate(model_instance)


@cache
def get_supported_barcode_models() -> list[type[InvenTreeBarcodeMixin]]:
    """Returns a list of database models which support barcode functionality."""
    return InvenTree.helpers_model.getModelsWithMixin(InvenTreeBarcodeMixin)


@cache
def get_supported_barcode_models_map():
    """Return a mapping of barcode model types to the model class."""
    return {
        model.barcode_model_type(): model for model in get_supported_barcode_models()
    }


@cache
def get_supported_barcode_model_codes_map():
    """Return a mapping of barcode model type codes to the model class."""
    return {
        model.barcode_model_type_code(): model
        for model in get_supported_barcode_models()
    }
