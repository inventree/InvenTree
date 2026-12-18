"""Audit logging helpers for stock allocation models.

Records STOCK_ALLOCATED, STOCK_ALLOCATION_EDITED and STOCK_DEALLOCATED events
in the audit log of the allocated StockItem whenever a stock allocation
(BuildItem, SalesOrderAllocation or TransferOrderAllocation) is created,
edited or deleted.
"""

import functools
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import QuerySet
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save

from audit.helpers import is_audited, log_event, serialize_deltas, write_batched
from stock.status_codes import StockHistoryCode

# Transient instance attributes used to pass pre-change state to post_* receivers
_PREVIOUS_STATE_ATTR = '_audit_allocation_previous'
_PENDING_DELETE_ATTR = '_audit_allocation_delete'


@dataclass(frozen=True)
class _AllocationSpec:
    """Configuration describing how an allocation model maps to StockItem audit events."""

    stock_field: str
    order_key: str
    get_order: Callable[[Any], Any]
    extra_fields: tuple[tuple[str, str], ...] = ()
    is_active: Callable[[Any], bool] = lambda _obj: True


@functools.cache
def _allocation_specs() -> dict[type, _AllocationSpec]:
    """Return the audit mapping for each supported stock allocation model."""
    from build.models import BuildItem
    from order.models import SalesOrderAllocation, TransferOrderAllocation

    return {
        BuildItem: _AllocationSpec(
            stock_field='stock_item',
            order_key='buildorder',
            get_order=lambda a: a.build,
            extra_fields=(('install_into', 'build_output'),),
        ),
        SalesOrderAllocation: _AllocationSpec(
            stock_field='item',
            order_key='salesorder',
            get_order=lambda a: a.line.order if a.line_id else None,
            extra_fields=(('shipment', 'shipment'),),
            is_active=lambda a: (
                not (a.shipment_id and a.shipment.shipment_date is not None)
            ),
        ),
        TransferOrderAllocation: _AllocationSpec(
            stock_field='item',
            order_key='transferorder',
            get_order=lambda a: a.line.order if a.line_id else None,
            is_active=lambda a: bool(a.line_id and a.line.order.is_open),
        ),
    }


def _to_decimal(value) -> Decimal:
    """Normalize a numeric quantity to Decimal for reliable equality comparison."""
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _get_related(obj, field_name: str):
    """Return the related model instance for field_name, or None if unset or missing."""
    if getattr(obj, f'{field_name}_id', None) is None:
        return None

    try:
        return getattr(obj, field_name, None)
    except ObjectDoesNotExist:
        return None


def _is_stock_cascade_delete(origin) -> bool:
    """Return True if a deletion originated from a StockItem or Part."""
    from part.models import Part
    from stock.models import StockItem

    if isinstance(origin, (StockItem, Part)):
        return True

    return isinstance(origin, QuerySet) and origin.model in (StockItem, Part)


def _build_deltas(
    instance,
    spec: _AllocationSpec,
    *,
    quantity=None,
    previous_quantity=None,
    extra_deltas: Optional[dict] = None,
) -> dict:
    """Build the audit event deltas dictionary for an allocation."""
    deltas = {}

    try:
        if (order := spec.get_order(instance)) is not None:
            deltas[spec.order_key] = order
    except ObjectDoesNotExist:
        pass

    if extra_deltas is not None:
        deltas.update(extra_deltas)
    else:
        for field_name, delta_key in spec.extra_fields:
            if related := _get_related(instance, field_name):
                deltas[delta_key] = related

    current_qty = instance.quantity if quantity is None else quantity

    if previous_quantity is not None:
        deltas['previous_quantity'] = float(previous_quantity)
        deltas['new_quantity'] = float(current_qty)
    else:
        deltas['quantity'] = float(current_qty)

    return deltas


def _log_allocation(instance, event_type: int, *, actor=None, **delta_kwargs) -> None:
    """Record an allocation event against the allocation's StockItem."""
    from stock.models import StockItem

    if not is_audited(StockItem):
        return

    spec = _allocation_specs()[type(instance)]

    if (stock_item := _get_related(instance, spec.stock_field)) is None:
        return

    log_event(
        stock_item,
        event_type,
        deltas=_build_deltas(instance, spec, **delta_kwargs),
        actor=actor,
    )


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


