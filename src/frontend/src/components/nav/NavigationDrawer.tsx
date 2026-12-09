import { t } from '@lingui/core/macro';
import {
  Button,
  Container,
  Drawer,
  Flex,
  Group,
  Menu,
  ScrollArea,
  Space,
  Switch
} from '@mantine/core';
import { useViewportSize } from '@mantine/hooks';
import { useEffect, useMemo, useRef, useState } from 'react';

import { StylishText } from '@lib/components/StylishText';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { Trans } from '@lingui/react/macro';
import { AboutLinks } from '../../defaults/links';
import useInstanceName from '../../hooks/UseInstanceName';
import * as classes from '../../main.css';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';
import { InvenTreeLogo } from '../items/InvenTreeLogo';
import { type MenuLinkItem, MenuLinks } from '../items/MenuLinks';

// TODO @matmair #1: implement plugin loading and menu item generation see #5269
const plugins: MenuLinkItem[] = [];

// abc
export function NavigationDrawer({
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

export function NavigationPopOver({
  children,
  opened,
  open,
  close,
  useDrawer,
  setUseDrawer
}: Readonly<{
  children: React.ReactNode;
  opened: boolean;
  open: () => void;
  close: () => void;
  useDrawer: boolean;
  setUseDrawer: (value: boolean) => void;
}>) {
  return (
    <Menu
      opened={opened}
      onChange={(o) => (o ? open() : close())}
      trigger='click-hover'
      closeDelay={150}
      position='bottom-start'
    >
      <Menu.Target>
        <Group>
          {children}
          <Button>
            <Trans>Navigation</Trans>
          </Button>
        </Group>
      </Menu.Target>

      <Menu.Dropdown p={0}>
        <ScrollArea.Autosize mah='calc(100vh - 80px)' type='auto'>
          <DrawerContent
            closeFunc={close}
            fullHeight={false}
            showHeader={false}
            useDrawer={useDrawer}
            setUseDrawer={setUseDrawer}
          />
        </ScrollArea.Autosize>
      </Menu.Dropdown>
    </Menu>
  );
}

export function DrawerContent({
  closeFunc,
  fullHeight = true,
  showHeader = true,
  useDrawer,
  setUseDrawer
}: Readonly<{
  closeFunc?: () => void;
  fullHeight?: boolean;
  showHeader?: boolean;
  useDrawer: boolean;
  setUseDrawer: (value: boolean) => void;
}>) {
  const user = useUserState();

  const globalSettings = useGlobalSettingsState();

  const [scrollHeight, setScrollHeight] = useState(0);
  const ref = useRef(null);
  const { height } = useViewportSize();

  const title = useInstanceName();

  // update scroll height when viewport size changes
  useEffect(() => {
    if (ref.current == null) return;
    setScrollHeight(height - ref.current['clientHeight'] - 65);
  });

  // Construct menu items
  const menuItemsNavigate: MenuLinkItem[] = useMemo(() => {
    return [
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
  }, [user]);

  const menuItemsAction: MenuLinkItem[] = useMemo(() => {
    return [
      {
        id: 'barcode',
        title: t`Scan Barcode`,
        link: '/scan',
        icon: 'barcode',
        hidden: !globalSettings.isSet('BARCODE_ENABLE')
      }
    ];
  }, [user, globalSettings]);

  const menuItemsSettings: MenuLinkItem[] = useMemo(() => {
    return [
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
  }, [user]);

  const menuItemsAbout: MenuLinkItem[] = useMemo(
    () => AboutLinks(globalSettings, user),
    []
  );

  return (
    <Flex
      direction='column'
      mih={fullHeight ? '100vh' : undefined}
      p={16}
      miw={showHeader ? undefined : '400px'}
    >
      {showHeader && (
        <>
          <Group wrap='nowrap'>
            <InvenTreeLogo />
            <StylishText size='xl'>{title}</StylishText>
          </Group>
          <Space h='xs' />
        </>
      )}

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
      <div ref={ref}>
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
