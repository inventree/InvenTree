import { ActionButton } from '@lib/components/ActionButton';
import { Boundary } from '@lib/components/Boundary';
import { ButtonMenu } from '@lib/components/ButtonMenu';
import { SearchInput } from '@lib/components/SearchInput';
import { StylishText } from '@lib/components/StylishText';
import { TableColumnSelect } from '@lib/components/TableColumnSelect';
import { resolveItem } from '@lib/functions/Conversion';
import type { TableFilter } from '@lib/types/Filters';
import type {
  InvenTreeTableProps,
  TableSearchField,
  TableState
} from '@lib/types/Tables';
import { t } from '@lingui/core/macro';
import {
  ActionIcon,
  Alert,
  Divider,
  Group,
  HoverCard,
  Indicator,
  Paper,
  Space,
  Stack,
  Text,
  Tooltip
} from '@mantine/core';
import { showNotification } from '@mantine/notifications';
import {
  IconBarcode,
  IconBolt,
  IconDownload,
  IconExclamationCircle,
  IconFilter,
  IconRefresh,
  IconTrash
} from '@tabler/icons-react';
import { useMemo, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Fragment } from 'react/jsx-runtime';
import useDataExport from '../../hooks/UseDataExport';
import { useDeleteApiFormModal } from '../../hooks/UseForm';
import { usePluginUIFeature } from '../../hooks/UsePluginUIFeature';
import { PrintingActions } from '../buttons/PrintingActions';
import { ApiIcon } from '../items/ApiIcon';
import type { TableActionUIFeature } from '../plugins/PluginUIFeatureTypes';
import { FilterPreview, FilterSelectDrawer } from './FilterSelectDrawer';
import { TableSearchFieldSelect } from './TableSearchFieldSelect';

/**
 * Render a composite header for an InvenTree table
 */
