import { registerModelPreviews } from '@lib/enums/ModelInformation';
import { BuildOrderPreviewComponent } from './models/BuildOrderPreview';
import { CompanyPreviewComponent } from './models/CompanyPreview';
import { GroupPreviewComponent } from './models/GroupPreview';
import { ManufacturerPartPreviewComponent } from './models/ManufacturerPartPreview';
import { PartCategoryPreviewComponent } from './models/PartCategoryPreview';
import { PartPreviewComponent } from './models/PartPreview';
import { PurchaseOrderPreviewComponent } from './models/PurchaseOrderPreview';
import { RepairOrderPreviewComponent } from './models/RepairOrderPreview';
import { ReturnOrderPreviewComponent } from './models/ReturnOrderPreview';
import { SalesOrderPreviewComponent } from './models/SalesOrderPreview';
import { SalesOrderShipmentPreviewComponent } from './models/SalesOrderShipmentPreview';
import { StockLocationPreviewComponent } from './models/StockLocationPreview';
import { StockLocationTypePreviewComponent } from './models/StockLocationTypePreview';
import { StockPreviewComponent } from './models/StockPreview';
import { SupplierPartPreviewComponent } from './models/SupplierPartPreview';
import { TransferOrderPreviewComponent } from './models/TransferOrderPreview';
import { UserPreviewComponent } from './models/UserPreview';

registerModelPreviews({
  part: PartPreviewComponent,
  supplierpart: SupplierPartPreviewComponent,
  manufacturerpart: ManufacturerPartPreviewComponent,
  partcategory: PartCategoryPreviewComponent,
  stockitem: StockPreviewComponent,
  stocklocation: StockLocationPreviewComponent,
  stocklocationtype: StockLocationTypePreviewComponent,
  build: BuildOrderPreviewComponent,
  company: CompanyPreviewComponent,
  purchaseorder: PurchaseOrderPreviewComponent,
  salesorder: SalesOrderPreviewComponent,
  salesordershipment: SalesOrderShipmentPreviewComponent,
  returnorder: ReturnOrderPreviewComponent,
  repairorder: RepairOrderPreviewComponent,
  transferorder: TransferOrderPreviewComponent,
  user: UserPreviewComponent,
  group: GroupPreviewComponent
});
