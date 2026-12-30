import { t } from '@lingui/core/macro';
import { Alert, Group, Stack, Text } from '@mantine/core';
import { IconExclamationCircle, IconInfoCircle } from '@tabler/icons-react';
import {
  Component,
  type ErrorInfo,
  type ReactElement,
  type ReactNode,
  useCallback,
  useState
} from 'react';
import { CopyButton } from './CopyButton';

/**
 * Render function for a custom Boundary fallback.
 * (Signature-compatible with the FallbackRender type from @sentry/react,
 * which this component previously used.)
 */
export type FallbackRender = (errorData: {
  error: unknown;
  componentStack: string;
  eventId: string;
  resetError(): void;
}) => ReactElement;

type ErrorBoundaryProps = {
  children: ReactNode;
  fallback: ReactElement<any> | FallbackRender;
  onError: (error: unknown, componentStack: string | undefined) => void;
};

type ErrorBoundaryState = {
  error: unknown;
  componentStack: string;
  hasError: boolean;
};

/**
 * Minimal React error boundary.
 *
 * Errors are not reported to Sentry here: the application reports every
 * error caught by any boundary via the React root's onCaughtError handler
 * (see main.tsx). This keeps the Sentry SDK out of the initial bundle.
 */
class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = {
    error: null,
    componentStack: '',
    hasError: false
  };

  static getDerivedStateFromError(error: unknown): Partial<ErrorBoundaryState> {
    return { error, hasError: true };
  }

  componentDidCatch(error: unknown, errorInfo: ErrorInfo) {
    const componentStack = errorInfo.componentStack ?? '';
    this.setState({ componentStack });
    this.props.onError(error, componentStack);
  }

  resetError = () => {
    this.setState({ error: null, componentStack: '', hasError: false });
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    const { fallback } = this.props;

    if (typeof fallback === 'function') {
      return fallback({
        error: this.state.error,
        componentStack: this.state.componentStack,
        eventId: '',
        resetError: this.resetError
      });
    }

    return fallback;
  }
}

/**
 * Construct a plain-text error report, suitable for copying into a bug report
 */
export function formatErrorReport({
  label,
  error,
  componentStack
}: {
  label: string;
  error: unknown;
  componentStack?: string;
}): string {
  const lines: string[] = [
    `Error rendering component: ${label}`,
    `Timestamp: ${new Date().toISOString()}`,
    `URL: ${window.location.href}`,
    `User Agent: ${navigator.userAgent}`,
    ''
  ];

  if (error instanceof Error) {
    lines.push(`${error.name}: ${error.message}`);
    if (error.stack) {
      lines.push('', 'Stack trace:', error.stack);
    }
  } else {
    lines.push(String(error));
  }

  if (componentStack) {
    lines.push('', 'Component stack:', componentStack.trim());
  }

  return lines.join('\n');
}

export function DefaultFallback({
  title,
  error,
  details
}: Readonly<{
  title: string;
  error: string | null;
  details?: string | null;
}>): ReactNode {
  const copyValue = details ?? error;

  return (
    <>
      <Alert
        color='red'
        icon={<IconExclamationCircle />}
        title={`INVE-E17: ${t`Error rendering component`}: ${title}`}
      >
        <Stack gap='xs'>
          <Text size='sm'>
            {t`An error occurred while rendering this component.`}
          </Text>
          <Text size='sm'>
            {t`Try reloading the page, or contact your administrator if the problem persists.`}
          </Text>
        </Stack>
      </Alert>
      {error && (
        <Alert color='red' icon={<IconInfoCircle />} title={t`Error Details`}>
          <Stack gap='xs'>
            <Text size='sm'>{error}</Text>
            {copyValue && (
              <Group justify='flex-start'>
                <CopyButton
                  value={copyValue}
                  label={t`Copy error information`}
                  tooltip={t`Copy full error information to the clipboard`}
                  color='red'
                  variant='light'
                />
              </Group>
            )}
          </Stack>
        </Alert>
      )}
    </>
  );
}

export function Boundary({
  children,
  label,
  fallback
}: Readonly<{
  children: ReactNode;
  label: string;
  fallback?: React.ReactElement<any> | FallbackRender;
}>): ReactNode {
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorDetails, setErrorDetails] = useState<string | null>(null);

  const onError = useCallback(
    (error: unknown, componentStack: string | undefined) => {
      console.error(`ERR: Error rendering component: ${label}`);
      console.error(error);
      setErrorMessage(error instanceof Error ? error.message : String(error));
      setErrorDetails(formatErrorReport({ label, error, componentStack }));
    },
    [label]
  );

  return (
    <ErrorBoundary
      fallback={
        fallback ?? (
          <DefaultFallback
            title={label}
            error={errorMessage}
            details={errorDetails}
          />
        )
      }
      onError={onError}
    >
      {children}
    </ErrorBoundary>
  );
}
