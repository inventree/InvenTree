import { t } from '@lingui/core/macro';
import { Skeleton, Stack } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import {
  IconCloudDownload,
  IconCurrencyDollar,
  IconInfoCircle,
  IconPackages,
  IconShoppingCart
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { type ReactNode, useCallback, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router';

import { ApiEndpoints } from '@lib/enums/ApiEndpoints';
import { ModelFeature } from '@lib/enums/ModelFeature';
import { ModelType } from '@lib/enums/ModelType';
import { UserRoles } from '@lib/enums/Roles';
import { apiUrl } from '@lib/functions/Api';
import { formatDecimal } from '@lib/functions/Formatting';
import { getDetailUrl } from '@lib/functions/Navigation';
import type { PanelType } from '@lib/types/Panel';
import AdminButton from '../../components/buttons/AdminButton';
import DetailsBadge from '../../components/details/DetailsBadge';
import {
  DeleteItemAction,
  DuplicateItemAction,
  EditItemAction,
  OptionsActionDropdown
} from '../../components/items/ActionDropdown';
import InstanceDetail from '../../components/nav/InstanceDetail';
import { PageDetail } from '../../components/nav/PageDetail';
import { PanelGroup } from '../../components/panels/PanelGroup';
import { useApi } from '../../contexts/ApiContext';
import { useSupplierPartFields } from '../../forms/CompanyForms';
import { showApiErrorMessage } from '../../functions/notifications';
import useBackgroundTask from '../../hooks/UseBackgroundTask';
import {
  useCreateApiFormModal,
  useDeleteApiFormModal,
  useEditApiFormModal
} from '../../hooks/UseForm';
import { useInstance } from '../../hooks/UseInstance';
import { useModelFeatureActions } from '../../hooks/UseModelFeatureActions';
import { useUserState } from '../../states/UserState';
import { PurchaseOrderTable } from '../../tables/purchasing/PurchaseOrderTable';
import SupplierPriceBreakTable from '../../tables/purchasing/SupplierPriceBreakTable';
import { StockItemTable } from '../../tables/stock/StockItemTable';
import { SupplierPartDetailsPanel } from './SupplierPartDetailsPanel';

export default function SupplierPartDetail() {
  const { id } = useParams();

  const user = useUserState();

  const navigate = useNavigate();

  const {
    instance: supplierPart,
    instanceQuery,
    refreshInstance
  } = useInstance({
    endpoint: ApiEndpoints.supplier_part_list,
    pk: id,
    hasPrimaryKey: true,
    params: {
      part_detail: true,
      supplier_detail: true,
      manufacturer_detail: true,
      tags: true
    }
  });

  const panels: PanelType[] = useMemo(() => {
    return [
      {
        name: 'details',
        label: t`Supplier Part Details`,
        icon: <IconInfoCircle />,
        content: (
          <SupplierPartDetailsPanel
            instance={supplierPart}
            allowImageEdit
            refreshInstance={refreshInstance}
          />
        )
      },
      {
        name: 'stock',
        label: t`Received Stock`,
        icon: <IconPackages />,
        content: supplierPart?.pk ? (
          <StockItemTable
            tableName='supplier-stock'
            allowAdd={false}
            params={{ supplier_part: supplierPart.pk }}
          />
        ) : (
          <Skeleton />
        )
      },
      {
        name: 'purchaseorders',
        label: t`Purchase Orders`,
        icon: <IconShoppingCart />,
        content: supplierPart?.pk ? (
          <PurchaseOrderTable
            supplierId={supplierPart.supplier}
            supplierPartId={supplierPart.pk}
          />
        ) : (
          <Skeleton />
        )
      },
      {
        name: 'pricing',
        label: t`Supplier Pricing`,
        icon: <IconCurrencyDollar />,
        content: supplierPart?.pk ? (
          <SupplierPriceBreakTable supplierPart={supplierPart} />
        ) : (
          <Skeleton />
        )
      }
    ];
  }, [supplierPart]);

  const featureActions = useModelFeatureActions({
    model: ModelType.supplierpart,
    instance: supplierPart,
    permission: {
      [ModelFeature.barcode]: user.hasChangeRole(UserRoles.purchase_order)
    }
  });

  const api = useApi();

  const canUpdate = user.hasChangeRole(UserRoles.purchase_order);

  // Does an active plugin support updating this supplier part from its supplier?
  const updateInfo = useQuery({
    queryKey: ['supplier-part-update', supplierPart?.pk],
    enabled: !!supplierPart?.pk && canUpdate,
    queryFn: () =>
      api
        .get(apiUrl(ApiEndpoints.plugin_supplier_part_update, supplierPart.pk))
        .then((response) => response.data)
        .catch(() => ({ can_update: false }))
  });

  const [updating, setUpdating] = useState<boolean>(false);
  const [updateTaskId, setUpdateTaskId] = useState<string>('');

  // The supplier is queried by the background worker:
  // monitor that task, and reload the supplier part once it has finished
  useBackgroundTask({
    taskId: updateTaskId,
    message: t`Updating supplier part from supplier`,
    successMessage: t`Supplier part updated`,
    failureMessage: t`Supplier part could not be updated`,
    errorMessage: t`Could not check the update status`,
    onComplete: () => {
      setUpdateTaskId('');
      setUpdating(false);
      refreshInstance();
    },
    onError: () => {
      setUpdateTaskId('');
      setUpdating(false);
    }
  });

  const updateFromSupplier = useCallback(() => {
    if (!supplierPart?.pk || updating) return;

    setUpdating(true);

    api
      .post(apiUrl(ApiEndpoints.plugin_supplier_part_update, supplierPart.pk))
      .then((response) => {
        if (response.data?.task_id) {
          // Offloaded to the background worker
          setUpdateTaskId(response.data.task_id);
          return;
        }

        // No worker running: the update has already run within the request
        const success = !!response.data?.success;

        notifications.show({
          title: success
            ? t`Supplier part updated`
            : t`Supplier part could not be updated`,
          message: success
            ? t`Data was updated from the supplier`
            : t`Check the server log for details`,
          color: success ? 'green' : 'red'
        });

        setUpdating(false);
        refreshInstance();
      })
      .catch((error) => {
        showApiErrorMessage({
          error: error,
          title: t`Update failed`
        });
        setUpdating(false);
      });
  }, [api, supplierPart?.pk, updating, refreshInstance]);

  const supplierPartActions = useMemo(() => {
    return [
      <AdminButton model={ModelType.supplierpart} id={supplierPart.pk} />,
      ...featureActions,
      <OptionsActionDropdown
        tooltip={t`Supplier Part Actions`}
        actions={[
          DuplicateItemAction({
            hidden: !user.hasAddRole(UserRoles.purchase_order),
            onClick: () => duplicateSupplierPart.open()
          }),
          EditItemAction({
            hidden: !user.hasChangeRole(UserRoles.purchase_order),
            onClick: () => editSupplierPart.open()
          }),
          {
            name: t`Update Availability`,
            tooltip: t`Manually record the quantity available from the supplier`,
            icon: <IconPackages color='blue' />,
            // Only offered when no plugin can update this supplier part
            hidden:
              !canUpdate ||
              !updateInfo.isSuccess ||
              !!updateInfo.data?.can_update,
            onClick: () => editAvailability.open()
          },
          {
            name: t`Update from Supplier`,
            tooltip: t`Fetch the latest stock and pricing data from the supplier`,
            icon: <IconCloudDownload color='blue' />,
            hidden: !canUpdate || !updateInfo.data?.can_update,
            disabled: updating,
            onClick: updateFromSupplier
          },
          DeleteItemAction({
            hidden: !user.hasDeleteRole(UserRoles.purchase_order),
            onClick: () => deleteSupplierPart.open()
          })
        ]}
      />
    ];
  }, [
    featureActions,
    user,
    supplierPart,
    canUpdate,
    updateInfo.data,
    updateInfo.isSuccess,
    updating,
    updateFromSupplier
  ]);

  const supplierPartFields = useSupplierPartFields({ editing: true });

  const editSupplierPart = useEditApiFormModal({
    url: ApiEndpoints.supplier_part_list,
    pk: supplierPart?.pk,
    title: t`Edit Supplier Part`,
    fields: supplierPartFields,
    onFormSuccess: refreshInstance
  });

  // Manually record the supplier's availability (also sets the "updated" date)
  const editAvailability = useEditApiFormModal({
    url: ApiEndpoints.supplier_part_list,
    pk: supplierPart?.pk,
    title: t`Update Availability`,
    fields: {
      available: {}
    },
    successMessage: t`Availability updated`,
    onFormSuccess: refreshInstance
  });

  const deleteSupplierPart = useDeleteApiFormModal({
    url: ApiEndpoints.supplier_part_list,
    pk: supplierPart?.pk,
    title: t`Delete Supplier Part`,
    onFormSuccess: () => {
      navigate(getDetailUrl(ModelType.part, supplierPart.part));
    }
  });

  const duplicateSupplierPartFields = useSupplierPartFields({
    duplicateSupplierPartId: supplierPart?.pk
  });

  const duplicateSupplierPart = useCreateApiFormModal({
    url: ApiEndpoints.supplier_part_list,
    title: t`Add Supplier Part`,
    fields: duplicateSupplierPartFields,
    initialData: {
      ...supplierPart
    },
    follow: true,
    modelType: ModelType.supplierpart
  });

  const breadcrumbs = useMemo(() => {
    return [
      {
        name: t`Purchasing`,
        url: '/purchasing/'
      },
      {
        name: supplierPart?.supplier_detail?.name ?? t`Supplier`,
        url: `/purchasing/supplier/${supplierPart?.supplier_detail?.pk ?? ''}`
      }
    ];
  }, [supplierPart]);

  const badges: ReactNode[] = useMemo(() => {
    return [
      <DetailsBadge
        label={t`Inactive`}
        tooltip={t`This supplier part is inactive`}
        color='red'
        visible={supplierPart.active == false}
      />,
      <DetailsBadge
        label={`${t`In Stock`}: ${formatDecimal(supplierPart.in_stock)}`}
        tooltip={t`Quantity of this supplier part in stock`}
        color={'green'}
        visible={
          supplierPart?.active &&
          supplierPart?.in_stock &&
          supplierPart?.in_stock > 0
        }
        key='in_stock'
      />,
      <DetailsBadge
        label={t`No Stock`}
        tooltip={t`There is no stock available for this supplier part`}
        color={'red'}
        visible={supplierPart.active && supplierPart.in_stock == 0}
        key='no_stock'
      />,
      <DetailsBadge
        label={`${t`On Order`}: ${formatDecimal(supplierPart.on_order)}`}
        tooltip={t`Quantity on order from outstanding purchase orders`}
        color='blue'
        visible={supplierPart.on_order > 0}
        key='on_order'
      />
    ];
  }, [supplierPart]);

  return (
    <>
      {deleteSupplierPart.modal}
      {duplicateSupplierPart.modal}
      {editSupplierPart.modal}
      {editAvailability.modal}
      <InstanceDetail
        query={instanceQuery}
        requiredRole={UserRoles.purchase_order}
      >
        <Stack gap='xs'>
          <PageDetail
            model={ModelType.supplierpart}
            id={supplierPart.pk}
            title={t`Supplier Part`}
            subtitle={[supplierPart.SKU, supplierPart.part_detail?.name]
              .filter(Boolean)
              .join(' - ')}
            breadcrumbs={breadcrumbs}
            lastCrumb={[
              {
                name: supplierPart.SKU,
                url: `/purchasing/supplier-part/${supplierPart.pk}/`
              }
            ]}
            badges={badges}
            actions={supplierPartActions}
            imageUrl={supplierPart?.part_detail?.thumbnail}
            editAction={editSupplierPart.open}
            editEnabled={user.hasChangePermission(ModelType.supplierpart)}
          />
          <PanelGroup
            pageKey='supplierpart'
            panels={panels}
            instance={supplierPart}
            reloadInstance={refreshInstance}
            model={ModelType.supplierpart}
            id={supplierPart.pk}
          />
        </Stack>
      </InstanceDetail>
    </>
  );
}
