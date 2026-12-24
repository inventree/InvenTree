"""Database models for the audit app."""

import os
from typing import Optional

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from auditlog.models import AbstractLogEntry, LogEntryManager

import audit.context
from InvenTree.context import get_current_user

MASKED_VALUE = '***'

# Maximum length of the notes associated with an audit entry
NOTES_MAX_LENGTH = 512


def get_audit_parent_reference(instance):
    """Return a (ContentType, pk) reference to the audit "parent" of an instance (or None)."""
    if callable(func := getattr(instance, 'get_audit_parent_reference', None)):
        return func()

    # Fallback for models which provide get_audit_parent() only
    if callable(func := getattr(instance, 'get_audit_parent', None)):
        if parent := func():
            return ContentType.objects.get_for_model(parent), str(parent.pk)

    return None


# Attribute used to defer an audit entry until the instance has been saved
DEFERRED_LOG_ATTR = '_audit_deferred_log'


def deferred_fields(instance, changes: dict) -> list[str]:
    """Return changed fields whose final database value is only known after saving.

    Query expressions (e.g. F('x') + 1) and newly uploaded files are resolved by
    the database or storage backend during save, so their recorded values must be
    read back in the post_save signal.
    """
    fields = []

    for name in changes:
        try:
            field = type(instance)._meta.get_field(name)
        except FieldDoesNotExist:
            continue

        # Read the raw attribute value - avoids any related object lookups
        value = instance.__dict__.get(getattr(field, 'attname', name))

        if hasattr(value, 'resolve_expression') or (
            isinstance(field, models.FileField)
            and value is not None
            and not getattr(value, '_committed', True)
        ):
            fields.append(name)

    return fields


def file_field_basenames(model, changes: dict) -> dict:
    """Reduce recorded file field values to the filename only (not the full storage path)."""
    for name, value in changes.items():
        try:
            field = model._meta.get_field(name)
        except FieldDoesNotExist:
            continue

        if isinstance(field, models.FileField) and isinstance(value, (list, tuple)):
            changes[name] = [
                None if v == '' else os.path.basename(v) if isinstance(v, str) else v
                for v in value
            ]

    return changes


def resolve_lazy_strings(changes: dict) -> dict:
    """Convert lazy translation strings to plain strings, so that the changes are JSON serializable.

    Upstream only performs this conversion when AUDITLOG_STORE_JSON_CHANGES is disabled.
    """
    for name, value in changes.items():
        if isinstance(value, (list, tuple)):
            changes[name] = [str(v) if isinstance(v, Promise) else v for v in value]

    return changes


def drop_orphan_currency_changes(instance, changes: dict) -> dict:
    """Remove changes to money currency fields whose amount is not set (and has not changed).

    django-money stores the currency of a MoneyField 'x' in a separate field 'x_currency',
    which has a default value (e.g. 'USD') even when the amount is empty.
    Without this, creating an object records e.g. {'price_currency': [None, 'USD']}.
    """
    from djmoney.models.fields import MoneyField

    result = {}

    for field, value in changes.items():
        if field.endswith('_currency'):
            amount = field[: -len('_currency')]

            try:
                amount_field = type(instance)._meta.get_field(amount)
            except FieldDoesNotExist:
                amount_field = None

            # Only applies to the currency field of a MoneyField (e.g. not 'order_currency')
            if (
                isinstance(amount_field, MoneyField)
                and amount not in changes
                and getattr(instance, amount, None) is None
            ):
                continue

        result[field] = value

    return result


def is_unchanged_value(value) -> bool:
    """Return True if a recorded [old, new] change pair does not represent a real change.

    None and '' are treated as equivalent, as nullable string fields (e.g. Part.IPN)
    may hold either value for "empty" - e.g. a NULL value saved from a form as ''.
    """
    if not (isinstance(value, (list, tuple)) and len(value) == 2):
        return False

    old, new = (None if v == '' else v for v in value)

    return old == new


def is_concrete_field(model, field_name: str) -> bool:
    """Return True if field_name is a concrete field on the model (or is unknown)."""
    try:
        field = model._meta.get_field(field_name)
    except FieldDoesNotExist:
        return True

    return getattr(field, 'concrete', False)


