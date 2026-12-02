from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db.models import User, UserRole
from app.modules.auth.dependencies import require_roles
from app.modules.monitoring.schemas import MonitoringResponse
from app.modules.monitoring.service import MonitoringService


router = APIRouter(prefix="/monitoring", tags=["monitoring"])
monitoring_reader = require_roles(
    UserRole.ADMIN, UserRole.ANALYST, UserRole.MANAGER
)


@router.get("", response_model=MonitoringResponse)
def get_monitoring(
    run_id: int = Query(ge=1),
    window_days: int = Query(default=30, ge=7, le=90),
    session: Session = Depends(get_db),
    _user: User = Depends(monitoring_reader),
) -> MonitoringResponse:
    return MonitoringService(session).get(run_id, window_days=window_days)
