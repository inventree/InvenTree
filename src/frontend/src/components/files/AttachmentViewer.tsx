import type { ModelType } from '@lib/enums/ModelType';
import { type ReactNode, useCallback } from 'react';
import { fileNameFromUrl, generateUrl } from '../../functions/urls';
import { AttachmentLink } from '../items/AttachmentLink';
import type { FileViewerFile } from '../plugins/PluginUIFeatureTypes';
import { useFileViewerModal } from './FileViewer';
import { fileExtension } from './helpers';

/**
 * Hook for previewing the attachments linked to a particular model instance.
 *
 * The returned 'modal' must be rendered by the calling component.
 */
export function useAttachmentViewer({
  model_type,
  model_id
}: Readonly<{
  model_type: ModelType;
  model_id: number;
}>) {
  const { open, hasViewer, modal } = useFileViewerModal();

  const recordFile = useCallback(
    (record: any): FileViewerFile | null => {
      if (!record?.attachment) return null;

      const filename = record.filename || fileNameFromUrl(record.attachment);

      return {
        url: generateUrl(record.attachment),
        filename: filename,
        extension: fileExtension(filename),
        size: record.file_size ?? undefined,
        modelType: model_type,
        modelId: model_id
      };
    },
    [model_type, model_id]
  );

  const viewRecord = useCallback(
    (record: any) => {
      const file = recordFile(record);
      if (file) open(file);
    },
    [recordFile, open]
  );

  const canView = useCallback(
    (record: any) => {
      const file = recordFile(record);
      return !!file && hasViewer(file);
    },
    [recordFile, hasViewer]
  );

  // Render a link to the attached file (or external URL)
  const renderLink = useCallback(
    (record: any): ReactNode => {
      if (record.attachment) {
        return (
          <AttachmentLink
            thumbnail={record.thumbnail}
            attachment={record.attachment}
            onView={canView(record) ? () => viewRecord(record) : undefined}
          />
        );
      } else if (record.link) {
        return <AttachmentLink attachment={record.link} external />;
      } else {
        return '-';
      }
    },
    [canView, viewRecord]
  );

  return { modal, canView, viewRecord, renderLink };
}
