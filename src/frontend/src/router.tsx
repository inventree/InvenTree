import {
  Navigate,
  Route,
  type RouteObject,
  Routes,
  createRoutesFromChildren,
  matchRoutes
} from 'react-router';

import { EagerLoadable, PreloadableLoadable } from './functions/loading';
import { onLocaleReady } from './functions/localeReady';

// Lazy loaded pages
// These two are mutually exclusive and one of them is always needed
// immediately on initial load, so they're loaded eagerly rather than via
// Loadable/lazy - see EagerLoadable for why.
export const LayoutComponent = EagerLoadable(
  () => import('./components/nav/Layout')
);
export const LoginLayoutComponent = EagerLoadable(
  () => import('./pages/Auth/Layout')
);

export const PluginRoutes = PreloadableLoadable(
  () => import('./components/plugins/PluginRoutes')
);

export const Home = PreloadableLoadable(() => import('./pages/Index/Home'));

export const CompanyDetail = PreloadableLoadable(
  () => import('./pages/company/CompanyDetail')
);

export const CustomerDetail = PreloadableLoadable(
  () => import('./pages/company/CustomerDetail')
);

export const SupplierDetail = PreloadableLoadable(
  () => import('./pages/company/SupplierDetail')
);

export const ManufacturerDetail = PreloadableLoadable(
  () => import('./pages/company/ManufacturerDetail')
);

export const SupplierPartDetail = PreloadableLoadable(
  () => import('./pages/company/SupplierPartDetail')
);

export const ManufacturerPartDetail = PreloadableLoadable(
  () => import('./pages/company/ManufacturerPartDetail')
);

export const CategoryDetail = PreloadableLoadable(
  () => import('./pages/part/CategoryDetail')
);
export const PartDetail = PreloadableLoadable(
  () => import('./pages/part/PartDetail')
);

export const LocationDetail = PreloadableLoadable(
  () => import('./pages/stock/LocationDetail')
);
export const LocationTypeDetail = PreloadableLoadable(
  () => import('./pages/stock/LocationTypeDetail')
);

export const StockDetail = PreloadableLoadable(
  () => import('./pages/stock/StockDetail')
);

export const BuildIndex = PreloadableLoadable(
  () => import('./pages/build/BuildIndex')
);

export const BuildDetail = PreloadableLoadable(
  () => import('./pages/build/BuildDetail')
);

export const PurchasingIndex = PreloadableLoadable(
  () => import('./pages/purchasing/PurchasingIndex')
);

export const PurchaseOrderDetail = PreloadableLoadable(
  () => import('./pages/purchasing/PurchaseOrderDetail')
);

export const SalesIndex = PreloadableLoadable(
  () => import('./pages/sales/SalesIndex')
);

export const SalesOrderDetail = PreloadableLoadable(
  () => import('./pages/sales/SalesOrderDetail')
);

export const SalesOrderShipmentDetail = PreloadableLoadable(
  () => import('./pages/sales/SalesOrderShipmentDetail')
);

export const ReturnOrderDetail = PreloadableLoadable(
  () => import('./pages/sales/ReturnOrderDetail')
);

export const TransferOrderDetail = PreloadableLoadable(
  () => import('./pages/stock/TransferOrderDetail')
);

export const Scan = PreloadableLoadable(() => import('./pages/Index/Scan'));

export const ErrorPage = PreloadableLoadable(() => import('./pages/ErrorPage'));

export const Notifications = PreloadableLoadable(
  () => import('./pages/Notifications')
);

export const UserSettings = PreloadableLoadable(
  () => import('./pages/Index/Settings/UserSettings')
);

export const SystemSettings = PreloadableLoadable(
  () => import('./pages/Index/Settings/SystemSettings')
);

export const AdminCenter = PreloadableLoadable(
  () => import('./pages/Index/Settings/AdminCenter/Index')
);

// Core object
export const CoreIndex = PreloadableLoadable(
  () => import('./pages/core/CoreIndex')
);
export const UserDetail = PreloadableLoadable(
  () => import('./pages/core/UserDetail')
);
export const GroupDetail = PreloadableLoadable(
  () => import('./pages/core/GroupDetail')
);

export const NotFound = PreloadableLoadable(
  () => import('./components/errors/NotFound')
);

// Auth
export const Login = PreloadableLoadable(() => import('./pages/Auth/Login'));
// LoggedIn is the auth-check gateway hit by every fresh, unauthenticated
// page load (redirected to from ProtectedRoute) - load it eagerly too.
export const LoggedIn = EagerLoadable(() => import('./pages/Auth/LoggedIn'));

