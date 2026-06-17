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
_DIM_BOX = "#d0d0d0"
_DIM_OUT = "#999999"
_DIM_TXT = "#444444"

# ---------------------------------------------------------------------------
# Pipeline canvas geometry
# ---------------------------------------------------------------------------
_CW, _CH   = 540, 376
_BHW, _BHH = 24, 22

_LANE_Y = {
    "Keys":     50,
    "PCB":      120,
    "Switches": 190,
    "Case":     260,
    "Cable":    330,
}
_CTR_Y = 190

_X_MAKE =  50
_X_QC   = 130
_X_BIN  = 210
_X_ASSM = 284
_X_FQC  = 358
_X_PACK = 432
_X_SHIP = 506

# ---------------------------------------------------------------------------
# Pick-and-place parameters
# ---------------------------------------------------------------------------
ALIGNMENT_ERROR_INITIAL  = 0.02
ALIGNMENT_ERROR_CRITICAL = 0.20
WEAR_RATE_MAX            = 0.0008   #MACHINE HEALTH DECREASE RATE
BASE_DEFECT_PROB         = 0.01
DEFECT_FACTOR            = 1.5      #DEFECT PROB INCREASE FACTOR
MAINTENANCE_DELAY_S      = 5       # seconds after button press before reset

# ---------------------------------------------------------------------------
# Event types & timing
# ---------------------------------------------------------------------------
STEP_DELAY     = 0.2
EVT_ASSEMBLED  = "assembled"
EVT_REJECTED   = "rejected"
EVT_STAGE      = "stage"
EVT_STATUS     = "status"
EVT_STOPPED    = "stopped"
EVT_PNP        = "pnp"
EVT_FAULT_PNP  = "fault_pnp"
EVT_MAINT_DONE = "maint_done"


# ---------------------------------------------------------------------------
# Pick-and-place alignment controller  (background thread)
# ---------------------------------------------------------------------------
class PnPController(threading.Thread):
    """Ticks once per second. Manages wear accumulation and exposes the
    current alignment_error as a plain attribute so StagedProductionLine
    can read it directly to set the PCB maker's defect rate."""

    def __init__(self, event_queue: queue.Queue, stop_event: threading.Event):
        super().__init__(daemon=True)
        self._q    = event_queue
        self._stop = stop_event

        self.alignment_error       = ALIGNMENT_ERROR_INITIAL
        self._in_fault             = False   # True while waiting for maintenance
        self._lock                 = threading.Lock()

    # Called from the UI thread after the 10-second delay completes
    def reset(self) -> None:
        with self._lock:
            self.alignment_error = ALIGNMENT_ERROR_INITIAL
            self._in_fault       = False
        self._q.put({"type": EVT_MAINT_DONE})

    def get_error(self) -> float:
        with self._lock:
            return self.alignment_error

    def run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                in_fault = self._in_fault
                error    = self.alignment_error

            if not in_fault:
                # Accumulate wear
                new_error = error + random.uniform(0, WEAR_RATE_MAX)
                with self._lock:
                    self.alignment_error = new_error
                    error = new_error

                if error >= ALIGNMENT_ERROR_CRITICAL and not in_fault:
                    with self._lock:
                        self._in_fault = True
                    self._q.put({"type": EVT_FAULT_PNP, "error": error})

            health      = max(0.0, 100.0 * (1 - error / ALIGNMENT_ERROR_CRITICAL))
            defect_prob = min(1.0, BASE_DEFECT_PROB + error * DEFECT_FACTOR)

            self._q.put({
                "type":       EVT_PNP,
                "error":      error,
                "health":     health,
                "defect_prob": defect_prob,
                "in_fault":   self._in_fault,
            })

            if self._stop.wait(timeout=1.0):
                break


