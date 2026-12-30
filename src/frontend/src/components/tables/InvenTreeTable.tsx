import { Boundary } from '@lib/components/Boundary';
import { CopyableCell } from '@lib/components/CopyableCell';
import { RowActions } from '@lib/components/RowActions';
import { ModelInformationDict } from '@lib/enums/ModelInformation';
import { resolveItem } from '@lib/functions/Conversion';
import { cancelEvent } from '@lib/functions/Events';
import { mapFields } from '@lib/functions/Forms';
import {
  eventModified,
  getDetailUrl,
  navigateToLink
} from '@lib/functions/Navigation';
import { useStoredTableState } from '@lib/states/StoredTableState';
import type { TableFilter } from '@lib/types/Filters';
import type { ApiFormFieldSet } from '@lib/types/Forms';
import type { RowAction } from '@lib/types/Tables';
import type {
  InvenTreeTableProps,
  InvenTreeTableRenderProps,
  TableColumn,
  TableSearchField,
  TableState
} from '@lib/types/Tables';
import { t } from '@lingui/core/macro';
import { ActionIcon, Box, Stack } from '@mantine/core';
import { IconArrowRight, IconClick } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import {
  type ContextMenuItemOptions,
  useContextMenu
} from 'mantine-contextmenu';
import {
  DataTable,
  type DataTableRowExpansionProps,
  type DataTableSortStatus,
  useDataTableColumns
} from 'mantine-datatable';
import type React from 'react';
import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState
} from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { useApi } from '../../contexts/ApiContext';
import {
  buildDetailNavigationUrl,
  excludeDetailNavigationParams,
  extractDetailNavigationParams,
  isSafeApiListUrl
} from '../../functions/DetailNavigation';
import { extractAvailableFields } from '../../functions/forms';
import { showApiErrorMessage } from '../../functions/notifications';
import { useLocalState } from '../../states/LocalState';
import { usePreviewDrawerState } from '../../states/PreviewDrawerState';
import { useUserSettingsState } from '../../states/SettingsStates';
import { ColumnFilterPopover } from './FilterSelectDrawer';
import InvenTreeTableHeader from './InvenTreeTableHeader';
import NestedRowCell from './NestedRowCell';

const ACTIONS_COLUMN_ACCESSOR: string = '--actions--';
const PAGE_SIZES = [10, 15, 20, 25, 50, 100, 500];

// Key used to attach nesting information to child rows
const NESTED_ROW_INFO: string = '__nested';

// Nesting information attached to each child row
type NestedRowInfo = {
  key: string;
  depth: number;
};

/**
 * Determine if a record is a nested (child) row, inserted below a parent row
 */
export function isNestedRecord(record: any): boolean {
  return !!record?.[NESTED_ROW_INFO];
}

// State of a single expanded (or expanding) parent row
type NestedRowState<T> = {
  expanded: boolean;
  loading: boolean;
  children?: T[];
};

/*
 * Context which indicates whether any table rows are currently selected.
 *
 * This is provided via context (rather than being captured by the column
 * render functions) so that the column definitions do not need to be rebuilt,
 * and every row re-rendered, each time the selection changes.
 */
const TableSelectionContext = createContext<boolean>(false);

/*
 * Cell which renders the row actions for a single table row.
 *
 * Memoized, so that it is only re-rendered when the record (or the available
 * actions) change, or when the table selection becomes empty / non-empty.
 */
const RowActionsCell = memo(function RowActionsCell({
  record,
  index,
  rowActions
}: Readonly<{
  record: any;
  index?: number;
  rowActions: (record: any) => RowAction[];
}>) {
  const hasSelection = useContext(TableSelectionContext);

  return (
    <RowActions
      actions={rowActions(record) ?? []}
      disabled={hasSelection}
      index={index}
    />
  );
});

/*
 * Memoized wrapper for the contents of a single table cell.
 *
 * The cell is only re-rendered when the record, row index or render function
 * change - e.g. not when the row selection changes, which re-renders every row.
 */
const TableCell = memo(function TableCell({
  record,
  index,
  render
}: Readonly<{
  record: any;
  index?: number;
  render: (record: any, index?: number) => React.ReactNode;
}>) {
  return <>{render(record, index)}</>;
});

/**
 * Default table properties (used if not specified)
 */
const defaultInvenTreeTableProps: InvenTreeTableProps = {
  params: {},
  noRecordsText: t`No records found`,
  enableDownload: false,
  enableLabels: false,
  enableReports: false,
  enableFilters: true,
  enablePagination: true,
  enableRefresh: true,
  enableSearch: true,
  enableSelection: false,
  defaultSortColumn: '',
  barcodeActions: [],
  printingAccessor: 'pk',
  tableFilters: [],
  tableActions: []
};

/**
 * Table Component which extends DataTable with custom InvenTree functionality
 *
 * This component is not used directly - instead, the "InvenTreeTable" component is a wrapper,
 * which provides the necessary context and state management for this internal component.
 *
 * This function is also provided to the plugin context, and when used by external plugins,
 * it must be supplied with with following additional context items:
 * - api: AxiosInstance - The API instance for making requests to the server
 * - navigate: NavigateFunction - The navigation function for navigating to different pages
 */
