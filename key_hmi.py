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
    "PCB":      "#FFFF7B",
    "Switches": "#2AF527",
    "Case":     "#27E7F5",
    "Cable":    "#F2B7FF",
    "keyboard": "#FC8B02",
}
_DIM_BOX  = "#d0d0d0"   # unlit box fill
_DIM_OUT  = "#999999"   # unlit box outline / arrow colour
_DIM_TXT  = "#444444"   # unlit label text

# ---------------------------------------------------------------------------
# Pipeline canvas geometry
# ---------------------------------------------------------------------------
_CW, _CH   = 540, 376
_BHW, _BHH = 24, 22        # half-width / half-height → 44×22 px per box

_LANE_Y = {
    "Keys":     0+50,
    "PCB":      70+50,
    "Switches": 140+50,
    "Case":     210+50,
    "Cable":    280+50,
}
_CTR_Y = 140+50   # =lines up with Switches lane)

_X_MAKE =  50
_X_QC   = 130
_X_BIN  = 210
_X_PACK = 510-74
_X_FQC  = _X_PACK-74
_X_ASSM = _X_FQC-74
_X_SHIP = 510

# ---------------------------------------------------------------------------
# Event types & timing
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
        self._q.put({"type": EVT_STATUS, "msg": "■ STOPPED"})
        self._q.put({"type": EVT_STOPPED})


