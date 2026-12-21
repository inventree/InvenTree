"""Sample plugin which demonstrates user interface integrations."""

import random
import time

from django.utils.translation import gettext_lazy as _

from InvenTree.version import INVENTREE_SW_VERSION
from part.models import Part
from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin, UserInterfaceMixin


class SampleUserInterfacePlugin(SettingsMixin, UserInterfaceMixin, InvenTreePlugin):
    """A sample plugin which demonstrates user interface integrations."""

    NAME = 'SampleUI'
    SLUG = 'sampleui'
    TITLE = 'Sample User Interface Plugin'
    DESCRIPTION = 'A sample plugin which demonstrates user interface integrations'
    VERSION = '2.0'

    ADMIN_SOURCE = 'ui_settings.js'

    SETTINGS = {
        'ENABLE_PART_PANELS': {
            'name': _('Enable Part Panels'),
            'description': _('Enable custom panels for Part views'),
            'default': True,
            'validator': bool,
        },
        'ENABLE_PURCHASE_ORDER_PANELS': {
            'name': _('Enable Purchase Order Panels'),
            'description': _('Enable custom panels for Purchase Order views'),
            'default': False,
            'validator': bool,
        },
        'ENABLE_BROKEN_PANELS': {
            'name': _('Enable Broken Panels'),
            'description': _('Enable broken panels for testing'),
            'default': True,
            'validator': bool,
        },
        'ENABLE_DYNAMIC_PANEL': {
            'name': _('Enable Dynamic Panel'),
            'description': _('Enable dynamic panels for testing'),
            'default': True,
            'validator': bool,
        },
    }

    def get_ui_spotlight_actions(self, request, context, **kwargs):
        """Return a list of custom actions to be injected into the UI spotlight."""
        return [
            {
                'key': 'sample-action',
                'title': 'Sample Action',
                'description': 'This is a sample action for the spotlight search',
                'icon': 'ti:search:outline',
                'source': self.plugin_static_file(
                    'sample_action.js:performSampleAction'
                ),
            }
        ]

    def get_ui_panels(self, request, context, **kwargs):
        """Return a list of custom panels to be injected into the UI."""
        panels = []
        context = context or {}

        # First, add a custom panel which will appear on every type of page
        # This panel will contain a simple message

        target_model = context.get('target_model', None)
        target_id = context.get('target_id', None)

        # A broken panel which tries to load a non-existent JS file
        if target_id is not None and self.get_setting('ENABLE_BROKEN_PANElS'):
            panels.append({
                'key': 'broken-panel',
                'title': 'Broken Panel',
                'source': '/this/does/not/exist.js',
            })

        # A dynamic panel which will be injected into the UI (loaded from external file)
        # Note that we additionally provide some "context" data to the front-end render function
        if self.get_setting('ENABLE_DYNAMIC_PANEL'):
            panels.append({
                'key': 'dynamic-panel',
                'title': 'Dynamic Panel',
                'source': self.plugin_static_file('sample_panel.js'),
                'icon': 'ti:wave-saw-tool:outline',
                'context': {
                    'version': INVENTREE_SW_VERSION,
                    'plugin_version': self.VERSION,
                    'random': random.randint(1, 100),
                    'time': time.time(),
                },
            })

        # Next, add a custom panel which will appear on the 'part' page
        # Note that this content is rendered from a template file,
        # using the django templating system
        if self.get_setting('ENABLE_PART_PANELS') and target_model == 'part':
            try:
                part = Part.objects.get(pk=target_id)
            except (Part.DoesNotExist, ValueError):
                part = None

            # Only display this panel for "active" parts
            if part and part.active:
                panels.append({
                    'key': 'part-panel',
                    'title': _('Part Panel'),
                    'source': self.plugin_static_file(
                        'sample_panel.js:renderPartPanel'
                    ),
                    'icon': 'ti:package:outline',
                    'context': {'part_name': part.name if part else ''},
                })

                # A panel which displays part information in the standard "details" format
                panels.append({
                    'key': 'part-details-panel',
                    'title': _('Plugin Part Details'),
                    'source': self.plugin_static_file(
                        'sample_panel.js:renderPartDetailsPanel'
                    ),
                    'icon': 'ti:list-details:outline',
                })

        # Next, add a custom panel which will appear on the 'purchaseorder' page
        if target_model == 'purchaseorder' and self.get_setting(
            'ENABLE_PURCHASE_ORDER_PANELS'
        ):
            panels.append({
                'key': 'purchase_order_panel',
                'title': 'Purchase Order Panel',
                'source': self.plugin_static_file('sample_panel.js:renderPoPanel'),
            })

        # Admin panel - only visible to admin users
        if request.user.is_superuser:
            panels.append({
                'key': 'admin-panel',
                'title': 'Admin Panel',
                'source': self.plugin_static_file(
                    'sample_panel.js:renderAdminOnlyPanel'
                ),
            })

        return panels

    def get_ui_dashboard_items(self, request, context, **kwargs):
        """Return a list of custom dashboard items."""
        items = [
            {
                'key': 'broken-dashboard-item',
                'title': _('Broken Dashboard Item'),
                'description': _(
                    'This is a broken dashboard item - it will not render!'
                ),
                'source': '/this/does/not/exist.js',
            },
            {
                'key': 'sample-dashboard-item',
                'title': _('Sample Dashboard Item'),
                'description': _(
                    'This is a sample dashboard item. It renders a simple string of HTML content.'
                ),
                'source': self.plugin_static_file('sample_dashboard_item.js'),
            },
            {
                'key': 'dynamic-dashboard-item',
                'title': _('Context Dashboard Item'),
                'description': 'A dashboard item which passes context data from the server',
                'source': self.plugin_static_file(
                    'sample_dashboard_item.js:renderContextItem'
                ),
                'context': {'foo': 'bar', 'hello': 'world'},
                'options': {'width': 3, 'height': 2},
            },
        ]

        # Admin item - only visible to users with superuser access
        if request.user.is_superuser:
            items.append({
                'key': 'admin-dashboard-item',
                'title': _('Admin Dashboard Item'),
                'description': _('This is an admin-only dashboard item.'),
                'source': self.plugin_static_file('admin_dashboard_item.js'),
                'options': {'width': 4, 'height': 2},
                'context': {'secret-key': 'this-is-a-secret'},
            })

        return items

    def get_ui_template_editors(self, request, context, **kwargs):
        """Return a list of custom template editors."""
        # If the context is a label template, return a custom template editor
        if context.get('template_type') == 'labeltemplate':
            return [
                {
                    'key': 'sample-template-editor',
                    'title': 'Sample Template Editor',
                    'icon': 'ti:tags:outline',
                    'source': self.plugin_static_file(
                        'sample_template.js:getTemplateEditor'
                    ),
                }
            ]

        return []

    def get_ui_template_previews(self, request, context, **kwargs):
        """Return a list of custom template previews."""
        return [
            {
                'key': 'sample-template-preview',
                'title': 'Sample Template Preview',
                'icon': 'ti:category:outline',
                'source': self.plugin_static_file(
                    'sample_preview.js:getTemplatePreview'
                ),
            }
        ]

    def get_ui_navigation_items(self, request, context, **kwargs):
        """Return a list of custom navigation items."""
        return [
            {
                'key': 'sample-nav-item',
                'title': 'Sample Nav Item',
                'icon': 'ti:menu',
                'options': {'url': 'plugin/sampleui/test'},
            }
        ]

    def get_ui_table_actions(self, request, context, **kwargs):
        """Add a selection-aware action to stock item tables."""
        if context.get('model_type') != 'stockitem':
            return []

        return [
            {
                'key': 'sample-stock-table-action',
                'title': _('Sample Stock Table Action'),
                'icon': 'ti:puzzle:outline',
                'source': self.plugin_static_file('sample_table_action.js'),
                'options': {'requires_selection': True},
            }
        ]

    def get_ui_file_viewers(self, request, context, **kwargs):
        """Sample CSV/TSV file viewer."""
        return [
            {
                'key': 'sample-csv-viewer',
                'title': _('Table View'),
                'description': _('Render delimited text files as a table'),
                'icon': 'ti:table:outline',
                'source': self.plugin_static_file('sample_file_viewer.js'),
                'options': {
                    'extensions': ['csv', '.TSV'],
                    'mime_types': ['text/csv', 'text/tab-separated-values'],
                    'max_size': 5 * 1024 * 1024,
                },
            },
            # Invalid: no file types given, so the API drops this viewer; used for tests
            {
                'key': 'sample-invalid-viewer',
                'title': 'Invalid Viewer',
                'source': self.plugin_static_file('sample_file_viewer.js'),
                'options': {},
            },
        ]

    def get_ui_primary_actions(self, request, context, **kwargs):
        """Return a list of custom primary action buttons."""
        return [
            {
                'key': 'sample-primary-action',
                'title': 'Sample Primary Action',
                'icon': 'ti:plus:outline',
                'options': {'url': '/core/sample-primary-action/', 'color': 'orange'},
            }
        ]

    def get_ui_routes(self, request, context, **kwargs):
        """Return a list of custom UI routes."""
        return [
            {
                # Adds a simple route to /web/plugin/sampleui/test
                'key': 'sample-route',
                'title': 'Sample Route',
                'source': self.plugin_static_file('sample_route.js:getBasicPage'),
                'options': {'path': 'test'},
            },
            {
                # Adds a simple route, with an argument to /web/plugin/sampleui/test/:arg1 (e.g., /web/plugin/sampleui/test/1)
                'key': 'sample-route-arg',
                'title': 'Sample Route Arg',
                'source': self.plugin_static_file('sample_route.js:getArgPage'),
                'options': {'path': 'test/:arg1'},
            },
        ]

    def get_admin_context(self) -> dict:
        """Return custom context data which can be rendered in the admin panel."""
        return {'apple': 'banana', 'foo': 'bar', 'hello': 'world'}
