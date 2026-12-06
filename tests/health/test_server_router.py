from httpx import AsyncClient


async def test_live_ok(client: AsyncClient) -> None:
    """F-09: liveness answers without token, database or worker."""
    response = await client.get("/health/server/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
