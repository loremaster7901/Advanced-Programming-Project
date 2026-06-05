import random
from matplotlib.animation import FuncAnimation, PillowWriter
from matplotlib.patches import Circle, FancyBboxPatch
import matplotlib.pyplot as plt

random.seed(30)

PART_TYPES = ["Keys", "PCB", "Switches", "Case", "Cable"]
COLORS = {
    "Keys":     "#F54927", 
    "PCB":      "#F5D627", 
    "Switches": "#2AF527", 
    "Case":     "#27E7F5", 
    "Cable":    "#CF27F5",
    "Keyboard": "#8A2BE2",
}

X_MACHINE, X_QC, X_BIN        = 1.5, 3.5, 5.5
X_ASSEMBLY, X_FINAL_QC        = 8.0, 10.0
X_PACKAGING, X_SHIPPED        = 12.0, 14.0
LANE_Y = {  "Cable": 10,
            "Case": 8, 
            "Switches": 6, 
            "Keys": 4, 
            "PCB": 2,
            }
KEYBOARD_Y  = 5.0
SPEED  = 0.25   
TOTAL_FRAMES = 300

#Figure
fig, ax = plt.subplots(figsize=(12, 5.5), dpi=80)
ax.set_xlim(0, 15.5)
ax.set_ylim(-1, 13)
ax.set_aspect("equal")
ax.axis("off")
fig.patch.set_facecolor("#f7f7fc")

ax.text(7.75, 13, "Keyboard Production Line",
        ha="center", fontsize=18, weight="bold", color="#222")

def draw_station(x, y, w, h, label, color):
    box = FancyBboxPatch(
        (x - w / 2, y - h / 2), w, h,
        boxstyle="round, pad=0.05",
        facecolor=color, edgecolor="#333", linewidth=1.2, zorder=2
    )
    ax.add_patch(box)
    ax.text(x,y, label, ha="center", va="center",
            fontsize=8.5, weight="bold", zorder=3)
    
for ct in PART_TYPES:
    y = LANE_Y[ct]
    draw_station(X_MACHINE, y, 1.3, 0.9, f"Make\n{ct}", "#fff3cd")
    draw_station(X_QC,    y, 1.0, 0.9, "QC",          "#cce5ff")
    draw_station(X_BIN,   y, 1.0, 0.9, "Bin",         "#fffacd")
    ax.plot([X_MACHINE + 0.65, X_BIN - 0.5], [y, y],
            color="#bbb", linewidth=1, zorder=1)
    ax.plot([X_BIN + 0.5, X_ASSEMBLY - 0.9], [y, KEYBOARD_Y],
            color="#bbb", linewidth=1, zorder=1)

# Downstream
draw_station(X_ASSEMBLY,   KEYBOARD_Y, 1.8, 5.0, "Assembly", "#ffe4e1")
draw_station(X_FINAL_QC,   KEYBOARD_Y, 1.2, 0.9, "Final\nQC", "#cce5ff")
draw_station(X_PACKAGING,  KEYBOARD_Y, 1.2, 0.9, "Pack",     "#d4edda")
draw_station(X_SHIPPED,    KEYBOARD_Y, 1.5, 6.0, "Shipped",  "#e8f5e9")

ax.plot([X_ASSEMBLY + 0.9, X_FINAL_QC - 0.6], [KEYBOARD_Y, KEYBOARD_Y],
        color="#bbb", linewidth=1, zorder=1)
ax.plot([X_FINAL_QC + 0.6, X_PACKAGING - 0.6], [KEYBOARD_Y, KEYBOARD_Y],
        color="#bbb", linewidth=1, zorder=1)
ax.plot([X_PACKAGING + 0.6, X_SHIPPED - 0.75], [KEYBOARD_Y, KEYBOARD_Y],
        color="#bbb", linewidth=1, zorder=1)

# Live text overlays
counter_text = ax.text(7.75, -0.55, "", ha="center", fontsize=11, weight="bold")
bin_labels   = {ct: ax.text(X_BIN, LANE_Y[ct] - 0.6, "",
                            ha="center", fontsize=8, weight="bold")
                for ct in PART_TYPES}

items: list[dict] = []                            # things currently moving
bins  = {ct: 0 for ct in PART_TYPES}         # parts queued for assembly
spawn_timers = {ct: random.randint(0, 15) for ct in PART_TYPES}
arrivals_at_assembly = 0
counters = {
    "made":     {ct: 0 for ct in PART_TYPES},
    "rejected": 0,
    "shipped":  0,
}

frame_artists: list = []
shipped_dots: list  = []

