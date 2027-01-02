import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelType } from '@lib/enums/ModelType';
import type { TableFilter } from '@lib/types/Filters';
import type { TableColumn } from '@lib/types/Tables';
import { t } from '@lingui/core/macro';
import { useMemo } from 'react';
import {
  DescriptionColumn,
  IPNColumn,
  PartColumn,
  StockColumn
} from '../../components/tables/ColumnRenderers';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import ParametricDataTable from '../general/ParametricDataTable';
import { StockItemTableFilters } from './StockItemTableFilters';

// By default, only display items which are "in stock"
const INITIAL_FILTERS: TableFilter[] = [{ name: 'in_stock', value: 'true' }];

export default function ParametricStockItemTable({
  locationId
}: Readonly<{
  locationId?: any;
}>) {
  const settings = useGlobalSettingsState();

  const customFilters: TableFilter[] = useMemo(
    () =>
      StockItemTableFilters({
        enableExpiry: settings.isSet('STOCK_ENABLE_EXPIRY')
      }),
    [settings]
  );

  const customColumns: TableColumn[] = useMemo(() => {
    return [
      PartColumn({
        part: 'part_detail',
        switchable: false
      }),
      IPNColumn({}),
      DescriptionColumn({
        accessor: 'part_detail.description'
      }),
      StockColumn({
        accessor: '',
        title: t`Stock`,
        sortable: true,
        ordering: 'stock'
      })
    ];
  }, []);

  return (
    <ParametricDataTable
      modelType={ModelType.stockitem}
      relatedModel={'location'}
      relatedModelId={locationId}
      endpoint={ApiEndpoints.stock_item_list}
      customColumns={customColumns}
      customFilters={customFilters}
      initialFilters={INITIAL_FILTERS}
      queryParams={{
        location: locationId,
        location_detail: true,
        part_detail: true
      }}
    />
  );
}