# ---------------------------------------------------------------------------
# HMI window  (frontend)
# ---------------------------------------------------------------------------
class HMI(tk.Tk):

    def __init__(self):
        super().__init__()
        self.geometry("1000x600")
        self.resizable(False, False)
        self.title("Keyboard Production Line HMI")

        self._q           = queue.Queue()
        self._stop_event  = threading.Event()
        self._thread      = None
        self._n_assembled = 0
        self._n_rejected  = 0
        self._active_stage: str | None = None
        self._stage_items: dict[str, tuple] = {}   # key → (rect_id, text_id)

        self._build_ui()
        self._poll()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        tk.Label(self, text="Keyboard Production Line HMI",
                 font=("Arial", 16)).place(x=500, y=18, anchor="n")

        self._btn_start = tk.Button(self, text="Start", font=("Arial", 13),
                                    width=30, height=2, command=self._start)
        self._btn_start.place(x=10, y=65)

        self._btn_stop = tk.Button(self, text="Stop", font=("Arial", 13),
                                   width=30, height=2, state="disabled",
                                   command=self._stop)
        self._btn_stop.place(x=10, y=120)

        self._status_var = tk.StringVar(value="■ IDLE")
        tk.Label(self, textvariable=self._status_var,
                 font=("Arial", 11, "bold"), fg="orange").place(x=10, y=184)

        self._assembled_var = tk.StringVar(value="0")
        self._rejected_var  = tk.StringVar(value="0")
        self._make_tile(310, 65, "Assembled",     self._assembled_var, "green")
        self._make_tile(520, 65, "Total Rejects", self._rejected_var,  "red")

        tk.Label(self, text="PIPELINE",
                 font=("Arial", 11, "bold")).place(x=280, y=184, anchor="n")
        tk.Label(self, text="REJECT LOGS",
                 font=("Arial", 11, "bold")).place(x=770, y=184, anchor="n")

        # Pipeline canvas — drawn once in _build_pipeline
        self._canvas = tk.Canvas(self, bg="#f0f0f0", relief="solid", bd=1,
                                 width=_CW, height=_CH)
        self._canvas.place(x=10, y=210)
        self._build_pipeline()

        cols = ("Item", "Station", "Reason")
        self._tree = ttk.Treeview(self, columns=cols, show="headings", height=17)
        for col, w in zip(cols, (120, 120, 160)):
            self._tree.heading(col, text=col)
            self._tree.column(col, width=w, anchor="w")

        sb = ttk.Scrollbar(self, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.place(x=570, y=210, width=400, height=380)
        sb.place(x=970, y=210, height=380)

    def _make_tile(self, x: int, y: int, label: str,
                   var: tk.StringVar, color: str) -> None:
        tile = tk.Frame(self, relief="solid", bd=2,
                        highlightbackground=color, highlightthickness=2)
        tile.place(x=x, y=y, width=180, height=100)
        tk.Label(tile, text=label,       font=("Arial", 10)).pack(pady=(6, 0))
        tk.Label(tile, textvariable=var, font=("Arial", 28, "bold")).pack()

    # ------------------------------------------------------------------
    # Pipeline diagram
    # ------------------------------------------------------------------
    def _build_pipeline(self) -> None:
        c = self._canvas

        def box(cx: int, cy: int, label: str, key: str) -> None:
            x0, y0 = cx - _BHW, cy - _BHH
            x1, y1 = cx + _BHW, cy + _BHH
            r = c.create_rectangle(x0, y0, x1, y1,
                                   fill=_DIM_BOX, outline=_DIM_OUT, width=1)
            t = c.create_text(cx, cy, text=label, fill=_DIM_TXT,
                              font=("Arial", 10, "bold"), justify="center")
            self._stage_items[key] = (r, t)

        def arrow(x1: int, y1: int, x2: int, y2: int) -> None:
            c.create_line(x1, y1, x2, y2, fill=_DIM_OUT, width=1,
                          arrow=tk.LAST, arrowshape=(5, 7, 3))

        # Five component lanes: MAKE → QC → BIN
        abbr = {"Keys": "KEYS", "PCB": "PCB", "Switches": "SW",
                "Case": "CASE", "Cable": "CBL"}
        for name, y in _LANE_Y.items():
            s = abbr[name]
            box(_X_MAKE, y, f"MK\n{s}",  f"make_{name}")
            box(_X_QC,   y, f"QC\n{s}",  f"qc_{name}")
            box(_X_BIN,  y, f"BIN\n{s}", f"bin_{name}")
            # horizontal arrows within the lane
            arrow(_X_MAKE + _BHW, y,  _X_QC  - _BHW, y)
            arrow(_X_QC   + _BHW, y,  _X_BIN - _BHW, y)
            # diagonal convergence: BIN → ASSEMBLY
            arrow(_X_BIN  + _BHW, y,  _X_ASSM - _BHW, _CTR_Y)

        # Downstream shared row
        box(_X_ASSM, _CTR_Y, "ASSM",     "assembly")
        box(_X_FQC,  _CTR_Y, "FINAL\nQC","final_qc")
        box(_X_PACK, _CTR_Y, "PACK",     "packaging")
        box(_X_SHIP, _CTR_Y, "SHIP",     "shipped")

        arrow(_X_ASSM + _BHW, _CTR_Y,  _X_FQC  - _BHW, _CTR_Y)
        arrow(_X_FQC  + _BHW, _CTR_Y,  _X_PACK - _BHW, _CTR_Y)
        arrow(_X_PACK + _BHW, _CTR_Y,  _X_SHIP - _BHW, _CTR_Y)

    # ------------------------------------------------------------------
    # Stage highlighting
    # ------------------------------------------------------------------
    def _highlight_stage(self, stage: str, part: str) -> None:
        # Reset previously active box
        if self._active_stage and self._active_stage in self._stage_items:
            r, t = self._stage_items[self._active_stage]
            self._canvas.itemconfig(r, fill=_DIM_BOX, outline=_DIM_OUT)
            self._canvas.itemconfig(t, fill=_DIM_TXT)

        self._active_stage = stage
        if stage not in self._stage_items:
            return

        color = COMP_COLORS.get(part, "#aaaaaa")
        r, t = self._stage_items[stage]
        self._canvas.itemconfig(r, fill=color, outline=color)
        self._canvas.itemconfig(t, fill="#111111")

    def _reset_pipeline(self) -> None:
        for r, t in self._stage_items.values():
            self._canvas.itemconfig(r, fill=_DIM_BOX, outline=_DIM_OUT)
            self._canvas.itemconfig(t, fill=_DIM_TXT)
        self._active_stage = None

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
        self._reset_pipeline()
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
    # Event pump
    # ------------------------------------------------------------------
    def _poll(self) -> None:
        try:
            while True:
                evt = self._q.get_nowait()
                t   = evt["type"]
                if t == EVT_STAGE:
                    self._highlight_stage(evt["stage"], evt["part"])
                elif t == EVT_ASSEMBLED:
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
                    self._reset_pipeline()
                    self._btn_start.config(state="normal")
        except queue.Empty:
            pass
        self.after(50, self._poll)


if __name__ == "__main__":
    HMI().mainloop()

#mod