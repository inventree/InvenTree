import { StylishText } from '@lib/components/StylishText';
import { t } from '@lingui/core/macro';
import { Paper, Stack } from '@mantine/core';

import type { DetailsField } from '../../components/details/Details';
import { ItemDetailsGrid } from '../../components/details/ItemDetails';
import { RoleTable, type RuleSet } from '../../components/items/RoleTable';

/**
 * Details panel for a single group.
 *
 * Used on the group detail page, and in the group preview drawer.
 */
export function GroupDetailsPanel({ instance }: Readonly<{ instance: any }>) {
  const roles: RuleSet[] = instance?.roles ?? [];

  const tl: DetailsField[] = [
    {
      type: 'text',
      name: 'name',
      label: t`Group Name`,
      copy: true
    }
  ];

  return (
    <ItemDetailsGrid
      tables={[{ fields: tl, item: instance, title: t`Group Details` }]}
    >
      <Paper p='xs' withBorder>
        <Stack gap='xs'>
          <StylishText size='lg'>{t`Group Roles`}</StylishText>
          <RoleTable roles={roles} />
        </Stack>
      </Paper>
    </ItemDetailsGrid>
  );
}
