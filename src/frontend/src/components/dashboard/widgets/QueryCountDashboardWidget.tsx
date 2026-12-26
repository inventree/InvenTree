import { ActionIcon, Anchor, Group, RollingNumber } from '@mantine/core';
import { IconExclamationCircle } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { type ReactNode, useMemo } from 'react';
import { Link } from 'react-router';

import { StylishText } from '@lib/components/StylishText';
import { ModelInformationDict } from '@lib/enums/ModelInformation';
import type { ModelType } from '@lib/enums/ModelType';
import { apiUrl } from '@lib/functions/Api';
import type { InvenTreeIconType } from '@lib/types/Icons';
import { useApi } from '../../../contexts/ApiContext';
import { InvenTreeIcon } from '../../../functions/icons';
import { useUserState } from '../../../states/UserState';
import type { DashboardWidgetProps } from '../DashboardWidget';

/**
 * A simple dashboard widget for displaying the number of results for a particular query
 */
function QueryCountWidget({
  modelType,
  title,
  icon,
  params
}: Readonly<{
  modelType: ModelType;
  title: string;
  icon?: keyof InvenTreeIconType;
  params: any;
}>): ReactNode {
  const api = useApi();
  const user = useUserState();

  const modelProperties = ModelInformationDict[modelType];

  const query = useQuery({
    queryKey: ['dashboard-query-count', modelType, params],
    enabled: user.hasViewPermission(modelType),
    // Do not refetch on window focus, to avoid the count "re-rolling" every time the window is focused
    // Note: the refetch interval is paused while the window is hidden
    refetchOnWindowFocus: false,
    refetchOnMount: true,
    refetchInterval: 10 * 60 * 1000,
    staleTime: 5 * 60 * 1000,
    gcTime: 60 * 60 * 1000,
    queryFn: () => {
      return api
        .get(apiUrl(modelProperties.api_endpoint), {
          params: {
            ...params,
            limit: 1
          }
        })
        .then((res) => {
          return res.data?.count ?? 0;
        });
    }
  });

  const url = useMemo(() => {
    if (!modelProperties.url_overview) {
      return undefined;
    }

    const searchParams = new URLSearchParams();
    Object.entries(params ?? {}).forEach(([key, value]) => {
      searchParams.set(key, String(value));
    });

    const queryString = searchParams.toString();
    return queryString
      ? `${modelProperties.url_overview}?${queryString}`
      : modelProperties.url_overview;
  }, [modelProperties.url_overview, params]);

  const result: ReactNode = useMemo(() => {
    if (query.isError) {
      return (
        <ActionIcon color='red' variant='transparent' size='lg'>
          <IconExclamationCircle />
        </ActionIcon>
      );
    } else {
      return (
        // Display the cached count while refetching: the number only rolls when the value changes
        <RollingNumber value={query.data ?? 0} fz='20px' />
      );
    }
  }, [query.isError, query.data]);

  const content = (
    <Group
      gap='xs'
      wrap='nowrap'
      justify='space-between'
      align='center'
      style={{ height: '100%' }}
    >
      <Group gap='xs'>
        <InvenTreeIcon icon={icon ?? modelProperties.icon} />
        <StylishText size='md'>{title}</StylishText>
      </Group>
      <Group gap='xs' wrap='nowrap' justify='space-apart'>
        <Group gap='xs' wrap='nowrap' justify='right'>
          {result}
        </Group>
      </Group>
    </Group>
  );

  return url ? (
    <Anchor component={Link} to={url} underline='never'>
      {content}
    </Anchor>
  ) : (
    content
  );
}

/**
 * Construct a dashboard widget descriptor, which displays the number of results for a particular query
 */
export default function QueryCountDashboardWidget({
  label,
  title,
  description,
  modelType,
  icon,
  enabled = true,
  params
}: {
  label: string;
  title: string;
  description: string;
  modelType: ModelType;
  icon?: keyof InvenTreeIconType;
  enabled?: boolean;
  params: any;
}): DashboardWidgetProps {
  return {
    label: label,
    title: title,
    description: description,
    enabled: enabled,
    modelType: modelType,
    minWidth: 2,
    minHeight: 1,
    icon: icon,
    render: () => (
      <QueryCountWidget modelType={modelType} title={title} params={params} />
    )
  };
}
