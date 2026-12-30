import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  getTotpSecret,
  handleVerifyTotp,
  resendEmailVerification
} from '../../functions/auth';
import { Wrapper } from './Layout';

import { Alert, Button, Group, Stack, Text } from '@mantine/core';
import { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import { QrRegistrationForm } from '../Index/Settings/AccountSettings/QrRegistrationForm';

type SetupStatus =
  | 'loading'
  | 'ready'
  | 'unverified_email'
  | 'already_registered'
  | 'error';

export default function MFASetup() {
  const navigate = useNavigate();
  const location = useLocation();

  const [totpQr, setTotpQr] = useState<{ totp_url: string; secret: string }>();
  const [value, setValue] = useState('');
  const [status, setStatus] = useState<SetupStatus>('loading');
  const [sending, setSending] = useState<boolean>(false);

  const fetchSecret = useCallback(() => {
    setStatus('loading');
    setTotpQr(undefined);
    getTotpSecret(
      (qr: { totp_url: string; secret: string }) => {
        setTotpQr(qr);
        setStatus('ready');
      },
      () => setStatus('unverified_email'),
      () => setStatus('already_registered'),
      () => setStatus('error')
    ).catch(() => setStatus('error'));
  }, []);

  useEffect(() => {
    fetchSecret();
  }, [fetchSecret]);

  const sendVerification = useCallback(() => {
    setSending(true);
    resendEmailVerification()
      .finally(() => setSending(false))
      .catch();
  }, []);

  if (status == 'loading') {
    return <Wrapper titleText={t`MFA Setup Required`} loader logOff />;
  }

  // The account already has TOTP - this session just was not verified with it.
  // Showing the registration form would render an empty QR code (#13480).
  if (status == 'already_registered') {
    return (
      <Wrapper titleText={t`MFA Setup Required`} logOff>
        <Stack aria-label='mfa-already-registered'>
          <Alert
            color='blue'
            title={t`Multi-factor authentication is already set up`}
          >
            <Text>
              <Trans>
                Your account already has an authenticator app registered, but
                this session has not been verified with it.
              </Trans>
            </Text>
            <Text>
              <Trans>
                Log off and sign in again, then enter a code from your
                authenticator app.
              </Trans>
            </Text>
          </Alert>
        </Stack>
      </Wrapper>
    );
  }

  if (status == 'unverified_email') {
    return (
      <Wrapper titleText={t`MFA Setup Required`} logOff>
        <Stack aria-label='mfa-unverified-email'>
          <Alert color='orange' title={t`Email verification required`}>
            <Text>
              <Trans>
                Your email address must be verified before multi-factor
                authentication can be set up.
              </Trans>
            </Text>
            <Text>
              <Trans>
                Send a verification email, follow the link it contains, then
                return here and try again.
              </Trans>
            </Text>
          </Alert>
          <Group justify='space-between'>
            <Button
              aria-label='mfa-send-verification'
              loading={sending}
              onClick={sendVerification}
            >
              <Trans>Send Verification Email</Trans>
            </Button>
            <Button
              aria-label='mfa-retry-setup'
              variant='outline'
              onClick={fetchSecret}
            >
              <Trans>Try Again</Trans>
            </Button>
          </Group>
        </Stack>
      </Wrapper>
    );
  }

  // Never show the registration form without a secret to register
  if (status == 'error' || !totpQr?.secret) {
    return (
      <Wrapper titleText={t`MFA Setup Required`} logOff>
        <Stack aria-label='mfa-setup-error'>
          <Alert color='red' title={t`Failed to set up MFA`}>
            <Text>
              <Trans>
                The authenticator registration could not be started.
              </Trans>
            </Text>
          </Alert>
          <Button
            aria-label='mfa-retry-setup'
            variant='outline'
            onClick={fetchSecret}
          >
            <Trans>Try Again</Trans>
          </Button>
        </Stack>
      </Wrapper>
    );
  }

  return (
    <Wrapper titleText={t`MFA Setup Required`} logOff>
      <Text size='sm'>
        <Trans>
          This server requires multi-factor authentication. Register an
          authenticator app to continue.
        </Trans>
      </Text>
      <QrRegistrationForm
        url={totpQr.totp_url}
        secret={totpQr.secret}
        value={value}
        setValue={setValue}
      />
      <Button
        disabled={!value}
        onClick={handleVerifyTotp(value, navigate, location)}
      >
        <Trans>Register Authenticator App</Trans>
      </Button>
    </Wrapper>
  );
}
