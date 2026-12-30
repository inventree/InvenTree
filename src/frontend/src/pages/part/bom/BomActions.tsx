import { ActionButton } from '@lib/components/ActionButton';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import type { UseInstanceResult } from '@lib/types/Rendering';
import { t } from '@lingui/core/macro';
import {
  ActionIcon,
  Alert,
  Group,
  HoverCard,
  Loader,
  type MantineColor,
  Stack,
  Text
} from '@mantine/core';
import {
  IconCircleCheck,
  IconExclamationCircle,
  IconGitCompare,
  IconHistory,
  IconListCheck
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { type ReactNode, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router';
import { api } from '../../../App';
import { RenderUser } from '../../../components/render/User';
import useBackgroundTask from '../../../hooks/UseBackgroundTask';
import { useApiFormModal } from '../../../hooks/UseForm';
import { useGlobalSettingsState } from '../../../states/SettingsStates';
import { useUserState } from '../../../states/UserState';
import { BomCompareDrawer } from './BomCompare';

/**
 * A hover-over component which displays information about the BOM validation for a given part
 */
export function BomActions({
  bomInformation,
  partInstance
}: Readonly<{
  bomInformation: UseInstanceResult;
  partInstance: any;
}>) {
  const user = useUserState();

  const globalSettings = useGlobalSettingsState();

  const snapshotsEnabled: boolean = globalSettings.isSet('PART_BOM_SNAPSHOT');

  const [bomCompareOpen, setBomCompareOpen] = useState<boolean>(false);

  const [bomCompareId, setBomCompareId] = useState<string>('');

  const [bomCompareSnapshotId, setBomCompareSnapshotId] = useState<string>('');

  const [searchParams, setSearchParams] = useSearchParams();

  // Open the BOM compare drawer if the URL contains the relevant query parameter
  useEffect(() => {
    if (bomCompareOpen) {
      return;
    }

    if (searchParams.get('compare')) {
      setBomCompareId(searchParams.get('compare') as string);
      setBomCompareOpen(true);
    } else if (snapshotsEnabled && searchParams.get('compare_snapshot')) {
      setBomCompareSnapshotId(searchParams.get('compare_snapshot') as string);
      setBomCompareOpen(true);
    }
  }, [searchParams]);

  // Fetch the list of BOM snapshots for this assembly
  const bomSnapshots = useQuery({
    queryKey: [
      'bom-snapshots',
      partInstance.pk,
      bomInformation.instance?.bom_checksum
    ],
    enabled:
      snapshotsEnabled && !!partInstance.pk && user.hasViewRole(UserRoles.bom),
    queryFn: async () => {
      return api
        .get(apiUrl(ApiEndpoints.bom_snapshot_list), {
          params: {
            part: partInstance.pk
          }
        })
        .then((response) => response.data);
    }
  });

  // The most recent snapshot which differs from the currently validated BOM
  const previousSnapshot: any = useMemo(() => {
    const validated: boolean = !!bomInformation.instance?.bom_validated;
    const checksum: string = bomInformation.instance?.bom_checksum ?? '';

    return bomSnapshots.data?.find(
      (snapshot: any) => !(validated && snapshot.checksum == checksum)
    );
  }, [bomSnapshots.data, bomInformation.instance]);

  const [taskId, setTaskId] = useState<string>('');

  useBackgroundTask({
    taskId: taskId,
    message: t`Validating BOM`,
    successMessage: t`BOM validated`,
    onComplete: () => {
      bomInformation.instanceQuery.refetch();
    }
  });

  const validateBom = useApiFormModal({
    url: ApiEndpoints.bom_validate,
    method: 'PUT',
    fields: {
      valid: {
        hidden: true,
        value: true
      },
      note: {
        hidden: !snapshotsEnabled
      }
    },
    title: t`Validate BOM`,
    pk: partInstance.pk,
    preFormContent: (
      <Alert color='green' icon={<IconCircleCheck />} title={t`Validate BOM`}>
        <Text>{t`Do you want to validate the bill of materials for this assembly?`}</Text>
      </Alert>
    ),
    successMessage: null,
    onFormSuccess: (response: any) => {
      // If the process has been offloaded to a background task
      if (response.task_id) {
        setTaskId(response.task_id);
      } else {
        bomInformation.instanceQuery.refetch();
      }
    }
  });

  if (bomInformation.instanceQuery.isFetching) {
    return <Loader size='sm' />;
  }

  let icon: ReactNode;
  let color: MantineColor;
  let title = '';
  let description = '';

  if (bomInformation.instance?.bom_validated) {
    color = 'green';
    icon = <IconListCheck />;
    title = t`BOM Validated`;
    description = t`The Bill of Materials for this part has been validated`;
  } else if (bomInformation.instance?.bom_checked_date) {
    color = 'yellow';
    icon = <IconExclamationCircle />;
    title = t`BOM Not Validated`;
    description = t`The Bill of Materials for this part has previously been checked, but requires revalidation`;
  } else {
    color = 'red';
    icon = <IconExclamationCircle />;
    title = t`BOM Not Validated`;
    description = t`The Bill of Materials for this part has not yet been validated`;
  }

  return (
    <>
      {validateBom.modal}
      <Group gap='xs' justify='flex-end'>
        <ActionButton
          icon={<IconGitCompare />}
          color='blue'
          tooltip={t`Compare Bill of Materials`}
          onClick={() => setBomCompareOpen(true)}
        />
        {snapshotsEnabled && previousSnapshot && (
          <ActionButton
            icon={<IconHistory />}
            color='blue'
            tooltip={t`Previous BOM snapshots available`}
            onClick={() => {
              setBomCompareSnapshotId(`${previousSnapshot.pk}`);
              setBomCompareOpen(true);
            }}
          />
        )}
        {!bomInformation.instance?.bom_validated &&
          user.hasChangeRole(UserRoles.bom) && (
            <ActionButton
              icon={<IconCircleCheck />}
              color='green'
              tooltip={t`Validate BOM`}
              onClick={validateBom.open}
            />
          )}
        <HoverCard position='bottom-end'>
          <HoverCard.Target>
            <ActionIcon
              color={color}
              variant='transparent'
              aria-label='bom-validation-info'
            >
              {icon}
            </ActionIcon>
          </HoverCard.Target>
          <HoverCard.Dropdown>
            <Alert color={color} icon={icon} title={title}>
              <Stack gap='xs'>
                <Text size='sm'>{description}</Text>
                {bomInformation.instance?.bom_checked_date && (
                  <Text size='sm'>
                    {t`Validated On`}:{' '}
                    {bomInformation.instance.bom_checked_date}
                  </Text>
                )}
                {bomInformation.instance?.bom_checked_by_detail && (
                  <Group gap='xs'>
                    <Text size='sm'>{t`Validated By`}: </Text>
                    <RenderUser
                      instance={bomInformation.instance.bom_checked_by_detail}
                    />
                  </Group>
                )}
              </Stack>
            </Alert>
          </HoverCard.Dropdown>
        </HoverCard>
      </Group>
      <BomCompareDrawer
        partInstance={partInstance}
        compareId={bomCompareId}
        compareSnapshotId={bomCompareSnapshotId}
        opened={bomCompareOpen}
        onClosed={() => {
          setBomCompareId('');
          setBomCompareSnapshotId('');
          setBomCompareOpen(false);
          setSearchParams((params: URLSearchParams) => {
            params.delete('compare');
            params.delete('compare_snapshot');
            return params;
          });
        }}
      />
    </>
  );
}
