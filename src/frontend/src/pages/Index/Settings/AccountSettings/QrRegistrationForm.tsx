import { CopyButton } from '@lib/components/CopyButton';
import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { Divider, Group, Paper, Stack, Text, TextInput } from '@mantine/core';
import { QRCode } from '../../../../components/barcodes/QRCode';

export function QrRegistrationForm({
  url,
  secret,
  value,
  error,
  setValue
}: Readonly<{
  url: string;
  secret: string;
  value: string;
  error?: string;
  setValue: (value: string) => void;
}>) {
  return (
    <Stack gap='xs'>
      <Divider />
      <Text size='sm'>
        <Trans>
          Scan this QR code with an authenticator app (on your phone or in your
          password manager), or enter the secret below manually.
        </Trans>
      </Text>
      <QRCode data={url} />
      <Paper withBorder p='sm' aria-label='otp-secret-container'>
        <Stack gap='xs'>
          <Text>
            <Trans>Secret</Trans>
          </Text>
          <Group justify='space-between'>
            <Text size='sm' aria-label='otp-secret'>
              {secret}
            </Text>
            <CopyButton value={secret} />
          </Group>
        </Stack>
      </Paper>
      <TextInput
        required
        aria-label={'text-input-otp-code'}
        label={t`Authentication Code`}
        description={t`Enter the code shown in your authenticator app to confirm it registered correctly`}
        value={value}
        onChange={(event) => setValue(event.currentTarget.value)}
        error={error}
      />
      <Divider />
    </Stack>
  );
}
