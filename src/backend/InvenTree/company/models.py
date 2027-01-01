"""Company database model definitions."""

import os
from decimal import Decimal
from typing import Optional, TypedDict

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q, Sum, UniqueConstraint
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy as __

from moneyed import CURRENCIES

import common.currency
import common.models
import InvenTree.conversion
import InvenTree.helpers
import InvenTree.ready
import InvenTree.validators
import report.mixins
from audit.helpers import audited_update
from common.currency import currency_code_default
from common.settings import get_global_setting
from generic.models.base import InvenTreeMetadataModel, InvenTreeModel
from generic.models.modelmixins import (
    ConsumedStockPolicy,
    InvenTreeAttachmentMixin,
    InvenTreeAuditMixin,
    InvenTreeBarcodeMixin,
    InvenTreeImageMixin,
    InvenTreeNoteMixin,
    InvenTreeParameterMixin,
    InvenTreeTagsMixin,
    StockConsumerMixin,
)
from InvenTree.fields import InvenTreeURLField, RoundingDecimalField
from order.status_codes import PurchaseOrderStatusGroups


def rename_company_image(instance, filename):
    """Function to rename a company image after upload.

    Args:
        instance: Company object
        filename: uploaded image filename

    Returns:
        New image filename
    """
    base = 'company_images'

    ext = filename.split('.')[-1] if filename.count('.') > 0 else ''

    fn = f'company_{instance.pk}_img'

    if ext:
        fn += '.' + ext

    return os.path.join(base, fn)


class CompanyReportContext(report.mixins.BaseReportContext, TypedDict):
    """Report context for the Company model.

    Attributes:
        company: The Company object associated with this context
        name: The name of the Company
        description: A description of the Company
        website: The website URL for the Company
        phone: The contact phone number for the Company
        email: The contact email address for the Company
        address: The primary address associated with the Company
    """

    company: 'Company'
    name: str
    description: str
    website: str
    phone: str
    email: str
    address: str


def default_internal_company() -> Optional[int]:
    """Return the primary key of the default internal company (if available).

    Used as a callable default for fields which reference an internal company.
    """
    company = Company.get_default_internal()
    return company.pk if company else None


