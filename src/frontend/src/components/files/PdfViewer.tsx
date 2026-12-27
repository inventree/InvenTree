import { type BuiltinViewerProps, useObjectUrl } from './helpers';

export function PdfViewer({ file, blob }: Readonly<BuiltinViewerProps>) {
  const url = useObjectUrl(blob, 'application/pdf');

  return (
    <iframe
      src={url}
      title={file.filename}
      style={{ width: '100%', height: '75vh', border: 0 }}
    />
  );
}
