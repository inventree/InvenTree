import { Group, Paper, Stack, Text } from '@mantine/core';

import { StylishText } from '@lib/components/StylishText';
import type { ModelType, PluginPanelKey } from '@lib/enums/ModelType';
import { useInvenTreeHotkeys } from '@lib/functions/Events';
import { shortenString } from '@lib/functions/String';
import { t } from '@lingui/core/macro';
import { Fragment, type ReactNode, useMemo } from 'react';
import { useLocation, useNavigate } from 'react-router';
import { useDetailNavigation } from '../../hooks/UseDetailNavigation';
import { usePluginUIFeature } from '../../hooks/UsePluginUIFeature';
import { useUserSettingsState } from '../../states/SettingsStates';
import PrimaryActionButton from '../buttons/PrimaryActionButton';
import { ApiImage } from '../images/ApiImage';
import { ApiIcon } from '../items/ApiIcon';
import type { PrimaryActionUIFeature } from '../plugins/PluginUIFeatureTypes';
import type { Breadcrumb } from './BreadcrumbList';
import { PageDetailNavigationBar } from './PageDetailNavigationBar';
import PageTitle from './PageTitle';

interface PageDetailInterface {
  title?: string;
  icon?: ReactNode;
  subtitle?: string;
  imageUrl?: string;
  badges?: ReactNode[];
  breadcrumbs?: Breadcrumb[];
  lastCrumb?: Breadcrumb[];
  thumbnailUrl?: string;
  breadcrumbAction?: () => void;
  actions?: ReactNode[];
  editAction?: () => void;
  editEnabled?: boolean;
  model?: ModelType | PluginPanelKey;
  id?: number | string | null;
}

/**
 * Construct a "standard" page detail for common display between pages.
 *
 * @param breadcrumbs - The breadcrumbs to display (optional)
 * @param model - The model type (or plugin panel key) for this page, passed to plugin primary actions (optional)
 * @param id - The primary key of the instance displayed on this page, passed to plugin primary actions (optional)
 */
