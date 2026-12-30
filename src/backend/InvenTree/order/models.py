"""Order model definitions."""

import copy
from contextlib import ExitStack
from decimal import Decimal
from typing import Any, Optional, TypedDict

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q, QuerySet, Sum
from django.db.models.base import ModelState
from django.db.models.functions import Coalesce
from django.db.models.signals import post_delete, post_save
from django.dispatch.dispatcher import receiver
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

import structlog
from auditlog.context import disable_auditlog
from djmoney.contrib.exchange.exceptions import MissingRate
from djmoney.contrib.exchange.models import convert_money
from djmoney.money import Money
from mptt.models import TreeForeignKey

import common.models as common_models
import InvenTree.helpers
import InvenTree.ready
import InvenTree.tasks
import InvenTree.validators
import order.validators
import report.mixins
import stock.models
import users.models as UserModels
from audit.helpers import (
    audit_event,
    audited_bulk_update,
    copy_related_cache,
    record_created,
    write_batched,
)
from build.status_codes import BuildStatus
from common.currency import currency_code_default
from common.notifications import InvenTreeNotificationBodies
from common.settings import get_global_setting
from company.models import (
    Address,
    Company,
    Contact,
    SupplierPart,
    default_internal_company,
)
from generic.modelfeatures import ModelFeatureToggleMixin
from generic.models.base import InvenTreeMetadataModel
from generic.models.modelmixins import (
    InvenTreeAttachmentMixin,
    InvenTreeAuditMixin,
    InvenTreeBarcodeMixin,
    InvenTreeLockableMixin,
    InvenTreeNoteMixin,
    InvenTreeParameterMixin,
    InvenTreeReferenceIndexingMixin,
    InvenTreeTagsMixin,
)
from generic.states import (
    RETURN_VALUE,
    Deprecations,
    StateTransitionMixin,
    StatusCodeMixin,
    can_proceed,
    deprecated,
    inventree_transition,
)
from generic.states.fields import InvenTreeCustomStatusModelField
from InvenTree.exceptions import log_error
from InvenTree.fields import (
    InvenTreeModelMoneyField,
    InvenTreeURLField,
    RoundingDecimalField,
)
from InvenTree.helpers import decimal2string, pui_url
from InvenTree.helpers_db import bulk_create_and_fetch
from InvenTree.helpers_model import notify_responsible
from order.events import (
    PurchaseOrderEvents,
    ReturnOrderEvents,
    SalesOrderEvents,
    TransferOrderEvents,
)
from order.status_codes import (
    PurchaseOrderStatus,
    PurchaseOrderStatusGroups,
    ReturnOrderLineStatus,
    ReturnOrderStatus,
    ReturnOrderStatusGroups,
    SalesOrderStatus,
    SalesOrderStatusGroups,
    TransferOrderStatus,
    TransferOrderStatusGroups,
)
from part import models as PartModels
from plugin.base.integration.AllocateMixin import apply_allocate_mixin
from plugin.events import bulk_trigger_event, trigger_event
from stock.allocations import record_allocations_created
from stock.events import StockEvents
from stock.status_codes import StockHistoryCode, StockStatus
from users.ruleset import RuleSetEnum

logger = structlog.get_logger('inventree')


class PurchaseOrderFeatureMixin(ModelFeatureToggleMixin):
    """Feature toggle for PurchaseOrder models."""

    FEATURE_ROLE = RuleSetEnum.PURCHASE_ORDER
    FEATURE_SETTING = 'PURCHASEORDER_ENABLED'


class SalesOrderFeatureMixin(ModelFeatureToggleMixin):
    """Feature toggle for SalesOrder models."""

    FEATURE_ROLE = RuleSetEnum.SALES_ORDER
    FEATURE_SETTING = 'SALESORDER_ENABLED'


class ReturnOrderFeatureMixin(ModelFeatureToggleMixin):
    """Feature toggle for ReturnOrder models."""

    FEATURE_ROLE = RuleSetEnum.RETURN_ORDER
    FEATURE_SETTING = 'RETURNORDER_ENABLED'


class TransferOrderFeatureMixin(ModelFeatureToggleMixin):
    """Feature toggle for TransferOrder models."""

    FEATURE_ROLE = RuleSetEnum.TRANSFER_ORDER
    FEATURE_SETTING = 'TRANSFERORDER_ENABLED'


class AuditedOrderMixin(InvenTreeAuditMixin):
    """Audit log configuration for order models."""

    AUDIT_EXCLUDE_FIELDS = (
        # Recalculated automatically on every save
        'total_price',
        'total_price_currency',
        # Derived from 'barcode_data'
        'barcode_hash',
    )


class AuditedLineItemMixin(InvenTreeAuditMixin):
    """Audit log configuration for order line item models.

    Changes to line items are included in the history of the order.
    """

    AUDIT_PARENT_FIELD = 'order'

    AUDIT_EXCLUDE_FIELDS = (
        # Additional (plugin) context data for extra lines
        'context',
    )


class TotalPriceMixin(models.Model):
    """Mixin which provides 'total_price' field for an order."""

    class Meta:
        """Meta for MetadataMixin."""

        abstract = True

    def save(self, *args, **kwargs):
        """Update the total_price field when saved."""
        # Recalculate total_price for this order
        self.update_total_price(commit=False)

        if hasattr(self, '_SAVING_TOTAL_PRICE') and self._SAVING_TOTAL_PRICE:
            # Avoid recursion on save
            return super().save(*args, **kwargs)
        self._SAVING_TOTAL_PRICE = True

        # Save the object as we can not access foreign/m2m fields before saving
        self.update_total_price(commit=True)

    total_price = InvenTreeModelMoneyField(
        null=True,
        blank=True,
        allow_negative=False,
        verbose_name=_('Total Price'),
        help_text=_('Total price for this order'),
    )

    order_currency = models.CharField(
        max_length=3,
        verbose_name=_('Order Currency'),
        blank=True,
        null=True,
        help_text=_('Currency for this order (leave blank to use company default)'),
        validators=[InvenTree.validators.validate_currency_code],
    )

    @property
    def currency(self):
        """Return the currency associated with this order instance.

        Rules:
        - If the order_currency field is set, return that
        - Otherwise, return the currency associated with the company
        - Finally, return the default currency code
        """
        if self.order_currency:
            return self.order_currency

        if self.company:
            return self.company.currency_code

        # Return default currency code
        return currency_code_default()

    def update_total_price(self, commit=True):
        """Recalculate and save the total_price for this order."""
        self.total_price = self.calculate_total_price(target_currency=self.currency)

        if commit:
            self.save()

    def calculate_total_price(self, target_currency=None):
        """Calculates the total price of all order lines, and converts to the specified target currency.

        If not specified, the default system currency is used.

        If currency conversion fails (e.g. there are no valid conversion rates),
        then we simply return zero, rather than attempting some other calculation.
        """
        # Set default - see B008
        if target_currency is None:
            target_currency = currency_code_default()

        total = Money(0, target_currency)

        # Check if the order has been saved (otherwise we can't calculate the total price)
        if self.pk is None:
            return total

        # order items
        for line in self.lines.all():
            if not line.price:
                continue

            try:
                total += (
                    line.quantity
                    * convert_money(line.price, target_currency)
                    * (1 - line.discount / 100)
                )
            except MissingRate:
                log_error('order.calculate_total_price')
                logger.exception("Missing exchange rate for '%s'", target_currency)

                # Return None to indicate the calculated price is invalid
                return None

        # extra items
        for line in self.extra_lines.all():
            if not line.price:
                continue

            try:
                total += (
                    line.quantity
                    * convert_money(line.price, target_currency)
                    * (1 - line.discount / 100)
                )
            except MissingRate:
                # Record the error, try to press on

                log_error('order.calculate_total_price')
                logger.exception("Missing exchange rate for '%s'", target_currency)

                # Return None to indicate the calculated price is invalid
                return None

        # set decimal-places
        total.decimal_places = 4

        return total


class BaseOrderReportContext(report.mixins.BaseReportContext, TypedDict):
    """Base context for all order models.

    Attributes:
        description: The description field of the order
        extra_lines: Query set of all extra lines associated with the order
        lines: Query set of all line items associated with the order
        order: The order instance itself
        reference: The reference field of the order
        title: The title (string representation) of the order
    """

    description: str
    extra_lines: Any
    lines: Any
    order: Any
    reference: str
    title: str


class PurchaseOrderReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the purchase order model.

    Attributes:
        description: The description field of the PurchaseOrder
        reference: The reference field of the PurchaseOrder
        title: The title (string representation) of the PurchaseOrder
        extra_lines: Query set of all extra lines associated with the PurchaseOrder
        lines: Query set of all line items associated with the PurchaseOrder
        order: The PurchaseOrder instance itself
        supplier: The supplier object associated with the PurchaseOrder
    """

    description: str
    reference: str
    title: str
    extra_lines: report.mixins.QuerySet['PurchaseOrderExtraLine']
    lines: report.mixins.QuerySet['PurchaseOrderLineItem']
    order: 'PurchaseOrder'
    supplier: Optional[Company]


class SalesOrderReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the sales order model.

    Attributes:
        description: The description field of the SalesOrder
        reference: The reference field of the SalesOrder
        title: The title (string representation) of the SalesOrder
        extra_lines: Query set of all extra lines associated with the SalesOrder
        lines: Query set of all line items associated with the SalesOrder
        order: The SalesOrder instance itself
        customer: The customer object associated with the SalesOrder
    """

    description: str
    reference: str
    title: str
    extra_lines: report.mixins.QuerySet['SalesOrderExtraLine']
    lines: report.mixins.QuerySet['SalesOrderLineItem']
    order: 'SalesOrder'
    customer: Optional[Company]


class ReturnOrderReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the return order model.

    Attributes:
        description: The description field of the ReturnOrder
        reference: The reference field of the ReturnOrder
        title: The title (string representation) of the ReturnOrder
        extra_lines: Query set of all extra lines associated with the ReturnOrder
        lines: Query set of all line items associated with the ReturnOrder
        order: The ReturnOrder instance itself
        customer: The customer object associated with the ReturnOrder
    """

    description: str
    reference: str
    title: str
    extra_lines: report.mixins.QuerySet['ReturnOrderExtraLine']
    lines: report.mixins.QuerySet['ReturnOrderLineItem']
    order: 'ReturnOrder'
    customer: Optional[Company]


class TransferOrderReportContext(BaseOrderReportContext, TypedDict):
    """Context for the transfer order model.

    Attributes:
        description: The description field of the TransferOrder
        reference: The reference field of the TransferOrder
        title: The title (string representation) of the TransferOrder
        lines: Query set of all line items associated with the TransferOrder
        order: The TransferOrder instance itself
    """

    description: str
    reference: str
    title: str
    lines: report.mixins.QuerySet['TransferOrderLineItem']
    order: 'TransferOrder'
    take_from: 'stock.models.StockLocation'
    destination: 'stock.models.StockLocation'
    consume: bool


class Order(
    InvenTreeLockableMixin,
    StatusCodeMixin,
    StateTransitionMixin,
    InvenTreeParameterMixin,
    InvenTreeAttachmentMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    report.mixins.InvenTreeReportMixin,
    InvenTreeReferenceIndexingMixin,
    InvenTreeMetadataModel,
):
    """Abstract model for an order.

    Instances of this class:

    - PurchaseOrder
    - SalesOrder

    Attributes:
        reference: Unique order number / reference / code
        description: Long form description (required)
        notes: Extra note field (optional)
        creation_date: Automatic date of order creation
        created_by: User who created this order (automatically captured)
        issue_date: Date the order was issued
        start_date: Date the order is scheduled to be started
        target_date: Expected or desired completion date
        complete_date: Date the order was completed
        responsible: User (or group) responsible for managing the order
    """

    REQUIRE_RESPONSIBLE_SETTING = None
    UNLOCK_SETTING = None
    IMPORT_ID_FIELDS = ['reference']

    class Meta:
        """Metaclass options. Abstract ensures no database table is created."""

        abstract = True

    def save(self, *args, **kwargs):
        """Custom save method for the order models.

        Enforces various business logics:
        - Ensures the object is not locked
        - Ensures that the reference field is rebuilt whenever the instance is saved.
        """
        # Locking
        self.validate_not_locked()

        # Reference calculations
        self.reference_int = self.rebuild_reference_field(self.reference)
        if not self.creation_date:
            self.creation_date = InvenTree.helpers.current_date()

        self.updated_at = InvenTree.helpers.current_time()

        super().save(*args, **kwargs)

    def validate_not_locked(self):
        """Raise a ValidationError if this order is locked.

        Only applies when updating an existing order.
        Changing the status of a locked order is still allowed.
        """
        if self.pk is None or not self.check_locked(True):
            return

        if self.get_db_instance().status == self.status:
            raise ValidationError({
                'reference': _('This order is locked and cannot be modified')
            })

    def check_locked(self, db: bool = False) -> bool:
        """Check if this order is 'locked'.

        A locked order cannot be modified after it has been completed.

        Arguments:
            db: If True, check with the database. If False, check the instance (default False).
        """
        if not self.check_complete(db=db):
            # If the order is not complete, it is not locked
            return False

        if self.UNLOCK_SETTING:
            return get_global_setting(self.UNLOCK_SETTING, backup_value=False) is False

        return False

    def check_complete(self, db: bool = False) -> bool:
        """Check if this order is 'complete'.

        Arguments:
            db: If True, check with the database. If False, check the instance (default False).
        """
        status = self.get_db_instance().status if db else self.status
        return status in self.get_status_class().COMPLETE

    def clean(self):
        """Custom clean method for the generic order class."""
        super().clean()

        # Report a locked order as a validation error (e.g. in the admin interface)
        self.validate_not_locked()

        # Check if a responsible owner is required for this order type
        if self.REQUIRE_RESPONSIBLE_SETTING:
            if get_global_setting(self.REQUIRE_RESPONSIBLE_SETTING, backup_value=False):
                if not self.responsible:
                    raise ValidationError({
                        'responsible': _('Responsible user or group must be specified')
                    })

        # Check that the referenced 'contact' matches the correct 'company'
        if (
            hasattr(self, 'company')
            and hasattr(self, 'contact')
            and self.company
            and self.contact
            and (self.contact.company != self.company)
        ):
            raise ValidationError({
                'contact': _('Contact does not match selected company')
            })

        # Target date should be *after* the start date
        if self.start_date and self.target_date and self.start_date > self.target_date:
            raise ValidationError({
                'target_date': _('Target date must be after start date'),
                'start_date': _('Start date must be before target date'),
            })

        # Check that the referenced 'address' matches the correct 'company'
        if (
            hasattr(self, 'company')
            and self.company
            and self.address
            and (self.address.company != self.company)
        ):
            raise ValidationError({
                'address': _('Address does not match selected company')
            })

    def clean_line_item(self, line):
        """Clean a line item for this order.

        Used when duplicating an existing line item,
        to ensure it is 'fresh'.
        """
        line.pk = None
        line.target_date = None
        line.order = self

    def report_context(self) -> BaseOrderReportContext:
        """Generate context data for the reporting interface."""
        return {
            'description': self.description,
            'extra_lines': getattr(
                self, 'extra_lines', None
            ),  # Transfer Order doesn't have extra lines
            'lines': self.lines,
            'order': self,
            'reference': self.reference,
            'title': str(self),
        }

    @classmethod
    def overdue_filter(cls):
        """A generic implementation of an 'overdue' filter for the Model class.

        It requires any subclasses to implement the get_status_class() class method
        """
        today = InvenTree.helpers.current_date()
        return (
            Q(status__in=cls.get_status_class().OPEN)
            & ~Q(target_date=None)
            & Q(target_date__lt=today)
        )

    @property
    @report.mixins.report_attribute()
    def is_overdue(self) -> bool:
        """Determine if this order is overdue.

        Makes use of the overdue_filter() method to avoid code duplication
        """
        return (
            self.__class__.objects
            .filter(pk=self.pk)
            .filter(self.__class__.overdue_filter())
            .exists()
        )

    description = models.CharField(
        max_length=250,
        blank=True,
        verbose_name=_('Description'),
        help_text=_('Order description (optional)'),
    )

    project_code = models.ForeignKey(
        common_models.ProjectCode,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Project Code'),
        help_text=_('Select project code for this order'),
    )

    link = InvenTreeURLField(
        blank=True,
        verbose_name=_('Link'),
        help_text=_('Link to external page'),
        max_length=2000,
    )

    start_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Start date'),
        help_text=_('Scheduled start date for this order'),
    )

    target_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Target Date'),
        help_text=_(
            'Expected date for order delivery. Order will be overdue after this date.'
        ),
    )

    creation_date = models.DateField(
        blank=True, null=True, verbose_name=_('Creation Date')
    )

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='+',
        verbose_name=_('Created By'),
    )

    issue_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Issue Date'),
        help_text=_('Date order was issued'),
    )

    updated_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Updated At'),
        help_text=_('Timestamp of last update'),
    )

    responsible = models.ForeignKey(
        UserModels.Owner,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        help_text=_('User or group responsible for this order'),
        verbose_name=_('Responsible'),
        related_name='+',
    )

    contact = models.ForeignKey(
        Contact,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Contact'),
        help_text=_('Point of contact for this order'),
        related_name='+',
    )

    address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Address'),
        help_text=_('Company address for this order'),
        related_name='+',
    )

    @property
    @report.mixins.report_attribute()
    def company(self) -> Optional[Company]:
        """The company associated with this order.

        This method must be implemented by any subclass, as the 'company' field may be named differently for different order types (e.g. supplier vs customer).
        """
        raise NotImplementedError(f'company() method not implemented for {__class__}')

    @property
    @report.mixins.report_attribute()
    def order_address(self) -> Optional[Address]:
        """The Address associated with this order."""
        return self.address or self.company.primary_address

    @property
    @report.mixins.report_attribute()
    def status_text(self) -> str:
        """Return the text representation of the current status. This will consider any custom status."""
        if self.get_custom_status() is not None:
            from generic.states.custom import (
                get_logical_value as get_custom_state_logical_value,
            )

            custom_status = get_custom_state_logical_value(
                self.get_custom_status(), model=self._meta.model_name
            )
            return custom_status.label
        else:
            return self.status_class.label(self.get_status())

    @classmethod
    def get_status_class(cls):
        """Return the enumeration class which represents the 'status' field for this model."""
        raise NotImplementedError(f'get_status_class() not implemented for {__class__}')


class PurchaseOrder(
    PurchaseOrderFeatureMixin, AuditedOrderMixin, TotalPriceMixin, Order
):
    """A PurchaseOrder represents goods shipped inwards from an external supplier.

    Attributes:
        supplier: Reference to the company supplying the goods in the order
        supplier_reference: Optional field for supplier order reference code
        received_by: User that received the goods
        target_date: Expected delivery target date for PurchaseOrder completion (optional)
        receiving_company: Internal company which is receiving the goods
        delivery_address: Address (of the receiving company) to which the goods are delivered
    """

    REFERENCE_PATTERN_SETTING = 'PURCHASEORDER_REFERENCE_PATTERN'
    REQUIRE_RESPONSIBLE_SETTING = 'PURCHASEORDER_REQUIRE_RESPONSIBLE'
    STATUS_CLASS = PurchaseOrderStatus
    UNLOCK_SETTING = 'PURCHASEORDER_EDIT_COMPLETED_ORDERS'

    class Meta:
        """Model meta options."""

        verbose_name = _('Purchase Order')

    def clean(self):
        """Custom clean method for the PurchaseOrder model."""
        super().clean()

        if self.receiving_company and not self.receiving_company.is_internal:
            raise ValidationError({
                'receiving_company': _('Receiving company must be an internal company')
            })

        if self.delivery_address:
            if not self.receiving_company:
                raise ValidationError({
                    'receiving_company': _(
                        'Receiving company must be specified when a delivery address is provided'
                    )
                })

            if self.delivery_address.company != self.receiving_company:
                raise ValidationError({
                    'delivery_address': _(
                        'Delivery address does not match selected receiving company'
                    )
                })

    def clean_line_item(self, line):
        """Clean a line item for this PurchaseOrder."""
        super().clean_line_item(line)
        line.received = 0

    def report_context(self) -> PurchaseOrderReportContext:
        """Return report context data for this PurchaseOrder."""
        return_ctx: PurchaseOrderReportContext = super().report_context()

        return_ctx.update({'supplier': self.supplier})
        return return_ctx

    def get_absolute_url(self) -> str:
        """Get the 'web' URL for this order."""
        return pui_url(f'/purchasing/purchase-order/{self.pk}')

    @staticmethod
    def get_api_url() -> str:
        """Return the API URL associated with the PurchaseOrder model."""
        return reverse('api-po-list')

    @classmethod
    def get_status_class(cls):
        """Return the PurchaseOrderStatus class."""
        return PurchaseOrderStatusGroups

    @classmethod
    def api_defaults(cls, request=None):
        """Return default values for this model when issuing an API OPTIONS request."""
        defaults = {
            'reference': order.validators.generate_next_purchase_order_reference()
        }

        if company_pk := default_internal_company():
            defaults['receiving_company'] = company_pk

        return defaults

    @classmethod
    def barcode_model_type_code(cls) -> str:
        """Return the associated barcode model type code for this model."""
        return 'PO'

    def subscribed_users(self) -> list[User]:
        """Return a list of users subscribed to this PurchaseOrder.

        By this, we mean users to are interested in any of the parts associated with this order.
        """
        subscribed_users = set()

        for line in self.lines.all():
            if line.part and line.part.part:
                # Add the part to the list of subscribed users
                for user in line.part.part.get_subscribers():
                    subscribed_users.add(user)

        return list(subscribed_users)

    def __str__(self):
        """Render a string representation of this PurchaseOrder."""
        return f'{self.reference} - {self.supplier.name if self.supplier else _("deleted")}'

    reference = models.CharField(
        unique=True,
        max_length=64,
        blank=False,
        verbose_name=_('Reference'),
        help_text=_('Order reference'),
        default=order.validators.generate_next_purchase_order_reference,
        validators=[order.validators.validate_purchase_order_reference],
    )

    status = InvenTreeCustomStatusModelField(
        default=PurchaseOrderStatus.PENDING.value,
        choices=PurchaseOrderStatus.items(),
        status_class=PurchaseOrderStatus,
        verbose_name=_('Status'),
        help_text=_('Purchase order status'),
    )

    supplier = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        limit_choices_to={'is_supplier': True},
        related_name='purchase_orders',
        verbose_name=_('Supplier'),
        help_text=_('Company from which the items are being ordered'),
    )

    @property
    def company(self):
        """Accessor helper for Order base class."""
        return self.supplier

    address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Supplier Address'),
        help_text=_('Supplier address for this order'),
        related_name='+',
    )

    supplier_reference = models.CharField(
        max_length=64,
        blank=True,
        verbose_name=_('Supplier Reference'),
        help_text=_('Supplier order reference code'),
    )

    received_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='+',
        verbose_name=_('received by'),
    )

    complete_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Completion Date'),
        help_text=_('Date order was completed'),
    )

    destination = TreeForeignKey(
        'stock.StockLocation',
        on_delete=models.SET_NULL,
        related_name='purchase_orders',
        blank=True,
        null=True,
        verbose_name=_('Destination'),
        help_text=_('Destination for received items'),
    )

    receiving_company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        default=default_internal_company,
        limit_choices_to={'is_internal': True},
        related_name='receiving_purchase_orders',
        verbose_name=_('Receiving Company'),
        help_text=_('Internal company which is receiving the items'),
    )

    delivery_address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='delivery_purchase_orders',
        verbose_name=_('Delivery Address'),
        help_text=_('Delivery address for this order'),
    )

    @transaction.atomic
    def add_line_item(
        self,
        supplier_part,
        quantity,
        group: bool = True,
        reference: str = '',
        purchase_price=None,
        destination=None,
    ):
        """Add a new line item to this purchase order.

        This function will check that:
        * The supplier part matches the supplier specified for this purchase order
        * The quantity is greater than zero

        Arguments:
            supplier_part: The supplier_part to add
            quantity : The number of items to add
            group (bool, optional): If True, this new quantity will be added to an existing line item for the same supplier_part (if it exists). Defaults to True.
            reference (str, optional): Reference to item. Defaults to ''.
            purchase_price (optional): Price of item. Defaults to None.
            destination (optional): Destination for item. Defaults to None.

        Returns:
            The newly created PurchaseOrderLineItem instance

        Raises:
            ValidationError: quantity is smaller than 0
            ValidationError: quantity is not type int
            ValidationError: supplier is not supplier of purchase order
        """
        try:
            quantity = int(quantity)
            if quantity <= 0:
                raise ValidationError({
                    'quantity': _('Quantity must be greater than zero')
                })
        except ValueError:
            raise ValidationError({'quantity': _('Invalid quantity provided')})

        if supplier_part.supplier != self.supplier:
            raise ValidationError({
                'supplier': _('Part supplier must match PO supplier')
            })

        if group:
            # Check if there is already a matching line item (for this PurchaseOrder)
            # Lock the matching row, so concurrent additions cannot both read
            # the same starting quantity (lost update)
            matches = self.lines.select_for_update().filter(part=supplier_part)

            if matches.count() > 0:
                line = matches.first()

                # update quantity and price
                quantity_new = line.quantity + quantity
                line.quantity = quantity_new
                supplier_price = supplier_part.get_price(quantity_new)

                if line.purchase_price and supplier_price:
                    line.purchase_price = supplier_price / quantity_new

                line.save()

                return line

        line = PurchaseOrderLineItem(
            order=self,
            part=supplier_part,
            quantity=quantity,
            reference=reference,
            purchase_price=purchase_price,
            destination=destination,
        )

        line.save()

        return line

    # region fsm
    @inventree_transition(
        field=status,
        source=[PurchaseOrderStatus.PENDING, PurchaseOrderStatus.ON_HOLD],
        target=PurchaseOrderStatus.PLACED,
        event=PurchaseOrderEvents.PLACED,
    )
    def place_order(self):
        """Transition this PurchaseOrder to PLACED status.

        The order must currently be PENDING or ON_HOLD.
        """
        self.issue_date = InvenTree.helpers.current_date()

        notify_responsible(
            self,
            PurchaseOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.NewOrder,
            extra_users=self.subscribed_users(),
        )

    @deprecated('Use place_order() instead', version='1.5.0')
    def issue_order(self):
        """Equivalent to place_order()."""
        return self.place_order()

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_issue(self) -> bool:
        """Return True if this order can be issued (placed)."""
        return can_proceed(self.place_order)

    @inventree_transition(
        field=status,
        source=PurchaseOrderStatus.PLACED,
        target=PurchaseOrderStatus.COMPLETE,
        event=PurchaseOrderEvents.COMPLETED,
    )
    def complete_order(self, **kwargs):
        """Transition this PurchaseOrder to COMPLETE status.

        The order must currently be PLACED.
        """
        self.complete_date = InvenTree.helpers.current_date()

        unique_parts = set()

        for line in self.lines.all().prefetch_related('part__part'):
            if line.part and line.part.part:
                unique_parts.add(line.part.part)

        for part in unique_parts:
            part.schedule_pricing_update(create=True, refresh=False)

    @inventree_transition(
        field=status,
        source=[PurchaseOrderStatus.PENDING, PurchaseOrderStatus.PLACED],
        target=PurchaseOrderStatus.ON_HOLD,
        event=PurchaseOrderEvents.HOLD,
    )
    def hold_order(self):
        """Transition this PurchaseOrder to ON_HOLD status.

        The order must currently be PENDING or PLACED.
        """

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_hold(self) -> bool:
        """Return True if this order can be placed on hold."""
        return can_proceed(self.hold_order)

    @inventree_transition(
        field=status,
        source=[
            PurchaseOrderStatus.PENDING,
            PurchaseOrderStatus.ON_HOLD,
            PurchaseOrderStatus.PLACED,
        ],
        target=PurchaseOrderStatus.CANCELLED,
        event=PurchaseOrderEvents.CANCELLED,
    )
    def cancel_order(self):
        """Transition this PurchaseOrder to CANCELLED status.

        The order must currently be open (PENDING, ON_HOLD, or PLACED).
        """
        notify_responsible(
            self,
            PurchaseOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.OrderCanceled,
            extra_users=self.subscribed_users(),
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_cancel(self) -> bool:
        """A PurchaseOrder can only be cancelled while it is open.

        - Status is PLACED
        - Status is PENDING (or ON_HOLD)
        """
        return can_proceed(self.cancel_order)

    # endregion fsm

    @property
    def is_pending(self) -> bool:
        """Return True if the PurchaseOrder is 'pending'."""
        return self.status == PurchaseOrderStatus.PENDING.value

    @property
    def is_open(self) -> bool:
        """Return True if the PurchaseOrder is 'open'."""
        return self.status in PurchaseOrderStatusGroups.OPEN

    def pending_line_items(self) -> QuerySet:
        """Return a list of pending line items for this order.

        Any line item where 'received' < 'quantity' will be returned.
        """
        return self.lines.filter(quantity__gt=F('received'))

    def completed_line_items(self) -> QuerySet:
        """Return a list of completed line items against this order."""
        return self.lines.filter(quantity__lte=F('received'))

    @property
    def line_count(self) -> int:
        """Return the total number of line items associated with this order."""
        return self.lines.count()

    @property
    def completed_line_count(self) -> int:
        """Return the number of complete line items associated with this order."""
        return self.completed_line_items().count()

    @property
    def pending_line_count(self) -> int:
        """Return the number of pending line items associated with this order."""
        return self.pending_line_items().count()

    @property
    def is_complete(self) -> bool:
        """Return True if all line items have been received."""
        return self.pending_line_items().count() == 0

    @transaction.atomic
    def receive_line_items(
        self, location, items: list, user: User, validate_plugins: bool = True, **kwargs
    ) -> QuerySet:
        """Receive multiple line items against this PurchaseOrder.

        Arguments:
            location: The StockLocation to receive the items into
            items: A list of line item IDs and quantities to receive
            user: The User performing the action
            validate_plugins: If True, run plugin validation against each line item
                (via PurchaseOrderLineItem.validate_receive). Callers which have already
                performed this validation (e.g. the API serializer) may skip it.

        Returns:
            A QuerySet of the newly created StockItem objects

        The 'items' list values contain:
            line_item: The PurchaseOrderLineItem instance
            quantity: The quantity of items to receive
            location: The location to receive the item into (optional)
            status: The 'status' of the item
            barcode: Optional barcode for the item (optional)
            batch_code: Optional batch code for the item (optional)
            expiry_date: Optional expiry date for the item (optional)
            serials: Optional list of serial numbers (optional)
            note: Optional note for the item (optional) - recorded against the
                item's RECEIVED_AGAINST_PURCHASE_ORDER tracking entry, not the
                StockItem itself

        Each new StockItem receives a PURCHASE cost entry (if the line item has a price),
        with the line price divided down to a cost per base unit (by the supplier pack quantity).
        """
        # Local import - pricing.models depends on this module
        from pricing.helpers import StockItemCostRecorder
        from pricing.models import CostSource
        from pricing.status_codes import CostType

        if self.status != PurchaseOrderStatus.PLACED:
            raise ValidationError(
                "Lines can only be received against an order marked as 'PLACED'"
            )

        # List of stock items which have been created
        stock_items: list[stock.models.StockItem] = []

        # List of stock items to bulk create
        bulk_create_items: list[stock.models.StockItem] = []

        # Notes for bulk_create_items, appended in lockstep - bulk_create_and_fetch()
        # re-fetches fresh instances from the database, so any note has to be tracked
        # positionally here rather than stashed on the (discarded) unsaved instance.
        # StockItem has no 'notes' field, so the note is recorded against each item's
        # RECEIVED_AGAINST_PURCHASE_ORDER tracking event instead
        bulk_create_notes: list[str] = []

        # Unit cost data for bulk_create_items, appended in lockstep (see bulk_create_notes)
        bulk_create_costs: list[Optional[dict]] = []

        # Records the purchase cost of each new stock item
        costs = StockItemCostRecorder(source=CostSource.PURCHASE_ORDER, user=user)

        # List of line items to update
        line_items_to_update: list[PurchaseOrderLineItem] = []

        # Set of users to notify (subscribers to any received part)
        notify_users = set()

        # Cache of subscribers per part, to avoid repeated queries for the same part
        part_subscribers_cache: dict[int, list] = {}

        # Prefetch line item objects for DB efficiency
        line_items_ids = [item['line_item'].pk for item in items]

        # Cache the custom status options for the StockItem model
        custom_stock_status_values = stock.models.StockItem.STATUS_CLASS.custom_values()

        # Lock the line item rows, so that concurrent receipts against the same
        # lines cannot both read the same 'received' value (lost update)
        line_items = (
            PurchaseOrderLineItem.objects
            .select_for_update()
            .filter(pk__in=line_items_ids)
            .prefetch_related(
                'part', 'part__part', 'order', 'project_code', 'order__project_code'
            )
        )

        # Map order line items to their corresponding stock items
        line_item_map = {line.pk: line for line in line_items}

        # Before we continue, validate that each line item is valid
        # We validate this here because it is far more efficient,
        # after we have fetched *all* line items in a single DB query
        for line_item in line_item_map.values():
            if line_item.order != self:
                raise ValidationError({_('Line item does not match purchase order')})

            if not line_item.part or not line_item.part.part:
                raise ValidationError({_('Line item is missing a linked part')})

        for item in items:
            # Extract required information
            line_item_id = item['line_item'].pk

            line = line_item_map[line_item_id]

            # Allow plugins to reject the receipt of this line item
            if validate_plugins:
                line.validate_receive({
                    **item,
                    'location': item.get('location', location)
                    or line.get_destination(),
                })

            quantity = item['quantity']
            barcode = item.get('barcode', '')
            note = item.get('note') or item.get('notes') or ''

            try:
                if quantity < 0:
                    raise ValidationError({
                        'quantity': _('Quantity must be a positive number')
                    })
                quantity = InvenTree.helpers.clean_decimal(quantity)
            except TypeError:
                raise ValidationError({'quantity': _('Invalid quantity provided')})

            supplier_part = line.part

            if not supplier_part:
                logger.warning(
                    'Line item %s is missing a linked supplier part', line.pk
                )
                continue

            base_part = supplier_part.part

            # Update the line item quantity
            line.received += quantity
            line_items_to_update.append(line)

            # Track subscribers to this part, to notify them later
            # (cache the result per-part, as multiple lines may reference the same part)
            if base_part.pk not in part_subscribers_cache:
                part_subscribers_cache[base_part.pk] = base_part.get_subscribers()

            notify_users.update(part_subscribers_cache[base_part.pk])

            # Extract optional serial numbers
            serials = item.get('serials', None)

            if serials and type(serials) is list and len(serials) > 0:
                serialize = True
            else:
                serialize = False
                serials = [None]

            if base_part.virtual:
                # Virtual parts are not received into stock, so skip the rest of the loop

                if serialize:
                    raise ValidationError(
                        _('Serial numbers cannot be assigned to virtual parts')
                    )

                continue

            stock_location = item.get('location', location) or line.get_destination()

            # Calculate the received quantity in base part units
            stock_quantity = supplier_part.base_quantity(quantity)

            # Calculate the unit cost (per base unit) of the received items.
            # Note: Line prices are per supplier pack, but costs are per (base) unit.
            # The cost is recorded in the original (line item) currency - the cost entry
            # also stores the value converted to the default currency
            if line.purchase_price:
                pack_quantity = supplier_part.base_quantity(1)
                unit_cost = line.purchase_price / pack_quantity

                cost_data = {
                    'cost_type': CostType.PURCHASE,
                    'cost': unit_cost,
                    'source_data': {
                        'purchase_order': self.pk,
                        'line_item': line.pk,
                        'supplier_part': supplier_part.pk,
                        'line_price': str(line.purchase_price.amount),
                        'line_currency': str(line.purchase_price.currency),
                        'pack_quantity': str(pack_quantity),
                    },
                }
            else:
                cost_data = None

            # Resolve project code: explicit item value -> line item -> purchase order
            project_code = item.get(
                'project_code', line.project_code or self.project_code
            )

            # Construct dataset for creating a new StockItem instances
            stock_data = {
                'part': supplier_part.part,
                'supplier_part': supplier_part,
                'purchase_order': self,
                'location': stock_location,
                'quantity': 1 if serialize else stock_quantity,
                'batch': item.get('batch_code', ''),
                'expiry_date': item.get('expiry_date', None),
                'packaging': item.get('packaging') or supplier_part.packaging,
                'project_code': project_code,
            }

            # Extract the "status" field
            status = item.get('status', StockStatus.OK.value)

            # Check linked build order
            # This is for receiving against an *external* build order
            if build_order := line.build_order:
                if not build_order.external:
                    raise ValidationError(
                        'Cannot receive items against an internal build order'
                    )

                if build_order.part != base_part:
                    raise ValidationError(
                        'Cannot receive items against a build order for a different part'
                    )

                if not stock_location and build_order.destination:
                    # Override with the build order destination (if not specified)
                    stock_data['location'] = stock_location = build_order.destination

                if build_order.active:
                    # An 'active' build order marks the items as "in production"
                    stock_data['build'] = build_order
                    stock_data['is_building'] = True
                elif build_order.status == BuildStatus.COMPLETE:
                    # A 'completed' build order marks the items as "completed"
                    stock_data['build'] = build_order
                    stock_data['is_building'] = False

                    # Increase the 'completed' quantity for the build order
                    # Increment at the database level to prevent lost updates
                    build_order.completed = F('completed') + stock_quantity
                    build_order.save(update_fields=['completed'])
                    build_order.refresh_from_db(fields=['completed'])
                elif build_order.status == BuildStatus.CANCELLED:
                    # A 'cancelled' build order is ignored
                    pass
                else:
                    # Un-handled state - raise an error
                    raise ValidationError(
                        "Cannot receive items against a build order in state '{build_order.status}'"
                    )

            # Now, create the new stock items
            if serialize:
                # Resolve the (possibly custom) status *before* the items are created,
                # so that each new item is created (and recorded) with the selected status
                status_item = stock.models.StockItem()
                status_item.set_status(status, custom_values=custom_stock_status_values)

                new_items = stock.models.StockItem._create_serial_numbers(
                    serials=serials,
                    tracking=lambda item, note=note: self._receive_tracking_event(
                        item, user, note
                    ),
                    status=status_item.status,
                    status_custom_key=status_item.status_custom_key,
                    **stock_data,
                )

                if cost_data:
                    costs.add(new_items, **cost_data)

                for new_item in new_items:
                    # run validation for serialized items plugin.validate_batch_code
                    new_item.validate_batch_code()

                    # run validation for serialized items plugin.validate_model_instance
                    new_item.run_plugin_validation()

                    stock_items.append(new_item)

            else:
                new_item = stock.models.StockItem(**stock_data, serial='', parent=None)

                new_item.set_status(status, custom_values=custom_stock_status_values)

                if barcode:
                    new_item.assign_barcode(barcode_data=barcode, save=False)

                bulk_create_items.append(new_item)
                bulk_create_notes.append(note)
                bulk_create_costs.append(cost_data)

        # Bulk create new stock items
        if len(bulk_create_items) > 0:
            # bulk_create() bypasses save()/clean() methods, so manual validation is required for each item
            for item in bulk_create_items:
                # ensure a serial number is provided, if required by the part
                item.validate_serial_required()
                # run validation for items plugin.validate_batch_code
                item.validate_batch_code()
                # run validation for items plugin.validate_model_instance
                item.run_plugin_validation()

            # Bulk create the stock items and fetch the newly created instances
            new_items = list(
                bulk_create_and_fetch(stock.models.StockItem, bulk_create_items)
            )

            # Retain the cached related objects (avoid per-item lookups)
            for original, new_item in zip(bulk_create_items, new_items, strict=True):
                copy_related_cache(original, new_item)

            # Record a tracking event for each new item
            item_notes = dict(
                zip([item.pk for item in new_items], bulk_create_notes, strict=True)
            )

            stock.models.StockItem._record_created_items(
                new_items,
                tracking=lambda item: self._receive_tracking_event(
                    item, user, item_notes[item.pk]
                ),
            )

            stock_items.extend(new_items)

            for new_item, cost_data in zip(new_items, bulk_create_costs, strict=True):
                if cost_data:
                    costs.add(new_item, **cost_data)

        # Create the cost entries (and the cost summary) for the new stock items
        costs.save()

        # Update received quantity for each line item
        audited_bulk_update(PurchaseOrderLineItem, line_items_to_update, ['received'])

        # Trigger an event for any interested plugins
        trigger_event(
            PurchaseOrderEvents.ITEM_RECEIVED,
            order_id=self.pk,
            item_ids=[item.pk for item in stock_items],
            user_id=user.pk if user else None,
        )

        # Check to auto-complete the PurchaseOrder
        if (
            get_global_setting('PURCHASEORDER_AUTO_COMPLETE', True)
            and self.pending_line_count == 0
        ):
            self.received_by = user
            self.complete_order()

        # Send notification
        notify_responsible(
            self,
            PurchaseOrder,
            exclude=user,
            content=InvenTreeNotificationBodies.ItemsReceived,
            html_context={'order': self, 'stock_items': stock_items},
            extra_users=notify_users,
        )

        # Return a list of the created stock items
        return stock.models.StockItem.objects.filter(
            pk__in=[item.pk for item in stock_items]
        )

    def _receive_tracking_event(self, item, user, notes: str) -> dict:
        """Return the tracking event for a stock item received against this order."""
        return {
            'entry_type': StockHistoryCode.RECEIVED_AGAINST_PURCHASE_ORDER,
            'user': user,
            'notes': notes,
            'deltas': {
                'location': item.location,
                'purchaseorder': self,
                'quantity': float(item.quantity),
            },
        }

    @transaction.atomic
    def receive_line_item(
        self, line, location, quantity, user, status=StockStatus.OK.value, **kwargs
    ):
        """Receive a line item (or partial line item) against this PurchaseOrder.

        Arguments:
            line: The PurchaseOrderLineItem to receive against
            location: The StockLocation to receive the item into
            quantity: The quantity to receive
            user: The User performing the action
            status: The StockStatus to assign to the item (default: StockStatus.OK)

        Keyword Arguments:
            batch_code: Optional batch code for the new StockItem
            serials: Optional list of serial numbers to assign to the new StockItem(s)
            note: Optional note, recorded against the item's tracking entry (not the
                StockItem itself)
            packaging: Optional packaging field for the StockItem
            barcode: Optional barcode field for the StockItem
            notify: If true, notify users of received items

        Raises:
            ValidationError: If the quantity is negative or otherwise invalid
            ValidationError: If the order is not in the 'PLACED' state
        """
        self.receive_line_items(
            location,
            [
                {
                    'line_item': line,
                    'quantity': quantity,
                    'location': location,
                    'status': status,
                    **kwargs,
                }
            ],
            user,
        )


STOCK_SORT_CHOICES = stock.models.STOCK_SORT_CHOICES
STOCK_SORT_DEFAULT = stock.models.STOCK_SORT_DEFAULT

SERIALIZED_STOCK_CHOICES = [
    ('any', _('Allow any stock (serialized or unserialized)')),
    ('serialized', _('Serialized stock only')),
    ('unserialized', _('Unserialized stock only')),
]

SERIALIZED_STOCK_DEFAULT = 'any'


class SalesOrder(SalesOrderFeatureMixin, AuditedOrderMixin, TotalPriceMixin, Order):
    """A SalesOrder represents a list of goods shipped outwards to a customer."""

    REFERENCE_PATTERN_SETTING = 'SALESORDER_REFERENCE_PATTERN'
    REQUIRE_RESPONSIBLE_SETTING = 'SALESORDER_REQUIRE_RESPONSIBLE'
    STATUS_CLASS = SalesOrderStatus
    UNLOCK_SETTING = 'SALESORDER_EDIT_COMPLETED_ORDERS'

    class Meta:
        """Model meta options."""

        verbose_name = _('Sales Order')

    def clean_line_item(self, line):
        """Clean a line item for this SalesOrder."""
        super().clean_line_item(line)
        line.shipped = 0

    def report_context(self) -> SalesOrderReportContext:
        """Generate report context data for this SalesOrder."""
        return_ctx: SalesOrderReportContext = super().report_context()

        return_ctx.update({'customer': self.customer})
        return return_ctx

    def get_absolute_url(self) -> str:
        """Get the 'web' URL for this order."""
        return pui_url(f'/sales/sales-order/{self.pk}')

    @staticmethod
    def get_api_url() -> str:
        """Return the API URL associated with the SalesOrder model."""
        return reverse('api-so-list')

    @classmethod
    def get_status_class(cls):
        """Return the SalesOrderStatus class."""
        return SalesOrderStatusGroups

    @classmethod
    def api_defaults(cls, request=None) -> dict:
        """Return default values for this model when issuing an API OPTIONS request."""
        defaults = {'reference': order.validators.generate_next_sales_order_reference()}

        return defaults

    @classmethod
    def barcode_model_type_code(cls) -> str:
        """Return the associated barcode model type code for this model."""
        return 'SO'

    def subscribed_users(self) -> list[User]:
        """Return a list of users subscribed to this SalesOrder.

        By this, we mean users to are interested in any of the parts associated with this order.
        """
        subscribed_users = set()

        for line in self.lines.all():
            if line.part:
                # Add the part to the list of subscribed users
                for user in line.part.get_subscribers():
                    subscribed_users.add(user)

        return list(subscribed_users)

    def __str__(self):
        """Render a string representation of this SalesOrder."""
        return f'{self.reference} - {self.customer.name if self.customer else _("deleted")}'

    reference = models.CharField(
        unique=True,
        max_length=64,
        blank=False,
        verbose_name=_('Reference'),
        help_text=_('Order reference'),
        default=order.validators.generate_next_sales_order_reference,
        validators=[order.validators.validate_sales_order_reference],
    )

    customer = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        limit_choices_to={'is_customer': True},
        related_name='return_orders',
        verbose_name=_('Customer'),
        help_text=_('Company to which the items are being sold'),
    )

    @property
    def company(self):
        """Accessor helper for Order base."""
        return self.customer

    status = InvenTreeCustomStatusModelField(
        default=SalesOrderStatus.PENDING.value,
        choices=SalesOrderStatus.items(),
        status_class=SalesOrderStatus,
        verbose_name=_('Status'),
        help_text=_('Sales order status'),
    )

    customer_reference = models.CharField(
        max_length=64,
        blank=True,
        verbose_name=_('Customer Reference '),
        help_text=_('Customer order reference code'),
    )

    shipment_date = models.DateField(
        blank=True, null=True, verbose_name=_('Shipment Date')
    )

    shipped_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='+',
        verbose_name=_('shipped by'),
    )

    @property
    def is_pending(self) -> bool:
        """Return True if this order is 'pending'."""
        return self.status == SalesOrderStatus.PENDING

    @property
    def is_open(self) -> bool:
        """Return True if this order is 'open' (either 'pending' or 'in_progress')."""
        return self.status in SalesOrderStatusGroups.OPEN

    @property
    def stock_allocations(self) -> QuerySet:
        """Return a queryset containing all allocations for this order."""
        return SalesOrderAllocation.objects.filter(
            line__in=[line.pk for line in self.lines.all()]
        )

    def is_fully_allocated(self) -> bool:
        """Return True if all line items are fully allocated."""
        return all(line.is_fully_allocated() for line in self.lines.all())

    def is_overallocated(self) -> bool:
        """Return true if any lines in the order are over-allocated."""
        return any(line.is_overallocated() for line in self.lines.all())

    @transaction.atomic
    def auto_allocate_stock(
        self,
        location: Optional[stock.models.StockLocation] = None,
        exclude_location: Optional[stock.models.StockLocation] = None,
        shipment: Optional['SalesOrderShipment'] = None,
        line_ids: Optional[list] = None,
        **kwargs,
    ):
        """Automatically allocate stock items against this SalesOrder.

        For each unallocated line item, finds available stock for
        the line's part, filtered and sorted according to the supplied kwargs, then
        creates SalesOrderAllocation records in bulk.

        Arguments:
            location: If provided, only consider stock within this location tree.
            exclude_location: If provided, exclude stock within this location tree.
            shipment: Optional shipment to assign allocations to.
            line_ids: If provided, only allocate against these specific line item PKs.

        Kwargs:
            interchangeable (bool): If True (default), consume stock from multiple
                items/locations to satisfy a line. If False, only allocate when a
                single item can cover the full remaining quantity.
        """
        stock_sort_by = kwargs.get('stock_sort_by', STOCK_SORT_DEFAULT)
        interchangeable = kwargs.get('interchangeable', True)
        serialized_stock = kwargs.get('serialized_stock', SERIALIZED_STOCK_DEFAULT)

        new_allocations = []

        # Lock this order's row, so that auto-allocation runs against this order are
        # serialized against each other (and against manual allocation requests,
        # which lock the same row) - line allocated quantities read below are current
        SalesOrder.objects.select_for_update().get(pk=self.pk)

        lines = self.lines.all()
        if line_ids:
            lines = lines.filter(pk__in=line_ids)

        # First pass: resolve the outstanding quantity and candidate stock items for each line.
        # Stock availability is resolved afterwards, once the candidate rows are locked.
        line_data = []
        candidate_stock = {}

        for line_item in lines:
            if not line_item.part:
                continue

            if line_item.part.virtual:
                continue

            unallocated = line_item.quantity - line_item.allocated_quantity()

            if unallocated <= 0:
                continue

            available_stock = stock.models.StockItem.objects.select_related(
                'part', 'location', 'purchase_order__supplier'
            ).filter(
                stock.models.StockItem.IN_STOCK_FILTER,
                stock.models.StockItem.allowed_expiry_filter(
                    'STOCK_ALLOW_EXPIRED_SALE'
                ),
                part=line_item.part,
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

            if serialized_stock == 'serialized':
                available_stock = available_stock.filter(
                    serial__isnull=False, quantity=1
                ).exclude(serial='')
            elif serialized_stock == 'unserialized':
                available_stock = available_stock.filter(
                    Q(serial__isnull=True) | Q(serial='')
                )

            # Handle NULL expiry_date last when sorting by expiry.
            if stock_sort_by == stock.models.StockSortOrder.EXPIRY_SOONEST:
                available_stock = available_stock.order_by(
                    F('expiry_date').asc(nulls_last=True)
                )
            else:
                available_stock = available_stock.order_by(stock_sort_by)

            # Allow plugins to filter / reorder the candidate stock items
            available_stock = apply_allocate_mixin(
                'filter_sales_order_allocation', line_item, available_stock, **kwargs
            )

            available_stock = list(available_stock)

            if len(available_stock) == 0:
                continue

            for stock_item in available_stock:
                candidate_stock[stock_item.pk] = stock_item

            line_data.append((line_item, unallocated, available_stock))

        # Lock every candidate StockItem, and resolve the quantity of each which is
        # (still) available. This serializes against any concurrent allocation request
        # (against this or another order) touching the same stock items.
        available_by_pk = stock.models.StockItem.lock_for_allocation(
            candidate_stock.values()
        )

        # Second pass: allocate against the locked availability, deducting each new
        # allocation so that lines sharing a stock item cannot both claim it.
        for line_item, unallocated, available_stock in line_data:
            if not interchangeable and len(available_stock) > 1:
                # Only allocate when a single item can fully cover the requirement.
                single = next(
                    (
                        s
                        for s in available_stock
                        if available_by_pk.get(s.pk, 0) >= unallocated
                    ),
                    None,
                )
                if single is None:
                    continue
                available_stock = [single]

            for stock_item in available_stock:
                available_qty = available_by_pk.get(stock_item.pk, 0)

                if available_qty <= 0:
                    continue

                quantity = min(unallocated, available_qty)
                available_by_pk[stock_item.pk] = available_qty - quantity

                new_allocations.append(
                    SalesOrderAllocation(
                        line=line_item,
                        item=stock_item,
                        quantity=quantity,
                        shipment=shipment,
                    )
                )

                unallocated -= quantity

                if unallocated <= 0:
                    break

        SalesOrderAllocation.objects.bulk_create(new_allocations, batch_size=250)
        record_allocations_created(new_allocations)

    @transaction.atomic
    def allocate_serial_numbers(
        self,
        line_item: 'SalesOrderLineItem',
        quantity: int,
        serial_numbers: str,
        shipment: Optional['SalesOrderShipment'] = None,
    ) -> list['SalesOrderAllocation']:
        """Allocate stock items against this SalesOrder, by serial number.

        Arguments:
            line_item: The SalesOrderLineItem to allocate against
            quantity: The number of serial numbers expected
            serial_numbers: A string of serial numbers to allocate (e.g. "1,2,3-5")
            shipment: Optional shipment to assign the allocations to

        Raises:
            ValidationError: If the line item does not belong to this order,
                the serial numbers cannot be parsed, or any of the requested
                serial numbers do not exist or are unavailable for allocation.
        """
        if line_item.order != self:
            raise ValidationError(_('Line item is not associated with this order'))

        part = line_item.part

        serials = InvenTree.helpers.extract_serial_numbers(
            serial_numbers, quantity, part.get_latest_serial_number(), part=part
        )

        serials = [str(serial).strip() for serial in serials]

        serials_not_exist = set()
        serials_unavailable = set()
        stock_items_to_allocate = []

        # Bulk-fetch every candidate StockItem in a single query, keyed by serial,
        # rather than querying once per requested serial number
        candidate_items = {}

        for item in stock.models.StockItem.objects.select_related(
            'part', 'location', 'purchase_order__supplier'
        ).filter(part=part, serial__in=serials, quantity=1):
            candidate_items.setdefault(item.serial, item)

        for serial in serials:
            stock_item = candidate_items.get(serial)

            if stock_item is None:
                serials_not_exist.add(serial)
                continue

            if get_global_setting('SALESORDER_BLOCK_INCOMPLETE_ITEM_TESTS') and (
                stock_item.hasRequiredTests()
                and not stock_item.passedAllRequiredTests()
            ):
                serials_unavailable.add(serial)
                continue

            if not stock_item.in_stock:
                serials_unavailable.add(serial)
                continue

            # Expired stock may only be allocated if permitted
            try:
                stock_item.check_expired_allowed('STOCK_ALLOW_EXPIRED_SALE')
            except ValidationError:
                serials_unavailable.add(serial)
                continue

            # Lock the StockItem row, so that concurrent allocation requests are
            # serialized against each other, and re-validate the unallocated
            # quantity against the now-current (and now-locked) state
            if not stock_item.lock_quantity():
                serials_unavailable.add(serial)
                continue

            if stock_item.unallocated_quantity() < 1:
                serials_unavailable.add(serial)
                continue

            # At this point, the serial number is valid, and can be added to the list
            stock_items_to_allocate.append(stock_item)

        if len(serials_not_exist) > 0:
            error_msg = _('No match found for the following serial numbers')
            error_msg += ': '
            error_msg += ','.join(sorted(serials_not_exist))

            raise ValidationError({'serial_numbers': error_msg})

        if len(serials_unavailable) > 0:
            error_msg = _('The following serial numbers are unavailable')
            error_msg += ': '
            error_msg += ','.join(sorted(serials_unavailable))

            raise ValidationError({'serial_numbers': error_msg})

        allocations = [
            SalesOrderAllocation(
                line=line_item, item=stock_item, quantity=1, shipment=shipment
            )
            for stock_item in stock_items_to_allocate
        ]

        SalesOrderAllocation.objects.bulk_create(allocations, batch_size=250)
        record_allocations_created(allocations)

        return allocations

    def is_completed(self) -> bool:
        """Check if this order is "shipped" (all line items delivered).

        Note: Any "virtual" parts are ignored in this calculation.
        """
        lines = self.lines.all().filter(part__virtual=False)

        return all(line.is_completed() for line in lines)

    def can_complete(
        self, raise_error: bool = False, allow_incomplete_lines: bool = False
    ) -> bool:
        """Test if this SalesOrder can be completed.

        Arguments:
            raise_error: If True, raise ValidationError if the order cannot be completed
            allow_incomplete_lines: If True, allow incomplete line items when completing the order

        Raises:
            ValidationError: If the order cannot be completed, and raise_error is True
        """
        try:
            if self.status == SalesOrderStatus.COMPLETE.value:
                raise ValidationError(_('Order is already complete'))

            if self.status == SalesOrderStatus.CANCELLED.value:
                raise ValidationError(_('Order is already cancelled'))

            if self.pending_shipment_count > 0:
                raise ValidationError(
                    _('Order cannot be completed as there are incomplete shipments')
                )

            if self.pending_allocation_count > 0:
                raise ValidationError(
                    _('Order cannot be completed as there are incomplete allocations')
                )

            if not allow_incomplete_lines:
                pending_lines = self.pending_line_items().exclude(part__virtual=True)

                if pending_lines.count() > 0:
                    raise ValidationError(
                        _(
                            'Order cannot be completed as there are incomplete line items'
                        )
                    )

        except ValidationError as e:
            if raise_error:
                raise e
            else:
                return False

        return True

    # region fsm
    @deprecated("Use 'issue_order' instead", version='1.5.0')
    def place_order(self):
        """Deprecated version of 'issue_order'."""
        return self.issue_order()

    @inventree_transition(
        field=status,
        source=[SalesOrderStatus.PENDING, SalesOrderStatus.ON_HOLD],
        target=SalesOrderStatus.IN_PROGRESS,
        event=SalesOrderEvents.ISSUED,
    )
    def issue_order(self):
        """Transition this SalesOrder to IN_PROGRESS status.

        The order must currently be PENDING or ON_HOLD.
        """
        self.issue_date = InvenTree.helpers.current_date()

        notify_responsible(
            self,
            SalesOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.NewOrder,
            extra_users=self.subscribed_users(),
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_issue(self) -> bool:
        """Return True if this order can be issued."""
        return can_proceed(self.issue_order)

    @inventree_transition(
        field=status,
        source=[SalesOrderStatus.PENDING, SalesOrderStatus.IN_PROGRESS],
        target=SalesOrderStatus.ON_HOLD,
        event=SalesOrderEvents.HOLD,
    )
    def hold_order(self):
        """Transition this SalesOrder to ON_HOLD status.

        The order must currently be PENDING or IN_PROGRESS.
        """

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_hold(self) -> bool:
        """Return True if this order can be placed on hold."""
        return can_proceed(self.hold_order)

    def _ship_complete_action(self, user=None, **kwargs) -> SalesOrderStatus:
        """Shared logic for ship_order and complete_order.

        Returns the target state (SHIPPED or COMPLETE) based on global settings
        and the current order state.

        Raises:
            TransitionNotAllowed: if business-logic preconditions are not met.
        """
        if not self.can_complete(**kwargs):
            raise ValidationError('Order cannot be shipped or completed at this time')

        bypass_shipped = InvenTree.helpers.str2bool(
            get_global_setting('SALESORDER_SHIP_COMPLETE')
        )

        for line in self.lines.all():
            if line.part and line.part.virtual and line.shipped != line.quantity:
                line.shipped = line.quantity
                line.save()

            if line.part:
                line.part.schedule_pricing_update(create=True)

        if self.shipment_date is None:
            self.shipped_by = user
            self.shipment_date = InvenTree.helpers.current_date()

        trigger_event(
            SalesOrderEvents.COMPLETED, id=self.pk, user_id=user.pk if user else None
        )

        if bypass_shipped or self.status == SalesOrderStatus.SHIPPED:
            return SalesOrderStatus.COMPLETE
        else:
            return SalesOrderStatus.SHIPPED

    @inventree_transition(
        field=status,
        source=[
            SalesOrderStatus.PENDING,
            SalesOrderStatus.IN_PROGRESS,
            SalesOrderStatus.ON_HOLD,
            SalesOrderStatus.SHIPPED,
        ],
        target=RETURN_VALUE(SalesOrderStatus.SHIPPED, SalesOrderStatus.COMPLETE),
    )
    def ship_order(self, user=None, **kwargs):
        """Attempt to ship or complete this SalesOrder.

        The order must currently be PENDING, IN_PROGRESS, ON_HOLD, or already SHIPPED.
        Depending on global settings, the order will transition to SHIPPED or COMPLETE.
        """
        return self._ship_complete_action(user=user, **kwargs)

    @inventree_transition(
        field=status,
        source=[
            SalesOrderStatus.PENDING,
            SalesOrderStatus.IN_PROGRESS,
            SalesOrderStatus.ON_HOLD,
            SalesOrderStatus.SHIPPED,
        ],
        target=RETURN_VALUE(SalesOrderStatus.SHIPPED, SalesOrderStatus.COMPLETE),
    )
    def complete_order(self, user=None, **kwargs):
        """Attempt to complete this SalesOrder.

        The order must currently be IN_PROGRESS, ON_HOLD, or SHIPPED.
        Depending on global settings, the order will transition to SHIPPED or COMPLETE.
        """
        return self._ship_complete_action(user=user, **kwargs)

    @inventree_transition(
        field=status,
        source=[
            SalesOrderStatus.PENDING,
            SalesOrderStatus.ON_HOLD,
            SalesOrderStatus.IN_PROGRESS,
            SalesOrderStatus.SHIPPED,
        ],
        target=SalesOrderStatus.CANCELLED,
        event=SalesOrderEvents.CANCELLED,
    )
    def cancel_order(self):
        """Transition this SalesOrder to CANCELLED status.

        Deletes all pending stock allocations.
        """
        for line in self.lines.all():
            for allocation in line.allocations.all():
                allocation.delete()

        notify_responsible(
            self,
            SalesOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.OrderCanceled,
            extra_users=self.subscribed_users(),
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_cancel(self) -> bool:
        """Return True if this order can be cancelled."""
        return can_proceed(self.cancel_order)

    # endregion fsm

    @property
    def line_count(self) -> int:
        """Return the total number of lines associated with this order."""
        return self.lines.count()

    def completed_line_items(self) -> QuerySet:
        """Return a queryset of the completed line items for this order."""
        return self.lines.filter(shipped__gte=F('quantity'))

    def pending_line_items(self) -> QuerySet:
        """Return a queryset of the pending line items for this order.

        Note: We exclude "virtual" parts here, as they do not get allocated
        """
        return self.lines.filter(shipped__lt=F('quantity')).exclude(part__virtual=True)

    @property
    def completed_line_count(self) -> int:
        """Return the number of completed lines for this order."""
        return self.completed_line_items().count()

    @property
    def pending_line_count(self) -> int:
        """Return the number of pending (incomplete) lines associated with this order."""
        return self.pending_line_items().count()

    def completed_shipments(self) -> QuerySet:
        """Return a queryset of the completed shipments for this order."""
        return self.shipments.exclude(shipment_date=None)

    def pending_shipments(self) -> QuerySet:
        """Return a queryset of the pending shipments for this order."""
        return self.shipments.filter(shipment_date=None)

    def allocations(self) -> QuerySet:
        """Return a queryset of all allocations for this order."""
        return SalesOrderAllocation.objects.filter(line__order=self)

    def pending_allocations(self) -> QuerySet:
        """Return a queryset of any pending allocations for this order.

        Allocations are pending if:

        a) They are not associated with a SalesOrderShipment
        b) The linked SalesOrderShipment has not been shipped
        """
        Q1 = Q(shipment=None)
        Q2 = Q(shipment__shipment_date=None)

        return self.allocations().filter(Q1 | Q2).distinct()

    @property
    def shipment_count(self) -> int:
        """Return the total number of shipments associated with this order."""
        return self.shipments.count()

    @property
    def completed_shipment_count(self) -> int:
        """Return the number of completed shipments associated with this order."""
        return self.completed_shipments().count()

    @property
    def pending_shipment_count(self) -> int:
        """Return the number of pending shipments associated with this order."""
        return self.pending_shipments().count()

    @property
    def pending_allocation_count(self) -> int:
        """Return the number of pending (non-shipped) allocations."""
        return self.pending_allocations().count()


@receiver(post_save, sender=SalesOrder, dispatch_uid='sales_order_post_save')
def after_save_sales_order(sender, instance: SalesOrder, created: bool, **kwargs):
    """Callback function to be executed after a SalesOrder is saved.

    - If the SALESORDER_DEFAULT_SHIPMENT setting is enabled, create a default shipment
    - Ignore if the database is not ready for access
    - Ignore if data import is active
    """
    if (
        not InvenTree.ready.canAppAccessDatabase(allow_test=True)
        or InvenTree.ready.isImportingData()
    ):
        return

    if created:
        # A new SalesOrder has just been created

        if get_global_setting('SALESORDER_DEFAULT_SHIPMENT'):
            # Create default shipment
            SalesOrderShipment.objects.create(order=instance, reference='1')


class OrderLineItem(InvenTreeMetadataModel):
    """Abstract model for an order line item.

    Attributes:
        quantity: Number of items
        line: The line number for this item (optional)
        line_int: An integer line number for this item (optional - used for natural sorting)
        reference: Reference text (e.g. customer reference) for this line item
        project_code: Project code associated with this line item (optional)
        note: Annotation for the item
        target_date: An (optional) date for expected shipment of this line item.
    """

    class Meta:
        """Metaclass options. Abstract ensures no database table is created."""

        abstract = True

    def save(self, *args, **kwargs):
        """Custom save method for the OrderLineItem model.

        Calls save method on the linked order
        """
        if self.order and self.order.check_locked():
            raise ValidationError({
                'non_field_errors': _('The order is locked and cannot be modified')
            })

        update_order = kwargs.pop('update_order', True)

        # Update the integer representation of the line number (for natural sorting)
        if self.line:
            try:
                self.line_int = int(self.line)
            except (TypeError, ValueError):
                self.line_int = 0
        else:
            self.line_int = 0

        super().save(*args, **kwargs)
        if update_order and self.order:
            self.order.save()

    def delete(self, *args, **kwargs):
        """Custom delete method for the OrderLineItem model.

        Calls save method on the linked order
        """
        if self.order and self.order.check_locked():
            raise ValidationError({
                'non_field_errors': _('The order is locked and cannot be modified')
            })

        super().delete(*args, **kwargs)
        self.order.save()

    quantity = RoundingDecimalField(
        verbose_name=_('Quantity'),
        help_text=_('Item quantity'),
        default=1,
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
    )

    discount = models.DecimalField(
        verbose_name=_('Discount'),
        help_text=_('Discount percentage applied to this line item (0-100)'),
        default=0,
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    @property
    def total_line_price(self):
        """Return the total price for this line item, after any discount is applied."""
        if self.price:
            return self.quantity * self.price * (1 - self.discount / 100)

    line = models.CharField(
        max_length=20,
        blank=True,
        default='',
        null=False,
        verbose_name=_('Line Number'),
        help_text=_('Line number for this item (optional)'),
    )

    line_int = models.IntegerField(default=0, blank=False, null=False)

    reference = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_('Reference'),
        help_text=_('Line item reference'),
    )

    notes = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Notes'),
        help_text=_('Line item notes'),
    )

    link = InvenTreeURLField(
        blank=True,
        verbose_name=_('Link'),
        help_text=_('Link to external page'),
        max_length=2000,
    )

    target_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Target Date'),
        help_text=_(
            'Target date for this line item (leave blank to use the target date from the order)'
        ),
    )

    project_code = models.ForeignKey(
        common_models.ProjectCode,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Project Code'),
        help_text=_('Select project code for this order'),
    )


class OrderExtraLine(OrderLineItem):
    """Abstract Model for a single ExtraLine in a Order.

    Attributes:
        price: The unit sale price for this OrderLineItem
    """

    class Meta:
        """Metaclass options. Abstract ensures no database table is created."""

        abstract = True

    def __str__(self):
        """Render a string representation of an extra line item."""
        return '{n} x {description} - {order}'.format(
            n=decimal2string(self.quantity),
            description=self.description or self.reference or _('Extra line'),
            order=self.order,
        )

    description = models.CharField(
        max_length=250,
        blank=True,
        verbose_name=_('Description'),
        help_text=_('Line item description (optional)'),
    )

    context = models.JSONField(
        blank=True,
        null=True,
        verbose_name=_('Context'),
        help_text=_('Additional context for this line'),
    )

    price = InvenTreeModelMoneyField(
        max_digits=19,
        decimal_places=6,
        null=True,
        blank=True,
        allow_negative=True,
        verbose_name=_('Price'),
        help_text=_('Unit price'),
    )


class PurchaseOrderLineItem(
    PurchaseOrderFeatureMixin, AuditedLineItemMixin, OrderLineItem
):
    """Model for a purchase order line item.

    Attributes:
        order: Reference to a PurchaseOrder object
        part: Reference to a SupplierPart object
        received: Number of items received
        purchase_price: Unit purchase price for this line item
        build_order: Link to an external BuildOrder to be fulfilled by this line item
        destination: Destination for received items
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Purchase Order Line Item')

    @classmethod
    def get_overdue_filter(cls):
        """Filter for determining if a particular PurchaseOrderLineItem is overdue."""
        return (
            Q(received__lt=F('quantity'))
            & ~Q(target_date=None)
            & Q(target_date__lt=InvenTree.helpers.current_date())
        )

    @staticmethod
    def get_api_url() -> str:
        """Return the API URL associated with the PurchaseOrderLineItem model."""
        return reverse('api-po-line-list')

    def clean(self) -> None:
        """Custom clean method for the PurchaseOrderLineItem model.

        Raises:
            ValidationError: If the SupplierPart does not match the PurchaseOrder supplier
            ValidationError: If the linked BuildOrder is not marked as external
            ValidationError: If the linked BuildOrder part does not match the line item part
        """
        super().clean()

        if self.order.supplier and self.part:
            # Supplier part *must* point to the same supplier!
            if self.part.supplier != self.order.supplier:
                raise ValidationError({'part': _('Supplier part must match supplier')})

        # Link to the base part
        part = self.part.part

        if self.build_order:
            if not self.build_order.external:
                raise ValidationError({
                    'build_order': _('Build order must be marked as external')
                })

            if part:
                if not part.assembly:
                    raise ValidationError({
                        'build_order': _(
                            'Build orders can only be linked to assembly parts'
                        )
                    })

                if self.build_order.part != self.part.part:
                    raise ValidationError({
                        'build_order': _('Build order part must match line item part')
                    })

        # Extra checks for external builds
        if part and part.assembly and get_global_setting('BUILDORDER_EXTERNAL_BUILDS'):
            if not self.build_order and get_global_setting(
                'BUILDORDER_EXTERNAL_REQUIRED'
            ):
                raise ValidationError({
                    'build_order': _(
                        'An external build order is required for assembly parts'
                    )
                })

    def __str__(self):
        """Render a string representation of a PurchaseOrderLineItem instance."""
        return '{n} x {part} - {po}'.format(
            n=decimal2string(self.quantity),
            part=self.part.SKU if self.part else 'unknown part',
            po=self.order,
        )

    order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name='lines',
        verbose_name=_('Order'),
        help_text=_('Purchase Order'),
    )

    def get_base_part(self):
        """Return the base part.Part object for the line item.

        Note: Returns None if the SupplierPart is not set!
        """
        if self.part is None:
            return None
        return self.part.part

    part = models.ForeignKey(
        SupplierPart,
        on_delete=models.SET_NULL,
        blank=False,
        null=True,
        related_name='purchase_order_line_items',
        verbose_name=_('Part'),
        help_text=_('Supplier part'),
    )

    received = models.DecimalField(
        decimal_places=5,
        max_digits=15,
        default=0,
        verbose_name=_('Received'),
        help_text=_('Number of items received'),
    )

    purchase_price = InvenTreeModelMoneyField(
        max_digits=19,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name=_('Purchase Price'),
        help_text=_('Unit purchase price'),
    )

    @property
    def price(self):
        """Return the 'purchase_price' field as 'price'."""
        return self.purchase_price

    build_order = models.ForeignKey(
        'build.Build',
        on_delete=models.SET_NULL,
        blank=True,
        related_name='external_line_items',
        limit_choices_to={'external': True},
        null=True,
        verbose_name=_('Build Order'),
        help_text=_('External Build Order to be fulfilled by this line item'),
    )

    destination = TreeForeignKey(
        'stock.StockLocation',
        on_delete=models.SET_NULL,
        verbose_name=_('Destination'),
        related_name='po_lines',
        blank=True,
        null=True,
        help_text=_('Destination for received items'),
    )

    def get_destination(self):
        """Show where the line item is or should be placed.

        1. If a destination is specified against this line item, return that.
        2. If a destination is specified against the PurchaseOrderPart, return that.
        3. If a default location is specified against the linked Part, return that.
        """
        if self.destination:
            return self.destination

        if self.order.destination:
            return self.order.destination

        if self.part and self.part.part and self.part.part.default_location:
            return self.part.part.default_location

    def validate_receive(self, data: dict) -> None:
        """Run plugin validation against a proposed receipt of this line item.

        Each active ValidationMixin plugin is offered the chance to reject
        the receipt via its 'validate_purchase_order_receive' method.

        Arguments:
            data: The proposed receipt data (quantity, location, batch_code, serials, etc)

        Raises:
            ValidationError: If any plugin rejects the receipt, or a plugin fails unexpectedly
        """
        from plugin import PluginMixinEnum, registry

        if InvenTree.ready.isReadOnlyCommand():
            return

        for plugin in registry.with_mixin(PluginMixinEnum.VALIDATION):
            try:
                if plugin.validate_purchase_order_receive(self, data) is True:
                    return
            except ValidationError:
                raise
            except Exception:
                # Fail closed - a broken plugin must not silently bypass validation
                log_error('validate_purchase_order_receive', plugin=plugin.slug)
                raise ValidationError(_('Error running plugin validation'))

    def remaining(self):
        """Calculate the number of items remaining to be received."""
        r = self.quantity - self.received
        return max(r, 0)

    def is_completed(self) -> bool:
        """Determine if this line item has been fully received."""
        return self.received >= self.quantity

    def update_pricing(self) -> None:
        """Update pricing information based on the supplier part data."""
        if self.part:
            price = self.part.get_price(
                self.quantity, currency=self.purchase_price_currency
            )

            if price is None or self.quantity == 0:
                return

            self.purchase_price = Decimal(price) / Decimal(self.quantity)
            self.save()


