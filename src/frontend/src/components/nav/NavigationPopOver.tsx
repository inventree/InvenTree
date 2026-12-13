import { t } from '@lingui/core/macro';
import {
  Button,
  Group,
  Menu,
  type RenderTreeNodePayload,
  ScrollArea,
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
import { Link } from 'react-router';

import { Trans } from '@lingui/react/macro';
import { InvenTreeIcon } from '../../functions/icons';
import { OptionsActionDropdown } from '../items/ActionDropdown';
import type { MenuLinkItem } from '../items/MenuLinks';
import { plugins, useMenuItems } from './NavigationDrawer';

export default function NavigationPopOver({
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
          <Group gap='xs'>
            <TextInput
              ref={searchRef}
              placeholder={t`Search...`}
              leftSection={<IconSearch size={14} />}
              value={search}
              onChange={(event) => setSearch(event.currentTarget.value)}
              mb='xs'
            />
            <OptionsActionDropdown
              actions={[
                {
                  name: t`Use Drawer`,
                  tooltip: t`Enable drawer for navigation`,
                  checked: useDrawer,
                  onChange: (event) => {
                    setUseDrawer(event);
                  },
                  isToggle: true,
                  onClick: () => {}
                }
              ]}
            />
          </Group>
          <Tree
            data={filtered}
            tree={tree}
            withLines
            levelOffset='md'
            renderNode={renderNode}
          />
        </ScrollArea.Autosize>
      </Menu.Dropdown>
    </Menu>
  );
}
