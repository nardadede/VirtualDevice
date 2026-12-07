import time

import pytest


tk = pytest.importorskip("tkinter")


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        yield root
    finally:
        root.destroy()


@pytest.fixture
def window(tk_root):
    dialog = tk.Toplevel(tk_root)
    dialog.withdraw()
    try:
        yield dialog
    finally:
        dialog.destroy()


def test_returning_from_failed_repair_keeps_the_saved_panel(window, tmp_path, monkeypatch):
    from virtualdevice.agent import desktop
    from virtualdevice.agent.pairing import Connection

    saved = Connection("https://lab.example", "paired-lab", "Sunum PC", "x" * 43)
    monkeypatch.setattr(desktop, "load_connection", lambda path: saved)
    workers = []
    monkeypatch.setattr(desktop.Desktop, "launch", lambda self, target: workers.append(target))
    app = desktop.Desktop(window, tmp_path)
    assert app.site.get() == app.code.get() == app.saved_info.get() == ""
    assert not workers
    app.show_form()
    app.site.set("https://other.example")
    app.code.set("invalid")
    app.pair_button.invoke()
    assert app.back_button.instate(["disabled"])
    workers.pop()()
    window.after_cancel(app.status_timer)
    app.update_status()
    assert app.back_button.instate(["!disabled"])
    app.back_button.invoke()
    assert app.site.get() == saved.site and app.name.get() == saved.name and app.code.get() == ""
    assert saved.site in app.saved_info.get()
    assert app.connection is saved and len(workers) == 1
    window.after_cancel(app.status_timer)


def test_local_usb_inspection_works_unpaired_and_refreshes(window, tmp_path, monkeypatch):
    from virtualdevice.agent import desktop

    app = desktop.Desktop(window, tmp_path)
    calls = []

    def scan(emit, *, cli_hints):
        calls.append(cli_hints)
        emit(f"COM{len(calls)}")
    monkeypatch.setattr(desktop, "show_usb", scan)
    monkeypatch.setattr(tk.Toplevel, "deiconify", lambda self: self.withdraw())
    for port in ["COM1", "COM2"]:
        app.inspect_usb()
        deadline = time.monotonic() + 3
        while app.scanning and time.monotonic() < deadline:
            window.update()
            time.sleep(.01)
        assert not app.scanning and port in app.usb_report.get("1.0", "end")
        assert app.scan_button.instate(["!disabled"])
    assert calls == [False, False] and app.connection is None and app.worker is None
    window.after_cancel(app.status_timer)


@pytest.mark.parametrize("approved", [False, True])
def test_link_uses_exact_site_and_only_pairs_after_owner_approval(window, tmp_path, monkeypatch, approved):
    from virtualdevice.agent import desktop
    from virtualdevice.agent.activation import PairingLink
    from virtualdevice.agent.pairing import Connection

    site = "https://demo.trycloudflare.com/s/virtualdevice"
    old = Connection("https://old.example", "paired-old", "Sunum PC", "x" * 43)
    monkeypatch.setattr(desktop, "load_connection", lambda path: old)
    confirm = []
    pairs = []
    launches = []
    saved = []
    monkeypatch.setattr(desktop.Desktop, "launch", lambda self, target: launches.append(target))
    monkeypatch.setattr(desktop.messagebox, "askokcancel", lambda title, text, **kwargs: confirm.append(text) or approved)

    def pair(panel, code, name):
        pairs.append((panel, code, name))
        return Connection(site, "paired-new", name, "x" * 43)

    monkeypatch.setattr(desktop, "pair", pair)
    monkeypatch.setattr(desktop, "save_connection", lambda path, connection: saved.append((path, connection)))
    app = desktop.Desktop(window, tmp_path, activation=PairingLink(site, "y" * 22))
    window.update_idletasks()
    assert site in confirm[0] and "y" * 22 not in confirm[0]
    if approved:
        launches.pop()()
        assert pairs == [(site, "y" * 22, app.name.get())]
        assert saved[0][1].site == site
    else:
        assert not launches and not pairs and not saved
        assert app.connection == old
    window.after_cancel(app.status_timer)


def test_link_does_not_interrupt_a_running_agent(window, tmp_path, monkeypatch):
    from virtualdevice.agent import desktop
    from virtualdevice.agent.activation import PairingLink

    class RunningWorker:
        def is_alive(self):
            return True

    monkeypatch.setattr(desktop.messagebox, "showinfo", lambda *args, **kwargs: None)
    app = desktop.Desktop(window, tmp_path)
    app.worker = RunningWorker()
    app.handle_activation(PairingLink("https://other.example", "y" * 22))
    assert not app.shutdown.is_set()
    assert "Bağlantıyı kes" in app.status.get()
    window.after_cancel(app.status_timer)
