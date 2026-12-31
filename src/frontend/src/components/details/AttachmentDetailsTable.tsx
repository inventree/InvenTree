import { StylishText } from '@lib/components/StylishText';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import type { ModelType } from '@lib/enums/ModelType';
import { apiUrl } from '@lib/functions/Api';
import { t } from '@lingui/core/macro';
import { DataList, Paper, Stack, Text } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { useApi } from '../../contexts/ApiContext';
import { useAttachmentViewer } from '../files/AttachmentViewer';

/**
 * Read-only table of the attachments linked to a particular model instance,
 * for display on a "details" panel.
 *
 * Nothing is rendered if there are no attachments to display.
 */
export function AttachmentDetailsTable({
  model_type,
  model_id
}: Readonly<{
  model_type: ModelType;
  model_id: number;
}>) {
  const api = useApi();
  const viewer = useAttachmentViewer({ model_type, model_id });

  const { data: attachments = [] } = useQuery<any[]>({
    queryKey: ['attachment-details', model_type, model_id],
    enabled: !!model_id && !!model_type,
    queryFn: () =>
      api
        .get(apiUrl(ApiEndpoints.attachment_list), {
          params: { model_type, model_id, limit: 100 }
        })
        .then((res) => res.data?.results ?? [])
  });

  if (!attachments.length) {
    return null;
  }

  return (
    <>
      {viewer.modal}
      <Paper
        p='xs'
        withBorder
        aria-label='attachment-details'
        style={{ overflowX: 'hidden', width: '100%', minWidth: 200 }}
      >
        <Stack gap='xs'>
          <StylishText size='lg'>{t`Attachments`}</StylishText>
          <DataList size='sm' gap={6} withDivider px='xs'>
            {attachments.map((attachment: any) => (
              <DataList.Item
                key={attachment.pk}
                style={{ alignItems: 'flex-start' }}
              >
                <DataList.ItemLabel style={{ flex: '0 0 50%', minWidth: 0 }}>
                  {viewer.renderLink(attachment)}
                </DataList.ItemLabel>
                <DataList.ItemValue style={{ flex: 1, minWidth: 0 }}>
                  <Text size='sm' style={{ overflowWrap: 'anywhere' }}>
                    {attachment.comment}
                  </Text>
                </DataList.ItemValue>
              </DataList.Item>
            ))}
          </DataList>
        </Stack>
      </Paper>
    </>
  );
}
