"""Import every model module so `Base.metadata` is complete (used by Alembic)."""

from app.models import (  # noqa: F401
    accounting,
    devices,
    market,
    operations,
    partners,
    platforms,
    revenue,
    salad,
    system,
    users,
)
from app.models.accounting import (
    DailyDevicePnl,
    ElectricityBill,
    ElectricityBillPartner,
    ElectricityPayment,
    InvoiceNote,
    InvoiceNoteImage,
    PartnerAllocation,
    PartnerInvoice,
    PartnerTransaction,
    WalletSale,
    WalletSalePart,
)
from app.models.devices import (
    Device,
    DeviceGpu,
    DeviceRate,
    EnrollAttempt,
    GpuModel,
    MaintenanceLog,
    ReferenceHashrate,
)
from app.models.market import MarketCardPrice, MarketSample
from app.models.operations import ElectricityTariff, Expense, TelemetryReading
from app.models.partners import (
    Asset,
    Contribution,
    OwnershipShare,
    Partner,
    PartnerElectricityPrice,
    Project,
)
from app.models.platforms import (
    DevicePlatformLink,
    DeviceStatusSnapshot,
    IntegrationAccount,
    Platform,
    PlatformSnapshot,
    SyncRun,
)
from app.models.revenue import FxRate, Payout, Rental, RevenueRecord
from app.models.salad import SaladDemandSample, SaladEntry
from app.models.system import Alert, AlertRule, AppSetting, AuditLog, Backup
from app.models.users import LoginAttempt, User, UserSession

__all__ = [
    "Alert", "AlertRule", "AppSetting", "Asset", "AuditLog", "Backup", "Contribution",
    "DailyDevicePnl", "Device", "DeviceGpu", "DevicePlatformLink", "DeviceRate",
    "DeviceStatusSnapshot", "ElectricityTariff", "EnrollAttempt", "Expense", "FxRate", "GpuModel",
    "IntegrationAccount", "InvoiceNote", "InvoiceNoteImage", "LoginAttempt",
    "MaintenanceLog", "OwnershipShare",
    "Partner",
    "ElectricityBill", "ElectricityBillPartner", "ElectricityPayment", "MarketCardPrice",
    "MarketSample",
    "PartnerAllocation", "PartnerElectricityPrice", "PartnerInvoice", "PartnerTransaction",
    "Payout", "Platform",
    "PlatformSnapshot", "Project", "ReferenceHashrate", "Rental", "RevenueRecord",
    "SaladDemandSample", "SaladEntry", "SyncRun",
    "TelemetryReading", "User", "UserSession", "WalletSale", "WalletSalePart",
]
