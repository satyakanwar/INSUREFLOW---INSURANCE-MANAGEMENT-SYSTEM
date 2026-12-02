import uuid
from datetime import datetime

from pydantic import EmailStr, Field, field_validator

from insureflow_common.schemas import ApiModel

PHONE_PATTERN = r"^\+?[0-9]{10,15}$"


class RegisterRequest(ApiModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)

    @field_validator("email")
    @classmethod
    def lower(cls, v: str) -> str:
        return v.lower()


class LoginRequest(ApiModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    otp: str | None = Field(default=None, pattern=r"^\d{6}$")


class UserOut(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    user_type: str
    roles: list[str]
    is_active: bool
    email_verified: bool
    mfa_enabled: bool
    last_login_at: datetime | None
    created_at: datetime


class TokenResponse(ApiModel):
    access_token: str
    token_type: str = "Bearer"  # noqa: S105 - token type label, not a secret
    expires_in: int
    user: UserOut
    mfa_setup_required: bool = False


class TokenRequest(ApiModel):
    token: str = Field(min_length=10, max_length=200)


class ForgotPasswordRequest(ApiModel):
    email: EmailStr


class ResetPasswordRequest(ApiModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(ApiModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class MfaSetupResponse(ApiModel):
    secret: str
    otpauth_url: str


class OtpRequest(ApiModel):
    otp: str = Field(pattern=r"^\d{6}$")


class ServiceTokenRequest(ApiModel):
    client_id: str = Field(min_length=1, max_length=100)
    client_secret: str = Field(min_length=1, max_length=200)


class ServiceTokenResponse(ApiModel):
    access_token: str
    expires_in: int


class CreateStaffRequest(ApiModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    roles: list[str] = Field(min_length=1)
    temporary_password: str = Field(min_length=1, max_length=128)


class RolesUpdate(ApiModel):
    roles: list[str] = Field(min_length=1)
