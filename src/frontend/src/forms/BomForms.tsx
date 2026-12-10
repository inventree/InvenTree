import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import type { ApiFormFieldSet } from '@lib/types/Forms';
import { t } from '@lingui/core/macro';
import { Alert, Checkbox, Flex, Table, TextInput } from '@mantine/core';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../App';
import RemoveRowButton from '../components/buttons/RemoveRowButton';
import {
  TableFieldQuantityInput,
  type TableFieldRowProps
} from '../components/forms/fields/TableField';
import { Thumbnail } from '../components/images/Thumbnail';
import { RenderPart } from '../components/render/Part';
import { showApiErrorMessage } from '../functions/notifications';
import { useCreateApiFormModal } from '../hooks/UseForm';
import { useUserState } from '../states/UserState';
import { usePartFields } from './PartForms';

/**
 * Field set for BomItem form
 */
export function bomItemFields({
  showAssembly = false
}: {
  showAssembly?: boolean;
}): ApiFormFieldSet {
  const user = useUserState();

  const newPartFields = usePartFields({
    create: true
  });

  return {
    part: {
      disabled: true,
      hidden: !showAssembly
    },
    sub_part: {
      filters: {
        active: true, // Only show active parts when creating a new BOM item
        component: true
      },
      // A new part can only be created if the user has permission to do so
      addCreateFields: user.hasAddRole(UserRoles.part)
        ? newPartFields
        : undefined
    },
    raw_amount: {
      label: t`Quantity`,
      description: t`Required component quantity`
    },
    piece_count: {
      label: t`Piece Count`,
      description: t`Number of pieces required (for cut-to-length items). Total material = quantity × piece_count.`
    },
    reference: {},
    setup_quantity: {},
    attrition: {},
    rounding_multiple: {},
    allow_variants: {},
    inherited: {},
    consumable: {},
    optional: {},
    note: {}
  };
}

function BomItemSubstituteRow({
  props,
  record
}: Readonly<{
  props: TableFieldRowProps;
  record: any;
}>) {
  const user = useUserState();

  return (
    <Table.Tr>
      <Table.Td>
        {record.part_detail && <RenderPart instance={record.part_detail} />}
      </Table.Td>
      <Table.Td>
        {user.hasDeleteRole(UserRoles.part) && (
          <RemoveRowButton
            onClick={() => {
              api
                .delete(apiUrl(ApiEndpoints.bom_substitute_list, record.pk))
                .then(() => {
                  props.removeFn(props.rowId);
                })
                .catch((err) => {
                  showApiErrorMessage({
                    error: err,
                    title: t`Error`
                  });
                });
            }}
          />
        )}
      </Table.Td>
    </Table.Tr>
  );
}

type BomItemSubstituteFormProps = {
  bomItemId: number;
  bomItem: any;
  onClose?: () => void;
};

/**
 * Edit substitutes for a BOM item
 */
export function useEditBomSubstitutesForm(props: BomItemSubstituteFormProps) {
  const [substitutes, setSubstitutes] = useState<any[]>([]);

  useEffect(() => {
    setSubstitutes(props.bomItem?.substitutes ?? []);
  }, [props.bomItem.substitutes]);

  const formFields: ApiFormFieldSet = useMemo(() => {
    return {
      substitutes: {
        field_type: 'table',
        value: substitutes,
        ignore: true,
        modelRenderer: (row: TableFieldRowProps) => {
          const record = substitutes.find((r) => r.pk == row.item.pk);
          return record ? (
            <BomItemSubstituteRow key={row.rowId} props={row} record={record} />
          ) : null;
        },
        headers: [
          { title: t`Substitute Part`, style: { width: '100%' } },
          { title: '', style: { width: '50px' } }
        ]
      },
      bom_item: {
        hidden: true,
        value: props.bomItemId
      },
      part: {
        filters: {
          component: true
        }
      }
    };
  }, [props, substitutes]);

  return useCreateApiFormModal({
    title: t`Edit BOM Substitutes`,
    url: apiUrl(ApiEndpoints.bom_substitute_list),
    fields: formFields,
    initialData: {
      substitutes: substitutes
    },
    cancelText: t`Close`,
    submitText: t`Add Substitute`,
    successMessage: t`Substitute added`,
    onClose: () => {
      props.onClose?.();
    },
    checkClose: (response, form) => {
      // Keep the form open
      return false;
    },
    onFormSuccess(data, form) {
      // Add the new substitute to the list
      setSubstitutes((old) => [...old, data]);
      form.setValue('part', null);
      return false;
    }
  });
}

