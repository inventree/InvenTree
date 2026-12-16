import { t } from '@lingui/core/macro';
import { Alert, Divider, Group, List, Stack, Table, Text } from '@mantine/core';
import {
  IconCalendar,
  IconCircleCheck,
  IconInfoCircle,
  IconLink,
  IconSitemap,
  IconTruckDelivery,
  IconUsersGroup
} from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelType } from '@lib/enums/ModelType';
import RemoveRowButton from '../components/buttons/RemoveRowButton';
import { StandaloneField } from '../components/forms/StandaloneField';

import { ProgressBar } from '@lib/components/ProgressBar';
import { apiUrl } from '@lib/functions/Api';
import type { ApiFormFieldSet, ApiFormFieldType } from '@lib/types/Forms';
import {
  TableFieldErrorWrapper,
  TableFieldQuantityInput,
  type TableFieldRowProps
} from '../components/forms/fields/TableField';
import { StatusRenderer } from '../components/render/StatusRenderer';
import {
  RenderStockItem,
  RenderStockLocation
} from '../components/render/Stock';
import { RenderPartColumn } from '../components/tables/ColumnRenderers';
import { useCreateApiFormModal } from '../hooks/UseForm';
import {
  useBatchCodeGenerator,
  useSerialNumberGenerator
} from '../hooks/UseGenerator';
import { useGlobalSettingsState } from '../states/SettingsStates';
import { DuplicateField, ProjectCodeField, TagsField } from './CommonFields';

/**
 * Field set for BuildOrder forms
 */
export function useBuildOrderFields({
  create,
  duplicateBuildId,
  modalId
}: {
  create: boolean;
  duplicateBuildId?: number | null;
  modalId: string;
}): ApiFormFieldSet {
  const [destination, setDestination] = useState<number | null | undefined>(
    null
  );

  const [batchCode, setBatchCode] = useState<string>('');

  const batchGenerator = useBatchCodeGenerator({
    modalId: modalId,
    onGenerate: (value: any) => {
      setBatchCode((batch: any) => batch || value);
    }
  });

  const globalSettings = useGlobalSettingsState();

  return useMemo(() => {
    const fields: ApiFormFieldSet = {
      reference: {},
      part: {
        disabled: !create,
        filters: {
          assembly: true,
          virtual: false,
          active: globalSettings.isSet('BUILDORDER_REQUIRE_ACTIVE_PART')
            ? true
            : undefined,
          locked: globalSettings.isSet('BUILDORDER_REQUIRE_LOCKED_PART')
            ? true
            : undefined
        },
        onValueChange(value: any, record?: any) {
          // Adjust the destination location for the build order
          if (record) {
            setDestination(
              record.default_location || record.category_default_location
            );
          }

          batchGenerator.update({
            part: value
          });
        }
      },
      title: {},
      quantity: {},
      project_code: ProjectCodeField(),
      priority: {},
      parent: {
        icon: <IconSitemap />,
        filters: {
          part_detail: true
        }
      },
      sales_order: {
        icon: <IconTruckDelivery />
      },
      batch: {
        placeholder: batchGenerator.result,
        placeholderAutofill: true,
        value: batchCode,
        onValueChange: (value: any) => setBatchCode(value)
      },
      start_date: {
        icon: <IconCalendar />
      },
      target_date: {
        icon: <IconCalendar />
      },
      take_from: {},
      destination: {
        filters: {
          structural: false
        },
        value: destination
      },
      tags: TagsField({}),
      link: {
        icon: <IconLink />
      },
      responsible: {
        icon: <IconUsersGroup />,
        filters: {
          is_active: true
        }
      },
      external: {},
      duplicate: DuplicateField({
        originalId: duplicateBuildId,
        extraFields: {
          copy_parameters: {},
          copy_notes: {}
        }
      })
    };

    if (!globalSettings.isSet('PROJECT_CODES_ENABLED', true)) {
      delete fields.project_code;
    }

    if (!globalSettings.isSet('BUILDORDER_EXTERNAL_BUILDS', true)) {
      delete fields.external;
    }

    if (!duplicateBuildId) {
      delete fields.duplicate;
    }

    return fields;
  }, [
    create,
    destination,
    batchCode,
    batchGenerator.result,
    globalSettings,
    duplicateBuildId
  ]);
}

