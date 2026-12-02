import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from insureflow_common.db import get_session
from insureflow_common.schemas import Message, Page
from insureflow_common.security import (
    ROLE_PERMISSIONS,
    CurrentPrincipal,
    Principal,
    ServicePrincipal,
    StaffPrincipal,
    require_permissions,
)

from .schemas import (
    ChangePasswordRequest,
    CreateStaffRequest,
    ForgotPasswordRequest,
    LoginRequest,
    MfaSetupResponse,
    OtpRequest,
    RegisterRequest,
    ResetPasswordRequest,
    RolesUpdate,
    ServiceTokenRequest,
    ServiceTokenResponse,
    TokenRequest,
    TokenResponse,
    UserOut,
)
from .service import AuthService

DB = Annotated[Session, Depends(get_session)]
COOKIE_PATH = "/api/v1/auth"
COOKIES = {"client": "if_client_rt", "admin": "if_admin_rt"}

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/v1", tags=["users"])
jwks_router = APIRouter(tags=["keys"])
internal_router = APIRouter(prefix="/internal", tags=["internal"])


def svc(request: Request, db: DB) -> AuthService:
    return AuthService(db, request.app.state.settings, request.app.state.keys)


Svc = Annotated[AuthService, Depends(svc)]


def user_out(u: Any) -> UserOut:
    return UserOut(
        id=u.id,
        email=u.email,
        full_name=u.full_name,
        phone=u.phone,
        user_type=u.user_type,
        roles=u.role_names,
        is_active=u.is_active,
        email_verified=u.email_verified,
        mfa_enabled=u.mfa_enabled,
        last_login_at=u.last_login_at,
        created_at=u.created_at,
    )


def _set_cookie(request: Request, response: Response, portal: str, raw: str) -> None:
    s = request.app.state.settings
    response.set_cookie(
        COOKIES[portal],
        raw,
        max_age=s.refresh_token_ttl_days * 86400,
        httponly=True,
        secure=s.cookie_secure,
        samesite="strict",
        path=COOKIE_PATH,
    )


def _token_response(request: Request, user: Any, access: str, mfa_setup_required: bool = False) -> TokenResponse:
    return TokenResponse(
        access_token=access,
        expires_in=request.app.state.settings.access_token_ttl_seconds,
        user=user_out(user),
        mfa_setup_required=mfa_setup_required,
    )


@auth_router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, service: Svc, db: DB) -> UserOut:
    user = service.register_customer(body.email, body.password, body.full_name, body.phone)
    db.commit()
    return user_out(user)


@auth_router.post("/verify-email", response_model=Message)
def verify_email(body: TokenRequest, service: Svc, db: DB) -> Message:
    service.verify_email(body.token)
    db.commit()
    return Message(message="Email verified. You can now log in.")


def _login(request: Request, response: Response, body: LoginRequest, service: AuthService, db: Session, user_type: str) -> TokenResponse:
    try:
        user, access, raw, setup = service.login(body.email, body.password, user_type, body.otp)
    finally:
        db.commit()  # persist failed-attempt counters and audit events even when login fails
    _set_cookie(request, response, "client" if user_type == "customer" else "admin", raw)
    return _token_response(request, user, access, setup)


@auth_router.post("/customer/login", response_model=TokenResponse)
def customer_login(request: Request, response: Response, body: LoginRequest, service: Svc, db: DB) -> TokenResponse:
    return _login(request, response, body, service, db, "customer")


@auth_router.post("/staff/login", response_model=TokenResponse)
def staff_login(request: Request, response: Response, body: LoginRequest, service: Svc, db: DB) -> TokenResponse:
    return _login(request, response, body, service, db, "staff")


@auth_router.post("/refresh", response_model=TokenResponse)
def refresh(
    request: Request, response: Response, service: Svc, db: DB, portal: str = Query("client", pattern="^(client|admin)$")
) -> TokenResponse:
    user, access, raw = service.refresh(request.cookies.get(COOKIES[portal]), portal)
    db.commit()
    _set_cookie(request, response, portal, raw)
    return _token_response(request, user, access)


@auth_router.post("/logout", response_model=Message)
def logout(
    request: Request, response: Response, service: Svc, db: DB, portal: str = Query("client", pattern="^(client|admin)$")
) -> Message:
    service.logout(request.cookies.get(COOKIES[portal]))
    db.commit()
    response.delete_cookie(COOKIES[portal], path=COOKIE_PATH)
    return Message(message="Logged out")


