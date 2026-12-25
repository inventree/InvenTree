"""AppConfig for stock app."""

from django.apps import AppConfig


class StockConfig(AppConfig):
    """AppConfig for stock app."""

    name = 'stock'

    def ready(self):
        """Connect stock allocation audit signal receivers."""
        from stock.allocations import register_allocation_audit_signals

        register_allocation_audit_signals()