export function useBuildOrderOutputFields({
  build,
  modalId
}: {
  build: any;
  modalId: string;
}): ApiFormFieldSet {
  const trackable: boolean = useMemo(() => {
    return build.part_detail?.trackable ?? false;
  }, [build.part_detail]);

  const [location, setLocation] = useState<number | null>(null);

  useEffect(() => {
    setLocation(build.location || build.part_detail?.default_location || null);
  }, [build.location, build.part_detail]);

  const [quantity, setQuantity] = useState<number>(0);

  useEffect(() => {
    const build_quantity = build.quantity ?? 0;
    const build_complete = build.completed ?? 0;

    setQuantity(Math.max(0, build_quantity - build_complete));
  }, [build]);

  const serialGenerator = useSerialNumberGenerator({
    modalId: modalId,
    initialQuery: {
      part: build.part || build.part_detail?.pk
    }
  });

  const batchGenerator = useBatchCodeGenerator({
    modalId: modalId,
    initialQuery: {
      part: build.part || build.part_detail?.pk,
      quantity: build.quantity
    }
  });

  return useMemo(() => {
    return {
      quantity: {
        value: quantity,
        onValueChange: (value: any) => {
          setQuantity(value);
        }
      },
      serial_numbers: {
        hidden: !trackable,
        placeholder: serialGenerator.result && `${serialGenerator.result}+`,
        placeholderAutofill: true
      },
      batch_code: {
        placeholder: batchGenerator.result,
        placeholderAutofill: true
      },
      location: {
        value: location,
        onValueChange: (value: any) => {
          setLocation(value);
        }
      },
      auto_allocate: {
        hidden: !trackable
      }
    };
  }, [quantity, batchGenerator.result, serialGenerator.result, trackable]);
}

/*
 * Field definitions for the common stock auto-allocation options.
 * These match the BuildAllocationOptionsSerializer on the server.
 *
 * Shared between the "auto allocate" form and the "complete build outputs" form.
 */
function buildAllocationOptionsFields({
  tracked = false
}: {
  tracked?: boolean;
} = {}): ApiFormFieldSet {
  return {
    location: {},
    exclude_location: {},
    interchangeable: {
      hidden: tracked
    },
    substitutes: {},
    optional_items: {
      hidden: tracked,
      value: tracked ? false : undefined
    },
    stock_sort_by: {}
  };
}

export function useBuildAutoAllocateFields({
  item_type
}: {
  item_type: 'all' | 'tracked' | 'untracked';
}): ApiFormFieldSet {
  return useMemo(() => {
    return {
      ...buildAllocationOptionsFields({ tracked: item_type === 'tracked' }),
      item_type: {
        value: item_type,
        hidden: true
      },
      build_lines: {
        hidden: true
      },
      quantity: {
        hidden: item_type !== 'untracked'
      }
    };
  }, [item_type]);
}

function BuildOutputFormRow({
  props,
  record,
  withQuantityColumn = true
}: Readonly<{
  props: TableFieldRowProps;
  record: any;
  withQuantityColumn?: boolean;
}>) {
  const stockItemColumn = useMemo(() => {
    if (record.serial) {
      return `# ${record.serial}`;
    } else {
      return `${t`Quantity`}: ${record.quantity}`;
    }
  }, [record]);

  const quantityColumn = useMemo(() => {
    // Serialized output - quantity cannot be changed
    if (record.serial) {
      return '1';
    }

    // Non-serialized output - quantity can be changed
    return (
      <TableFieldQuantityInput
        value={props.item.quantity ?? ''}
        onChange={(value) => {
          props.changeFn(props.rowId, 'quantity', value);
        }}
        error={props.rowErrors?.quantity?.message}
      />
    );
  }, [props, record]);

  return (
    <Table.Tr>
      <Table.Td>
        <RenderPartColumn part={record.part_detail} />
      </Table.Td>
      <Table.Td>{stockItemColumn}</Table.Td>
      {withQuantityColumn && (
        <Table.Td>
          <TableFieldErrorWrapper props={props} errorKey='output'>
            {quantityColumn}
          </TableFieldErrorWrapper>
        </Table.Td>
      )}
      <Table.Td>{record.batch}</Table.Td>
      <Table.Td>
        <StatusRenderer
          status={record.custom_status_key || record.status}
          fallbackStatus={record.status}
          type={ModelType.stockitem}
        />{' '}
      </Table.Td>
      <Table.Td style={{ width: '1%', whiteSpace: 'nowrap' }}>
        <RemoveRowButton onClick={() => props.removeFn(props.rowId)} />
      </Table.Td>
    </Table.Tr>
  );
}

