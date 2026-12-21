"""Plugin mixin for registering machine drivers."""

import structlog

from plugin import PluginMixinEnum
from plugin.machine import BaseDriver, BaseMachineType

logger = structlog.get_logger('inventree')


class MachineDriverMixin:
    """Mixin class for registering machine driver types.

    This mixin class can be used to register custom machine types or drivers.

    get_machine_types:
        - Register a custom class of machine
        - Returns a list of BaseMachineType subclasses

    get_machine_drivers:
        - Register custom machine drivers for existing machine types
        - Returns a list of BaseDriver subclasses
    """

    class MixinMeta:
        """Meta class for MachineDriverMixin."""

        MIXIN_NAME = 'MachineDriver'

    def __init__(self):
        """Initialize the mixin and register it."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.MACHINE, True, __class__)

    def get_machine_types(self) -> list[type[BaseMachineType]]:
        """Register custom machine types.

        Called when the machine registry is (re)loaded, for each active plugin.

        Returns:
            A list of machine type classes. Each class must be a
            subclass of BaseMachineType, and must define all of the required attributes.
            Machine types with a slug which is already registered are ignored.
        """
        return []

    def get_machine_drivers(self) -> list[type[BaseDriver]]:
        """Register custom machine drivers.

        Called when the machine registry is (re)loaded, for each active plugin.

        Returns:
            A list of driver classes.
            Each class must be a subclass of the base driver of a machine type (e.g. LabelPrinterBaseDriver),
            and must define all of the required attributes and methods.
            Drivers with a slug which is already registered are ignored.
        """
        return []
