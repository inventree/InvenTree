"""Django settings for InvenTree project.

In practice the settings in this file should not be adjusted,
instead settings can be configured in the config.yaml file
located in the top level project directory.

This allows implementation configuration to be hidden from source control,
as well as separate configuration parameters from the more complex
database setup in this file.
"""

import logging
import os
import sys
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import django.conf.locale
import django.core.exceptions
from django.core.validators import URLValidator
from django.http import Http404, HttpResponseGone

import structlog
from corsheaders.defaults import default_headers as default_cors_headers

import InvenTree.backup
from InvenTree.cache import get_cache_config, is_global_cache_enabled
from InvenTree.config import (
    ensure_middleware,
    ensure_removed,
    get_auth_methods,
    get_boolean_setting,
    get_oidc_private_key,
    get_setting,
)
from InvenTree.ready import isInMainThread, isInServerThread, isRunningBackup
from InvenTree.sentry import default_sentry_dsn, init_sentry
from InvenTree.tracing import ensure_otel_middleware
from InvenTree.validators import invalid_site_url_hint
from InvenTree.version import checkMinPythonVersion, inventreeCommitHash
from users.oauth2_scopes import oauth2_scopes

from . import config
from .setting import (
    db_backend,
    ldap,
    locales,
    markdown,
    spectacular,
    storages,
    tracing,
    worker,
)

try:
    import django_stubs_ext

    django_stubs_ext.monkeypatch()  # pragma: no cover
except ImportError:  # pragma: no cover
    pass

checkMinPythonVersion()

INVENTREE_BASE_URL = 'https://inventree.org'
INVENTREE_NEWS_URL = f'{INVENTREE_BASE_URL}/news/feed.atom'

# Determine if we are running in "test" mode e.g. "manage.py test"
TESTING = (
    'test' in sys.argv
    or 'TESTING' in os.environ
    or any('pytest' in arg for arg in sys.argv)
)

if TESTING:
    # Use a weaker password hasher for testing (improves testing speed)
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

    # Enable slow-test-runner
    TEST_RUNNER = 'django_slowtests.testrunner.DiscoverSlowestTestsRunner'
    NUM_SLOW_TESTS = 25


# Are environment variables manipulated by tests? Needs to be set by testing code
TESTING_ENV = False
# Are we bypassing exceptions?
TESTING_BYPASS_MAILCHECK = False  # Bypass email disablement for tests

# New requirement for django 3.2+
DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'

# Build paths inside the project like this: BASE_DIR.joinpath(...)
BASE_DIR = config.get_base_dir()

# Load configuration data
CONFIG = config.load_config_data(set_cache=True)
config.load_version_file()

# Default action is to run the system in Debug mode
# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = get_boolean_setting('INVENTREE_DEBUG', 'debug', False)

# Internal flag to determine if we are running in docker mode
DOCKER = get_boolean_setting('INVENTREE_DOCKER', default_value=False)

AUTO_UPDATE = get_boolean_setting('INVENTREE_AUTO_UPDATE', 'auto_update', False)

# Configure logging settings
LOG_LEVEL = get_setting('INVENTREE_LOG_LEVEL', 'log_level', 'WARNING')
JSON_LOG = get_boolean_setting('INVENTREE_JSON_LOG', 'json_log', False)
WRITE_LOG = get_boolean_setting('INVENTREE_WRITE_LOG', 'write_log', False)
CONSOLE_LOG = get_boolean_setting('INVENTREE_CONSOLE_LOG', 'console_log', True)

# Ensure all log records have the same shape
LOG_FOREIGN_PRE_CHAIN = [
    structlog.processors.TimeStamper(fmt='iso'),
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
]
LOG_JSON_PROCESSORS = [
    structlog.stdlib.ProcessorFormatter.remove_processors_meta,
    structlog.processors.format_exc_info,
    structlog.processors.JSONRenderer(),
]

if JSON_LOG:
    # startup logging
    _early_log_handler = logging.StreamHandler()
    _early_log_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processors=LOG_JSON_PROCESSORS, foreign_pre_chain=LOG_FOREIGN_PRE_CHAIN
        )
    )
    logging.basicConfig(level=LOG_LEVEL, handlers=[_early_log_handler])
else:
    logging.basicConfig(level=LOG_LEVEL, format='%(asctime)s %(levelname)s %(message)s')

if LOG_LEVEL not in ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']:
    LOG_LEVEL = 'WARNING'  # pragma: no cover
DEFAULT_LOG_HANDLER = ['console'] if CONSOLE_LOG else []
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'require_not_maintenance_mode_503': {
            '()': 'maintenance_mode.logging.RequireNotMaintenanceMode503'
        }
    },
    'formatters': {
        'json_formatter': {
            '()': structlog.stdlib.ProcessorFormatter,
            'processors': LOG_JSON_PROCESSORS,
            'foreign_pre_chain': LOG_FOREIGN_PRE_CHAIN,
        },
        'plain_console': {
            '()': structlog.stdlib.ProcessorFormatter,
            'processor': structlog.dev.ConsoleRenderer(),
            'foreign_pre_chain': LOG_FOREIGN_PRE_CHAIN,
        },
        'key_value': {
            '()': structlog.stdlib.ProcessorFormatter,
            'processor': structlog.processors.KeyValueRenderer(
                key_order=['timestamp', 'level', 'event', 'logger']
            ),
            'foreign_pre_chain': LOG_FOREIGN_PRE_CHAIN,
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'json_formatter' if JSON_LOG else 'plain_console',
        }
    }
    if CONSOLE_LOG
    else {},
    'root': {'handlers': DEFAULT_LOG_HANDLER, 'level': LOG_LEVEL},
    'loggers': {
        'django_structlog': {'level': LOG_LEVEL},
        'inventree': {'level': LOG_LEVEL},
    },
}


# Add handlers
if WRITE_LOG and JSON_LOG:  # pragma: no cover
    LOGGING['handlers']['log_file'] = {
        'class': 'logging.handlers.WatchedFileHandler',
        'filename': str(BASE_DIR.joinpath('logs.json')),
        'formatter': 'json_formatter',
    }
    DEFAULT_LOG_HANDLER.append('log_file')
elif WRITE_LOG:  # pragma: no cover
    LOGGING['handlers']['log_file'] = {
        'class': 'logging.handlers.WatchedFileHandler',
        'filename': str(BASE_DIR.joinpath('logs.log')),
        'formatter': 'key_value',
    }
    DEFAULT_LOG_HANDLER.append('log_file')

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.filter_by_level,
        structlog.processors.TimeStamper(fmt='iso'),
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
    ],
    logger_factory=structlog.stdlib.LoggerFactory(),
    cache_logger_on_first_use=True,
)
# Optionally add database-level logging
if get_setting('INVENTREE_DB_LOGGING', 'db_logging', False):  # pragma: no cover
    LOGGING['loggers'] = {'django.db.backends': {'level': LOG_LEVEL or 'DEBUG'}}