export function PageDetail({
  title,
  icon,
  subtitle,
  badges,
  imageUrl,
  thumbnailUrl,
  breadcrumbs,
  lastCrumb: last_crumb,
  breadcrumbAction,
  actions,
  editAction,
  editEnabled,
  model,
  id
}: Readonly<PageDetailInterface>) {
  const userSettings = useUserSettingsState();
  const navigate = useNavigate();
  const location = useLocation();
  const detailNavigation = useDetailNavigation();

  useInvenTreeHotkeys([
    [
      'mod+E',
      t`Edit`,
      (event) => {
        if (event.repeat) {
          return;
        }
        if (editEnabled ?? true) {
          editAction?.();
        }
      }
    ]
  ]);
  useActionHotkeys(actions);

  const pageTitleString = useMemo(
    () =>
      shortenString({
        str: title,
        len: 50
      }),
    [title]
  );

  const description = useMemo(
    () =>
      shortenString({
        str: subtitle,
        len: 75
      }),
    [subtitle]
  );

  // breadcrumb caching
  const computedBreadcrumbs = useMemo(() => {
    if (userSettings.isSet('ENABLE_LAST_BREADCRUMB', false)) {
      return [...(breadcrumbs ?? []), ...(last_crumb ?? [])];
    } else {
      return breadcrumbs;
    }
  }, [breadcrumbs, last_crumb, userSettings]);

  const extraActions = usePluginUIFeature<PrimaryActionUIFeature>({
    featureType: 'primary_action',
    context: {
      location: location.pathname,
      target_model: model,
      target_id: id
    }
  });

  // action caching
  const computedActions = useMemo(() => {
    const extraActionArray: ReactNode[] = extraActions.map((action) => {
      const { options: opts, func } = action;
      const { title, icon, context, options } = opts;

      const click = () => {
        const url = options?.url;
        if (url) {
          navigate(url);
        } else if (func) {
          func(context);
        }
      };

      return (
        <PrimaryActionButton
          title={title}
          leftSection={<ApiIcon name={icon as string} />}
          color={options?.color}
          onClick={click}
          key={`plugin-action-${title}`}
        />
      );
    });

    // Wrap page actions with stable keys which are independent of the plugin actions.
    // Plugin actions are loaded asynchronously - if keyed by overall index, the page
    // actions would be remounted when the plugin actions arrive (closing any open menus).
    const pageActionArray: ReactNode[] = (actions ?? []).map((action, idx) => (
      // biome-ignore lint/suspicious/noArrayIndexKey: no stable key
      <Fragment key={`page-action-${idx}`}>{action}</Fragment>
    ));

    return [...extraActionArray, ...pageActionArray];
  }, [extraActions, actions]);

  return (
    <>
      <PageTitle title={pageTitleString} />
      <Stack gap='xs'>
        <PageDetailNavigationBar
          breadcrumbAction={breadcrumbAction}
          breadcrumbs={computedBreadcrumbs ?? []}
          detailNavigation={detailNavigation}
        />
        <Paper p='xs' radius='xs' shadow='xs'>
          <Group
            justify='space-between'
            gap='xs'
            wrap='nowrap'
            align='flex-start'
          >
            <Group
              justify='space-between'
              wrap='nowrap'
              align='flex-start'
              style={{ flexGrow: 1 }}
            >
              <Group justify='start' wrap='nowrap' align='flex-start'>
                {imageUrl && (
                  <ApiImage
                    src={imageUrl}
                    thumbnail={thumbnailUrl}
                    radius='sm'
                    miw={42}
                    mah={42}
                    maw={42}
                    visibleFrom='sm'
                  />
                )}
                <Stack gap='xs'>
                  {title && <StylishText size='lg'>{title}</StylishText>}
                  {subtitle && (
                    <Group gap='xs'>
                      {icon}
                      <Text size='sm'>{description}</Text>
                    </Group>
                  )}
                </Stack>
              </Group>
              {badges && (
                <Group
                  justify='flex-end'
                  gap='xs'
                  align='center'
                  wrap='wrap'
                  // Only fill the space left over by the title, so it is not forced to wrap
                  style={{ flex: '1 1 0' }}
                >
                  {badges.map((badge, idx) => (
                    <Fragment key={`badge-${idx}`}>{badge}</Fragment>
                  ))}
                </Group>
              )}
            </Group>
            {computedActions.length > 0 && (
              <Group gap={5} justify='right' wrap='nowrap' align='center'>
                {computedActions.map((action) => action)}
              </Group>
            )}
          </Group>
        </Paper>
      </Stack>
    </>
  );
}

function useActionHotkeys(actions: ReactNode[] = []) {
  const hotkeys = useMemo(() => extractHotkeys(actions), [actions]);

  useInvenTreeHotkeys(
    hotkeys.map(({ hotkey, onClick, name }) => [
      hotkey,
      name,
      (event) => {
        if (event.repeat) {
          return;
        }
        onClick();
      }
    ])
  );
}

function extractHotkeys(actions: ReactNode[]) {
  const calcActions = actions
    .filter(
      (action) =>
        action &&
        typeof action === 'object' &&
        'hotkey' in action &&
        action.hotkey
    )
    .map((action: any) => {
      return {
        hotkey: action?.hotkey,
        name: action?.name,
        onClick: action?.onClick
      };
    })
    .filter((action) => action !== null);

  let primaryActionHotkeyAdded = false;
  // now iterate over the actions to extract more possible hotkeys
  actions.forEach((action: any) => {
    const typeName = action?.type?.name;

    // dropdowns - nested actions
    if (typeName === 'ActionDropdown' || typeName === 'OptionsActionDropdown') {
      const dropdownActions = action?.props?.actions as any[];
      dropdownActions.forEach((dropdownAction: any) => {
        if (dropdownAction.hotkey) {
          calcActions.push({
            hotkey: dropdownAction.hotkey,
            name: dropdownAction.name,
            onClick: dropdownAction.onClick
          });
        }
      });
    }

    // PrimaryActionButton - use the 'mod+A' hotkey if it is enabled
    if (typeName === 'PrimaryActionButton' && action?.props?.hidden !== true) {
      if (primaryActionHotkeyAdded) return;

      const hotkey = action?.props?.hotkey ?? 'mod+A';
      calcActions.push({
        hotkey,
        name:
          action?.props?.tooltip ?? action?.props?.title ?? t`Primary Action`,
        onClick: action?.props?.onClick
      });
      primaryActionHotkeyAdded = true;
    }
  });
  return calcActions;
}
