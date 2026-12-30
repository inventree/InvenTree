"""Functions for tasks and a few general async tasks."""

import contextvars
import json
import os
import re
import warnings
from collections import defaultdict
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import AppRegistryNotReady, ValidationError
from django.core.management import call_command
from django.db import DEFAULT_DB_ALIAS, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.utils import NotSupportedError, OperationalError, ProgrammingError
from django.dispatch import receiver
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

import requests
import structlog
from maintenance_mode.core import (
    get_maintenance_mode,
    maintenance_mode_on,
    set_maintenance_mode,
)
from opentelemetry import trace

from common.settings import get_global_setting, set_global_setting
from common.signals import post_currency_change
from plugin import registry

from .version import isInvenTreeUpToDate

logger = structlog.get_logger('inventree')
tracer = trace.get_tracer(__name__)


def schedule_task(taskname, **kwargs):
    """Create a scheduled task.

    If the task has already been scheduled, ignore!
    """
    # If unspecified, repeat indefinitely
    repeats = kwargs.pop('repeats', -1)
    kwargs['repeats'] = repeats

    try:
        from django_q.models import Schedule
    except AppRegistryNotReady:  # pragma: no cover
        logger.info('Could not start background tasks - App registry not ready')
        return

    try:
        # If this task is already scheduled, don't schedule it again
        # Instead, update the scheduling parameters
        if Schedule.objects.filter(func=taskname).exists():
            logger.debug("Scheduled task '%s' already exists - updating!", taskname)

            Schedule.objects.filter(func=taskname).update(**kwargs)
        else:
            logger.info("Creating scheduled task '%s'", taskname)

            Schedule.objects.create(name=taskname, func=taskname, **kwargs)
    except (OperationalError, ProgrammingError):  # pragma: no cover
        # Required if the DB is not ready yet
        pass


def raise_warning(msg):
    """Log and raise a warning."""
    logger.warning(msg)

    # If testing is running raise a warning that can be asserted
    if settings.TESTING:
        warnings.warn(msg, stacklevel=2)


def check_daily_holdoff(task_name: str, n_days: int = 1) -> bool:
    """Check if a periodic task should be run, based on the provided setting name.

    Arguments:
        task_name (str): The name of the task being run, e.g. 'dummy_task'
        n_days (int): The number of days between task runs (default = 1)

    Returns:
        bool: If the task should be run *now*, or wait another day

    This function will determine if the task should be run *today*,
    based on when it was last run, or if we have a record of it running at all.

    Note that this function creates some *hidden* global settings (designated with the _ prefix),
    which are used to keep a running track of when the particular task was was last run.
    """
    if n_days <= 0:
        logger.info(
            "Specified interval for task '%s' < 1 - task will not run", task_name
        )
        return False

    attempt_key = f'_{task_name}_ATTEMPT'
    success_key = f'_{task_name}_SUCCESS'

    # Check for recent success information
    last_success = get_global_setting(success_key, '', cache=False)

    if last_success:
        try:
            last_success = datetime.fromisoformat(last_success)
        except ValueError:
            last_success = None

    if last_success:
        threshold = datetime.now() - timedelta(days=n_days)

        if last_success.date() > threshold.date():
            logger.info(
                "Last successful run for '%s' was too recent - skipping task", task_name
            )
            return False

    # Check for any information we have about this task
    last_attempt = get_global_setting(attempt_key, '', cache=False)

    if last_attempt:
        try:
            last_attempt = datetime.fromisoformat(last_attempt)
        except ValueError:
            last_attempt = None

    if last_attempt:
        # Do not attempt if the most recent *attempt* was within 12 hours
        threshold = datetime.now() - timedelta(hours=12)

        if last_attempt > threshold:
            logger.info(
                "Last attempt for '%s' was too recent - skipping task", task_name
            )
            return False

    # Record this attempt
    record_task_attempt(task_name)

    # No reason *not* to run this task now
    return True


def record_task_attempt(task_name: str):
    """Record that a multi-day task has been attempted *now*."""
    logger.info("Logging task attempt for '%s'", task_name)

    set_global_setting(f'_{task_name}_ATTEMPT', datetime.now().isoformat(), None)


def record_task_success(task_name: str):
    """Record that a multi-day task was successful *now*."""
    set_global_setting(f'_{task_name}_SUCCESS', datetime.now().isoformat(), None)


