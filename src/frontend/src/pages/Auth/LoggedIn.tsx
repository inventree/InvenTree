import { t } from '@lingui/core/macro';
import { useEffect } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router';

import { checkLoginState } from '../../functions/auth';
import { showLoginNotification } from '../../functions/notifications';
import { preloadRoute } from '../../router';
import { Wrapper } from './Layout';

// Maps the 'error' query param allauth appends to this callback URL when an
// SSO login attempt fails server-side (e.g. registration is closed, or the
// user cancelled at the provider) - see on_authentication_error() in
// allauth/headless/socialaccount/internal.py.
function ssoErrorMessage(error: string): string {
  switch (error) {
    case 'signup_closed':
      return t`Registration via SSO is currently disabled.`;
    case 'cancelled':
      return t`Login was cancelled.`;
    case 'denied':
      return t`Access was denied by the identity provider.`;
    case 'permission_denied':
      return t`You do not have permission to log in this way.`;
    case 'reauthentication_required':
      return t`You need to reauthenticate to continue.`;
    default:
      return t`An error occurred during SSO login (${error}).`;
  }
}

// Recovers the redirect target from the 'next' query param ProviderLogin
// appends to the SSO callback URL - router state does not survive the full
// page load back from the identity provider.
function redirectFromNextParam(next: string | null) {
  return next?.startsWith('/') && !next.startsWith('//')
    ? { redirectUrl: next }
    : undefined;
}

export default function Logged_In() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();

  useEffect(() => {
    const error = searchParams.get('error');
    const redirect =
      location?.state ?? redirectFromNextParam(searchParams.get('next'));

    if (error) {
      showLoginNotification({
        title: t`SSO Login Failed`,
        message: ssoErrorMessage(error),
        success: false
      });
      navigate('/login', { state: redirect });
      return;
    }

    // Once the session is known to be valid, start fetching the target
    // page's chunk(s) while the rest of the login checks complete
    void checkLoginState(navigate, redirect, false, () =>
      preloadRoute(redirect?.redirectUrl ?? '/home')
    );
  }, [navigate]);

  return (
    <Wrapper titleText={t`Checking if you are already logged in`} loader />
  );
}
