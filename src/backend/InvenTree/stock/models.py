"""Stock database model definitions."""

from __future__ import annotations

import copy
import os
from collections.abc import Callable
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Q, QuerySet, Sum, UniqueConstraint
from django.db.models.base import ModelState
from django.db.models.functions import Coalesce
from django.db.models.signals import post_delete, post_save
from django.db.utils import IntegrityError, OperationalError
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

import structlog
from djmoney.contrib.exchange.models import convert_money
from mptt.managers import TreeManager
from mptt.models import TreeForeignKey

import build.models
import common.models
import common.validators
import InvenTree.exceptions
import InvenTree.helpers
import InvenTree.ready
import InvenTree.tasks
import order.models
import report.mixins
from audit.models import NOTES_MAX_LENGTH as AUDIT_NOTES_MAX_LENGTH
from common.icons import validate_icon
from common.settings import get_global_setting
from company import models as CompanyModels
from generic.enums import StringEnum
from generic.models.base import InvenTreeMetadataModel, InvenTreeTree
from generic.models.modelmixins import (
    InvenTreeAttachmentMixin,
    InvenTreeAuditMixin,
    InvenTreeBarcodeMixin,
    InvenTreeMetadataMixin,
    InvenTreeNoteMixin,
    InvenTreeParameterMixin,
    InvenTreePathStringMixin,
    InvenTreePluginValidationMixin,
    InvenTreeSharedFileMixin,
    InvenTreeTagsMixin,
)
from generic.states import StatusCodeMixin
from generic.states.fields import InvenTreeCustomStatusModelField
from InvenTree.fields import InvenTreeModelMoneyField, InvenTreeURLField
from InvenTree.helpers_db import bulk_create_and_fetch
from order.status_codes import SalesOrderStatusGroups, TransferOrderStatusGroups
from part import models as PartModels
from plugin.events import trigger_event
from stock.events import StockEvents
from stock.generators import BATCH_CODE_MAX_LENGTH, generate_batch_code
from stock.status_codes import StockHistoryCode, StockStatus, StockStatusGroups
from users.models import Owner

logger = structlog.get_logger('inventree')


class StockLocationType(InvenTreeParameterMixin, InvenTreeMetadataMixin, models.Model):
    """A type of stock location like Warehouse, room, shelf, drawer.

    Attributes:
        name: brief name
        description: longer form description
        icon: icon class
    """

    IMPORT_ID_FIELDS = ['name']

    class Meta:
        """Metaclass defines extra model properties."""

        verbose_name = _('Stock Location type')
        verbose_name_plural = _('Stock Location types')

    @staticmethod
    def get_api_url():
        """Return API url."""
        return reverse('api-location-type-list')

    def __str__(self):
        """String representation of a StockLocationType."""
        return self.name

    @transaction.atomic
    def delete(self, *args, **kwargs):
        """Delete this type and its parameters in a single transaction."""
        super().delete(*args, **kwargs)

    name = models.CharField(
        blank=False, max_length=100, verbose_name=_('Name'), help_text=_('Name')
    )

    description = models.CharField(
        blank=True,
        max_length=250,
        verbose_name=_('Description'),
        help_text=_('Description (optional)'),
    )

    icon = models.CharField(
        blank=True,
        max_length=100,
        verbose_name=_('Icon'),
        help_text=_('Default icon for all locations that have no icon set (optional)'),
        validators=[validate_icon],
    )


class StockLocationReportContext(report.mixins.BaseReportContext):
    """Report context for the StockLocation model.

    Attributes:
        location: The StockLocation object itself
        qr_data: Formatted QR code data for the StockLocation
        parent: The parent StockLocation object
        stock_location: The StockLocation object itself (shadow of 'location')
        stock_items: Query set of all StockItem objects which are located in the StockLocation
    """

    location: StockLocation
    qr_data: str
    parent: StockLocation | None
    stock_location: StockLocation
    stock_items: report.mixins.QuerySet[StockItem]


class StockLocation(
    InvenTreeAuditMixin,
    InvenTreePluginValidationMixin,
    InvenTreeParameterMixin,
    InvenTreeBarcodeMixin,
    InvenTreeTagsMixin,
    report.mixins.InvenTreeReportMixin,
    InvenTreePathStringMixin,
    InvenTreeMetadataMixin,
    InvenTreeTree,
):
    """Organization tree for StockItem objects.

    A "StockLocation" can be considered a warehouse, or storage location
    Stock locations can be hierarchical as required
    """

    ITEM_PARENT_KEY = 'location'
    EXTRA_PATH_FIELDS = ['icon']
    IMPORT_ID_FIELDS = ['pathstring', 'name']

    AUDIT_EXCLUDE_FIELDS = (
        # Derived - recalculated (in bulk) when a location is renamed or moved
        'pathstring',
        # Derived from 'barcode_data'
        'barcode_hash',
    )

    objects = TreeManager()

    class Meta:
        """Metaclass defines extra model properties."""

        verbose_name = _('Stock Location')
        verbose_name_plural = _('Stock Locations')

    def delete(self, *args, **kwargs):
        """Custom model deletion routine, which updates any child locations or items.

        This must be handled within a transaction.atomic(), otherwise the tree structure is damaged
        """
        super().delete(
            delete_children=kwargs.get('delete_sub_locations', False),
            delete_items=kwargs.get('delete_stock_items', False),
        )

    @staticmethod
    def get_api_url():
        """Return API url."""
        return reverse('api-location-list')

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'SL'

    def report_context(self) -> StockLocationReportContext:
        """Return report context data for this StockLocation."""
        return {
            'location': self,
            'qr_data': self.barcode,
            'parent': self.parent,
            'stock_location': self,
            'stock_items': self.get_stock_items(),
        }

    custom_icon = models.CharField(
        blank=True,
        null=True,
        max_length=100,
        verbose_name=_('Icon'),
        help_text=_('Icon (optional)'),
        db_column='icon',
        validators=[validate_icon],
    )

    owner = models.ForeignKey(
        Owner,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Owner'),
        help_text=_('Select Owner'),
        related_name='stock_locations',
    )

    structural = models.BooleanField(
        default=False,
        verbose_name=_('Structural'),
        help_text=_(
            'Stock items may not be directly located into a structural stock locations, '
            'but may be located to child locations.'
        ),
    )

    external = models.BooleanField(
        default=False,
        verbose_name=_('External'),
        help_text=_('This is an external stock location'),
    )

    exclude_from_stock = models.BooleanField(
        default=False,
        verbose_name=_('Exclude from Stock'),
        help_text=_(
            'If checked, stock items in this location will not be counted in available stock'
        ),
    )

    location_type = models.ForeignKey(
        StockLocationType,
        on_delete=models.SET_NULL,
        verbose_name=_('Location type'),
        related_name='stock_locations',
        null=True,
        blank=True,
        help_text=_('Stock location type of this location'),
    )

    @property
    @report.mixins.report_attribute()
    def icon(self) -> str:
        """Get the current icon used for this location.

        The icon field on this model takes precedences over the possibly assigned stock location type
        """
        if self.custom_icon:
            return self.custom_icon

        if self.location_type:
            return self.location_type.icon

        if default_icon := get_global_setting(
            'STOCK_LOCATION_DEFAULT_ICON', cache=True
        ):
            return default_icon

        return ''

    @icon.setter
    def icon(self, value):
        """Setter to keep model API compatibility.

        But be careful:
        If the field gets loaded as default value by any form which is later saved,
        the location no longer inherits its icon from the location type.
        """
        self.custom_icon = value

    def get_location_owner(self):
        """Get the "effective" owner for this location.

        Start at this location, and traverse "up" the location tree until we find an owner.

        Note: Ownership is informational only, and does not restrict access.
        See also: stock.filters.annotate_location_owner()
        """
        for loc in self.get_ancestors(include_self=True, ascending=True):
            if loc.owner is not None:
                return loc.owner

        return None

    def clean(self):
        """Custom clean action for the StockLocation model.

        Ensure stock location can't be made structural if stock items already located to them
        """
        if self.pk and self.structural and self.stock_item_count(False) > 0:
            raise ValidationError(
                _(
                    'You cannot make this stock location structural because some stock items '
                    'are already located into it!'
                )
            )
        super().clean()

    def get_absolute_url(self):
        """Return url for instance."""
        return InvenTree.helpers.pui_url(f'/stock/location/{self.id}')

    def get_stock_items(self, cascade=True):
        """Return a queryset for all stock items under this category.

        Args:
            cascade: If True, also look under sublocations (default = True)
        """
        if cascade:
            query = StockItem.objects.filter(
                location__in=self.getUniqueChildren(include_self=True)
            )
        else:
            query = StockItem.objects.filter(location=self.pk)

        return query

    def stock_item_count(self, cascade=True):
        """Return the number of StockItem objects which live in or under this category."""
        return self.get_stock_items(cascade).count()

    @property
    @report.mixins.report_attribute()
    def item_count(self) -> int:
        """Simply returns the number of stock items in this location.

        Required for tree view serializer.
        """
        return self.stock_item_count()

    def get_items(self, cascade=False):
        """Return a queryset for all stock items under this category."""
        return self.get_stock_items(cascade=cascade)


def default_delete_on_deplete():
    """Return a default value for the 'delete_on_deplete' field.

    Prior to 2022-12-24, this field was set to True by default.
    Now, there is a user-configurable setting to govern default behavior.
    """
    try:
        return get_global_setting('STOCK_DELETE_DEPLETED_DEFAULT', True)
    except (IntegrityError, OperationalError):
        # Revert to original default behavior
        return True


class StockItemReportContext(report.mixins.BaseReportContext):
    """Report context for the StockItem model.

    Attributes:
        barcode_data: Generated barcode data for the StockItem
        barcode_hash: Hash of the barcode data
        batch: The batch code for the StockItem
        child_items: Query set of all StockItem objects which are children of this StockItem
        ipn: The IPN (internal part number) of the associated Part
        installed_items: Query set of all StockItem objects which are installed in this StockItem
        item: The StockItem object itself
        name: The name of the associated Part
        part: The Part object which is associated with the StockItem
        qr_data: Generated QR code data for the StockItem
        qr_url: Generated URL for embedding in a QR code
        parameters: Dict object containing the parameters associated with the base Part
        quantity: The quantity of the StockItem
        result_list: FLattened list of TestResult data associated with the stock item
        results: Dict object of TestResult data associated with the StockItem
        serial: The serial number of the StockItem
        stock_item: The StockItem object itself (shadow of 'item')
        tests: Dict object of TestResult data associated with the StockItem (shadow of 'results')
        test_keys: List of test keys associated with the StockItem
        test_template_list: List of test templates associated with the StockItem
        test_templates: Dict object of test templates associated with the StockItem
    """

    barcode_data: str
    barcode_hash: str
    batch: str
    child_items: report.mixins.QuerySet[StockItem]
    ipn: str | None
    installed_items: set[StockItem]
    item: StockItem
    name: str
    part: PartModels.Part
    qr_data: str
    qr_url: str
    parameters: dict[str, str]
    quantity: Decimal
    result_list: list[StockItemTestResult]
    results: dict[str, StockItemTestResult]
    serial: str | None
    stock_item: StockItem
    tests: dict[str, StockItemTestResult]
    test_keys: list[str]
    test_template_list: report.mixins.QuerySet[PartModels.PartTestTemplate]
    test_templates: dict[str, PartModels.PartTestTemplate]


class StockSortOrder(StringEnum):
    """Enum of ORM sort fields available for stock auto-allocation."""

    DATE_OLDEST = 'updated'
    DATE_NEWEST = '-updated'
    QUANTITY_ASC = 'quantity'
    QUANTITY_DESC = '-quantity'
    EXPIRY_SOONEST = 'expiry_date'


STOCK_SORT_CHOICES = [
    (StockSortOrder.DATE_OLDEST, _('Oldest stock first (FIFO)')),
    (StockSortOrder.DATE_NEWEST, _('Newest stock first (LIFO)')),
    (StockSortOrder.QUANTITY_ASC, _('Smallest quantity first')),
    (StockSortOrder.QUANTITY_DESC, _('Largest quantity first')),
    (StockSortOrder.EXPIRY_SOONEST, _('Soonest expiry date first')),
]

STOCK_SORT_DEFAULT = StockSortOrder.DATE_OLDEST


