"""Build database model definitions."""

import copy
import decimal
from contextlib import ExitStack
from typing import Optional, TypedDict

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q, QuerySet, Sum
from django.db.models.base import ModelState
from django.db.models.functions import Coalesce
from django.db.models.signals import post_save
from django.dispatch.dispatcher import receiver
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

import structlog
from mptt.models import TreeForeignKey
from rest_framework import serializers

import generic.states
import InvenTree.fields
import InvenTree.helpers
import InvenTree.helpers_model
import InvenTree.ready
import InvenTree.tasks
import part.models
import report.mixins
import stock.models
import users.models
from audit.helpers import (
    audit_event,
    audited_bulk_update,
    copy_related_cache,
    record_created,
    write_batched,
)
from build.events import BuildEvents, RepairOrderEvents
from build.filters import annotate_allocated_quantity, annotate_required_quantity
from build.status_codes import (
    BuildStatus,
    BuildStatusGroups,
    RepairOrderStatus,
    RepairOrderStatusGroups,
)
from build.validators import (
    generate_next_build_reference,
    generate_next_repair_order_reference,
    validate_build_order_reference,
    validate_repair_order_reference,
)
from common.models import ProjectCode
from common.settings import get_global_setting
from company.models import Company
from generic.enums import StringEnum
from generic.models.base import InvenTreeMetadataModel, InvenTreeModel, InvenTreeTree
from generic.models.modelmixins import (
    InvenTreeAttachmentMixin,
    InvenTreeAuditMixin,
    InvenTreeBarcodeMixin,
    InvenTreeMetadataMixin,
    InvenTreeNoteMixin,
    InvenTreeParameterMixin,
    InvenTreePluginValidationMixin,
    InvenTreeReferenceIndexingMixin,
    InvenTreeTagsMixin,
)
from generic.states import (
    DEFERRABLE,
    Deprecations,
    StateTransitionMixin,
    StatusCodeMixin,
    can_proceed,
    deprecated,
    inventree_transition,
)
from InvenTree.helpers_db import bulk_create_and_fetch
from plugin.base.integration.AllocateMixin import apply_allocate_mixin
from plugin.events import bulk_trigger_event, trigger_event
from stock.events import StockEvents
from stock.status_codes import StockHistoryCode, StockStatus

logger = structlog.get_logger('inventree')


class BuildReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the Build model.

    Attributes:
        bom_items: Query set of all BuildItem objects associated with the BuildOrder
        build: The BuildOrder instance itself
        build_outputs: Query set of all BuildItem objects associated with the BuildOrder
        line_items: Query set of all build line items associated with the BuildOrder
        part: The Part object which is being assembled in the build order
        quantity: The total quantity of the part being assembled
        reference: The reference field of the BuildOrder
        title: The title field of the BuildOrder
    """

    bom_items: report.mixins.QuerySet[part.models.BomItem]
    build: 'Build'
    build_outputs: report.mixins.QuerySet[stock.models.StockItem]
    line_items: report.mixins.QuerySet['BuildLine']
    part: part.models.Part
    quantity: int
    reference: str
    title: str


class Build(
    InvenTreeAuditMixin,
    InvenTreePluginValidationMixin,
    report.mixins.InvenTreeReportMixin,
    InvenTreeParameterMixin,
    InvenTreeAttachmentMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    InvenTreeReferenceIndexingMixin,
    StateTransitionMixin,
    StatusCodeMixin,
    InvenTreeMetadataMixin,
    InvenTreeTree,
):
    """A Build object organizes the creation of new StockItem objects from other existing StockItem objects.

    Attributes:
        part: The part to be built (from component BOM items)
        reference: Build order reference (required, must be unique)
        title: Brief title describing the build (optional)
        quantity: Number of units to be built
        parent: Reference to a Build object for which this Build is required
        sales_order: References to a SalesOrder object for which this Build is required (e.g. the output of this build will be used to fulfil a sales order)
        take_from: Location to take stock from to make this build (if blank, can take from anywhere)
        status: Build status code
        external: Set to indicate that this build order is fulfilled externally
        batch: Batch code transferred to build parts (optional)
        creation_date: Date the build was created (auto)
        target_date: Date the build will be overdue
        completion_date: Date the build was completed (or, if incomplete, the expected date of completion)
        link: External URL for extra information
        notes: Text notes
        completed_by: User that completed the build
        issued_by: User that issued the build
        responsible: User (or group) responsible for completing the build
        priority: Priority of the build
    """

    STATUS_CLASS = BuildStatus
    IMPORT_ID_FIELDS = ['reference']

    class Meta:
        """Metaclass options for the BuildOrder model."""

        verbose_name = _('Build Order')
        verbose_name_plural = _('Build Orders')

    class MPTTMeta:
        """MPTT options for the BuildOrder model."""

        order_insertion_by = ['reference']

    class BuildItemTypes(StringEnum):
        """Enumeration of available item types."""

        ALL = 'all'  # All BOM items (both tracked and untracked)
        TRACKED = 'tracked'  # Tracked BOM items
        UNTRACKED = 'untracked'  # Untracked BOM items

    @classmethod
    def get_overdue_filter(cls):
        """Filter for determining if a build order is overdue."""
        return (
            Q(status__in=BuildStatusGroups.ACTIVE_CODES)
            & ~Q(target_date=None)
            & Q(target_date__lte=InvenTree.helpers.current_date())
        )

    # Global setting for specifying reference pattern
    REFERENCE_PATTERN_SETTING = 'BUILDORDER_REFERENCE_PATTERN'

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the BuildOrder model."""
        return reverse('api-build-list')

    def api_instance_filters(self):
        """Returns custom API filters for the particular BuildOrder instance."""
        return {'parent': {'exclude_tree': self.pk}}

    @classmethod
    def api_defaults(cls, request=None):
        """Return default values for this model when issuing an API OPTIONS request."""
        defaults = {'reference': generate_next_build_reference()}

        if request and request.user:
            defaults['issued_by'] = request.user.pk

        return defaults

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'BO'

    def save(self, *args, **kwargs):
        """Custom save method for the BuildOrder model."""
        self.reference_int = self.validate_reference_field(self.reference)

        # Check part when initially creating the build order
        if not self.pk or self.has_field_changed('part'):
            if get_global_setting('BUILDORDER_REQUIRE_VALID_BOM'):
                # Check that the BOM is valid
                if not self.part.is_bom_valid():
                    raise ValidationError({
                        'part': _('Assembly BOM has not been validated')
                    })

            if get_global_setting('BUILDORDER_REQUIRE_ACTIVE_PART'):
                # Check that the part is active
                if not self.part.active:
                    raise ValidationError({
                        'part': _('Build order cannot be created for an inactive part')
                    })

            if get_global_setting('BUILDORDER_REQUIRE_LOCKED_PART'):
                # Check that the part is locked
                if not self.part.locked:
                    raise ValidationError({
                        'part': _('Build order cannot be created for an unlocked part')
                    })

        # On first save (i.e. creation), run some extra checks
        if self.pk is None:
            # Set the destination location (if not specified)
            if not self.destination:
                self.destination = self.part.get_default_location()

        super().save(*args, **kwargs)

    def clean(self):
        """Validate the BuildOrder model."""
        super().clean()

        if self.external and not self.part.purchaseable:
            raise ValidationError({
                'external': _(
                    'Build orders can only be externally fulfilled for purchaseable parts'
                )
            })

        # A build order can only be marked as external if the feature is enabled.
        # Existing external build orders remain valid if the feature is later disabled.
        if (
            self.external
            and (self.pk is None or self.has_field_changed('external'))
            and not get_global_setting('BUILDORDER_EXTERNAL_BUILDS', cache=False)
        ):
            raise ValidationError({
                'external': _('External build orders are not enabled')
            })

        if get_global_setting('BUILDORDER_REQUIRE_RESPONSIBLE'):
            if not self.responsible:
                raise ValidationError({
                    'responsible': _('Responsible user or group must be specified')
                })

        # Prevent changing target part after creation
        if self.has_field_changed('part'):
            raise ValidationError({'part': _('Build order part cannot be changed')})

        # Target date should be *after* the start date
        if self.start_date and self.target_date and self.start_date > self.target_date:
            raise ValidationError({
                'target_date': _('Target date must be after start date')
            })

    def report_context(self) -> BuildReportContext:
        """Generate custom report context data."""
        return {
            'bom_items': self.part.get_bom_items(),
            'build': self,
            'build_outputs': self.build_outputs.all(),
            'line_items': self.build_lines.all(),
            'part': self.part,
            'quantity': self.quantity,
            'reference': self.reference,
            'title': str(self),
        }

    def __str__(self):
        """String representation of a BuildOrder."""
        return self.reference

    def get_absolute_url(self):
        """Return the web URL associated with this BuildOrder."""
        return InvenTree.helpers.pui_url(f'/manufacturing/build-order/{self.id}')

    reference = models.CharField(
        unique=True,
        max_length=64,
        blank=False,
        help_text=_('Build Order Reference'),
        verbose_name=_('Reference'),
        default=generate_next_build_reference,
        validators=[validate_build_order_reference],
    )

    title = models.CharField(
        verbose_name=_('Description'),
        blank=True,
        max_length=100,
        help_text=_('Brief description of the build (optional)'),
    )

    parent = TreeForeignKey(
        'self',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='children',
        verbose_name=_('Parent Build'),
        help_text=_('Build Order to which this build is allocated'),
    )

    part = models.ForeignKey(
        'part.Part',
        verbose_name=_('Part'),
        on_delete=models.CASCADE,
        related_name='builds',
        limit_choices_to={'assembly': True},
        help_text=_('Select part to build'),
    )

    sales_order = models.ForeignKey(
        'order.SalesOrder',
        verbose_name=_('Sales Order Reference'),
        on_delete=models.SET_NULL,
        related_name='builds',
        null=True,
        blank=True,
        help_text=_('Sales Order to which this build is allocated'),
    )

    take_from = models.ForeignKey(
        'stock.StockLocation',
        verbose_name=_('Source Location'),
        on_delete=models.SET_NULL,
        related_name='sourcing_builds',
        null=True,
        blank=True,
        help_text=_(
            'Select location to take stock from for this build (leave blank to take from any stock location)'
        ),
    )

    external = models.BooleanField(
        default=False,
        verbose_name=_('External Build'),
        help_text=_('This build order is fulfilled externally'),
    )

    destination = models.ForeignKey(
        'stock.StockLocation',
        verbose_name=_('Destination Location'),
        on_delete=models.SET_NULL,
        related_name='incoming_builds',
        null=True,
        blank=True,
        help_text=_('Select location where the completed items will be stored'),
    )

    quantity = models.PositiveIntegerField(
        verbose_name=_('Build Quantity'),
        default=1,
        validators=[MinValueValidator(1)],
        help_text=_('Number of stock items to build'),
    )

    completed = models.PositiveIntegerField(
        verbose_name=_('Completed items'),
        default=0,
        help_text=_('Number of stock items which have been completed'),
    )

    status = generic.states.fields.InvenTreeCustomStatusModelField(
        verbose_name=_('Build Status'),
        default=BuildStatus.PENDING.value,
        choices=BuildStatus.items(),
        status_class=BuildStatus,
        validators=[MinValueValidator(0)],
        help_text=_('Build status code'),
    )

    @property
    def status_text(self):
        """Return the text representation of the status field."""
        return BuildStatus.text(self.status)

    batch = models.CharField(
        verbose_name=_('Batch Code'),
        max_length=100,
        blank=True,
        null=True,
        help_text=_('Batch code for this build output'),
    )

    creation_date = models.DateField(
        auto_now_add=True, editable=False, verbose_name=_('Creation Date')
    )

    start_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Build start date'),
        help_text=_('Scheduled start date for this build order'),
    )

    target_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Target completion date'),
        help_text=_(
            'Target date for build completion. Build will be overdue after this date.'
        ),
    )

    completion_date = models.DateField(
        null=True, blank=True, verbose_name=_('Completion Date')
    )

    completed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('completed by'),
        related_name='builds_completed',
    )

    issued_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Issued by'),
        help_text=_('User who issued this build order'),
        related_name='builds_issued',
    )

    @property
    def created_by(self):
        """Alias for issued_by field.

        This is used for compatibility with the order models
        """
        return self.issued_by

    responsible = models.ForeignKey(
        users.models.Owner,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Responsible'),
        help_text=_('User or group responsible for this build order'),
        related_name='builds_responsible',
    )

    link = InvenTree.fields.InvenTreeURLField(
        verbose_name=_('External Link'),
        blank=True,
        help_text=_('Link to external URL'),
        max_length=2000,
    )

    priority = models.PositiveIntegerField(
        verbose_name=_('Build Priority'),
        default=0,
        validators=[MinValueValidator(0)],
        help_text=_('Priority of this build order'),
    )

    project_code = models.ForeignKey(
        ProjectCode,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Project Code'),
        help_text=_('Project code for this build order'),
    )

    def sub_builds(self, cascade: bool = True) -> QuerySet:
        """Return all Build Order objects under this one."""
        if cascade:
            return self.get_descendants(include_self=False)
        else:
            return self.get_children()

    def sub_build_count(self, cascade: bool = True) -> int:
        """Return the number of sub builds under this one.

        Args:
            cascade: If True (default), include cascading builds under sub builds
        """
        return self.sub_builds(cascade=cascade).count()

    @property
    def has_open_child_builds(self) -> bool:
        """Return True if this build order has any open child builds."""
        return (
            self.sub_builds().filter(status__in=BuildStatusGroups.ACTIVE_CODES).exists()
        )

    @property
    def is_overdue(self) -> bool:
        """Returns true if this build is "overdue".

        Makes use of the OVERDUE_FILTER to avoid code duplication

        Returns:
            bool: Is the build overdue
        """
        query = Build.objects.filter(pk=self.pk)
        query = query.filter(Build.get_overdue_filter())

        return query.exists()

    @property
    def active(self) -> bool:
        """Return True if this build is active."""
        return self.status in BuildStatusGroups.ACTIVE_CODES

    @property
    def tracked_line_items(self) -> QuerySet:
        """Returns the "trackable" BOM lines for this BuildOrder."""
        return self.build_lines.filter(bom_item__sub_part__trackable=True)

    def has_tracked_line_items(self) -> bool:
        """Returns True if this BuildOrder has trackable BomItems."""
        return self.tracked_line_items.count() > 0

    @property
    def untracked_line_items(self) -> QuerySet:
        """Returns the "non trackable" BOM items for this BuildOrder."""
        return self.build_lines.filter(bom_item__sub_part__trackable=False)

    @property
    def are_untracked_parts_allocated(self) -> bool:
        """Returns True if all untracked parts are allocated for this BuildOrder."""
        return self.is_fully_allocated(tracked=False)

    def has_untracked_line_items(self) -> bool:
        """Returns True if this BuildOrder has non trackable BomItems."""
        return self.has_untracked_line_items.count() > 0

    @property
    def remaining(self):
        """Return the number of outputs remaining to be completed."""
        return max(0, self.quantity - self.completed)

    @property
    def output_count(self) -> int:
        """Return the number of build outputs (StockItem) associated with this build order."""
        return self.build_outputs.count()

    def has_build_outputs(self) -> bool:
        """Returns True if this build has more than zero build outputs."""
        return self.output_count > 0

    def get_build_outputs(self, **kwargs) -> QuerySet:
        """Return a list of build outputs.

        kwargs:
            complete = (True / False) - If supplied, filter by completed status
            in_stock = (True / False) - If supplied, filter by 'in-stock' status
        """
        outputs = self.build_outputs.all()

        # Filter by 'in stock' status
        in_stock = kwargs.get('in_stock')

        if in_stock is not None:
            if in_stock:
                outputs = outputs.filter(stock.models.StockItem.IN_STOCK_FILTER)
            else:
                outputs = outputs.exclude(stock.models.StockItem.IN_STOCK_FILTER)

        # Filter by 'complete' status
        complete = kwargs.get('complete')

        if complete is not None:
            if complete:
                outputs = outputs.filter(is_building=False)
            else:
                outputs = outputs.filter(is_building=True)

        return outputs

    @property
    def complete_outputs(self) -> QuerySet:
        """Return all the "completed" build outputs."""
        outputs = self.get_build_outputs(complete=True)

        return outputs

    @property
    def complete_count(self):
        """Return the total quantity of completed outputs."""
        quantity = 0

        for output in self.complete_outputs:
            quantity += output.quantity

        return quantity

    def is_partially_allocated(self) -> bool:
        """Test is this build order has any stock allocated against it."""
        return self.allocated_stock.count() > 0

    @property
    def incomplete_outputs(self) -> QuerySet:
        """Return all the "incomplete" build outputs."""
        outputs = self.get_build_outputs(complete=False)

        return outputs

    @property
    def incomplete_count(self):
        """Return the total number of "incomplete" outputs."""
        quantity = 0

        for output in self.incomplete_outputs:
            quantity += output.quantity

        return quantity

    @classmethod
    def getNextBuildNumber(cls):
        """Try to predict the next Build Order reference."""
        if cls.objects.count() == 0:
            return None

        # Extract the "most recent" build order reference
        builds = cls.objects.exclude(reference=None)

        if not builds.exists():
            return None

        build = builds.last()
        ref = build.reference

        if not ref:
            return None

        tries = set(ref)

        new_ref = ref

        while 1:
            new_ref = InvenTree.helpers.increment(new_ref)

            if new_ref in tries:
                # We are potentially stuck in a loop - simply return the original reference
                return ref

            # Check if the existing build reference exists
            if cls.objects.filter(reference=new_ref).exists():
                tries.add(new_ref)
            else:
                break

        return new_ref

    @property
    def can_complete(self) -> bool:
        """Returns True if this BuildOrder is ready to be completed.

        - Must not have any outstanding build outputs
        - Completed count must meet the required quantity
        - Untracked parts must be allocated
        """
        if (
            get_global_setting('BUILDORDER_REQUIRE_CLOSED_CHILDS')
            and self.has_open_child_builds
        ):
            return False

        if self.status != BuildStatus.PRODUCTION.value:
            return False

        if self.incomplete_count > 0:
            return False

        if self.remaining > 0:
            return False

        return self.is_fully_allocated(tracked=False)

    @transaction.atomic
    def complete_allocations(
        self,
        build_items: QuerySet,
        quantities: Optional[dict] = None,
        notes: Optional[str] = None,
        user: Optional[User] = None,
        expected_quantities: Optional[dict] = None,
    ):
        """Complete the allocation of stock for the given build lines.

        Arguments:
            build_items: QuerySet of build items to complete allocations for
            quantities: Optional dict of quantities to allocate
            notes: Optional notes for the allocation
            user: The user completing the allocation
            expected_quantities: Optional dict of {BuildItem pk: quantity}, a snapshot of
                the allocated quantity of each build item at the time the request was made.
                If provided, only build items in this dict whose current quantity still matches
                the snapshot are processed - any other build item is skipped. This makes the
                operation idempotent: a repeated (e.g. redelivered) request observes the
                already-reduced quantities and does nothing.

        Notes:
            This unrolls what would otherwise be a per-BuildItem call, so that the underlying StockItem,
            audit log, BuildLine and BuildItem writes can be batched into
            a handful of bulk queries instead of several per build item.
        """
        import part.tasks

        notes = notes or ''
        quantities = quantities or {}

        # Lock this build's database row: all allocate / consume / complete
        # operations for a given build are serialized against each other,
        # so the in-memory BuildItem and BuildLine arithmetic below cannot
        # race against a concurrent operation on the same build
        Build.objects.select_for_update().get(pk=self.pk)

        # Preselect related fields to avoid per-row database queries below
        build_items = list(
            build_items.select_related(
                'build_line',
                'stock_item',
                'stock_item__part',
                'stock_item__location',
                'stock_item__purchase_order__supplier',
                'install_into',
                'install_into__part',
                'install_into__location',
                'install_into__purchase_order__supplier',
            )
        )

        if expected_quantities is not None:
            # Discard any build item which has changed since the request was made.
            # This check is performed under the build row lock (above), so the
            # build item quantities read here are current
            expected = {
                int(pk): decimal.Decimal(str(qty))
                for pk, qty in expected_quantities.items()
            }

            stale = [
                item.pk
                for item in build_items
                if expected.get(item.pk) != item.quantity
            ]

            if stale:
                logger.warning(
                    'Skipping consumption of BuildItems for BuildOrder <%s> - allocated quantity changed since request: %s',
                    self.pk,
                    stale,
                )
                build_items = [item for item in build_items if item.pk not in stale]

        # Lock the distinct StockItem rows (in pk order, to avoid deadlocks) and
        # re-read their quantities, so the clamping arithmetic below operates on
        # the current committed values. Stock adjustments elsewhere lock these
        # same rows, so concurrent adjustments cannot be silently overwritten.
        locked_quantities = dict(
            stock.models.StockItem.objects
            .select_for_update()
            .filter(pk__in={item.stock_item_id for item in build_items})
            .order_by('pk')
            .values_list('pk', 'quantity')
        )

        split_items = []  # (source_item, new_item, quantity) - stock to split off
        install_items = []  # (build_item, target_item, output, quantity) - stock to install
        consume_items = []  # (target_item, quantity) - stock to mark as consumed

        # Canonical (mutable) copy of each distinct StockItem being drawn from - multiple
        # build items may allocate against the same StockItem, so track running state
        seen_stock_items: dict = {}

        # Track the build items and build lines which have already been processed, to avoid double counting
        seen_build_items: dict = {}
        seen_build_lines: dict = {}

        # Keep track of build items which need to be removed from the database after processing
        # This is because the required quantity may be less than the allocated quantity, and we need to split the allocation
        build_items_to_remove = set()

        for build_item in build_items:
            build_line = build_item.build_line

            stock_item = (
                seen_stock_items.get(build_item.stock_item_id) or build_item.stock_item
            )

            if (locked_qty := locked_quantities.pop(stock_item.pk, None)) is not None:
                # First encounter: refresh the quantity from the locked database row
                stock_item.quantity = locked_qty
            elif stock_item.pk not in seen_stock_items:
                # The stock item no longer exists in the database - skip
                continue

            quantity = quantities.get(build_item.pk, build_item.quantity)

            if not isinstance(quantity, decimal.Decimal):
                # Avoid float -> Decimal precision artifacts (e.g. Decimal(0.1))
                quantity = decimal.Decimal(str(quantity))

            # Clamp to the maximum quantity available for this build item and stock item
            quantity = max(
                decimal.Decimal(0),
                min(quantity, build_item.quantity, stock_item.quantity),
            )

            if quantity <= 0:
                continue

            # Register this StockItem as "seen" now that we know it will be touched
            seen_stock_items[stock_item.pk] = stock_item

            trackable_install = stock_item.part.trackable and build_item.install_into_id
            output = build_item.install_into if trackable_install else None

            if quantity < stock_item.quantity:
                # Split off exactly the consumed quantity into a new StockItem,
                # leaving the remainder in place as available stock
                new_item = copy.copy(stock_item)
                new_item._state = ModelState()
                new_item.pk = None
                new_item.quantity = quantity
                new_item.parent = stock_item

                stock_item.quantity -= quantity

                target_item = new_item
                split_items.append((stock_item, new_item, quantity))
            else:
                target_item = stock_item

            # Resolve the final resting state of the target item now - it may not have a
            # primary key yet (if newly split), so this cannot depend on any pk lookups
            target_item.consumed_by = self
            target_item.location = None

            if trackable_install:
                target_item.belongs_to = output
                install_items.append((build_item, target_item, output, quantity))
            else:
                consume_items.append((target_item, quantity))

            # Increase the "consumed" quantity for the build line
            _line = seen_build_lines.get(build_line.pk) or build_line
            _line.consumed += quantity
            seen_build_lines[build_line.pk] = _line

            # Decrease the "quantity" for the build item
            _item = seen_build_items.get(build_item.pk) or build_item
            _item.quantity = max(decimal.Decimal(0), _item.quantity - quantity)
            seen_build_items[build_item.pk] = _item

            # If the total item quantity is now zero, we can remove the build item from the database
            if _item.quantity <= 0:
                build_items_to_remove.add(_item.pk)

        # Nothing to do?
        if not seen_build_items:
            return

        # Bulk-create the newly split-off stock items - this resolves their primary keys,
        # which the tracking entries and (for installed items) BuildItem records need below
        new_stock_item_data = [new_item for _, new_item, _ in split_items]

        # Evaluate the queryset immediately (into a list) - otherwise, indexing into it
        # below would re-query the database once per split item
        new_stock_items = list(
            bulk_create_and_fetch(stock.models.StockItem, new_stock_item_data)
        )

        # Back-populate the resolved primary keys onto the original 'new_item' objects
        # (in-place, not via replacement) since 'install_items' / 'consume_items' hold
        # references to these same objects (as 'target_item') and must see the
        # resolved pk too. On backends that can't return pks from bulk_create (MySQL),
        # 'new_stock_items' are freshly-fetched, distinct objects, so a plain list
        # replacement here would leave those other references with pk=None.
        for i, (source_item, new_item, _quantity) in enumerate(split_items):
            new_item.pk = new_stock_items[i].pk
            new_item._state.adding = False

            # Retain the cached related objects (avoid per-item lookups)
            copy_related_cache(source_item, new_item)
            copy_related_cache(source_item, new_stock_items[i])

        split_events = []
        install_events = []

        # Split stock items for "split_items"
        for source_item, new_item, _quantity in split_items:
            split_events.append(((), {'id': new_item.pk, 'parent': source_item.pk}))

        # Install stock items for "install_items"
        for build_item, target_item, output, _quantity in install_items:
            install_events.append((
                (),
                {'id': target_item.pk, 'assembly_id': output.pk},
            ))

            # Ensure the build item points to the (possibly newly split) stock item
            build_item.stock_item = target_item

        # Record the operation in the audit log - a single entry for each stock item
        with write_batched(), ExitStack() as events:

            def audit(item, code, deltas):
                """Record a named event against the provided stock item."""
                events.enter_context(
                    audit_event(item, code, notes=notes, deltas=deltas, actor=user)
                )

            for source_item, new_item, quantity in split_items:
                audit(
                    source_item,
                    StockHistoryCode.SPLIT_CHILD_ITEM,
                    {
                        'stockitem': new_item,
                        'removed': quantity,
                        'quantity': source_item.quantity,
                    },
                )

            for _build_item, target_item, output, quantity in install_items:
                audit(
                    target_item,
                    StockHistoryCode.INSTALLED_INTO_ASSEMBLY,
                    {'stockitem': output, 'quantity': quantity, 'buildorder': self},
                )
                audit(
                    output,
                    StockHistoryCode.INSTALLED_CHILD_ITEM,
                    {'stockitem': target_item, 'quantity': quantity},
                )

            for target_item, quantity in consume_items:
                audit(
                    target_item,
                    StockHistoryCode.BUILD_CONSUMED,
                    {'buildorder': self, 'quantity': quantity},
                )

            # Newly split items are recorded as created (with the consume / install event)
            record_created(stock.models.StockItem, new_stock_items)

            # Flush all StockItem field changes (quantity reductions, consumption, installs)
            audited_bulk_update(
                stock.models.StockItem,
                list(seen_stock_items.values()),
                ['quantity', 'consumed_by', 'location', 'belongs_to'],
            )

        # Update build lines for "seen_build_lines"
        BuildLine.objects.bulk_update(seen_build_lines.values(), ['consumed'])

        # Update build items for "seen_build_items" (excluding those being removed)
        build_items_to_update = [
            item
            for pk, item in seen_build_items.items()
            if pk not in build_items_to_remove
        ]
        BuildItem.objects.bulk_update(build_items_to_update, ['quantity', 'stock_item'])

        # Remove build items in "build_items_to_remove"
        BuildItem.objects.filter(pk__in=build_items_to_remove).delete()

        # Queue the ITEM_SPLIT / ITEM_INSTALLED_INTO_ASSEMBLY plugin events in bulk,
        # rather than one offload_task() call (and one OrmQ insert) per item
        bulk_trigger_event(StockEvents.ITEM_SPLIT, split_events)
        bulk_trigger_event(StockEvents.ITEM_INSTALLED_INTO_ASSEMBLY, install_events)

        # bulk_update()/bulk_create() above do not fire StockItem's post_save signal,
        # which normally triggers a low-stock check for the affected part - so queue
        # that check explicitly, once per distinct part touched by this call
        touched_part_ids = {item.part_id for item in seen_stock_items.values()}

        InvenTree.tasks.bulk_offload_task(
            part.tasks.notify_low_stock_if_required,
            [((part_id,), {}) for part_id in touched_part_ids],
            group='notification',
            force_async=True,
        )

    @transaction.atomic
    def complete_outstanding_allocations(self, user) -> None:
        """Complete all stock allocations for this build order.

        - This function is called when a build order is completed.
        - Any outstanding allocations will be consumed

        Arguments:
            user: The user who is completing the build
        """
        # Find all BuildItem objects which point to this build
        items = self.allocated_stock.filter(
            build_line__bom_item__sub_part__trackable=False
        )

        self.complete_allocations(build_items=items, user=user)

        # Delete any remaining allocations
        items.all().delete()

        # Ensure that there are no longer any BuildItem objects
        # which point to this Build Order
        self.allocated_stock.all().delete()

    # region fsm
    @inventree_transition(
        field=status,
        source=[BuildStatus.PENDING, BuildStatus.PRODUCTION, BuildStatus.ON_HOLD],
        target=DEFERRABLE(status, BuildStatus.COMPLETE),
    )
    def complete_build(self, user: User, trim_allocated_stock: bool = False):
        """Transition this Build to COMPLETE status.

        Arguments:
            user: The user who is completing the build
            trim_allocated_stock: If True, trim any allocated stock

        Notes:
            The actual completion work (consuming allocations, deleting BuildItem
            records, etc.) is done by build.tasks.complete_build(), which may run
            inline or genuinely asynchronously on a background worker - see
            DEFERRABLE for why the target is resolved from offload_task()'s return
            value rather than being fixed.
        """
        import build.tasks

        if (
            get_global_setting('BUILDORDER_REQUIRE_CLOSED_CHILDS')
            and self.has_open_child_builds
        ):
            raise ValidationError(
                _('Cannot complete build order with open child builds')
            )

        if self.incomplete_count > 0:
            raise ValidationError(
                _('Cannot complete build order with incomplete outputs')
            )

        # Offload background task to complete build allocations. DEFERRABLE
        # inspects this return value directly, so it must be returned as-is.
        return InvenTree.tasks.offload_task(
            build.tasks.complete_build,
            self.pk,
            user.pk if user else None,
            trim_allocated_stock=trim_allocated_stock,
            group='build',
        )

    @inventree_transition(
        field=status,
        source=[BuildStatus.PENDING, BuildStatus.ON_HOLD],
        target=BuildStatus.PRODUCTION,
        event=BuildEvents.ISSUED,
    )
    def issue_build(self):
        """Transition this Build to PRODUCTION status.

        The build must currently be PENDING or ON_HOLD.
        """
        from build.tasks import check_build_stock

        # Run checks on required parts
        InvenTree.tasks.offload_task(
            check_build_stock, self, group='build', force_async=True
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_issue(self) -> bool:
        """Returns True if this BuildOrder can be issued."""
        return can_proceed(self.issue_build)

    @inventree_transition(
        field=status,
        source=[BuildStatus.PENDING, BuildStatus.PRODUCTION],
        target=BuildStatus.ON_HOLD,
        event=BuildEvents.HOLD,
    )
    def hold_build(self):
        """Transition this Build to ON_HOLD status.

        The build must currently be PENDING or PRODUCTION.
        """

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_hold(self) -> bool:
        """Returns True if this BuildOrder can be placed on hold."""
        return can_proceed(self.hold_build)

    @inventree_transition(
        field=status,
        source=[BuildStatus.PENDING, BuildStatus.PRODUCTION, BuildStatus.ON_HOLD],
        target=DEFERRABLE(status, BuildStatus.CANCELLED),
    )
    def cancel_build(self, user=None, **kwargs):
        """Transition this Build to CANCELLED status.

        Offloads expensive cleanup operations (de-allocating stock, removing
        incomplete outputs) to a background task.

        Notes:
            See DEFERRABLE - build.tasks.cancel_build() performs the actual
            cleanup and sets completion_date/completed_by/status itself, once
            that work is genuinely finished, in case it runs asynchronously.
        """
        import build.tasks

        remove_allocated_stock = kwargs.get('remove_allocated_stock', False)
        remove_incomplete_outputs = kwargs.get('remove_incomplete_outputs', False)

        # Offload background task to take care of the expensive operations.
        # DEFERRABLE inspects this return value directly, so it must be
        # returned as-is.
        return InvenTree.tasks.offload_task(
            build.tasks.cancel_build,
            self.pk,
            user.pk if user else None,
            remove_allocated_stock=remove_allocated_stock,
            remove_incomplete_outputs=remove_incomplete_outputs,
            group='build',
        )

    # endregion fsm

    @transaction.atomic
    def deallocate_stock(self, build_line=None, output=None):
        """Deallocate stock from this Build.

        Args:
            build_line: Specify a particular BuildLine instance to un-allocate stock against
            output: Specify a particular StockItem (output) to un-allocate stock against
        """
        allocations = self.allocated_stock.filter(install_into=output)

        if build_line:
            allocations = allocations.filter(build_line=build_line)

        allocations.delete()

    @transaction.atomic
    def create_build_output(self, quantity, **kwargs) -> QuerySet:
        """Create a new build output against this BuildOrder.

        Arguments:
            quantity: The quantity of the item to produce

        Kwargs:
            batch: Override batch code
            serials: Serial numbers
            location: Override location
            auto_allocate: Automatically allocate stock with matching serial numbers

        Returns:
            A QuerySet of the created output (StockItem) objects.
        """
        trackable_parts = self.part.get_trackable_parts()

        # Create (and cache) a map of valid parts for allocation
        valid_parts = {}

        for bom_item in trackable_parts:
            parts = bom_item.get_valid_parts_for_allocation()
            valid_parts[bom_item.pk] = [part.pk for part in parts]

        user = kwargs.get('user')
        batch = kwargs.get('batch', self.batch)
        location = kwargs.get('location')
        serials = kwargs.get('serials')
        auto_allocate = kwargs.get('auto_allocate', False)

        if location is None:
            location = self.destination or self.part.get_default_location()

        if self.part.has_trackable_parts and not serials:
            raise ValidationError({
                'serials': _('Serial numbers must be provided for trackable parts')
            })

        outputs = []

        # We are generating multiple serialized outputs
        if serials:
            """Create multiple build outputs with a single quantity of 1."""

            allocations = []

            # Record a tracking event for each new output
            outputs = stock.models.StockItem._create_serial_numbers(
                serials,
                tracking=lambda output: {
                    'entry_type': StockHistoryCode.BUILD_OUTPUT_CREATED,
                    'user': user,
                    'deltas': {
                        'quantity': 1,
                        'buildorder': self,
                        'batch': output.batch,
                        'serial': output.serial,
                        'location': location,
                    },
                },
                part=self.part,
                build=self,
                batch=batch,
                location=location,
                is_building=True,
            )

            for output in outputs:
                # Auto-allocate stock based on serial number
                if auto_allocate:
                    if new_allocations := self.auto_allocate_tracked_output(
                        output, location=self.take_from
                    ):
                        allocations.extend(new_allocations)

            # Generate stock allocations
            BuildItem.objects.bulk_create(allocations, batch_size=250)

        else:
            """Create a single build output of the given quantity."""

            output = stock.models.StockItem(
                quantity=quantity,
                location=location,
                part=self.part,
                build=self,
                batch=batch,
                is_building=True,
            )

            with output.tracking_event(
                StockHistoryCode.BUILD_OUTPUT_CREATED,
                user,
                deltas={
                    'quantity': float(quantity),
                    'buildorder': self,
                    'batch': batch,
                    'location': location,
                },
            ):
                output.save()

            # Ensure we return a QuerySet object here, too
            outputs = stock.models.StockItem.objects.filter(pk=output.pk)

        if self.status == BuildStatus.PENDING:
            self.status = BuildStatus.PRODUCTION.value
            self.save()

        return outputs

    @transaction.atomic
    def delete_output(self, output):
        """Remove a build output from the database.

        Executes:
        - Deallocate any build items against the output
        - Delete the output StockItem
        """
        if not output:
            raise ValidationError(_('No build output specified'))

        if not output.is_building:
            raise ValidationError(_('Build output is already completed'))

        if output.build != self:
            raise ValidationError(_('Build output does not match Build Order'))

        # Deallocate all build items against the output
        self.deallocate_stock(output=output)

        # Remove the build output from the database
        # This is a special case where serialized stock can be deleted,
        # independent of the global setting which normally prevents deletion of serialized stock items
        output.delete(ignore_serial_check=True)

    @transaction.atomic
    def trim_allocated_stock(self):
        """Called after save to reduce allocated stock if the build order is now overallocated."""
        # Only need to worry about untracked stock here

        items_to_save = []
        items_to_delete = []

        lines = self.untracked_line_items.all()
        lines = lines.exclude(
            part.models.BomItem.consumable_filter(prefix='bom_item__')
        )
        lines = lines.annotate(allocated=annotate_allocated_quantity())

        for build_line in lines:
            reduce_by = build_line.allocated - build_line.quantity

            if reduce_by <= 0:
                continue

            # Find BuildItem objects to trim
            # Lock these rows (in pk order, to avoid deadlocks against other
            # allocation operations) so a concurrent allocation update cannot
            # be silently overwritten by the quantity decrement below
            items = (
                BuildItem.objects
                .select_for_update()
                .filter(build_line=build_line)
                .order_by('pk')
            )

            for item in items:
                # Previous item completed the job
                if reduce_by <= 0:
                    break

                # Easy case - this item can just be reduced.
                if item.quantity > reduce_by:
                    item.quantity -= reduce_by
                    items_to_save.append(item)
                    break

                # Harder case, this item needs to be deleted, and any remainder
                # taken from the next items in the list.
                reduce_by -= item.quantity
                items_to_delete.append(item)

        # Save the updated BuildItem objects
        BuildItem.objects.bulk_update(items_to_save, ['quantity'])

        # Delete the remaining BuildItem objects
        BuildItem.objects.filter(pk__in=[item.pk for item in items_to_delete]).delete()

    @property
    def allocated_stock(self) -> QuerySet:
        """Returns a QuerySet object of all BuildItem objects which point back to this Build."""
        return BuildItem.objects.filter(build_line__build=self)

    @transaction.atomic
    def scrap_build_output(
        self, output: stock.models.StockItem, quantity, location, **kwargs
    ):
        """Mark a particular build output as scrapped / rejected.

        - Mark the output as "complete"
        - *Do Not* update the "completed" count for this order
        - Set the item status to "scrapped"
        - Add a transaction entry to the stock item history
        """
        if not output:
            raise ValidationError(_('No build output specified'))

        # Re-check the state of the output itself:
        # It may have changed since the scrap request was validated
        # (e.g. a duplicated background task, or a concurrent request)
        if not output.is_building:
            raise ValidationError(_('Build output has already been completed'))

        if output.build != self:
            raise ValidationError(_('Build output does not match Build Order'))

        self.check_output_allocations(output)

        # If quantity is not specified, assume the entire output quantity
        if quantity is None:
            quantity = output.quantity

        if quantity <= 0:
            raise ValidationError({'quantity': _('Quantity must be greater than zero')})

        if quantity > output.quantity:
            raise ValidationError({
                'quantity': _('Quantity cannot be greater than the output quantity')
            })

        user = kwargs.get('user')
        notes = kwargs.get('notes', '')
        discard_allocations = kwargs.get('discard_allocations', False)

        if quantity < output.quantity:
            # Split output into two items
            output = output.splitStock(
                quantity, location=location, user=user, allow_production=True
            )
            output.build = self

        with output.tracking_event(
            StockHistoryCode.BUILD_OUTPUT_REJECTED,
            user,
            notes=notes,
            deltas={
                'quantity': float(quantity),
                'location': location,
                'status': StockStatus.REJECTED.value,
                'buildorder': self,
            },
        ):
            # Update build output item
            output.is_building = False
            output.status = StockStatus.REJECTED.value
            output.location = location
            output.save(add_note=False)

            allocated_items = output.items_to_install.all()

            # Complete or discard allocations
            if not discard_allocations:
                self.complete_allocations(build_items=allocated_items, user=user)

            # Delete allocations
            allocated_items.all().delete()

    def check_output_allocations(self, output: stock.models.StockItem) -> None:
        """Ensure that all stock allocated to a build output belongs to this build.

        Arguments:
            output: The StockItem instance (build output) to check

        Raises:
            ValidationError: If any allocation belongs to a different build
        """
        if output.items_to_install.exclude(build_line__build=self).exists():
            raise ValidationError(
                _('Build output has stock allocated from a different build order')
            )

    def can_complete_output(
        self,
        output: stock.models.StockItem,
        quantity: Optional[decimal.Decimal] = None,
        required_tests=None,
    ) -> None:
        """Determine if the given build output can be completed.

        Arguments:
            output: The StockItem instance (build output) to check
            quantity: The quantity to complete (defaults to entire output quantity)
            required_tests: Optional list of required tests to check against (defaults to the part's required tests)

        Returns:
            True if the build output can be completed, False otherwise

        Raises:
            ValidationError: If the build output cannot be completed, with an appropriate message
        """
        # Re-check the state of the output itself:
        # It may have changed since the completion request was validated
        # (e.g. a duplicated background task, or a concurrent request)
        if not output.is_building:
            raise ValidationError(_('Build output has already been completed'))

        if output.build != self:
            raise ValidationError(_('Build output does not match Build Order'))

        self.check_output_allocations(output)

        prevent_incomplete = get_global_setting(
            'PREVENT_BUILD_COMPLETION_HAVING_INCOMPLETED_TESTS'
        )

        if prevent_incomplete and not output.passedAllRequiredTests(
            required_tests=required_tests
        ):
            raise ValidationError(_('Build output has not passed all required tests'))

        # Ensure that none of the allocated items are themselves still "in production"
        allocated_items = output.items_to_install.all().filter(
            stock_item__is_building=True
        )

        if allocated_items.exists():
            raise ValidationError(_('Allocated stock items are still in production'))

        if quantity is not None and quantity != output.quantity:
            # Cannot split a build output with allocated items
            if output.items_to_install.exists():
                raise ValidationError({
                    'quantity': _(
                        'Cannot partially complete a build output with allocated items'
                    )
                })

            if quantity <= 0:
                raise ValidationError({
                    'quantity': _('Quantity must be greater than zero')
                })

            if quantity > output.quantity:
                raise ValidationError({
                    'quantity': _('Quantity cannot be greater than the output quantity')
                })

    @transaction.atomic
    def complete_build_output(
        self,
        output: stock.models.StockItem,
        user: User,
        quantity: Optional[decimal.Decimal] = None,
        **kwargs,
    ):
        """Complete a particular build output.

        Arguments:
            output: The StockItem instance (build output) to complete
            user: The user who is completing the build output
            quantity: The quantity to complete (defaults to entire output quantity)

        Notes:
            - Remove allocated StockItems
            - Mark the output as complete
        """
        # Select the location for the build output
        location = kwargs.get('location', self.destination)
        status = kwargs.get('status', StockStatus.OK.value)
        notes = kwargs.get('notes', '')

        required_tests = kwargs.get('required_tests', output.part.getRequiredTests())

        self.can_complete_output(
            output, quantity=quantity, required_tests=required_tests
        )

        # If a partial quantity is provided, split the stock output
        if quantity is not None and quantity != output.quantity:
            # Split the stock item
            output = output.splitStock(quantity, user=user, allow_production=True)

        allocated_items = output.items_to_install.all().select_related(
            'stock_item', 'stock_item__part'
        )

        self.complete_allocations(build_items=allocated_items, user=user)

        # Delete the BuildItem objects from the database
        allocated_items.all().delete()

        # Ensure that the output is updated correctly
        output.build = self
        output.is_building = False
        output.location = location

        # Assign the stock status
        output.set_status(status)

        deltas = {
            'status': status,
            'buildorder': self,
            'quantity': float(output.quantity),
        }

        if location:
            deltas['location'] = location

        with output.tracking_event(
            StockHistoryCode.BUILD_OUTPUT_COMPLETED, user, notes=notes, deltas=deltas
        ):
            output.save(add_note=False)

        trigger_event(BuildEvents.OUTPUT_COMPLETED, id=output.pk, build_id=self.pk)

        # Increase the completed quantity for this build
        # Increment at the database level to prevent lost updates
        # (multiple outputs may be completed concurrently)
        self.completed = F('completed') + output.quantity
        self.save(update_fields=['completed'])
        self.refresh_from_db(fields=['completed'])

    @transaction.atomic
    def allocate_stock(self, items: list[dict]):
        """Allocated provided stock items against this Build.

        Arguments:
            items: A list of dictionaries containing the following keys:
                - build_line: The BuildLine instance to allocate against
                - stock_item: The StockItem instance to allocate
                - quantity: The quantity to allocate
                - output: Optional StockItem (build output) to install into

        This function will create new BuildItem objects, or update existing ones
        """
        to_create = {}
        to_update = {}

        # Lock this build's database row: allocation requests are serialized
        # against each other (and against consume / complete operations),
        # so concurrent requests cannot both read the same starting quantity
        Build.objects.select_for_update().get(pk=self.pk)

        # Bulk-fetch any BuildItems which already exist for these (build_line, stock_item)
        # pairs, keyed by (build_line_id, stock_item_id, install_into_id). Looking these up
        # from a dict below avoids the one-query-per-item cost of a per-entry .filter().first()
        # call, which otherwise dominates the query count for a large allocation request.
        existing_items = {
            (
                existing.build_line_id,
                existing.stock_item_id,
                existing.install_into_id,
            ): existing
            for existing in BuildItem.objects.filter(
                build_line__in={item['build_line'] for item in items},
                stock_item__in={item['stock_item'] for item in items},
            )
        }

        # Net additional quantity being requested against each StockItem by this call
        # (regardless of whether it lands in a new or an existing BuildItem row)
        requested = {}
        stock_items = {}

        for item in items:
            build_line = item['build_line']
            stock_item = item['stock_item']
            quantity = item['quantity']
            output = item.get('output', None)

            # Ignore allocation for consumable BOM items
            if build_line.bom_item.is_consumable:
                continue

            filters = {
                'build_line': build_line,
                'stock_item': stock_item,
                'install_into': output,
            }

            key = (build_line.pk, stock_item.pk, output.pk if output else None)

            # If a BuildItem already exists for this allocation, update it
            if build_item := existing_items.get(key):
                build_item.quantity += quantity
                to_update[build_item.pk] = build_item
            elif build_item := to_create.get(key):
                # Duplicate entry within this request - merge the quantities
                build_item.quantity += quantity
            else:
                # This is a new BuildItem
                to_create[key] = BuildItem(quantity=quantity, **filters)

            stock_items[stock_item.pk] = stock_item
            requested[stock_item.pk] = requested.get(stock_item.pk, 0) + quantity

        # Lock each referenced StockItem (in a consistent order, to avoid deadlocks
        # against other allocation requests touching an overlapping set of items),
        # and re-validate that the requested allocation still fits within the
        # (now-locked, now-current) unallocated quantity of each item.
        #
        # Both the locking and the allocated-quantity lookup are done in bulk (rather
        # than one query per StockItem) - critical for keeping the query count bounded
        # when a single request references a large number of stock items.
        pks = sorted(requested.keys())

        locked_quantities = dict(
            stock.models.StockItem.objects
            .select_for_update()
            .filter(pk__in=pks)
            .order_by('pk')
            .values_list('pk', 'quantity')
        )

        if len(locked_quantities) != len(pks):
            raise ValidationError({'stock_item': _('Stock item no longer exists')})

        allocated_quantities = stock.models.StockItem.bulk_allocation_count(
            stock_items.values()
        )

        for pk in pks:
            stock_item = stock_items[pk]
            stock_item.quantity = locked_quantities[pk]

            available = max(
                stock_item.quantity - allocated_quantities.get(pk, decimal.Decimal(0)),
                decimal.Decimal(0),
            )

            if requested[pk] > available:
                q = InvenTree.helpers.clean_decimal(available)
                raise ValidationError({
                    'quantity': _(f'Available quantity ({q}) exceeded')
                })

        BuildItem.objects.bulk_create(to_create.values(), batch_size=250)
        BuildItem.objects.bulk_update(to_update.values(), ['quantity'], batch_size=250)

    @transaction.atomic
    def auto_allocate_stock(
        self, item_type: str = BuildItemTypes.UNTRACKED, **kwargs
    ) -> None:
        """Automatically allocate stock items against this build order.

        Arguments:
            item_type: The type of BuildItem to allocate (default = untracked)
        """
        if item_type in [self.BuildItemTypes.UNTRACKED, self.BuildItemTypes.ALL]:
            self.auto_allocate_untracked_stock(**kwargs)

        if item_type in [self.BuildItemTypes.TRACKED, self.BuildItemTypes.ALL]:
            self.auto_allocate_tracked_stock(**kwargs)

    def auto_allocate_tracked_output(self, output, **kwargs):
        """Auto-allocate tracked stock items against a particular build output.

        This may occur at the time of build output creation, or later when triggered manually.
        """
        location = kwargs.get('location')
        exclude_location = kwargs.get('exclude_location')

        # Exclude expired stock (unless it may be used for building)
        expiry_filter = stock.models.StockItem.allowed_expiry_filter(
            'STOCK_ALLOW_EXPIRED_BUILD'
        )
        substitutes = kwargs.get('substitutes', True)
        optional_items = kwargs.get('optional_items', False)

        # Newly created allocations (not yet committed to the database)
        allocations = []

        # Return early if the output should not be auto-allocated
        if not output.serialized:
            return allocations

        tracked_line_items = self.tracked_line_items.filter(
            part.models.BomItem.consumable_filter(
                consumable=False, prefix='bom_item__'
            ),
            bom_item__sub_part__virtual=False,
        )

        for line_item in tracked_line_items:
            bom_item = line_item.bom_item

            if bom_item.is_consumable:
                # Do not auto-allocate stock to consumable BOM items
                continue

            if bom_item.optional and not optional_items:
                # User has specified that optional_items are to be ignored
                continue

            # If the line item is already fully allocated, we can continue
            if line_item.is_fully_allocated():
                continue

            # If there is already allocated stock against this build output, skip it
            if line_item.allocated_quantity(output=output) > 0:
                continue

            # Find available parts (may include variants and substitutes)
            available_parts = bom_item.get_valid_parts_for_allocation(
                allow_variants=True, allow_substitutes=substitutes
            )

            # Find stock items which match the output serial number
            available_stock = stock.models.StockItem.objects.filter(
                part__in=list(available_parts),
                part__active=True,
                part__virtual=False,
                serial=output.serial,
            ).exclude(Q(serial=None) | Q(serial=''))

            available_stock = available_stock.filter(expiry_filter)

            if location:
                # Filter only stock items located "below" the specified location
                sublocations = location.get_descendants(include_self=True)
                available_stock = available_stock.filter(
                    location__in=list(sublocations)
                )

            if exclude_location:
                # Exclude any stock items from the provided location
                sublocations = exclude_location.get_descendants(include_self=True)
                available_stock = available_stock.exclude(
                    location__in=list(sublocations)
                )

            # Filter stock items to only those which are in stock
            # Note that we can accept "in production" items here
            available_items = list(
                filter(
                    lambda item: item.is_in_stock(check_in_production=False),
                    available_stock,
                )
            )

            # Allow plugins to filter / reorder the candidate stock items
            available_items = apply_allocate_mixin(
                'filter_build_allocation', line_item, available_items, **kwargs
            )

            if len(available_items) == 1:
                allocations.append(
                    BuildItem(
                        build_line=line_item,
                        stock_item=available_items[0],
                        quantity=1,
                        install_into=output,
                    )
                )

        return allocations

    def auto_allocate_tracked_stock(self, **kwargs):
        """Automatically allocate tracked stock items against serialized build outputs.

        This function allocates tracked stock items automatically against serialized build outputs,
        following a set of "guidelines":

        - Only "tracked" BOM items are considered (untracked BOM items must be allocated separately)
        - Only build outputs with serial numbers are considered
        - Unallocated tracked components are allocated against build outputs with matching serial numbers
        """
        new_items = []

        # Select only "tracked" line items
        for output in self.incomplete_outputs.all():
            new_items.extend(self.auto_allocate_tracked_output(output, **kwargs))

        # Bulk-create the new BuildItem objects
        BuildItem.objects.bulk_create(new_items, batch_size=250)

    def auto_allocate_untracked_stock(self, **kwargs):
        """Automatically allocate untracked stock items against this build order.

        This function allocates untracked stock items automatically against a BuildOrder,
        following a set of "guidelines":

        - Only "untracked" BOM items are considered (tracked BOM items must be allocated separately)
        - If a particular BOM item is already fully allocated, it is skipped
        - Extract all available stock items for the BOM part
            - If variant stock is allowed, extract stock for those too
            - If substitute parts are available, extract stock for those also
        - If a single stock item is found, we can allocate that and move on!
        - If multiple stock items are found, we *may* be able to allocate:
            - If the calling function has specified that items are interchangeable
        """
        location = kwargs.get('location')
        exclude_location = kwargs.get('exclude_location')
        interchangeable = kwargs.get('interchangeable', False)
        substitutes = kwargs.get('substitutes', True)
        optional_items = kwargs.get('optional_items', False)
        stock_sort_by = kwargs.get('stock_sort_by', stock.models.STOCK_SORT_DEFAULT)
        line_ids = kwargs.get('line_ids')

        # Exclude expired stock (unless it may be used for building)
        expiry_filter = stock.models.StockItem.allowed_expiry_filter(
            'STOCK_ALLOW_EXPIRED_BUILD'
        )

        def stock_sort(item, bom_item, variant_parts):
            if item.part == bom_item.sub_part:
                return 1
            elif item.part in variant_parts:
                return 2
            return 3

        # Select only "untracked" line items
        untracked_lines = self.untracked_line_items.all()

        if line_ids:
            untracked_lines = untracked_lines.filter(pk__in=line_ids)

        untracked_lines = untracked_lines.select_related(
            'bom_item', 'bom_item__sub_part'
        ).prefetch_related('bom_item__substitutes__part')

        # Pre-compute the outstanding (unallocated) quantity for every line in a single
        # query, instead of one aggregate query per line via BuildLine.unallocated_quantity()
        untracked_lines = untracked_lines.annotate(
            allocated=annotate_allocated_quantity(),
            required=annotate_required_quantity(),
        )

        # First pass: resolve the candidate stock items for each line. We defer the actual
        # allocation quantity math until every candidate stock item's outstanding allocated
        # quantity can be resolved in a single bulk query (see below), rather than querying
        # it (x3) per stock item as each line is processed.
        line_data = []
        candidate_stock = {}

        for line_item in untracked_lines:
            # Find the referenced BomItem
            bom_item = line_item.bom_item

            if bom_item.is_consumable:
                # Do not auto-allocate stock to consumable BOM items
                continue

            if bom_item.optional and not optional_items:
                # User has specified that optional_items are to be ignored
                continue

            unallocated_quantity = max(line_item.required - line_item.allocated, 0)

            if unallocated_quantity <= 0:
                # This BomItem is fully allocated, we can continue
                continue

            variant_parts = (
                list(bom_item.sub_part.get_descendants(include_self=False))
                if bom_item.allow_variants
                else []
            )

            # Check which parts we can "use" (may include variants and substitutes)
            available_parts = bom_item.get_valid_parts_for_allocation(
                allow_variants=True,
                allow_inactive=False,
                allow_substitutes=substitutes,
                variant_parts=variant_parts,
            )

            # Look for available stock items
            # select_related('part') avoids a per-item query in the stock_sort() key
            # function below, which inspects item.part for every candidate.
            available_stock = stock.models.StockItem.objects.select_related(
                'part'
            ).filter(stock.models.StockItem.IN_STOCK_FILTER, expiry_filter)

            # Filter by list of available parts
            available_stock = available_stock.filter(part__in=list(available_parts))

            # Ensure part is active and not virtual
            available_stock = available_stock.filter(
                part__active=True, part__virtual=False
            )

            # Filter out "serialized" stock items, these cannot be auto-allocated
            available_stock = available_stock.filter(
                Q(serial=None) | Q(serial='')
            ).distinct()

            if location:
                # Filter only stock items located "below" the specified location
                sublocations = location.get_descendants(include_self=True)
                available_stock = available_stock.filter(
                    location__in=list(sublocations)
                )

            if exclude_location:
                # Exclude any stock items from the provided location
                sublocations = exclude_location.get_descendants(include_self=True)
                available_stock = available_stock.exclude(
                    location__in=list(sublocations)
                )

            # Apply secondary ORM ordering before the Python match-quality stable-sort.
            if stock_sort_by == stock.models.StockSortOrder.EXPIRY_SOONEST:
                available_stock = available_stock.order_by(
                    F('expiry_date').asc(nulls_last=True)
                )
            else:
                available_stock = available_stock.order_by(stock_sort_by)

            """
            Next, we sort the available stock items with the following priority:
            1. Direct part matches (+1)
            2. Variant part matches (+2)
            3. Substitute part matches (+3)

            This ensures that allocation priority is first given to "direct" parts.
            Python's stable sort preserves the secondary ORM ordering within each group.
            """
            available_stock = sorted(
                available_stock,
                key=lambda item, b=bom_item, v=variant_parts: stock_sort(item, b, v),
            )

            # Allow plugins to filter / reorder the candidate stock items
            available_stock = apply_allocate_mixin(
                'filter_build_allocation', line_item, available_stock, **kwargs
            )

            if len(available_stock) != 1 and not interchangeable:
                # Multiple stock items are available, but they are not interchangeable -
                # the user must manually decide how to allocate them.
                continue

            for stock_item in available_stock:
                candidate_stock[stock_item.pk] = stock_item

            line_data.append((line_item, unallocated_quantity, available_stock))

        # Bulk-resolve the outstanding allocated quantity for every candidate stock item
        # identified above, in a fixed number of queries rather than 3 queries per item.
        allocated_by_pk = stock.models.StockItem.bulk_allocation_count(
            candidate_stock.values()
        )

        new_items = []

        for line_item, unallocated_quantity, available_stock in line_data:
            # Either there is only a single stock item available, or all items are
            # "interchangeable" and we don't care where we take stock from
            for stock_item in available_stock:
                # How much of the stock item is "available" for allocation?
                stock_unallocated = max(
                    stock_item.quantity - allocated_by_pk.get(stock_item.pk, 0), 0
                )
                quantity = min(unallocated_quantity, stock_unallocated)

                if quantity > 0:
                    try:
                        new_items.append(
                            BuildItem(
                                build_line=line_item,
                                stock_item=stock_item,
                                quantity=quantity,
                            )
                        )

                        # Subtract the required quantity
                        unallocated_quantity -= quantity

                    except (ValidationError, serializers.ValidationError) as exc:
                        # Re-raise with a Django-compatible validation payload
                        raise ValidationError(
                            serializers.as_serializer_error(exc)
                        ) from exc

                if unallocated_quantity <= 0:
                    # We have now fully-allocated this BomItem - no need to continue!
                    break

        # Bulk-create the new BuildItem objects
        BuildItem.objects.bulk_create(new_items, batch_size=250)

    def unallocated_lines(self, tracked: Optional[bool] = None) -> QuerySet:
        """Returns a list of BuildLine objects which have not been fully allocated."""
        lines = self.build_lines.all()

        # Remove any 'consumable' line items
        lines = lines.exclude(
            part.models.BomItem.consumable_filter(prefix='bom_item__')
        )

        if tracked is True:
            lines = lines.filter(bom_item__sub_part__trackable=True)
        elif tracked is False:
            lines = lines.filter(bom_item__sub_part__trackable=False)

        lines = lines.prefetch_related('allocations')

        lines = lines.annotate(
            allocated=annotate_allocated_quantity(),
            required=annotate_required_quantity(),
        ).filter(allocated__lt=F('required'))

        return lines

    def is_fully_allocated(self, tracked: Optional[bool] = None) -> bool:
        """Test if the BuildOrder has been fully allocated.

        Arguments:
            tracked: If True, only consider tracked BuildLine items. If False, only consider untracked BuildLine items.

        Returns:
            True if the BuildOrder has been fully allocated, otherwise False
        """
        return self.unallocated_lines(tracked=tracked).count() == 0

    def is_output_fully_allocated(self, output) -> bool:
        """Determine if the specified output (StockItem) has been fully allocated for this build.

        Arguments:
            output: StockItem object (the "in production" output to test against)

        To determine if the output has been fully allocated,
        we need to test all "trackable" BuildLine objects
        """
        lines = self.build_lines.filter(bom_item__sub_part__trackable=True)
        lines = lines.exclude(
            part.models.BomItem.consumable_filter(prefix='bom_item__')
        )

        # Find any lines which have not been fully allocated
        for line in lines:
            # Grab all BuildItem objects which point to this output
            allocations = BuildItem.objects.filter(build_line=line, install_into=output)

            allocated = allocations.aggregate(
                q=Coalesce(Sum('quantity'), 0, output_field=models.DecimalField())
            )

            # The amount allocated against an output must at least equal the BOM quantity
            if allocated['q'] < line.bom_item.unit_quantity:
                return False

        # At this stage, we can assume that the output is fully allocated
        return True

    def is_overallocated(self) -> bool:
        """Test if the BuildOrder has been over-allocated.

        Returns:
            True if any BuildLine has been over-allocated.
        """
        lines = self.build_lines.all().exclude(
            part.models.BomItem.consumable_filter(prefix='bom_item__')
        )

        lines = lines.prefetch_related('allocations')

        # Find any lines which have been over-allocated
        lines = lines.annotate(
            allocated=annotate_allocated_quantity(),
            required=annotate_required_quantity(),
        ).filter(allocated__gt=F('required'))

        return lines.count() > 0

    @property
    def is_active(self) -> bool:
        """Is this build active?

        An active build is either:
        - PENDING
        - HOLDING
        """
        return self.status in BuildStatusGroups.ACTIVE_CODES

    @property
    def is_complete(self) -> bool:
        """Returns True if the build status is COMPLETE."""
        return self.status == BuildStatus.COMPLETE.value

    @transaction.atomic
    def create_build_line_items(self, prevent_duplicates: bool = True) -> None:
        """Create BuildLine objects for each BOM line in this BuildOrder."""
        lines = []

        # Find all non-virtual BOM items for the parent part
        bom_items = self.part.get_bom_items(include_virtual=False)

        logger.info(
            'Creating BuildLine objects for BuildOrder %s (%s items)',
            self.pk,
            len(bom_items),
        )

        # Iterate through each part required to build the parent part
        for bom_item in bom_items:
            if prevent_duplicates:
                if BuildLine.objects.filter(build=self, bom_item=bom_item).exists():
                    logger.info(
                        'BuildLine already exists for BuildOrder %s and BomItem %s',
                        self.pk,
                        bom_item.pk,
                    )
                    continue

            # Calculate required quantity
            quantity = bom_item.get_required_quantity(self.quantity)

            lines.append(BuildLine(build=self, bom_item=bom_item, quantity=quantity))

        BuildLine.objects.bulk_create(lines, batch_size=250)

        if len(lines) > 0:
            logger.info('Created %s BuildLine objects for BuildOrder', len(lines))

    @transaction.atomic
    def update_build_line_items(self) -> None:
        """Rebuild required quantity field for each BuildLine object."""
        lines_to_update = []

        for line in self.build_lines.select_related('bom_item').all():
            line.quantity = line.bom_item.get_required_quantity(self.quantity)
            lines_to_update.append(line)

        BuildLine.objects.bulk_update(lines_to_update, ['quantity'])

        logger.info('Updated %s BuildLine objects for BuildOrder', len(lines_to_update))


@receiver(post_save, sender=Build, dispatch_uid='build_post_save_log')
def after_save_build(sender, instance: Build, created: bool, **kwargs):
    """Callback function to be executed after a Build instance is saved."""
    # Escape if we are importing data
    if InvenTree.ready.isImportingData() or not InvenTree.ready.canAppAccessDatabase(
        allow_test=True
    ):
        return

    if instance:
        if created:
            # A new Build has just been created

            # Generate initial BuildLine objects for the Build
            instance.create_build_line_items()

            # Notify the responsible users that the build order has been created
            InvenTree.helpers_model.notify_responsible(
                instance,
                sender,
                exclude=instance.issued_by,
                extra_users=instance.part.get_subscribers(),
            )

        else:
            # Update BuildLine objects if the Build quantity has changed
            instance.update_build_line_items()


class BuildLineReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the BuildLine model.

    Attributes:
        allocated_quantity: The quantity of the part which has been allocated to this build
        allocations: A query set of all StockItem objects which have been allocated to this build line
        bom_item: The BomItem associated with this line item
        build: The BuildOrder instance associated with this line item
        build_line: The build line instance itself
        part: The sub-part (component) associated with the linked BomItem instance
        quantity: The quantity required for this line item
    """

    allocated_quantity: decimal.Decimal
    allocations: report.mixins.QuerySet['BuildItem']
    bom_item: part.models.BomItem
    build: Build
    build_line: 'BuildLine'
    part: part.models.Part
    quantity: decimal.Decimal


class BuildLine(report.mixins.InvenTreeReportMixin, InvenTreeModel):
    """A BuildLine object links a BOMItem to a Build.

    When a new Build is created, the BuildLine objects are created automatically.
    - A BuildLine entry is created for each BOM item associated with the part
    - The quantity is set to the quantity required to build the part
    - BuildItem objects are associated with a particular BuildLine

    Once a build has been created, BuildLines can (optionally) be removed from the Build

    Attributes:
        build: Link to a Build object
        bom_item: Link to a BomItem object
        quantity: Number of units required for the Build
        consumed: Number of units which have been consumed against this line item
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Build Order Line Item')
        unique_together = [('build', 'bom_item')]

    @staticmethod
    def get_api_url():
        """Return the API URL used to access this model."""
        return reverse('api-build-line-list')

    # type
    def report_context(self) -> BuildLineReportContext:
        """Generate custom report context for this BuildLine object."""
        return {
            'allocated_quantity': self.allocated_quantity,
            'allocations': self.allocations,
            'bom_item': self.bom_item,
            'build': self.build,
            'build_line': self,
            'part': self.bom_item.sub_part,
            'quantity': self.quantity,
        }

    build = models.ForeignKey(
        Build,
        on_delete=models.CASCADE,
        related_name='build_lines',
        help_text=_('Build object'),
    )

    bom_item = models.ForeignKey(
        part.models.BomItem, on_delete=models.CASCADE, related_name='build_lines'
    )

    quantity = models.DecimalField(
        decimal_places=5,
        max_digits=15,
        default=1,
        validators=[MinValueValidator(0)],
        verbose_name=_('Quantity'),
        help_text=_('Required quantity for build order'),
    )

    consumed = models.DecimalField(
        decimal_places=5,
        max_digits=15,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_('Consumed'),
        help_text=_('Quantity of consumed stock'),
    )

    @property
    def part(self):
        """Return the sub_part reference from the link bom_item."""
        return self.bom_item.sub_part

    def allocated_quantity(self, output: Optional[stock.models.StockItem] = None):
        """Calculate the total allocated quantity for this BuildLine."""
        # Queryset containing all BuildItem objects allocated against this BuildLine
        allocations = self.allocations.all()

        if output is not None:
            allocations = allocations.filter(install_into=output)

        allocated = allocations.aggregate(
            q=Coalesce(Sum('quantity'), 0, output_field=models.DecimalField())
        )

        return allocated['q']

    def unallocated_quantity(self):
        """Return the unallocated quantity for this BuildLine.

        - Start with the required quantity
        - Subtract the consumed quantity
        - Subtract the allocated quantity

        Return the remaining quantity (or zero if negative)
        """
        return max(self.quantity - self.consumed - self.allocated_quantity(), 0)

    def is_fully_allocated(self) -> bool:
        """Return True if this BuildLine is fully allocated."""
        if self.bom_item.is_consumable:
            return True

        required = max(0, self.quantity - self.consumed)

        return self.allocated_quantity() >= required

    def is_overallocated(self):
        """Return True if this BuildLine is over-allocated."""
        required = max(0, self.quantity - self.consumed)

        return self.allocated_quantity() > required

    def is_fully_consumed(self) -> bool:
        """Return True if this BuildLine is fully consumed."""
        return self.consumed >= self.quantity


class BuildItem(InvenTreeMetadataModel):
    """A BuildItem links multiple StockItem objects to a Build.

    These are used to allocate part stock to a build. Once the Build is completed, the parts are removed from stock and the BuildItemAllocation objects are removed.

    Attributes:
        build: Link to a Build object
        build_line: Link to a BuildLine object (this is a "line item" within a build)
        stock_item: Link to a StockItem object
        quantity: Number of units allocated
        install_into: Destination stock item (or None)
    """

    class Meta:
        """Model meta options."""

        unique_together = [('build_line', 'stock_item', 'install_into')]

    @staticmethod
    def get_api_url():
        """Return the API URL used to access this model."""
        return reverse('api-build-item-list')

    def save(self, *args, **kwargs):
        """Custom save method for the BuildItem model."""
        self.clean(raise_error=False)
        super().save()

    def clean(self, raise_error: bool = True):
        """Check validity of this BuildItem instance.

        The following checks are performed:
        - StockItem.part must be in the BOM of the Part object referenced by Build
        - Allocation quantity cannot exceed available quantity
        """
        self.validate_unique()

        super().clean()

        try:
            # If the 'part' is trackable, then the 'install_into' field must be set!
            if (
                self.stock_item.part
                and self.stock_item.part.trackable
                and not self.install_into
            ):
                raise ValidationError(
                    _(
                        'Build item must specify a build output, as master part is marked as trackable'
                    )
                )

            # The build output must belong to the same build as the build line
            if (
                self.install_into
                and self.build_line
                and self.install_into.build_id != self.build_line.build_id
            ):
                raise ValidationError({
                    'install_into': _('Build output does not match the parent build')
                })

            # Expired stock may only be newly allocated if permitted
            # (existing allocations of since-expired stock remain editable)
            if self._state.adding:
                self.stock_item.check_expired_allowed(
                    'STOCK_ALLOW_EXPIRED_BUILD', field='stock_item'
                )

            self.check_allocated_quantity(raise_error=raise_error)

        except stock.models.StockItem.DoesNotExist:
            raise ValidationError('Stock item must be specified')
        except part.models.Part.DoesNotExist:
            raise ValidationError('Part must be specified')

        """
        Attempt to find the "BomItem" which links this BuildItem to the build.

        - If a BomItem is already set, and it is valid, then we are ok!
        """

        valid = False

        if self.bom_item and self.build:
            """
            A BomItem object has already been assigned. This is valid if:

            a) It points to the same "part" as the referenced build
            b) Either:
                i) The sub_part points to the same part as the referenced StockItem
                ii) The BomItem allows variants and the part referenced by the StockItem
                    is a variant of the sub_part referenced by the BomItem
                iii) The Part referenced by the StockItem is a valid substitute for the BomItem
            """

            if self.build.part == self.bom_item.part or (
                self.bom_item.inherited
                and self.build.part
                in self.bom_item.part.get_descendants(include_self=False)
            ):
                valid = self.bom_item.is_stock_item_valid(self.stock_item)

        # If the existing BomItem is *not* valid, try to find a match
        if not valid and self.build and self.stock_item:
            ancestors = self.stock_item.part.get_ancestors(
                include_self=True, ascending=True
            )

            for idx, ancestor in enumerate(ancestors):
                build_line = BuildLine.objects.filter(
                    build=self.build, bom_item__part=ancestor
                )

                if build_line.exists():
                    line = build_line.first()

                    if idx == 0 or line.bom_item.allow_variants:
                        valid = True
                        self.build_line = line
                        break

        # BomItem did not exist or could not be validated.
        # Search for a new one
        if not valid:
            raise ValidationError({
                'stock_item': _('Selected stock item does not match BOM line')
            })

    def check_allocated_quantity(self, raise_error: bool = False):
        """Ensure that the allocated quantity is valid.

        Will reduce the allocated quantity if it exceeds available stock.

        Arguments:
            raise_error: If True, raise ValidationError on failure

        Raises:
            ValidationError: If the allocated quantity is invalid and raise_error is True
        """
        error = None

        # Allocated quantity must be positive
        if self.quantity <= 0:
            self.quantity = 0
            error = {'quantity': _('Allocated quantity must be greater than zero')}

        # Quantity must be 1 for serialized stock
        if self.stock_item.serialized and self.quantity != 1:
            self.quantity = 1
            raise ValidationError({
                'quantity': _('Quantity must be 1 for serialized stock')
            })

        # Allocated quantity cannot exceed available stock quantity
        if self.quantity > self.stock_item.quantity:
            q = InvenTree.helpers.normalize(self.quantity)
            a = InvenTree.helpers.normalize(self.stock_item.quantity)
            self.quantity = self.stock_item.quantity
            error = {
                'quantity': _(
                    f'Allocated quantity ({q}) must not exceed available stock quantity ({a})'
                )
            }

        # Ensure that we do not 'over allocate' a stock item
        available = decimal.Decimal(self.stock_item.quantity)
        quantity = decimal.Decimal(self.quantity)
        build_allocation_count = decimal.Decimal(
            self.stock_item.build_allocation_count(exclude_allocations={'pk': self.pk})
        )
        sales_allocation_count = decimal.Decimal(
            self.stock_item.sales_order_allocation_count()
        )
        transfer_allocation_count = decimal.Decimal(
            self.stock_item.transfer_order_allocation_count()
        )

        total_allocation = (
            build_allocation_count
            + sales_allocation_count
            + transfer_allocation_count
            + quantity
        )

        if total_allocation > available:
            error = {'quantity': _('Stock item is over-allocated')}

        if error and raise_error:
            raise ValidationError(error)

    @property
    def build(self):
        """Return the BuildOrder associated with this BuildItem."""
        return self.build_line.build if self.build_line else None

    @property
    def bom_item(self):
        """Return the BomItem associated with this BuildItem."""
        return self.build_line.bom_item if self.build_line else None

    def complete_allocation(
        self, quantity: Optional[decimal.Decimal] = None, notes: str = '', user=None
    ) -> None:
        """Complete the allocation of this BuildItem into the output stock item.

        A thin wrapper around Build.complete_allocations(), for completing a single BuildItem.

        Arguments:
            quantity: The quantity to allocate (default is the full quantity)
            notes: Additional notes to add to the transaction
            user: The user completing the allocation
        """
        quantities = {self.pk: quantity} if quantity is not None else None

        self.build.complete_allocations(
            BuildItem.objects.filter(pk=self.pk),
            quantities=quantities,
            notes=notes,
            user=user,
        )

    build_line = models.ForeignKey(
        BuildLine, on_delete=models.CASCADE, null=True, related_name='allocations'
    )

    stock_item = models.ForeignKey(
        'stock.StockItem',
        on_delete=models.CASCADE,
        related_name='allocations',
        verbose_name=_('Stock Item'),
        help_text=_('Source stock item'),
        limit_choices_to={'sales_order': None, 'belongs_to': None},
    )

    quantity = models.DecimalField(
        decimal_places=5,
        max_digits=15,
        default=1,
        validators=[MinValueValidator(0)],
        verbose_name=_('Quantity'),
        help_text=_('Stock quantity to allocate to build'),
    )

    install_into = models.ForeignKey(
        'stock.StockItem',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='items_to_install',
        verbose_name=_('Install into'),
        help_text=_('Destination stock item'),
        limit_choices_to={'is_building': True},
    )


class RepairOrderReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the RepairOrder model.

    Attributes:
        customer: The customer company associated with this repair order
        description: The description field of the RepairOrder
        lines: Query set of all RepairOrderLineItem objects associated with the RepairOrder
        order: The RepairOrder instance itself
        part: The Part object being repaired
        reference: The reference field of the RepairOrder
        symptoms: The reported symptoms / issues for this repair order
        title: The title (string representation) of the RepairOrder
    """

    customer: Optional[Company]
    description: str
    lines: report.mixins.QuerySet['RepairOrderLineItem']
    order: 'RepairOrder'
    part: part.models.Part
    reference: str
    symptoms: str
    title: str


class RepairOrder(
    InvenTreeAuditMixin,
    StatusCodeMixin,
    StateTransitionMixin,
    InvenTreeParameterMixin,
    InvenTreeAttachmentMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    report.mixins.InvenTreeReportMixin,
    InvenTreeMetadataMixin,
    InvenTreeReferenceIndexingMixin,
    InvenTreeModel,
):
    """A RepairOrder represents a repair request from a customer.

    Attributes:
        reference: Unique repair order reference
        customer: Reference to the customer company
        description: Long form description of the repair
        symptoms: Reported symptoms or issues
        status: Repair order status code
        creation_date: Date the order was created (auto)
        target_date: Expected or desired completion date
        completion_date: Date the order was completed
        responsible: User (or group) responsible for the repair
        issued_by: User who issued this repair order
        completed_by: User who completed this repair order
        take_from: Location to take stock from for this repair order (optional)
        priority: Priority of this repair order
        project_code: Project code associated with this repair order (optional)
    """

    STATUS_CLASS = RepairOrderStatus
    REFERENCE_PATTERN_SETTING = 'REPAIRORDER_REFERENCE_PATTERN'

    AUDIT_EXCLUDE_FIELDS = (
        # Derived from 'barcode_data'
        'barcode_hash',
    )

    class Meta:
        """Model meta options."""

        verbose_name = _('Repair Order')

    def __str__(self):
        """String representation of a RepairOrder."""
        return self.reference

    def get_absolute_url(self):
        """Return the web URL associated with this RepairOrder."""
        return InvenTree.helpers.pui_url(f'/manufacturing/repair-order/{self.id}')

    def report_context(self) -> RepairOrderReportContext:
        """Generate custom report context data."""
        return {
            'customer': self.customer,
            'description': self.description,
            'lines': self.lines.all(),
            'order': self,
            'part': self.part,
            'reference': self.reference,
            'symptoms': self.symptoms,
            'title': str(self),
        }

    def save(self, *args, **kwargs):
        """Custom save method for the RepairOrder model.

        Enforces locking: completed/cancelled orders cannot be modified
        (except for status transitions driven by the FSM).
        """
        self.reference_int = self.validate_reference_field(self.reference)

        update = self.pk is not None

        if update and self.check_locked(True):
            # Allow status transitions through the FSM
            if self.get_db_instance().status != self.status:
                pass
            else:
                raise ValidationError({
                    'reference': _('This order is locked and cannot be modified')
                })

        if not self.pk and not self.creation_date:
            self.creation_date = InvenTree.helpers.current_date()

        super().save(*args, **kwargs)

    def clean(self):
        """Validate the RepairOrder model."""
        super().clean()

        # Prevent changing the repaired part after creation
        if self.has_field_changed('part'):
            raise ValidationError({'part': _('Repair order part cannot be changed')})

        if self.start_date and self.target_date and self.start_date > self.target_date:
            raise ValidationError({
                'target_date': _('Target date must be after start date')
            })

    def check_locked(self, db: bool = False) -> bool:
        """Check if this repair order is 'locked'.

        A locked order cannot be modified after it has been completed or cancelled.

        Arguments:
            db: If True, check with the database. If False, check the instance.
        """
        return self.check_complete(db=db)

    def check_complete(self, db: bool = False) -> bool:
        """Check if this repair order is in a terminal state.

        Arguments:
            db: If True, check with the database. If False, check the instance.
        """
        status = self.get_db_instance().status if db else self.status
        return status in (
            RepairOrderStatusGroups.COMPLETE + RepairOrderStatusGroups.CANCELLED
        )

    @classmethod
    def get_status_class(cls):
        """Return the RepairOrderStatusGroups class."""
        return RepairOrderStatusGroups

    @classmethod
    def overdue_filter(cls):
        """A generic implementation of an 'overdue' filter for the RepairOrder model."""
        today = InvenTree.helpers.current_date()
        return (
            Q(status__in=cls.get_status_class().OPEN)
            & ~Q(target_date=None)
            & Q(target_date__lt=today)
        )

    reference = models.CharField(
        max_length=100,
        unique=True,
        blank=False,
        null=False,
        help_text=_('Repair Order Reference'),
        verbose_name=_('Reference'),
        default=generate_next_repair_order_reference,
        validators=[validate_repair_order_reference],
    )

    customer = models.ForeignKey(
        'company.Company',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='repair_orders',
        limit_choices_to={'is_customer': True},
        verbose_name=_('Customer'),
        help_text=_('Customer reference'),
    )

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.CASCADE,
        related_name='repair_orders',
        limit_choices_to={'assembly': True},
        verbose_name=_('Part'),
        help_text=_('Part associated with this repair order'),
    )

    description = models.CharField(
        max_length=250,
        verbose_name=_('Description'),
        help_text=_('Repair order description'),
    )

    symptoms = models.TextField(
        blank=True,
        verbose_name=_('Symptoms'),
        help_text=_('Reported symptoms or issues'),
    )

    status = generic.states.fields.InvenTreeCustomStatusModelField(
        default=RepairOrderStatus.PENDING.value,
        choices=RepairOrderStatus.items(),
        status_class=RepairOrderStatus,
        help_text=_('Repair order status'),
        verbose_name=_('Status'),
    )

    creation_date = models.DateField(
        auto_now_add=True, editable=False, verbose_name=_('Creation Date')
    )

    start_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Repair start date'),
        help_text=_('Scheduled start date for this repair order'),
    )

    target_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Target completion date'),
        help_text=_('Target date for repair completion'),
    )

    completion_date = models.DateField(
        null=True, blank=True, verbose_name=_('Completion Date')
    )

    issued_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Issued by'),
        help_text=_('User who issued this repair order'),
        related_name='repairorders_issued',
    )

    responsible = models.ForeignKey(
        users.models.Owner,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Responsible'),
        help_text=_('User or group responsible for this repair order'),
        related_name='repairorders_responsible',
    )

    completed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Completed by'),
        help_text=_('User who completed this repair order'),
        related_name='repairorders_completed',
    )

    take_from = models.ForeignKey(
        'stock.StockLocation',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Source Location'),
        help_text=_(
            'Select location to take stock from for this repair order (leave blank to take from any stock location)'
        ),
        related_name='sourcing_repairorders',
    )

    priority = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_('Priority'),
        help_text=_('Priority of this repair order'),
    )

    project_code = models.ForeignKey(
        ProjectCode,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Project Code'),
        help_text=_('Project code for this repair order'),
        related_name='repair_orders',
    )

    link = InvenTree.fields.InvenTreeURLField(
        verbose_name=_('External Link'),
        blank=True,
        help_text=_('Link to external URL'),
        max_length=2000,
    )

    # region fsm
    @inventree_transition(
        field=status,
        source=[RepairOrderStatus.PENDING, RepairOrderStatus.ON_HOLD],
        target=RepairOrderStatus.IN_PROGRESS,
        event=RepairOrderEvents.ISSUED,
    )
    def issue_repair(self):
        """Transition this RepairOrder to IN_PROGRESS status.

        The repair order must currently be PENDING or ON_HOLD.
        """

    @inventree_transition(
        field=status,
        source=[RepairOrderStatus.PENDING, RepairOrderStatus.IN_PROGRESS],
        target=RepairOrderStatus.ON_HOLD,
        event=RepairOrderEvents.HOLD,
    )
    def hold_repair(self):
        """Transition this RepairOrder to ON_HOLD status.

        The repair order must currently be PENDING or IN_PROGRESS.
        """

    @inventree_transition(
        field=status,
        source=[
            RepairOrderStatus.PENDING,
            RepairOrderStatus.IN_PROGRESS,
            RepairOrderStatus.ON_HOLD,
        ],
        target=RepairOrderStatus.COMPLETE,
        event=RepairOrderEvents.COMPLETED,
    )
    def complete_repair(self, user=None):
        """Transition this RepairOrder to COMPLETE status.

        The repair order must currently be PENDING, IN_PROGRESS, or ON_HOLD.
        Any stock allocated against the order is consumed.
        """
        self.consume_allocated_stock(user=user)

        self.completion_date = InvenTree.helpers.current_date()

        if user is not None and user.is_authenticated:
            self.completed_by = user

    @inventree_transition(
        field=status,
        source=[
            RepairOrderStatus.PENDING,
            RepairOrderStatus.IN_PROGRESS,
            RepairOrderStatus.ON_HOLD,
        ],
        target=RepairOrderStatus.CANCELLED,
        event=RepairOrderEvents.CANCELLED,
    )
    def cancel_repair(self):
        """Transition this RepairOrder to CANCELLED status.

        The repair order must currently be PENDING, IN_PROGRESS, or ON_HOLD.
        """
        with transaction.atomic():
            for allocation in RepairOrderAllocation.objects.filter(line__order=self):
                allocation.delete()

    # endregion fsm

    @transaction.atomic
    def consume_allocated_stock(self, user=None):
        """Consume all stock which is allocated against this RepairOrder.

        - As for a build order, consumed stock is retained and marked as consumed by this RepairOrder
          (recorded as a REPAIR_CONSUMED event), so it can be tracked against the order
        - If only part of a stock item is consumed, the consumed quantity is first split off
          into a new stock item, and the remainder is left in stock
        - The consumed quantity is added to the 'consumed' field of each line item
        - Each allocation is deleted once its stock has been consumed

        Arguments:
            user: The user consuming the stock

        Raises:
            ValidationError: If any allocation is invalid, or the stock cannot be removed.
                In this case, no stock is consumed.
        """
        # Lock stock items in a consistent (pk) order, to avoid deadlocks
        allocations = list(
            RepairOrderAllocation.objects
            .filter(line__order=self)
            .select_related('item', 'item__part', 'line', 'line__part')
            .order_by('item__pk', 'pk')
        )

        if not allocations:
            return

        lines = {}

        # Record all audit entries (stock removals and line updates) with a single insert
        with write_batched():
            for allocation in allocations:
                item = allocation.item

                # Lock the stock item, and refresh its quantity from the database,
                # so that the allocation is validated against the current value
                if not item.lock_quantity():
                    raise ValidationError({
                        'allocations': _('Failed to consume repair order stock')
                    })

                allocation.full_clean()

                if item.serialized or allocation.quantity >= item.quantity:
                    # The entire stock item is consumed.
                    # (A serialized item always has an allocated quantity of 1 - see RepairOrderAllocation.clean)
                    target = item
                else:
                    # Split off the consumed quantity into a new stock item,
                    # leaving the remainder in place as available stock
                    target = item.splitStock(
                        allocation.quantity,
                        user=user,
                        notes=_('Consumed by repair order'),
                    )

                    if target is None:
                        raise ValidationError({
                            'allocations': _('Failed to consume repair order stock')
                        })

                # The consumed item is retained (with its history), and marked as consumed,
                # so that it can be tracked against this repair order
                with target.tracking_event(
                    StockHistoryCode.REPAIR_CONSUMED,
                    user,
                    deltas={
                        'repairorder': self,
                        'quantity': float(allocation.quantity),
                    },
                ):
                    target.consumed_by_repair = self
                    target.location = None
                    target.save(add_note=False)

                line = lines.setdefault(allocation.line_id, allocation.line)
                line.consumed += allocation.quantity

                # Remove the allocation immediately, so that it is not counted
                # when validating any further allocations against the same stock item
                RepairOrderAllocation.objects.filter(pk=allocation.pk).delete()

            audited_bulk_update(RepairOrderLineItem, list(lines.values()), ['consumed'])

    def auto_allocate_stock(
        self,
        location=None,
        exclude_location=None,
        stock_sort_by: str = stock.models.STOCK_SORT_DEFAULT,
    ):
        """Automatically allocate stock against every outstanding line item on this order.

        Arguments:
            location: If provided, only consider stock items located here (or in a
                sub-location of this location)
            exclude_location: If provided, exclude stock items located here (or in a
                sub-location of this location)
            stock_sort_by: A `stock.models.StockSortOrder` value controlling the
                preferred order in which matching stock items are consumed

        For each line item with an unallocated quantity remaining, greedily consumes
        from whatever stock is currently available for that part (in the order given
        by `stock_sort_by`), splitting across multiple stock items if a single one
        isn't enough. Lines with no part set, or which are already fully allocated,
        are skipped. Plugins may filter or reorder the candidate stock items
        (see AllocateMixin.filter_repair_order_allocation). Unlike BuildOrder's auto-allocation, this does not consider
        variants/substitutes (a RepairOrderLineItem references a single concrete part
        directly) and runs synchronously rather than as a background task, as repair
        orders are expected to be small in scope.
        """
        with transaction.atomic():
            for line in self.lines.all():
                if not line.part:
                    continue

                outstanding = line.unallocated_quantity()

                if outstanding <= 0:
                    continue

                available_stock = stock.models.StockItem.objects.filter(
                    stock.models.StockItem.IN_STOCK_FILTER, part=line.part
                )

                if location:
                    sublocations = location.get_descendants(include_self=True)
                    available_stock = available_stock.filter(
                        location__in=list(sublocations)
                    )

                if exclude_location:
                    sublocations = exclude_location.get_descendants(include_self=True)
                    available_stock = available_stock.exclude(
                        location__in=list(sublocations)
                    )

                if stock_sort_by == stock.models.StockSortOrder.EXPIRY_SOONEST:
                    available_stock = available_stock.order_by(
                        F('expiry_date').asc(nulls_last=True)
                    )
                else:
                    available_stock = available_stock.order_by(stock_sort_by)

                # Allow plugins to filter / reorder the candidate stock items
                available_stock = apply_allocate_mixin(
                    'filter_repair_order_allocation',
                    line,
                    available_stock,
                    stock_sort_by=stock_sort_by,
                )

                for stock_item in available_stock:
                    if outstanding <= 0:
                        break

                    available = stock_item.unallocated_quantity()

                    if available <= 0:
                        continue

                    quantity = min(outstanding, available)

                    if stock_item.serialized and quantity != 1:
                        # A serialized item can only be allocated as a whole
                        continue

                    allocation = RepairOrderAllocation(
                        line=line, item=stock_item, quantity=quantity
                    )
                    allocation.full_clean()
                    allocation.save()

                    outstanding -= quantity

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the RepairOrder model."""
        return reverse('api-repair-order-list')

    @classmethod
    def barcode_model_type_code(cls) -> str:
        """Return the associated barcode model type code for this model."""
        return 'RP'


class RepairOrderLineItem(InvenTreeAuditMixin, InvenTreeMetadataModel):
    """Model for a repair order line item."""

    # Changes to line items are included in the history of the repair order
    AUDIT_PARENT_FIELD = 'order'

    class Meta:
        """Model meta options."""

        verbose_name = _('Repair Order Line Item')

    def __str__(self):
        """Render a string representation of a RepairOrderLineItem instance."""
        return '{n} x {part} - {order}'.format(
            n=InvenTree.helpers.decimal2string(self.quantity),
            part=self.part.full_name if self.part else _('Unknown part'),
            order=self.order,
        )

    def save(self, *args, **kwargs):
        """Custom save — prevent modification when the parent order is locked."""
        if self.order.check_locked():
            raise ValidationError({
                'order': _('This order is locked and cannot be modified')
            })
        super().save(*args, **kwargs)

    def clean(self):
        """Validate the RepairOrderLineItem object."""
        super().clean()

        if self.quantity <= 0:
            raise ValidationError({
                'quantity': _('Line item quantity must be greater than zero')
            })

    def delete(self, *args, **kwargs):
        """Custom delete — prevent deletion when the parent order is locked."""
        if self.order.check_locked():
            raise ValidationError({
                'order': _('This order is locked and cannot be modified')
            })
        super().delete(*args, **kwargs)

    order = models.ForeignKey(
        RepairOrder,
        on_delete=models.CASCADE,
        related_name='lines',
        verbose_name=_('Repair Order'),
    )

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='repair_order_line_items',
        verbose_name=_('Part'),
        help_text=_('Part to be consumed for repair'),
    )

    quantity = models.DecimalField(
        max_digits=15,
        decimal_places=5,
        default=1,
        validators=[MinValueValidator(0)],
        verbose_name=_('Quantity'),
        help_text=_('Item quantity required for repair'),
    )

    consumed = models.DecimalField(
        max_digits=15,
        decimal_places=5,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_('Consumed'),
        help_text=_('Quantity of stock consumed for repair'),
    )

    def allocated_quantity(self):
        """Return the total quantity of stock allocated against this line item."""
        allocated = self.allocations.aggregate(
            q=Coalesce(Sum('quantity'), 0, output_field=models.DecimalField())
        )
        return allocated['q']

    def unallocated_quantity(self):
        """Return the outstanding quantity still to be allocated for this line item."""
        return max(self.quantity - self.consumed - self.allocated_quantity(), 0)

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the RepairOrderLineItem model."""
        return reverse('api-repair-order-line-list')


class RepairOrderAllocation(models.Model):
    """Model linking RepairOrderLineItem to specific stock.StockItem quantities."""

    class Meta:
        """Model meta options."""

        verbose_name = _('Repair Order Allocation')

    def save(self, *args, **kwargs):
        """Custom save — prevent modification when the parent order is locked."""
        if self.line.order.check_locked():
            raise ValidationError({
                'line': _('This order is locked and cannot be modified')
            })
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Custom delete — prevent deletion when the parent order is locked."""
        if self.line.order.check_locked():
            raise ValidationError({
                'line': _('This order is locked and cannot be modified')
            })
        super().delete(*args, **kwargs)

    def clean(self):
        """Validate the RepairOrderAllocation object."""
        super().clean()

        errors = {}

        if self.quantity <= 0:
            errors['quantity'] = _('Allocation quantity must be greater than zero')

        try:
            if not self.item:
                raise ValidationError({'item': _('Stock item has not been assigned')})
        except stock.models.StockItem.DoesNotExist:
            raise ValidationError({'item': _('Stock item has not been assigned')})

        try:
            if self.line.part != self.item.part:
                errors['item'] = _(
                    'Cannot allocate stock item to a line with a different part'
                )
        except part.models.Part.DoesNotExist:
            errors['line'] = _('Cannot allocate stock to a line without a part')

        if 'item' not in errors and not self.item.in_stock:
            # Also checked when the stock is consumed, in case the stock item
            # has become unavailable (e.g. quarantined) since it was allocated
            errors['item'] = _('Stock item is not in stock')

        if 'quantity' not in errors and 'item' not in errors:
            if self.item.serialized and self.quantity != 1:
                # A serialized item is consumed as a whole (see consume_allocated_stock)
                errors['quantity'] = _('Quantity must be 1 for serialized stock item')

        if 'quantity' not in errors and 'item' not in errors:
            # Determine how much of this stock item is *actually* still available,
            # accounting for every other allocation against it (build, sales,
            # transfer, and other repair orders) - not just its raw quantity.
            # Note: Not clamped at zero (unlike unallocated_quantity), so that an existing
            # allocation is not validated against stock which is already over-allocated
            available = self.item.quantity - self.item.allocation_count()

            if self.pk:
                # This allocation already exists - its own prior commitment
                # shouldn't count against itself when checking for an increase.
                previous = RepairOrderAllocation.objects.get(pk=self.pk)
                available += previous.quantity

            if self.quantity > available:
                errors['quantity'] = _(
                    'Allocation quantity cannot exceed available stock'
                )

        if len(errors) > 0:
            raise ValidationError(errors)

    line = models.ForeignKey(
        RepairOrderLineItem,
        on_delete=models.CASCADE,
        related_name='allocations',
        verbose_name=_('Line Item'),
    )

    item = models.ForeignKey(
        'stock.StockItem',
        on_delete=models.CASCADE,
        related_name='repair_order_allocations',
        verbose_name=_('Stock Item'),
    )

    quantity = models.DecimalField(
        max_digits=15,
        decimal_places=5,
        default=1,
        validators=[MinValueValidator(0)],
        verbose_name=_('Quantity'),
        help_text=_('Allocated stock quantity'),
    )

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the RepairOrderAllocation model."""
        return reverse('api-repair-order-allocation-list')
