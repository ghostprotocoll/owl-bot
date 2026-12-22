import logging

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.backend_client import call_backend, get_from_backend, post_to_backend

router = Router()
logger = logging.getLogger(__name__)

DENIED = "ACCESS DENIED.\nYou are not authorized to access the OWL BOT administrator panel."

ADMIN_MENU = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(text="Dashboard", callback_data="admin:dashboard"),
            InlineKeyboardButton(text="Users", callback_data="admin:users"),
        ],
        [
            InlineKeyboardButton(text="Cases", callback_data="admin:cases"),
            InlineKeyboardButton(text="Payments", callback_data="admin:payments"),
        ],
        [
            InlineKeyboardButton(text="Administrators", callback_data="admin:administrators"),
            InlineKeyboardButton(text="Statistics", callback_data="admin:statistics"),
        ],
        [
            InlineKeyboardButton(text="Force Join Settings", callback_data="admin:force-settings"),
            InlineKeyboardButton(text="Payment Settings", callback_data="admin:payment-settings"),
        ],
        [
            InlineKeyboardButton(text="Audit Logs", callback_data="admin:audit"),
            InlineKeyboardButton(text="System Health", callback_data="admin:health"),
        ],
        [InlineKeyboardButton(text="Logout", callback_data="admin:logout")],
    ]
)


class AdminFlow(StatesGroup):
    waiting_for_admin = State()
    waiting_for_force_settings = State()
    waiting_for_payment_instructions = State()
    confirming_admin = State()
    confirming_settings = State()


def detail_from_error(exc: httpx.HTTPStatusError) -> str:
    try:
        body = exc.response.json()
    except ValueError:
        return "The administrator request could not be completed."
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return body["detail"]
    return "The administrator request could not be completed."


async def send_error(message: Message, exc: httpx.HTTPError) -> None:
    if isinstance(exc, httpx.HTTPStatusError):
        await message.answer(detail_from_error(exc))
        return
    logger.exception("Administrator backend request failed")
    await message.answer("The administrator backend is unavailable. No change was made.")


async def answer_error(callback: CallbackQuery, exc: httpx.HTTPError) -> None:
    if isinstance(exc, httpx.HTTPStatusError):
        await callback.answer(detail_from_error(exc), show_alert=True)
        return
    logger.exception("Administrator backend request failed")
    await callback.answer("The administrator backend is unavailable.", show_alert=True)


@router.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    if message.from_user is None:
        return
    try:
        data = await get_from_backend(
            "/api/v1/admin/dashboard",
            params={"telegram_user_id": message.from_user.id},
        )
    except httpx.HTTPError as exc:
        await send_error(message, exc)
        return
    if not isinstance(data, dict):
        await message.answer("Administrator dashboard response was invalid.")
        return
    await message.answer(format_dashboard(data), reply_markup=ADMIN_MENU)