def complete_custom_status_changes(instance, changes: dict) -> dict:
    """Ensure custom status changes always include the paired logical status field.

    When transitioning between a built-in status and a custom status that share the
    same logical key (or between two custom statuses with the same logical key),
    only '<field>_custom_key' changes. Recording '<field>: [logical, logical]'
    alongside it ensures status transitions are always detectable via '<field>'
    and remain self-contained even if a custom status is later deleted.
    """
    from generic.states.fields import (
        ExtraInvenTreeCustomStatusModelField,
        InvenTreeCustomStatusModelField,
    )

    model = type(instance)
    additions = {}

    for name in changes:
        if not name.endswith('_custom_key'):
            continue

        try:
            custom_field = model._meta.get_field(name)
        except FieldDoesNotExist:
            continue

        if not isinstance(custom_field, ExtraInvenTreeCustomStatusModelField):
            continue

        base_name = name[: -len('_custom_key')]

        if base_name in changes:
            continue

        try:
            base_field = model._meta.get_field(base_name)
        except FieldDoesNotExist:
            continue

        if isinstance(base_field, InvenTreeCustomStatusModelField):
            logical_val = getattr(instance, base_name, None)
            additions[base_name] = [logical_val, logical_val]

    if additions:
        return {**changes, **additions}

    return changes


def _parse_status_int(value) -> Optional[int]:
    """Convert a recorded status value to an int (or None if empty/unparsable)."""
    if value in (None, '', 'None', MASKED_VALUE):
        return None

    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def mask_changes(changes):
    """Replace every recorded value in the provided changes dict."""
    if not changes:
        return changes

    masked = {}

    for field, value in changes.items():
        if isinstance(value, dict) and value.get('type') == 'm2m':
            masked[field] = {
                **value,
                'objects': [MASKED_VALUE for _obj in value.get('objects', [])],
            }
        else:
            masked[field] = [MASKED_VALUE, MASKED_VALUE]

    return masked


