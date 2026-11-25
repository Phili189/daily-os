#!/usr/bin/env python3
"""
Unified Persistent State Store for Phil's Daily OS (Training + Study + Kopf frei + Blood Pressure).
Persists to `data/user_state.json` with conflict-free idempotent merging across:
- iPhone PWA offline localStorage
- Local Windows PC server (`localhost:8315`)
- GitHub Two-Way Sync (`data/user_state.json` via GitHub API & GitHub Actions)

Also keeps `blood_pressure.json` (via `bp_store.py`) bidirectionally synchronized for full backwards compatibility.
"""

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import bp_store

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATE_FILE = DATA_DIR / "user_state.json"

VALID_KNEE_MODES = {"bike", "reintro", "run"}
VALID_DUMP_STATUS = {"open", "parked", "done"}
VALID_DUMP_CATS = {"Gedanke", "Uni", "Orga", "Training", "Später"}


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_epoch(ts: Any) -> float:
    """Parse ISO-8601 timestamp (Z, +00:00, or local offset) to UTC epoch seconds; -1.0 if empty/invalid."""
    s = str(ts or "").strip()
    if not s:
        return -1.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except Exception:
        return -1.0


def _ts_ge(a: Any, b: Any) -> bool:
    """True if timestamp `a` is greater than or equal to timestamp `b` in real UTC time."""
    ea, eb = _ts_epoch(a), _ts_epoch(b)
    if ea >= 0.0 and eb >= 0.0:
        return ea >= eb
    if ea >= 0.0 and eb < 0.0:
        return True
    if ea < 0.0 and eb >= 0.0:
        return False
    return str(a or "") >= str(b or "")


def default_state() -> Dict[str, Any]:
    bp = bp_store.load_bp_store()
    return {
        "schema_version": 2,
        "updated_at": _now_iso(),
        "settings": {
            "knee_mode": "bike",
            "vdot_override": None,
            "theme": "light",
            "updated_at": "",
        },
        "blood_pressure": {
            "entries": bp.get("entries", []),
            "deleted_ids": bp.get("deleted_ids", []),
        },
        "brain_dump": {
            "items": [],
            "deleted_ids": [],
        },
        "training_done": {},
        "training_done_ts": {},
        "study_checks": {},
        "study_checks_ts": {},
        "study_steps": {},
        "study_steps_ts": {},
        "subject_checks": {},
        "subject_checks_ts": {},
        "local_calendar_events": [],
        "local_calendar_deleted_ids": [],
    }


