/**
 * Common rendering functions for table column data.
 */
import { t } from '@lingui/core/macro';
import { Badge, Center, Group, Skeleton, Text, Tooltip } from '@mantine/core';
import { IconBell, IconExclamationCircle, IconLock } from '@tabler/icons-react';

import { ProgressBar } from '@lib/components/ProgressBar';
import { YesNoButton } from '@lib/components/YesNoButton';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import type { ModelType } from '@lib/enums/ModelType';
import { apiUrl } from '@lib/functions/Api';
import { resolveItem } from '@lib/functions/Conversion';
import { renderLink } from '@lib/functions/Links';
import type { TableColumn, TableColumnProps } from '@lib/types/Tables';
import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { useApi } from '../../contexts/ApiContext';
import {
  formatCurrency,
  formatDate,
  formatDecimal
} from '../../defaults/formatters';
import {
  useGlobalSettingsState,
  useUserSettingsState
} from '../../states/SettingsStates';
import { Thumbnail } from '../images/Thumbnail';
import { TableStatusRenderer } from '../render/StatusRenderer';
import { RenderOwner } from '../render/User';
import { ProjectCodeHoverCard, TableHoverCard } from './TableHoverCard';

export type PartColumnProps = TableColumnProps & {
  part?: string;
  full_name?: boolean;
};

// Extract rendering function for Part column
export function RenderPartColumn({
  part,
  full_name
}: Readonly<{
  part: any;
  full_name?: boolean;
}>) {
  const globalSettings = useGlobalSettingsState.getState();

  if (!part) {
    return <Skeleton />;
  }

  return (
    <Group justify='space-between' wrap='nowrap'>
      <Thumbnail
        src={part?.thumbnail ?? part?.image}
        text={full_name ? part?.full_name : part?.name}
        hover
      />
      <Group justify='flex-end' wrap='nowrap' gap='xs'>
        {part?.active == false && (
          <Tooltip label={t`Part is not active`}>
            <IconExclamationCircle color='red' size={16} />
          </Tooltip>
        )}
        {globalSettings.isSet('PART_ENABLE_LOCKING') && part?.locked && (
          <Tooltip label={t`Part is Locked`}>
            <IconLock size={16} />
          </Tooltip>
        )}
        {part?.starred && (
          <Tooltip label={t`You are subscribed to notifications for this part`}>
            <IconBell size={16} color='green' />
          </Tooltip>
        )}
      </Group>
    </Group>
  );
}

// Render a Part instance within a table
export function PartColumn(props: PartColumnProps): TableColumn {
  return {
    accessor: 'part',
    title: t`Part`,
    sortable: true,
    switchable: false,
    minWidth: '175px',
    copyable: (record: any) => {
      const part = resolveItem(
        record,
        props.part ?? props.accessor ?? 'part_detail'
      );
      return part?.full_name ?? part?.name ?? '';
    },
    render: (record: any) => {
      const part = resolveItem(
        record,
        props.part ?? props.accessor ?? 'part_detail'
      );

      return RenderPartColumn({
        part: part,
        full_name: props.full_name ?? false
      });
    },
    ...props
  };
}

export function IPNColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'part_detail.IPN',
    sortable: true,
    ordering: 'IPN',
    switchable: true,
    title: t`IPN`,
    copyable: true,
    filter: 'has_ipn',
    ...props
  };
}

export function RevisionColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'part_detail.revision',
    sortable: true,
    switchable: true,
    title: t`Revision`,
    copyable: true,
    defaultVisible: false,
    ...props
  };
}

export type StockColumnProps = TableColumnProps & {
  nullMessage?: string | ReactNode;
};