class PurchaseOrderExtraLine(
    PurchaseOrderFeatureMixin, AuditedLineItemMixin, OrderExtraLine
):
    """Model for a single ExtraLine in a PurchaseOrder.

    Attributes:
        order: Link to the PurchaseOrder that this line belongs to
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Purchase Order Extra Line')

    @staticmethod
    def get_api_url() -> str:
        """Return the API URL associated with the PurchaseOrderExtraLine model."""
        return reverse('api-po-extra-line-list')

    order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name='extra_lines',
        verbose_name=_('Order'),
        help_text=_('Purchase Order'),
    )


class SalesOrderLineItem(SalesOrderFeatureMixin, AuditedLineItemMixin, OrderLineItem):
    """Model for a single LineItem in a SalesOrder.

    Attributes:
        order: Link to the SalesOrder that this line item belongs to
        part: Link to a Part object (may be null)
        sale_price: The unit sale price for this OrderLineItem
        shipped: The number of items which have actually shipped against this line item
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Sales Order Line Item')

    @classmethod
    def get_overdue_filter(cls):
        """Filter for determining if a particular SalesOrderLineItem is overdue."""
        return (
            Q(shipped__lt=F('quantity'))
            & ~Q(target_date=None)
            & Q(target_date__lt=InvenTree.helpers.current_date())
        )

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the SalesOrderLineItem model."""
        return reverse('api-so-line-list')

    def clean(self) -> None:
        """Perform extra validation steps for this SalesOrderLineItem instance.

        Raises:
            ValidationError: If the linked part is not salable
        """
        super().clean()

        if self.part and not self.part.salable:
            raise ValidationError({
                'part': _('Only salable parts can be assigned to a sales order')
            })

    def __str__(self):
        """Render a string representation of a SalesOrderLineItem instance."""
        return '{n} x {part} - {order}'.format(
            n=decimal2string(self.quantity),
            part=self.part.full_name if self.part else _('Unknown part'),
            order=self.order,
        )

    order = models.ForeignKey(
        SalesOrder,
        on_delete=models.CASCADE,
        related_name='lines',
        verbose_name=_('Order'),
        help_text=_('Sales Order'),
    )

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.SET_NULL,
        related_name='sales_order_line_items',
        null=True,
        verbose_name=_('Part'),
        help_text=_('Part'),
        limit_choices_to={'salable': True},
    )

    sale_price = InvenTreeModelMoneyField(
        max_digits=19,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name=_('Sale Price'),
        help_text=_('Unit sale price'),
    )

    @property
    def price(self):
        """Return the 'sale_price' field as 'price'."""
        return self.sale_price

    shipped = RoundingDecimalField(
        verbose_name=_('Shipped'),
        help_text=_('Shipped quantity'),
        default=0,
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
    )

    def fulfilled_quantity(self):
        """Return the total stock quantity fulfilled against this line item."""
        if not self.pk:
            return 0

        query = self.order.stock_items.filter(part=self.part).aggregate(
            fulfilled=Coalesce(Sum('quantity'), Decimal(0))
        )

        return query['fulfilled']

    def allocated_quantity(self):
        """Return the total stock quantity allocated to this LineItem.

        This is a summation of the quantity of each attached StockItem
        """
        if not self.pk:
            return 0

        query = self.allocations.aggregate(
            allocated=Coalesce(Sum('quantity'), Decimal(0))
        )

        return query['allocated']

    def is_fully_allocated(self) -> bool:
        """Return True if this line item is fully allocated."""
        # If the linked part is "virtual", then we cannot allocate stock against it
        if self.part and self.part.virtual:
            return True

        if self.order.status == SalesOrderStatus.SHIPPED:
            return self.fulfilled_quantity() >= self.quantity

        return self.allocated_quantity() >= self.quantity

    def is_overallocated(self) -> bool:
        """Return True if this line item is over allocated."""
        return self.allocated_quantity() > self.quantity

    def is_completed(self) -> bool:
        """Return True if this line item is completed (has been fully shipped)."""
        # A "virtual" part is always considered to be "completed"
        if self.part and self.part.virtual:
            return True

        return self.shipped >= self.quantity


class SalesOrderShipmentReportContext(report.mixins.BaseReportContext, TypedDict):
    """Context for the SalesOrderShipment model.

    Attributes:
        allocations: QuerySet of SalesOrderAllocation objects
        address: The shipping address for this shipment (or order)
        order: The associated SalesOrder object
        reference: Shipment reference string
        shipment: The SalesOrderShipment object itself
        tracking_number: Shipment tracking number string
        title: Title for the report
    """

    allocations: report.mixins.QuerySet['SalesOrderAllocation']
    order: 'SalesOrder'
    reference: str
    address: 'Address'
    shipment: 'SalesOrderShipment'
    tracking_number: str
    title: str


class SalesOrderShipment(
    SalesOrderFeatureMixin,
    InvenTreeAuditMixin,
    InvenTreeParameterMixin,
    InvenTreeAttachmentMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    report.mixins.InvenTreeReportMixin,
    InvenTreeMetadataModel,
):
    """The SalesOrderShipment model represents a physical shipment made against a SalesOrder.

    - Points to a single SalesOrder object
    - Multiple SalesOrderAllocation objects point to a particular SalesOrderShipment
    - When a given SalesOrderShipment is "shipped", stock items are removed from stock

    Attributes:
        order: SalesOrder reference
        shipment_address: Shipping address for this shipment (optional)
        contact: Point of contact for this shipment (optional)
        shipment_date: Date this shipment was "shipped" (or null)
        checked_by: User reference field indicating who checked this order
        reference: Custom reference text for this shipment (e.g. consignment number?)
    """

    # Changes to a shipment are included in the history of the sales order
    AUDIT_PARENT_FIELD = 'order'

    AUDIT_EXCLUDE_FIELDS = (
        # Derived from 'barcode_data'
        'barcode_hash',
    )

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'SS'

    class Meta:
        """Metaclass defines extra model options."""

        # Shipment reference must be unique for a given sales order
        unique_together = ['order', 'reference']
        verbose_name = _('Sales Order Shipment')

    def clean(self) -> None:
        """Custom clean method for the SalesOrderShipment class.

        Raises:
            ValidationError: If the shipment address or contact does not match the customer
        """
        super().clean()

        if self.order and self.shipment_address:
            if self.shipment_address.company != self.order.customer:
                raise ValidationError({
                    'shipment_address': _('Shipment address must match the customer')
                })

        if self.order and self.contact:
            if self.contact.company != self.order.customer:
                raise ValidationError({
                    'contact': _('Contact does not match the customer')
                })

    @staticmethod
    def get_api_url() -> str:
        """Return the API URL associated with the SalesOrderShipment model."""
        return reverse('api-so-shipment-list')

    def report_context(self) -> SalesOrderShipmentReportContext:
        """Generate context data for the reporting interface."""
        return {
            'allocations': self.allocations,
            'order': self.order,
            'address': self.address,
            'reference': self.reference,
            'shipment': self,
            'tracking_number': self.tracking_number,
            'title': str(self),
        }

    def __str__(self):
        """Render a string representation of a SalesOrderShipment instance."""
        return '{order} - {label} {reference}'.format(
            order=self.order, label=_('Shipment'), reference=self.reference
        )

    order = models.ForeignKey(
        SalesOrder,
        on_delete=models.CASCADE,
        blank=False,
        null=False,
        related_name='shipments',
        verbose_name=_('Order'),
        help_text=_('Sales Order'),
    )

    shipment_address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Address'),
        help_text=_('Shipping address for this shipment'),
        related_name='+',
    )

    contact = models.ForeignKey(
        Contact,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Contact'),
        help_text=_('Point of contact for this shipment'),
        related_name='+',
    )

    shipment_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Shipment Date'),
        help_text=_('Date of shipment'),
    )

    delivery_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Delivery Date'),
        help_text=_('Date of delivery of shipment'),
    )

    checked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name=_('Checked By'),
        help_text=_('User who checked this shipment'),
        related_name='+',
    )

    reference = models.CharField(
        max_length=100,
        blank=False,
        verbose_name=_('Shipment'),
        help_text=_('Shipment number'),
        default='1',
    )

    tracking_number = models.CharField(
        max_length=100,
        blank=True,
        unique=False,
        verbose_name=_('Tracking Number'),
        help_text=_('Shipment tracking information'),
    )

    invoice_number = models.CharField(
        max_length=100,
        blank=True,
        unique=False,
        verbose_name=_('Invoice Number'),
        help_text=_('Reference number for associated invoice'),
    )

    link = InvenTreeURLField(
        blank=True,
        verbose_name=_('Link'),
        help_text=_('Link to external page'),
        max_length=2000,
    )

    @property
    def address(self) -> Address:
        """Return the shipping address for this shipment.

        Lookup priority:
        - Specific address assigned to this shipment
        - Address assigned to the order
        - Primary address of the customer
        """
        return (
            self.shipment_address
            or self.order.address
            or self.order.customer.primary_address
        )

    def is_checked(self) -> bool:
        """Return True if this shipment has been checked."""
        return self.checked_by is not None

    def is_complete(self) -> bool:
        """Return True if this shipment has already been completed."""
        return self.shipment_date is not None

    def is_delivered(self) -> bool:
        """Return True if this shipment has already been delivered."""
        return self.delivery_date is not None

    def check_can_complete(self, raise_error: bool = True) -> bool:
        """Check if this shipment is able to be completed.

        Arguments:
            raise_error: If True, raise ValidationError if cannot complete
        """
        try:
            if self.shipment_date:
                # Shipment has already been sent!
                raise ValidationError(_('Shipment has already been sent'))

            if self.allocations.count() == 0:
                raise ValidationError(_('Shipment has no allocated stock items'))

            if (
                get_global_setting('SALESORDER_SHIPMENT_REQUIRES_CHECK')
                and not self.is_checked()
            ):
                raise ValidationError(
                    _('Shipment must be checked before it can be completed')
                )

        except ValidationError as e:
            if raise_error:
                raise e
            else:
                return False

        return True

    @transaction.atomic
    def complete_allocations(
        self, allocations: QuerySet, user: Optional[User] = None
    ) -> None:
        """Complete a set of SalesOrderAllocation objects, marking their stock as shipped to the customer.

        Arguments:
            allocations: QuerySet of SalesOrderAllocation objects to complete
            user: The user completing the allocations

        Notes:
            This unrolls what would otherwise be a per-allocation call, so that the underlying
            StockItem, audit log, SalesOrderLineItem and SalesOrderAllocation writes can
            be batched into a handful of bulk queries instead of several per allocation.
        """
        import part.tasks

        order = self.order
        customer = order.customer

        # Preselect related fields to avoid per-row database queries below
        allocations = list(allocations.select_related('line', 'item', 'item__part'))

        # Lock the distinct StockItem rows (in pk order, to avoid deadlocks) and
        # re-read their quantities, so the arithmetic below operates on the
        # current committed values. Stock adjustments elsewhere lock these
        # same rows, so concurrent adjustments cannot be silently overwritten.
        locked_quantities = dict(
            stock.models.StockItem.objects
            .select_for_update()
            .filter(pk__in={allocation.item_id for allocation in allocations})
            .order_by('pk')
            .values_list('pk', 'quantity')
        )

        # Likewise, lock the distinct SalesOrderLineItem rows and re-read their
        # 'shipped' quantities: another shipment against the same line may be
        # completed concurrently, and each must add to the latest value
        locked_shipped = dict(
            SalesOrderLineItem.objects
            .select_for_update()
            .filter(pk__in={allocation.line_id for allocation in allocations})
            .order_by('pk')
            .values_list('pk', 'shipped')
        )

        split_items = []  # (source_item, new_item, quantity) - stock to split off
        shipped_items = []  # (target_item, quantity) - stock to mark as shipped

        # Canonical (mutable) copy of each distinct StockItem being drawn from - multiple
        # allocations may draw from the same StockItem, so track running state
        seen_stock_items: dict = {}

        # Track the lines which have already been processed, to avoid double counting
        seen_lines: dict = {}

        # Allocations whose 'item' now points at a newly-split-off StockItem
        allocations_to_update = []

        for allocation in allocations:
            stock_item = seen_stock_items.get(allocation.item_id) or allocation.item

            if (locked_qty := locked_quantities.pop(stock_item.pk, None)) is not None:
                # First encounter: refresh the quantity from the locked database row
                stock_item.quantity = locked_qty
            elif stock_item.pk not in seen_stock_items:
                # The stock item no longer exists in the database - skip
                continue

            seen_stock_items[stock_item.pk] = stock_item
            quantity = min(allocation.quantity, stock_item.quantity)

            if quantity <= 0:
                continue

            if quantity < stock_item.quantity:
                # Split off exactly the shipped quantity into a new StockItem,
                # leaving the remainder in place as available stock
                new_item = copy.copy(stock_item)
                new_item._state = ModelState()
                new_item.pk = None
                new_item.quantity = quantity
                new_item.parent = stock_item

                stock_item.quantity -= quantity

                target_item = new_item
                split_items.append((stock_item, new_item, quantity))

                allocation.item = new_item
                allocations_to_update.append(allocation)
            else:
                target_item = stock_item

            # Resolve the final resting state of the target item now
            target_item.sales_order = order
            target_item.customer = customer
            target_item.location = None

            shipped_items.append((target_item, quantity))

            # Increase the "shipped" quantity for the associated line
            line = seen_lines.get(allocation.line_id)

            if line is None:
                # First encounter: refresh the quantity from the locked database row
                line = allocation.line
                line.shipped = locked_shipped.get(line.pk, line.shipped)

            line.shipped += quantity
            seen_lines[line.pk] = line

        # Nothing to do?
        if not seen_stock_items:
            return

        # Bulk-create the newly split-off stock items - this resolves their primary keys,
        # which the tracking entries below need
        new_stock_item_data = [new_item for _, new_item, _ in split_items]

        # Evaluate the queryset immediately (into a list) - otherwise, indexing into it
        # below would re-query the database once per split item
        new_stock_items = list(
            bulk_create_and_fetch(stock.models.StockItem, new_stock_item_data)
        )

        # Backfill the newly created StockItem objects into the split_items list,
        # then repoint every other reference to a placeholder (pk=None) copy at the
        # newly persisted instance instead - shipped_items and allocations_to_update
        # were populated with the pre-creation copies, which never gain a primary key
        split_item_map = {}

        for i, (source, placeholder, quantity) in enumerate(split_items):
            persisted = new_stock_items[i]

            # Retain the cached related objects (avoid per-item lookups)
            copy_related_cache(source, persisted)

            split_item_map[id(placeholder)] = persisted
            split_items[i] = (source, persisted, quantity)

        # Each split-off item carries the same (per unit) cost as its source item
        from pricing.models import StockItemCostEntry

        StockItemCostEntry.objects.copy_costs(
            (source, new_item) for source, new_item, _quantity in split_items
        )

        shipped_items = [
            (split_item_map.get(id(item), item), quantity)
            for item, quantity in shipped_items
        ]

        for allocation in allocations_to_update:
            allocation.item = split_item_map[id(allocation.item)]

        user_id = user.pk if user else None

        split_events = [
            ((), {'id': new_item.pk, 'parent': source_item.pk, 'user_id': user_id})
            for source_item, new_item, _quantity in split_items
        ]

        customer_events = [
            (
                (),
                {
                    'id': target_item.pk,
                    'customer': customer.pk if customer else None,
                    'user_id': user_id,
                },
            )
            for target_item, _quantity in shipped_items
        ]

        # Record the operation in the audit log - a single entry for each stock item
        with write_batched(), ExitStack() as events:

            def audit(item, code, deltas):
                """Record a named event against the provided stock item."""
                events.enter_context(audit_event(item, code, deltas=deltas, actor=user))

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

            for target_item, quantity in shipped_items:
                audit(
                    target_item,
                    StockHistoryCode.SHIPPED_AGAINST_SALES_ORDER,
                    {'quantity': quantity, 'salesorder': order, 'customer': customer},
                )

            # Newly split items are recorded as created (with the shipment event)
            record_created(stock.models.StockItem, new_stock_items)

            # Flush all StockItem field changes (quantity reductions, and shipment details)
            # Note: Newly split items were created with their final state (no update required),
            # and any other shipped item is one of the (existing) items drawn from
            audited_bulk_update(
                stock.models.StockItem,
                list(seen_stock_items.values()),
                ['quantity', 'sales_order', 'customer', 'location'],
            )

        # Update sales order lines for "seen_lines"
        audited_bulk_update(SalesOrderLineItem, list(seen_lines.values()), ['shipped'])

        # Repoint allocations onto their (possibly newly split) StockItem
        if allocations_to_update:
            SalesOrderAllocation.objects.bulk_update(allocations_to_update, ['item'])

        # Queue the ITEM_SPLIT / ITEM_ASSIGNED_TO_CUSTOMER plugin events in bulk,
        # rather than one offload_task() call (and one OrmQ insert) per item
        bulk_trigger_event(StockEvents.ITEM_SPLIT, split_events)
        bulk_trigger_event(StockEvents.ITEM_ASSIGNED_TO_CUSTOMER, customer_events)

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
    def complete_shipment(self, user, **kwargs):
        """Complete this particular shipment.

        Executes:
        1. Update any stock items associated with this shipment
        2. Update the "shipped" quantity of all associated line items
        3. Set the "shipment_date" to now

        Arguments:
            user: The user who is completing this shipment

        Returns:
            task_id: The ID of the background task which is processing this shipment
        """
        import order.tasks

        # Check if the shipment can be completed (throw error if not)
        self.check_can_complete()

        if tracking_number := kwargs.get('tracking_number'):
            self.tracking_number = tracking_number

        if invoice_number := kwargs.get('invoice_number'):
            self.invoice_number = invoice_number

        if link := kwargs.get('link'):
            self.link = link

        self.save()

        # Extract shipment date and delivery date from kwargs (if provided)
        shipment_date = kwargs.get('shipment_date', InvenTree.helpers.current_date())
        delivery_date = kwargs.get('delivery_date')

        # Offload the "completion" of each line item to the background worker
        # This may take some time, and we don't want to block the main thread
        task_id = InvenTree.tasks.offload_task(
            order.tasks.complete_sales_order_shipment,
            self.pk,
            user.pk if user else None,
            shipment_date,
            delivery_date=delivery_date,
            group='sales_order',
        )

        return task_id


class SalesOrderExtraLine(SalesOrderFeatureMixin, AuditedLineItemMixin, OrderExtraLine):
    """Model for a single ExtraLine in a SalesOrder.

    Attributes:
        order: Link to the SalesOrder that this line belongs to
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Sales Order Extra Line')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the SalesOrderExtraLine model."""
        return reverse('api-so-extra-line-list')

    order = models.ForeignKey(
        SalesOrder,
        on_delete=models.CASCADE,
        related_name='extra_lines',
        verbose_name=_('Order'),
        help_text=_('Sales Order'),
    )


