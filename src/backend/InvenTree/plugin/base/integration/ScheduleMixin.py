"""Plugin mixin class for ScheduleMixin."""

from django.conf import settings
from django.db.utils import OperationalError, ProgrammingError

import structlog

from common.settings import get_global_setting
from InvenTree.exceptions import log_error
from plugin import MixinImplementationError, PluginMixinEnum

logger = structlog.get_logger('inventree')


class ScheduleMixin:
    """Mixin that provides support for scheduled tasks.

    Implementing classes must provide a dict object called SCHEDULED_TASKS,
    which provides information on the tasks to be scheduled.

    SCHEDULED_TASKS = {
        # Name of the task (will be prepended with the plugin name)
        'test_server': {
            'func': 'myplugin.tasks.test_server',   # Python function to call (no arguments!)
            'schedule': "I",                        # Schedule type (see django_q.Schedule)
            'minutes': 30,                          # Number of minutes (only if schedule type = Minutes)
            'repeats': 5,                           # Number of repeats (leave blank for 'forever')
        },
        'member_func': {
            'func': 'my_class_func',                # Note, without the 'dot' notation, it will call a class member function
            'schedule': "H",                        # Once per hour
        },
    }

    Note: 'schedule' parameter must be one of ['I', 'H', 'D', 'W', 'M', 'Q', 'Y']

    Note: The 'func' argument can take two different forms:
        - Dotted notation e.g. 'module.submodule.func' - calls a global function with the defined path
        - Member notation e.g. 'my_func' (no dots!) - calls a member function of the calling class
    """

    ALLOWABLE_SCHEDULE_TYPES = ['I', 'H', 'D', 'W', 'M', 'Q', 'Y']

    # Override this in subclass model
    SCHEDULED_TASKS = {}

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'Schedule'

    def __init__(self):
        """Register mixin."""
        super().__init__()

        self.scheduled_tasks = []

        self.add_mixin(PluginMixinEnum.SCHEDULE, 'has_scheduled_tasks', __class__)

    @classmethod
    def _activate_mixin(cls, registry, plugins, *args, **kwargs):
        """Activate schedules from plugins with the ScheduleMixin."""
        logger.debug('Activating plugin tasks')

        # List of tasks we have activated
        task_keys = []

        if settings.PLUGIN_TESTING or get_global_setting('ENABLE_PLUGINS_SCHEDULE'):
            for _key, plugin in plugins:
                # A single broken plugin must not prevent activation of the others
                try:
                    if (
                        plugin
                        and plugin.is_active()
                        and plugin.mixin_enabled(PluginMixinEnum.SCHEDULE)
                    ):
                        # Only active tasks for plugins which are enabled
                        plugin.register_tasks()
                        task_keys += plugin.get_task_names()
                except Exception:
                    log_error('activate_schedule', plugin=_key)

        if len(task_keys) > 0:
            logger.info('Activated %s scheduled tasks', len(task_keys))

        # Remove any scheduled tasks which do not match
        # This stops 'old' plugin tasks from accumulating
        try:
            from django_q.models import Schedule

            scheduled_plugin_tasks = Schedule.objects.filter(
                name__istartswith='plugin.'
            )

            deleted_count = 0

            for task in scheduled_plugin_tasks:
                if task.name not in task_keys:
                    task.delete()
                    deleted_count += 1

            if deleted_count > 0:
                logger.info(
                    'Removed %s old scheduled tasks', deleted_count
                )  # pragma: no cover
        except (ProgrammingError, OperationalError):
            # Database might not yet be ready
            logger.warning('activate_integration_schedule failed, database not ready')

    def get_scheduled_tasks(self):
        """Returns `SCHEDULED_TASKS` context.

        Override if you want the scheduled tasks to be dynamic (influenced by settings for example).
        """
        return getattr(self, 'SCHEDULED_TASKS', {})

    @property
    def has_scheduled_tasks(self):
        """Are tasks defined for this plugin."""
        return bool(self.get_scheduled_tasks())

    def validate_scheduled_tasks(self):
        """Check that the provided scheduled tasks are valid."""
        if not self.has_scheduled_tasks:
            raise MixinImplementationError('SCHEDULED_TASKS not defined')

        for key, task in self.scheduled_tasks.items():
            if 'func' not in task:
                raise MixinImplementationError(
                    f"Task '{key}' is missing 'func' parameter"
                )

            if 'schedule' not in task:
                raise MixinImplementationError(
                    f"Task '{key}' is missing 'schedule' parameter"
                )

            schedule = task['schedule'].upper().strip()

            if schedule not in self.ALLOWABLE_SCHEDULE_TYPES:
                raise MixinImplementationError(
                    f"Task '{key}': Schedule '{schedule}' is not a valid option"
                )

            # If 'minutes' is selected, it must be provided!
            if schedule == 'I' and 'minutes' not in task:
                raise MixinImplementationError(
                    f"Task '{key}' is missing 'minutes' parameter"
                )

    def get_task_name(self, key):
        """Task name for key."""
        # Generate a 'unique' task name
        slug = self.plugin_slug()
        return f'plugin.{slug}.{key}'

    def get_task_names(self):
        """All defined task names."""
        # Returns a list of all task names associated with this plugin instance
        return [self.get_task_name(key) for key in self.scheduled_tasks]

    def register_tasks(self):
        """Register the tasks with the database."""
        self.scheduled_tasks = self.get_scheduled_tasks()
        self.validate_scheduled_tasks()

        try:
            from django.db import transaction

            from django_q.models import Schedule

            from plugin.models import PluginConfig

            with transaction.atomic():
                # Lock this plugin's PluginConfig row for the duration of task
                # registration. django_q's Schedule.name has no DB-level unique
                # constraint, so without this lock, concurrent activation (e.g.
                # multiple worker processes starting up at the same time) can
                # both pass the 'does this task already exist' check below and
                # each create a duplicate Schedule row for the same task name.
                if config := self.plugin_config():
                    PluginConfig.objects.select_for_update().get(pk=config.pk)

                for key, task in self.scheduled_tasks.items():
                    task_name = self.get_task_name(key)

                    obj = {
                        'name': task_name,
                        'schedule_type': task['schedule'],
                        'minutes': task.get('minutes', None),
                        'repeats': task.get('repeats', -1),
                    }

                    func_name = task['func'].strip()

                    if '.' in func_name:
                        """Dotted notation indicates that we wish to run a globally defined function, from a specified Python module."""
                        obj['func'] = func_name
                    else:
                        """Non-dotted notation indicates that we wish to call a 'member function' of the calling plugin. This is managed by the plugin registry itself."""
                        slug = self.plugin_slug()
                        obj['func'] = 'plugin.registry.call_plugin_function'
                        obj['args'] = f"'{slug}', '{func_name}'"

                    tasks = Schedule.objects.filter(name=task_name)

                    if len(tasks) > 1:
                        logger.info(
                            "Found multiple tasks; Adding a new scheduled task '%s'",
                            task_name,
                        )
                        tasks.delete()
                        Schedule.objects.create(**obj)
                    elif len(tasks) == 1:
                        # Scheduled task already exists - update it!
                        logger.info("Updating scheduled task '%s'", task_name)

                        if instance := tasks.first():
                            for item in obj:
                                setattr(instance, item, obj[item])
                            instance.save()
                    else:
                        logger.info("Adding scheduled task '%s'", task_name)
                        # Create a new scheduled task
                        Schedule.objects.create(**obj)

        except (ProgrammingError, OperationalError):  # pragma: no cover
            # Database might not yet be ready
            logger.warning('register_tasks failed, database not ready')

    def unregister_tasks(self):
        """Deregister the tasks with the database."""
        try:
            from django_q.models import Schedule

            for key in self.scheduled_tasks:
                task_name = self.get_task_name(key)

                try:
                    scheduled_task = Schedule.objects.get(name=task_name)
                    scheduled_task.delete()
                except Schedule.DoesNotExist:
                    pass
        except (ProgrammingError, OperationalError):  # pragma: no cover
            # Database might not yet be ready
            logger.warning('unregister_tasks failed, database not ready')
