import { t } from '@lingui/core/macro';
import { type ReactNode, useCallback, useEffect, useMemo, useRef } from 'react';
import { useApi } from '../../contexts/ApiContext';
import { usePluginUIFeature } from '../../hooks/UsePluginUIFeature';
import { useLocalState } from '../../states/LocalState';
import type {
  FileViewerFile,
  FileViewerUIFeature,
  PluginUIFuncWithoutInvenTreeContextType
} from '../plugins/PluginUIFeatureTypes';
import { ImageViewer } from './ImageViewer';
import { PdfViewer } from './PdfViewer';
import { TextViewer } from './TextViewer';

export type BuiltinViewerProps = {
  file: FileViewerFile;
  blob: Blob;
};

export type FileViewer = {
  key: string;
  title: string;
  icon?: string;
  pluginName?: string;
  extensions: string[];
  mimeTypes: string[];
  priority: number;
  maxSize?: number;
} & ( // built-in viewers
  | { component: (props: BuiltinViewerProps) => ReactNode; func?: never }
  // plugin viewers
  | {
      func: PluginUIFuncWithoutInvenTreeContextType<FileViewerUIFeature>;
      component?: never;
    }
);

export function useObjectUrl(blob: Blob, type?: string): string {
  const url = useMemo(
    () => URL.createObjectURL(type ? new Blob([blob], { type }) : blob),
    [blob, type]
  );
  useEffect(() => () => URL.revokeObjectURL(url), [url]);
  return url;
}

function builtinFileViewers(): FileViewer[] {
  return [
    {
      key: 'builtin-image',
      title: t`Image`,
      extensions: [
        'png',
        'jpg',
        'jpeg',
        'gif',
        'bmp',
        'webp',
        'avif',
        'svg',
        'tif'
      ],
      mimeTypes: [
        'image/png',
        'image/jpeg',
        'image/gif',
        'image/webp',
        'image/tiff'
      ],
      priority: 10,
      component: ImageViewer
    },
    {
      key: 'builtin-pdf',
      title: t`PDF`,
      extensions: ['pdf'],
      mimeTypes: ['application/pdf'],
      priority: 10,
      component: PdfViewer
    },
    {
      key: 'builtin-text',
      title: t`Text`,
      extensions: [
        'txt',
        'log',
        'csv',
        'tsv',
        'json',
        'md',
        'xml',
        'yaml',
        'yml'
      ],
      mimeTypes: ['text/plain'],
      priority: 0,
      // limit for performance reasons
      maxSize: 2 * 1024 * 1024,
      component: TextViewer
    }
  ];
}

export function fileExtension(filename: string): string {
  const parts = filename.toLowerCase().split('.');
  return parts.length > 1 ? (parts.pop() ?? '') : '';
}

function getMatchingViewers(
  file: FileViewerFile,
  viewers: FileViewer[]
): FileViewer[] {
  function matcher(pattern: string, mimeType?: string): boolean {
    if (!mimeType) return false;
    if (pattern.endsWith('/*')) {
      return mimeType.startsWith(pattern.slice(0, -1));
    }
    return pattern === mimeType;
  }

  return (
    viewers
      // filter on extensions / mime types
      .filter(
        (viewer) =>
          viewer.extensions.includes(file.extension) ||
          viewer.mimeTypes.some((m) => matcher(m, file.mimeType))
      )
      // filter on max size if that is an issue
      .filter(
        (viewer) =>
          !viewer.maxSize ||
          file.size === undefined ||
          file.size <= viewer.maxSize
      )
      .sort((a, b) => b.priority - a.priority)
  );
}

export function useFileViewerRegistry() {
  const pluginViewers = usePluginUIFeature<FileViewerUIFeature>({
    featureType: 'file_viewer',
    context: {}
  });

  const viewers: FileViewer[] = useMemo(() => {
    const fromPlugins: FileViewer[] = pluginViewers.map(
      ({ options, func }) => ({
        key: `${options.plugin_name}-${options.key}`,
        title: options.title,
        icon: options.icon,
        pluginName: options.plugin_name,
        extensions: options.options?.extensions ?? [],
        mimeTypes: options.options?.mime_types ?? [],
        priority: options.options?.priority ?? 100,
        maxSize: options.options?.max_size,
        func
      })
    );

    return [...fromPlugins, ...builtinFileViewers()];
  }, [pluginViewers]);

  const getViewers = useCallback(
    (file: FileViewerFile) => getMatchingViewers(file, viewers),
    [viewers]
  );

  return { viewers, getViewers };
}

export function useFileBlobLoader(file: FileViewerFile, signal?: AbortSignal) {
  const api = useApi();
  const cache = useRef<{ signal?: AbortSignal; promise: Promise<Blob> } | null>(
    null
  );

  return useCallback(() => {
    if (!cache.current || cache.current.signal !== signal) {
      const origin = new URL(file.url).origin;
      const serverOrigin = new URL(useLocalState.getState().getHost()).origin;
      const trusted =
        origin === serverOrigin || origin === window.location.origin;

      // ensure we do not leak credentials
      const promise = trusted
        ? api
            .get(file.url, { responseType: 'blob', signal })
            .then((response) => response.data as Blob)
        : fetch(file.url, { signal, credentials: 'omit' }).then((r) => {
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            return r.blob();
          });

      cache.current = { signal, promise };
    }
    return cache.current.promise;
  }, [api, file.url, signal]);
}
