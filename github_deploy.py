#!/usr/bin/env python3
"""
Zero-Git-CLI Publisher for GitHub Pages & GitHub Actions (Pure Python stdlib).
Works on Windows even when `git.exe` is NOT installed!

Security guarantee:
- Uses an EXPLICIT ALLOWLIST of safe files to publish.
- Local secrets (`mcp/fitbit_credentials.json`, `mcp/fitbit_tokens.json`, `mcp/garmin_credentials.json`,
  `icloud_credentials.json`, `github_config.json`, `autostart.log`) are NEVER uploaded to GitHub.
"""

import argparse
import base64
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
GITHUB_CFG_FILE = BASE_DIR / "github_config.json"

# STRICT ALLOWLIST: Only these safe repository paths are ever uploaded!
PUBLISH_ALLOWLIST: List[str] = [
    "index.html",
    "manifest.json",
    "sw.js",
    "apple-touch-icon.png",
    ".gitignore",
    "README.md",
    "bp_store.py",
    "state_store.py",
    "sync_fitbit_to_plan.py",
    "apple_calendar_sync.py",
    "github_deploy.py",
    "mcp/fitbit_mcp_server.py",
    ".github/workflows/sync.yml",
    "data/fitbit.json",
    "data/user_state.json",
    "data/calendar.json",
    "data/plan.ics",
]

# Explicit forbidden patterns (defense in depth)
FORBIDDEN_FRAGMENTS = (
    "credentials",
    "tokens",
    "secret",
    "github_config",
    "icloud_credentials",
    "autostart.log",
    "__pycache__",
)


def _gh_request(
    method: str,
    path: str,
    token: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Any]:
    url = f"https://api.github.com{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "PhilDailyOS-Deployer/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"message": raw[:300]}
        return e.code, parsed
    except Exception as e:
        return 0, {"message": str(e)}


def _sanitize_index_html_for_public(raw_bytes: bytes) -> bytes:
    """
    When deploying with a separate private data repo (`include_data=False`),
    strip embedded personal Fitbit & Blood Pressure data from the uploaded copy of `index.html`
    so zero health metrics are published in the public Pages repo.
    """
    html = raw_bytes.decode("utf-8")
    empty_fitbit = (
        '/* __LIVE_FITBIT_START__ */\n'
        'let LIVE_FITBIT = {\n'
        '  "connected": false,\n'
        '  "updated": "Privates Daten-Repo – nach PAT-Sync aktuell",\n'
        '  "coach_flags": [],\n'
        '  "auto_easy_override": false,\n'
        '  "recovery": [],\n'
        '  "energy": [],\n'
        '  "weights": [],\n'
        '  "workouts": []\n'
        '};\n'
        '/* __LIVE_FITBIT_END__ */'
    )
    empty_bp = '/* __LIVE_BP_START__ */\nlet LIVE_BP_SERVER = [];\n/* __LIVE_BP_END__ */'
    html = re.sub(
        r"/\* __LIVE_FITBIT_START__ \*/.*?/\* __LIVE_FITBIT_END__ \*/",
        lambda _m: empty_fitbit,
        html,
        count=1,
        flags=re.DOTALL,
    )
    html = re.sub(
        r"/\* __LIVE_BP_START__ \*/.*?/\* __LIVE_BP_END__ \*/",
        lambda _m: empty_bp,
        html,
        count=1,
        flags=re.DOTALL,
    )
    return html.encode("utf-8")


def _normalize_repo_name(raw_repo: str) -> str:
    s = str(raw_repo or "").strip().strip("/")
    if "/" in s:
        s = s.split("/", 1)[1].strip()
    return s


def collect_safe_files(base_dir: Path = BASE_DIR, include_data: bool = True) -> List[Tuple[str, bytes]]:
    files: List[Tuple[str, bytes]] = []
    for rel in PUBLISH_ALLOWLIST:
        low = rel.lower()
        if any(f in low for f in FORBIDDEN_FRAGMENTS):
            continue
        if not include_data and rel.startswith("data/"):
            continue
        full = base_dir / rel
        if full.is_file():
            content = full.read_bytes()
            if not include_data and rel == "index.html":
                content = _sanitize_index_html_for_public(content)
            files.append((rel, content))
    return files