export default function InvenTreeTableHeader({
  tableUrl,
  tableState,
  tableProps,
  hasSwitchableColumns,
  columns,
  filters,
  queryFilters,
  clearQueryFilters,
  toggleColumn,
  searchFieldOptions,
  searchFields,
  setSearchFields
}: Readonly<{
  tableUrl?: string;
  tableState: TableState;
  tableProps: InvenTreeTableProps<any>;
  hasSwitchableColumns: boolean;
  columns: any;
  filters: TableFilter[];
  queryFilters?: URLSearchParams;
  clearQueryFilters: () => void;
  toggleColumn: (column: string) => void;
  searchFieldOptions: TableSearchField[];
  searchFields: string[];
  setSearchFields: (fields: string[]) => void;
}>) {
  const location = useLocation();
  const pluginActions = usePluginUIFeature<TableActionUIFeature>({
    featureType: 'table_action',
    enabled:
      !!(tableProps.enableSelection || tableProps.enableBulkDelete) &&
      !!(tableProps.modelType || tableProps.pluginTableId),
    context: {
      location: location.pathname,
      model_type: tableProps.modelType,
      table_url: tableUrl,
      table_id: tableProps.pluginTableId
    }
  });

  // Filter list visibility
  const [filtersVisible, setFiltersVisible] = useState<boolean>(false);

  // Construct export filters
  const exportFilters = useMemo(() => {
    const filters: Record<string, any> = {};

    // Add in any additional parameters which have a defined value
    for (const [key, value] of Object.entries(tableProps.params ?? {})) {
      if (value != undefined) {
        filters[key] = value;
      }
    }

    // Add in active filters
    if (tableState.filterSet.activeFilters) {
      tableState.filterSet.activeFilters.forEach((filter) => {
        filters[filter.name] = filter.value;
      });
    }

    // Allow overriding of query parameters
    if (queryFilters) {
      for (const [key, value] of queryFilters) {
        if (value != undefined) {
          filters[key] = value;
        }
      }
    }

    // Limit the search to the selected fields (if any)
    if (tableState.searchTerm && searchFields.length > 0) {
      filters.search_fields = searchFields.join(',');
    }

    return filters;
  }, [
    tableProps.params,
    tableState.filterSet,
    tableState.searchTerm,
    queryFilters,
    searchFields
  ]);

  const exportModal = useDataExport({
    url: tableUrl ?? '',
    enabled: !!tableUrl && tableProps?.enableDownload != false,
    filters: exportFilters,
    searchTerm: tableState.searchTerm
  });

  const bulkDeleteIds: number[] = useMemo(() => {
    if (!tableProps.enableBulkDelete) {
      return [];
    }

    const selectedRecords = tableState.selectedRecords ?? [];
    const filterFn = tableProps.bulkDeleteFilter ?? (() => true);

    return selectedRecords
      .filter((record) => filterFn(record))
      .map(
        (record) => resolveItem(record, tableState.idAccessor || 'pk') as number
      );
  }, [
    tableProps.enableBulkDelete,
    tableProps.bulkDeleteFilter,
    tableState.idAccessor,
    tableState.selectedRecords
  ]);

  const deleteItemsText = useMemo(() => {
    const N = bulkDeleteIds.length;

    if (N === 0) {
      return t`No items selected`;
    } else if (N === 1) {
      return t`1 selected item will be deleted`;
    } else {
      return t`${N} selected items will be deleted`;
    }
  }, [bulkDeleteIds]);

  const deleteRecords = useDeleteApiFormModal({
    url: tableUrl ?? '',
    title: t`Delete Selected Items`,
    preFormContent: (
      <Alert
        color='red'
        title={t`Are you sure you want to delete the selected items?`}
      >
        <Stack gap='xs'>
          <Text size='sm'>{deleteItemsText}</Text>
          <Text size='sm'>{t`This action cannot be undone`}</Text>
        </Stack>
      </Alert>
    ),
    initialData: {
      items: bulkDeleteIds
    },
    fields: {
      items: {
        hidden: true
      }
    },
    successMessage: t`Items deleted`,
    onFormError: (response) => {
      showNotification({
        id: 'bulk-delete-error',
        title: t`Error`,
        message: t`Failed to delete items`,
        color: 'red',
        icon: <IconExclamationCircle />,
        autoClose: 5000
      });
    },
    onFormSuccess: () => {
      tableState.clearSelectedRecords();
      tableState.refreshTable();

      if (tableProps.afterBulkDelete) {
        tableProps.afterBulkDelete();
      }
    }
  });

  const hasCustomSearch = useMemo(() => {
    return queryFilters?.has('search');
  }, [queryFilters]);

  const hasCustomFilters = useMemo(() => {
    return (queryFilters?.size ?? 0) > 0;
  }, [queryFilters]);

  // Extract ID values for label and report printing
  const printingIdValues = useMemo(() => {
    return (
      tableState.selectedRecords?.map((record) => {
        return resolveItem(record, tableProps.printingAccessor ?? 'pk');
      }) ?? []
    );
  }, [tableProps.printingAccessor, tableState.selectedRecords]);

  return (
    <>
      {exportModal.modal}
      {deleteRecords.modal}
      {tableProps.enableFilters && (filters.length ?? 0) > 0 && (
        <Boundary label={`InvenTreeTableFilterDrawer-${tableState.tableKey}`}>
          <FilterSelectDrawer
            availableFilters={filters}
            filterSet={tableState.filterSet}
            opened={filtersVisible}
            onClose={() => setFiltersVisible(false)}
          />
        </Boundary>
      )}
      {(hasCustomFilters || hasCustomSearch) && (
        <Alert
          color='yellow'
          withCloseButton
          title={t`Custom table filters are active`}
          onClose={() => clearQueryFilters()}
        />
      )}
      <Group
        justify='apart'
        grow={!tableProps.tableActionsFullWidth}
        wrap='nowrap'
      >
        <Group
          justify='left'
          key='custom-actions'
          gap={5}
          wrap='nowrap'
          style={
            tableProps.tableActionsFullWidth
              ? { flex: '1 1 auto', minWidth: 'max-content' }
              : undefined
          }
        >
          <PrintingActions
            items={printingIdValues}
            modelType={tableProps.modelType}
            enableLabels={tableProps.enableLabels}
            enableReports={tableProps.enableReports}
          />
          {(tableProps.barcodeActions?.length ?? 0) > 0 && (
            <ButtonMenu
              key='barcode-actions'
              icon={<IconBarcode />}
              label={t`Barcode Actions`}
              tooltip={t`Barcode Actions`}
              actions={tableProps.barcodeActions ?? []}
            />
          )}
          {tableProps.enableBulkDelete && (
            <ActionButton
              disabled={!tableState.hasSelectedRecords}
              icon={<IconTrash />}
              color='red'
              tooltip={t`Delete selected records`}
              onClick={() => {
                deleteRecords.open();
              }}
            />
          )}
          {pluginActions
            .filter(({ options: action }) => !!action.source)
            .map(({ options: action, func }) => (
              <ActionButton
                key={`${action.plugin_name}-${action.key}`}
                tooltip={action.title}
                tooltipAlignment='bottom'
                icon={
                  action.icon ? <ApiIcon name={action.icon} /> : <IconBolt />
                }
                color={action.options?.color}
                disabled={
                  (action.options?.requires_selection ?? true) &&
                  !tableState.hasSelectedRecords
                }
                onClick={() => {
                  const selectedIds = [...tableState.selectedIds];
                  void Promise.resolve()
                    .then(() =>
                      func({
                        selectedIds,
                        modelType: tableProps.modelType,
                        tableId: tableProps.pluginTableId,
                        tableUrl,
                        refreshTable: tableState.refreshTable,
                        clearSelectedRecords: tableState.clearSelectedRecords
                      })
                    )
                    .catch((error) => {
                      console.error('Plugin table action failed:', error);
                      showNotification({
                        title: t`Plugin action failed`,
                        message: action.title,
                        color: 'red'
                      });
                    });
                }}
              />
            ))}
          {tableProps.tableActions?.map((group, idx) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: no stable key
            <Fragment key={`table-action-${idx}`}>{group}</Fragment>
          ))}
        </Group>
        {!tableProps.tableActionsFullWidth && <Space />}
        <Group justify='right' gap={5} wrap='nowrap'>
          {tableProps.enableSearch && (
            <SearchInput
              disabled={hasCustomSearch}
              searchCallback={(term: string) => tableState.setSearchTerm(term)}
            />
          )}
          {tableProps.enableSearch && (
            <TableSearchFieldSelect
              fields={searchFieldOptions}
              disabled={hasCustomSearch}
              selectedFields={searchFields}
              onChange={setSearchFields}
            />
          )}
          {tableProps.enableRefresh && (
            <ActionIcon variant='transparent' aria-label='table-refresh'>
              <Tooltip label={t`Refresh data`} position='top-end'>
                <IconRefresh
                  onClick={() => {
                    tableState.refreshTable();
                    tableState.clearSelectedRecords();
                  }}
                />
              </Tooltip>
            </ActionIcon>
          )}
          {hasSwitchableColumns && (
            <TableColumnSelect
              columns={columns}
              onToggleColumn={toggleColumn}
            />
          )}
          {tableProps.enableFilters && filters.length > 0 && (
            <Indicator
              size='xs'
              label={tableState.filterSet.activeFilters?.length ?? 0}
              disabled={tableState.filterSet.activeFilters?.length == 0}
            >
              <ActionIcon
                disabled={hasCustomFilters}
                variant='transparent'
                aria-label='table-select-filters'
              >
                <HoverCard
                  position='bottom-end'
                  withinPortal={true}
                  disabled={
                    hasCustomFilters ||
                    !tableState.filterSet.activeFilters?.length
                  }
                >
                  <HoverCard.Target>
                    <Tooltip
                      label={t`Table Filters`}
                      position='top-end'
                      disabled={!!tableState.filterSet.activeFilters?.length}
                    >
                      <IconFilter
                        onClick={() => setFiltersVisible(!filtersVisible)}
                      />
                    </Tooltip>
                  </HoverCard.Target>
                  <HoverCard.Dropdown>
                    <Paper p='sm' withBorder>
                      <Stack gap='xs'>
                        <StylishText size='md'>{t`Active Filters`}</StylishText>
                        <Divider />
                        {tableState.filterSet.activeFilters?.map((filter) => (
                          <FilterPreview
                            key={filter.name}
                            filter={filter}
                            filters={tableProps.tableFilters}
                          />
                        ))}
                      </Stack>
                    </Paper>
                  </HoverCard.Dropdown>
                </HoverCard>
              </ActionIcon>
            </Indicator>
          )}
          {tableUrl && tableProps.enableDownload && (
            <ActionIcon variant='transparent' aria-label='table-export-data'>
              <Tooltip label={t`Export data`} position='top-end'>
                <IconDownload onClick={exportModal.open} />
              </Tooltip>
            </ActionIcon>
          )}
        </Group>
      </Group>
    </>
  );
}