// Render a StockItem instance within a table
export function StockColumn(props: Readonly<StockColumnProps>): TableColumn {
  return {
    title: t`Stock Item`,
    ...props,
    ordering: props.ordering || 'stock',
    accessor: props.accessor || 'stock',
    render: (record: any) => {
      const stock_item =
        resolveItem(record, props.accessor ?? 'stock_item_detail') ?? {};
      const part = stock_item.part_detail ?? {};

      const quantity = stock_item.quantity ?? 0;
      const allocated = stock_item.allocated ?? 0;
      const available = quantity - allocated;

      const extra: ReactNode[] = [];
      let color = undefined;
      let text = formatDecimal(quantity);

      // Handle case where stock item detail is not provided
      if (!stock_item?.pk) {
        return props.nullMessage ?? '-';
      }

      // Override with serial number if available
      if (stock_item.serial && quantity == 1) {
        text = `# ${stock_item.serial}`;
      }

      if (stock_item.is_building) {
        color = 'blue';
        extra.push(
          <Text
            key='production'
            size='sm'
          >{t`This stock item is in production`}</Text>
        );
      } else if (stock_item.sales_order) {
        extra.push(
          <Text
            key='sales-order'
            size='sm'
          >{t`This stock item has been assigned to a sales order`}</Text>
        );
      } else if (stock_item.customer) {
        extra.push(
          <Text
            key='customer'
            size='sm'
          >{t`This stock item has been assigned to a customer`}</Text>
        );
      } else if (stock_item.belongs_to) {
        extra.push(
          <Text
            key='belongs-to'
            size='sm'
          >{t`This stock item is installed in another stock item`}</Text>
        );
      } else if (stock_item.consumed_by) {
        extra.push(
          <Text
            key='consumed-by'
            size='sm'
          >{t`This stock item has been consumed by a build order`}</Text>
        );
      } else if (stock_item.consumed_by_repair) {
        extra.push(
          <Text
            key='consumed-by-repair'
            size='sm'
          >{t`This stock item has been consumed by a repair order`}</Text>
        );
      } else if (!stock_item.in_stock) {
        extra.push(
          <Text
            key='unavailable'
            size='sm'
          >{t`This stock item is unavailable`}</Text>
        );
      }

      if (stock_item.expired) {
        extra.push(
          <Text key='expired' size='sm'>{t`This stock item has expired`}</Text>
        );
      } else if (stock_item.stale) {
        extra.push(
          <Text key='stale' size='sm'>{t`This stock item is stale`}</Text>
        );
      }

      if (stock_item.in_stock) {
        if (allocated > 0) {
          if (allocated > quantity) {
            color = 'red';
            extra.push(
              <Text
                key='over-allocated'
                size='sm'
              >{t`This stock item is over-allocated`}</Text>
            );
          } else if (allocated == quantity) {
            color = 'orange';
            extra.push(
              <Text
                key='fully-allocated'
                size='sm'
              >{t`This stock item is fully allocated`}</Text>
            );
          } else {
            extra.push(
              <Text
                key='partially-allocated'
                size='sm'
              >{t`This stock item is partially allocated`}</Text>
            );
          }
        }

        if (available != quantity) {
          if (available > 0) {
            extra.push(
              <Text key='available' size='sm' c='orange'>
                {`${t`Available`}: ${formatDecimal(available)}`}
              </Text>
            );
          } else {
            extra.push(
              <Text
                key='no-stock'
                size='sm'
                c='red'
              >{t`No stock available`}</Text>
            );
          }
        }

        if (quantity <= 0) {
          extra.push(
            <Text
              key='depleted'
              size='sm'
            >{t`This stock item has been depleted`}</Text>
          );
        }
      }

      if (!stock_item.in_stock) {
        color = 'red';
      }

      return (
        <TableHoverCard
          value={
            <Group gap='xs' justify='left' wrap='nowrap'>
              <Text>{text}</Text>
              {part.units && <Text size='xs'>[{part.units}]</Text>}
            </Group>
          }
          title={t`Stock Information`}
          extra={extra}
          iconColor={color}
        />
      );
    }
  };
}

export function CompanyColumn({
  company
}: Readonly<{
  company: any;
}>) {
  return company ? (
    <Group gap='xs' wrap='nowrap'>
      <Thumbnail
        src={company.thumbnail ?? company.image ?? ''}
        alt={company.name}
        size={24}
        hover
      />
      <Text>{company.name}</Text>
    </Group>
  ) : (
    <Skeleton />
  );
}

/**
 * Return a column which displays a tree path for a given record.
 */
