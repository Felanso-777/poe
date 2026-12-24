"""Run python scripts/blockchain_manager_gui.py from the PoE checkout."""
from __future__ import annotations

import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.local_stack import LocalStack, URL, node_id, ready_client
from scripts.pending_sessions import pending, retry_pending

NAVY = "#10263a"
INK = "#162e40"
SLATE = "#536a7a"
BG = "#f0f4f7"
WHITE = "#ffffff"
LINE = "#d9e3ea"
TEAL = "#007768"
MINT = "#62e5c4"
GOLD = "#96530d"
FONT = "Segoe UI"
HEAD = "Segoe UI Semibold"
MONO = "Consolas"


def label(parent, text, size=10, color=INK, font=FONT, **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=(font, size),
                    anchor="w", bd=0, **kw)


class PoEBlockchainManager(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Proof of Effort  |  Local services")
        self.configure(bg=BG)
        self.geometry("1040x728")
        self.minsize(930, 670)
        self.messages = queue.Queue()
        self.stack = LocalStack(lambda msg: self.messages.put(("log", msg)))
        self.sessions = Path.home() / ".poe" / "sessions"
        self.working = False
        self.polling = False
        self.generation = 0
        self.closing = False
        self.state_data = {}
        self.actions = []
        self._layout()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(60, self.drain)
        self.poll()

    def button(self, parent, text, action, primary=False):
        bg, fg = (MINT, NAVY) if primary else ("#e9f0f5", INK)
        b = tk.Button(parent, text=text, command=action, font=(HEAD, 10),
                      fg=fg, bg=bg, activebackground="#bcefe2", activeforeground=NAVY,
                      disabledforeground="#79909b", bd=0, relief="flat", cursor="hand2",
                      padx=15, pady=7, highlightthickness=0)
        self.actions.append(b)
        return b

    def _layout(self):
        top = tk.Frame(self, bg=NAVY, padx=28, pady=20)
        top.pack(fill="x")
        logo = tk.Canvas(top, width=46, height=46, bg=NAVY, highlightthickness=0)
        logo.pack(side="left", padx=(0, 14))
        for i, height in enumerate((14, 26, 40, 31, 18)):
            x = 6 + 8 * i
            logo.create_line(x, 23-height/2, x, 23+height/2, fill=MINT, width=4, capstyle="round")
        brand = tk.Frame(top, bg=NAVY)
        brand.pack(side="left")
        label(brand, "PROOF OF EFFORT    /    LOCAL DEVELOPMENT", 9, MINT, HEAD).pack(anchor="w")
        label(brand, "Blockchain manager", 18, WHITE, HEAD).pack(anchor="w")
        self.button(top, "Start stack", lambda: self.run("Starting stack", self.stack.start_all),
                    True).pack(side="right", padx=(10, 0))
        self.button(top, "Stop all", self.stop_all).pack(side="right")
        self.button(top, "Open tracker", self.open_tracker).pack(side="right", padx=(0, 10))

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=28, pady=(17, 18))
        info = tk.Frame(body, bg=BG)
        info.pack(fill="x", pady=(0, 14))
        self.banner = label(info, "Checking local services…", 14, INK, HEAD)
        self.banner.pack(side="left")
        self.last = label(info, "", 9, SLATE)
        self.last.pack(side="right")
        self.progress = ttk.Progressbar(body, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 12))

        cards = tk.Frame(body, bg=BG)
        cards.pack(fill="x")
        self.cards = {}
        specs = [
            ("node", "Hardhat", "Start node", self.stack.ensure_node),
            ("ledger", "AuditLedger", "Verify / deploy", self.stack.ensure_ledger),
            ("web", "Dashboard", "Start dashboard", self.stack.start_all),
        ]
        for i, (key, title, text, fn) in enumerate(specs):
            cards.columnconfigure(i, weight=1, uniform="service")
            card = tk.Frame(cards, bg=WHITE, padx=16, pady=14, highlightthickness=1,
                            highlightbackground=LINE)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if not i else 6, 0 if i == 2 else 6))
            line = tk.Frame(card, bg=WHITE)
            line.pack(fill="x")
            label(line, f"0{i+1}", 10, TEAL, MONO).pack(side="left", padx=(0, 9))
            label(line, title, 12, INK, HEAD).pack(side="left")
            status = label(card, "Checking…", 14, SLATE, HEAD)
            status.pack(anchor="w", pady=(11, 0))
            detail = label(card, "", 9, SLATE, MONO)
            detail.pack(fill="x", pady=(3, 14))
            self.cards[key] = (status, detail)
            row = tk.Frame(card, bg=WHITE)
            row.pack(fill="x")
            b = self.button(row, text, lambda f=fn, t=text: self.run(t, f))
            b.pack(side="left")
            if key == "web":
                self.web_button = b
                self.stop_web = self.button(row, "Stop", lambda: self.run(
                    "Stopping dashboard", lambda: self.stack.stop("Dashboard")))
                self.stop_web.pack(side="right")
            if key == "ledger":
                self.copy = self.button(row, "Copy", self.copy_address)
                self.copy.pack(side="right")

        pending_bar = tk.Frame(body, bg=WHITE, padx=16, pady=10, highlightthickness=1,
                               highlightbackground=LINE)
        pending_bar.pack(fill="x", pady=12)
        self.count = label(pending_bar, "Pending sessions", 11, INK, HEAD)
        self.count.pack(side="left")
        self.retry = self.button(pending_bar, "Retry pending", self.retry_queue)
        self.retry.pack(side="right")
        self.hint = label(pending_bar, "Checking queue…", 9, SLATE)
        self.hint.pack(side="left", padx=16)

        log = tk.Frame(body, bg=WHITE, padx=16, pady=12, highlightthickness=1,
                       highlightbackground=LINE)
        log.pack(fill="both", expand=True)
        row = tk.Frame(log, bg=WHITE)
        row.pack(fill="x", pady=(0, 8))
        label(row, "Activity", 12, INK, HEAD).pack(side="left")
        self.button(row, "Clear", self.clear).pack(side="right")
        self.button(row, "Refresh", self.refresh).pack(side="right", padx=8)
        scroll = ttk.Scrollbar(log)
        scroll.pack(side="right", fill="y")
        self.console = tk.Text(log, bg=WHITE, fg=INK, font=(MONO, 10), height=5, wrap="word",
                               state="disabled", bd=0, highlightthickness=0, spacing3=5,
                               yscrollcommand=scroll.set)
        self.console.pack(fill="both", expand=True)
        scroll.configure(command=self.console.yview)
        self.console.tag_configure("time", foreground=SLATE)
        self.console.tag_configure("warning", foreground=GOLD)
        label(body, "Hardhat stores this local ledger in memory. Stopping the node clears its records.",
              9, SLATE).pack(anchor="w", pady=(10, 0))
        self.log("Start stack checks the node, ledger and signing account before launching the dashboard.")
        self.controls()

    def open_tracker(self):
        """Use this checkout and the manager's environment, even after a rebuild."""
        process = getattr(self, "tracker", None)
        if process is not None and process.poll() is None:
            self.log("Tracker already open. Switch to the Activity Monitor window.")
            return
        try:
            self.tracker = subprocess.Popen(
                [sys.executable, "-m", "agent.windows_app"],
                cwd=Path(__file__).resolve().parents[1],
            )
        except OSError as exc:
            messagebox.showerror("Cannot open tracker", str(exc))
            return
        self.log("Launching the project tracker. Check the model version in its header.")

    def clear(self):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")

    def log(self, message):
        message = re.sub(r"(?:0x)?[a-fA-F0-9]{64,}", "[redacted]", message)
        self.console.configure(state="normal")
        self.console.insert("end", datetime.now().strftime("%H:%M:%S  "), "time")
        self.console.insert("end", message + "\n", "warning" if message.startswith("Error") else "")
        if int(self.console.index("end-1c").split(".")[0]) > 300:
            self.console.delete("1.0", "51.0")
        self.console.see("end")
        self.console.configure(state="disabled")

    def controls(self):
        for button in self.actions:
            button.configure(state="disabled" if self.working else "normal")
        if self.working:
            return
        s = self.state_data
        if not s.get("ready") or not s.get("count"):
            self.retry.configure(state="disabled")
        if not s.get("ready"):
            self.copy.configure(state="disabled")
        if not self.stack.owns("Dashboard"):
            self.stop_web.configure(state="disabled")
        if s.get("dashboard"):
            self.web_button.configure(text="Open dashboard", command=lambda: webbrowser.open(URL))
        else:
            self.web_button.configure(text="Start dashboard",
                                      command=lambda: self.run("Starting dashboard", self.stack.start_all))

    def render(self, state):
        previous = self.state_data
        self.state_data = state
        address = state["address"]
        details = {"node": "127.0.0.1:8545  /  31337", "web": "127.0.0.1:5173",
                   "ledger": address[:10] + "…" + address[-6:] if state["ready"] else "Contract + signer"}
        for key, (status, detail) in self.cards.items():
            value = state[key]
            good = value in ("Ready", "Connected", "Online")
            status.configure(text=value if len(value) <= 17 else "Check setup", fg=TEAL if good else GOLD)
            detail.configure(text=details[key])
        if state["ledger"] != previous.get("ledger") and len(state["ledger"]) > 17:
            self.log("Error • " + state["ledger"])
        if previous.get("instance") and previous["instance"] != state["instance"]:
            self.log("Node changed or disconnected. Recheck the ledger before recording.")
        self.banner.configure(text="Ready to anchor sessions" if state["ready"] else "Anchoring unavailable",
                              fg=TEAL if state["ready"] else GOLD)
        self.last.configure(text="Checked " + datetime.now().strftime("%H:%M:%S"))
        self.count.configure(text=f"Pending sessions   {state['count']}")
        self.hint.configure(text="Original reports stay on this device." if state["count"] else "Queue is clear.")
        self.controls()

    def run(self, title, action, *, automatic=False):
        if self.working or (automatic and self.polling):
            return
        if automatic:
            self.polling = True
        else:
            self.generation += 1
            self.working = True
            self.controls()
            self.banner.configure(text=title + "…", fg=INK)
            self.progress.start(12)
        generation = self.generation

        def worker():
            try:
                try:
                    action()
                except Exception as exc:
                    reason = (str(exc) or type(exc).__name__).splitlines()[0]
                    self.messages.put(("log", f"Error • {reason}"))
                state = self.stack.status()
                state["count"] = len(pending(self.sessions))
                self.messages.put(("poll" if automatic else "done", (generation, state)))
            except Exception as exc:
                self.messages.put(("poll_error" if automatic else "error", (generation, type(exc).__name__)))

        threading.Thread(target=worker, daemon=True).start()

    def drain(self):
        while not self.messages.empty():
            kind, data = self.messages.get()
            if kind == "log":
                self.log(data)
                continue
            generation, data = data
            if kind.startswith("poll"):
                self.polling = False
                if generation != self.generation:
                    continue
            else:
                self.working = False
                self.progress.stop()
            if kind.endswith("error"):
                self.log(f"Error • Status check failed ({data}). Check .env and local services.")
                self.banner.configure(text="Status unknown", fg=GOLD)
                self.state_data = {}
                self.controls()
            else:
                self.render(data)
            if self.closing:
                self.destroy()
                return
        self.after(80, self.drain)

    def poll(self):
        self.run("", lambda: None, automatic=True)
        self.after(6500, self.poll)

    def refresh(self):
        self.run("Refreshing", lambda: None)

    def copy_address(self):
        self.clipboard_clear()
        self.clipboard_append(self.state_data["address"])
        self.log("Ledger address copied.")

    def retry_queue(self):
        state = self.state_data
        if not messagebox.askyesno("Retry pending sessions",
                f"Submit the queued reports to local AuditLedger at {state['address']}?"):
            return

        def replay():
            if node_id() != state["instance"]:
                raise RuntimeError("Local node changed. Refresh before retrying.")
            client = ready_client()
            if client._contract.address.lower() != state["address"].lower():
                raise RuntimeError("Contract changed. Refresh before retrying.")
            retry_pending(self.sessions, client, self.stack.log)

        self.run("Verifying submissions", replay)

    def stop_all(self, closing=False):
        if self.stack.owns("Hardhat") and not messagebox.askyesno(
                "Stop local ledger?", "Stopping Hardhat clears its in-memory records. Local reports remain. Continue?"):
            return
        self.closing = closing
        self.run("Stopping managed services", self.stack.stop_all)

    def close(self):
        if self.working:
            self.log("Wait for the current operation to finish before closing.")
        elif self.stack.owns("Hardhat") or self.stack.owns("Dashboard"):
            self.stop_all(closing=True)
        else:
            self.destroy()


def main():
    app = PoEBlockchainManager()
    app.mainloop()


if __name__ == "__main__":
    main()