export function InvenTreeTableInternal<T extends Record<string, any>>({
  url,
  tableState,
  tableData,
  columns,
  props,
  api,
  navigate,
  showContextMenu,
  searchParams,
  setSearchParams
}: Readonly<InvenTreeTableRenderProps<T>>) {
  const { userTheme } = useLocalState();

  const {
    pageSize,
    setPageSize,
    getHiddenColumns,
    setHiddenColumns,
    getTableColumnNames,
    setTableColumnNames,
    getTableSearchFields,
    setTableSearchFields,
    getTableSorting,
    setTableSorting
  } = useStoredTableState();

  const [fieldNames, setFieldNames] = useState<Record<string, string>>({});

  // Fields which can be searched (as provided by the server)
  const [searchFieldOptions, setSearchFieldOptions] = useState<
    TableSearchField[]
  >([]);

  // Subset of fields to search in (an empty list means "search all fields")
  const [searchFields, setSearchFields] = useState<string[]>([]);

  // The search fields only affect the query while a search term is active
  const activeSearchFields: string = useMemo(() => {
    return tableState.searchTerm ? searchFields.join(',') : '';
  }, [tableState.searchTerm, searchFields]);

  const userSettings = useUserSettingsState();

  const showPreviewPanel = useMemo(() => {
    return userSettings.isSet('ENABLE_PREVIEW_PANEL');
  }, [userSettings]);

  const stickyTableHeader = useMemo(() => {
    return userSettings.isSet('STICKY_TABLE_HEADER');
  }, [userSettings]);

  const rotateTableHeaders = useMemo(() => {
    return userSettings.isSet('ROTATE_TABLE_HEADERS');
  }, [userSettings]);

  const tableSearchParams = useMemo(() => {
    return searchParams
      ? excludeDetailNavigationParams(searchParams)
      : undefined;
  }, [searchParams]);

  const clearTableSearchParams = useCallback(() => {
    setSearchParams?.(
      searchParams
        ? extractDetailNavigationParams(searchParams)
        : new URLSearchParams()
    );
  }, [searchParams, setSearchParams]);

  // Key used for caching table data
  const cacheKey = useMemo(() => {
    const key: string = `tbl-${tableState.tableKey}`;

    // Remove anything after (and including) "mantine"
    const mantineIndex = key.indexOf('-mantine');
    if (mantineIndex >= 0) {
      return key.substring(0, mantineIndex);
    } else {
      return key;
    }
  }, [tableState.tableKey]);

  // Construct table filters - note that we can introspect filter labels from column names
  const filters: TableFilter[] = useMemo(() => {
    return (
      props.tableFilters
        ?.filter((f: any) => f.active != false)
        ?.map((filter) => {
          return {
            ...filter,
            label: filter.label ?? fieldNames[filter.name] ?? `${filter.name}`
          };
        }) ?? []
    );
  }, [props.tableFilters, fieldNames]);

  // Build table properties based on provided props (and default props)
  const tableProps: InvenTreeTableProps<T> = useMemo(() => {
    return {
      ...defaultInvenTreeTableProps,
      ...props
    };
  }, [props]);

  // Request OPTIONS data from the API, before we load the table
  const tableOptionQuery = useQuery({
    enabled: !!url && !tableData,
    queryKey: [
      'options',
      url,
      cacheKey,
      tableProps.params,
      props.enableColumnCaching
    ],
    retry: 5,
    retryDelay: (attempt: number) => (1 + attempt) * 250,
    throwOnError: (error: any) => {
      showApiErrorMessage({
        error: error,
        title: t`Error loading table options`
      });

      return true;
    },
    refetchOnMount: true,
    gcTime: 5000,
    queryFn: async () => {
      if (!url) {
        return null;
      }

      if (props.enableColumnCaching == false) {
        return null;
      }

      // If we already have field names (and search fields), no need to fetch them again
      if (
        fieldNames &&
        Object.keys(fieldNames).length > 0 &&
        getTableSearchFields(cacheKey) != null
      ) {
        return null;
      }

      return api
        .options(url, {
          params: tableProps.params
        })
        .then((response) => {
          if (response.status == 200) {
            // Extract field information from the API

            const names: Record<string, string> = {};

            const fields: ApiFormFieldSet =
              extractAvailableFields(response, 'GET', true) || {};

            // Extract flattened map of fields
            mapFields(fields, (path, field) => {
              if (field.label) {
                names[path] = field.label;
              }
            });

            setFieldNames(names);
            setTableColumnNames(cacheKey)(names);

            // Extract the fields which can be searched
            const searchFields: TableSearchField[] =
              response.data?.search_fields ?? [];

            setSearchFieldOptions(searchFields);
            setTableSearchFields(cacheKey)(searchFields);
          }

          return null;
        });
    }
  });

  // Rebuild set of translated column names
  useEffect(() => {
    if (props.enableColumnCaching == false) {
      return;
    }

    // First check the local cache
    const cachedNames = getTableColumnNames(cacheKey);

    const cachedSearchFields = getTableSearchFields(cacheKey);

    if (cachedSearchFields != null) {
      setSearchFieldOptions(cachedSearchFields);
    }

    if (cachedNames != null) {
      // Cached names are available - use them!
      setFieldNames(cachedNames);
      return;
    }
  }, []);

  const enableSelection: boolean = useMemo(() => {
    return tableProps.enableSelection || tableProps.enableBulkDelete || false;
  }, [tableProps]);

  // Check if any columns are switchable (can be hidden)
  const hasSwitchableColumns: boolean = useMemo(() => {
    if (props.enableColumnSwitching == false) {
      return false;
    } else {
      return columns.some((col: TableColumn) => {
        if (col.hidden == true) {
          // Not a switchable column - is hidden
          return false;
        } else if (col.switchable == false) {
          return false;
        } else {
          return true;
        }
      });
    }
  }, [columns, props.enableColumnSwitching]);

  const onSelectedRecordsChange = useCallback(
    (records: any[]) => {
      tableState.setSelectedRecords(records);
    },
    [tableState.setSelectedRecords]
  );

  // Nested (child) row state, keyed by the unique row key of the parent row
  const [nestedState, setNestedState] = useState<
    Record<string, NestedRowState<T>>
  >({});

  // Incremented whenever nested data is discarded, to ignore stale responses
  const nestedGeneration = useRef<number>(0);

  // Callback to toggle a nested row (defined below, once sorting is available)
  const toggleNestedRow = useRef<(record: T) => void>(() => {});

  // Return the unique key for a row (accounting for nesting)
  const getRowKey = useCallback(
    (record: any): string => {
      const info: NestedRowInfo | undefined = record?.[NESTED_ROW_INFO];

      return (
        info?.key ?? String(resolveItem(record, tableState.idAccessor ?? 'pk'))
      );
    },
    [tableState.idAccessor]
  );

  // Column which displays the nesting indicators
  const nestedAccessor: string | undefined = useMemo(() => {
    if (!props.nestedRows) {
      return undefined;
    }

    return props.nestedRows.accessor ?? columns[0]?.accessor;
  }, [props.nestedRows, columns]);

  // Update column visibility when hiddenColumns change
  const dataColumns: any = useMemo(() => {
    // Include all columns (even prop-hidden ones) so useDataTableColumns always
    // has the full ordered list. This prevents dynamic columns (e.g. ones whose
    // hidden flag depends on async data) from being treated as brand-new columns
    // after load, which would place them after the ACTIONS column.
    let cols: TableColumn[] = [...columns];

    cols = cols.map((col) => {
      // Prop-level hidden takes priority (e.g. hidden: !hasTrackedItems).
      // For switchable columns, visibility is driven by tableState.hiddenColumns.
      // Non-switchable columns are always visible (unless hidden by props).
      const propHidden: boolean = col.hidden === true;
      const hidden: boolean = propHidden
        ? true
        : col.switchable == false
          ? false
          : (tableState.hiddenColumns?.includes(col.accessor) ?? false);

      // Wrap the render function with CopyableCell if copyable is enabled
      const originalRender = col.render;
      let wrappedRender = originalRender;

      if (col.copyable) {
        wrappedRender = (record: any, index?: number) => {
          const content =
            originalRender?.(record, index) ??
            resolveItem(record, col.accessor);

          // Determine the value to copy, ensuring it is always a string
          let rawCopyValue: unknown;
          if (typeof col.copyable === 'function') {
            rawCopyValue = col.copyable(record);
          } else {
            const accessor = col.copyAccessor ?? col.accessor;
            rawCopyValue = resolveItem(record, accessor);
          }
          const copyValue = rawCopyValue == null ? '' : String(rawCopyValue);

          if (window.isSecureContext && !!copyValue) {
            return <CopyableCell value={copyValue}>{content}</CopyableCell>;
          } else {
            return content;
          }
        };
      }

      // Wrap the render function to display nesting indicators
      if (props.nestedRows && col.accessor == nestedAccessor) {
        const innerRender = wrappedRender;
        const nestedRows = props.nestedRows;

        wrappedRender = (record: any, index?: number) => {
          const content =
            innerRender?.(record, index) ?? resolveItem(record, col.accessor);

          const info: NestedRowInfo | undefined = record?.[NESTED_ROW_INFO];
          const state = nestedState[getRowKey(record)];

          return (
            <NestedRowCell
              depth={info?.depth ?? 0}
              expandable={nestedRows.expandable(record)}
              expanded={state?.expanded ?? false}
              loading={state?.loading ?? false}
              onToggle={() => toggleNestedRow.current(record)}
            >
              {content}
            </NestedRowCell>
          );
        };
      }

      // col.filter can be:
      //   string   → single filter name to look up in tableFilters
      //   string[] → multiple filter names; all matches shown in one popover
      //   function → direct mantine-datatable render function (e.g. parametric columns)
      //   undefined → no column filter
      const filterNames: string[] =
        typeof col.filter === 'string'
          ? [col.filter]
          : Array.isArray(col.filter)
            ? col.filter
            : [];

      const namedFilters: TableFilter[] =
        filterNames.length > 0
          ? filters.filter((f) => filterNames.includes(f.name))
          : [];

      const namedFiltersActive =
        namedFilters.length > 0 &&
        namedFilters.some((nf) =>
          tableState.filterSet.activeFilters.some((af) => af.name === nf.name)
        );

      // Resolve the final filter prop:
      //   named string(s) with matches → build popover render function
      //   named string(s) with no match → undefined (suppress icon)
      //   function → pass through unchanged (e.g. parametric columns)
      const resolvedFilter =
        namedFilters.length > 0
          ? ({ close }: { close: () => void }) => (
              <ColumnFilterPopover
                filters={namedFilters}
                filterSet={tableState.filterSet}
                close={close}
              />
            )
          : filterNames.length > 0
            ? undefined
            : col.filter;

      return {
        ...col,
        hidden: hidden,
        resizable: col.resizable ?? true,
        title: col.title ?? fieldNames[col.accessor] ?? `${col.accessor}`,
        render: wrappedRender
          ? (record: any, index?: number) => (
              <TableCell record={record} index={index} render={wrappedRender} />
            )
          : undefined,
        filter: resolvedFilter,
        filtering: namedFilters.length > 0 ? namedFiltersActive : col.filtering,
        propHidden: propHidden,
        cellsStyle: (record: any, index: number) => {
          const width = (col as any).minWidth ?? 100;
          return {
            minWidth: width
          };
        },
        titleStyle: (record: any, index: number) => {
          const width = (col as any).minWidth ?? 100;
          return {
            minWidth: width
          };
        }
      };
    });

    // If row actions are available, add a column for them
    if (tableProps.rowActions) {
      cols.push({
        accessor: ACTIONS_COLUMN_ACCESSOR,
        title: (
          <ActionIcon variant='transparent' size='sm'>
            <IconClick />
          </ActionIcon>
        ),
        hidden: false,
        resizable: false,
        switchable: false,
        width: 50,
        render: (record: any, index?: number | undefined) =>
          tableProps.rowActions && (
            <RowActionsCell
              record={record}
              index={index}
              rowActions={tableProps.rowActions}
            />
          )
      });
    }

    return cols;
  }, [
    columns,
    filters,
    fieldNames,
    props.nestedRows,
    nestedAccessor,
    nestedState,
    getRowKey,
    tableProps.rowActions,
    tableState.hiddenColumns,
    tableState.filterSet.activeFilters
  ]);

  // Whether any rows are currently selected (provided to the row actions via context)
  const hasSelection: boolean = tableState.selectedRecords.length > 0;

  // Callback when column visibility is toggled
  const toggleColumn = useCallback(
    (columnName: string) => {
      const newColumns = [...dataColumns];

      const colIdx = newColumns.findIndex((col) => col.accessor == columnName);

      if (colIdx >= 0 && colIdx < newColumns.length) {
        newColumns[colIdx].hidden = !newColumns[colIdx].hidden;
      }

      const hiddenColumns = newColumns
        .filter((col) => col.hidden)
        .map((col) => col.accessor);

      tableState.setHiddenColumns(hiddenColumns);
      setHiddenColumns(cacheKey)(hiddenColumns);
    },
    [cacheKey, dataColumns]
  );

  // Generate an ordered list of column names,
  // which we use to ensure the table is reloaded correctly when columns are added/removed/renamed
  const tableColumnNames = useMemo(
    () => dataColumns.map((col: any) => col.accessor).join(','),
    [dataColumns]
  );

  // Final state of the table columns
  const tableColumns = useDataTableColumns({
    key: cacheKey,
    columns: dataColumns,
    getInitialValueInEffect: false
  });

  // Reset column ordering when the column set changes (columns added/removed).
  // Ref: https://github.com/icflorescu/mantine-datatable/issues/759
  useEffect(() => {
    const savedOrder = tableColumns.columnsOrder.join(',');

    if (savedOrder != tableColumnNames) {
      // This is covering the edge case where the column order is not updated automatically
      tableColumns.resetColumnsOrder();
      tableColumns.setColumnsOrder(tableColumnNames.split(','));
    }
  }, [tableColumnNames, tableColumns.columnsOrder]);

  // Reset the pagination state when the search term changes
  useEffect(() => {
    tableState.setPage(1);
    tableState.clearSelectedRecords();
  }, [
    tableState.searchTerm,
    activeSearchFields,
    tableState.filterSet.activeFilters,
    tableSearchParams
  ]);

  // Account for invalid page offsets
  useEffect(() => {
    if (
      tableState.page > 1 &&
      pageSize * (tableState.page - 1) > tableState.recordCount
    ) {
      tableState.setPage(1);
    } else if (tableState.page < 1) {
      tableState.setPage(1);
    }

    if (pageSize < 10) {
      // Default page size
      setPageSize(25);
    }
  }, [tableState.records, tableState.page, pageSize]);

  // Data Sorting
  const [sortStatus, setSortStatus] = useState<DataTableSortStatus<T>>({
    columnAccessor: tableProps.defaultSortColumn ?? '',
    direction: 'asc'
  });

  /*
   * Construct query filters for the current table
   */
  const getTableFilters = useCallback(
    (paginate = false) => {
      const queryParams = {
        ...tableProps.params
      };

      if (tableSearchParams && tableSearchParams.size > 0) {
        // Allow override of filters based on URL query parameters
        for (const [key, value] of tableSearchParams) {
          queryParams[key] = value;
        }
      } else if (tableState.filterSet.activeFilters) {
        // Use custom table filters only if not overridden by query parameters
        tableState.filterSet.activeFilters.forEach((flt) => {
          queryParams[flt.name] = flt.value;
        });
      }

      // Add custom search term
      if (tableState.searchTerm) {
        queryParams.search = tableState.searchTerm;

        // Limit the search to the selected fields (if any)
        if (activeSearchFields) {
          queryParams.search_fields = activeSearchFields;
        }
      }

      // Pagination
      if (tableProps.enablePagination && paginate) {
        queryParams.limit = pageSize;
        queryParams.offset = (tableState.page - 1) * pageSize;
      }

      // Ordering
      const ordering = getOrderingTerm();

      if (ordering) {
        if (sortStatus.direction == 'asc') {
          queryParams.ordering = ordering;
        } else {
          queryParams.ordering = `-${ordering}`;
        }
      }

      return queryParams;
    },
    [
      sortStatus,
      tableProps.params,
      tableProps.enablePagination,
      tableState.filterSet.activeFilters,
      tableSearchParams,
      tableState.searchTerm,
      activeSearchFields,
      getOrderingTerm
    ]
  );

  const getDetailNavigationUrl = useCallback(
    (record: any, index: number): string | undefined => {
      if (
        !tableProps.modelType ||
        !url ||
        !isSafeApiListUrl(url) ||
        index < 0
      ) {
        return undefined;
      }

      const accessor = tableProps.modelField ?? 'pk';
      const pk = resolveItem(record, accessor);

      if (pk === null || pk === undefined || pk === '') {
        return undefined;
      }

      const absoluteIndex =
        tableProps.enablePagination === false
          ? index
          : (tableState.page - 1) * pageSize + index;

      return buildDetailNavigationUrl({
        detailUrl: getDetailUrl(tableProps.modelType, pk),
        apiUrl: url,
        queryParams: getTableFilters(false),
        index: absoluteIndex,
        pk,
        field: accessor
      });
    },
    [
      getTableFilters,
      pageSize,
      tableProps.enablePagination,
      tableProps.modelField,
      tableProps.modelType,
      tableState.page,
      url
    ]
  );

  const [cacheLoaded, setCacheLoaded] = useState<boolean>(false);

  useEffect(() => {
    const sorting: DataTableSortStatus = getTableSorting(cacheKey);

    if (sorting && !!sorting.columnAccessor && !!sorting.direction) {
      setSortStatus(sorting);
    }

    const hiddenColumns = getHiddenColumns(cacheKey);

    if (hiddenColumns == null) {
      // A "null" value indicates that the initial "hidden" columns have not been set
      const columnNames: string[] = columns
        .filter((col) => {
          // Find any switchable columns which are hidden by default
          return col.switchable != false && col.defaultVisible == false;
        })
        .map((col) => col.accessor);

      setHiddenColumns(cacheKey)(columnNames);
      tableState.setHiddenColumns(columnNames);
    } else {
      tableState.setHiddenColumns(hiddenColumns);
    }

    setCacheLoaded(true);
  }, [cacheKey]);

  // Return the ordering parameter
  function getOrderingTerm() {
    const key = sortStatus.columnAccessor;

    // Sorting column not specified
    if (key == '') {
      return '';
    }

    // Find matching column:
    // If column provides custom ordering term, use that
    const column = dataColumns.find((col: any) => col.accessor == key);
    return column?.ordering || key;
  }

  // Missing records text (based on server response)
  const [missingRecordsText, setMissingRecordsText] = useState<string>(
    tableProps.noRecordsText ?? t`No records found`
  );

  const handleSortStatusChange = useCallback(
    (status: DataTableSortStatus<T>) => {
      tableState.setPage(1);
      setSortStatus(status);

      if (!status.columnAccessor) {
        console.error(`Invalid column accessor provided for table ${cacheKey}`);
      }

      setTableSorting(cacheKey)(status);
    },
    [cacheKey]
  );

  // Function to perform API query to fetch required data
  const fetchTableData = async () => {
    const queryParams = getTableFilters(true);

    if (!url) {
      // No URL supplied - do not load!
      return [];
    }

    if (!cacheLoaded) {
      // Sorting not yet loaded - do not load!
      return [];
    }

    return api
      .get(url, {
        params: queryParams,
        timeout: 10 * 1000
      })
      .then((response) => {
        let results = response.data?.results ?? response.data ?? [];

        if (props.dataFormatter) {
          // Custom data formatter provided
          results = props.dataFormatter(results);
        }

        if (!Array.isArray(results)) {
          setMissingRecordsText(t`Server returned incorrect data type`);
          results = [];
        }

        tableState.setRecordCount(response.data?.count ?? results.length);

        return results;
      });
  };

  const {
    data: apiData,
    isFetching,
    isLoading,
    refetch
  } = useQuery({
    queryKey: [
      'tabledata',
      url,
      tableState.page,
      props.params,
      cacheLoaded,
      sortStatus.columnAccessor,
      sortStatus.direction,
      tableState.tableKey,
      tableState.filterSet.activeFilters,
      tableState.searchTerm,
      activeSearchFields
    ],
    retry: 5,
    retryDelay: (attempt: number) => (1 + attempt) * 250,
    throwOnError: (error: any) => {
      showApiErrorMessage({
        error: error,
        title: t`Error loading table data`
      });

      return true;
    },
    enabled: !!url && !tableData,
    queryFn: fetchTableData
  });

  // Refetch data when the query parameters change
  useEffect(() => {
    refetch();
  }, [tableSearchParams]);

  useEffect(() => {
    const loading: boolean =
      isFetching ||
      isLoading ||
      tableOptionQuery.isFetching ||
      tableOptionQuery.isLoading;

    if (loading != tableState.isLoading) {
      tableState.setIsLoading(loading);
    }
  }, [
    isFetching,
    isLoading,
    tableOptionQuery.isFetching,
    tableOptionQuery.isLoading,
    tableState.isLoading
  ]);

  const tablePageSize = useMemo(() => {
    if (tableProps.enablePagination != false) {
      return pageSize;
    } else {
      return tableState.recordCount;
    }
  }, [tableProps.enablePagination, pageSize, tableState.recordCount]);

  // Update tableState.records when new data received
  useEffect(() => {
    tableState.setRecords(tableData ?? apiData ?? []);
  }, [tableData, apiData]);

  // Serialized params, so that nested data is not discarded on every render
  const paramsKey: string = useMemo(
    () => JSON.stringify(tableProps.params ?? {}),
    [tableProps.params]
  );

  // Discard nested data whenever the top-level table data is reloaded,
  // or the nesting configuration changes (as child rows depend on it)
  useEffect(() => {
    nestedGeneration.current += 1;
    // Keep the existing (empty) state object to avoid a needless re-render
    setNestedState((state) => (Object.keys(state).length > 0 ? {} : state));
  }, [
    props.nestedRows,
    url,
    tableData,
    apiData,
    paramsKey,
    pageSize,
    sortStatus,
    tableState.page,
    tableState.searchTerm,
    activeSearchFields,
    tableState.tableKey,
    tableState.filterSet.activeFilters,
    tableSearchParams
  ]);

  // Expand or collapse a nested row, fetching child rows if required
  toggleNestedRow.current = (record: T) => {
    const nestedRows = props.nestedRows;

    if (!nestedRows || !url) {
      return;
    }

    const key = getRowKey(record);
    const current = nestedState[key];

    if (current) {
      // Ignore toggle requests while data is loading
      if (!current.loading) {
        setNestedState((state) => ({
          ...state,
          [key]: { ...state[key], expanded: !state[key]?.expanded }
        }));
      }
      return;
    }

    const generation = nestedGeneration.current;
    const depth = ((record as any)?.[NESTED_ROW_INFO]?.depth ?? 0) + 1;

    // Child rows use the same ordering as the top-level table
    const queryParams: Record<string, any> = {
      ...tableProps.params,
      ...nestedRows.childParams(record)
    };

    const ordering = getTableFilters(false).ordering;

    if (ordering) {
      queryParams.ordering = ordering;
    }

    setNestedState((state) => ({
      ...state,
      [key]: { expanded: true, loading: true }
    }));

    api
      .get(url, {
        params: queryParams,
        timeout: 10 * 1000
      })
      .then((response) => {
        if (generation != nestedGeneration.current) {
          return;
        }

        let results = response.data?.results ?? response.data ?? [];

        if (props.dataFormatter) {
          results = props.dataFormatter(results);
        }

        if (!Array.isArray(results)) {
          results = [];
        }

        const children: T[] = results.map((child: any) => ({
          ...(nestedRows.transformChild?.(child, record) ?? child),
          [NESTED_ROW_INFO]: {
            key: `${key}/${resolveItem(child, tableState.idAccessor ?? 'pk')}`,
            depth: depth
          } as NestedRowInfo
        }));

        setNestedState((state) => ({
          ...state,
          [key]: { expanded: true, loading: false, children: children }
        }));
      })
      .catch((error) => {
        if (generation != nestedGeneration.current) {
          return;
        }

        setNestedState((state) => {
          const { [key]: _, ...rest } = state;
          return rest;
        });

        showApiErrorMessage({
          error: error,
          title: t`Error loading table data`
        });
      });
  };

  // Records to display - with any expanded child rows inserted below their parent
  const displayRecords: T[] = useMemo(() => {
    if (!props.nestedRows || Object.keys(nestedState).length == 0) {
      return tableState.records;
    }

    const result: T[] = [];

    const insertRecords = (records: T[]) => {
      for (const record of records) {
        result.push(record);

        const state = nestedState[getRowKey(record)];

        if (state?.expanded && state.children) {
          insertRecords(state.children);
        }
      }
    };

    insertRecords(tableState.records);

    return result;
  }, [props.nestedRows, nestedState, tableState.records, getRowKey]);

  // Unique row identifier (child rows may duplicate the primary key of other rows)
  const rowIdAccessor = useMemo(() => {
    if (!props.nestedRows) {
      return tableState.idAccessor ?? 'pk';
    }

    return (record: T) => getRowKey(record);
  }, [props.nestedRows, tableState.idAccessor, getRowKey]);

  // Child rows cannot be selected
  const isRecordSelectable = useMemo(() => {
    if (!props.nestedRows) {
      return tableProps.isRecordSelectable;
    }

    return (record: T, index: number) =>
      !(record as any)?.[NESTED_ROW_INFO] &&
      (tableProps.isRecordSelectable?.(record, index) ?? true);
  }, [props.nestedRows, tableProps.isRecordSelectable]);

  const previewDrawer = usePreviewDrawerState();

  // Callback to display "preview" view for a row (if available)
  const showRowPreview = useCallback(
    (pk: string | number, targetUrl?: string) => {
      if (tableProps.modelType && pk) {
        previewDrawer.openPreview(
          tableProps.modelType,
          Number(pk),
          undefined,
          undefined,
          undefined,
          targetUrl
        );
      }
    },
    [tableProps.modelType]
  );

  // Callback when a cell is clicked
  const handleCellClick = useCallback(
    ({
      event,
      record,
      index,
      column,
      columnIndex
    }: {
      event: React.MouseEvent;
      record: any;
      index: number;
      column: any;
      columnIndex: number;
    }) => {
      // Ignore any click on the 'actions' column
      if (column.accessor == ACTIONS_COLUMN_ACCESSOR) {
        return;
      }

      if (props.onCellClick) {
        props.onCellClick({ event, record, index, column, columnIndex });
      } else if (props.onRowClick) {
        props.onRowClick(record, index, event);
      } else if (tableProps.modelType) {
        const accessor = tableProps.modelField ?? 'pk';
        const pk = resolveItem(record, accessor);

        if (pk) {
          cancelEvent(event);
          // If a model type is provided and USE_TABLE_NAVIGATION is enabled, navigate to the detail view for that model
          // Child rows are not part of the top-level query
          const recordIndex = props.nestedRows
            ? tableState.records.indexOf(record)
            : index;

          const detailUrl = userSettings.isSet('USE_TABLE_NAVIGATION')
            ? (getDetailNavigationUrl(record, recordIndex) ??
              getDetailUrl(tableProps.modelType, pk))
            : getDetailUrl(tableProps.modelType, pk);

          if (!showPreviewPanel || eventModified(event as any)) {
            navigateToLink(detailUrl, navigate, event);
          } else {
            showRowPreview(pk, detailUrl);
          }
        }
      }
    },
    [
      getDetailNavigationUrl,
      props.onCellClick,
      props.onRowClick,
      props.nestedRows,
      tableState.records,
      showPreviewPanel,
      showRowPreview,
      tableProps.modelType
    ]
  );

  const supportsContextMenu = useMemo(() => {
    return !!props.onCellContextMenu || !!props.rowActions || !!props.modelType;
  }, [props.onCellContextMenu, props.rowActions, props.modelType]);

  // Callback when a cell is right-clicked
  const handleCellContextMenu = useCallback(
    ({
      record,
      column,
      event
    }: {
      record: any;
      column: any;
      event: any;
    }) => {
      if (column?.noContext === true) {
        return;
      }
      if (props.onCellContextMenu) {
        return props.onCellContextMenu(record, event);
      }

      const empty = () => {};
      let items: ContextMenuItemOptions[] = [];

      if (!!props.rowActions) {
        items = props.rowActions(record).map((action) => ({
          key: action.title ?? '',
          title: action.title ?? '',
          color: action.color,
          icon: action.icon,
          onClick: action.onClick ?? empty,
          hidden: action.hidden,
          disabled: action.disabled
        }));
      }

      if (props.modelType && props.detailAction !== false) {
        // Add action to navigate to the detail view
        const accessor = props.modelField ?? 'pk';
        const pk = resolveItem(record, accessor);
        const recordIndex = tableState.records.findIndex(
          (item) => String(resolveItem(item, accessor)) === String(pk)
        );
        const detailUrl = userSettings.isSet('USE_TABLE_NAVIGATION')
          ? (getDetailNavigationUrl(record, recordIndex) ??
            getDetailUrl(props.modelType, pk))
          : getDetailUrl(props.modelType, pk);

        const model: string | undefined =
          ModelInformationDict[props.modelType]?.label?.();

        let detailsText: string = t`View details`;

        if (!!model) {
          detailsText = t`View ${model}`;
        }

        items.push({
          key: 'detail',
          title: detailsText,
          icon: <IconArrowRight />,
          onClick: (event: any) => {
            cancelEvent(event);
            if (!showPreviewPanel || eventModified(event as any)) {
              navigateToLink(detailUrl, navigate, event);
            } else {
              showRowPreview(pk, detailUrl);
            }
          }
        });
      }

      return showContextMenu?.(items)(event);
    },
    [
      props.onCellContextMenu,
      props.rowActions,
      props.modelType,
      props.detailAction,
      props.modelField,
      getDetailNavigationUrl,
      showPreviewPanel,
      showRowPreview,
      showContextMenu,
      navigate,
      tableState.records
    ]
  );

  // Pagination refresh table if pageSize changes
  const updatePageSize = useCallback((size: number) => {
    setPageSize(size);
    tableState.setPage(1);
    tableState.refreshTable();
  }, []);

  /**
   * Memoize row expansion options:
   * - If rowExpansion is not provided, return undefined
   * - Otherwise, return the rowExpansion object
   * - Utilize the useTable hook to track expanded rows
   */
  const rowExpansion: DataTableRowExpansionProps<T> | undefined =
    useMemo(() => {
      if (!props.rowExpansion) {
        return undefined;
      }

      return {
        ...props.rowExpansion,
        expanded: {
          recordIds: tableState.expandedRecords,
          onRecordIdsChange: (ids: any[]) => {
            tableState.setExpandedRecords(ids);
          }
        }
      };
    }, [
      tableState.expandedRecords,
      tableState.setExpandedRecords,
      props.rowExpansion
    ]);

  const optionalParams = useMemo(() => {
    let _params: Record<string, any> = {};

    if (tableProps.enablePagination) {
      _params = {
        ..._params,
        totalRecords: tableState.recordCount,
        recordsPerPage: tablePageSize,
        page: Math.max(1, tableState.page),
        onPageChange: tableState.setPage,
        recordsPerPageOptions: PAGE_SIZES,
        onRecordsPerPageChange: updatePageSize
      };

      // Pagination text must exclude any nested (child) rows
      if (props.nestedRows) {
        _params.paginationText = ({
          totalRecords
        }: {
          totalRecords: number;
        }) => {
          const from = (Math.max(1, tableState.page) - 1) * tablePageSize + 1;
          const to = from + tableState.records.length - 1;

          return `${from} - ${to} / ${totalRecords}`;
        };
      }
    }

    return _params;
  }, [
    tablePageSize,
    tableProps.enablePagination,
    props.nestedRows,
    tableState.records,
    tableState.recordCount,
    tableState.page,
    tableState.setPage,
    updatePageSize
  ]);

  const supportsCellClick = useMemo(() => {
    return !!(
      tableProps.onCellClick ||
      tableProps.onRowClick ||
      tableProps.modelType
    );
  }, [tableProps.onCellClick, tableProps.onRowClick, tableProps.modelType]);

  // When sticky headers are enabled, we adjust the maximum viewport height,
  // based on the number of records being displayed (up to a maximum of 80vh)
  const autoHeight = useMemo(() => {
    const rows = Math.min(80, 6 * Math.max(displayRecords.length, 3));

    return `${rows}vh`;
  }, [displayRecords]);

  return (
    <Stack gap='xs'>
      {!tableProps.noHeader && (
        <Boundary label={`InvenTreeTableHeader-${cacheKey}`}>
          <InvenTreeTableHeader
            tableUrl={url}
            searchFieldOptions={searchFieldOptions}
            searchFields={searchFields}
            setSearchFields={setSearchFields}
            tableState={tableState}
            tableProps={tableProps}
            hasSwitchableColumns={hasSwitchableColumns}
            columns={dataColumns}
            filters={filters}
            queryFilters={tableSearchParams}
            clearQueryFilters={clearTableSearchParams}
            toggleColumn={toggleColumn}
          />
        </Boundary>
      )}
      <Boundary label={`InvenTreeTable-${cacheKey}`}>
        <Box pos='relative'>
          <TableSelectionContext.Provider value={hasSelection}>
            <DataTable
              className={
                rotateTableHeaders ? 'rotate-table-headers' : undefined
              }
              style={{
                stickyHeader: stickyTableHeader ? 'top' : undefined
              }}
              height={
                tableProps.height ??
                (stickyTableHeader ? autoHeight : undefined)
              }
              withTableBorder={!tableProps.noHeader}
              withColumnBorders
              striped
              highlightOnHover
              loaderType={userTheme.loader}
              pinLastColumn={tableProps.rowActions != undefined}
              idAccessor={rowIdAccessor}
              minHeight={tableProps.minHeight ?? 300}
              sortStatus={sortStatus}
              onSortStatusChange={handleSortStatusChange}
              selectedRecords={
                enableSelection ? tableState.selectedRecords : undefined
              }
              onSelectedRecordsChange={
                enableSelection ? onSelectedRecordsChange : undefined
              }
              isRecordSelectable={isRecordSelectable}
              rowStyle={tableProps.rowStyle}
              rowExpansion={rowExpansion}
              fetching={isFetching}
              noRecordsText={missingRecordsText}
              records={displayRecords}
              storeColumnsKey={cacheKey}
              columns={tableColumns.effectiveColumns}
              onCellClick={supportsCellClick ? handleCellClick : undefined}
              noHeader={tableProps.noHeader ?? false}
              defaultColumnProps={{
                textAlign: 'left'
              }}
              onCellContextMenu={
                supportsContextMenu ? handleCellContextMenu : undefined
              }
              {...optionalParams}
            />
          </TableSelectionContext.Provider>
        </Box>
      </Boundary>
    </Stack>
  );
}

/**
 * This is an internal wrapper function for the InvenTreeTableInternal component,
 * which provides the necessary context management for the table to function correctly.
 *
 * In addition to the provided table props, this wrapper provides context for:
 *
 * - api: The API instance for making requests to the server
 * - navigate: The navigation function for navigating to different pages
 *
 */
export function InvenTreeTable<T extends Record<string, any>>({
  url,
  tableState,
  tableData,
  columns,
  props
}: Readonly<{
  url?: string;
  tableState: TableState;
  tableData?: T[];
  columns: TableColumn<T>[];
  props: InvenTreeTableProps<T>;
}>) {
  const api = useApi();
  const navigate = useNavigate();

  const { showContextMenu } = useContextMenu();

  // Extract URL query parameters (e.g. ?active=true&overdue=false)
  // Note: These can only be used internally (i.e *not in plugin context)
  const [searchParams, setSearchParams] = useSearchParams();

  return (
    <InvenTreeTableInternal
      url={url}
      tableState={tableState}
      tableData={tableData}
      columns={columns}
      props={props}
      api={api}
      navigate={navigate}
      searchParams={searchParams}
      setSearchParams={setSearchParams}
      showContextMenu={showContextMenu}
    />
  );
}