def check_existing_task(
    taskname,
    group: str,
    *args,
    retry: bool = True,
    timeout: Optional[int] = None,
    ignore_kwargs: Optional[Iterable[str]] = None,
    **kwargs,
) -> Optional[str]:
    """Test if an identical task is already registered with the worker.

    This will only return true if the task name, group, args, kwargs, retry and timeout
    all match an existing task - a queued task with a different retry/timeout policy is
    a different request, even if it would otherwise look identical, so it is not treated
    as a duplicate.

    Arguments:
        taskname: The name of the task to check for, in the format 'app.module.function'
        group: The group that the task belongs to
        *args: Positional arguments to match
        retry: The 'retry' policy the new call is requesting - see offload_task()
        timeout: The per-task 'timeout' override the new call is requesting - see offload_task()
        ignore_kwargs: Names of keyword arguments to exclude from the comparison (e.g. a
            per-call timestamp which would otherwise make every task unique)
        **kwargs: Keyword arguments to match

    Returns:
        Optional[str]: The ID of the matching task, if found, otherwise None
    """
    from django_q.models import OrmQ

    task_id = None

    ignored: set[str] = set(ignore_kwargs or [])

    def filter_kwargs(task_kwargs: dict) -> dict:
        """Remove any ignored keyword arguments, prior to comparison."""
        return {k: v for k, v in task_kwargs.items() if k not in ignored}

    kwargs = filter_kwargs(kwargs)

    # Iterate through all available tasks, with the most recent first
    for task in OrmQ.objects.all().order_by('-id'):
        if task.func() != taskname and task.task.get('func') != taskname:
            # Task does not match
            continue

        if task.group() != group:
            # Group does not match
            continue

        if task.args() != args:
            # Task args do not match
            continue

        if filter_kwargs(task.kwargs()) != kwargs:
            # Task kwargs do not match
            continue

        q_options = task.q_options()

        if bool(q_options.get('ack_failure', False)) != (not retry):
            # Existing task has a different retry policy - not a true duplicate
            continue

        if q_options.get('timeout') != timeout:
            # Existing task has a different per-task timeout override - not a true duplicate
            continue

        task_id = task.task_id()

        break

    return task_id


def _clamp_task_timeout(timeout: Optional[int]) -> Optional[int]:
    """Clamp a per-task 'timeout' override to leave headroom before the cluster's redelivery interval.

    The ORM broker redelivers a queued task once its lock expires, which is governed
    by the cluster-wide Q_CLUSTER['retry'] setting - a per-task 'timeout' override has
    no effect on that. If 'timeout' left less headroom than that, the task could be
    redelivered and run again before the original attempt has even timed out, silently
    duplicating work (and defeating retry=False for that task) - so it is clamped down
    to the largest value that still leaves 120s of headroom (mirroring the margin
    InvenTree.setting.worker.get_worker_config() applies to the cluster-wide timeout).

    Arguments:
        timeout: The requested per-task timeout override, if any

    Returns:
        Optional[int]: 'timeout', clamped down if necessary
    """
    if timeout is None:
        return None

    HEADROOM = 30

    retry = settings.Q_CLUSTER.get('retry')
    max_timeout = retry - HEADROOM if retry else timeout

    if retry and timeout > max_timeout:
        logger.warning(
            'offload_task(): timeout (%ss) leaves less than %ss of headroom before '
            'the configured broker retry interval (%ss) - clamping to %ss to avoid the '
            'task being redelivered and executed again before it can time out',
            timeout,
            HEADROOM,
            retry,
            max_timeout,
        )
        return max_timeout

    return timeout


# Context-local batch of pending offload_task() calls (see batch_offload_tasks())
_task_batch: contextvars.ContextVar = contextvars.ContextVar('task_batch', default=None)


class TaskBatch:
    """Collects offload_task() calls made within a batch_offload_tasks() scope.

    Entries are grouped by (taskname, group, force_async, retry, timeout), so that each
    distinct combination triggered within the batch is flushed via its own
    bulk_offload_task() call.

    Identical calls (same task, group, options, args and kwargs) made within the batch
    are only queued once, unless the caller passed check_duplicates=False.
    """

    def __init__(self):
        """Initialize an empty batch."""
        self.entries: dict[tuple, list] = defaultdict(list)
        self.seen: dict[tuple, set] = defaultdict(set)

    @staticmethod
    def duplicate_key(
        args: tuple, kwargs: dict, ignore_kwargs: Optional[Iterable[str]] = None
    ) -> str:
        """Return a key used to identify identical task calls within this batch."""
        ignored = set(ignore_kwargs or [])
        filtered = sorted((k, v) for k, v in kwargs.items() if k not in ignored)
        return repr((args, filtered))

    def add(
        self,
        taskname,
        group: str,
        force_async: bool,
        args: tuple,
        kwargs: dict,
        retry: bool = True,
        timeout: Optional[int] = None,
        check_duplicates: bool = True,
        ignore_duplicate_kwargs: Optional[Iterable[str]] = None,
    ) -> None:
        """Record a single offload_task() call against this batch.

        If check_duplicates is True, an identical call already recorded in this batch
        means that this call is skipped (the earlier call is kept).
        """
        group_key = (taskname, group, force_async, retry, timeout)

        if check_duplicates:
            key = self.duplicate_key(args, kwargs, ignore_duplicate_kwargs)

            if key in self.seen[group_key]:
                logger.debug(
                    "Skipping duplicate batched task '%s' (group '%s')", taskname, group
                )
                return

            self.seen[group_key].add(key)

        self.entries[group_key].append((args, kwargs))

    def flush(self) -> None:
        """Fire a bulk_offload_task() call for each (taskname, group, force_async, retry, timeout) group collected so far."""
        entries, self.entries = self.entries, defaultdict(list)
        self.seen = defaultdict(set)

        for (
            taskname,
            group,
            force_async,
            retry,
            timeout,
        ), task_entries in entries.items():
            bulk_offload_task(
                taskname,
                task_entries,
                group=group,
                force_async=force_async,
                retry=retry,
                timeout=timeout,
            )