class AuditLogEntryManager(LogEntryManager):
    """Manager for the AuditLogEntry model.

    Extends the upstream manager to attach InvenTree specific context to each entry:
    - Parent object reference
    - Actor (resolved lazily from the current request)
    - Source (for changes made outside of a request)
    - Row-level masking of sensitive values
    """

    def get_audit_kwargs(self, instance, kwargs: dict) -> dict:
        """Update the provided LogEntry kwargs with InvenTree specific data."""
        if reference := get_audit_parent_reference(instance):
            parent_ct, parent_pk = reference
            kwargs.setdefault('parent_content_type', parent_ct)
            kwargs.setdefault('parent_object_pk', parent_pk)

        # A pending named event for this instance (see audit.helpers.audit_event)
        event = audit.context.consume_event(instance)

        # The actor is (in order of preference) provided explicitly, by the event, or by the request
        if 'actor' not in kwargs and (
            actor := (event and event.actor) or get_current_user()
        ):
            kwargs['actor'] = actor
            kwargs['actor_email'] = getattr(actor, 'email', None)

        # Record the username, so that the actor is still identified if the user is deleted
        if (actor := kwargs.get('actor')) and not kwargs.get('actor_username'):
            kwargs['actor_username'] = getattr(actor, 'username', None)

        def _base_additional_data() -> dict:
            """Return existing additional_data, initializing from instance hook if needed."""
            additional_data = kwargs.get('additional_data')

            if additional_data is None:
                get_additional_data = getattr(instance, 'get_additional_data', None)
                if callable(get_additional_data):
                    additional_data = get_additional_data()

            return dict(additional_data or {})

        if source := audit.context.get_source():
            kwargs['additional_data'] = {**_base_additional_data(), 'source': source}

        # Attach point-in-time field snapshots (see InvenTreeAuditMixin.AUDIT_CONTEXT_FIELDS)
        get_audit_context = getattr(instance, 'get_audit_context', None)

        if callable(get_audit_context):
            context = get_audit_context(
                kwargs.get('action'), kwargs.get('changes') or {}
            )

            if context:
                from audit.helpers import serialize_deltas

                kwargs['additional_data'] = {
                    **_base_additional_data(),
                    'context': serialize_deltas(context),
                }

        # Attach the pending named event
        if event:
            kwargs['event_type'] = event.event_type
            kwargs['notes'] = event.notes or None

            # Deltas which are already recorded as field changes are not duplicated
            changes = kwargs.get('changes')
            deltas = {
                key: value
                for key, value in (event.deltas or {}).items()
                if not (isinstance(changes, dict) and key in changes)
            }

            if deltas:
                kwargs['additional_data'] = {
                    **_base_additional_data(),
                    'deltas': deltas,
                }

        is_masked = getattr(instance, 'is_audit_masked', None)

        if callable(is_masked) and is_masked():
            # Mask at write time - sensitive values must never reach the log table
            kwargs['changes'] = mask_changes(kwargs.get('changes'))
            kwargs['serialized_data'] = None
            kwargs['notes'] = None

            if additional_data := kwargs.get('additional_data'):
                additional_data.pop('deltas', None)
                additional_data.pop('context', None)
                kwargs['additional_data'] = additional_data or None

        return kwargs

    def log_create(self, instance, force_log: bool = False, **kwargs):
        """Create a new log entry for the provided instance.

        For updates, fields whose recorded old and new values are identical (or both empty,
        i.e. None or '') are dropped. These occur when the in-memory value differs from the
        database value only in type (e.g. an empty FieldFile vs. an empty string, or a NULL
        value saved from a form as ''), and would otherwise add noise to every save.

        Updates which assign a query expression (e.g. F('completed') + 1) are deferred until
        after the save, so that the value actually written can be recorded
        (see audit.signals.resolve_deferred_log).
        """
        # Internal flag: this entry has been deferred, and the expression values resolved
        resolved = kwargs.pop('_audit_resolved', False)

        changes = kwargs.get('changes')

        if isinstance(changes, dict):
            # Upstream includes reverse relations (e.g. 'company.contacts') in create / delete diffs,
            # recording the string representation of the related manager - discard these
            changes = {
                field: value
                for field, value in changes.items()
                if is_concrete_field(type(instance), field)
            }

            # A money currency field (e.g. 'price_currency') is meaningless without an amount
            changes = drop_orphan_currency_changes(instance, changes)

            if not changes and not force_log:
                return None

            if kwargs.get('action') == AuditLogEntry.Action.UPDATE:
                if not resolved and (fields := deferred_fields(instance, changes)):
                    instance.__dict__[DEFERRED_LOG_ATTR] = {
                        'force_log': force_log,
                        'kwargs': {**kwargs, 'changes': changes},
                        'fields': fields,
                    }
                    return None

                changes = {
                    field: value
                    for field, value in changes.items()
                    if not is_unchanged_value(value)
                }

                if not changes and not force_log:
                    return None

                changes = complete_custom_status_changes(instance, changes)

            kwargs['changes'] = file_field_basenames(
                type(instance), resolve_lazy_strings(changes)
            )

        kwargs = self.get_audit_kwargs(instance, kwargs)
        return super().log_create(instance, force_log=force_log, **kwargs)

    def create(self, **kwargs):
        """Create a new log entry, or add it to the current batch (see audit.helpers.write_batched)."""
        if (batch := audit.context.get_batch()) is not None:
            entry = self.model(**kwargs)
            batch.append(entry)
            return entry

        return super().create(**kwargs)

    def log_m2m_changes(
        self, changed_queryset, instance, operation, field_name, **kwargs
    ):
        """Create a new log entry for a many-to-many change."""
        is_masked = getattr(instance, 'is_audit_masked', None)

        if callable(is_masked) and is_masked() and changed_queryset:
            # Upstream builds the 'changes' dict from str(obj) for each object,
            # so substitute placeholders before anything is written
            changed_queryset = [MASKED_VALUE] * len(changed_queryset)

        kwargs = self.get_audit_kwargs(instance, kwargs)

        return super().log_m2m_changes(
            changed_queryset, instance, operation, field_name, **kwargs
        )


