"""Registry for loading and managing multiple plugins at run-time.

- Holds the class and the object that contains all code to maintain plugin states
- Manages setup and teardown of plugin class instances
"""

import functools
import importlib
import importlib.util
import os
import sys
import threading
import time
from collections import OrderedDict
from importlib.machinery import SourceFileLoader
from pathlib import Path
from threading import Lock
from typing import Any, Optional

from django.apps import apps
from django.conf import settings
from django.contrib import admin
from django.db.utils import IntegrityError, OperationalError, ProgrammingError
from django.urls import clear_url_caches, path
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

import structlog

import InvenTree.cache
import InvenTree.ready
from common.settings import get_global_setting, set_global_setting
from generic.modelfeatures import clear_model_features_cache
from InvenTree.config import get_plugin_dir
from InvenTree.exceptions import log_error

from .base import InvenTreePlugin
from .helpers import (
    IntegrationPluginError,
    MixinNotImplementedError,
    get_entrypoints,
    get_plugins,
    handle_error,
    log_registry_error,
)
from .lease import release_lease, try_acquire_lease

logger = structlog.get_logger('inventree')


def registry_entrypoint(check_reload: bool = True, default_value: Any = None) -> Any:
    """Function decorator for registry entrypoints methods.

    - Ensure that the registry is ready before calling the method.
    - Check if the registry needs to be reloaded.
    """

    def decorator(method):
        """Decorator to ensure registry is ready before calling the method."""

        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            """Wrapper function to ensure registry is ready."""
            if not self.ready:
                logger.warning(
                    "Plugin registry is not ready - cannot call method '%s'",
                    method.__name__,
                )
                return default_value

            # Check if the registry needs to be reloaded
            if check_reload:
                self.check_reload()

            return method(self, *args, **kwargs)

        return wrapper

    return decorator


