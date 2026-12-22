import { StylishText } from '@lib/index';
import { t } from '@lingui/core/macro';
import {
  Alert,
  Anchor,
  Button,
  Center,
  Group,
  Loader,
  Modal,
  SegmentedControl,
  Stack,
  Text
} from '@mantine/core';
import {
  IconDownload,
  IconExclamationCircle,
  IconExternalLink
} from '@tabler/icons-react';
import {
  type JSX,
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState
} from 'react';
import { formatFileSize } from '../../defaults/formatters';
import { ApiIcon } from '../items/ApiIcon';
import type { FileViewerFile } from '../plugins/PluginUIFeatureTypes';
import { useFileBlobLoader, useFileViewerRegistry } from './helpers';
import type { FileViewer } from './helpers';

const BuiltinViewerHost = memo(function BuiltinViewerHost({
  viewer,
  file,
  getBlob
}: Readonly<{
  viewer: FileViewer;
  file: FileViewerFile;
  getBlob: () => Promise<Blob>;
}>) {
  const [blob, setBlob] = useState<Blob | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getBlob()
      .then(setBlob)
      .catch((err) => {
        if (err?.name !== 'CanceledError' && err?.name !== 'AbortError') {
          setError(String(err?.message ?? err));
        }
      });
  }, [getBlob]);

  if (error) {
    return <ViewerError message={error} />;
  }

  if (!blob || !viewer.component) {
    return (
      <Center mih={200}>
        <Loader />
      </Center>
    );
  }

  const Component = viewer.component;
  return <Component file={file} blob={blob} />;
});

const PluginViewerHost = memo(function PluginViewerHost({
  viewer,
  file,
  getBlob,
  signal
}: Readonly<{
  viewer: FileViewer;
  file: FileViewerFile;
  getBlob: () => Promise<Blob>;
  signal: AbortSignal;
}>) {
  const ref = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cleanup: (() => void) | undefined;
    let cancelled = false;

    if (!ref.current || !viewer.func) return;

    // Separate viewing per instance
    const container = document.createElement('div');
    ref.current.appendChild(container);

    Promise.resolve(viewer.func({ ref: container, file, getBlob, signal }))
      .then((result) => {
        if (typeof result === 'function') {
          if (cancelled) result();
          else cleanup = result;
        }
      })
      .catch((err) => {
        if (cancelled) return;
        console.error(`ERR: File viewer '${viewer.key}' failed:`, err);
        setError(String(err?.message ?? err));
      });

    return () => {
      cancelled = true;
      cleanup?.();
      container.remove();
    };
  }, [viewer, file, getBlob, signal]);

  return (
    <Stack gap='xs'>
      {error && <ViewerError message={error} />}
      <div
        ref={ref}
        style={{ minHeight: 200, maxHeight: '75vh', overflow: 'auto' }}
      />
    </Stack>
  );
});

function ViewerError({ message }: Readonly<{ message: string }>) {
  return (
    <Alert
      color='red'
      icon={<IconExclamationCircle />}
      title={t`Error loading file viewer`}
    >
      <Text>{message}</Text>
    </Alert>
  );
}

function DownloadButton({ file }: Readonly<{ file: FileViewerFile }>) {
  return (
    <Button
      component='a'
      href={file.url}
      download={file.filename}
      leftSection={<IconDownload />}
      variant='light'
    >
      {t`Download`}
    </Button>
  );
}

const InternalFileViewer = memo(function InternalFileViewer({
  file,
  viewers
}: Readonly<{
  file: FileViewerFile;
  viewers: FileViewer[];
}>) {
  const [selected, setSelected] = useState<string | undefined>(viewers[0]?.key);

  const viewer = viewers.find((v) => v.key == selected) ?? viewers[0];

  // ensure large viewers and files do not crash the browser; see https://developer.mozilla.org/en-US/docs/Web/API/AbortController
  const [controller, setController] = useState<AbortController | null>(null);
  useEffect(() => {
    const c = new AbortController();
    setController(c);
    return () => c.abort();
  }, [file.url]);

  const getBlob = useFileBlobLoader(file, controller?.signal);

  const viewerc = useMemo<JSX.Element | null>(() => {
    if (!controller) return null;

    if (!viewer) {
      return (
        <Center mih={150}>
          <Text c='dimmed'>{t`No viewer is available for this file type`}</Text>
        </Center>
      );
    }

    if (viewer.component) {
      return (
        <BuiltinViewerHost
          key={viewer.key}
          viewer={viewer}
          file={file}
          getBlob={getBlob}
        />
      );
    }

    return (
      <PluginViewerHost
        key={viewer.key}
        viewer={viewer}
        file={file}
        getBlob={getBlob}
        signal={controller.signal}
      />
    );
  }, [controller, viewer, file, getBlob]);

  const viewerOptions = useMemo(
    () =>
      viewers.map((v) => ({
        value: v.key,
        label: (
          <Group gap={4} wrap='nowrap'>
            {v.icon && <ApiIcon name={v.icon} size={14} />}
            {v.title}
          </Group>
        )
      })),
    [viewers]
  );

  return (
    <Stack gap='sm'>
      <Group justify='space-between'>
        {viewers.length > 1 ? (
          <SegmentedControl
            size='xs'
            value={viewer?.key}
            onChange={setSelected}
            data={viewerOptions}
          />
        ) : (
          <Text size='sm' c='dimmed'>
            {viewer?.title}
          </Text>
        )}
        <Group gap='xs'>
          {file.size !== undefined && (
            <Text size='sm' c='dimmed'>
              {formatFileSize(file.size)}
            </Text>
          )}
          <Anchor href={file.url} target='_blank' rel='noopener noreferrer'>
            <IconExternalLink size={18} />
          </Anchor>
          <DownloadButton file={file} />
        </Group>
      </Group>
      {viewerc}
    </Stack>
  );
});

export function useFileViewerModal() {
  const registry = useFileViewerRegistry();
  const [file, setFile] = useState<FileViewerFile | null>(null);

  const viewers = useMemo(
    () => (file ? registry.getViewers(file) : []),
    [file, registry.getViewers]
  );

  const open = useCallback((f: FileViewerFile) => setFile(f), []);
  const close = useCallback(() => setFile(null), []);
  const hasViewer = useCallback(
    (f: FileViewerFile) => registry.getViewers(f).length > 0,
    [registry.getViewers]
  );

  const modal = (
    <Modal
      opened={!!file}
      onClose={close}
      size='80%'
      title={<StylishText size='xl'>{file?.filename ?? ''}</StylishText>}
    >
      {file && (
        <InternalFileViewer key={file.url} file={file} viewers={viewers} />
      )}
    </Modal>
  );

  return {
    open,
    close,
    modal,
    hasViewer
  };
}
