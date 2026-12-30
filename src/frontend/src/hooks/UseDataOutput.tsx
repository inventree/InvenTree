import useMonitorDataOutput from '@lib/hooks/MonitorDataOutput';
import { useApi } from '../contexts/ApiContext';
import { useLocalState } from '../states/LocalState';

/**
 * Hook for monitoring a data output process running on the server
 */
export default function useDataOutput({
  title,
  id,
  onComplete,
  onFailure
}: {
  title: string;
  id?: number;
  onComplete?: (data: any) => void;
  onFailure?: (data: any) => void;
}) {
  const api = useApi();
  const { getHost } = useLocalState.getState();

  return useMonitorDataOutput({
    api: api,
    title: title,
    id: id,
    hostname: getHost(),
    onComplete: onComplete,
    onFailure: onFailure
  });
}
