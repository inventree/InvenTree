"""Sample plugin which demonstrates custom validation functionality."""

from datetime import datetime

from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin, ValidationMixin


class SampleValidatorPlugin(SettingsMixin, ValidationMixin, InvenTreePlugin):
    """A sample plugin class for demonstrating custom validation functions.

    Simple of examples of custom validator code.

    Note: Every validation rule (and the custom batch code / serial number
    generation) is disabled by default, and must be enabled via the plugin
    settings. This means that the plugin can be safely activated (e.g. on a
    shared test server) without affecting unrelated operations.
    """

    NAME = 'SampleValidator'
    SLUG = 'validator'
    TITLE = 'Sample Validator Plugin'
    DESCRIPTION = 'A sample plugin for demonstrating custom validation functionality'
    VERSION = '0.6.0'

    SETTINGS = {
        'ILLEGAL_PART_CHARS': {
            'name': 'Illegal Part Characters',
            'description': 'Characters which are not allowed to appear in Part names (e.g. !@#$%^&*()~`)',
            'default': '',
        },
        'PART_NAME_SHORTER_THAN_DESCRIPTION': {
            'name': 'Name Shorter Than Description',
            'description': 'Part description cannot be shorter than the part name',
            'default': False,
            'validator': bool,
        },
        'PREVENT_DESCRIPTION_SHORTENING': {
            'name': 'Prevent Description Shortening',
            'description': 'Part description cannot be shortened once it has been set',
            'default': False,
            'validator': bool,
        },
        'PARAMETER_MAX_DIMENSION': {
            'name': 'Maximum Dimension',
            'description': "Values for 'length' and 'width' parameters must be less than 100",
            'default': False,
            'validator': bool,
        },
        'IPN_MUST_CONTAIN_Q': {
            'name': 'IPN Q Requirement',
            'description': 'Part IPN field must contain the character Q',
            'default': False,
            'validator': bool,
        },
        'SERIAL_MUST_BE_PALINDROME': {
            'name': 'Palindromic Serials',
            'description': 'Serial numbers must be palindromic',
            'default': False,
            'validator': bool,
        },
        'SERIAL_MUST_MATCH_PART': {
            'name': 'Serial must match part',
            'description': 'First letter of serial number must match first letter of part name',
            'default': False,
            'validator': bool,
        },
        'SERIAL_SKIP_MULTIPLE_OF_5': {
            'name': 'Skip Multiples of 5',
            'description': 'Integer serial numbers cannot be a multiple of 5 (and are skipped when incrementing)',
            'default': False,
            'validator': bool,
        },
        'BATCH_CODE_PREFIX': {
            'name': 'Batch prefix',
            'description': 'Required prefix for batch code (leave blank to allow any batch code)',
            'default': '',
        },
        'SAMPLE_BATCH_CODE': {
            'name': 'Sample Batch Code',
            'description': 'Generate batch codes using the sample batch code format',
            'default': False,
            'validator': bool,
        },
        'BOM_ITEM_INTEGER': {
            'name': 'Integer Bom Quantity',
            'description': 'Bom item quantity must be an integer',
            'default': False,
            'validator': bool,
        },
        'IPN_CHANGE_STAFF_ONLY': {
            'name': 'Staff IPN Changes',
            'description': 'Only staff users can change the IPN of an existing part',
            'default': False,
            'validator': bool,
        },
        'RECEIVE_REQUIRE_BATCH_CODE': {
            'name': 'Require Batch Code on Receive',
            'description': 'Trackable parts cannot be received against a purchase order without a batch code',
            'default': False,
            'validator': bool,
        },
    }

    def validate_model_instance(self, instance, deltas=None):
        """Run validation against any saved model.

        - Check if the instance is a BomItem object
        - Test if the quantity is an integer
        - Prevent part descriptions from being shortened
        - Optionally restrict IPN changes to staff users (via get_current_user)
        """
        import part.models

        # Print debug message to console (intentional)
        print('Validating model instance:', instance.__class__, f'<{instance.pk}>')

        if isinstance(instance, part.models.BomItem):
            if self.get_setting('BOM_ITEM_INTEGER'):
                if float(instance.quantity) != int(instance.quantity):  # noqa: RUF069
                    self.raise_error({
                        'quantity': 'Bom item quantity must be an integer'
                    })

        if isinstance(instance, part.models.Part):
            # If the part description is being updated, prevent it from being reduced in length

            if (
                deltas
                and 'description' in deltas
                and self.get_setting('PREVENT_DESCRIPTION_SHORTENING')
            ):
                old_desc = deltas['description']['old']
                new_desc = deltas['description']['new']

                if len(new_desc) < len(old_desc):
                    self.raise_error({
                        'description': 'Part description cannot be shortened'
                    })

            # Only staff users may change the IPN of an existing part
            if deltas and 'IPN' in deltas and self.get_setting('IPN_CHANGE_STAFF_ONLY'):
                user = self.get_current_user()

                # Note: No user (e.g. a background task) is treated as "not permitted"
                if user is None or not user.is_staff:
                    self.raise_error({'IPN': 'Only staff users can change the IPN'})

    def validate_part_name(self, name: str, part):
        """Custom validation for Part name field.

        Rules:
        - Name must be shorter than the description field (if enabled)
        - Name cannot contain illegal characters (if specified)

        These examples are silly, but serve to demonstrate how the feature could be used.
        """
        if self.get_setting('PART_NAME_SHORTER_THAN_DESCRIPTION') and len(
            part.description or ''
        ) < len(name):
            self.raise_error('Part description cannot be shorter than the name')

        illegal_chars = self.get_setting('ILLEGAL_PART_CHARS') or ''

        for c in illegal_chars:
            if c in name:
                self.raise_error(f"Illegal character in part name: '{c}'")

    def validate_part_ipn(self, ipn: str, part):
        """Validate part IPN.

        These examples are silly, but serve to demonstrate how the feature could be used
        """
        if self.get_setting('IPN_MUST_CONTAIN_Q') and 'Q' not in ipn:
            self.raise_error("IPN must contain 'Q'")

    def validate_parameter(self, parameter, data):
        """Validate parameter data.

        These examples are silly, but serve to demonstrate how the feature could be used
        """
        if not self.get_setting('PARAMETER_MAX_DIMENSION'):
            return

        if parameter.template.name.lower() in ['length', 'width']:
            try:
                d = float(data)
            except (TypeError, ValueError):
                self.raise_error('Value must be a number')

            if d >= 100:
                self.raise_error('Value must be less than 100')

    def validate_serial_number(self, serial: str, part, stock_item=None):
        """Validate serial number for a given StockItem.

        These examples are silly, but serve to demonstrate how the feature could be used
        """
        if self.get_setting('SERIAL_MUST_BE_PALINDROME'):
            if serial != serial[::-1]:
                self.raise_error('Serial must be a palindrome')

        if self.get_setting('SERIAL_MUST_MATCH_PART'):
            # Serial must start with the same letter as the linked part, for some reason
            if serial[0] != part.name[0]:
                self.raise_error('Serial number must start with same letter as part')

        # Prevent serial numbers which are a multiple of 5
        if self.get_setting('SERIAL_SKIP_MULTIPLE_OF_5'):
            try:
                sn = int(serial)
            except ValueError:
                sn = None

            if sn is not None and sn % 5 == 0:
                self.raise_error('Serial number cannot be a multiple of 5')

    def increment_serial_number(self, serial: str, part=None, **kwargs):
        """Increment a serial number.

        These examples are silly, but serve to demonstrate how the feature could be used
        """
        if not self.get_setting('SERIAL_SKIP_MULTIPLE_OF_5'):
            # Defer to the next plugin or builtin functionality
            return None

        try:
            sn = int(serial)
            sn += 1

            # Skip any serial number which is a multiple of 5
            if sn % 5 == 0:
                sn += 1

            return str(sn)
        except ValueError:
            pass

        # Return "None" to defer to the next plugin or builtin functionality
        return None

    def validate_batch_code(self, batch_code: str, item):
        """Ensure that a particular batch code meets specification.

        These examples are silly, but serve to demonstrate how the feature could be used
        """
        prefix = self.get_setting('BATCH_CODE_PREFIX')

        if len(batch_code) > 0 and prefix and not batch_code.startswith(prefix):
            self.raise_error(f"Batch code must start with '{prefix}'")

    def validate_purchase_order_receive(self, line_item, data: dict):
        """Validate the receipt of a purchase order line item.

        If enabled, trackable parts cannot be received without a batch code.
        """
        if not self.get_setting('RECEIVE_REQUIRE_BATCH_CODE'):
            return

        part = line_item.part.part

        if part.trackable and not data.get('batch_code'):
            self.raise_error({
                'batch_code': f"A batch code is required to receive '{part.name}'"
            })

    def generate_batch_code(self, **kwargs):
        """Generate a new batch code."""
        if not self.get_setting('SAMPLE_BATCH_CODE'):
            # Defer to the next plugin or builtin functionality
            return None

        now = datetime.now()
        batch = f'SAMPLE-BATCH-{now.year}:{now.month}:{now.day}'

        # If a Part instance is provided, prepend the part name to the batch code
        if part := kwargs.get('part'):
            batch = f'{part.name}-{batch}'

        # If a Build instance is provided, prepend the build number to the batch code
        if build := kwargs.get('build_order'):
            batch = f'{build.reference}-{batch}'

        return batch
