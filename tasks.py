"""Tasks for automating certain actions and interacting with InvenTree from the CLI."""

import datetime
import importlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from functools import wraps
from pathlib import Path
from platform import python_version
from typing import Optional

import invoke
from invoke import Collection, task
from invoke.exceptions import Exit, UnexpectedExit

try:
    import structlog

    logger = structlog.get_logger('inventree')
except ImportError:
    import logging

    logger = logging.getLogger('inventree')


def safe_value(fnc):
    """Helper function to safely get value from function, catching import exceptions."""
    try:
        return fnc()
    except (ModuleNotFoundError, ImportError):
        return wrap_color('N/A', '93')  # Yellow color for "Not Available"


def is_true(x):
    """Shortcut function to determine if a value "looks" like a boolean."""
    return str(x).strip().lower() in ['1', 'y', 'yes', 't', 'true', 'on']


def is_devcontainer_environment():
    """Check if the InvenTree environment is running in a development container."""
    return is_true(os.environ.get('INVENTREE_DEVCONTAINER', 'False'))


def is_docker_environment():
    """Check if the InvenTree environment is running in a Docker container."""
    return is_true(os.environ.get('INVENTREE_DOCKER', 'False'))


def is_rtd_environment():
    """Check if the InvenTree environment is running on ReadTheDocs."""
    return is_true(os.environ.get('READTHEDOCS', 'False'))


def is_debug_environment():
    """Check if the InvenTree environment is running in a debug environment."""
    return is_true(os.environ.get('INVENTREE_DEBUG', 'False')) or is_true(
        os.environ.get('RUNNER_DEBUG', 'False')
    )


def get_django_version():
    """Return the current Django version."""
    from src.backend.InvenTree.InvenTree.version import (
        inventreeDjangoVersion,  # type: ignore[import]
    )

    return safe_value(inventreeDjangoVersion)


def get_inventree_version():
    """Return the current InvenTree version."""
    from src.backend.InvenTree.InvenTree.version import (
        inventreeVersion,  # type: ignore[import]
    )

    return safe_value(inventreeVersion)


def get_inventree_api_version():
    """Return the current InvenTree API version."""
    from src.backend.InvenTree.InvenTree.version import (
        inventreeApiVersion,  # type: ignore[import]
    )

    return safe_value(inventreeApiVersion)


def get_commit_hash():
    """Return the current git commit hash."""
    from src.backend.InvenTree.InvenTree.version import (
        inventreeCommitHash,  # type: ignore[import]
    )

    return safe_value(inventreeCommitHash)


def get_commit_date():
    """Return the current git commit date."""
    from src.backend.InvenTree.InvenTree.version import (
        inventreeCommitDate,  # type: ignore[import]
    )

    return safe_value(inventreeCommitDate)


def get_version_vals():
    """Get values from the VERSION file."""
    version_file = local_dir().joinpath('VERSION')
    if not version_file.exists():
        return {}
    try:
        from dotenv import dotenv_values

        return dotenv_values(version_file)
    except ImportError:
        error(
            'ERROR: dotenv package not installed. You might not be running in the right environment.'
        )
        return {}


def is_pkg_installer(content: Optional[dict] = None, load_content: bool = False):
    """Check if the current environment is a package installer by VERSION/environment."""
    if load_content:
        content = get_version_vals()
    return get_installer(content) == 'PKG'


def is_pkg_installer_by_path():
    """Check if invoke was called directly from the package installer's python environment.

    Bare metal installs may use the same paths as the package installer,
    so the VERSION file must also identify this as a package install.
    """
    return (
        len(sys.argv) >= 1
        and sys.argv[0].startswith('/opt/inventree/env/bin/invoke')
        and is_pkg_installer(load_content=True)
    )


def get_installer(content: Optional[dict] = None):
    """Get the installer for the current environment or a content dict."""
    if content is None:
        content = dict(os.environ)
    return content.get('INVENTREE_PKG_INSTALLER')


def get_install_type() -> Optional[str]:
    """Return the type of the current installation.

    This is the single place where tasks.py determines the install type.
    It mirrors InvenTree.config.inventreeInstaller() in the backend,
    which cannot import this file - keep the two in step.
    Known (intended) differences:
    - The backend reports 'GIT' for a plain git checkout, where this returns None
    - Only this function reports 'RTD' (ReadTheDocs builds do not run the backend)

    Returns:
        'PKG' (package installer), 'DEV' (devcontainer), 'DOC' (docker),
        'RTD' (ReadTheDocs) or None (bare metal / unknown).
    """
    if installer := get_installer() or get_installer(get_version_vals()):
        return str(installer)

    if is_devcontainer_environment():
        return 'DEV'

    if is_docker_environment():
        return 'DOC'

    if is_rtd_environment():
        return 'RTD'

    return None


# region execution logging helpers
def task_exception_handler(t, v, tb):
    """Handle exceptions raised by tasks.

    The intent here is to provide more 'useful' error messages when tasks fail.
    """
    sys.__excepthook__(t, v, tb)

    if t is ModuleNotFoundError:
        mod_name = str(v).split(' ')[-1].strip("'")

        error(f'Error importing required module: {mod_name}')
        warning('- Ensure the correct Python virtual environment is active')
        warning(
            '- Ensure that the invoke tool is installed in the active Python environment'
        )
        warning(
            "- Ensure all required packages are installed by running 'invoke install'"
        )


sys.excepthook = task_exception_handler


def wrap_color(text: str, color: str) -> str:
    """Wrap text in a color code."""
    return f'\033[{color}m{text}\033[0m'


JSON_LOG = os.environ.get('INVENTREE_JSON_LOG', 'false').lower() == 'true'
COLOR_MAP = {92: 20, 91: 40, 93: 30, 94: 20}


def _structured_logging(color: int, *args):
    msg = ' '.join(map(str, args))
    if JSON_LOG:
        logger.log(COLOR_MAP.get(color, 10), msg)
    else:
        print(wrap_color(msg, str(color)))


def success(*args):
    """Print a success message to the console."""
    _structured_logging(92, *args)


def error(*args):
    """Print an error message to the console."""
    _structured_logging(91, *args)


def warning(*args):
    """Print a warning message to the console."""
    _structured_logging(93, *args)


def info(*args):
    """Print an informational message to the console."""
    _structured_logging(94, *args)


def state_logger(fn=None, method_name=None):
    """Decorator to log state markers before/after function execution, optionally accepting arguments."""

    def decorator(func):
        func.method_name = method_name or func.__name__

        @wraps(func)
        def wrapped(c, *args, **kwargs):
            do_log = is_debug_environment()
            if do_log:
                info(f'# task | {func.method_name} | start')

            t1 = time.time()
            try:
                func(c, *args, **kwargs)
            except KeyboardInterrupt:
                error('INVE-W15: Process interrupted by user.')
                sys.exit(1)
            except UnexpectedExit:
                error(f"Task '{func.method_name}' failed with an error.")
                raise
            t2 = time.time()

            if do_log:
                info(f'# task | {func.method_name} | done | elapsed: {t2 - t1:.2f}s')

        return wrapped

    if fn and callable(fn):
        return decorator(fn)
    elif fn and isinstance(fn, str):
        method_name = fn
    return decorator


# endregion


# region environment checks
def envcheck_invoke_version():
    """Check that the installed invoke version meets minimum requirements."""
    MIN_INVOKE_VERSION: str = '2.0.0'

    min_version = tuple(map(int, MIN_INVOKE_VERSION.split('.')))
    invoke_version = tuple(map(int, invoke.__version__.split('.')))  # noqa: RUF048

    if invoke_version < min_version:
        error(f'The installed invoke version ({invoke.__version__}) is not supported!')
        error(f'InvenTree requires invoke version {MIN_INVOKE_VERSION} or above')
        sys.exit(1)


def envcheck_invoke_path():
    """Check that the path of the used invoke is correct."""
    if is_docker_environment() or is_rtd_environment():
        return

    invoke_path: Path = Path(invoke.__file__)
    env_path: Path = Path(sys.prefix).resolve()
    loc_path: Path = Path(__file__).parent.resolve()
    if not invoke_path.is_relative_to(loc_path) and not invoke_path.is_relative_to(
        env_path
    ):
        error('INVE-E2 - Wrong Invoke Path')
        error(
            f'The invoke tool `{invoke_path}` is not correctly located, ensure you are using the invoke installed in an environment in `{loc_path}` or `{env_path}`'
        )
        sys.exit(1)


def envcheck_python_version():
    """Check that the installed python version meets minimum requirements.

    If the python version is not sufficient, exits with a non-zero exit code.
    """
    REQ_MAJOR: int = 3
    REQ_MINOR: int = 9

    version = sys.version.split(' ')[0]

    valid: bool = True

    if sys.version_info.major < REQ_MAJOR or (
        sys.version_info.major == REQ_MAJOR and sys.version_info.minor < REQ_MINOR
    ):
        valid = False

    if not valid:
        error(f'The installed python version ({version}) is not supported!')
        error(f'InvenTree requires Python {REQ_MAJOR}.{REQ_MINOR} or above')
        sys.exit(1)


def envcheck_invoke_cmd():
    """Checks if the rights invoke command for the current environment is used."""
    first_cmd = sys.argv[0].replace(sys.prefix, '')
    intended = ['/bin/invoke', '/bin/inv']

    correct_cmd: Optional[str] = None
    install_type = get_install_type()
    if install_type in ['RTD', 'DOC', 'DEV']:
        return  # Skip invoke command check for Docker/RTD/DevContainer environments
    elif install_type == 'PKG' and not is_pkg_installer_by_path():
        correct_cmd = 'inventree run invoke'

    if first_cmd not in intended:
        correct_cmd = correct_cmd if correct_cmd else 'invoke'
        error('INVE-W9 - Wrong Invoke Environment')
        error(
            f'The detected invoke command `{first_cmd}` is not the intended one for this environment, ensure you are using one of the following command(s) `{correct_cmd}`'
        )


def main():
    """Main function to check the execution environment."""
    envcheck_invoke_version()
    envcheck_python_version()
    envcheck_invoke_path()
    envcheck_invoke_cmd()


# endregion


def builtin_apps():
    """Returns a list of installed apps."""
    return [
        'audit',
        'build',
        'common',
        'company',
        'importer',
        'machine',
        'order',
        'part',
        'pricing',
        'report',
        'stock',
        'users',
        'plugin',
        'InvenTree',
        'generic',
        'machine',
        'web',
        'scim',
    ]


def content_excludes(
    allow_auth: bool = True,
    allow_currency: bool = True,
    allow_email: bool = False,
    allow_plugins: bool = True,
    allow_session: bool = True,
    allow_sso: bool = True,
    allow_tokens: bool = True,
):
    """Returns a list of content types to exclude from import / export.

    Arguments:
        allow_auth (bool): Allow user authentication data to be exported / imported
        allow_currency (bool): Allow currency exchange rate data to be exported / imported
        allow_email (bool): Allow email log data to be exported / imported
        allow_plugins (bool): Allow plugin information to be exported / imported
        allow_session (bool): Allow user session data to be exported / imported
        allow_sso (bool): Allow SSO tokens to be exported / imported
        allow_tokens (bool): Allow tokens to be exported / imported
    """
    excludes = [
        'contenttypes',
        'auth.permission',
        'error_report.error',
        'admin.logentry',
        'django_q.schedule',
        'django_q.task',
        'django_q.ormq',
        'common.dataoutput',
        'common.apicallrecord',
        'common.newsfeedentry',
        'common.notificationentry',
        'common.notificationmessage',
        'importer.dataimportsession',
        'importer.dataimportcolumnmap',
        'importer.dataimportrow',
    ]

    # Optionally exclude currency exchange rate data
    if not allow_currency:
        excludes.extend(['exchange.rate', 'exchange.exchangebackend'])

    # Optional exclude email message logs
    if not allow_email:
        excludes.extend(['common.emailmessage', 'common.emailthread'])

    # Optionally exclude user auth data
    if not allow_auth:
        excludes.extend(['auth.group', 'auth.user', 'users.userprofile'])

    # Optionally exclude user token information
    if not allow_tokens:
        excludes.extend(['users.apitoken'])

    # Optionally exclude plugin information
    if not allow_plugins:
        excludes.extend([
            'plugin.pluginconfig',
            'plugin.pluginsetting',
            'plugin.pluginusersetting',
        ])

    # Optionally exclude SSO application information
    if not allow_sso:
        excludes.extend(['socialaccount.socialapp', 'socialaccount.socialtoken'])

    # Optionally exclude user session information
    if not allow_session:
        excludes.extend(['sessions.session', 'usersessions.usersession'])

    return ' '.join([f'--exclude {e}' for e in excludes])