# Get a logger instance for this setup file
logger = structlog.getLogger('inventree')

# Load SECRET_KEY
SECRET_KEY = config.get_secret_key()

# The filesystem location for served static files
STATIC_ROOT = config.get_static_dir()

# The filesystem location for uploaded media files
MEDIA_ROOT = config.get_media_dir()

# Needed for the parts importer, directly impacts the maximum parts that can be uploaded
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10000

# Web URL endpoint for served static files
STATIC_URL = '/static/'

# Web URL endpoint for served media files
MEDIA_URL = '/media/'

# Are plugins enabled?
PLUGINS_ENABLED = get_boolean_setting(
    'INVENTREE_PLUGINS_ENABLED', 'plugins_enabled', False
)

PLUGINS_MANDATORY = get_setting(
    'INVENTREE_PLUGINS_MANDATORY', 'plugins_mandatory', typecast=list, default_value=[]
)

if PLUGINS_MANDATORY:
    logger.info('Mandatory plugins: %s', PLUGINS_MANDATORY)

PLUGINS_INSTALL_DISABLED = get_boolean_setting(
    'INVENTREE_PLUGIN_NOINSTALL', 'plugin_noinstall', False
)

if not PLUGINS_ENABLED:
    PLUGINS_INSTALL_DISABLED = (
        True  # If plugins are disabled, also disable installation
    )

PLUGIN_FILE = config.get_plugin_file()

# Plugin test settings
PLUGIN_TESTING = get_setting(
    'INVENTREE_PLUGIN_TESTING', 'PLUGIN_TESTING', TESTING
)  # Are plugins being tested?

PLUGIN_TESTING_SETUP = get_setting(
    'INVENTREE_PLUGIN_TESTING_SETUP', 'PLUGIN_TESTING_SETUP', False
)  # Load plugins from setup hooks in testing?

PLUGIN_TESTING_EVENTS = False  # Flag if events are tested right now
PLUGIN_TESTING_EVENTS_ASYNC = False  # Flag if events are tested asynchronously
PLUGIN_TESTING_RELOAD = False  # Flag if plugin reloading is in testing (check_reload)
SETUP_INITIALIZING = os.environ.get('SETUP_INITIALIZING', '0') == '1'

# Plugin development settings
PLUGIN_DEV_SLUG = get_setting('INVENTREE_PLUGIN_DEV_SLUG', 'plugin_dev.slug')

PLUGIN_DEV_HOST = get_setting(
    'INVENTREE_PLUGIN_DEV_HOST', 'plugin_dev.host', 'http://localhost:5174'
)  # Host for the plugin development server

PLUGIN_RETRY = get_setting(
    'INVENTREE_PLUGIN_RETRY', 'PLUGIN_RETRY', 3, typecast=int
)  # How often should plugin loading be tried?

STATICFILES_DIRS = []

# Append directory for compiled react files if debug server is running
if DEBUG and 'collectstatic' not in sys.argv:
    web_dir = BASE_DIR.joinpath('..', 'web', 'static').absolute()
    if web_dir.exists():
        STATICFILES_DIRS.append(web_dir)

    # Append directory for sample plugin static content (if in debug mode)
    if PLUGINS_ENABLED:
        logger.info('Adding plugin sample static content')
        STATICFILES_DIRS.append(BASE_DIR.joinpath('plugin', 'samples', 'static'))

# Database backup options
# Ref: https://archmonger.github.io/django-dbbackup/latest/configuration/

# For core backup functionality, refer to the STORAGES["dbbackup"] entry (below)

DBBACKUP_DATE_FORMAT = InvenTree.backup.backup_date_format()
DBBACKUP_FILENAME_TEMPLATE = InvenTree.backup.backup_filename_template()
DBBACKUP_MEDIA_FILENAME_TEMPLATE = InvenTree.backup.backup_media_filename_template()

# How many backup files to keep
DBBACKUP_CLEANUP_KEEP = InvenTree.backup.backup_keep_count()

DBBACKUP_GPG_RECIPIENT = InvenTree.backup.backup_gpg_recipient()

DBBACKUP_SEND_EMAIL = InvenTree.backup.backup_email_on_error()
DBBACKUP_EMAIL_SUBJECT_PREFIX = InvenTree.backup.backup_email_prefix()

DBBACKUP_CONNECTORS = {'default': InvenTree.backup.get_backup_connector_options()}

DBBACKUP_BACKUP_METADATA_SETTER = InvenTree.backup.metadata_set
DBBACKUP_RESTORE_METADATA_VALIDATOR = InvenTree.backup.validate_restore

# Data storage options
DBBACKUP_STORAGE_CONFIG = {
    'BACKEND': InvenTree.backup.get_backup_storage_backend(),
    'OPTIONS': InvenTree.backup.get_backup_storage_options(),
}

# This can also be overridden with a command line flag --restore-allow-newer-version when running the restore command
BACKUP_RESTORE_ALLOW_NEWER_VERSION = get_boolean_setting(
    'INVENTREE_BACKUP_RESTORE_ALLOW_NEWER_VERSION',
    'backup_restore_allow_newer_version',
    False,
)

# Enable django admin interface?
INVENTREE_ADMIN_ENABLED = get_boolean_setting(
    'INVENTREE_ADMIN_ENABLED', config_key='admin_enabled', default_value=True
)

# Base URL for admin pages (default="admin")
INVENTREE_ADMIN_URL = get_setting(
    'INVENTREE_ADMIN_URL', config_key='admin_url', default_value='admin'
)

INSTALLED_APPS = [
    # Admin site integration
    'django.contrib.admin',
    'django.contrib.admindocs',
    # InvenTree apps
    'build.apps.BuildConfig',
    'common.apps.CommonConfig',
    'plugin.apps.PluginAppConfig',  # Plugin app runs before all apps that depend on the isPluginRegistryLoaded function
    'company.apps.CompanyConfig',
    'order.apps.OrderConfig',
    'part.apps.PartConfig',
    'report.apps.ReportConfig',
    'scim.apps.ScimConfig',
    'stock.apps.StockConfig',
    'users.apps.UsersConfig',
    'machine.apps.MachineConfig',
    'data_exporter.apps.DataExporterConfig',
    'importer.apps.ImporterConfig',
    'pricing.apps.PricingConfig',
    'web',
    'generic',
    'InvenTree.apps.InvenTreeConfig',  # InvenTree app runs last
    # Core django modules
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.humanize',
    'whitenoise.runserver_nostatic',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    # Maintenance
    'maintenance_mode',
    # Third part add-ons
    'django_filters',  # Extended filter functionality
    'rest_framework',  # DRF (Django Rest Framework)
    'corsheaders',  # Cross-origin Resource Sharing for DRF
    'django_cleanup.apps.CleanupConfig',  # Automatically delete orphaned MEDIA files
    'mptt',  # Modified Preorder Tree Traversal
    'markdownify',  # Markdown template rendering
    'djmoney',  # django-money integration
    'djmoney.contrib.exchange',  # django-money exchange rates
    'error_report',  # Error reporting in the admin interface
    'django_q',
    'dbbackup',  # Backups - django-dbbackup
    'taggit',  # Tagging
    'flags',  # Flagging - django-flags
    'django_structlog',  # Structured logging
    'allauth',  # Base app for SSO
    'allauth.account',  # Extend user with accounts
    'allauth.headless',  # APIs for auth
    'allauth.socialaccount',  # Use 'social' providers
    'allauth.mfa',  # MFA for for allauth
    'allauth.usersessions',  # DB sessions
    'django_otp',  # OTP is needed for MFA - base package
    'django_otp.plugins.otp_totp',  # Time based OTP
    'django_otp.plugins.otp_static',  # Backup codes
    'oauth2_provider',  # OAuth2 provider and API access
    'drf_spectacular',  # API documentation
    'django_ical',  # For exporting calendars
    'django_mailbox',  # For email import
    'anymail',  # For email sending/receiving via ESPs
    'storages',
    'auditlog',  # Audit log / model change history (see 'audit' app)
    # New InvenTree apps are appended here, so that existing ContentType IDs
    # match between existing databases and freshly migrated (test) databases
    'audit.apps.AuditConfig',
]