class Company(
    InvenTreeAuditMixin,
    InvenTreeAttachmentMixin,
    InvenTreeParameterMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    StockConsumerMixin,
    report.mixins.InvenTreeReportMixin,
    InvenTreeImageMixin,
    InvenTreeMetadataModel,
):
    """A Company object represents an external company.

    It may be a supplier or a customer or a manufacturer (or a combination)

    - A supplier is a company from which parts can be purchased
    - A customer is a company to which parts can be sold
    - A manufacturer is a company which manufactures a raw good (they may or may not be a "supplier" also)
    - An internal company represents your own organization (or one of its entities / sites)


    Attributes:
        name: Brief name of the company
        description: Longer form description
        website: URL for the company website
        address: One-line string representation of primary address
        phone: contact phone number
        email: contact email address
        link: Secondary URL e.g. for link to internal Wiki page
        image: Company image / logo
        notes: Extra notes about the company
        active: boolean value, is this company active
        is_customer: boolean value, is this company a customer
        is_supplier: boolean value, is this company a supplier
        is_manufacturer: boolean value, is this company a manufacturer
        is_internal: boolean value, does this company represent your own organization
        currency_code: Specifies the default currency for the company
        tax_id: Tax ID for the company
    """

    IMAGE_RENAME = rename_company_image
    IMPORT_ID_FIELDS = ['name']

    # Stock assigned to a customer (outside of a SalesOrder) is consumed by the company
    CONSUMED_STOCK_ON_DELETE = ConsumedStockPolicy.KEEP
    STOCK_CONSUMED_EVENT = 'SENT_TO_CUSTOMER'
    STOCK_CONSUMED_DELTA_KEY = 'customer'

    def get_consuming_customer(self):
        """Stock assigned to a company is received by that company."""
        return self

    def get_consuming_customer_id(self):
        """Return the primary key of this company."""
        return self.pk

    class Meta:
        """Metaclass defines extra model options."""

        ordering = ['name']
        constraints = [
            UniqueConstraint(fields=['name', 'email'], name='unique_name_email_pair')
        ]
        verbose_name = _('Company')
        verbose_name_plural = _('Companies')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the Company model."""
        return reverse('api-company-list')

    @classmethod
    def get_default_internal(cls) -> Optional['Company']:
        """Return the default internal company for this InvenTree instance.

        - If the INVENTREE_DEFAULT_INTERNAL_COMPANY setting points to an internal company, return it
        - Otherwise, if exactly one internal company exists, return it
        - Otherwise, return None
        """
        internal = cls.objects.filter(is_internal=True)

        if pk := get_global_setting(
            'INVENTREE_DEFAULT_INTERNAL_COMPANY', backup_value=None
        ):
            try:
                if company := internal.filter(pk=int(pk)).first():
                    return company
            except (TypeError, ValueError):
                pass

        companies = list(internal[:2])

        return companies[0] if len(companies) == 1 else None

    def report_context(self) -> CompanyReportContext:
        """Generate a dict of context data to provide to the reporting framework."""
        return {
            'company': self,
            'name': self.name,
            'description': self.description,
            'website': self.website,
            'phone': self.phone,
            'email': self.email,
            'address': str(self.address) if self.address else '',
        }

    name = models.CharField(
        max_length=100,
        blank=False,
        help_text=_('Company name'),
        verbose_name=_('Company name'),
    )

    description = models.CharField(
        max_length=500,
        verbose_name=_('Company description'),
        help_text=_('Description of the company'),
        blank=True,
    )

    website = InvenTreeURLField(
        blank=True,
        verbose_name=_('Website'),
        help_text=_('Company website URL'),
        max_length=2000,
    )

    phone = models.CharField(
        max_length=50,
        verbose_name=_('Phone number'),
        blank=True,
        help_text=_('Contact phone number'),
    )

    email = models.EmailField(
        blank=True,
        null=True,
        verbose_name=_('Email'),
        help_text=_('Contact email address'),
    )

    contact = models.CharField(
        max_length=100,
        verbose_name=_('Contact'),
        blank=True,
        help_text=_('Point of contact'),
    )

    link = InvenTreeURLField(
        blank=True,
        verbose_name=_('Link'),
        help_text=_('Link to external company information'),
        max_length=2000,
    )

    active = models.BooleanField(
        default=True, verbose_name=_('Active'), help_text=_('Is this company active?')
    )

    is_customer = models.BooleanField(
        default=False,
        verbose_name=_('Is customer'),
        help_text=_('Do you sell items to this company?'),
    )

    is_supplier = models.BooleanField(
        default=True,
        verbose_name=_('Is supplier'),
        help_text=_('Do you purchase items from this company?'),
    )

    is_manufacturer = models.BooleanField(
        default=False,
        verbose_name=_('Is manufacturer'),
        help_text=_('Does this company manufacture parts?'),
    )

    is_internal = models.BooleanField(
        default=False,
        verbose_name=_('Is internal'),
        help_text=_('Does this company represent your own organization?'),
    )

    currency = models.CharField(
        max_length=3,
        verbose_name=_('Currency'),
        blank=True,
        default=currency_code_default,
        help_text=_('Default currency used for this company'),
        validators=[InvenTree.validators.validate_currency_code],
    )

    tax_id = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Tax ID'),
        help_text=_('Company Tax ID'),
    )

    @property
    @report.mixins.report_attribute()
    def address(self) -> Optional[str]:
        """Return the string representation for the primary address.

        This property exists for backwards compatibility
        """
        addr = self.primary_address

        return str(addr) if addr is not None else None

    @property
    @report.mixins.report_attribute()
    def primary_address(self) -> Optional['Address']:
        """Returns address object of primary address for this Company."""
        # We may have a pre-fetched primary address list
        if hasattr(self, 'primary_address_list'):
            addresses = self.primary_address_list
            return (
                addresses[0]
                if len(addresses) > 0 and isinstance(addresses, list)
                else None
            )

        # Otherwise, query the database
        return self.addresses.filter(primary=True).first()

    @property
    @report.mixins.report_attribute()
    def currency_code(self) -> str:
        """Return the currency code associated with this company.

        - If the currency code is invalid, use the default currency
        - If the currency code is not specified, use the default currency
        """
        code = self.currency

        if code not in CURRENCIES:
            code = common.currency.currency_code_default()

        return code

    def __str__(self):
        """Get string representation of a Company."""
        return f'{self.name} - {self.description}'

    def get_absolute_url(self):
        """Get the web URL for the detail view for this Company."""
        return InvenTree.helpers.pui_url(f'/purchasing/manufacturer/{self.id}')

    @property
    @report.mixins.report_attribute()
    def parts(self) -> report.mixins.QuerySet['SupplierPart']:
        """Return SupplierPart objects which are supplied or manufactured by this company."""
        return SupplierPart.objects.filter(
            Q(supplier=self.id) | Q(manufacturer_part__manufacturer=self.id)
        ).distinct()

    @property
    def stock_items(self):
        """Return a list of all stock items supplied or manufactured by this company."""
        stock = apps.get_model('stock', 'StockItem')
        return stock.objects.filter(
            Q(supplier_part__supplier=self.id)
            | Q(supplier_part__manufacturer_part__manufacturer=self.id)
        ).distinct()


class Contact(InvenTreeAuditMixin, InvenTreeMetadataModel):
    """A Contact represents a person who works at a particular company. A Company may have zero or more associated Contact objects.

    Attributes:
        company: Company link for this contact
        name: Name of the contact
        phone: contact phone number
        email: contact email
        role: position in company
    """

    IMPORT_ID_FIELDS = ['name', 'email']

    # Changes to a contact are included in the history of the company
    AUDIT_PARENT_FIELD = 'company'

    class Meta:
        """Metaclass defines extra model options."""

        verbose_name = _('Contact')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the Contact model."""
        return reverse('api-contact-list')

    company = models.ForeignKey(
        Company, related_name='contacts', on_delete=models.CASCADE
    )

    name = models.CharField(max_length=100)

    phone = models.CharField(max_length=100, blank=True)

    email = models.EmailField(blank=True)

    role = models.CharField(max_length=100, blank=True)

    def __str__(self):
        """Return a string representation of this Contact."""
        return self.name


