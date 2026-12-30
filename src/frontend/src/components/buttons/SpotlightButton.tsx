import { t } from '@lingui/core/macro';
import { ActionIcon, Tooltip } from '@mantine/core';
import { IconCommand } from '@tabler/icons-react';

import { useLocalLibState } from '@lib/states/LocalLibState';
import { firstSpotlight, searchShortcutKey } from '../nav/spotlightStore';

/**
 * A button which opens the quick command modal
 */
export function SpotlightButton({
  hotkey = false
}: Readonly<{ hotkey?: boolean }>) {
  if (hotkey) {
    useLocalLibState
      .getState()
      .addHotkeys([[searchShortcutKey, t`Open spotlight`]]);
  }
  return (
    <Tooltip position='bottom-end' label={t`Open spotlight`}>
      <ActionIcon
        onClick={() => firstSpotlight.open()}
        variant='transparent'
        aria-label='open-spotlight'
        id='tip-ftu-cmd'
      >
        <IconCommand />
      </ActionIcon>
    </Tooltip>
  );
}