@router.callback_query(F.data.startswith("admin:"))
async def admin_callback(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.from_user is None or callback.data is None:
        await callback.answer(DENIED, show_alert=True)
        return
    parts = callback.data.split(":")
    if len(parts) < 2:
        await callback.answer("Unknown administrator action.", show_alert=True)
        return
    action = parts[1]
    user_id = callback.from_user.id

    if action == "logout":
        try:
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "dashboard"},
            )
        except httpx.HTTPError as exc:
            await answer_error(callback, exc)
            return
        await state.clear()
        if callback.message:
            await callback.message.answer("Administrator panel closed.")
        await callback.answer()
        return

    try:
        if action == "dashboard":
            data = await get_from_backend(
                "/api/v1/admin/dashboard",
                params={"telegram_user_id": user_id},
            )
            text = (
                format_dashboard(data)
                if isinstance(data, dict)
                else "Invalid dashboard response."
            )
        elif action == "users":
            data = await get_from_backend(
                "/api/v1/admin/users",
                params={"telegram_user_id": user_id, "limit": 12},
            )
            text, markup = render_users(data)
            if callback.message:
                await callback.message.answer(text, reply_markup=markup)
            await callback.answer()
            return
        elif action in {"cases", "payments", "administrators", "statistics", "audit", "health"}:
            data = await get_admin_view(action, user_id)
            text = render_admin_view(action, data)
            if action == "administrators" and isinstance(data, list):
                keyboard = [
                    [
                        InlineKeyboardButton(
                            text="Add administrator",
                            callback_data="admin:add-admin",
                        )
                    ]
                ]
                keyboard.extend(
                    [
                        InlineKeyboardButton(
                            text=f"Remove {item['telegram_user_id']}",
                            callback_data=f"admin:remove-admin:{item['telegram_user_id']}",
                        )
                    ]
                    for item in data
                    if item.get("role") != "super_admin"
                )
                if callback.message:
                    await callback.message.answer(
                        text,
                        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard),
                    )
                await callback.answer()
                return
            if action == "payments" and isinstance(data, list):
                keyboard = [
                    [
                        InlineKeyboardButton(
                            text=f"Review payment {item['id']}",
                            callback_data=f"admin:payment-review:{item['id']}",
                        )
                    ]
                    for item in data
                    if item.get("status") == "PENDING"
                ]
                if callback.message:
                    await callback.message.answer(
                        text,
                        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard)
                        if keyboard
                        else None,
                    )
                await callback.answer()
                return
        elif action == "force-settings":
            data = await get_from_backend(
                "/api/v1/admin/settings",
                params={"telegram_user_id": user_id},
            )
            text = (
                "FORCE JOIN SETTINGS\n\n"
                f"Channel: {data.get('force_join_channel') or 'Disabled'}\n"
                f"Link: {data.get('force_join_link') or 'Disabled'}\n\n"
                "Use Change Settings to update, or send `off` to disable."
            )
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="Change Settings", callback_data="admin:edit-force")]
                ]
            )
            if callback.message:
                await callback.message.answer(text, reply_markup=markup)
            await callback.answer()
            return
        elif action == "payment-settings":
            data = await get_from_backend(
                "/api/v1/admin/settings",
                params={"telegram_user_id": user_id},
            )
            instructions = data.get("payment_instructions") or "Not configured"
            if callback.message:
                await callback.message.answer(
                    f"PAYMENT INSTRUCTIONS\n\n{instructions}",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text="Change Instructions",
                                    callback_data="admin:edit-payment",
                                )
                            ]
                        ]
                    ),
                )
            await callback.answer()
            return
        elif action == "add-admin":
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "administrators"},
            )
            await state.set_state(AdminFlow.waiting_for_admin)
            if callback.message:
                await callback.message.answer(
                    "Send `TELEGRAM_ID role` (role: admin, moderator, or analyst)."
                )
            await callback.answer()
            return
        elif action == "add-confirm":
            pending = await state.get_data()
            admin_data = pending.get("pending_admin")
            if not isinstance(admin_data, dict):
                await callback.answer("This administrator change has expired.", show_alert=True)
                return
            admin_data["actor_id"] = user_id
            result = await post_to_backend("/api/v1/admin/administrators", admin_data)
            await state.clear()
            text = (
                f"Administrator {result['telegram_user_id']} assigned role {result['role']}."
            )
        elif action == "edit-force":
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "settings"},
            )
            await state.set_state(AdminFlow.waiting_for_force_settings)
            if callback.message:
                await callback.message.answer(
                    "Send `@ChannelName | https://t.me/ChannelName` or `off` to disable."
                )
            await callback.answer()
            return
        elif action == "edit-payment":
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "settings"},
            )
            await state.set_state(AdminFlow.waiting_for_payment_instructions)
            if callback.message:
                await callback.message.answer(
                    "Send the payment instructions to show users. Send `off` to disable payments."
                )
            await callback.answer()
            return
        elif action == "settings-confirm":
            pending = await state.get_data()
            settings_data = pending.get("pending_settings")
            if not isinstance(settings_data, dict):
                await callback.answer("This settings change has expired.", show_alert=True)
                return
            settings_data["actor_id"] = user_id
            result = await call_backend(
                "PUT",
                "/api/v1/admin/settings",
                payload=settings_data,
            )
            await state.clear()
            text = "Settings updated."
        elif action == "settings-cancel":
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "settings"},
            )
            await state.clear()
            text = "Settings change cancelled."
        elif action == "add-cancel":
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "administrators"},
            )
            await state.clear()
            text = "Administrator change cancelled."
        elif action == "remove-admin" and len(parts) == 3:
            target_id = int(parts[2])
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "administrators"},
            )
            if callback.message:
                await callback.message.answer(
                    f"Confirm removing administrator {target_id}?",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text="Confirm removal",
                                    callback_data=f"admin:remove-confirm:{target_id}",
                                ),
                                InlineKeyboardButton(
                                    text="Cancel",
                                    callback_data="admin:administrators",
                                ),
                            ]
                        ]
                    ),
                )
            await callback.answer()
            return
        elif action == "remove-confirm" and len(parts) == 3:
            target_id = int(parts[2])
            await call_backend(
                "DELETE",
                f"/api/v1/admin/administrators/{target_id}",
                params={"actor_id": user_id},
            )
            text = f"Administrator {target_id} removed."
        elif action == "user" and len(parts) == 4:
            target_id = int(parts[2])
            action_name = parts[3]
            if action_name not in {"restrict", "restore"}:
                await callback.answer("Unknown user action.", show_alert=True)
                return
            await get_from_backend(
                "/api/v1/admin/authorize",
                params={"telegram_user_id": user_id, "permission": "users"},
            )
            verb = "restrict" if action_name == "restrict" else "restore"
            if callback.message:
                await callback.message.answer(
                    f"Confirm {verb} for Telegram user {target_id}?",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text=f"Confirm {verb.title()}",
                                    callback_data=f"admin:user-confirm:{target_id}:{verb}",
                                ),
                                InlineKeyboardButton(
                                    text="Cancel",
                                    callback_data="admin:users",
                                ),
                            ]
                        ]
                    ),
                )
            await callback.answer()
            return
        elif action == "user-confirm" and len(parts) == 4:
            target_id = int(parts[2])
            if parts[3] not in {"restrict", "restore"}:
                await callback.answer("Unknown user action.", show_alert=True)
                return
            restricted = parts[3] == "restrict"
            result = await post_to_backend(
                f"/api/v1/admin/users/{target_id}/restriction",
                {"actor_id": user_id, "restricted": restricted},
            )
            text = (
                f"User {target_id} "
                + ("restricted." if result.get("is_restricted") else "restored.")
            )
        elif action == "payment-review" and len(parts) == 3:
            payment_id = int(parts[2])
            detail = await get_from_backend(
                f"/api/v1/admin/payments/{payment_id}",
                params={"telegram_user_id": user_id},
            )
            if not isinstance(detail, dict):
                raise ValueError("Invalid payment detail response.")
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Approve submission",
                            callback_data=f"admin:payment-decide:{payment_id}:approve",
                        ),
                        InlineKeyboardButton(
                            text="Reject submission",
                            callback_data=f"admin:payment-decide:{payment_id}:reject",
                        ),
                    ],
                    [InlineKeyboardButton(text="Cancel", callback_data="admin:payments")],
                ]
            )
            if callback.message:
                await callback.message.answer(
                    "PAYMENT SUBMISSION REVIEW\n\n"
                    f"Submission: {payment_id}\n"
                    f"User ID: {detail['user_id']}\n"
                    f"Transaction reference: {detail['transaction_reference']}\n"
                    f"Proof attachment available: {'yes' if detail['proof_available'] else 'no'}\n"
                    f"Current status: {detail['status']}\n\n"
                    "Choose a proposed decision. A separate confirmation is required.",
                    reply_markup=markup,
                )
            await callback.answer()
            return
        elif action == "payment-decide" and len(parts) == 4:
            payment_id = int(parts[2])
            if parts[3] not in {"approve", "reject"}:
                await callback.answer("Unknown payment decision.", show_alert=True)
                return
            detail = await get_from_backend(
                f"/api/v1/admin/payments/{payment_id}",
                params={"telegram_user_id": user_id},
            )
            if not isinstance(detail, dict) or detail["status"] != "PENDING":
                await callback.answer("This payment is no longer pending.", show_alert=True)
                return
            decision = "approve" if parts[3] == "approve" else "reject"
            if callback.message:
                await callback.message.answer(
                    "CONFIRM PAYMENT DECISION\n\n"
                    f"Submission: {payment_id}\n"
                    f"User ID: {detail['user_id']}\n"
                    f"Transaction reference: {detail['transaction_reference']}\n"
                    f"Decision: {decision.title()}\n\n"
                    "This records a manual decision; it does not verify the payment itself.",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text=f"Confirm {decision}",
                                    callback_data=f"admin:payment-confirm:{payment_id}:{decision}",
                                ),
                                InlineKeyboardButton(
                                    text="Cancel",
                                    callback_data="admin:payments",
                                ),
                            ]
                        ]
                    ),
                )
            await callback.answer()
            return
        elif action == "payment-confirm" and len(parts) == 4:
            payment_id = int(parts[2])
            if parts[3] not in {"approve", "reject"}:
                await callback.answer("Unknown payment decision.", show_alert=True)
                return
            approved = parts[3] == "approve"
            result = await post_to_backend(
                f"/api/v1/admin/payments/{payment_id}/decision",
                {"actor_id": user_id, "approved": approved},
            )
            recipient = int(result["user_id"])
            decision = "approved" if result["status"] == "APPROVED" else "rejected"
            try:
                await callback.bot.send_message(
                    recipient,
                    f"Payment submission {payment_id} was {decision} by an administrator.",
                )
            except TelegramAPIError:
                logger.exception("Payment decision saved, but user notification failed")
            text = f"Payment {payment_id} {decision}."
        else:
            await callback.answer("Unknown administrator action.", show_alert=True)
            return
    except httpx.HTTPError as exc:
        await answer_error(callback, exc)
        return
    except (ValueError, KeyError, TypeError):
        logger.exception("Administrator action response was invalid")
        await callback.answer("The administrator action could not be completed.", show_alert=True)
        return

    if callback.message:
        await callback.message.answer(text, reply_markup=ADMIN_MENU)
    await callback.answer()


