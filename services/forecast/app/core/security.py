from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import ApiError

_bearer = HTTPBearer(auto_error=False)


@dataclass
class User:
    username: str
    role: str


def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> User:
    if creds is None:
        raise ApiError(401, "unauthorized", "Missing bearer token")
    s = request.app.state.settings
    try:
        payload = jwt.decode(creds.credentials, s.jwt_secret, algorithms=[s.jwt_algorithm])
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "token_expired", "Token has expired")
    except jwt.InvalidTokenError:
        raise ApiError(401, "invalid_token", "Invalid token")
    return User(username=str(payload.get("sub", "")), role=str(payload.get(s.jwt_role_claim, "")))


def require_roles(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role != "admin" and user.role not in roles:
            raise ApiError(403, "forbidden", f"Role '{user.role}' may not access this resource")
        return user
    return dep