def step_parts(to_remove):
    global arrivals_at_assembly
    for it in items:
        if it["kind"] != "component":
            continue
        stage = it["stage"]
        if stage == "to_qc":
            it["x"] += SPEED
            if it["x"] >= X_QC:
                it["stage"] = "falling" if it["defective"] else "to_bin"
        elif stage == "to_bin":
            it["x"] += SPEED
            if it["x"] >= X_BIN:
                bins[it["type"]] += 1
                to_remove.append(it)
        elif stage == "falling":
            it["y"] -= SPEED * 1.4
            if it["y"] < -0.5:
                counters["rejected"] += 1
                to_remove.append(it)
        elif stage == "to_assembly":
            tx, ty = X_ASSEMBLY - 0.5, KEYBOARD_Y
            dx, dy = tx - it["x"], ty - it["y"]
            dist = (dx * dx + dy * dy) ** 0.5
            if dist < SPEED:
                arrivals_at_assembly += 1
                to_remove.append(it)
            else:
                it["x"] += SPEED * dx / dist
                it["y"] += SPEED * dy / dist

def step_keyboards(to_remove):
    next_stage = {
        "to_final_qc":  ("to_packaging", X_FINAL_QC),
        "to_packaging": ("to_shipped",   X_PACKAGING),
        "to_shipped":   ("done",         X_SHIPPED),
    }
    for it in items:
        if it["kind"] != "Keyboard":
            continue
        stage = it["stage"]
        nxt, target = next_stage[stage]
        it["x"] += SPEED
        if it["x"] >= target:
            if stage == "to_final_qc" and it.get("defective"):
                counters["rejected"] += 1
                to_remove.append(it)
            elif nxt == "done":
                counters["shipped"] += 1
                idx = counters["shipped"] - 1
                col, row = idx % 4, idx // 4
                sx = X_SHIPPED - 0.55 + col * 0.32
                sy = KEYBOARD_Y - 2.25 + row * 0.45
                dot = Circle((sx, sy), 0.12,
                             facecolor=COLORS["Keyboard"], edgecolor="#333", zorder=4)
                ax.add_patch(dot)
                shipped_dots.append(dot)
                to_remove.append(it)
            else:
                it["stage"] = nxt


def maybe_spawn_parts():
    for ct in PART_TYPES:
        spawn_timers[ct] -= 1
        if spawn_timers[ct] <= 0:
            counters["made"][ct] += 1
            items.append({
                "type": ct, "kind": "component",
                "x": X_MACHINE, "y": LANE_Y[ct],
                "defective": random.random() < 0.05,
                "stage": "to_qc",
            })
            spawn_timers[ct] = random.randint(22, 38)


def maybe_dispatch_assembly(frame):
    """If every bin has stock, send one of each toward Assembly."""
    in_flight = sum(1 for i in items
                    if i["kind"] == "component" and i["stage"] == "to_assembly")
    ready = all(bins[ct] >= 1 for ct in PART_TYPES)
    if in_flight == 0 and ready and frame % 12 == 0:
        for ct in PART_TYPES:
            bins[ct] -= 1
            items.append({
                "type": ct, "kind": "component",
                "x": X_BIN, "y": LANE_Y[ct],
                "defective": False,
                "stage": "to_assembly",
            })


def maybe_emit_keyboard():
    global arrivals_at_assembly
    if arrivals_at_assembly >= 4:
        arrivals_at_assembly -= 4
        items.append({
            "type": "Keyboard", "kind": "Keyboard",
            "x": X_ASSEMBLY + 0.5, "y": KEYBOARD_Y,
            "defective": random.random() < 0.02,
            "stage": "to_final_qc",
        })


def render_dynamic():
    for it in items:
        radius = 0.22 if it["kind"] == "Keyboard" else 0.17
        c = Circle((it["x"], it["y"]), radius,
                   facecolor=COLORS[it["type"]],
                   edgecolor="#222", linewidth=1, zorder=5)
        ax.add_patch(c)
        frame_artists.append(c)

    for ct in PART_TYPES:
        for i in range(min(bins[ct], 4)):
            cx = X_BIN - 0.25 + (i % 2) * 0.25
            cy = LANE_Y[ct] - 0.2 + (i // 2) * 0.25
            d = Circle((cx, cy), 0.09,
                       facecolor=COLORS[ct], edgecolor="#333", zorder=3)
            ax.add_patch(d)
            frame_artists.append(d)
        bin_labels[ct].set_text(f"x{bins[ct]}" if bins[ct] else "")


def update(frame):
    for a in frame_artists:
        a.remove()
    frame_artists.clear()

    maybe_spawn_parts()
    to_remove: list = []
    step_parts(to_remove)
    step_keyboards(to_remove)
    for it in to_remove:
        if it in items:
            items.remove(it)

    maybe_dispatch_assembly(frame)
    maybe_emit_keyboard()
    render_dynamic()

    m = counters["made"]
    counter_text.set_text(
        f"Made: Keys {m['Keys']}   Switches {m['Switches']}   "
        f"Cases {m['Case']}   PCBs {m['PCB']}   Cables {m['Cable']}     "
        f"Rejected: {counters['rejected']}        Shipped: {counters['shipped']}"
    )
    return [counter_text] + list(bin_labels.values()) + frame_artists + shipped_dots

ani = FuncAnimation(fig, update, frames=TOTAL_FRAMES, interval=50, blit=False)

if __name__=="__main__":
    out = "Keyboard_Production_Line.gif"
    ani.save(out, writer=PillowWriter(fps=20))
    print(f"Saved animation to {out}")