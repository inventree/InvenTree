import {
  ModelInformationDict,
  type ModelInformationInterface
} from '@lib/enums/ModelInformation';
import type { ModelType } from '@lib/enums/ModelType';

/*
 * Extract model definition given the provided type - returns translatable strings for labels as string, not functions
 * @param type - ModelType to extract information from
 * @returns ModelInformationInterface, or undefined if the model type is not known to the frontend
 *   (e.g. a model type defined by a plugin)
 */
export function getModelInfo(
  type: ModelType | string
): ModelInformationInterface | undefined {
  const info = ModelInformationDict[type as ModelType];

  if (!info) {
    return undefined;
  }

  return {
    ...info,
    label: info.label(),
    label_multiple: info.label_multiple()
  };
}