export function PathColumn(props: Readonly<TableColumnProps>): TableColumn {
  return {
    ...props,
    accessor: props.accessor ?? 'path',
    render: (record: any) => {
      const instance = resolveItem(record, props.accessor ?? '');

      if (!instance?.name) {
        return '-';
      }

      const name = instance.name ?? '';
      const pathstring = instance.pathstring || name;

      if (name == pathstring) {
        return <Text size='sm'>{name}</Text>;
      }

      return (
        <TableHoverCard
          value={<Text size='sm'>{instance.name}</Text>}
          icon='sitemap'
          title={props.title?.toLocaleString() ?? t`Path`}
          extra={[<Text size='sm'>{instance.pathstring}</Text>]}
        />
      );
    }
  };
}

export function PathColumnPlainText(
  props: Readonly<TableColumnProps>
): TableColumn {
  return {
    ...props,
    accessor: props.accessor ?? 'path',
    render: (record: any) => {
      const instance = resolveItem(record, props.accessor ?? '');

      if (!instance?.pathstring) {
        return '-';
      }

      return <Text>{instance.pathstring}</Text>;
    }
  };
}

export function LocationColumn(props: TableColumnProps): TableColumn {
  const userSettings = useUserSettingsState.getState();
  const enabled = userSettings.isSet('SHOW_FULL_LOCATION_IN_TABLES', false);
  if (enabled) {
    return PathColumnPlainText({
      accessor: 'location',
      title: t`Location`,
      sortable: true,
      ordering: 'location',
      minWidth: '150px',
      ...props
    });
  } else {
    return PathColumn({
      accessor: 'location',
      title: t`Location`,
      sortable: true,
      ordering: 'location',
      minWidth: '125px',
      ...props
    });
  }
}

export function DefaultLocationColumn(props: TableColumnProps): TableColumn {
  const userSettings = useUserSettingsState.getState();
  const enabled = userSettings.isSet('SHOW_FULL_LOCATION_IN_TABLES', false);
  if (enabled) {
    return PathColumnPlainText({
      accessor: 'default_location',
      title: t`Default Location`,
      sortable: true,
      defaultVisible: false,
      ordering: 'default_location',
      ...props
    });
  } else {
    return PathColumn({
      accessor: 'default_location',
      title: t`Default Location`,
      sortable: true,
      defaultVisible: false,
      ordering: 'default_location',
      ...props
    });
  }
}

export function CategoryColumn(props: TableColumnProps): TableColumn {
  const userSettings = useUserSettingsState.getState();
  const enabled = userSettings.isSet('SHOW_FULL_CATEGORY_IN_TABLES', false);
  if (enabled) {
    return PathColumnPlainText({
      accessor: 'category',
      title: t`Category`,
      sortable: true,
      ordering: 'category',
      minWidth: '150px',
      ...props
    });
  } else {
    return PathColumn({
      accessor: 'category',
      title: t`Category`,
      sortable: true,
      ordering: 'category',
      minWidth: '125px',
      ...props
    });
  }
}

export function BooleanColumn(props: Readonly<TableColumn>): TableColumn {
  return {
    sortable: true,
    switchable: true,
    minWidth: '75px',
    filter: props.filter ?? props.accessor,
    render: (record: any) => (
      <Center>
        <YesNoButton value={resolveItem(record, props.accessor ?? '')} />
      </Center>
    ),
    ...props
  };
}

export function DecimalColumn(props: TableColumn): TableColumn {
  return {
    render: (record: any) => {
      const value = resolveItem(record, props.accessor ?? '');
      return formatDecimal(value);
    },
    ...props
  };
}

export function PercentageColumn(props: TableColumn): TableColumn {
  return {
    sortable: true,
    render: (record: any) => {
      const value = resolveItem(record, props.accessor ?? '');

      if (value == null || value === 0) {
        return '-';
      }

      return `${formatDecimal(value)}%`;
    },
    ...props
  };
}

export function DescriptionColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'description',
    title: t`Description`,
    sortable: false,
    switchable: true,
    minWidth: '200px',
    copyable: true,
    ...props
  };
}

export function LinkColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'link',
    sortable: false,
    defaultVisible: false,
    copyable: true,
    copyAccessor: props.accessor ?? 'link',
    render: (record: any) =>
      renderLink(resolveItem(record, props.accessor ?? 'link')),
    ...props
  };
}

export function ReferenceColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'reference',
    title: t`Reference`,
    sortable: true,
    switchable: true,
    copyable: true,
    ...props
  };
}