class SalesOrderAllocation(SalesOrderFeatureMixin, models.Model):
    """This model is used to 'allocate' stock items to a SalesOrder. Items that are "allocated" to a SalesOrder are not yet "attached" to the order, but they will be once the order is fulfilled.

    Attributes:
        line: SalesOrderLineItem reference
        shipment: SalesOrderShipment reference
        item: StockItem reference
        quantity: Quantity to take from the StockItem
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Sales Order Allocation')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the SalesOrderAllocation model."""
        return reverse('api-so-allocation-list')

    def clean(self):
        """Validate the SalesOrderAllocation object.

        Executes:
        - Cannot allocate stock to a line item without a part reference
        - The referenced part must match the part associated with the line item
        - Allocated quantity cannot exceed the quantity of the stock item
        - Allocation quantity must be "1" if the StockItem is serialized
        - Allocation quantity cannot be zero
        """
        super().clean()

        errors = {}

        try:
            if not self.item:
                raise ValidationError({'item': _('Stock item has not been assigned')})
        except stock.models.StockItem.DoesNotExist:
            raise ValidationError({'item': _('Stock item has not been assigned')})

        try:
            if self.line.part != self.item.part:
                variants = self.line.part.get_descendants(include_self=True)
                if self.item.part not in variants:
                    errors['item'] = _(
                        'Cannot allocate stock item to a line with a different part'
                    )
        except PartModels.Part.DoesNotExist:
            errors['line'] = _('Cannot allocate stock to a line without a part')

        # Editing an active (unshipped) allocation to zero is permitted (it will be deleted)
        deleting = (
            not self._state.adding
            and self.quantity == 0
            and not (self.shipment_id and self.shipment.shipment_date is not None)
        )

        # Expired stock may only be newly allocated if permitted
        # (existing allocations of since-expired stock remain editable)
        if self._state.adding:
            try:
                self.item.check_expired_allowed('STOCK_ALLOW_EXPIRED_SALE')
            except ValidationError as exc:
                errors['item'] = exc.messages

        if not deleting:
            if self.quantity > self.item.quantity:
                errors['quantity'] = _(
                    'Allocation quantity cannot exceed stock quantity'
                )

            # Ensure that we do not 'over allocate' a stock item
            build_allocation_count = self.item.build_allocation_count()
            sales_allocation_count = self.item.sales_order_allocation_count(
                exclude_allocations={'pk': self.pk}
            )
            transfer_allocation_count = self.item.transfer_order_allocation_count()

            total_allocation = (
                build_allocation_count
                + sales_allocation_count
                + transfer_allocation_count
                + self.quantity
            )

            if total_allocation > self.item.quantity:
                errors['quantity'] = _('Stock item is over-allocated')

            if self.quantity <= 0:
                errors['quantity'] = _('Allocation quantity must be greater than zero')

            if self.item.serial and self.quantity != 1:
                errors['quantity'] = _('Quantity must be 1 for serialized stock item')

        if self.shipment and self.line.order != self.shipment.order:
            errors['line'] = _('Sales order does not match shipment')
            errors['shipment'] = _('Shipment does not match sales order')

        if len(errors) > 0:
            raise ValidationError(errors)

    line = models.ForeignKey(
        SalesOrderLineItem,
        on_delete=models.CASCADE,
        verbose_name=_('Line'),
        related_name='allocations',
    )

    shipment = models.ForeignKey(
        SalesOrderShipment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='allocations',
        verbose_name=_('Shipment'),
        help_text=_('Sales order shipment reference'),
    )

    item = models.ForeignKey(
        'stock.StockItem',
        on_delete=models.CASCADE,
        related_name='sales_order_allocations',
        limit_choices_to={
            'part__salable': True,
            'part__virtual': False,
            'belongs_to': None,
            'sales_order': None,
        },
        verbose_name=_('Item'),
        help_text=_('Select stock item to allocate'),
    )

    quantity = RoundingDecimalField(
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
        default=1,
        verbose_name=_('Quantity'),
        help_text=_('Enter stock allocation quantity'),
    )

    def get_location(self):
        """Return the <pk> value of the location associated with this allocation."""
        return self.item.location.id if self.item.location else None

    def get_po(self):
        """Return the PurchaseOrder associated with this allocation."""
        return self.item.purchase_order

    def complete_allocation(self, user=None):
        """Complete this allocation (called when the parent SalesOrder is marked as "shipped").

        Retained for backwards compatibility with external callers (e.g. plugins) which
        complete allocations one at a time - delegates to the bulk
        SalesOrderShipment.complete_allocations() implementation.
        """
        self.shipment.complete_allocations(
            SalesOrderAllocation.objects.filter(pk=self.pk), user=user
        )

        self.refresh_from_db()


