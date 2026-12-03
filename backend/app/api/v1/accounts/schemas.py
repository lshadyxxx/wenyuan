from datetime import datetime
import re
from uuid import UUID
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


def validate_username(value):
    value = value.strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{2,63}', value):
        raise ValueError('用户名为 3～64 位英文字母、数字、下划线、点或短横线。')
    return value


def validate_password(value):
    if not 12 <= len(value) <= 128:
        raise ValueError('密码需为 12～128 个字符。')
    return value


class LoginInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class CreateAccount(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=3, max_length=64)
    _username = field_validator('username')(validate_username)


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=12, max_length=128)
    _password = field_validator('password')(validate_password)


class ChangePassword(PasswordInput):
    current_password: str = Field(min_length=1, max_length=128)


class EnabledInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool


class AccountView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    username: str
    role: Literal['admin', 'member']
    enabled: bool
    must_change_password: bool
    created_at: datetime


class AccountPage(BaseModel):
    items: list[AccountView]


class AuthView(BaseModel):
    account: AccountView
    expires_at: datetime
    csrf_token: str


class CredentialView(BaseModel):
    account: AccountView
    temporary_password: str
