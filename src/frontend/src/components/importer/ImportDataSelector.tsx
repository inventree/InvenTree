import { ProgressBar } from '@lib/components/ProgressBar';
import {
  type RowAction,
  RowDeleteAction,
  RowEditAction
} from '@lib/components/RowActions';
import { YesNoButton } from '@lib/components/YesNoButton';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { apiUrl } from '@lib/functions/Api';
import { cancelEvent } from '@lib/functions/Events';
import useTable from '@lib/hooks/UseTable';
import type { TableFilter } from '@lib/types/Filters';
import type { ApiFormFieldSet } from '@lib/types/Forms';
import type { TableColumn } from '@lib/types/Tables';
import { t } from '@lingui/core/macro';
import {
  Button,
  Group,
  HoverCard,
  Paper,
  Space,
  Stack,
  Text
} from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconArrowRight,
  IconCircleCheck,
  IconCircleDashedCheck,
  IconExclamationCircle
} from '@tabler/icons-react';
import {
  type ReactNode,
  memo,
  useCallback,
  useMemo,
  useRef,
  useState
} from 'react';
import { useApi } from '../../contexts/ApiContext';
import { extractErrorMessage } from '../../functions/api';
import useDataOutput from '../../hooks/UseDataOutput';
import {
  useDeleteApiFormModal,
  useEditApiFormModal
} from '../../hooks/UseForm';
import type { ImportSessionState } from '../../hooks/UseImportSession';
import { RenderRemoteInstance } from '../render/Instance';
import { InvenTreeTable } from '../tables/InvenTreeTable';

/**
 * Render a single cell of imported data.
 *
 * Memoized, as the table may contain a large number of cells,
 * which would otherwise all be re-rendered when the row selection changes.
 */
const ImporterDataCell = memo(function ImporterDataCell({
  column,
  fieldDef,
  row,
  onEdit
}: Readonly<{
  fieldDef: any;
  column: any;
  row: any;
  onEdit?: (row: any, column: any) => void;
}>) {
  const onRowEdit = useCallback(
    (event: any) => {
      cancelEvent(event);

      if (!row.complete) {
        onEdit?.(row, column);
      }
    },
    [onEdit, row, column]
  );

  const cellErrors: string[] = useMemo(() => {
    if (!row.errors) {
      return [];
    }
    return row?.errors[column.field] ?? [];
  }, [row.errors, column.field]);

  const cellValue: ReactNode = useMemo(() => {
    if (!row?.data) {
      return '-';
    }

    switch (fieldDef?.type) {
      case 'boolean':
        return (
          <YesNoButton value={row.data ? row.data[column.field] : false} />
        );
      case 'related field':
        if (fieldDef.model && row.data[column.field]) {
          return (
            <RenderRemoteInstance
              model={fieldDef.model}
              modelRenderer={fieldDef.modelRenderer}
              modelUrl={fieldDef.api_url}
              pk={row.data[column.field]}
            />
          );
        }
        break;
      case 'tags': {
        const tags = row.data[column.field];

        if (Array.isArray(tags)) {
          return tags.length > 0 ? tags.join(', ') : '-';
        }
        break;
      }
      default:
        break;
    }

    let value = row.data ? (row.data[column.field] ?? '') : '';

    if (!value) {
      value = '-';
    }

    return value;
  }, [fieldDef, row.data, column.field]);

  const cellValid: boolean = cellErrors.length == 0;

  const cellContent: ReactNode = (
    <Group grow justify='apart' onClick={onRowEdit}>
      <Group grow style={{ flex: 1 }}>
        <Text size='xs' c={cellValid ? undefined : 'red'}>
          {cellValue}
        </Text>
      </Group>
    </Group>
  );

  // Only construct a HoverCard (which is relatively expensive) if there are errors to display
  if (cellValid) {
    return cellContent;
  }

  return (
    <HoverCard openDelay={100} closeDelay={100}>
      <HoverCard.Target>{cellContent}</HoverCard.Target>
      <HoverCard.Dropdown>
        <Stack gap='xs'>
          {cellErrors.map((error: string) => (
            <Text size='xs' c='red' key={error}>
              {error}
            </Text>
          ))}
        </Stack>
      </HoverCard.Dropdown>
    </HoverCard>
  );
});