function AddToBomRow({
  props,
  record
}: Readonly<{
  props: TableFieldRowProps;
  record: any;
}>) {
  return (
    <Table.Tr>
      <Table.Td>
        <Flex gap='sm' align='center'>
          <Thumbnail size={40} src={record.thumbnail} align='center' />
          <div>{record.full_name ?? record.name}</div>
        </Flex>
      </Table.Td>
      <Table.Td>
        <TableFieldQuantityInput
          min={0}
          value={props.item.quantity ?? ''}
          onChange={(value) => props.changeFn(props.rowId, 'quantity', value)}
          error={props.rowErrors?.quantity?.message}
        />
      </Table.Td>
      <Table.Td>
        <TextInput
          aria-label='text-field-reference'
          value={props.item.reference ?? ''}
          onChange={(event) =>
            props.changeFn(props.rowId, 'reference', event.currentTarget.value)
          }
          error={props.rowErrors?.reference?.message}
        />
      </Table.Td>
      <Table.Td>
        <Checkbox
          aria-label='boolean-field-optional'
          checked={!!props.item.optional}
          onChange={(event) =>
            props.changeFn(props.rowId, 'optional', event.currentTarget.checked)
          }
        />
      </Table.Td>
      <Table.Td>
        <Checkbox
          aria-label='boolean-field-consumable'
          checked={!!props.item.consumable}
          onChange={(event) =>
            props.changeFn(
              props.rowId,
              'consumable',
              event.currentTarget.checked
            )
          }
        />
      </Table.Td>
      <Table.Td>
        <RemoveRowButton onClick={() => props.removeFn(props.rowId)} />
      </Table.Td>
    </Table.Tr>
  );
}

/**
 * Add multiple parts to the BOM of a selected assembly.
 * Each selected part is displayed as a row, with its own quantity, reference, etc.
 */
export function useAddPartsToBomForm({
  parts,
  onFormSuccess
}: {
  parts: any[];
  onFormSuccess?: () => void;
}) {
  const records = useMemo(
    () => Object.fromEntries(parts.map((part: any) => [part.pk, part])),
    [parts]
  );

  const fields: ApiFormFieldSet = useMemo(() => {
    return {
      part: {
        label: t`Assembly`,
        description: t`Select the assembly to add the selected parts to`,
        filters: {
          active: true,
          assembly: true,
          locked: false
        }
      },
      items: {
        field_type: 'table',
        value: parts.map((part: any) => ({
          pk: part.pk,
          quantity: 1,
          reference: '',
          optional: false,
          consumable: false
        })),
        modelRenderer: (row: TableFieldRowProps) => {
          const record = records[row.item.pk];

          return record ? (
            <AddToBomRow key={row.rowId} props={row} record={record} />
          ) : null;
        },
        headers: [
          { title: t`Part` },
          { title: t`Quantity`, style: { width: '150px' } },
          { title: t`Reference`, style: { width: '150px' } },
          { title: t`Optional` },
          { title: t`Consumable` },
          { title: '', style: { width: '50px' } }
        ]
      },
      allow_variants: {},
      inherited: {}
    };
  }, [parts, records]);

  // Generate a BOM item for each row of the table (bulk create)
  const processFormData = useCallback((data: any) => {
    const { items, ...common } = data;

    return (items ?? []).map(({ pk, ...row }: any) => ({
      ...common,
      ...row,
      sub_part: pk
    }));
  }, []);

  // Map the (per-item) bulk create errors back onto the table rows
  const processFormErrors = useCallback((errors: any) => {
    if (!Array.isArray(errors)) {
      return errors;
    }

    let partErrors: any = undefined;

    const items = errors.map((error: any) => {
      if (!error || typeof error !== 'object' || Array.isArray(error)) {
        return {};
      }

      // Errors against the assembly are displayed against the "part" field
      const { part, ...rowErrors } = error;
      partErrors = partErrors ?? part;

      return rowErrors;
    });

    return partErrors ? { part: partErrors, items } : { items };
  }, []);

  return useCreateApiFormModal({
    url: ApiEndpoints.bom_list,
    title: t`Add Parts to BOM`,
    preFormContent: (
      <Alert color='blue'>
        {t`The selected parts will be added to the BOM of the selected assembly`}
      </Alert>
    ),
    fields: fields,
    processFormData: processFormData,
    processFormErrors: processFormErrors,
    successMessage: t`Parts added to BOM`,
    onFormSuccess: onFormSuccess
  });
}
