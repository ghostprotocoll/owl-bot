import secrets
from typing import Annotated, Literal

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_session
from app.models import Administrator, PaymentSubmission, User
from app.operations import (
    UserRateLimitedError,
    UserRestrictedError,
    authorize_target_check,
    create_or_get_case,
    inspect_target,
    record_check,
    upsert_user,
)
from app.settings_store import get_setting
from app.target_intelligence import TargetInputError, TargetType, normalize_target

router = APIRouter(prefix="/api/v1")
SessionDependency = Annotated[AsyncSession, Depends(get_session)]


class UserUpsert(BaseModel):
    telegram_user_id: int = Field(gt=0, le=2**63 - 1)
    username: str | None = Field(default=None, max_length=64)
    first_name: str = Field(min_length=1, max_length=256)
    language_code: str | None = Field(default=None, max_length=16)


class TargetCheckRequest(BaseModel):
    telegram_user_id: int = Field(gt=0, le=2**63 - 1)
    target: str = Field(min_length=1, max_length=512)
    operation: Literal["CHECK_VICTIM", "CHANNEL_BAN", "GROUP_BAN", "TARGET_BAN"]


class MembershipRequest(BaseModel):
    telegram_user_id: int = Field(gt=0, le=2**63 - 1)


class PaymentSubmissionRequest(BaseModel):
    telegram_user_id: int = Field(gt=0, le=2**63 - 1)
    transaction_reference: str = Field(min_length=3, max_length=256)
    proof_file_id: str | None = Field(default=None, max_length=512)


async def require_bot_authorization(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    expected = f"Bearer {get_settings().bot_api_key.get_secret_value()}"
    if authorization is None or not secrets.compare_digest(authorization, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bot service authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


BotAuthorization = Annotated[None, Depends(require_bot_authorization)]


async def force_join_config(session: AsyncSession) -> tuple[str, str]:
    settings = get_settings()
    channel = await get_setting(
        session,
        "force_join_channel",
        settings.force_join_channel or "",
    )
    link = await get_setting(
        session,
        "force_join_link",
        settings.force_join_link or "",
    )
    return channel, link


async def is_administrator(session: AsyncSession, user_id: int) -> bool:
    settings = get_settings()
    if user_id == settings.owner_id or user_id in settings.admin_user_ids:
        return True
    return await session.get(Administrator, user_id) is not None


async def check_force_membership(bot: Bot, channel: str, user_id: int) -> bool:
    if not channel:
        return True
    try:
        member = await bot.get_chat_member(channel, user_id)
    except TelegramAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Force-join membership could not be verified. Try again later.",
        ) from exc
    return member.status in {"member", "administrator", "creator"} or (
        member.status == "restricted" and bool(getattr(member, "is_member", False))
    )


@router.post("/users/upsert", status_code=status.HTTP_204_NO_CONTENT)
async def upsert_telegram_user(
    user: UserUpsert,
    session: SessionDependency,
    _: BotAuthorization,
) -> None:
    try:
        async with session.begin():
            await upsert_user(
                session,
                user.telegram_user_id,
                user.username,
                user.first_name,
                user.language_code,
            )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User registration could not be saved.",
        ) from exc


@router.get("/bot-config")
async def get_bot_configuration(
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str | bool]:
    settings = get_settings()
    channel, link = await force_join_config(session)
    instructions = await get_setting(
        session,
        "payment_instructions",
        settings.payment_instructions,
    )
    return {
        "force_join_enabled": bool(channel),
        "force_join_link": link,
        "payment_mode": settings.payment_mode,
        "payment_instructions": instructions,
        "support_contact": settings.support_contact or "",
    }


@router.post("/membership/verify")
async def verify_membership(
    request: MembershipRequest,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, bool | str]:
    channel, link = await force_join_config(session)
    if await is_administrator(session, request.telegram_user_id) or not channel:
        return {"is_member": True, "join_link": link}

    bot = Bot(get_settings().bot_token.get_secret_value())
    try:
        member = await check_force_membership(bot, channel, request.telegram_user_id)
    finally:
        await bot.session.close()
    return {"is_member": member, "join_link": link}


