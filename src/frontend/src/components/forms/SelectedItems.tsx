import { t } from '@lingui/core/macro';
import { Alert, Group, List, Text } from '@mantine/core';
import { IconCircleCheck, IconInfoCircle } from '@tabler/icons-react';

/**
 * Helper functions and components for forms which operate on multiple selected items.
 *
 * Selected items should not be silently dropped from a form - instead:
 * - Items which need no further action are retained, and marked as complete
 * - Items which cannot be processed are excluded, with a notice displayed to the user
 */

/**
 * A rule for excluding selected items from a form
 *
 * @param reason - Description of the items which are excluded by this rule
 * @param exclude - Function which returns true if the provided item should be excluded
 */
export type ItemExclusionRule = {
  reason: string;
  exclude: (item: any) => boolean;
};

export type ExcludedItems = {
  reason: string;
  count: number;
};

/**
 * Split a list of selected items into those which are valid for a form,
 * and a summary of those which are not.
 *
 * Each excluded item is only counted against the first rule which it matches.
 */
export function excludeItems(
  items: any[],
  rules: ItemExclusionRule[]
): { validItems: any[]; excluded: ExcludedItems[] } {
  const counts = rules.map(() => 0);

  const validItems = items.filter((item) => {
    const idx = rules.findIndex((rule) => rule.exclude(item));

    if (idx >= 0) {
      counts[idx] += 1;
    }

    return idx < 0;
  });

  const excluded = rules
    .map((rule, idx) => ({ reason: rule.reason, count: counts[idx] }))
    .filter((entry) => entry.count > 0);

  return { validItems, excluded };
}

/**
 * Notify the user that some of the selected items are not included in the form.
 * Renders nothing if no items have been excluded.
 */
export function ExcludedItemsAlert({
  excluded
}: Readonly<{ excluded: ExcludedItems[] }>) {
  if (excluded.length === 0) {
    return null;
  }

  return (
    <Alert color='yellow' icon={<IconInfoCircle />} title={t`Excluded Items`}>
      <Text size='sm'>
        {t`Some of the selected items cannot be processed, and are not included:`}
      </Text>
      <List size='sm'>
        {excluded.map(({ reason, count }) => (
          <List.Item key={reason}>
            {reason}: {count}
          </List.Item>
        ))}
      </List>
    </Alert>
  );
}

/**
 * Label to indicate that a line item is complete, and requires no further action
 */
export function LineCompleteLabel({ label }: Readonly<{ label: string }>) {
  return (
    <Group gap='xs' wrap='nowrap'>
      <IconCircleCheck size={16} color='green' />
      <Text size='sm' style={{ fontStyle: 'italic' }}>
        {label}
      </Text>
    </Group>
  );
}

/**
 * Notify the user that some of the selected lines are already fully allocated.
 */
export function FullyAllocatedAlert() {
  return (
    <Alert
      color='green'
      icon={<IconCircleCheck />}
      title={t`Fully Allocated Lines`}
    >
      {t`Some of the selected lines do not require any further allocation. Lines with a quantity of zero will be skipped - enter a quantity to allocate additional stock.`}
    </Alert>
  );
}

/**
 * Returns true if a table field row has no quantity to process.
 * Intended for use as the 'skipRow' callback for a table field.
 *
 * Note: An empty quantity is not skipped, so that it is reported as an error.
 */
export function hasZeroQuantity(row: any): boolean {
  return typeof row.quantity === 'number' && row.quantity <= 0;
}
