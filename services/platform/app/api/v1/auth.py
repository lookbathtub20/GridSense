from fastapi import APIRouter, Depends, HTTPException
from app.core.security import DEMO_USERS, create_access_token, get_current_user
from app.schemas.auth import LoginIn, TokenOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/login", response_model=TokenOut)
def login(body: LoginIn):
    user = DEMO_USERS.get(body.username)
    if not user or user["password"] != body.password:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token, expires_in = create_access_token(body.username, user["role"])
    return TokenOut(access_token=token, expires_in=expires_in)

@router.get("/me", response_model=UserOut)
def me(user: dict = Depends(get_current_user)):
    return UserOut(**user)