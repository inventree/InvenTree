import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  Box,
  CloseButton,
  Combobox,
  type ComboboxStore,
  Group,
  Input,
  InputBase,
  ScrollArea,
  Select,
  Stack,
  Text,
  TextInput,
  useCombobox
} from '@mantine/core';
import { useDebouncedValue, useElementSize } from '@mantine/hooks';
import { IconX } from '@tabler/icons-react';
import Fuse from 'fuse.js';
import {
  memo,
  startTransition,
  useEffect,
  useMemo,
  useRef,
  useState
} from 'react';
import type { FieldValues, UseControllerReturn } from 'react-hook-form';

import type { ApiFormFieldType } from '@lib/types/Forms';
import { useShallow } from 'zustand/react/shallow';
import { useIconState } from '../../../states/IconState';
import { ApiIcon } from '../../items/ApiIcon';

function IconField({
  controller,
  definition
}: Readonly<{
  controller: UseControllerReturn<FieldValues, any>;
  definition: ApiFormFieldType;
}>) {
  const {
    field,
    fieldState: { error }
  } = controller;

  const { value } = field;

  const [open, setOpen] = useState(false);
  const combobox = useCombobox({
    onOpenedChange: (opened) => setOpen(opened)
  });

  return (
    <Combobox store={combobox}>
      <Combobox.Target>
        <InputBase
          label={definition.label}
          description={definition.description}
          required={definition.required}
          error={definition.error ?? error?.message}
          aria-label={`icon-field-${field.name}`}
          ref={field.ref}
          component='button'
          type='button'
          pointer
          rightSection={
            value !== null && !definition.required ? (
              <CloseButton
                size='sm'
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => field.onChange(null)}
              />
            ) : (
              <Combobox.Chevron />
            )
          }
          onClick={() => combobox.toggleDropdown()}
          rightSectionPointerEvents={value === null ? 'none' : 'all'}
        >
          {field.value ? (
            <Group gap='xs'>
              <ApiIcon name={field.value} />
              <Text size='sm' c='dimmed'>
                {field.value}
              </Text>
            </Group>
          ) : (
            <Input.Placeholder>
              <Trans>No icon selected</Trans>
            </Input.Placeholder>
          )}
        </InputBase>
      </Combobox.Target>

      <Combobox.Dropdown>
        <ComboboxDropdown
          definition={definition}
          value={value}
          combobox={combobox}
          onChange={field.onChange}
          open={open}
        />
      </Combobox.Dropdown>
    </Combobox>
  );
}

export default memo(IconField);

type RenderIconType = {
  package: string;
  name: string;
  tags: string[];
  category: string;
  variant: string;
};

function ComboboxDropdown({
  definition,
  value,
  combobox,
  onChange,
  open
}: Readonly<{
  definition: ApiFormFieldType;
  value: null | string;
  combobox: ComboboxStore;
  onChange: (newVal: string | null) => void;
  open: boolean;
}>) {
  const iconPacks = useIconState(useShallow((s) => s.packages));
  const icons = useMemo<RenderIconType[]>(() => {
    return iconPacks.flatMap((pack) =>
      Object.entries(pack.icons).flatMap(([name, icon]) =>
        Object.entries(icon.variants).map(([variant]) => ({
          package: pack.prefix,
          name: `${pack.prefix}:${name}:${variant}`,
          tags: icon.tags,
          category: icon.category,
          variant: variant
        }))
      )
    );
  }, [iconPacks]);
  const filter = useMemo(
    () =>
      new Fuse(icons, {
        threshold: 0.2,
        keys: ['name', 'tags', 'category', 'variant']
      }),
    [icons]
  );

  const [searchValue, setSearchValue] = useState('');
  const [debouncedSearchValue] = useDebouncedValue(searchValue, 200);
  const [category, setCategory] = useState<string | null>(null);
  const [pack, setPack] = useState<string | null>(null);

  const categories = useMemo(
    () =>
      Array.from(
        new Set(
          icons
            .filter((i) => (pack !== null ? i.package === pack : true))
            .map((i) => i.category)
        )
      ).map((x) =>
        x === ''
          ? { value: '', label: t`Uncategorized` }
          : { value: x, label: x }
      ),
    [icons, pack]
  );
  const packs = useMemo(
    () => iconPacks.map((pack) => ({ value: pack.prefix, label: pack.name })),
    [iconPacks]
  );

  const applyFilters = (
    iconList: RenderIconType[],
    category: string | null,
    pack: string | null
  ) => {
    if (category === null && pack === null) return iconList;
    return iconList.filter(
      (i) =>
        (category !== null ? i.category === category : true) &&
        (pack !== null ? i.package === pack : true)
    );
  };

  const filteredIcons = useMemo(() => {
    if (!debouncedSearchValue) {
      return applyFilters(icons, category, pack);
    }

    const res = filter.search(debouncedSearchValue.trim()).map((r) => r.item);

    return applyFilters(res, category, pack);
  }, [debouncedSearchValue, filter, category, pack]);

  // Reset category when pack changes and the current category is not available in the new pack
  useEffect(() => {
    if (value === null) return;

    if (!categories.find((c) => c.value === category)) {
      setCategory(null);
    }
  }, [pack]);

  return (
    <Stack gap={6}>
      <Group gap={4}>
        <TextInput
          value={searchValue}
          onChange={(e) => setSearchValue(e.currentTarget.value)}
          placeholder={t`Search...`}
          rightSection={
            searchValue && !definition.required ? (
              <IconX size='1rem' onClick={() => setSearchValue('')} />
            ) : null
          }
          flex={1}
        />
        <Select
          value={category}
          onChange={(c) => startTransition(() => setCategory(c))}
          data={categories}
          comboboxProps={{ withinPortal: false }}
          clearable
          placeholder={t`Select category`}
        />

        <Select
          value={pack}
          onChange={(c) => startTransition(() => setPack(c))}
          data={packs}
          comboboxProps={{ withinPortal: false }}
          clearable
          placeholder={t`Select pack`}
        />
      </Group>

      <Text size='sm' c='dimmed' ta='center' mt={-4}>
        <Trans>{filteredIcons.length} icons</Trans>
      </Text>

      <DropdownList
        icons={filteredIcons}
        onChange={onChange}
        combobox={combobox}
        value={value}
        open={open}
      />
    </Stack>
  );
}

