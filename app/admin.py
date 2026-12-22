from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import BotAuthorization, SessionDependency
from app.config import get_settings
from app.models import (
    Administrator,
    AuditLog,
    ModerationCase,
    PaymentSubmission,
    Target,
    TargetCheck,
    User,
    utc_now,
)
from app.settings_store import get_setting, set_setting

router = APIRouter(prefix="/api/v1/admin", tags=["Telegram administrator panel"])

ROLE_PERMISSIONS = {
    "super_admin": {
        "dashboard",
        "users",
        "cases",
        "payments",
        "administrators",
        "settings",
        "audit",
        "health",
    },
    "admin": {"dashboard", "users", "cases", "payments", "audit", "health"},
    "moderator": {"dashboard", "cases", "payments"},
    "analyst": {"dashboard", "cases", "audit", "health"},
}
class UserRestriction(BaseModel):
    actor_id: int = Field(gt=0)
    restricted: bool


class AdminChange(BaseModel):
    actor_id: int = Field(gt=0)
    telegram_user_id: int = Field(gt=0)
    role: Literal["admin", "moderator", "analyst"] = "admin"


class PaymentDecision(BaseModel):
    actor_id: int = Field(gt=0)
    approved: bool
    note: str | None = Field(default=None, max_length=1000)


class SettingsChange(BaseModel):
    actor_id: int = Field(gt=0)
    force_join_channel: str | None = Field(default=None, max_length=64)
    force_join_link: str | None = Field(default=None, max_length=512)
    payment_instructions: str = Field(default="", max_length=4000)


async def require_admin(
    session: AsyncSession,
    telegram_user_id: int,
    permission: str,
) -> str:
    settings = get_settings()
    if telegram_user_id == settings.owner_id:
        return "super_admin"

    record = await session.get(Administrator, telegram_user_id)
    if record is not None:
        role = record.role
    elif telegram_user_id in settings.admin_user_ids:
        role = "admin"
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "ACCESS DENIED.\n"
                "You are not authorized to access the OWL BOT administrator panel."
            ),
        )

    if permission not in ROLE_PERMISSIONS.get(role, set()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCESS DENIED.\nYou are not authorized to perform this administrator action.",
        )
    return role


def audit(session: AsyncSession, actor_id: int, event_type: str, details: str) -> None:
    session.add(
        AuditLog(
            actor_user_id=actor_id,
            event_type=event_type,
            details=details,
        )
    )


async def scalar_count(session: AsyncSession, statement) -> int:
    return int(await session.scalar(statement) or 0)


@router.get("/authorize")
async def authorize_admin_action(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
    permission: Literal[
        "dashboard", "users", "cases", "payments", "administrators", "settings", "audit", "health"
    ] = "dashboard",
) -> dict[str, str]:
    role = await require_admin(session, telegram_user_id, permission)
    return {"role": role}


@router.get("/dashboard")
async def dashboard(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, int]:
    await require_admin(session, telegram_user_id, "dashboard")
    return {
        "total_users": await scalar_count(session, select(func.count(User.telegram_user_id))),
        "restricted_users": await scalar_count(
            session, select(func.count(User.telegram_user_id)).where(User.is_restricted.is_(True))
        ),
        "total_cases": await scalar_count(session, select(func.count(ModerationCase.id))),
        "pending_cases": await scalar_count(
            session, select(func.count(ModerationCase.id)).where(ModerationCase.status == "PENDING")
        ),
        "completed_checks": await scalar_count(
            session,
            select(func.count(TargetCheck.id)).where(TargetCheck.status != "UNABLE_TO_VERIFY"),
        ),
        "pending_payments": await scalar_count(
            session,
            select(func.count(PaymentSubmission.id)).where(PaymentSubmission.status == "PENDING"),
        ),
    }


@router.get("/users")
async def list_users(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dict]:
    await require_admin(session, telegram_user_id, "users")
    rows = (
        await session.execute(
            select(User).order_by(User.registered_at.desc()).limit(limit).offset(offset)
        )
    ).scalars()
    return [
        {
            "telegram_user_id": user.telegram_user_id,
            "username": user.username,
            "first_name": user.first_name,
            "registered_at": user.registered_at,
            "last_activity_at": user.last_activity_at,
            "is_restricted": user.is_restricted,
        }
        for user in rows
    ]


