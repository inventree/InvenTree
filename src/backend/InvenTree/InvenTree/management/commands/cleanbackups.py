"""Custom management command to remove old database backup files."""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    """Remove old database backup files, keeping the most recent ones.

    Use this instead of 'dbbackup --clean', which never removes InvenTree database backups.
    """

    def add_arguments(self, parser):
        """Add command arguments."""
        parser.add_argument(
            '--compress',
            action='store_true',
            default=False,
            help='Only clean up compressed backup files',
        )
        parser.add_argument(
            '--encrypt',
            action='store_true',
            default=False,
            help='Only clean up encrypted backup files',
        )

    def handle(self, *args, **kwargs):
        """Remove old database backup files."""
        from InvenTree.backup import cleanup_database_backups

        # Match the filters used by 'dbbackup --clean' (and 'mediabackup --clean')
        cleanup_database_backups(
            compressed=kwargs.get('compress', False),
            encrypted=kwargs.get('encrypt', False),
        )