def ensure_repo(
    owner: str,
    repo: str,
    token: str,
    private: bool = False,
    description: str = "Phil Daily OS — Training, Studium & Kopf frei (PWA + 24/7 Sync)",
) -> Tuple[bool, str]:
    st, data = _gh_request("GET", f"/repos/{owner}/{repo}", token)
    if st == 200:
        return True, "exists"
    if st != 404:
        return False, f"Repo-Check fehlgeschlagen (HTTP {st}): {data.get('message', '')}"

    # Create repository (auto_init=True creates initial branch `main` so Git Data API works immediately)
    st2, data2 = _gh_request(
        "POST",
        "/user/repos",
        token,
        {
            "name": repo,
            "description": description,
            "private": private,
            "auto_init": True,
        },
    )
    if st2 in (200, 201):
        return True, "created"
    return False, f"Repo erstellen fehlgeschlagen (HTTP {st2}): {data2.get('message', '')}"


def push_files_atomically(
    owner: str,
    repo: str,
    branch: str,
    token: str,
    files: List[Tuple[str, bytes]],
    commit_message: str = "Deploy Phil Daily OS (PWA + 24/7 Sync)",
) -> Tuple[bool, str]:
    """Uploads all allowlisted files in a single atomic commit using the GitHub Git Data API (no git.exe required!)."""
    if not files:
        return False, "Keine Dateien zum Hochladen gefunden."

    # 1. Get branch HEAD commit & base tree (poll briefly after auto_init repo creation!)
    st, ref = 0, {}
    for attempt in range(4):
        st, ref = _gh_request("GET", f"/repos/{owner}/{repo}/git/ref/heads/{branch}", token)
        if st == 200:
            break
        if attempt < 3:
            time.sleep(1.5)
    if st != 200:
        # Fallback: try Contents API for README to initialize an empty repo
        st_init, init_res = _gh_request(
            "PUT",
            f"/repos/{owner}/{repo}/contents/README.md",
            token,
            {
                "message": "Initial commit",
                "content": base64.b64encode(b"# Phil Daily OS\n").decode("ascii"),
                "branch": branch,
            },
        )
        if st_init not in (200, 201):
            return False, f"Branch '{branch}' nicht gefunden (HTTP {st}): {init_res.get('message', '')}"
        st, ref = _gh_request("GET", f"/repos/{owner}/{repo}/git/ref/heads/{branch}", token)
        if st != 200:
            return False, f"HEAD nach Init nicht lesbar (HTTP {st})"

    parent_sha = ref["object"]["sha"]
    st_c, commit_obj = _gh_request("GET", f"/repos/{owner}/{repo}/git/commits/{parent_sha}", token)
    if st_c != 200:
        return False, f"Parent-Commit nicht lesbar (HTTP {st_c})"
    base_tree_sha = commit_obj["tree"]["sha"]

    # 2. Create blobs
    tree_entries: List[Dict[str, str]] = []
    for rel_path, content_bytes in files:
        b64 = base64.b64encode(content_bytes).decode("ascii")
        st_b, blob = _gh_request(
            "POST",
            f"/repos/{owner}/{repo}/git/blobs",
            token,
            {"content": b64, "encoding": "base64"},
        )
        if st_b not in (200, 201):
            return False, f"Blob-Upload für {rel_path} fehlgeschlagen (HTTP {st_b}): {blob.get('message', '')}"
        tree_entries.append({
            "path": rel_path.replace("\\", "/"),
            "mode": "100644",
            "type": "blob",
            "sha": blob["sha"],
        })

    # 3. Create tree
    st_t, tree = _gh_request(
        "POST",
        f"/repos/{owner}/{repo}/git/trees",
        token,
        {"base_tree": base_tree_sha, "tree": tree_entries},
    )
    if st_t not in (200, 201):
        return False, f"Tree-Erstellung fehlgeschlagen (HTTP {st_t}): {tree.get('message', '')}"

    # 4. Create commit
    st_cm, new_commit = _gh_request(
        "POST",
        f"/repos/{owner}/{repo}/git/commits",
        token,
        {
            "message": commit_message,
            "tree": tree["sha"],
            "parents": [parent_sha],
        },
    )
    if st_cm not in (200, 201):
        return False, f"Commit fehlgeschlagen (HTTP {st_cm}): {new_commit.get('message', '')}"

    # 5. Update ref
    st_u, upd = _gh_request(
        "PATCH",
        f"/repos/{owner}/{repo}/git/refs/heads/{branch}",
        token,
        {"sha": new_commit["sha"], "force": False},
    )
    if st_u not in (200, 201):
        return False, f"Branch-Update fehlgeschlagen (HTTP {st_u}): {upd.get('message', '')}"

    return True, new_commit["sha"]