@contextmanager
def batch_offload_tasks():
    """Batch offload_task() calls made within this scope into bulk_offload_task() calls.

    Any offload_task() call made (directly, or indirectly via a nested function call) while
    this context is active is queued instead of immediately offloaded - *except* for calls
    which pass force_sync=True, which always run immediately and synchronously as before.
    Excluding these is necessary because a forced-sync call is relied upon to have completed,
    with its side effects visible, by the time offload_task() returns control to the caller -
    deferring it would silently break that contract.

    The queued calls are flushed - grouped by (taskname, group, force_async), one
    bulk_offload_task() call per group - when the current database transaction commits (or
    immediately, if no transaction is active). If the transaction is instead rolled back, the
    queued calls are discarded, rather than being fired for a write that never happened.

    Note: Identical calls made within the batch are only queued once (unless check_duplicates=False
    is passed to offload_task()). However, bulk_offload_task() does not check for matching tasks
    which are *already* in the worker queue, unlike offload_task()'s default behavior.

    A batched offload_task() call always returns True immediately, rather than a task ID -
    the actual task ID is not known until the batch is flushed, possibly well after the
    call returns. Callers which depend on the returned task ID should not use this context.

    Nesting is not supported: a nested batch_offload_tasks() call reuses the outer batch,
    and only the outermost call schedules a flush.

    This mirrors plugin.base.event.events.batch_events() and audit.helpers.write_batched()
    - see batch_events()'s docstring for the reasoning behind the on-commit flush and the
    context-local (rather than parameter-based) design.

    Yields:
        The current TaskBatch instance
    """
    if _task_batch.get() is not None:
        # Already inside a batch - extend it, rather than creating a nested one
        yield _task_batch.get()
        return

    batch = TaskBatch()
    token = _task_batch.set(batch)

    try:
        yield batch
    finally:
        _task_batch.reset(token)
        transaction.on_commit(batch.flush)


def offload_task(
    taskname,
    *args,
    force_async: bool = False,
    force_sync: bool = False,
    check_duplicates: bool = True,
    ignore_duplicate_kwargs: Optional[Iterable[str]] = None,
    retry: bool = True,
    timeout: Optional[int] = None,
    **kwargs,
) -> str | bool:
    """Create an AsyncTask if workers are running. This is different to a 'scheduled' task, in that it only runs once!

    If workers are not running or force_sync flag, is set then the task is ran synchronously.

    Arguments:
        taskname: The name of the task to be run, in the format 'app.module.function'
        *args: Positional arguments to be passed to the task function
        force_async: If True, force the task to be offloaded (even if workers are not running)
        force_sync: If True, force the task to be run synchronously (even if workers are running)
        check_duplicates: If True, check for existing identical tasks before offloading
        ignore_duplicate_kwargs: Names of keyword arguments to ignore when checking for
            duplicate tasks (only used if check_duplicates is True). If a duplicate is
            found, the existing task (with its own values for these kwargs) is kept.
        retry: If False, the task is attempted exactly once and is never retried if it
            fails (see note below)
        timeout: Optional per-task override (in seconds) of the worker's task timeout.
            Clamped down (with a warning) if it would leave less than 30s of headroom
            before the configured broker retry interval (settings.Q_CLUSTER['retry']) -
            see _clamp_task_timeout()
        **kwargs: Keyword arguments to be passed to the task function

    Note:
        django-q2 has no concept of a per-task retry limit:
        the ORM broker simply leaves a failed task's queue entry in place, so it
        gets redelivered (governed by the cluster-wide 'retry' timeout) until something
        acknowledges it, up to the cluster-wide 'max_attempts' limit. The one per-task
        escape hatch it does provide is 'ack_failure', which acknowledges (and so
        permanently drops) a task the moment it fails, regardless of the cluster's
        retry/max_attempts settings. retry=False is implemented on top of that option -
        there is no equivalent for a finite positive retry count.

    Returns:
        str | bool: Task ID if the task was offloaded, True if ran synchronously, False otherwise
    """
    timeout = _clamp_task_timeout(timeout)

    # Extract group information from kwargs
    group = kwargs.pop('group', 'inventree')

    if not force_sync and (batch := _task_batch.get()) is not None:
        # A batch_offload_tasks() context is active - queue this task rather than
        # offloading it immediately (force_sync=True calls never reach this branch -
        # see batch_offload_tasks() for why they are excluded from batching)
        batch.add(
            taskname,
            group,
            force_async,
            args,
            kwargs,
            retry,
            timeout,
            check_duplicates=check_duplicates,
            ignore_duplicate_kwargs=ignore_duplicate_kwargs,
        )
        return True

    from InvenTree.exceptions import log_error

    try:
        import importlib

        from django_q.tasks import AsyncTask

        from InvenTree.status import is_worker_running
    except AppRegistryNotReady:  # pragma: no cover
        logger.warning("Could not offload task '%s' - app registry not ready", taskname)

        if force_async:
            # Cannot async the task, so return False
            return False
        else:
            force_sync = True
    except (OperationalError, ProgrammingError):  # pragma: no cover
        raise_warning(f"Could not offload task '{taskname}' - database not ready")

        if force_async:
            # Cannot async the task, so return False
            return False
        else:
            force_sync = True

    if force_async or (is_worker_running() and not force_sync):
        # Before offloading, check if a duplicate task exists
        if not force_sync and check_duplicates:
            if task_id := check_existing_task(
                taskname,
                group,
                *args,
                retry=retry,
                timeout=timeout,
                ignore_kwargs=ignore_duplicate_kwargs,
                **kwargs,
            ):
                logger.debug(
                    "Skipping duplicate task '%s' with ID '%s'", taskname, task_id
                )

                return task_id

        # Running as asynchronous task
        try:
            task_kwargs = dict(kwargs)
            if not retry:
                # Bandaid for django-q2 having no per-task retry limit: 'ack_failure'
                # is its one native per-task option that acknowledges (and so drops)
                # a task as soon as it fails, rather than leaving it to be redelivered
                task_kwargs['ack_failure'] = True
            if timeout is not None:
                task_kwargs['timeout'] = timeout

            task = AsyncTask(taskname, *args, group=group, **task_kwargs)
            with tracer.start_as_current_span(f'async worker: {taskname}'):
                task.run()

                # Return the ID of the offloaded task, so that it can be tracked if needed
                return task.id
        except ImportError:
            raise_warning(f"WARNING: '{taskname}' not offloaded - Function not found")
            return False
        except Exception as exc:
            raise_warning(f"WARNING: '{taskname}' not offloaded due to {exc!s}")
            log_error('offload_task', scope='worker')
            return False
    else:
        if callable(taskname):
            # function was passed - use that
            _func = taskname
        else:
            # Split on the last dot: everything before is the module path,
            # everything after is the function name. rsplit handles any depth
            # (e.g. 'app.module.func' or 'app.sub.module.func').
            try:
                module_path, func_name = taskname.rsplit('.', 1)
            except ValueError:
                raise_warning(
                    f"WARNING: '{taskname}' not started - Malformed function path"
                )
                return False

            try:
                _mod = importlib.import_module(module_path)
            except ModuleNotFoundError:
                log_error('offload_task', scope='worker')
                raise_warning(
                    f"WARNING: '{taskname}' not started - No module named '{module_path}'"
                )
                return False

            _func = getattr(_mod, func_name, None)
            if _func is None:
                log_error('offload_task', scope='worker')
                raise_warning(
                    f"WARNING: '{taskname}' not started - No function named '{func_name}'"
                )
                return False

        from audit.context import audit_task

        # Workers are not running: run it as synchronous task
        try:
            with (
                tracer.start_as_current_span(f'sync worker: {taskname}'),
                audit_task(taskname),
            ):
                _func(*args, **kwargs)
        except Exception as exc:
            log_error('offload_task', scope='worker')
            raise_warning(f"WARNING: '{taskname}' failed due to {exc!s}")
            raise exc

    # Finally, task either completed successfully or was offloaded
    return True


