from httpx import AsyncClient


async def test_live_ok(client: AsyncClient) -> None:
    response = await client.get("/health/server/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
