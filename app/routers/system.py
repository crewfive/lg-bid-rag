"""서버 상태 확인."""

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from app.api_tags import TAG_SYSTEM

router = APIRouter()


@router.get("/", include_in_schema=False)
def root():
    return RedirectResponse(
        url="/docs"
    )


@router.get(
    "/health",
    tags=[TAG_SYSTEM],
    summary="서버 상태 확인",
)
def health():
    return {
        "status": "ok"
    }