def enable_github_pages(owner: str, repo: str, branch: str, token: str) -> Tuple[bool, str]:
    st, data = _gh_request("GET", f"/repos/{owner}/{repo}/pages", token)
    if st == 200 and data.get("html_url"):
        return True, data["html_url"]
    st2, data2 = _gh_request(
        "POST",
        f"/repos/{owner}/{repo}/pages",
        token,
        {"source": {"branch": branch, "path": "/"}},
    )
    if st2 in (200, 201, 204):
        return True, data2.get("html_url") or f"https://{owner}.github.io/{repo}/"
    # 409 means Pages is already enabled
    if st2 == 409:
        return True, f"https://{owner}.github.io/{repo}/"
    if st2 in (404, 422):
        return False, (
            f"GitHub Pages Hinweis (HTTP {st2}): {data2.get('message', '')} — "
            "Hinweis: Im kostenlosen GitHub-Plan muss das App-Repo öffentlich (public) sein "
            "(für 100 % Privatsphäre deiner Gesundheitsdaten einfach das optionale Private Daten-Repo nutzen)."
        )
    return False, f"GitHub Pages Hinweis (HTTP {st2}): {data2.get('message', '')}"


def _encrypt_github_secret(public_key_b64: str, secret_value: str) -> str:
    """Encrypts a secret value for GitHub Actions REST API using Libsodium SealedBox (PyNaCl)."""
    from nacl import encoding, public
    pk = public.PublicKey(public_key_b64.encode("utf-8"), encoding.Base64Encoder())
    sealed = public.SealedBox(pk).encrypt(secret_value.encode("utf-8"))
    return base64.b64encode(sealed).decode("utf-8")


def sync_github_actions_secrets(
    owner: str,
    repo: str,
    token: str,
    private_data_repo: str = "",
) -> Dict[str, Any]:
    """
    Uploads local Fitbit OAuth credentials & refresh_token (plus optional DATA_REPO/DATA_REPO_TOKEN)
    into encrypted GitHub Actions Repository Secrets (NEVER committed to git!).
    """
    secrets_to_set: Dict[str, str] = {}
    cred_file = BASE_DIR / "mcp" / "fitbit_credentials.json"
    tok_file = BASE_DIR / "mcp" / "fitbit_tokens.json"
    if cred_file.exists():
        try:
            c = json.loads(cred_file.read_text(encoding="utf-8"))
            if c.get("client_id"):
                secrets_to_set["FITBIT_CLIENT_ID"] = str(c["client_id"]).strip()
            if c.get("client_secret"):
                secrets_to_set["FITBIT_CLIENT_SECRET"] = str(c["client_secret"]).strip()
        except Exception:
            pass
    if tok_file.exists():
        try:
            t = json.loads(tok_file.read_text(encoding="utf-8"))
            if t.get("refresh_token"):
                secrets_to_set["FITBIT_REFRESH_TOKEN"] = str(t["refresh_token"]).strip()
        except Exception:
            pass
    if private_data_repo:
        secrets_to_set["DATA_REPO"] = f"{owner}/{private_data_repo}"
        secrets_to_set["DATA_REPO_TOKEN"] = token

    if not secrets_to_set:
        return {"ok": False, "set": [], "errors": ["Keine lokalen Fitbit-Zugangsdaten gefunden."]}

    st_k, key_data = _gh_request("GET", f"/repos/{owner}/{repo}/actions/secrets/public-key", token)
    if st_k != 200 or not key_data.get("key") or not key_data.get("key_id"):
        return {
            "ok": False,
            "set": [],
            "errors": [f"Actions Public-Key nicht abrufbar (HTTP {st_k}): {key_data.get('message', '')}"],
        }

    pub_key = key_data["key"]
    key_id = key_data["key_id"]
    set_names: List[str] = []
    errors: List[str] = []
    for name, val in secrets_to_set.items():
        try:
            enc = _encrypt_github_secret(pub_key, val)
        except Exception as e:
            errors.append(f"{name}: Verschlüsselung fehlgeschlagen ({e})")
            return {"ok": False, "set": set_names, "errors": errors}
        st_s, res_s = _gh_request(
            "PUT",
            f"/repos/{owner}/{repo}/actions/secrets/{name}",
            token,
            {"encrypted_value": enc, "key_id": key_id},
        )
        if st_s in (201, 204):
            set_names.append(name)
        else:
            errors.append(f"{name}: HTTP {st_s} {res_s.get('message', '')}")

    return {"ok": len(errors) == 0, "set": set_names, "errors": errors}