class ReturnOrder(ReturnOrderFeatureMixin, AuditedOrderMixin, TotalPriceMixin, Order):
    """A ReturnOrder represents goods returned from a customer, e.g. an RMA or warranty.

    Attributes:
        customer: Reference to the customer
        sales_order: Reference to an existing SalesOrder (optional)
        status: The status of the order (refer to status_codes.ReturnOrderStatus)
    """

    REFERENCE_PATTERN_SETTING = 'RETURNORDER_REFERENCE_PATTERN'
    REQUIRE_RESPONSIBLE_SETTING = 'RETURNORDER_REQUIRE_RESPONSIBLE'
    STATUS_CLASS = ReturnOrderStatus
    UNLOCK_SETTING = 'RETURNORDER_EDIT_COMPLETED_ORDERS'

    class Meta:
        """Model meta options."""

        verbose_name = _('Return Order')

    def clean_line_item(self, line):
        """Clean a line item for this ReturnOrder."""
        super().clean_line_item(line)
        line.received_date = None
        line.outcome = ReturnOrderLineStatus.PENDING.value

    def report_context(self) -> ReturnOrderReportContext:
        """Generate report context data for this ReturnOrder."""
        return_ctx: ReturnOrderReportContext = super().report_context()

        return_ctx.update({'customer': self.customer})
        return return_ctx

    def get_absolute_url(self):
        """Get the 'web' URL for this order."""
        return pui_url(f'/sales/return-order/{self.pk}')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the ReturnOrder model."""
        return reverse('api-return-order-list')

    @classmethod
    def get_status_class(cls):
        """Return the ReturnOrderStatus class."""
        return ReturnOrderStatusGroups

    @classmethod
    def api_defaults(cls, request=None):
        """Return default values for this model when issuing an API OPTIONS request."""
        defaults = {
            'reference': order.validators.generate_next_return_order_reference()
        }

        return defaults

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'RO'

    def subscribed_users(self) -> list[User]:
        """Return a list of users subscribed to this ReturnOrder.

        By this, we mean users to are interested in any of the parts associated with this order.
        """
        subscribed_users = set()

        for line in self.lines.all():
            if line.item and line.item.part:
                # Add the part to the list of subscribed users
                for user in line.item.part.get_subscribers():
                    subscribed_users.add(user)

        return list(subscribed_users)

    def __str__(self):
        """Render a string representation of this ReturnOrder."""
        return f'{self.reference} - {self.customer.name if self.customer else _("no customer")}'

    reference = models.CharField(
        unique=True,
        max_length=64,
        blank=False,
        verbose_name=_('Reference'),
        help_text=_('Return Order reference'),
        default=order.validators.generate_next_return_order_reference,
        validators=[order.validators.validate_return_order_reference],
    )

    customer = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        limit_choices_to={'is_customer': True},
        related_name='sales_orders',
        verbose_name=_('Customer'),
        help_text=_('Company from which items are being returned'),
    )

    @property
    def company(self):
        """Accessor helper for Order base class."""
        return self.customer

    status = InvenTreeCustomStatusModelField(
        default=ReturnOrderStatus.PENDING.value,
        choices=ReturnOrderStatus.items(),
        status_class=ReturnOrderStatus,
        verbose_name=_('Status'),
        help_text=_('Return order status'),
    )

    customer_reference = models.CharField(
        max_length=64,
        blank=True,
        verbose_name=_('Customer Reference '),
        help_text=_('Customer order reference code'),
    )

    complete_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Completion Date'),
        help_text=_('Date order was completed'),
    )

    # region state changes
    @property
    def is_pending(self):
        """Return True if this order is pending."""
        return self.status == ReturnOrderStatus.PENDING

    @property
    def is_open(self):
        """Return True if this order is outstanding."""
        return self.status in ReturnOrderStatusGroups.OPEN

    @property
    def is_received(self):
        """Return True if this order is fully received."""
        return not self.lines.filter(received_date=None).exists()

    # region fsm

    @inventree_transition(
        field=status,
        source=[ReturnOrderStatus.PENDING, ReturnOrderStatus.IN_PROGRESS],
        target=ReturnOrderStatus.ON_HOLD,
        event=ReturnOrderEvents.HOLD,
    )
    def hold_order(self):
        """Transition this ReturnOrder to ON_HOLD status.

        The order must currently be PENDING or IN_PROGRESS.
        """

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_hold(self):
        """Return True if this order can be placed on hold."""
        return can_proceed(self.hold_order)

    @inventree_transition(
        field=status,
        source=[
            ReturnOrderStatus.PENDING,
            ReturnOrderStatus.ON_HOLD,
            ReturnOrderStatus.IN_PROGRESS,
        ],
        target=ReturnOrderStatus.CANCELLED,
        event=ReturnOrderEvents.CANCELLED,
    )
    def cancel_order(self):
        """Transition this ReturnOrder to CANCELLED status."""
        notify_responsible(
            self,
            ReturnOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.OrderCanceled,
            extra_users=self.subscribed_users(),
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_cancel(self):
        """Return True if this order can be cancelled."""
        return can_proceed(self.cancel_order)

    @inventree_transition(
        field=status,
        source=ReturnOrderStatus.IN_PROGRESS,
        target=ReturnOrderStatus.COMPLETE,
        event=ReturnOrderEvents.COMPLETED,
    )
    def complete_order(self):
        """Transition this ReturnOrder to COMPLETE status.

        The order must currently be IN_PROGRESS.
        """
        self.complete_date = InvenTree.helpers.current_date()

    @deprecated('Use issue_order directly', version='1.5.0')
    def place_order(self):
        """Deprecated version of 'issue_order'."""
        return self.issue_order()

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_issue(self) -> bool:
        """Return True if this order can be issued."""
        return can_proceed(self.issue_order)

    @inventree_transition(
        field=status,
        source=[ReturnOrderStatus.PENDING, ReturnOrderStatus.ON_HOLD],
        target=ReturnOrderStatus.IN_PROGRESS,
        event=ReturnOrderEvents.ISSUED,
    )
    def issue_order(self):
        """Transition this ReturnOrder to IN_PROGRESS status.

        The order must currently be PENDING or ON_HOLD.
        """
        self.issue_date = InvenTree.helpers.current_date()

        notify_responsible(
            self,
            ReturnOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.NewOrder,
            extra_users=self.subscribed_users(),
        )

    # endregion fsm
    # endregion

    @transaction.atomic
    def receive_line_item(self, line, location, user, **kwargs):
        """Receive a line item against this ReturnOrder.

        Arguments:
            line: ReturnOrderLineItem to receive
            location: StockLocation to receive the item to
            user: User performing the action

        Keyword Arguments:
            note: Additional notes to add to the tracking entry
            status: Status to set the StockItem to (default: StockStatus.QUARANTINED)

        Performs the following actions:
            - Transfers the StockItem to the specified location
            - Marks the StockItem as "quarantined"
            - Adds a tracking entry to the StockItem
            - Removes the 'customer' reference from the StockItem
        """
        # Lock the line item row against concurrent receipt, and re-read it
        # from the database. Without this, two simultaneous receipt requests
        # can both observe received_date=None, and each would split / process
        # the associated stock item.
        line = ReturnOrderLineItem.objects.select_for_update().get(pk=line.pk)

        # Prevent an item from being "received" multiple times
        if line.received_date is not None:
            logger.warning('receive_line_item called with item already returned')
            return

        if line.order_id != self.pk:
            raise ValidationError(_('Line item does not match return order'))

        # The stock item may have been reassigned since the line was added
        line.validate_item_customer()

        stock_item = line.item

        if not stock_item.serialized and line.quantity < stock_item.quantity:
            # Split the stock item if we are returning less than the full quantity
            stock_item = stock_item.splitStock(line.quantity, user=user)

            # Update the line item to point to the *new* stock item
            line.item = stock_item
            line.save()

        status = kwargs.get('status', StockStatus.QUARANTINED.value)

        if status is None:
            status = StockStatus.QUARANTINED.value

        deltas = {
            'status': status,
            'returnorder': self,
            'location': location,
            'quantity': float(line.quantity),
        }

        if stock_item.customer:
            deltas['customer'] = stock_item.customer

        # Update the StockItem
        stock_item.set_status(status)
        stock_item.location = location
        stock_item.customer = None
        stock_item.sales_order = None

        with stock_item.tracking_event(
            StockHistoryCode.RETURNED_AGAINST_RETURN_ORDER,
            user,
            notes=kwargs.get('note', ''),
            deltas=deltas,
        ):
            stock_item.save(add_note=False)

        stock_item.clearAllocations()

        # Update the LineItem
        line.received_date = InvenTree.helpers.current_date()
        line.save()

        trigger_event(
            ReturnOrderEvents.RECEIVED,
            id=self.pk,
            line_item_id=line.pk,
            user_id=user.pk if user else None,
        )

        # Notify responsible users
        notify_responsible(
            self,
            ReturnOrder,
            exclude=user,
            content=InvenTreeNotificationBodies.ReturnOrderItemsReceived,
            extra_users=line.item.part.get_subscribers(),
        )


class ReturnOrderLineItem(
    ReturnOrderFeatureMixin, AuditedLineItemMixin, StatusCodeMixin, OrderLineItem
):
    """Model for a single LineItem in a ReturnOrder."""

    STATUS_CLASS = ReturnOrderLineStatus
    STATUS_FIELD = 'outcome'

    class Meta:
        """Metaclass options for this model."""

        verbose_name = _('Return Order Line Item')
        unique_together = [('order', 'item')]

    @staticmethod
    def get_api_url():
        """Return the API URL associated with this model."""
        return reverse('api-return-order-line-list')

    def clean(self):
        """Perform extra validation steps for the ReturnOrderLineItem model."""
        super().clean()

        if not self.item:
            raise ValidationError({'item': _('Stock item must be specified')})

        if self.quantity > self.item.quantity:
            raise ValidationError({
                'quantity': _('Return quantity exceeds stock quantity')
            })

        if self.quantity <= 0:
            raise ValidationError({
                'quantity': _('Return quantity must be greater than zero')
            })

        if self.item.serialized and self.quantity != 1:
            raise ValidationError({
                'quantity': _('Invalid quantity for serialized stock item')
            })

        # The stock item must belong to the customer of the return order.
        # Only check when the line is created, or the item is changed:
        # once received, the item's customer reference is cleared.
        item_changed = True

        if self.pk:
            previous_item_id = (
                ReturnOrderLineItem.objects
                .filter(pk=self.pk)
                .values_list('item_id', flat=True)
                .first()
            )
            item_changed = previous_item_id != self.item_id

        if item_changed and not self.received:
            self.validate_item_customer()

    def validate_item_customer(self):
        """Ensure that the linked StockItem belongs to the order's customer.

        Raises:
            ValidationError: If the stock item is not assigned to the customer
        """
        if not self.order_id or self.item.customer_id != self.order.customer_id:
            raise ValidationError({
                'item': _('Stock item is not assigned to the return order customer')
            })

    def __str__(self):
        """Render a string representation of a ReturnOrderLineItem instance."""
        return '{item} - {order}'.format(
            item=self.item if self.item_id else _('Unknown item'), order=self.order
        )

    order = models.ForeignKey(
        ReturnOrder,
        on_delete=models.CASCADE,
        related_name='lines',
        verbose_name=_('Order'),
        help_text=_('Return Order'),
    )

    item = models.ForeignKey(
        stock.models.StockItem,
        on_delete=models.CASCADE,
        related_name='return_order_lines',
        verbose_name=_('Item'),
        help_text=_('Select item to return from customer'),
    )

    quantity = models.DecimalField(
        verbose_name=('Quantity'),
        help_text=('Quantity to return'),
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
        default=1,
    )

    received_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Received Date'),
        help_text=_('The date this return item was received'),
    )

    @property
    def received(self):
        """Return True if this item has been received."""
        return self.received_date is not None

    outcome = InvenTreeCustomStatusModelField(
        default=ReturnOrderLineStatus.PENDING.value,
        choices=ReturnOrderLineStatus.items(),
        status_class=ReturnOrderLineStatus,
        verbose_name=_('Outcome'),
        help_text=_('Outcome for this line item'),
    )

    price = InvenTreeModelMoneyField(
        null=True,
        blank=True,
        verbose_name=_('Price'),
        help_text=_('Cost associated with return or repair for this line item'),
    )


class ReturnOrderExtraLine(
    ReturnOrderFeatureMixin, AuditedLineItemMixin, OrderExtraLine
):
    """Model for a single ExtraLine in a ReturnOrder."""

    class Meta:
        """Metaclass options for this model."""

        verbose_name = _('Return Order Extra Line')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the ReturnOrderExtraLine model."""
        return reverse('api-return-order-extra-line-list')

    order = models.ForeignKey(
        ReturnOrder,
        on_delete=models.CASCADE,
        related_name='extra_lines',
        verbose_name=_('Order'),
        help_text=_('Return Order'),
    )