def bulk_offload_task(
    taskname,
    entries: list,
    group: str = 'inventree',
    force_sync: bool = False,
    force_async: bool = False,
    retry: bool = True,
    timeout: Optional[int] = None,
) -> bool:
    """Queue the same background task many times, in a single bulk database write.

    Equivalent to calling offload_task() once per (args, kwargs) pair in 'entries', but
    writes all of the queued tasks to the django-q2 ORM broker table (OrmQ) in a single
    bulk_create() call, rather than one INSERT per task.

    Note: InvenTree always configures django-q2 to use the ORM broker (see
    InvenTree.setting.worker.get_worker_config), so this does not need to handle any
    other broker backend.

    Arguments:
        taskname: The name of the task to be run, in the format 'app.module.function'
        entries: List of (args, kwargs) tuples, one per task instance to queue
        group: The task group to assign to each queued task
        force_sync: If True, run all tasks synchronously (even if workers are running)
        force_async: If True, force all tasks to be queued (even if workers are not running)
        retry: If False, every queued task is attempted exactly once and is never
            retried if it fails - see offload_task() for why
        timeout: Optional per-task override (in seconds) of the worker's task timeout
            for every queued task - see offload_task() for details

    Returns:
        bool: True if the tasks were queued (or run synchronously), False otherwise
    """
    if not entries:
        return False

    timeout = _clamp_task_timeout(timeout)

    try:
        from django_q.brokers import get_broker
        from django_q.humanhash import uuid
        from django_q.models import OrmQ
        from django_q.signing import SignedPackage

        from InvenTree.status import is_worker_running
    except AppRegistryNotReady:  # pragma: no cover
        logger.warning(
            "Could not offload bulk task '%s' - app registry not ready", taskname
        )
        force_sync = True
    except (OperationalError, ProgrammingError):  # pragma: no cover
        raise_warning(f"Could not offload bulk task '{taskname}' - database not ready")
        force_sync = True

    if not force_async and (force_sync or not is_worker_running()):
        # Workers are not available - fall back to running each task synchronously
        for args, kwargs in entries:
            offload_task(
                taskname,
                *args,
                group=group,
                force_sync=True,
                check_duplicates=False,
                retry=retry,
                timeout=timeout,
                **kwargs,
            )

        return True

    broker = get_broker()

    tasks = []

    for args, kwargs in entries:
        name, task_id = uuid()

        task = {
            'id': task_id,
            'name': name,
            'func': taskname,
            'args': args,
            'kwargs': kwargs,
            'group': group,
            'started': timezone.now(),
        }

        if not retry:
            # See offload_task() - 'ack_failure' drops the task the moment it fails,
            # instead of leaving its queue entry to be redelivered
            task['ack_failure'] = True

        if timeout is not None:
            task['timeout'] = timeout

        tasks.append(
            OrmQ(
                key=broker.list_key or 'inventree',
                payload=SignedPackage.dumps(task),
                lock=timezone.now(),
            )
        )

    OrmQ.objects.bulk_create(tasks)

    return True


