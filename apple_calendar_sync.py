#!/usr/bin/env python3
"""
Apple Calendar (iCloud CalDAV) Two-Way Sync, RFC 5545 .ics Generator & Smart Conflict Rescheduler
for Phil's Daily OS (Sub-3:15 Marathon + WiSe 26/27 Bauingenieurwesen Study Plan).

Features:
- Zero third-party dependencies (pure Python stdlib: urllib, xml.etree.ElementTree, zoneinfo)
- Full RFC 5545 .ics generation (`data/plan.ics`) for 1-click Apple Calendar import or URL subscription
- Real two-way iCloud CalDAV sync (`https://caldav.icloud.com` with Apple ID + App-Specific Password)
  - Pulls external Apple Calendar events (appointments, exams, trips, etc.)
  - Detects when the user manually moves a `dailyos-*` event inside Apple Calendar and honors it
  - Detects time & all-day conflicts against Training (Gym/Cardio) and Study blocks
  - Automatically finds conflict-free replacement slots respecting recovery rules (Gym morning preference,
    cardio after gym, buffer around Uni lectures & appointments)
  - Pushes updated Training & Study events back to Apple Calendar
- Writes structured state to `data/calendar.json` for instant display in the PWA
"""

import argparse
import base64
import datetime
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    BERLIN_TZ = ZoneInfo("Europe/Berlin")
except Exception:
    BERLIN_TZ = datetime.timezone(datetime.timedelta(hours=1))

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CALENDAR_JSON = DATA_DIR / "calendar.json"
PLAN_ICS = DATA_DIR / "plan.ics"
ICLOUD_CRED_FILE = BASE_DIR / "icloud_credentials.json"

PLAN_START = datetime.date(2026, 10, 26)  # W0 Monday
UID_PREFIX = "dailyos-"
UID_DOMAIN = "@phil.dailyos"