class StockItem(
    InvenTreeAuditMixin,
    InvenTreeParameterMixin,
    InvenTreeAttachmentMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    StatusCodeMixin,
    report.mixins.InvenTreeReportMixin,
    common.models.MetaMixin,
    InvenTreeMetadataModel,
):
    """A StockItem object represents a quantity of physical instances of a part.

    Attributes:
        parent: Link to another StockItem from which this StockItem was created
        part: Link to the master abstract part that this StockItem is an instance of
        supplier_part: Link to a specific SupplierPart (optional)
        location: Where this StockItem is located
        quantity: Number of stocked units
        batch: Batch number for this StockItem
        serial: Unique serial number for this StockItem
        link: Optional URL to link to external resource
        creation_date: Date that this stock item was created (auto)
        updated: Date that the quantity of this stock item was last updated (auto)
        expiry_date: Expiry date of the StockItem (optional)
        stocktake_date: Date of last stocktake for this item
        stocktake_user: User that performed the most recent stocktake
        delete_on_deplete: If True, StockItem will be deleted when the stock level gets to zero
        status: Status of this StockItem (ref: stock.status_codes.StockStatus)
        notes: Extra notes field
        build: Link to a Build (if this stock item was created from a build)
        is_building: Boolean field indicating if this stock item is currently being built (or is "in production")
        purchase_order: Link to a PurchaseOrder (if this stock item was created from a PurchaseOrder)
        sales_order: Link to a SalesOrder object (if the StockItem has been assigned to a SalesOrder)
        purchase_price: The unit purchase price for this StockItem - this is the unit price at time of purchase (if this item was purchased from an external supplier)
        packaging: Description of how the StockItem is packaged (e.g. "reel", "loose", "tape" etc)
    """

    IMPORT_ID_FIELDS = ['serial']
    STATUS_CLASS = StockStatus

    # Maximum length of the notes recorded against a stock tracking event
    TRACKING_NOTES_MAX_LENGTH = AUDIT_NOTES_MAX_LENGTH

    # Stock operations are recorded as named events in the audit log (see tracking_event)
    AUDIT_EVENT_TYPES = StockHistoryCode
    AUDIT_PARENT_FIELD = 'part'

    # Fields which are derived from other fields
    AUDIT_EXCLUDE_FIELDS = ('barcode_hash', 'serial_int')

    # Always snapshot the item quantity on every audit entry (e.g. status transitions)
    AUDIT_CONTEXT_FIELDS = ('quantity',)

    # Tracking deltas which are not recorded in the audit log
    # (status / location changes are recorded as field changes, and the customer name via the customer reference)
    AUDIT_IGNORE_DELTAS = (
        'status',
        'status_logical',
        'old_status',
        'old_status_logical',
        'old_location',
        'customer_name',
    )

    class Meta:
        """Model meta options."""

        verbose_name = _('Stock Item')
        constraints = [
            # Baseline, database-enforced duplicate-serial guard: a given Part
            # can never have two StockItem rows sharing the same serial number.
            # This alone does not cover the "unique across a Part variant tree"
            # (or globally-unique) semantics controlled by the
            # SERIAL_NUMBER_GLOBALLY_UNIQUE setting - see
            # StockItem._lock_serial_numbers() for that; a UniqueConstraint
            # cannot reference the joined Part.tree_id field.
            UniqueConstraint(
                fields=['part', 'serial'],
                # Non-serialized StockItems may store serial as either NULL or
                # '' depending on the creation path - exclude both, since
                # "no serial" is not a value this constraint should govern
                condition=Q(serial__isnull=False) & ~Q(serial=''),
                name='stock_item_unique_part_serial',
            )
        ]

    class MPTTMeta:
        """MPTT metaclass options."""

        order_insertion_by = ['part']

    def save(self, *args, **kwargs):
        """Save this StockItem to the database.

        Performs a number of checks:
        - Unique serial number requirement
        - Adds a transaction note when the item is first created.
        - Records the user / notes (if provided) against the audit entry for an update.
        """
        self.validate_unique()
        self.clean()
        self.update_serial_number()

        user = kwargs.pop('user', None)

        if user is None:
            user = getattr(self, '_user', None)

        # If 'add_note = False' specified, then no tracking note will be added for item creation
        add_note = kwargs.pop('add_note', True)

        notes = kwargs.pop('notes', '')

        # Tracking event recorded against this save (if any)
        event = None

        if self.pk:
            # Changes to an existing item are recorded as a regular update,
            # including the user and notes (if provided) - unless an event is already pending
            from audit.context import has_pending_event
            from audit.helpers import audit_event

            if (user or notes) and not has_pending_event(self):
                event = audit_event(self, None, notes=notes, actor=user)

        elif add_note:
            # A new StockItem is being created
            event = self.tracking_event(
                StockHistoryCode.CREATED,
                user,
                deltas={'status': self.status},
                notes=notes,
                quantity=float(self.quantity),
            )

        with event or nullcontext():
            super().save(*args, **kwargs)

    def delete(self, ignore_serial_check: bool = False, **kwargs):
        """Custom delete method for StockItem model.

        Any child items are re-linked to the parent of this item,
        to preserve the stock item genealogy chain.

        Arguments:
            ignore_serial_check: If True, allow deletion of serialized stock items regardless of global setting

        Raises:
            ValidationError: If the stock item cannot be deleted (see check_delete)
        """
        self.check_delete(ignore_serial_check=ignore_serial_check)

        with transaction.atomic():
            # Re-link any child items to the parent of this item,
            # so the genealogy chain survives deletion of an intermediate item

            from audit.helpers import audited_update

            parent = StockItem.objects.filter(pk=self.parent_id).first()
            children = StockItem.objects.filter(parent=self).select_related(
                'part', 'location', 'purchase_order__supplier'
            )

            audited_update(children, parent=parent)

            super().delete(**kwargs)

    def check_delete(self, ignore_serial_check: bool = False):
        """Check whether this StockItem can be deleted.

        Arguments:
            ignore_serial_check: If True, allow deletion of serialized stock items regardless of global setting

        Raises:
            ValidationError: If the stock item cannot be deleted
        """
        if (
            not ignore_serial_check
            and not get_global_setting('STOCK_ALLOW_DELETE_SERIALIZED', cache=False)
            and self.serialized
        ):
            raise ValidationError(_('Serialized stock items cannot be deleted'))

    @staticmethod
    def get_api_url():
        """Return API url."""
        return reverse('api-stock-list')

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'SI'

    def get_children(self):
        """Return a queryset of all StockItem objects which are direct children of this StockItem.

        Simply proxies the reverse foreign-key relation for the 'parent' field.
        """
        return self.children.all()

    def get_test_keys(self, include_installed=True):
        """Construct a flattened list of test 'keys' for this StockItem."""
        keys = []

        for test in self.part.getTestTemplates(required=True):
            if test.key not in keys:
                keys.append(test.key)

        for test in self.part.getTestTemplates(required=False):
            if test.key not in keys:
                keys.append(test.key)

        for result in self.testResultList(include_installed=include_installed):
            if result.key not in keys:
                keys.append(result.key)

        return list(keys)

    def report_context(self) -> StockItemReportContext:
        """Generate custom report context data for this StockItem."""
        return {
            'barcode_data': self.barcode_data,
            'barcode_hash': self.barcode_hash,
            'batch': self.batch,
            'child_items': self.get_children(),
            'ipn': self.part.IPN,
            'installed_items': self.get_installed_items(cascade=True),
            'item': self,
            'name': self.part.full_name,
            'part': self.part,
            'qr_data': self.barcode,
            'qr_url': self.get_absolute_url(),
            'parameters': self.part.parameters_map(),
            'quantity': InvenTree.helpers.normalize(self.quantity),
            'result_list': self.testResultList(include_installed=True),
            'results': self.testResultMap(include_installed=True, cascade=True),
            'serial': self.serial,
            'stock_item': self,
            'tests': self.testResultMap(),
            'test_keys': self.get_test_keys(),
            'test_template_list': self.part.getTestTemplates(),
            'test_templates': self.part.getTestTemplateMap(),
        }

    # A Query filter which will be reused in multiple places to determine if a StockItem is actually "in stock"
    # See also: StockItem.in_stock() method
    IN_STOCK_FILTER = Q(
        quantity__gt=0,
        sales_order=None,
        belongs_to=None,
        customer=None,
        consumed_by=None,
        is_building=False,
        status__in=StockStatusGroups.AVAILABLE_CODES,
    ) & (Q(location=None) | Q(location__exclude_from_stock=False))

    @classmethod
    def get_expired_filter(cls):
        """A query filter which can be used to filter StockItem objects which have expired."""
        return (
            cls.IN_STOCK_FILTER
            & ~Q(expiry_date=None)
            & Q(expiry_date__lt=InvenTree.helpers.current_date())
        )

    @staticmethod
    def stale_days() -> int:
        """Return the number of days before expiry at which stock is considered "stale".

        Returns 0 if stale stock detection is disabled, i.e. if either:
        - The stock expiry feature is disabled (STOCK_ENABLE_EXPIRY)
        - The STOCK_STALE_DAYS setting is zero (or negative)
        """
        if not get_global_setting('STOCK_ENABLE_EXPIRY', False):
            return 0

        try:
            days = int(get_global_setting('STOCK_STALE_DAYS', 0))
        except (TypeError, ValueError):
            return 0

        return max(days, 0)

    @classmethod
    def get_stale_filter(cls) -> Q | None:
        """A query filter which can be used to filter StockItem objects which are stale.

        Returns None if stale stock detection is disabled (see stale_days).
        """
        days = cls.stale_days()

        if days <= 0:
            return None

        stale_date = InvenTree.helpers.current_date() + timedelta(days=days)

        return (
            cls.IN_STOCK_FILTER & ~Q(expiry_date=None) & Q(expiry_date__lt=stale_date)
        )

    @staticmethod
    def allow_expired_stock(setting: str) -> bool:
        """Return True if expired stock may be used for a particular purpose.

        Arguments:
            setting: The global setting which controls whether expired stock may be used
                (e.g. 'STOCK_ALLOW_EXPIRED_BUILD' or 'STOCK_ALLOW_EXPIRED_SALE')

        Expired stock is always allowed if the stock expiry feature is disabled.
        """
        if not get_global_setting('STOCK_ENABLE_EXPIRY', False):
            return True

        return bool(get_global_setting(setting, False))

    @classmethod
    def allowed_expiry_filter(cls, setting: str) -> Q:
        """Return a filter which excludes expired stock, if it may not be used for a particular purpose.

        Arguments:
            setting: The global setting which controls whether expired stock may be used
        """
        if cls.allow_expired_stock(setting):
            return Q()

        return Q(expiry_date=None) | Q(
            expiry_date__gte=InvenTree.helpers.current_date()
        )

    def check_expired_allowed(self, setting: str, field: str | None = None) -> None:
        """Raise a ValidationError if this item has expired, and expired stock may not be used.

        Arguments:
            setting: The global setting which controls whether expired stock may be used
            field: Optional field name to associate the error with
        """
        expired = (
            self.expiry_date is not None
            and self.expiry_date < InvenTree.helpers.current_date()
        )

        if expired and not StockItem.allow_expired_stock(setting):
            msg = _('Expired stock cannot be used')
            raise ValidationError({field: msg} if field else msg)

    @staticmethod
    def _lock_serial_numbers(part: PartModels.Part, serials: list) -> None:
        """Serialize concurrent serial number creation, and re-validate under the lock.

        Must be called from within an atomic transaction. Serial number
        uniqueness is scoped by the SERIAL_NUMBER_GLOBALLY_UNIQUE setting -
        either across an entire Part variant tree (the default), or globally.
        That scope depends on Part.tree_id, which is not a field on
        StockItem, so it cannot be expressed as a database-level
        UniqueConstraint on StockItem directly (a UniqueConstraint cannot
        reference a joined field). Instead, this select_for_update()s
        existing rows that already represent the relevant scope - every Part
        in the tree, or (for the globally-unique case, where there is no
        single tree to lock) the SERIAL_NUMBER_GLOBALLY_UNIQUE setting's own
        row - so concurrent creation attempts within the same scope
        serialize against each other. It then re-checks for conflicts
        against StockItem while holding that lock. This closes the race
        where two concurrent requests both read "no conflict" before either
        has committed its creation.

        Raises:
            ValidationError: If any of the provided serial numbers now conflict
        """
        if get_global_setting('SERIAL_NUMBER_GLOBALLY_UNIQUE', False):
            # There is no single Part tree covering "globally unique" - lock
            # the setting's own row instead, so all concurrent global-scope
            # creation attempts serialize against each other regardless of
            # which part is involved. This row is guaranteed to already
            # exist: reaching this branch means the setting is currently
            # True, which can only happen if it was explicitly set (and
            # therefore persisted) at some point.
            setting, _created = common.models.InvenTreeSetting.objects.get_or_create(
                key='SERIAL_NUMBER_GLOBALLY_UNIQUE', defaults={'value': str(True)}
            )
            common.models.InvenTreeSetting.objects.select_for_update().get(
                pk=setting.pk
            )
        else:
            # Lock every Part in this variant tree (this always includes
            # 'part' itself), so concurrent creation attempts for any part in
            # the same tree serialize against each other
            list(
                PartModels.Part.objects
                .select_for_update()
                .filter(tree_id=part.tree_id)
                .order_by('pk')
            )

        # Re-validate for conflicts now that the lock is held - any
        # concurrent request for the same scope has either already committed
        # (and will now show up here) or is blocked behind this lock (and
        # will see this request's result once it releases)
        conflicts = part.find_conflicting_serial_numbers(serials)

        if conflicts:
            msg = _('The following serial numbers already exist or are invalid')
            msg += ' : '
            msg += ','.join(str(x) for x in conflicts)
            raise ValidationError({'serial_numbers': msg})

    @classmethod
    @transaction.atomic
    def _create_serial_numbers(
        cls, serials: list, tracking: Callable | None = None, **kwargs
    ) -> QuerySet:
        """Create multiple stock items with the provided serial numbers.

        Arguments:
            serials: List of serial numbers to create
            tracking: Optional callable which returns the tracking event for each created item
                (see StockItem._record_created_items)
            **kwargs: Additional keyword arguments to pass to the StockItem creation function

        Returns:
            QuerySet: The created StockItem objects

        Raises:
            ValidationError: If any of the provided serial numbers are invalid

        This method uses bulk_create to create multiple StockItem objects in a single query,
        which is much more efficient than creating them one-by-one.

        Concurrent calls for an overlapping set of serial numbers are
        serialized against each other (see _lock_serial_numbers()), so unlike
        other validation checks, this method's duplicate-serial protection is
        safe even when the caller's own pre-check raced against another
        request. Stock tracking events are only recorded if 'tracking' is provided.

        Note: This is an 'internal' function and should not be used by external code / plugins.
        """
        # Ensure the primary-key field is not provided
        kwargs.pop('id', None)
        kwargs.pop('pk', None)

        # Create a list of StockItem objects
        items = []

        # Provide some default field values
        data = {**kwargs}

        # Extract foreign-key fields from the provided data
        fk_relations = {
            'parent': StockItem,
            'part': PartModels.Part,
            'build': build.models.Build,
            'purchase_order': order.models.PurchaseOrder,
            'supplier_part': CompanyModels.SupplierPart,
            'location': StockLocation,
            'belongs_to': StockItem,
            'customer': CompanyModels.Company,
            'consumed_by': build.models.Build,
            'sales_order': order.models.SalesOrder,
            'project_code': common.models.ProjectCode,
        }

        for field, model in fk_relations.items():
            if instance_id := data.pop(f'{field}_id', None):
                try:
                    instance = model.objects.get(pk=instance_id)
                    data[field] = instance
                except (ValueError, model.DoesNotExist):
                    raise ValidationError({field: _(f'{field} does not exist')})

        # Remove some fields which we do not want copied across
        for field in [
            'barcode_data',
            'barcode_hash',
            'stocktake_date',
            'stocktake_user',
            'stocktake_user_id',
        ]:
            data.pop(field, None)

        if 'part' not in data:
            raise ValidationError({'part': _('Part must be specified')})

        # Serialize against any other concurrent request creating an
        # overlapping set of serial numbers, and re-validate under that lock
        cls._lock_serial_numbers(data['part'], serials)

        parent = kwargs.pop('parent', None) or data.get('parent')

        data['parent'] = parent

        # Force single quantity for each item
        data['quantity'] = 1

        for serial in serials:
            data['serial'] = serial

            if serial is not None:
                data['serial_int'] = StockItem.convert_serial_to_int(serial) or 0
            else:
                data['serial_int'] = 0

            # Construct a new StockItem from the provided dict
            items.append(StockItem(**data))

        # Create the StockItem objects in bulk
        # (the IntegrityError catch is a defense-in-depth backstop against
        # the database-level UniqueConstraint - _lock_serial_numbers() above
        # should already have ruled out any conflict)
        try:
            items = bulk_create_and_fetch(StockItem, items)
        except IntegrityError as exc:
            raise ValidationError({'serial_numbers': str(exc)}) from exc

        # Every new item shares the same related objects - avoid redundant per-item lookups
        # (bulk_create_and_fetch() does not preserve the cached related objects)
        from audit.helpers import copy_related_cache

        template = StockItem(**data)

        for item in items:
            copy_related_cache(template, item)

        StockItem._record_created_items(items, tracking=tracking)

        # Trigger a 'created' event for the new items
        # Note that instead of a single event for each item,
        # we trigger a single event for all items created
        stock_ids = list(items.values_list('id', flat=True).distinct())
        trigger_event(StockEvents.ITEMS_CREATED, ids=stock_ids)

        # Return the newly created StockItem objects
        return items

    @staticmethod
    def _record_created_items(items, tracking: Callable | None = None) -> None:
        """Record audit (and tracking) entries for stock items which have been created in bulk.

        Items created in bulk (e.g. via bulk_create_and_fetch) bypass model signals,
        so the audit entries must be recorded explicitly.

        Arguments:
            items: The newly created StockItem instances
            tracking: Optional callable which returns the tracking_event() kwargs for each item
                (or None, if no tracking event is to be recorded for that item)
        """
        from audit.helpers import record_created

        items = list(items)

        with ExitStack() as stack:
            if tracking is not None:
                for item in items:
                    if event := tracking(item):
                        stack.enter_context(item.tracking_event(**event))

            record_created(StockItem, items)

    @staticmethod
    def convert_serial_to_int(serial: str) -> int | None:
        """Convert the provided serial number to an integer value.

        This function hooks into the plugin system to allow for custom serial number conversion.
        """
        from plugin import PluginMixinEnum, registry

        # First, let any plugins convert this serial number to an integer value
        # If a non-null value is returned (by any plugin) we will use that
        if not InvenTree.ready.isReadOnlyCommand():
            for plugin in registry.with_mixin(PluginMixinEnum.VALIDATION):
                try:
                    serial_int = plugin.convert_serial_to_int(serial)
                except Exception:
                    InvenTree.exceptions.log_error(
                        'convert_serial_to_int', plugin=plugin.slug
                    )
                    serial_int = None

                # Save the first returned result
                if serial_int is not None:
                    # Ensure that it is clipped within a range allowed in the database schema
                    clip = 0x7FFFFFFF
                    serial_int = abs(serial_int)
                    serial_int = min(serial_int, clip)
                    # Return the first non-null value
                    return serial_int

        # None of the plugins provided a valid integer value
        if serial not in [None, '']:
            return InvenTree.helpers.extract_int(serial)
        else:
            return None

    def update_serial_number(self):
        """Update the 'serial_int' field, to be an integer representation of the serial number.

        This is used for efficient numerical sorting
        """
        serial = str(getattr(self, 'serial', '')).strip()

        if not serial:
            self.serial_int = 0
            return

        serial_int = self.convert_serial_to_int(serial)

        try:
            serial_int = int(serial_int)

            if serial_int <= 0:
                serial_int = 0
        except (ValueError, TypeError):
            serial_int = 0

        self.serial_int = serial_int

    def get_next_serialized_item(self, include_variants=True, reverse=False):
        """Get the "next" serial number for the part this stock item references.

        e.g. if this stock item has a serial number 100, we may return the stock item with serial number 101

        Note that this only works for "serialized" stock items with integer values

        Args:
            include_variants: True if we wish to include stock for variant parts
            reverse: True if we want to return the "previous" (lower) serial number

        Returns:
            A StockItem object matching the requirements, or None
        """
        if not self.serialized:
            return None

        # Find only serialized stock items
        items = StockItem.objects.exclude(serial=None).exclude(serial='')

        if include_variants:
            # Match against any part within the variant tree
            items = items.filter(part__tree_id=self.part.tree_id)
        else:
            # Match only against the specific part
            items = items.filter(part=self.part)

        serial = self.serial_int

        if reverse:
            # Select only stock items with lower serial numbers, in decreasing order
            items = items.filter(serial_int__lt=serial)
            items = items.order_by('-serial_int')
        else:
            # Select only stock items with higher serial numbers, in increasing order
            items = items.filter(serial_int__gt=serial)
            items = items.order_by('serial_int')

        if items.count() > 0:
            item = items.first()

            if item.serialized:
                return item

        return None

    @property
    def get_next_stock_item(self):
        """Return the 'next' stock item (based on serial number)."""
        return self.get_next_serialized_item()

    @property
    def get_previous_stock_item(self):
        """Return the 'previous' stock item (based on serial number)."""
        return self.get_next_serialized_item(reverse=True)

    @property
    @report.mixins.report_attribute()
    def status_label(self) -> str:
        """Return label."""
        return StockStatus.label(self.status)

    @property
    def serialized(self):
        """Return True if this StockItem is serialized."""
        return (
            self.serial is not None
            and len(str(self.serial).strip()) > 0
            and self.quantity == 1
        )

    def validate_unique(self, exclude=None):
        """Test that this StockItem is "unique".

        If the StockItem is serialized, the same serial number.
        cannot exist for the same part (or part tree).
        """
        super().validate_unique(exclude)

        # If the serial number is set, make sure it is not a duplicate
        if self.serial:
            self.serial = str(self.serial).strip()

            try:
                self.part.validate_serial_number(self.serial, self, raise_error=True)
            except ValidationError as exc:
                raise InvenTree.exceptions.field_validation_error(exc, 'serial')

    def validate_serial_required(self):
        """Ensure that this StockItem has a serial number, if required by the part.

        This applies to new stock, and prevents an existing serial number from being removed.

        Stock which already exists without a serial number remains valid. This includes any
        item which is derived from another stock item (e.g. when splitting or disassembling),
        as there is no opportunity to provide a serial number for these operations.
        """
        if self.serial or not self.part.is_serial_required:
            return

        if self.pk:
            serialized = StockItem.objects.filter(pk=self.pk).exclude(
                Q(serial=None) | Q(serial='')
            )

            if not serialized.exists():
                return
        elif self.parent:
            return

        self.part.validate_serial_required(self.serial)

    def validate_batch_code(self):
        """Ensure that the batch code is valid for this StockItem.

        - Validation is performed by custom plugins.
        - By default, no validation checks are performed
        """
        from plugin import PluginMixinEnum, registry

        if not InvenTree.ready.isReadOnlyCommand():
            for plugin in registry.with_mixin(PluginMixinEnum.VALIDATION):
                try:
                    plugin.validate_batch_code(self.batch, self)
                except ValidationError as exc:
                    raise InvenTree.exceptions.field_validation_error(exc, 'batch')
                except Exception:
                    InvenTree.exceptions.log_error(
                        'validate_batch_code', plugin=plugin.slug
                    )

    def clean(self):
        """Validate the StockItem object (separate to field validation).

        The following validation checks are performed:
        - The 'part' and 'supplier_part.part' fields cannot point to the same Part object
        - The 'part' is not virtual
        - The 'part' does not belong to itself
        - The location is not structural
        - Quantity must be 1 if the StockItem has a serial number
        - A serial number is provided for new stock (if required by the part)
        """
        if self.location is not None and self.location.structural:
            raise ValidationError({
                'location': _(
                    'Stock items cannot be located into structural stock locations!'
                )
            })

        super().clean()

        # Strip serial number field
        if type(self.serial) is str:
            self.serial = self.serial.strip()

        # Strip batch code field
        if type(self.batch) is str:
            self.batch = self.batch.strip()

        if not get_global_setting('STOCK_ALLOW_EDIT_SERIAL') and self.pk:
            # Prevent editing of serial numbers if the item already has a serial number assigned
            # Note: A targeted single-column lookup is used here (rather than get_field_deltas(),
            # which fetches and diffs *every* field, dereferencing every non-null FK in the
            # process) since only the previous 'serial' value is actually needed.
            old_serial = (
                StockItem.objects
                .filter(pk=self.pk)
                .values_list('serial', flat=True)
                .first()
            )

            if old_serial not in [None, ''] and old_serial != self.serial:
                raise ValidationError({
                    'serial': _(
                        'Editing of serial numbers is not allowed - this item has already been assigned a serial number'
                    )
                })

        # Custom validation of batch code
        self.validate_batch_code()

        try:
            # Trackable parts must have integer values for quantity field!
            if self.part.trackable and self.quantity != int(self.quantity):
                raise ValidationError({
                    'quantity': _('Quantity must be integer value for trackable parts')
                })

            # Virtual parts cannot have stock items created against them
            if self.part.virtual:
                raise ValidationError({
                    'part': _('Stock item cannot be created for virtual parts')
                })

            # A serial number may be required by the part
            self.validate_serial_required()
        except PartModels.Part.DoesNotExist:
            # For some reason the 'clean' process sometimes throws errors because self.part does not exist
            # It *seems* that this only occurs in unit testing, though.
            # Probably should investigate this at some point.
            pass

        if self.quantity < 0:
            raise ValidationError({'quantity': _('Quantity must be greater than zero')})

        # The 'supplier_part' field must point to the same part!
        try:
            if self.supplier_part is not None:
                if self.supplier_part.part != self.part:
                    raise ValidationError({
                        'supplier_part': _(
                            f"Part type ('{self.supplier_part.part}') must be {self.part}"
                        )
                    })

            if self.part is not None:
                # A part with a serial number MUST have the quantity set to 1
                if self.serial:
                    if self.quantity > 1:
                        raise ValidationError({
                            'quantity': _(
                                'Quantity must be 1 for item with a serial number'
                            ),
                            'serial': _(
                                'Serial number cannot be set if quantity greater than 1'
                            ),
                        })

                    if self.quantity == 0:
                        self.quantity = 1

                    elif self.quantity > 1:
                        raise ValidationError({
                            'quantity': _(
                                'Quantity must be 1 for item with a serial number'
                            )
                        })

                    # Serial numbered items cannot be deleted on depletion
                    self.delete_on_deplete = False

        except PartModels.Part.DoesNotExist:
            pass

        # Ensure that the item cannot be assigned to itself
        if self.belongs_to and self.belongs_to.pk == self.pk:
            raise ValidationError({'belongs_to': _('Item cannot belong to itself')})

        # If the item is marked as "is_building", it must point to a build!
        if self.is_building and not self.build:
            raise ValidationError({
                'build': _('Item must have a build reference if is_building=True')
            })

        # If the item points to a build, check that the Part references match
        if self.build:
            if self.part == self.build.part:
                # Part references match exactly
                pass
            elif self.part in self.build.part.get_conversion_options():
                # Part reference is one of the valid conversion options for the build output
                pass
            else:
                raise ValidationError({
                    'build': _('Build reference does not point to the same part object')
                })

    def get_absolute_url(self):
        """Return url for instance."""
        return InvenTree.helpers.pui_url(f'/stock/item/{self.id}')

    def get_part_name(self):
        """Returns part name."""
        return self.part.full_name

    # Note: When a StockItem is deleted, child items are re-linked to its parent (see delete())
    parent = models.ForeignKey(
        'stock.StockItem',
        verbose_name=_('Parent Stock Item'),
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='children',
    )

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.CASCADE,
        verbose_name=_('Base Part'),
        related_name='stock_items',
        help_text=_('Base part'),
        limit_choices_to={'virtual': False},
    )

    supplier_part = models.ForeignKey(
        'company.SupplierPart',
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        verbose_name=_('Supplier Part'),
        help_text=_('Select a matching supplier part for this stock item'),
        related_name='stock_items',
    )

    # Note: When a StockLocation is deleted, stock items are updated via a signal
    location = TreeForeignKey(
        StockLocation,
        on_delete=models.DO_NOTHING,
        verbose_name=_('Stock Location'),
        related_name='stock_items',
        blank=True,
        null=True,
        help_text=_('Where is this stock item located?'),
    )

    packaging = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name=_('Packaging'),
        help_text=_('Packaging this stock item is stored in'),
    )

    # When deleting a stock item with installed items, those installed items are also installed
    belongs_to = models.ForeignKey(
        'self',
        verbose_name=_('Installed In'),
        on_delete=models.CASCADE,
        related_name='installed_parts',
        blank=True,
        null=True,
        help_text=_('Is this item installed in another item?'),
    )

    customer = models.ForeignKey(
        CompanyModels.Company,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        limit_choices_to={'is_customer': True},
        related_name='assigned_stock',
        help_text=_('Customer'),
        verbose_name=_('Customer'),
    )

    serial = models.CharField(
        verbose_name=_('Serial Number'),
        max_length=100,
        blank=True,
        null=True,
        help_text=_('Serial number for this item'),
    )

    serial_int = models.IntegerField(default=0)

    link = InvenTreeURLField(
        verbose_name=_('External Link'),
        blank=True,
        help_text=_('Link to external URL'),
        max_length=2000,
    )

    batch = models.CharField(
        verbose_name=_('Batch Code'),
        max_length=BATCH_CODE_MAX_LENGTH,
        blank=True,
        null=True,
        help_text=_('Batch code for this stock item'),
        default=generate_batch_code,
    )

    quantity = models.DecimalField(
        verbose_name=_('Stock Quantity'),
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
        default=1,
    )

    build = models.ForeignKey(
        'build.Build',
        on_delete=models.SET_NULL,
        verbose_name=_('Source Build'),
        blank=True,
        null=True,
        help_text=_('Build for this stock item'),
        related_name='build_outputs',
    )

    consumed_by = models.ForeignKey(
        'build.Build',
        on_delete=models.CASCADE,
        verbose_name=_('Consumed By'),
        blank=True,
        null=True,
        help_text=_('Build order which consumed this stock item'),
        related_name='consumed_stock',
    )

    is_building = models.BooleanField(default=False)

    purchase_order = models.ForeignKey(
        'order.PurchaseOrder',
        on_delete=models.SET_NULL,
        verbose_name=_('Source Purchase Order'),
        related_name='stock_items',
        blank=True,
        null=True,
        help_text=_('Purchase order for this stock item'),
    )

    sales_order = models.ForeignKey(
        'order.SalesOrder',
        on_delete=models.SET_NULL,
        verbose_name=_('Destination Sales Order'),
        related_name='stock_items',
        null=True,
        blank=True,
    )

    expiry_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Expiry Date'),
        help_text=_(
            'Expiry date for stock item. Stock will be considered expired after this date'
        ),
    )

    stocktake_date = models.DateField(blank=True, null=True)

    stocktake_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='stocktake_stock',
    )

    creation_date = models.DateTimeField(
        null=True,
        blank=True,
        auto_now_add=True,
        editable=False,
        verbose_name=_('Creation Date'),
        help_text=_('Date that this stock item was created'),
    )

    delete_on_deplete = models.BooleanField(
        default=default_delete_on_deplete,
        verbose_name=_('Delete on deplete'),
        help_text=_('Delete this Stock Item when stock is depleted'),
    )

    status = InvenTreeCustomStatusModelField(
        default=StockStatus.OK.value,
        status_class=StockStatus,
        choices=StockStatus.items(),
        validators=[MinValueValidator(0)],
    )

    @property
    def status_text(self):
        """Return the text representation of the status field."""
        return StockStatus.text(self.status)

    purchase_price = InvenTreeModelMoneyField(
        max_digits=19,
        decimal_places=6,
        blank=True,
        null=True,
        verbose_name=_('Purchase Price'),
        help_text=_('Single unit purchase price at time of purchase'),
    )

    owner = models.ForeignKey(
        Owner,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Owner'),
        help_text=_('Select Owner'),
        related_name='stock_items',
    )

    project_code = models.ForeignKey(
        common.models.ProjectCode,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Project Code'),
        help_text=_('Project code for this stock item'),
    )

    @transaction.atomic
    def convert_to_variant(self, variant, user, notes=None):
        """Convert this StockItem instance to a "variant", i.e. change the "part" reference field."""
        if not variant:
            # Ignore null values
            return

        if variant == self.part:
            # Variant is the same as the current part
            return

        self.part = variant

        with self.tracking_event(
            StockHistoryCode.CONVERTED_TO_VARIANT,
            user,
            deltas={'part': variant},
            notes=_('Converted to part') + ': ' + variant.full_name,
        ):
            self.save()

    def get_item_owner(self):
        """Return the "effective" owner for this StockItem.

        - If the item has an owner set, return that
        - Otherwise, return the effective owner of the item's location (if any)

        Note: Ownership is informational only, and does not restrict access.
        See also: stock.filters.annotate_item_owner()
        """
        if self.owner is not None:
            return self.owner

        if self.location is not None:
            return self.location.get_location_owner()

        return None

    def is_stale(self):
        """Returns True if this Stock item is "stale".

        To be "stale", the following conditions must be met:
        - Expiry date is not None
        - Expiry date will "expire" within the configured stale date
        - The StockItem is otherwise "in stock"
        """
        if self.expiry_date is None:
            return False

        if not self.in_stock:
            return False

        today = InvenTree.helpers.current_date()

        stale_days = self.stale_days()

        if stale_days <= 0:
            return False

        expiry_date = today + timedelta(days=stale_days)

        return self.expiry_date < expiry_date

    def is_expired(self):
        """Returns True if this StockItem is "expired".

        To be "expired", the following conditions must be met:
        - Expiry date is not None
        - Expiry date is "in the past"
        - The StockItem is otherwise "in stock"
        """
        if self.expiry_date is None:
            return False

        if not self.in_stock:
            return False

        today = InvenTree.helpers.current_date()

        return self.expiry_date < today

    def clearAllocations(self):
        """Clear all order allocations for this StockItem.

        Clears:
        - SalesOrder allocations
        - Build allocations
        """
        # Delete outstanding SalesOrder allocations
        self.sales_order_allocations.all().delete()

        # Delete outstanding BuildOrder allocations
        self.allocations.all().delete()

    @transaction.atomic
    def allocateToCustomer(
        self,
        customer,
        quantity=None,
        order=None,
        user=None,
        notes=None,
        skip_unique_parameters=False,
    ):
        """Allocate a StockItem to a customer.

        This action can be called by the following processes:
        - Completion of a SalesOrder
        - User manually assigns a StockItem to the customer

        Args:
            customer: The customer (Company) to assign the stock to
            quantity: Quantity to assign (if not supplied, total quantity is used)
            order: SalesOrder reference
            user: User that performed the action
            notes: Notes field
            skip_unique_parameters: Refer to splitStock (only applies to a partial quantity)
        """
        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            raise ValidationError(_('Stock item no longer exists'))

        if quantity is None or self.serialized:
            quantity = self.quantity

        # Cannot allocate more than the available quantity
        # (also ensures the recorded history matches the actual allocation)
        quantity = min(quantity, self.quantity)

        if quantity <= 0:
            raise ValidationError({'quantity': _('Quantity must be greater than zero')})

        if quantity >= self.quantity:
            item = self
        else:
            item = self.splitStock(
                quantity, None, user, skip_unique_parameters=skip_unique_parameters
            )

        code = StockHistoryCode.SENT_TO_CUSTOMER
        deltas = {'quantity': float(quantity)}

        if customer is not None:
            deltas['customer'] = customer
            deltas['customer_name'] = customer.name

        # If an order is provided, we are shipping against a SalesOrder, not manually!
        if order:
            code = StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER
            deltas['salesorder'] = order

        # Update StockItem fields with new information
        item.sales_order = order
        item.customer = customer
        item.location = None

        with item.tracking_event(code, user, deltas, notes=notes):
            item.save(add_note=False)

        trigger_event(
            StockEvents.ITEM_ASSIGNED_TO_CUSTOMER,
            id=self.id,
            customer=customer.id if customer else None,
            user_id=user.pk if user else None,
        )

        # Return the reference to the stock item
        return item

    @transaction.atomic
    def return_from_customer(self, location, user=None, **kwargs):
        """Return stock item from customer, back into the specified location.

        Arguments:
            location: The location to return the stock item to
            user: The user performing the action

        Keyword Arguments:
            notes: Additional notes to add to the tracking entry
            status: Optionally set the status of the stock item

        If the selected location is the same as the parent, merge stock back into the parent.
        Otherwise create the stock in the new location.

        Note that this function is provided for legacy compatibility,
        and the 'return_to_stock' function should be used instead.
        """
        self.return_to_stock(
            location,
            user,
            tracking_code=StockHistoryCode.RETURNED_FROM_CUSTOMER,
            **kwargs,
        )

    @transaction.atomic
    def return_to_stock(
        self, location, user=None, quantity=None, merge: bool = True, **kwargs
    ):
        """Return stock item into stock, removing any consumption status.

        Arguments:
            location: The location to return the stock item to
            user: The user performing the action
            quantity: If specified, the quantity to return to stock (default is the full quantity)
            merge: If True, attempt to merge this stock item back into the parent stock item

        Keyword Arguments:
            skip_unique_parameters: Refer to splitStock (only applies to a partial quantity)
        """
        notes = kwargs.get('notes', '')

        tracking_code = kwargs.get('tracking_code', StockHistoryCode.RETURNED_TO_STOCK)

        item = self

        if quantity is not None and not self.serialized:
            # If quantity is specified, we are splitting the stock item
            if quantity <= 0:
                raise ValidationError({
                    'quantity': _('Quantity must be greater than zero')
                })

            if quantity > self.quantity:
                raise ValidationError({
                    'quantity': _('Quantity exceeds available stock')
                })

            if quantity < self.quantity:
                # Split the stock item
                item = self.splitStock(
                    quantity,
                    None,
                    user,
                    skip_unique_parameters=kwargs.get('skip_unique_parameters', False),
                )

        tracking_info = {
            'quantity': float(quantity)
            if quantity is not None
            else float(item.quantity)
        }

        if location:
            tracking_info['location'] = location

        if item.customer:
            tracking_info['customer'] = item.customer
            tracking_info['customer_name'] = item.customer.name

        if item.consumed_by:
            tracking_info['build_order'] = item.consumed_by

        # Clear out allocation information for the stock item
        item.consumed_by = None
        item.customer = None
        item.belongs_to = None
        item.sales_order = None
        item.location = location

        status = item._resolve_status_kwarg(kwargs)
        item._apply_status_change(status)

        with item.tracking_event(
            tracking_code, user, notes=notes, deltas=tracking_info
        ):
            item.save()

        item.clearAllocations()

        trigger_event(
            StockEvents.ITEM_RETURNED_TO_STOCK,
            id=item.id,
            user_id=user.pk if user else None,
        )

        # Attempt to merge returned item into parent item:
        # - 'merge' parameter is True
        # - The parent location is the same as the current location
        # - The item does not have a serial number

        if (
            merge
            and not item.serialized
            and self.parent
            and item.location == self.parent.location
        ):
            self.parent.merge_stock_items(
                {item},
                user=user,
                location=location,
                notes=notes,
                # If only part of this item is returned, this item retains the test results
                discard_test_results=item is not self,
            )
        else:
            item.save(add_note=False)

    def is_allocated(self):
        """Return True if this StockItem is allocated to a SalesOrder, TransferOrder, or a Build."""
        return self.allocation_count() > 0

    def build_allocation_count(self, **kwargs):
        """Return the total quantity allocated to builds, with optional filters."""
        query = self.allocations.all()

        if filter_allocations := kwargs.get('filter_allocations'):
            query = query.filter(**filter_allocations)

        if exclude_allocations := kwargs.get('exclude_allocations'):
            query = query.exclude(**exclude_allocations)

        query = query.aggregate(q=Coalesce(Sum('quantity'), Decimal(0)))

        total = query['q']

        if total is None:
            total = Decimal(0)

        return total

    def get_sales_order_allocations(self, active=True, **kwargs):
        """Return a queryset for SalesOrderAllocations against this StockItem, with optional filters.

        Arguments:
            active: Filter by 'active' status of the allocation
        """
        query = self.sales_order_allocations.all()

        if filter_allocations := kwargs.get('filter_allocations'):
            query = query.filter(**filter_allocations)

        if exclude_allocations := kwargs.get('exclude_allocations'):
            query = query.exclude(**exclude_allocations)

        if active is True:
            query = query.filter(
                line__order__status__in=SalesOrderStatusGroups.OPEN,
                shipment__shipment_date=None,
            )
        elif active is False:
            query = query.exclude(
                line__order__status__in=SalesOrderStatusGroups.OPEN
            ).exclude(shipment__shipment_date=None)

        return query

    def sales_order_allocation_count(self, active=True, **kwargs):
        """Return the total quantity allocated to SalesOrders."""
        query = self.get_sales_order_allocations(active=active, **kwargs)
        query = query.aggregate(q=Coalesce(Sum('quantity'), Decimal(0)))

        total = query['q']

        if total is None:
            total = Decimal(0)

        return total

    def get_transfer_order_allocations(self, active=True, **kwargs):
        """Return a queryset for TransferOrderAllocations against this StockItem, with optional filters.

        Arguments:
            active: Filter by 'active' status of the allocation
        """
        query = self.transfer_order_allocations.all()

        if filter_allocations := kwargs.get('filter_allocations'):
            query = query.filter(**filter_allocations)

        if exclude_allocations := kwargs.get('exclude_allocations'):
            query = query.exclude(**exclude_allocations)

        if active is True:
            query = query.filter(line__order__status__in=TransferOrderStatusGroups.OPEN)
        elif active is False:
            query = query.exclude(
                line__order__status__in=TransferOrderStatusGroups.OPEN
            )

        return query

    def transfer_order_allocation_count(self, active=True, **kwargs):
        """Return the total quantity allocated to TransferOrders."""
        query = self.get_transfer_order_allocations(active=active, **kwargs)
        query = query.aggregate(q=Coalesce(Sum('quantity'), Decimal(0)))

        total = query['q']

        if total is None:
            total = Decimal(0)

        return total

    def allocation_count(self):
        """Return the total quantity allocated to builds or orders."""
        bo = self.build_allocation_count()
        so = self.sales_order_allocation_count()
        to = self.transfer_order_allocation_count()

        return bo + so + to

    def unallocated_quantity(self):
        """Return the quantity of this StockItem which is *not* allocated."""
        return max(self.quantity - self.allocation_count(), 0)

    @staticmethod
    def bulk_allocation_count(stock_items) -> dict:
        """Bulk-compute the total allocated quantity (builds + sales orders + transfer orders) for a set of StockItem objects.

        Mirrors the per-instance calculation in `allocation_count()`, but resolves the whole
        set in 3 aggregate queries (one per allocation type) rather than one query per
        allocation type *per item* - critical for validating requests which reference many
        stock items at once.

        Returns:
            A {stock_item.pk: total_allocated_quantity} dict. Items with no allocations
            of any kind are omitted (i.e. callers should default missing pks to zero).
        """
        pks = [item.pk for item in stock_items]

        totals = {}

        def _accumulate(queryset, group_field):
            rows = queryset.values(group_field).annotate(
                total=Coalesce(Sum('quantity'), Decimal(0))
            )
            for row in rows:
                pk = row[group_field]
                totals[pk] = totals.get(pk, Decimal(0)) + row['total']

        _accumulate(
            build.models.BuildItem.objects.filter(stock_item__in=pks), 'stock_item'
        )

        _accumulate(
            order.models.SalesOrderAllocation.objects.filter(
                item__in=pks,
                line__order__status__in=SalesOrderStatusGroups.OPEN,
                shipment__shipment_date=None,
            ),
            'item',
        )

        _accumulate(
            order.models.TransferOrderAllocation.objects.filter(
                item__in=pks, line__order__status__in=TransferOrderStatusGroups.OPEN
            ),
            'item',
        )

        return totals

    @staticmethod
    def lock_for_allocation(stock_items) -> dict:
        """Lock a set of StockItem rows, and return the quantity of each available for allocation.

        The rows are locked (SELECT ... FOR UPDATE) in primary key order, so that concurrent
        allocation requests touching an overlapping set of items cannot deadlock. Allocated
        quantities are only read *after* the locks are held, so that any allocation committed
        by a competing transaction (which held the same locks) is taken into account.

        Note: Must be called from within a database transaction,
        and the locks are held until that transaction completes.

        Arguments:
            stock_items: An iterable of StockItem objects

        Returns:
            A {stock_item.pk: unallocated_quantity} dict. Items which no longer exist
            in the database are omitted (callers should treat them as unavailable).
        """
        items = {item.pk: item for item in stock_items if item.pk}

        if not items:
            return {}

        # Note: A pk-only query is used for the lock, as PostgreSQL does not permit
        # FOR UPDATE against the nullable side of an outer join (select_related)
        quantities = dict(
            StockItem.objects
            .select_for_update()
            .filter(pk__in=sorted(items.keys()))
            .order_by('pk')
            .values_list('pk', 'quantity')
        )

        allocated = StockItem.bulk_allocation_count(items.values())

        return {
            pk: max(quantity - allocated.get(pk, Decimal(0)), Decimal(0))
            for pk, quantity in quantities.items()
        }

    def can_delete(self):
        """Can this stock item be deleted?

        It can NOT be deleted under the following circumstances:
        - Has installed stock items
        - Is installed inside another StockItem
        - It has been assigned to a SalesOrder
        - It has been assigned to a BuildOrder
        - It has active allocations against a SalesOrder or TransferOrder
        - It is referenced by a ReturnOrder line item
        """
        if self.installed_item_count() > 0:
            return False

        if self.sales_order is not None:
            return False

        if self.allocations.exists():
            return False

        if self.get_sales_order_allocations(active=True).exists():
            return False

        if self.get_transfer_order_allocations(active=True).exists():
            return False

        return not self.return_order_lines.exists()

    def get_installed_items(self, cascade: bool = False) -> set[StockItem]:
        """Return all stock items which are *installed* in this one!

        Note: This function is recursive, and may result in a number of database hits!

        Args:
            cascade (bool, optional): Include items which are installed in items which are installed in items. Defaults to False.

        Returns:
            set[StockItem]: Sll stock items which are installed
        """
        installed = set()

        items = StockItem.objects.filter(belongs_to=self)

        for item in items:
            # Prevent duplication or recursion
            if item == self or item in installed:
                continue

            installed.add(item)

            if cascade:
                sub_items = item.get_installed_items(cascade=True)

                for sub_item in sub_items:
                    # Prevent recursion
                    if sub_item == self or sub_item in installed:
                        continue

                    installed.add(sub_item)

        return installed

    def installed_item_count(self):
        """Return the number of stock items installed inside this one."""
        return self.installed_parts.count()

    @transaction.atomic
    def installStockItem(
        self,
        other_item,
        quantity,
        user,
        notes,
        build=None,
        skip_unique_parameters=False,
    ):
        """Install another stock item into this stock item.

        Args:
            other_item: The stock item to install into this stock item
            quantity: The quantity of stock to install
            user: The user performing the operation
            notes: Any notes associated with the operation
            build: The BuildOrder to associate with the operation (optional)
            skip_unique_parameters: Refer to splitStock (only applies to a partial quantity)
        """
        # Lock the database row, so concurrent adjustments are serialized
        if not other_item.lock_quantity():
            raise ValidationError(_('Stock item no longer exists'))

        try:
            quantity = Decimal(quantity)
        except (InvalidOperation, TypeError):
            raise ValidationError({'quantity': _('Invalid quantity value')})

        if quantity <= 0:
            raise ValidationError({'quantity': _('Quantity must be greater than zero')})

        # Cannot install more than the available quantity
        # (also ensures the recorded history matches the actual installation)
        quantity = min(quantity, other_item.quantity)

        # If the quantity is less than the stock item, split the stock!
        stock_item = other_item.splitStock(
            quantity, None, user, skip_unique_parameters=skip_unique_parameters
        )

        if stock_item is None:
            stock_item = other_item

        # Assign the other stock item into this one
        stock_item.belongs_to = self

        if build is not None:
            stock_item.consumed_by = build

        stock_item.location = None

        deltas = {'stockitem': self, 'quantity': float(quantity)}

        if build is not None:
            deltas['buildorder'] = build

        # Record the operation against both the installed item and this item (the assembly)
        with (
            stock_item.tracking_event(
                StockHistoryCode.INSTALLED_INTO_ASSEMBLY,
                user,
                notes=notes,
                deltas=deltas,
            ),
            self.tracking_event(
                StockHistoryCode.INSTALLED_CHILD_ITEM,
                user,
                notes=notes,
                deltas={'stockitem': stock_item, 'quantity': float(quantity)},
            ),
        ):
            stock_item.save(add_note=False)

        trigger_event(
            StockEvents.ITEM_INSTALLED_INTO_ASSEMBLY,
            id=stock_item.pk,
            assembly_id=self.pk,
            user_id=user.pk if user else None,
        )

    @transaction.atomic
    def uninstall_into_location(self, location, user, notes):
        """Uninstall this stock item from another item, into a location.

        Args:
            location: The stock location where the item will be moved
            user: The user performing the operation
            notes: Any notes associated with the operation
        """
        # If the stock item is not installed in anything, ignore
        if self.belongs_to is None:
            return False

        if location and location.structural:
            raise ValidationError({
                'location': _('Cannot assign stock to structural location')
            })

        tracking_info = {'stockitem': self.belongs_to, 'quantity': float(self.quantity)}

        # Record the operation against both the parent item and this item
        with (
            self.belongs_to.tracking_event(
                StockHistoryCode.REMOVED_CHILD_ITEM,
                user,
                deltas={'stockitem': self, 'quantity': float(self.quantity)},
                notes=notes,
            ),
            self.tracking_event(
                StockHistoryCode.REMOVED_FROM_ASSEMBLY,
                user,
                notes=notes,
                deltas=tracking_info,
            ),
        ):
            # Mark this stock item as *not* belonging to anyone
            self.belongs_to = None
            self.consumed_by = None
            self.location = location

            self.save()

    def allocate_disassembly_pricing(self, quantity, lines: list) -> list:
        """Allocate the purchase price of this stock item across disassembly lines.

        Automatic cost allocation is only performed if:
        - This stock item has a recorded purchase price
        - None of the provided lines specify an explicit purchase price

        The total cost is apportioned across the lines pro-rata,
        weighted by existing pricing data for each component part.
        If pricing data is not available for *every* line,
        the cost is split evenly across the generated units.

        Args:
            quantity: The number of units of this stock item being disassembled
            lines: A list of dict objects (see the disassemble method)

        Returns:
            The list of lines, with 'purchase_price' values filled in where possible
        """
        if not self.purchase_price:
            return lines

        if any(line.get('purchase_price') is not None for line in lines):
            # Explicit pricing has been provided - do not override
            return lines

        # Calculate a relative pricing "weight" for each line
        weights = []

        for line in lines:
            pricing = line['bom_item'].sub_part.pricing

            price_range = [
                price
                for price in [pricing.overall_min, pricing.overall_max]
                if price is not None
            ]

            weight = None

            if price_range:
                mid = sum(price_range[1:], price_range[0]) / len(price_range)

                if mid.amount > 0:
                    weight = Decimal(mid.amount) * Decimal(line['quantity'])

            weights.append(weight)

        if any(weight is None for weight in weights):
            # Insufficient pricing data - fall back to an even (per unit) split
            weights = [Decimal(line['quantity']) for line in lines]

        total_weight = sum(weights)

        if total_weight <= 0:
            return lines

        # Total cost of the disassembled units
        total_cost = self.purchase_price * quantity

        for line, weight in zip(lines, weights, strict=True):
            line_quantity = Decimal(line['quantity'])

            if line_quantity > 0:
                if weight is None:
                    # Fallback to an even split
                    line['purchase_price'] = total_cost / len(lines) / line_quantity
                else:
                    line['purchase_price'] = (
                        total_cost * (weight / total_weight) / line_quantity
                    )

        return lines

    @transaction.atomic
    def disassemble(
        self, quantity, lines: list, user, location=None, notes: str = ''
    ) -> list[StockItem]:
        """Disassemble this stock item into its component parts.

        The provided BOM lines determine which component parts are "broken out"
        of this stock item. A new stock item is created for each line,
        and the quantity of this item is reduced accordingly.

        Args:
            quantity: The number of units of this stock item to disassemble
            lines: A list of dict objects, each containing:
                bom_item: The BomItem instance defining the component to break out
                quantity: The total quantity of the component to create
                location: Optional destination StockLocation for the component
                status: Optional StockStatus code for the component (default: OK)
                purchase_price: Optional unit purchase price for the component
            user: The user performing the operation
            location: Default destination location for the generated components
            notes: Optional transaction notes

        Returns:
            A list of the component StockItem objects (created or uninstalled)

        Note:
            This stock item is *retained* (with reduced quantity) even if the
            quantity reaches zero, to preserve traceability of the disassembly.

        Note:
            Any stock items which are *installed* within this stock item are
            broken out (uninstalled) as part of the disassembly operation,
            rather than creating new stock items for them.

        Note:
            Traceability data is passed down from this stock item to the
            generated components: the batch code and source purchase order
            are copied across, while any source build order is recorded
            in the stock tracking history of each component.
        """
        try:
            quantity = Decimal(quantity)
        except (InvalidOperation, ValueError):
            raise ValidationError({'quantity': _('Invalid quantity provided')})

        if quantity <= 0:
            raise ValidationError({'quantity': _('Quantity must be greater than zero')})

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            raise ValidationError(_('Stock item no longer exists'))

        if quantity > self.quantity:
            raise ValidationError({
                'quantity': _('Quantity must not exceed available stock quantity')
            })

        if self.serialized and quantity != self.quantity:
            raise ValidationError({
                'quantity': _(
                    'Serialized stock item must be disassembled in its entirety'
                )
            })

        if len(lines) == 0:
            raise ValidationError(_('No BOM lines provided'))

        # Any items installed within this stock item *must* be broken out,
        # which requires that the entire quantity is disassembled
        installed_items = list(self.installed_parts.all())

        if len(installed_items) > 0 and quantity != self.quantity:
            raise ValidationError({
                'quantity': _(
                    'Stock item with installed items must be disassembled in its entirety'
                )
            })

        # Cache the custom status options for the StockItem model
        custom_status_values = StockItem.STATUS_CLASS.custom_values()

        items = []

        # Match installed items against the provided BOM lines,
        # so that the correct location and status values can be applied
        line_map = {}

        for line in lines:
            for part in line['bom_item'].get_valid_parts_for_allocation():
                line_map.setdefault(part.pk, line)

        for installed_item in installed_items:
            line = line_map.get(installed_item.part.pk)

            destination = (
                (line.get('location') if line else None) or location or self.location
            )

            if line:
                # The uninstalled quantity reduces the quantity of new items
                # to be created against the matching BOM line
                line['quantity'] = max(
                    Decimal(0), Decimal(line['quantity']) - installed_item.quantity
                )

                if status := line.get('status'):
                    installed_item.set_status(
                        status, custom_values=custom_status_values
                    )

            # Break the installed item out into the destination location
            # Note: this also saves any status change applied above
            installed_item.uninstall_into_location(destination, user, notes)

            items.append(installed_item)

        # Allocate pricing data across the generated components.
        # Note: Deliberately performed *after* the installed items are uninstalled,
        # so that the cost is only spread across newly created stock items
        lines = self.allocate_disassembly_pricing(quantity, lines)

        for line in lines:
            bom_item = line['bom_item']
            line_quantity = Decimal(line['quantity'])

            if line_quantity <= 0:
                continue

            destination = line.get('location') or location or self.location

            new_item = StockItem(
                part=bom_item.sub_part,
                quantity=line_quantity,
                location=destination,
                parent=self,
                batch=self.batch,
                purchase_order=self.purchase_order,
                purchase_price=line.get('purchase_price', None),
            )

            if status := line.get('status'):
                new_item.set_status(status, custom_values=custom_status_values)

            deltas = {'stockitem': self, 'quantity': float(line_quantity)}

            # Record traceability links against the disassembled assembly
            if self.build:
                deltas['buildorder'] = self.build

            if self.purchase_order:
                deltas['purchaseorder'] = self.purchase_order

            # Ensure the tree structure is observed
            with new_item.tracking_event(
                StockHistoryCode.CREATED_FROM_DISASSEMBLY,
                user,
                notes=notes,
                deltas=deltas,
            ):
                new_item.save(add_note=False)

            items.append(new_item)

        # Consume this stock item.
        # Note: the item is deliberately retained (not deleted) at zero quantity,
        # to preserve the disassembly history
        if self.serialized:
            # A serialized item cannot be reduced to zero quantity,
            # so instead it is marked as "destroyed"
            deltas = {
                'removed': float(quantity),
                'status': StockStatus.DESTROYED.value,
                'old_status': self.status,
            }

            self.set_status(StockStatus.DESTROYED.value)
        else:
            deltas = {
                'removed': float(quantity),
                'quantity': float(self.quantity - quantity),
            }

            self.quantity = self.quantity - quantity

        with self.tracking_event(
            StockHistoryCode.DISASSEMBLED, user, notes=notes, deltas=deltas
        ):
            self.save(add_note=False)

        trigger_event(
            StockEvents.ITEM_DISASSEMBLED, id=self.pk, user_id=user.pk if user else None
        )

        return items

    @property
    def child_count(self):
        """Return the number of 'child' items associated with this StockItem.

        A child item is one which has been split from this one.
        """
        return self.children.count()

    def is_in_stock(
        self,
        check_status: bool = True,
        check_quantity: bool = True,
        check_in_production: bool = True,
    ) -> bool:
        """Return True if this StockItem is "in stock".

        Arguments:
            check_status: If True, check the status of the StockItem. Defaults to True.
            check_quantity: If True, check the quantity of the StockItem. Defaults to True.
            check_in_production: If True, check if the item is in production. Defaults to True.
        """
        if check_status and self.status not in StockStatusGroups.AVAILABLE_CODES:
            return False

        if check_status and self.location and self.location.exclude_from_stock:
            return False

        if check_quantity and self.quantity <= 0:
            return False

        if check_in_production and self.is_building:
            return False

        return all([
            self.sales_order is None,  # Not assigned to a SalesOrder
            self.belongs_to is None,  # Not installed inside another StockItem
            self.customer is None,  # Not assigned to a customer
            self.consumed_by is None,  # Not consumed by a build
        ])

    @property
    def in_stock(self) -> bool:
        """Returns True if this item is in stock.

        See also: StockItem.IN_STOCK_FILTER for the db optimized version of this check.
        """
        return self.is_in_stock(check_status=True)

    @property
    def can_adjust_location(self):
        """Returns True if the stock location can be "adjusted" for this part.

        Cannot be adjusted if:
        - Has been delivered to a customer
        - Has been installed inside another StockItem
        """
        if self.customer is not None:
            return False

        if self.belongs_to is not None:
            return False

        return self.sales_order is None

    def _tracking_deltas(self, deltas: dict | None, kwargs: dict) -> dict:
        """Return the deltas for a tracking event, including any information provided via kwargs.

        Model references (see model_reference_fields) may be provided as kwargs,
        and are retained as model instances (recorded as references in the audit log).
        """
        deltas = dict(deltas or {})

        for field in StockItem.model_reference_fields():
            if (instance := kwargs.pop(field, None)) is not None:
                deltas.setdefault(field, instance)

        # Quantity specified?
        if quantity := kwargs.get('quantity'):
            deltas['quantity'] = float(quantity)

        return deltas

    def _audit_deltas(self, deltas: dict) -> dict:
        """Return the deltas to record in the audit log for a tracking event."""
        return {
            key: value
            for key, value in deltas.items()
            if key not in self.AUDIT_IGNORE_DELTAS
        }

    @staticmethod
    def _is_empty_tracking_event(entry_type: int, deltas: dict, notes: str) -> bool:
        """Return True if the tracking event contains no information, and should not be recorded."""
        return (
            entry_type == StockHistoryCode.STOCK_UPDATE
            and len(deltas) == 0
            and not notes
        )

    @contextmanager
    def tracking_event(
        self,
        entry_type: int,
        user: User | None = None,
        deltas: dict | None = None,
        notes: str = '',
        **kwargs,
    ):
        """Record a stock tracking event against this StockItem.

        - Changes to this item which are saved within the context are recorded
          in the audit log as part of this event (as a single entry)
        - If this item is not saved (or not changed) within the context,
          an entry for the event is recorded when the context exits
        - If an event is already pending for this item (e.g. save() is called within a
          stock operation), the outer event takes precedence in the audit log

        Arguments:
            entry_type: Code describing the "type" of historical action (see StockHistoryCode)
            user: The user performing this action
            deltas: Additional information about the event (model references may be provided as instances)
            notes: Notes associated with the event
            **kwargs: Model references (see model_reference_fields) and quantity
        """
        from audit.context import has_pending_event
        from audit.helpers import audit_event

        deltas = self._tracking_deltas(deltas, kwargs)

        if self._is_empty_tracking_event(entry_type, deltas, notes):
            yield
            return

        if has_pending_event(self):
            event = nullcontext()
        else:
            event = audit_event(
                self,
                entry_type,
                notes=notes,
                deltas=self._audit_deltas(deltas),
                actor=user,
            )

        with event:
            yield

    def add_tracking_entry(
        self,
        entry_type: int,
        user: User | None,
        deltas: dict | None = None,
        notes: str = '',
        **kwargs,
    ) -> None:
        """Record a stock tracking event for this StockItem (in the audit log).

        Note: This records the event immediately, and must not be called after saving
        changes to this item as part of the same operation (which would record
        two separate audit entries) - use tracking_event() around the save instead.

        Args:
            entry_type (int): Code describing the "type" of historical action (see StockHistoryCode)
            user (User): The user performing this action
            deltas (dict, optional): Additional information about the event. Defaults to None.
            notes (str, optional): Notes associated with the event. Defaults to ''.
            **kwargs: Model references (see model_reference_fields) and quantity
        """
        from audit.context import has_pending_event
        from audit.helpers import log_event

        deltas = self._tracking_deltas(deltas, kwargs)

        if self._is_empty_tracking_event(entry_type, deltas, notes):
            return

        if not has_pending_event(self):
            log_event(
                self,
                entry_type,
                notes=notes,
                deltas=self._audit_deltas(deltas),
                actor=user,
            )

    @transaction.atomic
    def serializeStock(
        self,
        quantity: int,
        serials: list[str],
        user: User | None = None,
        notes: str | None = '',
        location: StockLocation | None = None,
        skip_unique_parameters: bool = False,
    ):
        """Split this stock item into unique serial numbers.

        - Quantity can be less than or equal to the quantity of the stock item
        - Number of serial numbers must match the quantity
        - Provided serial numbers must not already be in use
        - The stock item must not have any 'unique' parameters, unless these are skipped

        Arguments:
            quantity: Number of items to serialize (integer)
            serials: List of serial numbers
            user: User object associated with action
            notes: Optional notes for tracking
            location: If specified, serialized items will be placed in the given location
            skip_unique_parameters: If True, 'unique' parameters are not copied to the new items.
                Otherwise, any 'unique' parameters prevent the item from being serialized.

        Returns:
            List of newly created StockItem objects, each with a unique serial number.
        """
        # Cannot serialize stock that is already serialized!
        if self.serialized:
            return None

        if not self.part.trackable:
            raise ValidationError({'part': _('Part is not set as trackable')})

        # Quantity must be a valid integer value
        try:
            quantity = int(quantity)
        except ValueError:
            raise ValidationError({'quantity': _('Quantity must be integer')})

        if quantity <= 0:
            raise ValidationError({'quantity': _('Quantity must be greater than zero')})

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            raise ValidationError(_('Stock item no longer exists'))

        if quantity > self.quantity:
            raise ValidationError({
                'quantity': _(
                    f'Quantity must not exceed available stock quantity ({self.quantity})'
                )
            })

        if type(serials) not in [list, tuple]:
            raise ValidationError({
                'serial_numbers': _('Serial numbers must be provided as a list')
            })

        if quantity != len(serials):
            raise ValidationError({
                'quantity': _('Quantity does not match serial numbers')
            })

        # Parameters are copied to each new item, which is not possible for 'unique' parameters
        if not skip_unique_parameters:
            self.check_parameters_copyable([self])

        # Test if each of the serial numbers are valid
        existing = self.part.find_conflicting_serial_numbers(serials)

        if len(existing) > 0:
            msg = _('The following serial numbers already exist or are invalid')
            msg += ' : '
            msg += ','.join([str(x) for x in existing])
            raise ValidationError({'serial_numbers': msg})

        # Serialize this StockItem
        data = dict(StockItem.objects.filter(pk=self.pk).values()[0])

        if location:
            if location.structural:
                raise ValidationError({
                    'location': _('Cannot assign stock to structural location')
                })

            data['location_id'] = location.pk

        # Set the parent ID correctly
        data['parent'] = self

        # Generate a new serial number for each item
        items = StockItem._create_serial_numbers(
            serials,
            tracking=lambda item: {
                'entry_type': StockHistoryCode.SPLIT_FROM_PARENT,
                'user': user,
                'notes': notes,
                'quantity': 1,
            },
            **data,
        )

        # Check (once) whether there are any test results to copy across, rather
        # than re-querying an identical (and usually empty) result set per item
        has_test_results = self.test_results.exists()

        # Copy any test results from this item to the new items
        if has_test_results:
            for item in items:
                item.copyTestResultsFrom(self)

        # Copy any parameters from this item to the new items
        StockItem.bulk_copy_parameters([(self, item) for item in items])

        # Remove the equivalent number of items
        self.take_stock(
            quantity, user, code=StockHistoryCode.STOCK_SERIALIZED, notes=notes
        )

        return items

    @transaction.atomic
    def copyTestResultsFrom(self, other: StockItem, filters: dict | None = None):
        """Copy all test results from another StockItem."""
        # Set default - see B006

        results = other.test_results.all()

        if filters:
            results = results.filter(**filters)

        results_to_create = []

        for result in list(results):
            # Create a copy of the test result by nulling-out the pk
            result.pk = None
            result.stock_item = self
            results_to_create.append(result)

        StockItemTestResult.objects.bulk_create(results_to_create, batch_size=250)

    @staticmethod
    @transaction.atomic
    def bulk_copy_test_results(items: list[tuple]) -> None:
        """Copy test results between multiple stock item pairs.

        Arguments:
            items: A list of (source, target) StockItem instances
        """
        if not items:
            return

        source_results = {}

        for result in StockItemTestResult.objects.filter(
            stock_item__in={source.pk for source, _target in items}
        ).order_by('pk'):
            source_results.setdefault(result.stock_item_id, []).append(result)

        results_to_create = []

        for source, target in items:
            for result in source_results.get(source.pk, []):
                new_result = copy.copy(result)
                new_result._state = ModelState()
                new_result.pk = None
                new_result.stock_item = target
                results_to_create.append(new_result)

        StockItemTestResult.objects.bulk_create(results_to_create, batch_size=250)

    def add_test_result(self, create_template=True, **kwargs):
        """Helper function to add a new StockItemTestResult.

        The main purpose of this function is to allow lookup of the template,
        based on the provided test name.

        If no template is found, a new one is created (if create_template=True).

        Args:
            create_template: If True, create a new template if it does not exist

        kwargs:
            template: The ID of the associated PartTestTemplate
            test_name: The name of the test (if the template is not provided)
            result: The result of the test
            value: The value of the test
            user: The user who performed the test
            notes: Any notes associated with the test
        """
        template = kwargs.get('template')
        test_name = kwargs.pop('test_name', None)

        test_key = InvenTree.helpers.generateTestKey(test_name)

        if template is None and test_name is not None:
            # Attempt to find a matching template

            ancestors = self.part.get_ancestors(include_self=True)

            template = PartModels.PartTestTemplate.objects.filter(
                part__tree_id=self.part.tree_id, part__in=ancestors, key=test_key
            ).first()

            if template is None:
                if create_template:
                    template = PartModels.PartTestTemplate.objects.create(
                        part=self.part, test_name=test_name
                    )
                else:
                    raise ValidationError({
                        'template': _('Test template does not exist')
                    })

        kwargs['template'] = template
        kwargs['stock_item'] = self

        return StockItemTestResult.objects.create(**kwargs)

    def can_merge(self, other=None, raise_error=False, **kwargs):
        """Check if this stock item can be merged into another stock item.

        Arguments:
            other: The other stock item to check against (optional)
            raise_error: If True, raise a ValidationError if the items cannot be merged

        kwargs:
            allow_mismatched_suppliers: Allow items with different supplier parts
            allow_mismatched_status: Allow items with different status codes
            allow_mismatched_parameters: Allow items with conflicting parameter values
        """
        allow_mismatched_suppliers = kwargs.get('allow_mismatched_suppliers', False)

        allow_mismatched_status = kwargs.get('allow_mismatched_status', False)

        allow_mismatched_parameters = kwargs.get('allow_mismatched_parameters', False)

        try:
            # Generic checks (do not rely on the 'other' part)
            if self.sales_order:
                raise ValidationError(
                    _('Stock item has been assigned to a sales order')
                )

            if self.belongs_to:
                raise ValidationError(_('Stock item is installed in another item'))

            if self.installed_item_count() > 0:
                raise ValidationError(_('Stock item contains other items'))

            if self.customer:
                raise ValidationError(_('Stock item has been assigned to a customer'))

            if self.is_building:
                raise ValidationError(_('Stock item is currently in production'))

            if self.serialized:
                raise ValidationError(_('Serialized stock cannot be merged'))

            if other:
                # Specific checks (rely on the 'other' part)

                # Prevent stock item being merged with itself
                if self == other:
                    raise ValidationError(_('Duplicate stock items'))

                # Base part must match
                if self.part != other.part:
                    raise ValidationError(_('Stock items must refer to the same part'))

                # Check if supplier part references match
                if (
                    self.supplier_part != other.supplier_part
                    and not allow_mismatched_suppliers
                ):
                    raise ValidationError(
                        _('Stock items must refer to the same supplier part')
                    )

                # Check if stock status codes match
                if self.status != other.status and not allow_mismatched_status:
                    raise ValidationError(_('Stock status codes must match'))

                # Check for conflicting parameter values
                if not allow_mismatched_parameters:
                    StockItem.check_parameter_conflicts([self, other])

        except ValidationError as e:
            if raise_error:
                raise e
            else:
                return False

        return True

    @staticmethod
    def _get_merge_parameters(items: list) -> dict:
        """Return the parameters of the provided stock items, grouped by template.

        Returns:
            A dict of {template_id: [parameters]}, where the parameters
            are sorted by the order in which the stock items are provided
        """
        order = {item.pk: idx for idx, item in enumerate(items)}

        parameters = common.models.Parameter.objects.filter(
            model_type=StockItem.get_content_type(), model_id__in=order.keys()
        ).select_related('template')

        groups = {}

        for parameter in sorted(parameters, key=lambda p: order[p.model_id]):
            groups.setdefault(parameter.template_id, []).append(parameter)

        return groups

    @staticmethod
    def check_parameter_conflicts(items: list) -> None:
        """Check that merging the provided stock items would not discard parameter values.

        A conflict exists if any two items have different values for the same parameter.
        All items must be considered together, as two items may conflict with each other
        without either of them conflicting with the item they are merged into.

        Raises:
            ValidationError: If there are any conflicting parameters
        """
        conflicts = sorted(
            group[0].template.name
            for group in StockItem._get_merge_parameters(items).values()
            if any(not group[0].has_same_value(other) for other in group[1:])
        )

        if conflicts:
            raise ValidationError(
                _('Stock items have conflicting parameters')
                + ': '
                + ', '.join(conflicts)
            )

    def _merge_parameters_from(self, other_items: list) -> None:
        """Take any parameters which this item does not have from the provided items.

        - Existing parameters of this item are never changed
        - If multiple items provide the same parameter, the first item takes precedence

        The other items are about to be deleted, so parameters are moved (not copied).
        This also retains the value of any parameter with a uniqueness requirement.
        """
        from audit.helpers import audited_bulk_update

        parameters = []

        for group in self._get_merge_parameters([self, *other_items]).values():
            parameter = group[0]

            if parameter.model_id != self.pk:
                parameter.content_object = self
                parameters.append(parameter)

        if parameters:
            audited_bulk_update(common.models.Parameter, parameters, ['model_id'])

    def check_discarded_test_results(self, other_items) -> None:
        """Check that merging other items into this one would not discard any test results.

        Test results are not transferred when stock items are merged,
        so any results recorded against the other items are deleted with those items.

        Results which are identical to a result recorded against this item are ignored,
        e.g. where the results were copied when a stock item was split.

        Arguments:
            other_items: The StockItem instances which would be merged into this item

        Raises:
            ValidationError: If any test results would be discarded
        """
        results = list(
            StockItemTestResult.objects.filter(
                stock_item__in=[self.pk, *(item.pk for item in other_items)]
            ).select_related('template')
        )

        if all(result.stock_item_id == self.pk for result in results):
            return

        fields = [
            field.attname
            for field in StockItemTestResult._meta.concrete_fields
            if field.name not in ['id', 'stock_item', 'metadata']
        ]

        def key(result):
            """Return the recorded data for the provided test result."""
            return tuple(str(getattr(result, field)) for field in fields)

        retained = {
            key(result) for result in results if result.stock_item_id == self.pk
        }

        discarded = {
            result.test_name
            for result in results
            if result.stock_item_id != self.pk and key(result) not in retained
        }

        if discarded:
            raise ValidationError({
                'discard_test_results': _('Test results would be discarded')
                + ': '
                + ', '.join(sorted(discarded))
            })

    def find_merge_target(self, location, status=None, discard_test_results=False):
        """Find an existing stock item at location that can absorb this item.

        Arguments:
            location: The destination StockLocation
            status: Optional status which will be applied to this item as part of the move.
                If provided, the merge target must match this status (rather than the current status)
            discard_test_results: If True, ignore any test results recorded against this item.
                Otherwise, this item can only be merged if no test results would be discarded
        """
        if location is None:
            return None

        # This item must itself be in a state which allows merging
        # (e.g. not serialized, in production, installed, or assigned to an order / customer)
        if not self.can_merge():
            return None

        # Compare candidates against the status this item will have *after* the move
        incoming = self

        if status and not self.compare_status(status, exact=True):
            incoming = copy.copy(self)

            if not incoming.set_status(status):
                return None

        candidates = list(
            StockItem.objects
            .filter(part=self.part, location=location)
            .exclude(pk=self.pk)
            .order_by('pk')
        )

        if not candidates:
            return None

        if self.batch:
            batch_matches = [c for c in candidates if c.batch == self.batch]
            search_order = batch_matches + [
                c for c in candidates if c not in batch_matches
            ]
        else:
            search_order = candidates

        check_test_results = not discard_test_results and self.test_results.exists()

        for target in search_order:
            if not target.can_merge(other=incoming, raise_error=False):
                continue

            if check_test_results:
                try:
                    target.check_discarded_test_results([self])
                except ValidationError:
                    continue

            return target

        return None

    @transaction.atomic
    def merge_stock_items(self, other_items, raise_error=False, **kwargs):
        """Merge another stock item into this one; the two become one!

        *This* stock item subsumes the other, which is essentially deleted:

        - The quantity of this StockItem is increased
        - Tracking history for the *other* item is deleted
        - Any allocations (build order, sales order) are moved to this StockItem
        - Any parameters which this StockItem does not have are moved to this StockItem
        - Any attachments are moved to this StockItem

        If the items have conflicting parameters, the merge is refused,
        unless 'allow_mismatched_parameters' is set. In that case, this StockItem retains
        its own values, and the conflicting values are lost with the deleted items.

        If any test results recorded against the other items would be lost, the merge is
        refused, unless 'discard_test_results' is set.
        """
        if isinstance(other_items, StockItem):
            other_items = [other_items]

        if len(other_items) == 0:
            return

        # Lock all database rows (in pk order, to avoid deadlocks between
        # concurrent merges) and refresh the quantity of each item
        items_to_merge = sorted([self, *other_items], key=lambda item: item.pk)

        locked_quantities = dict(
            StockItem.objects
            .select_for_update()
            .filter(pk__in=[item.pk for item in items_to_merge])
            .values_list('pk', 'quantity')
        )

        for item in items_to_merge:
            if item.pk not in locked_quantities:
                if raise_error:
                    raise ValidationError(_('Stock item no longer exists'))

                logger.warning(
                    'Stock item <%s> no longer exists - merge cancelled', item.pk
                )
                return

            item.quantity = locked_quantities[item.pk]

        user = kwargs.get('user')
        location = kwargs.get('location', self.location)
        notes = kwargs.get('notes') or ''

        # Any references to other items (e.g. the merged item) must be recorded
        # *before* the merged items are deleted below
        from audit.helpers import serialize_deltas

        transfer_deltas = serialize_deltas(kwargs.pop('transfer_deltas', None) or {})

        parent_id = self.parent.pk if self.parent else None

        # Keep track of pricing data for the merged data
        pricing_data = []

        if self.purchase_price:
            pricing_data.append([self.purchase_price, self.quantity])

        # Conflicting parameters are checked across *all* items (below)
        merge_options = {**kwargs, 'allow_mismatched_parameters': True}

        for other in other_items:
            # Check the merge in both directions, so that the generic state checks
            # (serialized, in production, installed, assigned to an order / customer)
            # are applied to the incoming items as well as this one
            if not self.can_merge(
                other, raise_error=raise_error, **merge_options
            ) or not other.can_merge(self, raise_error=raise_error, **merge_options):
                logger.warning(
                    'Stock item <%s> could not be merged into <%s>', other.pk, self.pk
                )
                return

        if not kwargs.get('allow_mismatched_parameters'):
            try:
                StockItem.check_parameter_conflicts([self, *other_items])
            except ValidationError:
                if raise_error:
                    raise

                logger.warning(
                    'Stock items could not be merged into <%s> - conflicting parameters',
                    self.pk,
                )
                return

        if not kwargs.get('discard_test_results'):
            try:
                self.check_discarded_test_results(other_items)
            except ValidationError:
                if raise_error:
                    raise

                logger.warning(
                    'Stock items could not be merged into <%s> - test results would be discarded',
                    self.pk,
                )
                return

        # Must be performed before the other items are deleted
        self._merge_parameters_from(other_items)
        self.move_attachments_from(other_items)

        merged_quantity = Decimal(0)

        for other in other_items:
            merged_quantity += other.quantity
            self.quantity += other.quantity

            if other.purchase_price:
                # Only add pricing data if it is available
                pricing_data.append([other.purchase_price, other.quantity])

            # Any "build order allocations" for the other item must be assigned to this one
            for allocation in other.allocations.all():
                allocation.stock_item = self
                allocation.save()

            # Any "sales order allocations" for the other item must be assigned to this one
            for allocation in other.sales_order_allocations.all():
                allocation.stock_item = self
                allocation.save()

            # Prevent atomicity issues when we are merging our own "parent" part in
            if parent_id and parent_id == other.pk:
                self.parent = None
                self.save()

            other.delete()

        tracking_deltas = {
            'quantity': float(self.quantity),
            'added': float(merged_quantity),
        }

        self._apply_model_reference_fields(kwargs, tracking_deltas)

        if transfer_deltas:
            tracking_deltas.update(transfer_deltas)

        # Update the location of the item
        self.location = location

        # Update the unit price - calculate weighted average of available pricing data
        if len(pricing_data) > 0:
            unit_price, quantity = pricing_data[0]

            # Use the first currency as the base currency
            base_currency = unit_price.currency

            total_price = unit_price * quantity

            for price, qty in pricing_data[1:]:
                # Attempt to convert the price to the base currency
                try:
                    price = convert_money(price, base_currency)
                    total_price += price * qty
                    quantity += qty
                except Exception:
                    # Skip this entry, cannot convert to base currency
                    continue

            if quantity > 0:
                self.purchase_price = total_price / quantity

        with self.tracking_event(
            StockHistoryCode.MERGED_STOCK_ITEMS,
            user,
            quantity=self.quantity,
            notes=notes,
            deltas=tracking_deltas,
        ):
            self.save()

    @transaction.atomic
    def splitStock(self, quantity, location=None, user=None, **kwargs):
        """Split this stock item into two items, in the same location.

        Stock tracking notes for this StockItem will be duplicated,
        and added to the new StockItem.

        Args:
            quantity: Number of stock items to remove from this entity, and pass to the next
            location: Where to move the new StockItem to
            user: User performing the action

        kwargs:
            notes: Optional notes for tracking
            batch: If provided, override the batch (default = existing batch)
            status: If provided, override the status (default = existing status)
            packaging: If provided, override the packaging (default = existing packaging)
            allow_production: If True, allow splitting of stock which is in production (default = False)
            record_tracking: If False, skip tracking entries (for merge-on-transfer)
            split_transfer_deltas: Optional dict to receive split tracking deltas
            copy_test_results: If True, copy test results from this item to the new one (default = True)
            skip_unique_parameters: If True, 'unique' parameters are not copied, and remain with this item.
                Otherwise, any 'unique' parameters prevent the item from being split (default = False)

        Returns:
            The new StockItem object, or None if no split occurred (e.g. invalid
            quantity, or this item is serialized)

        Raises:
            ValidationError: If the stock item cannot be split

        - The provided quantity will be subtracted from this item and given to the new one.
        - The new item will have a different StockItem ID, while this will remain the same.
        """
        # Do not split a serialized part
        if self.serialized:
            return None

        # Run initial checks to test if the stock item can actually be "split"
        allow_production = kwargs.get('allow_production', False)
        record_tracking = kwargs.pop('record_tracking', True)
        split_transfer_deltas = kwargs.pop('split_transfer_deltas', None)

        # Cannot split a stock item which is in production
        if self.is_building and not allow_production:
            raise ValidationError(_('Stock item is currently in production'))

        try:
            # Exit early if the provided quantity is invalid
            quantity = Decimal(quantity)
        except (InvalidOperation, ValueError):
            logger.error(
                'StockItem<%s>.split_stock - invalid quantity (%s)', self.pk, quantity
            )
            InvenTree.exceptions.log_error('StockItem.split_stock')
            return None

        # Doesn't make sense for a zero quantity
        if quantity <= 0:
            return None

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            return None

        # Also doesn't make sense to split the full amount
        if quantity >= self.quantity:
            return None

        # Parameters are copied to the new item, which is not possible for 'unique' parameters
        if not kwargs.get('skip_unique_parameters'):
            self.check_parameters_copyable([self])

        # Create a new StockItem object, duplicating relevant fields
        # Nullify the PK so a new record is created
        new_stock = StockItem.objects.get(pk=self.pk)
        new_stock.pk = None
        new_stock.quantity = quantity
        new_stock.location = location or self.location

        # Update the new stock item to ensure the tree structure is observed
        new_stock.parent = self

        # Create 'deltas' dict to record changes for tracking
        deltas = {'stockitem': self}

        new_stock._apply_model_reference_fields(kwargs, deltas)

        # Resolve any status override *before* applying optional transfer fields,
        # so that the split item is created with the parent's original status and
        # any status transition is recorded as a standard UPDATE entry afterwards
        status = new_stock._resolve_status_kwarg(kwargs)
        status_changed = bool(status) and not new_stock.compare_status(
            status, exact=True
        )

        # Optional fields which can be supplied in a 'move' call
        new_stock._apply_optional_transfer_fields(kwargs, deltas)

        notes = kwargs.get('notes', '')

        if record_tracking:
            # Record a stock tracking event for the newly created item
            event = new_stock.tracking_event(
                StockHistoryCode.SPLIT_FROM_PARENT,
                user,
                quantity=quantity,
                notes=notes,
                deltas=deltas,
            )
        else:
            event = nullcontext()

        with event:
            new_stock.save(add_note=False)

        if status_changed and new_stock.set_status(status):
            from audit.helpers import audit_event

            with audit_event(new_stock, None, notes=notes, actor=user):
                new_stock.save(add_note=False)

        if split_transfer_deltas is not None:
            split_transfer_deltas.clear()
            split_transfer_deltas.update(deltas)

            if location:
                split_transfer_deltas['location'] = location

        # Copy the test results of this part to the new one
        if kwargs.get('copy_test_results', True):
            new_stock.copyTestResultsFrom(self)

        # Copy the parameters of this item to the new one
        StockItem.bulk_copy_parameters([(self, new_stock)])

        # Remove the specified quantity from THIS stock item
        self.take_stock(
            quantity,
            user,
            code=StockHistoryCode.SPLIT_CHILD_ITEM,
            notes=kwargs.get('notes', ''),
            location=location,
            stockitem=new_stock,
            record_tracking=record_tracking,
        )

        # Attempt to reload the new item from the database
        try:
            new_stock.refresh_from_db()
        except Exception:
            pass

        trigger_event(
            StockEvents.ITEM_SPLIT,
            id=new_stock.id,
            parent=self.id,
            user_id=user.pk if user else None,
        )

        # Return a copy of the "new" stock item
        return new_stock

    @classmethod
    def optional_transfer_fields(cls):
        """Returns a list of optional fields for a stock transfer."""
        return ['batch', 'status', 'packaging']

    @classmethod
    def model_reference_fields(cls):
        """Returns a list of optional 'reference' fields for a stock adjustment.

        If present, the referenced model is recorded (by pk) in the tracking deltas,
        linking the resulting tracking entry back to the order which triggered it.
        """
        return [
            'stockitem',
            'stockitemlocation',
            'transferorder',
            'purchaseorder',
            'salesorder',
            'returnorder',
            'buildorder',
        ]

    def _apply_model_reference_fields(self, kwargs: dict, deltas: dict) -> None:
        """Pop any model reference kwargs (see model_reference_fields) and record them in deltas.

        Model instances are retained - these are recorded as references in the audit log.
        """
        for field in StockItem.model_reference_fields():
            instance = deltas.pop(field, None) or kwargs.pop(field, None)

            if instance is not None:
                deltas[field] = instance

    def _resolve_status_kwarg(self, kwargs: dict):
        """Pop a status value from kwargs, preferring 'status' over 'status_custom_key'.

        Returns:
            The resolved status value, or None if neither key was provided (or truthy)
        """
        return kwargs.pop('status', None) or kwargs.pop('status_custom_key', None)

    def _apply_status_change(self, status) -> bool:
        """Apply a status change to this StockItem if it differs from the current status.

        Args:
            status: The new status value (may be a custom status key)

        Returns:
            True if the status was changed, False otherwise.
        """
        if not status or self.compare_status(status, exact=True):
            return False

        return self.set_status(status)

    def _apply_optional_transfer_fields(self, kwargs: dict, deltas: dict) -> None:
        """Apply optional transfer fields (see optional_transfer_fields) from kwargs."""
        for field in StockItem.optional_transfer_fields():
            if field in kwargs:
                setattr(self, field, kwargs[field])

                # Model instances are retained (recorded as references in the audit log)
                deltas[field] = kwargs[field]

    @transaction.atomic
    def move(self, location, notes, user, **kwargs):
        """Move part to a new location.

        If less than the available quantity is to be moved,
        a new StockItem is created, with the defined quantity,
        and that new StockItem is moved.
        The quantity is also subtracted from the existing StockItem.

        Args:
            location: Destination location (cannot be null)
            notes: User notes
            user: Who is performing the move

        kwargs:
            quantity: If provided, override the quantity (default = total stock quantity)
            batch: If provided, override the batch (default = existing batch)
            status: If provided, override the status (default = existing status)
            packaging: If provided, override the packaging (default = existing packaging)
            skip_unique_parameters: Refer to splitStock (only applies to a partial move)
        """
        current_location = self.location

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            return False

        try:
            quantity = Decimal(kwargs.pop('quantity', self.quantity))
        except InvalidOperation:
            return False

        allow_out_of_stock_transfer = get_global_setting(
            'STOCK_ALLOW_OUT_OF_STOCK_TRANSFER', backup_value=False, cache=False
        )

        if not allow_out_of_stock_transfer and not self.is_in_stock(
            check_status=False, check_in_production=False
        ):
            raise ValidationError(_('StockItem cannot be moved as it is not in stock'))

        if quantity <= 0:
            return False

        if location is None:
            return False

        # Test for a partial movement
        if quantity < self.quantity:
            # We need to split the stock!

            kwargs['notes'] = notes

            # Split the existing StockItem in two
            new_stock = self.splitStock(
                quantity, location, user, allow_production=True, **kwargs
            )

            return new_stock is not None

        # Requesting more than the available quantity moves the entire item,
        # so record the quantity which is actually moved
        quantity = min(quantity, Decimal(self.quantity))

        # Moving into the same location triggers a different history code
        same_location = location == self.location

        self.location = location

        tracking_info = {'quantity': float(quantity)}

        tracking_code = StockHistoryCode.STOCK_MOVE

        if same_location:
            tracking_code = StockHistoryCode.STOCK_UPDATE
        else:
            tracking_info['location'] = location

        status = self._resolve_status_kwarg(kwargs)
        self._apply_status_change(status)
        self._apply_model_reference_fields(kwargs, tracking_info)

        # Optional fields which can be supplied in a 'move' call
        self._apply_optional_transfer_fields(kwargs, tracking_info)

        with self.tracking_event(
            tracking_code, user, notes=notes, deltas=tracking_info
        ):
            self.save(add_note=False)

        # Trigger event for the plugin system
        trigger_event(
            StockEvents.ITEM_MOVED,
            id=self.id,
            old_location=current_location.id if current_location else None,
            new_location=location.id if location else None,
            quantity=quantity,
            user_id=user.pk if user else None,
        )

        return True

    def lock_quantity(self) -> bool:
        """Acquire a database row-level lock on this StockItem.

        Once the lock is held, the 'quantity' field is refreshed from the database,
        so that read-modify-write adjustments operate on the current committed value
        rather than a (potentially stale) in-memory copy.

        Note: Must be called from within a database transaction,
        and the lock is held until that transaction completes.

        Returns:
            False if this StockItem no longer exists in the database.
        """
        if not self.pk:
            return False

        quantity = (
            StockItem.objects
            .select_for_update()
            .filter(pk=self.pk)
            .values_list('quantity', flat=True)
            .first()
        )

        if quantity is None:
            return False

        self.quantity = quantity

        return True

    @transaction.atomic
    def updateQuantity(self, quantity):
        """Update stock quantity for this item.

        If the quantity has reached zero, this StockItem will be deleted.

        Returns:
            - True if the quantity was saved
            - False if the StockItem was deleted
            - None if the provided quantity was invalid, or the item is serialized
        """
        # Do not adjust quantity of a serialized part
        if self.serialized:
            return

        try:
            quantity = Decimal(quantity)
        except (InvalidOperation, ValueError):
            return

        quantity = max(quantity, 0)

        # No change if the quantity is the same as the current quantity
        if self.quantity == quantity:
            return

        self.quantity = quantity

        if quantity == 0 and self.delete_on_deplete and self.can_delete():
            self.delete()

            return False

        self.save(add_note=False)

        trigger_event(
            StockEvents.ITEM_QUANTITY_UPDATED, id=self.id, quantity=float(self.quantity)
        )

        return True

    @transaction.atomic
    def stocktake(self, count, user, **kwargs) -> None:
        """Perform item stocktake.

        Arguments:
            count: The new quantity of the item
            user: The user performing the stocktake

        Keyword Arguments:
            notes: Optional notes for the stocktake
            status: Optionally adjust the stock status
            location: Optionally set the stock location
        """
        try:
            count = Decimal(count)
        except InvalidOperation:
            return

        if count < 0:
            return False

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            return False

        tracking_info = {}

        location = kwargs.pop('location', None)

        if location and location != self.location:
            old_location = self.location
            self.location = location
            tracking_info['location'] = location
            tracking_info['old_location'] = old_location

        status = self._resolve_status_kwarg(kwargs)
        status_changed = self._apply_status_change(status)

        # Optional fields which can be supplied in a 'stocktake' call
        self._apply_optional_transfer_fields(kwargs, tracking_info)

        # Have any fields (other than quantity) been updated?
        # Must be determined *before* model reference deltas are extracted,
        # as those only affect the tracking entry (not the model instance)
        fields_updated = status_changed or len(tracking_info) > 0

        self._apply_model_reference_fields(kwargs, tracking_info)

        # Will updateQuantity() below actually change (and therefore save) the row?
        # Mirrors updateQuantity()'s own change check - used to decide whether the
        # stocktake stamp can ride along on that save, avoiding a second write.
        quantity_will_change = not self.serialized and count != self.quantity

        # Stamp the stocktake metadata *before* updating the quantity, so that when
        # updateQuantity() performs its own save (below), this stamp - and the status/
        # location/reference field changes already applied above - are written in that
        # single query, rather than needing a second, otherwise-redundant save() after.
        if fields_updated or self.serialized or quantity_will_change:
            self.stocktake_date = InvenTree.helpers.current_date()
            self.stocktake_user = user

        # Record the resulting quantity, whether or not this item survives the stocktake
        # (i.e. even if the item is deleted, when counted to zero with delete_on_deplete set)
        tracking_info['quantity'] = 1 if self.serialized else float(count)

        # Always record a tracking event (even if nothing was changed)
        with self.tracking_event(
            StockHistoryCode.STOCK_COUNT,
            user,
            notes=kwargs.get('notes', ''),
            deltas=tracking_info,
        ):
            raw_update_result = None if self.serialized else self.updateQuantity(count)
            quantity_updated = self.serialized or raw_update_result

            # True only if updateQuantity() actually performed the save above
            # (as opposed to: serialized item, no change, or item deleted)
            update_persisted = raw_update_result is True

            # Save if the quantity or any other field was changed, and updateQuantity()
            # didn't already do so above.
            # Note that updateQuantity() may have *deleted* the item (depleted to zero),
            # in which case there is nothing left to save.
            if self.pk and (quantity_updated or fields_updated):
                if not update_persisted:
                    self.save(add_note=False)

                trigger_event(
                    StockEvents.ITEM_COUNTED,
                    id=self.id,
                    quantity=1 if self.serialized else float(self.quantity),
                    user_id=user.pk if user else None,
                )

    @transaction.atomic
    def add_stock(self, quantity, user, **kwargs):
        """Add a specified quantity of stock to this item.

        Arguments:
            quantity: The quantity to add
            user: The user performing the action

        Keyword Arguments:
            notes: Optional notes for the stock addition
            status: Optionally adjust the stock status
        """
        # Cannot add items to a serialized part
        if self.serialized:
            return False

        try:
            quantity = Decimal(quantity)
        except InvalidOperation:
            return False

        # Ignore amounts that do not make sense
        if quantity <= 0:
            return False

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            return False

        tracking_info = {}

        status = self._resolve_status_kwarg(kwargs)
        self._apply_status_change(status)
        self._apply_model_reference_fields(kwargs, tracking_info)

        # Optional fields which can be supplied in an 'add' call
        # Note: Applied *before* the quantity is updated, so that all changes
        # are written in the single save() performed by updateQuantity()
        self._apply_optional_transfer_fields(kwargs, tracking_info)

        tracking_info['added'] = float(quantity)
        tracking_info['quantity'] = float(self.quantity + quantity)

        with self.tracking_event(
            StockHistoryCode.STOCK_ADD,
            user,
            notes=kwargs.get('notes', ''),
            deltas=tracking_info,
        ):
            self.updateQuantity(self.quantity + quantity)

        return True

    @transaction.atomic
    def take_stock(self, quantity, user, code=StockHistoryCode.STOCK_REMOVE, **kwargs):
        """Remove the specified quantity from this StockItem.

        Arguments:
            quantity: The quantity to remove
            user: The user performing the action

        Keyword Arguments:
            code: The stock history code to use
            notes: Optional notes for the stock removal
            status: Optionally adjust the stock status
            record_tracking: If False, skip creating a tracking entry
        """
        record_tracking = kwargs.pop('record_tracking', True)

        # Cannot remove items from a serialized part
        if self.serialized:
            return False

        try:
            quantity = Decimal(quantity)
        except InvalidOperation:
            return False

        if quantity <= 0:
            return False

        # Lock the database row, so concurrent adjustments are serialized
        if not self.lock_quantity():
            return False

        # Cannot remove more than the available quantity
        # (also ensures the recorded history matches the actual removal)
        # This must happen *after* the lock above, so it is checked against
        # the current database value rather than a potentially stale copy
        quantity = min(quantity, self.quantity)

        if quantity <= 0:
            return False

        deltas = {}

        status = self._resolve_status_kwarg(kwargs)
        self._apply_status_change(status)
        self._apply_model_reference_fields(kwargs, deltas)

        # Optional fields which can be supplied in a 'remove' call
        # Note: Applied *before* the quantity is updated, so that all changes
        # are written in the single save() performed by updateQuantity()
        self._apply_optional_transfer_fields(kwargs, deltas)

        # Record the resulting quantity, whether or not this item survives the removal
        deltas['removed'] = float(quantity)
        deltas['quantity'] = float(self.quantity - quantity)

        # Always record a tracking event, even if the item is deleted as a result
        # of this removal (e.g. depleted to zero with delete_on_deplete set)
        if record_tracking:
            event = self.tracking_event(
                code, user, notes=kwargs.get('notes', ''), deltas=deltas
            )
        else:
            event = nullcontext()

        with event:
            self.updateQuantity(self.quantity - quantity)

        return True

    def __str__(self):
        """Human friendly name."""
        if self.part.trackable and self.serial:
            s = f'{self.part.full_name} #{self.serial}'
        else:
            s = f'{InvenTree.helpers.decimal2string(self.quantity)} x {self.part.full_name}'

        if self.location:
            s += f' @ {self.location.name}'

        if self.purchase_order:
            s += f' ({self.purchase_order})'

        return s

    @transaction.atomic
    def clear_test_results(self, **kwargs):
        """Remove all test results."""
        # All test results
        results = self.test_results.all()
        results.delete()

    def getTestResults(self, template=None, test=None, result=None, user=None):
        """Return all test results associated with this StockItem.

        Optionally can filter results by:
        - Test template ID
        - Test name
        - Test result
        - User
        """
        results = self.test_results

        if template:
            results = results.filter(template=template)

        if test:
            # Filter by test name
            test_key = InvenTree.helpers.generateTestKey(test)
            results = results.filter(template__key=test_key)

        if result is not None:
            # Filter by test status
            results = results.filter(result=result)

        if user:
            # Filter by user
            results = results.filter(user=user)

        return results

    def testResultMap(self, **kwargs):
        """Return a map of test-results using the test name as the key.

        Where multiple test results exist for a given name,
        the *most recent* test is used.

        This map is useful for rendering to a template (e.g. a test report),
        as all named tests are accessible.
        """
        # Do we wish to include test results from installed items?
        include_installed = kwargs.pop('include_installed', False)
        cascade = kwargs.pop('cascade', False)

        # Filter results by "date", so that newer results
        # will override older ones.
        results = self.getTestResults(**kwargs).order_by('date')

        result_map = {}

        for result in results:
            result_map[result.key] = result

        if include_installed:
            installed_items = self.get_installed_items(cascade=cascade)

            for item in installed_items:
                item_results = item.testResultMap()

                for key in item_results:
                    # Results from sub items should not override master ones
                    if key not in result_map:
                        result_map[key] = item_results[key]

        return result_map

    def testResultList(self, **kwargs):
        """Return a list of test-result objects for this StockItem."""
        return list(self.testResultMap(**kwargs).values())

    def requiredTestStatus(self, required_tests=None):
        """Return the status of the tests required for this StockItem.

        Return:
            A dict containing the following items:
            - total: Number of required tests
            - passed: Number of tests that have passed
            - failed: Number of tests that have failed
        """
        # All the tests required by the part object

        if required_tests is None:
            required_tests = self.part.getRequiredTests()

        results = self.testResultMap()

        total = len(required_tests)
        passed = 0
        failed = 0

        for test in required_tests:
            key = InvenTree.helpers.generateTestKey(test.test_name)

            if key in results:
                result = results[key]

                if result.result:
                    passed += 1
                else:
                    failed += 1

        return {'total': total, 'passed': passed, 'failed': failed}

    @property
    def required_test_count(self):
        """Return the number of 'required tests' for this StockItem."""
        return self.part.getRequiredTests().count()

    def hasRequiredTests(self):
        """Return True if there are any 'required tests' associated with this StockItem."""
        return self.required_test_count > 0

    def passedAllRequiredTests(self, required_tests=None):
        """Returns True if this StockItem has passed all required tests."""
        status = self.requiredTestStatus(required_tests=required_tests)

        return status['passed'] >= status['total']