// These three are all needed within the first render pass or two of any
// fresh page load, so start fetching them as soon as it's safe to (i.e. as
// soon as the active locale is set) rather than waiting for each to mount
// in turn - mounting only happens after the previous one in the chain has
// already rendered and redirected, so waiting for mount compounds several
// round trips of otherwise-avoidable latency.
onLocaleReady(() => {
  LayoutComponent.preload();
  LoginLayoutComponent.preload();
  LoggedIn.preload();
});
export const Logout = PreloadableLoadable(() => import('./pages/Auth/Logout'));
export const Register = PreloadableLoadable(
  () => import('./pages/Auth/Register')
);
export const Mfa = PreloadableLoadable(() => import('./pages/Auth/MFA'));
export const MfaSetup = PreloadableLoadable(
  () => import('./pages/Auth/MFASetup')
);
export const ProviderSignup = PreloadableLoadable(
  () => import('./pages/Auth/ProviderSignup')
);
export const ChangePassword = PreloadableLoadable(
  () => import('./pages/Auth/ChangePassword')
);
export const Reset = PreloadableLoadable(() => import('./pages/Auth/Reset'));
export const ResetPassword = PreloadableLoadable(
  () => import('./pages/Auth/ResetPassword')
);
export const VerifyEmail = PreloadableLoadable(
  () => import('./pages/Auth/VerifyEmail'),
  true,
  true
);

// Routes
export const routes = (
  <Routes>
    <Route path='*' element={<NotFound />} errorElement={<ErrorPage />} />
    <Route path='/' element={<LayoutComponent />} errorElement={<ErrorPage />}>
      <Route index element={<Home />} />,
      <Route path='home/' element={<Home />} />,
      <Route path='notifications/*' element={<Notifications />} />,
      <Route path='scan/' element={<Scan />} />,
      <Route path='settings/'>
        <Route index element={<Navigate to='admin/' />} />
        <Route path='admin/*' element={<AdminCenter />} />
        <Route path='system/*' element={<SystemSettings />} />
        <Route path='user/*' element={<UserSettings />} />
      </Route>
      <Route path='part/'>
        <Route index element={<Navigate to='category/index/' />} />
        <Route path='category/:id?/*' element={<CategoryDetail />} />
        <Route path=':id/*' element={<PartDetail />} />
      </Route>
      <Route path='stock/'>
        <Route index element={<Navigate to='location/index/' />} />
        <Route path='location/:id?/*' element={<LocationDetail />} />
        <Route path='location-type/:id/*' element={<LocationTypeDetail />} />
        <Route path='item/:id/*' element={<StockDetail />} />
        <Route path='transfer-order/:id/*' element={<TransferOrderDetail />} />
      </Route>
      <Route path='manufacturing/'>
        <Route index element={<Navigate to='index/' />} />
        <Route path='index/*' element={<BuildIndex />} />
        <Route path='build-order/:id/*' element={<BuildDetail />} />
      </Route>
      <Route path='purchasing/'>
        <Route index element={<Navigate to='index/' />} />
        <Route path='index/*' element={<PurchasingIndex />} />
        <Route path='purchase-order/:id/*' element={<PurchaseOrderDetail />} />
        <Route path='supplier/:id/*' element={<SupplierDetail />} />
        <Route path='supplier-part/:id/*' element={<SupplierPartDetail />} />
        <Route path='manufacturer/:id/*' element={<ManufacturerDetail />} />
        <Route
          path='manufacturer-part/:id/*'
          element={<ManufacturerPartDetail />}
        />
      </Route>
      <Route path='company/:id/*' element={<CompanyDetail />} />
      <Route path='sales/'>
        <Route index element={<Navigate to='index/' />} />
        <Route path='index/*' element={<SalesIndex />} />
        <Route path='sales-order/:id/*' element={<SalesOrderDetail />} />
        <Route path='shipment/:id/*' element={<SalesOrderShipmentDetail />} />
        <Route path='return-order/:id/*' element={<ReturnOrderDetail />} />
        <Route path='customer/:id/*' element={<CustomerDetail />} />
      </Route>
      <Route path='core/'>
        <Route index element={<Navigate to='index/' />} />
        <Route path='index/*' element={<CoreIndex />} />
        <Route path='user/:id/*' element={<UserDetail />} />
        <Route path='group/:id/*' element={<GroupDetail />} />
      </Route>
      <Route path='plugin/*' element={<PluginRoutes />} />
    </Route>
    <Route
      path='/'
      element={<LoginLayoutComponent />}
      errorElement={<ErrorPage />}
    >
      <Route path='/login' element={<Login />} />,
      <Route path='/logged-in' element={<LoggedIn />} />
      <Route path='/logout' element={<Logout />} />,
      <Route path='/register' element={<Register />} />,
      <Route path='/mfa' element={<Mfa />} />,
      <Route path='/mfa-setup' element={<MfaSetup />} />,
      <Route path='/provider-signup' element={<ProviderSignup />} />,
      <Route path='/change-password' element={<ChangePassword />} />
      <Route path='/reset-password' element={<Reset />} />
      <Route path='/set-password' element={<ResetPassword />} />
      <Route path='/verify-email/:key' element={<VerifyEmail />} />
    </Route>
  </Routes>
);

let routeObjects: RouteObject[] | null = null;

/**
 * Start fetching the page chunk(s) for the given (basename-relative) path,
 * without rendering anything.
 *
 * Used during the initial login check: the requested page is otherwise only
 * fetched once the whole auth / global-state chain has completed and the
 * user has been redirected back to it.
 */
export function preloadRoute(path: string) {
  routeObjects ??= createRoutesFromChildren(routes.props.children);

  for (const match of matchRoutes(routeObjects, path) ?? []) {
    const component = (match.route.element as any)?.type;
    component?.preload?.()?.catch(() => {
      // Ignore preload failures - the route will retry when rendered
    });
  }
}
