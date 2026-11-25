#!/usr/bin/env python3
"""
Persistent Blood Pressure Store & Coach Evaluator for Sub-3:15 Marathon OS.
Stores blood pressure logs locally in `blood_pressure.json` with idempotent offline-queue merging
so readings logged on the smartphone (even outdoors/offline) automatically sync once on home Wi-Fi.
"""

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent
BP_FILE = BASE_DIR / "blood_pressure.json"


def load_bp_store() -> Dict[str, Any]:
    if BP_FILE.exists():
        try:
            data = json.loads(BP_FILE.read_text(encoding="utf-8"))
            entries = data.get("entries") if isinstance(data.get("entries"), list) else []
            deleted_ids = data.get("deleted_ids") if isinstance(data.get("deleted_ids"), list) else []
            if entries or deleted_ids:
                return {"entries": entries, "deleted_ids": deleted_ids}
        except Exception:
            pass
    # Cloud / GitHub Actions fallback: blood_pressure.json is not published,
    # whereas data/user_state.json holds the synced blood_pressure store!
    state_file = BP_FILE.parent / "data" / "user_state.json"
    if state_file.exists():
        try:
            st = json.loads(state_file.read_text(encoding="utf-8"))
            bp = st.get("blood_pressure") if isinstance(st.get("blood_pressure"), dict) else {}
            entries = bp.get("entries") if isinstance(bp.get("entries"), list) else []
            deleted_ids = bp.get("deleted_ids") if isinstance(bp.get("deleted_ids"), list) else []
            if entries or deleted_ids:
                return {"entries": entries, "deleted_ids": deleted_ids}
        except Exception:
            pass
    return {"entries": [], "deleted_ids": []}


def _clean_entry(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        sys_v = int(round(float(raw.get("sys", 0))))
        dia_v = int(round(float(raw.get("dia", 0))))
    except Exception:
        return None
    if not (70 <= sys_v <= 260 and 40 <= dia_v <= 160) or sys_v <= dia_v:
        return None
    pulse_v = None
    if raw.get("pulse") not in (None, "", 0, "0"):
        try:
            pv = int(round(float(raw["pulse"])))
            if 30 <= pv <= 220:
                pulse_v = pv
        except Exception:
            pulse_v = None

    date_s = str(raw.get("date") or datetime.date.today().isoformat())[:10]
    time_s = str(raw.get("time") or datetime.datetime.now().strftime("%H:%M"))[:5]
    eid = str(raw.get("id") or f"bp_{date_s}_{time_s}_{sys_v}_{dia_v}").strip()
    slot = str(raw.get("slot") or "Morgens").strip()[:24]
    note = str(raw.get("note") or "").strip()[:140]

    return {
        "id": eid,
        "date": date_s,
        "time": time_s,
        "sys": sys_v,
        "dia": dia_v,
        "pulse": pulse_v,
        "slot": slot,
        "note": note,
    }


def classify_bp(sys_v: int, dia_v: int) -> Dict[str, str]:
    if sys_v >= 180 or dia_v >= 110:
        return {
            "level": "stop",
            "label": "Trainingsstopp (≥ 180/110)",
            "advice": "Heute kein Sport – Ruhe halten, nach 15–30 Min nachmessen und ärztlich abklären.",
        }
    if sys_v >= 160 or dia_v >= 100:
        return {
            "level": "red",
            "label": "Deutlich erhöht (≥ 160/100)",
            "advice": "Kein Krafttraining & keine Intervalle – heute nur lockerer Spaziergang / Pause.",
        }
    if sys_v >= 140 or dia_v >= 90:
        return {
            "level": "yellow",
            "label": "Systolisch erhöht (140–159)",
            "advice": "BP-Schutz aktiv: im Gym 8–10 Wdh. @ RIR 2–3 ohne Pressatmung (Spanish Squat 3×20 s); Ausdauer rein Zone 2 (blutdrucksenkend).",
        }
    return {
        "level": "green",
        "label": "Normal / Zielbereich (< 140/90)",
        "advice": "Plan regulär – im Gym Pressatmung (Valsalva) vermeiden, bei Anstrengung ruhig ausatmen.",
    }


def summarize_bp(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    sorted_entries = sorted(entries, key=lambda x: (x.get("date", ""), x.get("time", ""), x.get("id", "")), reverse=True)
    today_iso = datetime.date.today().isoformat()
    cutoff_7d = (datetime.date.today() - datetime.timedelta(days=6)).isoformat()

    latest = sorted_entries[0] if sorted_entries else None
    today_entries = [e for e in sorted_entries if e.get("date") == today_iso]
    today_latest = today_entries[0] if today_entries else None
    recent_7d = [e for e in sorted_entries if e.get("date", "") >= cutoff_7d]

    avg_7d = None
    if recent_7d:
        avg_sys = round(sum(e["sys"] for e in recent_7d) / len(recent_7d), 1)
        avg_dia = round(sum(e["dia"] for e in recent_7d) / len(recent_7d), 1)
        avg_7d = {
            "count": len(recent_7d),
            "sys": avg_sys,
            "dia": avg_dia,
            "pulse_pressure": round(avg_sys - avg_dia, 1),
        }

    active_ref = today_latest
    status = classify_bp(active_ref["sys"], active_ref["dia"]) if active_ref else {
        "level": "none",
        "label": "Heute noch nicht gemessen",
        "advice": "Nach 5 Min Ruhe den Durchschnitt (2./3. Messung) eintragen – Plan reagiert sofort auch offline.",
    }

    return {
        "updated": datetime.datetime.now().strftime("%d.%m.%Y %H:%M Uhr"),
        "count_total": len(sorted_entries),
        "latest": latest,
        "today_latest": today_latest,
        "avg_7d": avg_7d,
        "status": status,
        "entries": sorted_entries[:60],
    }


def merge_bp_entries(
    incoming_entries: Optional[List[Dict[str, Any]]] = None,
    deleted_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    store = load_bp_store()
    del_set = set(store.get("deleted_ids", []))
    for did in (deleted_ids or []):
        if did:
            del_set.add(str(did))

    by_id: Dict[str, Dict[str, Any]] = {}
    for raw in store.get("entries", []):
        c = _clean_entry(raw)
        if c and c["id"] not in del_set:
            by_id[c["id"]] = c

    for raw in (incoming_entries or []):
        c = _clean_entry(raw)
        if c and c["id"] not in del_set:
            by_id[c["id"]] = c

    merged = sorted(by_id.values(), key=lambda x: (x["date"], x["time"], x["id"]), reverse=True)
    saved_payload = {
        "entries": merged,
        "deleted_ids": sorted(del_set)[-500:],
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    BP_FILE.write_text(json.dumps(saved_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return summarize_bp(merged)


def get_bp_summary() -> Dict[str, Any]:
    store = load_bp_store()
    return summarize_bp(store.get("entries", []))
