import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  Accordion,
  ActionIcon,
  Alert,
  Anchor,
  Center,
  Checkbox,
  Divider,
  Drawer,
  Group,
  Loader,
  Menu,
  ScrollArea,
  Space,
  Stack,
  Text,
  TextInput,
  Tooltip
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import {
  IconAlertCircle,
  IconBackspace,
  IconRefresh,
  IconSearch,
  IconSettings,
  IconTableExport,
  IconX
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useContextMenu } from 'mantine-contextmenu';
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState
} from 'react';
import { Link } from 'react-router-dom';

import { Boundary } from '@lib/components/Boundary';
import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelInformationDict } from '@lib/enums/ModelInformation';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import { cancelEvent } from '@lib/functions/Events';
import { eventModified, getDetailUrl } from '@lib/functions/Navigation';
import { api } from '../../App';
import { openGlobalPreview } from '../../states/PreviewDrawerState';
import { useUserSettingsState } from '../../states/SettingsStates';
import { useUserState } from '../../states/UserState';
import { RenderInstance } from '../render/Instance';
import { getModelInfo } from '../render/ModelType';

// Minimum number of characters required before firing a (non-regex) search query.
// Very short terms match broadly against every searched field across every model,
// which is expensive to compute and rarely useful to the user.
const MIN_SEARCH_LENGTH = 2;

// Definition of a toggleable search option, backed by a boolean user setting
type SearchOption = {
  key: string;
  label: string;
  // Context menu texts
  enableText: string;
  disableText: string;
};

/*
 * Search options which modify how the search is performed.
 * Items are corresponding to the boolean settings under "User Settings / Search".
 */
