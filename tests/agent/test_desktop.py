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
    assert app.connection is saved and len(workers) == 2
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