class AuditLogEntry(AbstractLogEntry):
    """A single audit log entry, recording a change to a model instance.

    Extends the upstream LogEntry with an (optional) reference to a "parent" object,
    so that the history of a parent (e.g. a PurchaseOrder) can include changes
    made to its children (e.g. line items) - even after the child has been deleted.

    Entries are immutable via the API.
    """

    class Meta(AbstractLogEntry.Meta):
        """Metaclass options for the AuditLogEntry model."""

        verbose_name = _('Audit Log Entry')
        verbose_name_plural = _('Audit Log Entries')

        indexes = [
            models.Index(
                fields=['content_type', 'object_pk', '-timestamp'],
                name='audit_object_idx',
            ),
            models.Index(
                fields=['parent_content_type', 'parent_object_pk', '-timestamp'],
                name='audit_parent_idx',
            ),
        ]

    objects = AuditLogEntryManager()

    # Note: SET_NULL (rather than CASCADE) so that removing a stale content type
    # (e.g. an uninstalled plugin) does not delete the history of child objects
    parent_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name=_('Parent Content Type'),
    )

    parent_object_pk = models.CharField(
        max_length=255, null=True, blank=True, verbose_name=_('Parent Object PK')
    )

    # Snapshot of the actor's username (retained if the user is deleted)
    actor_username = models.CharField(
        max_length=150, null=True, blank=True, verbose_name=_('Actor Username')
    )

    # Named event type (see InvenTreeAuditMixin.AUDIT_EVENT_TYPES)
    event_type = models.PositiveIntegerField(
        null=True, blank=True, verbose_name=_('Event Type')
    )

    notes = models.CharField(
        max_length=NOTES_MAX_LENGTH,
        null=True,
        blank=True,
        verbose_name=_('Notes'),
        help_text=_('Notes associated with this entry'),
    )

    @property
    def event_label(self) -> Optional[str]:
        """Return the label for the event type of this entry (if any)."""
        from audit.registry import event_type_label

        if self.event_type is None:
            return None

        return event_type_label(self.content_type.model_class(), self.event_type)

    @property
    def model_type(self) -> str:
        """Return the 'app_label.model' string for the audited model."""
        return f'{self.content_type.app_label}.{self.content_type.model}'

    @property
    def parent_model_type(self):
        """Return the 'app_label.model' string for the parent model (if any)."""
        if ct := self.parent_content_type:
            return f'{ct.app_label}.{ct.model}'
        return None

    @property
    def context(self) -> dict:
        """Return the point-in-time field snapshot recorded with this entry."""
        data = (self.additional_data or {}).get('context')
        return data if isinstance(data, dict) else {}

    @property
    def deltas(self) -> dict:
        """Return the event deltas recorded with this entry."""
        data = (self.additional_data or {}).get('deltas')
        return data if isinstance(data, dict) else {}

    def get_status_transition(
        self, field: str = 'status'
    ) -> Optional[tuple[Optional[int], Optional[int]]]:
        """Return the effective (old, new) status transition recorded in this entry, or None.

        Combines the logical status field ('<field>') and its companion custom key
        ('<field>_custom_key') so custom and built-in status codes are handled uniformly.

        Returns:
            A (old_status, new_status) tuple of integer status keys (or None on CREATE/DELETE),
            or None if the specified status field did not change in this entry.
        """
        changes = self.changes_dict or {}
        custom_field = f'{field}_custom_key'

        has_base = field in changes
        has_custom = custom_field in changes

        if not has_base and not has_custom:
            return None

        def _extract_pair(val):
            if isinstance(val, (list, tuple)) and len(val) == 2:
                return val[0], val[1]
            return None, val

        old_base_raw, new_base_raw = (
            _extract_pair(changes[field]) if has_base else (None, None)
        )
        old_custom_raw, new_custom_raw = (
            _extract_pair(changes[custom_field]) if has_custom else (None, None)
        )

        # Masked entries must not report synthetic status transitions
        if MASKED_VALUE in (old_base_raw, new_base_raw, old_custom_raw, new_custom_raw):
            return None

        old_base = _parse_status_int(old_base_raw)
        new_base = _parse_status_int(new_base_raw)
        old_custom = _parse_status_int(old_custom_raw)
        new_custom = _parse_status_int(new_custom_raw)

        # Fallback for legacy UPDATE entries that recorded only '<field>_custom_key'
        # without the paired logical '<field>' value
        if (
            not has_base
            and has_custom
            and self.action == AuditLogEntry.Action.UPDATE
            and (old_custom is None or new_custom is None)
        ):
            non_null_key = old_custom if old_custom is not None else new_custom
            if non_null_key is not None:
                from common.models import InvenTreeCustomUserStateModel

                model = self.content_type.model_class()
                logical_key = None

                if model is not None:
                    try:
                        model_field = model._meta.get_field(field)
                        status_class = getattr(model_field, 'status_class', None)
                        if status_class is not None:
                            logical_key = (
                                status_class
                                .custom_queryset()
                                .filter(key=non_null_key)
                                .values_list('logical_key', flat=True)
                                .first()
                            )
                    except FieldDoesNotExist:
                        pass

                if logical_key is None:
                    logical_key = (
                        InvenTreeCustomUserStateModel.objects
                        .filter(model=self.content_type, key=non_null_key)
                        .values_list('logical_key', flat=True)
                        .first()
                    )

                old_base = logical_key
                new_base = logical_key

        old_effective = old_custom if old_custom is not None else old_base
        new_effective = new_custom if new_custom is not None else new_base

        if old_effective == new_effective:
            return None

        return (old_effective, new_effective)
