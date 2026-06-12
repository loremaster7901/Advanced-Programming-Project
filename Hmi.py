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
from Prod import ProductionLine

BG     = "#ffffff"
PANEL  = "#7D7D7D"
ACCENT = "#000000"
GREEN  = "#2dc653"
RED    = "#e63946"
YELLOW  = "#becb00"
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