@router.post("/target-checks")
async def create_target_check(
    request: TargetCheckRequest,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict:
    target_type = {
        "CHECK_VICTIM": TargetType.USER,
        "CHANNEL_BAN": TargetType.CHANNEL,
        "GROUP_BAN": TargetType.GROUP,
        "TARGET_BAN": TargetType.USER,
    }[request.operation]
    try:
        target = normalize_target(request.target, target_type)
    except TargetInputError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    channel, link = await force_join_config(session)
    admin = await is_administrator(session, request.telegram_user_id)
    try:
        await authorize_target_check(session, request.telegram_user_id)
        await session.rollback()
    except UserRestrictedError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except UserRateLimitedError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The target check could not be authorized.",
        ) from exc

    bot = Bot(get_settings().bot_token.get_secret_value())
    try:
        if not admin and not await check_force_membership(
            bot,
            channel,
            request.telegram_user_id,
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Join the required channel before using this feature: {link}",
            )
        check_status, details = await inspect_target(
            bot,
            target,
            resolve_visible_users=request.operation == "CHECK_VICTIM",
        )
    finally:
        await bot.session.close()

    try:
        async with session.begin():
            db_target = await record_check(
                session,
                request.telegram_user_id,
                target,
                check_status,
                details,
            )
            case_ref = None
            duplicate = False
            if request.operation != "CHECK_VICTIM":
                case, duplicate = await create_or_get_case(
                    session,
                    request.telegram_user_id,
                    db_target,
                    request.operation,
                )
                case_ref = case.case_ref
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The target check could not be saved; no action was performed.",
        ) from exc

    return {
        "target": target.key,
        "target_type": target.target_type.value,
        "status": check_status,
        "details": details,
        "case_ref": case_ref,
        "duplicate": duplicate,
        "evidence_count": 0,
        "enforcement_performed": False,
    }


@router.post("/payments")
async def submit_payment(
    request: PaymentSubmissionRequest,
    session: SessionDependency,
    _: BotAuthorization,
) -> dict[str, str | int]:
    settings = get_settings()
    if settings.payment_mode != "manual":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payments are unavailable.",
        )
    instructions = await get_setting(
        session,
        "payment_instructions",
        settings.payment_instructions,
    )
    if not instructions.strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Payment instructions are not configured.",
        )
    channel, _ = await force_join_config(session)
    if channel:
        bot = Bot(settings.bot_token.get_secret_value())
        try:
            member = await check_force_membership(bot, channel, request.telegram_user_id)
        finally:
            await bot.session.close()
        if not member:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Join the required channel before submitting a payment reference.",
            )

    user = await session.get(User, request.telegram_user_id)
    if user is None or user.is_restricted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Payment submission unavailable.",
        )
    submission = PaymentSubmission(
        user_id=request.telegram_user_id,
        transaction_reference=request.transaction_reference.strip(),
        proof_file_id=request.proof_file_id,
    )
    session.add(submission)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That transaction reference has already been submitted.",
        ) from exc
    except SQLAlchemyError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment reference could not be saved.",
        ) from exc
    return {"payment_id": submission.id, "status": submission.status}


@router.get("/payments/{telegram_user_id}")
async def get_user_payments(
    telegram_user_id: int,
    session: SessionDependency,
    _: BotAuthorization,
) -> list[dict[str, str | int]]:
    rows = await session.scalars(
        select(PaymentSubmission)
        .where(PaymentSubmission.user_id == telegram_user_id)
        .order_by(PaymentSubmission.created_at.desc())
        .limit(20)
    )
    return [
        {
            "payment_id": submission.id,
            "transaction_reference": submission.transaction_reference,
            "status": submission.status,
        }
        for submission in rows
    ]
