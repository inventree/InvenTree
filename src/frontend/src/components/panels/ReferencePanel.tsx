import { apiUrl } from '@lib/functions/Api';
import { t } from '@lingui/core/macro';
import {
  Alert,
  Button,
  Checkbox,
  Group,
  Pagination,
  Select,
  Stack,
  Table,
  TextInput
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { api } from '../../App';
import { useUserState } from '../../states/UserState';

type Source = {
  pk: number;
  name: string;
  active: boolean;
  locked: boolean;
  reference_is_unique_global: boolean;
};
type Reference = { pk: number; source: number; value: string; locked: boolean };

export function useReferenceSources() {
  return (
    useQuery({
      queryKey: ['reference-sources-enabled'],
      queryFn: async () =>
        (await api.get(apiUrl('flags/REFERENCE_SOURCES/'))).data.state === true,
      retry: false
    }).data === true
  );
}

async function rows<T>(
  path: string,
  params: Record<string, unknown>
): Promise<T[]> {
  const result: T[] = [];
  for (;;) {
    const { data } = await api.get(apiUrl(path), {
      params: { ...params, limit: 100, offset: result.length, ordering: 'pk' }
    });
    if (Array.isArray(data)) return data;
    result.push(...data.results);
    if (!data.next || !data.results.length) return result;
  }
}

/** With a part ID, edit its links. Otherwise manage sources in Admin Center. */
export function ReferencePanel({ part }: Readonly<{ part?: number }>) {
  const staff = useUserState().isStaff();
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [term] = useDebouncedValue(search.trim(), 200);
  const [name, setName] = useState('');
  const [source, setSource] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | undefined>();
  const [unique, setUnique] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // The picker and link labels need all sources, even when the source list is filtered.
  const sources = useQuery({
    queryKey: ['reference-sources'],
    queryFn: () => rows<Source>('reference/source/', {})
  });
  const refs = useQuery({
    queryKey: ['part-references', part, page, term],
    enabled: !!part,
    queryFn: async () => {
      const { data } = await api.get<{ count: number; results: Reference[] }>(
        apiUrl('reference/'),
        {
          params: {
            target_model: 'part.part',
            target_id: part,
            ordering: 'pk',
            limit: 15,
            offset: (page - 1) * 15,
            search: term
          }
        }
      );
      return data;
    }
  });
  const list = sources.data ?? [];
  const visibleSources = list.filter((s) =>
    s.name.toLowerCase().includes(search.trim().toLowerCase())
  );
  const visibleRefs = refs.data?.results ?? [];
  const count = part ? (refs.data?.count ?? 0) : visibleSources.length;
  const pages = Math.max(1, Math.ceil(count / 15));
  useEffect(() => {
    // Wait for the new result count before clamping a page after deletion.
    if ((!part || refs.data) && page > pages) setPage(pages);
  }, [part, refs.data, page, pages]);
  const start = (Math.min(pages, page) - 1) * 15;
  async function remove(pk: number, label: string) {
    if (!window.confirm(t`Remove ${label}? This cannot be undone.`)) return;
    setBusy(true);
    try {
      await api.delete(apiUrl(part ? 'reference/' : 'reference/source/', pk));
      clear();
      await (part ? refs.refetch() : sources.refetch());
    } catch {
      setError(
        t`Cannot remove a locked or linked record. Check permissions and existing links.`
      );
    } finally {
      setBusy(false);
    }
  }
  function clear() {
    setName('');
    setEditing(undefined);
    setSource(null);
    setError('');
    setUnique(true);
  }
  async function save() {
    setBusy(true);
    setError('');
    try {
      const url = apiUrl(part ? 'reference/' : 'reference/source/', editing);
      if (editing) {
        await api.patch(url, part ? { value: name } : { name });
      } else {
        await api.post(
          url,
          part
            ? {
                source: Number(source),
                value: name,
                target_content_type: 'part.part',
                target_object_id: part
              }
            : { name, reference_is_unique_global: unique }
        );
      }
      clear();
      await (part ? refs.refetch() : sources.refetch());
    } catch {
      setError(
        t`Could not save. Check permissions, identifiers and source validation rules.`
      );
    } finally {
      setBusy(false);
    }
  }
  if (sources.isError || refs.isError)
    return <Alert color='red'>{t`Unable to load external references`}</Alert>;
  if (sources.isLoading) return <Alert>{t`Loading`}</Alert>;
  return (
    <Stack>
      {staff && (
        <Group align='end'>
          {part && (
            <Select
              searchable
              label={t`Source`}
              disabled={busy || !!editing}
              data={list
                .filter((s) => s.active)
                .map((s) => ({ value: String(s.pk), label: s.name }))}
              value={source}
              onChange={setSource}
            />
          )}
          <TextInput
            label={part ? t`External identifier` : t`Source name`}
            value={name}
            disabled={busy}
            onChange={(e) => setName(e.currentTarget.value)}
          />
          {!part && !editing && (
            <Checkbox
              label={t`Unique identifiers within this source`}
              checked={unique}
              disabled={busy}
              onChange={(e) => setUnique(e.currentTarget.checked)}
            />
          )}
          <Button
            loading={busy}
            disabled={!name.trim() || (!!part && !source)}
            onClick={save}
          >
            {editing ? t`Save` : t`Add`}
          </Button>
          {editing && (
            <Button
              variant='default'
              disabled={busy}
              onClick={clear}
            >{t`Cancel`}</Button>
          )}
        </Group>
      )}
      {error && <Alert color='red'>{error}</Alert>}
      <TextInput
        label={t`Search`}
        value={search}
        onChange={(e) => {
          setSearch(e.currentTarget.value);
          setPage(1);
        }}
      />
      <Table.ScrollContainer minWidth={430}>
        <Table striped>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>{t`Source`}</Table.Th>
              <Table.Th>
                {part ? t`Identifier` : t`Unique identifiers`}
              </Table.Th>
              <Table.Th>{t`Actions`}</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {part
              ? visibleRefs.map((r) => {
                  const s = list.find((i) => i.pk === r.source);
                  return (
                    <Table.Tr key={r.pk}>
                      <Table.Td>{s?.name ?? r.source}</Table.Td>
                      <Table.Td>{r.value}</Table.Td>
                      <Table.Td>
                        {staff && !r.locked && s?.active && (
                          <Button
                            disabled={busy}
                            variant='subtle'
                            onClick={() => {
                              setSource(String(r.source));
                              setEditing(r.pk);
                              setName(r.value);
                            }}
                          >{t`Edit`}</Button>
                        )}
                        {staff && !r.locked && (
                          <Button
                            variant='subtle'
                            color='red'
                            disabled={busy}
                            onClick={() => remove(r.pk, r.value)}
                          >{t`Remove`}</Button>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  );
                })
              : visibleSources.slice(start, start + 15).map((s) => (
                  <Table.Tr key={s.pk}>
                    <Table.Td>{s.name}</Table.Td>
                    <Table.Td>
                      {s.reference_is_unique_global ? t`Yes` : t`No`}
                    </Table.Td>
                    <Table.Td>
                      {staff && !s.locked && (
                        <Button
                          disabled={busy}
                          variant='subtle'
                          onClick={() => {
                            setEditing(s.pk);
                            setName(s.name);
                          }}
                        >{t`Edit`}</Button>
                      )}
                      {staff && !s.locked && (
                        <Button
                          variant='subtle'
                          color='red'
                          disabled={busy}
                          onClick={() => remove(s.pk, s.name)}
                        >{t`Remove`}</Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {part && refs.isLoading && <Alert>{t`Loading`}</Alert>}
      {count === 0 && search && (!part || !refs.isLoading) && (
        <Alert>{t`No matching records`}</Alert>
      )}
      {pages > 1 && (
        <Pagination
          value={Math.min(page, pages)}
          total={pages}
          onChange={setPage}
        />
      )}
      {!search && count === 0 && (!part || !refs.isLoading) && (
        <Alert>
          {part
            ? t`No references for this part`
            : t`No reference sources configured`}
        </Alert>
      )}
    </Stack>
  );
}
