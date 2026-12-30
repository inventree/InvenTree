"""Plugin mixin for fetching live data (stock, pricing, lead time) for supplier parts."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from django.db import transaction

import structlog

from InvenTree.exceptions import log_error
from plugin import PluginMixinEnum

if TYPE_CHECKING:  # pragma: no cover
    from company.models import SupplierPart

logger = structlog.get_logger('inventree')


@dataclass
class PriceBreak:
    """A single quantity price break, as returned by a supplier.

    Attributes:
        quantity (int): Minimum order quantity for this price
        price (Decimal): Unit price at this quantity
        currency (str): Currency code, e.g. 'USD'
    """

    quantity: int
    price: Decimal
    currency: str


@dataclass
class SupplierPartData:
    """Data fetched from a supplier for one supplier part.

    Returned by fetch_supplier_data(), and written by update_supplier_data().

    Attributes:
        sku (str): The SKU the supplier returned data for
        available (Optional[Decimal]): Quantity the supplier has in stock; None leaves it unchanged
        lead_time_days (Optional[int]): Supplier lead time, in days; None leaves it unchanged
        price_breaks (list[PriceBreak]): The supplier's price breaks; an empty list leaves them unchanged
    """

    sku: str
    available: Optional[Decimal] = None
    lead_time_days: Optional[int] = None
    price_breaks: list[PriceBreak] = field(default_factory=list)


class SupplierDataError(ValueError):
    """Data fetched from a supplier is invalid, so nothing was written."""


class SupplierDataMixin:
    """Mixin which fetches live data for existing supplier parts.

    A plugin implements:
    - supports_supplier_part(): whether it can provide data for a supplier part
    - fetch_supplier_data(): look up that supplier part at the supplier

    The data is then written by update_supplier_data(). A plugin can override
    it, but is expected to return compatible SupplierPartData instead.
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
    ) -> Optional[SupplierPartData]:
        """Look up ONE supplier part at the supplier.

        Only called for supplier parts which supports_supplier_part() accepts.

        Arguments:
            supplier_part: The SupplierPart to look up

        Returns:
            The supplier's data for the part, or None if the supplier does not know it
        """
        raise NotImplementedError('This method needs to be overridden.')

    def update_supplier_data(
        self, supplier_part: 'SupplierPart', data: SupplierPartData, **kwargs
    ) -> None:
        """Write data fetched from the supplier to a supplier part.

        A plugin can override this, but is expected to return compatible data
        from fetch_supplier_data() instead.

        The supplier part is locked and re-read before writing, so that changes made
        while the data was being fetched are kept. Every value is checked before
        anything is written, and all changes are made in one transaction: either all
        of the data is written, or none.

        - 'available' updates the stock quantity, and 'availability_updated'
        - 'lead_time_days' updates the lead time
        - 'price_breaks' replaces the supplier part's price breaks: breaks at
          new quantities are added, changed ones updated, and missing ones deleted

        Arguments:
            supplier_part: The SupplierPart to update
            data: The data returned by fetch_supplier_data()

        Raises:
            SupplierDataError: If the data is invalid (nothing is written)
        """
        with transaction.atomic():
            # Fetching from the supplier can take a while: lock the row and re-read it,
            # so that changes made to the supplier part in the meantime are not overwritten
            locked = (
                type(supplier_part).objects.select_for_update().get(pk=supplier_part.pk)
            )

            try:
                self.validate_supplier_data(locked, data)
            except SupplierDataError as exc:
                logger.warning(
                    "Supplier data from '%s' for supplier part %s rejected: %s",
                    self.slug,
                    supplier_part.pk,
                    exc,
                )
                raise

            if data.available is not None:
                locked.update_available_quantity(Decimal(str(data.available)))

            if (
                data.lead_time_days is not None
                and data.lead_time_days != locked.lead_time_days
            ):
                locked.lead_time_days = data.lead_time_days
                locked.save()

            changes = None

            if data.price_breaks:
                changes = _sync_price_breaks(locked, data.price_breaks)

        # Keep the caller's instance in step with the database
        supplier_part.refresh_from_db()

        logger.info(
            "Supplier part %s updated by '%s': available=%s, lead time=%s, price breaks=%s",
            supplier_part.pk,
            self.slug,
            'unchanged' if data.available is None else data.available,
            'unchanged' if data.lead_time_days is None else data.lead_time_days,
            'unchanged' if changes is None else changes,
        )

    def validate_supplier_data(
        self, supplier_part: 'SupplierPart', data: SupplierPartData
    ) -> None:
        """Check data fetched from the supplier before it is written.

        Raises:
            SupplierDataError: Describing the first problem found
        """
        from common.currency import currency_codes

        if not isinstance(data, SupplierPartData):
            raise SupplierDataError(
                f'Expected SupplierPartData, got {type(data).__name__}'
            )

        if str(data.sku or '').strip().upper() != str(supplier_part.SKU).upper():
            raise SupplierDataError('Data is for a different SKU')

        if data.available is not None and not _is_non_negative(data.available):
            raise SupplierDataError('Invalid stock quantity')

        if data.lead_time_days is not None and (
            isinstance(data.lead_time_days, bool)
            or not isinstance(data.lead_time_days, int)
            or data.lead_time_days < 0
        ):
            raise SupplierDataError('Invalid lead time')

        if not isinstance(data.price_breaks, list):
            raise SupplierDataError('Price breaks must be a list')

        allowed_currencies = {str(c).upper() for c in currency_codes()}
        quantities = set()

        for pb in data.price_breaks:
            if not isinstance(pb, PriceBreak):
                raise SupplierDataError(f'Expected PriceBreak, got {type(pb).__name__}')

            if (
                isinstance(pb.quantity, bool)
                or not isinstance(pb.quantity, int)
                or pb.quantity < 1
            ):
                raise SupplierDataError('Invalid price break quantity')

            if pb.quantity in quantities:
                raise SupplierDataError(
                    f'Duplicate price break quantity: {pb.quantity}'
                )

            quantities.add(pb.quantity)

            if not _is_non_negative(pb.price):
                raise SupplierDataError(f'Invalid price at quantity {pb.quantity}')

            if str(pb.currency or '').upper() not in allowed_currencies:
                raise SupplierDataError(
                    f'Currency not supported at quantity {pb.quantity}'
                )


def _is_non_negative(value) -> bool:
    """Return True if the value is a finite number, zero or more."""
    if isinstance(value, bool):
        return False

    try:
        number = Decimal(str(value))
    except ArithmeticError:
        return False

    return number.is_finite() and number >= 0


def _sync_price_breaks(
    supplier_part: 'SupplierPart', price_breaks: list[PriceBreak]
) -> dict:
    """Make the supplier part's price breaks match the supplier's.

    Unchanged price breaks are left alone, so their history is not cluttered.
    Call inside a transaction.

    Returns:
        The number of price breaks added, updated and deleted
    """
    from djmoney.money import Money

    from company.models import SupplierPriceBreak

    existing = {
        int(pb.quantity): pb
        for pb in SupplierPriceBreak.objects.filter(part=supplier_part)
    }
    changes = {'added': 0, 'updated': 0, 'deleted': 0}

    for pb in price_breaks:
        price = Money(Decimal(str(pb.price)), str(pb.currency).upper())

        if current := existing.pop(pb.quantity, None):
            if current.price != price:
                current.price = price
                current.save()
                changes['updated'] += 1
        else:
            SupplierPriceBreak.objects.create(
                part=supplier_part, quantity=pb.quantity, price=price
            )
            changes['added'] += 1

    for pb in existing.values():
        pb.delete()
        changes['deleted'] += 1

    return changes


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
