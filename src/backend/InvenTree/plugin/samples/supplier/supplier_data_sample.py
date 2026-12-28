"""Sample plugin which provides live data for supplier parts (SupplierDataMixin)."""

import random
import time
from decimal import Decimal

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin, SupplierDataMixin, supplier_data


class SampleSupplierDataPlugin(SupplierDataMixin, SettingsMixin, InvenTreePlugin):
    """Example plugin which "looks up" supplier parts without contacting a supplier.

    A real plugin would make a request to its supplier's API in
    fetch_supplier_data(). This one derives its answers from the SKU:

    - a SKU starting with 'NOTFOUND' is not found
    - any other SKU gets random stock, lead time and price breaks
    """

    NAME = 'SampleSupplierDataPlugin'
    SLUG = 'samplesupplierdata'
    TITLE = 'Sample supplier data plugin'

    VERSION = '0.0.1'

    # The mixin adds no settings: this plugin chooses its supplier with its own
    SETTINGS = {
        'SUPPLIER': {
            'name': _('Supplier'),
            'description': _(
                'The supplier company which this plugin provides data for'
            ),
            'model': 'company.company',
            'model_filters': {'is_supplier': True},
        },
        'ALL_SUPPLIERS': {
            'name': _('All Suppliers'),
            'description': _('Whether to provide data for all suppliers'),
            'validator': bool,
            'default': False,
        },
    }

    def supports_supplier_part(self, supplier_part) -> bool:
        """Support supplier parts from the company selected in the SUPPLIER setting."""
        all_suppliers = self.get_setting('ALL_SUPPLIERS', cache=True)
        pk = self.get_setting('SUPPLIER', cache=True)

        return all_suppliers or (bool(pk) and str(supplier_part.supplier_id) == str(pk))

    def fetch_supplier_data(self, supplier_part, **kwargs):
        """Return random sample data for one supplier part.

        The values are for demonstration only: random is not used for anything secure.
        """
        sku = supplier_part.SKU

        # Simulate a random delay to mimic network latency (but not in unit tests)
        if not settings.TESTING:
            time.sleep(random.uniform(0.5, 10))

        # Simulate a part which the supplier does not know
        if sku.upper().startswith('NOTFOUND'):
            return None

        # Price breaks get cheaper as the quantity increases
        price = Decimal(random.uniform(0.05, 50))
        price_breaks = []

        for quantity in sorted(random.sample([1, 10, 25, 100, 250, 1000], k=3)):
            price_breaks.append(
                supplier_data.PriceBreak(
                    quantity=quantity,
                    price=price.quantize(Decimal('0.0001')),
                    currency='USD',
                )
            )
            price *= Decimal(random.uniform(0.7, 0.95))

        return supplier_data.SupplierPartData(
            sku=sku,
            available=Decimal(random.choice([0, random.randint(1, 10000)])),
            lead_time_days=random.choice([0, 1, 2, 3, 7, 14, 28, 42, 84]),
            price_breaks=price_breaks,
        )
