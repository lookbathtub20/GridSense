from datetime import datetime, timedelta, timezone
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.core.config import settings
 
bearer_scheme = HTTPBearer(auto_error=False)
 
# Demo users for all 4 roles defined in contracts/api/platform.yaml
DEMO_USERS = {
    "operator": {"password": "operator123", "role": "operator"},
    "engineer": {"password": "engineer123", "role": "engineer"},
    "planner": {"password": "planner123", "role": "planner"},
    "admin": {"password": "admin123", "role": "admin"},
}
 
def create_access_token(username: str, role: str) -> tuple[str, int]:
    expires_in = settings.jwt_expire_minutes * 60
    exp = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    payload = {"sub": username, "role": role, "exp": exp}
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, expires_in
 
def get_current_user(creds: HTTPAuthorizationCredentials = Depends(bearer_scheme)) -> dict:
    if not creds:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    try:
        payload = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return {"username": payload["sub"], "role": payload["role"]}
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
 
def require_role(*allowed_roles: str):
    def _checker(user: dict = Depends(get_current_user)) -> dict:
        if user["role"] not in allowed_roles:
            raise HTTPException(status_code=403, detail="Insufficient role")
        return user
    return _checker
 