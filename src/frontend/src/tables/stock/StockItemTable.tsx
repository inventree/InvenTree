import { t } from '@lingui/core/macro';
import { Text } from '@mantine/core';
import { type ReactNode, useMemo, useState } from 'react';
import { type NavigateFunction, useNavigate } from 'react-router';

import { ActionButton } from '@lib/components/ActionButton';
import { AddItemButton } from '@lib/components/AddItemButton';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import { getDetailUrl } from '@lib/functions/Navigation';
import useTable from '@lib/hooks/UseTable';
import type { TableFilter } from '@lib/types/Filters';
import type { StockOperationProps } from '@lib/types/Forms';
import type { TableColumn } from '@lib/types/Tables';
import { RenderInlineModel } from '../../components/render/Instance';
import { RenderCostRange } from '../../components/render/Pricing';
import {
  DateColumn,
  DescriptionColumn,
  EffectiveOwnerColumn,
  IPNColumn,
  LocationColumn,
  PartColumn,
  ProjectCodeColumn,
  StatusColumn,
  StockColumn
} from '../../components/tables/ColumnRenderers';
import {
  BatchFilter,
  CreatedAfterFilter,
  CreatedBeforeFilter,
  HasBatchCodeFilter,
  HasProjectCodeFilter,
  InStockFilter,
  IncludeVariantsFilter,
  IsSerializedFilter,
  ManufacturerFilter,
  OwnedByMeFilter,
  ProjectCodeFilter,
  SerialFilter,
  SerialGTEFilter,
  SerialLTEFilter,
  StatusFilterOptions,
  StockOwnerFilter,
  SupplierFilter,
  TagsFilter,
  UpdatedAfterFilter,
  UpdatedBeforeFilter
} from '../../components/tables/Filter';
import { InvenTreeTable } from '../../components/tables/InvenTreeTable';
import { TableHoverCard } from '../../components/tables/TableHoverCard';
import OrderPartsWizard from '../../components/wizards/OrderPartsWizard';
import { formatPriceRange } from '../../defaults/formatters';
import { useStockFields } from '../../forms/StockForms';
import { InvenTreeIcon } from '../../functions/icons';
import { useCreateApiFormModal } from '../../hooks/UseForm';
import { useStockAdjustActions } from '../../hooks/UseStockAdjustActions';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';

/**
 * Construct a list of columns for the stock item table
 */