@receiver(post_delete, sender=StockItem, dispatch_uid='stock_item_post_delete_log')
def after_delete_stock_item(sender, instance: StockItem, **kwargs):
    """Function to be executed after a StockItem object is deleted."""
    from part import tasks as part_tasks
    from part.models import Part

    if InvenTree.ready.isImportingData():
        return

    try:
        base_part = instance.part
    except Part.DoesNotExist:
        return

    if not base_part:
        # Base part does not exist, or has been deleted
        return

    if InvenTree.ready.canAppAccessDatabase(allow_test=True):
        # Run this check in the background
        InvenTree.tasks.offload_task(
            part_tasks.notify_low_stock_if_required,
            base_part.pk,
            group='notification',
            force_async=True,
        )

    if InvenTree.ready.canAppAccessDatabase(allow_test=settings.TESTING_PRICING):
        # Schedule an update on parent part pricing
        base_part.schedule_pricing_update(create=False)


@receiver(post_save, sender=StockItem, dispatch_uid='stock_item_post_save_log')
def after_save_stock_item(sender, instance: StockItem, created, **kwargs):
    """Hook function to be executed after StockItem object is saved/updated."""
    from part import tasks as part_tasks

    if InvenTree.ready.isImportingData() or InvenTree.ready.isRunningMigrations():
        return

    if InvenTree.ready.canAppAccessDatabase(allow_test=True):
        InvenTree.tasks.offload_task(
            part_tasks.notify_low_stock_if_required,
            instance.part.pk,
            group='notification',
            force_async=True,
        )

    if InvenTree.ready.canAppAccessDatabase(allow_test=settings.TESTING_PRICING):
        if instance.part:
            instance.part.schedule_pricing_update(create=True)


