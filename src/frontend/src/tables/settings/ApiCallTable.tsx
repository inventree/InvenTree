import { t } from '@lingui/core/macro';
import {
  Badge,
  Code,
  Drawer,
  Group,
  Loader,
  ScrollArea,
  Stack,
  Table,
  Text
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import { useQuery } from '@tanstack/react-query';
import { useCallback, useMemo, useState } from 'react';

import { CopyButton } from '@lib/components/CopyButton';
import { type RowAction, RowDeleteAction } from '@lib/components/RowActions';
import { StylishText } from '@lib/components/StylishText';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import useTable from '@lib/hooks/UseTable';
import type { TableFilter } from '@lib/types/Filters';
import type { TableColumn } from '@lib/types/Tables';
import { api } from '../../App';
import { DateColumn } from '../../components/tables/ColumnRenderers';
import { InvenTreeTable } from '../../components/tables/InvenTreeTable';
import { formatDate } from '../../defaults/formatters';
import { useDeleteApiFormModal } from '../../hooks/UseForm';
import { useUserState } from '../../states/UserState';

/*
 * Outcome of an API call (matches ApiCallRecord.Status)
 */
export function apiCallStatusOptions(): {
  value: string;
  label: string;
  color: string;
}[] {
  return [
    { value: 'success', label: t`Success`, color: 'green' },
    { value: 'http_error', label: t`HTTP Error`, color: 'orange' },
    { value: 'api_error', label: t`API Error`, color: 'orange' },
    { value: 'decode_error', label: t`Decode Error`, color: 'orange' },
    { value: 'timeout', label: t`Timeout`, color: 'yellow' },
    { value: 'connection_error', label: t`Connection Error`, color: 'red' },
    { value: 'blocked', label: t`Blocked`, color: 'red' },
    { value: 'throttled', label: t`Rate Limited`, color: 'yellow' },
    { value: 'config_error', label: t`Configuration Error`, color: 'grape' },
    { value: 'exception', label: t`Exception`, color: 'red' }
  ];
}

export function ApiCallStatusBadge({ status }: Readonly<{ status: string }>) {
  const option = apiCallStatusOptions().find((opt) => opt.value == status);

  return (
    <Badge color={option?.color ?? 'gray'} size='sm'>
      {option?.label ?? status}
    </Badge>
  );
}

/*
 * Pretty-print content which is valid JSON
 */
function formatContent(content?: string): string {
  if (!content) {
    return '';
  }

  try {
    return JSON.stringify(JSON.parse(content), null, 2);
  } catch {
    return content;
  }
}

function ContentBlock({
  title,
  content
}: Readonly<{ title: string; content: string }>) {
  return (
    <>
      <Group justify='space-between'>
        <StylishText size='md'>{title}</StylishText>
        {content && <CopyButton value={content} size='sm' />}
      </Group>
      <ScrollArea.Autosize mah={400}>
        <Code block style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
          {content || '-'}
        </Code>
      </ScrollArea.Autosize>
    </>
  );
}

function ApiCallDetail({ pk }: Readonly<{ pk: string }>) {
  const query = useQuery({
    queryKey: ['api-call', pk],
    queryFn: () =>
      api
        .get(apiUrl(ApiEndpoints.api_call_list, pk))
        .then((response) => response.data)
  });

  if (query.isLoading || query.isFetching) {
    return <Loader />;
  }

  const call = query.data ?? {};

  return (
    <Stack gap='xs'>
      <Table>
        <Table.Tbody>
          <Table.Tr>
            <Table.Th>{t`Date`}</Table.Th>
            <Table.Td>
              <Text size='sm'>
                {formatDate(call.created, {
                  showTime: true,
                  showSeconds: true
                })}
              </Text>
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Status`}</Table.Th>
            <Table.Td>
              <Group gap='xs'>
                <ApiCallStatusBadge status={call.status} />
                {call.status_code && (
                  <Text size='sm'>{`HTTP ${call.status_code}`}</Text>
                )}
              </Group>
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Request`}</Table.Th>
            <Table.Td>
              <Text size='sm'>{call.method}</Text>
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`URL`}</Table.Th>
            <Table.Td>
              <Group gap='xs' wrap='nowrap'>
                <Text size='sm' style={{ wordBreak: 'break-all' }}>
                  {call.url}
                </Text>
                <CopyButton value={call.url} size='sm' />
              </Group>
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Plugin`}</Table.Th>
            <Table.Td>
              {call.plugin}
              {call.key ? ` / ${call.key}` : ''}
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Duration`}</Table.Th>
            <Table.Td>
              {`${call.duration_ms} ms`}
              {call.attempts > 1 ? ` (${call.attempts} ${t`attempts`})` : ''}
            </Table.Td>
          </Table.Tr>
          {call.username && (
            <Table.Tr>
              <Table.Th>{t`User`}</Table.Th>
              <Table.Td>{call.username}</Table.Td>
            </Table.Tr>
          )}
          {call.error && (
            <Table.Tr>
              <Table.Th>{t`Error`}</Table.Th>
              <Table.Td>
                <Text c='red' size='sm' style={{ wordBreak: 'break-word' }}>
                  {call.error}
                </Text>
              </Table.Td>
            </Table.Tr>
          )}
        </Table.Tbody>
      </Table>
      <ContentBlock
        title={t`Request Headers`}
        content={JSON.stringify(call.request_headers ?? {}, null, 2)}
      />
      <ContentBlock
        title={t`Request Content`}
        content={formatContent(call.request_body)}
      />
      <ContentBlock
        title={t`Response Headers`}
        content={JSON.stringify(call.response_headers ?? {}, null, 2)}
      />
      <ContentBlock
        title={t`Response Content`}
        content={formatContent(call.response_body)}
      />
    </Stack>
  );
}

