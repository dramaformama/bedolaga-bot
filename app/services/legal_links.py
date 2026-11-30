"""Внешние ссылки вместо системных страниц (оферта, политика, автоплатежи, правила).

Когда у документа включена ссылка, бот и кабинет не показывают текст из базы, а ведут
по ссылке — например, на страницу документов сайта. Так у документа один источник.

Хранится в system_settings (ключ на документ, значение — JSON), без миграций и без
правок таблиц документов: при обновлении из upstream эти таблицы и их код остаются
нетронутыми. Загрузчик настроек неизвестные ключи пропускает, конфликта нет.
"""

import json
from dataclasses import dataclass
from urllib.parse import urlparse

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.crud.system_setting import upsert_system_setting
from app.database.models import SystemSetting


logger = structlog.get_logger(__name__)

# Ключ документа → ключ в system_settings.
LEGAL_LINK_KEYS: dict[str, str] = {
    'public_offer': 'LEGAL_LINK_PUBLIC_OFFER',
    'privacy_policy': 'LEGAL_LINK_PRIVACY_POLICY',
    'recurrent_payments': 'LEGAL_LINK_RECURRENT_PAYMENTS',
    'rules': 'LEGAL_LINK_RULES',
}

MAX_URL_LENGTH = 1000


@dataclass(frozen=True)
class LegalLink:
    enabled: bool
    url: str

    @property
    def active_url(self) -> str | None:
        """Ссылка, по которой нужно вести, или None — тогда показываем текст как раньше."""
        return self.url if self.enabled and is_valid_url(self.url) else None


def is_valid_url(url: str | None) -> bool:
    if not url or len(url) > MAX_URL_LENGTH:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ('http', 'https') and bool(parsed.netloc)


def _parse(raw: str | None) -> LegalLink:
    if not raw:
        return LegalLink(enabled=False, url='')
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return LegalLink(enabled=False, url='')
    if not isinstance(data, dict):
        return LegalLink(enabled=False, url='')
    return LegalLink(enabled=bool(data.get('enabled')), url=str(data.get('url') or '').strip())


async def get_legal_links(db: AsyncSession) -> dict[str, LegalLink]:
    """Все ссылки одним запросом."""
    result = await db.execute(select(SystemSetting).where(SystemSetting.key.in_(LEGAL_LINK_KEYS.values())))
    raw_by_key = {row.key: row.value for row in result.scalars().all()}
    return {doc: _parse(raw_by_key.get(key)) for doc, key in LEGAL_LINK_KEYS.items()}


async def get_active_legal_url(db: AsyncSession, doc: str) -> str | None:
    """Ссылка документа, если она включена. Любая ошибка — None: показ текста не должен ломаться."""
    key = LEGAL_LINK_KEYS.get(doc)
    if key is None:
        return None
    try:
        result = await db.execute(select(SystemSetting.value).where(SystemSetting.key == key))
        return _parse(result.scalar_one_or_none()).active_url
    except Exception as error:
        logger.warning('Не удалось прочитать внешнюю ссылку документа', doc=doc, error=error)
        return None


async def set_legal_link(db: AsyncSession, doc: str, *, enabled: bool, url: str) -> LegalLink:
    key = LEGAL_LINK_KEYS[doc]
    link = LegalLink(enabled=bool(enabled), url=(url or '').strip())
    await upsert_system_setting(
        db,
        key,
        json.dumps({'enabled': link.enabled, 'url': link.url}, ensure_ascii=False),
        description='Внешняя ссылка вместо системной страницы',
    )
    await db.commit()
    logger.info('Внешняя ссылка документа обновлена', doc=doc, enabled=link.enabled, url=link.url)
    return link
