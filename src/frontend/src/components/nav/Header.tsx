import {
  ActionIcon,
  Alert,
  Container,
  Group,
  Indicator,
  Paper,
  Tabs,
  Text,
  Tooltip
} from '@mantine/core';
import { useDisclosure, useDocumentVisibility } from '@mantine/hooks';
import { IconBell, IconSearch, IconUserBolt } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { lazy } from 'react';
import { type ReactNode, useEffect, useMemo, useState } from 'react';
import { Link, matchPath, useLocation, useMatch } from 'react-router';
import { Loadable } from '../../functions/loading';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { apiUrl } from '@lib/functions/Api';
import { useInvenTreeHotkeys } from '@lib/functions/Events';
import { t } from '@lingui/core/macro';
import { useShallow } from 'zustand/react/shallow';
import { api } from '../../App';
import type { NavigationUIFeature } from '../../components/plugins/PluginUIFeatureTypes';
import { getNavTabs } from '../../defaults/links';
import { usePluginUIFeature } from '../../hooks/UsePluginUIFeature';
import * as classes from '../../main.css';
import { useLocalState } from '../../states/LocalState';
import { useServerApiState } from '../../states/ServerApiState';
import {
  useGlobalSettingsState,
  useUserSettingsState
} from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';
import { ScanButton } from '../buttons/ScanButton';
import { SpotlightButton } from '../buttons/SpotlightButton';
import { Alerts, errorCodeLink } from './Alerts';
import { MainMenu } from './MainMenu';
import { NavHoverMenu } from './NavHoverMenu';
import { NotificationDrawer } from './NotificationDrawer';

const SearchDrawer = Loadable(lazy(() => import('./SearchDrawer')));
const NavigationDrawer = Loadable(lazy(() => import('./NavigationDrawer')));
const NavigationPopOver = Loadable(lazy(() => import('./NavigationPopOver')));

export function Header() {
  const [setNavigationOpen, navigationOpen] = useLocalState(
    useShallow((state) => [state.setNavigationOpen, state.navigationOpen])
  );
  const [server] = useServerApiState(useShallow((state) => [state.server]));
  const [navDrawerOpened, { open: openNavDrawer, close: closeNavDrawer }] =
    useDisclosure(navigationOpen);
  const [
    searchDrawerOpened,
    { open: openSearchDrawer, close: closeSearchDrawer }
  ] = useDisclosure(false);

  useInvenTreeHotkeys([
    [
      '/',
      t`Open search`,
      () => {
        openSearchDrawer();
      }
    ],
    [
      'mod+/',
      t`Open search`,
      () => {
        openSearchDrawer();
      }
    ]
  ]);

  const [
    notificationDrawerOpened,
    { open: openNotificationDrawer, close: closeNotificationDrawer }
  ] = useDisclosure(false);

  const { isLoggedIn, user } = useUserState();
  const [notificationCount, setNotificationCount] = useState<number>(0);
  const globalSettings = useGlobalSettingsState();
  const userSettings = useUserSettingsState();

  const navbar_message = useMemo(() => {
    return server.customize?.navbar_message;
  }, [server.customize]);

  const visibility = useDocumentVisibility();

  // Fetch number of notifications for the current user
  const notifications = useQuery({
    queryKey: ['notification-count', visibility],
    enabled: isLoggedIn() && visibility === 'visible',
    queryFn: async () => {
      if (!isLoggedIn() || visibility != 'visible') {
        return null;
      }

      return api
        .get(apiUrl(ApiEndpoints.notifications_list), {
          params: {
            read: false,
            limit: 1
          }
        })
        .then((response: any) => {
          setNotificationCount(response?.data?.count ?? 0);
          return response.data ?? null;
        });
    },
    // Refetch every minute, *if* the tab is visible
    refetchInterval: 60 * 1000,
    refetchOnMount: true,
    refetchOnWindowFocus: false,
    staleTime: 30 * 1000
  });

  // Sync Navigation Drawer state with zustand
  useEffect(() => {
    if (navigationOpen === navDrawerOpened) return;
    setNavigationOpen(navDrawerOpened);
  }, [navDrawerOpened]);

  useEffect(() => {
    if (navigationOpen === navDrawerOpened) return;
    if (navigationOpen) openNavDrawer();
    else closeNavDrawer();
  }, [navigationOpen]);

  const [showSuperuserAlert, setShowSuperuserAlert] = useState<boolean>(true);

  const showElevated = useMemo(() => {
    if (
      user?.is_superuser &&
      globalSettings.isSet('INVENTREE_SHOW_SUPERUSER_BANNER', true)
    ) {
      return true;
    }

    if (
      user?.is_staff &&
      globalSettings.isSet('INVENTREE_SHOW_ADMIN_BANNER', true)
    ) {
      return true;
    }

    return false;
  }, [user, showSuperuserAlert, globalSettings]);

  const headerStyle: any = useMemo(() => {
    const sticky: boolean = userSettings.isSet('STICKY_HEADER', true);

    if (sticky) {
      return {
        position: 'sticky',
        zIndex: 10,
        top: 0
      };
    } else {
      return {};
    }
  }, [userSettings]);

  const [useDrawer, setUseDrawer] = useState<boolean>(true);
  const NavigationComponent = useDrawer ? NavTabs : NavigationPopOver;

  return (
    <div className={classes.layoutHeader} style={headerStyle}>
      <SearchDrawer opened={searchDrawerOpened} onClose={closeSearchDrawer} />
      {useDrawer ? (
        <NavigationDrawer
          opened={navDrawerOpened}
          close={closeNavDrawer}
          useDrawer={useDrawer}
          setUseDrawer={setUseDrawer}
        />
      ) : null}
      <NotificationDrawer
        opened={notificationDrawerOpened}
        onClose={() => {
          notifications.refetch();
          closeNotificationDrawer();
        }}
      />
      <Container className={classes.layoutHeaderSection} size='100%'>
        <Group justify='space-between'>
          <Group id='tip-ftu-nav1'>
            <NavigationComponent
              opened={navDrawerOpened}
              open={openNavDrawer}
              close={closeNavDrawer}
              useDrawer={useDrawer}
              setUseDrawer={setUseDrawer}
            >
              <NavHoverMenu openDrawer={openNavDrawer} />
            </NavigationComponent>
          </Group>
          {navbar_message && (
            <Text>
              {/* biome-ignore lint/security/noDangerouslySetInnerHtml: <explanation> */}
              <span dangerouslySetInnerHTML={{ __html: navbar_message }} />
            </Text>
          )}
          <Group>
            <Tooltip position='bottom-end' label={t`Search`}>
              <ActionIcon
                onClick={openSearchDrawer}
                variant='transparent'
                aria-label='open-search'
                id='tip-ftu-search'
              >
                <IconSearch />
              </ActionIcon>
            </Tooltip>
            {userSettings.isSet('SHOW_SPOTLIGHT') && <SpotlightButton hotkey />}
            {globalSettings.isSet('BARCODE_ENABLE') && (
              <ScanButton hotkey id='tip-ftu-barcode' />
            )}
            <Indicator
              radius='lg'
              size='18'
              label={notificationCount}
              color='red'
              disabled={notificationCount <= 0}
              inline
            >
              <Tooltip position='bottom-end' label={t`Notifications`}>
                <ActionIcon
                  onClick={openNotificationDrawer}
                  variant='transparent'
                  aria-label='open-notifications'
                  id='tip-ftu-notif'
                >
                  <IconBell />
                </ActionIcon>
              </Tooltip>
            </Indicator>
            <Alerts />
            <MainMenu />
          </Group>
        </Group>
      </Container>
      {showSuperuserAlert &&
        showElevated &&
        (user?.is_superuser || user?.is_staff) && (
          <Paper p={0} m={5}>
            <Alert
              icon={<IconUserBolt />}
              color={user.is_superuser ? 'red' : 'orange'}
              title={user.is_superuser ? t`Superuser Mode` : t`Admin Mode`}
              withCloseButton
              onClose={() => setShowSuperuserAlert(false)}
              p={5}
            >
              <Text p={0}>
                {t`The current user has elevated privileges and should not be used for regular usage.`}{' '}
                {errorCodeLink('INVE-W14')}
              </Text>
            </Alert>
          </Paper>
        )}
    </div>
  );
}