# region file helpers
def local_dir() -> Path:
    """Returns the directory of *THIS* file.

    Used to ensure that the various scripts always run
    in the correct directory.
    """
    return Path(__file__).parent.resolve()


def manage_py_dir():
    """Returns the directory of the manage.py file."""
    return local_dir().joinpath('src', 'backend', 'InvenTree')


def manage_py_path():
    """Return the path of the manage.py file."""
    return manage_py_dir().joinpath('manage.py')


def _frontend_info():
    """Return the path of the frontend info directory."""
    return manage_py_dir().joinpath('web', 'static', 'web', '.vite')


def version_target_pth():
    """Return the path of the target version file."""
    return _frontend_info().joinpath('tag.txt')


def version_sha_pth():
    """Return the path of the SHA version file."""
    return _frontend_info().joinpath('sha.txt')


def version_source_pth():
    """Return the path of the source version file."""
    return _frontend_info().joinpath('source.txt')


# endregion

if __name__ in ['__main__', 'tasks']:
    main()


def run(
    c, cmd, path: Optional[Path] = None, pty: bool = False, hide: bool = False, env=None
):
    """Runs a given command a given path.

    Args:
        c: Command line context.
        cmd: Command to run.
        path: Path to run the command in.
        pty (bool, optional): Run an interactive session. Defaults to False.
        hide (bool, optional): Hide the command output. Defaults to False.
        env (dict, optional): Environment variables to pass to the command. Defaults to None.
    """
    env = env or {}
    path = path or local_dir()

    try:
        result = c.run(f'cd "{path}" && {cmd}', pty=pty, env=env, hide=hide)
    except UnexpectedExit as e:
        error(f"ERROR: InvenTree command failed: '{cmd}'")
        warning('- Refer to the error messages in the log above for more information')
        raise e

    return result


def manage(c, cmd, pty: bool = False, env=None, verbose: bool = False, **kwargs):
    """Runs a given command against django's "manage.py" script.

    Args:
        c: Command line context.
        cmd: Django command to run.
        pty (bool, optional): Run an interactive session. Defaults to False.
        env (dict, optional): Environment variables to pass to the command. Defaults to None.
        verbose (bool, optional): Print verbose output from the command. Defaults to False.
    """
    if verbose:
        info(f'Running command: python3 manage.py {cmd}')
        cmd += ' -v 1'
    else:
        cmd += ' -v 0'

    return run(
        c, f'python3 manage.py {cmd}', manage_py_dir(), pty=pty, env=env, **kwargs
    )


def manage_interactive(cmd: str, env=None, verbose: bool = False):
    """Run a Django management command with inherited stdio.

    This bypasses Invoke PTY mediation and mirrors direct shell usage, which is
    required for some interactive commands in Docker environments.

    Args:
        cmd: Django management command and arguments.
        env: Optional environment variables to add for command execution.
        verbose: If True, print the resolved command before execution.

    Raises:
        Exit: If the subprocess returns a non-zero exit code.
    """
    args = ['python3', 'manage.py', *shlex.split(cmd)]

    # Keep behavior aligned with `manage`: default to quiet output.
    if '-v' not in cmd and '--verbosity' not in cmd:
        args.extend(['-v', '1' if verbose else '0'])

    if verbose:
        info(f'Running interactive command: {" ".join(args)}')

    cmd_env = dict(os.environ)
    if env:
        cmd_env.update(env)

    # Avoid Invoke's PTY stdin mediation for interactive commands; run with
    # inherited stdio to match direct `manage.py` behavior in Docker TTYs.
    result = subprocess.run(args, cwd=manage_py_dir(), env=cmd_env, check=False)

    if result.returncode != 0:
        error(f"ERROR: InvenTree command failed: '{' '.join(args)}'")
        warning('- Refer to the error messages in the log above for more information')
        raise Exit(code=result.returncode)


def installed_apps(
    c, labels: bool = False, plugins_only: bool = False, exclude_plugins: bool = False
) -> list[str]:
    """Returns a list of all installed apps, including plugins.

    Arguments:
        c: Command line context.
        labels: If True, return app labels (e.g. 'auth') rather than full app names (e.g. 'django.contrib.auth').
        plugins_only: If True, only return apps which are provided by plugins.
        exclude_plugins: If True, do not return apps which are provided by plugins.
    """
    cmd = 'list_apps'

    if labels:
        cmd += ' --labels'
    if plugins_only:
        cmd += ' --plugins-only'
    if exclude_plugins:
        cmd += ' --exclude-plugins'

    result = manage(c, cmd, pty=False, hide=True)
    output = result.stdout.strip()

    # Look for the expected pattern
    match = re.findall(r'>>> (.*) <<<', output)

    if not match:
        raise ValueError(f"Unexpected output from 'list_apps' command: {output}")

    # An empty list is output as '>>>  <<<' - filter out the empty string
    return [app for app in match[0].split(',') if app]


def run_install(
    c,
    uv: bool,
    install_file: Path,
    run_preflight=True,
    version_check=False,
    pinned=True,
    verbose: bool = False,
):
    """Run the installation of python packages from a requirements file.

    Arguments:
        c: Command line context.
        uv: Whether to use UV (experimental package manager) instead of pip.
        install_file: Path to the requirements file to install from.
        run_preflight: Whether to run the preflight installation step (installing pip/uv itself). Default is True.
        version_check: Whether to check for a version-specific requirements file. Default is False.
        pinned: Whether to use the --require-hashes option when installing packages. Default is True.
        verbose: Whether to print verbose output from pip install commands. Default is False.
    """
    if version_check:
        # Test if there is a version specific requirements file
        sys_ver_s = python_version().split('.')
        sys_string = f'{sys_ver_s[0]}.{sys_ver_s[1]}'
        install_file_vers = install_file.parent.joinpath(
            f'{install_file.stem}-{sys_string}{install_file.suffix}'
        )
        if install_file_vers.exists():
            install_file = install_file_vers
            info(f"Using version-specific requirements file '{install_file_vers}'")

    info(f"Installing required python packages from '{install_file}'")
    if not Path(install_file).is_file():
        raise FileNotFoundError(f"Requirements file '{install_file}' not found")

    # Install required Python packages with PIP
    if not uv:
        # Optionally run preflight first
        if run_preflight:
            run(
                c,
                f'pip3 install --no-cache-dir --disable-pip-version-check -U pip setuptools {"" if verbose else "--quiet"}',
            )
            info('Installed package manager')

        run(
            c,
            f'pip3 install --no-cache-dir --disable-pip-version-check -U {"--require-hashes" if pinned else ""} -r {install_file} {"" if verbose else "--quiet"}',
        )
    else:
        if run_preflight:
            run(
                c,
                f'pip3 install --no-cache-dir --disable-pip-version-check -U uv setuptools {"" if verbose else "--quiet"}',
            )
            info('Installed package manager')
        run(
            c,
            f'uv pip install -U {"--require-hashes" if pinned else ""} -r {install_file} {"" if verbose else "--quiet"}',
        )


def yarn(c, cmd):
    """Runs a given command against the yarn package manager.

    Args:
        c: Command line context.
        cmd: Yarn command to run.
    """
    path = local_dir().joinpath('src', 'frontend')
    run(c, cmd, path, False)


def node_available(versions: bool = False, bypass_yarn: bool = False):
    """Checks if the frontend environment (ie node and yarn in bash) is available."""

    def ret(val, val0=None, val1=None):
        if versions:
            return val, val0, val1
        return val

    def check(cmd):
        try:
            return str(
                subprocess.check_output([cmd], stderr=subprocess.STDOUT, shell=True),
                encoding='utf-8',
            ).strip()
        except subprocess.CalledProcessError:
            return None
        except FileNotFoundError:
            return None

    yarn_version = check('yarn --version')
    node_version = check('node --version')

    # Either yarn is available or we don't care about yarn
    yarn_passes = bypass_yarn or yarn_version

    # Print a warning if node is available but yarn is not
    if node_version and not yarn_passes:
        warning(
            'Node is available but yarn is not. Install yarn if you wish to build the frontend.'
        )

    # Return the result
    return ret(yarn_passes and node_version, node_version, yarn_version)


@state_logger
def check_file_existence(filename: Path, overwrite: bool = False):
    """Checks if a file exists and asks the user if it should be overwritten.

    Args:
        filename (str): Name of the file to check.
        overwrite (bool, optional): Overwrite the file without asking. Defaults to False.
    """
    if filename.is_file() and overwrite is False:
        response = input(
            'Warning: file already exists. Do you want to overwrite? [y/N]: '
        )
        response = str(response).strip().lower()

        if response not in ['y', 'yes']:
            error('Cancelled export operation')
            sys.exit(1)


@task(help={'verbose': 'Print verbose output from the command'})
@state_logger
def wait(c, verbose: bool = False):
    """Wait until the database connection is ready."""
    return manage(c, 'wait_for_db', verbose=verbose)


# Install tasks
# region tasks
@task(
    help={
        'uv': 'Use UV (experimental package manager)',
        'verbose': 'Print verbose output from installation commands',
    }
)
@state_logger
def plugins(c, uv: bool = False, verbose: bool = False):
    """Installs all plugins as specified in 'plugins.txt'."""
    from src.backend.InvenTree.InvenTree.config import (  # type: ignore[import]
        get_plugin_file,
    )

    run_install(
        c, uv, get_plugin_file(), run_preflight=False, pinned=False, verbose=verbose
    )

    # Collect plugin static files
    manage(c, 'collectplugins', verbose=verbose)


@task(
    help={
        'uv': 'Use UV package manager (experimental)',
        'skip_plugins': 'Skip plugin installation',
        'dev': 'Install development requirements instead of production requirements',
        'verbose': 'Print verbose output from pip install commands',
    }
)
@state_logger
def install(
    c,
    uv: bool = False,
    skip_plugins: bool = False,
    dev: bool = False,
    verbose: bool = False,
):
    """Install required python packages for InvenTree.

    Arguments:
        c: Command line context.
        uv: Use UV package manager (experimental) instead of pip. Default is False.
        skip_plugins: Skip plugin installation. Default is False.
        dev: Install development requirements instead of production requirements. Default is False.
        verbose: Print verbose output from pip install commands. Default is False.
    """
    info('Installing required python packages...')

    if dev:
        run_install(
            c,
            uv,
            local_dir().joinpath('src/backend/requirements-dev.txt'),
            version_check=True,
            verbose=verbose,
        )
        success('Dependency installation complete')
        return

    # Ensure path is relative to *this* directory
    run_install(
        c,
        uv,
        local_dir().joinpath('src/backend/requirements.txt'),
        version_check=True,
        verbose=verbose,
    )

    # Run plugins install
    if not skip_plugins:
        plugins(c, uv=uv, verbose=verbose)

    # Compile license information
    lic_path = manage_py_dir().joinpath('InvenTree', 'licenses.txt')
    run(
        c,
        f'pip-licenses --format=json --with-license-file --no-license-path > {lic_path}',
    )

    if not lic_path.exists() or lic_path.stat().st_size == 0:
        raise FileNotFoundError(f"License file was not generated at '{lic_path}'")

    success('Dependency installation complete')


