"""Plugin mixin for fetching live data (stock, pricing, lead time) for supplier parts."""

from typing import TYPE_CHECKING, Optional

from InvenTree.exceptions import log_error
from plugin import PluginMixinEnum

if TYPE_CHECKING:  # pragma: no cover
    from company.models import SupplierPart


class SupplierDataMixin:
    """Mixin which fetches live data for existing supplier parts.

    A plugin implements:
    - supports_supplier_part(): whether it can provide data for a supplier part
    - fetch_supplier_data(): look up that supplier part at the supplier

    What is done with the returned data is up to the caller.
    """

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'SupplierData'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.SUPPLIER_DATA, True, __class__)

    def supports_supplier_part(self, supplier_part: 'SupplierPart') -> bool:
        """Return True if this plugin can provide data for the given supplier part.

        The default returns False: a plugin overrides this, e.g. to check the
        part's supplier company.
        """
        return False

    def fetch_supplier_data(
        self, supplier_part: 'SupplierPart', **kwargs
    ) -> Optional[dict]:
        """Look up ONE supplier part at the supplier.

        Only called for supplier parts which supports_supplier_part() accepts.

        Arguments:
            supplier_part: The SupplierPart to look up

        Returns:
            A dict of the supplier's data for the part, or None if the supplier
            does not know it. The keys are up to the plugin.
        """
        raise NotImplementedError('This method needs to be overridden.')


def get_supplier_data_plugins(supplier_part: 'SupplierPart') -> list:
    """Return every active SupplierDataMixin plugin which supports the provided supplier part.

    Arguments:
        supplier_part: The SupplierPart to check for supported plugins

    Returns:
        A list of active SupplierDataMixin plugins which support the given supplier part
    """
    from plugin import registry

    plugins = []

    for plugin in registry.with_mixin(PluginMixinEnum.SUPPLIER_DATA):
        # A single misbehaving plugin must not prevent the others from being checked
        try:
            if plugin.supports_supplier_part(supplier_part):
                plugins.append(plugin)
        except Exception:
            log_error('get_supplier_data_plugins', plugin=plugin.slug)

    return plugins