function stockItemTableColumns({
  showLocation,
  showPricing,
  showCost,
  showConsumedBy,
  navigate
}: {
  showLocation: boolean;
  showPricing: boolean;
  showCost: boolean;
  showConsumedBy: boolean;
  navigate: NavigateFunction;
}): TableColumn[] {
  return [
    PartColumn({
      accessor: 'part',
      part: 'part_detail',
      filter: ['active']
    }),
    IPNColumn({}),
    {
      accessor: 'part_detail.revision',
      title: t`Revision`,
      sortable: true,
      defaultVisible: false
    },
    DescriptionColumn({
      accessor: 'part_detail.description'
    }),
    StockColumn({
      accessor: '',
      title: t`Stock`,
      sortable: true,
      ordering: 'stock',
      filter: [
        'available',
        'allocated',
        'consumed',
        'installed',
        'in_stock',
        'sent_to_customer'
      ]
    }),
    StatusColumn({ model: ModelType.stockitem }),
    {
      accessor: 'consumed_by_detail.reference',
      title: t`Consumed By`,
      sortable: false,
      hidden: !showConsumedBy,
      render: (record: any) =>
        record.consumed_by_detail ? (
          <RenderInlineModel
            primary={record.consumed_by_detail.reference}
            url={getDetailUrl(ModelType.build, record.consumed_by_detail.pk)}
            navigate={navigate}
          />
        ) : null
    },
    {
      accessor: 'batch',
      sortable: true,
      copyable: true,
      filter: ['has_batch_code', 'batch']
    },
    LocationColumn({
      hidden: !showLocation,
      accessor: 'location_detail'
    }),
    EffectiveOwnerColumn({
      inheritedLabel: t`Inherited from location`,
      defaultVisible: false
    }),
    ProjectCodeColumn({
      defaultVisible: false
    }),
    {
      accessor: 'purchase_order',
      title: t`Purchase Order`,
      defaultVisible: false,
      render: (record: any) => {
        return record.purchase_order_reference;
      }
    },
    {
      accessor: 'SKU',
      title: t`Supplier Part`,
      sortable: true,
      defaultVisible: false,
      copyable: true
    },
    {
      accessor: 'MPN',
      title: t`Manufacturer Part`,
      sortable: true,
      defaultVisible: false,
      copyable: true
    },
    {
      // Cost summary - only provided by the API for users with the 'pricing' view role
      accessor: 'pricing_detail.min_cost',
      title: t`Unit Cost`,
      sortable: true,
      ordering: 'unit_cost',
      switchable: true,
      hidden: !showPricing || !showCost,
      defaultVisible: false,
      filter: ['has_unit_cost', 'incomplete_cost'],
      render: (record: any) => {
        const pricing = record.pricing_detail ? (
          <RenderCostRange
            minCost={record.pricing_detail.min_cost}
            maxCost={record.pricing_detail.max_cost}
            currency={record.pricing_detail.currency}
            incomplete={record.pricing_detail.incomplete}
          />
        ) : (
          '-'
        );

        const extra: ReactNode[] = [];
        let color = undefined;

        if (!record.pricing_detail) {
          extra.push(
            <Text size='sm'>{t`No cost information available.`}</Text>
          );
          color = 'orange';
        } else if (record.pricing_detail?.incomplete) {
          extra.push(
            <Text size='sm'>{t`The cost of this stock item is incomplete (one or more costs could not be converted to the default currency).`}</Text>
          );
        }

        return (
          <TableHoverCard
            value={pricing}
            title={t`Unit Cost`}
            extra={extra}
            iconColor={color}
          />
        );
      }
    },
    {
      accessor: 'stock_value',
      title: t`Stock Value`,
      sortable: false,
      hidden: !showPricing,
      render: (record: any) => {
        const cost = record.pricing_detail;

        // Use the stock item cost, if it is known (complete)
        if (cost && !cost.incomplete) {
          return formatPriceRange(cost.min_cost, cost.max_cost, {
            currency: cost.currency,
            multiplier: record.quantity
          });
        }

        // Otherwise, estimate the value from part pricing
        const estimate = formatPriceRange(
          record.part_detail?.pricing_min,
          record.part_detail?.pricing_max,
          { multiplier: record.quantity }
        );

        // if (!cost?.incomplete) {
        //   return estimate;
        // }

        const extra: ReactNode[] = [];
        let color = undefined;

        if (cost?.incomplete) {
          extra.push(
            <Text size='sm'>{t`The cost of this stock item is incomplete (one or more costs could not be converted to the default currency).`}</Text>
          );
          color = 'orange';
        } else {
          extra.push(
            <Text size='sm'>{t`The cost of this stock item is estimated from part pricing.`}</Text>
          );
        }

        return (
          <TableHoverCard
            value={estimate}
            title={t`Estimated Stock Value`}
            extra={extra}
            iconColor={color}
          />
        );
      }
    },
    {
      accessor: 'packaging',
      sortable: true,
      defaultVisible: false
    },
    DateColumn({
      title: t`Created`,
      accessor: 'creation_date',
      sortable: true,
      filter: ['created_before', 'created_after']
    }),
    DateColumn({
      title: t`Last Updated`,
      accessor: 'updated',
      filter: ['updated_before', 'updated_after']
    }),
    DateColumn({
      title: t`Expiry Date`,
      accessor: 'expiry_date',
      hidden: !useGlobalSettingsState.getState().isSet('STOCK_ENABLE_EXPIRY'),
      defaultVisible: false,
      filter: ['stale', 'expiry_before', 'expiry_after']
    }),
    DateColumn({
      accessor: 'stocktake_date',
      title: t`Stocktake Date`,
      sortable: true,
      filter: ['has_stocktake', 'stocktake_before', 'stocktake_after']
    })
  ];
}

/**
 * Construct a list of available filters for the stock item table
 */
