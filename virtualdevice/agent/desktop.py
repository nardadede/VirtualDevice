"""Windows desktop entry point for pairing and running the VirtualDevice Agent."""
import asyncio
from datetime import datetime
from logging.handlers import RotatingFileHandler
import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import socket
import sys
from threading import Event, Thread
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from virtualdevice import __version__
from virtualdevice.agent.client import AgentClient, AgentConnectionRejected
from virtualdevice.agent.diagnose import show_usb
from virtualdevice.agent.pairing import load_connection, pair, save_connection
from virtualdevice.agent.runtime import Agent
from virtualdevice.agent.state_lock import StateDirectoryLock


async def _run_agent(config, shutdown, messages):
    agent = Agent(config)
    stop = asyncio.Event()
    client = AgentClient(agent, stop_on_rejection=True)
    task = asyncio.create_task(client.run(stop))
    last_status = None
    try:
        while not task.done():
            if shutdown.is_set():
                stop.set()
                break
            if agent.connection_id:
                count = sum(device.descriptor()["online"] for device in agent.devices.values())
                status = f"Çevrimiçi · {count} seri cihaz bağlı"
            else:
                status = client.reconnect_status or "Sunucuya bağlanıyor…"
            if status != last_status:
                messages.put(("status", status))
                last_status = status
            await asyncio.sleep(.35)
        await task
    finally:
        if not task.done():
            stop.set()
            await task


