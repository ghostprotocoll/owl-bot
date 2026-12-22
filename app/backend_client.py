import httpx

from app.config import get_settings


async def call_backend(
    method: str,
    path: str,
    *,
    payload: dict | None = None,
    params: dict | None = None,
) -> dict | list:
    settings = get_settings()
    async with httpx.AsyncClient(
        base_url=settings.bot_backend_url,
        timeout=httpx.Timeout(15.0),
    ) as client:
        response = await client.request(
            method,
            path,
            json=payload,
            params=params,
            headers={"Authorization": f"Bearer {settings.bot_api_key.get_secret_value()}"},
        )
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()


async def post_to_backend(path: str, payload: dict) -> dict:
    response = await call_backend("POST", path, payload=payload)
    if not isinstance(response, dict):
        raise ValueError("Unexpected response from OWL BOT backend.")
    return response


async def get_from_backend(path: str, *, params: dict | None = None) -> dict | list:
    return await call_backend("GET", path, params=params)
