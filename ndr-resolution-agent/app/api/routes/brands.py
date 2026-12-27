from fastapi import APIRouter, Depends

from app.core.container import get_container
from app.core.security import AuthContext, require_role
from app.service.brand_config import BrandPolicy

router = APIRouter()


@router.get("")
def list_brands(auth: AuthContext = Depends(require_role("viewer"))):
    container = get_container()
    return {"brands": [p.model_dump() for p in container.brand_store.list_policies()]}


@router.get("/{brand_name}")
def get_brand_policy(
    brand_name: str,
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    return container.brand_store.get_policy(brand_name).model_dump()


@router.put("/{brand_name}")
def upsert_brand_policy(
    brand_name: str,
    policy: BrandPolicy,
    auth: AuthContext = Depends(require_role("admin")),
):
    container = get_container()
    policy.brand_name = brand_name
    saved = container.brand_store.set_policy(policy)
    container.repository.record_audit(
        actor=auth.actor,
        role=auth.role,
        action="upsert_brand_policy",
        resource_type="brand",
        resource_id=brand_name,
        details=saved.model_dump(),
    )
    return saved.model_dump()
