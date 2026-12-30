import { setFormattingLocaleResolver } from '@lib/functions/Formatting';
import type { RegionalLocaleInfo } from '@lib/types/User';
import { useServerApiState } from '../states/ServerApiState';
import { useUserSettingsState } from '../states/SettingsStates';
import { useUserState } from '../states/UserState';

const fallbackLocale: RegionalLocaleInfo = {
  code: 'en-US',
  first_day: 0,
  weekend_days: [0, 6],
  minimal_days: 1
};

function resolveLocale(
  profile: RegionalLocaleInfo | undefined,
  server: RegionalLocaleInfo | null,
  language: string | null
): RegionalLocaleInfo {
  for (const info of [
    profile,
    server,
    { ...fallbackLocale, code: language },
    fallbackLocale
  ]) {
    const code = info?.code;
    if (!code) continue;
    try {
      const canonical = Intl.getCanonicalLocales(code.replaceAll('_', '-'))[0];
      if (Intl.DateTimeFormat.supportedLocalesOf([canonical]).length) {
        return { ...info, code: canonical };
      }
    } catch {
      // Older servers or persisted server information may contain a language alias.
    }
  }
  return fallbackLocale;
}

export function getRegionalLocale(): string {
  const { user, is_authed } = useUserState.getState();
  const { server } = useServerApiState.getState();
  return resolveLocale(
    is_authed ? user?.profile?.regional_locale_info : undefined,
    server.regional_locale_info,
    server.default_regional_locale || server.default_locale
  ).code;
}

export function useRegionalLocale(): RegionalLocaleInfo {
  const profile = useUserState((state) =>
    state.is_authed ? state.user?.profile?.regional_locale_info : undefined
  );
  const server = useServerApiState((state) => state.server);
  return resolveLocale(
    profile,
    server.regional_locale_info,
    server.default_regional_locale || server.default_locale
  );
}

export function useRegionalDateFormat() {
  return useUserSettingsState(
    (state) => state.lookup.DATE_DISPLAY_FORMAT === 'locale'
  );
}

export function regionalDateInputFormat(locale: string): string {
  const tokens: Record<string, string> = {
    year: 'YYYY',
    month: 'MM',
    day: 'DD'
  };
  return new Intl.DateTimeFormat(locale, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    calendar: 'gregory',
    numberingSystem: 'latn'
  })
    .formatToParts(new Date(2024, 10, 23))
    .map((part) => tokens[part.type] ?? `[${part.value}]`)
    .join('');
}

setFormattingLocaleResolver(getRegionalLocale);
