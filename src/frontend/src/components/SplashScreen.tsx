import { Box } from '@mantine/core';
import { useEffect, useRef } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { generateUrl } from '../functions/urls';
import { useServerApiState } from '../states/ServerApiState';
import { useUserState } from '../states/UserState';

/**
 * Render content within a "splash screen" container.
 */
export default function SplashScreen({
  children
}: Readonly<{
  children: React.ReactNode;
}>) {
  const [server, fetchServerApiState, fetchServerInfo] = useServerApiState(
    useShallow((state) => [
      state.server,
      state.fetchServerApiState,
      state.fetchServerInfo
    ])
  );
  const [checked_login, logged_in] = useUserState(
    useShallow((state) => [state.login_checked, state.isLoggedIn()])
  );

  // Only show the splash image once the login check has found that the user
  // is *not* logged in: a logged-in user is about to be redirected away, so
  // downloading the (potentially large) image would be wasted. Once shown,
  // keep showing it, so that it does not disappear mid-transition after the
  // user logs in.
  const showSplash = useRef(false);

  if (checked_login && !logged_in) {
    showSplash.current = true;
  }

  // Fetch server data on mount, even if (persisted) server data is present,
  // as it may be out of date - e.g. if the available login options have changed.
  // Note: This does not repeat a fetch which has already been made since page load
  useEffect(() => {
    if (server.server === null) {
      fetchServerApiState();
    } else {
      fetchServerInfo();
    }
  }, []);

  const splash =
    server.customize?.splash && showSplash.current
      ? generateUrl(server.customize.splash)
      : undefined;

  // Always render the same wrapper element, whether or not the splash image
  // is shown: swapping the element type when the login check completes would
  // remount the whole page beneath it (re-running e.g. the LoggedIn page's
  // login check).
  return (
    <Box
      style={
        splash
          ? {
              backgroundImage: `url(${JSON.stringify(splash)})`,
              backgroundSize: 'cover',
              backgroundPosition: 'center'
            }
          : undefined
      }
    >
      {children}
    </Box>
  );
}