MIDDLEWARE = CONFIG.get(
    'middleware',
    [
        'django.middleware.security.SecurityMiddleware',
        'x_forwarded_for.middleware.XForwardedForMiddleware',
        'django.contrib.sessions.middleware.SessionMiddleware',
        'allauth.usersessions.middleware.UserSessionsMiddleware',  # DB user sessions
        'django.middleware.locale.LocaleMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'corsheaders.middleware.CorsMiddleware',
        'InvenTree.middleware.NullByteMiddleware',  # Reject NUL bytes in the URL path
        'whitenoise.middleware.WhiteNoiseMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'InvenTree.middleware.InvenTreeCurrentRequestMiddleware',  # Track the current request (and user)
        'InvenTree.middleware.InvenTreeRemoteUserMiddleware',  # Remote / proxy auth
        'allauth.account.middleware.AccountMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
        'django.middleware.clickjacking.XFrameOptionsMiddleware',
        'InvenTree.middleware.AuthRequiredMiddleware',
        'InvenTree.middleware.Check2FAMiddleware',  # Check if the user should be forced to use MFA
        'maintenance_mode.middleware.MaintenanceModeMiddleware',
        'InvenTree.middleware.InvenTreeExceptionProcessor',  # Error reporting
        'InvenTree.middleware.InvenTreeRequestCacheMiddleware',  # Request caching
        'InvenTree.middleware.InvenTreeHostSettingsMiddleware',  # Ensuring correct hosting/security settings
        'django_structlog.middlewares.RequestMiddleware',  # Structured logging
        'audit.middleware.InvenTreeAuditlogMiddleware',  # Audit log context (after maintenance + request ID)
        'InvenTree.middleware.InvenTreeVersionHeaderMiddleware',
    ],
)

# The audit log middleware is required for audit entries to record the user (and request context).
# MIDDLEWARE may be overridden via the config file - ensure that it is always present
MIDDLEWARE = ensure_middleware(
    MIDDLEWARE,
    'audit.middleware.InvenTreeAuditlogMiddleware',
    after='django_structlog.middlewares.RequestMiddleware',
)

# The current request middleware is required for plugins to determine the current user
MIDDLEWARE = ensure_middleware(
    MIDDLEWARE,
    'InvenTree.middleware.InvenTreeCurrentRequestMiddleware',
    after='django.contrib.auth.middleware.AuthenticationMiddleware',
)

# OAuth2 tokens must only be handled by the API authentication class (which enforces token scopes)
# The oauth2_provider middleware would turn a token into a full (session) user login - ensure that it is never present
MIDDLEWARE = ensure_removed(
    MIDDLEWARE, 'oauth2_provider.middleware.OAuth2TokenMiddleware', 'MIDDLEWARE'
)

if TESTING:
    # WhiteNoise scans the entire STATIC_ROOT whenever the middleware chain is loaded,
    # which happens for every new test client (i.e. every test). No unit test relies on
    # static files being served via HTTP, so the middleware is not loaded during testing.
    MIDDLEWARE = [
        m for m in MIDDLEWARE if m != 'whitenoise.middleware.WhiteNoiseMiddleware'
    ]

# Audit log configuration (django-auditlog)
# Ref: https://django-auditlog.readthedocs.io/en/latest/usage.html#settings
# Note: AUDITLOG_LOGENTRY_MODEL is a swappable model, and must not be changed once migrations have been applied
AUDITLOG_LOGENTRY_MODEL = 'audit.AuditLogEntry'
AUDITLOG_STORE_JSON_CHANGES = True  # Store values as JSON types, rather than strings
AUDITLOG_DISABLE_ON_RAW_SAVE = True  # Do not log fixture loading / raw saves
AUDITLOG_CID_HEADER = None  # Correlation ID is provided by AUDITLOG_CID_GETTER (below)
AUDITLOG_CID_GETTER = 'audit.context.get_cid'  # Matches the structlog request ID

# The upstream auditlog migrations only define the (swapped out) LogEntry model,
# and do not mark it as swappable - so would create an unused 'auditlog_logentry' table.
# Disable them entirely - the 'audit' app provides the migrations for AuditLogEntry.
MIGRATION_MODULES = {'auditlog': None}

# In DEBUG mode, add support for django-silk
# Ref: https://silk.readthedocs.io/en/latest/
DJANGO_SILK_ENABLED = (
    get_boolean_setting(  # pragma: no cover
        'INVENTREE_DEBUG_SILK', 'debug_silk', False
    )
    and DEBUG
)

if DJANGO_SILK_ENABLED:  # pragma: no cover
    MIDDLEWARE.append('silk.middleware.SilkyMiddleware')
    INSTALLED_APPS.append('silk')

    # Optionally enable the silk python profiler
    SILKY_PYTHON_PROFILER = SILKY_PYTHON_PROFILER_BINARY = get_boolean_setting(
        'INVENTREE_DEBUG_SILK_PROFILING', 'debug_silk_profiling', False
    )

# In DEBUG mode, add support for django-querycount
# Ref: https://github.com/bradmontgomery/django-querycount
if (
    get_boolean_setting(  # pragma: no cover
        'INVENTREE_DEBUG_QUERYCOUNT', 'debug_querycount', False
    )
    and DEBUG
):
    MIDDLEWARE.append('querycount.middleware.QueryCountMiddleware')
    logger.debug('Running with debug_querycount middleware enabled')

