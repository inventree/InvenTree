import { t } from '@lingui/core/macro';
import { Accordion, Alert, Stack, Text } from '@mantine/core';
import { IconInfoCircle } from '@tabler/icons-react';
import { lazy } from 'react';

import { StylishText } from '@lib/components/StylishText';
import { GlobalSettingList } from '../../../../components/settings/SettingList';
import { Loadable } from '../../../../functions/loading';
import { useGlobalSettingsState } from '../../../../states/SettingsStates';

const WebhookEndpointTable = Loadable(
  lazy(() => import('../../../../tables/settings/WebhookEndpointTable'))
);

const WebhookMessageTable = Loadable(
  lazy(() => import('../../../../tables/settings/WebhookMessageTable'))
);

export const WEBHOOK_SETTINGS_KEYS = [
  'ENABLE_PLUGINS_WEBHOOK',
  'WEBHOOK_RETENTION_DAYS',
  'WEBHOOK_MAX_BODY_SIZE',
  'WEBHOOK_THROTTLE_RATE'
];

export default function WebhookManagementPanel() {
  const globalSettings = useGlobalSettingsState();

  return (
    <Stack gap='xs'>
      {!globalSettings.isSet('ENABLE_PLUGINS_WEBHOOK') && (
        <Alert
          color='yellow'
          icon={<IconInfoCircle />}
          title={t`Webhooks are disabled`}
        >
          <Text size='sm'>
            {t`Plugin webhooks are disabled. Incoming messages are rejected until the "Enable webhook integration" setting is enabled.`}
          </Text>
        </Alert>
      )}
      <Accordion multiple defaultValue={['endpoints']}>
        <Accordion.Item value='endpoints'>
          <Accordion.Control>
            <StylishText size='lg'>{t`Webhook Endpoints`}</StylishText>
          </Accordion.Control>
          <Accordion.Panel>
            <WebhookEndpointTable />
          </Accordion.Panel>
        </Accordion.Item>
        <Accordion.Item value='messages'>
          <Accordion.Control>
            <StylishText size='lg'>{t`Webhook Messages`}</StylishText>
          </Accordion.Control>
          <Accordion.Panel>
            <WebhookMessageTable />
          </Accordion.Panel>
        </Accordion.Item>
        <Accordion.Item value='settings'>
          <Accordion.Control>
            <StylishText size='lg'>{t`Webhook Settings`}</StylishText>
          </Accordion.Control>
          <Accordion.Panel>
            <GlobalSettingList keys={WEBHOOK_SETTINGS_KEYS} />
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Stack>
  );
}
