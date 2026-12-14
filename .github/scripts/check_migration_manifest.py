"""Check that the migration manifest has been updated correctly.

The migration manifest (src/backend/InvenTree/InvenTree/migration_manifest.json)
lists the database migration files which ship with InvenTree. It is used to
detect unexpected migration files on user installations (INVE-E22).

This check fails if:
- The manifest does not match the migration files in the repository
- The manifest was changed by 'invoke migrate --detect', but the change was not committed

To fix, run 'invoke migrate --detect' and commit the updated manifest file.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_DIR.joinpath(
    'src', 'backend', 'InvenTree', 'InvenTree', 'migration_manifest.py'
)

FIX = "Run 'invoke migrate --detect' and commit the updated manifest file."


def load_module():
    """Load the migration_manifest module directly from its file (no Django required)."""
    spec = importlib.util.spec_from_file_location('migration_manifest', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    """Run the manifest checks, and return the process exit code."""
    migration_manifest = load_module()
    manifest_file = migration_manifest.MANIFEST_FILE
    rel_path = manifest_file.relative_to(REPO_DIR)

    print(f'Checking migration manifest: {rel_path}')

    if not manifest_file.exists():
        print(f'Migration manifest file is missing. {FIX}')
        return 1

    # The manifest must match the migration files on disk
    unexpected, missing = migration_manifest.check_migration_files()

    if unexpected or missing:
        print('Migration manifest does not match the migration files:')

        for path in unexpected:
            print(f' - not in manifest: {path}')

        for path in missing:
            print(f' - listed in manifest, but file not found: {path}')

        print(FIX)
        return 1

    # The manifest must be committed - if 'invoke migrate --detect' changed it,
    # the committed version is out of date
    status = subprocess.run(
        ['git', 'status', '--porcelain', '--', str(rel_path)],
        cwd=REPO_DIR,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    if status:
        print(f'Migration manifest has uncommitted changes: {status}', flush=True)
        subprocess.run(
            ['git', '--no-pager', 'diff', '--', str(rel_path)],
            cwd=REPO_DIR,
            check=False,
        )
        print(FIX)
        return 1

    print('Migration manifest is up to date')
    return 0


if __name__ == '__main__':
    sys.exit(main())