def rename_stock_item_test_result_attachment(instance, filename):
    """Rename test result."""
    return os.path.join(
        'stock_files', str(instance.stock_item.pk), os.path.basename(filename)
    )


class StockItemTestResult(InvenTreeSharedFileMixin, InvenTreeMetadataModel):
    """A StockItemTestResult records results of custom tests against individual StockItem objects.

    This is useful for tracking unit acceptance tests, and particularly useful when integrated
    with automated testing setups.

    Multiple results can be recorded against any given test, allowing tests to be run many times.

    Attributes:
        stock_item: Link to StockItem
        template: Link to TestTemplate
        result: Test result value (pass / fail / etc)
        value: Recorded test output value (optional)
        attachment: Link to StockItem attachment (optional)
        notes: Extra user notes related to the test (optional)
        test_station: the name of the test station where the test was performed
        started_datetime: Date when the test was started
        finished_datetime: Date when the test was finished
        user: User who uploaded the test result
        date: Date the test result was recorded
    """

    # Results copied to another StockItem reference the same file
    SHARED_FILE_FIELDS = ['attachment']

    class Meta:
        """Meta data for the StockItemTestResult class."""

        verbose_name = _('Stock Item Test Result')

        ordering = ('-finished_datetime', '-started_datetime', '-date', '-pk')

    def __str__(self):
        """Return string representation."""
        return f'{self.test_name} - {self.result}'

    @staticmethod
    def get_api_url():
        """Return API url."""
        return reverse('api-stock-test-result-list')

    def save(self, *args, **kwargs):
        """Validate result is unique before saving."""
        super().clean()
        super().validate_unique()
        super().save(*args, **kwargs)

    def clean(self):
        """Make sure all values - including for templates - are provided."""
        super().clean()

        # If this test result corresponds to a template, check the requirements of the template
        try:
            template = self.template
        except PartModels.PartTestTemplate.DoesNotExist:
            template = None

        if not template:
            raise ValidationError({'template': _('Test template does not exist')})

        if template.requires_value and not self.value:
            raise ValidationError({'value': _('Value must be provided for this test')})

        if template.requires_attachment and not self.attachment:
            raise ValidationError({
                'attachment': _('Attachment must be uploaded for this test')
            })

        if choices := template.get_choices():
            if self.value not in choices:
                raise ValidationError({'value': _('Invalid value for this test')})

    @property
    def key(self):
        """Return key for test."""
        return InvenTree.helpers.generateTestKey(self.test_name)

    stock_item = models.ForeignKey(
        StockItem, on_delete=models.CASCADE, related_name='test_results'
    )

    @property
    def test_name(self):
        """Return the test name of the associated test template."""
        return self.template.test_name

    template = models.ForeignKey(
        'part.parttesttemplate',
        on_delete=models.CASCADE,
        blank=False,
        related_name='test_results',
    )

    result = models.BooleanField(
        default=False, verbose_name=_('Result'), help_text=_('Test result')
    )

    value = models.CharField(
        blank=True,
        max_length=500,
        verbose_name=_('Value'),
        help_text=_('Test output value'),
    )

    attachment = models.FileField(
        null=True,
        blank=True,
        upload_to=rename_stock_item_test_result_attachment,
        verbose_name=_('Attachment'),
        help_text=_('Test result attachment'),
        validators=[common.validators.validate_uploaded_file],
    )

    notes = models.CharField(
        blank=True, max_length=500, verbose_name=_('Notes'), help_text=_('Test notes')
    )

    user = models.ForeignKey(User, on_delete=models.SET_NULL, blank=True, null=True)

    test_station = models.CharField(
        blank=True,
        max_length=500,
        verbose_name=_('Test station'),
        help_text=_('The identifier of the test station where the test was performed'),
    )

    started_datetime = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name=_('Started'),
        help_text=_('The timestamp of the test start'),
    )

    finished_datetime = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name=_('Finished'),
        help_text=_('The timestamp of the test finish'),
    )

    date = models.DateTimeField(
        default=InvenTree.helpers.current_time, verbose_name=_('Date')
    )
