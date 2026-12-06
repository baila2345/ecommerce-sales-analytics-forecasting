from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db.models import User, UserRole
from app.modules.auth.dependencies import require_roles
from app.modules.customers.schemas import (
    RfmPageResponse,
    RfmSnapshotCreateRequest,
    RfmSnapshotHistoryResponse,
)
from app.modules.customers.service import CustomerService


router = APIRouter(prefix="/customers", tags=["customers"])
customer_reader = require_roles(
    UserRole.ADMIN, UserRole.ANALYST, UserRole.MANAGER
)
customer_builder = require_roles(UserRole.ADMIN, UserRole.ANALYST)


@router.post("/rfm/snapshots", response_model=RfmPageResponse, status_code=201)
def create_rfm_snapshot(
    request: RfmSnapshotCreateRequest,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_db),
    user: User = Depends(customer_builder),
) -> RfmPageResponse:
    return CustomerService(session).create(
        request, user, page=page, page_size=page_size
    )


@router.get("/rfm", response_model=RfmPageResponse)
def get_rfm_snapshot(
    snapshot_id: int = Query(ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_db),
    _user: User = Depends(customer_reader),
) -> RfmPageResponse:
    return CustomerService(session).get(snapshot_id, page, page_size)


@router.get("/rfm/history", response_model=list[RfmSnapshotHistoryResponse])
def rfm_history(
    dataset_fingerprint: str = Query(pattern=r"^[0-9a-f]{64}$"),
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_db),
    _user: User = Depends(customer_reader),
) -> list[RfmSnapshotHistoryResponse]:
    return CustomerService(session).history(dataset_fingerprint, limit)
