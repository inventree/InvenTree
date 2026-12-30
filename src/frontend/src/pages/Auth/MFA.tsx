import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { Button, Checkbox, TextInput } from '@mantine/core';
import { useForm } from '@mantine/form';
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import { useShallow } from 'zustand/react/shallow';
import { handleMfaLogin, handleWebauthnLogin } from '../../functions/auth';
import { useServerApiState } from '../../states/ServerApiState';
import { Wrapper } from './Layout';

export default function Mfa() {
  const simpleForm = useForm({ initialValues: { code: '', remember: false } });
  const navigate = useNavigate();
  const location = useLocation();
  const [loginError, setLoginError] = useState<string | undefined>(undefined);
  const [mfa_context] = useServerApiState(
    useShallow((state) => [state.mfa_context])
  );
  const mfa_types = mfa_context?.types || [];

  // Only start the WebAuthn flow once per page load.
  // The effect may re-run (e.g. when the auth context is updated mid-flow),
  // which would otherwise start concurrent (conflicting) WebAuthn requests.
  const webauthnStarted = useRef<boolean>(false);

  useEffect(() => {
    if (webauthnStarted.current) {
      return;
    }

    if (mfa_types.includes('webauthn') || mfa_types.includes('webauthn_2fa')) {
      webauthnStarted.current = true;
      handleWebauthnLogin(navigate, location);
    }
  }, [mfa_types]);

  return (
    <Wrapper titleText={t`Multi-Factor Authentication`} logOff>
      {(mfa_types.includes('recovery_codes') || mfa_types.includes('totp')) && (
        <TextInput
          required
          label={t`Authentication Code`}
          name='TOTP'
          description={
            mfa_types.includes('totp')
              ? mfa_types.includes('recovery_codes')
                ? t`Enter the code from your authenticator app, or one of your recovery codes`
                : t`Enter the code from your authenticator app`
              : t`Enter one of your recovery codes`
          }
          {...simpleForm.getInputProps('code')}
          error={loginError}
        />
      )}

      <Checkbox
        label={t`Remember this device`}
        name='remember'
        description={t`If enabled, you will not be asked for MFA on this device for 30 days.`}
        {...simpleForm.getInputProps('remember', { type: 'checkbox' })}
      />
      <Button
        type='submit'
        onClick={() =>
          handleMfaLogin(navigate, location, simpleForm.values, setLoginError)
        }
      >
        <Trans>Log in</Trans>
      </Button>
    </Wrapper>
  );
}