export function useCompleteBuildOutputsForm({
  build,
  outputs,
  hasTrackedItems,
  onFormSuccess
}: {
  build: any;
  outputs: any[];
  hasTrackedItems: boolean;
  onFormSuccess: (response: any) => void;
}) {
  const [location, setLocation] = useState<number | null>(null);

  // Optionally auto-allocate untracked stock when completing outputs
  const [autoAllocate, setAutoAllocate] = useState<boolean>(false);

  useEffect(() => {
    if (location) {
      return;
    }

    setLocation(
      build.destination || build.part_detail?.default_location || null
    );
  }, [location, build.destination, build.part_detail]);

  // Memoize the outputs once to avoid re-rendering issues
  const buildOutputs = useMemo(() => {
    return outputs.map((output: any) => {
      return {
        id: output.pk,
        output: output.pk,
        quantity: output.quantity
      };
    });
  }, [outputs]);

  const buildOutputCompleteFields: ApiFormFieldSet = useMemo(() => {
    return {
      outputs: {
        field_type: 'table',
        value: buildOutputs,
        modelRenderer: (row: TableFieldRowProps) => {
          const record = outputs.find((output) => output.pk == row.item.output);
          return (
            <BuildOutputFormRow props={row} record={record} key={row.rowId} />
          );
        },
        headers: [
          { title: t`Part` },
          { title: t`Build Output` },
          { title: t`Quantity to Complete`, style: { width: '200px' } },
          { title: t`Batch` },
          { title: t`Status` },
          { title: '', style: { width: '50px' } }
        ]
      },
      status_custom_key: {},
      location: {
        filters: {
          structural: false
        },
        value: location,
        onValueChange: (value: any) => {
          setLocation(value);
        }
      },
      notes: {},
      accept_incomplete_allocation: {
        hidden: !hasTrackedItems
      },
      auto_allocate_stock: {
        value: autoAllocate,
        onValueChange: (value: any) => {
          setAutoAllocate(!!value);
        }
      },
      // Auto-allocation options are only shown if auto-allocation is enabled
      allocation_options: {
        field_type: 'nested object',
        hidden: !autoAllocate,
        children: (() => {
          const options = buildAllocationOptionsFields();

          // Default values match the "auto allocate" form
          options.location.value = build.take_from;
          options.interchangeable.value = true;
          options.substitutes.value = true;
          options.optional_items.value = false;

          return {
            ...options,
            allow_over_allocation: {
              value: false
            }
          };
        })()
      }
    };
  }, [location, outputs, hasTrackedItems, autoAllocate, build.take_from]);

  const preFormContent = useMemo(() => {
    if (!autoAllocate) {
      return undefined;
    }

    return (
      <Alert color='orange' title={t`Auto Allocate Stock`}>
        <Text>{t`Untracked stock will be automatically allocated to this build order for the completed quantity.`}</Text>
        <Text>{t`If stock has already been allocated for these build outputs, this may result in over-allocation.`}</Text>
      </Alert>
    );
  }, [autoAllocate]);

  return useCreateApiFormModal({
    url: apiUrl(ApiEndpoints.build_output_complete, build.pk),
    method: 'POST',
    title: t`Complete Build Outputs`,
    fields: buildOutputCompleteFields,
    onOpen: () => {
      setAutoAllocate(false);
    },
    preFormContent: preFormContent,
    onFormSuccess: onFormSuccess,
    successMessage: null,
    size: '80%'
  });
}

/*
 * Dynamic form for scraping multiple build outputs
 */