async def get_admin_view(action: str, user_id: int) -> dict | list:
    endpoint = {
        "cases": "/api/v1/admin/cases",
        "payments": "/api/v1/admin/payments",
        "administrators": "/api/v1/admin/administrators",
        "statistics": "/api/v1/admin/statistics",
        "audit": "/api/v1/admin/audit",
        "health": "/api/v1/admin/health",
    }[action]
    return await get_from_backend(endpoint, params={"telegram_user_id": user_id})


def format_dashboard(data: dict) -> str:
    return (
        "OWL BOT ADMINISTRATOR PANEL\n\n"
        f"Users: {data.get('total_users', 0)} "
        f"(restricted: {data.get('restricted_users', 0)})\n"
        f"Cases: {data.get('total_cases', 0)} "
        f"(pending: {data.get('pending_cases', 0)})\n"
        f"Completed checks: {data.get('completed_checks', 0)}\n"
        f"Pending manual payments: {data.get('pending_payments', 0)}\n\n"
        "No external complaint or enforcement action is performed by this panel."
    )


def render_users(data: dict | list) -> tuple[str, InlineKeyboardMarkup | None]:
    if not isinstance(data, list):
        return "User list response was invalid.", None
    if not data:
        return "No registered users.", None
    lines = ["REGISTERED USERS"]
    keyboard = []
    for user in data:
        user_id = user["telegram_user_id"]
        name = f"@{user['username']}" if user.get("username") else user["first_name"]
        lines.append(
            f"{user_id} — {name} — "
            f"{'restricted' if user['is_restricted'] else 'active'}"
        )
        action = "restore" if user["is_restricted"] else "restrict"
        label = f"{action.title()} {user_id}"
        keyboard.append(
            [InlineKeyboardButton(text=label, callback_data=f"admin:user:{user_id}:{action}")]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=keyboard)