# Default locations for InvenTree data files
DEFAULT_DATA_DIR = '/opt/inventree/data'


def create_default_config(config_file: Path, options: dict):
    """Create a new configuration file, based on the provided template.

    Arguments:
        config_file: Path of the configuration file to create. Must not already exist.
        options: Mapping of configuration key (e.g. 'static_root') to file or directory path.
    """
    content = (
        manage_py_dir().joinpath('config_template.yaml').read_text(encoding='utf-8')
    )

    for key, path in options.items():
        # A JSON string is also a valid (escaped) YAML string
        line = f'{key}: {json.dumps(str(path))}'
        content, count = re.subn(
            rf'^#\s*{key}:.*$', lambda _, line=line: line, content, flags=re.MULTILINE
        )

        if count != 1:
            raise Exit(f"Could not set '{key}' in the configuration template", code=1)

    config_file.parent.mkdir(parents=True, exist_ok=True)

    # Mode 'x' ensures that an existing file is never overwritten
    with open(config_file, 'x', encoding='utf-8') as f:
        f.write(content)


@task(
    help={
        'data_dir': f'Directory for InvenTree data files - static, media and backup (default: {DEFAULT_DATA_DIR})',
        'config_dir': "Directory for configuration and key files (default: 'config' directory within the source code)",
        'uv': 'Use UV package manager (experimental)',
        'verbose': 'Print verbose output from pip install commands',
    }
)
@state_logger
def setup(
    c,
    data_dir: str = DEFAULT_DATA_DIR,
    config_dir: str = '',
    uv: bool = False,
    verbose: bool = False,
):
    """Perform first-time setup of a bare metal InvenTree installation.

    Installs the required python packages, and creates the configuration file,
    key files and data directories. Existing files are never overwritten.
    """
    if install_type := get_install_type():
        raise Exit(
            f"The 'setup' task is only for bare metal installations (detected install type: '{install_type}')",
            code=1,
        )

    data_path = Path(data_dir).expanduser().resolve()

    # Options to write to a new configuration file
    new_options = {}

    if config_dir:
        config_path = Path(config_dir).expanduser().resolve()
        os.environ['INVENTREE_CONFIG_FILE'] = str(config_path.joinpath('config.yaml'))

        # Key files are not stored alongside the configuration file, unless specified.
        # (The plugins file is always stored alongside the configuration file)
        for key, env, filename in [
            ('secret_key_file', 'INVENTREE_SECRET_KEY_FILE', 'secret_key.txt'),
            ('oidc_private_key_file', 'INVENTREE_OIDC_PRIVATE_KEY_FILE', 'oidc.pem'),
        ]:
            if not os.environ.get(env):
                new_options[key] = config_path.joinpath(filename)

    # Plugins cannot be installed until InvenTree has been configured
    install(c, uv=uv, skip_plugins=True, verbose=verbose)

    # Python packages may have just been installed into the running environment
    importlib.invalidate_caches()

    from src.backend.InvenTree.InvenTree.config import (  # type: ignore[import]
        get_config_file,
        get_oidc_private_key,
        get_plugin_file,
        get_secret_key,
        get_setting,
    )

    # Storage directories: config key -> (environment variable, default path)
    storage = {
        'static_root': ('INVENTREE_STATIC_ROOT', data_path.joinpath('static')),
        'media_root': ('INVENTREE_MEDIA_ROOT', data_path.joinpath('media')),
        'backup_dir': ('INVENTREE_BACKUP_DIR', data_path.joinpath('backup')),
    }

    # Options which must be provided before InvenTree can start
    missing = []

    config_file = get_config_file(create=False)
    config_exists = config_file.exists()

    try:
        # Create the directories first: if this fails, no configuration file is written,
        # and the task can be run again with a different location
        for key, (env, default_path) in storage.items():
            # Note: get_setting would create a default configuration file if none exists
            path = get_setting(env, key) if config_exists else os.environ.get(env)

            if not path:
                path = default_path

                if config_exists:
                    missing.append(f'{key}: {json.dumps(str(path))}')
                else:
                    new_options[key] = path

            path = Path(path).resolve()

            # Backups contain a full copy of the database, so are kept private
            path.mkdir(
                mode=0o700 if key == 'backup_dir' else 0o777,
                parents=True,
                exist_ok=True,
            )
            info(f"Using '{path}' for {key}")

        # Config and key files contain secrets: only the current user may read them.
        umask = os.umask(0o077)

        try:
            if config_exists:
                warning(
                    f"Configuration file '{config_file}' already exists - not modified"
                )
            else:
                create_default_config(config_file, new_options)
                success(f"Created configuration file '{config_file}'")

            # Each of these functions creates the file if it does not already exist
            get_plugin_file()
            get_secret_key(return_path=True)
            get_oidc_private_key(return_path=True)
        finally:
            os.umask(umask)
    except OSError as exc:
        raise Exit(
            f"Could not create '{exc.filename}': {exc.strerror} - check that the current user can write to this location, or specify a different location with --data-dir or --config-dir",
            code=1,
        )

    # The database must be configured manually, in the config file or environment
    engine = str(get_setting('INVENTREE_DB_ENGINE', 'database.engine') or '').lower()

    required = [
        ('INVENTREE_DB_ENGINE', 'database.engine'),
        ('INVENTREE_DB_NAME', 'database.name'),
        ('INVENTREE_SITE_URL', 'site_url'),
    ]

    if 'sqlite' not in engine:
        required[2:2] = [
            ('INVENTREE_DB_USER', 'database.user'),
            ('INVENTREE_DB_PASSWORD', 'database.password'),
        ]

    for env, key in required:
        if not get_setting(env, key):
            missing.append(key)


@task(
    help={
        'tests': 'Set up test dataset at the end',
        'verbose': 'Print verbose output from commands',
    }
)
def setup_dev(c, tests: bool = False, verbose: bool = False):
    """Sets up everything needed for the dev environment."""
    # Install required Python packages with PIP
    install(c, uv=False, skip_plugins=True, dev=True, verbose=verbose)

    # Install prek hook
    info('Installing prek for checks before git commits...')
    run(c, 'prek install')
    success('prek set up complete')

    # Set up test-data if flag is set
    if tests:
        setup_test(c, verbose=verbose)


# Setup / maintenance tasks


@task
def shell(c):
    """Launch a Django shell."""
    manage(c, 'shell', pty=True)


@task
def superuser(c):
    """Create a superuser/admin account for the database."""
    manage_interactive('createsuperuser')


@task
def rebuild_models(c):
    """Rebuild database models with MPTT structures."""
    info('Rebuilding internal database structures')
    manage(c, 'rebuild_models', pty=True)


@task
def rebuild_thumbnails(c):
    """Rebuild missing image thumbnails."""
    from src.backend.InvenTree.InvenTree.config import (  # type: ignore[import]
        get_media_dir,
    )

    info(f'Rebuilding image thumbnails in {get_media_dir()}')
    manage(c, 'rebuild_thumbnails', pty=True)


@task
@state_logger
def clean_settings(c):
    """Clean the setting tables of old settings."""
    info('Cleaning old settings from the database...')
    manage(c, 'clean_settings')
    success('Settings cleaned successfully')


@task(
    help={
        'mail': "mail of the user who's MFA should be disabled",
        'username': "username of the user who's MFA should be disabled",
    }
)
def remove_mfa(c, mail='', username=''):
    """Remove MFA for a user."""
    if not mail and not username:
        warning('You must provide a users mail or username')
        return

    manage(c, f'remove_mfa --mail {mail} --username {username}')


@task(
    help={
        'frontend': 'Build the frontend',
        'clear': 'Remove existing static files',
        'skip_plugins': 'Ignore collection of plugin static files',
    }
)
@state_logger
def static(c, frontend=False, clear=True, skip_plugins=False):
    """Copies required static files to the STATIC_ROOT directory, as per Django requirements."""
    if frontend and node_available():
        frontend_compile(c)

    info('Collecting static files...')

    cmd = 'collectstatic --no-input --verbosity 0'

    if clear:
        cmd += ' --clear'

    manage(c, cmd)

    # Collect plugin static files
    if not skip_plugins:
        manage(c, 'collectplugins')

    success('Static files collected successfully')


@task
def translate(c, ignore_static=False, no_frontend=False):
    """Rebuild translation source files. Advanced use only!

    Note: This command should not be used on a local install,
    it is performed as part of the InvenTree translation toolchain.
    """
    info('Building translation files')

    # Translate applicable .py / .html / .js files
    manage(c, 'makemessages --all -e py,html,js --no-wrap')
    manage(c, 'compilemessages')

    if not no_frontend and node_available():
        frontend_compile(c, extract=True)

    # Update static files
    if not ignore_static:
        static(c)

    success('Translation files built successfully')


@task(help={'verbose': 'Print verbose output'})
@state_logger('backend_trans')
def backend_trans(c, verbose: bool = False):
    """Compile backend Django translation files."""
    info('Compiling backend translations...')
    manage(c, 'compilemessages', verbose=verbose)
    success('Backend translations compiled successfully')


@task(help={'verbose': 'Print verbose output'})
@state_logger('backend_compilemessages')
def backend_compilemessages(c, verbose: bool = False):
    """Compile backend Django translation files without loading InvenTree settings."""
    info('Compiling backend translations...')

    cmd = 'python3 -m django compilemessages'

    if verbose:
        cmd += ' -v 1'
    else:
        cmd += ' -v 0'

    run(c, cmd, manage_py_dir())
    success('Backend translations compiled successfully')


def backup_path_env(path: str, create: bool = False) -> dict:
    """Return the environment variables required to use a custom backup directory.

    The specified local directory is used in place of the configured backup storage.

    Arguments:
        path: Path to the backup directory (relative paths are resolved against the InvenTree directory)
        create: Create the directory if it does not exist
    """
    backup_dir = local_dir().joinpath(Path(path).expanduser()).resolve()

    if backup_dir.exists() and not backup_dir.is_dir():
        raise Exit(f"ERROR: Backup path '{backup_dir}' is not a directory")

    if create:
        backup_dir.mkdir(parents=True, exist_ok=True)
    elif not backup_dir.exists():
        raise Exit(f"ERROR: Backup path '{backup_dir}' does not exist")

    return {
        'INVENTREE_BACKUP_STORAGE': 'django.core.files.storage.FileSystemStorage',
        'INVENTREE_BACKUP_OPTIONS': json.dumps({'location': str(backup_dir)}),
    }