QUERYCOUNT = {
    'THRESHOLDS': {
        'MEDIUM': 50,
        'HIGH': 200,
        'MIN_TIME_TO_LOG': 0.1,
        'MIN_QUERY_COUNT_TO_LOG': 25,
    },
    'IGNORE_REQUEST_PATTERNS': [r'^(?!\/(api)?(plugin)?\/).*'],
    'IGNORE_SQL_PATTERNS': [],
    'DISPLAY_DUPLICATES': 1,
    'RESPONSE_HEADER': 'X-Django-Query-Count',
}


default_auth_backends = [
    'django.contrib.auth.backends.RemoteUserBackend',  # proxy login
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',  # SSO login via external providers
    'InvenTree.magic_login.InvenTreeSesameBackend',  # Magic link login django-sesame
]

AUTHENTICATION_BACKENDS = (
    CONFIG.get('authentication_backends', default_auth_backends)
    if CONFIG
    else default_auth_backends
)

# The oauth2_provider backend accepts an OAuth2 token for *any* authentication attempt (e.g. a login form) - ensure that it is never present
AUTHENTICATION_BACKENDS = ensure_removed(
    AUTHENTICATION_BACKENDS,
    'oauth2_provider.backends.OAuth2Backend',
    'AUTHENTICATION_BACKENDS',
)

# LDAP support
LDAP_AUTH = get_boolean_setting('INVENTREE_LDAP_ENABLED', 'ldap.enabled', False)
LDAP_DEBUG = (
    get_boolean_setting('INVENTREE_LDAP_DEBUG', 'ldap.debug', False) and LDAP_AUTH
)

if LDAP_AUTH:  # pragma: no cover
    AUTHENTICATION_BACKENDS.append('django_auth_ldap.backend.LDAPBackend')

    # debug mode to troubleshoot configuration
    if LDAP_DEBUG:
        if 'loggers' not in LOGGING:
            LOGGING['loggers'] = {}
        LOGGING['loggers']['django_auth_ldap'] = {'level': 'DEBUG'}

    # Determine LDAP settings
    ldap_settings = ldap.get_ldap_config(debug=LDAP_DEBUG)
    globals().update(ldap_settings)


# Allow secure http developer server in debug mode
if DEBUG:
    INSTALLED_APPS.append('sslserver')

# InvenTree URL configuration
ROOT_URLCONF = 'InvenTree.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR.joinpath('templates'), MEDIA_ROOT.joinpath('report')],
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.template.context_processors.i18n',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
            'loaders': [
                (
                    'InvenTree.template.InvenTreeTemplateLoader',
                    [
                        'plugin.template.PluginTemplateLoader',
                        'django.template.loaders.filesystem.Loader',
                        'django.template.loaders.app_directories.Loader',
                        'InvenTree.template.InvenTreeStorageTemplateLoader',
                    ],
                )
            ],
        },
    }
]

# Controls for authentication methods
try:
    AUTH_METHODS = get_auth_methods()
except ValueError as exc:
    # Do not fall back to the default values, as this could enable an unwanted method
    msg = f'Invalid authentication configuration: {exc}. InvenTree server cannot start.'
    logger.error(msg)
    print(msg)
    sys.exit(1)

BASIC_AUTH_ENABLED = AUTH_METHODS.get('basic', True)
"""Basic (username:password) authentication against the API - enabled by default"""
if BASIC_AUTH_ENABLED and isInServerThread():
    logger.warning(
        'INVE-W18: Basic (username:password) authentication is enabled for the API - this is not recommended'
    )

MAGIC_LINK_ENABLED = AUTH_METHODS.get('magic_link', False)
"""Magic link authentication against the API - disabled by default"""

REST_FRAMEWORK = {
    'EXCEPTION_HANDLER': 'InvenTree.exceptions.exception_handler',
    'DATETIME_FORMAT': '%Y-%m-%d %H:%M',
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'users.authentication.ApiTokenAuthentication',
        'users.authentication.InvenTreeBasicAuthentication',
        'rest_framework.authentication.SessionAuthentication',
        'users.authentication.ExtendedOAuth2Authentication',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.LimitOffsetPagination',
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
        'InvenTree.permissions.ModelPermission',
        'InvenTree.permissions.RolePermission',
        'InvenTree.permissions.InvenTreeTokenMatchesOASRequirements',
    ],
    'DEFAULT_SCHEMA_CLASS': 'InvenTree.schema.ExtendedAutoSchema',
    'DEFAULT_METADATA_CLASS': 'InvenTree.metadata.InvenTreeMetadata',
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
    'TOKEN_MODEL': 'users.models.ApiToken',
    'DEFAULT_THROTTLE_CLASSES': [],
    'DEFAULT_THROTTLE_RATES': {},
}

if DEBUG:
    # Enable browsable API if in DEBUG mode
    REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES'].append(
        'rest_framework.renderers.BrowsableAPIRenderer'
    )

# JWT settings - rest_framework_simplejwt
USE_JWT = get_boolean_setting('INVENTREE_USE_JWT', 'use_jwt', False)
if USE_JWT:
    JWT_AUTH_COOKIE = 'inventree-auth'
    JWT_AUTH_REFRESH_COOKIE = 'inventree-token'
    INSTALLED_APPS.append('rest_framework_simplejwt')

# Throtteling setup
THROTTLE_ANON = get_setting('INVENTREE_THROTTLE_ANON', 'throttle.anon', '20/minute')
THROTTLE_USER = get_setting('INVENTREE_THROTTLE_USER', 'throttle.user', '60/second')

if not DEBUG and THROTTLE_ANON and str(THROTTLE_ANON).lower() != 'none':
    REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['anon'] = THROTTLE_ANON
    REST_FRAMEWORK['DEFAULT_THROTTLE_CLASSES'].append(
        'rest_framework.throttling.AnonRateThrottle'
    )
if not DEBUG and THROTTLE_USER and str(THROTTLE_USER).lower() != 'none':
    REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['user'] = THROTTLE_USER
    REST_FRAMEWORK['DEFAULT_THROTTLE_CLASSES'].append(
        'rest_framework.throttling.UserRateThrottle'
    )

# WSGI default setting
WSGI_APPLICATION = 'InvenTree.wsgi.application'

"""
Configure the database backend based on the user-specified values.

- Primarily this configuration happens in the config.yaml file
- However there may be reason to configure the DB via environmental variables
- The following code lets the user "mix and match" database configuration
"""

logger.debug('Configuring database backend:')

# Load database configuration from the config file and environment variables
database = db_backend.get_db_backend()
DB_ENGINE = database['ENGINE']

DATABASES = {'default': database}

# login settings
REMOTE_LOGIN = get_boolean_setting(
    'INVENTREE_REMOTE_LOGIN', 'remote_login_enabled', False
)
REMOTE_LOGIN_HEADER = get_setting(
    'INVENTREE_REMOTE_LOGIN_HEADER', 'remote_login_header', 'REMOTE_USER'
)

