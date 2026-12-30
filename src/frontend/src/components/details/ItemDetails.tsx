import { Paper, SimpleGrid } from '@mantine/core';
import type React from 'react';
import { useMemo } from 'react';

import { DetailsTable, type DetailsTableProps } from './Details';

export type { DetailsTableProps };

/**
 * Grid layout for the details of a single item
 *
 * @param children - Content to display before the tables
 * @param tables - Tables of item details (tables without visible fields are skipped)
 * @param extra - Additional content to display after the tables
 */
export function ItemDetailsGrid({
  children,
  tables,
  extra
}: React.PropsWithChildren<{
  tables?: DetailsTableProps[];
  extra?: React.ReactNode;
}>) {
  const visibleTables = useMemo(
    () => tables?.filter((t) => t.fields.some((f) => !f.hidden)) ?? [],
    [tables]
  );

  return (
    <Paper p='xs'>
      <SimpleGrid
        cols={{ base: 1, '900px': 2 }}
        type='container'
        spacing='xs'
        verticalSpacing='xs'
      >
        {children}
        {visibleTables.map((props) => (
          <DetailsTable
            key={props.fields.map((field) => field.name).join(',')}
            {...props}
          />
        ))}
        {extra}
      </SimpleGrid>
    </Paper>
  );
}