def trigger_sync_workflow(owner: str, repo: str, branch: str, token: str) -> Tuple[bool, str]:
    """Triggers `.github/workflows/sync.yml` via workflow_dispatch (retries briefly after first push)."""
    last_msg = ""
    for attempt in range(3):
        st, data = _gh_request(
            "POST",
            f"/repos/{owner}/{repo}/actions/workflows/sync.yml/dispatches",
            token,
            {"ref": branch},
        )
        if st in (200, 201, 204):
            return True, "triggered"
        last_msg = f"HTTP {st}: {data.get('message', '')}"
        if attempt < 2:
            time.sleep(2.0)
    return False, last_msg


def _refresh_local_fitbit_for_deploy() -> Tuple[bool, str]:
    """Checks local Fitbit OAuth status and refreshes data/fitbit.json if connected."""
    try:
        mcp_dir = str(BASE_DIR / "mcp")
        if mcp_dir not in sys.path:
            sys.path.insert(0, mcp_dir)
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        import fitbit_mcp_server as fitbit_mcp
        st = json.loads(fitbit_mcp.fitbit_status())
        if st.get("connected"):
            import sync_fitbit_to_plan
            res = sync_fitbit_to_plan.run_sync(cloud_mode=False)
            if res.get("ok"):
                return True, ""
            return False, f"Fitbit-Abruf fehlgeschlagen: {res.get('error', '')}"
        return False, (
            "Lokales Fitbit-Token ist abgelaufen oder noch nicht verbunden — "
            "bitte zuerst Google-App veröffentlichen & Fitbit einmal neu verbinden, "
            "dann diesen Button nochmal klicken."
        )
    except Exception as e:
        return False, f"Fitbit-Status nicht prüfbar: {e}"


