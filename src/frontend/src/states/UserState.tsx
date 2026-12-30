import type { AxiosResponse } from 'axios';
import { create } from 'zustand';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import type { ModelType } from '@lib/enums/ModelType';
import { UserPermissions, type UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import type { SettingsStateProps } from '@lib/types/Settings';
import type { UserProps, UserStateProps, UserTips } from '@lib/types/User';
import { api, setApiDefaults } from '../App';
import { clearCsrfCookie } from '../functions/auth';
import { useModelFeatureState } from './ModelFeatureState';
import { useServerApiState } from './ServerApiState';
import { useGlobalSettingsState } from './SettingsStates';

/**
 * Return true if the browser holds cookies which could indicate an existing session
 */
function hasAuthCookies(): boolean {
  return (
    document.cookie.includes('csrftoken') ||
    document.cookie.includes('sessionid')
  );
}

/*
 * A hint (stored in the browser) that the user was logged in when last seen.
 * The session cookie itself is HttpOnly, so it cannot be inspected directly;
 * this is used to decide whether it is worth requesting user data
 * speculatively, before the session check confirms the user is logged in.
 * It is only ever a hint - the session check remains authoritative.
 */
const SESSION_HINT_KEY = 'inventree-session-hint';

function setSessionHint(loggedIn: boolean) {
  try {
    if (loggedIn) {
      localStorage.setItem(SESSION_HINT_KEY, '1');
    } else {
      localStorage.removeItem(SESSION_HINT_KEY);
    }
  } catch {
    // Storage may be unavailable (e.g. disabled by the browser)
  }
}

function hasSessionHint(): boolean {
  try {
    return localStorage.getItem(SESSION_HINT_KEY) !== null;
  } catch {
    return false;
  }
}

/*
 * Fetch user data along with role/permission data in a single request -
 * the '?roles=true' param asks the API to include the same role and
 * permission data that used to require a separate request to user_me_roles.
 */
function requestUserData() {
  return api
    .get(apiUrl(ApiEndpoints.user_me), {
      params: { roles: true },
      timeout: 2000
    })
    .catch(() => undefined);
}

type UserStateRequests = {
  session?: Promise<AxiosResponse>;
  userData?: ReturnType<typeof requestUserData>;
};

/*
 * Requests started at application boot (see prefetchUserState), before the
 * initial login check itself is reached.
 */
let userPrefetch: (UserStateRequests & { created: number }) | null = null;

// Prefetched responses older than this are not used, as the session state
// may have changed since they were requested
const USER_PREFETCH_MAX_AGE_MS = 10000;

/**
 * Start the requests needed by the initial login check, as early as possible.
 *
 * Otherwise the login check only starts once the layout and login-check
 * pages have been loaded, leaving the network idle in the meantime.
 *
 * The responses are only *held* here: the user state is not changed until
 * the login check consumes them (via fetchInitialUserState), so this does
 * not change how (or whether) the login check runs.
 */
export function prefetchUserState() {
  if (userPrefetch || !hasAuthCookies()) {
    return;
  }

  const session = api.get(apiUrl(ApiEndpoints.auth_session));
  // Errors are handled when (and if) the response is consumed
  session.catch(() => {});

  userPrefetch = {
    created: Date.now(),
    session: session,
    userData: hasSessionHint() ? requestUserData() : undefined
  };
}

/*
 * Return (and forget) the prefetched requests, if still fresh
 */
function takeUserPrefetch(): UserStateRequests {
  const prefetch = userPrefetch;
  userPrefetch = null;

  if (!prefetch || Date.now() - prefetch.created > USER_PREFETCH_MAX_AGE_MS) {
    return {};
  }

  return prefetch;
}

/**
 * Forget any prefetched requests. Call this on logout, as the prefetched
 * responses may describe the session which has just been closed: if they were
 * consumed by a later login check, the user would appear to be logged in.
 */
export function discardUserPrefetch() {
  userPrefetch = null;
}

/**
 * Fetch the user state for the initial login check, using the requests
 * started by prefetchUserState (if any).
 */
export function fetchInitialUserState(): Promise<void> {
  return loadUserState(takeUserPrefetch());
}

/*
 * Check whether the current session is authenticated
 */
async function checkSession(session?: Promise<AxiosResponse>) {
  const { setAuthenticated } = useUserState.getState();

  // If neither the csrf or session cookies are available, we cannot fetch a token
  if (!hasAuthCookies()) {
    setAuthenticated(false);
    return;
  }

  await (session ?? api.get(apiUrl(ApiEndpoints.auth_session)))
    .then((response) => {
      if (response.status == 200 && response.data.meta.is_authenticated) {
        setAuthenticated(true);
      } else {
        setAuthenticated(false);
      }
    })
    .catch((err) => {
      // Capture any pending auth flow (e.g. a pending SSO provider signup)
      // reported alongside the failure, so callers can act on it.
      if (err?.response?.data?.data) {
        useServerApiState.getState().setAuthContext(err.response.data.data);
      }
      setAuthenticated(false);
    });
}

/*
 * Load the current user (and their roles), if authenticated
 */
async function loadUserState(requests: UserStateRequests = {}) {
  const { isAuthed, clearUserState, setUser } = useUserState.getState();

  let userData = requests.userData;

  if (!isAuthed()) {
    // If the user is likely to have an existing session, request the user
    // data alongside the session check rather than after it, to save a
    // round trip on page load. The user data is discarded (below) unless
    // the session check confirms that the user is authenticated.
    if (!userData && hasAuthCookies() && hasSessionHint()) {
      userData = requestUserData();
    }

    await checkSession(requests.session);
  }

  // If we still don't have a token, clear the user state and return
  if (!useUserState.getState().isAuthed()) {
    clearUserState();
    return;
  }

  const response = await (userData ?? requestUserData());

  if (response?.status !== 200) {
    clearUserState();
    return;
  }

  const user: UserProps = {
    pk: response.data.pk,
    first_name: response.data?.first_name ?? '',
    last_name: response.data?.last_name ?? '',
    email: response.data.email,
    username: response.data.username,
    groups: response.data.groups,
    profile: response.data.profile,
    tips: response.data.tips,
    roles: response.data?.roles ?? {},
    permissions: response.data?.permissions ?? {},
    is_staff: response.data?.is_staff ?? false,
    is_superuser: response.data?.is_superuser ?? false
  };
  setUser(user);
}

/**
 * Global user information state, using Zustand manager
 */
export const useUserState = create<UserStateProps>((set, get) => ({
  user: undefined,
  is_authed: false,
  done_tips: null,
  setTips: (tips: UserTips[] | null) => {
    const done_tips =
      tips?.filter((tip) => tip.finished === true).map((tip) => tip.tip_id) ??
      null;
    const user = get().user as UserProps;
    user.tips = tips;
    set({ done_tips: done_tips, user: user });
  },
  setAuthenticated: (authed = true) => {
    set({ is_authed: authed });
    setApiDefaults();
  },
  userId: () => {
    const user: UserProps = get().user as UserProps;
    return user?.pk;
  },
  username: () => {
    const user: UserProps = get().user as UserProps;

    if (user?.first_name || user?.last_name) {
      return `${user.first_name} ${user.last_name}`.trim();
    } else {
      return user?.username ?? '';
    }
  },
  setUser: (newUser: UserProps | undefined) => {
    const done_tips =
      newUser?.tips
        ?.filter((tip) => tip.finished === true)
        .map((tip) => tip.tip_id) ?? null;
    set({ user: newUser, done_tips: done_tips });
    setSessionHint(!!newUser?.pk);
  },
  getUser: () => get().user,
  clearUserState: () => {
    set({ user: undefined, is_authed: false });
    setSessionHint(false);
    clearCsrfCookie();
    setApiDefaults();
  },
  fetchUserToken: () => checkSession(),
  fetchUserState: () => loadUserState(),
  isAuthed: () => {
    return get().is_authed;
  },
  isLoggedIn: () => {
    if (!get().isAuthed()) {
      return false;
    }
    const user: UserProps = get().user as UserProps;
    return !!user && !!user.pk;
  },
  isStaff: () => {
    const user: UserProps = get().user as UserProps;
    return user?.is_staff ?? false;
  },
  isSuperuser: () => {
    const user: UserProps = get().user as UserProps;
    return user?.is_superuser ?? false;
  },
  checkUserRole: (role: UserRoles, permission: UserPermissions) => {
    // Check if the user has the specified permission for the specified role
    const user: UserProps = get().user as UserProps;

    if (!user) {
      return false;
    }

    if (user?.is_superuser) return true;
    if (user?.roles === undefined) return false;
    if (user?.roles[role] === undefined) return false;
    if (user?.roles[role] === null) return false;

    return user?.roles[role]?.includes(permission) ?? false;
  },
  hasDeleteRole: (role: UserRoles) => {
    return get().checkUserRole(role, UserPermissions.delete);
  },
  hasChangeRole: (role: UserRoles) => {
    return get().checkUserRole(role, UserPermissions.change);
  },
  hasAddRole: (role: UserRoles) => {
    return get().checkUserRole(role, UserPermissions.add);
  },
  hasViewRole: (role: UserRoles) => {
    return get().checkUserRole(role, UserPermissions.view);
  },
  hasViewVisible: (
    role: UserRoles,
    setting_name?: string,
    globalSettings?: SettingsStateProps
  ) => {
    if (!get().hasViewRole(role)) {
      return false;
    }

    // use provided setting_name and settings-array
    const viewSettingKey =
      setting_name ?? useModelFeatureState.getState().getRoleSetting(role);
    if (!viewSettingKey) {
      return true;
    }
    const settings = globalSettings ?? useGlobalSettingsState.getState();
    return settings.isSet(viewSettingKey);
  },
  checkUserPermission: (model: ModelType, permission: UserPermissions) => {
    // Check if the user has the specified permission for the specified model
    const user: UserProps = get().user as UserProps;

    if (!user) {
      return false;
    }

    if (user?.is_superuser) return true;

    if (user?.permissions === undefined) return false;
    if (user?.permissions[model] === undefined) return false;
    if (user?.permissions[model] === null) return false;

    return user?.permissions[model]?.includes(permission) ?? false;
  },
  hasDeletePermission: (model: ModelType) => {
    return get().checkUserPermission(model, UserPermissions.delete);
  },
  hasChangePermission: (model: ModelType) => {
    return get().checkUserPermission(model, UserPermissions.change);
  },
  hasAddPermission: (model: ModelType) => {
    return get().checkUserPermission(model, UserPermissions.add);
  },
  hasViewPermission: (model: ModelType) => {
    return get().checkUserPermission(model, UserPermissions.view);
  },
  // login state
  login_checked: false,
  setLoginChecked: (value) => {
    set({ login_checked: value });
  }
}));