export function NoteColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'note',
    sortable: false,
    title: t`Note`,
    render: (record: any) => record.note ?? record.notes,
    ...props
  };
}

export function LineItemsProgressColumn(
  props: Readonly<TableColumnProps>
): TableColumn {
  return {
    accessor: 'line_items',
    sortable: true,
    minWidth: 125,
    render: (record: any) => (
      <ProgressBar
        progressLabel={true}
        value={record.completed_lines}
        maximum={record.line_items}
      />
    ),
    ...props
  };
}

export function AllocatedLinesProgressColumn(
  props: Readonly<TableColumnProps>
): TableColumn {
  return {
    accessor: 'allocated_lines',
    sortable: true,
    title: t`Allocated Lines`,
    minWidth: 125,
    render: (record: any) => (
      <ProgressBar
        progressLabel={true}
        value={record.allocated_lines}
        maximum={record.line_items}
      />
    ),
    ...props
  };
}

export function ProjectCodeColumn(
  props: Readonly<TableColumnProps>
): TableColumn {
  const globalSettings = useGlobalSettingsState.getState();
  const enabled = globalSettings.isSet('PROJECT_CODES_ENABLED', true);

  return {
    accessor: 'project_code',
    ordering: 'project_code',
    sortable: true,
    title: t`Project Code`,
    hidden: !enabled,
    filter: 'project_code',
    render: (record: any) => {
      const project_code = resolveItem(
        record,
        props.accessor ?? 'project_code_detail'
      );
      return <ProjectCodeHoverCard projectCode={project_code} />;
    },
    ...props
  };
}

export type StatusColumnProps = TableColumnProps & {
  model: ModelType;
};

export function StatusColumn(props: StatusColumnProps): TableColumn {
  const accessor: string = props.accessor ?? 'status_custom_key';

  return {
    accessor: 'status',
    filter: 'status',
    sortable: true,
    switchable: true,
    minWidth: '50px',
    render: TableStatusRenderer(props.model, accessor),
    ...props
  };
}

export function UserColumn(props: Readonly<TableColumnProps>): TableColumn {
  return {
    accessor: 'user',
    title: t`User`,
    sortable: true,
    switchable: true,
    render: (record: any) => {
      const instance = resolveItem(record, props.accessor ?? 'user_detail');
      if (instance) {
        const extra: ReactNode[] = [
          <Text size='sm'>
            {instance.first_name} {instance.last_name}
          </Text>
        ];

        if (instance.is_active === false) {
          extra.push(
            <Badge autoContrast color='red' size='xs'>
              {t`Inactive`}
            </Badge>
          );
        }

        return (
          <TableHoverCard
            value={instance.username}
            title={t`User Information`}
            icon='user'
            extra={extra}
          />
        );
      } else {
        return '-';
      }
    },
    ...props
  };
}

export function CreatedByColumn(props: TableColumnProps): TableColumn {
  return UserColumn({
    accessor: 'created_by',
    ordering: 'created_by',
    title: t`Created By`,
    filter: 'created_by',
    ...props
  });
}

export function OwnerColumn(props: Readonly<TableColumnProps>): TableColumn {
  return {
    accessor: 'owner_detail',
    ordering: 'owner',
    title: t`Owner`,
    sortable: true,
    switchable: true,
    render: (record: any) => {
      const instance = resolveItem(record, props.accessor ?? 'owner_detail');

      if (instance) {
        return <RenderOwner instance={instance} />;
      } else {
        return '-';
      }
    },
    ...props
  };
}

/**
 * Render an Owner instance, given only its primary key.
 * Owner data is fetched from the server, and cached per owner,
 * so a table with many rows only fetches each distinct owner once.
 */
function OwnerByIdRenderer({
  pk,
  inherited
}: Readonly<{ pk: number; inherited?: string }>): ReactNode {
  const api = useApi();

  // Note: Query key matches the "owner" badge in the details panel, to share the cache
  const { data, isLoading } = useQuery({
    queryKey: ['badge', 'owner', pk],
    enabled: !!pk,
    staleTime: 5 * 60 * 1000, // 5 minutes
    queryFn: async () =>
      api.get(apiUrl(ApiEndpoints.owner_list, pk)).then((res) => res.data)
  });

  if (isLoading) {
    return <Skeleton height={12} radius='md' />;
  }

  if (!data) {
    return '-';
  }

  const owner = <RenderOwner instance={data} />;

  return inherited ? (
    <Tooltip label={inherited} position='left'>
      <Text size='sm' c='dimmed' component='div'>
        {owner}
      </Text>
    </Tooltip>
  ) : (
    owner
  );
}