function getSearchModeOptions(): SearchOption[] {
  return [
    {
      key: 'SEARCH_WHOLE',
      label: t`Whole word search`,
      enableText: t`Use whole word search by default`,
      disableText: t`Do not use whole word search by default`
    },
    {
      key: 'SEARCH_REGEX',
      label: t`Regex search`,
      enableText: t`Use regex search by default`,
      disableText: t`Do not use regex search by default`
    },
    {
      key: 'SEARCH_NOTES',
      label: t`Notes search`,
      enableText: t`Search notes by default`,
      disableText: t`Do not search notes by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_PARTS',
      label: t`Search parts`,
      enableText: t`Search parts by default`,
      disableText: t`Do not search parts by default`
    },
    {
      key: 'SEARCH_HIDE_INACTIVE_PARTS',
      label: t`Hide inactive parts`,
      enableText: t`Hide inactive parts by default`,
      disableText: t`Do not hide inactive parts by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_SUPPLIER_PARTS',
      label: t`Search supplier parts`,
      enableText: t`Search supplier parts by default`,
      disableText: t`Do not search supplier parts by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_MANUFACTURER_PARTS',
      label: t`Search manufacturer parts`,
      enableText: t`Search manufacturer parts by default`,
      disableText: t`Do not search manufacturer parts by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_CATEGORIES',
      label: t`Search categories`,
      enableText: t`Search categories by default`,
      disableText: t`Do not search categories by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_STOCK',
      label: t`Search stock`,
      enableText: t`Search stock by default`,
      disableText: t`Do not search stock by default`
    },
    {
      key: 'SEARCH_PREVIEW_HIDE_UNAVAILABLE_STOCK',
      label: t`Hide unavailable stock items`,
      enableText: t`Hide unavailable stock items by default`,
      disableText: t`Do not hide unavailable stock items by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_LOCATIONS',
      label: t`Search locations`,
      enableText: t`Search locations by default`,
      disableText: t`Do not search locations by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_COMPANIES',
      label: t`Search companies`,
      enableText: t`Search companies by default`,
      disableText: t`Do not search companies by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_BUILD_ORDERS',
      label: t`Search build orders`,
      enableText: t`Search build orders by default`,
      disableText: t`Do not search build orders by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_PURCHASE_ORDERS',
      label: t`Search purchase orders`,
      enableText: t`Search purchase orders by default`,
      disableText: t`Do not search purchase orders by default`
    },
    {
      key: 'SEARCH_PREVIEW_EXCLUDE_INACTIVE_PURCHASE_ORDERS',
      label: t`Exclude inactive purchase orders`,
      enableText: t`Exclude inactive purchase orders by default`,
      disableText: t`Do not exclude inactive purchase orders by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_SALES_ORDERS',
      label: t`Search sales orders`,
      enableText: t`Search sales orders by default`,
      disableText: t`Do not search sales orders by default`
    },
    {
      key: 'SEARCH_PREVIEW_EXCLUDE_INACTIVE_SALES_ORDERS',
      label: t`Exclude inactive sales orders`,
      enableText: t`Exclude inactive sales orders by default`,
      disableText: t`Do not exclude inactive sales orders by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_SALES_ORDER_SHIPMENTS',
      label: t`Search sales order shipments`,
      enableText: t`Search sales order shipments by default`,
      disableText: t`Do not search sales order shipments by default`
    },
    {
      key: 'SEARCH_PREVIEW_SHOW_RETURN_ORDERS',
      label: t`Search return orders`,
      enableText: t`Search return orders by default`,
      disableText: t`Do not search return orders by default`
    },
    {
      key: 'SEARCH_EXCLUDE_INACTIVE_RETURN_ORDERS',
      label: t`Exclude inactive return orders`,
      enableText: t`Exclude inactive return orders by default`,
      disableText: t`Do not exclude inactive return orders by default`
    }
  ];
}

// Define type for handling individual search queries
type SearchQuery = {
  model: ModelType;
  searchKey?: string;
  title?: string;
  overviewUrl?: string;
  enabled: boolean;
  parameters: any;
  results?: any;
};

/*
 * Render the results for a single search query
 */
function QueryResultGroup({
  searchText,
  query,
  onClose,
  onRemove,
  onResultClick,
  searchNotes
}: Readonly<{
  searchText: string;
  query: SearchQuery;
  onClose: () => void;
  onRemove: (query: ModelType) => void;
  onResultClick: (query: ModelType, pk: number, event: any) => void;
  searchNotes: boolean;
}>) {
  const modelInfo = useMemo(() => getModelInfo(query.model), [query.model]);

  const overviewUrl: string | undefined = useMemo(() => {
    // Query has a custom overview URL
    if (query.overviewUrl) {
      return query.overviewUrl;
    }

    return modelInfo.url_overview;
  }, [query, modelInfo]);

  const resultsUrl = useMemo(() => {
    if (!overviewUrl) {
      return undefined;
    }

    const params = new URLSearchParams({ search: searchText });
    if (searchNotes) {
      params.set('search_notes', 'true');
    }

    return `${overviewUrl}?${params.toString()}`;
  }, [overviewUrl, searchText, searchNotes]);

  const handleViewAllClick = useCallback(
    (event: React.MouseEvent<HTMLAnchorElement>) => {
      event.stopPropagation();

      if (event.button === 0 && !eventModified(event) && !event.altKey) {
        onClose();
      }
    },
    [onClose]
  );

  if (query.results.count == 0) {
    return null;
  }

  return (
    <Accordion.Item key={query.model} value={query.model}>
      <Accordion.Control component='div'>
        <Group justify='space-between'>
          <Group justify='left' gap={5} wrap='nowrap'>
            <Tooltip label={t`View all results`} position='top-start'>
              {resultsUrl ? (
                <ActionIcon
                  renderRoot={(props) => (
                    <Link
                      {...props}
                      to={resultsUrl}
                      onClick={handleViewAllClick}
                    />
                  )}
                  size='sm'
                  variant='transparent'
                  radius='xs'
                  aria-label={`view-all-results-${query.searchKey ?? query.model}`}
                >
                  <IconTableExport />
                </ActionIcon>
              ) : (
                <ActionIcon
                  size='sm'
                  variant='transparent'
                  radius='xs'
                  aria-label={`view-all-results-${query.searchKey ?? query.model}`}
                  disabled
                >
                  <IconTableExport />
                </ActionIcon>
              )}
            </Tooltip>
            <Text size='lg'>{query.title ?? modelInfo.label_multiple}</Text>
            <Text size='sm' style={{ fontStyle: 'italic' }}>
              {' '}
              - {query.results.count} <Trans>results</Trans>
            </Text>
          </Group>
          <Group justify='right' wrap='nowrap'>
            <Tooltip label={t`Remove search group`} position='top-end'>
              <ActionIcon
                size='sm'
                color='red'
                variant='transparent'
                radius='xs'
                aria-label={`remove-search-group-${query.model}`}
                onClick={() => onRemove(query.model)}
              >
                <IconX />
              </ActionIcon>
            </Tooltip>
            <Space />
          </Group>
        </Group>
      </Accordion.Control>
      <Accordion.Panel>
        <Stack gap={'xs'} aria-label={`search-group-results-${query.model}`}>
          {query.results.results.map((result: any, index: number) => (
            <Fragment key={`result-group-${query.model}-${result.pk}`}>
              <Anchor
                underline='never'
                component={Link}
                to={getDetailUrl(query.model, result.pk)}
                onClick={(event: any) =>
                  onResultClick(query.model, result.pk, event)
                }
                key={`result-${query.model}-${result.pk}`}
              >
                <RenderInstance instance={result} model={query.model} />
              </Anchor>
              {index < query.results.results.length - 1 && (
                <Divider
                  p={0}
                  m={0}
                  variant='dashed'
                  key={`divider-${query.model}-${result.pk}`}
                />
              )}
            </Fragment>
          ))}
        </Stack>
      </Accordion.Panel>
    </Accordion.Item>
  );
}

/**
 * Construct a drawer which provides quick-search functionality
 * @param
 */
export default function SearchDrawer({
  opened,
  onClose
}: Readonly<{
  opened: boolean;
  onClose: () => void;
}>) {
  const [value, setValue] = useState<string>('');
  const [searchText] = useDebouncedValue(value, 500);

  const user = useUserState();
  const userSettings = useUserSettingsState();

  const { showContextMenu } = useContextMenu();

  const searchModeOptions = useMemo(() => getSearchModeOptions(), []);

  // Current (session) state of the toggleable search options.
  // Initialized from the user settings, but can be changed locally.
  const [searchOptions, setSearchOptions] = useState<Record<string, boolean>>(
    {}
  );

  // Previously seen user setting values, used to only sync changed settings
  const prevSettings = useRef<Record<string, boolean>>({});

  useEffect(() => {
    const updates: Record<string, boolean> = {};

    [...searchModeOptions].forEach((option) => {
      const value = userSettings.isSet(option.key, false);
      if (prevSettings.current[option.key] !== value) {
        updates[option.key] = value;
        prevSettings.current[option.key] = value;
      }
    });

    if (Object.keys(updates).length > 0) {
      setSearchOptions((current) => ({ ...current, ...updates }));
    }
  }, [userSettings.lookup, searchModeOptions]);

  const isOptionSet = useCallback(
    (key: string): boolean =>
      searchOptions[key] ?? userSettings.isSet(key, false),
    [searchOptions, userSettings]
  );

  const setOption = useCallback((key: string, value: boolean) => {
    setSearchOptions((current) => ({ ...current, [key]: value }));
  }, []);

  // Store the current value of a search option as the user default
  const saveOptionDefault = useCallback(
    (key: string, value: boolean) => {
      api
        .patch(apiUrl(ApiEndpoints.settings_user_list, key), { value: value })
        .finally(() => {
          userSettings.fetchSettings();
        });
    },
    [userSettings.fetchSettings]
  );

  const searchRegex = isOptionSet('SEARCH_REGEX');
  const searchWhole = isOptionSet('SEARCH_WHOLE');
  const searchNotes = isOptionSet('SEARCH_NOTES');

  // Build out search queries based on user permissions and preferences
  const searchQueryList: SearchQuery[] = useMemo(() => {
    return [
      {
        model: ModelType.part,
        parameters: {
          active: isOptionSet('SEARCH_HIDE_INACTIVE_PARTS') ? true : undefined
        },
        enabled:
          user.hasViewRole(UserRoles.part) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_PARTS')
      },
      {
        model: ModelType.supplierpart,
        parameters: {
          part_detail: true,
          supplier_detail: true,
          manufacturer_detail: true
        },
        enabled:
          user.hasViewRole(UserRoles.part) &&
          user.hasViewRole(UserRoles.purchase_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_SUPPLIER_PARTS')
      },
      {
        model: ModelType.manufacturerpart,
        parameters: {
          part_detail: true,
          supplier_detail: true,
          manufacturer_detail: true
        },
        enabled:
          user.hasViewRole(UserRoles.part) &&
          user.hasViewRole(UserRoles.purchase_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_MANUFACTURER_PARTS')
      },
      {
        model: ModelType.partcategory,
        parameters: {},
        enabled:
          user.hasViewRole(UserRoles.part_category) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_CATEGORIES')
      },
      {
        model: ModelType.stockitem,
        parameters: {
          part_detail: true,
          location_detail: true,
          in_stock: isOptionSet('SEARCH_PREVIEW_HIDE_UNAVAILABLE_STOCK')
            ? true
            : undefined
        },
        enabled:
          user.hasViewRole(UserRoles.stock) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_STOCK')
      },
      {
        model: ModelType.stocklocation,
        parameters: {},
        enabled:
          user.hasViewRole(UserRoles.stock_location) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_LOCATIONS')
      },
      {
        model: ModelType.build,
        parameters: {
          part_detail: true
        },
        enabled:
          user.hasViewVisible(UserRoles.build) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_BUILD_ORDERS')
      },
      {
        model: ModelType.company,
        overviewUrl: '/purchasing/index/suppliers',
        searchKey: 'supplier',
        title: t`Suppliers`,
        parameters: {},
        enabled:
          user.hasViewVisible(UserRoles.purchase_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_COMPANIES')
      },
      {
        model: ModelType.company,
        overviewUrl: '/purchasing/index/manufacturers',
        searchKey: 'manufacturer',
        title: t`Manufacturers`,
        parameters: {},
        enabled:
          user.hasViewVisible(UserRoles.purchase_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_COMPANIES')
      },
      {
        model: ModelType.company,
        overviewUrl: '/sales/index/customers',
        searchKey: 'customer',
        title: t`Customers`,
        parameters: {},
        enabled:
          user.hasViewVisible(UserRoles.sales_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_COMPANIES')
      },
      {
        model: ModelType.purchaseorder,
        parameters: {
          supplier_detail: true,
          outstanding: isOptionSet(
            'SEARCH_PREVIEW_EXCLUDE_INACTIVE_PURCHASE_ORDERS'
          )
            ? true
            : undefined
        },
        enabled:
          user.hasViewVisible(UserRoles.purchase_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_PURCHASE_ORDERS')
      },
      {
        model: ModelType.salesorder,
        parameters: {
          customer_detail: true,
          outstanding: isOptionSet(
            'SEARCH_PREVIEW_EXCLUDE_INACTIVE_SALES_ORDERS'
          )
            ? true
            : undefined
        },
        enabled:
          user.hasViewVisible(UserRoles.sales_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_SALES_ORDERS')
      },
      {
        model: ModelType.salesordershipment,
        parameters: {},
        enabled:
          user.hasViewVisible(UserRoles.sales_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_SALES_ORDER_SHIPMENTS')
      },
      {
        model: ModelType.returnorder,
        parameters: {
          customer_detail: true,
          outstanding: isOptionSet(
            'SEARCH_PREVIEW_EXCLUDE_INACTIVE_RETURN_ORDERS'
          )
            ? true
            : undefined
        },
        enabled:
          user.hasViewVisible(UserRoles.return_order) &&
          isOptionSet('SEARCH_PREVIEW_SHOW_RETURN_ORDERS')
      }
    ];
  }, [user, isOptionSet]);

  // Construct a list of search queries based on user permissions
  const searchQueries: SearchQuery[] = useMemo(() => {
    return searchQueryList.filter((q) => q.enabled);
  }, [searchQueryList]);

  // Function for performing the actual search query
  const performSearch = async ({ signal }: { signal: AbortSignal }) => {
    // Return empty result set if no search text, or too short to be worth searching on
    // (a very short term matches broadly against every searched field, and is rarely useful)
    if (
      !searchText ||
      (!searchRegex && searchText.length < MIN_SEARCH_LENGTH)
    ) {
      return [];
    }

    const params: any = {
      offset: 0,
      limit: userSettings.getSetting('SEARCH_PREVIEW_RESULTS', '10'),
      search: searchText,
      search_regex: searchRegex,
      search_whole: searchWhole,
      search_notes: searchNotes
    };

    // Add in custom query parameters
    searchQueries.forEach((query) => {
      const key = query.searchKey || query.model;
      params[key] = query.parameters;
    });

    return api
      .post(apiUrl(ApiEndpoints.api_search), params, { signal })
      .then((response) => response.data);
  };

  // Search query manager
  const searchQuery = useQuery({
    queryKey: ['search', searchText, searchOptions],
    queryFn: performSearch
  });

  // A list of queries which return valid results
  const [queryResults, setQueryResults] = useState<SearchQuery[]>([]);

  // Update query results whenever the search results change
  useEffect(() => {
    if (searchQuery.data) {
      let queries = searchQueries.filter(
        (query) => (query.searchKey ?? query.model) in searchQuery.data
      );

      for (const key in searchQuery.data) {
        const query = queries.find((q) => (q.searchKey ?? q.model) == key);
        if (query) {
          query.results = searchQuery.data[key];
        }
      }

      // Filter for results with non-zero count
      queries = queries.filter((query) => query.results.count > 0);

      setQueryResults(queries);
    } else {
      setQueryResults([]);
    }
  }, [searchQuery.data]);

  // Callback to remove a set of results from the list
  function removeResults(query: ModelType) {
    setQueryResults(queryResults.filter((q) => q.model != query));
  }

  // Callback when the drawer is closed
  function closeDrawer() {
    setValue('');
    onClose();
  }

  // Callback when one of the search results is clicked
  function onResultClick(query: ModelType, pk: number, event: any) {
    const targetModel = ModelInformationDict[query];
    if (
      targetModel.url_detail == undefined ||
      event.button !== 0 ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }

    const showPreviewPanel =
      userSettings.isSet('ENABLE_PREVIEW_PANEL') &&
      userSettings.isSet('SEARCH_RESULTS_PREVIEW_PANEL');

    if (showPreviewPanel && !eventModified(event)) {
      // Open the result in the preview panel, keeping the search drawer open
      cancelEvent(event);
      openGlobalPreview(query, pk);
      return;
    }

    closeDrawer();
  }

  // Render a single toggleable search option in the options menu
  function renderOptionItem(option: SearchOption) {
    const checked = isOptionSet(option.key);
    const defaultValue = userSettings.isSet(option.key, false);

    // Checkbox indicator for the context menu entries (reflects the user setting)
    const indicator = (value: boolean) => (
      <Checkbox
        size='xs'
        checked={value}
        readOnly
        tabIndex={-1}
        style={{ pointerEvents: 'none' }}
      />
    );

    return (
      <Menu.Item
        key={option.key}
        aria-label={`search-option-${option.key}`}
        onContextMenu={showContextMenu([
          {
            key: `default-enable-${option.key}`,
            icon: indicator(defaultValue),
            title: option.enableText,
            onClick: () => saveOptionDefault(option.key, true)
          },
          {
            key: `default-disable-${option.key}`,
            icon: indicator(!defaultValue),
            title: option.disableText,
            onClick: () => saveOptionDefault(option.key, false)
          }
        ])}
      >
        <Checkbox
          label={option.label}
          checked={checked}
          onChange={(event) =>
            setOption(option.key, event.currentTarget.checked)
          }
        />
      </Menu.Item>
    );
  }

  return (
    <Drawer
      opened={opened}
      size='xl'
      onClose={closeDrawer}
      position='right'
      withCloseButton={false}
      styles={{ header: { width: '100%' }, title: { width: '100%' } }}
      title={
        <Group justify='space-between' gap={1} wrap='nowrap'>
          <TextInput
            aria-label='global-search-input'
            placeholder={t`Enter search text`}
            value={value}
            onChange={(event) => setValue(event.currentTarget.value)}
            leftSection={<IconSearch size='0.8rem' />}
            rightSection={
              value && (
                <IconBackspace color='red' onClick={() => setValue('')} />
              )
            }
            styles={{ root: { width: '100%' } }}
          />
          <Tooltip label={t`Refresh search results`} position='bottom-end'>
            <ActionIcon
              size='lg'
              variant='transparent'
              onClick={() => searchQuery.refetch()}
            >
              <IconRefresh />
            </ActionIcon>
          </Tooltip>
          <Menu position='bottom-end' closeOnItemClick={false}>
            <Menu.Target>
              <Tooltip label={t`Search Options`} position='bottom-end'>
                <ActionIcon size='lg' variant='transparent'>
                  <IconSettings />
                </ActionIcon>
              </Tooltip>
            </Menu.Target>
            <Menu.Dropdown>
              <ScrollArea.Autosize mah='70vh' type='auto'>
                <Menu.Label>{t`Search Options`}</Menu.Label>
                {searchModeOptions.map(renderOptionItem)}
              </ScrollArea.Autosize>
            </Menu.Dropdown>
          </Menu>
        </Group>
      }
    >
      <Boundary label='SearchDrawer'>
        {searchQuery.isFetching && (
          <Center>
            <Loader />
          </Center>
        )}
        {!searchQuery.isFetching && !searchQuery.isError && (
          <Stack gap='md'>
            <Accordion
              multiple
              defaultValue={searchQueries.map((q) => q.model)}
            >
              {queryResults.map((query) => (
                <QueryResultGroup
                  key={query.model}
                  searchText={searchText}
                  query={query}
                  onClose={closeDrawer}
                  searchNotes={searchNotes}
                  onRemove={(query) => removeResults(query)}
                  onResultClick={(query, pk, event) =>
                    onResultClick(query, pk, event)
                  }
                />
              ))}
            </Accordion>
          </Stack>
        )}
        {searchQuery.isError && (
          <Alert
            color='red'
            radius='sm'
            variant='light'
            title={t`Error`}
            icon={<IconAlertCircle size='1rem' />}
          >
            <Trans>An error occurred during search query</Trans>
          </Alert>
        )}
        {searchText &&
          !searchQuery.isFetching &&
          !searchQuery.isError &&
          queryResults.length == 0 && (
            <Alert
              color='blue'
              radius='sm'
              variant='light'
              title={t`No Results`}
              icon={<IconSearch size='1rem' />}
            >
              <Trans>No results available for search query</Trans>
            </Alert>
          )}
      </Boundary>
    </Drawer>
  );
}
