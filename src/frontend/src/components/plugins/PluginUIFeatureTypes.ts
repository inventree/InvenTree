import type { ModelType, PluginPanelKey } from '@lib/enums/ModelType';
import type { InvenTreeIconType } from '@lib/types/Icons';
import type { InvenTreePluginContext } from '@lib/types/Plugins';
import type { TemplateI } from '../../tables/settings/TemplateTable';
import type { TemplateEditorProps } from '../editors/TemplateEditor/TemplateEditor';
import type { PluginUIFeature } from './PluginUIFeature';

// #region  Type Helpers
export type BaseUIFeature = {
  featureType: string;
  requestContext: Record<string, any>;
  responseOptions: Record<string, any>;
  featureContext: Record<string, any>;
  featureReturnType: any;
};

export type PluginUIGetFeatureType<
  T extends BaseUIFeature,
  ServerContext extends Record<string, unknown>
> = (params: {
  featureContext: T['featureContext'];
  inventreeContext: InvenTreePluginContext;
  serverContext: ServerContext;
}) => T['featureReturnType'];

export type PluginUIFuncWithoutInvenTreeContextType<T extends BaseUIFeature> = (
  featureContext: T['featureContext']
) => T['featureReturnType'];

export type PluginUIFeatureAPIResponse<T extends BaseUIFeature> = {
  feature_type: T['featureType'];
  source: string;
} & T['responseOptions'];

// #region Types
export type TemplateEditorUIFeature = {
  featureType: 'template_editor';
  requestContext: {
    template_type: ModelType.labeltemplate | ModelType.reporttemplate;
    template_model: ModelType;
  };
  responseOptions: PluginUIFeature;
  featureContext: {
    ref: HTMLDivElement;
    registerHandlers: (handlers: {
      setCode: (code: string) => void;
      getCode: () => string;
    }) => void;
    template: TemplateI;
  };
  featureReturnType: (() => void) | undefined;
};

export type TemplatePreviewUIFeature = {
  featureType: 'template_preview';
  requestContext: {
    template_type: ModelType.labeltemplate | ModelType.reporttemplate;
    template_model: ModelType;
  };
  responseOptions: {
    key: string;
    title: string;
    icon: InvenTreeIconType;
  };
  featureContext: {
    ref: HTMLDivElement;
    template: TemplateI;
    registerHandlers: (handlers: {
      updatePreview: (
        code: string,
        previewItem: string,
        saveTemplate: boolean,
        templateEditorProps: TemplateEditorProps
      ) => void | Promise<void>;
    }) => void;
  };
  featureReturnType: undefined;
};

export type NavigationUIFeature = {
  featureType: 'navigation';
  requestContext: {};
  responseOptions: PluginUIFeature;
  featureContext: {};
  featureReturnType: undefined;
};

export type TableActionUIFeature = {
  featureType: 'table_action';
  requestContext: {
    location: string;
    model_type?: ModelType;
    table_url?: string;
    table_id?: string;
  };
  responseOptions: Omit<PluginUIFeature, 'options'> & {
    options?: { color?: string; requires_selection?: boolean };
  };
  featureContext: {
    selectedIds: (number | string)[];
    modelType?: ModelType;
    tableId?: string;
    tableUrl?: string;
    refreshTable: () => void;
    clearSelectedRecords: () => void;
  };
  featureReturnType: void | Promise<void>;
};

export type PrimaryActionUIFeature = {
  featureType: 'primary_action';
  requestContext: {
    location: string;
    target_model?: ModelType | PluginPanelKey;
    target_id?: number | string | null;
  };
  responseOptions: PluginUIFeature;
  featureContext: {};
  featureReturnType: undefined;
};

export type RouteUIFeature = BaseUIFeature & {
  featureType: 'route';
  requestContext: {};
  responseOptions: {
    path: string;
  };
  featureContext: {};
  featureReturnType: any;
};

export type FileViewerFile = {
  url: string; // Absolute URL
  filename: string;
  extension: string;
  mimeType?: string;
  size?: number; // in bytes, if possible to know
  modelType?: ModelType;
  modelId?: number;
};

export type FileViewerUIFeature = {
  featureType: 'file_viewer';
  requestContext: {};
  responseOptions: PluginUIFeature & {
    options: {
      extensions: string[];
      mime_types: string[];
      priority: number;
      max_size?: number;
    };
  };
  featureContext: {
    ref: HTMLDivElement;
    file: FileViewerFile;
    getBlob: () => Promise<Blob>;
    signal: AbortSignal;
  };
  featureReturnType:
    | undefined
    | (() => void)
    | Promise<undefined | (() => void)>;
};
