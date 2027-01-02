import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  ActionIcon,
  Alert,
  Badge,
  Code,
  Group,
  Modal,
  Stack,
  Text,
  Tooltip
} from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import { modals } from '@mantine/modals';
import { notifications } from '@mantine/notifications';
import {
  IconAlertTriangle,
  IconEye,
  IconKey,
  IconRefresh,
  IconTrash
} from '@tabler/icons-react';
import { useCallback, useMemo, useState } from 'react';

import { CopyButton } from '@lib/components/CopyButton';
import { type RowAction, RowEditAction } from '@lib/components/RowActions';
import { StylishText } from '@lib/components/StylishText';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import useTable from '@lib/hooks/UseTable';
import type { TableFilter } from '@lib/types/Filters';
import type { TableColumn } from '@lib/types/Tables';
import { api } from '../../App';
import {
  BooleanColumn,
  DateColumn,
  UserColumn
} from '../../components/tables/ColumnRenderers';
import { InvenTreeTable } from '../../components/tables/InvenTreeTable';
import { showApiErrorMessage } from '../../functions/notifications';
import {
  useCreateApiFormModal,
  useEditApiFormModal
} from '../../hooks/UseForm';
import { useUserState } from '../../states/UserState';

/*
 * Table of webhook endpoints, declared by plugins with the WebhookMixin.
 *
 * Secrets are never part of the table data: staff users reveal or rotate them on request.
 */
