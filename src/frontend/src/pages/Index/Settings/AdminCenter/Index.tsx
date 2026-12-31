import { PluginPanelKey } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import type { PanelGroupType, PanelType } from '@lib/types/Panel';
import { t } from '@lingui/core/macro';
import { Stack } from '@mantine/core';
import {
  IconBuilding,
  IconClipboardCheck,
  IconCoins,
  IconCpu,
  IconDevicesPc,
  IconExclamationCircle,
  IconFileCode,
  IconFileDownload,
  IconFileSearch,
  IconFileUpload,
  IconHome,
  IconList,
  IconListDetails,
  IconMail,
  IconNetwork,
  IconNotes,
  IconPackages,
  IconPhoto,
  IconPlugConnected,
  IconQrcode,
  IconReport,
  IconScale,
  IconShieldLock,
  IconSitemap,
  IconTags,
  IconUsersGroup
} from '@tabler/icons-react';
import { lazy, useMemo } from 'react';
import PermissionDenied from '../../../../components/errors/PermissionDenied';
import PageTitle from '../../../../components/nav/PageTitle';
import { SettingsHeader } from '../../../../components/nav/SettingsHeader';
import { PanelGroup } from '../../../../components/panels/PanelGroup';
import { GlobalSettingList } from '../../../../components/settings/SettingList';
import { Loadable } from '../../../../functions/loading';
import { useUserState } from '../../../../states/UserState';
import { CompanyTable } from '../../../../tables/company/CompanyTable';
import ParameterTemplateTable from '../../../../tables/general/ParameterTemplateTable';
import SelectionListTable from '../../../../tables/settings/SelectionListTable';

const ReportTemplatePanel = Loadable(
  lazy(() => import('./ReportTemplatePanel'))
);

const LabelTemplatePanel = Loadable(lazy(() => import('./LabelTemplatePanel')));

const HomePanel = Loadable(lazy(() => import('./HomePanel')));

const UserManagementPanel = Loadable(
  lazy(() => import('./UserManagementPanel'))
);

const EmailManagementPanel = Loadable(
  lazy(() => import('./EmailManagementPanel'))
);

const TaskManagementPanel = Loadable(
  lazy(() => import('./TaskManagementPanel'))
);

const CurrencyManagementPanel = Loadable(
  lazy(() => import('./CurrencyManagementPanel'))
);

const UnitManagementPanel = Loadable(
  lazy(() => import('./UnitManagementPanel'))
);

const PluginManagementPanel = Loadable(
  lazy(() => import('./PluginManagementPanel'))
);

const ApiCallManagementPanel = Loadable(
  lazy(() => import('./ApiCallManagementPanel'))
);

const MachineManagementPanel = Loadable(
  lazy(() => import('./MachineManagementPanel'))
);

const NoteTemplatePanel = Loadable(lazy(() => import('./NoteTemplatePanel')));

const IdentityManagementPanel = Loadable(
  lazy(() => import('./IdentityManagementPanel'))
);

const TestTemplatePanel = Loadable(lazy(() => import('./TestTemplatePanel')));

const AuditLogManagementPanel = Loadable(
  lazy(() => import('./AuditLogManagementPanel'))
);

const ErrorReportTable = Loadable(
  lazy(() => import('../../../../tables/settings/ErrorTable'))
);

const BarcodeScanHistoryTable = Loadable(
  lazy(() => import('../../../../tables/settings/BarcodeScanHistoryTable'))
);

const ExportSessionTable = Loadable(
  lazy(() => import('../../../../tables/settings/ExportSessionTable'))
);

const ImportSessionTable = Loadable(
  lazy(() => import('../../../../tables/settings/ImportSessionTable'))
);

const ProjectCodeTable = Loadable(
  lazy(() => import('../../../../tables/settings/ProjectCodeTable'))
);

const CustomStateTable = Loadable(
  lazy(() => import('../../../../tables/settings/CustomStateTable'))
);

const PartCategoryTemplateTable = Loadable(
  lazy(() => import('../../../../tables/part/PartCategoryTemplateTable'))
);

const LocationTypesTable = Loadable(
  lazy(() => import('../../../../tables/stock/LocationTypesTable'))
);

const SnippetTable = Loadable(
  lazy(() => import('../../../../tables/settings/SnippetTable'))
);

const AssetTable = Loadable(
  lazy(() => import('../../../../tables/settings/AssetTable'))
);

