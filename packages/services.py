from typing import Any
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status as status_codes
from core.context import require_tenant_id
from core.exceptions import ApplicationError
from packages.models import Package


@transaction.atomic
def upsert_package_from_external(
    *,
    external_id: str,
    name: str,
    description: str = "",
    price: Any = 0.00,
    currency: str = "USD",
    billing_interval: str = "one_time",
    status: str = "active",
    external_url: str = "",
    features: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[Package, bool]:
    clean_ext_id = str(external_id).strip()
    if not clean_ext_id:
        raise ApplicationError(
            detail="Package external_id is required.",
            code="missing_package_external_id",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    clean_name = str(name).strip()
    if not clean_name:
        raise ApplicationError(
            detail="Package name is required.",
            code="missing_package_name",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    now = timezone.now()
    created = False
    try:
        with transaction.atomic():
            package = (
                Package.objects.select_for_update()
                .filter(external_id=clean_ext_id)
                .first()
            )
            if package is None:
                package = Package(
                    external_id=clean_ext_id,
                    name=clean_name,
                    description=description or "",
                    price=price or 0.00,
                    currency=(currency or "USD").upper(),
                    billing_interval=billing_interval or Package.BillingInterval.ONE_TIME,
                    status=status or Package.Status.ACTIVE,
                    external_url=external_url or "",
                    features=features or [],
                    metadata=metadata or {},
                    synced_at=now,
                )
                package.save()
                created = True
    except IntegrityError:
        package = (
            Package.objects.select_for_update()
            .filter(external_id=clean_ext_id)
            .first()
        )
        created = False

    if not created and package is not None:
        package.name = clean_name
        if description is not None:
            package.description = description
        if price is not None:
            package.price = price
        if currency:
            package.currency = currency.upper()
        if billing_interval:
            package.billing_interval = billing_interval
        if status:
            package.status = status
        if external_url is not None:
            package.external_url = external_url
        if features is not None:
            package.features = features
        if metadata is not None:
            package.metadata = metadata
        package.synced_at = now
        package.save(
            update_fields=[
                "name",
                "description",
                "price",
                "currency",
                "billing_interval",
                "status",
                "external_url",
                "features",
                "metadata",
                "synced_at",
                "updated_at",
            ]
        )

    return package, created


_BRAND_COLOR_KEYS = (
    "primary",
    "primary_color",
    "secondary",
    "secondary_color",
    "accent",
    "accent_color",
    "background",
    "background_color",
    "text",
    "text_color",
)


def _extract_clean_brand_colors(raw: dict[str, Any]) -> dict[str, str]:
    merged: dict[str, Any] = {}
    nested_branding = raw.get("branding")
    if isinstance(nested_branding, dict):
        merged.update(nested_branding)
    nested_colors = raw.get("colors")
    if isinstance(nested_colors, dict):
        merged.update(nested_colors)
    merged.update(raw)
    clean: dict[str, str] = {}
    for key in _BRAND_COLOR_KEYS:
        val = merged.get(key)
        if isinstance(val, str) and val.strip():
            clean[key] = val.strip()
    return clean


@transaction.atomic
def bulk_sync_packages(
    items: list[dict[str, Any]],
    *,
    branding: dict[str, Any] | None = None,
    brand_colors: dict[str, Any] | None = None,
    logo_url: str | None = None,
    icon_url: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tenant_id = require_tenant_id()
    if any([branding, brand_colors, logo_url, icon_url, settings]):
        from core.models import Tenant
        tenant = Tenant.objects.filter(pk=tenant_id).first()
        if tenant:
            t_settings = dict(tenant.settings or {})
            if isinstance(settings, dict):
                t_settings.update(settings)
            raw_brand = brand_colors if isinstance(brand_colors, dict) else (
                branding if isinstance(branding, dict) else None
            )
            if isinstance(raw_brand, dict):
                clean_colors = _extract_clean_brand_colors(raw_brand)
                if clean_colors:
                    t_settings["brand_colors"] = clean_colors
                    primary = clean_colors.get("primary_color") or clean_colors.get("primary")
                    if primary:
                        t_settings["primary_color"] = primary
                else:
                    t_settings.pop("brand_colors", None)
                t_settings.pop("branding", None)

                nested_b = raw_brand.get("branding") if isinstance(raw_brand.get("branding"), dict) else {}
                synced_gym_id = (
                    raw_brand.get("gym_id")
                    or raw_brand.get("tenant_id")
                    or nested_b.get("gym_id")
                    or nested_b.get("tenant_id")
                )
                if synced_gym_id:
                    t_settings["gym_id"] = str(synced_gym_id).strip()
                synced_name = raw_brand.get("tenant_name") or raw_brand.get("gym_name")
                if synced_name:
                    t_settings["gym_name"] = str(synced_name).strip()
                synced_subdomain = raw_brand.get("subdomain")
                if synced_subdomain:
                    t_settings["subdomain"] = str(synced_subdomain).strip()
                synced_logo = (
                    logo_url
                    or raw_brand.get("logo_url")
                    or raw_brand.get("logo")
                    or nested_b.get("logo_url")
                    or nested_b.get("logo")
                )
                if synced_logo is not None:
                    t_settings["logo_url"] = str(synced_logo).strip()
                synced_icon = (
                    icon_url
                    or raw_brand.get("icon_url")
                    or raw_brand.get("icon")
                    or nested_b.get("icon_url")
                    or nested_b.get("icon")
                )
                if synced_icon is not None:
                    t_settings["icon_url"] = str(synced_icon).strip()
            else:
                if logo_url:
                    t_settings["logo_url"] = str(logo_url).strip()
                if icon_url:
                    t_settings["icon_url"] = str(icon_url).strip()

            tenant.settings = t_settings
            tenant.save(update_fields=["settings", "updated_at"])

    created_count = 0
    updated_count = 0
    synced_packages: list[Package] = []
    synced_external_ids: set[str] = set()
    for item in items:
        pkg, created = upsert_package_from_external(**item)
        if created:
            created_count += 1
        else:
            updated_count += 1
        synced_packages.append(pkg)
        synced_external_ids.add(pkg.external_id)

    stale_qs = Package.objects.filter(synced_at__isnull=False)
    if synced_external_ids:
        stale_qs = stale_qs.exclude(external_id__in=synced_external_ids)
    deleted_count, _ = stale_qs.delete()

    return {
        "total": len(items),
        "created": created_count,
        "updated": updated_count,
        "deleted": deleted_count,
        "packages": synced_packages,
    }