class Desktop:
    def __init__(self, window, directory):
        self.window = window
        self.directory = directory
        self.config_path = directory / "connection.json"
        self.messages = SimpleQueue()
        self.shutdown = Event()
        self.worker = None
        self.closing = False
        self.connection = None
        self.usb_window = None
        self.scanning = False

        window.title("VirtualDevice Agent")
        window.minsize(465, 280)
        window.protocol("WM_DELETE_WINDOW", self.close)
        outer = ttk.Frame(window, padding=24)
        outer.pack(fill="both", expand=True)
        title = ttk.Frame(outer)
        title.pack(fill="x")
        ttk.Label(title, text="VirtualDevice Agent", font=("Segoe UI", 17, "bold")).pack(side="left")
        ttk.Label(title, text=f"v{__version__}").pack(side="right")
        self.saved_info = tk.StringVar()
        ttk.Label(outer, textvariable=self.saved_info, wraplength=425).pack(anchor="w")
        self.status = tk.StringVar(value="Bilgisayar henüz eşleştirilmedi.")
        ttk.Label(outer, textvariable=self.status, wraplength=420).pack(anchor="w", pady=(7, 16))

        self.form = ttk.Frame(outer)
        self.site = tk.StringVar()
        self.code = tk.StringVar()
        self.name = tk.StringVar(value=socket.gethostname()[:120])
        for label, value in (("Panel adresi", self.site), ("Bağlantı kodu", self.code), ("Bilgisayar adı", self.name)):
            ttk.Label(self.form, text=label).pack(anchor="w")
            ttk.Entry(self.form, textvariable=value).pack(fill="x", pady=(3, 10))
        ttk.Label(self.form, text="Panelde Bilgisayarlar bölümünden bir bağlantı kodu oluştur.",
                  wraplength=420).pack(anchor="w")
        form_actions = ttk.Frame(self.form)
        form_actions.pack(anchor="w", pady=(12, 0))
        self.pair_button = ttk.Button(form_actions, text="Eşleştir ve bağlan", command=self.connect_new)
        self.pair_button.pack(side="left")
        self.back_button = ttk.Button(form_actions, text="Kayıtlı bağlantıya dön", command=self.connect_saved)
        self.actions = ttk.Frame(outer)
        self.stop_button = ttk.Button(self.actions, text="Bağlantıyı kes", command=self.disconnect)
        self.stop_button.pack(side="left")
        self.resume_button = ttk.Button(self.actions, text="Yeniden bağlan", command=self.connect_saved)
        self.resume_button.pack(side="left", padx=7)
        self.new_button = ttk.Button(self.actions, text="Yeni eşleştirme", command=self.show_form)
        self.new_button.pack(side="left")
        tools = ttk.Frame(outer)
        tools.pack(side="bottom", fill="x", pady=(16, 0))
        ttk.Button(tools, text="USB aygıtlarını göster", command=self.inspect_usb).pack(side="left")
        ttk.Button(tools, text="Günlüğü aç", command=self.open_log).pack(side="left", padx=7)
        self.show_form()
        try:
            self.connection = load_connection(self.config_path)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            self.status.set("Kayıtlı bağlantı okunamadı. Panelden yeni bir kod al.")
        else:
            self.site.set(self.connection.site)
            self.name.set(self.connection.name)
            self.connect_saved()
        self.status_timer = window.after(100, self.update_status)

    def show_form(self):
        self.actions.pack_forget()
        if self.connection:
            self.back_button.pack(side="left", padx=7)
            self.status.set("Yeni panelin adresini ve o panelden aldığın bağlantı kodunu gir.")
        else:
            self.back_button.pack_forget()
        self.form.pack(fill="x", anchor="w")

    def open_log(self):
        try:
            os.startfile(str(self.directory / "Agent.log"))
        except OSError:
            messagebox.showerror("Agent günlüğü", f"Günlük açılamadı. Dosya konumu\n{self.directory / 'Agent.log'}", parent=self.window)

    def inspect_usb(self):
        if self.usb_window is None:
            self.usb_window = tk.Toplevel(self.window)
            self.usb_window.title("Yerel USB aygıtları")
            self.usb_window.protocol("WM_DELETE_WINDOW", self.usb_window.withdraw)
            frame = ttk.Frame(self.usb_window, padding=14)
            frame.pack(fill="both", expand=True)
            self.usb_report = ScrolledText(frame, wrap="word", width=63, height=12, state="disabled")
            self.usb_report.pack(fill="both", expand=True)
            self.scan_button = ttk.Button(frame, text="Taramayı yenile", command=self.inspect_usb)
            self.scan_button.pack(anchor="w", pady=(10, 0))
        self.usb_window.deiconify()
        self.usb_window.lift()
        if self.scanning:
            return
        self.scanning = True
        self.scan_button.state(["disabled"])
        self.set_usb_report("Bu bilgisayardaki USB aygıtları taranıyor…")

        def scan():
            lines = []
            try:
                show_usb(emit=lines.append, cli_hints=False)
                lines.append(datetime.now().strftime("\nSon tarama %H:%M:%S"))
            except Exception:
                logging.exception("Local USB diagnostics failed")
                lines.append("USB taraması tamamlanamadı. Agent günlüğünü kontrol et.")
            self.messages.put(("usb_report", "\n".join(lines)))

        Thread(target=scan, daemon=True).start()

    def set_usb_report(self, report):
        self.usb_report.configure(state="normal")
        self.usb_report.delete("1.0", "end")
        self.usb_report.insert("1.0", report)
        self.usb_report.configure(state="disabled")

    def launch(self, target):
        self.worker = Thread(target=target)
        self.worker.start()

    def connect_new(self):
        self.pair_button.state(["disabled"])
        self.back_button.state(["disabled"])
        self.status.set("Bilgisayar eşleştiriliyor…")
        values = self.site.get(), self.code.get(), self.name.get()

        def redeem():
            try:
                connection = pair(*values)
                save_connection(self.config_path, connection)
            except ValueError as error:
                self.messages.put(("error", str(error)))
            except OSError:
                logging.exception("Could not store desktop Agent connection")
                self.messages.put(("error", "Bağlantı ayarları kaydedilemedi. Yeni bir bağlantı koduyla tekrar dene."))
            except Exception as error:
                logging.error("Desktop pairing failed (%s)", type(error).__name__)
                self.messages.put(("error", "Eşleştirme tamamlanamadı. Agent günlüğünü kontrol edip yeniden dene."))
            else:
                self.messages.put(("paired", connection))

        self.launch(redeem)

    def connect_saved(self):
        try:
            config = self.connection.agent_config(self.directory)
        except (ValueError, TypeError):
            self.connection = None
            self.saved_info.set("")
            self.status.set("Bağlantı ayarları geçersiz. Panelden yeni bir kod al.")
            self.show_form()
            return
        self.form.pack_forget()
        self.site.set(self.connection.site)
        self.name.set(self.connection.name)
        self.code.set("")
        self.saved_info.set(f"{self.connection.name} · {self.connection.site}")
        self.actions.pack(anchor="w")
        self.stop_button.state(["!disabled"])
        self.resume_button.state(["disabled"])
        self.new_button.state(["disabled"])
        self.shutdown.clear()
        self.status.set("Sunucuya bağlanıyor…")

        def run():
            try:
                asyncio.run(_run_agent(config, self.shutdown, self.messages))
            except AgentConnectionRejected as error:
                reason = str(error) or "Panel bağlantı isteğini reddetti."
                self.messages.put(("status", reason + " Panel adresini kontrol et veya yeni kodla eşleştir."))
            except Exception:
                logging.exception("Desktop Agent stopped")
                self.messages.put(("status", "Agent durdu. Agent.log dosyasını kontrol et veya yeniden bağlan."))
            else:
                self.messages.put(("status", "Bağlantı kesildi."))
            self.messages.put(("stopped", None))

        self.launch(run)

    def disconnect(self):
        self.shutdown.set()
        self.status.set("Bağlantı kapatılıyor. Sürmekte olan yükleme varsa tamamlanması bekleniyor…")
        self.stop_button.state(["disabled"])

    def close(self):
        self.closing = True
        if self.worker and self.worker.is_alive():
            self.disconnect()
            self.pair_button.state(["disabled"])
        else:
            self.destroy()

    def destroy(self):
        if self.status_timer is not None:
            self.window.after_cancel(self.status_timer)
        self.window.destroy()

    def update_status(self):
        self.status_timer = None
        if self.closing and (self.worker is None or not self.worker.is_alive()):
            self.window.destroy()
            return
        while True:
            try:
                kind, value = self.messages.get_nowait()
            except Empty:
                break
            if self.closing:
                continue
            if kind == "paired":
                self.connection = value
                self.code.set("")
                self.pair_button.state(["!disabled"])
                self.back_button.state(["!disabled"])
                self.connect_saved()
            elif kind == "error":
                self.pair_button.state(["!disabled"])
                self.back_button.state(["!disabled"])
                self.status.set(value)
            elif kind == "usb_report":
                self.scanning = False
                self.set_usb_report(value)
                self.scan_button.state(["!disabled"])
            elif kind == "stopped":
                self.stop_button.state(["disabled"])
                self.resume_button.state(["!disabled"])
                self.new_button.state(["!disabled"])
            else:
                self.status.set(value)
        self.status_timer = self.window.after(100, self.update_status)


def main():
    if sys.argv[1:] == ["--version"]:
        print(__version__)
        return
    if sys.argv[1:]:
        raise SystemExit("Usage: VirtualDevice-Agent [--version]")

    window = tk.Tk()
    directory = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VirtualDeviceAgent"
    try:
        lock = StateDirectoryLock(directory / "desktop")
    except (OSError, ValueError):
        window.withdraw()
        messagebox.showerror("VirtualDevice Agent", "Agent zaten açık olabilir. Windows’ta açık Agent penceresini kontrol et.")
        window.destroy()
        return
    try:
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(directory / "Agent.log", encoding="utf-8", maxBytes=512 * 1024, backupCount=2)],
        )
        Desktop(window, directory)
        window.mainloop()
    finally:
        lock.close()


if __name__ == "__main__":
    main()
