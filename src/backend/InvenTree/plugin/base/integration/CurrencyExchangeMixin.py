"""Plugin mixin class for supporting currency exchange data."""

from plugin import MixinNotImplementedError, PluginMixinEnum


class CurrencyExchangeMixin:
    """Mixin class which provides support for currency exchange rates.

    Nominally this plugin mixin would be used to interface with an external API,
    to periodically retrieve currency exchange rate information.

    The plugin class *must* implement the update_exchange_rates method,
    which is called periodically by the background worker thread.
    """

    class MixinMeta:
        """Meta options for this mixin class."""

        MIXIN_NAME = 'CurrentExchange'

    def __init__(self):
        """Register the mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.CURRENCY_EXCHANGE, True, __class__)

    def update_exchange_rates(self, base_currency: str, symbols: list[str]) -> dict:
        """Update currency exchange rates.

        This method *must* be implemented by the plugin class.

        Arguments:
            base_currency: The base currency code (e.g. 'USD') to use for exchange rates
            symbols: A list of currency codes to retrieve exchange rates for

        Returns:
            A dict mapping each currency code to its exchange rate - the amount of that
                currency which equals one unit of the base currency (e.g. {'EUR': 0.92, 'GBP': 0.79}).
                Return None (or an empty dict) if the update failed - the existing exchange rates are kept.

        Raises:
            Exception: Any exception may be raised if the update fails - the error is logged,
                and the existing exchange rates are kept.
        """
        raise MixinNotImplementedError(
            'Plugin must implement update_exchange_rates method'
        )
