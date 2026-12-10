import type { ReactNode } from 'react';
import type { ModelType } from '../enums/ModelType';
import type { InvenTreeIconType } from './Icons';

/**
 * Type of hover badge which can be displayed against a details field
 */
export type DetailsFieldBadgeType = 'owner' | 'user' | 'group';

/**
 * Return type for a custom details field value formatter
 */
export type DetailsFieldValueFormatterReturn =
  | string
  | number
  | null
  | ReactNode;

type StringDetailField =
  | {
      type: 'string' | 'text';
      unit?: boolean;
    }
  | {
      type: 'date';
      unit?: boolean;
      showTime?: boolean;
    };

type NumberDetailField = {
  type: 'number';
  unit?: boolean;
};

type BooleanField = {
  type: 'boolean';
};

type LinkDetailField = {
  type: 'link';
  link?: boolean;
} & (InternalLinkField | ExternalLinkField);

type InternalLinkField = {
  model: ModelType;
  model_field?: string;
  model_formatter?: (value: any) => string;
  model_filters?: any;
  backup_value?: string;
};

type ExternalLinkField = {
  external: true;
};

type ProgressBarField = {
  type: 'progressbar';
  progress: number;
  total: number;
};

type StatusField = {
  type: 'status';
  model: ModelType;
};

/**
 * Definition of a single field displayed in a details table
 *
 * @param name - The name of the field (a dot-separated path into the item data)
 * @param label - The label to display for the field
 * @param type - The type of the field, which determines how the value is rendered
 * @param hidden - If true, the field is not displayed
 * @param icon - The icon to display against the field (defaults to the field name)
 * @param tooltip - Optional tooltip text
 * @param badge - Optional hover badge type (for owner / user / group fields)
 * @param copy - If true, a copy button is displayed for the field value
 * @param value_formatter - Optional function to provide a custom display value
 */
export type DetailsField = {
  hidden?: boolean;
  icon?: keyof InvenTreeIconType;
  name: string;
  label?: string;
  tooltip?: string;
  badge?: DetailsFieldBadgeType;
  copy?: boolean;
  value_formatter?: () => DetailsFieldValueFormatterReturn;
} & (
  | NumberDetailField
  | StringDetailField
  | BooleanField
  | LinkDetailField
  | ProgressBarField
  | StatusField
);

/**
 * Properties for rendering a table of item details
 *
 * @param item - The data item to display
 * @param fields - The fields to display for the item
 * @param title - Optional title for the table
 * @param showIcons - If true, display an icon against each field (default = true)
 */
export interface DetailsTableProps {
  item: any;
  fields: DetailsField[];
  title?: string;
  showIcons?: boolean;
}
