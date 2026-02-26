from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from database import Base
from database import get_db
from dependencies import get_current_user, get_current_superuser
from user import User
from schemas import UserResponse, MessageResponse
router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=UserResponse)
def get_my_profile(current_user: User = Depends(get_current_user)):
    """Get authenticated user's profile."""
    return current_user


@router.delete("/me", response_model=MessageResponse)
def delete_my_account(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Soft-delete (deactivate) current user account."""
    current_user.is_active = False
    db.commit()
    return MessageResponse(message="Account deactivated successfully.")


# ─── Admin Endpoints ──────────────────────────────────────────────────────────

@router.get("/", response_model=list[UserResponse])
def list_users(
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
    _admin: User = Depends(get_current_superuser),  # Superuser only!
):
    """[Admin] List all users."""
    return db.query(User).offset(skip).limit(limit).all()


@router.put("/{user_id}/activate", response_model=MessageResponse)
def activate_user(
    user_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(get_current_superuser),
):
    """[Admin] Activate a user account."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    user.is_active = True
    db.commit()
    return MessageResponse(message=f"User {user.email} activated.")


@router.put("/{user_id}/deactivate", response_model=MessageResponse)
def deactivate_user(
    user_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(get_current_superuser),
):
    """[Admin] Deactivate a user account."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    user.is_active = False
    db.commit()
    return MessageResponse(message=f"User {user.email} deactivated.")