class TransferOrder(TransferOrderFeatureMixin, AuditedOrderMixin, Order):
    """A Transfer Order represents a request to transfer stock from one location to another. It provides a place to queue and review changes before execution.

    Attributes:
        take_from: The stock location to source items from (or null to )
        destination: The stock location to move items to
        consume: Rather than move the stock, "consume" it. Helpful if you want to queue up removing stock from inventory
    """

    # Global setting for specifying reference pattern
    REFERENCE_PATTERN_SETTING = 'TRANSFERORDER_REFERENCE_PATTERN'
    REQUIRE_RESPONSIBLE_SETTING = 'TRANSFERORDER_REQUIRE_RESPONSIBLE'
    STATUS_CLASS = TransferOrderStatus
    UNLOCK_SETTING = 'TRANSFERORDER_EDIT_COMPLETED_ORDERS'

    class Meta:
        """Model meta options."""

        verbose_name = _('Transfer Order')

    def report_context(self) -> TransferOrderReportContext:
        """Return report context data for this TransferOrder."""
        return {
            **super().report_context(),
            'take_from': self.take_from,
            'destination': self.destination,
            'consume': self.consume,
        }

    def get_absolute_url(self) -> str:
        """Get the 'web' URL for this order."""
        return pui_url(f'/stock/transfer-order/{self.pk}')

    @staticmethod
    def get_api_url() -> str:
        """Return the API URL associated with the TransferOrder model."""
        return reverse('api-transfer-order-list')

    @classmethod
    def get_status_class(cls):
        """Return the TransferOrderStatus class."""
        return TransferOrderStatusGroups

    @classmethod
    def api_defaults(cls, request=None):
        """Return default values for this model when issuing an API OPTIONS request."""
        defaults = {
            'reference': order.validators.generate_next_transfer_order_reference()
        }

        return defaults

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'TO'

    def subscribed_users(self) -> list[User]:
        """Return a list of users subscribed to this TransferOrder.

        By this, we mean users to are interested in any of the parts associated with this order.
        """
        subscribed_users = set()

        for line in self.lines.all():
            if line.part:
                # Add the part to the list of subscribed users
                for user in line.part.get_subscribers():
                    subscribed_users.add(user)

        return list(subscribed_users)

    def clean_line_item(self, line):
        """Clean a line item for this PurchaseOrder."""
        super().clean_line_item(line)
        line.transferred = 0

    def __str__(self):
        """Render a string representation of this TransferOrder."""
        return f'{self.reference} - {self.take_from.name if self.take_from else _("deleted")} --> {self.destination.name if self.destination else _("deleted")}'

    reference = models.CharField(
        unique=True,
        max_length=64,
        blank=False,
        help_text=_('Transfer Order Reference'),
        verbose_name=_('Reference'),
        default=order.validators.generate_next_transfer_order_reference,
        validators=[order.validators.validate_transfer_order_reference],
    )

    status = InvenTreeCustomStatusModelField(
        default=TransferOrderStatus.PENDING.value,
        choices=TransferOrderStatus.items(),
        status_class=TransferOrderStatus,
        verbose_name=_('Status'),
        help_text=_('Transfer order status'),
    )

    @property
    def status_text(self):
        """Return the text representation of the status field."""
        return TransferOrderStatus.text(self.status)

    take_from = models.ForeignKey(
        'stock.StockLocation',
        verbose_name=_('Source Location'),
        on_delete=models.SET_NULL,
        related_name='sourcing_transfers',
        blank=True,
        null=True,
        help_text=_('Source for transferred items'),
    )

    destination = models.ForeignKey(
        'stock.StockLocation',
        verbose_name=_('Destination Location'),
        on_delete=models.SET_NULL,
        related_name='incoming_transfers',
        blank=True,
        null=True,
        help_text=_('Destination for transferred items'),
    )

    consume = models.BooleanField(
        default=False,
        verbose_name=_('Consume Stock'),
        help_text=_(
            'Rather than transfer the stock to the destination, "consume" it, by removing transferred quantity from the allocated stock item'
        ),
    )

    complete_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('Completion Date'),
        help_text=_('Date order was completed'),
    )

    @property
    def company(self) -> None:
        """Required accessor helper for Order base class."""
        return None

    @property
    def is_pending(self) -> bool:
        """Return True if the TransferOrder is 'pending'."""
        return self.status == TransferOrderStatus.PENDING.value

    @property
    def is_open(self) -> bool:
        """Return True if the TransferOrder is 'open'."""
        return self.status in TransferOrderStatusGroups.OPEN

    @property
    def stock_allocations(self) -> QuerySet:
        """Return a queryset containing all allocations for this order."""
        return TransferOrderAllocation.objects.filter(
            line__in=[line.pk for line in self.lines.all()]
        )

    def is_fully_allocated(self) -> bool:
        """Return True if all line items are fully allocated."""
        return all(line.is_fully_allocated() for line in self.lines.all())

    def is_overallocated(self) -> bool:
        """Return true if any lines in the order are over-allocated."""
        return any(line.is_overallocated() for line in self.lines.all())

    def is_completed(self) -> bool:
        """Check if this order is "transferred" (all line items transferred)."""
        return all(line.is_completed() for line in self.lines.all())

    # region fsm
    def can_complete(
        self, raise_error: bool = False, allow_incomplete_lines: bool = False
    ) -> bool:
        """Test if this TransferOrder can be completed."""
        try:
            if self.status == TransferOrderStatus.COMPLETE.value:
                raise ValidationError(_('Order is already complete'))

            if self.status == TransferOrderStatus.CANCELLED.value:
                raise ValidationError(_('Order is already cancelled'))

            if not self.consume and not self.destination:
                raise ValidationError(
                    _('Order cannot be completed until a destination location is set')
                )

            if not (self.is_fully_allocated() or allow_incomplete_lines):
                raise ValidationError(
                    _('Order cannot be completed until it is fully allocated')
                )
        except ValidationError as e:
            if raise_error:
                raise e
            else:
                return False

        return True

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_issue(self) -> bool:
        """Return True if this order can be issued."""
        return can_proceed(self.issue_order)

    @inventree_transition(
        field=status,
        source=[TransferOrderStatus.PENDING, TransferOrderStatus.ON_HOLD],
        target=TransferOrderStatus.ISSUED,
        event=TransferOrderEvents.ISSUED,
    )
    def issue_order(self):
        """Transition this TransferOrder to ISSUED status.

        The order must currently be PENDING or ON_HOLD.
        """
        self.issue_date = InvenTree.helpers.current_date()

        notify_responsible(
            self,
            TransferOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.NewOrder,
            extra_users=self.subscribed_users(),
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_hold(self) -> bool:
        """Return True if this order can be placed on hold."""
        return can_proceed(self.hold_order)

    @inventree_transition(
        field=status,
        source=[TransferOrderStatus.PENDING, TransferOrderStatus.ISSUED],
        target=TransferOrderStatus.ON_HOLD,
        event=TransferOrderEvents.HOLD,
    )
    def hold_order(self):
        """Transition this TransferOrder to ON_HOLD status."""

    @inventree_transition(
        field=status,
        source=TransferOrderStatus.ISSUED,
        target=TransferOrderStatus.COMPLETE,
        event=TransferOrderEvents.COMPLETED,
    )
    def complete_order(self, user=None, **kwargs):
        """Transition this TransferOrder to COMPLETE status.

        The order must currently be ISSUED and meet all completion requirements.
        """
        if not user:
            user = kwargs.pop('user', None)

        self.can_complete(raise_error=True, **kwargs)

        for allocation in self.allocations():
            allocation.complete_allocation(user)

        self.complete_date = InvenTree.helpers.current_date()

    @inventree_transition(
        field=status,
        source=[
            TransferOrderStatus.PENDING,
            TransferOrderStatus.ON_HOLD,
            TransferOrderStatus.ISSUED,
        ],
        target=TransferOrderStatus.CANCELLED,
        event=TransferOrderEvents.CANCELLED,
    )
    def cancel_order(self):
        """Transition this TransferOrder to CANCELLED status.

        Deletes all pending stock allocations.
        """
        for line in self.lines.all():
            for allocation in line.allocations.all():
                allocation.delete()

        notify_responsible(
            self,
            TransferOrder,
            exclude=self.created_by,
            content=InvenTreeNotificationBodies.OrderCanceled,
            extra_users=self.subscribed_users(),
        )

    @property
    @deprecated(Deprecations.CAN_PROCEED, version='1.5.0')
    def can_cancel(self) -> bool:
        """A TransferOrder can only be cancelled while it is open.

        - Status is ISSUED
        - Status is PENDING (or ON_HOLD)
        """
        return can_proceed(self.cancel_order)

    # endregion fsm

    @property
    def line_count(self) -> int:
        """Return the total number of lines associated with this order."""
        return self.lines.count()

    def completed_line_items(self) -> QuerySet:
        """Return a queryset of the completed line items for this order."""
        return self.lines.filter(transferred__gte=F('quantity'))

    def pending_line_items(self) -> QuerySet:
        """Return a queryset of the pending line items for this order."""
        return self.lines.filter(transferred__lt=F('quantity'))

    @property
    def completed_line_count(self) -> int:
        """Return the number of completed lines for this order."""
        return self.completed_line_items().count()

    @property
    def pending_line_count(self) -> int:
        """Return the number of pending (incomplete) lines associated with this order."""
        return self.pending_line_items().count()

    def allocations(self) -> QuerySet:
        """Return a queryset of all allocations for this order."""
        return TransferOrderAllocation.objects.filter(line__order=self)


class TransferOrderLineItem(
    TransferOrderFeatureMixin, AuditedLineItemMixin, OrderLineItem
):
    """Model for a single LineItem in a TransferOrder.

    Attributes:
        order: Link to the TransferOrder that this line item belongs to
        part: Link to a Part object (may be null)
        transferred: The number of items which have actually transferred against this line item
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Transfer Order Line Item')

    # Filter for determining if a particular TransferOrderLineItem is overdue
    OVERDUE_FILTER = (
        Q(transferred__lt=F('quantity'))
        & ~Q(target_date=None)
        & Q(target_date__lt=InvenTree.helpers.current_date())
    )

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the TransferOrderLineItem model."""
        return reverse('api-transfer-order-line-list')

    def __str__(self):
        """Render a string representation of a TransferOrderLineItem instance."""
        return '{n} x {part} - {order}'.format(
            n=decimal2string(self.quantity),
            part=self.part.full_name if self.part else _('Unknown part'),
            order=self.order,
        )

    order = models.ForeignKey(
        TransferOrder,
        on_delete=models.CASCADE,
        related_name='lines',
        verbose_name=_('Order'),
        help_text=_('Transfer Order'),
    )

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.SET_NULL,
        related_name='transfer_order_line_items',
        null=True,
        verbose_name=_('Part'),
        help_text=_('Part'),
        # limit_choices_to={'salable': True},
    )

    transferred = RoundingDecimalField(
        verbose_name=_('transferred'),
        help_text=_('transferred quantity'),
        default=0,
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
    )

    def allocated_quantity(self):
        """Return the total stock quantity allocated to this LineItem.

        This is a summation of the quantity of each attached StockItem
        """
        if not self.pk:
            return 0

        query = self.allocations.aggregate(
            allocated=Coalesce(Sum('quantity'), Decimal(0))
        )

        return query['allocated']

    def is_fully_allocated(self) -> bool:
        """Return True if this line item is fully allocated."""
        # If the linked part is "virtual", then we cannot allocate stock against it
        if self.part and self.part.virtual:
            return True

        return self.allocated_quantity() >= self.quantity

    def is_overallocated(self) -> bool:
        """Return True if this line item is over allocated."""
        return self.allocated_quantity() > self.quantity

    def is_completed(self) -> bool:
        """Return True if this line item is completed (has been fully shipped)."""
        # A "virtual" part is always considered to be "completed"
        if self.part and self.part.virtual:
            return True

        return self.transferred >= self.quantity