@task(
    help={
        'clean': 'Clean up old backup files',
        'compress': 'Compress the backup files',
        'encrypt': 'Encrypt the backup files (requires GPG recipient to be set)',
        'path': 'Specify directory for generated backup files (leave blank for default directory)',
        'quiet': 'Suppress informational output (only show errors)',
        'skip_db': 'Skip database backup step (only backup media files)',
        'skip_media': 'Skip media backup step (only backup database files)',
    }
)
@state_logger
def backup(
    c,
    clean: bool = False,
    compress: bool = True,
    encrypt: bool = False,
    path=None,
    quiet: bool = False,
    skip_db: bool = False,
    skip_media: bool = False,
):
    """Backup the database and media files."""
    cmd = '--noinput -v 2'

    if compress:
        cmd += ' --compress'

    if encrypt:
        cmd += ' --encrypt'

    # A custom backup directory can be specified here
    # If not specified, the configured backup storage is used
    env = backup_path_env(path, create=True) if path else {}

    if quiet:
        cmd += ' --quiet'

    if skip_db:
        info('Skipping database backup...')
    else:
        info('Backing up InvenTree database...')
        manage(c, f'dbbackup {cmd}', env=env)

        if clean:
            # 'dbbackup --clean' never removes InvenTree database backups
            # (it filters by database key, which is not in the filename)
            info('Cleaning up old database backups...')
            clean_cmd = 'cleanbackups'
            if compress:
                clean_cmd += ' --compress'
            if encrypt:
                clean_cmd += ' --encrypt'
            manage(c, clean_cmd, env=env)

    if skip_media:
        info('Skipping media backup...')
    else:
        info('Backing up InvenTree media files...')
        manage(c, f'mediabackup {cmd}{" --clean" if clean else ""}', env=env)

    if not skip_db or not skip_media:
        success('Backup completed successfully')


@task(
    help={
        'path': 'Specify directory to locate backup files (leave blank for default directory)',
        'db_file': 'Specify filename of compressed database archive (leave blank to use most recent backup)',
        'decrypt': 'Decrypt the backup files (requires GPG recipient to be set)',
        'media_file': 'Specify filename of compressed media archive (leave blank to use most recent backup)',
        'skip_db': 'Do not import database archive (media restore only)',
        'skip_media': 'Do not import media archive (database restore only)',
        'uncompress': 'Uncompress the backup files before restoring (default behavior)',
        'restore_allow_newer_version': 'Allow restore from a newer version backup (use with caution)',
        'replace_media': 'Replace existing media files with the files from the backup (default = False)',
    }
)
def restore(
    c,
    path=None,
    db_file=None,
    media_file=None,
    decrypt: bool = False,
    skip_db: bool = False,
    skip_media: bool = False,
    uncompress: bool = True,
    restore_allow_newer_version: bool = False,
    replace_media: bool = False,
):
    """Restore the database and media files."""
    base_cmd = '--noinput -v 2'

    env = {}

    if restore_allow_newer_version:
        env['INVENTREE_BACKUP_RESTORE_ALLOW_NEWER_VERSION'] = 'True'

    if uncompress:
        base_cmd += ' --uncompress'

    if decrypt:
        base_cmd += ' --decrypt'

    if path:
        env.update(backup_path_env(path))

    if skip_db:
        info('Skipping database archive...')
    else:
        info('Restoring InvenTree database')
        cmd = f'dbrestore {base_cmd}'

        if db_file:
            cmd += f' -i {db_file}'

        manage(c, cmd, env=env)

    if skip_media:
        info('Skipping media restore...')
    else:
        info('Restoring InvenTree media files')
        cmd = f'mediarestore {base_cmd}'

        if replace_media:
            cmd += ' --replace'
        else:
            info(
                'Existing media files will not be replaced (use --replace-media to replace them)'
            )

        if media_file:
            cmd += f' -i {media_file}'

        manage(c, cmd, env=env)


@task()
@state_logger
def listbackups(c):
    """List available backup files."""
    info('Finding available backup files...')
    manage(c, 'listbackups')


def update_migration_manifest():
    """Regenerate the manifest of migration files which ship with InvenTree.

    The manifest is used to detect migration files which are not part of a release (INVE-E22).
    It is loaded directly from its file, as it does not depend on Django.
    """
    import importlib.util

    module_path = manage_py_dir().joinpath('InvenTree', 'migration_manifest.py')
    spec = importlib.util.spec_from_file_location('migration_manifest', module_path)
    migration_manifest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration_manifest)

    if migration_manifest.write_manifest():
        warning(
            f'Updated migration manifest: {migration_manifest.MANIFEST_FILE} - commit this file along with the migration files'
        )
    else:
        info('Migration manifest is up to date')


@task(
    pre=[wait],
    post=[rebuild_models, rebuild_thumbnails],
    help={
        'verbose': 'Print verbose output from migration commands',
        'detect': 'Detect and create new migrations based on changes to models, and update the migration manifest (development only)',
    },
)
@state_logger
def migrate(c, detect: bool = False, verbose: bool = False):
    """Performs database migrations. This is a critical step if the database schema has been altered.

    Arguments:
        c: Command line context.
        detect: Whether to detect and create new migrations based on changes to models,
            and update the migration manifest. Development use only. Default is False.
        verbose: Whether to print verbose output from migration commands. Default is False.
    """
    info('Running InvenTree database migrations...')

    if detect:
        manage(c, 'makemigrations --traceback', verbose=verbose)
        update_migration_manifest()

    manage(c, 'runmigrations', pty=True, verbose=verbose)
    manage(c, 'migrate --run-syncdb --traceback', verbose=verbose)
    manage(
        c,
        'remove_stale_contenttypes --include-stale-apps --no-input --traceback',
        pty=True,
        verbose=verbose,
    )

    success('InvenTree database migrations completed')


@task(help={'app': 'Specify an app to show migrations for (leave blank for all apps)'})
def showmigrations(c, app=''):
    """Show the migration status of the database."""
    manage(c, f'showmigrations {app}', pty=True)


@task(
    post=[clean_settings],
    help={
        'skip_backup': 'Skip database backup step (advanced users)',
        'backend': 'Force backend translation compilation step (ignores INVENTREE_DOCKER)',
        'no_backend': 'Skip backend translation compilation step',
        'frontend': 'Force frontend compilation/download step (ignores INVENTREE_DOCKER)',
        'no_frontend': 'Skip frontend compilation/download step',
        'skip_static': 'Skip static file collection step',
        'uv': 'Use UV (experimental package manager)',
        'verbose': 'Print verbose output from installation commands',
    },
)
@state_logger
def update(
    c,
    skip_backup: bool = False,
    backend: bool = False,
    no_backend: bool = False,
    frontend: bool = False,
    no_frontend: bool = False,
    skip_static: bool = False,
    uv: bool = False,
    verbose: bool = False,
):
    """Update InvenTree installation.

    This command should be invoked after source code has been updated,
    e.g. downloading new code from GitHub.

    The following tasks are performed, in order:

    - install
    - backend_trans (optional)
    - backup (optional)
    - migrate
    - frontend_compile or frontend_download (optional)
    - static (optional)
    - clean_settings
    """
    info('Updating InvenTree installation...')

    frontend_available = True

    # Ensure required components are installed
    install(c, uv=uv, verbose=verbose)

    # Skip backend translation compilation on docker, unless explicitly requested.
    # Users can also forcefully disable the step via `--no-backend`.
    if (is_docker_environment() and not backend) or no_backend:
        if no_backend:
            info('Skipping backend translation compilation (no_backend flag set)')
        else:
            info('Skipping backend translation compilation (INVENTREE_DOCKER flag set)')
    else:
        backend_trans(c, verbose=verbose)

    if not skip_backup:
        backup(c)

    # Perform database migrations
    migrate(c)

    # Stop here if we are not building/downloading the frontend
    # If:
    # - INVENTREE_DOCKER is set (by the docker image eg.) and not overridden by `--frontend` flag
    # - `--no-frontend` flag is set
    if (is_docker_environment() and not frontend) or no_frontend:
        if no_frontend:
            info('Skipping frontend update (no_frontend flag set)')
        else:
            info('Skipping frontend update (INVENTREE_DOCKER flag set)')

        frontend = False
        no_frontend = True
    else:
        info('Updating frontend...')
        # Decide if we should compile the frontend or try to download it
        if node_available(bypass_yarn=True):
            frontend_compile(c)
        else:
            try:
                frontend_download(c)
            except Exception as exc:
                # The rest of the update must still be completed
                if not isinstance(exc, Exit):
                    error(f'ERROR: Could not download frontend: {exc}')

                frontend_available = False

    if not skip_static:
        # Collect static files
        # Note: frontend has already been compiled if required
        static(c, frontend=False)

    if frontend_available:
        success('InvenTree update complete')
    else:
        # Do not fail here, as this would interrupt the package installer
        warning(
            'InvenTree update complete, but the user interface was NOT updated (INVE-E1)'
        )
        warning(
            '- Refer to the messages above, and to https://docs.inventree.org/en/stable/settings/error_codes/#inve-e1'
        )


# Data tasks
@task(
    help={
        'filename': "Output filename (default = 'data.json')",
        'overwrite': 'Overwrite existing files without asking first (default = False)',
        'include_email': 'Include email logs in the output file (default = False)',
        'include_permissions': 'Include user and group permissions in the output file (default = False)',
        'include_tokens': 'Include API tokens in the output file (default = False)',
        'exclude_plugins': 'Exclude plugin data from the output file (default = False)',
        'exclude_currency': 'Exclude currency exchange rate data from the output file (default = False)',
        'include_sso': 'Include SSO token data in the output file (default = False)',
        'include_session': 'Include user session data in the output file (default = False)',
        'include_remote_addr': 'Include remote IP addresses for audit log entries in the output file (default = False)',
        'prettify': 'Pretty-print the output file with indentation (default = False)',
        'bulk': 'Use bulkdumpdata for improved performance on large datasets (default = False)',
        'verbose': 'Print verbose output from management commands',
        'summary': 'Write a summary of the exported records (record counts and metadata) to the specified JSON file',
    }
)
@state_logger
def export_records(
    c,
    filename='data.json',
    overwrite: bool = False,
    include_email: bool = False,
    include_permissions: bool = False,
    include_tokens: bool = False,
    exclude_plugins: bool = False,
    exclude_currency: bool = False,
    include_sso: bool = False,
    include_session: bool = False,
    include_remote_addr: bool = False,
    prettify: bool = False,
    bulk: bool = False,
    verbose: bool = False,
    summary: Optional[str] = None,
):
    """Export all database records to a file."""
    # Get an absolute path to the file
    target = Path(filename)
    if not target.is_absolute():
        target = local_dir().joinpath(filename).resolve()

    summary_target = None

    if summary:
        summary_target = Path(summary)
        if not summary_target.is_absolute():
            summary_target = local_dir().joinpath(summary).resolve()

    info(f"Exporting database records to file '{target}'")

    wait(c, verbose=verbose)

    check_file_existence(target, overwrite)

    if summary_target:
        check_file_existence(summary_target, overwrite)

    excludes = content_excludes(
        allow_email=include_email,
        allow_tokens=include_tokens,
        allow_plugins=not exclude_plugins,
        allow_currency=not exclude_currency,
        allow_session=include_session,
        allow_sso=include_sso,
    )

    if exclude_plugins:
        # Also exclude any data from apps provided by plugins (AppMixin)
        if plugin_labels := installed_apps(c, labels=True, plugins_only=True):
            info(f'Excluding plugin apps: {", ".join(plugin_labels)}')
            excludes += ' ' + ' '.join(f'--exclude {label}' for label in plugin_labels)

    with tempfile.NamedTemporaryFile(
        suffix='.json', encoding='utf-8', mode='w+t', delete=True
    ) as tmpfile:
        cmd = f"{'bulkdumpdata' if bulk else 'dumpdata'} --natural-foreign --output '{tmpfile.name}' {excludes}"

        if prettify:
            cmd += ' --indent 2'

        # Dump data to temporary file
        manage(c, cmd, pty=True, verbose=verbose)
        info('Running data post-processing step...')

        # Post-process the file, to remove any "permissions" specified for a user or group
        tmpfile.seek(0)
        data = json.loads(tmpfile.read())

    metadata_entry = {
        'metadata': True,
        'comment': 'This file contains a dump of the InvenTree database',
        'exported_at': datetime.datetime.now().isoformat(),
        'exported_at_utc': datetime.datetime.now(datetime.UTC).isoformat(),
        'source_version': get_inventree_version(),
        'api_version': get_inventree_api_version(),
        'django_version': get_django_version(),
        'python_version': python_version(),
        'source_commit': get_commit_hash(),
        'installed_apps': installed_apps(c, exclude_plugins=exclude_plugins),
    }

    def entries_out():
        """Filter and adjust entries as they are written, without ever materializing a second copy of the entire (potentially huge) dataset in memory.

        Yields:
            dict: The next entry to write to the output file.
        """
        yield metadata_entry

        for entry in data:
            model_name = entry.get('model', None)

            # Ignore any temporary settings (start with underscore)
            if model_name in ['common.inventreesetting', 'common.inventreeusersetting']:
                if entry['fields'].get('key', '').startswith('_'):
                    continue

            if include_permissions is False:
                if model_name == 'auth.group':
                    entry['fields']['permissions'] = []

                if model_name == 'auth.user':
                    entry['fields']['user_permissions'] = []

            # Remove remote IP addresses from audit log entries
            if include_remote_addr is False and model_name == 'audit.auditlogentry':
                entry['fields']['remote_addr'] = None

            yield entry

    indent = 2 if prettify else None

    # Number of exported records, for each model type
    record_counts: dict[str, int] = {}

    # Write the processed data to file, one entry at a time - avoids ever
    # holding a second full copy of the (potentially huge) dataset in memory,
    # and avoids a single json.dumps() call across the entire dataset at once
    with open(target, 'w', encoding='utf-8') as f_out:
        f_out.write('[')
        for i, entry in enumerate(entries_out()):
            if i:
                f_out.write(',')
            if prettify:
                f_out.write('\n')
            f_out.write(json.dumps(entry, indent=indent))

            if model_name := entry.get('model'):
                record_counts[model_name] = record_counts.get(model_name, 0) + 1
        if prettify:
            f_out.write('\n')
        f_out.write(']')

    if summary_target:
        info(f"Writing export summary to file '{summary_target}'")

        summary_data = {
            'metadata': metadata_entry,
            'total_records': sum(record_counts.values()),
            'records': dict(sorted(record_counts.items())),
        }

        with open(summary_target, 'w', encoding='utf-8') as f_out:
            json.dump(summary_data, f_out, indent=2)

    success('Data export completed')