export function useScrapBuildOutputsForm({
  build,
  outputs,
  onFormSuccess
}: {
  build: any;
  outputs: any[];
  onFormSuccess: (response: any) => void;
}) {
  const [location, setLocation] = useState<number | null>(null);

  useEffect(() => {
    if (location) {
      return;
    }

    setLocation(
      build.destination || build.part_detail?.default_location || null
    );
  }, [location, build.destination, build.part_detail]);

  // Memoize the outputs once to avoid re-rendering issues
  const buildOutputs = useMemo(() => {
    return outputs.map((output: any) => {
      return {
        id: output.pk,
        output: output.pk,
        quantity: output.quantity
      };
    });
  }, [outputs]);

  const buildOutputScrapFields: ApiFormFieldSet = useMemo(() => {
    return {
      outputs: {
        field_type: 'table',
        value: buildOutputs,
        modelRenderer: (row: TableFieldRowProps) => {
          const record = outputs.find((output) => output.pk == row.item.output);
          return (
            <BuildOutputFormRow props={row} record={record} key={row.rowId} />
          );
        },
        headers: [
          { title: t`Part` },
          { title: t`Build Output` },
          { title: t`Quantity to Scrap`, style: { width: '200px' } },
          { title: t`Batch` },
          { title: t`Status` },
          { title: '', style: { width: '50px' } }
        ]
      },
      location: {
        value: location,
        onValueChange: (value) => {
          setLocation(value);
        }
      },
      notes: {},
      discard_allocations: {}
    };
  }, [location, outputs]);

  return useCreateApiFormModal({
    url: apiUrl(ApiEndpoints.build_output_scrap, build.pk),
    method: 'POST',
    title: t`Scrap Build Outputs`,
    preFormContent: (
      <Alert title={t`Scrap Build Outputs`} color='yellow'>
        <List>
          <List.Item>
            {t`Selected build outputs will be completed, but marked as scrapped`}
          </List.Item>
          <List.Item>{t`Allocated stock items will be consumed`}</List.Item>
        </List>
      </Alert>
    ),
    fields: buildOutputScrapFields,
    onFormSuccess: onFormSuccess,
    successMessage: null,
    size: '80%'
  });
}

export function useCancelBuildOutputsForm({
  build,
  outputs,
  onFormSuccess
}: {
  build: any;
  outputs: any[];
  onFormSuccess: (response: any) => void;
}) {
  // Memoize the outputs once to avoid re-rendering issues
  const buildOutputs = useMemo(() => {
    return outputs.map((output: any) => {
      return {
        id: output.pk,
        output: output.pk
      };
    });
  }, [outputs]);

  const buildOutputCancelFields: ApiFormFieldSet = useMemo(() => {
    return {
      outputs: {
        field_type: 'table',
        value: buildOutputs,
        modelRenderer: (row: TableFieldRowProps) => {
          const record = outputs.find((output) => output.pk == row.item.output);
          return (
            <BuildOutputFormRow
              props={row}
              record={record}
              key={record.pk}
              withQuantityColumn={false}
            />
          );
        },
        headers: [
          { title: t`Part` },
          { title: t`Stock Item` },
          { title: t`Batch` },
          { title: t`Status` },
          { title: '', style: { width: '50px' } }
        ]
      }
    };
  }, [outputs]);

  return useCreateApiFormModal({
    url: apiUrl(ApiEndpoints.build_output_delete, build.pk),
    method: 'POST',
    title: t`Cancel Build Outputs`,
    preFormContent: (
      <Alert title={t`Cancel Build Outputs`} color='yellow'>
        <List>
          <List.Item>{t`Selected build outputs will be removed`}</List.Item>
          <List.Item>
            {t`Allocated stock items will be returned to stock`}
          </List.Item>
        </List>
      </Alert>
    ),
    fields: buildOutputCancelFields,
    onFormSuccess: onFormSuccess,
    successMessage: null,
    size: '80%'
  });
}

/**
 * Return the quantity still to be allocated against a build line.
 *
 * Note: The 'consumed' quantity applies to the build order as a whole,
 * so it is ignored when allocating against a particular build output.
 */
function remainingToAllocate(record: any, outputId?: number | null): number {
  const consumed = outputId ? 0 : (record.consumed ?? 0);
  const remaining =
    record.requiredQuantity - record.allocatedQuantity - consumed;

  // Round to the precision supported by the server, to discard floating point error
  return Math.max(0, Number(remaining.toFixed(5)));
}