@auth_router.post("/password/forgot", response_model=Message, status_code=status.HTTP_202_ACCEPTED)
def forgot(body: ForgotPasswordRequest, service: Svc, db: DB) -> Message:
    service.forgot_password(body.email)
    db.commit()
    return Message(message="If an account exists for this email, a reset link has been sent.")


@auth_router.post("/password/reset", response_model=Message)
def reset(body: ResetPasswordRequest, service: Svc, db: DB) -> Message:
    service.reset_password(body.token, body.new_password)
    db.commit()
    return Message(message="Password updated. Please log in.")


@auth_router.post("/password/change", response_model=Message)
def change_password(body: ChangePasswordRequest, principal: CurrentPrincipal, service: Svc, db: DB) -> Message:
    service.change_password(principal.user_id, body.current_password, body.new_password)
    db.commit()
    return Message(message="Password changed. Other sessions were signed out.")


@auth_router.get("/me", response_model=UserOut)
def me(principal: CurrentPrincipal, service: Svc) -> UserOut:
    return user_out(service.get_user(principal.user_id))


@auth_router.post("/mfa/setup", response_model=MfaSetupResponse)
def mfa_setup(principal: StaffPrincipal, service: Svc, db: DB) -> MfaSetupResponse:
    secret, url = service.mfa_setup(principal.user_id)
    db.commit()
    return MfaSetupResponse(secret=secret, otpauth_url=url)


@auth_router.post("/mfa/enable", response_model=Message)
def mfa_enable(body: OtpRequest, principal: StaffPrincipal, service: Svc, db: DB) -> Message:
    service.mfa_enable(principal.user_id, body.otp)
    db.commit()
    return Message(message="Two-factor authentication enabled")


@auth_router.post("/service-token", response_model=ServiceTokenResponse)
def service_token(request: Request, body: ServiceTokenRequest, service: Svc) -> ServiceTokenResponse:
    token = service.service_token(body.client_id, body.client_secret)
    return ServiceTokenResponse(access_token=token, expires_in=request.app.state.settings.service_token_ttl_seconds)


@jwks_router.get("/.well-known/jwks.json")
def jwks(request: Request) -> dict[str, Any]:
    return request.app.state.keys.jwks()


@users_router.get("/users", response_model=Page[UserOut])
def list_users(
    service: Svc,
    _: Annotated[Principal, Depends(require_permissions("users:read"))],
    q: str | None = None,
    user_type: Annotated[str | None, Query(alias="userType", pattern="^(customer|staff)$")] = None,
    role: str | None = None,
    active: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Page[UserOut]:
    users, total = service.list_users(q, user_type, role, active, page, page_size)
    return Page[UserOut](items=[user_out(u) for u in users], total=total, page=page, page_size=page_size)


@users_router.get("/users/{user_id}", response_model=UserOut)
def get_user(user_id: uuid.UUID, service: Svc, _: Annotated[Principal, Depends(require_permissions("users:read"))]) -> UserOut:
    return user_out(service.get_user(user_id))


@users_router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_staff(
    body: CreateStaffRequest, service: Svc, db: DB, actor: Annotated[Principal, Depends(require_permissions("users:manage"))]
) -> UserOut:
    user = service.create_staff(actor, body.email, body.full_name, body.phone, body.roles, body.temporary_password)
    db.commit()
    return user_out(user)


@users_router.put("/users/{user_id}/roles", response_model=UserOut)
def set_roles(
    user_id: uuid.UUID, body: RolesUpdate, service: Svc, db: DB, actor: Annotated[Principal, Depends(require_permissions("roles:manage"))]
) -> UserOut:
    user = service.set_roles(actor, user_id, body.roles)
    db.commit()
    return user_out(user)


@users_router.post("/users/{user_id}/activate", response_model=UserOut)
def activate(user_id: uuid.UUID, actor: StaffPrincipal, service: Svc, db: DB) -> UserOut:
    user = service.set_active(actor, user_id, True)
    db.commit()
    return user_out(user)


@users_router.post("/users/{user_id}/deactivate", response_model=UserOut)
def deactivate(user_id: uuid.UUID, actor: StaffPrincipal, service: Svc, db: DB) -> UserOut:
    user = service.set_active(actor, user_id, False)
    db.commit()
    return user_out(user)


@users_router.get("/roles")
def roles(_: StaffPrincipal) -> dict[str, list[str]]:
    return {role: sorted(perms) for role, perms in ROLE_PERMISSIONS.items() if role != "SERVICE"}


@internal_router.get("/stats")
def stats(_: ServicePrincipal, service: Svc) -> dict[str, int]:
    return service.stats()