def validate_import_metadata(
    c, metadata: dict, strict: bool = False, apps: bool = True, verbose: bool = False
) -> bool:
    """Validate the metadata associated with an import file.

    Arguments:
        c: The context or connection object
        metadata (dict): The metadata to validate
        apps (bool): If True, validate that all apps listed in the metadata are installed in the current environment.
        strict (bool): If True, the import process will fail if any issues are detected.
        verbose (bool): If True, print detailed information during validation.
    """
    if verbose:
        info('Validating import metadata...')

    valid = True

    def metadata_issue(message: str):
        """Handle an issue with the metadata."""
        nonlocal valid
        valid = False

        if strict:
            error(f'INVE-E16 Data Import Error: {message}')
            sys.exit(1)
        else:
            warning(f'INVE-W13 Data Import Warning: {message}')

    if not metadata:
        metadata_issue(
            'No metadata found in the import file - cannot validate source version'
        )
        return False

    source_version = metadata.get('source_version')

    if source_version != get_inventree_version():
        metadata_issue(
            f"Source version '{source_version}' does not match the current InvenTree version '{get_inventree_version()}' - this may lead to issues with the import process"
        )

    if apps:
        local_apps = set(installed_apps(c))
        source_apps = set(metadata.get('installed_apps', []))

        for app in source_apps:
            if app not in local_apps:
                metadata_issue(
                    f"Source app '{app}' is not installed in the current environment - this may break the import process"
                )

    if verbose and valid:
        success('Metadata validation succeeded - no issues detected')

    return valid


# Legacy "consumed" fields on the StockItem model, and the consumer model each one refers to.
# Listed in order of precedence - must match stock migration 0135_migrate_consumed_by
LEGACY_STOCK_CONSUMERS = [
    ('belongs_to', ['stock', 'stockitem']),
    ('sales_order', ['order', 'salesorder']),
    ('consumed_by', ['build', 'build']),
    ('customer', ['company', 'company']),
]


def convert_legacy_stock_record(entry: dict) -> bool:
    """Convert a stock item record which uses the legacy "consumed" fields.

    Data files exported before stock migration 0136 are loaded *after* migrations have run,
    so the data migration never sees them. The legacy fields must be converted here:

    - 'consumed_by' is now a generic reference, and cannot be loaded from an integer value
    - The other fields no longer exist, and would be discarded by --ignore-nonexistent,
      which would incorrectly return consumed items to stock

    Arguments:
        entry: The serialized stock item record (modified in place)

    Returns:
        True if a legacy consumer reference was converted
    """
    fields = entry['fields']
    converted = False

    for field, model_type in LEGACY_STOCK_CONSUMERS:
        value = fields.pop(field, None)

        if value is not None and fields.get('consumed_by_model_type') is None:
            fields['consumed_by_model_type'] = model_type
            fields['consumed_by_model_id'] = value
            converted = True

    return converted


@task(
    help={
        'filename': 'Input filename',
        'clear': 'Clear existing data before import',
        'strict': 'Strict mode - fail if any issues are detected with the metadata (default = False)',
        'ignore_nonexistent': 'Ignore non-existent database models (default = False)',
        'exclude_plugins': 'Exclude plugin data from the import process (default = False)',
        'skip_migrations': 'Skip the migration step after clearing data (default = False)',
        'verbose': 'Print verbose output from management commands',
        'bulk': 'Use the faster bulkloaddata command instead of loaddata (default = False)',
        'ignore_conflicts': 'Skip records that violate a unique constraint, instead of raising an error (requires --bulk, default = False)',
        'rebuild_trees': 'Rebuild MPTT tree structures after import (default = True)',
        'rebuild_images': 'Rebuild image thumbnails after import (default = True)',
    },
    pre=[wait],
    post=[],
)
@state_logger
def import_records(
    c,
    filename='data.json',
    clear: bool = False,
    strict: bool = False,
    exclude_plugins: bool = False,
    ignore_nonexistent: bool = False,
    skip_migrations: bool = False,
    verbose: bool = False,
    bulk: bool = False,
    ignore_conflicts: bool = False,
    rebuild_trees: bool = True,
    rebuild_images: bool = True,
):
    """Import database records from a file."""
    # Get an absolute path to the supplied filename
    target = Path(filename)

    if not target.is_absolute():
        target = local_dir().joinpath(filename)

    if not target.exists():
        error(f"ERROR: File '{target}' does not exist")
        sys.exit(1)

    if ignore_conflicts and not bulk:
        warning('--ignore-conflicts has no effect without --bulk - ignoring')
        ignore_conflicts = False

    if clear:
        delete_data(c, force=True, migrate=True, verbose=verbose)

    if not skip_migrations:
        migrate(c, verbose=verbose)

    info(f"Importing database records from '{target}'")

    with open(target, encoding='utf-8') as f_in:
        try:
            data = json.loads(f_in.read())
        except json.JSONDecodeError as exc:
            error(f'ERROR: Failed to decode JSON file: {exc}')
            sys.exit(1)

    # Separate out the data into different categories, to ensure they are loaded in the correct order
    auth_data = []
    common_data = []
    plugin_data = []
    all_data = []

    # A dict containing metadata associated with the data file
    metadata = {}

    # When excluding plugins, records belonging to plugin-provided apps (AppMixin)
    # must also be skipped - those apps will not be installed in the target
    # environment (as the plugin configs are not imported), and so the records
    # would otherwise fail with "Invalid model identifier"
    local_app_labels: Optional[set[str]] = None
    skipped_records: dict[str, int] = {}

    if exclude_plugins:
        local_app_labels = set(installed_apps(c, labels=True))

    def load_data(
        title: str,
        data: list[dict],
        app: Optional[str] = None,
        excludes: Optional[list[str]] = None,
    ) -> tempfile.NamedTemporaryFile:
        """Helper function to save data to a temporary file, and then load into the database."""
        nonlocal ignore_nonexistent
        nonlocal verbose
        nonlocal bulk
        nonlocal ignore_conflicts
        nonlocal c

        # Skip if there is no data to load
        if len(data) == 0:
            return

        info(f'Loading {len(data)} {title} records...')

        with tempfile.NamedTemporaryFile(
            suffix='.json', mode='w', encoding='utf-8', delete=False
        ) as f_out:
            f_out.write(json.dumps(data, indent=2))

        cmd = (
            f'{"bulkloaddata" if bulk else "loaddata"} {f_out.name} -v 0 --force-color'
        )

        if app:
            cmd += f' --app {app}'

        if ignore_nonexistent:
            cmd += ' --ignorenonexistent'

        if bulk and ignore_conflicts:
            cmd += ' --ignore-conflicts'

        # A set of content types to exclude from the import process
        if excludes:
            cmd += f' {excludes}'

        manage(c, cmd, pty=True, verbose=verbose)

    # Number of stock items converted from the legacy "consumed" fields
    legacy_stock_count = 0

    # Iterate through each entry in the provided data file, and separate out into different categories based on the model type
    for entry in data:
        # Metadata needs to be extracted first
        if entry.get('metadata', False):
            metadata = entry
            continue

        if model := entry.get('model', None):
            if exclude_plugins:
                app_label = model.split('.')[0]

                # Skip records for apps which are not installed (i.e. plugin apps)
                if app_label not in local_app_labels:
                    skipped_records[model] = skipped_records.get(model, 0) + 1
                    continue

                # Remove references to plugin configs which are not being imported
                if model == 'common.selectionlist':
                    entry['fields']['source_plugin'] = None

            # Clear out any permissions specified for a group
            # (these are regenerated after import)
            if model == 'auth.group':
                entry['fields']['permissions'] = []

            # Clear out any permissions specified for a user
            # (these are regenerated after import)
            if model == 'auth.user':
                entry['fields']['user_permissions'] = []

            # Convert any legacy "consumed" fields on stock items
            if model == 'stock.stockitem' and convert_legacy_stock_record(entry):
                legacy_stock_count += 1

            # Handle certain model types separately, to ensure they are loaded in the correct order
            if model.startswith(('auth.', 'users.')):
                auth_data.append(entry)
            elif model.startswith('common.'):
                common_data.append(entry)
            elif model.startswith('plugin.'):
                plugin_data.append(entry)
            else:
                all_data.append(entry)
        else:
            error(
                f'{"ERROR" if strict else "WARNING"}: Invalid entry in data file - missing "model" key'
            )
            print(entry)
            if strict:
                sys.exit(1)

    for model, count in sorted(skipped_records.items()):
        warning(
            f"Skipping {count} '{model}' records - app is not installed (--exclude-plugins)"
        )

    if legacy_stock_count:
        info(f'Converted {legacy_stock_count} stock items from legacy consumed fields')

    # Check the metadata associated with the imported data
    # Do not validate the 'apps' list yet - as the plugins have not yet been loaded
    validate_import_metadata(c, metadata, strict=strict, apps=False)

    # Load the temporary files in order
    load_data('auth', auth_data)
    load_data('common', common_data, app='common')

    if not exclude_plugins:
        load_data('plugins', plugin_data, app='plugin')

        if len(plugin_data) > 0 and not skip_migrations:
            # Now that the plugins have been loaded, run database migrations again to ensure any new plugins have their database schema up to date
            migrate(c)

    # Run validation again - ensure that the plugin apps have been loaded correctly
    validate_import_metadata(c, metadata, strict=strict, apps=True)

    load_data('remaining', all_data, excludes=content_excludes(allow_auth=False))

    if rebuild_trees:
        rebuild_models(c)

    if rebuild_images:
        rebuild_thumbnails(c)

    success('Data import completed')


