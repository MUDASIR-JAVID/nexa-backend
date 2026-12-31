from datetime import datetime, timezone, timedelta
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


# 1. Status ko "viewed" mark karna
@router.post("/{status_id}/view")
def mark_status_viewed(
    status_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    status_item = db.query(models.Status).filter(models.Status.id == status_id).first()
    if not status_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Status nahi mila.",
        )

    # Apna khud ka status view count nahi karna
    if status_item.user_id == current_user.id:
        return {"message": "Apna status view count nahi hota."}

    # Check karo kahin pehle se view to nahi kiya hua
    already_viewed = (
        db.query(models.StatusView)
        .filter(
            models.StatusView.status_id == status_id,
            models.StatusView.viewer_id == current_user.id,
        )
        .first()
    )
    if not already_viewed:
        db.add(models.StatusView(status_id=status_id, viewer_id=current_user.id))
        db.commit()

    return {"message": "Status view record ho gaya."}


# 2. Status ke viewers ki list aur count dekhna (Sirf Owner ke liye)
@router.get("/{status_id}/views")
def get_status_views(
    status_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    status_item = db.query(models.Status).filter(models.Status.id == status_id).first()
    if not status_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Status nahi mila.",
        )

    if status_item.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sirf status ka owner hi viewers dekh sakta hai.",
        )

    views = (
        db.query(models.User, models.StatusView.viewed_at)
        .join(models.StatusView, models.User.id == models.StatusView.viewer_id)
        .filter(models.StatusView.status_id == status_id)
        .all()
    )

    return {
        "status_id": status_id,
        "total_views": len(views),
        "viewers": [
            {
                "user_id": user.id,
                "username": user.username,
                "viewed_at": viewed_at.isoformat(),
            }
            for user, viewed_at in views
        ],
    }
