from typing import Literal
from pydantic import BaseModel, Field

class LoginIn(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)

class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int

class UserOut(BaseModel):
    username: str
    role: Literal["operator", "engineer", "planner", "admin"]