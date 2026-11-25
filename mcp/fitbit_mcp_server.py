#!/usr/bin/env python3
"""
Google Fitbit & Google Health API v4 MCP Server for Antigravity (Sub-3:15 Marathon OS)
Reads and cleanly aggregates ALL 24/7 health, body, energy & nutrition telemetry via Google Health API v4:
- Recovery: Resting HR (bpm), Nightly HRV (avg ms & deep RMSSD ms), Sleep Duration & Stages (Deep/REM/Light)
- Body: Weight (kg) & 7-Day / Recent Average
- Energy Burn (24h): Total Daily Calories Burned (`total-calories:dailyRollUp`) & Daily Steps (`steps:dailyRollUp`)
- Nutrition Intake: Daily Calories Consumed (`kcal`), Protein (`g`), Carbs (`g`), Fat (`g`), Fiber (`g`) & Net Calorie Balance (`Intake - Burn`)
- Workouts: Spinning, Strength Training, Walking, Running (`duration_min`, `avg_hr_bpm`, `calories_kcal`, `distance_km`)
"""

import base64
import datetime
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        class FastMCP:  # Lightweight fallback for GitHub Actions / CLI without mcp SDK
            def __init__(self, _name: str):
                pass
            def tool(self):
                return lambda fn: fn
            def run(self):
                raise RuntimeError("mcp package is required to run as MCP server")

MCP_DIR = Path(__file__).resolve().parent
CRED_FILE = MCP_DIR / "fitbit_credentials.json"
TOKEN_FILE = MCP_DIR / "fitbit_tokens.json"

DEFAULT_REDIRECT_URI = "http://localhost:8315/"

GOOGLE_HEALTH_SCOPES = " ".join(
    [
        "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
        "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
        "https://www.googleapis.com/auth/googlehealth.sleep.readonly",
        "https://www.googleapis.com/auth/googlehealth.nutrition.readonly",
    ]
)

mcp = FastMCP("fitbit-connect-marathon-os")


