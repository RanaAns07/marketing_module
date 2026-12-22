from typing import Any
import uuid
from django.db.models import QuerySet
from core.context import get_current_tenant_id
from packages.models import Package
from packages.services import extract_gym_id_from_package, get_tenant_connected_gym_id


def get_packages_queryset(filters: dict[str, Any] | None = None) -> QuerySet[Package]:
    qs = Package.objects.all()

    tenant_id = get_current_tenant_id()
    if tenant_id is not None:
        from core.models import Tenant
        tenant = Tenant.objects.filter(pk=tenant_id).only("settings").first()
        active_gym_id = get_tenant_connected_gym_id(tenant.settings if tenant else None)
        if active_gym_id:
            active_lower = active_gym_id.lower()
            stale_ids: list[Any] = []
            for pkg in qs.filter(synced_at__isnull=False).only("id", "metadata", "external_url"):
                pkg_gym_id = extract_gym_id_from_package(pkg.metadata, pkg.external_url)
                if pkg_gym_id and pkg_gym_id.lower() != active_lower:
                    stale_ids.append(pkg.id)
            if stale_ids:
                qs = qs.exclude(pk__in=stale_ids)

    if not filters:
        return qs
    status_filter = filters.get("status")
    if status_filter:
        qs = qs.filter(status=status_filter)
    search = filters.get("search")
    if search:
        qs = qs.filter(name__icontains=search)
    return qs


def get_package_by_external_id_or_id(val: str) -> Package | None:
    clean_val = str(val).strip()
    if not clean_val:
        return None
    try:
        parsed_uuid = uuid.UUID(clean_val)
        by_id = Package.objects.filter(pk=parsed_uuid).first()
        if by_id is not None:
            return by_id
    except (ValueError, TypeError):
        pass
    return Package.objects.filter(external_id=clean_val).first()
