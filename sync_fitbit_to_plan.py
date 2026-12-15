#!/usr/bin/env python3
"""
Daily, On-Boot & 24/7 GitHub Actions Fitbit / Google Health v4 Sync & Automatic Plan Adapter.
1. Pulls the latest 7-14 days of recovery, weight, 24h calorie burn, nutrition/macros, and workouts.
2. Evaluates smart coaching rules (Resting HR delta >= +5 bpm x2, HRV drop > 18%, Sleep trend context, BP guard).
3. Writes `data/fitbit.json` (used by PWA on GitHub Pages & localhost) AND updates embedded fallback
   `LIVE_FITBIT` / `LIVE_BP_SERVER` inside `index.html` when running locally.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
FITBIT_JSON = DATA_DIR / "fitbit.json"
INDEX_HTML = BASE_DIR / "index.html"

sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "mcp"))

import fitbit_mcp_server as fitbit_mcp  # noqa: E402
import bp_store  # noqa: E402


def _replace_block(html: str, start_marker: str, end_marker: str, fallback_pattern: str, replacement: str) -> str:
    if start_marker in html and end_marker in html:
        pattern = re.escape(start_marker) + r".*?" + re.escape(end_marker)
        block = f"{start_marker}\n{replacement}\n{end_marker}"
        new_html, n = re.subn(pattern, lambda _m: block, html, count=1, flags=re.DOTALL)
        if n == 1:
            return new_html
    new_html, n = re.subn(fallback_pattern, lambda _m: replacement, html, count=1, flags=re.DOTALL)
    return new_html if n == 1 else html


def sync_bp_into_html() -> dict:
    """Writes the synced Blood Pressure entries into `LIVE_BP_SERVER` inside `index.html` (fast, zero API calls)."""
    summary = bp_store.get_bp_summary()
    if INDEX_HTML.exists():
        html = INDEX_HTML.read_text(encoding="utf-8")
        replacement = "let LIVE_BP_SERVER = " + json.dumps(summary.get("entries", []), ensure_ascii=False) + ";"
        new_html = _replace_block(
            html,
            "/* __LIVE_BP_START__ */",
            "/* __LIVE_BP_END__ */",
            r"let\s+LIVE_BP_SERVER\s*=\s*\[.*?\];",
            replacement,
        )
        if new_html != html:
            INDEX_HTML.write_text(new_html, encoding="utf-8")
    return summary


def run_sync(cloud_mode: bool = False) -> dict:
    raw = fitbit_mcp.fitbit_check_week(7)
    data = json.loads(raw)
    if data.get("connected") is False:
        return {"ok": False, "error": data}

    suffix = "24/7 Cloud-Sync (GitHub Actions)" if cloud_mode else "Automatisch synchronisiert"
    try:
        from zoneinfo import ZoneInfo
        now_local = datetime.datetime.now(ZoneInfo("Europe/Berlin"))
    except Exception:
        now_local = datetime.datetime.now()
    now_str = now_local.strftime(f"%d.%m.%Y %H:%M Uhr · {suffix}")
    rec_days = data.get("daily_recovery", [])
    rec_rev = list(reversed(rec_days))
    energy_rev = [
        x
        for x in reversed(data.get("daily_energy_and_nutrition", []))
        if (x.get("calories_burned_kcal") or 0) > 1200 or x.get("calories_intake_kcal")
    ]
    weights_rev = list(reversed(data.get("weight_logs", [])))
    workouts = data.get("recent_workouts", [])
    flags = data.get("coach_flags", [])
    bp_summary = data.get("blood_pressure") or bp_store.get_bp_summary()

    # Check if automatic intensity downgrade should trigger (Rule 3: RHR +5 bpm x2 or HRV drop > 18%)
    auto_easy = any(("WARNUNG" in fl or "HINWEIS HRV" in fl) for fl in flags)

    live_obj = {
        "connected": True,
        "updated": now_str,
        "coach_flags": flags,
        "auto_easy_override": auto_easy,
        "recovery": rec_rev[:7],
        "energy": energy_rev[:7],
        "weights": weights_rev[:7],
        "workouts": workouts[:14],
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FITBIT_JSON.write_text(json.dumps(live_obj, indent=2, ensure_ascii=False), encoding="utf-8")

    if not cloud_mode and INDEX_HTML.exists():
        html = INDEX_HTML.read_text(encoding="utf-8")
        fb_repl = "let LIVE_FITBIT = " + json.dumps(live_obj, ensure_ascii=False, indent=2) + ";"
        html = _replace_block(
            html,
            "/* __LIVE_FITBIT_START__ */",
            "/* __LIVE_FITBIT_END__ */",
            r"let\s+LIVE_FITBIT\s*=\s*\{.*?\};",
            fb_repl,
        )
        bp_repl = "let LIVE_BP_SERVER = " + json.dumps(bp_summary.get("entries", []), ensure_ascii=False) + ";"
        html = _replace_block(
            html,
            "/* __LIVE_BP_START__ */",
            "/* __LIVE_BP_END__ */",
            r"let\s+LIVE_BP_SERVER\s*=\s*\[.*?\];",
            bp_repl,
        )
        INDEX_HTML.write_text(html, encoding="utf-8")

    return {
        "ok": True,
        "updated_json": str(FITBIT_JSON),
        "updated_html": None if cloud_mode else str(INDEX_HTML),
        "timestamp": now_str,
        "auto_easy_override": auto_easy,
        "coach_flags": flags,
        "blood_pressure": bp_summary,
        "latest_recovery": rec_rev[:3],
        "latest_energy_and_nutrition": energy_rev[:3],
        "latest_weights": weights_rev[:4],
        "latest_workouts": workouts[:5],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Google Fitbit / Health v4 to Phil Daily OS")
    parser.add_argument("--cloud", action="store_true", help="GitHub Actions mode (writes data/fitbit.json only)")
    args = parser.parse_args()
    res = run_sync(cloud_mode=args.cloud)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
