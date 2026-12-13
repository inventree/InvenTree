import { t } from '@lingui/core/macro';
import { Container, Drawer, Flex, Group, Space, Switch } from '@mantine/core';
import { useMemo } from 'react';

import { StylishText } from '@lib/components/StylishText';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { AboutLinks } from '../../defaults/links';
import useInstanceName from '../../hooks/UseInstanceName';
import * as classes from '../../main.css';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';
import { InvenTreeLogo } from '../items/InvenTreeLogo';
import { type MenuLinkItem, MenuLinks } from '../items/MenuLinks';

// TODO @matmair #1: implement plugin loading and menu item generation see #5269
export const plugins: MenuLinkItem[] = [];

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

export function useMenuItems() {
  const user = useUserState();
  const globalSettings = useGlobalSettingsState();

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

    return {
      menuItemsNavigate: nav,
      menuItemsSettings: settings,
      menuItemsAction: actions,
      menuItemsAbout: about
    };
  }, [user, globalSettings]);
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
  const {
    menuItemsNavigate,
    menuItemsSettings,
    menuItemsAction,
    menuItemsAbout
  } = useMenuItems();

  return (
    <Flex direction='column' mih='100vh' p={16}>
      <Group wrap='nowrap'>
        <InvenTreeLogo />
        <StylishText size='xl'>{title}</StylishText>
      </Group>
      <Space h='xs' />
      <Container className={classes.layoutContent} p={0}>
        <MenuLinks
          title={t`Navigation`}
          links={menuItemsNavigate}
          beforeClick={closeFunc}
        />
        <MenuLinks
          title={t`Settings`}
          links={menuItemsSettings}
          beforeClick={closeFunc}
        />
        <MenuLinks
          title={t`Actions`}
          links={menuItemsAction}
          beforeClick={closeFunc}
        />
        <Switch
          label={t`Use Drawer for Navigation`}
          checked={useDrawer}
          onChange={(event) => setUseDrawer(event.currentTarget.checked)}
        />
        <Space h='md' />
        {plugins.length > 0 ? (
          <MenuLinks
            title={t`Plugins`}
            links={plugins}
            beforeClick={closeFunc}
          />
        ) : (
          <></>
        )}
      </Container>
      <div>
        <Space h='md' />
        <MenuLinks
          title={t`About`}
          links={menuItemsAbout}
          beforeClick={closeFunc}
        />
      </div>
    </Flex>
  );
}
