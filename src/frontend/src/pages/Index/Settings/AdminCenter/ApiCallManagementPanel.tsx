import { t } from '@lingui/core/macro';
import { Accordion, Alert, Stack, Text } from '@mantine/core';
import { IconInfoCircle } from '@tabler/icons-react';
import { lazy } from 'react';

import { StylishText } from '@lib/components/StylishText';
import { GlobalSettingList } from '../../../../components/settings/SettingList';
import { Loadable } from '../../../../functions/loading';
import { useGlobalSettingsState } from '../../../../states/SettingsStates';

const ApiCallTable = Loadable(
  lazy(() => import('../../../../tables/settings/ApiCallTable'))
);

export const API_CALL_SETTINGS_KEYS = [
  'API_CALL_LOGGING',
  'API_CALL_BODY_LOGGING',
  'API_CALL_MAX_BODY_SIZE',
  'API_CALL_RETENTION_DAYS',
  'API_CALL_ERROR_THRESHOLD',
  'API_CALL_RATE_LIMIT'
];

export default function ApiCallManagementPanel() {
  const globalSettings = useGlobalSettingsState();

  return (
    <Stack gap='xs'>
      {!globalSettings.isSet('API_CALL_LOGGING', true) && (
        <Alert
          color='yellow'
          icon={<IconInfoCircle />}
          title={t`API call recording is disabled`}
        >
          <Text size='sm'>
            {t`Calls made by plugins to external APIs are not recorded while the "Record API Calls" setting is disabled.`}
          </Text>
        </Alert>
      )}
      <Accordion multiple defaultValue={['calls']}>
        <Accordion.Item value='calls'>
          <Accordion.Control>
            <StylishText size='lg'>{t`API Calls`}</StylishText>
          </Accordion.Control>
          <Accordion.Panel>
            <ApiCallTable />
          </Accordion.Panel>
        </Accordion.Item>
        <Accordion.Item value='settings'>
          <Accordion.Control>
            <StylishText size='lg'>{t`API Call Settings`}</StylishText>
          </Accordion.Control>
          <Accordion.Panel>
            <GlobalSettingList keys={API_CALL_SETTINGS_KEYS} />
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Stack>
  );
}