/*
 * Table of calls made by plugins to external APIs
 */
export default function ApiCallTable({
  plugin
}: Readonly<{
  plugin?: string;
}>) {
  const table = useTable(plugin ? `api-call-${plugin}` : 'api-call');
  const user = useUserState();

  const [selected, setSelected] = useState<any>({});
  const [detailOpened, { open: openDetail, close: closeDetail }] =
    useDisclosure(false);

  const canDelete: boolean = useMemo(
    () => user.hasDeleteRole(UserRoles.admin),
    [user]
  );

  const columns: TableColumn[] = useMemo(() => {
    const cols: TableColumn[] = [
      DateColumn({
        accessor: 'created',
        title: t`Date`,
        switchable: false,
        extra: { showTime: true }
      })
    ];

    if (!plugin) {
      cols.push({
        accessor: 'plugin',
        title: t`Plugin`,
        sortable: true
      });
    }

    cols.push(
      {
        accessor: 'key',
        title: t`Key`,
        sortable: true
      },
      {
        accessor: 'method',
        title: t`Method`,
        sortable: true
      },
      {
        accessor: 'url',
        title: t`URL`,
        render: (record: any) => (
          <Text size='sm' lineClamp={1} style={{ wordBreak: 'break-all' }}>
            {record.url}
          </Text>
        )
      },
      {
        accessor: 'status',
        title: t`Status`,
        sortable: true,
        render: (record: any) => <ApiCallStatusBadge status={record.status} />
      },
      {
        accessor: 'status_code',
        title: t`Status Code`,
        sortable: true
      },
      {
        accessor: 'duration_ms',
        title: t`Duration`,
        sortable: true,
        render: (record: any) => `${record.duration_ms} ms`
      },
      {
        accessor: 'error',
        title: t`Error`,
        render: (record: any) => (
          <Text size='sm' c='red' lineClamp={1}>
            {record.error}
          </Text>
        )
      },
      {
        accessor: 'attempts',
        title: t`Attempts`,
        sortable: true,
        defaultVisible: false
      },
      {
        accessor: 'username',
        title: t`User`,
        sortable: false,
        defaultVisible: false
      }
    );

    return cols;
  }, [plugin]);

  const filters: TableFilter[] = useMemo(() => {
    return [
      {
        name: 'failed',
        label: t`Failed`,
        description: t`Show failed calls`
      },
      {
        name: 'status',
        label: t`Status`,
        description: t`Filter by call status`,
        choices: apiCallStatusOptions().map((opt) => ({
          value: opt.value,
          label: opt.label
        }))
      },
      {
        name: 'method',
        label: t`Method`,
        description: t`Filter by HTTP method`,
        choices: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].map((method) => ({
          value: method,
          label: method
        }))
      }
    ];
  }, []);

  const deleteCall = useDeleteApiFormModal({
    url: ApiEndpoints.api_call_list,
    pk: selected.pk,
    title: t`Delete API Call`,
    table: table
  });

  const rowActions = useCallback(
    (record: any): RowAction[] => {
      return [
        RowDeleteAction({
          hidden: !canDelete,
          onClick: () => {
            setSelected(record);
            deleteCall.open();
          }
        })
      ];
    },
    [canDelete]
  );

  return (
    <>
      {deleteCall.modal}
      <Drawer
        opened={detailOpened}
        onClose={closeDetail}
        position='right'
        size='xl'
        title={<StylishText size='xl'>{t`API Call`}</StylishText>}
      >
        {selected.pk && <ApiCallDetail pk={selected.pk} />}
      </Drawer>
      <InvenTreeTable
        url={apiUrl(ApiEndpoints.api_call_list)}
        tableState={table}
        columns={columns}
        props={{
          params: plugin ? { plugin: plugin } : {},
          rowActions: rowActions,
          tableFilters: filters,
          enableSearch: true,
          enableSelection: canDelete,
          enableBulkDelete: canDelete,
          enableDownload: false,
          onRowClick: (record: any) => {
            setSelected(record);
            openDetail();
          }
        }}
      />
    </>
  );
}
