import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { apiUrl } from '@lib/functions/Api';
import type { UseInstanceResult, useInstanceProps } from '@lib/types/Rendering';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useMemo, useState } from 'react';
import { useApi } from '../contexts/ApiContext';

/**
 * Custom hook for loading a single instance of an instance from the API
 *
 * - Queries the API for a single instance of an object, and returns the result.
 * - Provides a callback function to refresh the instance
 *
 * To use this hook:
 * const { instance, refreshInstance } = useInstance(url: string, pk: number)
 */

export function useInstance<T = any>({
  endpoint,
  pk,
  params = {},
  defaultValue = {},
  pathParams,
  disabled,
  hasPrimaryKey = true,
  refetchOnMount = true,
  refetchOnWindowFocus = false,
  updateInterval
}: useInstanceProps): UseInstanceResult {
  const api = useApi();
  const queryClient = useQueryClient();

  // A memoized key to track changes in the params and pathParams
  const paramsKey = useMemo(() => {
    return JSON.stringify(params) + JSON.stringify(pathParams);
  }, [params, pathParams]);

  const instanceQuery = useQuery<T>({
    enabled: !disabled,
    queryKey: ['instance', endpoint, pk, paramsKey, disabled],
    retry: (failureCount, error: any) => {
      // If it's a 404, don't retry
      if (error.response?.status == 404) {
        return false;
      }

      // Otherwise, retry up to 3 times
      return failureCount < 3;
    },
    queryFn: async () => {
      if (disabled) {
        return defaultValue;
      }

      if (hasPrimaryKey) {
        if (
          pk == null ||
          pk == undefined ||
          pk.toString().length == 0 ||
          pk.toString() == '-1'
        ) {
          return defaultValue;
        }
      }

      const url = apiUrl(endpoint, pk, pathParams);

      return api
        .get(url, {
          timeout: 10000,
          params: params
        })
        .then((response) => {
          switch (response.status) {
            case 200:
              return response.data;
            default:
              return defaultValue;
          }
        });
    },
    refetchOnMount: refetchOnMount,
    refetchOnWindowFocus: refetchOnWindowFocus ?? false,
    refetchInterval: updateInterval
  });

  // Local copy of the instance data, which can be overridden via setInstance.
  // Initialized from the query data, so that cached data is available on the first render
  // (otherwise the page renders with the default value until the query refetches).
  const [instance, setInstance] = useState<T | undefined>(
    instanceQuery.data ?? defaultValue
  );

  // Keep the local copy in sync with the query data.
  // This is done during render (rather than in an effect) to prevent rendering stale data,
  // e.g. when the primary key changes, or a refetch returns new data.
  const [syncedData, setSyncedData] = useState<T | undefined>(
    instanceQuery.data
  );

  if (instanceQuery.data !== syncedData) {
    setSyncedData(instanceQuery.data);
    setInstance(instanceQuery.data ?? defaultValue);
  }

  const isLoaded = useMemo(() => {
    return (
      instanceQuery.isFetched &&
      instanceQuery.isSuccess &&
      !instanceQuery.isError
    );
  }, [instanceQuery]);

  const refetechInfo = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['instance-info'] });
    queryClient.invalidateQueries({
      queryKey: ['tabledata', apiUrl(ApiEndpoints.audit_log_list)]
    });
  }, [queryClient]);

  const refreshInstance = useCallback(() => {
    refetechInfo();
    instanceQuery.refetch();
  }, []);

  const refreshInstancePromise = useCallback(() => {
    refetechInfo();
    return instanceQuery.refetch();
  }, []);

  return {
    instance,
    setInstance,
    refreshInstance,
    refreshInstancePromise,
    instanceQuery,
    isLoaded
  };
}