function stockItemTableFilters({
  enableExpiry,
  enableCost
}: {
  enableExpiry: boolean;
  enableCost: boolean;
}): TableFilter[] {
  return [
    {
      name: 'active',
      label: t`Active`,
      description: t`Show stock for active parts`
    },
    {
      name: 'status',
      label: t`Status`,
      description: t`Filter by stock status`,
      choiceFunction: StatusFilterOptions(ModelType.stockitem)
    },
    {
      name: 'assembly',
      label: t`Assembly`,
      description: t`Show stock for assembled parts`
    },
    {
      name: 'allocated',
      label: t`Allocated`,
      description: t`Show items which have been allocated`
    },
    {
      name: 'available',
      label: t`Available`,
      description: t`Show items which are available`
    },
    {
      name: 'cascade',
      label: t`Include Sublocations`,
      description: t`Include stock in sublocations`
    },
    {
      name: 'depleted',
      label: t`Depleted`,
      description: t`Show depleted stock items`
    },
    InStockFilter(),
    {
      name: 'is_building',
      label: t`In Production`,
      description: t`Show items which are in production`
    },
    IncludeVariantsFilter(),
    SupplierFilter(),
    ManufacturerFilter(),
    {
      name: 'consumed',
      label: t`Consumed`,
      description: t`Show items which have been consumed by a build order`
    },
    {
      name: 'installed',
      label: t`Installed`,
      description: t`Show stock items which are installed in other items`
    },
    {
      name: 'sent_to_customer',
      label: t`Sent to Customer`,
      description: t`Show items which have been sent to a customer`
    },
    HasBatchCodeFilter(),
    BatchFilter(),
    IsSerializedFilter(),
    SerialFilter(),
    SerialLTEFilter(),
    SerialGTEFilter(),
    {
      name: 'tracked',
      label: t`Tracked`,
      description: t`Show tracked items`
    },
    // Cost data is only available to users with the 'pricing' view role
    ...(enableCost
      ? [
          {
            name: 'has_unit_cost',
            label: t`Has Unit Cost`,
            description: t`Show items which have a unit cost`
          },
          {
            name: 'incomplete_cost',
            label: t`Incomplete Cost`,
            description: t`Show items with costs which could not be converted to the default currency`
          }
        ]
      : []),
    {
      name: 'expired',
      label: t`Expired`,
      description: t`Show items which have expired`,
      active: enableExpiry
    },
    {
      name: 'stale',
      label: t`Stale`,
      description: t`Show items which are stale`,
      active: enableExpiry
    },
    {
      name: 'expiry_before',
      label: t`Expired Before`,
      description: t`Show items which expired before this date`,
      type: 'date',
      active: enableExpiry
    },
    {
      name: 'expiry_after',
      label: t`Expired After`,
      description: t`Show items which expired after this date`,
      type: 'date',
      active: enableExpiry
    },
    UpdatedBeforeFilter(),
    UpdatedAfterFilter(),
    CreatedBeforeFilter(),
    CreatedAfterFilter(),
    {
      name: 'stocktake_before',
      label: t`Stocktake Before`,
      description: t`Show items counted before this date`,
      type: 'date'
    },
    {
      name: 'stocktake_after',
      label: t`Stocktake After`,
      description: t`Show items counted after this date`,
      type: 'date'
    },
    {
      name: 'has_stocktake',
      label: t`Has Stocktake Date`,
      description: t`Show items which have a stocktake date`
    },
    {
      name: 'external',
      label: t`External Location`,
      description: t`Show items in an external location`
    },
    {
      name: 'exclude_from_stock',
      label: t`Exclude from Stock`,
      description: t`Show items in a location excluded from stock calculations`
    },
    StockOwnerFilter(),
    OwnedByMeFilter(),
    HasProjectCodeFilter({
      description: t`Show stock items with an assigned project code`
    }),
    ProjectCodeFilter(),
    TagsFilter({ modelType: ModelType.stockitem })
  ];
}

/*
 * Load a table of stock items
 */