def record_allocations_created(allocations, *, actor=None) -> None:
    """Record STOCK_ALLOCATED audit events for a collection of bulk-created allocations."""
    from stock.models import StockItem

    if not allocations or not is_audited(StockItem):
        return

    with write_batched():
        for allocation in allocations:
            _log_allocation(allocation, StockHistoryCode.STOCK_ALLOCATED, actor=actor)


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
            old_qty = _to_decimal(previous_quantity)
            new_qty = _to_decimal(allocation.quantity)

            if old_qty != new_qty:
                _log_allocation(
                    allocation,
                    StockHistoryCode.STOCK_ALLOCATION_EDITED,
                    actor=actor,
                    quantity=new_qty,
                    previous_quantity=old_qty,
                )


def _allocation_pre_save(sender, instance, raw=False, **kwargs) -> None:
    """Snapshot the existing database state of an allocation before it is updated."""
    from stock.models import StockItem

    # Discard any stale snapshot left over from a previous failed save
    instance.__dict__.pop(_PREVIOUS_STATE_ATTR, None)

    if (
        raw
        or instance._state.adding
        or instance.pk is None
        or not is_audited(StockItem)
    ):
        return

    spec = _allocation_specs()[sender]
    select_fields = [spec.stock_field, *(f for f, _ in spec.extra_fields)]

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
        _log_allocation(instance, StockHistoryCode.STOCK_ALLOCATED)
        return

    if previous is None:
        return

    spec = _allocation_specs()[sender]

    # If the allocation was reassigned to a different stock item, record a
    # deallocation against the previous item and an allocation against the new one
    if getattr(previous, f'{spec.stock_field}_id', None) != getattr(
        instance, f'{spec.stock_field}_id', None
    ):
        if spec.is_active(previous):
            _log_allocation(previous, StockHistoryCode.STOCK_DEALLOCATED)
        _log_allocation(instance, StockHistoryCode.STOCK_ALLOCATED)
        return

    old_qty, new_qty = _to_decimal(previous.quantity), _to_decimal(instance.quantity)
    qty_changed = old_qty != new_qty

    extra_deltas = {}
    extra_changed = False

    for field_name, delta_key in spec.extra_fields:
        if getattr(previous, f'{field_name}_id', None) != getattr(
            instance, f'{field_name}_id', None
        ):
            extra_changed = True
            if old_val := _get_related(previous, field_name):
                extra_deltas[f'previous_{delta_key}'] = old_val

        if new_val := _get_related(instance, field_name):
            extra_deltas[delta_key] = new_val

    if qty_changed or extra_changed:
        _log_allocation(
            instance,
            StockHistoryCode.STOCK_ALLOCATION_EDITED,
            quantity=new_qty,
            previous_quantity=old_qty if qty_changed else None,
            extra_deltas=extra_deltas,
        )


def _allocation_pre_delete(sender, instance, origin=None, **kwargs) -> None:
    """Prepare the deallocation event while all related rows still exist in the DB."""
    from stock.models import StockItem

    instance.__dict__.pop(_PENDING_DELETE_ATTR, None)

    if not is_audited(StockItem) or _is_stock_cascade_delete(origin):
        return

    spec = _allocation_specs()[sender]

    try:
        if not spec.is_active(instance):
            return
    except ObjectDoesNotExist:
        return

    if (stock_item := _get_related(instance, spec.stock_field)) is None:
        return

    # Serialize deltas now so referenced objects (e.g. an order being cascade-deleted)
    # are snapshotted before their database rows are removed
    instance.__dict__[_PENDING_DELETE_ATTR] = (
        stock_item,
        serialize_deltas(_build_deltas(instance, spec)),
    )


def _allocation_post_delete(sender, instance, **kwargs) -> None:
    """Record the STOCK_DEALLOCATED event after deletion completes."""
    if pending := instance.__dict__.pop(_PENDING_DELETE_ATTR, None):
        stock_item, deltas = pending
        log_event(stock_item, StockHistoryCode.STOCK_DEALLOCATED, deltas=deltas)


def register_allocation_audit_signals() -> None:
    """Connect audit signal receivers for all stock allocation models."""
    for model in _allocation_specs():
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
