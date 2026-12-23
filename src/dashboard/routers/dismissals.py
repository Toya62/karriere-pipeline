"""Dismissal endpoints: list and permanently dismiss jobs."""

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException

from src.dashboard.cache import cache_delete_prefix
from src.dashboard.dismissals import add_to_dismissed, load_dismissed_df
from src.dashboard.routers.auth import get_current_user
from src.dashboard.git_ops import git_sync_async
from src.dashboard.schemas import DismissRequest, SuccessResponse
from src.dashboard.state import CACHE

router = APIRouter(prefix="/api", tags=["dismissals"])


@router.get("/dismissed")
def list_dismissed(current_user: dict = Depends(get_current_user)):
    """Return every job the current user has dismissed."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        df = load_dismissed_df(user_id=user_id)
        if df.empty:
            return []
        return df.astype(object).where(pd.notnull(df), None).to_dict(orient='records')
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/dismissed", response_model=SuccessResponse)
def dismiss_job(body: DismissRequest, current_user: dict = Depends(get_current_user)):
    """Permanently record a dismissal for the current user."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        add_to_dismissed(
            job_url=body.job_url,
            company=body.company,
            position=body.position,
            user_id=user_id,
        )
        cache_delete_prefix("jobs")
        git_sync_async("feat: crm dismiss job [auto]")
        return {"success": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
