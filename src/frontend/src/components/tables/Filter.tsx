import { t } from '@lingui/core/macro';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelType } from '@lib/enums/ModelType';
import { apiUrl } from '@lib/functions/Api';
import { isTrue } from '@lib/functions/Conversion';
import type { TableFilter, TableFilterChoice } from '@lib/types/Filters';
import {
  type StatusLookup,
  useGlobalStatusState
} from '../../states/GlobalStatusState';
import { useGlobalSettingsState } from '../../states/SettingsStates';
import type {
  StatusCodeInterface,
  StatusCodeListInterface
} from '../render/StatusRenderer';

// Determine the appropriate display label for a given filter, based on its name and the list of available filters
export function filterDisplayLabel(
  name: string,
  filters?: TableFilter[]
): string {
  const filter = filters?.find((f) => f.name === name);
  return filter?.label ?? name;
}

// Determine the appropriate display value for a filter, based on its type and value
// This is useful for recreating a display value if we only have a name:value pair
export function filterDisplayValue(
  name: string,
  value: any,
  filters?: TableFilter[]
) {
  const filterDef = filters?.find((f) => f.name === name);

  if (!filterDef) {
    return value;
  }

  if (!filterDef.type || filterDef.type == 'boolean') {
    return isTrue(value) ? t`Yes` : t`No`;
  }

  if (filterDef.type === 'choice' && filterDef.choices) {
    const choice = filterDef.choices.find((c) => c.value === value);
    return choice ? choice.label : value;
  }

  if (filterDef.type === 'choice' && filterDef.choiceFunction) {
    const choices = filterDef.choiceFunction();
    const choice = choices.find((c) => c.value === value);
    return choice ? choice.label : value;
  }

  // No obvious match - return the raw value
  return value;
}

/**
 * Return list of available filter options for a given filter
 * @param filter - TableFilter object
 * @returns - A list of TableFilterChoice objects
 */
export function getTableFilterOptions(
  filter: TableFilter
): TableFilterChoice[] {
  if (filter.choices) {
    return filter.choices;
  }

  if (filter.choiceFunction) {
    return filter.choiceFunction();
  }

  // Default fallback is a boolean filter
  return [
    { value: 'true', label: t`Yes` },
    { value: 'false', label: t`No` }
  ];
}

/*
 * Construct a table filter which allows filtering by status code
 */
export function StatusFilterOptions(
  model: ModelType | string
): () => TableFilterChoice[] {
  return () => {
    const statusCodeList: StatusLookup | undefined =
      useGlobalStatusState.getState().status;

    if (!statusCodeList) {
      return [];
    }

    const codes: StatusCodeListInterface | undefined = statusCodeList[model];

    if (codes) {
      return Object.keys(codes.values).map((key) => {
        const entry: StatusCodeInterface = codes.values[key];
        return {
          value: entry.key.toString(),
          label: entry.label?.toString() ?? entry.key.toString()
        };
      });
    }

    return [];
  };
}

// Define some commonly used filters

export function HasBatchCodeFilter(): TableFilter {
  return {
    name: 'has_batch',
    label: t`Has Batch Code`,
    description: t`Show items which have a batch code`
  };
}

export function BatchFilter(): TableFilter {
  return {
    name: 'batch',
    label: t`Batch Code`,
    description: t`Filter items by batch code`,
    type: 'text'
  };
}

export function InStockFilter(): TableFilter {
  return {
    name: 'in_stock',
    label: t`In Stock`,
    description: t`Show items which are in stock`
  };
}

export function IsSerializedFilter(): TableFilter {
  return {
    name: 'serialized',
    label: t`Is Serialized`,
    description: t`Show items which have a serial number`
  };
}

export function SerialFilter(): TableFilter {
  return {
    name: 'serial',
    label: t`Serial`,
    description: t`Filter items by serial number`,
    type: 'text'
  };
}

export function SerialLTEFilter(): TableFilter {
  return {
    name: 'serial_lte',
    label: t`Serial Below`,
    description: t`Show items with serial numbers less than or equal to a given value`,
    type: 'text'
  };
}

export function SerialGTEFilter(): TableFilter {
  return {
    name: 'serial_gte',
    label: t`Serial Above`,
    description: t`Show items with serial numbers greater than or equal to a given value`,
    type: 'text'
  };
}

