import { msg } from '@lingui/core/macro';
import { Trans } from '@lingui/react';
import {
  MantineProvider,
  type MantineThemeOverride,
  createTheme
} from '@mantine/core';
import { DatesProvider, type DayOfWeek } from '@mantine/dates';
import { ModalsProvider } from '@mantine/modals';
import { Notifications } from '@mantine/notifications';
import dayjs from 'dayjs';
import { ContextMenuProvider } from 'mantine-contextmenu';
import type { JSX } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { AboutInvenTreeModal } from '../components/modals/AboutInvenTreeModal';
import { HotkeyModal } from '../components/modals/HotkeyModal';
import { LicenseModal } from '../components/modals/LicenseModal';
import { QrModal } from '../components/modals/QrModal';
import { ServerInfoModal } from '../components/modals/ServerInfoModal';
import { useLocalState } from '../states/LocalState';
import { useGlobalSettingsState } from '../states/SettingsStates';
import { LanguageContext } from './LanguageContext';
import { useRegionalLocale } from './RegionalLocaleContext';
import { colorSchema } from './colorSchema';

export function ThemeContext({
  children
}: Readonly<{ children: JSX.Element }>) {
  const [userTheme] = useLocalState(useShallow((state) => [state.userTheme]));
  const regionalLocale = useRegionalLocale();
  const weekStart = useGlobalSettingsState(
    (state) => state.lookup.WEEK_STARTS_ON
  );
  const firstDay =
    weekStart === 'locale'
      ? regionalLocale.first_day
      : Number.parseInt(weekStart || '1', 10);
  const dateLabel = (options: Intl.DateTimeFormatOptions) => (date: string) =>
    new Intl.DateTimeFormat(regionalLocale.code, options).format(
      dayjs(date).toDate()
    );
  const calendarFormats = {
    monthLabelFormat: dateLabel({ month: 'long', year: 'numeric' }),
    weekdayFormat: dateLabel({ weekday: 'short' }),
    monthsListFormat: dateLabel({ month: 'short' }),
    yearsListFormat: dateLabel({ year: 'numeric' })
  };
  const decimalSeparator =
    new Intl.NumberFormat(regionalLocale.code)
      .formatToParts(1.1)
      .find((part) => part.type === 'decimal')?.value || '.';

  let customUserTheme: MantineThemeOverride | undefined = undefined;

  // Theme
  try {
    customUserTheme = createTheme({
      primaryColor: userTheme.primaryColor,
      white: userTheme.whiteColor,
      black: userTheme.blackColor,
      defaultRadius: userTheme.radius,
      components: {
        DateInput: { defaultProps: calendarFormats },
        DateTimePicker: { defaultProps: calendarFormats },
        MonthPicker: { defaultProps: calendarFormats },
        NumberInput: { defaultProps: { decimalSeparator } }
      },
      breakpoints: {
        xs: '30em',
        sm: '48em',
        md: '64em',
        lg: '74em',
        xl: '90em'
      }
    });
  } catch (error) {
    console.error('Error creating theme with user settings:', error);
    // Fallback to default theme if there's an error
    customUserTheme = undefined;
  }

  return (
    <MantineProvider theme={customUserTheme} colorSchemeManager={colorSchema}>
      <DatesProvider
        settings={{
          locale: regionalLocale.code,
          firstDayOfWeek: firstDay as DayOfWeek,
          weekendDays: regionalLocale.weekend_days as DayOfWeek[]
        }}
      >
        <ContextMenuProvider>
          <LanguageContext>
            <ModalsProvider
              labels={{
                confirm: <Trans id={msg`Submit`.id} />,
                cancel: <Trans id={msg`Cancel`.id} />
              }}
              modals={{
                info: ServerInfoModal,
                about: AboutInvenTreeModal,
                license: LicenseModal,
                qr: QrModal,
                hotkey: HotkeyModal
              }}
            >
              <Notifications />
              {children}
            </ModalsProvider>
          </LanguageContext>
        </ContextMenuProvider>
      </DatesProvider>
    </MantineProvider>
  );
}
