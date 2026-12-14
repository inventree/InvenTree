import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  Group,
  Menu,
  Skeleton,
  Text,
  UnstyledButton,
  useMantineColorScheme
} from '@mantine/core';
import { useWindowEvent } from '@mantine/hooks';
import {
  IconChevronDown,
  IconInfoCircle,
  IconLogout,
  IconMoonStars,
  IconSettings,
  IconSun,
  IconUserBolt,
  IconUserCog
} from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { useShallow } from 'zustand/react/shallow';
import { aboutInvenTree } from '../../defaults/links';
import { doLogout } from '../../functions/auth';
import * as classes from '../../main.css';
import { useUserState } from '../../states/UserState';
import { vars } from '../../theme';
import { OptionsActionDropdown } from '../items/ActionDropdown';

export function MainMenu() {
  const navigate = useNavigate();
  const [opened, setOpened] = useState(false);
  const [tourActive, setTourActive] = useState(false);
  const [user, username] = useUserState(
    useShallow((state) => [state.user, state.username])
  );
  const { colorScheme, toggleColorScheme } = useMantineColorScheme();

  useWindowEvent('inventree:open-main-menu', () => {
    setTourActive(true);
    setOpened(true);
  });
  useWindowEvent('inventree:close-main-menu', () => {
    setTourActive(false);
    setOpened(false);
  });

  return (
    <Menu
      width={260}
      position='bottom-end'
      opened={opened}
      closeOnClickOutside={!tourActive}
      closeOnEscape={!tourActive}
      onChange={(event) => {
        if (event || !tourActive) {
          setOpened(event);
        }
      }}
      zIndex={10001}
      id='tip-ftu-settings'
    >
      <Menu.Target>
        <UnstyledButton className={classes.layoutHeaderUser}>
          <Group gap={7}>
            {username() ? (
              <Text fw={500} size='sm' style={{ lineHeight: 1 }} mr={3}>
                {username()}
              </Text>
            ) : (
              <Skeleton height={20} width={40} radius={vars.radiusDefault} />
            )}
            <IconChevronDown />
          </Group>
        </UnstyledButton>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Label>
          <Trans>Settings</Trans>
        </Menu.Label>
        <Menu.Item
          leftSection={<IconUserCog />}
          component={Link}
          to='/settings/user'
          id='tip-ftu-usersettings'
        >
          <Trans>User Settings</Trans>
        </Menu.Item>
        {user?.is_staff && (
          <Menu.Item
            leftSection={<IconSettings />}
            component={Link}
            to='/settings/system'
          >
            <Trans>System Settings</Trans>
          </Menu.Item>
        )}
        {user?.is_staff && (
          <Menu.Item
            leftSection={<IconUserBolt />}
            component={Link}
            to='/settings/admin'
            id='tip-ftu-admincenter'
          >
            <Trans>Admin Center</Trans>
          </Menu.Item>
        )}
        {user?.is_staff && <Menu.Divider />}
        <Menu.Item
          onClick={toggleColorScheme}
          leftSection={colorScheme === 'dark' ? <IconSun /> : <IconMoonStars />}
          c={
            colorScheme === 'dark' ? vars.colors.yellow[4] : vars.colors.blue[6]
          }
        >
          <Trans>Change Color Mode</Trans>
        </Menu.Item>
        <Menu.Item
          onClick={() => aboutInvenTree()}
          leftSection={<IconInfoCircle />}
          id='tip-ftu-about'
        >
          <Trans>About InvenTree</Trans>
        </Menu.Item>
        <Menu.Divider />
        <Menu.Item
          leftSection={<IconLogout />}
          onClick={() => {
            doLogout(navigate);
          }}
        >
          <Trans>Logout</Trans>
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}
export function NavigationSettingsMenu({
  useDrawer,
  setUseDrawer
}: Readonly<{ useDrawer: boolean; setUseDrawer: (value: boolean) => void }>) {
  return (
    <OptionsActionDropdown
      actions={[
        {
          name: t`Use Drawer for Navigation`,
          tooltip: t`Enable`,
          checked: useDrawer,
          onChange: (event) => {
            setUseDrawer(event);
          },
          isToggle: true,
          onClick: () => {}
        }
      ]}
    />
  );
}