export function AssignedToMeFilter(): TableFilter {
  return {
    name: 'assigned_to_me',
    type: 'boolean',
    label: t`Assigned to me`,
    description: t`Show orders assigned to me`
  };
}

export function OutstandingFilter(): TableFilter {
  return {
    name: 'outstanding',
    label: t`Outstanding`,
    description: t`Show outstanding items`
  };
}

export function OverdueFilter(): TableFilter {
  return {
    name: 'overdue',
    label: t`Overdue`,
    description: t`Show overdue items`
  };
}

export function MinDateFilter(): TableFilter {
  return {
    name: 'min_date',
    label: t`Minimum Date`,
    description: t`Show items after this date`,
    type: 'date'
  };
}

export function MaxDateFilter(): TableFilter {
  return {
    name: 'max_date',
    label: t`Maximum Date`,
    description: t`Show items before this date`,
    type: 'date'
  };
}

export function CreatedBeforeFilter(): TableFilter {
  return {
    name: 'created_before',
    label: t`Created Before`,
    description: t`Show items created before this date`,
    type: 'date'
  };
}

export function CreatedAfterFilter(): TableFilter {
  return {
    name: 'created_after',
    label: t`Created After`,
    description: t`Show items created after this date`,
    type: 'date'
  };
}

export function StartDateBeforeFilter(): TableFilter {
  return {
    name: 'start_date_before',
    label: t`Start Date Before`,
    description: t`Show items with a start date before this date`,
    type: 'date'
  };
}

export function StartDateAfterFilter(): TableFilter {
  return {
    name: 'start_date_after',
    label: t`Start Date After`,
    description: t`Show items with a start date after this date`,
    type: 'date'
  };
}

export function HasStartDateFilter(): TableFilter {
  return {
    name: 'has_start_date',
    type: 'boolean',
    label: t`Has Start Date`,
    description: t`Show items with a start date`
  };
}

export function HasTargetDateFilter(): TableFilter {
  return {
    name: 'has_target_date',
    type: 'boolean',
    label: t`Has Target Date`,
    description: t`Show items with a target date`
  };
}

export function TargetDateBeforeFilter(): TableFilter {
  return {
    name: 'target_date_before',
    label: t`Target Date Before`,
    description: t`Show items with a target date before this date`,
    type: 'date'
  };
}

export function TargetDateAfterFilter(): TableFilter {
  return {
    name: 'target_date_after',
    label: t`Target Date After`,
    description: t`Show items with a target date after this date`,
    type: 'date'
  };
}

export function CompletedBeforeFilter(): TableFilter {
  return {
    name: 'completed_before',
    label: t`Completed Before`,
    description: t`Show items completed before this date`,
    type: 'date'
  };
}

export function CompletedAfterFilter(): TableFilter {
  return {
    name: 'completed_after',
    label: t`Completed After`,
    description: t`Show items completed after this date`,
    type: 'date'
  };
}

export function UpdatedAfterFilter(): TableFilter {
  return {
    name: 'updated_after',
    label: t`Updated After`,
    description: t`Show items updated after this date`,
    type: 'date'
  };
}

export function UpdatedBeforeFilter(): TableFilter {
  return {
    name: 'updated_before',
    label: t`Updated Before`,
    description: t`Show items updated before this date`,
    type: 'date'
  };
}

export function HasProjectCodeFilter({
  description
}: { description?: string } = {}): TableFilter {
  const globalSettings = useGlobalSettingsState.getState();
  const enabled = globalSettings.isSet('PROJECT_CODES_ENABLED', true);

  return {
    name: 'has_project_code',
    type: 'boolean',
    label: t`Has Project Code`,
    description: description ?? t`Show orders with an assigned project code`,
    active: enabled
  };
}

export function IncludeVariantsFilter(): TableFilter {
  return {
    name: 'include_variants',
    type: 'boolean',
    label: t`Include Variants`,
    description: t`Include results for part variants`
  };
}

export function OrderStatusFilter({
  model
}: { model: ModelType }): TableFilter {
  return {
    name: 'status',
    label: t`Status`,
    description: t`Filter by order status`,
    choiceFunction: StatusFilterOptions(model)
  };
}

export function ProjectCodeFilter(): TableFilter {
  const globalSettings = useGlobalSettingsState.getState();
  const enabled = globalSettings.isSet('PROJECT_CODES_ENABLED', true);

  return {
    name: 'project_code',
    label: t`Project Code`,
    description: t`Filter by project code`,
    active: enabled,
    type: 'api',
    apiUrl: apiUrl(ApiEndpoints.project_code_list),
    model: ModelType.projectcode,
    modelRenderer: (instance) => instance.code
  };
}