def _load_app_creds() -> Dict[str, str]:
    cid = os.environ.get("FITBIT_CLIENT_ID", "").strip()
    csec = os.environ.get("FITBIT_CLIENT_SECRET", "").strip()
    ruri = os.environ.get("FITBIT_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()
    if cid and csec:
        return {"client_id": cid, "client_secret": csec, "redirect_uri": ruri}
    if CRED_FILE.exists():
        try:
            d = json.loads(CRED_FILE.read_text(encoding="utf-8"))
            return {
                "client_id": d.get("client_id", "").strip(),
                "client_secret": d.get("client_secret", "").strip(),
                "redirect_uri": d.get("redirect_uri", DEFAULT_REDIRECT_URI).strip() or DEFAULT_REDIRECT_URI,
            }
        except Exception:
            pass
    return {"client_id": "", "client_secret": "", "redirect_uri": DEFAULT_REDIRECT_URI}


def build_authorize_url(client_id: str, redirect_uri: str = DEFAULT_REDIRECT_URI) -> str:
    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": GOOGLE_HEALTH_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"


_MEM_TOKEN: Optional[Dict[str, Any]] = None


def _save_tokens(token_payload: Dict[str, Any], prev_refresh_token: str = "") -> Dict[str, Any]:
    global _MEM_TOKEN
    expires_in = int(token_payload.get("expires_in", 3600))
    refresh_tok = token_payload.get("refresh_token") or prev_refresh_token
    record = {
        "provider": "google_health_v4",
        "access_token": token_payload["access_token"],
        "refresh_token": refresh_tok,
        "scope": token_payload.get("scope", GOOGLE_HEALTH_SCOPES),
        "expires_at": int(time.time()) + expires_in,
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    _MEM_TOKEN = record
    if os.environ.get("GITHUB_ACTIONS") != "true" and os.environ.get("FITBIT_STATELESS") != "1":
        TOKEN_FILE.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def _token_request(
    form_data: Dict[str, str],
    creds: Dict[str, str],
    prev_refresh_token: str = "",
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    payload = dict(form_data)
    payload["client_id"] = creds["client_id"]
    payload["client_secret"] = creds["client_secret"]
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urllib.parse.urlencode(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return _save_tokens(data, prev_refresh_token), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')}"
    except Exception as e:
        return None, str(e)


def _get_valid_token() -> Tuple[Optional[str], str, str]:
    if _MEM_TOKEN and time.time() < _MEM_TOKEN.get("expires_at", 0) - 120:
        return _MEM_TOKEN.get("access_token"), "google_health_v4", "connected_mem"

    creds = _load_app_creds()
    if not creds["client_id"] or not creds["client_secret"]:
        return None, "google_health_v4", "missing_app_credentials"

    env_rt = os.environ.get("FITBIT_REFRESH_TOKEN", "").strip()
    if not TOKEN_FILE.exists():
        if env_rt:
            refreshed, err = _token_request(
                {"grant_type": "refresh_token", "refresh_token": env_rt},
                creds,
                prev_refresh_token=env_rt,
            )
            if refreshed:
                return refreshed["access_token"], "google_health_v4", "connected_env_refreshed"
            return None, "google_health_v4", f"env_refresh_failed: {err}"
        return None, "google_health_v4", "awaiting_oauth_authorization"

    try:
        tokens = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None, "google_health_v4", "corrupt_token_file"

    if time.time() < tokens.get("expires_at", 0) - 120:
        return tokens.get("access_token"), "google_health_v4", "connected"

    prev_rt = tokens.get("refresh_token", "") or env_rt
    refreshed, err = _token_request(
        {"grant_type": "refresh_token", "refresh_token": prev_rt},
        creds,
        prev_refresh_token=prev_rt,
    )
    if refreshed:
        return refreshed["access_token"], "google_health_v4", "connected_refreshed"
    return None, "google_health_v4", f"refresh_failed: {err}"


def _http_json(url: str, access_token: str, method: str = "GET", json_body: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    data_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    if data_bytes is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data_bytes, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')}"
    except Exception as e:
        return None, str(e)


def _fmt_date_obj(d_obj: Dict[str, Any]) -> str:
    return f"{int(d_obj['year']):04d}-{int(d_obj['month']):02d}-{int(d_obj['day']):02d}"


def _parse_iso_ts(ts: str) -> Optional[datetime.datetime]:
    if not ts:
        return None
    clean = ts.replace("Z", "+00:00")
    if "." in clean:
        head, tail = clean.split(".", 1)
        tz_idx = max(tail.find("+"), tail.find("-"))
        if tz_idx != -1:
            frac = tail[:tz_idx][:6]
            clean = f"{head}.{frac}{tail[tz_idx:]}"
    try:
        return datetime.datetime.fromisoformat(clean)
    except Exception:
        return None


def _reconcile(token: str, slug: str, page_size: int = 40) -> List[Dict[str, Any]]:
    res, _ = _http_json(
        f"https://health.googleapis.com/v4/users/me/dataTypes/{slug}/dataPoints:reconcile?pageSize={page_size}",
        token,
    )
    return (res or {}).get("dataPoints", [])


def _daily_rollup(token: str, slug: str, start_date: datetime.date, end_date: datetime.date) -> List[Dict[str, Any]]:
    end_excl = end_date + datetime.timedelta(days=1)
    body = {
        "windowSizeDays": 1,
        "range": {
            "start": {"date": {"year": start_date.year, "month": start_date.month, "day": start_date.day}},
            "end": {"date": {"year": end_excl.year, "month": end_excl.month, "day": end_excl.day}},
        },
    }
    res, _ = _http_json(
        f"https://health.googleapis.com/v4/users/me/dataTypes/{slug}/dataPoints:dailyRollUp",
        token,
        method="POST",
        json_body=body,
    )
    return (res or {}).get("rollupDataPoints", [])


@mcp.tool()
def fitbit_status() -> str:
    """Prüft den Verbindungsstatus des Google Fitbit / Google Health MCP-Servers."""
    token, provider, status = _get_valid_token()
    return json.dumps(
        {
            "connected": bool(token),
            "provider": provider,
            "status": status,
            "token_file": str(TOKEN_FILE),
        },
        indent=2,
        ensure_ascii=False,
    )


@mcp.tool()
def fitbit_configure_app(
    client_id: str,
    client_secret: str,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
) -> str:
    """Speichert OAuth 2.0 Client ID & Secret und erzeugt den Google Health Autorisierungslink."""
    CRED_FILE.parent.mkdir(parents=True, exist_ok=True)
    CRED_FILE.write_text(
        json.dumps(
            {
                "client_id": client_id.strip(),
                "client_secret": client_secret.strip(),
                "redirect_uri": redirect_uri.strip() or DEFAULT_REDIRECT_URI,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return json.dumps(
        {"success": True, "authorize_url": build_authorize_url(client_id.strip(), redirect_uri.strip() or DEFAULT_REDIRECT_URI)},
        indent=2,
        ensure_ascii=False,
    )


@mcp.tool()
def fitbit_exchange_code(code_or_redirect_url: str, redirect_uri_override: str = "") -> str:
    """Tauscht den OAuth-Code oder die Redirect-URL in dauerhafte Access- & Refresh-Tokens um."""
    creds = _load_app_creds()
    raw = code_or_redirect_url.strip()
    detected_uri = redirect_uri_override.strip()
    if "#" in raw:
        raw = raw.split("#", 1)[0]
    if "code=" in raw:
        parsed = urllib.parse.urlparse(raw)
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [""])[0].strip()
        if not detected_uri and parsed.scheme and parsed.netloc:
            detected_uri = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    else:
        code = raw

    uri_candidates = []
    for c in [detected_uri, "http://127.0.0.1:8315/api/fitbit/callback", creds["redirect_uri"], DEFAULT_REDIRECT_URI]:
        if c and c not in uri_candidates:
            uri_candidates.append(c)

    last_err = None
    saved = None
    for cand in uri_candidates:
        saved, err = _token_request({"grant_type": "authorization_code", "redirect_uri": cand, "code": code}, creds)
        if saved:
            break
        last_err = err
        if err and "redirect_uri_mismatch" not in err:
            break

    if not saved:
        return json.dumps({"success": False, "error": last_err}, indent=2, ensure_ascii=False)
    return json.dumps({"success": True, "message": "Google Fitbit / Google Health v4 dauerhaft verbunden!"}, indent=2, ensure_ascii=False)


@mcp.tool()
def fitbit_get_recovery(days: int = 7) -> str:
    """Holt kompakte tägliche Erholungswerte: Ruhepuls (bpm), Nacht-HRV (RMSSD ms) & Schlafdauer/Phasen."""
    days = max(1, min(30, int(days)))
    cutoff = (datetime.date.today() - datetime.timedelta(days=days - 1)).isoformat()
    token, _, status = _get_valid_token()
    if not token:
        return json.dumps({"connected": False, "status": status}, indent=2, ensure_ascii=False)

    by_day: Dict[str, Dict[str, Any]] = {}

    for pt in _reconcile(token, "daily-resting-heart-rate", page_size=days + 5):
        obj = pt.get("dailyRestingHeartRate") or {}
        if "date" in obj:
            dt = _fmt_date_obj(obj["date"])
            if dt >= cutoff:
                by_day.setdefault(dt, {"date": dt})["resting_hr_bpm"] = int(obj.get("beatsPerMinute", 0))

    for pt in _reconcile(token, "daily-heart-rate-variability", page_size=days + 5):
        obj = pt.get("dailyHeartRateVariability") or {}
        if "date" in obj:
            dt = _fmt_date_obj(obj["date"])
            if dt >= cutoff:
                e = by_day.setdefault(dt, {"date": dt})
                if obj.get("averageHeartRateVariabilityMilliseconds") is not None:
                    e["hrv_avg_ms"] = round(float(obj["averageHeartRateVariabilityMilliseconds"]), 1)
                if obj.get("deepSleepRootMeanSquareOfSuccessiveDifferencesMilliseconds") is not None:
                    e["hrv_deep_rmssd_ms"] = round(float(obj["deepSleepRootMeanSquareOfSuccessiveDifferencesMilliseconds"]), 1)
                if obj.get("nonRemHeartRateBeatsPerMinute") is not None:
                    e["sleep_non_rem_hr_bpm"] = int(obj["nonRemHeartRateBeatsPerMinute"])

    for pt in _reconcile(token, "sleep", page_size=days * 2 + 4):
        sl = pt.get("sleep") or {}
        iv = sl.get("interval") or {}
        t_start = _parse_iso_ts(iv.get("startTime", ""))
        t_end = _parse_iso_ts(iv.get("endTime", ""))
        if not t_start or not t_end:
            continue
        offset_s = int(str(iv.get("endUtcOffset", "3600s")).rstrip("s") or 3600)
        wake_local = t_end + datetime.timedelta(seconds=offset_s)
        dt = wake_local.date().isoformat()
        if dt < cutoff:
            continue
        dur_min = (t_end - t_start).total_seconds() / 60.0
        # Ignore short naps (< 3h) if main sleep is already recorded, or sum sleep minutes
        e = by_day.setdefault(dt, {"date": dt})
        stage_mins = {"DEEP": 0.0, "REM": 0.0, "LIGHT": 0.0, "AWAKE": 0.0}
        for st in sl.get("stages", []):
            s0 = _parse_iso_ts(st.get("startTime", ""))
            s1 = _parse_iso_ts(st.get("endTime", ""))
            stype = st.get("type", "")
            if s0 and s1 and stype in stage_mins:
                stage_mins[stype] += (s1 - s0).total_seconds() / 60.0
        asleep_min = stage_mins["DEEP"] + stage_mins["REM"] + stage_mins["LIGHT"]
        if asleep_min == 0:
            asleep_min = dur_min
        if dur_min >= 180 or "sleep_hours" not in e:
            e["sleep_hours"] = round(e.get("sleep_hours", 0.0) + asleep_min / 60.0, 2)
            e["deep_min"] = round(e.get("deep_min", 0) + stage_mins["DEEP"])
            e["rem_min"] = round(e.get("rem_min", 0) + stage_mins["REM"])
            e["awake_min"] = round(e.get("awake_min", 0) + stage_mins["AWAKE"])

    return json.dumps(
        {"daily_recovery": [by_day[k] for k in sorted(by_day.keys())]},
        indent=2,
        ensure_ascii=False,
    )


@mcp.tool()
def fitbit_get_activities_and_weight(days: int = 14) -> str:
    """Holt Gewicht, 24h-Kalorienverbrauch, gegessene Kalorien & Makros (KH/Protein/Fett), Schritte und Workouts."""
    days = max(1, min(30, int(days)))
    end_d = datetime.date.today()
    start_d = end_d - datetime.timedelta(days=days - 1)
    cutoff = start_d.isoformat()

    token, _, status = _get_valid_token()
    if not token:
        return json.dumps({"connected": False, "status": status}, indent=2, ensure_ascii=False)

    energy_by_day: Dict[str, Dict[str, Any]] = {}

    # 1. 24h Total Calories Burned & Steps via dailyRollUp
    for rp in _daily_rollup(token, "total-calories", start_d, end_d):
        c_date = (rp.get("civilStartTime") or {}).get("date")
        kcal = (rp.get("totalCalories") or {}).get("kcalSum")
        if c_date and kcal is not None:
            dt = _fmt_date_obj(c_date)
            energy_by_day.setdefault(dt, {"date": dt})["calories_burned_kcal"] = round(float(kcal))

    for rp in _daily_rollup(token, "steps", start_d, end_d):
        c_date = (rp.get("civilStartTime") or {}).get("date")
        st_sum = (rp.get("steps") or {}).get("countSum") or (rp.get("steps") or {}).get("sum")
        if c_date and st_sum is not None:
            dt = _fmt_date_obj(c_date)
            energy_by_day.setdefault(dt, {"date": dt})["steps"] = int(st_sum)

    # 2. Nutrition Intake (Calories + Carbs + Protein + Fat)
    for pt in _reconcile(token, "nutrition-log", page_size=80):
        nl = pt.get("nutritionLog") or {}
        c_start = ((nl.get("interval") or {}).get("civilStartTime") or {}).get("date")
        if not c_start:
            continue
        dt = _fmt_date_obj(c_start)
        if dt < cutoff:
            continue
        e = energy_by_day.setdefault(dt, {"date": dt})
        kcal_in = float((nl.get("energy") or {}).get("kcal") or 0)
        carbs_g = float((nl.get("totalCarbohydrate") or {}).get("grams") or 0)
        fat_g = float((nl.get("totalFat") or {}).get("grams") or 0)
        prot_g = 0.0
        for nut in nl.get("nutrients", []):
            if nut.get("nutrient") == "PROTEIN":
                prot_g += float((nut.get("quantity") or {}).get("grams") or 0)
        e["calories_intake_kcal"] = round(e.get("calories_intake_kcal", 0) + kcal_in)
        e["carbs_g"] = round(e.get("carbs_g", 0) + carbs_g)
        e["protein_g"] = round(e.get("protein_g", 0) + prot_g)
        e["fat_g"] = round(e.get("fat_g", 0) + fat_g)

    for dt, e in energy_by_day.items():
        if e.get("calories_intake_kcal") and e.get("calories_burned_kcal"):
            e["net_balance_kcal"] = e["calories_intake_kcal"] - e["calories_burned_kcal"]

    # 3. Weight logs
    weights: List[Dict[str, Any]] = []
    for pt in _reconcile(token, "weight", page_size=20):
        w_obj = pt.get("weight") or {}
        st = w_obj.get("sampleTime") or {}
        civ = st.get("civilTime") or {}
        if "date" in civ and w_obj.get("weightGrams"):
            dt = _fmt_date_obj(civ["date"])
            tm = civ.get("time") or {}
            hh = int(tm.get("hours", 0))
            mm = int(tm.get("minutes", 0))
            weights.append(
                {
                    "date": dt,
                    "time": f"{hh:02d}:{mm:02d}",
                    "weight_kg": round(float(w_obj["weightGrams"]) / 1000.0, 2),
                }
            )
    weights.sort(key=lambda x: (x["date"], x["time"]))
    recent_7d = [w["weight_kg"] for w in weights[-7:]]
    avg_recent = round(sum(recent_7d) / len(recent_7d), 2) if recent_7d else None

    # 4. Recent Workouts (Spinning, Strength, Running, Walking)
    workouts: List[Dict[str, Any]] = []
    for pt in _reconcile(token, "exercise", page_size=25):
        ex = pt.get("exercise") or {}
        iv = ex.get("interval") or {}
        t0 = _parse_iso_ts(iv.get("startTime", ""))
        if not t0:
            continue
        off_s = int(str(iv.get("startUtcOffset", "3600s")).rstrip("s") or 3600)
        loc = t0 + datetime.timedelta(seconds=off_s)
        dt = loc.date().isoformat()
        if dt < cutoff:
            continue
        ms = ex.get("metricsSummary") or {}
        act_dur_s = float(str(ex.get("activeDuration", "0s")).rstrip("s") or 0)
        dist_mm = ms.get("distanceMillimeters")
        dist_km = round(float(dist_mm) / 1_000_000.0, 2) if dist_mm and float(dist_mm) >= 500_000 else None
        workouts.append(
            {
                "date": dt,
                "start_time": loc.strftime("%H:%M"),
                "type": ex.get("exerciseType"),
                "name": ex.get("displayName"),
                "duration_min": round(act_dur_s / 60.0, 1),
                "distance_km": dist_km,
                "avg_hr_bpm": int(ms["averageHeartRateBeatsPerMinute"]) if ms.get("averageHeartRateBeatsPerMinute") else None,
                "calories_kcal": round(float(ms["caloriesKcal"])) if ms.get("caloriesKcal") else None,
                "active_zone_min": int(ms["activeZoneMinutes"]) if ms.get("activeZoneMinutes") else None,
            }
        )
    workouts.sort(key=lambda x: (x["date"], x["start_time"]), reverse=True)

    return json.dumps(
        {
            "latest_weight_kg": weights[-1]["weight_kg"] if weights else None,
            "weight_recent_avg_kg": avg_recent,
            "weight_logs": weights[-10:],
            "daily_energy_and_nutrition": [energy_by_day[k] for k in sorted(energy_by_day.keys())],
            "recent_workouts": workouts,
        },
        indent=2,
        ensure_ascii=False,
    )


@mcp.tool()
def fitbit_check_week(days: int = 7) -> str:
    """Kompletter Coach-Sync: Zieht Erholung, Gewicht, Kalorienverbrauch, Ernährung/Makros & Training inkl. Regel-Check."""
    rec = json.loads(fitbit_get_recovery(days))
    if rec.get("connected") is False:
        return json.dumps(rec, indent=2, ensure_ascii=False)
    aw = json.loads(fitbit_get_activities_and_weight(max(days, 14)))

    rec_days = rec.get("daily_recovery", [])
    rhrs = [d["resting_hr_bpm"] for d in rec_days if d.get("resting_hr_bpm")]
    hrvs = [d["hrv_avg_ms"] for d in rec_days if d.get("hrv_avg_ms")]

    flags: List[str] = []
    if len(rhrs) >= 4:
        base_rhr = sum(rhrs[:-2]) / len(rhrs[:-2])
        if rhrs[-1] >= base_rhr + 5 and rhrs[-2] >= base_rhr + 5:
            flags.append(f"WARNUNG Ruhepuls: {rhrs[-1]} bpm (+5 über Schnitt {base_rhr:.1f}) -> Intensität reduzieren!")
    if len(hrvs) >= 4:
        base_hrv = sum(hrvs[:-1]) / len(hrvs[:-1])
        if hrvs[-1] < base_hrv * 0.82:
            flags.append(f"HINWEIS HRV: {hrvs[-1]} ms deutlich unter Schnitt ({base_hrv:.1f} ms) -> locker trainieren.")
    if not flags:
        flags.append("Grünes Licht von der Erholung: Ruhepuls und HRV sind sehr stabil.")

    bp_summary = None
    try:
        import sys as _sys
        _parent = str(MCP_DIR.parent)
        if _parent not in _sys.path:
            _sys.path.insert(0, _parent)
        import bp_store  # noqa: E402
        bp_summary = bp_store.get_bp_summary()
        bp_lvl = (bp_summary.get("status") or {}).get("level")
        bp_today = bp_summary.get("today_latest")
        if bp_today and bp_lvl in ("yellow", "red", "stop"):
            flags.insert(
                0,
                f"BLUTDRUCK ({bp_today['sys']}/{bp_today['dia']} mmHg): {bp_summary['status']['advice']}",
            )
    except Exception:
        bp_summary = None

    return json.dumps(
        {
            "coach_flags": flags,
            "blood_pressure": bp_summary,
            "daily_recovery": rec_days,
            "latest_weight_kg": aw.get("latest_weight_kg"),
            "weight_logs": aw.get("weight_logs"),
            "daily_energy_and_nutrition": aw.get("daily_energy_and_nutrition", [])[-days:],
            "recent_workouts": aw.get("recent_workouts"),
        },
        indent=2,
        ensure_ascii=False,
    )


if __name__ == "__main__":
    mcp.run()
