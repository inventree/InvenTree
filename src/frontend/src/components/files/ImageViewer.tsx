import { Center } from '@mantine/core';
import { type BuiltinViewerProps, useObjectUrl } from './helpers';

export function ImageViewer({ file, blob }: Readonly<BuiltinViewerProps>) {
  const url = useObjectUrl(
    blob,
    file.extension === 'svg' ? 'image/svg+xml' : undefined
  );

  return (
    <Center>
      <img
        src={url}
        alt={file.filename}
        style={{ maxWidth: '100%', maxHeight: '75vh', objectFit: 'contain' }}
      />
    </Center>
  );
}