@router.post("/users/{target_user_id}/restriction")
async def set_user_restriction(
    target_user_id: int,
    change: UserRestriction,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, bool]:
    await require_admin(session, change.actor_id, "users")
    if target_user_id == get_settings().owner_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The owner account cannot be restricted from the administrator panel.",
        )
    user = await session.get(User, target_user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    user.is_restricted = change.restricted
    audit(
        session,
        change.actor_id,
        "USER_RESTRICTED" if change.restricted else "USER_RESTORED",
        f"Telegram user {target_user_id}",
    )
    await session.commit()
    return {"is_restricted": user.is_restricted}


@router.get("/cases")
async def list_cases(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dict]:
    await require_admin(session, telegram_user_id, "cases")
    rows = await session.execute(
        select(ModerationCase, Target, User)
        .join(Target, ModerationCase.target_id == Target.id)
        .join(User, ModerationCase.user_id == User.telegram_user_id)
        .order_by(ModerationCase.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [
        {
            "case_ref": case.case_ref,
            "target": target.normalized_key,
            "target_type": target.target_type,
            "requesting_user_id": user.telegram_user_id,
            "operation": case.operation,
            "status": case.status,
            "created_at": case.created_at,
        }
        for case, target, user in rows
    ]


@router.get("/payments")
async def list_payments(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[dict]:
    await require_admin(session, telegram_user_id, "payments")
    rows = await session.execute(
        select(PaymentSubmission, User)
        .join(User, PaymentSubmission.user_id == User.telegram_user_id)
        .order_by(PaymentSubmission.created_at.asc())
        .limit(limit)
    )
    return [
        {
            "id": payment.id,
            "user_id": user.telegram_user_id,
            "username": user.username,
            "transaction_reference": payment.transaction_reference,
            "status": payment.status,
            "created_at": payment.created_at,
        }
        for payment, user in rows
    ]


@router.get("/payments/{payment_id}")
async def get_payment(
    payment_id: int,
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> dict:
    await require_admin(session, telegram_user_id, "payments")
    payment = await session.get(PaymentSubmission, payment_id)
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment submission not found.",
        )
    return {
        "id": payment.id,
        "user_id": payment.user_id,
        "transaction_reference": payment.transaction_reference,
        "status": payment.status,
        "proof_available": bool(payment.proof_file_id),
        "created_at": payment.created_at,
    }


@router.post("/payments/{payment_id}/decision")
async def decide_payment(
    payment_id: int,
    decision: PaymentDecision,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str]:
    await require_admin(session, decision.actor_id, "payments")
    payment = await session.get(PaymentSubmission, payment_id)
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment submission not found.",
        )
    if payment.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Payment already reviewed.",
        )
    payment.status = "APPROVED" if decision.approved else "REJECTED"
    payment.reviewed_by = decision.actor_id
    payment.reviewed_at = utc_now()
    payment.decision_note = decision.note
    audit(
        session,
        decision.actor_id,
        "PAYMENT_APPROVED" if decision.approved else "PAYMENT_REJECTED",
        f"Submission {payment_id}",
    )
    await session.commit()
    return {"status": payment.status, "user_id": payment.user_id}


@router.get("/administrators")
async def list_administrators(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> list[dict]:
    await require_admin(session, telegram_user_id, "administrators")
    settings = get_settings()
    admins: dict[int, str] = {settings.owner_id: "super_admin"}
    admins.update({admin_id: "admin" for admin_id in settings.admin_user_ids})
    for record in (await session.scalars(select(Administrator))).all():
        admins[record.telegram_user_id] = record.role
    return [{"telegram_user_id": user_id, "role": role} for user_id, role in sorted(admins.items())]


@router.post("/administrators")
async def add_administrator(
    change: AdminChange,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str | int]:
    await require_admin(session, change.actor_id, "administrators")
    if change.telegram_user_id == get_settings().owner_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Owner role cannot be changed.",
        )
    record = await session.get(Administrator, change.telegram_user_id)
    if record is None:
        record = Administrator(
            telegram_user_id=change.telegram_user_id,
            role=change.role,
            created_by=change.actor_id,
        )
        session.add(record)
        event_type = "ADMIN_ADDED"
    else:
        record.role = change.role
        event_type = "ADMIN_ROLE_CHANGED"
    audit(session, change.actor_id, event_type, f"{change.telegram_user_id} role={change.role}")
    await session.commit()
    return {"telegram_user_id": change.telegram_user_id, "role": record.role}


@router.delete("/administrators/{target_admin_id}")
async def remove_administrator(
    target_admin_id: int,
    actor_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str]:
    await require_admin(session, actor_id, "administrators")
    if target_admin_id == get_settings().owner_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Owner cannot be removed.")
    if target_admin_id in get_settings().admin_user_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This administrator is configured in ADMIN_IDS; remove it from .env first.",
        )
    record = await session.get(Administrator, target_admin_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Administrator not found.",
        )
    await session.delete(record)
    audit(session, actor_id, "ADMIN_REMOVED", str(target_admin_id))
    await session.commit()
    return {"status": "removed"}


@router.get("/audit")
async def list_audit_logs(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[dict]:
    await require_admin(session, telegram_user_id, "audit")
    rows = await session.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit))
    return [
        {
            "actor_user_id": item.actor_user_id,
            "event_type": item.event_type,
            "details": item.details,
            "created_at": item.created_at,
        }
        for item in rows
    ]


