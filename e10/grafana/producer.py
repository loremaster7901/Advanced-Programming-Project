"""
producer.py - Simulates PCB pick-and-place accuracy on a keyboard production line.

The pick-and-place machine places switches onto PCBs. Over time, mechanical
wear causes the alignment error to drift upward, increasing the defect rate.
Maintenance resets the error back to baseline. If the error exceeds a critical
threshold, a fault is declared and production halts.

Run InfluxDB + Grafana first:
    docker compose up -d

Install the client once:
    pip install influxdb-client

Then start the producer:
    python producer.py

Open Grafana at http://localhost:3000 (admin/admin) to see the dashboard.
"""

import random
import time
from datetime import datetime, timezone

from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS

# --- Connection settings (match docker-compose.yml) -----------------------

URL    = "http://localhost:8086"
TOKEN  = "my-super-secret-token"
ORG    = "lecture"
BUCKET = "factory"
LINE   = "A"

# --- Pick-and-place accuracy parameters -----------------------------------

ALIGNMENT_ERROR_INITIAL  = 0.02   # mm  — baseline error on a fresh/maintained machine
ALIGNMENT_ERROR_CRITICAL = 0.20   # mm  — above this, declare a critical fault
WEAR_RATE_MAX            = 0.001  # mm/s — maximum wear increment per second

# Defect probability model:  P(defect) = BASE_DEFECT_PROB + alignment_error * DEFECT_FACTOR
# At baseline (0.02 mm):  P = 0.01 + 0.02 * 0.5 = 0.02  (2 %)
# At critical  (0.20 mm):  P = 0.01 + 0.20 * 0.5 = 0.11  (11 %)
BASE_DEFECT_PROB = 0.01
DEFECT_FACTOR    = 0.50

# Maintenance: triggered automatically once the error exceeds the critical
# threshold. Takes MAINTENANCE_TICKS seconds, during which the machine is down.
MAINTENANCE_TICKS = 30   # seconds of downtime per maintenance cycle

# Machine states
STATES        = ["Productive", "Standby", "Unscheduled Downtime"]
STATE_WEIGHTS = [0.85, 0.10, 0.05]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def next_state(current: str) -> str:
    """Sticky random state transition — 92 % chance of staying in current state."""
    if random.random() < 0.92:
        return current
    return random.choices(STATES, weights=STATE_WEIGHTS)[0]


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main() -> None:
    print(f"Sending data to {URL} (bucket={BUCKET}, line={LINE}). Ctrl+C to stop.")
    client    = InfluxDBClient(url=URL, token=TOKEN, org=ORG)
    write_api = client.write_api(write_options=SYNCHRONOUS)

    t                  = 0
    parts_total        = 0
    defects_total      = 0
    state              = "Productive"
    alignment_error    = ALIGNMENT_ERROR_INITIAL
    maintenance_remaining = 0   # ticks left in current maintenance window

    try:
        while True:

            # ── Maintenance / fault handling ──────────────────────────
            if maintenance_remaining > 0:
                # Machine is under maintenance — count down, no production
                maintenance_remaining -= 1
                effective_state = "Maintenance"
                fault           = False
                parts_this_tick = 0
                defects_this_tick = 0

                if maintenance_remaining == 0:
                    # Reset alignment error on completion
                    alignment_error = ALIGNMENT_ERROR_INITIAL
                    print(f"t={t:5d}  Maintenance complete — alignment reset to "
                          f"{alignment_error:.4f} mm")

            elif alignment_error >= ALIGNMENT_ERROR_CRITICAL:
                # Critical fault: trigger maintenance
                fault                 = True
                effective_state       = "Fault"
                maintenance_remaining = MAINTENANCE_TICKS
                parts_this_tick       = 0
                defects_this_tick     = 0
                print(f"t={t:5d}  CRITICAL FAULT — alignment error "
                      f"{alignment_error:.4f} mm >= {ALIGNMENT_ERROR_CRITICAL} mm. "
                      f"Maintenance started.")

            else:
                # ── Normal operation ──────────────────────────────────
                fault = False
                state = next_state(state)
                effective_state = state

                # Wear accumulates every tick regardless of machine state
                alignment_error += random.uniform(0, WEAR_RATE_MAX)

                # Parts and defects only produced when Productive
                defect_prob       = BASE_DEFECT_PROB + alignment_error * DEFECT_FACTOR
                parts_this_tick   = 0
                defects_this_tick = 0

                if state == "Productive":
                    # Simulate 0 or 1 part per second (60 % production rate)
                    if random.random() < 0.60:
                        parts_this_tick = 1
                        parts_total    += 1
                        if random.random() < defect_prob:
                            defects_this_tick = 1
                            defects_total    += 1

            # ── Compute rolling reject rate (defects / parts, avoid /0) ──
            reject_rate = (defects_total / parts_total * 100.0
                           if parts_total > 0 else 0.0)

            # ── Write to InfluxDB ─────────────────────────────────────
            point = (
                Point("pcb_placement")
                .tag("line", LINE)
                .field("alignment_error_mm", float(alignment_error))
                .field("health_pct", float(
                    max(0.0, 100.0 * (1 - alignment_error / ALIGNMENT_ERROR_CRITICAL))))
                .field("reject_rate_pct",    float(reject_rate))
                .field("parts_total",        int(parts_total))
                .field("defects_total",      int(defects_total))
                .field("parts_this_tick",    int(parts_this_tick))
                .field("defects_this_tick",  int(defects_this_tick))
                .field("fault",              int(fault))
                .field("state",              effective_state)
                .field("maintenance_remaining", int(maintenance_remaining))
                .time(datetime.now(timezone.utc))
            )
            write_api.write(bucket=BUCKET, record=point)

            # ── Console status ────────────────────────────────────────
            status = ("FAULT" if fault
                      else "MAINT" if maintenance_remaining > 0
                      else "OK   ")
            print(
                f"t={t:5d}  align={alignment_error:.4f}mm"
                f"  health={max(0.0, 100*(1-alignment_error/ALIGNMENT_ERROR_CRITICAL)):.1f}%"
                f"  reject_rate={reject_rate:.1f}%"
                f"  parts={parts_total:4d}  defects={defects_total:3d}"
                f"  [{status}]  state={effective_state}"
            )

            t += 1
            time.sleep(1)

    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        client.close()


if __name__ == "__main__":
    main()