def get_queued_task(task_id: str):
    """Find the task in the queue, if it exists.

    Note that the OrmQ table does NOT keep the task ID as a database field,
    it is instead stored in the payload data.
    If there are a large number of pending tasks, this query may be inefficient,
    but there is no other way to find a queued task by ID.
    """
    offset = 0
    limit = 500

    if not task_id:
        # Return early if no task ID was provided
        return None

    task_id = str(task_id)

    from django_q.models import OrmQ

    while True:
        queued_tasks = OrmQ.objects.all().order_by('id')[offset : offset + limit]
        if not queued_tasks:
            break

        for task in queued_tasks:
            if task.task_id() == task_id:
                return task

        offset += limit

    # No matching task was discovered
    return None


@dataclass()
class ScheduledTask:
    """A scheduled task.

    - interval: The interval at which the task should be run
    - minutes: The number of minutes between task runs
    - func: The function to be run
    """

    func: Callable
    interval: str
    minutes: Optional[int] = None

    MINUTES: str = 'I'
    HOURLY: str = 'H'
    DAILY: str = 'D'
    WEEKLY: str = 'W'
    MONTHLY: str = 'M'
    QUARTERLY: str = 'Q'
    YEARLY: str = 'Y'

    TYPE: tuple[str] = (MINUTES, HOURLY, DAILY, WEEKLY, MONTHLY, QUARTERLY, YEARLY)


class TaskRegister:
    """Registry for periodic tasks."""

    task_list: list[ScheduledTask] = []

    def register(self, task, schedule, minutes: Optional[int] = None):
        """Register a task with the que."""
        self.task_list.append(ScheduledTask(task, schedule, minutes))


tasks = TaskRegister()


def scheduled_task(
    interval: str,
    minutes: Optional[int] = None,
    tasklist: Optional[TaskRegister] = None,
):
    """Register the given task as a scheduled task.

    Example:
    ```python
    @scheduled_task(ScheduledTask.DAILY)
    def my_custom_function():
        # Perform a custom function once per day
        ...
    ```

    Args:
        interval (str): The interval at which the task should be run
        minutes (int, optional): The number of minutes between task runs. Defaults to None.
        tasklist (TaskRegister, optional): The list the tasks should be registered to. Defaults to None.

    Returns:
        _type_: _description_

    Raises:
        ValueError: If decorated object is not callable
        ValueError: If interval is not valid
    """

    def _task_wrapper(admin_class):
        if not isinstance(admin_class, Callable):
            raise ValueError('Wrapped object must be a function')

        if interval not in ScheduledTask.TYPE:
            raise ValueError(f'Invalid interval. Must be one of {ScheduledTask.TYPE}')

        _tasks = tasklist if tasklist else tasks
        _tasks.register(admin_class, interval, minutes=minutes)

        return admin_class

    return _task_wrapper


@tracer.start_as_current_span('rebuild_model_tree')
def rebuild_model_tree(model: str, tree_id: int) -> None:
    """Rebuild the tree structure (and pathstring values) for a tree model.

    This task is offloaded to the background worker whenever nodes are
    restructured (e.g. re-parented), to avoid expensive tree rebuild
    operations blocking the calling thread.

    Arguments:
        model: Label of the model class to rebuild, e.g. 'stock.stocklocation'
        tree_id: ID of the tree to rebuild
    """
    from django.apps import apps

    from generic.models.base import InvenTreeTree
    from generic.models.modelmixins import InvenTreePathStringMixin

    try:
        model_class = apps.get_model(model)
    except (LookupError, ValueError):
        logger.warning("rebuild_model_tree: Model '%s' does not exist", model)
        return

    if not issubclass(model_class, InvenTreeTree):
        logger.warning("rebuild_model_tree: Model '%s' is not a tree model", model)
        return

    # Rebuild the tree structure, based on the parent-child relationships
    model_class.rebuild_trees([tree_id])

    # Rebuild the 'pathstring' values for the entire tree (if applicable)
    if issubclass(model_class, InvenTreePathStringMixin):
        model_class.rebuild_tree_pathstring_values([tree_id])  # ty: ignore[invalid-attribute-access]


@tracer.start_as_current_span('heartbeat')
@scheduled_task(ScheduledTask.MINUTES, 1)
def heartbeat():
    """Simple task which runs at 1 minute intervals, so we can determine that the background worker is actually running."""
    try:
        from django_q.models import OrmQ, Success
    except AppRegistryNotReady:  # pragma: no cover
        logger.info('Could not perform heartbeat task - App registry not ready')
        return

    # Write a timestamp file so that health checks can verify worker liveness
    # without needing to start a full Django process.
    import tempfile
    from pathlib import Path

    try:
        Path(tempfile.gettempdir()).joinpath('inventree_worker_heartbeat').write_text(
            str(timezone.now().timestamp())
        )
    except Exception:
        pass

    threshold = timezone.now() - timedelta(minutes=15)

    # Delete heartbeat results more than 15 minutes old,
    # otherwise they just create extra noise
    heartbeats = Success.objects.filter(
        func='InvenTree.tasks.heartbeat', started__lte=threshold
    )

    heartbeats.delete()

    # Clear out any other pending heartbeat tasks
    for task in OrmQ.objects.all():
        if task.func() == 'InvenTree.tasks.heartbeat':
            task.delete()


