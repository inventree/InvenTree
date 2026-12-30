import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import type { ModelFeature } from '@lib/enums/ModelFeature';
import type { ModelType } from '@lib/enums/ModelType';
import type { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import type { SettingsStateProps } from '@lib/types/Settings';
import type { UserStateProps } from '@lib/types/User';
import { api } from '../App';
import { useUserState } from './UserState';

export type ModelFeatureLookup = Record<ModelType | string, ModelFeatureRef[]>;
export type ModelFeatureRef = ModelFeature | (string & {});

export type ModelToggleLookup = Record<
  ModelType | string,
  {
    role: UserRoles | null;
    setting: string | null;
  }
>;

interface ModelFeatureStateProps {
  features?: ModelFeatureLookup;
  toggles?: ModelToggleLookup;
  roleSettings?: Record<string, string>;
  fetchFeatures: () => Promise<void>;
  hasFeature: (model: ModelType | string, feature: ModelFeatureRef) => boolean;
  getRoleSetting: (role: UserRoles) => string | undefined;
}

/**
 * State for tracking which generic features each model type supports.
 * This is static per server instance, so is fetched once with the global states.
 */
export const useModelFeatureState = create<ModelFeatureStateProps>()(
  persist(
    (set, get) => ({
      features: undefined,
      toggles: undefined,
      roleSettings: undefined,
      fetchFeatures: async () => {
        const { isLoggedIn } = useUserState.getState();

        if (!isLoggedIn()) {
          return;
        }

        // Feature information is provided by the content type API
        await api
          .get(apiUrl(ApiEndpoints.content_type_list), {
            params: { features: true }
          })
          .then((response) => {
            const lookup: ModelFeatureLookup = {};
            const toggles: ModelToggleLookup = {};
            const roleSettings: Record<string, string> = {};

            for (const contentType of response.data ?? []) {
              lookup[contentType.model] = contentType.features ?? [];

              if (contentType.role || contentType.feature_setting) {
                toggles[contentType.model] = {
                  role: contentType.role ?? null,
                  setting: contentType.feature_setting ?? null
                };

                if (contentType.role && contentType.feature_setting) {
                  roleSettings[contentType.role] = contentType.feature_setting;
                }
              }
            }

            set({
              features: lookup,
              toggles: toggles,
              roleSettings: roleSettings
            });
          })
          .catch(() => {
            console.error('ERR: Error fetching model feature information');
          });
      },
      hasFeature: (model: ModelType | string, feature: ModelFeatureRef) => {
        return get().features?.[model]?.includes(feature) ?? false;
      },
      getRoleSetting: (role: UserRoles) => {
        return get().roleSettings?.[role];
      }
    }),
    {
      name: 'model-feature-state',
      version: 2,
      storage: createJSONStorage(() => sessionStorage),
      partialize: (state) => ({
        features: state.features,
        toggles: state.toggles,
        roleSettings: state.roleSettings
      })
    }
  )
);

export function isModelEnabled(
  model: ModelType | string,
  user: UserStateProps,
  globalSettings: SettingsStateProps,
  features: ModelFeatureStateProps
) {
  const toggle = features.toggles?.[model];
  if (!toggle) {
    return true;
  }
  // check user role and setting visibility
  if (
    toggle.role &&
    !user.hasViewVisible(
      toggle.role,
      toggle.setting ?? undefined,
      globalSettings
    )
  ) {
    return false;
  }
  return true;
}

const EMPTY_FEATURES: ModelFeatureRef[] = [];

/**
 * Hook to get list of features for given model type.
 * Returns an empty list if the model is unknown, or the information is not (yet) loaded.
 */
export function useModelFeatures(
  model: ModelType | string | undefined
): ModelFeatureRef[] {
  return useModelFeatureState(
    (state) => (model ? state.features?.[model] : undefined) ?? EMPTY_FEATURES
  );
}
