"""Validation mixin class definition."""

from typing import Optional

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import ValidationError
from django.db.models import Model

import common.models
import part.models
import stock.models
from plugin import PluginMixinEnum


class ValidationMixin:
    """Mixin class that allows custom validation for various parts of InvenTree.

    Any model which inherits from the PluginValidationMixin class is exposed here,
    via the 'validate_model_instance' method (see below).

    Additionally, custom generation and validation functionality is provided for:

    - Part names
    - Part IPN (internal part number) values
    - Part parameter values
    - Serial numbers
    - Batch codes
    - Receiving line items against a PurchaseOrder

    Notes:
    - Multiple ValidationMixin plugins can be used simultaneously
    - The stub methods provided here generally return None (null value).
    - The "first" plugin to return a non-null value for a particular method "wins"
    - In the case of "validation" functions, all loaded plugins are checked until an exception is thrown

    Implementing plugins may override any of the following methods which are of interest.

    For 'validation' methods, there are three 'acceptable' outcomes:
    - The method determines that the value is 'invalid' and raises a django.core.exceptions.ValidationError
    - The method passes and returns None (the code then moves on to the next plugin)
    - The method passes and returns True (and no subsequent plugins are checked)

    Note that the return value of 'validate_model_deletion' and 'validate_batch_code'
    is ignored - all plugins are always checked.

    Note that for serial numbers, the builtin uniqueness check is always performed,
    even if a plugin returns True.

    """

    class MixinMeta:
        """Metaclass for this mixin."""

        MIXIN_NAME = 'Validation'

    def __init__(self):
        """Register the mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.VALIDATION, True, __class__)

    def raise_error(self, message):
        """Raise a ValidationError with the given message."""
        raise ValidationError(message)

    def get_current_user(self) -> Optional[AbstractBaseUser]:
        """Return the user who is responsible for the current operation.

        This method can be called from within any of the validation methods,
        to determine which user (if any) initiated the change being validated.

        Returns:
            The authenticated user associated with the current request,
            or None if there is no authenticated user (e.g. background tasks, management commands)

        Note:
            A return value of None means "no known user" - it does not indicate a trusted system context.
            If the result is used to restrict an action, a plugin should treat None as "not permitted".
        """
        from InvenTree.context import get_current_user

        return get_current_user()

    def validate_model_deletion(self, instance: Model) -> None:
        """Run custom validation when a model instance is being deleted.

        This method is called when a model instance is being deleted.
        It allows the plugin to raise a ValidationError if the instance cannot be deleted.

        Arguments:
            instance: The model instance to validate

        Returns:
            None: The return value is ignored, and all plugins are always checked

        Raises:
            ValidationError: If the instance cannot be deleted
        """
        return None

    def validate_model_instance(
        self, instance: Model, deltas: Optional[dict] = None
    ) -> Optional[bool]:
        """Run custom validation on a database model instance.

        This method is called when a model instance is being validated.
        It allows the plugin to raise a ValidationError on any field in the model.

        Arguments:
            instance: The model instance to validate
            deltas: A dictionary of field names and updated values (if the instance is being updated)

        Returns:
            None: or True (refer to class docstring)

        Raises:
            ValidationError: If the instance is invalid
        """
        return None

    def validate_part_name(self, name: str, part: part.models.Part) -> Optional[bool]:
        """Perform validation on a proposed Part name.

        Arguments:
            name: The proposed part name
            part: The part instance we are validating against

        Returns:
            None or True (refer to class docstring)

        Raises:
            ValidationError: If the proposed name is objectionable
        """
        return None

    def validate_part_ipn(self, ipn: str, part: part.models.Part) -> Optional[bool]:
        """Perform validation on a proposed Part IPN (internal part number).

        Arguments:
            ipn: The proposed part IPN
            part: The Part instance we are validating against

        Returns:
            None or True (refer to class docstring)

        Raises:
            ValidationError: If the proposed IPN is objectionable
        """
        return None

    def validate_batch_code(
        self, batch_code: str, item: stock.models.StockItem
    ) -> Optional[bool]:
        """Validate the supplied batch code.

        Arguments:
            batch_code: The proposed batch code (string)
            item: The StockItem instance we are validating against

        Returns:
            None: The return value is ignored, and all plugins are always checked

        Raises:
            ValidationError: If the proposed batch code is objectionable
        """
        return None

    def generate_batch_code(self, **kwargs) -> Optional[str]:
        """Generate a new batch code.

        This method is called when a new batch code is required.

        kwargs:
            Any additional keyword arguments which are passed through to the plugin, based on the context of the caller

        Returns:
            A new batch code (string) or None
        """
        return None

    def validate_serial_number(
        self,
        serial: str,
        part: part.models.Part,
        stock_item: Optional[stock.models.StockItem] = None,
    ) -> Optional[bool]:
        """Validate the supplied serial number.

        Arguments:
            serial: The proposed serial number (string)
            part: The Part instance for which this serial number is being validated
            stock_item: The StockItem instance for which this serial number is being validated (if applicable)

        Returns:
            None or True (refer to class docstring)

        Raises:
            ValidationError: If the proposed serial is objectionable
        """
        return None

    def convert_serial_to_int(self, serial: str) -> Optional[int]:
        """Convert a serial number (string) into an integer representation.

        This integer value is used for efficient sorting based on serial numbers.

        A plugin which implements this method can either return:

        - An integer based on the serial string, according to some algorithm
        - A fixed value, such that serial number sorting reverts to the string representation
        - None (null value) to let any other plugins perform the conversion

        Note that there is no requirement for the returned integer value to be unique.

        Arguments:
            serial: Serial value (string)

        Returns:
            integer representation of the serial number, or None
        """
        return None

    def get_latest_serial_number(self, part, **kwargs) -> Optional[str]:
        """Return the 'latest' serial number for a given Part instance.

        A plugin which implements this method can either return:
        - A string which represents the "latest" serial number
        - None (null value) if the latest value could not be determined

        Arguments:
            part: The Part instance for which the latest serial number is being requested

        Returns:
            The latest serial number (string), or None
        """
        # Default implementation returns None
        return None

    def increment_serial_number(
        self, serial: str, part: Optional[part.models.Part] = None, **kwargs
    ) -> Optional[str]:
        """Return the next sequential serial based on the provided value.

        A plugin which implements this method can either return:

        - A string which represents the "next" serial number in the sequence
        - None (null value) if the next value could not be determined

        Arguments:
            serial: Current serial value (string)
            part: The Part instance for which this serial number is being incremented

        Returns:
            The next serial number in the sequence (string), or None
        """
        return None

    def validate_parameter(
        self, parameter: common.models.Parameter, data: str
    ) -> Optional[bool]:
        """Validate a parameter value.

        Arguments:
            parameter: The parameter we are validating
            data: The proposed parameter value

        Returns:
            None or True (refer to class docstring)

        Raises:
            ValidationError: If the proposed parameter value is objectionable
        """
        return None

    def validate_purchase_order_receive(
        self, line_item: Model, data: dict
    ) -> Optional[bool]:
        """Validate a proposed receipt of a line item against a PurchaseOrder.

        This method is called once for each line item being received,
        before any stock items are created. It allows the plugin to reject
        the receipt of a particular line item - for example, requiring that a
        batch code is supplied for certain parts.

        Arguments:
            line_item: The PurchaseOrderLineItem instance being received
            data: The proposed receipt data for this line item. Keys which may be present:
                - quantity: The quantity being received (in supplier part units)
                - location: The destination StockLocation (or None)
                - status: The stock status value for the received items
                - batch_code: The batch code for the received items (string, may be empty)
                - serials: List of serial numbers (if provided)
                - expiry_date: The expiry date for the received items (or None)
                - packaging: Packaging information (string, may be empty)
                - barcode: Barcode data to assign (string, may be empty)
                - note: Note recorded against the tracking entry (string, may be empty)
                - project_code: The ProjectCode for the received items (or None)

        Returns:
            None or True (refer to class docstring)

        Raises:
            ValidationError: If the line item cannot be received with the provided data.
                Raise with a dict (e.g. {'batch_code': 'message'}) to associate
                the error with a particular field.
        """
        return None