@tracer.start_as_current_span('delete_successful_tasks')
@scheduled_task(ScheduledTask.DAILY)
def delete_successful_tasks():
    """Delete successful task logs which are older than a specified period."""
    try:
        from django_q.models import Success

        days = get_global_setting('INVENTREE_DELETE_TASKS_DAYS', 30)
        threshold = timezone.now() - timedelta(days=days)

        # Delete successful tasks
        results = Success.objects.filter(started__lte=threshold)

        if results.count() > 0:
            logger.info('Deleting %s successful task records', results.count())
            results.delete()

    except AppRegistryNotReady:  # pragma: no cover
        logger.info(
            "Could not perform 'delete_successful_tasks' - App registry not ready"
        )


@tracer.start_as_current_span('delete_failed_tasks')
@scheduled_task(ScheduledTask.DAILY)
def delete_failed_tasks():
    """Delete failed task logs which are older than a specified period."""
    try:
        from django_q.models import Failure

        days = get_global_setting('INVENTREE_DELETE_TASKS_DAYS', 30)
        threshold = timezone.now() - timedelta(days=days)

        # Delete failed tasks
        results = Failure.objects.filter(started__lte=threshold)

        if results.count() > 0:
            logger.info('Deleting %s failed task records', results.count())
            results.delete()

    except AppRegistryNotReady:  # pragma: no cover
        logger.info("Could not perform 'delete_failed_tasks' - App registry not ready")


@tracer.start_as_current_span('delete_old_error_logs')
@scheduled_task(ScheduledTask.DAILY)
def delete_old_error_logs():
    """Delete old error logs from the server."""
    try:
        from error_report.models import Error

        days = get_global_setting('INVENTREE_DELETE_ERRORS_DAYS', 30)
        threshold = timezone.now() - timedelta(days=days)

        errors = Error.objects.filter(when__lte=threshold)

        if errors.count() > 0:
            logger.info('Deleting %s old error logs', errors.count())
            errors.delete()

    except AppRegistryNotReady:  # pragma: no cover
        # Apps not yet loaded
        logger.info(
            "Could not perform 'delete_old_error_logs' - App registry not ready"
        )


@tracer.start_as_current_span('delete_old_notifications')
@scheduled_task(ScheduledTask.DAILY)
def delete_old_notifications():
    """Delete old notification logs."""
    try:
        from common.models import NotificationEntry, NotificationMessage

        days = get_global_setting('INVENTREE_DELETE_NOTIFICATIONS_DAYS', 30)
        threshold = timezone.now() - timedelta(days=days)

        items = NotificationEntry.objects.filter(updated__lte=threshold)

        if items.count() > 0:
            logger.info('Deleted %s old notification entries', items.count())
            items.delete()

        items = NotificationMessage.objects.filter(creation__lte=threshold)

        if items.count() > 0:
            logger.info('Deleted %s old notification messages', items.count())
            items.delete()

    except AppRegistryNotReady:
        logger.info(
            "Could not perform 'delete_old_notifications' - App registry not ready"
        )


@tracer.start_as_current_span('delete_old_emails')
@scheduled_task(ScheduledTask.DAILY)
def delete_old_emails():
    """Delete old email messages."""
    try:
        from common.models import EmailMessage

        days = get_global_setting('INVENTREE_DELETE_EMAIL_DAYS', 30)
        threshold = timezone.now() - timedelta(days=days)

        emails = EmailMessage.objects.filter(timestamp__lte=threshold)

        if emails.count() > 0:
            try:
                emails.delete()
                logger.info('Deleted %s old email messages', emails.count())
            except ValidationError:
                logger.info(
                    'Did not delete %s old email messages because of a validation error',
                    emails.count(),
                )

    except AppRegistryNotReady:  # pragma: no cover
        logger.info("Could not perform 'delete_old_emails' - App registry not ready")


@tracer.start_as_current_span('check_for_updates')
@scheduled_task(ScheduledTask.DAILY)
def check_for_updates():
    """Check if there is an update for InvenTree."""
    try:
        from common.notifications import trigger_notification
        from plugin.builtin.integration.core_notifications import (
            InvenTreeUINotifications,
        )
    except AppRegistryNotReady:  # pragma: no cover
        # Apps not yet loaded!
        logger.info("Could not perform 'check_for_updates' - App registry not ready")
        return

    interval = int(
        get_global_setting('INVENTREE_UPDATE_CHECK_INTERVAL', 7, cache=False)
    )

    # Check if we should check for updates *today*
    if not check_daily_holdoff('check_for_updates', interval):
        return

    logger.info('Checking for InvenTree software updates')

    headers = {}

    # If running within github actions, use authentication token
    if settings.TESTING:
        token = os.getenv('GITHUB_TOKEN', None)

        if token:
            headers['Authorization'] = f'Bearer {token}'

    response = requests.get(
        'https://api.github.com/repos/inventree/inventree/releases/latest',
        headers=headers,
    )

    if response.status_code != 200:
        raise ValueError(
            f'Unexpected status code from GitHub API: {response.status_code}'
        )  # pragma: no cover

    data = json.loads(response.text)

    tag = data.get('tag_name', None)
    release_url = data.get('html_url')

    if not tag:
        raise ValueError("'tag_name' missing from GitHub response")  # pragma: no cover

    match = re.match(r'^.*(\d+)\.(\d+)\.(\d+).*$', tag)

    if not match or len(match.groups()) != 3:  # pragma: no cover
        logger.warning("Version '%s' did not match expected pattern", tag)
        return

    latest_version = [int(x) for x in match.groups()]

    if len(latest_version) != 3:
        raise ValueError(f"Version '{tag}' is not correct format")  # pragma: no cover

    logger.info("Latest InvenTree version: '%s'", tag)

    # Save the version to the database
    set_global_setting('_INVENTREE_LATEST_VERSION', tag, None)

    # Record that this task was successful
    record_task_success('check_for_updates')

    # Send notification if there is a new version
    if not isInvenTreeUpToDate():
        # Send notification to superusers
        trigger_notification(
            None,
            'update_available',
            notification_uid=0,
            targets=get_user_model().objects.filter(is_superuser=True),
            delivery_methods={InvenTreeUINotifications},
            context={
                'name': _('Update Available'),
                'message': _('An update for InvenTree is available'),
                'link': release_url,
            },
        )


