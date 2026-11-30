from app.keyboards.inline import get_info_menu_keyboard


def _callbacks(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row if button.callback_data]


def test_rules_button_shown_by_default():
    markup = get_info_menu_keyboard()
    assert 'menu_rules' in _callbacks(markup)


def test_rules_button_hidden_when_disabled():
    markup = get_info_menu_keyboard(show_rules=False)
    assert 'menu_rules' not in _callbacks(markup)


def test_custom_page_buttons_added():
    markup = get_info_menu_keyboard(custom_pages=[(5, '📄 О сервисе'), (7, 'Гайд')])
    callbacks = _callbacks(markup)
    assert 'info_page:5:1' in callbacks
    assert 'info_page:7:1' in callbacks


def test_no_custom_buttons_without_pages():
    markup = get_info_menu_keyboard()
    assert not [cb for cb in _callbacks(markup) if cb.startswith('info_page:')]


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def test_legal_links_turn_doc_buttons_into_url_buttons():
    url = 'https://berlin-connection.ru/docs/#agreement'
    markup = get_info_menu_keyboard(
        show_privacy_policy=True,
        show_public_offer=True,
        legal_urls={'public_offer': url, 'privacy_policy': None, 'rules': 'https://e.com/rules'},
    )
    by_text = {b.text: b for b in _buttons(markup)}
    offer = next(b for b in by_text.values() if b.url == url)
    assert offer.callback_data is None
    assert 'menu_privacy_policy' in _callbacks(markup)  # без ссылки — прежний показ текста
    assert 'menu_public_offer' not in _callbacks(markup)
    assert 'menu_rules' not in _callbacks(markup)
    assert any(b.url == 'https://e.com/rules' for b in _buttons(markup))


def test_without_legal_links_buttons_unchanged():
    markup = get_info_menu_keyboard(show_privacy_policy=True, show_public_offer=True)
    callbacks = _callbacks(markup)
    assert {'menu_privacy_policy', 'menu_public_offer', 'menu_rules'} <= set(callbacks)
    assert not [b for b in _buttons(markup) if b.url]
