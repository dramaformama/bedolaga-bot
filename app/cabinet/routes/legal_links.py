"""Внешние ссылки вместо системных страниц: публичное чтение и настройка в админке.

Отдельный файл, чтобы не трогать admin_legal_pages.py и info.py, которые приходят из upstream.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import User
from app.services.legal_links import MAX_URL_LENGTH, get_legal_links, is_valid_url, set_legal_link

from ..dependencies import get_cabinet_db, require_permission


LegalDoc = Literal['public_offer', 'privacy_policy', 'recurrent_payments', 'rules']


class LegalLinkItem(BaseModel):
    enabled: bool
    url: str


class LegalLinkUpdate(BaseModel):
    enabled: bool
    url: str = Field(default='', max_length=MAX_URL_LENGTH)


public_router = APIRouter(prefix='/info', tags=['Cabinet Info'])
admin_router = APIRouter(prefix='/admin/legal-pages', tags=['Cabinet Admin Legal Pages'])


@public_router.get('/legal-links', response_model=dict[str, str | None])
async def get_public_legal_links(db: AsyncSession = Depends(get_cabinet_db)) -> dict[str, str | None]:
    """Включённые ссылки: документ → адрес. Для выключенных — null, кабинет показывает свой текст."""
    links = await get_legal_links(db)
    return {doc: link.active_url for doc, link in links.items()}


@admin_router.get('/links', response_model=dict[str, LegalLinkItem])
async def get_admin_legal_links(
    admin: User = Depends(require_permission('info_pages:read')),
    db: AsyncSession = Depends(get_cabinet_db),
) -> dict[str, LegalLinkItem]:
    links = await get_legal_links(db)
    return {doc: LegalLinkItem(enabled=link.enabled, url=link.url) for doc, link in links.items()}


@admin_router.put('/links/{doc}', response_model=LegalLinkItem)
async def update_admin_legal_link(
    doc: LegalDoc,
    payload: LegalLinkUpdate,
    admin: User = Depends(require_permission('info_pages:edit')),
    db: AsyncSession = Depends(get_cabinet_db),
) -> LegalLinkItem:
    url = payload.url.strip()
    if url and not is_valid_url(url):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='Ссылка должна начинаться с http:// или https://',
        )
    if payload.enabled and not url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='Чтобы включить ссылку, укажите адрес',
        )
    link = await set_legal_link(db, doc, enabled=payload.enabled, url=url)
    return LegalLinkItem(enabled=link.enabled, url=link.url)
