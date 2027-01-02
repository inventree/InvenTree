import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  ActionIcon,
  Alert,
  Divider,
  Group,
  Skeleton,
  Stack,
  Text,
  TextInput,
  Title,
  Tooltip
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useStore } from 'zustand';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import type { ModelType } from '@lib/enums/ModelType';
import { apiUrl } from '@lib/functions/Api';
import type { Setting, SettingsStateProps } from '@lib/types/Settings';
import {
  IconExclamationCircle,
  IconInfoCircle,
  IconSearch,
  IconX
} from '@tabler/icons-react';
import { useApi } from '../../contexts/ApiContext';
import { useEditApiFormModal } from '../../hooks/UseForm';
import {
  createMachineSettingsState,
  createPluginSettingsState,
  useGlobalSettingsState,
  useUserSettingsState
} from '../../states/SettingsStates';
import { SettingItem } from './SettingItem';

/**
 * A group of settings, displayed under an (optional) heading
 */
export type SettingGroup = {
  heading?: string;
  keys: string[];
};

/**
 * Display a list of setting items, based on a list of provided keys.
 *
 * Settings can optionally be split into multiple groups (each with its own heading),
 * which are displayed as a single list and searched together.
 */
export function SettingList({
  heading,
  settingsState,
  keys,
  groups,
  onChange,
  onLoaded,
  doGet
}: Readonly<{
  heading?: string;
  settingsState: SettingsStateProps;
  keys?: string[];
  groups?: SettingGroup[];
  onChange?: () => void;
  onLoaded?: (settings: SettingsStateProps) => void;
  doGet?: boolean;
}>) {
  useEffect(() => {
    if (settingsState.loaded === true) {
      // Call the onLoaded callback if provided
      onLoaded?.(settingsState);
    }
  }, [settingsState.loaded, settingsState.settings]);

  // get data if doGet is true to break memos leading to hidden group panels
  useMemo(() => {
    if (doGet && !settingsState.loaded) {
      settingsState.fetchSettings().then((success) => {
        if (success) {
          onLoaded?.(settingsState);
        }
      });
    }
  }, [doGet, settingsState]);

  const api = useApi();

  const allKeys = useMemo(
    () => settingsState?.settings?.map((s) => s.key) ?? [],
    [settingsState?.settings]
  );

  // Optional search filter (by setting name and description)
  const [searchOpen, setSearchOpen] = useState<boolean>(false);
  const [searchValue, setSearchValue] = useState<string>('');
  const [debouncedSearch] = useDebouncedValue(searchValue, 250);

  const closeSearch = useCallback(() => {
    setSearchValue('');
    setSearchOpen(false);
  }, []);

  const settingGroups: SettingGroup[] = useMemo(
    () => groups ?? [{ heading: heading, keys: keys ?? allKeys }],
    [groups, heading, keys, allKeys]
  );

  const keyCount: number = useMemo(
    () => settingGroups.reduce((count, group) => count + group.keys.length, 0),
    [settingGroups]
  );

  // Only provide search functionality if there are multiple settings
  const searchEnabled: boolean = keyCount > 1;

  // A single group heading is displayed alongside the search toggle
  const singleHeading: string | undefined =
    settingGroups.length === 1 ? settingGroups[0].heading : undefined;

  // Filter each group against the search words (empty groups are removed).
  // Each word must appear (in any order) in the setting name or description.
  const visibleGroups: SettingGroup[] = useMemo(() => {
    const words = debouncedSearch.toLowerCase().split(/\s+/).filter(Boolean);

    if (!searchEnabled || words.length === 0) {
      return settingGroups;
    }

    return settingGroups
      .map((group) => ({
        ...group,
        keys: group.keys.filter((key) => {
          const item = settingsState?.settings?.find((s) => s.key === key);

          if (!item) {
            return false;
          }

          const text =
            `${item.name ?? ''} ${item.description ?? ''}`.toLowerCase();

          return words.every((word) => text.includes(word));
        })
      }))
      .filter((group) => group.keys.length > 0);
  }, [settingGroups, debouncedSearch, searchEnabled, settingsState?.settings]);

  const [setting, setSetting] = useState<Setting | undefined>(undefined);

  // Determine the field type of the setting
  const fieldType = useMemo(() => {
    if (setting?.choices?.length) {
      return 'choice';
    }

    if (setting?.type != undefined) {
      return setting.type;
    }

    return 'string';
  }, [setting]);

  const key: string = useMemo(() => setting?.key ?? '', [setting]);

  const editSettingModal = useEditApiFormModal({
    url: settingsState.endpoint,
    pk: key,
    pathParams: settingsState.pathParams,
    title: t`Edit Setting`,
    fields: {
      value: {
        field_type: fieldType,
        required: setting?.required ?? false,
        label: setting?.name,
        description: setting?.description,
        api_url: setting?.api_url ?? '',
        model: (setting?.model_name?.split('.')[1] as ModelType) ?? null,
        filters: setting?.model_filters || undefined,
        choices: setting?.choices ?? undefined,
        // The API only returns a placeholder for protected settings
        hideInitialValue: setting?.protected ?? false
      }
    },
    successMessage: t`Setting ${key} updated successfully`,
    onFormSuccess: () => {
      settingsState.fetchSettings();
      onChange?.();
    }
  });

  // Callback for editing a single setting instance
  const onValueEdit = useCallback(
    (setting: Setting, confirmed: boolean) => {
      setSetting(setting);
      editSettingModal.open();
    },
    [editSettingModal]
  );

  // Callback for toggling a single boolean setting instance
  const onValueToggle = useCallback(
    (setting: Setting, value: boolean, confirmed: boolean) => {
      let data: any = {
        value: value
      };
      if (confirmed) {
        data = { ...data, manual_confirm: true };
      }
      api
        .patch(
          apiUrl(settingsState.endpoint, setting.key, settingsState.pathParams),
          data
        )
        .then(() => {
          notifications.hide('setting');
          notifications.show({
            title: t`Setting updated`,
            message: t`Setting ${setting.key} updated successfully`,
            color: 'green',
            id: 'setting'
          });
          onChange?.();
        })
        .catch((error) => {
          notifications.hide('setting');
          notifications.show({
            title: t`Error editing setting`,
            message: error.message,
            color: 'red',
            id: 'setting'
          });
        })
        .finally(() => {
          settingsState.fetchSettings();
        });
    },
    [settingsState]
  );

  if (settingsState.isError) {
    return (
      <Alert color='red' icon={<IconExclamationCircle />} title={t`Error`}>
        <Text>{t`Error loading settings`}</Text>
      </Alert>
    );
  }

  if (!settingsState?.loaded) {
    return <Skeleton animate />;
  }

  if (keyCount === 0) {
    return (
      <Alert color='blue' icon={<IconInfoCircle />} title={t`No Settings`}>
        <Text>{t`There are no configurable settings available`}</Text>
      </Alert>
    );
  }

  return (
    <>
      {editSettingModal.modal}
      <Stack gap='xs'>
        {(singleHeading || searchEnabled) && (
          <Group justify='space-between' wrap='nowrap'>
            {singleHeading ? <Title order={4}>{singleHeading}</Title> : <div />}
            {searchEnabled && (
              <Tooltip
                label={searchOpen ? t`Close search` : t`Search settings`}
                position='left'
              >
                <ActionIcon
                  variant={searchOpen ? 'light' : 'transparent'}
                  aria-label='setting-list-search-toggle'
                  onClick={() =>
                    searchOpen ? closeSearch() : setSearchOpen(true)
                  }
                >
                  <IconSearch size={18} />
                </ActionIcon>
              </Tooltip>
            )}
          </Group>
        )}
        {singleHeading && <Divider />}
        {searchEnabled && searchOpen && (
          <TextInput
            autoFocus
            aria-label='setting-list-search'
            placeholder={t`Search settings`}
            value={searchValue}
            onChange={(event) => setSearchValue(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                event.stopPropagation();
                closeSearch();
              }
            }}
            leftSection={<IconSearch size={16} />}
            rightSection={
              <ActionIcon
                size='sm'
                variant='transparent'
                onClick={closeSearch}
                aria-label={t`Clear search`}
              >
                <IconX size={14} />
              </ActionIcon>
            }
          />
        )}
        {visibleGroups.map((group, idx) => (
          <Stack
            gap='xs'
            key={`group-${group.heading ?? ''}-${idx}`}
            pt={idx > 0 ? 'md' : undefined}
          >
            {group.heading && !singleHeading && (
              <>
                <Title order={4}>{group.heading}</Title>
                <Divider />
              </>
            )}
            {group.keys.map((key, i) => {
              const setting = settingsState?.settings?.find(
                (s: any) => s.key === key
              );

              if (settingsState?.settings && !setting) {
                console.error(`Setting ${key} not found`);
              }

              return (
                <React.Fragment key={key}>
                  {setting ? (
                    <SettingItem
                      setting={setting}
                      shaded={i % 2 === 0}
                      onEdit={onValueEdit}
                      onToggle={onValueToggle}
                    />
                  ) : (
                    <Text size='sm' style={{ fontStyle: 'italic' }} c='red'>
                      Setting {key} not found
                    </Text>
                  )}
                </React.Fragment>
              );
            })}
          </Stack>
        ))}
        {visibleGroups.length === 0 && (
          <Text style={{ fontStyle: 'italic' }}>
            <Trans>No matching settings</Trans>
          </Text>
        )}
      </Stack>
    </>
  );
}

