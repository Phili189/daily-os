# Phil Daily OS · Training, Studium & Kopf frei

Deine mobile-first PWA für:
- **Sub-3:15 Frankfurt Marathon (31.10.2027) & 60-km-Hausrunden-Ultra (15.05.2027)** inkl. Meniskus-Schutz, Blutdruck-Schutz & Fitbit-Steuerung
- **Bauingenieurwesen WiSe 26/27 (Frankfurt UAS)** mit visuellem Fortschritt über kleine tägliche Schritte
- **Kopf frei** (Brain-Dump) zum schnellen Auslagern von Gedanken gegen Stress
- **Apple Kalender Sync** (1-Klick `.ics` + 2-Wege iCloud CalDAV Konflikt-Anpassung)
- **Überall erreichbar (5G/LTE + Offline)** über **GitHub Pages (HTTPS)** & **GitHub Actions (24/7)**

## Einmalige Einrichtung (3 Minuten, ohne Git-CLI)

1. Öffne die App lokal auf deinem PC (`http://localhost:8315`) → Reiter **Status & Sync**.
2. Erzeuge auf GitHub einen **Personal Access Token (Classic)** mit den Haken `repo` + `workflow` (*Settings → Developer settings → Personal access tokens → Tokens (classic)*).
3. Trage **GitHub-Benutzername**, **App-Repo** (z. B. `daily-os`), optional ein **Privates Daten-Repo** (z. B. `daily-os-data` für 100 % Privatsphäre deiner Gesundheits- & Kopf-frei-Daten) und dein **PAT** ein und klicke auf **Auf GitHub Pages veröffentlichen**.
4. Hinterlege unter `https://github.com/<DEIN-USER>/<DEIN-REPO>/settings/secrets/actions` diese Secrets für den 24/7-Sync (auch wenn dein PC aus ist):
   - `FITBIT_CLIENT_ID`, `FITBIT_CLIENT_SECRET`, `FITBIT_REFRESH_TOKEN`
   - *(Optional für 2-Wege Apple Kalender)* `ICLOUD_EMAIL`, `ICLOUD_APP_PASSWORD`, `ICLOUD_CALENDAR_NAME`
   - *(Optional bei separatem privatem Daten-Repo)* `DATA_REPO` (z. B. `daily-os-data` oder `<DEIN-USER>/daily-os-data`) & `DATA_REPO_TOKEN` (dein PAT)
5. Öffne auf deinem iPhone `https://<DEIN-USER>.github.io/<DEIN-REPO>/` in Safari → **Teilen → Zum Home-Bildschirm** → fertig! Funktioniert auf 5G, im WLAN, in China und komplett offline.
