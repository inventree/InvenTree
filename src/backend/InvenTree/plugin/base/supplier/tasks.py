"""Background tasks for the SupplierDataMixin."""

from decimal import Decimal

from InvenTree.exceptions import log_error


class SupplierPartUpdateError(Exception):
    """A supplier part could not be updated from its supplier.

    The message is stored with the failed task, so it must never include
    details from the plugin or the supplier (which may contain credentials).
    """


def update_supplier_part(plugin_slug: str, supplier_part_id: int) -> None:
    """Fetch data for one supplier part from its supplier, and write it.

    Runs in the background worker, so a slow supplier API cannot time out the
    web request. The caller has already checked the user's permissions.

    Arguments:
        plugin_slug: Slug of the SupplierDataMixin plugin to use
        supplier_part_id: Primary key of the SupplierPart to update

    Raises:
        SupplierPartUpdateError: If the part could not be updated, so that the
            task is recorded as failed
    """
    from company.models import SupplierPart
    from plugin import PluginMixinEnum, registry

    plugin = registry.get_plugin(plugin_slug, with_mixin=PluginMixinEnum.SUPPLIER_DATA)

    if plugin is None:
        raise SupplierPartUpdateError(f"Plugin '{plugin_slug}' is not available")

    try:
        supplier_part = SupplierPart.objects.get(pk=supplier_part_id)
    except SupplierPart.DoesNotExist:
        raise SupplierPartUpdateError(
            f"Supplier part '{supplier_part_id}' does not exist"
        )

    try:
        # The plugin may have changed since the request was made
        if not plugin.supports_supplier_part(supplier_part):
            raise SupplierPartUpdateError(
                f"Plugin '{plugin_slug}' does not support supplier part '{supplier_part_id}'"
            )

        data = plugin.fetch_supplier_data(supplier_part)
    except SupplierPartUpdateError:
        raise
    except Exception:
        # Log the details, but keep them out of the task result
        log_error('update_supplier_part', plugin=plugin_slug)
        raise SupplierPartUpdateError(
            f"Plugin '{plugin_slug}' failed to fetch supplier part '{supplier_part_id}'"
        )

    if data is None:
        raise SupplierPartUpdateError(
            f"Supplier part '{supplier_part_id}' was not found by the supplier"
        )

    if not isinstance(data, dict):
        raise SupplierPartUpdateError(
            f"Plugin '{plugin_slug}' returned invalid data for supplier part '{supplier_part_id}'"
        )

    # For now, only the stock quantity is written
    if (available := data.get('available')) is not None:
        try:
            quantity = Decimal(str(available))
        except ArithmeticError:
            quantity = None

        if (
            isinstance(available, bool)
            or quantity is None
            or not quantity.is_finite()
            or quantity < 0
        ):
            raise SupplierPartUpdateError(
                f"Invalid stock quantity for supplier part '{supplier_part_id}'"
            )

        supplier_part.update_available_quantity(quantity)
