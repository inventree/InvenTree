import { t } from '@lingui/core/macro';
import {
  Badge,
  Code,
  Divider,
  Group,
  Loader,
  Modal,
  ScrollArea,
  Stack,
  Table,
  Text
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconRefresh } from '@tabler/icons-react';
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
import { showApiErrorMessage } from '../../functions/notifications';
import { useDeleteApiFormModal } from '../../hooks/UseForm';
import { useUserState } from '../../states/UserState';

const STATUS_COLORS: Record<string, string> = {
  received: 'blue',
  processing: 'yellow',
  done: 'green',
  ignored: 'gray',
  failed: 'red'
};

function WebhookStatusBadge({ status }: Readonly<{ status: string }>) {
  return (
    <Badge color={STATUS_COLORS[status] ?? 'gray'} size='sm'>
      {status}
    </Badge>
  );
}

function WebhookMessageDetail({ pk }: Readonly<{ pk: string }>) {
  const query = useQuery({
    queryKey: ['webhook-message', pk],
    queryFn: () =>
      api
        .get(apiUrl(ApiEndpoints.webhook_message_list, pk))
        .then((response) => response.data)
  });

  if (query.isLoading || query.isFetching) {
    return <Loader />;
  }

  const message = query.data ?? {};

  const body =
    message.body === null || message.body === undefined
      ? (message.text ?? '')
      : JSON.stringify(message.body, null, 2);

  return (
    <Stack gap='xs'>
      <Divider />
      <Table>
        <Table.Tbody>
          <Table.Tr>
            <Table.Th>{t`Status`}</Table.Th>
            <Table.Td>
              <WebhookStatusBadge status={message.status} />
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Webhook`}</Table.Th>
            <Table.Td>
              {message.plugin} / {message.key}
            </Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Delivery ID`}</Table.Th>
            <Table.Td>{message.delivery_id ?? '-'}</Table.Td>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>{t`Attempts`}</Table.Th>
            <Table.Td>{message.attempts}</Table.Td>
          </Table.Tr>
          {message.error && (
            <Table.Tr>
              <Table.Th>{t`Error`}</Table.Th>
              <Table.Td>
                <Text c='red' size='sm'>
                  {message.error}
                </Text>
              </Table.Td>
            </Table.Tr>
          )}
        </Table.Tbody>
      </Table>
      <Group justify='space-between'>
        <StylishText size='md'>{t`Message Headers`}</StylishText>
      </Group>
      <ScrollArea.Autosize mah={200}>
        <Code block>{JSON.stringify(message.headers ?? {}, null, 2)}</Code>
      </ScrollArea.Autosize>
      <Group justify='space-between'>
        <StylishText size='md'>{t`Message Body`}</StylishText>
        <CopyButton value={body} size='sm' />
      </Group>
      <ScrollArea.Autosize mah={400}>
        <Code block>{body}</Code>
      </ScrollArea.Autosize>
    </Stack>
  );
}

/*
 * Table of messages received by plugin webhooks
 */
export default function WebhookMessageTable({
  plugin
}: Readonly<{
  plugin?: string;
}>) {
  const table = useTable(
    plugin ? `webhook-message-${plugin}` : 'webhook-message'
  );
  const user = useUserState();

  const [selected, setSelected] = useState<any>({});
  const [detailOpened, { open: openDetail, close: closeDetail }] =
    useDisclosure(false);

  const columns: TableColumn[] = useMemo(() => {
    const cols: TableColumn[] = [
      DateColumn({
        accessor: 'received_at',
        title: t`Received`,
        extra: { showTime: true }
      })
    ];

    if (!plugin) {
      cols.push({
        accessor: 'plugin',
        title: t`Plugin`,
        sortable: false
      });
    }

    cols.push(
      {
        accessor: 'key',
        title: t`Webhook`,
        sortable: false
      },
      {
        accessor: 'status',
        title: t`Status`,
        sortable: true,
        render: (record: any) => <WebhookStatusBadge status={record.status} />
      },
      {
        accessor: 'attempts',
        title: t`Attempts`,
        sortable: true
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
      DateColumn({
        accessor: 'processed_at',
        title: t`Processed`,
        extra: { showTime: true }
      }),
      {
        accessor: 'delivery_id',
        title: t`Delivery ID`,
        switchable: true,
        defaultVisible: false
      }
    );

    return cols;
  }, [plugin]);

  const filters: TableFilter[] = useMemo(() => {
    return [
      {
        name: 'status',
        label: t`Status`,
        description: t`Filter by message status`,
        choices: [
          { value: 'received', label: t`Received` },
          { value: 'processing', label: t`Processing` },
          { value: 'done', label: t`Done` },
          { value: 'ignored', label: t`Ignored` },
          { value: 'failed', label: t`Failed` }
        ]
      }
    ];
  }, []);

  const deleteMessage = useDeleteApiFormModal({
    url: ApiEndpoints.webhook_message_list,
    pk: selected.pk,
    title: t`Delete Webhook Message`,
    table: table
  });

  const replay = useCallback(
    (record: any) => {
      api
        .post(apiUrl(ApiEndpoints.webhook_message_replay, record.pk))
        .then(() => {
          notifications.show({
            title: t`Message queued`,
            message: t`The message will be processed again`,
            color: 'green'
          });
          table.refreshTable();
        })
        .catch((error) => {
          showApiErrorMessage({ error, title: t`Error replaying message` });
        });
    },
    [table]
  );

  const rowActions = useCallback(
    (record: any): RowAction[] => {
      return [
        {
          title: t`Replay`,
          icon: <IconRefresh />,
          hidden: !user.hasChangeRole(UserRoles.admin),
          onClick: () => replay(record)
        },
        RowDeleteAction({
          hidden: !user.hasDeleteRole(UserRoles.admin),
          onClick: () => {
            setSelected(record);
            deleteMessage.open();
          }
        })
      ];
    },
    [user, replay]
  );

  return (
    <>
      {deleteMessage.modal}
      <Modal
        opened={detailOpened}
        onClose={closeDetail}
        title={<StylishText size='lg'>{t`Webhook Message`}</StylishText>}
        size='xl'
      >
        {selected.pk && <WebhookMessageDetail pk={selected.pk} />}
      </Modal>
      <InvenTreeTable
        url={apiUrl(ApiEndpoints.webhook_message_list)}
        tableState={table}
        columns={columns}
        props={{
          params: plugin ? { plugin: plugin } : {},
          rowActions: rowActions,
          tableFilters: filters,
          enableSelection: user.hasDeleteRole(UserRoles.admin),
          enableBulkDelete: user.hasDeleteRole(UserRoles.admin),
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
