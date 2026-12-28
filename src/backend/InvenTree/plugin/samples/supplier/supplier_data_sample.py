"""Sample plugin which provides live data for supplier parts (SupplierDataMixin)."""

import random
from decimal import Decimal

from django.utils.translation import gettext_lazy as _

from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin, SupplierDataMixin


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
        }
    }

    def supports_supplier_part(self, supplier_part) -> bool:
        """Support supplier parts from the company selected in the SUPPLIER setting."""
        pk = self.get_setting('SUPPLIER', cache=True)

        return bool(pk) and str(supplier_part.supplier_id) == str(pk)

    def fetch_supplier_data(self, supplier_part):
        """Return random sample data for one supplier part.

        The values are for demonstration only: random is not used for anything secure.
        """
        sku = supplier_part.SKU

        if sku.upper().startswith('NOTFOUND'):
            return None

        # Price breaks get cheaper as the quantity increases
        price = Decimal(random.uniform(0.05, 50))
        price_breaks = []

        for quantity in sorted(random.sample([1, 10, 25, 100, 250, 1000], k=3)):
            price_breaks.append({
                'quantity': quantity,
                'price': price.quantize(Decimal('0.0001')),
                'currency': 'USD',
            })
            price *= Decimal(random.uniform(0.7, 0.95))

        return {
            'sku': sku,
            'available': Decimal(random.choice([0, random.randint(1, 10000)])),
            'lead_time_days': random.choice([0, 1, 2, 3, 7, 14, 28, 42, 84]),
            'price_breaks': price_breaks,
        }
