from urllib.parse import urlencode

import pytest


CODE = "x" * 21 + "_"


def browser_link(site="https://demo.trycloudflare.com/s/virtualdevice/"):
    return "virtualdevice-agent://pair?" + urlencode({"site": site, "code": CODE})


@pytest.mark.parametrize("site, expected", [
    ("https://demo.trycloudflare.com/s/virtualdevice/", "https://demo.trycloudflare.com/s/virtualdevice"),
    ("http://127.0.0.1:8010/s/yerel", "http://127.0.0.1:8010/s/yerel"),
    ("https://example.test", "https://example.test"),
])
def test_panel_activation_preserves_valid_site_and_hides_code_from_repr(site, expected):
    from virtualdevice.agent.activation import parse_pairing_link

    request = parse_pairing_link(browser_link(site))

    assert request.site == expected
    assert request.code == CODE
    assert CODE not in repr(request)


def test_windows_shell_can_add_a_slash_to_the_protocol_authority():
    from virtualdevice.agent.activation import parse_pairing_link

    site = "https://virtualdevice-lab-7c2a.francecentral.cloudapp.azure.com/s/virtualdevice"
    normalized = browser_link(site).replace("://pair?", "://pair/?", 1)
    assert parse_pairing_link(normalized) == parse_pairing_link(browser_link(site))


@pytest.mark.parametrize("link", [
    "",
    "virtualdevice-agent://other?site=https%3A%2F%2Fexample.test&code=" + CODE,
    browser_link().replace("://pair?", "://pair/extra?", 1),
    browser_link().replace("://pair?", "://pair//?", 1),
    browser_link() + "&code=" + CODE,
    browser_link() + "&token=unexpected",
    browser_link() + "#",
    browser_link().replace(CODE, "short"),
    browser_link("http://example.test"),
    browser_link("https://alice:pass@example.test"),
    browser_link("https://example.test/s/valid?q=x"),
    browser_link("https://example.test/s/valid#x"),
    browser_link("https://example.test/s/valid/../other"),
    browser_link("https://example.test/s/%76alid"),
    browser_link("https://exämple.test/s/valid"),
    browser_link("https://example.test\n/s/valid"),
    browser_link("https://example.test:/s/valid"),
])
def test_panel_activation_rejects_untrusted_address_and_invalid_arguments(link):
    from virtualdevice.agent.activation import parse_pairing_link

    with pytest.raises(ValueError) as error:
        parse_pairing_link(link)

    assert CODE not in str(error.value)


def test_second_launch_hands_off_a_protected_request_once(tmp_path, monkeypatch):
    from virtualdevice.agent import activation

    def protect(data, decrypt=False):
        return bytes(byte ^ 0xA5 for byte in data)

    monkeypatch.setattr(activation, "_protect", protect)
    activation.queue_pairing_link(tmp_path, browser_link())

    assert all(CODE.encode() not in path.read_bytes() for path in tmp_path.iterdir())
    assert activation.take_pairing_link(tmp_path) == activation.parse_pairing_link(browser_link())
    assert activation.take_pairing_link(tmp_path) is None


def test_expired_queued_request_is_discarded(tmp_path, monkeypatch):
    import os
    import time

    from virtualdevice.agent import activation

    monkeypatch.setattr(activation, "_protect", lambda data, decrypt=False: data)
    activation.queue_pairing_link(tmp_path, browser_link())
    (path,) = tmp_path.iterdir()
    expired = time.time() - 301
    os.utime(path, (expired, expired))

    assert activation.take_pairing_link(tmp_path) is None
