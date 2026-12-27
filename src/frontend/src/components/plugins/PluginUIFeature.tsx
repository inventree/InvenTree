import { t } from '@lingui/core/macro';
import { Alert, Stack, Text } from '@mantine/core';
import { IconExclamationCircle } from '@tabler/icons-react';
import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  useState
} from 'react';

import type { TemplateI } from '../../tables/settings/TemplateTable';
import type {
  EditorComponent,
  PreviewAreaComponent,
  PreviewAreaRef
} from '../editors/TemplateEditor/TemplateEditor';
import type {
  PluginUIFuncWithoutInvenTreeContextType,
  TemplateEditorUIFeature,
  TemplatePreviewUIFeature
} from './PluginUIFeatureTypes';

/**
 * Enumeration for available plugin UI feature types.
 */
export enum PluginUIFeatureType {
  spotlight_action = 'spotlight_action',
  dashboard = 'dashboard',
  panel = 'panel',
  template_editor = 'template_editor',
  template_preview = 'template_preview',
  navigation = 'navigation',
  primary_action = 'primary_action',
  route = 'route',
  table_action = 'table_action',
  file_viewer = 'file_viewer'
}

/**
 * Type definition for a UI component which can be loaded via plugin.
 * Ref: src/backend/InvenTree/plugin/base/ui/serializers.py:PluginUIFeatureSerializer
 *
 * @param plugin_name: The name of the plugin
 * @param feature_type: The type of the UI feature (see PluginUIFeatureType)
 * @param key: The unique key for the feature (used to identify the feature in the DOM)
 * @param title: The title of the feature (human readable)
 * @param description: A description of the feature (human readable, optional)
 * @param options: Additional options for the feature (optional, depends on the feature type)
 * @param context: Additional context data passed to the rendering function (optional)
 * @param source: The source of the feature (must point to an accessible javascript module)
 *
 */
export interface PluginUIFeature {
  plugin_name: string;
  feature_type: PluginUIFeatureType;
  key: string;
  title: string;
  description?: string;
  icon?: string;
  options?: any;
  context?: any;
  source: string;
}

export const getPluginTemplateEditor = (
  func: PluginUIFuncWithoutInvenTreeContextType<TemplateEditorUIFeature>,
  template: TemplateI
) =>
  forwardRef((props, ref) => {
    const elRef = useRef<HTMLDivElement | null>(null);
    const [error, setError] = useState<string | undefined>(undefined);

    const initialCodeRef = useRef<string | null>(null);
    const setCodeRef = useRef<((code: string) => void) | null>(null);
    const getCodeRef = useRef<(() => string) | null>(null);

    useImperativeHandle(ref, () => ({
      setCode: (code) => {
        // if the editor is not yet initialized, store the initial code in a ref to set it later
        if (setCodeRef.current) {
          setCodeRef.current(code);
        } else {
          initialCodeRef.current = code;
        }
      },
      getCode: () => getCodeRef.current?.()
    }));

    useEffect(() => {
      let unmountHandler: (() => void) | undefined;
      (async () => {
        try {
          unmountHandler = await func({
            ref: elRef.current!,
            registerHandlers: ({ getCode, setCode }) => {
              setCodeRef.current = setCode;
              getCodeRef.current = getCode;

              if (initialCodeRef.current) {
                setCode(initialCodeRef.current);
              }
            },
            template
          });
        } catch (error) {
          setError(t`Error occurred while rendering the template editor.`);
          console.error(error);
        }
      })();

      return () => {
        if (typeof unmountHandler === 'function') {
          unmountHandler();
        }
      };
    }, []);

    return (
      <Stack gap='xs' style={{ display: 'flex', flex: 1 }}>
        {error && (
          <Alert
            color='red'
            title={t`Error Loading Plugin Editor`}
            icon={<IconExclamationCircle />}
          >
            <Text>{error}</Text>
          </Alert>
        )}
        <div ref={elRef as any} style={{ display: 'flex', flex: 1 }} />
      </Stack>
    );
  }) as EditorComponent;

export const getPluginTemplatePreview = (
  func: PluginUIFuncWithoutInvenTreeContextType<TemplatePreviewUIFeature>,
  template: TemplateI
) =>
  forwardRef((props, ref) => {
    const elRef = useRef<HTMLDivElement | null>(null);
    const [error, setError] = useState<string | undefined>(undefined);

    const updatePreviewRef = useRef<PreviewAreaRef['updatePreview'] | null>(
      null
    );

    useImperativeHandle(ref, () => ({
      updatePreview: (...args) => {
        const updatePreview = updatePreviewRef.current;

        if (!updatePreview) {
          // The plugin has not registered its handler (yet):
          // fail, so that the editor does not assume the template was saved
          return Promise.reject(
            new Error(t`The template preview is not ready yet.`)
          );
        }

        return updatePreview(...args);
      }
    }));

    useEffect(() => {
      (async () => {
        try {
          func({
            ref: elRef.current!,
            registerHandlers: ({ updatePreview }) => {
              updatePreviewRef.current = updatePreview;
            },
            template
          });
        } catch (error) {
          setError(t`Error occurred while rendering the template preview.`);
          console.error(error);
        }
      })();
    }, []);

    return (
      <Stack gap='xs' style={{ display: 'flex', flex: 1 }}>
        {error && (
          <Alert
            color='red'
            title={t`Error Loading Plugin Preview`}
            icon={<IconExclamationCircle />}
          >
            <Text>{error}</Text>
          </Alert>
        )}
        <div ref={elRef as any} style={{ display: 'flex', flex: 1 }} />
      </Stack>
    );
  }) as PreviewAreaComponent;
