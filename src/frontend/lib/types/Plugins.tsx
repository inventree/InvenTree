import type { I18n } from '@lingui/core';
import type { MantineColorScheme, MantineTheme } from '@mantine/core';
import type { QueryClient } from '@tanstack/react-query';
import type { AxiosInstance } from 'axios';
import type { JSX } from 'react';
import type { NavigateFunction } from 'react-router-dom';
import type { ModelDict } from '../enums/ModelInformation';
import type { ModelType } from '../enums/ModelType';
import type { setRenderProps } from '../states/types';
import type { DetailsTableProps } from './Details';
import type {
  ApiFormModalProps,
  ApiFormProps,
  BulkEditApiFormModalProps,
  StockOperationProps
} from './Forms';
import type { UseModalReturn } from './Modals';
import type {
  RemoteInstanceProps,
  RenderInlineModelProps,
  RenderInstanceProps,
  ThumbnailProps,
  UseInstanceResult,
  useInstanceProps
} from './Rendering';
import type { SettingsStateProps } from './Settings';
import type { InvenTreeTableRenderProps } from './Tables';
import type { UserStateProps } from './User';

export interface PluginProps {
  name: string;
  slug: string;
  version: null | string;
}

export interface PluginVersion {
  inventree: string;
  react: string;
  reactDom: string;
  mantine: string;
}

export type StockAdjustmentFormsContext = {
  addStock: (props: StockOperationProps) => UseModalReturn;
  assignStock: (props: StockOperationProps) => UseModalReturn;
  changeStatus: (props: StockOperationProps) => UseModalReturn;
  countStock: (props: StockOperationProps) => UseModalReturn;
  deleteStock: (props: StockOperationProps) => UseModalReturn;
  mergeStock: (props: StockOperationProps) => UseModalReturn;
  removeStock: (props: StockOperationProps) => UseModalReturn;
  transferStock: (props: StockOperationProps) => UseModalReturn;
  returnStock: (props: StockOperationProps) => UseModalReturn;
};

export type InvenTreeFormsContext = {
  bulkEdit: (props: BulkEditApiFormModalProps) => UseModalReturn;
  create: (props: ApiFormModalProps) => UseModalReturn;
  delete: (props: ApiFormModalProps) => UseModalReturn;
  edit: (props: ApiFormModalProps) => UseModalReturn;
  editApiForm: (props: { id?: string; props: ApiFormProps }) => React.ReactNode;
  openCreate: (props: ApiFormModalProps) => string;
  openEdit: (props: ApiFormModalProps) => string;
  openDelete: (props: ApiFormModalProps) => string;
  close: (id: string) => void;
  stockActions: StockAdjustmentFormsContext;
};

export type InvenTreeTablesContext<T extends Record<string, any>> = {
  renderTable: (props: InvenTreeTableRenderProps<T>) => React.ReactNode;
};

/**
 * Properties for rendering a grid of item details, in the standard format
 *
 * @param tables - The details tables to display (each with its own item and fields)
 * @param children - Optional additional content (e.g. an image) to display in the grid
 */
export type DetailsRenderProps = {
  tables: DetailsTableProps[];
  children?: React.ReactNode;
};

/**
 * A set of functions for rendering standard page layout elements
 *
 * @param renderDetails - Render a grid of item details, in the same format as the "Details" panel of built-in pages
 */
export type InvenTreeLayoutContext = {
  renderDetails: (props: DetailsRenderProps) => React.ReactNode;
};

export type ImporterDrawerContext = {
  open: (sessionId: number, options?: { onClose?: () => void }) => void;
  close: () => void;
  isOpen: () => boolean;
  sessionId: () => number | null;
};

export type PreviewDrawerContext = {
  open: (
    modelType: ModelType,
    id?: number,
    instance?: any,
    onClose?: () => void
  ) => void;
  close: () => void;
  isOpen: () => boolean;
};

