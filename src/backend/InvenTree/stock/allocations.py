"""Audit logging helpers for stock allocation models.

Records STOCK_ALLOCATED, STOCK_ALLOCATION_EDITED and STOCK_DEALLOCATED events
in the audit log of the allocated StockItem whenever a stock allocation
(BuildItem, SalesOrderAllocation or TransferOrderAllocation) is created,
edited or deleted.
"""

from decimal import Decimal
from typing import Optional

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import QuerySet
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save

from audit.helpers import is_audited, log_event, serialize_deltas, write_batched
from stock.status_codes import StockHistoryCode

# Transient instance attributes used to pass pre-change state to post_* receivers
_PREVIOUS_STATE_ATTR = '_audit_allocation_previous'
_PENDING_DELETE_ATTR = '_audit_allocation_delete'


def _normalize_quantity(value) -> Decimal:
    """Normalize a numeric quantity to Decimal for reliable equality comparison."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _is_stock_cascade_delete(origin) -> bool:
    """Return True if a deletion originated from a StockItem or Part.

    Deleting a StockItem (or its parent Part) cascades deletion to its allocations;
    do not record a STOCK_DEALLOCATED event against a StockItem being deleted.
    """
    from part.models import Part
    from stock.models import StockItem

    if isinstance(origin, (StockItem, Part)):
        return True

    return isinstance(origin, QuerySet) and origin.model in (StockItem, Part)


class StockAllocationAuditMixin:
    """Mixin for stock allocation models that record events on the allocated StockItem.

    Subclasses must define:
        ALLOCATION_STOCK_ITEM_FIELD: ForeignKey field name referencing StockItem
        ALLOCATION_ORDER_KEY: Delta key for the order reference (e.g. 'buildorder')
        get_allocation_order(): Return the order instance for this allocation

    Subclasses may optionally define:
        ALLOCATION_EXTRA_DELTA_FIELDS: Tuple of (field_name, delta_key) pairs for
            additional related object references (e.g. (('install_into', 'build_output'),))
        is_active_allocation(): Return False for completed/shipped allocations whose
            deletion should not be recorded as a deallocation
    """

    ALLOCATION_STOCK_ITEM_FIELD: str
    ALLOCATION_ORDER_KEY: str
    ALLOCATION_EXTRA_DELTA_FIELDS: tuple[tuple[str, str], ...] = ()

    def get_allocation_stock_item(self):
        """Return the StockItem referenced by this allocation (or None)."""
        if self.get_allocation_stock_item_id() is None:
            return None

        try:
            return getattr(self, self.ALLOCATION_STOCK_ITEM_FIELD, None)
        except ObjectDoesNotExist:
            return None

    def get_allocation_stock_item_id(self):
        """Return the PK of the StockItem referenced by this allocation."""
        return getattr(self, f'{self.ALLOCATION_STOCK_ITEM_FIELD}_id', None)

    def get_allocation_order(self):
        """Return the order associated with this allocation."""
        raise NotImplementedError

    def is_active_allocation(self) -> bool:
        """Return True if this allocation is still active (not shipped/completed)."""
        return True

    def get_allocation_extra_deltas(self) -> dict:
        """Return additional related-object delta entries for this allocation."""
        deltas = {}

        for field_name, delta_key in self.ALLOCATION_EXTRA_DELTA_FIELDS:
            if getattr(self, f'{field_name}_id', None) is not None:
                try:
                    if related := getattr(self, field_name, None):
                        deltas[delta_key] = related
                except ObjectDoesNotExist:
                    continue

        return deltas

    def build_allocation_deltas(
        self,
        *,
        quantity=None,
        previous_quantity=None,
        extra_deltas: Optional[dict] = None,
    ) -> dict:
        """Build the audit event deltas dictionary for this allocation."""
        deltas = {}

        try:
            order = self.get_allocation_order()
        except ObjectDoesNotExist:
            order = None

        if order is not None:
            deltas[self.ALLOCATION_ORDER_KEY] = order

        deltas.update(
            self.get_allocation_extra_deltas() if extra_deltas is None else extra_deltas
        )

        current_qty = self.quantity if quantity is None else quantity

        if previous_quantity is not None:
            deltas['previous_quantity'] = float(previous_quantity)
            deltas['new_quantity'] = float(current_qty)
        else:
            deltas['quantity'] = float(current_qty)

        return deltas


class StockAllocationUpdateMixin:
    """Serializer mixin that deletes an allocation when its quantity is edited to zero."""

    def update(self, instance, validated_data):
        """Delete the allocation if edited to a zero quantity."""
        if (quantity := validated_data.get('quantity')) is not None and quantity <= 0:
            # Reload from the database before deleting so the audit log records
            # the previous allocated quantity (run_validation mutates instance in memory)
            type(instance).objects.get(pk=instance.pk).delete()
            instance.pk = None
            return instance

        return super().update(instance, validated_data)


def record_allocation_created(allocation, *, actor=None) -> None:
    """Record a STOCK_ALLOCATED audit event for a single allocation."""
    from stock.models import StockItem

    if not is_audited(StockItem):
        return

    stock_item = allocation.get_allocation_stock_item()

    if stock_item is None:
        return

    log_event(
        stock_item,
        StockHistoryCode.STOCK_ALLOCATED,
        deltas=allocation.build_allocation_deltas(),
        actor=actor,
    )


def record_allocations_created(allocations, *, actor=None) -> None:
    """Record STOCK_ALLOCATED audit events for a collection of bulk-created allocations."""
    from stock.models import StockItem

    if not allocations or not is_audited(StockItem):
        return

    with write_batched():
        for allocation in allocations:
            record_allocation_created(allocation, actor=actor)


def record_allocations_edited(
    allocations_with_previous: list[tuple], *, actor=None
) -> None:
    """Record STOCK_ALLOCATION_EDITED audit events for bulk-updated allocations.

    Arguments:
        allocations_with_previous: Iterable of (allocation, previous_quantity) pairs
        actor: Optional user who performed the edit
    """
    from stock.models import StockItem

    if not allocations_with_previous or not is_audited(StockItem):
        return

    with write_batched():
        for allocation, previous_quantity in allocations_with_previous:
            old_qty = _normalize_quantity(previous_quantity)
            new_qty = _normalize_quantity(allocation.quantity)

            if old_qty == new_qty:
                continue

            stock_item = allocation.get_allocation_stock_item()

            if stock_item is None:
                continue

            log_event(
                stock_item,
                StockHistoryCode.STOCK_ALLOCATION_EDITED,
                deltas=allocation.build_allocation_deltas(
                    quantity=new_qty, previous_quantity=old_qty
                ),
                actor=actor,
            )


def record_allocation_deleted(allocation, *, actor=None) -> None:
    """Record a STOCK_DEALLOCATED audit event for a single allocation."""
    from stock.models import StockItem

    if not is_audited(StockItem):
        return

    stock_item = allocation.get_allocation_stock_item()

    if stock_item is None:
        return

    log_event(
        stock_item,
        StockHistoryCode.STOCK_DEALLOCATED,
        deltas=allocation.build_allocation_deltas(),
        actor=actor,
    )


def _allocation_pre_save(sender, instance, raw=False, **kwargs) -> None:
    """Snapshot the existing database state of an allocation before it is updated."""
    from stock.models import StockItem

    # Discard any stale snapshot left over from a previous failed save
    instance.__dict__.pop(_PREVIOUS_STATE_ATTR, None)

    if raw or instance._state.adding or instance.pk is None:
        return

    if not is_audited(StockItem):
        return

    select_fields = [instance.ALLOCATION_STOCK_ITEM_FIELD] + [
        field_name for field_name, _ in instance.ALLOCATION_EXTRA_DELTA_FIELDS
    ]

    previous = (
        sender._base_manager
        .select_related(*select_fields)
        .filter(pk=instance.pk)
        .first()
    )

    if previous is not None:
        instance.__dict__[_PREVIOUS_STATE_ATTR] = previous


def _allocation_post_save(sender, instance, created, raw=False, **kwargs) -> None:
    """Record a stock allocation or allocation edit event in the audit log."""
    from stock.models import StockItem

    previous = instance.__dict__.pop(_PREVIOUS_STATE_ATTR, None)

    if raw or not is_audited(StockItem):
        return

    if created:
        record_allocation_created(instance)
        return

    if previous is None:
        return

    # If the allocation was reassigned to a different stock item, record a
    # deallocation against the previous item and an allocation against the new one
    if (
        previous.get_allocation_stock_item_id()
        != instance.get_allocation_stock_item_id()
    ):
        if previous.is_active_allocation():
            record_allocation_deleted(previous)
        record_allocation_created(instance)
        return

    old_qty = _normalize_quantity(previous.quantity)
    new_qty = _normalize_quantity(instance.quantity)
    qty_changed = old_qty != new_qty

    extra_deltas = {}
    extra_changed = False

    for field_name, delta_key in instance.ALLOCATION_EXTRA_DELTA_FIELDS:
        old_id = getattr(previous, f'{field_name}_id', None)
        new_id = getattr(instance, f'{field_name}_id', None)

        if old_id != new_id:
            extra_changed = True
            if old_id is not None:
                try:
                    if old_val := getattr(previous, field_name, None):
                        extra_deltas[f'previous_{delta_key}'] = old_val
                except ObjectDoesNotExist:
                    pass

        if new_id is not None:
            try:
                if new_val := getattr(instance, field_name, None):
                    extra_deltas[delta_key] = new_val
            except ObjectDoesNotExist:
                pass

    if not qty_changed and not extra_changed:
        return

    stock_item = instance.get_allocation_stock_item()

    if stock_item is None:
        return

    deltas = instance.build_allocation_deltas(
        quantity=new_qty,
        previous_quantity=old_qty if qty_changed else None,
        extra_deltas=extra_deltas,
    )

    log_event(stock_item, StockHistoryCode.STOCK_ALLOCATION_EDITED, deltas=deltas)


def _allocation_pre_delete(sender, instance, origin=None, **kwargs) -> None:
    """Prepare the deallocation event while all related rows still exist in the DB."""
    from stock.models import StockItem

    instance.__dict__.pop(_PENDING_DELETE_ATTR, None)

    if not is_audited(StockItem) or _is_stock_cascade_delete(origin):
        return

    try:
        if not instance.is_active_allocation():
            return
    except ObjectDoesNotExist:
        return

    stock_item = instance.get_allocation_stock_item()

    if stock_item is None:
        return

    # Serialize deltas now so referenced objects (e.g. an order being cascade-deleted)
    # are snapshotted before their database rows are removed
    instance.__dict__[_PENDING_DELETE_ATTR] = (
        stock_item,
        serialize_deltas(instance.build_allocation_deltas()),
    )


def _allocation_post_delete(sender, instance, **kwargs) -> None:
    """Record the STOCK_DEALLOCATED event after deletion completes."""
    if pending := instance.__dict__.pop(_PENDING_DELETE_ATTR, None):
        stock_item, deltas = pending
        log_event(stock_item, StockHistoryCode.STOCK_DEALLOCATED, deltas=deltas)


def register_allocation_audit_signals() -> None:
    """Connect audit signal receivers for all stock allocation models."""
    from build.models import BuildItem
    from order.models import SalesOrderAllocation, TransferOrderAllocation

    for model in (BuildItem, SalesOrderAllocation, TransferOrderAllocation):
        uid = f'inventree_stock_allocation_audit_{model._meta.label_lower}'
        pre_save.connect(
            _allocation_pre_save, sender=model, dispatch_uid=f'{uid}_pre_save'
        )
        post_save.connect(
            _allocation_post_save, sender=model, dispatch_uid=f'{uid}_post_save'
        )
        pre_delete.connect(
            _allocation_pre_delete, sender=model, dispatch_uid=f'{uid}_pre_delete'
        )
        post_delete.connect(
            _allocation_post_delete, sender=model, dispatch_uid=f'{uid}_post_delete'
        )
