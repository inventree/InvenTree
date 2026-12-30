"""Tracking of the current request (and user) for the duration of a request.

Code which is not passed the request object (e.g. model validation) can use
get_current_user() to determine which user (if any) initiated the current operation.

The request is stored (rather than the user), and the user is resolved lazily.
Users authenticated by DRF (e.g. API token, HTTP Basic, OAuth2) are only known
once the view has run its authentication classes - DRF then writes the user back
to the underlying HttpRequest, so request.user is correct by the time any model is saved.
"""

import contextlib
from contextvars import ContextVar
from typing import Optional

from django.contrib.auth.base_user import AbstractBaseUser
from django.http import HttpRequest

_current_request: ContextVar[Optional[HttpRequest]] = ContextVar(
    'inventree_current_request', default=None
)


@contextlib.contextmanager
def current_request(request: Optional[HttpRequest]):
    """Track the provided request as the "current" request for the duration of the context."""
    token = _current_request.set(request)

    try:
        yield
    finally:
        _current_request.reset(token)


def get_current_request() -> Optional[HttpRequest]:
    """Return the request currently being processed, or None (e.g. background tasks)."""
    return _current_request.get()


def get_current_user() -> Optional[AbstractBaseUser]:
    """Return the authenticated user for the current request, or None.

    Returns None if there is no current request (e.g. background tasks, management commands),
    or if the request is not authenticated.
    """
    request = get_current_request()

    if request is None:
        return None

    user = getattr(request, 'user', None)

    if user is not None and user.is_authenticated:
        return user

    return None