# region Tracing / error tracking
inventree_tags = {
    'testing': TESTING,
    'docker': DOCKER,
    'debug': DEBUG,
    'remote': REMOTE_LOGIN,
    'commit': inventreeCommitHash(),
}

# sentry.io integration for error reporting
SENTRY_ENABLED = not TESTING and get_boolean_setting(
    'INVENTREE_SENTRY_ENABLED', 'sentry_enabled', False
)

# Default Sentry DSN (can be overridden if user wants custom sentry integration)
SENTRY_DSN = get_setting('INVENTREE_SENTRY_DSN', 'sentry_dsn', default_sentry_dsn())
SENTRY_SAMPLE_RATE = float(
    get_setting('INVENTREE_SENTRY_SAMPLE_RATE', 'sentry_sample_rate', 0.1)
)

# Whether to include PII (e.g. user id/email, IP address, request data) in reported events
SENTRY_SEND_PII = get_boolean_setting(
    'INVENTREE_SENTRY_SEND_PII', 'sentry_send_pii', False
)

if SENTRY_ENABLED and SENTRY_DSN and not TESTING:  # pragma: no cover
    init_sentry(
        SENTRY_DSN, SENTRY_SAMPLE_RATE, inventree_tags, send_pii=SENTRY_SEND_PII
    )

# OpenTelemetry tracing
TRACING_ENABLED = (
    get_boolean_setting('INVENTREE_TRACING_ENABLED', 'tracing.enabled', False)
    and not isRunningBackup()
)

TRACING_DETAILS: Optional[dict] = tracing.configure_tracing(
    DB_ENGINE, TRACING_ENABLED, inventree_tags
)
MIDDLEWARE = ensure_otel_middleware(MIDDLEWARE)

# Cache configuration
GLOBAL_CACHE_ENABLED = is_global_cache_enabled()

CACHES = {'default': get_cache_config(GLOBAL_CACHE_ENABLED)}

# Background task processing with django-q
Q_CLUSTER = worker.get_worker_config(
    DB_ENGINE,
    global_cache=GLOBAL_CACHE_ENABLED,
    sentry_dsn=SENTRY_DSN if SENTRY_ENABLED and SENTRY_DSN else None,
    debug=DEBUG,
)

SILENCED_SYSTEM_CHECKS = ['templates.E003', 'templates.W003']

# Password validation
# https://docs.djangoproject.com/en/1.10/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'
    },
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Extra (optional) URL validators
# See https://docs.djangoproject.com/en/2.2/ref/validators/#django.core.validators.URLValidator

EXTRA_URL_SCHEMES = get_setting('INVENTREE_EXTRA_URL_SCHEMES', 'extra_url_schemes', [])

if type(EXTRA_URL_SCHEMES) not in [list]:  # pragma: no cover
    logger.warning('extra_url_schemes not correctly formatted')
    EXTRA_URL_SCHEMES = []

LANGUAGES = locales.LOCALES

LOCALE_CODES = [lang[0] for lang in LANGUAGES]

# Internationalization
# https://docs.djangoproject.com/en/dev/topics/i18n/
LANGUAGE_CODE = get_setting('INVENTREE_LANGUAGE', 'language', 'en-us')

if (
    LANGUAGE_CODE not in LOCALE_CODES
    and LANGUAGE_CODE.split('-')[0] not in LOCALE_CODES
):  # pragma: no cover
    logger.warning(
        'Language code %s not supported - defaulting to en-us', LANGUAGE_CODE
    )
    LANGUAGE_CODE = 'en-us'

# Store language settings for 30 days
LANGUAGE_COOKIE_AGE = 2592000

# Testing interface translations
if get_boolean_setting('TEST_TRANSLATIONS', default_value=False):  # pragma: no cover
    # Set default language
    LANGUAGE_CODE = 'xx'

    # Add to language catalog
    LANGUAGES.append(('xx', 'Test'))

    # Add custom languages not provided by Django
    EXTRA_LANG_INFO = {'xx': {'code': 'xx', 'name': 'Test', 'name_local': 'Test'}}
    LANG_INFO = dict(django.conf.locale.LANG_INFO, **EXTRA_LANG_INFO)
    django.conf.locale.LANG_INFO = LANG_INFO

# Maximum number of decimal places for currency rendering
CURRENCY_DECIMAL_PLACES = 6

# Custom currency exchange backend
EXCHANGE_BACKEND = 'InvenTree.exchange.InvenTreeExchange'

# region email
# Email configuration options
EMAIL_BACKEND = 'InvenTree.backends.InvenTreeMailLoggingBackend'

INTERNAL_EMAIL_BACKEND = get_setting(
    'INVENTREE_EMAIL_BACKEND',
    'email.backend',
    'django.core.mail.backends.smtp.EmailBackend',
)

# SMTP backend
EMAIL_HOST = get_setting('INVENTREE_EMAIL_HOST', 'email.host')
EMAIL_PORT = get_setting('INVENTREE_EMAIL_PORT', 'email.port', 25, typecast=int)
EMAIL_HOST_USER = get_setting('INVENTREE_EMAIL_USERNAME', 'email.username')
EMAIL_HOST_PASSWORD = get_setting('INVENTREE_EMAIL_PASSWORD', 'email.password')
EMAIL_USE_TLS = get_boolean_setting('INVENTREE_EMAIL_TLS', 'email.tls', False)
EMAIL_USE_SSL = get_boolean_setting('INVENTREE_EMAIL_SSL', 'email.ssl', False)
# Anymail
ANYMAIL = get_setting('INVENTREE_ANYMAIL', 'email.anymail', None, dict)

EMAIL_SUBJECT_PREFIX = get_setting(
    'INVENTREE_EMAIL_PREFIX', 'email.prefix', '[InvenTree] '
)
DEFAULT_FROM_EMAIL = get_setting('INVENTREE_EMAIL_SENDER', 'email.sender', '')

# If "from" email not specified, default to the username
if not DEFAULT_FROM_EMAIL:
    DEFAULT_FROM_EMAIL = get_setting('INVENTREE_EMAIL_USERNAME', 'email.username', '')

EMAIL_USE_LOCALTIME = False
EMAIL_TIMEOUT = 60
# endregion email

LOCALE_PATHS = (BASE_DIR.joinpath('locale/'),)

TIME_ZONE = get_setting('INVENTREE_TIMEZONE', 'timezone', 'UTC')

# Check that the timezone is valid
try:
    ZoneInfo(TIME_ZONE)
except ZoneInfoNotFoundError:  # pragma: no cover
    raise ValueError(f"Specified timezone '{TIME_ZONE}' is not valid")

USE_I18N = True

# Do not use native timezone support in "test" mode
# It generates a *lot* of cruft in the logs
USE_TZ = bool(not TESTING)

DATE_INPUT_FORMATS = ['%Y-%m-%d']

# Site URL can be specified statically, or via a run-time setting
SITE_URL = get_setting('INVENTREE_SITE_URL', 'site_url', None)
SITE_LAX_PROTOCOL_CHECK = get_boolean_setting(
    'INVENTREE_SITE_LAX_PROTOCOL', 'site_lax_protocol', True
)