def _clean_brain_item(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    item_id = str(raw.get("id") or "").strip()
    if not item_id:
        return None
    cat = str(raw.get("category") or "Gedanke").strip()
    if cat not in VALID_DUMP_CATS:
        cat = "Gedanke"
    status = str(raw.get("status") or "open").strip()
    if status not in VALID_DUMP_STATUS:
        status = "open"
    created_at = str(raw.get("created_at") or _now_iso())[:32]
    updated_at = str(raw.get("updated_at") or created_at)[:32]
    return {
        "id": item_id[:64],
        "text": text[:500],
        "category": cat,
        "status": status,
        "created_at": created_at,
        "updated_at": updated_at,
    }


def _clean_hhmm(raw: Any, default: str) -> str:
    s = str(raw or default).strip()[:5]
    parts = s.split(":")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    return default


def _clean_cal_event(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    ev_id = str(raw.get("id") or "").strip()
    title = str(raw.get("title") or "").strip()
    date_s = str(raw.get("date") or "").strip()[:10]
    if not ev_id or not title or len(date_s) != 10:
        return None
    try:
        datetime.date.fromisoformat(date_s)
    except Exception:
        return None
    all_day = bool(raw.get("all_day", False))
    start_s = _clean_hhmm(raw.get("start"), "09:00")
    end_s = _clean_hhmm(raw.get("end"), "10:00")
    if not all_day:
        sm = int(start_s[:2]) * 60 + int(start_s[3:5])
        em = int(end_s[:2]) * 60 + int(end_s[3:5])
        if em <= sm:
            em = min(23 * 60 + 59, sm + 60)
            end_s = f"{em // 60:02d}:{em % 60:02d}"
    updated_at = str(raw.get("updated_at") or _now_iso())[:32]
    return {
        "id": ev_id[:80],
        "title": title[:160],
        "date": date_s,
        "start": start_s,
        "end": end_s,
        "all_day": all_day,
        "source": str(raw.get("source") or "manual")[:24],
        "updated_at": updated_at,
    }


def _merge_bool_map(
    base_map: Dict[str, Any],
    base_ts: Dict[str, Any],
    inc_map: Dict[str, Any],
    inc_ts: Dict[str, Any],
) -> tuple[Dict[str, bool], Dict[str, str]]:
    out_map: Dict[str, bool] = {}
    out_ts: Dict[str, str] = {}
    all_keys = set(base_map.keys()) | set(inc_map.keys())
    for k in all_keys:
        ks = str(k)
        in_base = ks in base_map
        in_inc = ks in inc_map
        t_base = str(base_ts.get(ks) or "")
        t_inc = str(inc_ts.get(ks) or "")
        if in_base and not in_inc:
            out_map[ks] = bool(base_map[ks])
            if t_base:
                out_ts[ks] = t_base
        elif in_inc and not in_base:
            out_map[ks] = bool(inc_map[ks])
            if t_inc:
                out_ts[ks] = t_inc
        else:
            # Both present: higher real UTC timestamp wins; fallback to incoming if equal or both unstamped
            if _ts_ge(t_inc, t_base):
                out_map[ks] = bool(inc_map[ks])
                if t_inc or t_base:
                    out_ts[ks] = t_inc or t_base
            else:
                out_map[ks] = bool(base_map[ks])
                out_ts[ks] = t_base
    return out_map, out_ts


def load_state() -> Dict[str, Any]:
    base = default_state()
    if STATE_FILE.exists():
        try:
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                base = merge_states(base, raw, persist=False)
        except Exception:
            pass
    # Always ensure blood_pressure includes any direct writes to blood_pressure.json
    bp_disk = bp_store.load_bp_store()
    if bp_disk.get("entries") or bp_disk.get("deleted_ids"):
        base = merge_states(
            base,
            {"blood_pressure": bp_disk},
            persist=False,
        )
    return base


def merge_states(
    current: Dict[str, Any],
    incoming: Optional[Dict[str, Any]],
    persist: bool = True,
) -> Dict[str, Any]:
    inc = incoming if isinstance(incoming, dict) else {}
    cur = current if isinstance(current, dict) else default_state()

    # 1. Settings (LWW by real UTC updated_at; NEVER fabricate a timestamp when unstamped!)
    cur_set = cur.get("settings") if isinstance(cur.get("settings"), dict) else {}
    inc_set = inc.get("settings") if isinstance(inc.get("settings"), dict) else {}
    cur_set_ts = str(cur_set.get("updated_at") or "")
    inc_set_ts = str(inc_set.get("updated_at") or "")
    merged_settings = dict(cur_set)
    cur_ep = _ts_epoch(cur_set_ts)
    inc_ep = _ts_epoch(inc_set_ts)
    if inc_set and (inc_ep >= cur_ep):
        if inc_set.get("knee_mode") in VALID_KNEE_MODES:
            merged_settings["knee_mode"] = inc_set["knee_mode"]
        if "vdot_override" in inc_set:
            v = inc_set.get("vdot_override")
            merged_settings["vdot_override"] = v if (v is None or v in {"A", "B", "C", "D", "E", "F", "G", "J"}) else merged_settings.get("vdot_override")
        if inc_set.get("theme") in {"light", "dark"}:
            merged_settings["theme"] = inc_set["theme"]
        merged_settings["updated_at"] = inc_set_ts if inc_ep >= 0.0 else (cur_set_ts if cur_ep >= 0.0 else "")
    merged_settings.setdefault("knee_mode", "bike")
    merged_settings.setdefault("vdot_override", None)
    merged_settings.setdefault("theme", "light")
    merged_settings.setdefault("updated_at", "")

    # 2. Blood Pressure (idempotent merge + tombstone deletion)
    cur_bp = cur.get("blood_pressure") if isinstance(cur.get("blood_pressure"), dict) else {}
    inc_bp = inc.get("blood_pressure") if isinstance(inc.get("blood_pressure"), dict) else {}
    bp_del = set(str(x) for x in (cur_bp.get("deleted_ids") or []) if x)
    bp_del.update(str(x) for x in (inc_bp.get("deleted_ids") or []) if x)
    bp_by_id: Dict[str, Dict[str, Any]] = {}
    for raw_e in (cur_bp.get("entries") or []) + (inc_bp.get("entries") or []):
        c = bp_store._clean_entry(raw_e) if isinstance(raw_e, dict) else None
        if c and c["id"] not in bp_del:
            bp_by_id[c["id"]] = c
    bp_entries = sorted(bp_by_id.values(), key=lambda x: (x["date"], x["time"], x["id"]), reverse=True)
    bp_del_list = sorted(bp_del)[-500:]

    # 3. Brain Dump ("Kopf frei") (LWW per item id + tombstone deletion)
    cur_bd = cur.get("brain_dump") if isinstance(cur.get("brain_dump"), dict) else {}
    inc_bd = inc.get("brain_dump") if isinstance(inc.get("brain_dump"), dict) else {}
    bd_del = set(str(x) for x in (cur_bd.get("deleted_ids") or []) if x)
    bd_del.update(str(x) for x in (inc_bd.get("deleted_ids") or []) if x)
    bd_by_id: Dict[str, Dict[str, Any]] = {}
    for raw_it in (cur_bd.get("items") or []) + (inc_bd.get("items") or []):
        c = _clean_brain_item(raw_it)
        if not c or c["id"] in bd_del:
            continue
        prev = bd_by_id.get(c["id"])
        if not prev or _ts_ge(c["updated_at"], prev["updated_at"]):
            bd_by_id[c["id"]] = c
    bd_items = sorted(bd_by_id.values(), key=lambda x: (x["created_at"], x["id"]), reverse=True)[:300]
    bd_del_list = sorted(bd_del)[-500:]

    # 4. Boolean check maps (Training done, Study blocks, Study mini-steps, Subject topics)
    t_done, t_done_ts = _merge_bool_map(
        cur.get("training_done") or {}, cur.get("training_done_ts") or {},
        inc.get("training_done") or {}, inc.get("training_done_ts") or {},
    )
    s_chk, s_chk_ts = _merge_bool_map(
        cur.get("study_checks") or {}, cur.get("study_checks_ts") or {},
        inc.get("study_checks") or {}, inc.get("study_checks_ts") or {},
    )
    s_stp, s_stp_ts = _merge_bool_map(
        cur.get("study_steps") or {}, cur.get("study_steps_ts") or {},
        inc.get("study_steps") or {}, inc.get("study_steps_ts") or {},
    )
    sub_chk, sub_chk_ts = _merge_bool_map(
        cur.get("subject_checks") or {}, cur.get("subject_checks_ts") or {},
        inc.get("subject_checks") or {}, inc.get("subject_checks_ts") or {},
    )

    # 5. Local manual calendar events
    cal_del = set(str(x) for x in (cur.get("local_calendar_deleted_ids") or []) if x)
    cal_del.update(str(x) for x in (inc.get("local_calendar_deleted_ids") or []) if x)
    cal_by_id: Dict[str, Dict[str, Any]] = {}
    for raw_ev in (cur.get("local_calendar_events") or []) + (inc.get("local_calendar_events") or []):
        ce = _clean_cal_event(raw_ev)
        if not ce or ce["id"] in cal_del:
            continue
        prev = cal_by_id.get(ce["id"])
        if not prev or _ts_ge(ce["updated_at"], prev["updated_at"]):
            cal_by_id[ce["id"]] = ce
    cal_events = sorted(cal_by_id.values(), key=lambda x: (x["date"], x["start"], x["id"]))[:200]
    cal_del_list = sorted(cal_del)[-500:]

    merged = {
        "schema_version": 2,
        "updated_at": _now_iso(),
        "settings": merged_settings,
        "blood_pressure": {
            "entries": bp_entries[:120],
            "deleted_ids": bp_del_list,
        },
        "brain_dump": {
            "items": bd_items,
            "deleted_ids": bd_del_list,
        },
        "training_done": t_done,
        "training_done_ts": t_done_ts,
        "study_checks": s_chk,
        "study_checks_ts": s_chk_ts,
        "study_steps": s_stp,
        "study_steps_ts": s_stp_ts,
        "subject_checks": sub_chk,
        "subject_checks_ts": sub_chk_ts,
        "local_calendar_events": cal_events,
        "local_calendar_deleted_ids": cal_del_list,
    }

    if persist:
        save_state(merged)
    return merged


def save_state(state: Dict[str, Any]) -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    # Sync BP back to legacy blood_pressure.json so existing MCP/bp_store callers always stay in sync
    bp = state.get("blood_pressure") or {}
    bp_store.merge_bp_entries(bp.get("entries") or [], bp.get("deleted_ids") or [])
    return state


def sync_incoming_state(incoming: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cur = load_state()
    return merge_states(cur, incoming, persist=True)