// Construct a single row in the 'allocate stock to build' table
function BuildAllocateLineRow({
  props,
  output,
  record,
  sourceLocation
}: Readonly<{
  props: TableFieldRowProps;
  output: any;
  record: any;
  sourceLocation: number | undefined;
}>) {
  const stockField: ApiFormFieldType = useMemo(() => {
    return {
      field_type: 'related field',
      api_url: apiUrl(ApiEndpoints.stock_item_list),
      model: ModelType.stockitem,
      autoFill: !output || !!output?.serial,
      autoFillFilters: {
        serial: output?.serial
      },
      filters: {
        available: true,
        part_detail: true,
        location_detail: true,
        bom_item: record.bom_item,
        location: sourceLocation,
        cascade: sourceLocation ? true : undefined
      },
      value: props.item.stock_item,
      name: 'stock_item',
      onValueChange: (value: any, instance: any) => {
        props.changeFn(props.rowId, 'stock_item', value);

        // Update the allocated quantity based on the selected stock item
        if (instance) {
          const available = instance.quantity - instance.allocated;

          if (available < props.item.quantity) {
            props.changeFn(
              props.rowId,
              'quantity',
              Math.min(props.item.quantity, available)
            );
          }
        }
      }
    };
  }, [record, props]);

  // Total quantity which must be allocated (excluding any consumed stock)
  const required: number = Math.max(
    0,
    record.requiredQuantity - (output?.pk ? 0 : (record.consumed ?? 0))
  );

  const fullyAllocated: boolean = remainingToAllocate(record, output?.pk) <= 0;

  return (
    <Table.Tr key={`table-row-${record.pk}`}>
      <Table.Td>
        <RenderPartColumn part={record.part_detail} />
      </Table.Td>
      <Table.Td>
        <Text size='sm'>{record.part_detail?.IPN}</Text>
      </Table.Td>
      <Table.Td>
        <Stack gap={4}>
          {(required > 0 || record.allocatedQuantity > 0) && (
            <ProgressBar
              value={record.allocatedQuantity}
              maximum={required}
              progressLabel
              units={record.part_detail?.units}
            />
          )}
          {fullyAllocated && (
            <Group gap='xs' wrap='nowrap'>
              <IconCircleCheck size={16} color='green' />
              <Text size='sm' style={{ fontStyle: 'italic' }}>
                {required > 0 ? t`Fully allocated` : t`Fully consumed`}
              </Text>
            </Group>
          )}
        </Stack>
      </Table.Td>
      <Table.Td>
        <StandaloneField
          fieldName='stock_item'
          fieldDefinition={stockField}
          error={props.rowErrors?.stock_item?.message}
        />
      </Table.Td>
      <Table.Td>
        <TableFieldQuantityInput
          min={0}
          value={props.item.quantity ?? ''}
          onChange={(value) => {
            props.changeFn(props.rowId, 'quantity', value);
          }}
          error={props.rowErrors?.quantity?.message}
        />
      </Table.Td>
      <Table.Td>
        <RemoveRowButton onClick={() => props.removeFn(props.rowId)} />
      </Table.Td>
    </Table.Tr>
  );
}

/*
 * Dynamic form for allocating stock against multiple build order line items
 */