export function StockItemTable({
  params = {},
  allowAdd = false,
  showLocation = true,
  showPricing = true,
  showConsumedBy = false,
  allowReturn = false,
  initialFilters,
  defaultInStock = true,
  tableName = 'stockitems'
}: Readonly<{
  params?: any;
  allowAdd?: boolean;
  showLocation?: boolean;
  showPricing?: boolean;
  showConsumedBy?: boolean;
  allowReturn?: boolean;
  defaultInStock?: boolean | null;
  initialFilters?: TableFilter[];
  tableName: string;
}>) {
  const initialStockFilters: TableFilter[] = useMemo(() => {
    if (!!initialFilters) {
      return initialFilters;
    }

    const filters: TableFilter[] = [];

    // Optionally set the default "in_stock" filter
    // Typically, we default to only displaying "in_stock" items,
    // but this can be overridden by the caller if required
    if (defaultInStock != undefined && defaultInStock != null) {
      filters.push({
        name: 'in_stock',
        value: defaultInStock ? 'true' : 'false'
      });
    }

    return filters;
  }, [defaultInStock, initialFilters]);

  const table = useTable(tableName, {
    initialFilters: initialStockFilters
  });

  const user = useUserState();
  const navigate = useNavigate();

  const settings = useGlobalSettingsState();

  const stockExpiryEnabled = useMemo(
    () => settings.isSet('STOCK_ENABLE_EXPIRY'),
    [settings]
  );

  // Cost data is only available to users with the 'pricing' view role
  const canViewCosts: boolean = useMemo(
    () => user.hasViewRole(UserRoles.pricing),
    [user]
  );

  const tableColumns = useMemo(
    () =>
      stockItemTableColumns({
        showLocation: showLocation ?? true,
        showPricing: showPricing ?? true,
        showCost: canViewCosts,
        showConsumedBy,
        navigate
      }),
    [
      showLocation,
      showPricing,
      canViewCosts,
      showConsumedBy,
      navigate,
      settings
    ]
  );

  const tableFilters: TableFilter[] = useMemo(
    () =>
      stockItemTableFilters({
        enableExpiry: stockExpiryEnabled,
        enableCost: canViewCosts
      }),
    [stockExpiryEnabled, canViewCosts, settings]
  );

  const stockOperationProps: StockOperationProps = useMemo(() => {
    return {
      items: table.selectedRecords,
      refresh: () => {
        table.clearSelectedRecords();
        table.refreshTable();
      },
      filters: {
        in_stock: true
      }
    };
  }, [table.selectedRecords, table.refreshTable]);

  const newStockItemFields = useStockFields({
    create: true,
    partId: params.part,
    locationId: params.location,
    supplierPartId: params.supplier_part,
    modalId: 'add-stock-item'
  });

  const newStockItem = useCreateApiFormModal({
    url: ApiEndpoints.stock_item_list,
    title: t`Add Stock Item`,
    modalId: 'add-stock-item',
    fields: newStockItemFields,
    initialData: {
      part: params.part
    },
    follow: params.openNewStockItem ?? true,
    table: table,
    modelType: ModelType.stockitem,
    successMessage: t`Stock item created`,
    keepOpenOption: true
  });

  const [partsToOrder, setPartsToOrder] = useState<any[]>([]);

  const orderPartsWizard = OrderPartsWizard({
    parts: partsToOrder
  });

  const stockAdjustActions = useStockAdjustActions({
    formProps: stockOperationProps,
    return: allowReturn,
    changeBatch: true
  });

  const tableActions = useMemo(() => {
    return [
      stockAdjustActions.dropdown,
      <ActionButton
        key='stock-order'
        hidden={!user.hasAddRole(UserRoles.purchase_order)}
        tooltip={t`Order items`}
        icon={<InvenTreeIcon icon='buy' />}
        disabled={!table.hasSelectedRecords}
        onClick={() => {
          setPartsToOrder(
            table.selectedRecords.map((record) => record.part_detail)
          );
          orderPartsWizard.openWizard();
        }}
      />,
      <AddItemButton
        key='add-stock-item'
        hidden={!allowAdd || !user.hasAddRole(UserRoles.stock)}
        tooltip={t`Add Stock Item`}
        onClick={() => newStockItem.open()}
      />
    ];
  }, [
    user,
    allowAdd,
    table.hasSelectedRecords,
    table.selectedRecords,
    stockAdjustActions.dropdown
  ]);

  return (
    <>
      {newStockItem.modal}
      {orderPartsWizard.wizard}
      {stockAdjustActions.modals.map((modal) => modal.modal)}
      <InvenTreeTable
        url={apiUrl(ApiEndpoints.stock_item_list)}
        tableState={table}
        columns={tableColumns}
        props={{
          enableDownload: true,
          enableSelection: true,
          enableLabels: true,
          enableReports: true,
          tableFilters: tableFilters,
          tableActions: tableActions,
          modelType: ModelType.stockitem,
          params: {
            ...params,
            ...(showConsumedBy ? { consumed_by_detail: true } : {}),
            part_detail: true,
            location_detail: true,
            supplier_part_detail: true,
            ...(showPricing ? { pricing_detail: true } : {})
          }
        }}
      />
    </>
  );
}