@task(
    help={
        'force': 'Force deletion of all data without confirmation',
        'migrate': 'Run migrations before deleting data (default = False)',
        'verbose': 'Print verbose output from management commands',
    }
)
def delete_data(c, force: bool = False, migrate: bool = False, verbose: bool = False):
    """Delete all database records!

    Warning: This will REALLY delete all records in the database!!
    """
    info('Deleting existing data from InvenTree database...')

    if migrate:
        manage(c, 'migrate --run-syncdb --traceback', verbose=verbose)

    if force:
        manage(c, 'flush --traceback --noinput', verbose=verbose)
    else:
        manage_interactive('flush --traceback', verbose=verbose)

    success('Existing data deleted')


@task(
    post=[rebuild_models, rebuild_thumbnails],
    help={
        'clear': 'Clear existing data before importing fixtures',
        'verbose': 'Print verbose output from management commands',
    },
)
def import_fixtures(c, clear: bool = False, verbose: bool = False):
    """Import fixture data into the database.

    This command imports all existing test fixture data into the database.

    Warning:
        - Intended for testing / development only!
        - Running this command may overwrite existing database data!!
        - Don't say you were not warned...
    """
    if clear:
        delete_data(c, force=True, verbose=verbose)

    fixtures = [
        # Build model
        'build',
        # Common models
        'settings',
        # Company model
        'company',
        'price_breaks',
        'supplier_part',
        # Order model
        'order',
        # Part model
        'bom',
        'category',
        'params',
        'part',
        'test_templates',
        # Stock model
        'location',
        'stock_tests',
        'stock',
        # Users
        'users',
    ]

    command = 'loaddata ' + ' '.join(fixtures)

    manage(c, command, pty=True, verbose=verbose)


# Execution tasks


@task(
    pre=[wait],
    help={
        'address': 'Server address:port (default=0.0.0.0:8000)',
        'workers': 'Specify number of worker threads (override config file)',
    },
)
def gunicorn(c, address='0.0.0.0:8000', workers=None):
    """Launch a gunicorn webserver.

    Note: This server will not auto-reload in response to code changes.
    """
    config_file = manage_py_dir().joinpath('gunicorn.conf.py')
    cmd = f'gunicorn -c {config_file} InvenTree.wsgi -b {address} --chdir {manage_py_dir()}'

    if workers:
        cmd += f' --workers={workers}'

    info(f'Starting Gunicorn Server: {cmd}')
    run(c, cmd, pty=True)


@task(
    pre=[wait],
    help={
        'address': 'Server address:port (default=0.0.0.0:8000)',
        'no_reload': 'Do not automatically reload the server in response to code changes',
        'no_threading': 'Disable multi-threading for the development server',
    },
)
def server(c, address='0.0.0.0:8000', no_reload=False, no_threading=False):
    """Launch a (development) server using Django's in-built webserver.

    - This is *not* sufficient for a production installation.
    - The default address exposes the server on all network interfaces.
    """
    cmd = f'runserver {address}'

    if no_reload:
        cmd += ' --noreload'

    if no_threading:
        cmd += ' --nothreading'

    manage(c, cmd, pty=True)


@task(pre=[wait], help={'verbose': 'Print verbose output from the command'})
def worker(c, verbose: bool = False):
    """Run the InvenTree background worker process.

    Launches a django-q2 cluster to process background tasks.
    Ref: https://django-q2.readthedocs.io
    """
    manage(c, 'qcluster', pty=True, verbose=verbose)


@task(help={'timeout': 'Maximum minutes since last heartbeat (default: 3)'})
def worker_health(c, timeout: int = 3):
    """Check if the background worker is healthy by reading the heartbeat file.

    Exits 0 if the worker has run within the last TIMEOUT minutes, 1 otherwise.
    No Django startup or database access is required.
    """
    heartbeat_file = Path(tempfile.gettempdir()) / 'inventree_worker_heartbeat'

    if heartbeat_file.exists():
        try:
            age_seconds = time.time() - float(heartbeat_file.read_text().strip())
            if age_seconds < timeout * 60:
                success(
                    f'Worker is healthy (last heartbeat {int(age_seconds) // 60}m {int(age_seconds) % 60}s ago)'
                )
                return
            warning(
                f'Heartbeat file is stale ({int(age_seconds) // 60}m {int(age_seconds) % 60}s old)'
            )
        except Exception as e:
            warning(f'Could not read heartbeat file: {e}')
    else:
        warning(f'Heartbeat file not found: {heartbeat_file}')

    error('Worker health check failed')
    raise Exit(code=1)


@task(
    help={
        'address': 'Server address to check (default: http://localhost:8000)',
        'timeout': 'Request timeout in seconds (default: 5)',
    }
)
def server_health(c, address: str = 'http://localhost:8000', timeout: int = 5):
    """Check if the web server is healthy by requesting /api/system/health/.

    Exits 0 on HTTP 200, 1 otherwise.
    Django startup only required when when INVENTREE_SITE_URL is not set
    and no docker/devcontainer/pkg-installer env vars are set. Django exceptions
    caught and logged as warnings, but do not cause the health check to fail.
    """
    import urllib.error
    import urllib.parse
    import urllib.request

    from src.backend.InvenTree.InvenTree.config import (  # type: ignore[import]
        get_setting,
    )

    url = f'{address.rstrip("/")}/api/system/health/'
    site_url = None

    try:
        site_url = get_setting('INVENTREE_SITE_URL', 'site_url', None)
    except (Exception, SystemExit) as exc:
        warning(f'Could not determine configured site URL: {exc}')

    request = urllib.request.Request(url)

    if site_url and (hostname := urllib.parse.urlparse(site_url).hostname):
        request.add_header('Host', hostname)

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status == 200:
                success(f'Server is healthy ({url})')
                return
            warning(f'Unexpected status {response.status} from {url}')
    except urllib.error.URLError as e:
        warning(f'Could not reach server at {url}: {e.reason}')
    except Exception as e:
        warning(f'Unexpected error checking {url}: {e}')

    error('Server health check failed')
    raise Exit(code=1)


@task(post=[static, server])
def test_translations(c):
    """Add a fictional language to test if each component is ready for translations."""
    import django
    from django.conf import settings

    # setup django
    base_path = Path.cwd()
    new_base_path = pathlib.Path('InvenTree').resolve()
    sys.path.append(str(new_base_path))
    os.chdir(new_base_path)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'InvenTree.settings')
    django.setup()

    # Add language
    info('Add dummy language...')
    manage(c, 'makemessages -e py,html,js --no-wrap -l xx')

    # change translation
    info('Fill in dummy translations...')

    file_path = pathlib.Path(settings.LOCALE_PATHS[0], 'xx', 'LC_MESSAGES', 'django.po')
    new_file_path = Path(str(file_path) + '_new')

    # compile regex
    reg = re.compile(
        r'[a-zA-Z0-9]{1}'  # match any single letter and number
        + r'(?![^{\(\<]*[}\)\>])'  # that is not inside curly brackets, brackets or a tag
        + r'(?<![^\%][^\(][)][a-z])'  # that is not a specially formatted variable with singles
        + r'(?![^\\][\n])'  # that is not a newline
    )
    last_string = ''

    # loop through input file lines
    with open(file_path, encoding='utf-8') as file_org:
        with open(new_file_path, 'w', encoding='utf-8') as file_new:
            for line in file_org:
                if line.startswith('msgstr "'):
                    # write output -> replace regex matches with x in the read in (multi)string
                    file_new.write(f'msgstr "{reg.sub("x", last_string[7:-2])}"\n')
                    last_string = ''  # reset (multi)string
                elif line.startswith('msgid "'):
                    last_string = (
                        last_string + line
                    )  # a new translatable string starts -> start append
                    file_new.write(line)
                else:
                    if last_string:
                        last_string = (
                            last_string + line
                        )  # a string is being read in -> continue appending
                    file_new.write(line)

    # change out translation files
    file_path.rename(str(file_path) + '_old')
    new_file_path.rename(file_path)

    # compile languages
    info('Compile languages ...')
    manage(c, 'compilemessages')

    # reset cwd
    os.chdir(base_path)

    # set env flag
    os.environ['TEST_TRANSLATIONS'] = 'True'


@task(
    help={
        'check': 'Run sanity check on the django install (default = False)',
        'disable_pty': 'Disable PTY',
        'runtest': 'Specify which tests to run, in format <module>.<file>.<class>.<method>',
        'migrations': 'Run migration unit tests',
        'report': 'Display a report of slow tests',
        'coverage': 'Run code coverage analysis (requires coverage package)',
        'translations': 'Compile translations before running tests',
        'keepdb': 'Keep the test database after running tests (default = False)',
        'pytest': 'Use pytest to run tests',
        'parallel': 'Set number of parallel test processes (default = off)',
        'verbosity': 'Verbosity level for test output (default = 1)',
    }
)
def test(
    c,
    check: bool = False,
    disable_pty: bool = False,
    runtest: str = '',
    migrations: bool = False,
    report: bool = False,
    coverage: bool = False,
    translations: bool = False,
    keepdb: bool = False,
    pytest: bool = False,
    parallel: Optional[int] = None,
    verbosity: int = 1,
):
    """Run unit-tests for InvenTree codebase.

    To run only certain test, use the argument --runtest.
    This can filter all the way down to:
        <module>.<file>.<class>.<method>

    Example:
        test --runtest=company.test_api
    will run tests in the company/test_api.py file.
    """
    # Run sanity check on the django install
    if check:
        manage(c, 'check')

    if translations:
        try:
            manage(c, 'compilemessages', pty=True)
        except Exception:
            warning('Failed to compile translations')

    pty = not disable_pty

    tested_apps = ' '.join(builtin_apps())

    cmd = 'test'

    if runtest:
        # Specific tests to run
        cmd += f' {runtest}'
    else:
        # Run all tests
        cmd += f' {tested_apps}'

    if report:
        cmd += ' --slowreport'

    if keepdb:
        cmd += ' --keepdb'

    if migrations:
        cmd += ' --tag migration_test'
    else:
        cmd += ' --exclude-tag migration_test'

    cmd += ' --exclude-tag performance_test'

    cmd += f' --verbosity {verbosity}'

    if parallel:
        cmd += f' --parallel {parallel}'

    if coverage:
        # Run tests within coverage environment, and generate report
        run(c, f'coverage run {manage_py_path()} {cmd}')
        run(c, 'coverage xml -i')
    elif pytest:
        # Use pytest to run the tests
        migrate(c)
        run(c, f'pytest {manage_py_path().parent.parent} --codspeed')
    else:
        # Run simple test runner, without coverage
        manage(c, cmd, pty=pty)