if SITE_URL:
    SITE_URL = str(SITE_URL).strip().rstrip('/')
    logger.info('Using Site URL: %s', SITE_URL)

    # Check that the site URL is valid
    try:
        validator = URLValidator()
        validator(SITE_URL)
    except Exception:
        msg = f"Invalid SITE_URL value: '{SITE_URL}'. InvenTree server cannot start.{invalid_site_url_hint(SITE_URL)}"
        logger.error(msg)
        print(msg)
        sys.exit(-1)

else:
    logger.warning('No SITE_URL specified. Some features may not work correctly')
    logger.warning(
        'Specify a SITE_URL in the configuration file or via an environment variable'
    )

# Enable or disable multi-site framework
SITE_MULTI = get_boolean_setting('INVENTREE_SITE_MULTI', 'site_multi', False)

# If a SITE_ID is specified
SITE_ID = get_setting('INVENTREE_SITE_ID', 'site_id', 1 if SITE_MULTI else None)

if not SITE_MULTI:
    INSTALLED_APPS.remove('django.contrib.sites')

# List of allowed hosts (default = host of SITE_URL; all hosts in debug mode)
# Ref: https://docs.djangoproject.com/en/4.2/ref/settings/#allowed-hosts
ALLOWED_HOSTS = get_setting(
    'INVENTREE_ALLOWED_HOSTS',
    config_key='allowed_hosts',
    default_value=[],
    typecast=list,
)

if SITE_URL and SITE_URL not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(SITE_URL)

if not ALLOWED_HOSTS:
    if DEBUG:
        logger.info(
            'No ALLOWED_HOSTS specified. Defaulting to ["*"] for debug mode. This is not recommended for production use'
        )
        ALLOWED_HOSTS = ['*']
    elif not TESTING:
        logger.error(
            'No ALLOWED_HOSTS specified. Please provide a list of allowed hosts, or specify INVENTREE_SITE_URL'
        )

        # Server cannot run without ALLOWED_HOSTS
        if isInMainThread():
            sys.exit(-1)

# Ensure that the ALLOWED_HOSTS do not contain any scheme info
for i, host in enumerate(ALLOWED_HOSTS):
    if '://' in host:
        ALLOWED_HOSTS[i] = host = host.split('://')[1]

    if ':' in host:
        ALLOWED_HOSTS[i] = host = host.split(':')[0]

if '*' in ALLOWED_HOSTS and not DEBUG and isInServerThread():
    logger.warning(
        'INVE-W23: ALLOWED_HOSTS is set to allow all hosts. This is not secure, and should not be used in production'
    )

# List of trusted origins for unsafe requests
# Ref: https://docs.djangoproject.com/en/4.2/ref/settings/#csrf-trusted-origins
CSRF_TRUSTED_ORIGINS = get_setting(
    'INVENTREE_TRUSTED_ORIGINS',
    config_key='trusted_origins',
    default_value=[],
    typecast=list,
)

# If a list of trusted is not specified, but a site URL has been specified, use that
if SITE_URL and SITE_URL not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append(SITE_URL)

if DEBUG:
    for origin in [
        'http://localhost',
        'http://*.localhost',
        'http://*localhost:8000',
        'http://localhost:4173',
        'http://*localhost:4173',
        'http://localhost:5173',
        'http://*localhost:5173',
    ]:
        if origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(origin)

if (
    not TESTING and len(CSRF_TRUSTED_ORIGINS) == 0 and isInMainThread()
):  # pragma: no cover
    # Server thread cannot run without CSRF_TRUSTED_ORIGINS
    logger.error(
        'No CSRF_TRUSTED_ORIGINS specified. Please provide a list of trusted origins, or specify INVENTREE_SITE_URL'
    )
    sys.exit(-1)

COOKIE_MODE = (
    str(get_setting('INVENTREE_COOKIE_SAMESITE', 'cookie.samesite', 'False'))
    .lower()
    .strip()
)

# Valid modes (as per the django settings documentation)
valid_cookie_modes = ['lax', 'strict', 'none']

COOKIE_MODE = COOKIE_MODE.capitalize() if COOKIE_MODE in valid_cookie_modes else False

# Additional CSRF settings
CSRF_FAILURE_VIEW = 'InvenTree.middleware.csrf_failure'
CSRF_HEADER_NAME = 'HTTP_X_CSRFTOKEN'
CSRF_COOKIE_NAME = 'csrftoken'

CSRF_COOKIE_SAMESITE = COOKIE_MODE
SESSION_COOKIE_SAMESITE = COOKIE_MODE
LANGUAGE_COOKIE_SAMESITE = COOKIE_MODE

"""Set the SESSION_COOKIE_SECURE value based on the following rules:
- False if the server is running in DEBUG mode
- True if samesite cookie setting is set to 'None'
- Otherwise, use the value specified in the configuration file (or env var)
"""
COOKIE_SECURE = (
    get_boolean_setting('INVENTREE_SESSION_COOKIE_SECURE', 'cookie.secure', False)
    or SESSION_COOKIE_SAMESITE == 'None'
)

# Override COOKIE_SECURE value in DEBUG mode
if DEBUG:
    COOKIE_SECURE = False

CSRF_COOKIE_SECURE = COOKIE_SECURE
SESSION_COOKIE_SECURE = COOKIE_SECURE
LANGUAGE_COOKIE_SECURE = COOKIE_SECURE

# Ref: https://docs.djangoproject.com/en/4.2/ref/settings/#std-setting-SECURE_PROXY_SSL_HEADER
if ssl_header := get_boolean_setting(
    'INVENTREE_USE_X_FORWARDED_PROTO', 'use_x_forwarded_proto', False
):
    # The default header name is 'HTTP_X_FORWARDED_PROTO', but can be adjusted
    ssl_header_name = get_setting(
        'INVENTREE_X_FORWARDED_PROTO_NAME',
        'x_forwarded_proto_name',
        'HTTP_X_FORWARDED_PROTO',
    )
    SECURE_PROXY_SSL_HEADER = (ssl_header_name, 'https')

USE_X_FORWARDED_HOST = get_boolean_setting(
    'INVENTREE_USE_X_FORWARDED_HOST',
    config_key='use_x_forwarded_host',
    default_value=False,
)

USE_X_FORWARDED_PORT = get_boolean_setting(
    'INVENTREE_USE_X_FORWARDED_PORT',
    config_key='use_x_forwarded_port',
    default_value=False,
)

# Cross Origin Resource Sharing (CORS) options
# Refer to the django-cors-headers documentation for more information
# Ref: https://github.com/adamchainz/django-cors-headers


# Extract CORS options from configuration file
CORS_ALLOW_ALL_ORIGINS = get_boolean_setting(
    'INVENTREE_CORS_ORIGIN_ALLOW_ALL', config_key='cors.allow_all', default_value=DEBUG
)

