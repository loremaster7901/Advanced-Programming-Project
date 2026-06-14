from __future__ import annotations

import os
import queue
import random
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

sys.path.insert(0, os.path.dirname(__file__))
from key_prod import ProductionLine

BG     = "#ffffff"
PANEL  = "#7D7D7D"
ACCENT = "#000000"
GREEN  = "#2dc653"
RED    = "#e63946"
YELLOW = "#becb00"
FG     = "#e0e8f0"
FG_DIM = "#7a8fa8"
HEADER = "#444444"

COMP_COLORS = {    
    "Keys":     "#F54927", 
    "PCB":      "#F5D627", 
    "Switches": "#2AF527", 
    "Case":     "#27E7F5", 
    "Cable":    "#CF27F5",
    "Keyboard": "#8A2BE2",
}

_CW, _CH    = 700, 200 #CANVAS
_BHW, _BHH  = 60 / 2, 30 / 2

_LANE_Y =  {
    "Keys":     30, 
    "PCB":      60, 
    "Switches": 90, 
    "Case":     120, 
    "Cable":    150,
    "Keyboard": 180,
}

_CTR_Y = (30 + 180)/2

_X_MAKE  =  50
_X_QC    = 150
_X_BIN   = 250
_X_ASSM  = 355
_X_FQC   = 455
_X_PACK  = 530
_X_SHIP  = 640

STEP_DELAY = 0.30

EVT_ASSEMBLED = "assembled"
EVT_REJECTED  = "rejected"
EVT_STAGE     = "stage"
EVT_STATUS    = "status"
EVT_STOPPED   = "stopped"

#INSTRUMENTED LINE
class StagedProductionLine(ProductionLine):

    def __init__(self, event_queue: queue.Queue, stop_event: threading.Event):
        super().__init__()
        self.q    = event_queue
        self.stop = stop_event

    def _stage(self, key: str, part: str) -> None:
        if not self.stop.is_set():
            self.q.put({"type": EVT_STAGE, "stage": key, "component": part})
            time.sleep(STEP_DELAY)

    def _refill_bins(self) -> None:
        for name in self.PART_NAMES:
            while not self.bins[name]:
                if self.stop.is_set():
                    return
                self._stage(f"make_{name}", name)
                raw = self.makers[name].process()

                self._stage(f"qc_{name}", name)
                inspected = self.qcs[name].process(raw)

                if inspected is None:
                    self.q.put({
                        "type":    EVT_REJECTED,
                        "item":    f"{name.capitalize()} #{raw.serial}",
                        "station": f"QC – {name}",
                        "reason":  "Defective component",
                    })
                else:
                    self._stage(f"bin_{name}", name)
                    self.bins[name].append(inspected)

    def _assemble_one(self):
        if self.stop.is_set():
            return None

        self._stage("assembly", "pen")
        parts  = {n: self.bins[n].popleft() for n in self.PART_NAMES}
        pen    = self.assembly.process(parts)

        self._stage("final_qc", "pen")
        pen_ok = self.final_qc.process(pen)
        if pen_ok is None:
            self.q.put({
                "type":    EVT_REJECTED,
                "item":    f"Pen #{pen.serial}",
                "station": "Final QC",
                "reason":  "Assembly defect",
            })
            return None
        
        self._stage("packaging", "pen")
        result = self.packaging.process(pen_ok)
        self.q.put({"type": EVT_ASSEMBLED, "serial": result.serial})

        self._stage("shipped", "pen")
        return result

    def run_until_stopped(self) -> None:
        self.q.put({"type": EVT_STATUS, "msg": "RUNNING"})
        while not self.stop.is_set():
            self._refill_bins()
            if self.stop.is_set():
                break
            pen = self._assemble_one()
            if pen is not None:
                self.shipped.append(pen)
        self.q.put({
            "type": EVT_STATUS,
            "msg":  f"STOPPED  —  {len(self.shipped)} pens shipped",
        })
        self.q.put({"type": EVT_STOPPED})

#WINDOW

class HMI(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("Keyboard Production Line - HMI")
        self.configure(bg=BG)
        self.resizable(False, False)

        self._q              : queue.Queue             = queue.Queue()
        self._stop_event                               = threading.Event()
        self._thread         : threading.Thread | None = None
        self._n_assembled    = 0
        self._n_rejected     = 0
        self._active_stage   : str | None              = None
        self._stage_items    : dict[str, tuple]        = {}  # key → (rect_id, text_id)

        self.build_ui()
        self.poll()
        #TITLE
    def build_ui(self) -> None: 
        hdr = tk.Frame(self, bg=HEADER, pady=10)
        hdr.pack(fill="x")
        tk.Label(
            hdr, text="KEYBOARD PRODUCTION LINE HMI",
            bg=HEADER, fg=ACCENT,
            font=("Arial", 15, "bold")
            ).pack()
        #COUNTER, CONTROL
        mid = tk.Frame(self, bg=BG, padx=20, pady=14)
        mid.pack(fill="x")

        self._assembled_var = tk.StringVar(value="0")
        self._rejected_var  = tk.StringVar(value="0")

        self.counter_tile("Assembled Pens", self._assembled_var, GREEN, mid, col=0)
        self.counter_tile("Total Rejects",  self._rejected_var,  RED,   mid, col=1)

        btn_col = tk.Frame(mid, bg=BG)
        btn_col.grid(row=0, column=2, padx=30)

        self._btn_start = tk.Button(
            btn_col, text="START",
            bg=GREEN, fg="#000", activebackground="#22a844",
            font=("Arial", 12, "bold"),
            width=12, relief="flat", cursor="hand2",
            command=self.start,
        )
        self._btn_start.pack(pady=5)

        self._btn_stop = tk.Button(
            btn_col, text="STOP",
            bg=RED, fg="#fff", activebackground="#c0303a",
            font=("Arial", 12, "bold"),
            width=12, relief="flat", cursor="hand2",
            state="disabled",
            command=self.stop,
        )
        self._btn_stop.pack(pady=5)
        #STATUS
        self._status_var = tk.StringVar(value="■ Idle")
        tk.Label(
            self, textvariable=self._status_var,
            bg=BG, fg=YELLOW,
            font=("Arial", 10),
        ).pack(anchor="w", padx=22, pady=(0, 6))
        #PIPELINE
        pipe_frame = tk.Frame(self, bg=BG)
        pipe_frame.pack(fill="x", padx=10)
        tk.Label(
            pipe_frame, text="PRODUCTION PIPELINE",
            bg=BG, fg=FG_DIM,
            font=("Courier New", 9, "bold"),
        ).pack(anchor="w", padx=10, pady=(0, 3))
        self._build_pipeline(pipe_frame)