export function useAllocateStockToBuildForm({
  buildId,
  output,
  outputId,
  build,
  lineItems,
  onFormSuccess
}: {
  buildId?: number;
  output?: any;
  outputId?: number | null;
  build?: any;
  lineItems: any[];
  onFormSuccess: (response: any) => void;
}) {
  const [sourceLocation, setSourceLocation] = useState<number | undefined>(
    undefined
  );

  // Memoize the line items once to avoid re-rendering
  const buildLines = useMemo(() => {
    return lineItems.map((item) => {
      return {
        id: item.pk,
        ...item
      };
    });
  }, [lineItems]);

  const buildAllocateFields: ApiFormFieldSet = useMemo(() => {
    const fields: ApiFormFieldSet = {
      items: {
        field_type: 'table',
        value: [],
        headers: [
          { title: t`Part`, style: { minWidth: '175px' } },
          { title: t`IPN`, style: { minWidth: '50px' } },
          { title: t`Allocated`, style: { minWidth: '175px' } },
          { title: t`Stock Item`, style: { width: '100%' } },
          { title: t`Quantity`, style: { minWidth: '175px' } },
          { title: '', style: { width: '50px' } }
        ],
        // Do not submit rows which have no quantity to allocate
        skipRow: (row: any) =>
          typeof row.quantity === 'number' && row.quantity <= 0,
        modelRenderer: (row: TableFieldRowProps) => {
          // Find the matching record from the passed 'lineItems'
          const record =
            buildLines.find((item) => item.pk == row.item.build_line) ?? {};
          return (
            <BuildAllocateLineRow
              key={row.rowId}
              output={output}
              props={row}
              record={record}
              sourceLocation={sourceLocation}
            />
          );
        }
      }
    };

    return fields;
  }, [output, lineItems, sourceLocation]);

  useEffect(() => {
    setSourceLocation(build?.take_from);
  }, [build?.take_from]);

  const sourceLocationField: ApiFormFieldType = useMemo(() => {
    return {
      field_type: 'related field',
      api_url: apiUrl(ApiEndpoints.stock_location_list),
      model: ModelType.stocklocation,
      required: false,
      label: t`Source Location`,
      description: t`Select the source location for the stock allocation`,
      name: 'source_location',
      value: build?.take_from,
      onValueChange: (value: any) => {
        setSourceLocation(value);
      }
    };
  }, [build?.take_from]);

  // Are any of the selected lines already fully allocated?
  const hasFullyAllocated: boolean = useMemo(
    () => lineItems.some((item) => remainingToAllocate(item, outputId) <= 0),
    [lineItems, outputId]
  );

  const preFormContent = useMemo(() => {
    return (
      <Stack gap='xs'>
        {output?.pk && (
          <Stack gap='xs'>
            <Alert
              color='blue'
              icon={<IconInfoCircle />}
              title={t`Build Output`}
            >
              <RenderStockItem instance={output} />
            </Alert>
            <Divider />
          </Stack>
        )}
        {hasFullyAllocated && (
          <Alert
            color='green'
            icon={<IconCircleCheck />}
            title={t`Fully Allocated Lines`}
          >
            {t`Some of the selected lines do not require any further allocation. Lines with a quantity of zero will be skipped - enter a quantity to allocate additional stock.`}
          </Alert>
        )}
        <StandaloneField fieldDefinition={sourceLocationField} />
      </Stack>
    );
  }, [output, sourceLocationField, hasFullyAllocated]);

  return useCreateApiFormModal({
    url: ApiEndpoints.build_order_allocate,
    pk: buildId,
    title: t`Allocate Stock`,
    fields: buildAllocateFields,
    preFormContent: preFormContent,
    successMessage: t`Stock items allocated`,
    onFormSuccess: onFormSuccess,
    keepOpenOption: true,
    initialData: {
      items: lineItems.map((item) => {
        return {
          id: item.pk,
          build_line: item.pk,
          stock_item: undefined,
          quantity: remainingToAllocate(item, outputId),
          output: outputId
        };
      })
    },
    size: '80%'
  });
}

function BuildConsumeItemRow({
  props,
  record
}: Readonly<{
  props: TableFieldRowProps;
  record: any;
}>) {
  const [quantity, setQuantity] = useState<number>(props.item?.quantity ?? 0);

  return (
    <Table.Tr key={`table-row-${record.pk}`}>
      <Table.Td>
        <RenderPartColumn part={record.part_detail} />
      </Table.Td>
      <Table.Td>
        <RenderStockItem instance={record.stock_item_detail} />
      </Table.Td>
      <Table.Td>
        {record.location_detail && (
          <RenderStockLocation instance={record.location_detail} />
        )}
      </Table.Td>
      <Table.Td>{record.quantity}</Table.Td>
      <Table.Td>
        <TableFieldQuantityInput
          min={0}
          value={quantity}
          onChange={(value) => {
            setQuantity(value === '' ? 0 : value);
            props.changeFn(props.rowId, 'quantity', value);
          }}
          error={props.rowErrors?.quantity?.message}
        />
      </Table.Td>
      <Table.Td>
        <RemoveRowButton onClick={() => props.removeFn(props.rowId)} />
      </Table.Td>
    </Table.Tr>
  );
}