/**
 * Display the "effective" owner of a stock item or stock location.
 * This is the owner of the item itself, or the owner inherited from the location.
 * Inherited owners are dimmed, with a tooltip.
 */
export function EffectiveOwnerColumn({
  inheritedLabel,
  ...props
}: TableColumnProps & { inheritedLabel: string }): TableColumn {
  return {
    accessor: 'effective_owner',
    title: t`Owner`,
    sortable: false,
    switchable: true,
    filter: ['owner', 'owned_by_me'],
    render: (record: any) => {
      if (!record.effective_owner) {
        return '-';
      }

      return (
        <OwnerByIdRenderer
          pk={record.effective_owner}
          inherited={record.owner ? undefined : inheritedLabel}
        />
      );
    },
    ...props
  };
}

export function ResponsibleColumn(props: TableColumnProps): TableColumn {
  return OwnerColumn({
    accessor: 'responsible_detail',
    ordering: 'responsible',
    title: t`Responsible`,
    filter: 'assigned_to',
    ...props
  });
}

export function DateColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'date',
    sortable: true,
    title: t`Date`,
    switchable: true,
    render: (record: any) =>
      formatDate(resolveItem(record, props.accessor ?? 'date'), {
        showTime: props.extra?.showTime
      }),
    copyable: true,
    ...props
  };
}

export function StartDateColumn(props: TableColumnProps): TableColumn {
  return DateColumn({
    accessor: 'start_date',
    title: t`Start Date`,
    filter: ['has_start_date', 'start_date_before', 'start_date_after'],
    ...props
  });
}

export function TargetDateColumn(props: TableColumnProps): TableColumn {
  return DateColumn({
    accessor: 'target_date',
    title: t`Target Date`,
    filter: ['has_target_date', 'target_date_before', 'target_date_after'],
    ...props
  });
}

export function CreationDateColumn(props: TableColumnProps): TableColumn {
  return DateColumn({
    accessor: 'creation_date',
    title: t`Creation Date`,
    filter: ['created_before', 'created_after'],
    ...props
  });
}

export function CompletionDateColumn(props: TableColumnProps): TableColumn {
  return DateColumn({
    accessor: 'completion_date',
    title: t`Completion Date`,
    filter: ['completed_before', 'completed_after'],
    ...props
  });
}

export function ShipmentDateColumn(props: TableColumnProps): TableColumn {
  return DateColumn({
    accessor: 'shipment_date',
    title: t`Shipment Date`,
    filter: ['shipment_date_before', 'shipment_date_after'],
    ...props
  });
}

export function UpdatedAtColumn(props: TableColumnProps): TableColumn {
  return DateColumn({
    accessor: 'updated_at',
    title: t`Updated`,
    defaultVisible: false,
    filter: ['updated_before', 'updated_after'],
    extra: { showTime: true },
    ...props
  });
}

export function CurrencyColumn({
  accessor,
  title,
  currency,
  currency_accessor,
  sortable
}: {
  accessor: string;
  title?: string;
  currency?: string;
  currency_accessor?: string;
  sortable?: boolean;
}): TableColumn {
  return {
    accessor: accessor,
    title: title ?? t`Currency`,
    sortable: sortable ?? true,
    render: (record: any) => {
      const currency_key = currency_accessor ?? `${accessor}_currency`;
      return formatCurrency(resolveItem(record, accessor), {
        currency: currency ?? resolveItem(record, currency_key)
      });
    }
  };
}

export function TotalPriceColumn(): TableColumn {
  return CurrencyColumn({
    accessor: 'total_price',
    title: t`Total Price`
  });
}

export function LineItemColumn(props: TableColumnProps): TableColumn {
  return {
    accessor: 'line',
    title: t`Line Item`,
    sortable: true,
    switchable: true,
    ...props
  };
}
