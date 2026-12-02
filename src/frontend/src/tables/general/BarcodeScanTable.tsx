import { ActionButton } from '@lib/components/ActionButton';
import type { RowAction } from '@lib/components/RowActions';
import useTable from '@lib/hooks/UseTable';
import type { TableColumn } from '@lib/types/Tables';
import { t } from '@lingui/core/macro';
import { IconTrash } from '@tabler/icons-react';
import { useCallback, useEffect, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import type { BarcodeScanItem } from '../../components/barcodes/BarcodeScanItem';
import { RenderInstance } from '../../components/render/Instance';
import { InvenTreeTable } from '../../components/tables/InvenTreeTable';

import { AppRowViewAction } from '../../components/tables/AppRowActions';
import { getRegionalLocale } from '../../contexts/RegionalLocaleContext';
import { useUserState } from '../../states/UserState';

/**
 * A table for showing barcode scan history data on the scan index page
 */
export default function BarcodeScanTable({
  records,
  onItemsSelected,
  onItemsDeleted
}: Readonly<{
  records: BarcodeScanItem[];
  onItemsSelected: (items: string[]) => void;
  onItemsDeleted: (items: string[]) => void;
}>) {
  const navigate = useNavigate();
  const user = useUserState();

  const table = useTable('barcode-scan-results', { idAccessor: 'id' });

  const tableColumns: TableColumn[] = useMemo(() => {
    return [
      {
        accessor: 'instance',
        title: t`Item`,
        sortable: false,
        switchable: false,
        render: (record) => {
          if (record.instance) {
            return (
              <RenderInstance model={record.model} instance={record.instance} />
            );
          } else {
            return '-';
          }
        }
      },
      {
        accessor: 'model',
        title: t`Model`,
        sortable: false
      },
      {
        accessor: 'barcode',
        title: t`Barcode`,
        sortable: false
      },
      {
        accessor: 'timestamp',
        title: t`Timestamp`,
        sortable: false,
        render: (record) => {
          return record.timestamp?.toLocaleString(getRegionalLocale());
        }
      }
    ];
  }, []);

  const rowActions = useCallback((record: BarcodeScanItem) => {
    const actions: RowAction[] = [];

    if (record.model && record.pk && record.instance) {
      actions.push(
        AppRowViewAction({
          title: t`View Item`,
          modelId: record.instance?.pk,
          modelType: record.model,
          navigate: navigate,
          hidden: !user.hasViewPermission(record.model)
        })
      );
    }

    return actions;
  }, []);

  const tableActions = useMemo(() => {
    return [
      <ActionButton
        disabled={!table.hasSelectedRecords}
        icon={<IconTrash />}
        color='red'
        tooltip={t`Delete selected records`}
        onClick={() => {
          onItemsDeleted(table.selectedIds);
          table.clearSelectedRecords();
        }}
      />
    ];
  }, [table.hasSelectedRecords, table.selectedIds]);

  useEffect(() => {
    onItemsSelected(table.selectedIds);
  }, [table.selectedIds]);

  return (
    <>
      <InvenTreeTable
        tableState={table}
        tableData={records}
        columns={tableColumns}
        props={{
          enableFilters: false,
          enableSelection: true,
          enablePagination: false,
          enableSearch: false,
          enableRefresh: false,
          rowActions: rowActions,
          tableActions: tableActions
        }}
      />
    </>
  );
}