class Address(InvenTreeAuditMixin, InvenTreeModel):
    """An address represents a physical location where the company is located. It is possible for a company to have multiple locations.

    Attributes:
        company: Company link for this address
        title: Human-readable name for the address
        primary: True if this is the company's primary address
        line1: First line of address
        line2: Optional line two for address
        postal_code: Postal code, city and state
        country: Location country
        phone: Phone number for this address
        email: Email address for this address
        shipping_notes: Notes for couriers transporting shipments to this address
        internal_shipping_notes: Internal notes regarding shipping to this address
        link: External link to additional address information
    """

    # Changes to an address are included in the history of the company
    AUDIT_PARENT_FIELD = 'company'

    class Meta:
        """Metaclass defines extra model options."""

        verbose_name = _('Address')
        verbose_name_plural = _('Addresses')

    def __init__(self, *args, **kwargs):
        """Custom init function."""
        super().__init__(*args, **kwargs)

    def __str__(self):
        """Defines string representation of address to supple a one-line to API calls."""
        available_lines = [
            self.line1,
            self.line2,
            self.postal_code,
            self.postal_city,
            self.province,
            self.country,
        ]

        populated_lines = []
        for line in available_lines:
            if len(line) > 0:
                populated_lines.append(line)

        return ', '.join(populated_lines)

    def save(self, *args, **kwargs):
        """Run checks when saving an address.

        Rules:
        - If this address is marked as "primary", ensure that all other addresses for this company are marked as non-primary
        """
        others = Address.objects.filter(company=self.company).exclude(pk=self.pk)

        # If this is the *only* address for this company, make it the primary one
        if not others.exists():
            self.primary = True

        super().save(*args, **kwargs)

        # Once this address is saved, check others
        if self.primary:
            audited_update(
                Address.objects
                .filter(company=self.company)
                .exclude(pk=self.pk)
                .filter(primary=True),
                primary=False,
            )

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the Contact model."""
        return reverse('api-address-list')

    company = models.ForeignKey(
        Company,
        related_name='addresses',
        on_delete=models.CASCADE,
        verbose_name=_('Company'),
        help_text=_('Select company'),
    )

    title = models.CharField(
        max_length=100,
        verbose_name=_('Address title'),
        help_text=_('Title describing the address entry'),
        blank=False,
    )

    primary = models.BooleanField(
        default=False,
        verbose_name=_('Primary address'),
        help_text=_('Set as primary address'),
    )

    line1 = models.CharField(
        max_length=50,
        verbose_name=_('Line 1'),
        help_text=_('Address line 1'),
        blank=True,
    )

    line2 = models.CharField(
        max_length=50,
        verbose_name=_('Line 2'),
        help_text=_('Address line 2'),
        blank=True,
    )

    postal_code = models.CharField(
        max_length=10,
        verbose_name=_('Postal code'),
        help_text=_('Postal code'),
        blank=True,
    )

    postal_city = models.CharField(
        max_length=50,
        verbose_name=_('City/Region'),
        help_text=_('Postal code city/region'),
        blank=True,
    )

    province = models.CharField(
        max_length=50,
        verbose_name=_('State/Province'),
        help_text=_('State or province'),
        blank=True,
    )

    country = models.CharField(
        max_length=50,
        verbose_name=_('Country'),
        help_text=_('Address country'),
        blank=True,
    )

    phone = models.CharField(
        max_length=50,
        verbose_name=_('Phone number'),
        help_text=_('Phone number for this address'),
        blank=True,
    )

    email = models.EmailField(
        verbose_name=_('Email'),
        help_text=_('Email address for this address'),
        blank=True,
    )

    shipping_notes = models.CharField(
        max_length=100,
        verbose_name=_('Courier shipping notes'),
        help_text=_('Notes for shipping courier'),
        blank=True,
    )

    internal_shipping_notes = models.CharField(
        max_length=100,
        verbose_name=_('Internal shipping notes'),
        help_text=_('Shipping notes for internal use'),
        blank=True,
    )

    link = InvenTreeURLField(
        blank=True,
        verbose_name=_('Link'),
        help_text=_('Link to address information (external)'),
        max_length=2000,
    )


class ManufacturerPart(
    InvenTreeAuditMixin,
    InvenTreeAttachmentMixin,
    InvenTreeParameterMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    InvenTreeMetadataModel,
):
    """Represents a unique part as provided by a Manufacturer Each ManufacturerPart is identified by a MPN (Manufacturer Part Number) Each ManufacturerPart is also linked to a Part object. A Part may be available from multiple manufacturers.

    Attributes:
        part: Link to the master Part
        manufacturer: Company that manufactures the ManufacturerPart
        MPN: Manufacture part number
        link: Link to external website for this manufacturer part
        description: Descriptive notes field
    """

    IMPORT_ID_FIELDS = ['MPN']

    # Changes to a manufacturer part are included in the history of the manufacturer
    AUDIT_PARENT_FIELD = 'manufacturer'

    class Meta:
        """Metaclass defines extra model options."""

        verbose_name = _('Manufacturer Part')
        unique_together = ('part', 'manufacturer', 'MPN')

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the ManufacturerPart instance."""
        return reverse('api-manufacturer-part-list')

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'MP'

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.CASCADE,
        related_name='manufacturer_parts',
        verbose_name=_('Base Part'),
        limit_choices_to={'purchaseable': True},
        help_text=_('Select part'),
    )

    manufacturer = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        related_name='manufactured_parts',
        limit_choices_to={'is_manufacturer': True},
        verbose_name=_('Manufacturer'),
        help_text=_('Select manufacturer'),
    )

    MPN = models.CharField(
        null=True,
        max_length=100,
        verbose_name=_('MPN'),
        help_text=_('Manufacturer Part Number'),
    )

    link = InvenTreeURLField(
        blank=True,
        null=True,
        verbose_name=_('Link'),
        help_text=_('URL for external manufacturer part link'),
        max_length=2000,
    )

    description = models.CharField(
        max_length=250,
        blank=True,
        null=True,
        verbose_name=_('Description'),
        help_text=_('Manufacturer part description'),
    )

    @classmethod
    def create(cls, part, manufacturer, mpn, description, link=None):
        """Check if ManufacturerPart instance does not already exist then create it."""
        manufacturer_part = None

        try:
            manufacturer_part = ManufacturerPart.objects.get(
                part=part, manufacturer=manufacturer, MPN=mpn
            )
        except ManufacturerPart.DoesNotExist:
            pass

        if not manufacturer_part:
            manufacturer_part = ManufacturerPart(
                part=part,
                manufacturer=manufacturer,
                MPN=mpn,
                description=description,
                link=link,
            )
            manufacturer_part.save()

        return manufacturer_part

    def __str__(self):
        """Format a string representation of a ManufacturerPart."""
        s = ''

        if self.manufacturer:
            s += f'{self.manufacturer.name}'
            s += ' | '

        s += f'{self.MPN}'

        return s