export default function AdminCenter() {
  const user = useUserState();

  const adminCenterPanels: PanelType[] = useMemo(() => {
    return [
      {
        name: 'home',
        label: t`Home`,
        icon: <IconHome />,
        content: <HomePanel />,
        showHeadline: false
      },
      {
        name: 'user',
        label: t`Users / Access`,
        icon: <IconUsersGroup />,
        content: <UserManagementPanel />,
        hidden: !user.hasViewRole(UserRoles.admin)
      },
      {
        name: 'email',
        label: t`Email`,
        icon: <IconMail />,
        content: <EmailManagementPanel />,
        hidden: !user.isSuperuser()
      },
      {
        name: 'import',
        label: t`Data Import`,
        icon: <IconFileUpload />,
        content: <ImportSessionTable />
      },
      {
        name: 'export',
        label: t`Data Export`,
        icon: <IconFileDownload />,
        content: <ExportSessionTable />
      },
      {
        name: 'barcode-history',
        label: t`Barcode Scans`,
        icon: <IconQrcode />,
        content: <BarcodeScanHistoryTable />
      },
      {
        name: 'background',
        label: t`Background Tasks`,
        icon: <IconCpu />,
        content: <TaskManagementPanel />
      },
      {
        name: 'errors',
        label: t`Error Reports`,
        icon: <IconExclamationCircle />,
        content: <ErrorReportTable />
      },
      {
        name: 'audit-log',
        label: t`Audit Log`,
        icon: <IconFileSearch />,
        content: <AuditLogManagementPanel />
      },
      {
        name: 'companies',
        label: t`Companies`,
        icon: <IconBuilding />,
        content: (
          <Stack gap='xs'>
            <GlobalSettingList keys={['INVENTREE_DEFAULT_INTERNAL_COMPANY']} />
            <CompanyTable companyType='all' />
          </Stack>
        )
      },
      {
        name: 'currencies',
        label: t`Currencies`,
        icon: <IconCoins />,
        content: <CurrencyManagementPanel />
      },
      {
        name: 'project-codes',
        label: t`Project Codes`,
        icon: <IconListDetails />,
        content: (
          <Stack gap='xs'>
            <GlobalSettingList keys={['PROJECT_CODES_ENABLED']} />
            <ProjectCodeTable />
          </Stack>
        )
      },
      {
        name: 'custom-states',
        label: t`Custom States`,
        icon: <IconListDetails />,
        content: <CustomStateTable />
      },
      {
        name: 'custom-units',
        label: t`Custom Units`,
        icon: <IconScale />,
        content: <UnitManagementPanel />
      },
      {
        name: 'parameters',
        label: t`Parameters`,
        icon: <IconList />,
        content: <ParameterTemplateTable />,
        hidden: !user.hasViewRole(UserRoles.part)
      },
      {
        name: 'selection-lists',
        label: t`Selection Lists`,
        icon: <IconList />,
        content: <SelectionListTable />,
        hidden: !user.hasViewRole(UserRoles.part)
      },
      {
        name: 'notes',
        label: t`Note Templates`,
        icon: <IconNotes />,
        content: <NoteTemplatePanel />,
        hidden: !user.isStaff()
      },
      {
        name: 'category-parameters',
        label: t`Category Parameters`,
        icon: <IconSitemap />,
        content: <PartCategoryTemplateTable />,
        hidden: !user.hasViewRole(UserRoles.part_category)
      },
      {
        name: 'test-templates',
        label: t`Test Templates`,
        icon: <IconClipboardCheck />,
        content: <TestTemplatePanel />,
        hidden: !user.hasViewRole(UserRoles.part)
      },
      {
        name: 'labels',
        label: t`Label Templates`,
        icon: <IconTags />,
        content: <LabelTemplatePanel />
      },
      {
        name: 'reports',
        label: t`Report Templates`,
        icon: <IconReport />,
        content: <ReportTemplatePanel />
      },
      {
        name: 'snippets',
        label: t`Report Snippets`,
        icon: <IconFileCode />,
        content: <SnippetTable />
      },
      {
        name: 'assets',
        label: t`Report Assets`,
        icon: <IconPhoto />,
        content: <AssetTable />
      },
      {
        name: 'location-types',
        label: t`Location Types`,
        icon: <IconPackages />,
        content: <LocationTypesTable />,
        hidden: !user.hasViewRole(UserRoles.stock_location)
      },
      {
        name: 'plugin',
        label: t`Plugins`,
        icon: <IconPlugConnected />,
        content: <PluginManagementPanel />,
        hidden: !user.hasViewRole(UserRoles.admin)
      },
      {
        name: 'api-calls',
        label: t`API Calls`,
        icon: <IconNetwork />,
        content: <ApiCallManagementPanel />,
        hidden: !user.isStaff() || !user.hasViewRole(UserRoles.admin)
      },
      {
        name: 'machine',
        label: t`Machines`,
        icon: <IconDevicesPc />,
        content: <MachineManagementPanel />,
        hidden: !user.hasViewRole(UserRoles.admin)
      },
      {
        name: 'identity',
        label: t`Identity Federation`,
        icon: <IconShieldLock />,
        content: <IdentityManagementPanel />,
        hidden: !user.hasViewRole(UserRoles.admin)
      }
    ];
  }, [user]);
  const grouping: PanelGroupType[] = useMemo(() => {
    return [
      { id: 'home', label: '', panelIDs: ['home'] },
      {
        id: 'ops',
        label: t`Operations`,
        panelIDs: ['user', 'identity']
      },
      {
        id: 'logs',
        label: t`Logs`,
        panelIDs: [
          'audit-log',
          'errors',
          'api-calls',
          'barcode-history',
          'background',
          'email',
          'export'
        ]
      },
      {
        id: 'data',
        label: t`Data Management`,
        panelIDs: [
          'import',
          'companies',
          'currencies',
          'project-codes',
          'custom-states',
          'custom-units',
          'selection-lists',
          'parameters',
          'category-parameters',
          'test-templates',
          'notes',
          'location-types',
          'stocktake'
        ]
      },
      {
        id: 'reporting',
        label: t`Reporting`,
        panelIDs: ['labels', 'reports', 'snippets', 'assets']
      },
      {
        id: 'extend',
        label: t`Extend / Integrate`,
        panelIDs: ['plugin', 'machine']
      }
    ];
  }, []);

  return (
    <>
      <PageTitle title={t`Admin Center`} />
      {user.isStaff() ? (
        <Stack gap='xs'>
          <SettingsHeader
            label='admin'
            title={t`Admin Center`}
            subtitle={t`Advanced Options`}
          />
          <PanelGroup
            pageKey='admin-center'
            panels={adminCenterPanels}
            groups={grouping}
            collapsible={true}
            pluginPanelWithoutId
            pluginPanelKey={PluginPanelKey.admincenter}
          />
        </Stack>
      ) : (
        <PermissionDenied />
      )}
    </>
  );
}
