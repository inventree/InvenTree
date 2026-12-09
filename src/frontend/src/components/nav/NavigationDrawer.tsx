import { t } from '@lingui/core/macro';
import {
  Button,
  Container,
  Drawer,
  Flex,
  Group,
  Menu,
  type RenderTreeNodePayload,
  ScrollArea,
  Space,
  Switch,
  Text,
  TextInput,
  Tree,
  type TreeNodeData,
  filterTreeData,
  useTree
} from '@mantine/core';
import {
  IconChevronDown,
  IconChevronRight,
  IconSearch
} from '@tabler/icons-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { StylishText } from '@lib/components/StylishText';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { Trans } from '@lingui/react/macro';
import { AboutLinks } from '../../defaults/links';
import { InvenTreeIcon } from '../../functions/icons';
import useInstanceName from '../../hooks/UseInstanceName';
import * as classes from '../../main.css';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';
import { InvenTreeLogo } from '../items/InvenTreeLogo';
import { type MenuLinkItem, MenuLinks } from '../items/MenuLinks';

// TODO @matmair #1: implement plugin loading and menu item generation see #5269
const plugins: MenuLinkItem[] = [];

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
  const {
    menuItemsNavigate,
    menuItemsSettings,
    menuItemsAction,
    menuItemsAbout
  } = useMenuItems();
  const [search, setSearch] = useState('');

  // Sections are parent nodes, their visible links are the leaves
  const { data, items } = useMemo(() => {
    const sections = [
      { name: t`Navigation`, menu: menuItemsNavigate },
      { name: t`Settings`, menu: menuItemsSettings },
      { name: t`Actions`, menu: menuItemsAction },
      { name: t`Plugins`, menu: plugins },
      { name: t`About`, menu: menuItemsAbout }
    ];
    const items: Record<string, MenuLinkItem> = {};
    const data: TreeNodeData[] = [];
    for (const { name, menu } of sections) {
      const children = menu
        .filter((item) => !item.hidden)
        .map((item) => {
          items[`${name}/${item.id}`] = item;
          return { value: `${name}/${item.id}`, label: String(item.title) };
        });
      if (children.length > 0)
        data.push({ value: name, label: name, children });
    }
    return { data, items };
  }, [menuItemsNavigate, menuItemsSettings, menuItemsAction, menuItemsAbout]);

  const filtered = useMemo(() => filterTreeData(data, search), [data, search]);
  const searchRef = useRef<HTMLInputElement>(null);

  const tree = useTree({ initialExpandedState: { [t`Navigation`]: true } });

  // While searching, show all matching sections open and restore the
  // manually chosen state once the search text is cleared
  const savedExpanded = useRef<Record<string, boolean> | null>(null);
  useEffect(() => {
    if (search) {
      savedExpanded.current ??= tree.expandedState;
      tree.setExpandedState(
        Object.fromEntries(filtered.map((node) => [node.value, true]))
      );
    } else if (savedExpanded.current) {
      tree.setExpandedState(savedExpanded.current);
      savedExpanded.current = null;
    }
  }, [search, filtered]);

  // Focus the search field (and reset it) each time the popover opens
  useEffect(() => {
    if (!opened) return setSearch('');
    const timer = setTimeout(() => searchRef.current?.focus(), 50);
    return () => clearTimeout(timer);
  }, [opened]);

  const renderNode = ({
    node,
    expanded,
    hasChildren,
    elementProps
  }: RenderTreeNodePayload) => {
    if (hasChildren) {
      return (
        <Group {...elementProps} gap={6} wrap='nowrap'>
          {expanded ? (
            <IconChevronDown size={14} />
          ) : (
            <IconChevronRight size={14} />
          )}
          <Text fw={600}>{node.label}</Text>
        </Group>
      );
    }

    const item = items[node.value];
    const linkProps = !item.link
      ? {}
      : item.external
        ? { component: 'a', href: item.link }
        : { component: Link, to: item.link };

    return (
      <Group
        {...elementProps}
        {...linkProps}
        gap={6}
        wrap='nowrap'
        c='inherit'
        td='none'
        onClick={(event: React.MouseEvent) => {
          // Let modified clicks open links in a new tab/window
          if (event.ctrlKey || event.metaKey || event.shiftKey) return;
          close();
          item.action?.();
        }}
      >
        {item.icon && (
          <InvenTreeIcon icon={item.icon} iconProps={{ size: '14' }} />
        )}
        <Text>{item.title}</Text>
      </Group>
    );
  };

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

      <Menu.Dropdown p='xs' miw={280}>
        <ScrollArea.Autosize mah='calc(100vh - 80px)' type='auto'>
          <TextInput
            ref={searchRef}
            placeholder={t`Search...`}
            leftSection={<IconSearch size={14} />}
            value={search}
            onChange={(event) => setSearch(event.currentTarget.value)}
            mb='xs'
          />
          <Tree
            data={filtered}
            tree={tree}
            withLines
            levelOffset='md'
            renderNode={renderNode}
          />
          <Switch
            label={t`Use Drawer for Navigation`}
            checked={useDrawer}
            onChange={(event) => setUseDrawer(event.currentTarget.checked)}
          />
        </ScrollArea.Autosize>
      </Menu.Dropdown>
    </Menu>
  );
}

function useMenuItems() {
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
