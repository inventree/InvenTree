import { CopyButton } from '@lib/components/CopyButton';
import { StylishText } from '@lib/components/StylishText';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { apiUrl } from '@lib/functions/Api';
import type { FlowEnum } from '@lib/types/Auth';
import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  Alert,
  Button,
  Divider,
  Group,
  Loader,
  Modal,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Text
} from '@mantine/core';
import { showNotification } from '@mantine/notifications';
import {
  IconAlertCircle,
  IconCircleCheck,
  IconExclamationCircle,
  IconInfoCircle
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import { useShallow } from 'zustand/react/shallow';
import { api } from '../../../../App';
import {
  extractErrorMessage,
  getReauthFlow,
  useReauthenticate
} from '../../../../components/modals/ReauthenticateModal';
import { authApi, doLogout } from '../../../../functions/auth';
import { showApiErrorMessage } from '../../../../functions/notifications';
import { useServerApiState } from '../../../../states/ServerApiState';
import { useGlobalSettingsState } from '../../../../states/SettingsStates';
import { QrRegistrationForm } from './QrRegistrationForm';
import { parseDate } from './SecurityContent';

/**
 * Modal for removing a registered WebAuthn credential:
 * - Deletes the WebAuthn credential from the server
 * - Handles errors and re-authentication flows as needed
 */
function RemoveWebauthnModal({
  tokenId,
  opened,
  setOpen,
  onReauthFlow,
  onSuccess
}: Readonly<{
  opened: boolean;
  tokenId: number | null;
  setOpen: (open: boolean) => void;
  onReauthFlow: (flow: FlowEnum) => void;
  onSuccess: () => void;
}>) {
  const [processing, setProcessing] = useState<boolean>(false);
  const [error, setError] = useState<string>('');

  useEffect(() => {
    setProcessing(false);
    setError('');
  }, [opened]);

  const removeCredential = useCallback(() => {
    setProcessing(true);

    if (!tokenId) {
      return;
    }

    authApi(
      apiUrl(ApiEndpoints.auth_webauthn),
      {
        timeout: 30 * 1000
      },
      'delete',
      {
        authenticators: [tokenId]
      }
    )
      .then((response) => {
        showNotification({
          title: t`Security Key or Passkey Removed`,
          message: t`Security key or passkey removed successfully.`,
          color: 'green',
          icon: <IconCircleCheck />
        });
        setOpen(false);
        onSuccess();
      })
      .catch((error) => {
        setError(
          extractErrorMessage(error, t`Error removing security key or passkey`)
        );

        // A 401 error indicates that re-authentication is required
        if (error.status === 401) {
          const flow = getReauthFlow(error);
          if (flow !== null) {
            onReauthFlow(flow);
          }
        }
      })
      .finally(() => {
        setProcessing(false);
      });
  }, [tokenId]);

  return (
    <Modal
      opened={opened}
      onClose={() => setOpen(false)}
      title={
        <StylishText size='lg'>{t`Remove Security Key or Passkey`}</StylishText>
      }
    >
      <Stack>
        <Divider />
        <Alert
          color='red'
          icon={<IconAlertCircle />}
          title={t`Confirm Removal`}
        >
          <Trans>Confirm removal of webauth credential</Trans>
        </Alert>
        {error && (
          <Alert color='red' icon={<IconExclamationCircle />} title={t`Error`}>
            {error}
          </Alert>
        )}
        <Group justify='right'>
          <Button onClick={() => setOpen(false)}>
            <Trans>Cancel</Trans>
          </Button>
          <Button onClick={removeCredential} color='red' disabled={processing}>
            <Trans>Remove</Trans>
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * Modal for removing a registered TOTP token:
 * - Deletes the TOTP token from the server
 * - Handles errors and re-authentication flows as needed
 */
function RemoveTOTPModal({
  opened,
  setOpen,
  onReauthFlow,
  onSuccess
}: Readonly<{
  opened: boolean;
  setOpen: (open: boolean) => void;
  onReauthFlow: (flow: FlowEnum) => void;
  onSuccess: () => void;
}>) {
  const [processing, setProcessing] = useState<boolean>(false);
  const [error, setError] = useState<string>('');

  useEffect(() => {
    setProcessing(false);
    setError('');
  }, [opened]);

  const deleteToken = useCallback(() => {
    setProcessing(true);
    api
      .delete(apiUrl(ApiEndpoints.auth_totp), {
        timeout: 30 * 1000
      })
      .then((response) => {
        showNotification({
          title: t`Authenticator App Removed`,
          message: t`Authenticator app removed successfully.`,
          color: 'green',
          icon: <IconCircleCheck />
        });
        setOpen(false);
        onSuccess();

        return response.data;
      })
      .catch((error) => {
        setError(
          extractErrorMessage(error, t`Error removing authenticator app`)
        );

        // A 401 error indicates that re-authentication is required
        if (error.status === 401) {
          const flow = getReauthFlow(error);
          if (flow !== null) {
            onReauthFlow(flow);
          }
        }
      })
      .finally(() => {
        setProcessing(false);
      });
  }, []);

  return (
    <Modal
      opened={opened}
      onClose={() => setOpen(false)}
      title={<StylishText size='lg'>{t`Remove Authenticator App`}</StylishText>}
    >
      <Stack>
        <Divider />
        <Alert
          color='red'
          icon={<IconAlertCircle />}
          title={t`Confirm Removal`}
        >
          <Trans>
            Remove the authenticator app from this account? Codes generated by
            the app will no longer be accepted.
          </Trans>
        </Alert>
        {error && (
          <Alert color='red' icon={<IconExclamationCircle />} title={t`Error`}>
            {error}
          </Alert>
        )}
        <Group justify='right'>
          <Button onClick={() => setOpen(false)}>
            <Trans>Cancel</Trans>
          </Button>
          <Button onClick={deleteToken} color='red' disabled={processing}>
            <Trans>Remove</Trans>
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * Modal for registering a new TOTP token
 * - Fetches TOTP registration details from the server
 * - Displays QR code and secret to the user
 * - Accepts TOTP code input from the user
 * - Submits TOTP code to the server for registration
 * - Handles errors and re-authentication flows as needed
 */
function RegisterTOTPModal({
  opened,
  setOpen,
  onReauthFlow,
  onSuccess
}: Readonly<{
  opened: boolean;
  setOpen: (open: boolean) => void;
  onReauthFlow: (flow: FlowEnum) => void;
  onSuccess: () => void;
}>) {
  const [url, setUrl] = useState<string>('');
  const [secret, setSecret] = useState<string>('');
  const [value, setValue] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [processing, setProcessing] = useState<boolean>(false);

  // Query to fetch TOTP registration details
  const totpQuery = useQuery({
    enabled: false,
    queryKey: ['mfa-totp-registration'],
    queryFn: async () => {
      setUrl('');
      setSecret('');

      return api
        .get(apiUrl(ApiEndpoints.auth_totp))
        .then((_response) => {
          // A successful response indicates that TOTP is already registered
          // Close the modal and show an error
          setOpen(false);
          showNotification({
            title: t`Authenticator App Already Registered`,
            message: t`An authenticator app is already registered for this account.`,
            color: 'green'
          });
          return {};
        })
        .catch((error) => {
          switch (error.status) {
            case 404:
              // A 404 indicates that a new TOTP registration can be started
              setUrl(error.response?.data?.meta?.totp_url ?? '');
              setSecret(error.response?.data?.meta?.secret ?? '');
              break;
            default:
              showApiErrorMessage({
                error: error,
                title: t`Error Fetching Authenticator App Registration`
              });

              throw error;
          }

          return null;
        });
    }
  });

  // Retrieve TOTP QR code and secret from server, when modal is opened
  useEffect(() => {
    // Reset state
    setUrl('');
    setSecret('');
    setValue('');
    setError('');
    setProcessing(false);

    if (opened) {
      totpQuery.refetch();
    }
  }, [opened]);

  // Function to submit TOTP code for registration
  const submitCode = useCallback((code: string) => {
    setProcessing(true);
    setError('');

    api
      .post(
        apiUrl(ApiEndpoints.auth_totp),
        {
          code: code
        },
        {
          timeout: 30 * 1000
        }
      )
      .then((response) => {
        showNotification({
          title: t`Authenticator App Registered`,
          message: t`Authenticator app registered successfully.`,
          color: 'green',
          icon: <IconCircleCheck />
        });
        setOpen(false);
        onSuccess();
      })
      .catch((error) => {
        // Set error message
        setError(
          extractErrorMessage(error, t`Error registering authenticator app`)
        );

        // A 401 error indicates that re-authentication is required
        if (error.status === 401) {
          const flow = getReauthFlow(error);
          if (flow !== null) {
            onReauthFlow(flow);
          }
        }
      })
      .finally(() => {
        setProcessing(false);
      });
  }, []);

  return (
    <Modal
      opened={opened}
      onClose={() => setOpen(false)}
      title={
        <StylishText size='lg'>{t`Register Authenticator App`}</StylishText>
      }
    >
      <Stack>
        <QrRegistrationForm
          url={url}
          secret={secret}
          value={value}
          error={error}
          setValue={setValue}
        />
        <Button
          fullWidth
          onClick={() => {
            submitCode(value);
          }}
          disabled={processing}
        >
          <Trans>Submit</Trans>
        </Button>
      </Stack>
    </Modal>
  );
}

/**
 * Modal for viewing (and optionally replacing) the user's recovery codes.
 *
 * Opening the modal only reads the existing codes (GET).
 * Generating a new set (POST) invalidates any previously issued codes,
 * so it requires explicit confirmation when codes already exist.
 */
function RecoveryCodesModal({
  opened,
  setOpen,
  onReauthFlow,
  onSuccess
}: Readonly<{
  opened: boolean;
  setOpen: (open: boolean) => void;
  onReauthFlow: (flow: FlowEnum) => void;
  onSuccess: () => void;
}>) {
  const [error, setError] = useState<string>('');
  const [loading, setLoading] = useState<boolean>(false);
  const [processing, setProcessing] = useState<boolean>(false);
  const [confirmReplace, setConfirmReplace] = useState<boolean>(false);

  // Whether a set of recovery codes exists for this account
  const [codesExist, setCodesExist] = useState<boolean>(false);
  const [unusedCodes, setUnusedCodes] = useState<string[]>([]);

  const handleError = useCallback(
    (error: any, fallback: string) => {
      setError(extractErrorMessage(error, fallback));

      // A 401 error indicates that re-authentication is required
      if (error.status === 401) {
        const flow = getReauthFlow(error);
        if (flow !== null) {
          setOpen(false);
          onReauthFlow(flow);
        }
      }
    },
    [setOpen, onReauthFlow]
  );

  // Read the existing codes, without modifying them
  const fetchCodes = useCallback(() => {
    setLoading(true);
    api
      .get(apiUrl(ApiEndpoints.auth_recovery), { timeout: 30 * 1000 })
      .then((response) => {
        setCodesExist(true);
        setUnusedCodes(response.data?.data?.unused_codes ?? []);
      })
      .catch((error) => {
        setUnusedCodes([]);
        if (error.status === 404) {
          // No recovery codes have been generated yet
          setCodesExist(false);
        } else {
          handleError(error, t`Error fetching recovery codes`);
        }
      })
      .finally(() => setLoading(false));
  }, [handleError]);

  // Generate a new set of codes (replacing any existing codes)
  const generateCodes = useCallback(() => {
    setProcessing(true);
    setError('');
    api
      .post(apiUrl(ApiEndpoints.auth_recovery), undefined, {
        timeout: 30 * 1000
      })
      .then((response) => {
        setCodesExist(true);
        setConfirmReplace(false);
        setUnusedCodes(response.data?.data?.unused_codes ?? []);
        showNotification({
          title: t`Recovery Codes Generated`,
          message: t`Save your new recovery codes somewhere safe.`,
          color: 'green',
          icon: <IconCircleCheck />
        });
        onSuccess();
      })
      .catch((error) => {
        handleError(error, t`Error generating recovery codes`);
      })
      .finally(() => setProcessing(false));
  }, [handleError, onSuccess]);

  useEffect(() => {
    setError('');
    setConfirmReplace(false);

    // Re-fetch codes on opened
    if (opened) {
      fetchCodes();
    }
  }, [opened]);

  return (
    <Modal
      opened={opened}
      onClose={() => setOpen(false)}
      title={<StylishText size='lg'>{t`Recovery Codes`}</StylishText>}
    >
      <Stack>
        <Divider />
        {error && (
          <Alert color='red' icon={<IconExclamationCircle />} title={t`Error`}>
            {error}
          </Alert>
        )}
        {loading ? (
          <Loader />
        ) : unusedCodes.length > 0 ? (
          <Stack gap='xs'>
            <Alert
              color='blue'
              icon={<IconInfoCircle />}
              title={t`Recovery Codes`}
            >
              <Trans>
                Each recovery code can be used once, in place of your
                authenticator app or security key. Store them somewhere safe.
              </Trans>
            </Alert>
            <Paper p='sm' withBorder>
              <Stack gap='xs'>
                {unusedCodes.map((code: string) => (
                  <Group
                    p={3}
                    justify='space-between'
                    key={`mfa-recovery-code-${code}`}
                  >
                    <Text>{code}</Text>
                  </Group>
                ))}
                <Divider />
                <Group justify='space-between'>
                  <Trans>Copy recovery codes to clipboard</Trans>
                  <CopyButton value={unusedCodes.join('\n')} />
                </Group>
              </Stack>
            </Paper>
          </Stack>
        ) : codesExist ? (
          <Alert
            color='yellow'
            icon={<IconAlertCircle />}
            title={t`No Unused Codes`}
          >
            <Trans>
              All of your recovery codes have been used. Generate a new set to
              keep a backup login method.
            </Trans>
          </Alert>
        ) : (
          <Alert
            color='blue'
            icon={<IconInfoCircle />}
            title={t`No Recovery Codes`}
          >
            <Trans>
              No recovery codes have been generated for this account yet.
            </Trans>
          </Alert>
        )}
        {confirmReplace && (
          <Alert
            color='red'
            icon={<IconAlertCircle />}
            title={t`Replace Recovery Codes`}
          >
            <Trans>
              Generating new codes replaces your current recovery codes. Any
              codes you have saved will stop working.
            </Trans>
          </Alert>
        )}
        <Divider />
        <Group justify='space-between'>
          {confirmReplace ? (
            <Group gap='xs'>
              <Button
                variant='outline'
                onClick={() => setConfirmReplace(false)}
              >
                <Trans>Cancel</Trans>
              </Button>
              <Button
                color='red'
                aria-label='confirm-generate-recovery-codes'
                onClick={generateCodes}
                loading={processing}
              >
                <Trans>Replace Codes</Trans>
              </Button>
            </Group>
          ) : (
            <Button
              variant='outline'
              color={codesExist ? 'orange' : undefined}
              aria-label='generate-recovery-codes'
              disabled={loading}
              loading={processing}
              onClick={() => {
                if (codesExist) {
                  setConfirmReplace(true);
                } else {
                  generateCodes();
                }
              }}
            >
              {codesExist ? (
                <Trans>Generate New Codes</Trans>
              ) : (
                <Trans>Generate Codes</Trans>
              )}
            </Button>
          )}
          <Button onClick={() => setOpen(false)}>
            <Trans>Close</Trans>
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * Section for adding new MFA methods for the user
 */
export default function MFASettings() {
  const [auth_config] = useServerApiState(
    useShallow((state) => [state.auth_config])
  );
  const navigate = useNavigate();

  // Fetch list of MFA methods currently configured for the user
  const { isLoading, data, refetch } = useQuery({
    queryKey: ['mfa-list'],
    queryFn: () =>
      api
        .get(apiUrl(ApiEndpoints.auth_authenticators))
        .then((res) => res?.data?.data ?? [])
        .catch(() => [])
  });

  const refetchAfterRemoval = () => {
    refetch();
    if (
      data == undefined &&
      useGlobalSettingsState.getState().isSet('LOGIN_ENFORCE_MFA')
    ) {
      console.log('MFA enforced but no MFA methods remain - logging out now');
      doLogout(navigate);
    }
  };

  // Memoize the list of currently used MFA factors
  const usedFactors: string[] = useMemo(() => {
    if (isLoading || !data) return [];
    return data.map((token: any) => token.type);
  }, [isLoading, data]);

  const [webauthnToken, setWebauthnToken] = useState<number | null>(null);

  const [recoveryCodesOpen, setRecoveryCodesOpen] = useState<boolean>(false);
  const [registerTOTPModalOpen, setRegisterTOTPModalOpen] =
    useState<boolean>(false);
  const [removeTOTPModalOpen, setRemoveTOTPModalOpen] =
    useState<boolean>(false);
  const [removeWebauthnModalOpen, setRemoveWebauthnModalOpen] =
    useState<boolean>(false);

  // Re-authentication modals and callback
  const { reauthenticate, modals: reauthModals } = useReauthenticate();

  const registerRecoveryCodes = useCallback(() => {
    setRecoveryCodesOpen(true);
  }, []);

  // Register a WebAuthn credential with the provided key
  const registerWebauthn = useCallback((key: any) => {
    navigator.credentials
      .create({
        publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(key)
      })
      .then((credential) => {
        const credentialString: string = JSON.stringify(credential);

        api
          .post(
            apiUrl(ApiEndpoints.auth_webauthn),
            {
              name: 'Master Key',
              credential: credentialString
            },
            {
              timeout: 30 * 1000
            }
          )
          .then((response) => {
            showNotification({
              title: t`Security Key or Passkey Registered`,
              message: t`Security key or passkey registered successfully`,
              color: 'green',
              icon: <IconCircleCheck />
            });
            refetch();
          })
          .catch((error) => {
            const errorMsg = extractErrorMessage(
              error,
              t`Error registering security key or passkey`
            );
            showNotification({
              title: t`Security Key or Passkey Registration Failed`,
              message: `${t`Failed to register security key or passkey`}: ${errorMsg}`,
              color: 'red',
              icon: <IconExclamationCircle />
            });
          });
      });
  }, []);

  // Request a WebAuthn registration challenge from the server
  const requestWebauthn = useCallback(() => {
    api
      .get(apiUrl(ApiEndpoints.auth_webauthn))
      .then((response) => {
        // Extract credential creation options from the response
        const options = response.data?.data?.creation_options;
        if (options) {
          registerWebauthn(options.publicKey);
        }
        return response.data;
      })
      .catch((error) => {
        const errorMsg: string = extractErrorMessage(
          error,
          t`Error fetching security key or passkey registration`
        );

        // A 401 error indicates that re-authentication is required
        if (error.status === 401) {
          const flow = getReauthFlow(error);
          if (flow !== null) {
            reauthenticate(flow);
          }
        } else {
          showNotification({
            title: t`Error`,
            message: errorMsg,
            color: 'red',
            icon: <IconExclamationCircle />
          });
        }

        throw error;
      });
  }, []);

  const removeTOTP = useCallback(() => {
    setRemoveTOTPModalOpen(true);
  }, []);

  const viewRecoveryCodes = useCallback(() => {
    setRecoveryCodesOpen(true);
  }, []);

  const removeWebauthn = useCallback((id: number) => {
    setWebauthnToken(id);
    setRemoveWebauthnModalOpen(true);
  }, []);

  // Human readable names for each authenticator type
  const factorNames: Record<string, string> = useMemo(
    () => ({
      totp: t`Authenticator App`,
      recovery_codes: t`Recovery Codes`,
      webauthn: t`Security Key or Passkey`
    }),
    []
  );

  // Memoize the list of possible MFA factors that can be registered
  const possibleFactors = useMemo(() => {
    return [
      {
        type: 'totp',
        name: t`Authenticator App`,
        description: t`Enter a six-digit code from an authenticator app on your phone or in your password manager (TOTP)`,
        function: () => setRegisterTOTPModalOpen(true),
        used: usedFactors?.includes('totp')
      },
      {
        type: 'recovery_codes',
        name: t`Recovery Codes`,
        description: t`Single-use backup codes for when your other methods are unavailable. Store them somewhere safe.`,
        function: registerRecoveryCodes,
        used: usedFactors?.includes('recovery_codes')
      },
      {
        type: 'webauthn',
        name: t`Security Key or Passkey`,
        description: t`Use a hardware security key, your device's fingerprint or face unlock, or a passkey (WebAuthn)`,
        function: requestWebauthn,
        used: usedFactors?.includes('webauthn')
      }
    ].filter((factor) => {
      return auth_config?.mfa?.supported_types.includes(factor.type);
    });
  }, [usedFactors, auth_config]);

  const mfaRows = useMemo(() => {
    return (
      data?.map((token: any) => (
        <Table.Tr key={`${token.created_at}-${token.type}`}>
          <Table.Td>{factorNames[token.type] ?? token.type}</Table.Td>
          <Table.Td>{parseDate(token.last_used_at)}</Table.Td>
          <Table.Td>{parseDate(token.created_at)}</Table.Td>
          <Table.Td>
            <Group grow>
              {token.type == 'totp' && (
                <Button
                  aria-label={'remove-totp'}
                  color='red'
                  onClick={removeTOTP}
                >
                  <Trans>Remove</Trans>
                </Button>
              )}
              {token.type == 'recovery_codes' && (
                <Button
                  aria-label={'view-recovery-codes'}
                  onClick={viewRecoveryCodes}
                >
                  <Trans>View</Trans>
                </Button>
              )}
              {token.type == 'webauthn' && (
                <Button
                  aria-label={'remove-webauthn'}
                  color='red'
                  onClick={() => {
                    removeWebauthn(token.id);
                  }}
                >
                  <Trans>Remove</Trans>
                </Button>
              )}
            </Group>
          </Table.Td>
        </Table.Tr>
      )) ?? []
    );
  }, [data, factorNames]);

  return (
    <>
      <RecoveryCodesModal
        opened={recoveryCodesOpen}
        setOpen={setRecoveryCodesOpen}
        onReauthFlow={reauthenticate}
        onSuccess={refetch}
      />
      <RemoveTOTPModal
        opened={removeTOTPModalOpen}
        setOpen={setRemoveTOTPModalOpen}
        onReauthFlow={reauthenticate}
        onSuccess={refetchAfterRemoval}
      />
      <RemoveWebauthnModal
        tokenId={webauthnToken}
        opened={removeWebauthnModalOpen}
        setOpen={setRemoveWebauthnModalOpen}
        onReauthFlow={reauthenticate}
        onSuccess={refetchAfterRemoval}
      />
      <RegisterTOTPModal
        opened={registerTOTPModalOpen}
        setOpen={setRegisterTOTPModalOpen}
        onReauthFlow={reauthenticate}
        onSuccess={refetch}
      />
      {reauthModals}
      <SimpleGrid cols={{ xs: 1, md: 2 }} spacing='sm'>
        {mfaRows.length > 0 ? (
          <Table stickyHeader striped highlightOnHover withTableBorder>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>
                  <Trans>Method</Trans>
                </Table.Th>
                <Table.Th>
                  <Trans>Last used at</Trans>
                </Table.Th>
                <Table.Th>
                  <Trans>Created at</Trans>
                </Table.Th>
                <Table.Th>
                  <Trans>Actions</Trans>
                </Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>{mfaRows}</Table.Tbody>
          </Table>
        ) : (
          <Stack>
            <Alert
              title={t`Not Configured`}
              icon={<IconAlertCircle size='1rem' />}
              color='yellow'
            >
              <Trans>
                No multi-factor authentication methods are registered for this
                account
              </Trans>
            </Alert>
          </Stack>
        )}
        {possibleFactors.length > 0 ? (
          <Stack>
            <StylishText size='md'>{t`Register Authentication Method`}</StylishText>
            {possibleFactors.map((factor) => (
              <Stack gap={2} key={factor.type}>
                <Button
                  onClick={factor.function}
                  disabled={factor.used}
                  variant='outline'
                  aria-label={`add-factor-${factor.type}`}
                >
                  {factor.name}
                </Button>
                <Text size='xs' c='dimmed'>
                  {factor.description}
                </Text>
              </Stack>
            ))}
          </Stack>
        ) : (
          <Alert
            title={t`No MFA Methods Available`}
            icon={<IconAlertCircle size='1rem' />}
            color='yellow'
          >
            <Trans>There are no MFA methods available for configuration</Trans>
          </Alert>
        )}
      </SimpleGrid>
    </>
  );
}