export default function WebhookEndpointTable({
  plugin
}: Readonly<{
  plugin?: string;
}>) {
  const table = useTable(
    plugin ? `webhook-endpoint-${plugin}` : 'webhook-endpoint'
  );
  const user = useUserState();

  const [selected, setSelected] = useState<any>({});
  const [secrets, setSecrets] = useState<string[]>([]);
  const [secretsTitle, setSecretsTitle] = useState<string>('');
  // Endpoint whose secrets are shown (set when all of its secrets are shown, so they can be removed)
  const [secretsEndpoint, setSecretsEndpoint] = useState<number | null>(null);
  const [secretsOpened, { open: openSecrets, close: closeSecrets }] =
    useDisclosure(false);

  const showSecrets = useCallback(
    (title: string, values: string[], endpoint: number | null = null) => {
      setSecretsTitle(title);
      setSecrets(values);
      setSecretsEndpoint(endpoint);
      openSecrets();
    },
    [openSecrets]
  );

  const revealSecret = useCallback(
    (record: any) => {
      api
        .post(apiUrl(ApiEndpoints.webhook_endpoint_reveal_secret, record.pk))
        .then((response) => {
          showSecrets(
            t`Webhook Secrets`,
            response.data.secrets ?? [],
            record.pk
          );
        })
        .catch((error) => {
          showApiErrorMessage({ error, title: t`Error revealing secret` });
        });
    },
    [showSecrets]
  );

  const rotateSecret = useCallback(
    (record: any) => {
      modals.openConfirmModal({
        title: <StylishText size='lg'>{t`Rotate Secret`}</StylishText>,
        children: (
          <Text>
            <Trans>
              A new secret is added. The existing secret stays valid until it is
              removed, so the sender can be updated first.
            </Trans>
          </Text>
        ),
        labels: { confirm: t`Rotate`, cancel: t`Cancel` },
        onConfirm: () => {
          api
            .post(
              apiUrl(ApiEndpoints.webhook_endpoint_rotate_secret, record.pk)
            )
            .then((response) => {
              table.refreshTable();
              showSecrets(t`New Webhook Secret`, response.data.secrets ?? []);
            })
            .catch((error) => {
              showApiErrorMessage({ error, title: t`Error rotating secret` });
            });
        }
      });
    },
    [showSecrets, table]
  );

  const removeSecret = useCallback(
    (secret: string) => {
      if (secretsEndpoint === null) {
        return;
      }

      modals.openConfirmModal({
        title: <StylishText size='lg'>{t`Remove Secret`}</StylishText>,
        children: (
          <Stack gap='xs'>
            <Text>
              <Trans>
                Messages signed with this secret will be rejected. Only remove
                it once the sending service uses another secret.
              </Trans>
            </Text>
            <Code style={{ wordBreak: 'break-all' }}>{secret}</Code>
          </Stack>
        ),
        labels: { confirm: t`Remove`, cancel: t`Cancel` },
        confirmProps: { color: 'red' },
        onConfirm: () => {
          api
            .post(
              apiUrl(
                ApiEndpoints.webhook_endpoint_remove_secret,
                secretsEndpoint
              ),
              { secret: secret }
            )
            .then(() => {
              setSecrets((current) => current.filter((s) => s !== secret));
              table.refreshTable();
              notifications.show({
                title: t`Secret removed`,
                message: t`The secret is no longer accepted`,
                color: 'green'
              });
            })
            .catch((error) => {
              showApiErrorMessage({ error, title: t`Error removing secret` });
            });
        }
      });
    },
    [secretsEndpoint, table]
  );

  const editEndpoint = useEditApiFormModal({
    url: ApiEndpoints.webhook_endpoint_list,
    pk: selected.pk,
    title: t`Edit Webhook`,
    fields: {
      name: {},
      active: {},
      user: {
        hidden: !user.isStaff() || selected.run_as_user == 'none',
        label: t`Run as user`,
        description: t`Changes made while processing messages are attributed to this user`
      }
    },
    table: table
  });

  const setSecret = useCreateApiFormModal({
    url: ApiEndpoints.webhook_endpoint_set_secret,
    pk: selected.pk,
    title: t`Set Secret`,
    preFormContent: (
      <Alert color='blue'>
        {t`Enter the signing secret issued by the sending service. It replaces any existing secrets.`}
      </Alert>
    ),
    fields: {
      secret: {
        field_type: 'password',
        label: t`Secret`,
        required: true
      }
    },
    successMessage: t`Secret saved`,
    table: table
  });

  const columns: TableColumn[] = useMemo(() => {
    const cols: TableColumn[] = [];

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
        sortable: true,
        render: (record: any) => (
          <Group gap='xs' wrap='nowrap' justify='space-between'>
            <Text size='sm'>{record.key}</Text>
            <Group gap='xs' wrap='nowrap'>
              {!record.declared && (
                <Tooltip
                  label={t`This webhook is not declared by an active plugin`}
                >
                  <Badge color='gray' size='xs'>{t`Not declared`}</Badge>
                </Tooltip>
              )}
              {record.declared && !record.verified && (
                <Tooltip
                  label={t`Messages to this webhook are not verified - anyone with the URL can send them`}
                >
                  <Badge color='orange' size='xs'>{t`Unverified`}</Badge>
                </Tooltip>
              )}
              {record.verified && record.secret_count == 0 && (
                <Tooltip
                  label={t`No secret configured - all messages are rejected`}
                >
                  <Badge color='red' size='xs'>{t`No secret`}</Badge>
                </Tooltip>
              )}
              {record.run_as_user == 'required' && !record.user && (
                <Tooltip
                  label={t`Messages are not processed until a run-as user is set`}
                >
                  <Badge color='red' size='xs'>{t`User required`}</Badge>
                </Tooltip>
              )}
            </Group>
          </Group>
        )
      },
      {
        accessor: 'name',
        title: t`Name`,
        sortable: true
      },
      {
        accessor: 'url',
        title: t`URL`,
        render: (record: any) => (
          <Group gap='xs' wrap='nowrap'>
            <Text size='xs' ff='monospace'>
              {record.url}
            </Text>
            <CopyButton value={record.url} size='xs' />
          </Group>
        )
      },
      BooleanColumn({
        accessor: 'active',
        title: t`Active`,
        sortable: true
      }),
      {
        accessor: 'secret_count',
        title: t`Secrets`,
        switchable: true
      },
      UserColumn({
        accessor: 'user_detail',
        ordering: 'user',
        title: t`Run As`,
        sortable: false
      }),
      DateColumn({
        accessor: 'last_received',
        title: t`Last Received`,
        extra: { showTime: true }
      }),
      {
        accessor: 'messages_total',
        title: t`Messages`,
        render: (record: any) => (
          <Group gap='xs' wrap='nowrap'>
            <Text size='sm'>{record.messages_total}</Text>
            {record.messages_failed > 0 && (
              <Badge color='red' size='xs'>
                {t`${record.messages_failed} failed`}
              </Badge>
            )}
          </Group>
        )
      }
    );

    return cols;
  }, [plugin]);

  const filters: TableFilter[] = useMemo(() => {
    return [
      {
        name: 'active',
        label: t`Active`,
        description: t`Show active webhooks`
      }
    ];
  }, []);

  const rowActions = useCallback(
    (record: any): RowAction[] => {
      const canManageSecrets =
        user.isStaff() && user.hasChangeRole(UserRoles.admin);

      return [
        RowEditAction({
          hidden: !user.hasChangeRole(UserRoles.admin),
          onClick: () => {
            setSelected(record);
            editEndpoint.open();
          }
        }),
        {
          title: t`Reveal Secret`,
          icon: <IconEye />,
          hidden:
            !canManageSecrets || !record.verified || record.secret_count == 0,
          onClick: () => revealSecret(record)
        },
        {
          title: t`Rotate Secret`,
          icon: <IconRefresh />,
          hidden:
            !canManageSecrets ||
            !record.verified ||
            record.secret_mode != 'generate',
          onClick: () => rotateSecret(record)
        },
        {
          title: t`Set Secret`,
          icon: <IconKey />,
          hidden: !canManageSecrets || !record.verified,
          onClick: () => {
            setSelected(record);
            setSecret.open();
          }
        }
      ];
    },
    [user, revealSecret, rotateSecret]
  );

  return (
    <>
      {editEndpoint.modal}
      {setSecret.modal}
      <Modal
        opened={secretsOpened}
        onClose={() => {
          setSecrets([]);
          setSecretsEndpoint(null);
          closeSecrets();
        }}
        title={<StylishText size='lg'>{secretsTitle}</StylishText>}
        size='lg'
        centered
        data-testid='webhook-secrets'
      >
        <Stack gap='xs'>
          <Alert color='yellow' icon={<IconAlertTriangle />}>
            {t`Anyone with this secret can send messages to this webhook. Copy it into the sending service only.`}
          </Alert>
          {secrets.map((secret: string) => (
            <Group key={secret} gap='xs' wrap='nowrap'>
              <Code style={{ wordBreak: 'break-all' }}>{secret}</Code>
              <CopyButton value={secret} size='sm' />
              {secretsEndpoint !== null && secrets.length > 1 && (
                <Tooltip label={t`Remove secret`}>
                  <ActionIcon
                    color='red'
                    variant='transparent'
                    aria-label='remove-secret'
                    onClick={() => removeSecret(secret)}
                  >
                    <IconTrash />
                  </ActionIcon>
                </Tooltip>
              )}
            </Group>
          ))}
          {secretsEndpoint !== null && secrets.length > 1 && (
            <Text size='sm' c='dimmed'>
              {t`All of these secrets are accepted. Once the sending service uses the newest secret, remove the old one.`}
            </Text>
          )}
        </Stack>
      </Modal>
      <InvenTreeTable
        url={apiUrl(ApiEndpoints.webhook_endpoint_list)}
        tableState={table}
        columns={columns}
        props={{
          params: plugin ? { plugin: plugin } : {},
          rowActions: rowActions,
          tableFilters: filters,
          enableDownload: false
        }}
      />
    </>
  );
}