@router.get("/settings")
async def read_settings(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str]:
    await require_admin(session, telegram_user_id, "settings")
    settings = get_settings()
    return {
        "force_join_channel": await get_setting(
            session, "force_join_channel", settings.force_join_channel or ""
        ),
        "force_join_link": await get_setting(
            session,
            "force_join_link",
            settings.force_join_link or "",
        ),
        "payment_instructions": await get_setting(
            session, "payment_instructions", settings.payment_instructions
        ),
    }


@router.put("/settings")
async def update_settings(
    change: SettingsChange,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str]:
    await require_admin(session, change.actor_id, "settings")
    channel = (change.force_join_channel or "").strip()
    link = (change.force_join_link or "").strip()
    if bool(channel) != bool(link):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Force-join channel and link must both be set or both be empty.",
        )
    if channel:
        current = get_settings()
        try:
            validated_channel = type(current).model_validate(
                {
                    "BOT_TOKEN": current.bot_token.get_secret_value(),
                    "BOT_API_KEY": current.bot_api_key.get_secret_value(),
                    "OWNER_ID": current.owner_id,
                    "DATABASE_PATH": str(current.database_path),
                    "FORCE_JOIN_CHANNEL": channel,
                    "FORCE_JOIN_LINK": link,
                }
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid force-join configuration.",
            ) from exc
        channel = validated_channel.force_join_channel or ""
        link = validated_channel.force_join_link or ""

    values = {
        "force_join_channel": channel,
        "force_join_link": link,
        "payment_instructions": change.payment_instructions.strip(),
    }
    for key, value in values.items():
        await set_setting(session, key, value, change.actor_id)
    audit(session, change.actor_id, "SYSTEM_SETTINGS_CHANGED", "Force-join/payment settings")
    await session.commit()
    return values


@router.get("/health")
async def system_health(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str | int]:
    await require_admin(session, telegram_user_id, "health")
    await session.execute(select(1))
    return {"database": "ok", "database_path": str(get_settings().database_path)}


@router.get("/statistics")
async def statistics(
    telegram_user_id: Annotated[int, Query(gt=0)],
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, int]:
    await require_admin(session, telegram_user_id, "dashboard")
    return {
        "users": await scalar_count(session, select(func.count(User.telegram_user_id))),
        "target_checks": await scalar_count(session, select(func.count(TargetCheck.id))),
        "cases": await scalar_count(session, select(func.count(ModerationCase.id))),
        "payments": await scalar_count(session, select(func.count(PaymentSubmission.id))),
        "audit_events": await scalar_count(session, select(func.count(AuditLog.id))),
    }