# Dated WiSe 26/27 Study Plan (matching Lern_Cockpit_WiSe26_27.html)
STUDY_BY_DATE: Dict[str, Dict[str, Any]] = {
    "2026-11-25": {
        "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
        "blocks": [
            {"id": "pc_mi1", "subj": "Baustatik", "dur": 30, "title": "Statik-PVL final abgeben & Bestätigung sichern"},
            {"id": "pc_mi2", "subj": "Puffer", "dur": 45, "title": "Offline-Paket für Flug & Reise aufs iPad/Handy laden"},
        ],
    },
    "2026-11-26": {
        "uni": None,
        "blocks": [
            {"id": "pc_do1", "subj": "Baustatik", "dur": 75, "title": "Lernbuch 3 (Rahmen) Kap. 1–4 einmal selbst verstehen"},
            {"id": "pc_do2", "subj": "Holzbau", "dur": 60, "title": "Merkblatt Holz (S. 1–2): NKL, KLED, k_mod & f_d"},
            {"id": "pc_do3", "subj": "Puffer", "dur": 45, "title": "Wasser-Folien sichern & sauber packen"},
        ],
    },
    "2026-12-07": {
        "uni": ("08:30", "11:45", "Uni: Verkehr 2"),
        "blocks": [
            {"id": "w50_mo1", "subj": "Verkehr", "dur": 45, "title": "Verpassten Termin (30.11.) kurz nachziehen"},
            {"id": "w50_mo2", "subj": "Geotechnik", "dur": 90, "title": "Baugrube Teil 1: Aktiver & passiver Erddruck"},
        ],
    },
    "2026-12-08": {
        "uni": ("10:15", "13:30", "Uni: Baubetrieb 2"),
        "blocks": [
            {"id": "w50_di1", "subj": "Baubetrieb", "dur": 90, "title": "1. komplettes Kalkulations-Formblatt händisch rechnen"},
            {"id": "w50_di2", "subj": "Wasser", "dur": 60, "title": "campUAS-Sync aller 3 Units nach China"},
        ],
    },
    "2026-12-09": {
        "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
        "blocks": [
            {"id": "w50_mi1", "subj": "Stahlbau", "dur": 90, "title": "Hörsaalübungen 1–3 selbstständig nachrechnen"},
            {"id": "w50_mi2", "subj": "Holzbau", "dur": 60, "title": "Schnee-/Windlast & Schnittgrößen am schrägen Sparren"},
        ],
    },
    "2026-12-10": {
        "uni": None,
        "blocks": [
            {"id": "w50_do1", "subj": "Baustatik", "dur": 90, "title": "PVL Aufgabe 3 (Rahmen & Pendelstab) SELBST rechnen"},
            {"id": "w50_do2", "subj": "Baustatik", "dur": 90, "title": "Lernbuch 4 (KGV): Grundsystem, M_0, M_1 & Koppeltafel"},
            {"id": "w50_do3", "subj": "Holzbau", "dur": 75, "title": "Bauteilnachweise: Biegung, Druck, Schub & Querdruck"},
        ],
    },
    "2026-12-11": {
        "uni": None,
        "blocks": [
            {"id": "w50_fr1", "subj": "Baustatik", "dur": 90, "title": "PVL Aufgabe 4 (KGV am unterspannten Träger) SELBST lösen"},
            {"id": "w50_fr2", "subj": "Stahlbau", "dur": 90, "title": "Hörsaalübung 4: Plastisches Moment M_pl & QKL 1–4"},
            {"id": "w50_fr3", "subj": "Baubetrieb", "dur": 75, "title": "Terminplanung 1: 4-Knoten-Netzplan & Dauerntabelle"},
        ],
    },
    "2026-12-14": {
        "uni": ("08:30", "11:45", "Uni: Verkehr 2"),
        "blocks": [
            {"id": "w51_mo1", "subj": "Verkehr", "dur": 45, "title": "Aufgaben 1–3 (Erdbau/Proctor/Plattendruck) & RStO"},
        ],
    },
    "2026-12-15": {
        "uni": ("10:15", "13:30", "Uni: Baubetrieb 2"),
        "blocks": [
            {"id": "w51_di1", "subj": "Baustatik", "dur": 90, "title": "PVL 2 Einstieg: Kochrezept 3 (Polplan/PdvV) + Seite 1 (Fragen 1–4)"},
        ],
    },
    "2026-12-16": {
        "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
        "blocks": [
            {"id": "w51_mi1", "subj": "Baustatik", "dur": 75, "title": "Baustatik PVL 2 fristgerecht abgeben (16.12.)"},
        ],
    },
    "2026-12-17": {
        "uni": None,
        "blocks": [
            {"id": "w51_do1", "subj": "Stahlbau", "dur": 90, "title": "HÜ 3 (Sigma_v MIT Hinweisen) fertig + HÜ 4 (M_pl) Einstieg"},
            {"id": "w51_do2", "subj": "Baubetrieb", "dur": 90, "title": "Übungsklausur 1 Rest: Aufg. 2 (Wissen) & Aufg. 3 (Netzplan)"},
        ],
    },
    "2026-12-18": {
        "uni": None,
        "blocks": [],
    },
    "2026-12-19": {
        "uni": None,
        "blocks": [
            {"id": "w51_sa1", "subj": "Geotechnik", "dur": 90, "title": "Baugrube Teil 1+2 (Erddruck, Wasser, Einbindetiefe) + PVL-2-Check"},
            {"id": "w51_sa2", "subj": "Baubetrieb", "dur": 90, "title": "Übungsklausur 1 Rest: Aufg. 2 (Wissen) & Aufg. 3 (Netzplan)"},
        ],
    },
    "2026-12-28": {
        "uni": None,
        "blocks": [
            {"id": "f2_mo1", "subj": "Verkehr", "dur": 120, "title": "Cluster Erdbau durchgelesen, Mindmaps erstellt & Fragen 1–5 beantwortet ✓"},
            {"id": "f2_mo2", "subj": "Geotechnik", "dur": 90, "title": "SS 23 Aufg. 4 (1-fach rückverankert, ohne Winkel) bis Anfang Nachweise verstanden ✓"},
        ],
    },
    "2026-12-29": {
        "uni": None,
        "blocks": [
            {"id": "f2_di1", "subj": "Geotechnik", "dur": 90, "title": "Baugrube Nachweise komplett (SS 23 Aufg. 4 fertig + Tiefe Gleitfuge S. 8–9)"},
            {"id": "f2_di2", "subj": "Geotechnik", "dur": 90, "title": "Geländebruch & Lamellenverfahren (Bishop · S. 10–11 + Tutorium S. 38–42 · Geo 2 100 %)"},
        ],
    },
    "2026-12-30": {
        "uni": None,
        "blocks": [
            {"id": "f2_mi1", "subj": "Stahlbau", "dur": 90, "title": "HÜ 3–4 Rest mit Lösungen abgleichen + HÜ 5–6 (QKL & Querschnitt)"},
            {"id": "f2_mi2", "subj": "Stahlbau", "dur": 90, "title": "HÜ 7 Rest + HÜ 8 (Biegeknicken/BDK) & Profiltabellen markieren"},
        ],
    },
    "2026-12-31": {
        "uni": None,
        "blocks": [
            {"id": "f2_silv", "subj": "Stahlbau", "dur": 90, "title": "Kap. 4 Verbindungen kompakt: HÜ 9 (Schrauben), HÜ 10 (Lochleibung) & HÜ 11 (Schweißen) (Stahlbau 100 %)"},
        ],
    },
    "2027-01-02": {
        "uni": None,
        "blocks": [
            {"id": "f2_sa1", "subj": "Massivbau", "dur": 90, "title": "Kap. 1 Platten Teil 1: Zweiachsig gespannte Platten (Pieper-Martens)"},
            {"id": "f2_sa2", "subj": "Massivbau", "dur": 90, "title": "Kap. 1 Platten Teil 2: Querkräfte, Einzellast & Tabellenwerk H2.1/H2.2 markieren"},
        ],
    },
    "2027-01-03": {
        "uni": None,
        "blocks": [
            {"id": "f2_so1", "subj": "Massivbau", "dur": 90, "title": "Kap. 2 Stützen: ohne & mit Knickgefahr (Modellstützenverfahren HÜ 1–2)"},
            {"id": "f2_so2", "subj": "Massivbau", "dur": 90, "title": "Kap. 3 Durchstanzen: Übung 1 (ohne) & Übung 2 (mit Durchstanzbewehrung)"},
            {"id": "f2_so3", "subj": "Puffer", "dur": 15, "title": "1. Sonntags-Check im Chat: Rückblick KW 53 + Mini-Quiz → Wochenplan KW 1"},
        ],
    },
    "2027-01-04": {
        "uni": ("08:30", "11:45", "Uni: Verkehr 2"),
        "blocks": [{"id": "ja_mo1", "subj": "Massivbau", "dur": 90, "title": "Kap. 4 Fundamente + Kap. 5 Stabwerkmodelle (Massivbau 100 %)"}],
    },
    "2027-01-05": {
        "uni": ("10:15", "13:30", "Uni: Baubetrieb 2"),
        "blocks": [{"id": "ja_di1", "subj": "Baubetrieb", "dur": 90, "title": "Durchgang 1: Übungsklausur 1 Rest (Aufg. 2+3) & Klausur 2 (ML-ASL/Ganglinie)"}],
    },
    "2027-01-06": {
        "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
        "blocks": [{"id": "ja_mi1", "subj": "Holzbau", "dur": 90, "title": "Merkblatt Holz S. 1–2 + Lernzettel_Holzbau (Ipad).pdf S. 1–7"}],
    },
    "2027-01-07": {
        "uni": None,
        "blocks": [
            {"id": "ja_do1", "subj": "Holzbau", "dur": 90, "title": "Lernzettel_Holzbau (Ipad).pdf S. 8–15 + Entwurf Stirnversatz (Holzbau 100 %)"},
            {"id": "ja_do2", "subj": "Wasser", "dur": 90, "title": "Durchgang 1 Übungsklausur 1 Teil Welker + Open-Book-Ordner starten"},
        ],
    },
    "2027-01-08": {
        "uni": None,
        "blocks": [
            {"id": "ja_fr1", "subj": "Wasser", "dur": 90, "title": "Durchgang 1 Teil Sonnenburg (Abwasser) + Nichler (Hochwasserschutz · Wasser Basis 100 %)"},
            {"id": "ja_fr2", "subj": "Verkehr", "dur": 90, "title": "Ab Frage 6 (Cluster Erdbau fertig) + Proctor/PDV & RStO"},
        ],
    },
    "2027-01-09": {
        "uni": None,
        "blocks": [
            {"id": "ja_sa1", "subj": "Verkehr", "dur": 90, "title": "Gleisbau + Fragen.pdf Rest (Alle 7 Fächer stofflich 100 %)"},
            {"id": "ja_sa2", "subj": "Massivbau", "dur": 90, "title": "1. volle Altklausur: 04_SoSe_2024 mit Tabellenwerk rechnen"},
        ],
    },
    "2027-01-10": {
        "uni": None,
        "blocks": [{"id": "ja_so1", "subj": "Puffer", "dur": 15, "title": "Sonntags-Check im Chat: Rückblick Jan 1 + Mini-Quiz → Plan Jan 2"}],
    },
    "2027-01-11": {
        "uni": ("08:30", "11:45", "Uni: Verkehr 2"),
        "blocks": [{"id": "ja_mo2", "subj": "Verkehr", "dur": 75, "title": "Durchgang 2 OHNE Hinweise: Klausur 1 & 2 (Erdbau/RStO)"}],
    },
    "2027-01-12": {
        "uni": ("10:15", "13:30", "Uni: Baubetrieb 2"),
        "blocks": [{"id": "ja_di2", "subj": "Wasser", "dur": 90, "title": "Durchgang 2 OHNE Hinweise: Wasser Klausur 1 auf Open-Book-Tempo"}],
    },
    "2027-01-13": {
        "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
        "blocks": [{"id": "ja_mi2", "subj": "Massivbau", "dur": 90, "title": "2. Massivbau-Altklausur: 03_WiSe_17-18 komplett auf Zeit"}],
    },
    "2027-01-14": {
        "uni": None,
        "blocks": [
            {"id": "ja_do3", "subj": "Baubetrieb", "dur": 90, "title": "Altklausur 11_SoSe_24 komplett + Musterlösung"},
            {"id": "ja_do4", "subj": "Geotechnik", "dur": 90, "title": "Altklausur SS 2025 komplett auf Tempo rechnen"},
        ],
    },
    "2027-01-15": {
        "uni": None,
        "blocks": [
            {"id": "ja_fr3", "subj": "Stahlbau", "dur": 90, "title": "2. Stahlbau-Altklausur: 02_SoSe_23_mit_LV.pdf"},
            {"id": "ja_fr4", "subj": "Holzbau", "dur": 90, "title": "2. Holzbau-Altklausur: WS 20/21 auf 90-Min.-Stoppuhr"},
        ],
    },
    "2027-01-16": {
        "uni": None,
        "blocks": [{"id": "ja_sa2", "subj": "Baubetrieb", "dur": 90, "title": "Altklausur 10_WiSe_23-24 auf Zeit (ML 6.9–6.11 Sonderfälle)"}],
    },
    "2027-01-17": {
        "uni": None,
        "blocks": [{"id": "ja_so2", "subj": "Puffer", "dur": 15, "title": "Sonntags-Check im Chat: Rückblick Jan 2 + Mini-Quiz → Plan Jan 3"}],
    },
    "2027-01-18": {
        "uni": ("08:30", "11:45", "Uni: Verkehr 2"),
        "blocks": [{"id": "jb_mo1", "subj": "Wasser", "dur": 90, "title": "Altklausur WS 24/25 mit Ordner + FranCa Wasser anmelden (Frist 19.01.!)"}],
    },
    "2027-01-19": {
        "uni": ("10:15", "13:30", "Uni: Baubetrieb 2"),
        "blocks": [{"id": "jb_di1", "subj": "Baubetrieb", "dur": 90, "title": "Altklausur 09_SoSe_23 auf Stoppuhr + FranCa BB checken (Frist 22.01.!)"}],
    },
    "2027-01-20": {
        "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
        "blocks": [{"id": "jb_mi1", "subj": "Verkehr", "dur": 75, "title": "Durchgang 2: Gleisbau & Fragen.pdf aktiv laut abfragen"}],
    },
    "2027-01-21": {
        "uni": None,
        "blocks": [
            {"id": "jb_do1", "subj": "Massivbau", "dur": 90, "title": "3. Massivbau-Altklausur: 02_WiSe_15-16 auf Zeit"},
            {"id": "jb_do2", "subj": "Holzbau", "dur": 90, "title": "3. Holzbau-Altklausur: SoSe 2018 mit MuLö"},
        ],
    },
    "2027-01-22": {
        "uni": None,
        "blocks": [
            {"id": "jb_fr1", "subj": "Wasser", "dur": 90, "title": "Altklausur SS 25 mit Ordner + FranCa Baubetrieb final prüfen!"},
            {"id": "jb_fr2", "subj": "Geotechnik", "dur": 90, "title": "Geo 2 Mini-Erhalt: Baugrube + EA-Pfähle Kurz-Simulation"},
        ],
    },
    "2027-01-23": {
        "uni": None,
        "blocks": [{"id": "jb_sa1", "subj": "Verkehr", "dur": 90, "title": "Durchgang 2 Klausur 3 & 5 ohne Hinweise (Selbsttest)"}],
    },
    "2027-01-24": {
        "uni": None,
        "blocks": [{"id": "jb_so1", "subj": "Puffer", "dur": 15, "title": "Sonntags-Check im Chat: Rückblick Jan 3 + Mini-Quiz → Endspurt Block A"}],
    },
    "2027-01-25": {
        "uni": ("08:30", "11:45", "Uni: Letzte VL Verkehr 2 (Eingrenzung!)"),
        "blocks": [{"id": "jb_mo2", "subj": "Verkehr", "dur": 75, "title": "VL-Eingrenzungen sichern + FranCa Verkehr anmelden (Frist 27.01.!)"}],
    },
    "2027-01-26": {
        "uni": ("10:15", "13:30", "Uni: Baubetrieb 2 & Wasser Abschluss-Vorlesung!"),
        "blocks": [{"id": "jb_di2", "subj": "Wasser", "dur": 90, "title": "Alle Abschluss-Eingrenzungen vorne in den Open-Book-Ordner einheften"}],
    },
    "2027-01-27": {
        "uni": ("08:30", "13:30", "Uni: Letzte VL Stahlbau & Holzbau"),
        "blocks": [{"id": "jb_mi2", "subj": "Baubetrieb", "dur": 90, "title": "Eingrenzungen + Altklausur 07_SoSe_22 (Formblatt-Tempo)"}],
    },
    "2027-01-28": {
        "uni": None,
        "blocks": [
            {"id": "jb_do3", "subj": "Wasser", "dur": 120, "title": "Wasser Generalprobe (WS 25/26) unter echten 120 Min. mit Ordner"},
            {"id": "jb_do4", "subj": "Baubetrieb", "dur": 60, "title": "Schwachstellen aus Wasser-Probe + BB Theorie DIN 276/BGL/VOB/B"},
        ],
    },
    "2027-01-29": {
        "uni": None,
        "blocks": [
            {"id": "jb_fr3", "subj": "Baubetrieb", "dur": 90, "title": "Baubetrieb Generalprobe 08_WiSe_22-23 auf Stoppuhr"},
            {"id": "jb_fr4", "subj": "Verkehr", "dur": 90, "title": "Komplett-Check Erdbau / RStO / Gleisbau"},
        ],
    },
    "2027-01-30": {
        "uni": None,
        "blocks": [{"id": "jb_sa2", "subj": "Wasser", "dur": 90, "title": "Suchgeschwindigkeit über alle 3 Units testen + FranCa Massivbau (Mo 01.02.)"}],
    },
    "2027-01-31": {
        "uni": None,
        "blocks": [{"id": "jb_so2", "subj": "Wasser", "dur": 75, "title": "Wasser Open-Book-Ordner einmal ruhig durchblättern & Kernformeln checken"}],
    },
    "2027-02-01": {
        "uni": None,
        "blocks": [{"id": "fa_01", "subj": "Wasser", "dur": 75, "title": "Ordner-Navigieren + FranCa Massivbau 2 prüfen (Frist heute!)"}],
    },
    "2027-02-02": {
        "uni": ("08:30", "10:30", "Klausur H 6.2 Wasserwirtschaft 2 (Open Book)"),
        "blocks": [{"id": "fa_02", "subj": "Baubetrieb", "dur": 90, "title": "Nach Pause: Baubetrieb Endsummenkalkulation 1× komplett rechnen"}],
    },
    "2027-02-03": {
        "uni": None,
        "blocks": [
            {"id": "fa_03a", "subj": "Baubetrieb", "dur": 90, "title": "Altklausur 10_WiSe_23-24 auf Zeit (Kalkulation + Netzplan)"},
            {"id": "fa_03b", "subj": "Baubetrieb", "dur": 75, "title": "Theorie DIN 276, BGL, VOB/B + Grobtermin/Ganglinie"},
        ],
    },
    "2027-02-04": {
        "uni": None,
        "blocks": [{"id": "fa_04", "subj": "Baubetrieb", "dur": 60, "title": "Schema-Check (h/ME, % d.A. → % d.HK) + Frist Holzbau checken!"}],
    },
    "2027-02-05": {
        "uni": ("08:30", "10:30", "Klausur H 4.2 Baubetrieb 2"),
        "blocks": [],
    },
    "2027-02-06": {
        "uni": None,
        "blocks": [
            {"id": "fa_06a", "subj": "Verkehr", "dur": 90, "title": "DIN 18196, Frost F1–F3, Proctor & PDV aus Durchgang 2"},
            {"id": "fa_06b", "subj": "Verkehr", "dur": 90, "title": "Fragen.pdf Straßenbau aktiv laut abfragen"},
        ],
    },
    "2027-02-07": {
        "uni": None,
        "blocks": [
            {"id": "fa_07a", "subj": "Verkehr", "dur": 105, "title": "Asphalt-, Beton-, Pflasterdecken, QS & Aufgaben 1–13"},
            {"id": "fa_07b", "subj": "Massivbau", "dur": 60, "title": "Mini-Erhalt Massivbau: 1 Stützen- & 1 Durchstanz-Aufgabe"},
        ],
    },
    "2027-02-08": {
        "uni": None,
        "blocks": [
            {"id": "fa_08a", "subj": "Verkehr", "dur": 90, "title": "Gleisbau (Zimmermann, Ril 836, Feste Fahrbahn) + Simulation ÜK 5 (Frist Geo 2!)"},
        ],
    },
    "2027-02-09": {
        "uni": None,
        "blocks": [{"id": "fa_09", "subj": "Verkehr", "dur": 75, "title": "Entspannte General-Abfrage Fragen.pdf & RStO-Check – ab Mittag frei!"}],
    },
    "2027-02-10": {
        "uni": ("08:30", "10:30", "Klausur H 5.2 Verkehrswesen 2"),
        "blocks": [],
    },
    "2027-02-11": {
        "uni": None,
        "blocks": [
            {"id": "fb_11a", "subj": "Massivbau", "dur": 105, "title": "Sprint 1: Kap. 1–2 (Platten/Stützen) + 04_SoSe_2024 (Frist Stahlbau!)"},
            {"id": "fb_11b", "subj": "Geotechnik", "dur": 60, "title": "Geo 2 Mini-Erhalt: Baugrube & EA-Pfähle"},
        ],
    },
    "2027-02-12": {
        "uni": None,
        "blocks": [
            {"id": "fb_12a", "subj": "Massivbau", "dur": 105, "title": "Sprint 2: Kap. 3–4 (Durchstanzen/Fundamente) + 03_WiSe_17-18"},
            {"id": "fb_12b", "subj": "Holzbau", "dur": 60, "title": "Holzbau-Vorlauf: Lernzettel_Holzbau (Ipad).pdf + SS 21 anrechnen"},
        ],
    },
    "2027-02-13": {
        "uni": None,
        "blocks": [
            {"id": "fb_13a", "subj": "Massivbau", "dur": 90, "title": "Sprint 3: Kap. 5 (Stabwerkmodelle) + 01_SoSe_2013 Fragen/Aufgaben"},
            {"id": "fb_13b", "subj": "Stahlbau", "dur": 90, "title": "Stahlbau-Vorlauf: HÜ 4 (M_pl) + HÜ 7 (Knicken) wiederholen"},
        ],
    },
    "2027-02-14": {
        "uni": None,
        "blocks": [
            {"id": "fb_14a", "subj": "Massivbau", "dur": 90, "title": "Tabellenwerke H2.1/H2.2 Post-its + 02_WiSe_15-16 Kernstellen"},
        ],
    },
    "2027-02-15": {
        "uni": ("08:30", "10:30", "Klausur H 2.2 Massivbau 2 (Uhrzeit in FranCa prüfen)"),
        "blocks": [{"id": "fb_15", "subj": "Holzbau", "dur": 90, "title": "Nach Pause: Holzbau-Sprint Start (Merkblatt Holz + WiSe 19/20)"}],
    },
    "2027-02-16": {
        "uni": None,
        "blocks": [
            {"id": "fb_16a", "subj": "Holzbau", "dur": 90, "title": "Holzbau Klausur WS 20/21 + Entwurf Stirnversatz/Verbindungen"},
            {"id": "fb_16b", "subj": "Holzbau", "dur": 90, "title": "SoSe 2018 mit MuLö auf 90-Min.-Stoppuhr mit Formelsammlung EC5"},
        ],
    },
    "2027-02-17": {
        "uni": None,
        "blocks": [
            {"id": "fb_17a", "subj": "Holzbau", "dur": 90, "title": "Beispielklausur + Lernzettel_Holzbau (Ipad).pdf & EC5-Register"},
            {"id": "fb_17b", "subj": "Geotechnik", "dur": 60, "title": "Geo 2 Kurz-Check: Konsolidierung & DIN 1054"},
        ],
    },
    "2027-02-18": {
        "uni": ("08:30", "10:00", "Klausur H 7b Holzbau (Teilklausur)"),
        "blocks": [{"id": "fb_18", "subj": "Geotechnik", "dur": 90, "title": "Nach Pause: Geo 2 Sprint Start (für Klausur.pdf + SS 2025 Teil 1)"}],
    },
    "2027-02-19": {
        "uni": None,
        "blocks": [
            {"id": "fb_19a", "subj": "Geotechnik", "dur": 120, "title": "Geo 2 Generalprobe: WS 2025/26 komplett auf Zeit + Musterlösung"},
            {"id": "fb_19b", "subj": "Geotechnik", "dur": 60, "title": "Schwachstellen in für Klausur.pdf ergänzen"},
        ],
    },
    "2027-02-20": {
        "uni": None,
        "blocks": [
            {"id": "fb_20a", "subj": "Geotechnik", "dur": 90, "title": "Alle Tutorien Geo 2 & Kochanleitung_Geo2_Klausurniveau.pdf"},
            {"id": "fb_20b", "subj": "Stahlbau", "dur": 60, "title": "Mini-Erhalt Stahlbau: HÜ 9–11 Verbindungen & 02_SoSe_23 querchecken"},
        ],
    },
    "2027-02-21": {
        "uni": None,
        "blocks": [
            {"id": "fb_21a", "subj": "Geotechnik", "dur": 90, "title": "für Klausur.pdf & Geotechnik horizontaltabellen.pdf ruhig durchgehen"},
        ],
    },
    "2027-02-22": {
        "uni": ("11:30", "13:30", "Klausur H 3.2 Geotechnik 2"),
        "blocks": [],
    },
    "2027-02-23": {
        "uni": None,
        "blocks": [
            {"id": "fb_23a", "subj": "Stahlbau", "dur": 120, "title": "03_WiSe_23-24_mit_LV.pdf komplett auf Zeit rechnen"},
            {"id": "fb_23b", "subj": "Stahlbau", "dur": 60, "title": "Kap. 4 Verbindungen (HÜ 9–11) & Knicken (HÜ 7–8) schärfen"},
        ],
    },
    "2027-02-24": {
        "uni": None,
        "blocks": [
            {"id": "fb_24a", "subj": "Stahlbau", "dur": 90, "title": "Generalprobe: 01_WiSe_22-23_mit_LV.pdf auf 90-Min.-Stoppuhr"},
            {"id": "fb_24b", "subj": "Stahlbau", "dur": 75, "title": "Stahlbau_Profiltabellen.pdf Post-its + HÜ 1–11 Kernformeln"},
        ],
    },
    "2027-02-25": {
        "uni": ("11:30", "13:00", "Klausur H 7a Stahlbau (FINALE)"),
        "blocks": [],
    },
}

# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------
def _to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def _from_min(total: int) -> str:
    total = max(0, min(23 * 60 + 59, int(total)))
    return f"{total // 60:02d}:{total % 60:02d}"


def _overlaps(s1: int, e1: int, s2: int, e2: int, buffer_min: int = 0) -> bool:
    return (s1 < e2 + buffer_min) and (s2 < e1 + buffer_min)


# ---------------------------------------------------------------------------
# Schedule generator (Training + Uni + Study · W0..W52 + Jan WiSe 26/27)
# ---------------------------------------------------------------------------
def _is_china_trip(d: datetime.date) -> bool:
    return datetime.date(2026, 11, 27) <= d <= datetime.date(2026, 12, 6)


# Mirror of the 53-week plan (W0..W52): weekday -> (km, kind_tag, label)
# kind_tag: 'E' | 'Q' | 'LR' | 'Rec' | 'Test' | 'Ultra' | 'Race'
WEEK_RUN_PLAN: Dict[int, Dict[int, Tuple[float, str, str]]] = {
    0: {},
    1: {4: (3.0, "E", "Easy Run"), 6: (5.0, "E", "Easy Run")},
    2: {1: (4.5, "E", "Easy Run"), 4: (4.5, "E", "Easy Run"), 6: (6.0, "E", "Easy Run")},
    3: {1: (6.0, "E", "Easy Run"), 2: (6.0, "E", "Easy Run"), 4: (7.0, "E", "Easy Run"), 6: (10.0, "LR", "Long Run")},
    4: {1: (7.0, "E", "Easy Run"), 2: (7.0, "E", "Easy Run"), 4: (8.0, "E", "Easy + Steigerungen"), 6: (12.0, "LR", "Long Run")},
    5: {1: (10.0, "Q", "3 × 6 Min Schwelle"), 2: (8.0, "E", "Easy Run"), 4: (9.0, "E", "Easy + Steigerungen"), 6: (14.0, "LR", "Long Run")},
    6: {1: (11.0, "Q", "8 × 45 s Berg"), 2: (9.0, "E", "Easy Run"), 4: (9.0, "Q", "5 km Steady"), 6: (16.0, "LR", "Long Run")},
    7: {1: (12.0, "Q", "3 × 8 Min Schwelle"), 2: (10.0, "E", "Easy Run"), 4: (10.0, "Q", "6 km @ MP"), 6: (18.0, "LR", "Long Run")},
    8: {1: (9.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (6.0, "E", "Easy + Steigerungen"), 6: (10.0, "Test", "Test 1 · 5-km-Zeitfahren")},
    9: {1: (12.0, "Q", "4 × 2 km Schwelle"), 2: (10.0, "E", "Easy Run"), 4: (11.0, "Q", "7 km Steady"), 6: (19.0, "LR", "Long Run")},
    10: {1: (13.0, "Q", "5 × 1.000 m VO2max"), 2: (10.0, "E", "Easy Run"), 4: (11.0, "Q", "2 × 4 km @ MP"), 6: (21.0, "LR", "Long Run")},
    11: {1: (14.0, "Q", "10 × 1 Min Berg"), 2: (11.0, "E", "Easy Run"), 4: (12.0, "Q", "8 km @ MP"), 6: (22.0, "LR", "Long Run")},
    12: {1: (10.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (8.0, "E", "Easy + Steigerungen"), 6: (16.0, "LR", "Long Run")},
    13: {1: (14.0, "Q", "3 × 3 km Schwelle"), 2: (11.0, "E", "Easy Run"), 4: (12.0, "Q", "2 × 4,5 km @ MP"), 6: (22.0, "LR", "Long Run")},
    14: {1: (14.0, "Q", "6 × 1.000 m VO2max"), 2: (12.0, "E", "Easy Run"), 4: (12.0, "Q", "12 km Progressiv"), 6: (24.0, "LR", "Long Run")},
    15: {1: (15.0, "Q", "2 × 4 km Schwelle"), 2: (12.0, "E", "Easy Run"), 4: (13.0, "Q", "9 km @ MP"), 6: (25.0, "LR", "Long Run")},
    16: {1: (10.0, "E", "Easy Run"), 2: (9.0, "E", "Easy Run"), 4: (9.0, "E", "Easy + Steigerungen"), 6: (18.0, "LR", "Long Run")},
    17: {1: (13.0, "Q", "3 × 3 km Schwelle"), 2: (10.0, "E", "Easy Run"), 4: (10.0, "E", "Easy + Steigerungen"), 5: (6.0, "Rec", "Recovery Run"), 6: (26.0, "LR", "Long Run (Hausrunde)")},
    18: {1: (14.0, "Q", "10 × 60 s Berg"), 2: (11.0, "E", "Easy Run"), 5: (14.0, "LR", "Back-to-Back 1"), 6: (28.0, "LR", "Back-to-Back 2")},
    19: {1: (14.0, "Q", "2 × 4 km Schwelle"), 2: (11.0, "E", "Easy Run"), 4: (10.0, "E", "Easy + Steigerungen"), 5: (7.0, "Rec", "Recovery Run"), 6: (30.0, "LR", "30 km (3 × Hausrunde)")},
    20: {1: (9.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (6.0, "E", "Easy + Steigerungen"), 6: (25.0, "Test", "Test 2 · Frankfurter Halbmarathon")},
    21: {1: (13.0, "Q", "3 × 10 Min Schwelle"), 2: (11.0, "E", "Easy Run"), 5: (15.0, "LR", "Back-to-Back 1"), 6: (30.0, "LR", "Back-to-Back 2")},
    22: {1: (14.0, "Q", "5 × 1.200 m VO2max"), 2: (11.0, "E", "Easy Run"), 4: (10.0, "E", "Easy + Steigerungen"), 5: (7.0, "Rec", "Recovery Run"), 6: (32.0, "LR", "Long Run 32 km")},
    23: {1: (14.0, "Q", "3 × 3 km Schwelle"), 2: (10.0, "E", "Easy Run"), 5: (16.0, "LR", "Back-to-Back 1"), 6: (32.0, "LR", "Back-to-Back 2")},
    24: {1: (10.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (8.0, "E", "Easy + Steigerungen"), 6: (20.0, "LR", "Long Run")},
    25: {1: (14.0, "Q", "2 × 15 Min Schwelle"), 2: (11.0, "E", "Easy Run"), 4: (9.0, "E", "Easy + Steigerungen"), 5: (7.0, "Rec", "Recovery Run"), 6: (34.0, "LR", "Long Run 34 km")},
    26: {1: (14.0, "Q", "3 × 3 km Schwelle"), 2: (10.0, "E", "Easy Run"), 5: (18.0, "LR", "Back-to-Back 1"), 6: (34.0, "LR", "Generalprobe · 34 km Hausrunde")},
    27: {1: (10.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (7.0, "E", "Easy + Steigerungen"), 6: (18.0, "LR", "Ultra-Taper 18 km")},
    28: {1: (7.0, "E", "Easy Run"), 2: (5.0, "E", "Easy Run"), 4: (4.0, "Rec", "Recovery Run"), 5: (60.0, "Ultra", "60-km-Projekt · 6 × 10 km Hausrunde")},
    29: {4: (5.0, "Rec", "Recovery Run"), 6: (8.0, "E", "Easy Run")},
    30: {1: (7.0, "E", "Easy Run"), 2: (6.0, "E", "Easy Run"), 4: (7.0, "E", "Easy + Steigerungen"), 6: (14.0, "LR", "Long Run")},
    31: {1: (12.0, "Q", "10 × 200 m Speed"), 2: (10.0, "E", "Easy Run"), 4: (11.0, "Q", "3 × 8 Min Schwelle"), 5: (6.0, "Rec", "Recovery Run"), 6: (20.0, "LR", "Long Run")},
    32: {1: (13.0, "Q", "6 × 800 m VO2max"), 2: (10.0, "E", "Easy Run"), 4: (12.0, "Q", "3 × 3 km Schwelle"), 5: (6.0, "Rec", "Recovery Run"), 6: (22.0, "LR", "Long Run")},
    33: {1: (10.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (8.0, "E", "Easy + Steigerungen"), 6: (18.0, "LR", "Long Run")},
    34: {1: (9.0, "E", "Easy Run"), 2: (8.0, "E", "Easy Run"), 4: (6.0, "E", "Easy + Steigerungen"), 6: (15.0, "Test", "Test 3 · 10-km-Zeitfahren")},
    35: {1: (14.0, "Q", "5 × 1.000 m VO2max"), 2: (11.0, "E", "Easy Run"), 4: (12.0, "Q", "8 km Steady"), 5: (6.0, "Rec", "Recovery Run"), 6: (24.0, "LR", "Long Run")},
    36: {1: (14.0, "Q", "3 × 3 km Schwelle"), 2: (11.0, "E", "Easy Run"), 4: (10.0, "E", "Easy + Steigerungen"), 5: (6.0, "Rec", "Recovery Run"), 6: (27.0, "LR", "LR + 10 km @ MP")},
    37: {1: (14.0, "Q", "6 × 1.000 m VO2max"), 2: (12.0, "E", "Easy Run"), 4: (14.0, "Q", "10 km @ MP"), 5: (6.0, "Rec", "Recovery Run"), 6: (28.0, "LR", "Long Run")},
    38: {1: (15.0, "Q", "2 × 4,5 km Schwelle"), 2: (12.0, "E", "Easy Run"), 4: (11.0, "E", "Easy + Steigerungen"), 5: (6.0, "Rec", "Recovery Run"), 6: (30.0, "LR", "LR + 12 km @ MP")},
    39: {1: (10.0, "E", "Easy Run"), 2: (9.0, "E", "Easy Run"), 4: (9.0, "E", "Easy + Steigerungen"), 6: (21.0, "LR", "Long Run")},
    40: {1: (15.0, "Q", "4 × 2,5 km Schwelle"), 2: (12.0, "E", "Easy Run"), 4: (15.0, "Q", "11 km @ MP"), 5: (6.0, "Rec", "Recovery Run"), 6: (30.0, "LR", "Long Run")},
    41: {1: (15.0, "Q", "5 × 1.200 m VO2max"), 2: (13.0, "E", "Easy Run"), 4: (11.0, "E", "Easy + Steigerungen"), 5: (7.0, "Rec", "Recovery Run"), 6: (32.0, "LR", "LR + 3 × 5 km @ MP")},
    42: {1: (16.0, "Q", "3 × 3,5 km Schwelle"), 2: (13.0, "E", "Easy Run"), 4: (16.0, "Q", "12 km @ MP"), 5: (6.0, "Rec", "Recovery Run"), 6: (32.0, "LR", "Long Run")},
    43: {1: (11.0, "E", "Easy Run"), 2: (9.0, "E", "Easy Run"), 4: (9.0, "E", "Easy + Steigerungen"), 6: (22.0, "LR", "Long Run")},
    44: {1: (16.0, "Q", "3 × 3 km @ 4:18"), 2: (13.0, "E", "Easy Run"), 4: (12.0, "E", "Easy + Steigerungen"), 5: (7.0, "Rec", "Recovery Run"), 6: (34.0, "LR", "LR + 16 km @ MP")},
    45: {1: (10.0, "E", "Easy Run"), 2: (9.0, "E", "Easy Run"), 4: (7.0, "E", "Easy + Steigerungen"), 6: (24.0, "Test", "Test 4 · 15-km-Formcheck")},
    46: {1: (16.0, "Q", "6 × 1.000 m @ 3:58"), 2: (14.0, "E", "Easy Run"), 4: (16.0, "Q", "12 km @ 4:35"), 5: (6.0, "Rec", "Recovery Run"), 6: (30.0, "LR", "Long Run")},
    47: {1: (16.0, "Q", "3 × 3 km @ 4:18"), 2: (14.0, "E", "Easy Run"), 4: (12.0, "E", "Easy + Steigerungen"), 5: (7.0, "Rec", "Recovery Run"), 6: (35.0, "LR", "Generalprobe · 35 km")},
    48: {1: (15.0, "Q", "3 × 3 km Schwelle"), 2: (12.0, "E", "Easy Run"), 4: (14.0, "Q", "10 km @ 4:35"), 5: (6.0, "Rec", "Recovery Run"), 6: (28.0, "LR", "Long Run")},
    49: {1: (13.0, "Q", "3 × 2 km Schwelle"), 2: (10.0, "E", "Easy Run"), 4: (10.0, "E", "Easy + Steigerungen"), 5: (5.0, "Rec", "Recovery Run"), 6: (24.0, "LR", "24 km inkl. 8 km @ 4:35")},
    50: {1: (11.0, "Q", "3 × 2 km Schwelle"), 2: (9.0, "E", "Easy Run"), 4: (10.0, "Q", "6 km @ 4:35"), 5: (5.0, "Rec", "Recovery Run"), 6: (17.0, "LR", "Taper Long Run 17 km")},
    51: {1: (9.0, "Q", "4 × 1 km Schwelle"), 2: (7.0, "E", "Easy Run"), 4: (8.0, "Q", "4 km @ 4:35"), 6: (12.0, "LR", "Letzter 12er locker")},
    52: {1: (7.0, "Q", "3 × 1 km @ 4:35 Dress-Run"), 2: (5.0, "E", "Easy Run"), 5: (3.0, "Rec", "Shakeout 3 km"), 6: (42.2, "Race", "Frankfurt Marathon · Sub-3:15")},
}


def _study_for_date(d: datetime.date) -> Optional[Dict[str, Any]]:
    iso = d.isoformat()
    if iso in STUDY_BY_DATE:
        return STUDY_BY_DATE[iso]
    # Cover January 2027 Endspurt (04.01.–29.01.2027) so .ics & CalDAV exports stay complete after Jan 3
    if datetime.date(2027, 1, 4) <= d <= datetime.date(2027, 1, 29):
        wd = d.weekday()
        if iso == "2027-01-26":
            return {
                "uni": ("10:15", "13:30", "Uni: Baubetrieb 2 & Wasser Abschluss-Vorlesung"),
                "blocks": [
                    {"id": "j_5_26", "subj": "Wasser", "dur": 90, "title": "Klausureingrenzung & Open-Book-Ordner finalisieren"},
                ],
            }
        if wd == 0:
            return {
                "uni": ("08:30", "11:45", "Uni: Verkehr 2"),
                "blocks": [
                    {"id": f"j_mo1_{iso}", "subj": "Verkehr", "dur": 60, "title": "Gleisbau & Fragenkatalog aktiv abfragen"},
                    {"id": f"j_mo2_{iso}", "subj": "Massivbau", "dur": 90, "title": "Altklausur auf Stoppuhr (120-Min.-Block)"},
                ],
            }
        if wd == 1:
            return {
                "uni": ("10:15", "13:30", "Uni: Baubetrieb 2"),
                "blocks": [
                    {"id": f"j_di1_{iso}", "subj": "Stahlbau", "dur": 90, "title": "Altklausur-Simulation (90-Min.-Stoppuhr)"},
                ],
            }
        if wd == 2:
            return {
                "uni": ("08:30", "13:30", "Uni: Stahlbau & Holzbau"),
                "blocks": [
                    {"id": f"j_mi1_{iso}", "subj": "Holzbau", "dur": 90, "title": "Altklausur-Simulation (90-Min.-Stoppuhr)"},
                ],
            }
        if wd == 3:
            return {
                "uni": None,
                "blocks": [
                    {"id": f"j_do1_{iso}", "subj": "Stahlbau", "dur": 90, "title": "Altklausur + Profiltabellen verfeinern"},
                    {"id": f"j_do2_{iso}", "subj": "Geotechnik", "dur": 90, "title": "Musterlösung (SS 22–24) auf Tempo rechnen"},
                ],
            }
        if wd == 4:
            return {
                "uni": None,
                "blocks": [
                    {"id": f"j_fr1_{iso}", "subj": "Verkehr", "dur": 60, "title": "Fragenkatalog Active Recall"},
                    {"id": f"j_fr2_{iso}", "subj": "Wasser", "dur": 90, "title": "Altklausur mit Open-Book-Ordner rechnen"},
                ],
            }
    return None


def generate_plan_schedule(
    start_date: Optional[datetime.date] = None,
    days_ahead: int = 35,
    knee_mode: str = "bike",
    bp_level: str = "none",
    fitbit_auto_easy: bool = False,
) -> List[Dict[str, Any]]:
    """Builds concrete daily planned slots (Gym, Cardio, Uni, Study) with concise 'why' explanations."""
    start = start_date or datetime.date.today()
    slots: List[Dict[str, Any]] = []

    for offset in range(days_ahead):
        d = start + datetime.timedelta(days=offset)
        iso = d.isoformat()
        wd = d.weekday()  # 0=Mo .. 6=So
        w = (d - PLAN_START).days // 7
        if w < 0 or w > 52:
            w_clamped = -1
        else:
            w_clamped = w
        is_today = (d == datetime.date.today())
        china = _is_china_trip(d)

        # 1. Morning Gym (Mo=OK1, Mi=Beine, Do=OK2) — skipped in China, W0, W28, W29, W52, or BP red/stop today
        has_gym = (
            not china
            and w_clamped >= 1
            and w_clamped not in (28, 29, 52)
            and wd in (0, 2, 3)
            and not (w_clamped == 51 and wd in (2, 3))
            and not (is_today and bp_level in ("red", "stop"))
        )
        if has_gym:
            if wd == 0:
                g_title = "Gym: OK 1 · Maximalkraft horizontal"
                g_dur = 40 if w_clamped >= 36 else 50
                g_why = "Morgens erledigt = Kopf frei; 4–6 Wdh. @ RIR 2 halten Kraft ohne unnötige Masse."
            elif wd == 2:
                if knee_mode != "run" or w_clamped <= 4:
                    g_title = "Gym: Beine · Meniskus-Safe & Sehnen"
                    g_dur = 35
                    g_why = "Max. 60° Kniewinkel schützt den rechten Meniskus, stärkt aber hintere Kette & Achillessehne voll."
                else:
                    g_title = "Gym: Beine · Maximalkraft & Sehnen"
                    g_dur = 30 if w_clamped >= 36 else 45
                    g_why = "Schwere Grundkraft am Mittwoch verbessert die Laufökonomie um 4–5 %."
            else:
                g_title = "Gym: OK 2 · Vertikal & Core"
                g_dur = 40 if w_clamped >= 36 else 45
                g_why = "Starker Rumpf & Rücken halten deine Laufhaltung ab km 32 sauber aufrecht."
            if is_today and bp_level == "yellow":
                g_title += " (BP-Schutz: 8–10 Wdh.)"
                g_why = "BP-Schutz aktiv (140–159): 8–10 Wdh. ohne Pressatmung vermeiden Blutdruckspitzen."
            slots.append({
                "uid": f"{UID_PREFIX}train-{iso}-gym{UID_DOMAIN}",
                "kind": "gym",
                "date": iso,
                "start": "06:15",
                "end": _from_min(_to_min("06:15") + g_dur),
                "duration_min": g_dur,
                "title": g_title,
                "why": g_why,
                "movable": True,
            })

        # 2. Cardio / Running / Bike (mirrors W0..W52 including B2B Saturdays, 60k Ultra & Marathon)
        run_spec = WEEK_RUN_PLAN.get(w_clamped, {}).get(wd) if w_clamped >= 0 else None
        base_km = run_spec[0] if run_spec else 0.0
        run_tag = run_spec[1] if run_spec else ""
        run_label = run_spec[2] if run_spec else ""

        if is_today and bp_level == "stop":
            slots.append({
                "uid": f"{UID_PREFIX}train-{iso}-cardio{UID_DOMAIN}",
                "kind": "cardio",
                "date": iso,
                "start": "17:00",
                "end": "17:30",
                "duration_min": 30,
                "title": "Trainingsstopp (Blutdruck ≥ 180/110) · Ruhe",
                "why": "Sicherheit zuerst: heute kein Sport, ruhig bleiben & nachmessen.",
                "movable": False,
            })
        elif is_today and bp_level == "red":
            slots.append({
                "uid": f"{UID_PREFIX}train-{iso}-cardio{UID_DOMAIN}",
                "kind": "cardio",
                "date": iso,
                "start": "17:00",
                "end": "17:30",
                "duration_min": 30,
                "title": "Lockerer Spaziergang (BP-Schutz Rot)",
                "why": "Bei ≥ 160/100 kein Krafttraining/Intervalle – ruhiges Gehen baut Druck ab.",
                "movable": True,
            })
        elif base_km > 0 and not china:
            apply_knee = (knee_mode != "run") and (1 <= w_clamped <= 8)
            if run_tag == "Ultra":
                c_start, c_dur = "08:00", 380
            elif run_tag == "Race":
                c_start, c_dur = "10:00", 200
            else:
                c_start = "09:30" if wd in (5, 6) else ("16:00" if wd in (0, 1, 2) else "15:30")
                c_dur = max(30, min(220, round(base_km * 6)))

            if apply_knee and knee_mode == "bike":
                bike_min = max(35, min(110, round(base_km * 5.5)))
                is_q = (run_tag in ("Q", "Test")) and not (fitbit_auto_easy or (is_today and bp_level == "yellow"))
                c_title = f"Spinning {'Z2/Z3' if is_q else 'Zone 2'} ({bike_min} Min)"
                c_why = (
                    "0 % Aufpralllast für den rechten Meniskus, aber 1:1 gleicher aerober Reiz für Herz & Mitochondrien."
                )
                c_dur = bike_min
            elif apply_knee and knee_mode == "reintro":
                c_title = "20 Min Walk/Run + 25 Min Rad Z2"
                c_why = (
                    "20 Min lockeres Walk/Run setzen einen dosierten, heilenden Knorpel-/Sehnenreiz ohne Überlastung; "
                    "25 Min Rad füllen danach gelenkschonend dein aerobes Volumen auf."
                )
                c_dur = 45
            else:
                downgrade_q = (run_tag in ("Q", "Test")) and (fitbit_auto_easy or (is_today and bp_level == "yellow"))
                if downgrade_q:
                    c_title = f"Easy Run ({base_km:g} km · Schutz-Z2 statt Q)"
                    c_why = "Automatische Schonung (Fitbit/BP): Ruhiges Zone-2-Tempo erhält Form ohne Spitzenlast."
                elif run_tag == "Ultra":
                    c_title = run_label
                    c_why = "Dein 60-km-Hausrunden-Abenteuer: mentale Stärke & tiefe aerobe Grundlage für Frankfurt."
                elif run_tag == "Race":
                    c_title = run_label
                    c_why = "Frankfurt Marathon Race Day: 52 Wochen kluger Aufbau zahlen sich aus!"
                elif run_tag == "Q":
                    c_title = f"{run_label} ({base_km:g} km)"
                    c_why = "Gezielter Qualitätsreiz für Schwelle/VO2max Richtung Sub-3:15."
                elif run_tag == "LR":
                    c_title = f"{run_label} ({base_km:g} km)"
                    c_why = "Baut Fettstoffwechsel, Kapillaren und Ermüdungsresistenz für späte Marathon-Kilometer auf."
                elif run_tag == "Test":
                    c_title = f"{run_label} ({base_km:g} km)"
                    c_why = "Kontrollierter Formtest zur objektiven Kalibrierung deiner VDOT-Trainingspaces."
                else:
                    c_title = f"{run_label} ({base_km:g} km · Zone 2)"
                    c_why = "Ruhiges Zone-2-Tempo stärkt Grundlagenausdauer und senkt langfristig den Blutdruck."
            slots.append({
                "uid": f"{UID_PREFIX}train-{iso}-cardio{UID_DOMAIN}",
                "kind": "cardio",
                "date": iso,
                "start": c_start,
                "end": _from_min(_to_min(c_start) + c_dur),
                "duration_min": c_dur,
                "title": c_title,
                "why": c_why,
                "movable": run_tag not in ("Ultra", "Race"),
            })

        # 3. Uni lectures & Study blocks (Nov/Dec + Jan 4–29)
        study_day = _study_for_date(d)
        if study_day:
            if study_day.get("uni"):
                u_start, u_end, u_title = study_day["uni"]
                slots.append({
                    "uid": f"{UID_PREFIX}uni-{iso}{UID_DOMAIN}",
                    "kind": "uni",
                    "date": iso,
                    "start": u_start,
                    "end": u_end,
                    "duration_min": _to_min(u_end) - _to_min(u_start),
                    "title": u_title,
                    "why": "Feste Vorlesung an der Frankfurt UAS.",
                    "movable": False,
                })
                cursor = _to_min(u_end) + 45  # 45 min lunch/commute buffer after Uni
            else:
                cursor = _to_min("09:30")

            for blk in study_day.get("blocks", []):
                dur = int(blk.get("dur", 60))
                day_busy = [(_to_min(s["start"]), _to_min(s["end"])) for s in slots if s["date"] == iso]
                placed_win = _find_free_slot_on_day(
                    day_busy,
                    dur,
                    [(cursor, 21 * 60 + 30), (8 * 60 + 30, 21 * 60 + 30)],
                    buffer_min=15,
                )
                if placed_win:
                    st_m, en_m = placed_win
                else:
                    st_m = min(cursor, 22 * 60 - dur)
                    en_m = st_m + dur
                slots.append({
                    "uid": f"{UID_PREFIX}study-{iso}-{blk['id']}{UID_DOMAIN}",
                    "kind": "study",
                    "subject": blk["subj"],
                    "block_id": blk["id"],
                    "date": iso,
                    "start": _from_min(st_m),
                    "end": _from_min(en_m),
                    "duration_min": dur,
                    "title": f"Lernen ({blk['subj']}): {blk['title']}",
                    "why": "Kleiner, klar begrenzter Lernblock (3 Mini-Schritte) gegen Überforderung.",
                    "movable": True,
                })
                cursor = en_m + 20

    return slots


# ---------------------------------------------------------------------------
# RFC 5545 .ics Parser & Builder
# ---------------------------------------------------------------------------
def _ics_escape(val: str) -> str:
    return (
        str(val or "")
        .replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _ics_unescape(val: str) -> str:
    return (
        str(val or "")
        .replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _fold_ics_line(line: str) -> str:
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts: List[str] = []
    cur = ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > 74:
            parts.append(cur)
            cur = " " + ch
        else:
            cur += ch
    if cur:
        parts.append(cur)
    return "\r\n".join(parts)


def build_ics_event(slot: Dict[str, Any]) -> str:
    d_clean = slot["date"].replace("-", "")
    s_clean = slot["start"].replace(":", "") + "00"
    e_clean = slot["end"].replace(":", "") + "00"
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    desc_parts = []
    if slot.get("why"):
        desc_parts.append(f"Warum: {slot['why']}")
    if slot.get("adapted_note"):
        desc_parts.append(f"Anpassung: {slot['adapted_note']}")
    desc = "\n".join(desc_parts) or "Phil's Daily OS"
    cat = "Training" if slot.get("kind") in ("gym", "cardio") else ("Uni" if slot.get("kind") == "uni" else "Studium")

    lines = [
        "BEGIN:VEVENT",
        f"UID:{slot['uid']}",
        f"DTSTAMP:{stamp}",
        f"DTSTART;TZID=Europe/Berlin:{d_clean}T{s_clean}",
        f"DTEND;TZID=Europe/Berlin:{d_clean}T{e_clean}",
        f"SUMMARY:{_ics_escape(slot['title'])}",
        f"DESCRIPTION:{_ics_escape(desc)}",
        f"CATEGORIES:{cat}",
        "END:VEVENT",
    ]
    return "\r\n".join(_fold_ics_line(ln) for ln in lines)


EUROPE_BERLIN_VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    "TZID:Europe/Berlin",
    "X-LIC-LOCATION:Europe/Berlin",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "TZNAME:CEST",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "TZNAME:CET",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
]

_RRULE_WD = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def build_ics_calendar(
    slots: List[Dict[str, Any]],
    cal_name: str = "Phil Daily OS · Training & Studium",
    for_caldav: bool = False,
) -> str:
    """
    Builds a valid RFC 5545 VCALENDAR including VTIMEZONE for Europe/Berlin.
    When `for_caldav=True`, omits `METHOD:PUBLISH` as required by RFC 4791 §4.1
    (Apple iCloud CalDAV rejects PUT objects containing METHOD).
    """
    header = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Phil Daily OS//Sub-3:15 & WiSe 26-27//DE",
        "CALSCALE:GREGORIAN",
    ]
    if not for_caldav:
        header.extend([
            "METHOD:PUBLISH",
            f"X-WR-CALNAME:{_ics_escape(cal_name)}",
            "X-WR-TIMEZONE:Europe/Berlin",
        ])
    body = [build_ics_event(s) for s in slots]
    return "\r\n".join(header + EUROPE_BERLIN_VTIMEZONE + body + ["END:VCALENDAR", ""])


def _resolve_tz(prop_name: str):
    m = re.search(r"TZID=([^;:]+)", prop_name, flags=re.IGNORECASE)
    if not m:
        return None
    tz_name = m.group(1).strip().strip('"').strip("'")
    if not tz_name:
        return None
    if tz_name.upper() in ("UTC", "GMT", "ETC/UTC", "ETC/GMT"):
        return datetime.timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name)
    except Exception:
        return None


def _parse_ics_dt(prop_name: str, val: str) -> Tuple[Optional[str], Optional[str], bool]:
    """Returns (YYYY-MM-DD, HH:MM, is_all_day) converted to Europe/Berlin time."""
    v = val.strip()
    if "VALUE=DATE" in prop_name.upper() or (len(v) == 8 and v.isdigit()):
        if len(v) >= 8:
            return f"{v[0:4]}-{v[4:6]}-{v[6:8]}", "00:00", True
        return None, None, False
    m = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$", v)
    if not m:
        return None, None, False
    y, mo, da, hh, mm, ss, z = m.groups()
    dt = datetime.datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss))
    if z == "Z":
        dt = dt.replace(tzinfo=datetime.timezone.utc).astimezone(BERLIN_TZ)
    else:
        src_tz = _resolve_tz(prop_name)
        if src_tz is not None:
            dt = dt.replace(tzinfo=src_tz).astimezone(BERLIN_TZ)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M"), False


def _parse_ics_duration_min(val: str) -> Optional[int]:
    """Parses RFC 5545 DURATION (e.g., PT1H30M, PT45M, P1D) into minutes."""
    m = re.match(r"^[+-]?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", val.strip().upper())
    if not m:
        return None
    w, d, h, mi, s = [int(x) if x else 0 for x in m.groups()]
    total = ((w * 7 + d) * 24 + h) * 60 + mi + (1 if s >= 30 else 0)
    return total if total > 0 else None


def _add_months(d: datetime.date, months: int) -> datetime.date:
    m_idx = (d.month - 1) + months
    y = d.year + m_idx // 12
    m = (m_idx % 12) + 1
    # Clamp day to last valid day of month
    next_m = datetime.date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
    max_d = (next_m - datetime.timedelta(days=1)).day
    return datetime.date(y, m, min(d.day, max_d))


def _expand_rrule_dates(
    start_d: datetime.date,
    rrule_str: str,
    window_start: datetime.date,
    window_end: datetime.date,
    exdates: set[str],
) -> List[datetime.date]:
    """Pure-Python RFC 5545 RRULE expander (DAILY, WEEKLY+BYDAY, MONTHLY, YEARLY, INTERVAL, COUNT, UNTIL)."""
    parts: Dict[str, str] = {}
    for seg in rrule_str.strip().upper().split(";"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            parts[k.strip()] = v.strip()

    freq = parts.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return [start_d] if (window_start <= start_d <= window_end and start_d.isoformat() not in exdates) else []

    try:
        interval = max(1, int(parts.get("INTERVAL", "1")))
    except ValueError:
        interval = 1

    max_count: Optional[int] = None
    if "COUNT" in parts:
        try:
            max_count = max(1, int(parts["COUNT"]))
        except ValueError:
            max_count = None

    until_d: Optional[datetime.date] = None
    if "UNTIL" in parts:
        u_date, _, _ = _parse_ics_dt("UNTIL", parts["UNTIL"])
        if u_date:
            try:
                until_d = datetime.date.fromisoformat(u_date)
            except Exception:
                until_d = None

    hard_end = min(window_end, until_d) if until_d else window_end
    if start_d > hard_end:
        return []

    bydays: List[int] = []
    if "BYDAY" in parts:
        for tok in parts["BYDAY"].split(","):
            code = tok.strip()[-2:]
            if code in _RRULE_WD:
                bydays.append(_RRULE_WD[code])
        bydays = sorted(set(bydays))

    results: List[datetime.date] = []
    emitted_total = 0

    if freq == "DAILY":
        # Fast-forward only when COUNT is not limiting
        cur = start_d
        if max_count is None and cur < window_start:
            skip = ((window_start - cur).days // interval) * interval
            cur = cur + datetime.timedelta(days=skip)
        guard = 0
        while cur <= hard_end and guard < 2000:
            guard += 1
            emitted_total += 1
            if cur >= window_start and cur.isoformat() not in exdates:
                results.append(cur)
            if max_count is not None and emitted_total >= max_count:
                break
            cur = cur + datetime.timedelta(days=interval)

    elif freq == "WEEKLY":
        days_of_week = bydays or [start_d.weekday()]
        week_mon = start_d - datetime.timedelta(days=start_d.weekday())
        if max_count is None and week_mon + datetime.timedelta(days=6) < window_start:
            weeks_skip = ((window_start - week_mon).days // (7 * interval))
            week_mon = week_mon + datetime.timedelta(days=weeks_skip * 7 * interval)
        guard = 0
        while week_mon <= hard_end and guard < 1000:
            guard += 1
            for wd in days_of_week:
                cand = week_mon + datetime.timedelta(days=wd)
                if cand < start_d:
                    continue
                if cand > hard_end:
                    break
                emitted_total += 1
                if cand >= window_start and cand.isoformat() not in exdates:
                    results.append(cand)
                if max_count is not None and emitted_total >= max_count:
                    return results
            week_mon = week_mon + datetime.timedelta(days=7 * interval)

    elif freq == "MONTHLY":
        step = 0
        while step < 600:
            cand = _add_months(start_d, step * interval)
            step += 1
            if cand > hard_end:
                break
            emitted_total += 1
            if cand >= window_start and cand.isoformat() not in exdates:
                results.append(cand)
            if max_count is not None and emitted_total >= max_count:
                break

    elif freq == "YEARLY":
        step = 0
        while step < 200:
            cand = _add_months(start_d, step * 12 * interval)
            step += 1
            if cand > hard_end:
                break
            emitted_total += 1
            if cand >= window_start and cand.isoformat() not in exdates:
                results.append(cand)
            if max_count is not None and emitted_total >= max_count:
                break

    return results


def parse_ics_events(
    ics_text: str,
    window_start: Optional[datetime.date] = None,
    window_end: Optional[datetime.date] = None,
) -> List[Dict[str, Any]]:
    """
    Parses RFC 5545 VEVENT blocks into structured event dicts:
    - Converts UTC and arbitrary IANA TZIDs (e.g. Asia/Shanghai) into Europe/Berlin time
    - Supports DURATION when DTEND is omitted
    - Expands multi-day all-day events and recurring RRULEs (honoring EXDATE) within [window_start, window_end]
    """
    if not ics_text:
        return []
    today = datetime.date.today()
    win_s = window_start or (today - datetime.timedelta(days=7))
    win_e = window_end or (today + datetime.timedelta(days=45))

    # RFC 5545 unfolding: CRLF or LF followed by single space or tab
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    events: List[Dict[str, Any]] = []
    in_event = False
    cur: Dict[str, str] = {}
    exdate_vals: List[Tuple[str, str]] = []

    for raw_line in unfolded.splitlines():
        line = raw_line.strip()
        if line == "BEGIN:VEVENT":
            in_event = True
            cur = {}
            exdate_vals = []
            continue
        if line == "END:VEVENT" and in_event:
            in_event = False
            if cur.get("STATUS", "").upper() == "CANCELLED":
                continue
            dtstart_key = next((k for k in cur if k == "DTSTART" or k.startswith("DTSTART;")), None)
            if not dtstart_key:
                continue
            s_date, s_time, all_day = _parse_ics_dt(dtstart_key, cur[dtstart_key])
            if not s_date:
                continue
            dtend_key = next((k for k in cur if k == "DTEND" or k.startswith("DTEND;")), None)
            dur_min: Optional[int] = None
            if dtend_key:
                e_date, e_time, _ = _parse_ics_dt(dtend_key, cur[dtend_key])
            elif "DURATION" in cur:
                dur_min = _parse_ics_duration_min(cur["DURATION"]) or 60
                if all_day:
                    span_days = max(1, dur_min // (24 * 60))
                    e_date = (datetime.date.fromisoformat(s_date) + datetime.timedelta(days=span_days)).isoformat()
                    e_time = "00:00"
                else:
                    e_date = s_date
                    e_time = _from_min(_to_min(s_time or "09:00") + dur_min)
            else:
                e_date, e_time = s_date, _from_min(_to_min(s_time or "09:00") + 60)

            uid = cur.get("UID", f"ext_{s_date}_{s_time}")
            title = _ics_unescape(cur.get("SUMMARY", "Termin"))
            desc = _ics_unescape(cur.get("DESCRIPTION", ""))

            exdates: set[str] = set()
            for ek, ev_raw in exdate_vals:
                for token in ev_raw.split(","):
                    ex_d, _, _ = _parse_ics_dt(ek, token)
                    if ex_d:
                        exdates.add(ex_d)

            d0 = datetime.date.fromisoformat(s_date)
            rrule = cur.get("RRULE", "").strip()
            if rrule:
                occ_dates = _expand_rrule_dates(d0, rrule, win_s, win_e, exdates)
            else:
                occ_dates = [d0]

            if all_day:
                d1 = datetime.date.fromisoformat(e_date) if e_date else (d0 + datetime.timedelta(days=1))
                # RFC 5545 all-day DTEND is exclusive
                span = max(1, min(30, (d1 - d0).days))
                for occ in occ_dates:
                    for i in range(span):
                        di = (occ + datetime.timedelta(days=i)).isoformat()
                        occ_uid = uid if (not rrule and span == 1) else f"{uid}#{di}"
                        events.append({
                            "uid": occ_uid,
                            "base_uid": uid,
                            "title": title,
                            "description": desc,
                            "date": di,
                            "start": "00:00",
                            "end": "23:59",
                            "all_day": True,
                            "is_dailyos": uid.startswith(UID_PREFIX),
                        })
            else:
                st_str = s_time or "09:00"
                if e_date == s_date and e_time and _to_min(e_time) > _to_min(st_str):
                    en_str = e_time
                else:
                    en_str = _from_min(_to_min(st_str) + (dur_min or 60))
                for occ in occ_dates:
                    di = occ.isoformat()
                    occ_uid = uid if not rrule else f"{uid}#{di}"
                    events.append({
                        "uid": occ_uid,
                        "base_uid": uid,
                        "title": title,
                        "description": desc,
                        "date": di,
                        "start": st_str,
                        "end": en_str,
                        "all_day": False,
                        "is_dailyos": uid.startswith(UID_PREFIX),
                    })
            continue

        if in_event and ":" in line:
            k, v = line.split(":", 1)
            # Uppercase property name ONLY, preserving original case of parameter values like TZID=Asia/Shanghai!
            if ";" in k:
                pname, pparams = k.split(";", 1)
                k_norm = pname.upper() + ";" + pparams
            else:
                k_norm = k.upper()
            if k_norm == "EXDATE" or k_norm.startswith("EXDATE;"):
                exdate_vals.append((k_norm, v))
            else:
                cur[k_norm] = v

    return events


# ---------------------------------------------------------------------------
# Smart Conflict Detection & Automatic Plan Adaptation Engine
# ---------------------------------------------------------------------------
def _find_free_slot_on_day(
    busy_intervals: List[Tuple[int, int]],
    duration_min: int,
    preferred_windows: List[Tuple[int, int]],
    buffer_min: int = 15,
) -> Optional[Tuple[int, int]]:
    for win_start, win_end in preferred_windows:
        cursor = win_start
        while cursor + duration_min <= win_end:
            conflict = False
            for bs, be in busy_intervals:
                if _overlaps(cursor, cursor + duration_min, bs, be, buffer_min=buffer_min):
                    cursor = max(cursor + 15, ((be + buffer_min + 14) // 15) * 15)
                    conflict = True
                    break
            if not conflict:
                return cursor, cursor + duration_min
    return None


def detect_and_resolve_conflicts(
    planned_slots: List[Dict[str, Any]],
    external_events: List[Dict[str, Any]],
    remote_dailyos_events: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    1. Honors manual user moves of `dailyos-*` events made inside Apple Calendar.
    2. Detects overlaps between external events and planned Gym / Cardio / Study slots.
    3. Automatically reschedules conflicting movable slots to conflict-free same-day or nearby-day windows,
       respecting China travel rest days, existing planned gym days (never 2 gym sessions on one day!),
       and future days' already-scheduled slots.
    """
    remote_by_uid = {e["base_uid"]: e for e in (remote_dailyos_events or []) if e.get("is_dailyos")}

    # Group external busy events by date
    ext_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for ev in external_events:
        if ev.get("is_dailyos"):
            continue
        ext_by_date.setdefault(ev["date"], []).append(ev)

    # First pass: clone slots and honor user moves from Apple Calendar
    working_slots: List[Dict[str, Any]] = []
    adaptations: List[Dict[str, Any]] = []

    for slot in planned_slots:
        s = dict(slot)
        rem = remote_by_uid.get(s["uid"])
        if rem and (rem["date"] != s["date"] or rem["start"] != s["start"]):
            old_date, old_start = s["date"], s["start"]
            s["date"] = rem["date"]
            s["start"] = rem["start"]
            s["end"] = rem["end"]
            s["user_moved"] = True
            s["adapted_note"] = f"Von dir in Apple Kalender verschoben ({old_date} {old_start} → {s['date']} {s['start']})"
            adaptations.append({
                "uid": s["uid"],
                "title": s["title"],
                "kind": s["kind"],
                "type": "user_moved",
                "original_date": old_date,
                "original_start": old_start,
                "new_date": s["date"],
                "new_start": s["start"],
                "new_end": s["end"],
                "conflict_with": "Manuell im Apple Kalender verschoben",
                "reason": s["adapted_note"],
            })
        working_slots.append(s)

    # Track occupied busy intervals per date (external + fixed uni + already placed slots)
    busy_by_date: Dict[str, List[Tuple[int, int]]] = {}
    all_day_blocked: Dict[str, str] = {}

    for d_iso, evs in ext_by_date.items():
        for ev in evs:
            if ev.get("all_day"):
                all_day_blocked[d_iso] = ev["title"]
            else:
                busy_by_date.setdefault(d_iso, []).append((_to_min(ev["start"]), _to_min(ev["end"])))

    # Lock non-movable slots (Uni, BP stop) & user-moved slots first
    for s in working_slots:
        if not s.get("movable") or s.get("user_moved"):
            busy_by_date.setdefault(s["date"], []).append((_to_min(s["start"]), _to_min(s["end"])))

    # Pre-index future planned gym dates & future planned slot intervals so cross-day shifts
    # never double-book a future day's Gym or collide with another day's already-planned sessions!
    planned_gym_dates: set[str] = {
        s["date"] for s in working_slots
        if s["kind"] == "gym" and s["date"] not in all_day_blocked
    }
    future_planned_by_date: Dict[str, List[Tuple[int, int]]] = {}
    for s in working_slots:
        if s.get("movable") and not s.get("user_moved") and s["date"] not in all_day_blocked:
            future_planned_by_date.setdefault(s["date"], []).append((_to_min(s["start"]), _to_min(s["end"])))

    # Second pass: resolve conflicts for movable slots (priority: gym -> cardio -> study)
    priority_order = {"uni": 0, "gym": 1, "cardio": 2, "study": 3}
    working_slots.sort(key=lambda x: (x["date"], priority_order.get(x["kind"], 9), x["start"]))

    final_slots: List[Dict[str, Any]] = []
    gym_dates_used: set[str] = set(planned_gym_dates)

    for s in working_slots:
        if not s.get("movable") or s.get("user_moved"):
            final_slots.append(s)
            continue

        d_iso = s["date"]
        s_min = _to_min(s["start"])
        e_min = _to_min(s["end"])
        dur = int(s["duration_min"])

        # Check conflict against external events on this date (plus already-placed slots!)
        conflict_title = all_day_blocked.get(d_iso)
        if not conflict_title:
            for ev in ext_by_date.get(d_iso, []):
                if _overlaps(s_min, e_min, _to_min(ev["start"]), _to_min(ev["end"]), buffer_min=10):
                    conflict_title = f"{ev['title']} ({ev['start']}–{ev['end']})"
                    break
        if not conflict_title:
            for bs, be in busy_by_date.get(d_iso, []):
                if _overlaps(s_min, e_min, bs, be, buffer_min=5):
                    conflict_title = "Überschneidung mit anderem Termin"
                    break

        if not conflict_title:
            busy_by_date.setdefault(d_iso, []).append((s_min, e_min))
            if s["kind"] == "gym":
                gym_dates_used.add(d_iso)
            final_slots.append(s)
            continue

        # Conflict detected! Try same-day replacement first (if not all-day blocked)
        if s["kind"] == "gym":
            pref = [(6 * 60, 9 * 60), (11 * 60 + 30, 14 * 60 + 30), (15 * 60, 20 * 60)]
        elif s["kind"] == "cardio":
            pref = [(14 * 60, 20 * 60 + 30), (6 * 60, 9 * 60), (11 * 60, 14 * 60)]
        else:
            pref = [(8 * 60 + 30, 13 * 60 + 30), (14 * 60, 21 * 60)]

        placed = False
        orig_date, orig_start = d_iso, s["start"]

        if d_iso not in all_day_blocked:
            found = _find_free_slot_on_day(busy_by_date.get(d_iso, []), dur, pref, buffer_min=15)
            if found:
                ns, ne = found
                s["start"] = _from_min(ns)
                s["end"] = _from_min(ne)
                s["adapted_note"] = f"Automatisch auf {s['start']}–{s['end']} verschoben (Konflikt: {conflict_title})"
                busy_by_date.setdefault(d_iso, []).append((ns, ne))
                if s["kind"] == "gym":
                    gym_dates_used.add(d_iso)
                adaptations.append({
                    "uid": s["uid"],
                    "title": s["title"],
                    "kind": s["kind"],
                    "type": "rescheduled_same_day",
                    "original_date": orig_date,
                    "original_start": orig_start,
                    "new_date": s["date"],
                    "new_start": s["start"],
                    "new_end": s["end"],
                    "conflict_with": conflict_title,
                    "reason": s["adapted_note"],
                })
                placed = True

        # Fallback: shift to next conflict-free non-China day (+1, +2, +3, -1, +4, -2)
        if not placed:
            base_dt = datetime.date.fromisoformat(d_iso)
            for shift_days in (1, 2, 3, -1, 4, -2):
                cand_dt = base_dt + datetime.timedelta(days=shift_days)
                cand_iso = cand_dt.isoformat()
                if _is_china_trip(cand_dt):
                    continue
                if cand_iso in all_day_blocked:
                    continue
                if s["kind"] == "gym" and cand_iso in gym_dates_used:
                    continue
                # Respect both already-placed intervals AND not-yet-processed planned slots on candidate day
                cand_busy = list(busy_by_date.get(cand_iso, []))
                if cand_iso > d_iso:
                    cand_busy.extend(future_planned_by_date.get(cand_iso, []))
                found = _find_free_slot_on_day(cand_busy, dur, pref, buffer_min=15)
                if found:
                    ns, ne = found
                    s["date"] = cand_iso
                    s["start"] = _from_min(ns)
                    s["end"] = _from_min(ne)
                    s["adapted_note"] = (
                        f"Automatisch auf {cand_dt.strftime('%d.%m.')} ({s['start']}–{s['end']}) verschoben "
                        f"(Konflikt am {base_dt.strftime('%d.%m.')}: {conflict_title})"
                    )
                    busy_by_date.setdefault(cand_iso, []).append((ns, ne))
                    if s["kind"] == "gym":
                        gym_dates_used.add(cand_iso)
                    adaptations.append({
                        "uid": s["uid"],
                        "title": s["title"],
                        "kind": s["kind"],
                        "type": "rescheduled_next_day",
                        "original_date": orig_date,
                        "original_start": orig_start,
                        "new_date": s["date"],
                        "new_start": s["start"],
                        "new_end": s["end"],
                        "conflict_with": conflict_title,
                        "reason": s["adapted_note"],
                    })
                    placed = True
                    break

        if not placed:
            s["adapted_note"] = f"Hinweis: Konflikt mit {conflict_title} – bitte manuell verschieben"
            adaptations.append({
                "uid": s["uid"],
                "title": s["title"],
                "kind": s["kind"],
                "type": "unresolved_conflict",
                "original_date": orig_date,
                "original_start": orig_start,
                "new_date": s["date"],
                "new_start": s["start"],
                "new_end": s["end"],
                "conflict_with": conflict_title,
                "reason": s["adapted_note"],
            })

        final_slots.append(s)

    final_slots.sort(key=lambda x: (x["date"], x["start"], x["uid"]))
    return {
        "slots": final_slots,
        "adaptations": adaptations,
        "external_events": [e for e in external_events if not e.get("is_dailyos")],
    }


# ---------------------------------------------------------------------------
# Real iCloud CalDAV Client (Two-Way · Multi-Calendar Pull + Writable Push)
# ---------------------------------------------------------------------------
class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ICloudCalDAVClient:
    """Minimal, dependency-free RFC 4791 CalDAV client for Apple iCloud Calendar."""

    BASE_URL = "https://caldav.icloud.com/"

    def __init__(self, apple_id: str, app_password: str, calendar_name: str = ""):
        self.apple_id = apple_id.strip()
        self.app_password = app_password.strip()
        self.calendar_name = calendar_name.strip()
        token = base64.b64encode(f"{self.apple_id}:{self.app_password}".encode("utf-8")).decode("ascii")
        self._auth = f"Basic {token}"
        self._opener = urllib.request.build_opener(_NoRedirectHandler)

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        max_redirects: int = 4,
    ) -> Tuple[int, str, Dict[str, str]]:
        cur_url = url
        for _ in range(max_redirects + 1):
            parsed = urllib.parse.urlparse(cur_url)
            hdrs = {"User-Agent": "PhilDailyOS-CalDAV/1.0"}
            if parsed.hostname and (parsed.hostname == "caldav.icloud.com" or parsed.hostname.endswith(".icloud.com")):
                hdrs["Authorization"] = self._auth
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(cur_url, data=body, method=method, headers=hdrs)
            try:
                with self._opener.open(req, timeout=20) as resp:
                    return resp.status, resp.read().decode("utf-8", errors="replace"), dict(resp.headers)
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 307, 308) and e.headers.get("Location"):
                    cur_url = urllib.parse.urljoin(cur_url, e.headers["Location"])
                    continue
                return e.code, e.read().decode("utf-8", errors="replace"), dict(e.headers)
            except Exception as e:
                return 0, str(e), {}
        return 508, "Too many redirects", {}

    def _parse_xml(self, txt: str) -> Tuple[Optional[ET.Element], Optional[str]]:
        try:
            return ET.fromstring(txt), None
        except ET.ParseError as e:
            return None, f"Unerwartete iCloud-Antwort (kein XML): {e}"

    def discover_calendars(self) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Discovers ALL VEVENT calendars in iCloud calendar-home-set."""
        prop_principal = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>'
        )
        st, txt, _ = self._request("PROPFIND", self.BASE_URL, prop_principal, {"Depth": "0", "Content-Type": "application/xml"})
        if st not in (200, 207):
            return [], f"iCloud Anmeldung fehlgeschlagen (HTTP {st}). Prüfe Apple-ID & App-spezifisches Passwort."
        root, xerr = self._parse_xml(txt)
        if xerr or root is None:
            return [], xerr
        ns = {
            "d": "DAV:",
            "c": "urn:ietf:params:xml:ns:caldav",
            "cs": "http://calendarserver.org/ns/",
        }
        princ_href = root.findtext(".//d:current-user-principal/d:href", namespaces=ns)
        if not princ_href:
            return [], "Konnte iCloud Principal-URL nicht ermitteln."
        princ_url = urllib.parse.urljoin(self.BASE_URL, princ_href)

        prop_home = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            b'<d:prop><c:calendar-home-set/></d:prop></d:propfind>'
        )
        st, txt, _ = self._request("PROPFIND", princ_url, prop_home, {"Depth": "0", "Content-Type": "application/xml"})
        if st not in (200, 207):
            return [], f"Konnte calendar-home-set nicht lesen (HTTP {st})."
        root, xerr = self._parse_xml(txt)
        if xerr or root is None:
            return [], xerr
        home_href = root.findtext(".//c:calendar-home-set/d:href", namespaces=ns)
        if not home_href:
            return [], "Kein iCloud calendar-home-set gefunden."
        home_url = urllib.parse.urljoin(princ_url, home_href)

        prop_cals = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:cs="http://calendarserver.org/ns/">'
            b'<d:prop><d:displayname/><d:resourcetype/><c:supported-calendar-component-set/></d:prop></d:propfind>'
        )
        st, txt, _ = self._request("PROPFIND", home_url, prop_cals, {"Depth": "1", "Content-Type": "application/xml"})
        if st not in (200, 207):
            return [], f"Konnte iCloud Kalenderliste nicht laden (HTTP {st})."
        root, xerr = self._parse_xml(txt)
        if xerr or root is None:
            return [], xerr

        calendars: List[Dict[str, Any]] = []
        for resp in root.findall(".//d:response", namespaces=ns):
            href = resp.findtext("d:href", namespaces=ns) or ""
            if resp.find(".//c:calendar", namespaces=ns) is None:
                continue
            # Skip scheduling inbox/outbox/notifications
            if (
                resp.find(".//c:schedule-inbox", namespaces=ns) is not None
                or resp.find(".//c:schedule-outbox", namespaces=ns) is not None
                or resp.find(".//cs:notification", namespaces=ns) is not None
            ):
                continue
            comps = [el.attrib.get("name", "").upper() for el in resp.findall(".//c:comp", namespaces=ns)]
            if comps and "VEVENT" not in comps:
                continue
            name = (resp.findtext(".//d:displayname", namespaces=ns) or "").strip()
            is_subscribed = (
                resp.find(".//cs:subscribed", namespaces=ns) is not None
                or any(tok in name.lower() for tok in ("feiertag", "holiday", "geburtstag", "birthday", "siri"))
            )
            full_url = urllib.parse.urljoin(home_url, href)
            calendars.append({"name": name, "url": full_url, "readonly": is_subscribed})

        if not calendars:
            return [], "Kein VEVENT-Kalender in iCloud gefunden."
        return calendars, None

    def pick_target_calendar(self, calendars: List[Dict[str, Any]]) -> Dict[str, Any]:
        if self.calendar_name:
            for cal in calendars:
                if cal["name"].lower() == self.calendar_name.lower():
                    return cal
        writable = [c for c in calendars if not c.get("readonly")]
        preferred_names = ("daily os", "training", "privat", "home", "personal", "kalender", "calendar")
        for pref in preferred_names:
            for cal in writable:
                if pref in cal["name"].lower():
                    return cal
        return writable[0] if writable else calendars[0]

    def discover_calendar_url(self) -> Tuple[Optional[str], Optional[str]]:
        cals, err = self.discover_calendars()
        if err or not cals:
            return None, err
        return self.pick_target_calendar(cals)["url"], None

    def fetch_events(self, cal_url: str, start_date: datetime.date, end_date: datetime.date) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        s_str = start_date.strftime("%Y%m%dT000000Z")
        e_str = (end_date + datetime.timedelta(days=1)).strftime("%Y%m%dT000000Z")
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            '<d:prop><d:getetag/><c:calendar-data/></d:prop>'
            '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
            f'<c:time-range start="{s_str}" end="{e_str}"/>'
            '</c:comp-filter></c:comp-filter></c:filter>'
            '</c:calendar-query>'
        ).encode("utf-8")
        st, txt, _ = self._request("REPORT", cal_url, body, {"Depth": "1", "Content-Type": "application/xml"})
        if st not in (200, 207):
            return [], f"CalDAV REPORT Fehler (HTTP {st})"
        root, xerr = self._parse_xml(txt)
        if xerr or root is None:
            return [], xerr
        ns = {"c": "urn:ietf:params:xml:ns:caldav"}
        all_events: List[Dict[str, Any]] = []
        for cal_data in root.findall(".//c:calendar-data", namespaces=ns):
            if cal_data.text:
                all_events.extend(parse_ics_events(cal_data.text, window_start=start_date, window_end=end_date))
        return all_events, None

    def push_slot(self, cal_url: str, slot: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        ics_doc = build_ics_calendar([slot], for_caldav=True)
        safe_uid = re.sub(r"[^A-Za-z0-9_.-]", "_", slot["uid"])
        target = cal_url.rstrip("/") + f"/{safe_uid}.ics"
        st, txt, _ = self._request(
            "PUT",
            target,
            ics_doc.encode("utf-8"),
            {"Content-Type": "text/calendar; charset=utf-8"},
        )
        if st in (200, 201, 204):
            return True, None
        return False, f"PUT {safe_uid} fehlgeschlagen (HTTP {st}): {txt[:120]}"


# ---------------------------------------------------------------------------
# Credentials & High-Level Sync Runner
# ---------------------------------------------------------------------------
def load_icloud_creds() -> Dict[str, str]:
    email = os.environ.get("ICLOUD_EMAIL", "").strip()
    pw = os.environ.get("ICLOUD_APP_PASSWORD", "").strip()
    cal = os.environ.get("ICLOUD_CALENDAR_NAME", "").strip()
    if email and pw:
        return {"email": email, "app_password": pw, "calendar_name": cal, "source": "env"}
    if ICLOUD_CRED_FILE.exists():
        try:
            d = json.loads(ICLOUD_CRED_FILE.read_text(encoding="utf-8"))
            if d.get("email") and d.get("app_password"):
                return {
                    "email": str(d["email"]).strip(),
                    "app_password": str(d["app_password"]).strip(),
                    "calendar_name": str(d.get("calendar_name", "")).strip(),
                    "source": "local_file",
                }
        except Exception:
            pass
    return {"email": "", "app_password": "", "calendar_name": cal, "source": "none"}


def save_icloud_creds(email: str, app_password: str, calendar_name: str = "") -> Dict[str, Any]:
    ICLOUD_CRED_FILE.write_text(
        json.dumps(
            {
                "email": email.strip(),
                "app_password": app_password.strip(),
                "calendar_name": calendar_name.strip(),
                "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return {"ok": True, "configured": True, "email": email.strip(), "calendar_name": calendar_name.strip()}


def _load_cached_icloud_data() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], str, Optional[str]]:
    if CALENDAR_JSON.exists():
        try:
            prev = json.loads(CALENDAR_JSON.read_text(encoding="utf-8"))
            ext = [e for e in (prev.get("external_events") or []) if e.get("source") != "app"]
            rem_dos = prev.get("remote_dailyos") or []
            return ext, rem_dos, str(prev.get("icloud_status") or "not_configured"), prev.get("icloud_error")
        except Exception:
            pass
    return [], [], "not_configured", None


def run_calendar_sync(
    knee_mode: str = "bike",
    bp_level: str = "none",
    fitbit_auto_easy: bool = False,
    local_external_events: Optional[List[Dict[str, Any]]] = None,
    push_to_icloud: bool = True,
    pull_from_icloud: bool = True,
    days_ahead: int = 35,
) -> Dict[str, Any]:
    """
    Runs calendar sync & conflict resolution:
    - Generates plan schedule for the rolling window
    - If `pull_from_icloud=True` and iCloud credentials exist: pulls ALL iCloud VEVENT calendars for conflict detection
    - If `pull_from_icloud=False` (fast local recompute on `/api/state/sync`): ZERO live network calls; reuses cached iCloud events
    - Merges any local in-app external appointments
    - Detects user moves & conflicts and automatically adapts the plan
    - If `push_to_icloud=True` and iCloud connected: pushes next 14 days via RFC 4791 CalDAV PUT
    - Writes `data/calendar.json` and `data/plan.ics`
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today()
    start_d = today - datetime.timedelta(days=2)
    end_d = today + datetime.timedelta(days=days_ahead)

    planned = generate_plan_schedule(
        start_date=start_d,
        days_ahead=days_ahead + 3,
        knee_mode=knee_mode,
        bp_level=bp_level,
        fitbit_auto_easy=fitbit_auto_easy,
    )

    creds = load_icloud_creds()
    icloud_configured = bool(creds["email"] and creds["app_password"])
    icloud_status = "not_configured"
    icloud_error: Optional[str] = None
    remote_dailyos: List[Dict[str, Any]] = []
    external_all: List[Dict[str, Any]] = []
    target_cal_url: Optional[str] = None
    target_cal_name: str = creds.get("calendar_name") or "Standard"
    pushed_count = 0
    client: Optional[ICloudCalDAVClient] = None

    if icloud_configured and pull_from_icloud:
        client = ICloudCalDAVClient(creds["email"], creds["app_password"], creds["calendar_name"])
        cals, err = client.discover_calendars()
        if err or not cals:
            icloud_status = "error"
            icloud_error = err or "Keine iCloud-Kalender gefunden."
        else:
            target = client.pick_target_calendar(cals)
            target_cal_url = target["url"]
            target_cal_name = target["name"] or target_cal_name
            seen_uids: set[str] = set()
            fetch_errors: List[str] = []
            for cal in cals:
                evs, err2 = client.fetch_events(cal["url"], start_d, end_d)
                if err2:
                    fetch_errors.append(f"{cal['name'] or 'Kalender'}: {err2}")
                    continue
                for ev in evs:
                    key = f"{ev.get('uid')}|{ev.get('date')}|{ev.get('start')}"
                    if key in seen_uids:
                        continue
                    seen_uids.add(key)
                    if ev.get("is_dailyos"):
                        remote_dailyos.append(ev)
                    else:
                        ev["source"] = "icloud"
                        ev["calendar"] = cal["name"]
                        external_all.append(ev)
            if fetch_errors and not external_all and not remote_dailyos:
                icloud_status = "error"
                icloud_error = "; ".join(fetch_errors[:2])
            else:
                icloud_status = "connected"
                if fetch_errors:
                    icloud_error = "Teil-Hinweis: " + "; ".join(fetch_errors[:2])
    elif icloud_configured and not pull_from_icloud:
        cached_ext, cached_rem_dos, prev_status, prev_err = _load_cached_icloud_data()
        external_all.extend(cached_ext)
        remote_dailyos.extend(cached_rem_dos)
        icloud_status = prev_status if prev_status != "not_configured" else "configured_cached"
        icloud_error = prev_err

    for lev in (local_external_events or []):
        external_all.append({
            "uid": lev.get("id", ""),
            "base_uid": lev.get("id", ""),
            "title": lev.get("title", "Termin"),
            "description": "",
            "date": lev.get("date", ""),
            "start": lev.get("start", "09:00"),
            "end": lev.get("end", "10:00"),
            "all_day": bool(lev.get("all_day", False)),
            "is_dailyos": False,
            "source": "app",
        })

    resolved = detect_and_resolve_conflicts(planned, external_all, remote_dailyos)

    if icloud_configured and icloud_status == "connected" and target_cal_url and push_to_icloud and client is not None:
        push_cutoff = (today + datetime.timedelta(days=14)).isoformat()
        push_errors: List[str] = []
        for sl in resolved["slots"]:
            if sl["date"] < today.isoformat() or sl["date"] > push_cutoff:
                continue
            if sl.get("user_moved"):
                continue
            ok, perr = client.push_slot(target_cal_url, sl)
            if ok:
                pushed_count += 1
            elif perr:
                push_errors.append(perr)
        if push_errors:
            icloud_error = f"Push-Fehler ({len(push_errors)}): {push_errors[0]}"
            if pushed_count == 0:
                icloud_status = "error"

    # Always generate fresh RFC 5545 .ics feed for 1-click import & Apple Calendar URL subscription!
    ics_text = build_ics_calendar(resolved["slots"], for_caldav=False)
    PLAN_ICS.write_bytes(ics_text.encode("utf-8"))

    payload = {
        "updated": datetime.datetime.now().strftime("%d.%m.%Y %H:%M Uhr"),
        "icloud_configured": icloud_configured,
        "icloud_status": icloud_status,
        "icloud_error": icloud_error,
        "calendar_name": target_cal_name,
        "pushed_count": pushed_count,
        "external_events": resolved["external_events"],
        "remote_dailyos": remote_dailyos,
        "adaptations": resolved["adaptations"],
        "slots": resolved["slots"],
    }
    CALENDAR_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Apple Calendar (iCloud CalDAV) Sync & .ics Generator")
    parser.add_argument("--ics-only", action="store_true", help="Generate data/plan.ics & data/calendar.json without iCloud push")
    parser.add_argument("--sync", action="store_true", help="Run full two-way sync (uses env vars or local icloud_credentials.json)")
    args = parser.parse_args()

    # Load user state & fitbit state if available so calendar respects knee mode & BP/Fitbit!
    knee_mode = "bike"
    bp_level = "none"
    auto_easy = False
    local_evs: List[Dict[str, Any]] = []
    try:
        import state_store
        st = state_store.load_state()
        knee_mode = (st.get("settings") or {}).get("knee_mode", "bike")
        local_evs = st.get("local_calendar_events") or []
        import bp_store
        bp_sum = bp_store.summarize_bp((st.get("blood_pressure") or {}).get("entries") or [])
        bp_level = (bp_sum.get("status") or {}).get("level", "none")
    except Exception:
        pass
    try:
        fb_file = DATA_DIR / "fitbit.json"
        if fb_file.exists():
            fb = json.loads(fb_file.read_text(encoding="utf-8"))
            auto_easy = bool(fb.get("auto_easy_override", False))
    except Exception:
        pass

    res = run_calendar_sync(
        knee_mode=knee_mode,
        bp_level=bp_level,
        fitbit_auto_easy=auto_easy,
        local_external_events=local_evs,
        push_to_icloud=not args.ics_only,
        pull_from_icloud=not args.ics_only,
    )
    print(json.dumps({
        "ok": True,
        "icloud_status": res["icloud_status"],
        "icloud_error": res["icloud_error"],
        "slots_count": len(res["slots"]),
        "external_events_count": len(res["external_events"]),
        "adaptations_count": len(res["adaptations"]),
        "pushed_count": res["pushed_count"],
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
