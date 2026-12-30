import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelType } from '@lib/enums/ModelType';
import type { TableFilter } from '@lib/types/Filters';
import type { TableColumn } from '@lib/types/Tables';
import { t } from '@lingui/core/macro';
import { type ReactNode, useMemo } from 'react';
import {
  CompanyColumn,
  DescriptionColumn,
  ReferenceColumn
} from '../../components/tables/ColumnRenderers';
import ParametricDataTable from '../general/ParametricDataTable';
import PurchaseOrderFilters from './PurchaseOrderFilters';

export default function PurchaseOrderParametricTable({
  queryParams
}: Readonly<{
  queryParams?: Record<string, any>;
}>): ReactNode {
  const customColumns: TableColumn[] = useMemo(() => {
    return [
      ReferenceColumn({
        switchable: false
      }),
      {
        accessor: 'supplier__name',
        title: t`Supplier`,
        sortable: true,
        render: (record: any) => (
          <CompanyColumn company={record.supplier_detail} />
        )
      },
      DescriptionColumn({})
    ];
  }, []);

  const customFilters: TableFilter[] = useMemo(() => {
    return PurchaseOrderFilters({ includeDateFilters: true });
  }, []);

  return (
    <ParametricDataTable
      modelType={ModelType.purchaseorder}
      endpoint={ApiEndpoints.purchase_order_list}
      customColumns={customColumns}
      customFilters={customFilters}
      queryParams={{
        ...queryParams,
        supplier_detail: true
      }}
    />
  );
}
