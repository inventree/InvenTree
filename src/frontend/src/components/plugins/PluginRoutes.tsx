import { useMemo } from 'react';
import { Route, Routes, useParams } from 'react-router-dom';

import type { InvenTreePluginContext } from '@lib/types/Plugins';
import { usePluginUIFeature } from '../../hooks/UsePluginUIFeature';
import type { RouteUIFeature } from './PluginUIFeatureTypes';
import RemoteComponent from './RemoteComponent';

import { useInvenTreeContext } from './PluginContext';

import NotFound from '../errors/NotFound';

/**
 * Render a single plugin route.
 *
 * Route parameters (e.g. ':pk' in the route path) are passed to the plugin
 * as `context.context.pathParams`, as plugins cannot access the react-router
 * context directly.
 */
function PluginRouteComponent({
  source,
  pluginContext
}: Readonly<{
  source: string;
  pluginContext: InvenTreePluginContext;
}>) {
  const params = useParams();

  // useParams() does not guarantee a stable object reference,
  // so key the context on the serialized parameter values
  const paramsKey = JSON.stringify(params);

  const context = useMemo<InvenTreePluginContext>(
    () => ({
      ...pluginContext,
      context: {
        ...pluginContext.context,
        pathParams: JSON.parse(paramsKey)
      }
    }),
    [pluginContext, paramsKey]
  );

  return (
    <RemoteComponent
      source={source}
      defaultFunctionName='getFeature'
      context={context}
    />
  );
}

export default function PluginRoutes() {
  const routes = usePluginUIFeature<RouteUIFeature>({
    featureType: 'route',
    context: {}
  });

  const pluginContext = useInvenTreeContext();

  return (
    <Routes>
      {routes.map((route) => (
        <Route
          key={route.options.key}
          path={`${route.options.plugin_name}/${route.options.options.path}`}
          element={
            <PluginRouteComponent
              source={route.options.source}
              pluginContext={pluginContext}
            />
          }
        />
      ))}

      <Route path='*' element={<NotFound />} />
    </Routes>
  );
}