// Size (in px) of each icon cell in the dropdown grid
const ICON_CELL_SIZE = 35;

// Height (in px) of the scrollable icon grid
const ICON_GRID_HEIGHT = 200;

// Number of rows to render above and below the visible area
const ICON_GRID_OVERSCAN = 2;

function DropdownList({
  icons,
  onChange,
  combobox,
  value,
  open
}: Readonly<{
  icons: RenderIconType[];
  onChange: (newVal: string | null) => void;
  combobox: ComboboxStore;
  value: string | null;
  open: boolean;
}>) {
  // Width of the grid content area (excluding the scrollbar)
  const { width: innerWidth, ref: innerRef } = useElementSize();

  const viewportRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);

  const columnCount = Math.floor(innerWidth / ICON_CELL_SIZE);
  const rowCount = columnCount > 0 ? Math.ceil(icons.length / columnCount) : 0;

  // Only render the rows which are (nearly) visible
  const firstRow = Math.max(
    0,
    Math.floor(scrollTop / ICON_CELL_SIZE) - ICON_GRID_OVERSCAN
  );
  const lastRow = Math.min(
    rowCount - 1,
    Math.ceil((scrollTop + ICON_GRID_HEIGHT) / ICON_CELL_SIZE) +
      ICON_GRID_OVERSCAN
  );

  const hasScrolledToPositionRef = useRef(true);

  // Reset the has already scrolled to position state when the dropdown open state is changed
  useEffect(() => {
    const timeoutId = setTimeout(() => {
      hasScrolledToPositionRef.current = false;
    }, 100);

    return () => clearTimeout(timeoutId);
  }, [open]);

  // Scroll back to the top when the list of icons changes (e.g. search or filter)
  useEffect(() => {
    viewportRef.current?.scrollTo({ top: 0 });
  }, [icons]);

  // Scroll to the selected icon if not already has scrolled to position
  useEffect(() => {
    // Do not scroll if the value is not set, columnCount is not set, the dropdown is not open, or the position has already been scrolled to
    if (
      !value ||
      columnCount === 0 ||
      hasScrolledToPositionRef.current ||
      !open
    )
      return;

    const iconIdx = icons.findIndex((i) => i.name === value);
    if (iconIdx === -1) return;

    viewportRef.current?.scrollTo({
      top: Math.floor(iconIdx / columnCount) * ICON_CELL_SIZE
    });
    hasScrolledToPositionRef.current = true;
  }, [value, columnCount, open]);

  const rows = [];

  for (let rowIndex = firstRow; rowIndex <= lastRow; rowIndex++) {
    const rowIcons = icons.slice(
      rowIndex * columnCount,
      (rowIndex + 1) * columnCount
    );

    rows.push(
      <div
        key={rowIndex}
        style={{
          position: 'absolute',
          top: rowIndex * ICON_CELL_SIZE,
          left: 0,
          display: 'flex'
        }}
      >
        {rowIcons.map((icon) => {
          const isSelected = value === icon.name;

          return (
            <Box
              key={icon.name}
              title={icon.name}
              onClick={() => {
                onChange(isSelected ? null : icon.name);
                combobox.closeDropdown();
              }}
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                cursor: 'pointer',
                width: ICON_CELL_SIZE,
                height: ICON_CELL_SIZE,
                background: isSelected
                  ? 'var(--mantine-color-blue-filled)'
                  : 'unset',
                borderRadius: 'var(--mantine-radius-default)'
              }}
            >
              <ApiIcon name={icon.name} size={24} />
            </Box>
          );
        })}
      </div>
    );
  }

  return (
    <ScrollArea
      h={ICON_GRID_HEIGHT}
      type='auto'
      offsetScrollbars='y'
      viewportRef={viewportRef}
      onScrollPositionChange={({ y }) => setScrollTop(y)}
    >
      <div
        ref={innerRef}
        style={{ position: 'relative', height: rowCount * ICON_CELL_SIZE }}
      >
        {rows}
      </div>
    </ScrollArea>
  );
}
