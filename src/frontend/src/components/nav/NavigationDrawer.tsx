import { t } from '@lingui/core/macro';
import { Container, Drawer, Flex, Group, Space } from '@mantine/core';
import { useMemo } from 'react';

import { StylishText } from '@lib/components/StylishText';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { AboutLinks } from '../../defaults/links';
import useInstanceName from '../../hooks/UseInstanceName';
import { usePluginUIFeature } from '../../hooks/UsePluginUIFeature';
import * as classes from '../../main.css';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';
import { InvenTreeLogo } from '../items/InvenTreeLogo';
import { type MenuLinkItem, MenuLinks } from '../items/MenuLinks';
import type { NavigationUIFeature } from '../plugins/PluginUIFeatureTypes';
import { NavigationSettingsMenu } from './MainMenu';

export default function NavigationDrawer({
  opened,
  close,
  useDrawer,
  setUseDrawer
}: Readonly<{
  opened: boolean;
  close: () => void;
  useDrawer: boolean;
  setUseDrawer: (value: boolean) => void;
}>) {
  return (
    <Drawer
      opened={opened}
      onClose={close}
      size='lg'
      withCloseButton={false}
      classNames={{
        body: classes.navigationDrawer
      }}
    >
      <DrawerContent
        closeFunc={close}
        useDrawer={useDrawer}
        setUseDrawer={setUseDrawer}
      />
    </Drawer>
  );
}

export function useMenuItems(): {
  name: string;
  menu: MenuLinkItem[];
  renderFooter?: boolean;
}[] {
  const user = useUserState();
  const globalSettings = useGlobalSettingsState();
  const extraNavs = usePluginUIFeature<NavigationUIFeature>({
    featureType: 'navigation',
    context: {}
  });
  const plg: MenuLinkItem[] = extraNavs.map((f) => ({
    id: f.options.key,
    title: f.options.title,
    link: f.options.options.url,
    icon: f.options.icon
  }));

  // Construct menu items
  return useMemo(() => {
    const nav = [
      {
        id: 'home',
        title: t`Dashboard`,
        link: '/',
        icon: 'dashboard'
      },
      {
        id: 'parts',
        title: t`Parts`,
        hidden: !user.hasViewPermission(ModelType.part),
        link: '/part',
        icon: 'part'
      },
      {
        id: 'stock',
        title: t`Stock`,
        link: '/stock',
        hidden: !user.hasViewPermission(ModelType.stockitem),
        icon: 'stock'
      },
      {
        id: 'build',
        title: t`Manufacturing`,
        link: '/manufacturing/',
        hidden: !user.hasViewVisible(UserRoles.build),
        icon: 'build'
      },
      {
        id: 'purchasing',
        title: t`Purchasing`,
        link: '/purchasing/',
        hidden: !user.hasViewVisible(UserRoles.purchase_order),
        icon: 'purchase_orders'
      },
      {
        id: 'sales',
        title: t`Sales`,
        link: '/sales/',
        hidden: !user.hasViewVisible(UserRoles.sales_order),
        icon: 'sales_orders'
      },
      {
        id: 'users',
        title: t`Users`,
        link: '/core/index/users',
        icon: 'user'
      },
      {
        id: 'groups',
        title: t`Groups`,
        link: '/core/index/groups',
        icon: 'group'
      }
    ];

    const actions = [
      {
        id: 'barcode',
        title: t`Scan Barcode`,
        link: '/scan',
        icon: 'barcode',
        hidden: !globalSettings.isSet('BARCODE_ENABLE')
      }
    ];

    const settings = [
      {
        id: 'notifications',
        title: t`Notifications`,
        link: '/notifications',
        icon: 'notification'
      },
      {
        id: 'user-settings',
        title: t`User Settings`,
        link: '/settings/user',
        icon: 'user'
      },
      {
        id: 'system-settings',
        title: t`System Settings`,
        link: '/settings/system',
        icon: 'system',
        hidden: !user.isStaff()
      },
      {
        id: 'admin-center',
        title: t`Admin Center`,
        link: '/settings/admin',
        icon: 'admin',
        hidden: !user.isStaff()
      }
    ];

    const about = AboutLinks(globalSettings, user);

    return [
      { name: t`Navigation`, menu: nav },
      { name: t`Settings`, menu: settings },
      { name: t`Actions`, menu: actions },
      { name: t`Plugins`, menu: plg },
      { name: t`About`, menu: about, renderFooter: true }
    ];
  }, [user, globalSettings, extraNavs]);
}

function DrawerContent({
  closeFunc,
  useDrawer,
  setUseDrawer
}: Readonly<{
  closeFunc?: () => void;
  useDrawer: boolean;
  setUseDrawer: (value: boolean) => void;
}>) {
  const title = useInstanceName();
  const sections = useMenuItems();
  const [menuSections, footerSections] = useMemo(() => {
    const menu = sections.filter(({ renderFooter }) => !renderFooter);
    const footer = sections.filter(({ renderFooter }) => renderFooter);
    return [menu, footer];
  }, [sections]);

  return (
    <Flex direction='column' mih='100vh' p={16}>
      <Group wrap='nowrap'>
        <InvenTreeLogo />
        <StylishText size='xl'>{title}</StylishText>
        <NavigationSettingsMenu
          useDrawer={useDrawer}
          setUseDrawer={setUseDrawer}
        />
      </Group>
      <Space h='xs' />
      <Container className={classes.layoutContent} p={0}>
        {menuSections.map(({ name, menu }) => (
          <MenuLinks
            key={name}
            title={name}
            links={menu}
            beforeClick={closeFunc}
          />
        ))}
      </Container>
      <div>
        <Space h='md' />
        {footerSections.map(({ name, menu }) => (
          <MenuLinks
            key={name}
            title={name}
            links={menu}
            beforeClick={closeFunc}
          />
        ))}
      </div>
    </Flex>
  );
}
