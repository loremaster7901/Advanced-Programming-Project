from __future__ import annotations

import os, queue, random, sys, threading, time
import tkinter as tk
from tkinter import ttk

sys.path.insert(0, os.path.dirname(__file__))
from key_prod import ProductionLine

# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------
COMP_COLORS = {
    "Keys":     "#F54927",
    "PCB":      "#F5D627",
    "Switches": "#2AF527",
    "Case":     "#27E7F5",
    "Cable":    "#CF27F5",
    "keyboard": "#8A2BE2",
}

# ---------------------------------------------------------------------------
# Pipeline canvas geometry
# ---------------------------------------------------------------------------
_CW, _CH   = 500, 380
_BHW, _BHH = 30, 15          # box half-width / half-height → 60×30 px

_LANE_Y = {
    "Keys":     40,
    "PCB":      80,
    "Switches": 120,
    "Case":     160,
    "Cable":    200,
}
_CTR_Y = (40 + 200) // 2     # vertical centre for assembly row = 120

_X_MAKE =  55
_X_QC   = 155
_X_BIN  = 255
_X_ASSM = 355
_X_FQC  = 415
_X_PACK = 455
_X_SHIP = 485

# ---------------------------------------------------------------------------
# Event types
# ---------------------------------------------------------------------------
STEP_DELAY    = 0.2
EVT_ASSEMBLED = "assembled"
EVT_REJECTED  = "rejected"
EVT_STAGE     = "stage"
EVT_STATUS    = "status"
EVT_STOPPED   = "stopped"


# ---------------------------------------------------------------------------
# Instrumented production line  (backend)
# ---------------------------------------------------------------------------
class StagedProductionLine(ProductionLine):

    def __init__(self, event_queue: queue.Queue, stop_event: threading.Event):
        super().__init__()
        self._q    = event_queue
        self._stop = stop_event

    def _stage(self, key: str, part: str) -> None:
        if not self._stop.is_set():
            self._q.put({"type": EVT_STAGE, "stage": key, "part": part})
            time.sleep(STEP_DELAY)

    def _refill_bins(self) -> None:
        for name in self.PART_NAMES:
            while not self.bins[name]:
                if self._stop.is_set():
                    return
                self._stage(f"make_{name}", name)
                raw = self.makers[name].process()

                self._stage(f"qc_{name}", name)
                inspected = self.qcs[name].process(raw)

                if inspected is None:
                    self._q.put({
                        "type":    EVT_REJECTED,
                        "item":    f"{name} #{raw.serial}",
                        "station": f"QC - {name}",
                        "reason":  "Defective part",
                    })
                else:
                    self._stage(f"bin_{name}", name)
                    self.bins[name].append(inspected)

    def _assemble_one(self):
        if self._stop.is_set():
            return None

        self._stage("assembly", "keyboard")
        parts    = {n: self.bins[n].popleft() for n in self.PART_NAMES}
        keyboard = self.assembly.process(parts)

        self._stage("final_qc", "keyboard")
        kb_ok = self.final_qc.process(keyboard)
        if kb_ok is None:
            self._q.put({
                "type":    EVT_REJECTED,
                "item":    f"Keyboard #{keyboard.serial}",
                "station": "Final QC",
                "reason":  "Assembly defect",
            })
            return None

        self._stage("packaging", "keyboard")
        result = self.packaging.process(kb_ok)
        self._q.put({"type": EVT_ASSEMBLED, "serial": result.serial})

        self._stage("shipped", "keyboard")
        return result

    def run_until_stopped(self) -> None:
        self._q.put({"type": EVT_STATUS, "msg": "● RUNNING"})
        while not self._stop.is_set():
            self._refill_bins()
            if self._stop.is_set():
                break
            kb = self._assemble_one()
            if kb is not None:
                self.shipped.append(kb)
        self._q.put({
            "type": EVT_STATUS,
            "msg":  f"■ STOPPED",
        })
        self._q.put({"type": EVT_STOPPED})