export function UserSettingList({
  keys,
  groups,
  heading
}: Readonly<{ keys?: string[]; groups?: SettingGroup[]; heading?: string }>) {
  const userSettings = useUserSettingsState();

  return (
    <SettingList
      settingsState={userSettings}
      keys={keys}
      groups={groups}
      heading={heading}
    />
  );
}

export function GlobalSettingList({
  keys,
  groups,
  heading,
  onChange
}: Readonly<{
  keys?: string[];
  groups?: SettingGroup[];
  heading?: string;
  onChange?: () => void;
}>) {
  const globalSettings = useGlobalSettingsState();

  return (
    <SettingList
      settingsState={globalSettings}
      keys={keys}
      groups={groups}
      heading={heading}
      onChange={onChange}
    />
  );
}

export function PluginSettingList({
  pluginKey,
  doGet,
  onLoaded
}: Readonly<{
  pluginKey: string;
  doGet?: boolean;
  onLoaded?: (settings: SettingsStateProps) => void;
}>) {
  const store = useMemo(
    () =>
      createPluginSettingsState({
        plugin: pluginKey,
        endpoint: ApiEndpoints.plugin_setting_list
      }),
    [pluginKey]
  );

  const pluginSettings = useStore(store);

  useEffect(() => {
    pluginSettings.fetchSettings();
  }, [pluginSettings.fetchSettings]);

  return (
    <SettingList
      settingsState={pluginSettings}
      onLoaded={onLoaded}
      doGet={doGet}
    />
  );
}

