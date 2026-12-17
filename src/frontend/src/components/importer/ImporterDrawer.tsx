import { t } from '@lingui/core/macro';
import {
  Alert,
  Button,
  Divider,
  Drawer,
  Group,
  Paper,
  Space,
  Stack,
  Stepper
} from '@mantine/core';
import { IconFileSpreadsheet } from '@tabler/icons-react';
import { IconCheck, IconExclamationCircle } from '@tabler/icons-react';
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';

import { StylishText } from '@lib/components/StylishText';
import { ModelType } from '@lib/enums/ModelType';
import type { ApiFormFieldSet } from '@lib/index';
import { useImportSession } from '../../hooks/UseImportSession';
import useStatusCodes from '../../hooks/UseStatusCodes';
import ImporterDataSelector from './ImportDataSelector';
import ImporterColumnSelector from './ImporterColumnSelector';
import ImporterStatus from './ImporterStatus';

/*
 * Stepper component showing the current step of the data import process.
 */
function ImportDrawerStepper({
  currentStep
}: Readonly<{ currentStep: number }>) {
  /* TODO: Enhance this with:
   * - Custom icons
   * - Loading indicators for "background" states
   */

  return (
    <Stepper
      active={currentStep}
      onStepClick={undefined}
      allowNextStepsSelect={false}
      iconSize={20}
      size='xs'
    >
      <Stepper.Step label={t`Upload File`} />
      <Stepper.Step label={t`Map Columns`} />
      <Stepper.Step label={t`Import Rows`} />
      <Stepper.Step label={t`Process Data`} />
      <Stepper.Step label={t`Complete Import`} />
    </Stepper>
  );
}

export default function ImporterDrawer({
  sessionId,
  customFields,
  opened,
  onClose
}: Readonly<{
  sessionId: number;
  customFields?: ApiFormFieldSet | null;
  opened: boolean;
  onClose: () => void;
}>) {
  const session = useImportSession({ sessionId: sessionId });

  const importSessionStatus = useStatusCodes({
    modelType: ModelType.importsession
  });

  // Detect when a (background) data import fails,
  // and the session is returned to the column mapping step
  const previousStatus = useRef<number>(session.status);
  const [importFailed, setImportFailed] = useState<boolean>(false);

  useEffect(() => {
    if (
      previousStatus.current == importSessionStatus.IMPORTING &&
      session.status == importSessionStatus.MAPPING
    ) {
      setImportFailed(true);
    } else if (session.status != importSessionStatus.MAPPING) {
      setImportFailed(false);
    }

    previousStatus.current = session.status;
  }, [session.status]);

  // Reset the failure state when the session changes
  useEffect(() => {
    setImportFailed(false);
  }, [sessionId]);

  // Map from import steps to stepper steps
  const currentStep = useMemo(() => {
    switch (session.status) {
      case importSessionStatus.INITIAL:
        return 0;
      case importSessionStatus.MAPPING:
        return 1;
      case importSessionStatus.IMPORTING:
        return 2;
      case importSessionStatus.PROCESSING:
        return 3;
      case importSessionStatus.COMPLETE:
        return 4;
      default:
        return 0;
    }
  }, [session.status]);

  const widget = useMemo(() => {
    if (session.sessionQuery.isError) {
      return (
        <Alert color='red' title={t`Error`} icon={<IconExclamationCircle />}>
          {t`Failed to fetch import session data`}
        </Alert>
      );
    }

    switch (session.status) {
      case importSessionStatus.IMPORTING:
        return (
          <ImporterStatus
            session={session}
            title={t`Importing Data`}
            description={t`Loading data from the provided file`}
            icon={<IconFileSpreadsheet />}
          />
        );
      case importSessionStatus.MAPPING:
        return (
          <Stack gap='xs'>
            {importFailed && (
              <Alert
                color='red'
                title={t`Import Failed`}
                icon={<IconExclamationCircle />}
                withCloseButton
                onClose={() => setImportFailed(false)}
              >
                {t`Failed to import data from the provided file. Check the error log for details, or try again.`}
              </Alert>
            )}
            <ImporterColumnSelector
              session={session}
              customFields={customFields}
            />
          </Stack>
        );
      case importSessionStatus.PROCESSING:
        return (
          <ImporterDataSelector session={session} customFields={customFields} />
        );
      case importSessionStatus.COMPLETE:
        return (
          <Stack gap='xs'>
            <Alert
              color='green'
              title={t`Import Complete`}
              icon={<IconCheck />}
            >
              {t`Data has been imported successfully`}
            </Alert>
            <Button color='blue' onClick={onClose}>{t`Close`}</Button>
          </Stack>
        );
      default:
        return <ImporterStatus session={session} />;
    }
  }, [session.status, session.sessionQuery, importFailed]);

  const title: ReactNode = useMemo(() => {
    return (
      <Stack gap='xs' style={{ width: '100%' }}>
        <Group
          gap='xs'
          wrap='nowrap'
          justify='space-apart'
          grow
          preventGrowOverflow={false}
        >
          <StylishText size='lg'>
            {session.sessionData?.statusText ?? t`Importing Data`}
          </StylishText>
          <ImportDrawerStepper currentStep={currentStep} />
          <Space />
        </Group>
        <Divider />
      </Stack>
    );
  }, [currentStep, session.sessionData]);

  return (
    <Drawer
      position='bottom'
      size='80%'
      title={title}
      opened={opened}
      onClose={onClose}
      withCloseButton={true}
      closeOnEscape={false}
      closeOnClickOutside={false}
      styles={{
        header: {
          width: '100%'
        },
        title: {
          width: '100%'
        }
      }}
    >
      <Stack gap='xs'>
        <Paper p='md'>{widget}</Paper>
      </Stack>
    </Drawer>
  );
}
