from sqlalchemy import or_
from .. import models, schemas, utils, oauth2
from fastapi import Body, FastAPI, Response, status, HTTPException, Depends, APIRouter
from sqlalchemy.orm import Session
from ..database import get_db
from typing import List

router = APIRouter(prefix="/users", tags=["User"])


@router.post("/", status_code=status.HTTP_201_CREATED, response_model=schemas.UserOut)
def create_user(user: schemas.UserCreate, db: Session = Depends(get_db)):

    # Hash the password - user.password
    hashed_password = utils.hash(user.password)
    user.password = hashed_password

    new_user = models.User(**user.dict())

    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user


@router.get("/search")
def search_users(
    q: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    users = (
        db.query(models.User)
        .filter(
            models.User.id != current_user.id,
            or_(
                models.User.username.ilike(f"%{q}%"),
                models.User.email.ilike(f"%{q}%"),
            ),
        )
        .limit(20)
        .all()
    )
    return [
        {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "is_online": u.is_online,
        }
        for u in users
    ]


@router.get("/{id}", response_model=schemas.UserOut)
def get_user(id: int, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.id == id).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"post with id: {id} does not exist",
        )
    return user


@router.patch("/shadow-toggle")
def toggle_shadow_proxy(
    enabled: bool,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    current_user.shadow_enabled = enabled
    db.commit()
    db.refresh(current_user)
    return {
        "user_id": current_user.id,
        "username": current_user.username,
        "shadow_enabled": current_user.shadow_enabled,
        "message": f"Shadow Proxy {'ON' if enabled else 'OFF'} ho gaya hai.",
    }