@task(
    help={
        'dev': 'Set up development environment at the end',
        'keep': 'Keep existing demo dataset (do not re-clone)',
        'validate_files': 'Validate media files are correctly copied',
        'use_ssh': 'Use SSH protocol for cloning the demo dataset (requires SSH key)',
        'branch': 'Specify branch of demo-dataset to clone',
        'bulk': 'Use the faster bulkloaddata command when importing records (default = False)',
        'verbose': 'Print verbose output from management commands',
    }
)
def setup_test(
    c,
    ignore_update: bool = False,
    dev: bool = False,
    keep: bool = False,
    validate_files: bool = False,
    use_ssh: bool = False,
    verbose: bool = False,
    path: str = 'inventree-demo-dataset',
    branch: Optional[str] = None,
    bulk: bool = False,
):
    """Setup a testing environment, filled out with demo data."""
    from src.backend.InvenTree.InvenTree.config import (  # type: ignore[import]
        get_media_dir,
    )

    if not ignore_update:
        update(c, verbose=verbose)

    template_dir = local_dir().joinpath(path)

    if not keep:
        # Remove old data directory
        if template_dir.exists():
            run(c, f'rm {template_dir} -r')

        URL = 'https://github.com/inventree/demo-dataset'

        if use_ssh:
            # Use SSH protocol for cloning the demo dataset
            URL = 'git@github.com:inventree/demo-dataset.git'

        if not branch:
            # No branch specified - determine the InvenTree version
            version = get_inventree_version()

            # If the version is a stable release (e.g. "1.4.3")
            # then we can try to use the corresponding branch in the demo-dataset repository
            # (e.g. "1.4.x")
            if re.match(r'^\d+\.\d+\.\d+$', version):
                branch = f'{version.rsplit(".", 1)[0]}.x'

        # InvenTree's trunk branch is named "master", but the demo-dataset
        # repository uses "main" as its trunk branch - map this automatically
        # so CI can pass through the detected target branch unmodified.
        if not branch or branch == 'master':
            branch = 'main'

        if branch != 'main':
            # Stable release branches (e.g. "1.4.x") may not yet exist in the
            # demo-dataset repository (e.g. it has not been backported yet).
            # Fall back to "main" in that case, rather than failing the clone.
            result = c.run(
                f'git ls-remote --heads {URL} {branch}', hide=True, warn=True
            )
            if not result.ok or not result.stdout.strip():
                warning(
                    f"Demo dataset has no branch named '{branch}' - falling back to 'main'"
                )
                branch = 'main'

        # Get test data
        info(f"Cloning demo dataset (branch '{branch}') ...")
        run(c, f'git clone {URL} {template_dir} -b {branch} -v --depth=1')

    # Make sure migrations are done - might have just deleted sqlite database
    if not ignore_update:
        migrate(c, verbose=verbose)

    # Load data
    info('Loading database records ...')
    import_records(
        c,
        filename=template_dir.joinpath('inventree_data.json'),
        clear=True,
        ignore_nonexistent=True,
        bulk=bulk,
        verbose=verbose,
    )

    # Copy media files
    src = template_dir.joinpath('media')
    dst = get_media_dir()
    info(f'Copying media files - "{src}" to "{dst}"')
    shutil.copytree(src, dst, dirs_exist_ok=True)

    if validate_files:
        info(' - Validating media files')
        missing = False
        # Check that the media files are correctly copied across
        for dirpath, _dirnames, filenames in os.walk(src):
            rel_path = os.path.relpath(dirpath, src)
            dst_path = os.path.join(dst, rel_path)

            if not os.path.exists(dst_path):
                error(f' - Missing directory: {dst_path}')
                missing = True
                continue

            for filename in filenames:
                dst_file = os.path.join(dst_path, filename)
                if not os.path.exists(dst_file):
                    missing = True
                    error(f' - Missing file: {dst_file}')

        if missing:
            raise FileNotFoundError('Media files not correctly copied')
        else:
            success(' - All media files correctly copied')

    info('Done setting up test environment...')

    # Set up development setup if flag is set
    if dev:
        setup_dev(c, verbose=verbose)


@task(
    help={
        'filename': "Output filename (default = 'schema.yml')",
        'overwrite': 'Overwrite existing files without asking first (default = off/False)',
        'no_default': 'Do not use default settings for schema (default = off/False)',
    }
)
@state_logger
def schema(
    c, filename='schema.yml', overwrite=False, ignore_warnings=False, no_default=False
):
    """Export current API schema."""
    filename = Path(filename).resolve()
    check_file_existence(filename, overwrite)

    info(f"Exporting schema file to '{filename}'")

    cmd = f'schema --file {filename} --validate --color'

    if not ignore_warnings:
        cmd += ' --fail-on-warn'

    envs = {}
    if not no_default:
        envs['INVENTREE_SITE_URL'] = (
            'http://localhost:8000'  # Default site URL - to ensure server field is stable
        )
        envs['INVENTREE_PLUGINS_ENABLED'] = (
            'False'  # Disable plugins to ensure they are kep out of schema
        )
        envs['INVENTREE_CURRENCY_CODES'] = (
            'AUD,CAD,CNY,EUR,GBP,JPY,NZD,USD'  # Default currency codes to ensure they are stable
        )

    manage(c, cmd, pty=True, env=envs)

    assert filename.exists()

    success(f'Schema export completed: {filename}')


@task
def export_settings_definitions(c, filename='inventree_settings.json', overwrite=False):
    """Export settings definition to a JSON file."""
    filename = Path(filename).resolve()
    check_file_existence(filename, overwrite)

    info(f"Exporting settings definition to '{filename}'...")
    manage(c, f'export_settings_definitions {filename}', pty=True)


@task(help={'basedir': 'Export to a base directory (default = False)'})
def export_definitions(c, basedir: str = ''):
    """Export various definitions."""
    if basedir != '' and basedir.endswith('/') is False:
        basedir += '/'

    base_path = Path(basedir, 'generated').resolve()

    if not base_path.exists():
        info(f'Creating export directory: {base_path}')
        base_path.mkdir(parents=True, exist_ok=True)

    filenames = [
        base_path.joinpath('inventree_settings.json'),
        base_path.joinpath('inventree_tags.yml'),
        base_path.joinpath('inventree_filters.yml'),
        base_path.joinpath('inventree_report_context.json'),
        base_path.joinpath('inventree_status_codes.json'),
        base_path.joinpath('inventree_roles.json'),
        base_path.joinpath('inventree_audited_models.json'),
        base_path.joinpath('inventree_fsm.json'),
    ]

    info('Exporting definitions...')
    export_settings_definitions(c, overwrite=True, filename=filenames[0])

    check_file_existence(filenames[1], overwrite=True)
    manage(c, f'export_tags {filenames[1]}', pty=True)

    check_file_existence(filenames[2], overwrite=True)
    manage(c, f'export_filters {filenames[2]}', pty=True)

    check_file_existence(filenames[3], overwrite=True)
    manage(c, f'export_report_context {filenames[3]}', pty=True)

    check_file_existence(filenames[4], overwrite=True)
    manage(c, f'export_status_codes {filenames[4]}', pty=True)

    check_file_existence(filenames[5], overwrite=True)
    manage(c, f'export_roles {filenames[5]}', pty=True)

    check_file_existence(filenames[6], overwrite=True)
    manage(c, f'export_audited_models {filenames[6]}', pty=True)

    check_file_existence(filenames[7], overwrite=True)
    manage(c, f'export_fsm {filenames[7]}', pty=True)

    info('Exporting definitions complete')


@task(default=True)
def version(c):
    """Show the current version of InvenTree."""
    from src.backend.InvenTree.InvenTree.config import (  # type: ignore[import]
        get_backup_dir,
        get_config_file,
        get_media_dir,
        get_plugin_file,
        get_static_dir,
    )

    # Gather frontend version information
    _, node, yarn = node_available(versions=True)

    invoke_path = Path(invoke.__file__).resolve()

    # Special output messages
    NOT_SPECIFIED = wrap_color('NOT SPECIFIED', '91')
    NA = wrap_color('N/A', '93')

    # Packages mark themselves in the VERSION file, which get_install_type() also checks
    platform = {
        'PKG': 'Package Installer',
        'DOC': 'Docker',
        'DEV': 'Devcontainer',
        'RTD': 'ReadTheDocs',
    }.get(get_install_type(), NOT_SPECIFIED)

    print(
        f"""
InvenTree - inventree.org
The Open-Source Inventory Management System\n

Python paths:
Executable  {sys.executable}
Environment {sys.prefix}
Invoke Tool {invoke_path}

Installation paths:
Base        {local_dir()}
Config      {safe_value(get_config_file)}
Plugin File {safe_value(get_plugin_file) or NOT_SPECIFIED}
Media       {safe_value(lambda: get_media_dir(error=False)) or NOT_SPECIFIED}
Static      {safe_value(lambda: get_static_dir(error=False)) or NOT_SPECIFIED}
Backup      {safe_value(lambda: get_backup_dir(error=False)) or NOT_SPECIFIED}

Versions:
InvenTree   {get_inventree_version() or NOT_SPECIFIED}
API         {get_inventree_api_version() or NOT_SPECIFIED}
Python      {python_version()}
Django      {get_django_version() or NOT_SPECIFIED}
Node        {node if node else NA}
Yarn        {yarn if yarn else NA}

Environment:
Platform    {platform}
Debug       {is_debug_environment()}

Commit hash: {get_commit_hash() or NOT_SPECIFIED}
Commit date: {get_commit_date() or NOT_SPECIFIED}"""
    )
    if is_pkg_installer_by_path():
        print(
            """
You are probably running the package installer / single-line installer. Please mention this in any bug reports!

Use '--list' for a list of available commands
Use '--help' for help on a specific command"""
        )


@task()
def frontend_check(c):
    """Check if frontend is available."""
    print(node_available())


@task(help={'extract': 'Extract translation strings. Default: False'})
@state_logger
def frontend_compile(c, extract: bool = False):
    """Generate react frontend.

    Arguments:
        c: Context variable
        extract (bool): Whether to extract translations from source code. Defaults to False.
    """
    info('Compiling frontend code...')
    frontend_install(c)
    frontend_trans(c, extract=extract)
    frontend_build(c)
    success('Frontend compilation complete')


@task
def frontend_install(c):
    """Install frontend requirements.

    The installed packages must match the lockfile, which is not modified by this task.

    Args:
        c: Context variable
    """
    info('Installing frontend dependencies')
    yarn(c, 'yarn install --frozen-lockfile')


@task(help={'extract': 'Extract translations (changes sourcecode), default: True'})
def frontend_trans(c, extract: bool = True):
    """Compile frontend translations.

    Args:
        c: Context variable
        extract (bool): Whether to extract translations from source code. Defaults to True.
    """
    info('Compiling frontend translations')
    if extract:
        yarn(c, 'yarn run extract')
    yarn(c, 'yarn run compile')


@task
def frontend_build(c):
    """Build frontend.

    Args:
        c: Context variable
    """
    info('Building frontend...')
    yarn(c, 'yarn run build')

    def write_info(path: Path, content: str):
        """Helper function to write version content to file after cleaning it if it exists."""
        if path.exists():
            path.unlink()
        path.write_text(content, encoding='utf-8')

    # Write version marker
    try:
        import src.backend.InvenTree.InvenTree.version as InvenTreeVersion  # type: ignore[import]

        if version_hash := InvenTreeVersion.inventreeCommitHash():
            write_info(version_sha_pth(), version_hash)
        elif version_tag := InvenTreeVersion.inventreeVersion():
            write_info(version_target_pth(), version_tag)
        else:
            warning('No version information available to write frontend version marker')

        # Write source marker
        write_info(
            version_source_pth(),
            f'local build on {datetime.datetime.now().isoformat()}',
        )
    except Exception:
        warning('Failed to write frontend version marker')

    success('Frontend build complete')


@task
def frontend_server(c):
    """Start frontend development server.

    Args:
        c: Context variable
    """
    info('Starting frontend development server')
    yarn(c, 'yarn run compile')
    yarn(c, 'yarn run dev --host')


@task
def frontend_test(c, host: str = '0.0.0.0'):
    """Start the playwright test runner for the frontend code."""
    info('Starting frontend test runner')

    frontend_path = local_dir().joinpath('src', 'frontend').resolve()

    cmd = 'npx playwright test --ui'

    if host:
        cmd += f' --ui-host={host}'

    run(c, cmd, path=frontend_path)


