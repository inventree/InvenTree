"""Tests for web backend functionality."""

import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.template.loader import render_to_string

from InvenTree.config import get_frontend_settings
from InvenTree.unit_test import InvenTreeTestCase

from .templatetags import spa_helper


class TemplateTagTest(InvenTreeTestCase):
    """Tests for the template tag code."""

    def assertSettings(self, settings_data):
        """Helper to test if needed args are in the settings."""
        self.assertIn('debug', settings_data)
        self.assertIn('server_list', settings_data)
        self.assertIn('show_server_selector', settings_data)
        self.assertIn('environment', settings_data)

    def test_spa_bundle(self):
        """Test the 'spa_bundle' template tag."""
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            manifest.write_text(
                json.dumps({
                    'index.html': {
                        'file': 'assets/index.js',
                        'dynamicImports': ['dyn.js'],
                    },
                    'dyn.js': {'file': 'assets/dyn.js'},
                })
            )

            # Valid manifest: entrypoint plus dynamic imports
            resp = spa_helper.spa_bundle(manifest)
            shipped_js = resp.split('<script type="module" src="')[1:]
            self.assertEqual(len(shipped_js), 2)
            self.assertIn('web/assets/index.js', shipped_js[0])
            self.assertIn('web/assets/dyn.js', shipped_js[1])
            # Missing manifest file (also no fallback manifest)
            with mock.patch.object(Path, 'exists', return_value=False):
                self.assertEqual(spa_helper.spa_bundle(manifest), 'NOT_FOUND')

            # Broken manifest file
            manifest.write_text('broken')
            self.assertEqual(spa_helper.spa_bundle(manifest), '')

    def test_load_warnings(self):
        """Test the messages shown if the user interface cannot be loaded."""
        # Bundle exists, but the browser may not be able to load the static files
        with (
            mock.patch.object(
                spa_helper.json,
                'load',
                return_value={'index.html': {'file': 'index.js'}},
            ),
            mock.patch.object(Path, 'exists', return_value=True),
            mock.patch.object(Path, 'open'),
        ):
            html = render_to_string('web/index.html')

        self.assertIn('INVE-E23', html)
        self.assertNotIn('INVE-E1 ', html)

        # Bundle does not exist
        with mock.patch.object(Path, 'exists', return_value=False):
            html = render_to_string('web/index.html')

        self.assertIn('INVE-E1 ', html)
        self.assertNotIn('INVE-E23', html)

    def test_spa_settings(self):
        """Test the 'spa_settings' template tag."""
        resp = spa_helper.spa_settings()
        self.assertTrue(resp.startswith('<script>window.INVENTREE_SETTINGS='))
        settings_data_string = resp.replace(
            '<script>window.INVENTREE_SETTINGS=', ''
        ).replace('</script>', '')
        settings_data = json.loads(settings_data_string)
        self.assertSettings(settings_data)

        # The frontend relies on this to skip trace reporting when disabled
        self.assertIn('tracing_enabled', settings_data)
        self.assertEqual(settings_data['tracing_enabled'], settings.TRACING_ENABLED)

    def test_get_frontend_settings(self):
        """Test frontend settings retrieval."""
        # Normal run for priming
        rsp = get_frontend_settings()
        self.assertSettings(rsp)

        # No base_url
        envs = {'INVENTREE_FRONTEND_URL_BASE': ''}
        with mock.patch.dict(os.environ, envs):
            rsp = get_frontend_settings()
            self.assertSettings(rsp)

        # No debug, no serverlist -> selector
        rsp = get_frontend_settings(False)
        self.assertSettings(rsp)
        self.assertTrue(rsp['show_server_selector'])

        # No debug, serverlist -> no selector
        envs = {
            'INVENTREE_FRONTEND_SETTINGS': json.dumps({'server_list': ['aa', 'bb']})
        }
        with mock.patch.dict(os.environ, envs):
            rsp = get_frontend_settings(False)
            self.assertNotIn('show_server_selector', rsp)
            self.assertEqual(rsp['server_list'], ['aa', 'bb'])