@tracer.start_as_current_span('update_exchange_rates')
@scheduled_task(ScheduledTask.DAILY)
def update_exchange_rates(force: bool = False) -> Optional[bool]:
    """Update currency exchange rates.

    Arguments:
        force: If True, force the update to run regardless of the last update time

    Returns:
        True if the rates were updated, False if the update failed, None if the update was skipped
    """
    from InvenTree.ready import canAppAccessDatabase, isRunningMigrations

    if isRunningMigrations():
        return

    # Do not update exchange rates if we cannot access the database
    if not canAppAccessDatabase(allow_test=True, allow_shell=True):
        return

    try:
        from djmoney.contrib.exchange.models import Rate

        from common.currency import currency_code_default, currency_codes
        from InvenTree.exchange import InvenTreeExchange
    except AppRegistryNotReady:  # pragma: no cover
        # Apps not yet loaded!
        logger.info(
            "Could not perform 'update_exchange_rates' - App registry not ready"
        )
        return
    except Exception as exc:  # pragma: no cover
        logger.info("Could not perform 'update_exchange_rates' - %s", exc)
        return

    if not force:
        interval = int(get_global_setting('CURRENCY_UPDATE_INTERVAL', 1, cache=False))

        if not check_daily_holdoff('update_exchange_rates', interval):
            logger.info('Skipping exchange rate update (interval not reached)')
            return

    backend = InvenTreeExchange()
    base = currency_code_default()
    logger.info("Updating exchange rates using base currency '%s'", base)

    try:
        updated = backend.update_rates(base_currency=base)

        # Remove any exchange rates which are not in the provided currencies
        Rate.objects.filter(backend='InvenTreeExchange').exclude(
            currency__in=currency_codes()
        ).delete()

        # Record successful task execution
        record_task_success('update_exchange_rates')

    except (AppRegistryNotReady, OperationalError, ProgrammingError):
        logger.warning('Could not update exchange rates - database not ready')
        return False
    except Exception as e:  # pragma: no cover
        logger.exception('Error updating exchange rates: %s', type(e))
        return False

    # Convert any stock item costs which could not previously be converted
    # (or were converted to a previous default currency) using the new rates
    offload_task(
        'pricing.tasks.reconvert_stock_item_costs', group='pricing', retry=False
    )

    return bool(updated)


def refresh_exchange_rates():
    """Update currency exchange rates now (on request, e.g. from the user interface).

    Unlike the scheduled update, this raises an error if no rates were stored,
    so that the task is recorded as failed (and the user is notified).
    """
    if not update_exchange_rates(force=True):
        raise ValueError('Exchange rates could not be updated')


@receiver(post_currency_change, dispatch_uid='receive_update_exchange_rates')
def receive_update_exchange_rates(*args, **kwargs):
    """Trigger exchange rate update."""
    update_exchange_rates(True)


@tracer.start_as_current_span('run_backup')
@scheduled_task(ScheduledTask.DAILY)
def run_backup():
    """Run the backup command."""
    if not get_global_setting('INVENTREE_BACKUP_ENABLE', False, cache=False):
        # Backups are not enabled - exit early
        return

    interval = int(get_global_setting('INVENTREE_BACKUP_DAYS', 1, cache=False))

    # Check if should run this task *today*
    if not check_daily_holdoff('run_backup', interval):
        return

    logger.info('Performing automated database backup task')

    call_command('dbbackup', noinput=True, compress=True, interactive=False)

    # 'dbbackup --clean' never removes InvenTree database backups
    # (it filters by database key, which is not in the filename)
    from InvenTree.backup import cleanup_database_backups

    cleanup_database_backups(compressed=True, encrypted=False)

    call_command(
        'mediabackup', noinput=True, clean=True, compress=True, interactive=False
    )

    # Record that this task was successful
    record_task_success('run_backup')


def get_migration_plan():
    """Returns a list of migrations which are needed to be run."""
    executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return plan


def get_migration_count():
    """Returns the number of all detected migrations."""
    executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
    return executor.loader.applied_migrations