# ---------------------------------------------------------------------------
# Instrumented production line  (backend)
# ---------------------------------------------------------------------------
class StagedProductionLine(ProductionLine):

    def __init__(self, event_queue: queue.Queue, stop_event: threading.Event,
                 pnp: PnPController):
        super().__init__()
        self._q    = event_queue
        self._stop = stop_event
        self._pnp  = pnp          # reference to controller for live defect rate

    def _stage(self, key: str, part: str) -> None:
        if not self._stop.is_set():
            self._q.put({"type": EVT_STAGE, "stage": key, "part": part})
            time.sleep(STEP_DELAY)

    def _refill_bins(self) -> None:
        for name in self.PART_NAMES:
            while not self.bins[name]:
                if self._stop.is_set():
                    return

                # PCB maker OVERRIDE defect_rate FROM ALIGNMENT ERROR
                if name == "PCB":
                    err = self._pnp.get_error()
                    self.makers["PCB"].defect_rate = min(
                        1.0, BASE_DEFECT_PROB + err * DEFECT_FACTOR)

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
        self.geometry("1200x600")
        self.resizable(False, False)
        self.title("Keyboard Production Line HMI")

        self._q           = queue.Queue()
        self._stop_event  = threading.Event()
        self._pnp_stop    = threading.Event()
        self._thread      = None
        self._pnp         = None    # PnPController instance, lives across runs
        self._n_assembled = 0
        self._n_rejected  = 0
        self._active_stage: str | None = None
        self._stage_items: dict[str, tuple] = {}
        self._pnp_fault   = False   # True when line stopped due to alignment fault
        self._resuming    = False   # True when restarting after maintenance

        self._build_ui()
        self._poll()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        tk.Label(self, text="Keyboard Production Line HMI",
                 font=("Arial", 16)).place(x=600, y=18, anchor="n")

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
        self._make_tile(510, 65, "Total Rejects", self._rejected_var,  "red")

        tk.Label(self, text="PIPELINE",
                 font=("Arial", 11, "bold")).place(x=280, y=184, anchor="n")
        tk.Label(self, text="REJECT LOGS",
                 font=("Arial", 11, "bold")).place(x=720, y=184, anchor="n")

        self._canvas = tk.Canvas(self, bg="#f0f0f0", relief="solid", bd=1,
                                 width=_CW, height=_CH)
        self._canvas.place(x=10, y=210)
        self._build_pipeline()

        cols = ("Item", "Station", "Reason")
        self._tree = ttk.Treeview(self, columns=cols, show="headings", height=17)
        for col, w in zip(cols, (110, 110, 90)):
            self._tree.heading(col, text=col)
            self._tree.column(col, width=w, anchor="w")

        sb = ttk.Scrollbar(self, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.place(x=565, y=210, width=310, height=380)
        sb.place(x=875, y=210, height=380)

        self._build_pnp_panel()

    def _make_tile(self, x: int, y: int, label: str,
                   var: tk.StringVar, color: str) -> None:
        tile = tk.Frame(self, relief="solid", bd=2,
                        highlightbackground=color, highlightthickness=2)
        tile.place(x=x, y=y, width=180, height=100)
        tk.Label(tile, text=label,       font=("Arial", 10)).pack(pady=(6, 0))
        tk.Label(tile, textvariable=var, font=("Arial", 28, "bold")).pack()

    # ------------------------------------------------------------------
    # Pick-and-place panel
    # ------------------------------------------------------------------
    def _build_pnp_panel(self) -> None:
        PX = 900

        tk.Label(self, text="PCB PICK & PLACE",
                 font=("Arial", 11, "bold")).place(x=PX + 140, y=30, anchor="n")

        # Alignment error tile
        self._pnp_error_var = tk.StringVar(value=f"{ALIGNMENT_ERROR_INITIAL:.4f} mm")
        err_tile = tk.Frame(self, relief="solid", bd=1)
        err_tile.place(x=PX, y=65, width=280, height=70)
        tk.Label(err_tile, text="Alignment Error", font=("Arial", 9)).pack(pady=(4, 0))
        self._pnp_error_lbl = tk.Label(err_tile, textvariable=self._pnp_error_var,
                                        font=("Arial", 18, "bold"), fg="#226622")
        self._pnp_error_lbl.pack()

        # Health tile with progress bar
        self._pnp_health_var = tk.StringVar(value="90.0 %")
        health_tile = tk.Frame(self, relief="solid", bd=1)
        health_tile.place(x=PX, y=145, width=280, height=85)
        tk.Label(health_tile, text="Machine Health", font=("Arial", 9)).pack(pady=(4, 0))
        self._pnp_health_lbl = tk.Label(health_tile, textvariable=self._pnp_health_var,
                                         font=("Arial", 18, "bold"), fg="#226622")
        self._pnp_health_lbl.pack()
        self._health_bar_cv = tk.Canvas(health_tile, height=12, bg="#e0e0e0",
                                         bd=0, highlightthickness=0)
        self._health_bar_cv.pack(fill="x", padx=10, pady=(2, 6))
        self._health_bar = self._health_bar_cv.create_rectangle(
            0, 0, 260, 12, fill="#2a9e4f", outline="")

        # Defect probability tile
        self._pnp_defect_var = tk.StringVar(value="9.0 %")
        defect_tile = tk.Frame(self, relief="solid", bd=1)
        defect_tile.place(x=PX, y=240, width=280, height=70)
        tk.Label(defect_tile, text="PCB Defect Probability",
                 font=("Arial", 9)).pack(pady=(4, 0))
        self._pnp_defect_lbl = tk.Label(defect_tile, textvariable=self._pnp_defect_var,
                                          font=("Arial", 18, "bold"), fg="#226622")
        self._pnp_defect_lbl.pack()

        # Alarm bar
        self._pnp_alarm_frame = tk.Frame(self, bg="#cccccc", relief="flat")
        self._pnp_alarm_frame.place(x=PX, y=322, width=280, height=36)
        self._pnp_alarm_var = tk.StringVar(value="■  ALIGNMENT: OK")
        self._pnp_alarm_lbl = tk.Label(self._pnp_alarm_frame,
                                        textvariable=self._pnp_alarm_var,
                                        bg="#cccccc", fg="#444444",
                                        font=("Arial", 9, "bold"))
        self._pnp_alarm_lbl.pack(side="left", padx=8, pady=8)

        # Maintenance button — hidden until a fault fires
        self._btn_maint = tk.Button(self, text="▶  START MAINTENANCE",
                                     font=("Arial", 10, "bold"),
                                     bg="#e09000", fg="white",
                                     command=self._start_maintenance)
        self._btn_maint.place(x=PX, y=368, width=280, height=36)
        self._btn_maint.place_forget()   # hidden initially

        # Maintenance countdown label
        self._pnp_maint_var = tk.StringVar(value="")
        self._pnp_maint_lbl = tk.Label(self, textvariable=self._pnp_maint_var,
                                        font=("Arial", 10, "bold"), fg="orange")
        self._pnp_maint_lbl.place(x=PX, y=414)

    # ------------------------------------------------------------------
    # Pipeline diagram
    # ------------------------------------------------------------------
    def _build_pipeline(self) -> None:
        c = self._canvas

        def box(cx, cy, label, key):
            x0, y0 = cx - _BHW, cy - _BHH
            x1, y1 = cx + _BHW, cy + _BHH
            r = c.create_rectangle(x0, y0, x1, y1,
                                   fill=_DIM_BOX, outline=_DIM_OUT, width=1)
            t = c.create_text(cx, cy, text=label, fill=_DIM_TXT,
                              font=("Arial", 10, "bold"), justify="center")
            self._stage_items[key] = (r, t)

        def arrow(x1, y1, x2, y2):
            c.create_line(x1, y1, x2, y2, fill=_DIM_OUT, width=1,
                          arrow=tk.LAST, arrowshape=(5, 7, 3))

        abbr = {"Keys": "KEYS", "PCB": "PCB", "Switches": "SW",
                "Case": "CASE", "Cable": "CBL"}
        for name, y in _LANE_Y.items():
            s = abbr[name]
            box(_X_MAKE, y, f"MK\n{s}",  f"make_{name}")
            box(_X_QC,   y, f"QC\n{s}",  f"qc_{name}")
            box(_X_BIN,  y, f"BIN\n{s}", f"bin_{name}")
            arrow(_X_MAKE + _BHW, y,  _X_QC  - _BHW, y)
            arrow(_X_QC   + _BHW, y,  _X_BIN - _BHW, y)
            arrow(_X_BIN  + _BHW, y,  _X_ASSM - _BHW, _CTR_Y)

        box(_X_ASSM, _CTR_Y, "ASSM",      "assembly")
        box(_X_FQC,  _CTR_Y, "FINAL\nQC", "final_qc")
        box(_X_PACK, _CTR_Y, "PACK",      "packaging")
        box(_X_SHIP, _CTR_Y, "SHIP",      "shipped")

        arrow(_X_ASSM + _BHW, _CTR_Y, _X_FQC  - _BHW, _CTR_Y)
        arrow(_X_FQC  + _BHW, _CTR_Y, _X_PACK - _BHW, _CTR_Y)
        arrow(_X_PACK + _BHW, _CTR_Y, _X_SHIP - _BHW, _CTR_Y)

    # ------------------------------------------------------------------
    # Stage highlighting
    # ------------------------------------------------------------------
    def _highlight_stage(self, stage: str, part: str) -> None:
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
    # PnP event handler
    # ------------------------------------------------------------------
    def _handle_pnp_event(self, evt: dict) -> None:
        t = evt["type"]

        if t == EVT_PNP:
            error  = evt["error"]
            health = evt["health"]
            defect = evt["defect_prob"]

            self._pnp_error_var.set(f"{error:.4f} mm")
            self._pnp_health_var.set(f"{health:.1f} %")
            self._pnp_defect_var.set(f"{defect*100:.1f} %")

            # Health bar
            bar_w = max(0, int(health / 100 * 260))
            self._health_bar_cv.coords(self._health_bar, 0, 0, bar_w, 12)

            color    = ("#226622" if health > 50 else
                        "#b87000" if health > 20 else "#aa2222")
            bar_fill = ("#2a9e4f" if health > 50 else
                        "#e09000" if health > 20 else "#cc2222")
            for w in (self._pnp_error_lbl,
                      self._pnp_health_lbl,
                      self._pnp_defect_lbl):
                w.config(fg=color)
            self._health_bar_cv.itemconfig(self._health_bar, fill=bar_fill)

        elif t == EVT_FAULT_PNP:
            self._pnp_fault = True
            self._pnp_stop.set()   
            self._stop_production()
            self._status_var.set("⚠ ALIGNMENT FAULT — maintenance required")
           
            self._pnp_alarm_frame.config(bg="#cc0000")
            self._pnp_alarm_lbl.config(bg="#cc0000", fg="white")
            self._pnp_alarm_var.set(f"⚠  FAULT: {evt['error']:.4f} mm")
           
            self._btn_maint.place(x=900, y=368, width=280, height=36)
            self._btn_maint.config(state="normal")

        elif t == EVT_MAINT_DONE:
            self._pnp_fault = False
            self._resuming  = True
            self._pnp_alarm_frame.config(bg="#cccccc")
            self._pnp_alarm_lbl.config(bg="#cccccc", fg="#444444")
            self._pnp_alarm_var.set("■  ALIGNMENT: OK")
            self._pnp_maint_var.set("")
            #CONTINUOUS REFRESH
            initial_health = 100.0 * (1 - ALIGNMENT_ERROR_INITIAL / ALIGNMENT_ERROR_CRITICAL)
            initial_defect = BASE_DEFECT_PROB + ALIGNMENT_ERROR_INITIAL * DEFECT_FACTOR
            self._pnp_error_var.set(f"{ALIGNMENT_ERROR_INITIAL:.4f} mm")
            self._pnp_health_var.set(f"{initial_health:.1f} %")
            self._pnp_defect_var.set(f"{initial_defect*100:.1f} %")
            bar_w = int(initial_health / 100 * 260)
            self._health_bar_cv.coords(self._health_bar, 0, 0, bar_w, 12)
            self._health_bar_cv.itemconfig(self._health_bar, fill="#2a9e4f")
            for w in (self._pnp_error_lbl, self._pnp_health_lbl, self._pnp_defect_lbl):
                w.config(fg="#226622")
            self._btn_start.config(state="normal")
            self._status_var.set("■ IDLE — ready to restart")

    # ------------------------------------------------------------------
    # Maintenance flow
    # ------------------------------------------------------------------
    def _start_maintenance(self) -> None:
        """Called when operator clicks the maintenance button."""
        self._btn_maint.config(state="disabled")
        self._status_var.set("🔧 MAINTENANCE IN PROGRESS...")
        self._countdown(MAINTENANCE_DELAY_S)

    def _countdown(self, remaining: int) -> None:
        if remaining > 0:
            self._pnp_maint_var.set(f"Maintenance: {remaining}s remaining...")
            self.after(1000, self._countdown, remaining - 1)
        else:
            self._pnp_maint_var.set("")
            self._btn_maint.place_forget()
            
            self._pnp.alignment_error = ALIGNMENT_ERROR_INITIAL
            self._pnp._in_fault       = False
            self._q.put({"type": EVT_MAINT_DONE})

    # ------------------------------------------------------------------
    # Controls
    # ------------------------------------------------------------------
    def _start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if self._pnp_fault:
            return
        #RESUME FUNCTION
        if self._resuming:
            self._resuming = False
            #RESTART CONTROLLER
            self._pnp_stop.clear()
            self._pnp = PnPController(self._q, self._pnp_stop)
            self._pnp.start()
        else:
            # Fresh start — reset everything
            self._n_assembled = 0
            self._n_rejected  = 0
            self._assembled_var.set("0")
            self._rejected_var.set("0")
            self._tree.delete(*self._tree.get_children())
            self._reset_pipeline()
            self._pnp_stop.clear()
            self._pnp = PnPController(self._q, self._pnp_stop)
            self._pnp.start()

        self._stop_event.clear()
        random.seed()
        line = StagedProductionLine(self._q, self._stop_event, self._pnp)
        self._thread = threading.Thread(target=line.run_until_stopped, daemon=True)
        self._thread.start()
        self._btn_start.config(state="disabled")
        self._btn_stop.config(state="normal")

    def _stop_production(self) -> None:
        self._stop_event.set()
        self._pnp_stop.set()
        self._btn_stop.config(state="disabled")

    def _stop(self) -> None:
        self._stop_event.set()
        self._pnp_stop.set()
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
                    if not self._pnp_fault:
                        self._btn_start.config(state="normal")
                elif t in (EVT_PNP, EVT_FAULT_PNP, EVT_MAINT_DONE):
                    self._handle_pnp_event(evt)
        except queue.Empty:
            pass
        self.after(50, self._poll)


if __name__ == "__main__":
    HMI().mainloop()