class SupplierPart(
    InvenTreeAuditMixin,
    InvenTreeAttachmentMixin,
    InvenTreeParameterMixin,
    InvenTreeBarcodeMixin,
    InvenTreeNoteMixin,
    InvenTreeTagsMixin,
    common.models.MetaMixin,
    InvenTreeMetadataModel,
):
    """Represents a unique part as provided by a Supplier Each SupplierPart is identified by a SKU (Supplier Part Number) Each SupplierPart is also linked to a Part or ManufacturerPart object. A Part may be available from multiple suppliers.

    Attributes:
        part: Link to the master Part (Obsolete)
        source_item: The sourcing item linked to this SupplierPart instance
        supplier: Company that supplies this SupplierPart object
        active: Boolean value, is this supplier part active
        primary: Boolean value, is this the primary supplier part for the linked Part
        SKU: Stock keeping unit (supplier part number)
        link: Link to external website for this supplier part
        description: Descriptive notes field
        note: Longer form note field
        base_cost: Base charge added to order independent of quantity e.g. "Reeling Fee"
        multiple: Multiple that the part is provided in
        packaging: packaging that the part is supplied in, e.g. "Reel"
        pack_quantity: Quantity of item supplied in a single pack (e.g. 30ml in a single tube)
        pack_quantity_native: Pack quantity, converted to "native" units of the referenced part
        lead_time_days: Supplier lead time, in days
        updated: Date that the SupplierPart was last updated
    """

    IMPORT_ID_FIELDS = ['SKU']

    # Changes to a supplier part are included in the history of the supplier
    AUDIT_PARENT_FIELD = 'supplier'

    AUDIT_EXCLUDE_FIELDS = (
        # Supplier-provided stock levels (e.g. updated by supplier plugins) are not user edits
        'available',
        'availability_updated',
        # Derived from 'pack_quantity'
        'pack_quantity_native',
    )

    class Meta:
        """Metaclass defines extra model options."""

        unique_together = ('part', 'supplier', 'SKU')

        verbose_name = _('Supplier Part')

        # This model was moved from the 'Part' app
        db_table = 'part_supplierpart'

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the SupplierPart model."""
        return reverse('api-supplier-part-list')

    def get_absolute_url(self):
        """Return the web URL of the detail view for this SupplierPart."""
        return InvenTree.helpers.pui_url(f'/purchasing/supplier-part/{self.id}')

    def api_instance_filters(self):
        """Return custom API filters for this particular instance."""
        return {'manufacturer_part': {'part': self.part.pk}}

    @classmethod
    def barcode_model_type_code(cls):
        """Return the associated barcode model type code for this model."""
        return 'SP'

    def clean(self):
        """Custom clean action for the SupplierPart model.

        Rules:
        - Ensure that manufacturer_part.part and part are the same!
        """
        super().clean()

        self.pack_quantity = self.pack_quantity.strip()

        # An empty 'pack_quantity' value is equivalent to '1'
        if self.pack_quantity == '':
            self.pack_quantity = '1'

        # Validate that the UOM is compatible with the base part
        if self.pack_quantity and self.part:
            try:
                # Attempt conversion to specified unit
                native_value = InvenTree.conversion.convert_physical_value(
                    self.pack_quantity, self.part.units, strip_units=False
                )

                # If part units are not provided, value must be dimensionless
                if not self.part.units and not InvenTree.conversion.is_dimensionless(
                    native_value
                ):
                    raise ValidationError({
                        'pack_quantity': _(
                            'Pack units must be compatible with the base part units'
                        )
                    })

                # Native value must be greater than zero
                if float(native_value.magnitude) <= 0:
                    raise ValidationError({
                        'pack_quantity': _('Pack units must be greater than zero')
                    })

                # Update native pack units value
                self.pack_quantity_native = Decimal(native_value.magnitude)

            except ValidationError as e:
                raise ValidationError({'pack_quantity': e.messages})

        # Ensure that the linked manufacturer_part points to the same part!
        if self.manufacturer_part and self.part:
            if self.manufacturer_part.part != self.part:
                raise ValidationError({
                    'manufacturer_part': _(
                        'Linked manufacturer part must reference the same base part'
                    )
                })

    # Fields which affect the pricing of the linked Part
    # - 'pack_quantity_native' is derived from 'pack_quantity'
    # - price breaks trigger their own pricing updates
    PRICING_FIELDS = ('part', 'pack_quantity')

    def pricing_fields_changed(self, update_fields=None) -> bool:
        """Return True if saving this SupplierPart could change the linked Part's pricing.

        Arguments:
            update_fields: The 'update_fields' passed to save(), if any

        Returns:
            True for a new SupplierPart, or if any of PRICING_FIELDS differ from the stored values
        """
        if not self.pk:
            return True

        # Compare by attribute name (e.g. 'part_id'), so that foreign keys are
        # compared as stored ids rather than as model instances
        attnames = [self._meta.get_field(f).attname for f in self.PRICING_FIELDS]

        # update_fields may name a foreign key either way ('part' or 'part_id')
        if update_fields is not None and not {
            self._meta.get_field(f).name for f in update_fields
        } & set(self.PRICING_FIELDS):
            return False

        stored = SupplierPart.objects.filter(pk=self.pk).values_list(*attnames).first()

        if stored is None:
            return True

        return stored != tuple(getattr(self, a) for a in attnames)

    def save(self, *args, **kwargs):
        """Overriding save method to connect an existing ManufacturerPart."""
        manufacturer_part = None

        if all(key in kwargs for key in ('manufacturer', 'MPN')):
            manufacturer_name = kwargs.pop('manufacturer')
            MPN = kwargs.pop('MPN')

            # Retrieve manufacturer part
            try:
                manufacturer_part = ManufacturerPart.objects.get(
                    manufacturer__name=manufacturer_name, MPN=MPN
                )
            except (ValueError, Company.DoesNotExist):
                # ManufacturerPart does not exist
                pass

        if manufacturer_part:
            if not self.manufacturer_part:
                # Connect ManufacturerPart to SupplierPart
                self.manufacturer_part = manufacturer_part
            else:
                raise ValidationError(
                    f'SupplierPart {self.__str__} is already linked to {self.manufacturer_part}'
                )

        self.clean()
        self.validate_unique()

        # Record whether this save changes anything which affects Part pricing,
        # so that the post_save handler can skip needless pricing updates
        self._pricing_changed = self.pricing_fields_changed(
            update_fields=kwargs.get('update_fields')
        )

        # Ensure that only one SupplierPart is marked as "primary" for a given Part
        others = SupplierPart.objects.filter(part=self.part).exclude(pk=self.pk)

        # If this is the *only* SupplierPart for this Part, make it the primary one
        if not others.exists():
            self.primary = True

        super().save(*args, **kwargs)

        # Once this SupplierPart is saved, check others
        if self.primary:
            audited_update(
                SupplierPart.objects
                .filter(part=self.part)
                .exclude(pk=self.pk)
                .filter(primary=True),
                primary=False,
            )

    part = models.ForeignKey(
        'part.Part',
        on_delete=models.CASCADE,
        related_name='supplier_parts',
        verbose_name=_('Base Part'),
        limit_choices_to={'purchaseable': True},
        help_text=_('Select part'),
    )

    supplier = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='supplied_parts',
        limit_choices_to={'is_supplier': True},
        verbose_name=_('Supplier'),
        help_text=_('Select supplier'),
    )

    SKU = models.CharField(
        max_length=100,
        verbose_name=__('SKU = Stock Keeping Unit (supplier part number)', 'SKU'),
        help_text=_('Supplier stock keeping unit'),
    )

    active = models.BooleanField(
        default=True,
        verbose_name=_('Active'),
        help_text=_('Is this supplier part active?'),
    )

    primary = models.BooleanField(
        default=False,
        verbose_name=_('Primary'),
        help_text=_('Is this the primary supplier part for the linked Part?'),
    )

    manufacturer_part = models.ForeignKey(
        ManufacturerPart,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name='supplier_parts',
        verbose_name=_('Manufacturer Part'),
        help_text=_('Select manufacturer part'),
    )

    link = InvenTreeURLField(
        blank=True,
        null=True,
        verbose_name=_('Link'),
        help_text=_('URL for external supplier part link'),
        max_length=2000,
    )

    description = models.CharField(
        max_length=250,
        blank=True,
        null=True,
        verbose_name=_('Description'),
        help_text=_('Supplier part description'),
    )

    note = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name=_('Note'),
        help_text=_('Notes'),
    )

    base_cost = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_('base cost'),
        help_text=_('Minimum charge (e.g. stocking fee)'),
    )

    packaging = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name=_('Packaging'),
        help_text=_('Part packaging'),
    )

    pack_quantity = models.CharField(
        max_length=25,
        verbose_name=_('Pack Quantity'),
        help_text=_(
            'Total quantity supplied in a single pack. Leave empty for single items.'
        ),
        blank=True,
    )

    pack_quantity_native = RoundingDecimalField(
        max_digits=20, decimal_places=10, default=1, null=True
    )

    def base_quantity(self, quantity=1) -> Decimal:
        """Calculate the base unit quantity for a given quantity."""
        q = Decimal(quantity) * Decimal(self.pack_quantity_native)
        q = round(q, 10).normalize()

        return q

    multiple = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        verbose_name=_('multiple'),
        help_text=_('Order multiple'),
    )

    lead_time_days = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Lead Time'),
        help_text=_('Supplier lead time, in days'),
    )

    available = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_('Available'),
        help_text=_('Quantity available from supplier'),
    )

    availability_updated = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Availability Updated'),
        help_text=_('Date of last update of availability data'),
    )

    def update_available_quantity(self, quantity):
        """Update the available quantity for this SupplierPart."""
        self.available = quantity
        self.availability_updated = InvenTree.helpers.current_time()
        self.save()

    @property
    def name(self):
        """Return string representation of own name."""
        return str(self)

    @property
    def manufacturer_string(self):
        """Format a MPN string for this SupplierPart.

        Concatenates manufacture name and part number.
        """
        items = []

        if self.manufacturer_part:
            if self.manufacturer_part.manufacturer:
                items.append(self.manufacturer_part.manufacturer.name)
            if self.manufacturer_part.MPN:
                items.append(self.manufacturer_part.MPN)

        return ' | '.join(items)

    @property
    def has_price_breaks(self):
        """Return True if this SupplierPart has associated price breaks."""
        return self.price_breaks.count() > 0

    @property
    def price_breaks(self):
        """Return the associated price breaks in the correct order."""
        return self.pricebreaks.order_by('quantity').all()

    @property
    def unit_pricing(self):
        """Return the single-quantity pricing for this SupplierPart."""
        return self.get_price(1)

    def add_price_break(self, quantity, price) -> None:
        """Create a new price break for this part.

        Args:
            quantity: Numerical quantity
            price: Must be a Money object
        """
        # Check if a price break at that quantity already exists...
        if self.price_breaks.filter(quantity=quantity, part=self.pk).exists():
            return

        SupplierPriceBreak.objects.create(part=self, quantity=quantity, price=price)

    get_price = common.currency.get_price

    def open_orders(self):
        """Return a database query for PurchaseOrder line items for this SupplierPart, limited to purchase orders that are open / outstanding."""
        return self.purchase_order_line_items.prefetch_related('order').filter(
            order__status__in=PurchaseOrderStatusGroups.OPEN
        )

    def on_order(self):
        """Return the total quantity of items currently on order.

        Subtract partially received stock as appropriate
        """
        totals = self.open_orders().aggregate(Sum('quantity'), Sum('received'))

        # Quantity on order
        q = totals.get('quantity__sum', 0)

        # Quantity received
        r = totals.get('received__sum', 0)

        if q is None or r is None:
            return 0
        return max(q - r, 0)

    def purchase_orders(self):
        """Returns a list of purchase orders relating to this supplier part."""
        return [
            line.order
            for line in self.purchase_order_line_items.all().prefetch_related('order')
        ]

    @property
    def pretty_name(self):
        """Format a 'pretty' name for this SupplierPart."""
        return str(self)

    def __str__(self):
        """Format a string representation of a SupplierPart."""
        s = ''

        if self.part.IPN:
            s += f'{self.part.IPN}'
            s += ' | '

        s += f'{self.supplier.name} | {self.SKU}'

        if self.manufacturer_string:
            s = s + ' | ' + self.manufacturer_string

        return s


class SupplierPriceBreak(InvenTreeAuditMixin, common.models.PriceBreak):
    """Represents a quantity price break for a SupplierPart.

    - Suppliers can offer discounts at larger quantities
    - SupplierPart(s) may have zero-or-more associated SupplierPriceBreak(s)

    Attributes:
        part: Link to a SupplierPart object that this price break applies to
        updated: Automatic DateTime field that shows last time the price break was updated
        quantity: Quantity required for price break
        cost: Cost at specified quantity
        currency: Reference to the currency of this pricebreak (leave empty for base currency)
    """

    # Changes to a price break are included in the history of the supplier part
    AUDIT_PARENT_FIELD = 'part'

    class Meta:
        """Metaclass defines extra model options."""

        verbose_name = _('Supplier Price Break')
        unique_together = ('part', 'quantity')

        # This model was moved from the 'Part' app
        db_table = 'part_supplierpricebreak'

    def __str__(self):
        """Format a string representation of a SupplierPriceBreak instance."""
        return f'{self.part.SKU} - {self.price} @ {self.quantity}'

    @staticmethod
    def get_api_url():
        """Return the API URL associated with the SupplierPriceBreak model."""
        return reverse('api-part-supplier-price-list')

    part = models.ForeignKey(
        SupplierPart,
        on_delete=models.CASCADE,
        related_name='pricebreaks',
        verbose_name=_('Part'),
    )


@receiver(post_save, sender=SupplierPart, dispatch_uid='post_save_supplier_part')
def after_save_supplier_part(sender, instance, created, **kwargs):
    """Callback function when a SupplierPart is created or updated.

    Triggers a pricing update for the linked Part, so that changes to
    pack_quantity are reflected in Part pricing and BOM cost rollups.

    Saves which change nothing that affects pricing (e.g. only the supplier
    'available' quantity) do not trigger a pricing update.
    """
    if not created and not getattr(instance, '_pricing_changed', True):
        return

    if (
        InvenTree.ready.canAppAccessDatabase(allow_test=settings.TESTING_PRICING)
        and not InvenTree.ready.isImportingData()
        and instance.part
    ):
        instance.part.schedule_pricing_update(create=True)


@receiver(post_delete, sender=SupplierPart, dispatch_uid='post_delete_supplier_part')
def after_delete_supplier_part(sender, instance, **kwargs):
    """Callback function when a SupplierPart is deleted.

    Triggers a pricing update for the linked Part, so that removal of a
    supplier part is reflected in Part pricing and BOM cost rollups.
    """
    from part.models import Part

    if (
        not InvenTree.ready.canAppAccessDatabase(allow_test=settings.TESTING_PRICING)
        or InvenTree.ready.isImportingData()
        or InvenTree.ready.isRunningMigrations()
    ):
        return

    try:
        if part := instance.part:
            part.schedule_pricing_update(create=False)
    except (Part.DoesNotExist, SupplierPart.DoesNotExist):
        # The underlying SupplierPart instance has been deleted
        return


@receiver(
    post_save, sender=SupplierPriceBreak, dispatch_uid='post_save_supplier_price_break'
)
def after_save_supplier_price(sender, instance, created, **kwargs):
    """Callback function when a SupplierPriceBreak is created or updated."""
    from part.models import Part

    if not InvenTree.ready.canAppAccessDatabase(allow_test=settings.TESTING_PRICING):
        return

    if InvenTree.ready.isImportingData():
        return

    try:
        supplier_part = instance.part
    except SupplierPart.DoesNotExist:
        # The underlying SupplierPart instance has been deleted
        return

    try:
        base_part = supplier_part.part
    except Part.DoesNotExist:
        # The underlying Part instance has been deleted
        return

    base_part.schedule_pricing_update(create=True)


@receiver(
    post_delete,
    sender=SupplierPriceBreak,
    dispatch_uid='post_delete_supplier_price_break',
)
def after_delete_supplier_price(sender, instance, **kwargs):
    """Callback function when a SupplierPriceBreak is deleted."""
    from part.models import Part

    if not InvenTree.ready.canAppAccessDatabase(allow_test=settings.TESTING_PRICING):
        return

    if InvenTree.ready.isImportingData():
        return

    try:
        supplier_part = instance.part
    except SupplierPart.DoesNotExist:
        # The underlying SupplierPart instance has been deleted
        return

    try:
        base_part = supplier_part.part
    except Part.DoesNotExist:
        # The underlying Part instance has been deleted
        return

    base_part.schedule_pricing_update(create=False)
