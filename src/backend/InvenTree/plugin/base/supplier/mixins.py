"""Plugin mixin class for Supplier Integration."""

import io
from typing import Any, Generic, Optional, TypeVar

import django.contrib.auth.models
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

import company.models
import part.models as part_models
from InvenTree.helpers_model import download_image_from_url
from plugin import PluginMixinEnum
from plugin.base.supplier import helpers as supplier
from plugin.mixins import SettingsMixin

PartData = TypeVar('PartData')
NOT_IMPLEMENTED_ERROR = 'This method needs to be overridden.'


class SupplierMixin(SettingsMixin, Generic[PartData]):
    """Mixin which provides integration to specific suppliers."""

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'Supplier'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.SUPPLIER, True, __class__)

        self.SETTINGS['SUPPLIER'] = {
            'name': 'Supplier',
            'description': 'The Supplier which this plugin integrates with.',
            'model': 'company.company',
            'model_filters': {'is_supplier': True},
            'required': True,
        }

    @property
    def supplier_company(self):
        """Return the supplier company object."""
        pk = self.get_setting('SUPPLIER', cache=True)
        if not pk:
            raise supplier.PartImportError('Supplier setting is missing.')

        return company.models.Company.objects.get(pk=pk)

    # --- Methods to be overridden by plugins ---
    def get_suppliers(self) -> list[supplier.Supplier]:
        """Return a list of available suppliers.

        A plugin can connect to multiple suppliers (e.g. using different credentials).
        Each supplier is identified by its slug, which is passed to the other methods as `supplier_slug`.

        Returns:
            A list of `Supplier` objects.
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def get_search_results(
        self, supplier_slug: str, term: str
    ) -> list[supplier.SearchResult]:
        """Return a list of search results for the given search term.

        Arguments:
            supplier_slug: The slug of the supplier to search (as returned by `get_suppliers`)
            term: The search term entered by the user

        Returns:
            A list of `SearchResult` objects. The `id` of each result (which defaults to its `sku`)
            is passed to `get_import_data` if the user selects that result for import.
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def get_import_data(self, supplier_slug: str, part_id: str) -> PartData:
        """Return the import data for the given part ID.

        Arguments:
            supplier_slug: The slug of the supplier (as returned by `get_suppliers`)
            part_id: The `id` of the selected `SearchResult`

        Returns:
            Any plugin-specific data object, which is passed to the other import methods.

        Raises:
            PartNotFoundError: If the part cannot be found
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def get_pricing_data(self, data: PartData) -> dict[int, tuple[float, str]]:
        """Return a dictionary of pricing data for the given part data.

        Returns:
            A dict which maps a quantity (price break) to a tuple of `(price, currency)`,
            e.g. `{1: (1.50, 'USD'), 100: (1.20, 'USD')}`.
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def get_parameters(self, data: PartData) -> list[supplier.ImportParameter]:
        """Return a list of parameters for the given part data.

        Returns:
            A list of `ImportParameter` objects. Each parameter is matched to an existing
            parameter template by name (case-insensitive), if one exists.
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def import_part(
        self,
        data: PartData,
        *,
        category: Optional[part_models.PartCategory],
        creation_user: Optional[django.contrib.auth.models.User],
    ) -> part_models.Part:
        """Import a part using the provided data.

        This may include:
          - Creating a new part
          - Add an image to the part
          - if this part has several variants, (create) a template part and assign it to the part
          - create related parts
          - add attachments to the part
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def import_manufacturer_part(
        self, data: PartData, *, part: part_models.Part
    ) -> company.models.ManufacturerPart:
        """Import a manufacturer part using the provided data.

        This may include:
          - Creating a new manufacturer
          - Creating a new manufacturer part
          - Assigning the part to the manufacturer part
          - Setting the default supplier for the part
          - Adding parameters to the manufacturer part
          - Adding attachments to the manufacturer part
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    def import_supplier_part(
        self,
        data: PartData,
        *,
        part: part_models.Part,
        manufacturer_part: company.models.ManufacturerPart,
    ) -> company.models.SupplierPart:
        """Import a SupplierPart using the provided data.

        This may include:
          - Creating a new supplier part
          - Creating supplier price breaks
        """
        raise NotImplementedError(NOT_IMPLEMENTED_ERROR)

    # --- Helper methods for importing parts ---
    def download_image(self, img_url: str):
        """Download an image from the given URL and return it as a ContentFile."""
        img_r = download_image_from_url(img_url)
        fmt = img_r.format or 'PNG'
        buffer = io.BytesIO()
        img_r.save(buffer, format=fmt)

        return ContentFile(buffer.getvalue()), fmt

    def get_template_part(
        self, other_variants: list[part_models.Part], template_kwargs: dict[str, Any]
    ) -> part_models.Part:
        """Helper function to handle variant parts.

        This helper function identifies all roots for the provided 'other_variants' list
            - for no root => root part will be created using the 'template_kwargs'
            - for one root
                - root is a template => return it
                - root is no template, create a new template like if there is no root
                  and assign it to only root that was found and return it
            - for multiple roots => error raised
        """
        root_set = {v.get_root() for v in other_variants}

        # check how much roots for the variant parts exist to identify the parent_part
        parent_part = None  # part that should be used as parent_part
        root_part = None  # part that was discovered as root part in root_set
        if len(root_set) == 1:
            root_part = next(iter(root_set))
            if root_part.is_template:
                parent_part = root_part

        if len(root_set) == 0 or (root_part and not root_part.is_template):
            parent_part = part_models.Part.objects.create(**template_kwargs)

        if not parent_part:
            raise supplier.PartImportError(
                f'A few variant parts from the supplier are already imported, but have different InvenTree variant root parts, try to merge them to the same root variant template part (parts: {", ".join(str(p.pk) for p in other_variants)}).'
            )

        # assign parent_part to root_part if root_part has no variant of already
        if root_part and not root_part.is_template and not root_part.variant_of:
            root_part.variant_of = parent_part
            root_part.save()

        return parent_part

    def create_related_parts(
        self, part: part_models.Part, related_parts: list[part_models.Part]
    ):
        """Create relationships between the given part and related parts."""
        for p in related_parts:
            try:
                part_models.PartRelated.objects.create(part_1=part, part_2=p)
            except ValidationError:
                pass  # pass, duplicate relationship detected
