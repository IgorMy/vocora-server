from fastapi import APIRouter

router = APIRouter(prefix="/server")


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}
