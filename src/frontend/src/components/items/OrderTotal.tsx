import { t } from '@lingui/core/macro';
import { Group, Text } from '@mantine/core';

import { formatCurrency } from '../../defaults/formatters';

export function OrderTotal({
  total,
  currency
}: {
  total: number | string | null | undefined;
  currency?: string;
}) {
  const label = t`Total Cost`;

  return (
    <Group gap='xs'>
      <Text size='sm' c='dimmed'>
        {label}
      </Text>
      <Text component='output' size='lg' fw={700} aria-label={label}>
        {formatCurrency(total, { currency }) ?? '-'}
      </Text>
    </Group>
  );
}