def render_admin_view(action: str, data: dict | list) -> str:
    title = action.replace("-", " ").replace("_", " ").upper()
    if not isinstance(data, list):
        return f"{title}\n\n" + "\n".join(
            f"{key.replace('_', ' ').title()}: {value}" for key, value in data.items()
        )
    if not data:
        return f"{title}\n\nNo records."
    lines = [title]
    for item in data:
        if action == "cases":
            lines.append(
                f"{item['case_ref']} — {item['target']} ({item['target_type']})\n"
                f"Operation: {item['operation']} | Status: {item['status']}\n"
                f"User: {item['requesting_user_id']}"
            )
        elif action == "payments":
            lines.append(
                f"#{item['id']} | {item['status']} | User {item['user_id']}\n"
                f"Reference: {item['transaction_reference']}"
            )
        elif action == "administrators":
            lines.append(f"{item['telegram_user_id']} — {item['role']}")
        else:
            lines.append(
                f"{item.get('created_at', '')} | {item.get('event_type', '')} | "
                f"{item.get('details', '')}"
            )
    return "\n\n".join(lines)


@router.message(AdminFlow.waiting_for_admin)
async def add_admin_message(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.text is None:
        await message.answer("Send a numeric Telegram ID and role.")
        return
    parts = message.text.strip().split()
    if len(parts) not in {1, 2} or not parts[0].isdecimal():
        await message.answer("Use the format `TELEGRAM_ID role`.")
        return
    role = parts[1].lower() if len(parts) == 2 else "admin"
    if role not in {"admin", "moderator", "analyst"}:
        await message.answer("Role must be admin, moderator, or analyst.")
        return
    try:
        await get_from_backend(
            "/api/v1/admin/authorize",
            params={"telegram_user_id": message.from_user.id, "permission": "administrators"},
        )
    except httpx.HTTPError as exc:
        await send_error(message, exc)
        return
    pending = {"telegram_user_id": int(parts[0]), "role": role}
    await state.update_data(pending_admin=pending)
    await state.set_state(AdminFlow.confirming_admin)
    await message.answer(
        f"Confirm assigning Telegram user {pending['telegram_user_id']} the {role} role?",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Confirm administrator change",
                        callback_data="admin:add-confirm",
                    ),
                    InlineKeyboardButton(
                        text="Cancel",
                        callback_data="admin:add-cancel",
                    ),
                ]
            ]
        ),
    )


