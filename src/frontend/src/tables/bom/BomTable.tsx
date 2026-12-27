import { t } from '@lingui/core/macro';
import { Alert, Box, Group, Stack, Text } from '@mantine/core';
import { showNotification } from '@mantine/notifications';
import {
  IconArrowRight,
  IconCircleCheck,
  IconEdit,
  IconFileUpload,
  IconLock,
  IconPlus,
  IconShoppingCart,
  IconSwitch3
} from '@tabler/icons-react';
import { type ReactNode, useCallback, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';

import { ActionButton } from '@lib/components/ActionButton';
import {
  type RowAction,
  RowDeleteAction,
  RowEditAction
} from '@lib/components/RowActions';
import { YesNoButton } from '@lib/components/YesNoButton';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import { navigateToLink } from '@lib/functions/Navigation';
import useTable from '@lib/hooks/UseTable';
import type { TableFilter } from '@lib/types/Filters';
import type {
  InvenTreeTableNestedRowProps,
  TableColumn
} from '@lib/types/Tables';
import { ActionDropdown } from '../../components/items/ActionDropdown';
import { RenderPart } from '../../components/render/Part';
import {
  BooleanColumn,
  CategoryColumn,
  DescriptionColumn,
  IPNColumn,
  NoteColumn,
  ReferenceColumn,
  RenderPartColumn
} from '../../components/tables/ColumnRenderers';
import { PartCategoryFilter } from '../../components/tables/Filter';
import {
  InvenTreeTable,
  isNestedRecord
} from '../../components/tables/InvenTreeTable';
import { TableHoverCard } from '../../components/tables/TableHoverCard';
import OrderPartsWizard from '../../components/wizards/OrderPartsWizard';
import { useApi } from '../../contexts/ApiContext';
import { formatDecimal, formatPriceRange } from '../../defaults/formatters';
import { bomItemFields, useEditBomSubstitutesForm } from '../../forms/BomForms';
import { dataImporterSessionFields } from '../../forms/ImporterForms';
import { InvenTreeIcon } from '../../functions/icons';
import {
  useCreateApiFormModal,
  useDeleteApiFormModal,
  useEditApiFormModal
} from '../../hooks/UseForm';
import { useImporterState } from '../../states/ImporterState';
import { useUserSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';

// Calculate the total stock quantity available for a given BomItem
function availableStockQuantity(record: any): number {
  // Base availability
  let available: number = record.available_stock;

  // Add in available substitute stock
  available += record?.available_substitute_stock ?? 0;

  // Add in variant stock
  if (record.allow_variants) {
    available += record?.available_variant_stock ?? 0;
  }

  return available;
}

// Chain of quantities from a BomItem up to the top-level assembly (innermost first)
function quantityChain(record: any): number[] {
  return record.quantity_chain ?? [Number(record.quantity)];
}

// Quantity of a BomItem required for a single parent assembly (quantity x piece_count)
function unitQuantity(record: any): number {
  return Number(record.quantity) * Number(record.piece_count ?? 1);
}

// Quantity of a BomItem required for a single unit of the top-level assembly
function totalQuantity(record: any): number {
  return quantityChain(record).reduce((total, qty) => total * qty, 1);
}

// Multiplier applied by any upstream sub-assemblies (1 for top-level items)
function upstreamMultiplier(record: any): number {
  return quantityChain(record)
    .slice(1)
    .reduce((total, qty) => total * qty, 1);
}

// Scale a (nullable) price value by the upstream multiplier
function scalePrice(value: any, multiplier: number): number | null {
  return value == null ? null : Number(value) * multiplier;
}

export function BomTable({
  partId,
  partLocked,
  params = {}
}: Readonly<{
  partId: number;
  partLocked?: boolean;
  params?: any;
}>) {
  const api = useApi();
  const user = useUserState();
  const table = useTable('bom');
  const navigate = useNavigate();

  const openImporter = useImporterState((state) => state.openImporter);

  const [isEditing, setIsEditing] = useState<boolean>(false);

  const isLocked = partLocked ?? false;

  const userSettings = useUserSettingsState();

  const showSubassemblies: boolean = useMemo(
    () => userSettings.isSet('SHOW_BOM_SUBASSEMBLY_LEVELS'),
    [userSettings]
  );

  const tableColumns: TableColumn[] = useMemo(() => {
    return [
      {
        accessor: 'sub_part',
        switchable: false,
        sortable: true,
        minWidth: 250,
        copyable: (record: any) => record.sub_part_detail?.name ?? '',
        render: (record: any) => {
          const part = record.sub_part_detail;

          const extra = [];

          // Sub-assembly rows are always defined for a different parent
          if (partId && record.part != partId && !isNestedRecord(record)) {
            extra.push(
              <Text
                key='different-parent'
                size='sm'
              >{t`This BOM item is defined for a different parent`}</Text>
            );
          }

          if (!record.validated) {
            extra.push(
              <Text key='not-validated' c='red' size='sm'>
                {t`This BOM item has not been validated`}
              </Text>
            );
          }

          // Fill the available width, so that the hover icon is right-aligned,
          // leaving space for the copy button (which overlays the right edge)
          return (
            part && (
              <Box
                style={{
                  flex: 1,
                  minWidth: 0,
                  paddingRight: window.isSecureContext ? 26 : 0
                }}
              >
                <TableHoverCard
                  value={<RenderPartColumn part={part} />}
                  iconColor={record.validated ? undefined : 'red'}
                  extra={extra}
                  title={t`Part Information`}
                />
              </Box>
            )
          );
        }
      },
      IPNColumn({
        accessor: 'sub_part_detail.IPN'
      }),
      {
        accessor: 'sub_part_detail.revision',
        title: t`Revision`,
        switchable: true,
        defaultVisible: false
      },
      CategoryColumn({
        accessor: 'category_detail',
        defaultVisible: false,
        switchable: true,
        sortable: true,
        ordering: 'category'
      }),
      DescriptionColumn({
        accessor: 'sub_part_detail.description'
      }),
      ReferenceColumn({
        switchable: true
      }),
      {
        accessor: 'quantity',
        switchable: false,
        sortable: true,
        render: (record: any) => {
          const nested: boolean = isNestedRecord(record);
          const quantity = formatDecimal(totalQuantity(record));
          const units = record.sub_part_detail?.units;

          return (
            <Group justify='space-between' wrap='nowrap'>
              <Stack gap={0}>
                <Group gap='xs'>
                  <Text>{quantity}</Text>
                  {record.setup_quantity && record.setup_quantity > 0 && (
                    <Text size='xs'>{`(+${record.setup_quantity})`}</Text>
                  )}
                  {record.attrition && record.attrition > 0 && (
                    <Text size='xs'>{`(+${record.attrition}%)`}</Text>
                  )}
                </Group>
                {nested && (
                  <Text size='xs' c='dimmed'>
                    {quantityChain(record)
                      .map((qty) => formatDecimal(qty))
                      .join(' × ')}
                  </Text>
                )}
              </Stack>
              {units && <Text size='xs'>[{units}]</Text>}
            </Group>
          );
        }
      },
      {
        accessor: 'setup_quantity',
        defaultVisible: false,
        sortable: true,
        render: (record: any) => {
          const setup_quantity = record.setup_quantity;
          const units = record.sub_part_detail?.units;
          if (setup_quantity == null || setup_quantity === 0) {
            return '-';
          } else {
            return (
              <Group gap='xs' justify='space-between'>
                <Text size='xs'>{formatDecimal(setup_quantity)}</Text>
                {units && <Text size='xs'>[{units}]</Text>}
              </Group>
            );
          }
        }
      },
      {
        accessor: 'attrition',
        defaultVisible: false,
        sortable: true,
        render: (record: any) => {
          const attrition = record.attrition;
          if (attrition == null || attrition === 0) {
            return '-';
          } else {
            return <Text size='xs'>{`${formatDecimal(attrition)}%`}</Text>;
          }
        }
      },
      {
        accessor: 'rounding_multiple',
        defaultVisible: false,
        sortable: false,
        render: (record: any) => {
          const units = record.sub_part_detail?.units;
          const multiple: number | null = record.rounding_multiple;

          if (multiple == null) {
            return '-';
          } else {
            return (
              <Group gap='xs' justify='space-between'>
                <Text>{formatDecimal(multiple)}</Text>
                {units && <Text size='xs'>[{units}]</Text>}
              </Group>
            );
          }
        }
      },
      {
        accessor: 'piece_count',
        defaultVisible: false,
        sortable: true,
        render: (record: any) => {
          const piece_count = record.piece_count;
          if (piece_count == null || piece_count <= 1) {
            return '-';
          } else {
            return <Text size='xs'>{piece_count}</Text>;
          }
        }
      },
      {
        accessor: 'substitutes',
        defaultVisible: false,
        filter: ['has_substitutes'],
        render: (row: any) => {
          const substitutes = row.substitutes ?? [];

          return substitutes.length > 0 ? (
            <TableHoverCard
              value={<Text>{substitutes.length}</Text>}
              title={t`Substitutes`}
              extra={substitutes.map((sub: any) => (
                <RenderPart
                  key={sub.pk ?? sub.part}
                  instance={sub.part_detail}
                  link
                  navigate={navigate}
                />
              ))}
            />
          ) : (
            <YesNoButton value={false} />
          );
        }
      },
      BooleanColumn({
        accessor: 'sub_part_detail.virtual',
        filter: 'sub_part_virtual',
        defaultVisible: false,
        title: t`Virtual Part`
      }),
      BooleanColumn({
        accessor: 'optional',
        defaultVisible: false
      }),
      BooleanColumn({
        accessor: 'consumable',
        defaultVisible: false
      }),
      BooleanColumn({
        accessor: 'allow_variants',
        defaultVisible: false
      }),
      BooleanColumn({
        accessor: 'inherited',
        defaultVisible: false
      }),
      BooleanColumn({
        accessor: 'validated',
        defaultVisible: false
      }),
      {
        accessor: 'price_range',
        title: t`Unit Price`,
        ordering: 'pricing_max',
        sortable: true,
        switchable: true,
        defaultVisible: false,
        render: (record: any) =>
          formatPriceRange(record.pricing_min, record.pricing_max)
      },
      {
        accessor: 'total_price',
        title: t`Total Price`,
        ordering: 'pricing_max_total',
        sortable: true,
        switchable: true,
        render: (record: any) => {
          // Account for the quantity of any upstream sub-assemblies
          const multiplier = upstreamMultiplier(record);

          const price = formatPriceRange(
            scalePrice(record.pricing_min_total, multiplier),
            scalePrice(record.pricing_max_total, multiplier)
          );

          const hasPricing =
            record.pricing_min_total != null ||
            record.pricing_max_total != null;

          if (!isNestedRecord(record) || !hasPricing) {
            return price;
          }

          let basePrice = formatPriceRange(
            record.pricing_min_total,
            record.pricing_max_total
          );

          // Wrap price ranges in brackets, so the multiplication is unambiguous
          if (
            record.pricing_min_total != null &&
            record.pricing_max_total != null &&
            record.pricing_min_total != record.pricing_max_total
          ) {
            basePrice = `(${basePrice})`;
          }

          return (
            <Stack gap={0}>
              <Text inherit>{price}</Text>
              <Text size='xs' c='dimmed'>
                {`${formatDecimal(multiplier)} × ${basePrice}`}
              </Text>
            </Stack>
          );
        }
      },
      {
        accessor: 'available_stock',
        sortable: true,
        render: (record: any) => {
          const extra: ReactNode[] = [];

          const part = record.sub_part_detail;

          const available_stock: number = availableStockQuantity(record);
          const on_order: number = record?.on_order ?? 0;
          const building: number = record?.building ?? 0;

          if (part?.virtual) {
            return <Text fs='italic'>{t`Virtual part`}</Text>;
          }

          const text =
            available_stock <= 0 ? (
              <Text c='red' style={{ fontStyle: 'italic' }}>{t`No stock`}</Text>
            ) : (
              `${formatDecimal(available_stock)}`
            );

          if (record.external_stock > 0) {
            extra.push(
              <Text key='external'>
                {t`External stock`}: {formatDecimal(record.external_stock)}
              </Text>
            );
          }

          if (record.available_substitute_stock > 0) {
            extra.push(
              <Text key='substitute'>
                {t`Includes substitute stock`}:{' '}
                {formatDecimal(record.available_substitute_stock)}
              </Text>
            );
          }

          if (record.allow_variants && record.available_variant_stock > 0) {
            extra.push(
              <Text key='variant'>
                {t`Includes variant stock`}:{' '}
                {formatDecimal(record.available_variant_stock)}
              </Text>
            );
          }

          if (on_order > 0) {
            extra.push(
              <Text key='on_order'>
                {t`On order`}: {formatDecimal(on_order)}
              </Text>
            );
          }

          if (building > 0) {
            extra.push(
              <Text key='building'>
                {t`Building`}: {formatDecimal(building)}
              </Text>
            );
          }

          return (
            <TableHoverCard
              value={text}
              extra={extra}
              title={t`Stock Information`}
            />
          );
        }
      },
      {
        accessor: 'can_build',
        title: t`Can Build`,
        sortable: true,
        render: (record: any) => {
          // Virtual sub-part - the "can build" quantity does not make sense here
          if (record.sub_part_detail?.virtual) {
            return '-';
          }

          // No information available
          if (record.can_build === null || record.can_build === undefined) {
            return '-';
          }

          // NaN or infinite values
          if (
            !Number.isFinite(record.can_build) ||
            Number.isNaN(record.can_build)
          ) {
            return '-';
          }

          // Account for the quantity of any upstream sub-assemblies
          const multiplier = upstreamMultiplier(record);

          const can_build = !record.can_build
            ? 0
            : Math.max(0, Math.trunc(record.can_build / multiplier));

          const value = (
            <Text
              fs={record.consumable && 'italic'}
              c={can_build <= 0 && !record.consumable ? 'red' : undefined}
            >
              {formatDecimal(can_build)}
            </Text>
          );

          // Sub-assembly rows also display the "per sub-assembly" quantity
          const display = isNestedRecord(record) ? (
            <Stack gap={0}>
              {value}
              <Text size='xs' c='dimmed'>
                {`${formatDecimal(Math.max(0, record.can_build))} ÷ ${formatDecimal(multiplier)}`}
              </Text>
            </Stack>
          ) : (
            value
          );

          const extra = [];

          if (record.consumable) {
            extra.push(<Text key='consumable'>{t`Consumable item`}</Text>);
          } else if (can_build <= 0) {
            extra.push(
              <Text key='no-build' c='red'>{t`No available stock`}</Text>
            );
          }

          return (
            <TableHoverCard
              value={display}
              extra={extra}
              title={t`Can Build`}
            />
          );
        }
      },
      NoteColumn({})
    ];
  }, [partId, params]);

  const tableFilters: TableFilter[] = useMemo(() => {
    return [
      {
        name: 'sub_part_testable',
        label: t`Testable Part`,
        description: t`Show testable items`
      },
      {
        name: 'sub_part_trackable',
        label: t`Trackable Part`,
        description: t`Show trackable items`
      },
      {
        name: 'sub_part_active',
        label: t`Active Part`,
        description: t`Show active items`
      },
      {
        name: 'sub_part_assembly',
        label: t`Assembled Part`,
        description: t`Show assembled items`
      },
      {
        name: 'sub_part_virtual',
        label: t`Virtual Part`,
        description: t`Show virtual items`
      },
      {
        name: 'available_stock',
        label: t`Available Stock`,
        description: t`Show items with available stock`
      },
      {
        name: 'on_order',
        label: t`On Order`,
        description: t`Show items on order`
      },
      {
        name: 'validated',
        label: t`Validated`,
        description: t`Show validated items`
      },
      {
        name: 'inherited',
        label: t`Inherited`,
        description: t`Show inherited items`
      },
      {
        name: 'allow_variants',
        label: t`Allow Variants`,
        description: t`Show items which allow variant substitution`
      },
      {
        name: 'optional',
        label: t`Optional`,
        description: t`Show optional items`
      },
      {
        name: 'consumable',
        label: t`Consumable`,
        description: t`Show consumable items`
      },
      {
        name: 'has_pricing',
        label: t`Has Pricing`,
        description: t`Show items with pricing`
      },
      {
        name: 'has_substitutes',
        label: t`Has Substitutes`,
        description: t`Show items which have substitute parts`
      },
      PartCategoryFilter()
    ];
  }, [partId, params]);

  const [selectedBomItem, setSelectedBomItem] = useState<any>({});

  const importSessionFields = useMemo(() => {
    const fields = dataImporterSessionFields({
      modelType: 'bomitem'
    });

    fields.field_overrides.value = {
      part: partId
    };

    return fields;
  }, [partId]);

  const importBomItem = useCreateApiFormModal({
    url: ApiEndpoints.import_session_list,
    title: t`Import BOM Data`,
    fields: importSessionFields,
    onFormSuccess: (response: any) => {
      openImporter(response.pk, {
        onClose: table.refreshTable
      });
    }
  });

  const newBomItem = useCreateApiFormModal({
    url: ApiEndpoints.bom_list,
    title: t`Add BOM Item`,
    fields: bomItemFields({}),
    initialData: {
      part: partId
    },
    successMessage: t`BOM item created`,
    table: table
  });

  const editBomItem = useEditApiFormModal({
    url: ApiEndpoints.bom_list,
    pk: selectedBomItem.pk,
    title: t`Edit BOM Item`,
    fields: bomItemFields({}),
    successMessage: t`BOM item updated`,
    table: table
  });

  const deleteBomItem = useDeleteApiFormModal({
    url: ApiEndpoints.bom_list,
    pk: selectedBomItem.pk,
    title: t`Delete BOM Item`,
    successMessage: t`BOM item deleted`,
    table: table
  });

  const editSubstitutes = useEditBomSubstitutesForm({
    bomItemId: selectedBomItem.pk,
    bomItem: selectedBomItem,
    onClose: () => {
      table.refreshTable();
    }
  });

  const validateBomItem = useCallback((record: any) => {
    const url = apiUrl(ApiEndpoints.bom_item_validate, record.pk);

    api
      .patch(url, { valid: true })
      .then((_response) => {
        showNotification({
          title: t`Success`,
          message: t`BOM item validated`,
          color: 'green'
        });

        table.refreshTable();
      })
      .catch((_error) => {
        showNotification({
          title: t`Error`,
          message: t`Failed to validate BOM item`,
          color: 'red'
        });
      });
  }, []);

  // Parts ordering wizard
  const [partsToOrder, setPartsToOrder] = useState<any[]>([]);

  const orderPartsWizard = OrderPartsWizard({
    parts: partsToOrder
  });

  const rowActions = useCallback(
    (record: any): RowAction[] => {
      // If this BOM item is defined for a *different* parent, then it cannot be edited
      if (record.part && record.part != partId) {
        return [
          {
            title: t`View BOM`,
            onClick: (event: any) => {
              navigateToLink(`/part/${record.part}/bom/`, navigate, event);
            },
            icon: <IconArrowRight />
          }
        ];
      }

      return [
        {
          title: t`Validate BOM Line`,
          color: 'green',
          hidden:
            !isEditing ||
            isLocked ||
            record.validated ||
            !user.hasChangeRole(UserRoles.bom),
          icon: <IconCircleCheck />,
          onClick: () => {
            validateBomItem(record);
          }
        },
        RowEditAction({
          hidden: !isEditing || isLocked || !user.hasChangeRole(UserRoles.bom),
          onClick: () => {
            setSelectedBomItem(record);
            editBomItem.open();
          }
        }),
        {
          title: t`Edit Substitutes`,
          color: 'blue',
          hidden: !isEditing || isLocked || !user.hasAddRole(UserRoles.bom),
          icon: <IconSwitch3 />,
          onClick: () => {
            setSelectedBomItem(record);
            editSubstitutes.open();
          }
        },
        RowDeleteAction({
          hidden: !isEditing || isLocked || !user.hasDeleteRole(UserRoles.bom),
          onClick: () => {
            setSelectedBomItem(record);
            deleteBomItem.open();
          }
        }),
        {
          icon: <IconShoppingCart />,
          title: t`Order Stock`,
          hidden:
            (false && !user.hasChangeRole(UserRoles.purchase_order)) ||
            record.sub_part_detail?.purchaseable !== true,
          color: 'blue',
          onClick: () => {
            setPartsToOrder([record.sub_part_detail]);
            orderPartsWizard.openWizard();
          }
        }
      ];
    },
    [isEditing, partId, isLocked, user]
  );

  const tableActions = useMemo(() => {
    return [
      <ActionDropdown
        tooltip={t`Part Actions`}
        icon={<InvenTreeIcon icon='part' />}
        disabled={!table.hasSelectedRecords || isEditing}
        hidden={isEditing}
        position='bottom-start'
        actions={[
          {
            name: t`Order Stock`,
            icon: <IconShoppingCart color='blue' />,
            tooltip: t`Order selected parts`,
            disabled: isEditing,
            hidden: !user.hasAddRole(UserRoles.purchase_order),
            onClick: () => {
              const purchaseableParts = table.selectedRecords
                .filter((record: any) => record.sub_part_detail?.purchaseable)
                .map((record) => record.sub_part_detail);
              setPartsToOrder(purchaseableParts);
              orderPartsWizard.openWizard();
            }
          }
        ]}
      />,
      <ActionDropdown
        key='add-bom-actions'
        tooltip={t`Add BOM Items`}
        position='bottom-start'
        icon={<IconPlus />}
        hidden={!isEditing || isLocked || !user.hasAddRole(UserRoles.bom)}
        actions={[
          {
            name: t`Add BOM Item`,
            icon: <IconPlus />,
            tooltip: t`Add a single BOM item`,
            onClick: () => newBomItem.open()
          },
          {
            name: t`Import from File`,
            icon: <IconFileUpload />,
            tooltip: t`Import BOM items from a file`,
            onClick: () => importBomItem.open()
          }
        ]}
      />,
      <ActionButton
        key='edit-bom'
        hidden={isLocked || !user.hasChangeRole(UserRoles.bom) || isEditing}
        tooltip={t`Edit BOM`}
        icon={<IconEdit />}
        onClick={() => {
          setIsEditing(true);
        }}
      />,
      <ActionButton
        key='finish-editing'
        hidden={!isEditing}
        color='green'
        tooltip={t`Finish Editing BOM`}
        icon={<IconCircleCheck />}
        onClick={() => {
          setIsEditing(false);
          table.refreshTable();
        }}
      />
    ];
  }, [isEditing, isLocked, user, table.hasSelectedRecords]);

  // Nested rows (for displaying subassemblies) - not available while editing
  const nestedRows: InvenTreeTableNestedRowProps | undefined = useMemo(() => {
    if (isEditing || !showSubassemblies) {
      return undefined;
    }

    return {
      accessor: 'sub_part',
      expandable: (record: any) => !!record.sub_part_detail?.assembly,
      childParams: (record: any) => ({ part: record.sub_part }),
      // Multiply quantities through each level of the BOM
      transformChild: (child: any, parent: any) => ({
        ...child,
        quantity_chain: [
          Number(child.quantity),
          unitQuantity(parent),
          ...quantityChain(parent).slice(1)
        ]
      })
    };
  }, [isEditing, showSubassemblies]);

  return (
    <>
      {importBomItem.modal}
      {newBomItem.modal}
      {editBomItem.modal}
      {deleteBomItem.modal}
      {editSubstitutes.modal}
      {orderPartsWizard.wizard}
      <Stack gap='xs'>
        {isLocked && (
          <Alert
            title={t`Part is Locked`}
            color='orange'
            icon={<IconLock />}
            p='xs'
          >
            <Text>{t`Bill of materials cannot be edited, as the part is locked`}</Text>
          </Alert>
        )}
        <InvenTreeTable
          url={apiUrl(ApiEndpoints.bom_list)}
          tableState={table}
          columns={tableColumns}
          props={{
            minHeight: 400,
            params: {
              ...params,
              part: partId,
              pricing: true,
              substitutes: true,
              part_detail: true,
              sub_part_detail: true,
              category_detail: true
            },
            tableActions: tableActions,
            tableFilters: tableFilters,
            modelType: ModelType.part,
            modelField: 'sub_part',
            // Navigate to the sub-part when a row is clicked (except while editing)
            onCellClick: isEditing ? () => {} : undefined,
            rowActions: rowActions,
            enableSelection: true,
            enableBulkDelete:
              isEditing && !isLocked && user.hasDeleteRole(UserRoles.bom),
            bulkDeleteFilter: (record: any) => {
              // If the BOM item is defined for a different parent, then it cannot be deleted
              return record.part === partId;
            },
            enableDownload: true,
            nestedRows: nestedRows,
            rowStyle: (record: any) =>
              isNestedRecord(record) ? { fontStyle: 'italic' } : undefined
          }}
        />
      </Stack>
    </>
  );
}