/**
 * Dynamic form for consuming stock against multiple BuildItem records
 */
export function useConsumeBuildItemsForm({
  buildId,
  allocatedItems,
  onFormSuccess
}: {
  buildId: number;
  allocatedItems: any[];
  onFormSuccess: (response: any) => void;
}) {
  const consumeFields: ApiFormFieldSet = useMemo(() => {
    return {
      items: {
        field_type: 'table',
        value: [],
        headers: [
          { title: t`Part` },
          { title: t`Stock Item` },
          { title: t`Location` },
          { title: t`Allocated` },
          { title: t`Quantity` }
        ],
        modelRenderer: (row: TableFieldRowProps) => {
          const record = allocatedItems.find(
            (item) => item.pk == row.item.build_item
          );

          return (
            <BuildConsumeItemRow key={row.rowId} props={row} record={record} />
          );
        }
      },
      notes: {}
    };
  }, [allocatedItems]);

  return useCreateApiFormModal({
    url: ApiEndpoints.build_order_consume,
    pk: buildId,
    title: t`Consume Stock`,
    successMessage: null,
    onFormSuccess: onFormSuccess,
    size: '80%',
    fields: consumeFields,
    initialData: {
      items: allocatedItems.map((item) => {
        return {
          id: item.pk,
          build_item: item.pk,
          quantity: item.quantity
        };
      })
    }
  });
}

function BuildConsumeLineRow({
  props,
  record
}: Readonly<{
  props: TableFieldRowProps;
  record: any;
}>) {
  const allocated: number = record.allocatedQuantity ?? record.allocated;
  const required: number = record.requiredQuantity ?? record.required;
  const remaining: number = Math.max(0, required - record.consumed);

  return (
    <Table.Tr key={`table-row-${record.pk}`}>
      <Table.Td>
        <RenderPartColumn part={record.part_detail} />
      </Table.Td>
      <Table.Td>
        {remaining <= 0 ? (
          <Group gap='xs'>
            <IconCircleCheck size={16} color='green' />
            <Text size='sm' style={{ fontStyle: 'italic' }}>
              {t`Fully consumed`}
            </Text>
          </Group>
        ) : (
          <ProgressBar value={allocated} maximum={remaining} progressLabel />
        )}
      </Table.Td>
      <Table.Td>
        <ProgressBar
          value={record.consumed}
          maximum={record.quantity}
          progressLabel
        />
      </Table.Td>
      <Table.Td>
        <RemoveRowButton onClick={() => props.removeFn(props.rowId)} />
      </Table.Td>
    </Table.Tr>
  );
}

/**
 * Dynamic form for consuming stock against multiple BuildLine records
 */
export function useConsumeBuildLinesForm({
  buildId,
  buildLines,
  onFormSuccess
}: {
  buildId: number;
  buildLines: any[];
  onFormSuccess: (response: any) => void;
}) {
  const filteredLines = useMemo(() => {
    return buildLines.filter((line) => !line.part_detail?.trackable);
  }, [buildLines]);

  const consumeFields: ApiFormFieldSet = useMemo(() => {
    return {
      lines: {
        field_type: 'table',
        value: [],
        headers: [
          { title: t`Part` },
          { title: t`Allocated` },
          { title: t`Consumed` }
        ],
        modelRenderer: (row: TableFieldRowProps) => {
          const record = filteredLines.find(
            (item) => item.pk == row.item.build_line
          );

          return (
            <BuildConsumeLineRow key={row.rowId} props={row} record={record} />
          );
        }
      },
      notes: {}
    };
  }, [filteredLines]);

  return useCreateApiFormModal({
    url: ApiEndpoints.build_order_consume,
    pk: buildId,
    title: t`Consume Stock`,
    successMessage: null,
    onFormSuccess: onFormSuccess,
    fields: consumeFields,
    size: '80%',
    initialData: {
      lines: filteredLines.map((item) => {
        return {
          id: item.pk,
          build_line: item.pk
        };
      })
    }
  });
}
