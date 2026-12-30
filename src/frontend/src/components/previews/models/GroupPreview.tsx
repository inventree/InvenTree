import type { PreviewType } from '@lib/types/Preview';
import { t } from '@lingui/core/macro';
import { GroupDetailsPanel } from '../../../pages/core/GroupDetailsPanel';

export function GroupPreviewComponent({
  instance,
  modelId
}: Readonly<{
  instance: any;
  modelId: number;
}>): PreviewType {
  return {
    title: `${t`Group`} - ${instance?.name ?? `#${modelId}`}`,
    preview: <GroupDetailsPanel instance={instance} />
  };
}