CORS_ALLOW_CREDENTIALS = get_boolean_setting(
    'INVENTREE_CORS_ALLOW_CREDENTIALS',
    config_key='cors.allow_credentials',
    default_value=True,
)

# Only allow CORS access to the following URL endpoints
CORS_URLS_REGEX = r'^/(api|auth|media|plugin|static)/.*$'

CORS_ALLOWED_ORIGINS = get_setting(
    'INVENTREE_CORS_ORIGIN_WHITELIST',
    config_key='cors.whitelist',
    default_value=[],
    typecast=list,
)

# If no CORS origins are specified, but a site URL has been specified, use that
if SITE_URL and SITE_URL not in CORS_ALLOWED_ORIGINS:
    CORS_ALLOWED_ORIGINS.append(SITE_URL)

CORS_ALLOWED_ORIGIN_REGEXES = get_setting(
    'INVENTREE_CORS_ORIGIN_REGEX',
    config_key='cors.regex',
    default_value=[],
    typecast=list,
)

_allowed_headers = (*default_cors_headers, 'traceparent')
# Allow extra CORS headers in DEBUG mode
# Required for serving /static/ and /media/ files
if DEBUG:
    _allowed_headers = (*_allowed_headers, 'cache-control', 'pragma', 'expires')
CORS_ALLOW_HEADERS = _allowed_headers

# In debug mode allow CORS requests from localhost
# This allows connection from the frontend development server
if DEBUG:
    CORS_ALLOWED_ORIGIN_REGEXES.append(r'^http://localhost:\d+$')

if CORS_ALLOW_ALL_ORIGINS:
    logger.info('CORS: All origins allowed')
else:
    if CORS_ALLOWED_ORIGINS:
        logger.info('CORS: Whitelisted origins: %s', CORS_ALLOWED_ORIGINS)

    if CORS_ALLOWED_ORIGIN_REGEXES:
        logger.info('CORS: Whitelisted origin regexes: %s', CORS_ALLOWED_ORIGIN_REGEXES)

# Load settings for the frontend interface
FRONTEND_SETTINGS = config.get_frontend_settings(debug=DEBUG)

# Let the frontend know whether to attach trace context to its API requests
# (and report the end of each traced request batch) - pointless otherwise
FRONTEND_SETTINGS['tracing_enabled'] = TRACING_ENABLED
FRONTEND_URL_BASE = FRONTEND_SETTINGS['base_url']

# Load the allauth social backends
SOCIAL_BACKENDS = get_setting(
    'INVENTREE_SOCIAL_BACKENDS', 'social_backends', [], typecast=list
)

DEFAULT_SOCIAL = ['saml', 'openid_connect']

# region auth
INSTALLED_APPS.extend(config.get_social_backends(DEFAULT_SOCIAL, SOCIAL_BACKENDS))

# Fixed record of the internal apps (plugins may add to INSTALLED_APPS at runtime)
# Note: Any further internal apps must be added to INSTALLED_APPS *before* this point
INTERNAL_APPS = tuple(INSTALLED_APPS)

SOCIALACCOUNT_PROVIDERS = {a: {} for a in DEFAULT_SOCIAL}
_PROVIDER_SETTINGS = get_setting(
    'INVENTREE_SOCIAL_PROVIDERS', 'social_providers', None, typecast=dict
)
if _PROVIDER_SETTINGS and isinstance(_PROVIDER_SETTINGS, dict):
    SOCIALACCOUNT_PROVIDERS.update(_PROVIDER_SETTINGS)

SOCIALACCOUNT_STORE_TOKENS = True

# Explicitly set empty URL prefix for OIDC
# The SOCIALACCOUNT_OPENID_CONNECT_URL_PREFIX setting was introduced in v0.60.0
# Ref: https://github.com/pennersr/django-allauth/blob/0.60.0/ChangeLog.rst#backwards-incompatible-changes
SOCIALACCOUNT_OPENID_CONNECT_URL_PREFIX = ''

# settings for allauth
ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS = get_setting(
    'INVENTREE_LOGIN_CONFIRM_DAYS', 'login_confirm_days', 3, typecast=int
)
ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False
ACCOUNT_EMAIL_NOTIFICATIONS = True
USERSESSIONS_TRACK_ACTIVITY = True

# allauth rate limiting: https://docs.allauth.org/en/latest/account/rate_limits.html
# The default login rate limit is "5/m/user,5/m/ip,5/m/key"
login_attempts = get_setting('INVENTREE_LOGIN_ATTEMPTS', 'login_attempts', 5)
try:
    # Only the per-account ('key') limit is user-configurable with an int - use a str for more custom limits
    login_attempts = f'10/m/ip,{int(login_attempts)}/m/key'
except ValueError:  # pragma: no cover
    pass
ACCOUNT_RATE_LIMITS = {'login_failed': login_attempts}

# Default protocol for login
ACCOUNT_DEFAULT_HTTP_PROTOCOL = get_setting(
    'INVENTREE_LOGIN_DEFAULT_HTTP_PROTOCOL', 'login_default_protocol', None
)

if ACCOUNT_DEFAULT_HTTP_PROTOCOL is None:
    if SITE_URL and SITE_URL.startswith('https://'):
        # auto-detect HTTPS protocol
        ACCOUNT_DEFAULT_HTTP_PROTOCOL = 'https'
    else:
        # default to http
        ACCOUNT_DEFAULT_HTTP_PROTOCOL = 'http'

ACCOUNT_LOGOUT_ON_PASSWORD_CHANGE = True
ACCOUNT_PREVENT_ENUMERATION = True
ACCOUNT_EMAIL_SUBJECT_PREFIX = EMAIL_SUBJECT_PREFIX
# 2FA
REMOVE_SUCCESS_URL = 'settings'

# override forms / adapters
ACCOUNT_FORMS = {
    'login': 'InvenTree.auth_overrides.CustomLoginForm',
    'signup': 'InvenTree.auth_overrides.CustomSignupForm',
    'add_email': 'allauth.account.forms.AddEmailForm',
    'change_password': 'allauth.account.forms.ChangePasswordForm',
    'set_password': 'allauth.account.forms.SetPasswordForm',
    'reset_password': 'allauth.account.forms.ResetPasswordForm',
    'reset_password_from_key': 'allauth.account.forms.ResetPasswordKeyForm',
    'disconnect': 'allauth.socialaccount.forms.DisconnectForm',
}

SOCIALACCOUNT_ADAPTER = 'InvenTree.auth_overrides.CustomSocialAccountAdapter'
ACCOUNT_ADAPTER = 'InvenTree.auth_overrides.CustomAccountAdapter'
HEADLESS_ADAPTER = 'InvenTree.auth_overrides.CustomHeadlessAdapter'
ACCOUNT_LOGOUT_ON_PASSWORD_CHANGE = True