export default function ImporterDataSelector({
  session,
  customFields
}: Readonly<{
  session: ImportSessionState;
  customFields?: ApiFormFieldSet | null;
}>) {
  const api = useApi();
  const table = useTable('dataimporter');

  const [selectedFieldNames, setSelectedFieldNames] = useState<string[]>([]);

  const selectedFields: ApiFormFieldSet = useMemo(() => {
    const fields: ApiFormFieldSet = {};

    for (const field of selectedFieldNames) {
      // Find the field definition in session.availableFields
      const fieldDef = session.availableFields[field];
      const customField = customFields?.[field] ?? null;

      if (fieldDef || customField) {
        // Construct field filters based on session field filters
        let filters = fieldDef?.filters ?? {};

        if (session.fieldFilters[field]) {
          filters = {
            ...filters,
            ...session.fieldFilters[field]
          };
        }

        if (field == 'id') {
          continue; // Skip the ID field
        }

        fields[field] = {
          ...fieldDef,
          ...customField,
          field_type: fieldDef.type,
          description: fieldDef.help_text,
          filters: filters
        };
      }
    }

    return fields;
  }, [
    customFields,
    selectedFieldNames,
    session.availableFields,
    session.fieldFilters
  ]);

  // ID of the DataOutput object which tracks the progress of the import task
  const [importOutputId, setImportOutputId] = useState<number | undefined>(
    undefined
  );

  // Refresh the displayed data once the background import task has finished
  const onImportFinished = useCallback(() => {
    setImportOutputId(undefined);
    table.clearSelectedRecords();
    table.refreshTable();
    session.refreshSession();
  }, [table.clearSelectedRecords, table.refreshTable, session.refreshSession]);

  useDataOutput({
    title: t`Importing Rows`,
    id: importOutputId,
    onComplete: onImportFinished,
    onFailure: onImportFinished
  });

  const importData = useCallback(
    (rows: number[]) => {
      // The selected rows are imported by the background worker
      api
        .post(
          apiUrl(ApiEndpoints.import_session_accept_rows, session.sessionId),
          {
            rows: rows
          }
        )
        .then((response) => {
          setImportOutputId(response.data?.pk);
        })
        .catch((error) => {
          notifications.show({
            title: t`Error`,
            message: extractErrorMessage({
              error: error,
              field: 'rows',
              defaultMessage: t`An error occurred while importing data`
            }),
            color: 'red',
            autoClose: true
          });

          table.refreshTable();
          session.refreshSession();
        });
    },
    [session.sessionId, table.refreshTable, session.refreshSession]
  );

  const [selectedRow, setSelectedRow] = useState<any>({});

  const editRow = useEditApiFormModal({
    url: ApiEndpoints.import_session_row_list,
    pk: selectedRow.pk,
    title: t`Edit Data`,
    fields: selectedFields,
    initialData: selectedRow.data,
    fetchInitialData: false,
    processFormData: (data: any) => {
      // Construct fields back into a single object
      return {
        data: {
          ...selectedRow.data,
          ...data
        }
      };
    },
    onFormSuccess: (row: any) => table.updateRecord(row)
  });

  const editCell = useCallback(
    (row: any, col: any) => {
      if (col.field == 'id') {
        return; // Cannot edit the ID field
      }

      setSelectedRow(row);
      setSelectedFieldNames([col.field]);
      editRow.open();
    },
    [session, editRow]
  );

  // Stable callback for editing a cell, so that memoized cells are not re-rendered
  const editCellRef = useRef(editCell);
  editCellRef.current = editCell;

  const onEditCell = useCallback((row: any, column: any) => {
    editCellRef.current(row, column);
  }, []);

  const deleteRow = useDeleteApiFormModal({
    url: ApiEndpoints.import_session_row_list,
    pk: selectedRow.pk,
    title: t`Delete Row`,
    onFormSuccess: () => {
      table.clearSelectedRecords();
      table.refreshTable();
      session.refreshSession();
    }
  });

  const rowErrors = useCallback((row: any) => {
    if (!row.errors) {
      return [];
    }

    const errors: string[] = [];

    for (const k of Object.keys(row.errors)) {
      if (row.errors[k]) {
        if (Array.isArray(row.errors[k])) {
          row.errors[k].forEach((e: string) => {
            errors.push(`${k}: ${e}`);
          });
        } else {
          errors.push(row.errors[k].toString());
        }
      }
    }

    return errors;
  }, []);

  const columns: TableColumn[] = useMemo(() => {
    const columns: TableColumn[] = [
      {
        accessor: 'row_index',
        title: t`Row`,
        sortable: true,
        switchable: false,
        render: (row: any) => {
          return (
            <Group justify='left' gap='xs'>
              <Text size='sm'>{row.row_index}</Text>
              {row.complete && <IconCircleCheck color='green' size={16} />}
              {!row.complete && row.valid && (
                <IconCircleDashedCheck color='blue' size={16} />
              )}
              {!row.complete && !row.valid && (
                <HoverCard openDelay={50} closeDelay={100} position='top-start'>
                  <HoverCard.Target>
                    <IconExclamationCircle color='red' size={16} />
                  </HoverCard.Target>
                  <HoverCard.Dropdown>
                    <Stack gap='xs'>
                      <Text>{t`Row contains errors`}:</Text>
                      {rowErrors(row).map((error: string) => (
                        <Text size='sm' c='red' key={error}>
                          {error}
                        </Text>
                      ))}
                    </Stack>
                  </HoverCard.Dropdown>
                </HoverCard>
              )}
            </Group>
          );
        }
      },
      ...session.mappedFields.map((column: any) => {
        // Construct the field definition once per column (not once per cell)
        const fieldDef = {
          ...session.availableFields[column.field],
          ...customFields?.[column.field]
        };

        return {
          accessor: column.field,
          title: column.label ?? column.column,
          sortable: false,
          switchable: true,
          render: (row: any) => {
            return (
              <ImporterDataCell
                column={column}
                row={row}
                onEdit={onEditCell}
                fieldDef={fieldDef}
              />
            );
          }
        };
      })
    ];

    return columns;
  }, [session.mappedFields, session.availableFields, customFields, onEditCell]);

  const rowActions = useCallback(
    (record: any): RowAction[] => {
      return [
        {
          title: t`Accept`,
          icon: <IconArrowRight />,
          color: 'green',
          hidden: record.complete || !record.valid,
          onClick: () => {
            importData([record.pk]);
          }
        },
        RowEditAction({
          hidden: record.complete,
          onClick: () => {
            setSelectedRow(record);
            setSelectedFieldNames(
              session.mappedFields.map((f: any) => f.field)
            );
            editRow.open();
          }
        }),
        RowDeleteAction({
          onClick: () => {
            setSelectedRow(record);
            deleteRow.open();
          }
        })
      ];
    },
    [session, importData]
  );

  const filters: TableFilter[] = useMemo(() => {
    return [
      {
        name: 'valid',
        label: t`Valid`,
        description: t`Filter by row validation status`,
        type: 'boolean'
      },
      {
        name: 'complete',
        label: t`Complete`,
        description: t`Filter by row completion status`,
        type: 'boolean'
      }
    ];
  }, []);

  const tableActions = useMemo(() => {
    // Can only "import" valid (and incomplete) rows
    // Cannot start another import while an import task is running
    const canImport: boolean =
      !importOutputId &&
      table.hasSelectedRecords &&
      table.selectedRecords.every((row: any) => row.valid && !row.complete);

    return [
      <Button
        key='import-selected-rows'
        aria-label='action-button-import-selected-rows'
        disabled={!canImport}
        leftSection={<IconArrowRight />}
        color='green'
        onClick={() => {
          importData(table.selectedRecords.map((row: any) => row.pk));
        }}
      >
        {t`Import Selected Rows`}
      </Button>
    ];
  }, [importOutputId, table.hasSelectedRecords, table.selectedRecords]);

  return (
    <>
      {editRow.modal}
      {deleteRow.modal}
      <Stack gap='xs'>
        <Paper shadow='xs' p='xs'>
          <Group grow justify='apart'>
            <Text size='lg'>{t`Processing Data`}</Text>
            <Space />
            <ProgressBar
              maximum={session.rowCount}
              value={session.completedRowCount}
              progressLabel
            />
            <Space />
          </Group>
        </Paper>
        <InvenTreeTable
          tableState={table}
          columns={columns}
          url={apiUrl(ApiEndpoints.import_session_row_list)}
          props={{
            params: {
              session: session.sessionId
            },
            rowActions: rowActions,
            tableActions: tableActions,
            tableFilters: filters,
            enableColumnSwitching: true,
            enableColumnCaching: false,
            enableSelection: true,
            enableBulkDelete: true,
            afterBulkDelete: () => {
              table.clearSelectedRecords();
              table.refreshTable();
              session.refreshSession();
            }
          }}
        />
      </Stack>
    </>
  );
}