export function PluginUserSettingList({
  pluginKey,
  doGet,
  onLoaded
}: Readonly<{
  pluginKey: string;
  doGet?: boolean;
  onLoaded?: (settings: SettingsStateProps) => void;
}>) {
  const store = useMemo(
    () =>
      createPluginSettingsState({
        plugin: pluginKey,
        endpoint: ApiEndpoints.plugin_user_setting_list
      }),
    [pluginKey]
  );

  const pluginUserSettings = useStore(store);

  useEffect(() => {
    pluginUserSettings.fetchSettings();
  }, [pluginUserSettings.fetchSettings]);

  return (
    <SettingList
      settingsState={pluginUserSettings}
      onLoaded={onLoaded}
      doGet={doGet}
    />
  );
}

export function MachineSettingList({
  machinePk,
  configType,
  onChange
}: Readonly<{
  machinePk: string;
  configType: 'M' | 'D';
  onChange?: () => void;
}>) {
  const store = useMemo(
    () =>
      createMachineSettingsState({
        machine: machinePk,
        configType: configType
      }),
    [machinePk, configType]
  );

  const machineSettings = useStore(store);

  useEffect(() => {
    machineSettings.fetchSettings();
  }, [machineSettings.fetchSettings]);

  return <SettingList settingsState={machineSettings} onChange={onChange} />;
}