/**
 * A set of properties which are passed to a plugin,
 * for rendering an element in the user interface.
 *
 * @param version - The version of the running InvenTree software stack
 * @param api - The Axios API instance (see ../states/ApiState.tsx)
 * @param queryClient - The Tanstack QueryClient instance (see ../states/QueryState.tsx)
 * @param user - The current user instance (see ../states/UserState.tsx)
 * @param userSettings - The current user settings (see ../states/SettingsState.tsx)
 * @param globalSettings - The global settings (see ../states/SettingsState.tsx)
 * @param modelInformation - A dictionary of available model information
 * @param useInstance - A hook for loading a single model instance from the API (see ../hooks/UseInstance.tsx)
 * @param renderInstance - A component function for rendering a model instance
 * @param host - The current host URL
 * @param i18n - The i18n instance for translations (from @lingui/core)
 * @param locale - The current locale string (e.g. 'en' / 'de')
 * @param navigate - The navigation function (see react-router-dom)
 * @param theme - The current Mantine theme
 * @param colorScheme - The current Mantine color scheme (e.g. 'light' / 'dark')
 * @param forms - A set of functions for opening various API forms (see ../components/Forms.tsx)
 * @param tables - A set of functions for rendering API tables
 * @param layout - A set of functions for rendering standard page layout elements (may be undefined for older server versions)
 * @param importer - A set of functions for controlling the global importer drawer (see ../components/importer/GlobalImporterDrawer.tsx)
 * @param preview - A set of functions for controlling the global preview drawer (see ../components/previews/GlobalPreviewDrawer.tsx)
 * @param model - The model type associated with the rendered component (if applicable)
 * @param id - The ID (primary key) of the model instance for the plugin (if applicable)
 * @param instance - The model instance data (if available)
 * @param reloadContent - A function which can be called to reload the plugin content
 * @param reloadInstance - A function which can be called to reload the model instance
 * @param context - Any additional context data which may be passed to the plugin.
 *   For custom routes, this includes the route parameters (see PluginRouteContext)
 */
export type InvenTreePluginContext = {
  version: PluginVersion;
  api: AxiosInstance;
  queryClient: QueryClient;
  user: UserStateProps;
  userSettings: SettingsStateProps;
  globalSettings: SettingsStateProps;
  modelInformation: ModelDict;
  useInstance: (props: useInstanceProps) => UseInstanceResult;
  renderInstance: (props: Readonly<RenderInstanceProps>) => React.ReactNode;
  renderRemoteInstance: (
    props: Readonly<RemoteInstanceProps>
  ) => React.ReactNode;
  renderInlineModel: (
    props: Readonly<RenderInlineModelProps>
  ) => React.ReactNode;
  thumbnail: (props: Readonly<ThumbnailProps>) => JSX.Element;
  host: string;
  i18n: I18n;
  locale: string;
  navigate: NavigateFunction;
  theme: MantineTheme;
  colorScheme: MantineColorScheme;
  forms: InvenTreeFormsContext;
  stateFnc: {
    setRenderer: setRenderProps;
  };
  tables: InvenTreeTablesContext<any>;
  layout?: InvenTreeLayoutContext;
  importer: ImporterDrawerContext;
  preview: PreviewDrawerContext;
  model?: ModelType | string;
  id?: string | number | null;
  instance?: any;
  reloadContent?: () => void;
  reloadInstance?: () => void;
  context?: any;
};

/**
 * Additional context data provided to a plugin which renders a custom route.
 * Available as `context.context` within the plugin context.
 *
 * @param pathParams - The route parameters, e.g. { pk: '1' } for a route path 'item/:pk'.
 *   For a path ending in '/*', the remainder of the URL is provided as pathParams['*']
 */
export type PluginRouteContext = {
  pathParams: Record<string, string | undefined>;
};

/*
 * The version of the InvenTree plugin context interface.
 * This number should be incremented if the interface changes.
 */

// @ts-ignore
export const INVENTREE_PLUGIN_VERSION: string = __INVENTREE_LIB_VERSION__;
// @ts-ignore
export const INVENTREE_REACT_VERSION: string = __INVENTREE_REACT_VERSION__;
// @ts-ignore
export const INVENTREE_REACT_DOM_VERSION: string =
  // @ts-ignore
  __INVENTREE_REACT_DOM_VERSION__;
// @ts-ignore
export const INVENTREE_MANTINE_VERSION: string = __INVENTREE_MANTINE_VERSION__;
