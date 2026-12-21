"""Sample icon pack plugin to add custom icons."""

from django.templatetags.static import static

from common.icons import IconPack
from plugin import InvenTreePlugin
from plugin.mixins import IconPackMixin


class SampleIconPlugin(IconPackMixin, InvenTreePlugin):
    """Example plugin to add custom icons."""

    NAME = 'SampleIconPackPlugin'
    SLUG = 'sampleicons'
    TITLE = 'My sample icon pack plugin'

    VERSION = '0.0.1'

    def icon_packs(self):
        """Return a list of custom icon packs."""
        # Note: To keep this sample self-contained, it reuses the Tabler Icons font files
        # which are shipped with InvenTree (the variant codes below are Tabler glyphs).
        # A real plugin ships its own font files in its 'static' directory, and
        # references them using self.plugin_static_file('fonts', 'my-icons.woff2')
        return [
            IconPack(
                name='My Custom Icons',
                prefix='my',
                fonts={
                    'woff2': static('tabler-icons/tabler-icons.woff2'),
                    'woff': static('tabler-icons/tabler-icons.woff'),
                    'truetype': static('tabler-icons/tabler-icons.ttf'),
                },
                icons={
                    'my-icon': {
                        'name': 'My Icon',
                        'category': '',
                        'tags': ['my', 'icon'],
                        'variants': {'filled': 'f0a5', 'cool': 'f073'},
                    }
                },
            )
        ]
