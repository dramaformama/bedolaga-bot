"""Внешние ссылки вместо системных страниц: хранение, разбор и показ в боте."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.services import legal_links
from app.services.legal_links import LegalLink, _parse, is_valid_url


URL = 'https://berlin-connection.ru/docs/#agreement'


def _db_returning_value(raw):
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = raw
    db.execute.return_value = result
    return db


def _db_returning_rows(rows):
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = rows
    db.execute.return_value = result
    return db


# ── разбор и проверка адреса ──


@pytest.mark.parametrize(
    'url,ok',
    [
        (URL, True),
        ('http://example.com', True),
        ('  https://example.com/x  ', True),
        ('', False),
        (None, False),
        ('example.com', False),
        ('javascript:alert(1)', False),
        ('ftp://example.com', False),
        ('https://', False),
        ('https://e.com/' + 'a' * 1000, False),
    ],
)
def test_is_valid_url(url, ok):
    assert is_valid_url(url) is ok


@pytest.mark.parametrize('raw', [None, '', 'not json', '[1, 2]', '"str"'])
def test_parse_garbage_is_disabled(raw):
    assert _parse(raw) == LegalLink(enabled=False, url='')


def test_active_url_requires_enabled_and_valid():
    assert LegalLink(enabled=True, url=URL).active_url == URL
    assert LegalLink(enabled=False, url=URL).active_url is None
    assert LegalLink(enabled=True, url='').active_url is None
    assert LegalLink(enabled=True, url='not-a-url').active_url is None


# ── чтение / запись ──


@pytest.mark.asyncio
async def test_get_active_legal_url_enabled():
    db = _db_returning_value(json.dumps({'enabled': True, 'url': URL}))
    assert await legal_links.get_active_legal_url(db, 'public_offer') == URL


@pytest.mark.asyncio
async def test_get_active_legal_url_disabled_or_missing():
    assert await legal_links.get_active_legal_url(_db_returning_value(None), 'public_offer') is None
    db = _db_returning_value(json.dumps({'enabled': False, 'url': URL}))
    assert await legal_links.get_active_legal_url(db, 'public_offer') is None


@pytest.mark.asyncio
async def test_get_active_legal_url_unknown_doc_skips_db():
    db = AsyncMock()
    assert await legal_links.get_active_legal_url(db, 'something') is None
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_active_legal_url_db_error_falls_back_to_text():
    db = AsyncMock()
    db.execute.side_effect = RuntimeError('db down')
    assert await legal_links.get_active_legal_url(db, 'rules') is None


@pytest.mark.asyncio
async def test_get_legal_links_returns_every_doc():
    rows = [SimpleNamespace(key='LEGAL_LINK_PRIVACY_POLICY', value=json.dumps({'enabled': True, 'url': URL}))]
    links = await legal_links.get_legal_links(_db_returning_rows(rows))
    assert set(links) == {'public_offer', 'privacy_policy', 'recurrent_payments', 'rules'}
    assert links['privacy_policy'].active_url == URL
    assert links['public_offer'] == LegalLink(enabled=False, url='')


@pytest.mark.asyncio
async def test_set_legal_link_stores_json_and_commits(monkeypatch):
    upsert = AsyncMock()
    monkeypatch.setattr(legal_links, 'upsert_system_setting', upsert)
    db = AsyncMock()

    link = await legal_links.set_legal_link(db, 'recurrent_payments', enabled=True, url=f'  {URL}  ')

    assert link == LegalLink(enabled=True, url=URL)
    args = upsert.await_args.args
    assert args[1] == 'LEGAL_LINK_RECURRENT_PAYMENTS'
    assert json.loads(args[2]) == {'enabled': True, 'url': URL}
    db.commit.assert_awaited_once()


def test_settings_loader_ignores_legal_link_keys():
    """Ключи ссылок не должны попадать в настройки бота: загрузчик берёт только известные ключи."""
    from app.services.system_settings_service import bot_configuration_service

    bot_configuration_service.initialize_definitions()
    for key in legal_links.LEGAL_LINK_KEYS.values():
        assert key not in bot_configuration_service._definitions


# ── API кабинета ──


def test_routes_registered(registered_paths):
    assert '/cabinet/info/legal-links' in registered_paths
    assert '/cabinet/admin/legal-pages/links' in registered_paths
    assert '/cabinet/admin/legal-pages/links/{doc}' in registered_paths


@pytest.mark.asyncio
async def test_public_endpoint_returns_only_enabled(monkeypatch):
    from app.cabinet.routes import legal_links as routes

    monkeypatch.setattr(
        routes,
        'get_legal_links',
        AsyncMock(
            return_value={
                'public_offer': LegalLink(True, URL),
                'privacy_policy': LegalLink(False, URL),
                'recurrent_payments': LegalLink(True, ''),
                'rules': LegalLink(False, ''),
            }
        ),
    )
    data = await routes.get_public_legal_links(db=AsyncMock())
    assert data == {'public_offer': URL, 'privacy_policy': None, 'recurrent_payments': None, 'rules': None}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'enabled,url,detail',
    [
        (True, '', 'Чтобы включить ссылку, укажите адрес'),
        (True, 'berlin-connection.ru', 'Ссылка должна начинаться с http:// или https://'),
        (False, 'javascript:alert(1)', 'Ссылка должна начинаться с http:// или https://'),
    ],
)
async def test_admin_update_rejects_bad_input(monkeypatch, enabled, url, detail):
    from app.cabinet.routes import legal_links as routes

    setter = AsyncMock()
    monkeypatch.setattr(routes, 'set_legal_link', setter)
    with pytest.raises(HTTPException) as exc_info:
        await routes.update_admin_legal_link(
            'public_offer', routes.LegalLinkUpdate(enabled=enabled, url=url), admin=None, db=AsyncMock()
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == detail
    setter.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_update_allows_disabling_with_empty_url(monkeypatch):
    from app.cabinet.routes import legal_links as routes

    setter = AsyncMock(return_value=LegalLink(False, ''))
    monkeypatch.setattr(routes, 'set_legal_link', setter)
    item = await routes.update_admin_legal_link(
        'rules', routes.LegalLinkUpdate(enabled=False, url=''), admin=None, db=AsyncMock()
    )
    assert item == routes.LegalLinkItem(enabled=False, url='')
    setter.assert_awaited_once()


# ── бот: обработчики документов ──


def _callback(data):
    return SimpleNamespace(
        data=data,
        message=SimpleNamespace(edit_text=AsyncMock()),
        answer=AsyncMock(),
        from_user=SimpleNamespace(id=1),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'handler_name,doc,mode_key,service_attr',
    [
        ('show_public_offer', 'public_offer', 'PUBLIC_OFFER_DISPLAY_MODE', 'PublicOfferService'),
        ('show_privacy_policy', 'privacy_policy', 'PRIVACY_POLICY_DISPLAY_MODE', 'PrivacyPolicyService'),
        ('show_service_rules', 'rules', 'SERVICE_RULES_DISPLAY_MODE', None),
    ],
)
async def test_menu_handler_opens_link_instead_of_text(monkeypatch, handler_name, doc, mode_key, service_attr):
    from app.config import settings
    from app.handlers import menu

    monkeypatch.setattr(settings, mode_key, 'both', raising=False)
    requested = []

    async def fake_url(db, requested_doc):
        requested.append(requested_doc)
        return URL

    monkeypatch.setattr(menu, 'get_active_legal_url', fake_url)
    if service_attr:
        service = MagicMock()
        service.get_active_offer = AsyncMock()
        service.get_active_policy = AsyncMock()
        monkeypatch.setattr(menu, service_attr, service)

    callback = _callback(f'menu_{doc}')
    await getattr(menu, handler_name)(callback, SimpleNamespace(language='ru'), AsyncMock())

    assert requested == [doc]
    callback.message.edit_text.assert_awaited_once()
    markup = callback.message.edit_text.await_args.kwargs['reply_markup']
    assert markup.inline_keyboard[0][0].url == URL
    assert markup.inline_keyboard[1][0].callback_data == 'menu_info'
    callback.answer.assert_awaited_once()
    if service_attr:
        service.get_active_offer.assert_not_awaited()
        service.get_active_policy.assert_not_awaited()


@pytest.mark.asyncio
async def test_menu_handler_without_link_keeps_text(monkeypatch):
    from app.config import settings
    from app.handlers import menu

    monkeypatch.setattr(settings, 'PUBLIC_OFFER_DISPLAY_MODE', 'both', raising=False)
    monkeypatch.setattr(menu, 'get_active_legal_url', AsyncMock(return_value=None))
    service = MagicMock()
    service.get_active_offer = AsyncMock(return_value=None)
    monkeypatch.setattr(menu, 'PublicOfferService', service)

    callback = _callback('menu_public_offer')
    await menu.show_public_offer(callback, SimpleNamespace(language='ru'), AsyncMock())

    service.get_active_offer.assert_awaited_once()  # прежний путь: текст из базы
    callback.message.edit_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_registration_privacy_step_uses_link(monkeypatch):
    from app.handlers import start

    policy = SimpleNamespace(is_enabled=True, content='<p>Старый текст</p>')
    monkeypatch.setattr(start.PrivacyPolicyService, 'get_policy', AsyncMock(return_value=policy))
    monkeypatch.setattr(start, 'get_active_legal_url', AsyncMock(return_value=URL + '&x="1"'))
    edit = AsyncMock()
    monkeypatch.setattr(start, 'edit_long_text', edit)
    state = AsyncMock()

    shown = await start._show_privacy_policy_after_rules(_callback('rules_accept'), state, AsyncMock(), 'ru')

    assert shown is True
    text = edit.await_args.args[1]
    assert 'Старый текст' not in text
    assert 'href="https://berlin-connection.ru/docs/#agreement&amp;x=&quot;1&quot;"' in text
    state.set_state.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('policy', [None, SimpleNamespace(is_enabled=False, content='<p>Выключено</p>')])
async def test_registration_privacy_step_shown_by_link_without_db_text(monkeypatch, policy):
    """Ссылка включена, а текст в базе выключен или отсутствует — шаг всё равно показывается, как в меню."""
    from app.handlers import start

    monkeypatch.setattr(start.PrivacyPolicyService, 'get_policy', AsyncMock(return_value=policy))
    monkeypatch.setattr(start, 'get_active_legal_url', AsyncMock(return_value=URL))
    edit = AsyncMock()
    monkeypatch.setattr(start, 'edit_long_text', edit)

    shown = await start._show_privacy_policy_after_rules(_callback('rules_accept'), AsyncMock(), AsyncMock(), 'ru')

    assert shown is True
    assert f'href="{URL}"' in edit.await_args.args[1]


@pytest.mark.asyncio
async def test_registration_privacy_step_without_link_keeps_db_text(monkeypatch):
    from app.handlers import start

    policy = SimpleNamespace(is_enabled=True, content='<p>Текст из базы</p>')
    monkeypatch.setattr(start.PrivacyPolicyService, 'get_policy', AsyncMock(return_value=policy))
    monkeypatch.setattr(start, 'get_active_legal_url', AsyncMock(return_value=None))
    edit = AsyncMock()
    monkeypatch.setattr(start, 'edit_long_text', edit)

    assert await start._show_privacy_policy_after_rules(_callback('rules_accept'), AsyncMock(), AsyncMock(), 'ru')
    assert 'Текст из базы' in edit.await_args.args[1]

    edit.reset_mock()
    monkeypatch.setattr(
        start.PrivacyPolicyService, 'get_policy', AsyncMock(return_value=SimpleNamespace(is_enabled=False, content=''))
    )
    assert (
        await start._show_privacy_policy_after_rules(_callback('rules_accept'), AsyncMock(), AsyncMock(), 'ru') is False
    )
    edit.assert_not_awaited()


# ── бот: шаг правил при регистрации ──


@pytest.mark.asyncio
async def test_registration_rules_step_without_links_unchanged(monkeypatch):
    from app.handlers import start

    monkeypatch.setattr(start, '_active_legal_urls', AsyncMock(return_value={}))
    monkeypatch.setattr(start, 'get_rules', AsyncMock(return_value='<p>Правила из базы</p>'))

    text = await start._rules_for_telegram('ru')

    assert 'Правила из базы' in text
    assert 'Документы' not in text


@pytest.mark.asyncio
async def test_registration_rules_step_lists_enabled_documents(monkeypatch):
    from app.handlers import start

    links = {'public_offer': URL, 'privacy_policy': 'https://berlin-connection.ru/docs/#policy'}
    monkeypatch.setattr(start, '_active_legal_urls', AsyncMock(return_value=links))
    monkeypatch.setattr(start, 'get_rules', AsyncMock(return_value='<p>Правила из базы</p>'))

    text = await start._rules_for_telegram('ru')

    assert text.index('Правила из базы') < text.index('📄 <b>Документы</b>')
    assert f'<a href="{URL}">Публичная оферта</a>' in text
    assert '<a href="https://berlin-connection.ru/docs/#policy">Политика конфиденциальности</a>' in text
    assert 'Условия автоплатежей' not in text
    assert text.index('Публичная оферта') < text.index('Политика конфиденциальности')


@pytest.mark.asyncio
async def test_registration_rules_step_skips_documents_hidden_for_bot(monkeypatch):
    """Документ с режимом показа «только кабинет» не попадает в список ссылок на /start."""
    from app.handlers import start

    links = {'public_offer': URL, 'privacy_policy': 'https://berlin-connection.ru/docs/#policy', 'rules': URL}
    monkeypatch.setattr(start, '_active_legal_urls', AsyncMock(return_value=links))
    monkeypatch.setattr(start, 'get_rules', AsyncMock(return_value='<p>Правила из базы</p>'))
    monkeypatch.setattr(start.settings, 'PUBLIC_OFFER_DISPLAY_MODE', 'web')
    monkeypatch.setattr(start.settings, 'SERVICE_RULES_DISPLAY_MODE', 'web')
    monkeypatch.setattr(start.settings, 'PRIVACY_POLICY_DISPLAY_MODE', 'both')

    text = await start._rules_for_telegram('ru')

    assert 'Правила из базы' in text  # ссылка на правила скрыта для бота — текст правил прежний
    assert 'Публичная оферта' not in text
    assert 'Политика конфиденциальности' in text


@pytest.mark.asyncio
@pytest.mark.parametrize('link', [None, URL])
async def test_registration_privacy_step_hidden_for_bot(monkeypatch, link):
    """Политика с режимом показа «только кабинет» на /start не показывается — ни текстом, ни ссылкой."""
    from app.handlers import start

    policy = SimpleNamespace(is_enabled=True, content='<p>Текст</p>')
    monkeypatch.setattr(start.PrivacyPolicyService, 'get_policy', AsyncMock(return_value=policy))
    monkeypatch.setattr(start, 'get_active_legal_url', AsyncMock(return_value=link))
    monkeypatch.setattr(start.settings, 'PRIVACY_POLICY_DISPLAY_MODE', 'web')
    edit = AsyncMock()
    monkeypatch.setattr(start, 'edit_long_text', edit)

    shown = await start._show_privacy_policy_after_rules(_callback('rules_accept'), AsyncMock(), AsyncMock(), 'ru')

    assert shown is False
    edit.assert_not_awaited()


@pytest.mark.asyncio
async def test_registration_rules_step_with_rules_link_replaces_text(monkeypatch):
    from app.handlers import start

    links = {'rules': 'https://e.com/rules', 'recurrent_payments': 'https://e.com/auto'}
    monkeypatch.setattr(start, '_active_legal_urls', AsyncMock(return_value=links))
    get_rules = AsyncMock(return_value='<p>Правила из базы</p>')
    monkeypatch.setattr(start, 'get_rules', get_rules)

    text = await start._rules_for_telegram('ru')

    get_rules.assert_not_awaited()
    assert 'Правила из базы' not in text
    assert '<a href="https://e.com/rules">Правила сервиса</a>' in text
    assert '<a href="https://e.com/auto">Условия автоплатежей</a>' in text


@pytest.mark.asyncio
async def test_active_legal_urls_survives_db_error(monkeypatch):
    from app.database import database
    from app.handlers import start

    class Broken:
        async def __aenter__(self):
            raise RuntimeError('db down')

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(database, 'AsyncSessionLocal', lambda: Broken())
    assert await start._active_legal_urls() == {}


def test_rules_text_with_links_is_telegram_safe():
    """Блок ссылок проходит тот же HTML-фильтр Telegram, что и остальные тексты."""
    from app.handlers.start import _legal_links_block

    block = _legal_links_block({'public_offer': URL, 'rules': 'https://e.com/?a=1&b=<2>'}, 'ru')
    assert '&amp;b=&lt;2&gt;' in block
    assert block.count('<a ') == block.count('</a>') == 2


@pytest.mark.asyncio
async def test_registration_texts_follow_user_language(monkeypatch):
    from app.handlers import start

    monkeypatch.setattr(
        start, '_active_legal_urls', AsyncMock(return_value={'rules': 'https://e.com/r', 'public_offer': URL})
    )
    text = await start._rules_for_telegram('en')
    assert 'Service rules' in text and '<b>Documents</b>' in text
    assert f'<a href="{URL}">Public offer</a>' in text
    assert 'Правила' not in text
