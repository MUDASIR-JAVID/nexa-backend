from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from .. import models, schemas, oauth2
from ..database import get_db

router = APIRouter(prefix="/status", tags=["Status"])


# 1. Naya Status lagana (Text ya Media URL)
@router.post("/", status_code=status.HTTP_201_CREATED, response_model=schemas.StatusOut)
def create_status(
    status_data: schemas.StatusCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if not status_data.content and not status_data.media_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Status mein kam az kam text ya media_url hona zaroori hai.",
        )

    new_status = models.Status(user_id=current_user.id, **status_data.model_dump())
    db.add(new_status)
    db.commit()
    db.refresh(new_status)
    return new_status


# 2. Sirf Active (Non-Expired) Statuses dekhna
@router.get("/", response_model=List[schemas.StatusOut])
def get_active_statuses(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    now = datetime.now(timezone.utc)
    active_statuses = (
        db.query(models.Status)
        .filter(models.Status.expires_at > now)
        .order_by(models.Status.created_at.desc())
        .all()
    )
    return active_statuses


# 3. Apna Status delete karna
@router.delete("/{status_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_status(
    status_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    status_query = db.query(models.Status).filter(models.Status.id == status_id)
    found_status = status_query.first()

    if not found_status:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Status nahi mila."
        )

    if found_status.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tum sirf apna status delete kar sakte ho.",
        )

    status_query.delete(synchronize_session=False)
    db.commit()
    return None