def get_release_tag() -> Optional[str]:
    """Return the release tag (e.g. '1.2.3') of the current git commit, if there is one."""
    try:
        tags = subprocess.check_output(
            ['git', 'tag', '--points-at', 'HEAD', '--sort=-version:refname'],
            cwd=local_dir(),
            encoding='utf-8',
        ).split()
    except Exception:
        return None

    return next((tag for tag in tags if re.fullmatch(r'v?\d+\.\d+\.\d+', tag)), None)


@task(
    help={
        'ref': 'git ref, default: current git ref',
        'tag': 'git tag to look for release',
        'file': 'destination to frontend-build.zip file',
        'repo': 'GitHub repository, default: InvenTree/inventree',
        'extract': 'Also extract and place at the correct destination, default: True',
        'clean': 'Delete old files from InvenTree/web/static/web first, default: True',
    }
)
@state_logger
def frontend_download(
    c,
    ref=None,
    tag=None,
    file=None,
    repo='InvenTree/inventree',
    extract=True,
    clean=True,
):
    """Download a pre-build frontend from GitHub if you dont want to install nodejs on your machine.

    There are 3 possibilities to install the frontend:
    1. invoke frontend-download --ref 01f2aa5f746a36706e9a5e588c4242b7bf1996d5
       if ref is omitted, and the current git commit is a tagged release, the matching release is downloaded (see option 2).
       Otherwise, it tries to auto detect the current git ref via `git rev-parse HEAD`.
       Note: GitHub doesn't allow workflow artifacts to be downloaded from anonymous users, so
             this will output a link where you can download the frontend with a signed in browser
             and then continue with option 3
    2. invoke frontend-download --tag 0.13.0
       Downloads the frontend build from the releases.
    3. invoke frontend-download --file /home/vscode/Downloads/frontend-build.zip
       This will extract your zip file and place the contents at the correct destination
    """
    import functools
    import subprocess
    from tempfile import NamedTemporaryFile
    from zipfile import ZipFile

    import requests

    info('Downloading frontend...')

    # globals
    default_headers = {'Accept': 'application/vnd.github.v3+json'}

    # helper functions
    def find_resource(resource, key, value):
        for obj in resource:
            if obj[key] == value:
                return obj
        return None

    def handle_extract(file):
        # if no extract is requested, exit here
        if not extract:
            return

        dest_path = manage_py_dir().joinpath('web', 'static', 'web')

        # if clean, delete static/web directory
        if clean:
            shutil.rmtree(dest_path, ignore_errors=True)
            dest_path.mkdir(parents=True, exist_ok=True)
            info(f'Cleaned directory: {dest_path}')

        # unzip build to static folder
        with ZipFile(file, 'r') as zip_ref:
            zip_ref.extractall(dest_path)

        info(f'Unzipped downloaded frontend build to: {dest_path}')

    def handle_download(url):
        # download frontend-build.zip to temporary file
        with (
            requests.get(
                url, headers=default_headers, stream=True, allow_redirects=True
            ) as response,
            NamedTemporaryFile(suffix='.zip') as dst,
        ):
            response.raise_for_status()

            # auto decode the gzipped raw data
            response.raw.read = functools.partial(
                response.raw.read, decode_content=True
            )
            with open(dst.name, 'wb') as f:
                shutil.copyfileobj(response.raw, f)
            info(f'Downloaded frontend build to temporary file: {dst.name}')

            handle_extract(dst.name)

    def check_already_current(tag=None, sha=None):
        """Check if the currently available frontend is already the requested one."""
        ref = 'tag' if tag else 'commit'

        if tag:
            current = version_target_pth()
        elif sha:
            current = version_sha_pth()
        else:
            raise ValueError('Either tag or sha needs to be set')

        if not current.exists():
            warning(
                f'Current frontend information for {ref} is not available in {current!s} - this is expected in some cases'
            )
            return False

        current_content = current.read_text().strip()
        ref_value = tag or sha
        if current_content == ref_value:
            info(f'Frontend {ref} is already `{ref_value}`')
            return True
        else:
            info(
                f'Frontend {ref} is not expected `{ref_value}` but `{current_content}` - new version will be downloaded'
            )
            return False

    # if zip file is specified, try to extract it directly
    if file:
        handle_extract(file)
        static(c, frontend=False, skip_plugins=True)
        return

    # check arguments
    if ref is not None and tag is not None:
        error('ERROR: Do not set ref and tag.')
        raise Exit(code=1)

    if ref is None and tag is None:
        # Release builds can be downloaded without a GitHub account
        tag = get_release_tag()

        if tag:
            info(f"Detected release version '{tag}'")

    if ref is None and tag is None:
        try:
            ref = subprocess.check_output(
                ['git', 'rev-parse', 'HEAD'], encoding='utf-8'
            ).strip()
        except Exception:
            # .deb Packages contain extra information in the VERSION file
            content: dict = get_version_vals()
            if is_pkg_installer(content):
                ref = content.get('INVENTREE_COMMIT_SHA')
                info(
                    f'[INFO] Running in package environment, got commit "{ref}" from VERSION file'
                )
            else:
                error("ERROR: Cannot get current ref via 'git rev-parse HEAD'")
                raise Exit(code=1)

    if ref is None and tag is None:
        error('ERROR: Either ref or tag needs to be set.')
        raise Exit(code=1)

    if tag:
        tag = tag.lstrip('v')
        try:
            if check_already_current(tag=tag):
                return
            handle_download(
                f'https://github.com/{repo}/releases/download/{tag}/frontend-build.zip'
            )
        except Exception as e:
            if not isinstance(e, requests.RequestException):
                raise e
            error(
                f"""ERROR: An Error occurred. Unable to download frontend build ({e}),
try downloading the frontend-build.zip yourself via: https://github.com/{repo}/releases
Then try continuing by running: invoke frontend-download --file <path-to-downloaded-zip-file>"""
            )
            raise Exit(code=1)

        return

    if ref:
        if check_already_current(sha=ref):
            return
        # get workflow run from all workflow runs on that particular ref
        workflow_runs = requests.get(
            f'https://api.github.com/repos/{repo}/actions/runs?head_sha={ref}',
            headers=default_headers,
        ).json()

        if not (qc_run := find_resource(workflow_runs['workflow_runs'], 'name', 'QC')):
            error(f'ERROR: Cannot find any workflow runs for current SHA {ref}')
            raise Exit(code=1)

        info(
            f'Found workflow {qc_run["name"]} (run {qc_run["run_number"]}-{qc_run["run_attempt"]})'
        )

        # get frontend-build artifact from all artifacts available for this workflow run
        artifacts = requests.get(
            qc_run['artifacts_url'], headers=default_headers
        ).json()
        if not (
            frontend_artifact := find_resource(
                artifacts['artifacts'], 'name', 'frontend-build'
            )
        ):
            error('[ERROR] Cannot find frontend-build.zip attachment for current sha')
            raise Exit(code=1)

        info(
            f'Found artifact {frontend_artifact["name"]} with id {frontend_artifact["id"]} ({frontend_artifact["size_in_bytes"] / 1e6:.2f}MB).'
        )

        print(
            f"""
GitHub doesn't allow artifact downloads from anonymous users. Either download the following file
via your signed in browser, or consider using a point release download via invoke frontend-download --tag <git-tag>

    Download: https://github.com/{repo}/suites/{qc_run['check_suite_id']}/artifacts/{frontend_artifact['id']} manually and
    continue by running: invoke frontend-download --file <path-to-downloaded-zip-file>"""
        )

        # The frontend has not been installed at this point
        raise Exit(code=1)


def doc_schema(c):
    """Generate schema documentation for the API."""
    schema(
        c, ignore_warnings=True, overwrite=True, filename='docs/generated/schema.yml'
    )
    run(c, 'python docs/extract_schema.py docs/generated/schema.yml')


# Configuration file for building the documentation with zensical
DOCS_CONFIG = 'docs/mkdocs.yml'


def doc_checks(c):
    """Check that all settings and status codes are documented.

    Zensical does not support mkdocs hooks, so the 'on_post_build' hook
    is run separately, after the documentation has been built.
    """
    run(
        c,
        'python -c "import sys; sys.path.insert(0, \'docs/docs\'); import hooks; hooks.on_post_build()"',
    )


@task(
    help={
        'address': 'Host and port to run the server on (default: localhost:8080)',
        'compile_schema': 'Compile the API schema documentation first (default: False)',
        'export_settings': 'Export settings definitions before starting the server (default: True)',
        'skip_link_check': 'Do not check that source file links exist on GitHub (default: False)',
    }
)
def docs_server(
    c,
    address='localhost:8080',
    compile_schema: bool = False,
    export_settings: bool = True,
    skip_link_check: bool = False,
):
    """Start a local zensical server to view the documentation."""
    if skip_link_check:
        os.environ['INVENTREE_DOCS_SKIP_LINK_CHECK'] = 'True'

    # Extract settings definitions
    if export_settings:
        export_definitions(c, basedir='docs')

    if compile_schema:
        doc_schema(c)

    run(c, f'zensical serve -a {address} -f {DOCS_CONFIG}')


@task(
    help={
        'build': 'Build the documentation using zensical at the end (default: False)',
        'clean': 'Clear the zensical build cache first (default: False)',
        'skip_link_check': 'Do not check that source file links exist on GitHub (default: False)',
    }
)
def build_docs(c, build=False, clean=False, skip_link_check=False):
    """Build the required documents for building the docs. Optionally build the documentation using zensical."""
    if skip_link_check:
        os.environ['INVENTREE_DOCS_SKIP_LINK_CHECK'] = 'True'

    migrate(c)
    export_definitions(c, basedir='docs')
    doc_schema(c)

    if build:
        run(c, f'zensical build {"--clean " if clean else ""}-f {DOCS_CONFIG}')
        doc_checks(c)
        info('Documentation build complete')
    else:
        info('Documentation build complete, but zensical build not requested')


@task
def clear_generated(c):
    """Clear generated files from `invoke update`."""
    # pyc/pyo files
    run(c, 'find src -name "*.pyc" -exec rm -f {} +')
    run(c, 'find src -name "*.pyo" -exec rm -f {} +')

    # cache folders
    run(c, 'find src -name "__pycache__" -exec rm -rf {} +')

    # Generated translations
    run(c, 'find src -name "django.mo" -exec rm -f {} +')
    run(c, 'find src -name "messages.mo" -exec rm -f {} +')


@task(pre=[wait])
def monitor(c):
    """Monitor the worker performance."""
    manage(c, 'qmonitor', pty=True)


# endregion tasks

# Collection sorting
development = Collection(
    delete_data,
    docs_server,
    frontend_server,
    frontend_test,
    gunicorn,
    import_fixtures,
    schema,
    server,
    setup_dev,
    setup_test,
    shell,
    test,
    test_translations,
    translate,
)

internal = Collection(
    clean_settings,
    clear_generated,
    export_settings_definitions,
    export_definitions,
    backend_compilemessages,
    frontend_build,
    frontend_check,
    frontend_compile,
    frontend_install,
    frontend_trans,
    rebuild_models,
    rebuild_thumbnails,
    showmigrations,
)

ns = Collection(
    backend_trans,
    backup,
    export_records,
    frontend_download,
    import_records,
    install,
    listbackups,
    migrate,
    plugins,
    remove_mfa,
    restore,
    setup,
    static,
    superuser,
    update,
    version,
    wait,
    worker,
    worker_health,
    server_health,
    monitor,
    build_docs,
)

ns.add_collection(development, 'dev')
ns.add_collection(internal, 'int')
