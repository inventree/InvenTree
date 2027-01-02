import { UserRoles } from '@lib/enums/Roles';
import type { ApiFormFieldSet } from '@lib/types/Forms';
import { t } from '@lingui/core/macro';
import { IconBuildingStore, IconCopy, IconPackages } from '@tabler/icons-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useGlobalSettingsState } from '../states/SettingsStates';
import { useUserState } from '../states/UserState';
import { TagsField } from './CommonFields';

/**
 * Construct a set of fields for creating / editing a Part instance
 */
export function usePartFields({
  create = false,
  partId,
  duplicatePartInstance
}: {
  partId?: number;
  duplicatePartInstance?: any;
  create?: boolean;
}): ApiFormFieldSet {
  const globalSettings = useGlobalSettingsState();
  const user = useUserState();

  const [virtual, setVirtual] = useState<boolean | undefined>(undefined);
  const [purchaseable, setPurchaseable] = useState<boolean | undefined>(
    undefined
  );
  const [initialStockLocation, setInitialStockLocation] = useState<
    number | null
  >(null);
  const initialStockLocationOverridden = useRef(false);

  const partDefaultLocation = useRef<number | null>(null);
  const categoryDefaultLocation = useRef<number | null>(null);

  // Set the initial state for the tracked fields based on the global settings
  useEffect(() => {
    setVirtual(globalSettings.isSet('PART_VIRTUAL'));
    setPurchaseable(globalSettings.isSet('PART_PURCHASEABLE'));
  }, [partId, create]);

  return useMemo(() => {
    const fields: ApiFormFieldSet = {
      category: {
        filters: {
          structural: false
        },
        onValueChange: (_value, category) => {
          categoryDefaultLocation.current = category?.default_location ?? null;

          // A part-specific default location takes precedence over the
          // category default location.
          if (create && !initialStockLocationOverridden.current) {
            setInitialStockLocation(
              partDefaultLocation.current ?? categoryDefaultLocation.current
            );
          }
        }
      },
      name: {},
      IPN: {
        // The IPN of an existing part can only be changed if permitted
        disabled: !create && !globalSettings.isSet('PART_ALLOW_EDIT_IPN', true)
      },
      description: {},
      revision: {},
      revision_of: {
        filters: {
          is_template: false,
          assembly: globalSettings.isSet('PART_REVISION_ASSEMBLY_ONLY')
            ? true
            : undefined
        }
      },
      variant_of: {
        filters: {
          is_template: true
        }
      },
      keywords: {},
      tags: TagsField({}),
      units: {},
      link: {},
      default_location: {
        hidden: virtual,
        onValueChange: (value) => {
          partDefaultLocation.current = value ?? null;

          // Pre-fill the initial stock location, unless the user has already
          // selected a different location.
          if (!initialStockLocationOverridden.current) {
            setInitialStockLocation(
              partDefaultLocation.current ?? categoryDefaultLocation.current
            );
          }
        },
        filters: {
          structural: false
        }
      },
      default_expiry: {},
      minimum_stock: {
        hidden: virtual
      },
      maximum_stock: {
        hidden: virtual
      },
      responsible: {
        filters: {
          is_active: true
        }
      },
      component: {
        default: globalSettings.isSet('PART_COMPONENT')
      },
      assembly: {
        default: globalSettings.isSet('PART_ASSEMBLY')
      },
      is_template: {
        default: globalSettings.isSet('PART_TEMPLATE')
      },
      testable: {
        default: false
      },
      trackable: {
        default: globalSettings.isSet('PART_TRACKABLE')
      },
      require_serial: {
        default: false
      },
      purchaseable: {
        value: purchaseable,
        default: globalSettings.isSet('PART_PURCHASEABLE'),
        onValueChange: (value: boolean) => {
          setPurchaseable(value);
        }
      },
      salable: {
        default: globalSettings.isSet('PART_SALABLE')
      },
      virtual: {
        default: globalSettings.isSet('PART_VIRTUAL'),
        value: virtual,
        onValueChange: (value: boolean) => {
          setVirtual(value);
        }
      },
      consumable: {
        default: false
      },
      locked: {},
      active: {},
      starred: {
        field_type: 'boolean',
        label: t`Subscribed`,
        description: t`Subscribe to notifications for this part`,
        disabled: false,
        required: false
      }
    };

    // Additional fields for creation
    if (create && !virtual) {
      fields.copy_category_parameters = {
        value: globalSettings.isSet('PART_CATEGORY_PARAMETERS', true)
      };

      // Creating initial stock requires the 'stock' role
      if (
        globalSettings.isSet('PART_CREATE_INITIAL') &&
        user.hasAddRole(UserRoles.stock)
      ) {
        fields.initial_stock = {
          icon: <IconPackages />,
          children: {
            quantity: {
              value: 0
            },
            location: {
              value: initialStockLocation,
              onValueChange: (value) => {
                initialStockLocationOverridden.current = true;
                setInitialStockLocation(value);
              }
            }
          }
        };
      }

      if (purchaseable && globalSettings.isSet('PART_CREATE_SUPPLIER', true)) {
        fields.initial_supplier = {
          icon: <IconBuildingStore />,
          children: {
            supplier: {
              filters: {
                is_supplier: true
              }
            },
            sku: {},
            manufacturer: {
              filters: {
                is_manufacturer: true
              }
            },
            mpn: {}
          }
        };
      }
    }

    // Additional fields for part duplication
    if (create && duplicatePartInstance?.pk) {
      fields.duplicate = {
        icon: <IconCopy />,
        children: {
          original: {
            value: duplicatePartInstance?.pk,
            hidden: true
          },
          copy_image: {
            value: true
          },
          copy_bom: {
            // Copying the BOM requires the 'bom' role
            value:
              user.hasAddRole(UserRoles.bom) &&
              globalSettings.isSet('PART_COPY_BOM'),
            hidden:
              !duplicatePartInstance?.assembly ||
              !user.hasAddRole(UserRoles.bom)
          },
          copy_notes: {
            value: true
          },
          copy_parameters: {
            value: globalSettings.isSet('PART_COPY_PARAMETERS')
          },
          skip_unique_parameters: {},
          copy_tests: {
            value: globalSettings.isSet('PART_COPY_TESTS', true),
            hidden: !duplicatePartInstance?.testable
          }
        }
      };
    }

    if (globalSettings.isSet('PART_REVISION_ASSEMBLY_ONLY')) {
      fields.revision_of.filters['assembly'] = true;
    }

    // Pop 'revision' field if PART_ENABLE_REVISION is False
    if (!globalSettings.isSet('PART_ENABLE_REVISION')) {
      delete fields['revision'];
      delete fields['revision_of'];
    }

    // Pop 'expiry' field if expiry not enabled
    if (!globalSettings.isSet('STOCK_ENABLE_EXPIRY')) {
      delete fields['default_expiry'];
    }

    // Remove "locked" field if locking not enabled
    if (!globalSettings.isSet('PART_ENABLE_LOCKING')) {
      delete fields['locked'];
    }

    if (create) {
      delete fields['starred'];
    }

    return fields;
  }, [
    partId,
    virtual,
    purchaseable,
    initialStockLocation,
    create,
    globalSettings,
    duplicatePartInstance,
    user
  ]);
}

/**
 * Construct a set of fields for creating / editing a PartCategory instance
 */
export function partCategoryFields({
  create
}: {
  create?: boolean;
}): ApiFormFieldSet {
  const fields: ApiFormFieldSet = useMemo(() => {
    const fields: ApiFormFieldSet = {
      parent: {
        description: t`Parent part category`,
        required: false
      },
      name: {},
      description: {},
      default_location: {
        filters: {
          structural: false
        }
      },
      default_keywords: {},
      structural: {},
      starred: {
        field_type: 'boolean',
        label: t`Subscribed`,
        description: t`Subscribe to notifications for this category`,
        disabled: false,
        required: false
      },
      icon: {
        field_type: 'icon'
      }
    };

    if (create) {
      delete fields['starred'];
    }

    return fields;
  }, [create]);

  return fields;
}

export function partStocktakeFields(): ApiFormFieldSet {
  return {
    part: {
      hidden: true
    },
    quantity: {},
    item_count: {},
    cost_min: {},
    cost_min_currency: {},
    cost_max: {},
    cost_max_currency: {}
  };
}