HEADLESS_ONLY = True
HEADLESS_CLIENTS = 'browser'
MFA_ENABLED = get_boolean_setting('INVENTREE_MFA_ENABLED', 'mfa_enabled', True)

if not MFA_ENABLED:
    MIDDLEWARE.remove('InvenTree.middleware.Check2FAMiddleware')

MFA_SUPPORTED_TYPES = (
    get_setting(
        'INVENTREE_MFA_SUPPORTED_TYPES',
        'mfa_supported_types',
        ['totp', 'recovery_codes', 'webauthn'],
        typecast=list,
    )
    if MFA_ENABLED
    else []
)

MFA_TRUST_ENABLED = True
MFA_PASSKEY_LOGIN_ENABLED = True
MFA_WEBAUTHN_ALLOW_INSECURE_ORIGIN = DEBUG

LOGOUT_REDIRECT_URL = get_setting(
    'INVENTREE_LOGOUT_REDIRECT_URL', 'logout_redirect_url', 'index'
)
# endregion auth

# Markdownify configuration
# Ref: https://django-markdownify.readthedocs.io/en/latest/settings.html

MARKDOWNIFY = markdown.markdownify_config()

# Ignore these error types for in-database error logging
IGNORED_ERRORS = [Http404, HttpResponseGone, django.core.exceptions.PermissionDenied]

# Maintenance mode
MAINTENANCE_MODE_RETRY_AFTER = 10
MAINTENANCE_MODE_STATE_BACKEND = 'InvenTree.backends.InvenTreeMaintenanceModeBackend'

# Flag to allow table events during testing
TESTING_TABLE_EVENTS = False

# Flag to allow pricing recalculations during testing
TESTING_PRICING = False

# Global settings overrides
# If provided, these values will override any "global" settings (and prevent them from being set)
GLOBAL_SETTINGS_OVERRIDES = get_setting(
    'INVENTREE_GLOBAL_SETTINGS', 'global_settings', typecast=dict
)

# Override site URL setting
if SITE_URL:
    GLOBAL_SETTINGS_OVERRIDES['INVENTREE_BASE_URL'] = SITE_URL

if len(GLOBAL_SETTINGS_OVERRIDES) > 0:
    logger.info('INVE-I1: Global settings overrides: %s', GLOBAL_SETTINGS_OVERRIDES)
    for key in GLOBAL_SETTINGS_OVERRIDES:
        # Set the global setting
        logger.debug('- Override value for %s = ********', key)

# Plugin settings overrides
# If provided, these values will override any plugin settings (and prevent them from being changed)
# Specified as a nested dict: {plugin_slug: {SETTING_KEY: value}}
PLUGIN_SETTING_OVERRIDES = get_setting(
    'INVENTREE_PLUGIN_SETTINGS', 'plugin_settings', typecast=dict
)

if len(PLUGIN_SETTING_OVERRIDES) > 0:
    logger.info(
        'INVE-I1: Plugin settings overrides: %s', list(PLUGIN_SETTING_OVERRIDES.keys())
    )
    for slug, overrides in PLUGIN_SETTING_OVERRIDES.items():
        for key in overrides:
            logger.debug('- Override value for %s.%s = ********', slug, key)

# User interface customization values
CUSTOM_LOGO = get_setting('INVENTREE_CUSTOM_LOGO', 'customize.logo', typecast=str)

CUSTOM_SPLASH = get_setting('INVENTREE_CUSTOM_SPLASH', 'customize.splash', typecast=str)

CUSTOMIZE = get_setting(
    'INVENTREE_CUSTOMIZE', 'customize', default_value=None, typecast=dict
)

if DEBUG:
    logger.info('InvenTree running with DEBUG enabled')

logger.info("MEDIA_ROOT: '%s'", MEDIA_ROOT)
logger.info("STATIC_ROOT: '%s'", STATIC_ROOT)

# Flags
FLAGS = {
    'EXPERIMENTAL': [
        {'condition': 'boolean', 'value': DEBUG},
        {'condition': 'parameter', 'value': 'experimental='},
    ],  # Should experimental features be turned on?
    'NEXT_GEN': [
        {'condition': 'parameter', 'value': 'ngen='}
    ],  # Should next-gen features be turned on?
    'OIDC': [{'condition': 'boolean', 'value': True}],
}

# Get custom flags from environment/yaml
CUSTOM_FLAGS = get_setting('INVENTREE_FLAGS', 'flags', None, typecast=dict)
if CUSTOM_FLAGS:  # pragma: no cover
    if not isinstance(CUSTOM_FLAGS, dict):
        logger.error('Invalid custom flags, must be valid dict: %s', CUSTOM_FLAGS)
    else:
        logger.info('Custom flags: %s', CUSTOM_FLAGS)
        FLAGS.update(CUSTOM_FLAGS)

# Magic login django-sesame
SESAME_MAX_AGE = 300  # Links expire after 5 minutes

# If enabled, existing links are invalidated when the user logs in
SESAME_ONE_TIME = get_boolean_setting(
    'INVENTREE_MAGIC_LINK_ONE_TIME', 'magic_link_one_time', True
)
LOGIN_REDIRECT_URL = '/api/auth/login-redirect/'

# Configuration for API schema generation / oAuth2
SPECTACULAR_SETTINGS = spectacular.get_spectacular_settings()
SCHEMA_VENDOREXTENSION_LEVEL = get_setting(
    'INVENTREE_SCHEMA_LEVEL', 'schema.level', default_value=0, typecast=int
)

OAUTH2_PROVIDER = {
    'OAUTH2_VALIDATOR_CLASS': 'users.oauth2.InvenTreeOAuth2Validator',
    # default scopes
    'SCOPES': oauth2_scopes,
    # OIDC
    'OIDC_ENABLED': True,
    'OIDC_RSA_PRIVATE_KEY': get_oidc_private_key(),
    'PKCE_REQUIRED': True,
}
OAUTH2_CHECK_EXCLUDED = [  # This setting mutes schema checks for these rule/method combinations
    '/api/email/generate/:post',
    '/api/webhook/{endpoint}/:post',
    # API token management is not available to OAuth2 tokens
    '/api/user/token/:get',
    '/api/user/me/token/:get',
    '/api/user/tokens/:get',
    '/api/user/tokens/:post',
    '/api/user/tokens/{id}/:get',
    '/api/user/tokens/{id}/:delete',
]

if SITE_URL and not TESTING:  # pragma: no cover
    SPECTACULAR_SETTINGS['SERVERS'] = [{'url': SITE_URL}]

# Storage backends
STORAGE_TARGET, STORAGES, _media = storages.init_storages()
if 'dbbackup' not in STORAGES:
    STORAGES['dbbackup'] = DBBACKUP_STORAGE_CONFIG
if _media:
    MEDIA_URL = _media
PRESIGNED_URL_EXPIRATION = 600

# Taggit settings
TAGGIT_CASE_INSENSITIVE = True
