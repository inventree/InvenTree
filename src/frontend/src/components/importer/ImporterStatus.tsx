import { ModelType } from '@lib/enums/ModelType';
import { t } from '@lingui/core/macro';
import { Alert, Center, Loader, Stack } from '@mantine/core';
import { useInterval } from '@mantine/hooks';
import { IconProgress } from '@tabler/icons-react';
import { useMemo } from 'react';
import type { ImportSessionState } from '../../hooks/UseImportSession';
import { getStatusCodeLabel } from '../render/StatusRenderer';

export default function ImporterStatus({
  session,
  icon,
  title,
  description
}: Readonly<{
  session: ImportSessionState;
  icon?: React.ReactNode;
  title?: string;
  description?: string;
}>) {
  const statusText = useMemo(() => {
    return (
      getStatusCodeLabel(ModelType.importsession, session.status) ||
      t`Unknown Status`
    );
  }, [session.status]);

  // Periodically refresh the import session data
  const _interval = useInterval(
    () => {
      session.refreshSession();
    },
    5000,
    {
      autoInvoke: true
    }
  );

  return (
    <Stack gap='xs' align='center' justify='center'>
      <Alert
        style={{ width: '100%' }}
        color='blue'
        title={title ?? statusText}
        icon={icon ?? <IconProgress />}
      >
        {description}
      </Alert>
      <Center style={{ height: '100%' }}>
        <Loader />
      </Center>
    </Stack>
  );
}