class TransferOrderAllocation(TransferOrderFeatureMixin, models.Model):
    """This model is used to 'allocate' stock items to a TransferOrder. Items that are "allocated" to a TransferOrder are not yet "attached" to the order, but they will be once the order is fulfilled.

    Attributes:
        line: TransferOrderLineItem reference
        item: StockItem reference
        quantity: Quantity to take from the StockItem
    """

    class Meta:
        """Model meta options."""

        verbose_name = _('Transfer Order Allocation')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the TransferOrderAllocation model."""
        return reverse('api-transfer-order-allocation-list')

    def clean(self):
        """Validate the TransferOrderAllocation object.

        Executes:
        - Cannot allocate stock to a line item without a part reference
        - The referenced part must match the part associated with the line item
        - Allocated quantity cannot exceed the quantity of the stock item
        - Allocation quantity must be "1" if the StockItem is serialized
        - Allocation quantity cannot be zero
        """
        super().clean()

        errors = {}

        try:
            if not self.item:
                raise ValidationError({'item': _('Stock item has not been assigned')})
        except stock.models.StockItem.DoesNotExist:
            raise ValidationError({'item': _('Stock item has not been assigned')})

        try:
            if self.line.part != self.item.part:
                variants = self.line.part.get_descendants(include_self=True)
                if self.item.part not in variants:
                    errors['item'] = _(
                        'Cannot allocate stock item to a line with a different part'
                    )
        except PartModels.Part.DoesNotExist:
            errors['line'] = _('Cannot allocate stock to a line without a part')

        # Editing an active (open) allocation to zero is permitted (it will be deleted)
        deleting = (
            not self._state.adding
            and self.quantity == 0
            and bool(self.line_id and self.line.order.is_open)
        )

        if not deleting:
            if self.quantity > self.item.quantity:
                errors['quantity'] = _(
                    'Allocation quantity cannot exceed stock quantity'
                )

            # Ensure that we do not 'over allocate' a stock item
            build_allocation_count = self.item.build_allocation_count()
            sales_allocation_count = self.item.sales_order_allocation_count(
                exclude_allocations={'pk': self.pk}
            )
            transfer_allocation_count = self.item.transfer_order_allocation_count(
                exclude_allocations={'pk': self.pk}
            )

            total_allocation = (
                build_allocation_count
                + sales_allocation_count
                + transfer_allocation_count
                + self.quantity
            )

            if total_allocation > self.item.quantity:
                errors['quantity'] = _('Stock item is over-allocated')

            if self.quantity <= 0:
                errors['quantity'] = _('Allocation quantity must be greater than zero')

            if self.item.serial and self.quantity != 1:
                errors['quantity'] = _('Quantity must be 1 for serialized stock item')

        if len(errors) > 0:
            raise ValidationError(errors)

    line = models.ForeignKey(
        TransferOrderLineItem,
        on_delete=models.CASCADE,
        verbose_name=_('Line'),
        related_name='allocations',
    )

    item = models.ForeignKey(
        'stock.StockItem',
        on_delete=models.CASCADE,
        related_name='transfer_order_allocations',
        limit_choices_to={
            'part__virtual': False,
            'belongs_to': None,
            'sales_order': None,
        },
        verbose_name=_('Item'),
        help_text=_('Select stock item to allocate'),
    )

    quantity = RoundingDecimalField(
        max_digits=15,
        decimal_places=5,
        validators=[MinValueValidator(0)],
        default=1,
        verbose_name=_('Quantity'),
        help_text=_('Enter stock allocation quantity'),
    )

    def get_location(self):
        """Return the <pk> value of the location associated with this allocation."""
        return self.item.location.id if self.item.location else None

    def get_po(self):
        """Return the PurchaseOrder associated with this allocation."""
        return self.item.purchase_order

    def complete_allocation(self, user):
        """Complete this allocation (called when the parent TransferOrder is marked as "completed").

        Executes:
        - Determine if the referenced StockItem needs to be "split" (if allocated quantity != stock quantity)
        - Move the StockItem to the new location
        - Updates the transferred qty
        - If order is marked as "consume", reduce quantity rather than move

        Raises:
            ValidationError: If the stock operation fails - the 'transferred' quantity
            is only updated once the stock has actually been moved / consumed.
        """
        order: TransferOrder = self.line.order
        self.item: stock.models.StockItem  # for type hints
        self.line: TransferOrderLineItem  # for type hints

        # Lock the stock item's row and refresh its quantity, so the branch
        # selected below (consume / split / move) is chosen using the current
        # committed quantity rather than a stale in-memory copy
        if not self.item.lock_quantity():
            raise ValidationError(_('Stock item no longer exists'))

        # The allocation is the only thing linking this stock item to the transfer
        # As a result, we must keep the allocation present even after completion
        # This means allocations to transfer orders don't affect "available" stock
        # (otherwise it would permanently reduce available stock)

        # The stock item may have been reduced since the allocation was made,
        # so limit the transfer to the quantity which is actually available
        transfer_quantity = min(self.quantity, self.item.quantity)

        if transfer_quantity <= 0:
            # Nothing available to transfer (e.g. the item has since been depleted)
            return

        if order.consume:
            # rather than transferring the stock, we simply reduce its quantity to release it from tracked inventory
            # NOTE: if delete_on_deplete is enabled, this will result in the "transferred stock" panel being empty
            #       after completion. A more sophisticated immutable tracking that doesn't rely on allocations
            #       would be helpful here
            if not self.item.take_stock(
                quantity=transfer_quantity,
                user=user,
                code=StockHistoryCode.STOCK_REMOVE,
                transferorder=order,
            ):
                raise ValidationError(
                    _('Failed to consume stock item against transfer order')
                )
        elif transfer_quantity < self.item.quantity:
            new_item = self.item.splitStock(
                quantity=transfer_quantity,
                location=order.destination,
                user=user,
                transferorder=order,
            )

            if new_item is None:
                raise ValidationError(
                    _('Failed to transfer stock item against transfer order')
                )

            # update our own reference to the StockItem which was split
            # Suppress allocation audit events: the split/transfer is already recorded above
            self.item = new_item
            with disable_auditlog():
                self.save()
        else:
            # move item directly, we don't have to split
            if not self.item.move(
                location=order.destination, user=user, transferorder=order, notes=''
            ):
                raise ValidationError(
                    _('Failed to transfer stock item against transfer order')
                )

        # Update the transferred qty
        # Note: use the quantity which was *actually* transferred
        # Increment at the database level to prevent lost updates
        self.line.transferred = F('transferred') + transfer_quantity
        self.line.save(update_fields=['transferred'])
        self.line.refresh_from_db(fields=['transferred'])


def _touch_order_updated_at(instance):
    """Bump updated_at on the parent order without triggering a full save."""
    if InvenTree.ready.isRunningMigrations() or InvenTree.ready.isImportingData():
        # Do not touch the order during migrations or data import
        return
    if not InvenTree.ready.canAppAccessDatabase(allow_test=True):
        return
    instance.order.__class__.objects.filter(pk=instance.order_id).update(
        updated_at=InvenTree.helpers.current_time()
    )


@receiver(post_save, sender=PurchaseOrderLineItem, dispatch_uid='po_lineitem_post_save')
@receiver(
    post_delete, sender=PurchaseOrderLineItem, dispatch_uid='po_lineitem_post_delete'
)
@receiver(
    post_save, sender=PurchaseOrderExtraLine, dispatch_uid='po_extraline_post_save'
)
@receiver(
    post_delete, sender=PurchaseOrderExtraLine, dispatch_uid='po_extraline_post_delete'
)
@receiver(post_save, sender=SalesOrderLineItem, dispatch_uid='so_lineitem_post_save')
@receiver(
    post_delete, sender=SalesOrderLineItem, dispatch_uid='so_lineitem_post_delete'
)
@receiver(post_save, sender=SalesOrderExtraLine, dispatch_uid='so_extraline_post_save')
@receiver(
    post_delete, sender=SalesOrderExtraLine, dispatch_uid='so_extraline_post_delete'
)
@receiver(post_save, sender=ReturnOrderLineItem, dispatch_uid='ro_lineitem_post_save')
@receiver(
    post_delete, sender=ReturnOrderLineItem, dispatch_uid='ro_lineitem_post_delete'
)
@receiver(post_save, sender=ReturnOrderExtraLine, dispatch_uid='ro_extraline_post_save')
@receiver(
    post_delete, sender=ReturnOrderExtraLine, dispatch_uid='ro_extraline_post_delete'
)
@receiver(
    post_save,
    sender=TransferOrderLineItem,
    dispatch_uid='transfer_order_lineitem_post_save',
)
@receiver(
    post_delete,
    sender=TransferOrderLineItem,
    dispatch_uid='transfer_order_lineitem_post_delete',
)
def update_order_on_lineitem_change(sender, instance, **kwargs):
    """Update parent order updated_at when any line item is saved or deleted."""
    _touch_order_updated_at(instance)
