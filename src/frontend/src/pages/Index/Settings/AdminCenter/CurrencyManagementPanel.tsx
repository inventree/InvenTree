import { t } from '@lingui/core/macro';
import { Divider, Stack } from '@mantine/core';
import { showNotification } from '@mantine/notifications';
import { IconReload } from '@tabler/icons-react';
import { useCallback, useMemo, useState } from 'react';

import { ActionButton } from '@lib/components/ActionButton';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { apiUrl } from '@lib/functions/Api';
import useTable from '@lib/hooks/UseTable';
import { api } from '../../../../App';
import { FactCollection } from '../../../../components/settings/FactCollection';
import { GlobalSettingList } from '../../../../components/settings/SettingList';
import { InvenTreeTable } from '../../../../components/tables/InvenTreeTable';
import { showApiErrorMessage } from '../../../../functions/notifications';
import useBackgroundTask from '../../../../hooks/UseBackgroundTask';

/*
 * Table for displaying available currencies
 */
export function CurrencyTable({
  setInfo
}: Readonly<{ setInfo: (info: any) => void }>) {
  const table = useTable('currency', { idAccessor: 'currency' });
  const columns = useMemo(() => {
    return [
      {
        accessor: 'currency',
        title: t`Currency`,
        switchable: false
      },
      {
        accessor: 'rate',
        title: t`Rate`,
        switchable: false
      }
    ];
  }, []);

  // ID of the background task which is updating the exchange rates
  const [taskId, setTaskId] = useState<string>('');
  const [refreshing, setRefreshing] = useState<boolean>(false);

  // Monitor the background task - and only reload the rates once it has finished
  useBackgroundTask({
    taskId: taskId,
    title: t`Exchange Rates`,
    message: t`Updating exchange rates`,
    successMessage: t`Exchange rates updated`,
    failureMessage: t`Exchange rate update failed`,
    errorMessage: t`Exchange rate update error`,
    onSuccess: () => table.refreshTable(),
    onComplete: () => {
      setTaskId('');
      setRefreshing(false);
    },
    onError: () => {
      setTaskId('');
      setRefreshing(false);
    }
  });

  const refreshCurrencies = useCallback(() => {
    setRefreshing(true);

    api
      .post(apiUrl(ApiEndpoints.currency_refresh), {})
      .then((response) => {
        const data = response.data ?? {};

        if (data.task_id) {
          // Offloaded to the background worker
          setTaskId(data.task_id);
          return;
        }

        // The update was run immediately (background worker not running)
        setRefreshing(false);

        if (data.success) {
          table.refreshTable();
          showNotification({
            title: t`Success`,
            message: t`Exchange rates updated`,
            color: 'green'
          });
        } else {
          showNotification({
            title: t`Exchange rate update error`,
            message: t`Exchange rate update failed`,
            color: 'red'
          });
        }
      })
      .catch((error) => {
        setRefreshing(false);
        showApiErrorMessage({
          error: error,
          title: t`Exchange rate update error`
        });
      });
  }, [table.refreshTable]);

  const tableActions = useMemo(() => {
    return [
      <ActionButton
        key='refresh'
        onClick={refreshCurrencies}
        disabled={refreshing}
        tooltip={t`Refresh currency exchange rates`}
        icon={<IconReload />}
      />
    ];
  }, [refreshCurrencies, refreshing]);

  return (
    <InvenTreeTable
      url={apiUrl(ApiEndpoints.currency_list)}
      tableState={table}
      columns={columns}
      props={{
        tableActions: tableActions,
        dataFormatter: (data: any) => {
          setInfo(data);
          const rates = data.exchange_rates ?? {};

          return Object.entries(rates).map(([currency, rate]) => {
            return {
              currency: currency,
              rate: rate
            };
          });
        }
      }}
    />
  );
}

export default function CurrencyManagementPanel() {
  const [info, setInfo] = useState<any>({});

  return (
    <Stack gap='xs'>
      <FactCollection
        items={[
          { title: t`Last fetched`, value: info?.updated },
          { title: t`Base currency`, value: info?.base_currency }
        ]}
      />
      <Divider />
      <CurrencyTable setInfo={setInfo} />
      <Divider />
      <GlobalSettingList
        keys={[
          'INVENTREE_DEFAULT_CURRENCY',
          'CURRENCY_CODES',
          'CURRENCY_UPDATE_PLUGIN',
          'CURRENCY_UPDATE_INTERVAL'
        ]}
      />
    </Stack>
  );
}