export function OwnerFilter({
  name,
  label,
  description,
  apiFilter
}: {
  name: string;
  label: string;
  description: string;
  apiFilter?: Record<string, any>;
}): TableFilter {
  return {
    name: name,
    label: label,
    description: description,
    type: 'api',
    apiUrl: apiUrl(ApiEndpoints.owner_list),
    apiFilter: { is_active: true, ...apiFilter },
    model: ModelType.owner,
    modelRenderer: (instance: any) => instance.name
  };
}

export function ResponsibleFilter(): TableFilter {
  return OwnerFilter({
    name: 'assigned_to',
    label: t`Responsible`,
    description: t`Filter by responsible owner`
  });
}

/**
 * Filter by the (effective) owner of a stock item or location
 */
export function StockOwnerFilter(): TableFilter {
  return OwnerFilter({
    name: 'owner',
    label: t`Owner`,
    description: t`Filter by owner (including owners inherited from the location)`
  });
}

/**
 * Filter by stock items or locations owned by the current user (or their groups)
 */
export function OwnedByMeFilter(): TableFilter {
  return {
    name: 'owned_by_me',
    label: t`Owned By Me`,
    description: t`Show items owned by me or my groups`
  };
}

export function TagsFilter({
  modelType
}: {
  modelType?: ModelType;
}): TableFilter {
  return {
    name: 'tag_name',
    label: t`Tags`,
    description: t`Filter by tags`,
    placeholder: t`Select tags`,
    type: 'api',
    multi: true,
    apiUrl: apiUrl(ApiEndpoints.tag_list),
    model: ModelType.tag,
    modelRenderer: (instance: any) => instance.name,
    apiFilter: modelType ? { model_type: modelType } : undefined,
    transform: (item: any) => ({
      value: item.name.toString(),
      label: item.name.toString()
    })
  };
}

export function UserFilter({
  name,
  label,
  description,
  apiFilter
}: {
  name?: string;
  label?: string;
  description?: string;
  apiFilter?: Record<string, any>;
}): TableFilter {
  return {
    name: name ?? 'user',
    label: label ?? t`User`,
    description: description ?? t`Filter by user`,
    type: 'api',
    apiUrl: apiUrl(ApiEndpoints.user_list),
    apiFilter: { is_active: true, ...apiFilter },
    model: ModelType.user,
    modelRenderer: (instance: any) => instance.username
  };
}

export function ManufacturerFilter(): TableFilter {
  return {
    name: 'manufacturer',
    label: t`Manufacturer`,
    description: t`Filter by manufacturer`,
    type: 'api',
    apiUrl: apiUrl(ApiEndpoints.company_list),
    model: ModelType.company,
    modelRenderer: (instance: any) => instance.name,
    apiFilter: { is_manufacturer: true }
  };
}

export function SupplierFilter(): TableFilter {
  return {
    name: 'supplier',
    label: t`Supplier`,
    description: t`Filter by supplier`,
    type: 'api',
    apiUrl: apiUrl(ApiEndpoints.company_list),
    model: ModelType.company,
    modelRenderer: (instance: any) => instance.name,
    apiFilter: { is_supplier: true }
  };
}

export function CreatedByFilter(): TableFilter {
  return UserFilter({
    name: 'created_by',
    label: t`Created By`,
    description: t`Filter by user who created the order`
  });
}

export function IssuedByFilter(): TableFilter {
  return UserFilter({
    name: 'issued_by',
    label: t`Issued By`,
    description: t`Filter by user who issued the order`
  });
}

export function PartCategoryFilter(): TableFilter {
  return {
    name: 'category',
    label: t`Part Category`,
    description: t`Filter by part category`,
    apiUrl: apiUrl(ApiEndpoints.category_list),
    model: ModelType.partcategory,
    modelRenderer: (instance: any) => instance.name
  };
}

export function StockLocationFilter(): TableFilter {
  return {
    name: 'location',
    label: t`Location`,
    description: t`Filter by stock location`,
    apiUrl: apiUrl(ApiEndpoints.stock_location_list),
    model: ModelType.stocklocation,
    modelRenderer: (instance: any) => instance.name
  };
}