class PluginsRegistry:
    """The PluginsRegistry class."""

    from ..base.integration.AppMixin import AppMixin
    from ..base.integration.ScheduleMixin import ScheduleMixin
    from ..base.integration.SettingsMixin import SettingsMixin
    from ..base.integration.UrlsMixin import UrlsMixin

    DEFAULT_MIXIN_ORDER = [SettingsMixin, ScheduleMixin, AppMixin, UrlsMixin]

    # Number of consecutive reloads which may fail to reproduce the same registry hash,
    # before the mismatch is reported as an error (and reloading for that hash stops)
    MAX_MISMATCH_RELOADS = 2

    # Maximum number of times a reload is repeated, if further reloads are requested while loading
    MAX_PENDING_RELOADS = 3

    # This list of plugins are *always* enabled, and are loaded by default
    # This is because they provide core functionality to the InvenTree system
    # Other 'builtin' plugins are automatically loaded, but can be disabled by the user
    MANDATORY_PLUGINS = [
        'inventreebarcode',
        'bom-exporter',
        'inventree-exporter',
        'inventree-ui-notification',
        'inventree-machines',
        'inventree-email-notification',
        'inventreecurrencyexchange',
        'inventreelabel',
        'inventreelabelmachine',
        'parameter-exporter',
        'inventree-well-known',
    ]

    ready: bool

    def __init__(self) -> None:
        """Initialize registry.

        Set up all needed references for internal and external states.
        """
        # plugin registry
        self.plugins: dict[str, InvenTreePlugin] = {}  # List of active instances
        self.plugins_inactive: dict[
            str, InvenTreePlugin
        ] = {}  # List of inactive instances
        self.plugins_full: dict[
            str, InvenTreePlugin
        ] = {}  # List of all plugin instances

        self.ready = False  # Marks if the registry is ready to be used

        # Keep an internal hash of the plugin registry state
        self.registry_hash: Optional[str] = None

        # Track a registry hash (published by another process) which this process
        # could not reproduce on reload - used to detect a plugin reload loop
        self.mismatch_hash: Optional[str] = None
        self.mismatch_count: int = 0

        self.plugin_modules: list[InvenTreePlugin] = []  # Holds all discovered plugins
        self.mixin_modules: dict[str, Any] = {}  # Holds all discovered mixins

        self.errors: dict[str, list[Any]] = {}  # Holds errors discovered during loading

        self.loading_lock = Lock()  # Lock to prevent multiple loading at the same time
        self._loading_thread: Optional[int] = None  # Thread currently holding the lock
        self._reload_pending: bool = False  # Reload requested while lock was held

        # Incremented each time the registry is (re)loaded.
        # Allows dependent registries (e.g. machines) to detect that the set of
        # loaded plugins may have changed underneath them.
        self.reload_count: int = 0

        # flags
        self.plugins_loaded = (
            False  # Marks if the registry fully loaded and all django apps are reloaded
        )
        self.apps_loading = True  # Marks if apps were reloaded yet

        self.installed_apps = []  # Holds all added plugin_paths

        # The list of apps which the django app registry was last (re)loaded with
        self._loaded_apps: Optional[list[str]] = None

    def set_ready(self):
        """Set the registry as ready to be used.

        This method should only be called once per application start,
        after all apps have been loaded and the registry is fully initialized.
        """
        from common.models import InvenTreeSetting

        logger.info('Initializing plugin registry')

        self.ready = True

        # Install plugins from file (if required)
        if InvenTreeSetting.get_setting('PLUGIN_ON_STARTUP', create=False, cache=False):
            if InvenTree.ready.isInTestMode() and not settings.PLUGIN_TESTING:
                # Ignore plugin reload in test mode
                pass
            elif InvenTree.ready.isRunningBackup():
                # Ignore plugin reload during backup
                pass
            elif InvenTree.ready.isGeneratingSchema():
                # Ignore plugin reload during schema generation
                pass
            elif InvenTree.ready.isInWorkerThread() or InvenTree.ready.isInMainThread():
                # make sure all plugins are installed
                registry.install_plugin_file()

        # Perform initial plugin discovery
        self.reload_plugins(full_reload=True, force_reload=True, collect=True)

    @property
    def is_ready(self) -> bool:
        """Return True if the plugin registry is ready to be used."""
        return self.ready

    @property
    def is_loading(self) -> bool:
        """Return True if the plugin registry is currently loading."""
        return self.loading_lock.locked()

    @registry_entrypoint()
    def get_plugin(
        self, slug: str, active: bool = True, with_mixin: Optional[str] = None
    ) -> InvenTreePlugin:
        """Lookup plugin by slug (unique key).

        Args:
            slug (str): The slug of the plugin to look up.
            active (bool, optional): Filter by 'active' status of the plugin. If None, no filtering is applied. Defaults to True.
            with_mixin (str, optional): Filter by mixin name. If None, no filtering is applied. Defaults to None.

        Returns:
            InvenTreePlugin or None: The plugin instance if found, otherwise None.
        """
        if slug not in self.plugins:
            logger.warning("Plugin registry has no record of plugin '%s'", slug)
            return None

        plg = self.plugins[slug]

        config = self.get_plugin_config(slug)

        if not config:  # pragma: no cover
            logger.warning("Plugin '%s' has no configuration", slug)
            return None

        if active is not None and active != config.is_active():
            return None

        if with_mixin is not None and not plg.mixin_enabled(with_mixin):
            return None

        return plg

    def get_plugin_configs(self) -> Optional[dict[str, Any]]:
        """Return a per-request cached mapping of {slug: PluginConfig} for all plugins.

        This is a general-purpose cache, shared by any registry method which needs to
        look up (potentially many) PluginConfig instances - e.g. get_plugin_config(),
        with_mixin(), calculate_plugin_hash() - so that a single request only ever
        pre-fetches the full PluginConfig table once, rather than issuing a
        per-plugin database query.

        Returns:
            dict[str, PluginConfig]: Mapping of plugin slug to PluginConfig instance.
            None if the database is not ready to be queried.
        """
        # skip if the setup is initializing
        if settings.SETUP_INITIALIZING:
            return None

        # As we have already checked the registry hash, this is a valid cache key
        cache_key = f'plugin_configs:{self.registry_hash}'

        configs = InvenTree.cache.get_session_cache(cache_key)

        if configs is None:
            try:
                # Pre-fetch the PluginConfig objects to avoid multiple database queries
                from plugin.models import PluginConfig

                configs = {config.key: config for config in PluginConfig.objects.all()}
                InvenTree.cache.set_session_cache(cache_key, configs)
            except (ProgrammingError, OperationalError):
                # The database is not ready yet
                if not InvenTree.ready.isRunningMigrations():
                    logger.warning(
                        'plugin.registry.get_plugin_configs: Database not ready'
                    )
                return None

        return configs

    def get_plugin_config(
        self, slug: str, name: str | None = None, configs: dict | None = None
    ):
        """Return the matching PluginConfig instance for a given plugin.

        Arguments:
            slug: The plugin slug
            name: The plugin name (optional)
            configs: A pre-fetched mapping of {slug: PluginConfig} to avoid multiple database queries (optional)

        Returns:
            PluginConfig | None: The matching PluginConfig instance, or None if not found.
        """
        import InvenTree.ready
        from plugin.models import PluginConfig

        if configs is None:
            configs = self.get_plugin_configs()

        cfg = configs.get(slug) if configs is not None else None

        if not cfg:
            # Under certain circumstances, we want to avoid creating new PluginConfig instances in the database
            can_create = (
                InvenTree.ready.canAppAccessDatabase(
                    allow_plugins=False, allow_shell=True, allow_test=True
                )
                and not InvenTree.ready.isReadOnlyCommand()
            )

            try:
                cfg = PluginConfig.objects.filter(key=slug).first()

                if not cfg and can_create:
                    logger.debug(
                        "get_plugin_config: Creating new PluginConfig for '%s'", slug
                    )
                    cfg = PluginConfig.objects.create(key=slug)

            except (
                IntegrityError,
                OperationalError,
                ProgrammingError,
            ):  # pragma: no cover
                return None

            if cfg is not None and configs is not None:
                # Backfill the cache, so repeated lookups this request are free
                configs[slug] = cfg

        if cfg and name and cfg.name != name:
            # Update the name if it has changed
            try:
                cfg.name = name
                cfg.save()
            except Exception:
                logger.exception('Failed to update plugin name')

        return cfg

    @registry_entrypoint()
    def set_plugin_state(self, slug: str, state: bool):
        """Set the state(active/inactive) of a plugin.

        Arguments:
            slug (str): Plugin slug
            state (bool): Plugin state - true = active, false = inactive
        """
        self.set_plugin_states({slug: state})

    @registry_entrypoint()
    def set_plugin_states(self, states: dict[str, bool]):
        """Set the state (active/inactive) of multiple plugins, with a single reload.

        Changing the active state of a PluginConfig triggers a full registry reload,
        which is expensive. This method updates all of the provided plugins first,
        and then performs (at most) one reload.

        Arguments:
            states (dict): Mapping of {slug: state} - true = active, false = inactive
        """
        changed = False

        for slug, state in states.items():
            if slug not in self.plugins_full:
                logger.warning("Plugin registry has no record of plugin '%s'", slug)
                continue

            cfg = self.get_plugin_config(slug)
            cfg.active = state

            # Same condition as PluginConfig.save() uses to trigger a reload
            if cfg.reload_required():
                changed = True
                cfg.warn_reload(stacklevel=4)

            cfg.save(no_reload=True)

        if changed:
            self.reload_plugins(full_reload=True, force_reload=True, collect=True)

        # Update the registry hash value
        self.update_plugin_hash()

    @registry_entrypoint()
    def call_plugin_function(self, slug: str, func: str, *args, **kwargs):
        """Call a member function (named by 'func') of the plugin named by 'slug'.

        As this is intended to be run by the background worker,
        we do not perform any try/except here.

        Instead, any error messages are returned to the worker.
        """
        raise_error = kwargs.pop('raise_error', True)

        plugin = self.get_plugin(slug)

        if not plugin:
            if raise_error:
                raise AttributeError(f"Plugin '{slug}' not found")
            return

        plugin_func = getattr(plugin, func)

        if not plugin_func or not callable(plugin_func):
            if raise_error:
                raise AttributeError(f"Plugin '{slug}' has no callable method '{func}'")
            return

        return plugin_func(*args, **kwargs)

    # region registry functions

    @registry_entrypoint(default_value=[])
    def with_mixin(
        self, mixin: str, active: Optional[bool] = True, builtin: Optional[bool] = None
    ) -> list[InvenTreePlugin]:
        """Returns reference to all plugins that have a specified mixin enabled.

        Args:
            mixin (str): Mixin name
            active (bool, optional): Filter by 'active' status of plugin. Defaults to True.
            builtin (bool, optional): Filter by 'builtin' status of plugin. Defaults to None.
        """
        # Pre-fetch (and cache) the PluginConfig objects, to avoid hitting the
        # database multiple times (per plugin) below

        configs = self.get_plugin_configs()

        if configs is None:
            # The database is not ready yet
            if not InvenTree.ready.isRunningMigrations():
                logger.warning('plugin.registry.with_mixin: Database not ready')
            return []

        mixin = str(mixin).lower().strip()

        plugins = []

        for plugin in self.plugins.values():
            try:
                if not plugin.mixin_enabled(mixin):
                    continue
            except MixinNotImplementedError:
                continue
            except Exception:
                # The "enabled" check may call plugin-defined code;
                # a broken plugin must not break the lookup for all other plugins.
                logger.exception(
                    "Error checking mixin '%s' for plugin '%s'", mixin, plugin.slug
                )
                continue

            config = self.get_plugin_config(plugin.slug, configs=configs)

            # No config - cannot use this plugin
            if not config:
                continue

            if active is not None and active != config.is_active():
                continue

            if builtin is not None and builtin != config.is_builtin():
                continue

            plugins.append(plugin)

        return plugins

    # endregion

    # region loading / unloading
    def _load_plugins(
        self, full_reload: bool = False, _internal: Optional[list] = None
    ):
        """Load and activate all IntegrationPlugins.

        Args:
            full_reload (bool, optional): Reload everything - including plugin mechanism. Defaults to False.
            _internal (list, optional): Internal apps to reload (used for testing). Defaults to None
        """
        logger.info('Loading plugins')

        try:
            self._init_plugins()
            self._activate_plugins(full_reload=full_reload, _internal=_internal)
        except (OperationalError, ProgrammingError, IntegrityError):
            # Exception if the database has not been migrated yet, or is not ready
            pass
        except IntegrationPluginError:
            # Plugin specific error has already been handled
            pass

        # ensure plugins_loaded is True
        self.plugins_loaded = True

        logger.debug('Finished loading plugins')

        # Trigger plugins_loaded event
        if InvenTree.ready.canAppAccessDatabase():
            from plugin.events import PluginEvents, trigger_event

            trigger_event(PluginEvents.PLUGINS_LOADED)

    def _unload_plugins(self, force_reload: bool = False):
        """Unload and deactivate all IntegrationPlugins.

        Args:
            force_reload (bool, optional): Also reload base apps. Defaults to False.
        """
        logger.info('Start unloading plugins')

        # remove all plugins from registry
        self._clean_registry()

        # deactivate all integrations
        self._deactivate_plugins(force_reload=force_reload)

        logger.info('Finished unloading plugins')

    @registry_entrypoint(check_reload=False)
    def reload_plugins(
        self,
        full_reload: bool = False,
        force_reload: bool = False,
        collect: bool = False,
        clear_errors: bool = False,
        update_hash: bool = True,
        _internal: Optional[list] = None,
    ) -> bool:
        """Reload the plugin registry.

        This should be considered the single point of entry for loading plugins!

        Args:
            full_reload (bool, optional): Reload everything - including plugin mechanism. Defaults to False.
            force_reload (bool, optional): Also reload base apps. Defaults to False.
            collect (bool, optional): Collect plugins before reloading. Defaults to False.
            clear_errors (bool, optional): Clear any previous loading errors. Defaults to False.
            update_hash (bool, optional): Publish the resulting registry hash to the database. Defaults to True.
            _internal (list, optional): Internal apps to reload (used for testing). Defaults to None

        Returns:
            bool: True if the registry was reloaded, False if the reload was skipped or failed
        """
        if not self.loading_lock.acquire(blocking=False):
            if self._loading_thread != threading.get_ident():
                # Another thread is currently reloading the registry.
                # Request that it reloads again once complete - otherwise any state
                # change made in the meantime (e.g. activating a plugin) would be lost,
                # as the registry hash would no longer reflect the database state.
                self._reload_pending = True
                logger.info(
                    'Plugin registry is currently loading - deferring reload request'
                )
            else:
                logger.debug('Skipping reload - plugin registry is currently loading')

            return False

        result = False

        try:
            self._loading_thread = threading.get_ident()

            # Outside a request context there is no session cache, and each lookup would fetch the whole PluginConfig
            # Within a request, the existing session cache is used.
            with InvenTree.cache.temporary_session_cache():
                for attempt in range(self.MAX_PENDING_RELOADS + 1):
                    self._reload_pending = False

                    if attempt > 0:
                        logger.info(
                            'Plugin registry state changed during reload - reloading again'
                        )

                        # A deferred request may have required a full reload
                        full_reload = force_reload = collect = True

                    # Discard any PluginConfig objects cached before this pass
                    # (e.g. earlier in the request, or during the previous pass)
                    self._clear_plugin_config_cache()

                    result = self._reload_plugins(
                        full_reload=full_reload,
                        force_reload=force_reload,
                        collect=collect,
                        clear_errors=clear_errors and attempt == 0,
                        update_hash=update_hash,
                        _internal=_internal,
                    )

                    if not self._reload_pending:
                        break
                else:
                    logger.warning(
                        'Plugin registry reload requested repeatedly during reload - giving up'
                    )
                    self._reload_pending = False
        finally:
            self._loading_thread = None
            self.loading_lock.release()

        if self._reload_pending:
            # A request arrived between the final check and releasing the lock
            return self.reload_plugins(
                full_reload=True,
                force_reload=True,
                collect=True,
                update_hash=update_hash,
                _internal=_internal,
            )

        return result

    def _clear_plugin_config_cache(self) -> None:
        """Discard the per-request cache of PluginConfig objects (see get_plugin_configs)."""
        InvenTree.cache.set_session_cache(f'plugin_configs:{self.registry_hash}', None)

    def _reload_plugins(
        self,
        full_reload: bool,
        force_reload: bool,
        collect: bool,
        clear_errors: bool,
        update_hash: bool,
        _internal: Optional[list],
    ) -> bool:
        """Perform the plugin registry reload - the caller must hold the loading lock."""
        # Mark the start of a new load cycle *before* any plugins are unloaded
        self.reload_count += 1

        # Reset the loading error state
        if clear_errors:
            self.errors = {}

        try:
            plugin_on_startup = get_global_setting(
                'PLUGIN_ON_STARTUP', create=False, cache=False
            )
        except Exception:
            plugin_on_startup = False

        try:
            logger.info(
                'Plugin Registry: Reloading plugins - Force: %s, Full: %s, Collect: %s',
                force_reload,
                full_reload,
                collect,
            )

            # If we are in a container environment, reload the entire plugins file
            if collect:
                logger.info('Collecting plugins')

                if plugin_on_startup and not settings.PLUGINS_INSTALL_DISABLED:
                    self.install_plugin_file()

                self.plugin_modules = self.collect_plugins()

            self.plugins_loaded = False
            self._unload_plugins(force_reload=force_reload)
            self.plugins_loaded = True
            self._load_plugins(full_reload=full_reload, _internal=_internal)

            if update_hash:
                self.update_plugin_hash()
            else:
                self.registry_hash = self.calculate_plugin_hash()

            logger.info('Plugin Registry: Loaded %s plugins', len(self.plugins))

            # Ensure that each loaded plugin has a valid configuration object in the database; skip if setup is initializing
            for plugin in (
                self.plugins.values() if not settings.SETUP_INITIALIZING else []
            ):
                if config := self.get_plugin_config(plugin.slug):
                    # Ensure mandatory plugins are marked as active
                    if config.is_mandatory() and not config.active:
                        config.active = True

                        try:
                            config.save(no_reload=True)
                        except (OperationalError, ProgrammingError):
                            # Database is not ready, cannot save config
                            logger.warning(
                                "Database not ready - cannot set mandatory flag for plugin '%s'",
                                plugin.slug,
                            )

        except Exception as e:
            logger.exception('Unexpected error during plugin reload: %s', e)
            log_error('reload_plugins', scope='plugins')
            return False

        return True

    def plugin_dirs(self) -> list[str]:
        """Construct a list of directories from where plugins can be loaded."""
        # Builtin plugins are *always* loaded
        dirs = ['plugin.builtin']

        if settings.PLUGINS_ENABLED:
            # Any 'external' plugins are only loaded if PLUGINS_ENABLED is set to True

            if settings.TESTING or settings.DEBUG:
                # If in TEST or DEBUG mode, load plugins from the 'samples' directory
                dirs.append('plugin.samples')

            if settings.TESTING:
                dirs.append('plugin.testing')

            if settings.TESTING:
                custom_dirs = os.getenv('INVENTREE_PLUGIN_TEST_DIR', None)
            else:  # pragma: no cover
                custom_dirs = get_plugin_dir()

                # Load from user specified directories (unless in testing mode)
                dirs.append('plugins')

            if custom_dirs is not None:
                # Allow multiple plugin directories to be specified
                for pd_text in custom_dirs.split(','):
                    pd = Path(pd_text.strip()).absolute()

                    # Attempt to create the directory if it does not already exist
                    if not pd.exists():
                        try:
                            pd.mkdir(exist_ok=True)
                        except Exception as e:  # pragma: no cover
                            logger.exception(
                                "Could not create plugin directory '%s'", pd
                            )
                            log_registry_error(e, 'plugin_dirs')
                            continue

                    # Ensure the directory has an __init__.py file
                    init_filename = pd.joinpath('__init__.py')

                    if not init_filename.exists():
                        try:
                            init_filename.write_text('# InvenTree plugin directory\n')
                        except Exception:  # pragma: no cover
                            logger.exception(
                                "Could not create file '%s'", init_filename
                            )
                            log_error('plugin_dirs', scope='plugins')
                            continue

                    # By this point, we have confirmed that the directory at least exists
                    if pd.exists() and pd.is_dir():
                        # Convert to python dot-path
                        if pd.is_relative_to(settings.BASE_DIR):
                            pd_path = '.'.join(pd.relative_to(settings.BASE_DIR).parts)
                        else:
                            pd_path = str(pd)

                        # Add path
                        dirs.append(pd_path)
                        logger.info("Added plugin directory: '%s' as '%s'", pd, pd_path)

        return dirs

    def collect_plugins(self):
        """Collect plugins from all possible ways of loading. Returned as list."""
        collected_plugins = []

        # Collect plugins from paths
        for plugin_dir in self.plugin_dirs():
            logger.debug("Loading plugins from directory '%s'", plugin_dir)

            parent_path = None
            parent_obj = Path(plugin_dir)

            # If a "path" is provided, some special handling is required
            if parent_obj.name is not plugin_dir and len(parent_obj.parts) > 1:
                # Ensure PosixPath object is converted to a string, before passing to get_plugins
                parent_path = str(parent_obj.parent)
                plugin_dir = parent_obj.name

            # Gather Modules
            if parent_path:
                loader = SourceFileLoader(
                    plugin_dir, str(parent_obj.joinpath('__init__.py'))
                )
                spec = importlib.util.spec_from_loader(plugin_dir, loader)
                if spec is None:
                    continue
                raw_module = importlib.util.module_from_spec(spec)
                loader.exec_module(raw_module)
            else:
                raw_module = importlib.import_module(plugin_dir)

            modules = get_plugins(raw_module, InvenTreePlugin, path=parent_path)

            for item in modules or []:
                collected_plugins.append(item)

        # From this point any plugins are considered "external" and only loaded if plugins are explicitly enabled
        if settings.PLUGINS_ENABLED:
            # Check if not running in testing mode and apps should be loaded from hooks
            if (not settings.PLUGIN_TESTING) or (
                settings.PLUGIN_TESTING and settings.PLUGIN_TESTING_SETUP
            ):
                entries = list(get_entrypoints())

                # Discard any previously imported plugin code, so that the
                # current on-disk version is imported below
                self._purge_plugin_modules(entries)

                # Collect plugins from setup entry points
                for entry in entries:
                    logger.debug(
                        "Loading plugin '%s' from module '%s'", entry.name, entry.module
                    )

                    try:
                        plugin = entry.load()
                        plugin.is_package = True
                        plugin.package_name = getattr(entry.dist, 'name', None)
                        plugin._get_package_metadata()
                        collected_plugins.append(plugin)
                    except Exception as error:  # pragma: no cover
                        handle_error(error, do_raise=False, log_name='discovery')

        # Log collected plugins
        logger.info('Collected %s plugins', len(collected_plugins))
        logger.debug(', '.join([a.__module__ for a in collected_plugins]))

        return collected_plugins

    def _purge_plugin_modules(self, entries) -> None:
        """Remove the modules of package plugins from sys.modules.

        When a plugin package is updated on disk (e.g. via pip), this process
        still holds the previously imported modules. Reloading only the module
        which defines the plugin class is not sufficient, as the rest of the
        package (e.g. the parent __init__.py, or any sibling modules) would
        remain stale. Instead, the entire top-level package is discarded,
        so that the next import loads the current code from disk.

        This must happen in every process (web and background worker) on
        reload, otherwise processes report different plugin versions and
        the registry hash never settles.

        Args:
            entries: Plugin entry points to purge the packages for
        """
        base_dir = Path(settings.BASE_DIR).resolve()
        packages = set()

        for entry in entries:
            if package := entry.module.split('.')[0]:
                packages.add(package)

        for package in packages:
            # Never purge InvenTree's own modules
            module = sys.modules.get(package)
            module_file = getattr(module, '__file__', None)

            if module_file and Path(module_file).resolve().is_relative_to(base_dir):
                continue

            for name in [
                name
                for name in list(sys.modules)
                if name == package or name.startswith(f'{package}.')
            ]:
                del sys.modules[name]

        importlib.invalidate_caches()

    def discover_mixins(self):
        """Discover all mixins from plugins and register them."""
        collected_mixins = {}

        for plg in self.plugins.values():
            collected_mixins.update(plg.get_registered_mixins())

        self.mixin_modules = collected_mixins

    def install_plugin_file(self):
        """Make sure all plugins are installed in the current environment.

        - The hash is only persisted *after* a successful install
        - Store the hash into the database
        - Also store the hash as a local marker file in the current environment

        """
        from .installer import (
            get_env_plugin_hash,
            install_plugins_file,
            plugins_file_hash,
            set_env_plugin_hash,
        )

        file_hash = plugins_file_hash()

        if file_hash is None:
            return

        def already_satisfied() -> bool:
            """True only if the database *and* this environment agree it's installed."""
            current_hash = get_global_setting(
                '_PLUGIN_FILE_HASH', '', create=False, cache=False
            )
            return current_hash == file_hash and get_env_plugin_hash() == file_hash

        if already_satisfied():
            return

        if not try_acquire_lease('_PLUGIN_FILE_HASH'):
            return

        try:
            # Re-check under the lease: another process may have already
            # installed this exact change while we were waiting to acquire it
            if already_satisfied():
                return

            if install_plugins_file() is not False:
                set_global_setting('_PLUGIN_FILE_HASH', file_hash)
                set_env_plugin_hash(file_hash)
        finally:
            release_lease('_PLUGIN_FILE_HASH')

    # endregion

    # region general internal loading / activating / deactivating / unloading
    def _init_plugin(self, plugin, configs: dict):
        """Initialise a single plugin.

        Args:
            plugin: Plugin module
            configs: Plugin configuration dictionary
            force_reload (bool, optional): Force reload of plugin. Defaults to False.
        """
        from InvenTree import version

        def safe_reference(plugin, key: str, active: bool = True):
            """Safe reference to plugin dicts."""
            if active:
                self.plugins[key] = plugin
            else:
                # Deactivate plugin in db (if currently set as active)
                if (
                    not settings.PLUGIN_TESTING and plugin.db and plugin.db.active
                ):  # pragma: no cover
                    plugin.db.active = False
                    plugin.db.save(no_reload=True)
                self.plugins_inactive[key] = plugin.db
            self.plugins_full[key] = plugin

        # These checks only use attributes - never use plugin supplied functions -> that would lead to arbitrary code execution!!
        plg_name = plugin.NAME
        plg_key = slugify(
            plugin.SLUG if getattr(plugin, 'SLUG', None) else plg_name
        )  # keys are slugs!

        logger.info("Loading plugin '%s'", plg_key)

        if plg_key in configs:
            plg_db = configs[plg_key]

            # Handle edge case where PluginConfig has been created without a valid name
            if plg_name and plg_db and plg_db.name != plg_name:
                plg_db.name = plg_name
                plg_db.save()
        else:
            plg_db = self.get_plugin_config(plg_key, plg_name)

        plugin.db = plg_db

        package_name = None

        # Extract plugin package name
        if getattr(plugin, 'is_package', False):
            package_name = getattr(plugin, 'package_name', None)

        # Auto-enable default builtin plugins
        if plg_db and plg_db.is_mandatory() and not plg_db.active:
            plg_db.active = True
            plg_db.save()

        # Save the package_name attribute to the plugin
        if plg_db and plg_db.package_name != package_name:
            plg_db.package_name = package_name
            plg_db.save()

        # Check if this plugin is considered 'mandatory'
        mandatory = (
            plg_key in self.MANDATORY_PLUGINS or plg_key in settings.PLUGINS_MANDATORY
        )

        # Determine if this plugin should be loaded:
        # - If PLUGIN_TESTING is enabled
        # - If this is a 'mandatory' plugin
        # - If this plugin has been explicitly enabled by the user
        if settings.PLUGIN_TESTING or mandatory or (plg_db and plg_db.active):
            # Initialize package - we can be sure that an admin has activated the plugin
            logger.debug('Loading plugin `%s`', plg_name)

            # Note: Package plugins are re-imported from disk when collected
            # (see _purge_plugin_modules), so no module reload is required here

            try:
                t_start = time.time()
                plg_i: InvenTreePlugin = plugin()
                dt = time.time() - t_start
                logger.debug('Loaded plugin `%s` in %.3fs', plg_name, dt)

                if mandatory and plg_db and not plg_db.active:  # pragma: no cover
                    # If this is a mandatory plugin, ensure it is marked as active
                    logger.info(
                        'Plugin `%s` is a mandatory plugin - activating', plg_name
                    )
                    plg_db.active = True
                    plg_db.save()

            except ModuleNotFoundError as e:
                raise e
            except Exception as error:
                handle_error(
                    error, log_name=f'{plg_name}:init_plugin'
                )  # log error and raise it -> disable plugin

                logger.warning('Plugin `%s` could not be loaded', plg_name)

            # Safe extra attributes
            plg_i.is_package = getattr(plg_i, 'is_package', False)

            plg_i.pk = plg_db.pk if plg_db else None
            plg_i.db = plg_db

            # Run version check for plugin
            if (plg_i.MIN_VERSION or plg_i.MAX_VERSION) and not plg_i.check_version():
                # Disable plugin
                safe_reference(plugin=plg_i, key=plg_key, active=False)

                p = plg_name
                v = version.inventreeVersion()
                _msg = _(
                    f"Plugin '{p}' is not compatible with the current InvenTree version {v}"
                )
                if v := plg_i.MIN_VERSION:
                    _msg += _(f'Plugin requires at least version {v}')  # ty:ignore[unsupported-operator]
                if v := plg_i.MAX_VERSION:
                    _msg += _(f'Plugin requires at most version {v}')  # ty:ignore[unsupported-operator]
                # Log to error stack
                log_registry_error(_msg, reference=f'{p}:init_plugin')
            else:
                safe_reference(plugin=plg_i, key=plg_key)
        else:  # pragma: no cover
            safe_reference(plugin=plugin, key=plg_key, active=False)

    def _init_plugins(self):
        """Initialise all found plugins.

        Args:
            disabled (str, optional): Loading path of disabled app. Defaults to None.

        Raises:
            error: IntegrationPluginError
        """
        # Imports need to be in this level to prevent early db model imports
        from plugin.models import PluginConfig

        logger.debug('Starting plugin initialization')

        # Fetch and cache list of existing plugin configuration instances
        plugin_configs = {cfg.key: cfg for cfg in PluginConfig.objects.all()}

        # Initialize plugins
        for plg in self.plugin_modules:
            # Attempt to load each individual plugin
            attempts = settings.PLUGIN_RETRY

            while attempts > 0:
                attempts -= 1

                try:
                    self._init_plugin(plg, plugin_configs)
                    break
                except Exception as error:
                    # Handle the error, log it and try again
                    if attempts == 0:
                        # Record the error, but do not let it propagate - a single
                        # broken plugin (e.g. the 'broken_sample' test fixture, or
                        # any plugin that fails to initialize for real) must not
                        # prevent every other plugin queued after it in
                        # self.plugin_modules from being loaded
                        handle_error(error, log_name='init_plugins', do_raise=False)

                        logger.exception(
                            '[PLUGIN] Encountered an error with %s:\n%s',
                            getattr(error, 'path', None),
                            error,
                        )

        logger.debug('Finished plugin initialization')

    def __get_mixin_order(self):
        """Returns a list of mixin classes, in the order that they should be activated."""
        # Preset list of mixins
        order = self.DEFAULT_MIXIN_ORDER

        # Append mixins that are not defined in the default list
        order += [
            m.get('cls')
            for m in self.mixin_modules.values()
            if m.get('cls') not in order
        ]

        # Final list of mixins
        return order

    def _activate_plugins(
        self,
        force_reload=False,
        full_reload: bool = False,
        _internal: Optional[list] = None,
    ):
        """Run activation functions for all plugins.

        Args:
            force_reload (bool, optional): Also reload base apps. Defaults to False.
            full_reload (bool, optional): Reload everything - including plugin mechanism. Defaults to False.
        """
        # Collect mixins
        self.discover_mixins()

        # Activate integrations
        plugins = self.plugins.items()
        logger.info('Found %s active plugins', len(plugins))

        for mixin in self.__get_mixin_order():
            if hasattr(mixin, '_activate_mixin'):
                mixin._activate_mixin(
                    self,
                    plugins,
                    force_reload=force_reload,
                    full_reload=full_reload,
                    _internal=_internal,
                )

        logger.debug('Done activating')

    def _deactivate_plugins(self, force_reload: bool = False):
        """Run deactivation functions for all plugins.

        Args:
            force_reload (bool, optional): Also reload base apps. Defaults to False.
        """
        for mixin in reversed(self.__get_mixin_order()):
            if hasattr(mixin, '_deactivate_mixin'):
                mixin._deactivate_mixin(self, force_reload=force_reload)

        logger.debug('Finished deactivating plugins')

    # endregion

    # region mixin specific loading ...
    def _try_reload(self, cmd, *args, **kwargs):
        """Wrapper to try reloading the apps.

        Throws an custom error that gets handled by the loading function.
        """
        try:
            cmd(*args, **kwargs)
            return True, []
        except Exception as error:  # pragma: no cover
            handle_error(error, do_raise=False)

    def _reload_apps(
        self,
        force_reload: bool = False,
        full_reload: bool = False,
        _internal: Optional[list] = None,
    ):
        """Internal: reload apps using django internal functions.

        Args:
            force_reload (bool, optional): Also reload base apps. Defaults to False.
            full_reload (bool, optional): Reload everything - including plugin mechanism. Defaults to False.
            _internal (list, optional): Internal use only (for testing). Defaults to None.
        """
        loadable_apps = settings.INSTALLED_APPS
        if _internal:
            loadable_apps += _internal

        if force_reload:
            # we can not use the built in functions as we need to brute force the registry
            apps.app_configs = OrderedDict()
            apps.apps_ready = apps.models_ready = apps.loading = apps.ready = False
            apps.clear_cache()
            reloaded = self._try_reload(apps.populate, loadable_apps)
        elif self._loaded_apps is not None and self._loaded_apps == list(loadable_apps):
            # The set of installed apps has not changed (e.g. no AppMixin plugins were added or removed).
            # Re-populating the app registry would briefly mark it as "not ready" for the whole process,
            # causing requests handled concurrently in other threads to fail with AppRegistryNotReady.
            reloaded = None
            logger.debug('Installed apps unchanged - skipping app registry reload')
        else:
            reloaded = self._try_reload(apps.set_installed_apps, loadable_apps)

        if reloaded:
            self._loaded_apps = list(loadable_apps)

        # Django only expires model _meta caches in clear_cache() when the registry
        # is ready - which it is not during the (re)population above. Expire them now,
        # so that existing models pick up reverse relations from newly loaded plugin
        # models (e.g. a plugin model with a ForeignKey to a core model).
        apps.clear_cache()

        clear_model_features_cache()

    def _clean_installed_apps(self):
        for plugin in self.installed_apps:
            if plugin in settings.INSTALLED_APPS:
                settings.INSTALLED_APPS.remove(plugin)

        self.installed_apps = []

    def _clean_registry(self):
        """Remove all plugins from registry."""
        self.plugins: dict[str, InvenTreePlugin] = {}
        self.plugins_inactive: dict[str, InvenTreePlugin] = {}
        self.plugins_full: dict[str, InvenTreePlugin] = {}

    def _update_urls(self):
        """Due to the order in which plugins are loaded, the patterns in urls.py may be out of date.

        This function updates the patterns in urls.py to ensure that the correct patterns are loaded,
        and then refreshes the django url cache.

        Note that we also have to refresh the admin site URLS,
        as any custom AppMixin plugins require admin integration
        """
        from InvenTree.urls import urlpatterns
        from plugin.urls import get_plugin_urls, get_wellknown_urls

        for index, url in enumerate(urlpatterns):
            app_name = getattr(url, 'app_name', None)

            admin_url = settings.INVENTREE_ADMIN_URL

            if app_name == 'admin':
                urlpatterns[index] = path(
                    f'{admin_url}/', admin.site.urls, name='inventree-admin'
                )

            if app_name == 'plugin':
                urlpatterns[index] = get_plugin_urls()

            if app_name == 'well-known':
                urlpatterns[index] = get_wellknown_urls()

        # Refresh the URL cache
        clear_url_caches()

    # endregion

    # region plugin registry hash calculations
    def update_plugin_hash(self):
        """When the state of the plugin registry changes, update the hash."""
        self.registry_hash = self.calculate_plugin_hash()

        try:
            old_hash = get_global_setting(
                '_PLUGIN_REGISTRY_HASH', '', create=False, cache=False
            )
        except Exception:
            old_hash = ''

        if old_hash != self.registry_hash:
            try:
                logger.info('Updating plugin registry hash: %s', self.registry_hash)

                set_global_setting(
                    '_PLUGIN_REGISTRY_HASH', self.registry_hash, change_user=None
                )
            except (OperationalError, ProgrammingError):
                # Exception if the database has not been migrated yet, or is not ready
                pass
            except Exception as exc:
                # Some other exception, we want to know about it
                logger.exception('Failed to update plugin registry hash: %s', exc)

    def plugin_settings_keys(self):
        """A list of keys which are used to store plugin settings."""
        return [
            'ENABLE_PLUGINS_APP',
            'ENABLE_PLUGINS_EVENTS',
            'ENABLE_PLUGINS_INTERFACE',
            'ENABLE_PLUGINS_SCHEDULE',
            'ENABLE_PLUGINS_URL',
            'ENABLE_PLUGINS_MAILS',
            'ENABLE_PLUGINS_WEBHOOK',
        ]

    def calculate_plugin_hash(self):
        """Calculate a 'hash' value for the current registry.

        This is used to detect changes in the plugin registry,
        and to inform other processes that the plugin registry has changed
        """
        from hashlib import md5

        data = md5()

        # Pre-fetch (and cache) the PluginConfig objects, to avoid hitting the
        # database once per plugin below
        configs = self.get_plugin_configs() or {}

        # Hash for all loaded plugins
        # Note: Sort by slug, so the hash is independent of discovery order.
        # Different processes can discover the same plugins in a different
        # order, and the hash must represent the registry *state*, not the
        # iteration order of any particular process.
        for slug, plug in sorted(self.plugins.items(), key=lambda item: item[0]):
            data.update(str(slug).encode())
            data.update(str(plug.name).encode())
            data.update(str(plug.version).encode())

            config = configs.get(slug) or self.get_plugin_config(slug)
            active = config.is_active() if config else False
            data.update(str(active).encode())

        for k in self.plugin_settings_keys():
            try:
                val = get_global_setting(k, create=False)
                msg = f'{k}-{val}'

                data.update(msg.encode())
            except Exception:
                pass

        return str(data.hexdigest())

    @registry_entrypoint(default_value=False, check_reload=False)
    def check_reload(self):
        """Determine if the registry needs to be reloaded.

        Returns True if the registry has changed and was reloaded.
        """
        if settings.TESTING and not settings.PLUGIN_TESTING_RELOAD:
            # Skip if running during unit testing
            return False

        if not InvenTree.ready.canAppAccessDatabase(
            allow_shell=True, allow_test=settings.PLUGIN_TESTING_RELOAD
        ):
            # Skip check if database cannot be accessed
            return False

        if InvenTree.cache.get_session_cache('plugin_registry_checked'):
            # Return early if the registry has already been checked (for this request)
            return False

        InvenTree.cache.set_session_cache('plugin_registry_checked', True)

        logger.debug('Checking plugin registry hash')

        # If not already cached, calculate the hash
        if not self.registry_hash:
            self.registry_hash = self.calculate_plugin_hash()

        try:
            reg_hash = get_global_setting('_PLUGIN_REGISTRY_HASH', '', create=False)
        except Exception as exc:
            logger.exception('Failed to retrieve plugin registry hash: %s', exc)
            return False

        if not reg_hash or reg_hash == self.registry_hash:
            return False

        if (
            reg_hash == self.mismatch_hash
            and self.mismatch_count >= self.MAX_MISMATCH_RELOADS
        ):
            # This process has already failed to reproduce this registry state
            # (and the error has been reported) - do not keep reloading
            return False

        # A mismatch was observed - acquire a short-lived lease before reloading
        if not try_acquire_lease('_PLUGIN_REGISTRY_HASH'):
            return False

        try:
            # Re-check under the lease: another process may have already reloaded
            # and updated the hash while we were waiting to acquire it
            reg_hash = get_global_setting(
                '_PLUGIN_REGISTRY_HASH', '', create=False, cache=False
            )

            if not reg_hash or reg_hash == self.registry_hash:
                return False

            logger.info('Plugin registry hash has changed - reloading')

            # Note: The hash is *not* published here - this process is following
            # a change made elsewhere. If it published a different hash, other
            # processes would reload again in turn, resulting in a reload loop.
            if not self.reload_plugins(
                full_reload=True, force_reload=True, collect=True, update_hash=False
            ):
                return False

            # Re-read the hash, in case another process changed the registry state
            # while this process was reloading
            reg_hash = get_global_setting(
                '_PLUGIN_REGISTRY_HASH', '', create=False, cache=False
            )

            self.check_registry_mismatch(reg_hash)
            return True
        finally:
            release_lease('_PLUGIN_REGISTRY_HASH')

    def check_registry_mismatch(self, reg_hash: str) -> None:
        """Check that this process reproduced the registry state published by another process.

        If, after reloading, the local registry hash still does not match the hash
        stored in the database, this process loaded a different set of plugins
        (or plugin versions) to the process which published the hash.
        Left unchecked, this results in an endless plugin reload loop.

        A single mismatch can be caused by a concurrent change, so the reload is
        retried. If the mismatch persists, the error is reported to the system
        administrator, and this process stops reloading for that hash.

        Args:
            reg_hash: The registry hash currently stored in the database
        """
        if not reg_hash or reg_hash == self.registry_hash:
            # Registry state matches - reset mismatch tracking
            self.mismatch_hash = None
            self.mismatch_count = 0
            return

        if reg_hash == self.mismatch_hash:
            self.mismatch_count += 1
        else:
            self.mismatch_hash = reg_hash
            self.mismatch_count = 1

        logger.warning(
            'Plugin registry hash mismatch after reload (attempt %s): expected %s, found %s',
            self.mismatch_count,
            reg_hash,
            self.registry_hash,
        )

        if self.mismatch_count < self.MAX_MISMATCH_RELOADS:
            return

        process = (
            'background worker' if InvenTree.ready.isInWorkerThread() else 'server'
        )

        plugins = '\n'.join(
            f'- {slug}: {plugin.version}'
            for slug, plugin in sorted(self.plugins.items(), key=lambda item: item[0])
        )

        log_error(
            'check_reload',
            scope='plugins',
            error_name='Plugin Registry Mismatch',
            error_info=(
                f'INVE-E20: The plugin registry in this {process} process (pid {os.getpid()}) '
                'does not match the plugin registry of other InvenTree processes. '
                'Plugins may be out of sync between processes - '
                'restart all InvenTree server and background worker processes.'
            ),
            error_data=(
                f'Expected registry hash: {reg_hash}\n'
                f'Local registry hash: {self.registry_hash}\n\n'
                f'Loaded plugins:\n{plugins}'
            ),
        )

    # endregion


registry: PluginsRegistry = PluginsRegistry()


def call_plugin_function(plugin_name: str, function_name: str, *args, **kwargs):
    """Global helper function to call a specific member function of a plugin."""
    return registry.call_plugin_function(plugin_name, function_name, *args, **kwargs)