# The first and last individual migrations of each pre-1.0.0 squash range,
# for every app squashed as part of the pre-1.0.0 migration-history cleanup.
PRE_1_0_0_MIGRATION_BOUNDARIES = [
    ('common', '0001_initial', '0007_colortheme'),
    (
        'common',
        '0008_remove_inventreesetting_description',
        '0039_emailthread_emailmessage',
    ),
    ('build', '0006_auto_20190913_1407', '0015_auto_20200425_1350'),
    ('build', '0017_auto_20200426_0612', '0058_buildline_consumed'),
    ('company', '0003_remove_supplierpart_minimum', '0047_supplierpart_pack_size'),
    ('company', '0048_auto_20220913_0312', '0075_company_tax_id'),
    ('order', '0001_initial', '0023_auto_20200420_2309'),
    ('order', '0031_auto_20200426_0612', '0112_alter_salesorderlineitem_part'),
    ('stock', '0002_auto_20190525_2226', '0030_auto_20200422_0015'),
    ('stock', '0059_auto_20210404_2016', '0116_alter_stockitem_link'),
    ('part', '0003_auto_20190525_2226', '0060_merge_20201112_1722'),
    (
        'part',
        '0061_auto_20210103_2313',
        '0142_remove_part_last_stocktake_remove_partstocktake_note_and_more',
    ),
    ('users', '0001_initial', '0015_alter_userprofile_type'),
]


def get_stuck_pre_1_0_0_apps() -> list:
    """Detect apps stuck mid-way through the pre-1.0.0 migration squash.

    A database which has applied the *first* migration of one of
    PRE_1_0_0_MIGRATION_BOUNDARIES's ranges but not the *last* is stuck
    between the old, granular history and the squashed one.

    Returns a list of app labels which are in this "stuck" state. An empty
    list means it is safe to proceed with migrations.
    """
    from django.db.migrations.recorder import MigrationRecorder

    connection = connections[DEFAULT_DB_ALIAS]
    recorder = MigrationRecorder(connection)

    if not recorder.has_table():
        # No migrations have ever been recorded - a genuinely fresh database
        return []

    applied = recorder.applied_migrations()

    stuck_apps = set()

    for app_label, first, last in PRE_1_0_0_MIGRATION_BOUNDARIES:
        if (app_label, first) in applied and (app_label, last) not in applied:
            stuck_apps.add(app_label)

    return sorted(stuck_apps)


@tracer.start_as_current_span('check_for_migrations')
@scheduled_task(ScheduledTask.DAILY)
def check_for_migrations(force: bool = False, reload_registry: bool = True) -> bool:
    """Checks if migrations are needed.

    If the setting auto_update is enabled we will start updating.

    Returns bool indicating if migrations are up to date
    """
    from . import ready

    if ready.isRunningMigrations() or ready.isRunningBackup():
        # Migrations are already running!
        return False

    def set_pending_migrations(n: int):
        """Helper function to inform the user about pending migrations."""
        logger.info('There are %s pending migrations', n)

        try:
            set_global_setting('_PENDING_MIGRATIONS', n, None)
        except Exception:
            # If the setting cannot be set, we just log a warning
            logger.error('Could not clear _PENDING_MIGRATIONS flag')

    logger.info('Checking for pending database migrations')

    if reload_registry:
        # Force plugin registry reload
        registry.check_reload()

    plan = get_migration_plan()

    n = len(plan)

    # Check if there are any open migrations
    if not plan:
        set_pending_migrations(0)
        return True

    set_pending_migrations(n)

    # Test if auto-updates are enabled
    if not force and not settings.AUTO_UPDATE:
        logger.info('Auto-update is disabled - skipping migrations')
        return False

    # Do not run migrations if the migration files do not match this release (INVE-E22)
    from InvenTree.migration_manifest import check_migration_files, format_mismatch

    unexpected, missing = check_migration_files()

    if unexpected or missing:
        logger.error(format_mismatch(unexpected, missing))
        return False

    # Log open migrations
    for migration in plan:
        logger.info('- %s', migration[0])

    # Set the application to maintenance mode - no access from now on.
    set_maintenance_mode(True)

    # To be sure we are in maintenance this is wrapped
    with maintenance_mode_on():
        logger.info('Starting migration process...')

        try:
            call_command('migrate', interactive=False)
        except NotSupportedError as e:  # pragma: no cover
            if settings.DATABASES['default']['ENGINE'] != 'django.db.backends.sqlite3':
                raise e
            logger.exception('Error during migrations: %s', e)
        except Exception as e:  # pragma: no cover
            logger.exception('Error during migrations: %s', e)
        else:
            set_pending_migrations(0)

            logger.info('Completed %s migrations', n)

    # Make sure we are out of maintenance mode
    if get_maintenance_mode():
        logger.warning('Maintenance mode was not disabled - forcing it now')
        set_maintenance_mode(False)
        logger.info('Manually released maintenance mode')

    if reload_registry:
        # We should be current now - triggering full reload to make sure all models
        # are loaded fully in their new state.
        registry.reload_plugins(full_reload=True, force_reload=True, collect=True)

    return True


def email_user(user_id: int, subject: str, message: str) -> None:
    """Send a message to a user."""
    try:
        user = get_user_model().objects.get(pk=user_id)
    except Exception:
        logger.warning('User <%s> not found - cannot send welcome message', user_id)
        return

    from InvenTree.helpers_email import get_email_for_user, send_email

    if email := get_email_for_user(user):
        send_email(subject, message, [email])


@tracer.start_as_current_span('run_oauth_maintenance')
@scheduled_task(ScheduledTask.DAILY)
def run_oauth_maintenance():
    """Run the OAuth maintenance task(s)."""
    from oauth2_provider.models import clear_expired

    logger.info('Starting OAuth maintenance task')
    clear_expired()
    logger.info('Completed OAuth maintenance task')