def deploy(
    owner: str,
    repo: str,
    token: str,
    branch: str = "main",
    private_data_repo: str = "",
) -> Dict[str, Any]:
    owner = owner.strip()
    repo = _normalize_repo_name(repo)
    branch = branch.strip() or "main"
    token = token.strip()
    drepo = _normalize_repo_name(private_data_repo)
    if not owner or not repo or not token:
        return {"ok": False, "error": "Bitte GitHub Benutzername, Repo-Name und Classic Personal Access Token (PAT) angeben."}

    # Validate PAT upfront for clear German error reporting
    st_u, user_obj = _gh_request("GET", "/user", token)
    if st_u == 401:
        return {"ok": False, "error": "GitHub Token ungültig oder abgelaufen (HTTP 401). Bitte neuen Classic PAT (repo + workflow) erzeugen."}
    if st_u == 200 and user_obj.get("login") and user_obj["login"].lower() != owner.lower():
        owner = user_obj["login"]

    # Ensure public app repo (required for free GitHub Pages)
    ok_r, msg_r = ensure_repo(owner, repo, token, private=False)
    if not ok_r:
        if "403" in msg_r:
            msg_r += " — Tipp: Classic PAT braucht die Haken 'repo' UND 'workflow'."
        return {"ok": False, "error": msg_r}

    fitbit_connected, fitbit_warning = _refresh_local_fitbit_for_deploy()

    separate_data = bool(drepo)
    files = collect_safe_files(BASE_DIR, include_data=not separate_data)
    ok_p, commit_sha = push_files_atomically(owner, repo, branch, token, files)
    if not ok_p:
        if "workflow" in commit_sha.lower() or "403" in commit_sha:
            commit_sha += " — Tipp: Classic PAT braucht die Haken 'repo' UND 'workflow'."
        return {"ok": False, "error": commit_sha}

    ok_pg, pages_url = enable_github_pages(owner, repo, branch, token)

    data_repo_info = None
    if separate_data:
        ok_dr, msg_dr = ensure_repo(
            owner,
            drepo,
            token,
            private=True,
            description="Private health, blood pressure, calendar & brain-dump data for Phil Daily OS",
        )
        if ok_dr:
            data_files = [(p, b) for p, b in collect_safe_files(BASE_DIR, include_data=True) if p.startswith("data/")]
            ok_dp, dsha = push_files_atomically(owner, drepo, branch, token, data_files, "Sync private Daily OS data")
            data_repo_info = {"repo": f"{owner}/{drepo}", "ok": ok_dp, "commit": dsha}
        else:
            data_repo_info = {"repo": f"{owner}/{drepo}", "ok": False, "error": msg_dr}

    secrets_res = sync_github_actions_secrets(owner, repo, token, private_data_repo=drepo)
    wf_ok, wf_msg = (False, "skipped_fitbit_not_connected")
    if fitbit_connected:
        wf_ok, wf_msg = trigger_sync_workflow(owner, repo, branch, token)

    # Save non-secret config locally (no token stored on disk unless user explicitly opts in)
    GITHUB_CFG_FILE.write_text(
        json.dumps(
            {
                "owner": owner,
                "repo": repo,
                "branch": branch,
                "private_data_repo": drepo,
                "pages_url": pages_url if ok_pg else f"https://{owner}.github.io/{repo}/",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    return {
        "ok": True,
        "repo_status": msg_r,
        "commit_sha": commit_sha,
        "uploaded_files": [p for p, _ in files],
        "pages_enabled": ok_pg,
        "pages_url": pages_url if ok_pg else f"https://{owner}.github.io/{repo}/",
        "secrets_url": f"https://github.com/{owner}/{repo}/settings/secrets/actions",
        "secrets_synced": secrets_res,
        "workflow_triggered": wf_ok,
        "workflow_msg": wf_msg,
        "actions_url": f"https://github.com/{owner}/{repo}/actions",
        "fitbit_connected": fitbit_connected,
        "fitbit_warning": fitbit_warning,
        "data_repo": data_repo_info,
    }


def load_saved_github_config() -> Dict[str, Any]:
    if GITHUB_CFG_FILE.exists():
        try:
            return json.loads(GITHUB_CFG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"owner": "", "repo": "daily-os", "branch": "main", "private_data_repo": "", "pages_url": ""}


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy Phil Daily OS to GitHub Pages without git CLI")
    parser.add_argument("--owner", required=True, help="GitHub username")
    parser.add_argument("--repo", default="daily-os", help="GitHub repository name (public for free GitHub Pages)")
    parser.add_argument("--branch", default="main", help="Target branch (default: main)")
    parser.add_argument("--token", required=True, help="GitHub Classic Personal Access Token (PAT mit repo + workflow)")
    parser.add_argument("--private-data-repo", default="", help="Optional separate private repo for personal data/")
    args = parser.parse_args()

    res = deploy(
        owner=args.owner,
        repo=args.repo,
        token=args.token,
        branch=args.branch,
        private_data_repo=args.private_data_repo,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
