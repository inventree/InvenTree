"""AppConfig for InvenTree app."""

import sys
from importlib import import_module
from pathlib import Path

from django.apps import AppConfig, apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import AppRegistryNotReady
from django.db import transaction
from django.db.utils import IntegrityError

import structlog
from allauth.socialaccount.signals import social_account_updated

import InvenTree.conversion
import InvenTree.ready
import InvenTree.tasks
from generic.modelfeatures import build_model_features_cache
from InvenTree.config import get_setting
from InvenTree.ready import ignore_ready_warning

logger = structlog.get_logger('inventree')
MIGRATIONS_CHECK_DONE = False
PRE_1_0_0_CHECK_DONE = False

OIDC_CLIENT_CHECKED = False
DEFAULT_OIDC_APP_ID = 'zDFnsiRheJIOKNx6aCQ0quBxECg1QBHtVFDPloJ6'


class InvenTreeConfig(AppConfig):
    """AppConfig for inventree app."""

    name = 'InvenTree'

    def ready(self):
        """Run system wide setup init steps.

        Like:
        - Checking if migrations should be run
        - Cleaning up tasks
        - Starting regular tasks
        - Updating exchange rates
        - Collecting state transition methods
        - Adding users set in the current environment
        """
        from django.core import checks

        from InvenTree.checks import check_optional_field_prefetch

        checks.register(check_optional_field_prefetch, checks.Tags.urls)

        # skip loading if plugin registry is not loaded or we run in a background thread

        if not InvenTree.ready.isPluginRegistryLoaded():
            return

        # Skip if not in worker or main thread
        if (
            not InvenTree.ready.isInMainThread()
            and not InvenTree.ready.isInWorkerThread()
        ):
            return

        # Refuse to change the migration state if the migration files on disk
        # do not match those which ship with this release
        if InvenTree.ready.isChangingMigrationState():
            self.check_migration_files()

        # Check for a database stuck mid-way through the pre-1.0.0 migration squash.
        if (
            InvenTree.ready.canAppAccessDatabase(allow_plugins=True)
            or settings.TESTING_ENV
        ):
            self.check_pre_1_0_0_upgrade()

        # Skip if running migrations
        if InvenTree.ready.isRunningMigrations():
            return

        if InvenTree.ready.canAppAccessDatabase() or settings.TESTING_ENV:
            # Ensure there are no open migrations
            self.ensure_migrations_done()

            self.remove_obsolete_tasks()
            self.collect_tasks()
            self.start_background_tasks()

            if (
                not InvenTree.ready.isInTestMode()
                and not InvenTree.ready.isInWorkerThread()
            ):  # pragma: no cover
                # Let the background worker check for migrations
                # Don't offload task if we are already *in* the background worker, otherwise we might end up in a deadlock situation

                try:
                    InvenTree.tasks.offload_task(InvenTree.tasks.check_for_migrations)
                except Exception as exc:
                    logger.exception(
                        'Failed to offload check_for_migrations task: %s', exc
                    )

                # Update exchange rates
                InvenTree.tasks.offload_task(
                    InvenTree.tasks.update_exchange_rates, force_async=True
                )

        self.update_site_url()
        self.load_unit_registry()
        build_model_features_cache()

        if InvenTree.ready.canAppAccessDatabase() or settings.TESTING_ENV:
            self.add_user_on_startup()
            self.add_user_from_file()
            self.add_oidc_default_application()

        # register event receiver and connect signal for SSO group sync. The connected signal is
        # used for account updates whereas the receiver is used for the initial account creation.
        from InvenTree import sso

        social_account_updated.connect(sso.ensure_sso_groups)

    @ignore_ready_warning
    def remove_obsolete_tasks(self):
        """Delete any obsolete scheduled tasks in the database."""
        obsolete = [
            'common.tasks.delete_old_notifications',
            'data_exporter.tasks.cleanup_old_export_outputs',
            'InvenTree.tasks.delete_expired_sessions',
            'label.tasks.cleanup_old_label_outputs',
            'report.tasks.cleanup_old_report_outputs',
            'stock.tasks.delete_old_stock_items',
            'stock.tasks.delete_old_stock_tracking',
        ]

        try:
            from django_q.models import Schedule
        except AppRegistryNotReady:  # pragma: no cover
            return

        # Remove any existing obsolete tasks
        try:
            obsolete_tasks = Schedule.objects.filter(func__in=obsolete)

            if obsolete_tasks.exists():
                logger.info(
                    'Removing %s obsolete background tasks', obsolete_tasks.count()
                )
                obsolete_tasks.delete()

        except Exception:
            logger.exception('Failed to remove obsolete tasks - database not ready')

    @ignore_ready_warning
    def start_background_tasks(self):
        """Start all background tests for InvenTree."""
        logger.info('Starting background tasks...')

        from django_q.models import Schedule

        # List of existing scheduled tasks (in the database)
        existing_tasks = {}

        for existing_task in Schedule.objects.all():
            existing_tasks[existing_task.func] = existing_task

        tasks_to_create = []
        tasks_to_update = []

        # List of collected tasks found with the @scheduled_task decorator
        tasks = InvenTree.tasks.tasks.task_list

        for task in tasks:
            if not task:
                continue  # pragma: no cover

            ref_name = f'{task.func.__module__}.{task.func.__name__}'

            if ref_name in existing_tasks:
                # This task already exists - update the details if required
                existing_task = existing_tasks[ref_name]

                if (
                    existing_task.schedule_type != task.interval
                    or existing_task.minutes != task.minutes
                ):
                    existing_task.schedule_type = task.interval
                    existing_task.minutes = task.minutes
                    tasks_to_update.append(existing_task)

            else:
                # This task does *not* already exist - create it
                tasks_to_create.append(
                    Schedule(
                        name=ref_name,
                        func=ref_name,
                        schedule_type=task.interval,
                        minutes=task.minutes,
                    )
                )

        if len(tasks_to_create) > 0:
            Schedule.objects.bulk_create(tasks_to_create)
            logger.info('Created %s new scheduled tasks', len(tasks_to_create))

        if len(tasks_to_update) > 0:
            Schedule.objects.bulk_update(tasks_to_update, ['schedule_type', 'minutes'])
            logger.info('Updated %s existing scheduled tasks', len(tasks_to_update))

        self.add_heartbeat()

        logger.info('Started %s scheduled background tasks...', len(tasks))

    @ignore_ready_warning
    def add_heartbeat(self):
        """Ensure there is at least one background task in the queue."""
        try:
            InvenTree.tasks.offload_task(
                InvenTree.tasks.heartbeat, force_async=True, group='heartbeat'
            )
        except AppRegistryNotReady:  # pragma: no cover
            pass
        except Exception:
            pass

    @ignore_ready_warning
    def collect_tasks(self):
        """Collect all background tasks."""
        for app_name, app in apps.app_configs.items():
            if app_name == 'InvenTree':
                continue

            if Path(app.path).joinpath('tasks.py').exists():
                try:
                    import_module(f'{app.module.__package__}.tasks')
                except Exception as e:  # pragma: no cover
                    logger.exception('Error loading tasks for %s: %s', app_name, e)

    @ignore_ready_warning
    def update_site_url(self):
        """Update the site URL setting.

        - If multi-site support is enabled, update the site URL for the current site
        """
        if not InvenTree.ready.canAppAccessDatabase():
            return

        if InvenTree.ready.isImportingData() or InvenTree.ready.isRunningMigrations():
            return

        if settings.SITE_URL:
            # If multi-site support is enabled, update the site URL for the current site
            try:
                from django.contrib.sites.models import Site

                site = Site.objects.get_current()

                if site and site.domain != settings.SITE_URL:
                    site.domain = settings.SITE_URL
                    site.save()
                    logger.info('Updated current site URL to %s', settings.SITE_URL)

            except Exception:
                pass

    @ignore_ready_warning
    def load_unit_registry(self):
        """Ensure the unit registry is loaded."""
        InvenTree.conversion.get_unit_registry()

    @ignore_ready_warning
    def add_user_on_startup(self):
        """Add a user on startup."""
        # stop if checks were already created
        if hasattr(settings, 'USER_ADDED') and settings.USER_ADDED:
            return

        # get values
        add_user = get_setting('INVENTREE_ADMIN_USER', 'admin_user')
        add_email = get_setting('INVENTREE_ADMIN_EMAIL', 'admin_email')
        add_password = get_setting('INVENTREE_ADMIN_PASSWORD', 'admin_password')
        add_password_file = get_setting(
            'INVENTREE_ADMIN_PASSWORD_FILE', 'admin_password_file', None
        )

        # check if all values are present
        set_variables = 0

        for tested_var in [add_user, add_email, add_password]:
            if tested_var:
                set_variables += 1

        # no variable set -> do not try anything
        if set_variables == 0:
            settings.USER_ADDED = True
            return

        # not all needed variables set
        if set_variables < 3:
            settings.USER_ADDED = True

            # if a password file is present, do not warn - will be handled later
            if add_password_file:
                return
            logger.warning(
                'Not all required settings for adding a user on startup are present:\nINVENTREE_ADMIN_USER, INVENTREE_ADMIN_EMAIL, INVENTREE_ADMIN_PASSWORD'
            )
            return

        # good to go -> create user
        self._create_admin_user(add_user, add_email, add_password)

        # do not try again
        settings.USER_ADDED = True

    def _create_admin_user(self, add_user, add_email, add_password):
        user = get_user_model()
        try:
            with transaction.atomic():
                if user.objects.filter(username=add_user).exists():
                    logger.info('User %s already exists - skipping creation', add_user)
                else:
                    new_user = user.objects.create_superuser(
                        add_user, add_email, add_password
                    )
                    logger.info('User %s was created!', new_user)
        except IntegrityError:
            logger.warning('The user "%s" could not be created', add_user)

    @ignore_ready_warning
    def add_user_from_file(self):
        """Add the superuser from a file."""
        # stop if checks were already created
        if hasattr(settings, 'USER_ADDED_FILE') and settings.USER_ADDED_FILE:
            return

        # get values
        add_password_file = get_setting(
            'INVENTREE_ADMIN_PASSWORD_FILE', 'admin_password_file', None
        )

        # no variable set -> do not try anything
        if not add_password_file:
            settings.USER_ADDED_FILE = True
            return

        # check if file exists
        add_password_file = Path(str(add_password_file))
        if not add_password_file.exists():
            logger.warning('The file "%s" does not exist', add_password_file)
            settings.USER_ADDED_FILE = True
            return

        # good to go -> create user
        self._create_admin_user(
            get_setting('INVENTREE_ADMIN_USER', 'admin_user', 'admin'),
            get_setting('INVENTREE_ADMIN_EMAIL', 'admin_email', ''),
            add_password_file.read_text(encoding='utf-8'),
        )

        # do not try again
        settings.USER_ADDED_FILE = True

    @ignore_ready_warning
    def add_oidc_default_application(self):
        """Add the default OIDC application for InvenTree clients."""
        global OIDC_CLIENT_CHECKED
        if OIDC_CLIENT_CHECKED:
            return

        from oauth2_provider.models import Application

        if Application.objects.filter(
            client_id=DEFAULT_OIDC_APP_ID
        ).exists():  # pragma: no cover
            logger.info('Default OIDC client already exists - skipping creation')
            OIDC_CLIENT_CHECKED = True
            return

        # Create the default OIDC client
        client = Application.objects.create(
            name='InvenTree default client',
            client_id=DEFAULT_OIDC_APP_ID,
            post_logout_redirect_uris=[f'{settings.SITE_URL}/'],
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=[f'{settings.SITE_URL}/oidc/callback/', 'http://localhost'],
            # scopes='openid profile email g:read',
            algorithm=Application.RS256_ALGORITHM,
            skip_authorization=True,
        )
        logger.info('Default OIDC client created: %s', client)
        OIDC_CLIENT_CHECKED = True

    def check_migration_files(self=None):
        """Stop if the migration files on disk do not match the migration manifest.

        Unexpected migration files (e.g. created locally by 'makemigrations --merge')
        can corrupt the migration history, so migrations must not run (INVE-E22).
        """
        from InvenTree.migration_manifest import check_migration_files, format_mismatch

        unexpected, missing = check_migration_files()

        if unexpected or missing:
            logger.error(format_mismatch(unexpected, missing))
            sys.exit(1)

    def check_pre_1_0_0_upgrade(self=None):
        """Check for a database stuck mid-way through the pre-1.0.0 migration squash."""
        global PRE_1_0_0_CHECK_DONE
        if PRE_1_0_0_CHECK_DONE:
            return

        if not InvenTree.ready.canAppAccessDatabase(allow_plugins=True):
            return

        if stuck_apps := InvenTree.tasks.get_stuck_pre_1_0_0_apps():
            docs = 'https://docs.inventree.org/en/stable/start/migrate/#updating-from-pre-100'
            logger.error(
                'INVE-E19: Database is only partially migrated through a pre-1.0.0 '
                'install, for app(s): %s\n'
                'This instance must first be fully upgraded to InvenTree 1.0.0 '
                'before upgrading further.\n'
                '- Refer to the InvenTree documentation for more information:\n'
                '- %s',
                ', '.join(stuck_apps),
                docs,
            )
            sys.exit(1)

        PRE_1_0_0_CHECK_DONE = True

    def ensure_migrations_done(self=None):
        """Ensures there are no open migrations, stop if inconsistent state."""
        global MIGRATIONS_CHECK_DONE
        if MIGRATIONS_CHECK_DONE:
            return

        # Exit early if we are not in a state where we can access the database,
        # otherwise we might end up in a deadlock situation
        if not InvenTree.ready.canAppAccessDatabase():
            return

        if not InvenTree.tasks.check_for_migrations():
            # Detect if this an empty database - if so, start with a fresh migration
            if (
                settings.DOCKER
                and not InvenTree.ready.isInTestMode()
                and not InvenTree.ready.isRunningMigrations()
                and InvenTree.tasks.get_migration_count() == 0
            ):
                logger.warning(
                    'INVE-W8: Empty database detected - trying to run migrations'
                )
                InvenTree.tasks.check_for_migrations(force_run=True)
            else:
                logger.error('INVE-W8: Database Migrations required')
                sys.exit(1)
        MIGRATIONS_CHECK_DONE = True