# ---------------------------------------------------------------------------
# HMI window  (frontend)
# ---------------------------------------------------------------------------
class HMI(tk.Tk):

    def __init__(self):
        super().__init__()                       # create the window first
        self.geometry("1000x600")
        self.resizable(False, False)
        self.title("Keyboard Production Line HMI")

        # Threading state
        self._q          = queue.Queue()
        self._stop_event = threading.Event()
        self._thread     = None

        # Counter state
        self._n_assembled = 0
        self._n_rejected  = 0

        self._build_ui()
        self._poll()                             # start the event pump

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:

        #TITLE
        tk.Label(self, text="Keyboard Production Line HMI",
                 font=("Arial", 16)).place(x=500, y=18, anchor="n")

        #BUTTONS
        self._btn_start = tk.Button(self, text="Start", font=("Arial", 13),
                                    width=30, height=2, command=self._start)
        self._btn_start.place(x=10, y=65)

        self._btn_stop = tk.Button(self, text="Stop", font=("Arial", 13),
                                   width=30, height=2, state="disabled",
                                   command=self._stop)
        self._btn_stop.place(x=10, y=120)

        #STATE
        self._status_var = tk.StringVar(value="■ IDLE")
        tk.Label(self, textvariable=self._status_var,
                 font=("Arial", 11, "bold"), fg="orange").place(x=10, y=184)

        #COUNTER
        self._assembled_var = tk.StringVar(value="0")
        self._rejected_var  = tk.StringVar(value="0")

        self._make_tile(310, 65, "Assembled",    self._assembled_var, "green")
        self._make_tile(520, 65, "Total Rejects", self._rejected_var,  "red")

        #SECTION
        tk.Label(self, text="PIPELINE",
                 font=("Arial", 11, "bold")).place(x=540/2, y=184, anchor="n")
        tk.Label(self, text="REJECT LOGS",
                 font=("Arial", 11, "bold")).place(x=570+(400/2), y=184, anchor="n")

        #PIPELINE
        self._canvas = tk.Canvas(self, bg="white", relief="solid", bd=1,
                                 width=540, height=376)
        self._canvas.place(x=10, y=210)

        #REJECTION LOG
        cols = ("Item", "Station", "Reason")
        self._tree = ttk.Treeview(self, columns=cols, show="headings", height=17)
        for col, w in zip(cols, (120, 120, 400-240)):
            self._tree.heading(col, text=col)
            self._tree.column(col, width=w, anchor="w")

        sb = ttk.Scrollbar(self, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.place(x=570, y=210, width=400, height=380)
        sb.place(x=570+400, y=210, height=380)

    def _make_tile(self, x: int, y: int, label: str,
                   var: tk.StringVar, color: str) -> None:
        tile = tk.Frame(self, relief="solid", bd=2,
                        highlightbackground=color, highlightthickness=2)
        tile.place(x=x, y=y, width=180, height=100)
        tk.Label(tile, text=label, font=("Arial", 10)).pack(pady=(6, 0))
        tk.Label(tile, textvariable=var, font=("Arial", 28, "bold")).pack()

    # ------------------------------------------------------------------
    # Controls
    # ------------------------------------------------------------------
    def _start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._n_assembled = 0
        self._n_rejected  = 0
        self._assembled_var.set("0")
        self._rejected_var.set("0")
        self._tree.delete(*self._tree.get_children())
        self._stop_event.clear()
        random.seed()
        line = StagedProductionLine(self._q, self._stop_event)
        self._thread = threading.Thread(target=line.run_until_stopped, daemon=True)
        self._thread.start()
        self._btn_start.config(state="disabled")
        self._btn_stop.config(state="normal")

    def _stop(self) -> None:
        self._stop_event.set()
        self._btn_stop.config(state="disabled")

    # ------------------------------------------------------------------
    # Event pump  (UI thread, every 50 ms)
    # ------------------------------------------------------------------
    def _poll(self) -> None:
        try:
            while True:
                evt = self._q.get_nowait()
                t   = evt["type"]
                if t == EVT_ASSEMBLED:
                    self._n_assembled += 1
                    self._assembled_var.set(str(self._n_assembled))
                elif t == EVT_REJECTED:
                    self._n_rejected += 1
                    self._rejected_var.set(str(self._n_rejected))
                    self._tree.insert("", "end", values=(
                        evt["item"], evt["station"], evt["reason"]))
                    self._tree.yview_moveto(1.0)
                elif t == EVT_STATUS:
                    self._status_var.set(evt["msg"])
                elif t == EVT_STOPPED:
                    self._btn_start.config(state="normal")
        except queue.Empty:
            pass
        self.after(50, self._poll)


if __name__ == "__main__":
    HMI().mainloop()