@router.message(AdminFlow.waiting_for_force_settings)
async def update_force_settings_message(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.text is None:
        await message.answer("Send the channel/link pair or `off`.")
        return
    try:
        current = await get_from_backend(
            "/api/v1/admin/settings",
            params={"telegram_user_id": message.from_user.id},
        )
        if message.text.strip().lower() == "off":
            channel, link = "", ""
        else:
            parts = [part.strip() for part in message.text.split("|", maxsplit=1)]
            if len(parts) != 2:
                await message.answer("Use `@ChannelName | https://t.me/ChannelName` or `off`.")
                return
            channel, link = parts
    except httpx.HTTPError as exc:
        await send_error(message, exc)
        return
    pending = {
        "force_join_channel": channel,
        "force_join_link": link,
        "payment_instructions": current["payment_instructions"],
    }
    await state.update_data(pending_settings=pending)
    await state.set_state(AdminFlow.confirming_settings)
    await message.answer(
        "Confirm force-join settings?\n"
        f"Channel: {channel or 'Disabled'}\n"
        f"Link: {link or 'Disabled'}",
        reply_markup=settings_confirmation_keyboard(),
    )


@router.message(AdminFlow.waiting_for_payment_instructions)
async def update_payment_settings_message(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.text is None:
        await message.answer("Send payment instructions or `off`.")
        return
    try:
        current = await get_from_backend(
            "/api/v1/admin/settings",
            params={"telegram_user_id": message.from_user.id},
        )
        instructions = "" if message.text.strip().lower() == "off" else message.text.strip()
    except httpx.HTTPError as exc:
        await send_error(message, exc)
        return
    pending = {
        "force_join_channel": current["force_join_channel"],
        "force_join_link": current["force_join_link"],
        "payment_instructions": instructions,
    }
    await state.update_data(pending_settings=pending)
    await state.set_state(AdminFlow.confirming_settings)
    await message.answer(
        "Confirm changing payment instructions?",
        reply_markup=settings_confirmation_keyboard(),
    )


def settings_confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Confirm settings change",
                    callback_data="admin:settings-confirm",
                ),
                InlineKeyboardButton(
                    text="Cancel",
                    callback_data="admin:settings-cancel",
                ),
            ]
        ]
    )
