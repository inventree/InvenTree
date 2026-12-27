import { Loader, ScrollArea, Text } from '@mantine/core';
import { useEffect, useState } from 'react';
import type { BuiltinViewerProps } from './helpers';

export function TextViewer({ blob }: Readonly<BuiltinViewerProps>) {
  const [text, setText] = useState<string | null>(null);

  useEffect(() => {
    blob.text().then(setText);
  }, [blob]);

  if (text === null) {
    return <Loader />;
  }

  return (
    <ScrollArea h='75vh'>
      <Text component='pre' ff='monospace' size='sm'>
        {text}
      </Text>
    </ScrollArea>
  );
}
