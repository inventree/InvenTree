import { t } from '@lingui/core/macro';
import { Paper, SimpleGrid, Stack, Text } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { lazy } from 'react';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { apiUrl } from '@lib/functions/Api';
import { api } from '../../App';
import { formatDate } from '../../defaults/formatters';
import { Loadable } from '../../functions/loading';

const ApiCallTable = Loadable(
  lazy(() => import('../../tables/settings/ApiCallTable'))
);

function SummaryItem({
  label,
  value,
  color
}: Readonly<{ label: string; value: string | number; color?: string }>) {
  return (
    <Paper withBorder p='xs'>
      <Stack gap={0}>
        <Text size='xs' c='dimmed'>
          {label}
        </Text>
        <Text size='lg' fw={700} c={color}>
          {value}
        </Text>
      </Stack>
    </Paper>
  );
}

/*
 * Summary and list of the API calls made by a single plugin
 */
export default function PluginApiCallsPanel({
  plugin
}: Readonly<{ plugin: string }>) {
  const summary = useQuery({
    queryKey: ['api-call-summary', plugin],
    queryFn: () =>
      api
        .get(apiUrl(ApiEndpoints.api_call_summary), {
          params: { plugin: plugin }
        })
        .then((response) => response.data)
  });

  const data = summary.data ?? {};

  return (
    <Stack gap='xs'>
      {summary.isSuccess && (
        <SimpleGrid cols={{ base: 2, sm: 4 }} spacing='xs'>
          <SummaryItem label={t`Calls (24 hours)`} value={data.recent_total} />
          <SummaryItem
            label={t`Failed (24 hours)`}
            value={data.recent_failed}
            color={data.recent_failed > 0 ? 'red' : undefined}
          />
          <SummaryItem
            label={t`Last Success`}
            value={
              data.last_success
                ? formatDate(data.last_success, { showTime: true })
                : '-'
            }
          />
          <SummaryItem
            label={t`Last Failure`}
            value={
              data.last_failure
                ? formatDate(data.last_failure, { showTime: true })
                : '-'
            }
          />
        </SimpleGrid>
      )}
      <ApiCallTable plugin={plugin} />
    </Stack>
  );
}