function NavTabs({ children }: { readonly children: ReactNode }) {
  const user = useUserState();
  const match = useMatch(':tabName/*');
  const tabValue = match?.params.tabName;
  const navTabs = getNavTabs(user);
  const userSettings = useUserSettingsState();
  // Get the current URL
  const location = useLocation();

  const withIcons: boolean = useMemo(
    () => userSettings.isSet('ICONS_IN_NAVBAR', false),
    [userSettings]
  );

  const extraNavs = usePluginUIFeature<NavigationUIFeature>({
    featureType: 'navigation',
    context: {}
  });

  // Find dynamic navigation URLs that match the current location, with a preference towards more specific URLs.
  const dynamicTabValue = extraNavs
    .filter((nav) =>
      matchPath(
        {
          path: `/${nav.options.options.url}`,
          end: false
        },
        location.pathname
      )
    )
    .sort(
      (a, b) => b.options.options.url.length - a.options.options.url.length
    )[0]?.options.key;

  const tabs: ReactNode[] = useMemo(() => {
    const _tabs: ReactNode[] = [];

    const mainNavTabs = getNavTabs(user);

    // static content
    mainNavTabs.forEach((tab) => {
      if (tab.visible === false) {
        return;
      }

      _tabs.push(
        <Tabs.Tab
          value={tab.name}
          key={tab.name}
          renderRoot={(props) => <Link {...props} to={`/${tab.name}`} />}
          leftSection={
            withIcons &&
            tab.icon && (
              <ActionIcon variant='transparent'>{tab.icon}</ActionIcon>
            )
          }
        >
          {tab.title}
        </Tabs.Tab>
      );
    });
    // dynamic content
    extraNavs.forEach((nav) => {
      _tabs.push(
        <Tabs.Tab
          value={nav.options.key}
          key={nav.options.key}
          renderRoot={(props) => (
            <Link {...props} to={nav.options.options.url} />
          )}
        >
          {nav.options.title}
        </Tabs.Tab>
      );
    });

    return _tabs;
  }, [extraNavs, navTabs, user, withIcons]);

  return (
    <>
      {children}
      <Tabs
        defaultValue='home'
        classNames={{
          root: classes.tabs,
          list: classes.tabsList,
          tab: classes.tab
        }}
        // Select either a static or dynamic tab to be highlighted.
        value={dynamicTabValue ?? tabValue}
        id='tip-ftu-nav3'
      >
        <Tabs.List>{tabs.map((tab) => tab)}</Tabs.List>
      </Tabs>
    </>
  );
}
