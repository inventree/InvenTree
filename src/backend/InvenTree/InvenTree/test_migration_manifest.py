"""Tests for the migration manifest checks (INVE-E22)."""

import json
import tempfile
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

import InvenTree.ready
import InvenTree.tasks
from InvenTree import apps, migration_manifest


class MigrationManifestTests(SimpleTestCase):
    """Tests for the migration_manifest module, using a temporary directory."""

    def setUp(self):
        """Create a temporary backend directory with two apps."""
        super().setUp()

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        self.base = Path(tmp.name)
        self.manifest_file = self.base / 'manifest.json'

        for app, names in {
            'alpha': ['0001_initial', '0002_change'],
            'beta': ['0001_initial'],
        }.items():
            mig_dir = self.base / app / 'migrations'
            mig_dir.mkdir(parents=True)
            (mig_dir / '__init__.py').touch()
            for name in names:
                (mig_dir / f'{name}.py').touch()

        # Not migrations: no 'migrations' package, nested plugin migrations, compiled files
        (self.base / 'gamma').mkdir()
        (self.base / 'gamma' / '0001_initial.py').touch()
        nested = self.base / 'plugin' / 'builtin' / 'migrations'
        nested.mkdir(parents=True)
        (nested / '__init__.py').touch()
        (nested / '0001_initial.py').touch()
        cache = self.base / 'alpha' / 'migrations' / '__pycache__'
        cache.mkdir()
        (cache / '0003_stale.cpython-312.pyc').touch()

    def check(self):
        """Run the check against the temporary directory."""
        return migration_manifest.check_migration_files(
            manifest_file=self.manifest_file, base_dir=self.base
        )

    def test_find_migration_files(self):
        """Only top-level app migration files are found."""
        self.assertEqual(
            migration_manifest.find_migration_files(self.base),
            {'alpha': ['0001_initial', '0002_change'], 'beta': ['0001_initial']},
        )

    def test_write_manifest(self):
        """The manifest is written, and only rewritten when files change."""
        self.assertTrue(
            migration_manifest.write_manifest(self.manifest_file, base_dir=self.base)
        )
        self.assertFalse(
            migration_manifest.write_manifest(self.manifest_file, base_dir=self.base)
        )

        data = json.loads(self.manifest_file.read_text())
        self.assertIn('invoke migrate --detect', data['note'])
        self.assertEqual(data['apps']['beta'], ['0001_initial'])

        (self.base / 'beta' / 'migrations' / '0002_new.py').touch()
        self.assertTrue(
            migration_manifest.write_manifest(self.manifest_file, base_dir=self.base)
        )

    def test_no_manifest(self):
        """Without a manifest file, no check is performed."""
        self.assertEqual(self.check(), ([], []))

    def test_unexpected_and_missing(self):
        """Unexpected and missing files are reported."""
        migration_manifest.write_manifest(self.manifest_file, base_dir=self.base)
        self.assertEqual(self.check(), ([], []))

        # A locally created merge migration, and a new app
        (self.base / 'alpha' / 'migrations' / '0003_merge_20261104_1004.py').touch()
        (self.base / 'delta' / 'migrations').mkdir(parents=True)
        (self.base / 'delta' / 'migrations' / '__init__.py').touch()
        (self.base / 'delta' / 'migrations' / '0001_initial.py').touch()

        # A shipped migration file which was removed
        (self.base / 'beta' / 'migrations' / '0001_initial.py').unlink()

        unexpected, missing = self.check()

        self.assertEqual(
            unexpected,
            [
                'alpha/migrations/0003_merge_20261104_1004.py',
                'delta/migrations/0001_initial.py',
            ],
        )
        self.assertEqual(missing, ['beta/migrations/0001_initial.py'])

        msg = migration_manifest.format_mismatch(unexpected, missing)
        self.assertTrue(msg.startswith('INVE-E22'))
        self.assertIn('  - alpha/migrations/0003_merge_20261104_1004.py', msg)
        self.assertIn('  - beta/migrations/0001_initial.py', msg)
        self.assertIn('makemigrations --merge', msg)
        self.assertIn(migration_manifest.DOCS_URL, msg)

    def test_repository_manifest_loads(self):
        """The manifest which ships with InvenTree can be loaded."""
        manifest = migration_manifest.load_manifest()

        if manifest is None:
            self.fail('Migration manifest file not found')

        self.assertIn('0001_initial', manifest['part'])


class MigrationCommandContextTests(SimpleTestCase):
    """Tests for detecting commands which change the migration state."""

    def test_commands(self):
        """Only applying or merging migrations is detected."""
        for argv, expected in [
            (['manage.py', 'migrate'], True),
            (['manage.py', 'runmigrations'], True),
            (['manage.py', 'makemigrations', '--merge'], True),
            (['manage.py', 'makemigrations'], False),
            (['manage.py', 'showmigrations', 'part'], False),
            (['manage.py', 'runserver'], False),
        ]:
            with self.subTest(command=' '.join(argv[1:])):
                with patch.dict(
                    InvenTree.ready.cmd_context,
                    InvenTree.ready._introspectCommands(argv),
                ):
                    self.assertEqual(
                        InvenTree.ready.isChangingMigrationState(), expected
                    )


class MigrationFilesCheckTests(TestCase):
    """Tests for refusing to run migrations with unexpected migration files."""

    UNEXPECTED = ['part/migrations/0156_merge_20261104_1004.py']

    def test_startup_check(self):
        """The startup check stops when the migration files do not match."""
        config = apps.InvenTreeConfig('InvenTree', import_module('InvenTree'))

        with patch.object(
            migration_manifest, 'check_migration_files', return_value=([], [])
        ):
            config.check_migration_files()

        with (
            patch.object(
                migration_manifest,
                'check_migration_files',
                return_value=(self.UNEXPECTED, []),
            ),
            self.assertLogs('inventree', level='ERROR') as logs,
            self.assertRaises(SystemExit) as raised,
        ):
            config.check_migration_files()

        self.assertEqual(raised.exception.code, 1)
        self.assertIn('INVE-E22', logs.output[0])
        self.assertIn(self.UNEXPECTED[0], logs.output[0])

    def test_auto_update_check(self):
        """Pending migrations are not applied when the migration files do not match."""
        with (
            patch.object(
                migration_manifest,
                'check_migration_files',
                return_value=(self.UNEXPECTED, []),
            ),
            patch.object(
                InvenTree.tasks, 'get_migration_plan', return_value=[('dummy', False)]
            ),
            patch.object(InvenTree.tasks, 'call_command') as call_command,
            self.assertLogs('inventree', level='ERROR') as logs,
        ):
            result = InvenTree.tasks.check_for_migrations(
                force=True, reload_registry=False
            )

        self.assertFalse(result)
        call_command.assert_not_called()
        self.assertTrue(any('INVE-E22' in msg for msg in logs.output))
