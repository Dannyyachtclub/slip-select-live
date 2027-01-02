#!/usr/bin/env python3
"""
export_status.py — SLIP SELECT / King's Court live-status exporter.

Reads the programme's authoritative records under ~/workspace/backtest/
(READ-ONLY) and writes status.json next to this script for the dashboard
website. Stdlib only. Defensive: any missing/unparseable source yields
nulls for that field, never a crash.

Run:  python3 export_status.py [--out PATH]
"""

import csv
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta

try:
    from zoneinfo import ZoneInfo
    EDMONTON = ZoneInfo("America/Edmonton")
except Exception:  # pragma: no cover — fall back to Edmonton time (UTC-6; Alberta stays on UTC-6 year-round in current tzdata)
    EDMONTON = timezone(timedelta(hours=-6))

BACKTEST = os.path.expanduser("~/workspace/backtest")


def _newest_backstop_status():
    """The capture-arm backstop's status file for the NEWEST
    slip that has one (2026-12-07 fix: this was pinned to slip
    54's file, so the health strip kept naming the retired
    slip-54 backstop after slip 55's took over). Display only —
    the newest slip's file wins; the slip-54 path remains the
    fallback if the folder holds none."""
    import glob as _glob
    folder = os.path.expanduser(
        "~/workspace/goals/torn-bet-selector/hidden_files")
    best = None
    for path in _glob.glob(os.path.join(
            folder, "arm_backstop_slip*_status.json")):
        m = re.search(r"arm_backstop_slip(\d+)_status\.json$", path)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), path)
    if best is not None:
        return best[1]
    return os.path.join(folder, "arm_backstop_slip54_status.json")


BACKSTOP_STATUS = _newest_backstop_status()
OUT_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status.json")
NEXT_VAULT_OPENING = "2026-12-01"

COURTS = ["Legacy", "Regime", "Quantum", "Selector", "Vanguard"]

LOG_FILES = {
    "Legacy": "mutation_loop_log_legacy.md",
    "Regime": "mutation_loop_log_regime.md",
    "Quantum": "mutation_loop_log_quantum.md",
    "Selector": "mutation_loop_log_selector.md",
    "Vanguard": "mutation_loop_log_vanguard.md",
    "Arena": "mutation_loop_log_arena.md",
    "Discovery": "discovery_loop_log.md",
    "Edge Finder": "edge_finder_log.md",
    "Loss Autopsy": "loss_autopsy_log.md",
    "Stakehunter": "stakehunter_log.md",
}

AGENT_ROLES = {
    "Legacy": "King — market-first picking court",
    "Regime": "Grand king — its pick is the card pick on every slip",
    "Quantum": "King — model-weighted picking court",
    "Selector": "King — chooses which king to follow, game by game",
    "Vanguard": "King — fragility-discount picking court",
    "Arena": "Proving court — exotic ideas fight here; never touches the kings",
    "Discovery": "Evolution search — breeds candidate kings (DEAP + Optuna)",
    "Edge Finder": "Hunts brand-new edges and files collector specs",
    "Loss Autopsy": "Studies the kings' losses to invent new rules",
    "Stakehunter": "Goblin banker — hunts stake-sizing rules (proposals only; flat 25m stays the scoreboard)",
    "Research Director": "Daily manager — assigns hunting grounds, issues stop orders",
}

SLIP_TRACKERS = {
    33: "data_badminton/tracking_slip33_nov17.md",
    34: "data_badminton/tracking_slip34_nov17.md",
    35: "data_badminton/tracking_slip35_nov18.md",
    36: "data_badminton/tracking_slip36_nov18.md",
    37: "data_badminton/tracking_slip37_nov19.md",
    38: "data_badminton/tracking_slip38_nov19.md",
}

SITE_DIR = os.path.dirname(os.path.abspath(__file__))
BANKROLL_CONFIG = os.path.join(SITE_DIR, "bankroll_config.json")
DEFAULT_BANKROLL_CONFIG = {"start_m": None, "reset_date": "2026-11-18"}

SLIP_JSONS = {
    33: ["slips/slip33.json", "slips/slip33_soccer.json"],
    34: ["slips/slip34.json"],
    35: ["slips/slip35.json"],
    36: ["slips/slip36.json"],
    37: ["slips/slip37.json"],
    38: ["slips/slip38.json"],
}

# The flat stake, in USD, of one "follow" on the hero card — the site
# hard-codes "$5" in its hero copy; the frozen status carries the same
# value in hero.stake_usd.
HERO_STAKE_USD = 5.0

_TRACKER_FILE_RE = re.compile(r"tracking_slip(\d+)(?:_.+)?\.md$")
_SLIP_JSON_FILE_RE = re.compile(r"slip(\d+)(?:_.+)?\.json$")


def discover_slips():
    """(trackers, jsons) for every slip found under BACKTEST, built from
    the hardcoded 33-38 maps above PLUS dynamic discovery: any
    data_badminton/tracking_slip<N>*.md and data_core/slips/slip<N>*.json
    actually present on disk is picked up automatically (slips 39-48 and
    beyond need no code change when their files are restored). Only slip
    numbers are parsed from filenames — no filename or date is invented.
    A hardcoded tracker path wins while its file exists; a discovered
    file replaces a hardcoded path whose file is missing. A slip locked
    only as JSON (no tracker file) maps to a None tracker: the tracker-
    only fields (tracker bet layer, tracker grade) then degrade to
    nulls, while everything the lock JSONs themselves carry — games,
    the JSON bet layer, chosen bets, lock status and date — is still
    ingested from those files."""
    trackers = dict(SLIP_TRACKERS)
    jsons = {n: list(rels) for n, rels in SLIP_JSONS.items()}
    try:
        names = sorted(os.listdir(os.path.join(BACKTEST, "data_badminton")))
    except OSError:
        names = []
    for name in names:
        m = _TRACKER_FILE_RE.match(name)
        if not m:
            continue
        n = int(m.group(1))
        cur = trackers.get(n)
        if cur is None or not os.path.exists(os.path.join(BACKTEST, cur)):
            trackers[n] = "data_badminton/" + name
    try:
        names = sorted(os.listdir(os.path.join(BACKTEST, "data_core", "slips")))
    except OSError:
        names = []
    for name in names:
        m = _SLIP_JSON_FILE_RE.match(name)
        if not m:
            continue
        n = int(m.group(1))
        rel = "slips/" + name
        jsons.setdefault(n, [])
        if rel not in jsons[n]:
            jsons[n].append(rel)
    for n in jsons:
        trackers.setdefault(n, None)
    return trackers, jsons


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def read_text(path, tail_bytes=None):
    """Read a text file (optionally only its tail). None if missing."""
    try:
        if tail_bytes is not None and os.path.getsize(path) > tail_bytes:
            with open(path, "rb") as fh:
                fh.seek(-tail_bytes, os.SEEK_END)
                raw = fh.read()
            text = raw.decode("utf-8", errors="replace")
            # drop the partial first line left by the tail cut
            nl = text.find("\n")
            return text[nl + 1:] if nl != -1 else text
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def clean(text):
    """Strip markdown decoration and collapse whitespace."""
    if not text:
        return ""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)   # links -> label
    text = text.replace("**", "").replace("`", "")
    text = re.sub(r"^#+\s*", "", text.strip())
    text = text.replace("|", "·")
    return re.sub(r"\s+", " ", text).strip(" ·-—")


def trunc140(text):
    text = clean(text)
    if len(text) <= 140:
        return text
    cut = text[:137].rsplit(" ", 1)[0]
    return (cut or text[:137]) + "…"


def num(s):
    return float(s.replace(",", "").replace("−", "-")) if s is not None else None


def money(s):
    return num(s)


def edmonton_iso(dt):
    return dt.astimezone(EDMONTON).isoformat()


def file_mtime_iso(path):
    try:
        return edmonton_iso(datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc))
    except OSError:
        return None


DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ ,T]+(\d{2}):(\d{2}))?")


def section_datetime(section_text, fallback_iso):
    m = DATE_RE.search(section_text[:400]) or DATE_RE.search(section_text)
    if not m:
        return fallback_iso
    date, hh, mm = m.group(1), m.group(2) or "00", m.group(3) or "00"
    return f"{date}T{hh}:{mm}:00-06:00"


# --------------------------------------------------------------------------
# kings — parse the LATEST crown entry per court from mutation_loop_state.md
# --------------------------------------------------------------------------

RECORD_RE = re.compile(r"(\d+)-(\d+),\s*priced\s*(\d+),\s*\+([\d,]+\.\d+)m,\s*\+([\d.]+)%")
DOG_RE = re.compile(
    r"[Dd]og(?:-pick)? line.{0,40}?(\d+) picks,\s*(\d+)-(\d+),\s*priced\s*(\d+),"
    r"\s*\+([\d,]+\.\d+)m,\s*\+([\d.]+)%")
STAMP_RE = re.compile(r"STAMP[^:]{0,40}:\s*(CLEAR|PROVISIONAL)")
CROWN_RE = re.compile(
    r"NEW (LEGACY|REGIME|QUANTUM|SELECTOR|VANGUARD) KING CROWNED\s*—\s*\**([A-Z0-9][A-Z0-9\-\.]+)")
# Mutation generations crown with the bare phrasing "NEW KING CROWNED — NAME"
# inside a line that begins "- <Court> R4-G### is done"; the court is the one
# named at the line's start. (Discovery lines use the CROWN_RE phrasing.)
CROWN_BARE_RE = re.compile(
    r"NEW KING CROWNED\s*—\s*\**([A-Z0-9][A-Z0-9\-\.]+)")
LINE_COURT_RE = re.compile(
    r"^-\s*(Legacy|Regime|Quantum|Selector|Vanguard)\s+R4-G\d+")


def _kings_from_court_state():
    """Fallback kings from the verified court record
    (data_core/court_state.json) when the loop state file itself is
    missing. Same field shape as the state-file parse; a field the
    court record does not carry (e.g. crowned_on) stays None —
    nothing is invented."""
    try:
        with open(os.path.join(BACKTEST, "data_core", "court_state.json"),
                  encoding="utf-8") as fh:
            data = json.load(fh)
        set_size = (data.get("source") or {}).get("set_size")
        out = {}
        for k in data.get("kings") or []:
            court = k.get("court")
            if court not in COURTS:
                continue
            out[court] = {
                "court": court,
                "name": k.get("name"),
                "grand_king": bool(k.get("grand_king")),
                "wins": k.get("wins"), "losses": k.get("losses"),
                "priced": k.get("priced"), "pnl_m": k.get("pnl_m"),
                "roi_pct": k.get("roi_pct"),
                "set_size": set_size if set_size is not None else (
                    k["wins"] + k["losses"]
                    if k.get("wins") is not None
                    and k.get("losses") is not None else None),
                "dog_line": k.get("dog_line"),
                "stamp": k.get("stamp_s16") or k.get("stamp"),
                "crowned_on": None,
            }
        return [out.get(c) for c in COURTS] if out else None
    except (OSError, ValueError, AttributeError):
        return None


def parse_kings():
    text = read_text(os.path.join(BACKTEST, "mutation_loop_state.md"))
    kings = {c: None for c in COURTS}
    if text is None:
        return _kings_from_court_state() or [kings[c] for c in COURTS]
    crown_lines = {}  # court -> (line_text, name); last match wins per court
    for line in text.split("\n"):
        found = []
        for m in CROWN_RE.finditer(line):
            if not re.search(r"\bNO\s*$", line[:m.start()]):  # negated mention
                found.append((m.start(), m.group(1).capitalize(), m.group(2)))
        bare = CROWN_BARE_RE.search(line)
        if bare and not re.search(r"\bNO\s*$", line[:bare.start()]):
            lc = LINE_COURT_RE.match(line)
            if lc:
                found.append((bare.start(), lc.group(1), bare.group(1)))
        if found:
            found.sort()
            _, court, name = found[-1]
            crown_lines[court] = (line, name)
    for court in COURTS:
        if court not in crown_lines:
            continue
        line, name = crown_lines[court]
        entry = {
            "court": court,
            "name": name,
            "grand_king": court == "Regime",
            "wins": None, "losses": None, "priced": None,
            "pnl_m": None, "roi_pct": None, "set_size": None,
            "dog_line": None, "stamp": None, "crowned_on": None,
        }
        start = line.find(name)
        rec = RECORD_RE.search(line, start)
        if rec:
            entry["wins"] = int(rec.group(1))
            entry["losses"] = int(rec.group(2))
            entry["priced"] = int(rec.group(3))
            entry["pnl_m"] = num(rec.group(4))
            # The ROI printed in the state line can carry typos (the G415
            # line prints the superseded +63.17% beside the corrected
            # +63.22%); the defensible figure is computed from the parsed
            # P&L over flat-25m stakes: roi = pnl / (priced x 25).
            if entry["pnl_m"] is not None and entry["priced"]:
                entry["roi_pct"] = round(
                    entry["pnl_m"] / (entry["priced"] * 25) * 100, 2)
            else:
                entry["roi_pct"] = num(rec.group(5))
            rest = line[rec.end():]
            sz = re.search(r"on the (\d+)-game set", rest)
            if sz:
                entry["set_size"] = int(sz.group(1))
            else:  # every game on the set receives a pick: W+L is the set size
                entry["set_size"] = entry["wins"] + entry["losses"]
            dog = DOG_RE.search(rest)
            if dog:
                entry["dog_line"] = {
                    "picks": int(dog.group(1)),
                    "wins": int(dog.group(2)),
                    "losses": int(dog.group(3)),
                    "priced": int(dog.group(4)),
                    "pnl_m": num(dog.group(5)),
                    "roi_pct": num(dog.group(6)),
                }
            stamp = STAMP_RE.search(line, start)
            if stamp:
                entry["stamp"] = stamp.group(1)
        # crown date: the engine-backup stamp in the crown line is exact
        # (engine.py.bak-discovery-YYYYMMDD-HHMM); else a "(loop, DATE)" tag
        # near the line start; else leave null — later dates in the line are
        # usually the vault opening, NOT the crown date.
        bak = re.search(r"bak-discovery-(\d{4})(\d{2})(\d{2})", line)
        if bak:
            entry["crowned_on"] = f"{bak.group(1)}-{bak.group(2)}-{bak.group(3)}"
        else:
            d = DATE_RE.search(line[:200])
            if d:
                entry["crowned_on"] = d.group(1)
        kings[court] = entry
    return [kings[c] for c in COURTS]


# --------------------------------------------------------------------------
# loss-autopsy challengers — from loss_autopsy_log.md candidate tables
# --------------------------------------------------------------------------

AUTOPSY_MECHANISMS = {
    "L&S-CONSENSUS": ("When the grand king picks the underdog but Legacy and the "
                      "Selector both pick the favourite, drop the dog pick and follow them."),
    "LONE-DOG": ("When the grand king picks the underdog and at most one of the other "
                 "four kings agrees with it, switch to the favourite."),
}

AUTOPSY_ROW_RE = re.compile(
    r"\|\s*(AUTOPSY-\d+)\s+([A-Z0-9&\-\(\)≤→ ]+?)\s*(?:selector|veto|VETO)?\s*\|"
    r"\s*\d+\s*\|\s*\*\*(\d+)-(\d+),\s*\+([\d,]+\.\d+)m,\s*\+([\d.]+)%\*\*")


def parse_autopsy_challengers():
    text = read_text(os.path.join(BACKTEST, "loss_autopsy_log.md"))
    out = []
    if text is None:
        return out
    seen = {}
    for m in re.finditer(
            r"\|\s*(AUTOPSY-\d+)\s+([^|]{3,80}?)\|\s*\d+\s*\|\s*"
            r"\*\*(\d+)-(\d+),\s*\+([\d,]+\.\d+)m,\s*\+([\d.]+)%\*\*", text):
        cid, raw_name = m.group(1), clean(m.group(2))
        if "GATE-CLEARING" not in text[m.end():m.end() + 400]:
            continue
        mech = None
        for key, words in AUTOPSY_MECHANISMS.items():
            if key in raw_name.upper():
                mech = words
                break
        seen[cid] = {
            "id": cid,
            "name": raw_name,
            "mechanism": mech or raw_name,
            "wins": int(m.group(3)),
            "losses": int(m.group(4)),
            "pnl_m": num(m.group(5)),
            "roi_pct": num(m.group(6)),
            "status": "gate-clearing challenger (not crowned)",
        }
    return [seen[k] for k in sorted(seen)]


# --------------------------------------------------------------------------
# activity feed — most recent dated sections across all loop logs
# --------------------------------------------------------------------------

def split_sections(text):
    """Split markdown on level-2 headers; '## GENERATION VERDICT' blocks are
    merged into the generation section above them."""
    sections, cur = [], None
    for line in text.split("\n"):
        if line.startswith("## "):
            if "GENERATION VERDICT" in line and cur is not None:
                cur[1].append(line)
                continue
            if cur is not None:
                sections.append(cur)
            cur = [line[3:].strip(), []]
        elif cur is not None:
            cur[1].append(line)
    if cur is not None:
        sections.append(cur)
    return [(h, "\n".join(body)) for h, body in sections]


def first_paragraph(body, start=0):
    chunk = body[start:]
    for para in re.split(r"\n\s*\n", chunk):
        para = clean(para)
        if len(para) >= 25:
            return para
    return ""


def summarise(agent, header, body):
    """One short, factual line for a log section."""
    if agent in COURTS or agent == "Vanguard":
        v = re.search(r"GENERATION VERDICT[^\n]*\n+(.{40,}?)(?:\n\s*\n|$)", body, re.S)
        if v:
            return trunc140(v.group(1))
        m = re.search(r"(NO NEW KING[^\n]{20,200}|NEW \w+ KING CROWNED[^\n]{0,160})", body)
        if m:
            return trunc140(m.group(1))
    if agent == "Discovery":
        v = re.search(r"OUTCOME[^\n]*\n+(.{40,}?)(?:\n\s*\n|$)", body, re.S)
        if v:
            para = clean(v.group(1))
            sentences = re.split(r"(?<=[.!?])\s+", para)
            for i, s in enumerate(sentences):
                if "NO CROWN" in s.upper() or "CROWNED" in s.upper():
                    return trunc140(" ".join(sentences[i:i + 2]))
            return trunc140(para)
        m = re.search(r"(NO CROWN[^\n]{0,160}|NEW \w+ KING CROWNED[^\n]{0,160})", body)
        if m:
            return trunc140(m.group(1))
    if agent == "Arena":
        v = re.search(r"VERDICT:\s*(.{40,}?)(?:\n\s*\n|$)", body, re.S)
        if v:
            return trunc140("Verdict: " + v.group(1))
    if agent == "Edge Finder":
        if "FILING" in header.upper():
            return trunc140("Filed " + clean(header).replace("ARENA FILING — ", ""))
        v = re.search(r"###\s*5\.\s*DISPOSITION\s*\n+(.{40,}?)(?:\n\s*\n|$)", body, re.S)
        if v:
            return trunc140(v.group(1))
    if agent == "Loss Autopsy":
        m = re.search(r"(AUTOPSY-\d+ [^|\n]{10,120}GATE-CLEARING CHALLENGER[^\n]{0,60})", body)
        if m:
            return trunc140(m.group(1))
        v = re.search(r"What Cycle \d+ actually found\s*\n+(.{40,}?)(?:\n\s*\n|$)", body, re.S)
        if v:
            return trunc140(v.group(1))
    return trunc140(first_paragraph(body) or header)


def event_kind(header, summary):
    blob = (header + " " + summary).upper()
    if "KING CROWNED" in blob:
        return "crown"
    if "GATE-REFUSED" in blob or "GATE-REFUSAL" in blob:
        return "gate-refusal"
    if "CHALLENGER" in blob:
        return "challenger"
    if "FILING" in blob or "FILED" in blob:
        return "filing"
    if "GRADED" in blob:
        return "grading"
    return "generation"


HEADER_PATTERNS = {
    "Legacy": r"^(Legacy\s+)?R4-G\d+",
    "Regime": r"^(Regime\s+)?R4-G\d+",
    "Quantum": r"^(Quantum\s+)?R4-G\d+",
    "Selector": r"^(SELECTOR\s+)?R4-G\d+",
    "Vanguard": r"^(Vanguard\s+)?R4-G\d+",
    "Arena": r"^Arena G\d+",
    "Discovery": r"^CYCLE \d+",
    "Edge Finder": r"^(CYCLE 2026|ARENA FILING)",
    "Loss Autopsy": r"^CYCLE \d+ —",
    "Stakehunter": r"^CYCLE \d+ —",
}


def generation_dates():
    """Map 'R4-G411' / 'Arena G143' -> date, from the state file's dated
    one-line run entries (court log sections themselves carry no run date)."""
    text = read_text(os.path.join(BACKTEST, "mutation_loop_state.md"),
                     tail_bytes=1_500_000)
    dates = {}
    if text is None:
        return dates
    for m in re.finditer(r"(R4-G\d+|Arena G\d+)[^\n]{0,80}?\(loop, (\d{4}-\d{2}-\d{2})\)", text):
        dates[m.group(1)] = m.group(2)
    for m in re.finditer(r"(R4-G\d+|Arena G\d+)[^\n]{0,80}?\((\d{4}-\d{2}-\d{2}), loop\)", text):
        dates.setdefault(m.group(1), m.group(2))
    return dates


def parse_activity(limit=30, per_log=6):
    gen_dates = generation_dates()
    events, seen = [], set()
    seq = 0
    for agent, fname in LOG_FILES.items():
        path = os.path.join(BACKTEST, fname)
        text = read_text(path, tail_bytes=900_000)
        if text is None:
            continue
        fallback = file_mtime_iso(path)
        # A missing header pattern must degrade to "no events", never raise.
        pat = re.compile(HEADER_PATTERNS.get(agent, r"^$"))
        picked = [(h, b) for h, b in split_sections(text) if pat.search(h)]
        for header, body in picked[-per_log:]:
            summary = summarise(agent, header, body)
            if not summary:
                continue
            title = trunc140(header)
            if (agent, title) in seen:
                continue
            seen.add((agent, title))
            # timestamp: a real clock time in the header wins; then the
            # state file's date for this generation; then a header date;
            # then the log's mtime. Date-only stamps sit at 00:00.
            at = None
            hm = DATE_RE.search(header)
            if hm and hm.group(2):
                at = f"{hm.group(1)}T{hm.group(2)}:{hm.group(3)}:00-06:00"
            if at is None:
                gid = re.search(r"(R4-G\d+|Arena G\d+)", header)
                if gid and gid.group(1) in gen_dates:
                    at = f"{gen_dates[gid.group(1)]}T00:00:00-06:00"
                elif hm:
                    at = f"{hm.group(1)}T00:00:00-06:00"
                else:
                    at = fallback
            seq += 1
            events.append({
                "agent": agent,
                "kind": event_kind(header, summary),
                "title": title,
                "summary": summary,
                "at": at,
                "_seq": seq,
            })
    events.sort(key=lambda e: (e["at"] or "", e["_seq"]), reverse=True)
    for e in events:
        e.pop("_seq", None)
    return events[:limit]


# --------------------------------------------------------------------------
# slips — status + bet layer from the trackers
# --------------------------------------------------------------------------

def _grab(pattern, text, flags=0):
    m = re.search(pattern, text, flags)
    return m if m else None


def parse_slip(number, relpath):
    text = read_text(os.path.join(BACKTEST, relpath)) if relpath else None
    slip = {
        "number": number, "status": None, "games": None,
        "grand_pick": None, "confidence_bet": None,
        "underdog_desk": None, "draw_desk": None,
        "results": None, "user_bets": None,
    }
    if text is None:
        # No tracker file: a slip locked only in the JSON bet-layer
        # form (the early-lock lane writes no tracker) still records
        # its headline calls in the lock files. Fall through with an
        # empty tracker text — every tracker regex below finds
        # nothing — so the JSON bet-layer fill at the end of this
        # function still runs, instead of returning an all-null
        # placeholder slip.
        text = ""
    first_line = text.split("\n", 1)[0]
    counts = [int(x) for x in re.findall(r"\((\d+)(?:\s*new)?\s*games?\)", first_line)]
    if not counts:
        counts = [int(x) for x in re.findall(r"\((\d+)\)", first_line)]
    if counts:
        slip["games"] = sum(counts)
    m = _grab(r"\*\*STATUS: ([A-Z][A-Z\-]+)", text)
    if m:
        slip["status"] = m.group(1)

    m = _grab(r"GRAND PICK — BET: ([^,]+), small (\d+)m @ ([\d.]+)", text)
    if m:
        slip["grand_pick"] = {"selection": m.group(1).strip(),
                              "stake_m": int(m.group(2)), "price": float(m.group(3))}
    m = _grab(r"CONFIDENCE BET \(v1\.1[^)]*\): ([^,]+), (\d+)m @ ([\d.]+)", text)
    if m:
        slip["confidence_bet"] = {"selection": m.group(1).strip(),
                                  "stake_m": int(m.group(2)), "price": float(m.group(3))}
    m = _grab(r"UNDERDOG DESK #(\d+) \(paper[^)]*\): ([^@]+)@ ([\d.]+)", text)
    if m:
        slip["underdog_desk"] = {"pick_no": int(m.group(1)),
                                 "selection": m.group(2).strip(),
                                 "price": float(m.group(3)), "paper": True}
    m = _grab(r"DRAW DESK #(\d+) \(paper[^)]*\): ([^@]+)@ ([\d.]+)", text)
    if m:
        slip["draw_desk"] = {"pick_no": int(m.group(1)),
                             "selection": m.group(2).strip(),
                             "price": float(m.group(3)), "paper": True}

    # graded results (only from the Results part of the tracker)
    ridx = text.find("## Results")
    graded_part = text[ridx:] if ridx != -1 else ""
    results = {}
    if graded_part:
        m = _grab(r"GRAND PICK / chosen bet: .*?— (WON|LOST)\.?\*\*.*?\*\*([+\-−][\d.]+)m",
                  graded_part, re.S)
        if m:
            results["grand_pick"] = {"result": m.group(1), "pnl_m": money(m.group(2))}
        m = _grab(r"CONFIDENCE BET \(v1\.1[^)]*\): .*?— (WON|LOST)\.?\*\*.*?\*\*([+\-−][\d.]+)m",
                  graded_part, re.S)
        if m:
            results["confidence_bet"] = {"result": m.group(1), "pnl_m": money(m.group(2))}
        m = _grab(r"UNDERDOG DESK #\d+ \(paper\): .*?— (WON|LOST)\.?\*\*.*?\*\*([+\-−][\d.]+)m",
                  graded_part, re.S)
        if m:
            results["underdog_desk"] = {"result": m.group(1), "pnl_m": money(m.group(2))}
        m = _grab(r"DRAW DESK #\d+ \(paper\): .*?— (WON|LOST)\.?\*\*.*?([+\-−][\d.]+)m paper",
                  graded_part, re.S)
        if m:
            results["draw_desk"] = {"result": m.group(1), "pnl_m": money(m.group(2))}
        king_records = {}
        best = None
        for km in re.finditer(
                r"\*\*(Legacy|Regime|Quantum|Selector|Vanguard) \([^)]*\)(?:\*\*)?"
                r"[^\n]*?[—→] (?:\*\*)?(\d+)-(\d+), ([+\-−][\d.]+)m paper\.?\*\*", graded_part):
            king_records[km.group(1)] = {
                "wins": int(km.group(2)), "losses": int(km.group(3)),
                "pnl_m": money(km.group(4))}
            line_end = graded_part.find("\n", km.start())
            if "best line" in graded_part[km.start():line_end + 400]:
                best = km.group(1)
        if king_records:
            results["king_records"] = king_records
        if best:
            results["best_king"] = best
    if slip["status"] == "PART-GRADED":
        ids = set(re.findall(
            r"^\| (S\d+-\d+) \|[^|]*\d+[-–]\d+[^|]*\|(?:[^|]*\|)*?\s*\*\*(?:WON|LOST)\*\*",
            text, re.M))
        results["graded_games"] = len(ids) if ids else None
    if results:
        slip["results"] = results

    # the user's own bets (Slip #35 section)
    uidx = text.find("User's own bets")
    if uidx != -1:
        bets = []
        for line in text[uidx:].split("\n")[1:]:
            if not line.startswith("- "):
                if bets:
                    break
                continue
            m = re.match(r"- ([^—]+) — (?:(\d+)m|amount NOT stated[^@]*) @ ([\d.]+)", line)
            if m:
                bets.append({"selection": m.group(1).strip(),
                             "stake_m": int(m.group(2)) if m.group(2) else None,
                             "price": float(m.group(3))})
        if bets:
            slip["user_bets"] = bets

    # slips locked in the JSON bet-layer form record the same headline
    # calls in the lock file; fill whatever the tracker regexes above
    # did not find (never overwrite a tracker-read value).
    json_layer, _json_ledger, _json_fires = parse_json_bet_layer(number)
    gp = json_layer.get("GRAND PICK")
    if slip["grand_pick"] is None and gp:
        slip["grand_pick"] = {"selection": gp["selection"],
                              "stake_m": gp["stake_m"],
                              "price": gp["price"]}
    ud = json_layer.get("UNDERDOG DESK")
    if slip["underdog_desk"] is None and ud:
        slip["underdog_desk"] = {"pick_no": ud["pick_no"],
                                 "selection": ud["selection"],
                                 "price": ud["price"], "paper": True}
    dd = json_layer.get("DRAW DESK")
    if slip["draw_desk"] is None and dd:
        slip["draw_desk"] = {"pick_no": dd["pick_no"],
                             "selection": dd["selection"],
                             "price": dd["price"], "paper": True}
    if slip["status"] is None:
        # the tracker states the status where a tracker exists; a
        # slip locked only as JSON has none, so take the status its
        # own lock record (slip<N>_LOCKED.json) carries.
        slip["status"] = parse_lock_status(number)
    return slip


# --------------------------------------------------------------------------
# bets board + bankroll — games tables, results tables, bet layer, user bets
# --------------------------------------------------------------------------

BET_KIND_ORDER = ["GRAND PICK", "CONFIDENCE", "UNDERDOG DESK", "DRAW DESK", "USER BET"]
RESULT_KEY = {"GRAND PICK": "grand_pick", "CONFIDENCE": "confidence_bet",
              "UNDERDOG DESK": "underdog_desk", "DRAW DESK": "draw_desk"}
TIME_CELL_RE = re.compile(r"^\d{1,2}:\d{2}$")
SCORE_RE = re.compile(r"\d+\s*[-–]\s*\d+")


def load_bankroll_config():
    """Reset-bankroll config; created with a null start if absent (the user
    sets the amount later — null is handled everywhere downstream)."""
    try:
        with open(BANKROLL_CONFIG, encoding="utf-8") as fh:
            cfg = json.load(fh)
        if isinstance(cfg, dict) and cfg.get("reset_date"):
            cfg.setdefault("start_m", None)
            return cfg
    except (OSError, ValueError):
        pass
    cfg = dict(DEFAULT_BANKROLL_CONFIG)
    try:
        with open(BANKROLL_CONFIG, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
    except OSError:
        pass
    return cfg


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_games_table(text):
    """game_id -> {game, time, league, pick, bet_call} from the frozen-prices
    table (rows whose second cell is a HH:MM tip time; results-table rows are
    excluded by that same test). The card pick is the table's bold cell — it
    precedes the bet-call cell, which may also be bold."""
    games = {}
    if not text:
        return games
    for line in text.split("\n"):
        if not line.startswith("| S"):
            continue
        cells = _cells(line)
        if (len(cells) >= 5 and re.match(r"^S\d+-\d+$", cells[0])
                and TIME_CELL_RE.match(cells[1])):
            pick = None
            for c in cells:
                if "**" in c:
                    pick = clean(c)
                    break
            games[cells[0]] = {"game": clean(cells[3]), "time": cells[1],
                               "league": clean(cells[2]), "pick": pick,
                               "bet_call": clean(cells[-1])}
    return games


SPORT_WORDS = ["Basketball", "Soccer", "Tennis", "Handball", "Volleyball",
               "Baseball", "Ice Hockey", "Badminton"]


def _lock_rank(number, rel):
    """Merge preference for slip JSON consumers: trait/research sidecars
    (venueday, totals, age, ...) may add games or fields, but they carry
    no card pick or moneylines for the games they mirror, so the slip's
    primary locks must be read LAST and win game-by-game: main lock
    (slip<N>.json) rank 2, dedicated soccer lock rank 1, sidecars 0.
    First diagnosed on slips 40-43; recurred 2026-12-03 on slip 51 when
    the restored venueday step wrote slip51_venueday.json and its sparse
    entries (no picks, no moneylines, no kickoff) overwrote the soccer
    lock's frozen detail in every consumer that read files in
    alphabetical order."""
    base = os.path.basename(rel)
    if base == f"slip{number}.json":
        return 2
    if base == f"slip{number}_soccer.json":
        return 1
    return 0


def parse_slip_json_games(number, tracker_text):
    """game_id -> {league, pick, price, sport} from the locked slip JSONs.

    Sport comes from recorded data only: a dedicated *_soccer JSON marks its
    games Soccer; every other game takes the sport named in the tracker
    title (e.g. '# SLIP #34 — Basketball (16 new games)'). The card pick is
    the grand king's (Regime) frozen pick; its price is the recorded
    moneyline for that side (home / away / draw), exactly as frozen —
    model-only games carry no moneyline and get price None."""
    out = {}
    title_sports = []
    if tracker_text:
        first = tracker_text.split("\n", 1)[0]
        title_sports = [s for s in SPORT_WORDS if s in first]
    non_soccer = [s for s in title_sports if s != "Soccer"]
    default_sport = non_soccer[0] if non_soccer else (
        title_sports[0] if title_sports else None)
    # Merge preference (see _lock_rank): sidecars first, primary locks
    # last, so the locks' frozen picks/prices win game-by-game instead
    # of being overwritten by a later trait file's empty pick fields.
    rels = sorted(SLIP_JSONS.get(number, []),
                  key=lambda rel: _lock_rank(number, rel))
    for rel in rels:
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        sport = "Soccer" if "_soccer" in os.path.basename(rel) else default_sport
        games = data.get("games", []) if isinstance(data, dict) else []
        if not isinstance(games, list):
            games = []
        for g in games:
            gid = g.get("game_id")
            if not gid:
                continue
            pick = ((g.get("picks") or {}).get("regime") or {}).get("pick")
            price = None
            if pick:
                if pick == g.get("home"):
                    price = g.get("moneyline_home")
                elif pick == g.get("away"):
                    price = g.get("moneyline_away")
                elif pick.strip().upper() == "DRAW":
                    price = g.get("draw_price")
            home, away = g.get("home"), g.get("away")
            ko_cst = g.get("kickoff_cst")
            # some locks record kickoff as a status dict (NOT_AVAILABLE,
            # no confirmed tip time) instead of a string — no time is
            # known then, so it degrades to None.
            time = ko_cst.split()[0] \
                if isinstance(ko_cst, str) and ko_cst else None
            # a game that records its own sport (Slip #37's mixed lock
            # file is the first) uses it; every earlier slip's games
            # carry no sport key and keep the file-level sport above.
            gsport = g.get("sport")
            game_sport = gsport.capitalize() \
                if isinstance(gsport, str) and gsport else sport
            out[gid] = {"league": g.get("league"), "pick": pick,
                        "price": price, "sport": game_sport,
                        "home": home, "away": away,
                        "game": (f"{home} v {away}"
                                 if home and away else None),
                        "time": time}
    return out


KING_KEYS = [("legacy", "Legacy"), ("regime", "Regime"), ("quantum", "Quantum")]


def parse_game_detail(number, bet_gids=()):
    """game_id -> frozen detail for the card/detail layer, read ONLY from
    the locked slip JSONs (never invented): both moneyline prices, the
    de-vig split + overround, all five kings' picks with the price each
    took and a short reason, the totals line/projection where frozen,
    and — for games carrying a called bet — the frozen bet_call text
    (the named gap / screen numbers, exactly as locked)."""
    out = {}
    for rel in sorted(SLIP_JSONS.get(number, []),
                      key=lambda rel: _lock_rank(number, rel)):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        games = data.get("games", []) if isinstance(data, dict) else []
        if not isinstance(games, list):
            games = []
        for g in games:
            gid = g.get("game_id")
            if not gid:
                continue
            home, away = g.get("home"), g.get("away")
            prices = {"home": g.get("moneyline_home"),
                      "away": g.get("moneyline_away"),
                      "draw": g.get("draw_price")}
            defig = g.get("_devig") or {}
            devig = {"home": defig.get("home"), "away": defig.get("away")}
            if defig.get("draw") is not None:
                devig["draw"] = defig.get("draw")

            def side_price(pick):
                if not pick:
                    return None
                if pick == home:
                    return prices["home"]
                if pick == away:
                    return prices["away"]
                if pick.strip().upper() == "DRAW":
                    return prices["draw"]
                return None

            kings = []
            picks = g.get("picks") or {}
            for key, court in KING_KEYS:
                p = picks.get(key) or {}
                if p.get("pick"):
                    kings.append({"court": court, "pick": p["pick"],
                                  "price": side_price(p["pick"]),
                                  "reason": trunc140(p.get("reason")) or None})
            for prefix, court in (("selector_", "Selector"),
                                  ("vanguard_", "Vanguard")):
                for k, v in g.items():
                    if (k.startswith(prefix) and isinstance(v, dict)
                            and v.get("pick")):
                        kings.append({"court": court, "pick": v["pick"],
                                      "price": side_price(v["pick"]),
                                      "reason": trunc140(v.get("reason")) or None})
                        break
            totals = None
            if g.get("totals_line") is not None:
                totals = {"line": g.get("totals_line"),
                          "projection": g.get("totals_projection")}
            bet_call = clean(g.get("bet_call") or "")
            keep_call = gid in bet_gids or "BET —" in bet_call \
                or "CONFIDENCE" in bet_call or "DESK" in bet_call
            out[gid] = {
                "home": home, "away": away, "prices": prices,
                "devig_pct": devig,
                "overround_pct": g.get("overround_pct"),
                "kings": kings, "totals": totals,
                "bet_call": (bet_call[:900] if keep_call and bet_call else None),
            }
    return out


# --------------------------------------------------------------------------
# live overlay — ESPN scoreboards for UNGRADED slips (display only)
# --------------------------------------------------------------------------
# Official results come only from two-source grading; this overlay is a
# display layer. A "final" here is marked official: false everywhere it
# lands. FAIL-SOFT by construction: any network/parse error yields no
# overlay for that board, never a broken export.

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"
SOCCER_SLUGS = [
    ("BRAZIL", "bra.1"), ("CHAMPIONS LEAGUE", "uefa.champions"),
    ("EUROPA LEAGUE", "uefa.europa"),
    # Cup competitions (round-10 fix, 2026-12-02): these slugs are
    # the halftime capture's verified ESPN board paths
    # (data_core/halftime_capture.py SOCCER_PATH — the map that
    # read S50-02/03's half-time scores live). Without them the
    # overlay never attached to cup games at all: the war room
    # read DFB Pokal / Copa del Rey games as "not started" while
    # their game cards already showed the frozen half-time block.
    ("DFB POKAL", "ger.dfb_pokal"),
    ("COPA DEL REY", "esp.copa_del_rey"),
    ("COPPA ITALIA", "ita.coppa_italia"),
    ("PREMIER LEAGUE", "eng.1"),
    ("CHAMPIONSHIP", "eng.2"), ("LA LIGA", "esp.1"),
    ("BUNDESLIGA", "ger.1"), ("SERIE A", "ita.1"), ("LIGUE 1", "fra.1"),
    ("EREDIVISIE", "ned.1"), ("PRIMEIRA", "por.1"), ("LIGA MX", "mex.1"),
    ("SCOTTISH", "sco.1"), ("MLS", "usa.1"),
]

try:
    EASTERN = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    EASTERN = timezone(timedelta(hours=-5))


def _norm_team(name):
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _espn_board(sport, league):
    lg = (league or "").strip().upper()
    if sport == "Basketball":
        if lg == "NBA" or lg.startswith("NBA "):
            return "basketball/nba"
        if "NCAAB" in lg or lg == "NCAA":
            return "basketball/mens-college-basketball"
    elif sport == "Soccer":
        for kw, slug in SOCCER_SLUGS:
            if kw in lg:
                return f"soccer/{slug}"
    return None


def _espn_fetch(board, date_str, cache):
    """(board, ET date) -> {frozenset(norm pair): event dict | 'AMBIG'}.
    Cached per run; None on any failure (fail-soft)."""
    key = (board, date_str)
    if key in cache:
        return cache[key]
    url = f"{ESPN_BASE}/{board}/scoreboard?dates={date_str}"
    if "mens-college-basketball" in board:
        url += "&groups=50&limit=500"
    index = None
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (slip-select exporter)"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.load(resp)
        index = {}
        for ev in data.get("events") or []:
            comps = ev.get("competitions") or []
            if not comps:
                continue
            teams = {}
            for c in comps[0].get("competitors") or []:
                nm = _norm_team((c.get("team") or {}).get("displayName"))
                if nm:
                    teams[nm] = c.get("score")
            if len(teams) != 2:
                continue
            pair = frozenset(teams)
            status = ev.get("status") or {}
            entry = {"teams": teams,
                     "state": (status.get("type") or {}).get("state"),
                     "clock": status.get("displayClock"),
                     "period": status.get("period"),
                     "detail": (status.get("type") or {}).get("shortDetail")}
            index[pair] = "AMBIG" if pair in index else entry
    except Exception:
        index = None
    cache[key] = index
    return index


def build_live_overlays(slips, contexts):
    """{slip_no: {game_id: live}} for slips not yet graded. Matching is by
    the normalised team PAIR; an ambiguous pair attaches NOTHING rather
    than a wrong score."""
    overlays = {}
    cache = {}
    fetched_at = edmonton_iso(datetime.now(tz=timezone.utc))
    for slip in slips:
        if slip.get("status") not in ("LOCKED", "PART-GRADED"):
            continue
        n = slip["number"]
        ctx = contexts.get(n) or {}
        per_game = {}
        for gid, jg in (ctx.get("json_games") or {}).items():
            board = _espn_board(jg.get("sport"), jg.get("league"))
            tip = (ctx.get("tips") or {}).get(gid)
            if not board or tip is None or not jg.get("home") or not jg.get("away"):
                continue
            date_str = tip.astimezone(EASTERN).strftime("%Y%m%d")
            index = _espn_fetch(board, date_str, cache)
            if not index:
                continue
            entry = index.get(frozenset({_norm_team(jg["home"]),
                                         _norm_team(jg["away"])}))
            if not entry or entry == "AMBIG":
                continue
            state = {"pre": "scheduled", "in": "in",
                     "post": "final"}.get(entry["state"])
            if state is None:
                continue

            def score(team):
                if state == "scheduled":
                    return None
                raw = entry["teams"].get(_norm_team(team))
                try:
                    return int(raw)
                except (TypeError, ValueError):
                    return None

            per_game[gid] = {
                "state": state,
                "home_score": score(jg["home"]),
                "away_score": score(jg["away"]),
                "clock": entry["clock"] if state == "in" else None,
                "period": entry["period"] if state != "scheduled" else None,
                "detail": entry["detail"],
                "fetched_at": fetched_at,
                "source": "ESPN",
                "official": False,
            }
        if per_game:
            overlays[n] = per_game
    return overlays


def _display_fields(live):
    """Additive DISPLAY-ONLY fields derived from the ESPN live overlay:
    display_state mirrors the overlay state (scheduled|in|final) and
    display_final_score is the overlay's full-time score as 'H-A', set
    only when the overlay says final. These NEVER touch settlement —
    result / pnl_m / final_score belong to the two-source grade alone;
    the page uses the display pair to show a finished game as finished
    (marked unofficial) while the grade is still pending."""
    if not live:
        return {"display_state": None, "display_final_score": None}
    score = None
    if live.get("state") == "final" \
            and live.get("home_score") is not None \
            and live.get("away_score") is not None:
        score = f"{live['home_score']}-{live['away_score']}"
    return {"display_state": live.get("state"),
            "display_final_score": score}


def parse_results_table(text):
    """game_id -> winner text, for games with a graded full-time score.
    PENDING rows are excluded first — one of them quotes a prior meeting's
    score in its explanation text."""
    graded = {}
    if not text:
        return graded
    for line in text.split("\n"):
        if not line.startswith("| S"):
            continue
        cells = _cells(line)
        if len(cells) < 4 or not re.match(r"^S\d+-\d+$", cells[0]):
            continue
        status_cell, winner = cells[1], clean(cells[2])
        if "PENDING" in status_cell.upper() or not SCORE_RE.search(status_cell):
            continue
        if winner and winner != "—":
            graded[cells[0]] = winner
    return graded


def parse_final_scores(text):
    """game_id -> final score string (e.g. '54-83'), taken from the graded
    results table's fixture cell ('TeamA 54-83 TeamB'). Same discipline as
    parse_results_table: PENDING rows are excluded first (one of them quotes
    a prior meeting's score), and a row only counts when it carries both a
    score and a graded winner. Ungraded games get no entry — never invented."""
    scores = {}
    if not text:
        return scores
    for line in text.split("\n"):
        if not line.startswith("| S"):
            continue
        cells = _cells(line)
        if len(cells) < 4 or not re.match(r"^S\d+-\d+$", cells[0]):
            continue
        fixture_cell, winner = cells[1], clean(cells[2])
        if "PENDING" in fixture_cell.upper():
            continue
        m = SCORE_RE.search(fixture_cell)
        if not m or not winner or winner == "—":
            continue
        scores[cells[0]] = re.sub(r"\s+", "", m.group(0)).replace("–", "-")
    return scores


_LEDGER_TEAMS = None


def _ledger_teams():
    """game_id -> (favourite_team, dog_team) from the programme ledger
    (ledger_games.csv) — the graded record's own naming of the two
    sides of every graded game. Read once per run; a missing or
    unreadable ledger yields an empty map, never a crash."""
    global _LEDGER_TEAMS
    if _LEDGER_TEAMS is not None:
        return _LEDGER_TEAMS
    teams = {}
    try:
        with open(os.path.join(BACKTEST, "ledger_games.csv"),
                  encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                gid = row.get("game_id")
                if gid:
                    teams[gid] = (row.get("favourite_team"),
                                  row.get("dog_team"))
    except (OSError, ValueError):
        teams = {}
    _LEDGER_TEAMS = teams
    return teams


def parse_validation_results(number, json_games):
    """Graded outcomes from the proving validation record
    (data_core/proving/validation/results_slip<N>.json) — the same
    record the results card is graded from — for games the tracker
    results table does not carry (the JSON-era slips grade into this
    record and the ledger, never into the tracker, so their tracker
    graded map is empty: item 179). Returns {game_id: {"winner":
    tracker-style winner text, "score": "H-A" or None, "graded_score":
    {home, away, home_score, away_score} or None}}.

    The record's winner codes are fav/dog/draw (Slip #49's file is a
    bare {game_id: code} map, winners only — its games get a winner
    and no score). Team names come from the ledger's
    favourite_team/dog_team for the game; a game the ledger does not
    name falls back to the locked slip JSON's own moneylines (the
    shorter price is the favourite). The winner text mirrors the
    tracker convention ("Favourite (Team)" / "Underdog (Team)" /
    "Draw") so pick_won settles it exactly as it settles a tracker
    row. A game whose winner cannot be named is skipped — a result
    is never invented. Scores are home-away, the same orientation
    parse_final_scores reads from tracker fixture cells."""
    path = os.path.join(BACKTEST, "data_core", "proving", "validation",
                        f"results_slip{number}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if isinstance(data.get("winners"), dict):
        winners, scores = data["winners"], data.get("scores") or {}
    elif data and all(isinstance(v, str) for v in data.values()):
        winners, scores = data, {}
    else:
        return {}
    ledger = _ledger_teams()
    out = {}
    for gid, code in winners.items():
        if code not in ("fav", "dog", "draw"):
            continue
        if code == "draw":
            winner_text = "Draw"
        else:
            fav_team, dog_team = ledger.get(gid, (None, None))
            if not fav_team or not dog_team:
                jg = json_games.get(gid) or {}
                home, away = jg.get("home"), jg.get("away")
                if home and away:
                    ml_h, ml_a = _json_moneylines(number).get(gid,
                                                               (None, None))
                    if isinstance(ml_h, (int, float)) \
                            and isinstance(ml_a, (int, float)) \
                            and ml_h != ml_a:
                        fav_team, dog_team = (home, away) \
                            if ml_h < ml_a else (away, home)
            team = fav_team if code == "fav" else dog_team
            if not team:
                continue
            winner_text = (f"Favourite ({team})" if code == "fav"
                           else f"Underdog ({team})")
        score, graded_score = None, None
        sc = scores.get(gid)
        if isinstance(sc, dict) \
                and isinstance(sc.get("home_pts"), int) \
                and isinstance(sc.get("away_pts"), int):
            score = f"{sc['home_pts']}-{sc['away_pts']}"
            jg = json_games.get(gid) or {}
            if jg.get("home") and jg.get("away"):
                graded_score = {"home": jg["home"], "away": jg["away"],
                                "home_score": sc["home_pts"],
                                "away_score": sc["away_pts"]}
        out[gid] = {"winner": winner_text, "score": score,
                    "graded_score": graded_score}
    return out


_JSON_MONEYLINES = {}


def _json_moneylines(number):
    """game_id -> (moneyline_home, moneyline_away) from the locked slip
    JSONs, read once per slip. Only used to name a favourite when the
    ledger does not name the game."""
    if number in _JSON_MONEYLINES:
        return _JSON_MONEYLINES[number]
    out = {}
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        games = data.get("games", []) if isinstance(data, dict) else []
        if not isinstance(games, list):
            games = []
        for g in games:
            if g.get("game_id"):
                out[g["game_id"]] = (g.get("moneyline_home"),
                                     g.get("moneyline_away"))
    _JSON_MONEYLINES[number] = out
    return out


def parse_tip_times(number):
    """game_id -> aware datetime (UTC) from the slip JSONs' kickoff_utc."""
    tips = {}
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        games = data.get("games", []) if isinstance(data, dict) else []
        if not isinstance(games, list):
            games = []
        for g in games:
            gid, ko = g.get("game_id"), g.get("kickoff_utc")
            # kickoff can be a status dict (NOT_AVAILABLE) rather than
            # a timestamp string — then no tip time is known, skip.
            if gid and isinstance(ko, str) and ko:
                for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%MZ",
                            "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
                    try:
                        tips[gid] = datetime.strptime(
                            ko, fmt).replace(tzinfo=timezone.utc)
                        break
                    except ValueError:
                        continue
    return tips


def parse_lock_status(number):
    """The slip's status from its own lock record (slip<N>_LOCKED.json,
    e.g. "LOCKED"), for slips whose tracker never states one — a
    JSON-only lock has no tracker at all. None when no lock record
    carries a status; nothing is invented."""
    rel = f"slips/slip{number}_LOCKED.json"
    if rel not in SLIP_JSONS.get(number, []):
        return None
    try:
        with open(os.path.join(BACKTEST, "data_core", rel),
                  encoding="utf-8") as fh:
            lock = json.load(fh)
    except (OSError, ValueError):
        return None
    status = lock.get("status") if isinstance(lock, dict) else None
    return status if isinstance(status, str) and status else None


def parse_json_bet_layer(number):
    """(bet layer, ledger bets) recorded in the locked slip JSON's own
    bet_layer block. Slip #37 is the first slip locked in this form:
    its tracker announces the calls in prose the tracker regexes do
    not read, while the lock file records them structured — the grand
    pick as its own called bet, the two desk entries PAPER, and every
    game flagged ledger_bet at its recorded flat stake (the user's
    every-pick rule). Slips whose JSONs carry no bet_layer block —
    every slip before #37 — return empty structures and are
    completely unaffected. Prices are the recorded moneylines for the
    card pick's side, computed exactly as in parse_slip_json_games."""
    layer, ledger_bets, json_fires = {}, [], []
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        bl = data.get("bet_layer") or {}
        gp = bl.get("grand_pick") or {}
        if gp.get("team") and "GRAND PICK" not in layer:
            layer["GRAND PICK"] = {
                "selection": gp["team"], "stake_m": gp.get("stake_m"),
                "price": gp.get("price"), "game_id": gp.get("game_id")}
        ud = bl.get("underdog_desk") or {}
        if ud.get("team") and "UNDERDOG DESK" not in layer:
            layer["UNDERDOG DESK"] = {
                "selection": ud["team"], "stake_m": 25,
                "price": ud.get("price"), "pick_no": ud.get("entry"),
                "game_id": ud.get("game_id")}
        dd = bl.get("draw_desk") or {}
        if dd.get("pick") and "DRAW DESK" not in layer:
            layer["DRAW DESK"] = {
                "selection": dd["pick"], "stake_m": 25,
                "price": dd.get("price"), "pick_no": dd.get("entry"),
                "game_id": dd.get("game_id")}
        for f in bl.get("confidence_fires") or []:
            if f.get("team"):
                json_fires.append({
                    "selection": f["team"],
                    "stake_m": f.get("stake_m") or 25,
                    "price": f.get("price"),
                    "game_id": f.get("game_id")})
        default_stake = (bl.get("ledger_bets") or {}).get("stake_m_each")
        _games = data.get("games")
        for g in (_games if isinstance(_games, list) else []):
            if not g.get("ledger_bet"):
                continue
            pick = ((g.get("picks") or {}).get("regime") or {}).get("pick")
            price = None
            if pick:
                if pick == g.get("home"):
                    price = g.get("moneyline_home")
                elif pick == g.get("away"):
                    price = g.get("moneyline_away")
                elif pick.strip().upper() == "DRAW":
                    price = g.get("draw_price")
            ledger_bets.append({
                "selection": pick,
                "stake_m": g.get("stake_m") or default_stake,
                "price": price, "game_id": g.get("game_id")})
    return layer, ledger_bets, json_fires


def parse_json_chosen_bets(number):
    """Additional CHOSEN BET calls from the lock files' chosen_bets lists.

    A chosen_bets list is the slip's three-call chosen set, but its
    confidence and grand-pick constituents are already counted by this
    exporter under their own CONFIDENCE and GRAND PICK kinds. The frozen
    site ledger's separate CHOSEN BET layer is the remaining named-gap
    constituent(s). Return only kind == "named_gap" entries, de-duplicated
    by game, so no constituent is ever counted twice."""
    bets, seen = [], set()
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        chosen = (data.get("bet_layer") or {}).get("chosen_bets") or []
        for b in chosen:
            if not isinstance(b, dict) or b.get("kind") != "named_gap":
                continue
            gid = b.get("game_id")
            if not gid or gid in seen or not b.get("team"):
                continue
            seen.add(gid)
            bets.append({"selection": b["team"],
                         "stake_m": b.get("stake_m"),
                         "price": b.get("price"), "game_id": gid})
    return bets


def parse_json_chosen_set(number):
    """The slip's FULL chosen set for the site's "Your bets to place"
    panel (LOOK-12, 2026-12-07): every entry of the lock files'
    chosen_bets lists, in lock order — not just the named-gap layer
    parse_json_chosen_bets extracts for the frozen ledger. Until now
    the graduate-first constituents of the chosen three were never
    exported as a set, so the page could only show the grand pick and
    the owner could not see the full list of bets to place. Kinds
    ride along untouched (graduate_first / grand_pick / named_gap /
    confidence ...). Also returns the stamped chosen_shortfall text
    when a lock carries one (rule 22: a short slip shows its reason,
    never a padded pick) — the lock may carry it as a plain string,
    a {"reason": ...} dict, or (slips 56+) a per-slot list of
    {"slot", "reason"} entries, whose distinct reasons join into
    the one text. De-duplicated by (game, team) so the slip
    file and its bet-layer twin — which repeat the same list —
    count once."""
    bets, seen = [], set()
    shortfall = None
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        layer = data.get("bet_layer")
        if not isinstance(layer, dict):
            layer = data
        for b in layer.get("chosen_bets") or []:
            if not isinstance(b, dict) or not b.get("team") \
                    or not b.get("game_id"):
                continue
            key = (b["game_id"], b["team"])
            if key in seen:
                continue
            seen.add(key)
            bets.append({"game_id": b["game_id"], "pick": b["team"],
                         "price": b.get("price"),
                         "kind": b.get("kind")})
            # LOOK-23: a graduate_first bet's lock entry names the
            # graduate that called it ("graduate": a candidate id,
            # recorded in the bet layer at the lock). Carry it so
            # the page can name that graduate on the card and link
            # the name to its page. Absent on every other kind.
            if b.get("graduate"):
                bets[-1]["graduate"] = b["graduate"]
        if shortfall is None:
            sf = layer.get("chosen_shortfall")
            if isinstance(sf, str) and sf.strip():
                shortfall = sf.strip()
            elif isinstance(sf, dict):
                for key in ("reason", "note", "text"):
                    if isinstance(sf.get(key), str) and sf[key].strip():
                        shortfall = sf[key].strip()
                        break
            elif isinstance(sf, list):
                # the per-slot form (slips 56+): one stamped
                # {"slot", "reason"} entry per unfilled slot — the
                # grower-rule locks (slips 70+) repeat the one
                # reason on every slot. Carry the distinct reasons
                # in slot order as the one text the page renders;
                # entries without a reason carry nothing.
                reasons = []
                for entry in sf:
                    if not isinstance(entry, dict):
                        continue
                    for key in ("reason", "note", "text"):
                        val = entry.get(key)
                        if isinstance(val, str) and val.strip():
                            val = val.strip()
                            if val not in reasons:
                                reasons.append(val)
                            break
                if reasons:
                    shortfall = " ".join(reasons)
    return bets, shortfall


# --------------------------------------------------------------------------
# yesterday's scorecard (LOOK-21, 2026-12-13) — the most recent GRADED
# slip's chosen bets settled line by line, the Grand Pick's running
# record, the leader's and the graduates' day on that slip, and the
# desk's settled chosen-bet record. Every figure is computed here from
# the graded records (the ledger's winners, the lock files' chosen
# sets, the proving board's receipts, the bankroll block) — the page
# renders this block and nothing else, so the section rolls forward on
# its own at every grading. A pick that no graded record settles is
# carried with a null result, never an invented one.
# --------------------------------------------------------------------------

_LEDGER_WINNERS = None


def _ledger_winners():
    """game_id -> (winner code, favourite team, dog team) from the
    graded ledger. Every ledger row is a graded game; a row whose
    winner code is not fav/dog/draw settles nothing."""
    global _LEDGER_WINNERS
    if _LEDGER_WINNERS is not None:
        return _LEDGER_WINNERS
    out = {}
    try:
        with open(os.path.join(BACKTEST, "ledger_games.csv"),
                  newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                gid = row.get("game_id")
                code = (row.get("winner") or "").strip()
                if gid and code in ("fav", "dog", "draw"):
                    out[gid] = (code, row.get("favourite_team"),
                                row.get("dog_team"))
    except (OSError, ValueError, csv.Error):
        out = {}
    _LEDGER_WINNERS = out
    return out


def _settle_pick(pick, price, stake, game_id):
    """(result, pnl_m) for one called bet against the ledger's graded
    winner for its game — the same discipline parse_validation_results
    applies to the validation record. (None, None) when no graded
    record settles the pick."""
    if not pick or price is None or stake is None or not game_id:
        return None, None
    w = _ledger_winners().get(game_id)
    if not w:
        return None, None
    code, fav, dog = w
    p = pick.strip()
    if p.upper() == "DRAW":
        won = code == "draw"
    elif fav and p == fav:
        won = code == "fav"
    elif dog and p == dog:
        won = code == "dog"
    else:
        return None, None
    return (("WON" if won else "LOST"),
            round(stake * (price - 1), 2) if won else -float(stake))


def _chosen_set_full(number):
    """The slip's full chosen set WITH stakes: every chosen_bets entry
    of the lock files, in lock order, de-duplicated by (game, team) —
    parse_json_chosen_set's set, keeping the recorded stake_m each
    entry carries (the flat 25 where a lock omits it)."""
    bets, seen = [], set()
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        layer = data.get("bet_layer")
        if not isinstance(layer, dict):
            layer = data
        for b in layer.get("chosen_bets") or []:
            if not isinstance(b, dict) or not b.get("team") \
                    or not b.get("game_id"):
                continue
            key = (b["game_id"], b["team"])
            if key in seen:
                continue
            seen.add(key)
            bets.append({"game_id": b["game_id"], "pick": b["team"],
                         "price": b.get("price"), "kind": b.get("kind"),
                         "stake_m": b.get("stake_m") or 25})
            if b.get("graduate"):
                bets[-1]["graduate"] = b["graduate"]
    return bets


def _scorecard_chosen(number, ctx):
    """The chosen bets of one slip as the scorecard prints them:
    caller kind, fixture, pick, price, stake, graded result, money.
    The lock files' chosen set is the source where a slip carries
    one; tracker-era slips assemble the same set from the bet layer
    (grand pick + confidence fires + the named-gap chosen layer)."""
    raw = _chosen_set_full(number)
    if not raw:
        layer = ctx.get("bet_layer") or {}
        gp = layer.get("GRAND PICK")
        if gp and gp.get("selection"):
            raw.append({"game_id": gp.get("game_id"),
                        "pick": gp["selection"], "price": gp.get("price"),
                        "kind": "grand_pick", "stake_m": gp.get("stake_m")})
        for f in ctx.get("confidence_fires") or []:
            raw.append({"game_id": f.get("game_id"),
                        "pick": f.get("selection"),
                        "price": f.get("price"), "kind": "confidence",
                        "stake_m": f.get("stake_m")})
        for b in ctx.get("chosen_bets") or []:
            raw.append({"game_id": b.get("game_id"),
                        "pick": b.get("selection"),
                        "price": b.get("price"), "kind": "named_gap",
                        "stake_m": b.get("stake_m")})
    games = {}
    for g in (ctx.get("json_games") or {}).values():
        if isinstance(g, dict) and g.get("game_id"):
            games[g["game_id"]] = g.get("game")
    for gid, g in (ctx.get("games_table") or {}).items():
        if isinstance(g, dict) and g.get("game"):
            games.setdefault(gid, g["game"])
    out, seen = [], set()
    for b in raw:
        gid = b.get("game_id")
        if not gid or gid in seen or not b.get("pick"):
            continue
        seen.add(gid)
        result, pnl = _settle_pick(b["pick"], b.get("price"),
                                   b.get("stake_m"), gid)
        game = games.get(gid)
        if not game:
            w = _ledger_winners().get(gid)
            if w and w[1] and w[2]:
                game = f"{w[1]} v {w[2]}"
        out.append({"game_id": gid, "game": game, "pick": b["pick"],
                    "price": b.get("price"), "stake_m": b.get("stake_m"),
                    "kind": b.get("kind"), "result": result, "pnl_m": pnl})
        if b.get("graduate"):
            out[-1]["graduate"] = b["graduate"]
    return out


def _receipts_on_slip(cand, number):
    """One candidate's graded receipts on one slip: its record and
    money for that day, from the proving board's own receipts."""
    prefix = f"S{number}-"
    rows = [r for r in (cand.get("receipts") or [])
            if str(r.get("game_id") or "").startswith(prefix)]
    if not rows:
        return None
    wins = sum(1 for r in rows if r.get("result") == "won")
    losses = sum(1 for r in rows if r.get("result") == "lost")
    pnl = round(sum(r.get("pnl_m") or 0 for r in rows), 2)
    return {"id": cand.get("id"), "name": cand.get("name"),
            "bets": len(rows), "wins": wins, "losses": losses,
            "pnl_m": pnl}


def build_scorecard(slips, contexts, proving, bankroll):
    """The LOOK-21 scorecard block, or None when no slip has graded
    yet. See the section header above for the sources."""
    graded = [s for s in slips if s.get("status") == "GRADED"]
    if not graded:
        return None
    latest = max(graded, key=lambda s: s["number"])
    n = latest["number"]
    ctx = contexts.get(n) or {}
    chosen = _scorecard_chosen(n, ctx)
    settled = [b for b in chosen if b["result"] in ("WON", "LOST")]
    card = {
        "slip": n,
        "date": latest.get("date") or ctx.get("date"),
        "chosen_bets": chosen,
        "chosen_wins": sum(1 for b in settled if b["result"] == "WON"),
        "chosen_losses": sum(1 for b in settled if b["result"] == "LOST"),
        "chosen_pnl_m": round(sum(b["pnl_m"] for b in settled), 2)
        if settled else None,
        "chosen_settled": len(settled),
        "grand_pick": None,
        "grand_pick_record": None,
        "leader": None,
        "graduates": [],
        "desk": None,
    }
    for b in chosen:
        if str(b.get("kind") or "") in ("grand_pick", "GRAND PICK"):
            card["grand_pick"] = b
            break
    if card["grand_pick"] is None:
        gp = (ctx.get("bet_layer") or {}).get("GRAND PICK") or {}
        if gp.get("selection"):
            result, pnl = _settle_pick(gp["selection"], gp.get("price"),
                                       gp.get("stake_m"),
                                       gp.get("game_id"))
            card["grand_pick"] = {
                "game_id": gp.get("game_id"), "pick": gp["selection"],
                "price": gp.get("price"), "stake_m": gp.get("stake_m"),
                "kind": "grand_pick", "result": result, "pnl_m": pnl}
    # the Grand Pick's running record across every graded slip: the
    # tracker's own graded result where the tracker speaks, the
    # ledger settle everywhere else; a slip whose Grand Pick no
    # record settles is not counted.
    gw = gl = 0
    gpnl = 0.0
    counted = 0
    for s in sorted(graded, key=lambda x: x["number"]):
        res = (s.get("results") or {}).get("grand_pick") or {}
        result, pnl = res.get("result"), res.get("pnl_m")
        if result not in ("WON", "LOST") or pnl is None:
            gp = ((contexts.get(s["number"]) or {}).get("bet_layer")
                  or {}).get("GRAND PICK") or {}
            if gp.get("selection"):
                result, pnl = _settle_pick(gp["selection"],
                                           gp.get("price"),
                                           gp.get("stake_m"),
                                           gp.get("game_id"))
        if result in ("WON", "LOST") and pnl is not None:
            counted += 1
            gpnl += pnl
            if result == "WON":
                gw += 1
            else:
                gl += 1
    if counted:
        card["grand_pick_record"] = {
            "wins": gw, "losses": gl, "pnl_m": round(gpnl, 2),
            "slips_counted": counted}
    cands = (proving or {}).get("candidates") or []
    by_id = {c.get("id"): c for c in cands if c.get("id")}
    leader = by_id.get("inverse-vanguard")
    if leader is not None:
        card["leader"] = _receipts_on_slip(leader, n)
    grad_ids = ((proving or {}).get("graduates") or {}).get("graduates") \
        or []
    for gid_ in grad_ids:
        if gid_ == "inverse-vanguard":
            continue
        cand = by_id.get(gid_)
        if cand is None:
            continue
        line = _receipts_on_slip(cand, n)
        if line is not None:
            card["graduates"].append(line)
    if bankroll:
        card["desk"] = {
            "record": bankroll.get("record"),
            "wins": bankroll.get("wins"),
            "losses": bankroll.get("losses"),
            "settled_pnl_m": bankroll.get("settled_pnl_m"),
            "settled_staked_m": bankroll.get("settled_staked_m"),
            "roi_pct": bankroll.get("roi_pct"),
            "tracking_since": bankroll.get("tracking_since")}
    return card


_RECORDED_CHOSEN_RE = re.compile(
    r"^- CHOSEN BET: (.+?) @ ([\d.]+) \((S\d+-\d+)\) — (\d+)m, "
    r"(?:WON|LOST), [+\-−][\d.]+m\s*$", re.M)


def parse_recorded_chosen_bets(text):
    """Additional CHOSEN BET calls from a tracker's explicit
    "Recorded chosen bets" fidelity section.

    The re-derived trackers for slips whose lock files carry no
    chosen_bets list record these calls in exactly this section and
    format. Only that section is read — prose elsewhere that mentions a
    chosen bet is not treated as a ledger source."""
    if not text:
        return []
    start = text.find("## Recorded chosen bets")
    if start == -1:
        return []
    section = text[start:]
    end = section.find("\n## ", 1)
    if end != -1:
        section = section[:end]
    bets, seen = [], set()
    for m in _RECORDED_CHOSEN_RE.finditer(section):
        gid = m.group(3)
        if gid in seen:
            continue
        seen.add(gid)
        bets.append({"selection": m.group(1).strip(),
                     "stake_m": int(m.group(4)),
                     "price": float(m.group(2)), "game_id": gid})
    return bets


def parse_bet_layer(text, games_table):
    """Called bets from the tracker bet-layer section:
    kind -> {selection, stake_m, price, game_id}. Desk stakes are the flat
    25m paper stake by the standing desk rule."""
    layer = {}
    if not text:
        return layer

    def gid_after(pattern):
        m = re.search(pattern, text)
        return m.group(1) if m else None

    def gid_fallback(*tokens):
        for token in tokens:
            for gid, g in games_table.items():
                if token in g["bet_call"].upper():
                    return gid
        return None

    m = re.search(r"GRAND PICK — BET: ([^,]+), small (\d+)m @ ([\d.]+)", text)
    if m:
        layer["GRAND PICK"] = {
            "selection": m.group(1).strip(), "stake_m": int(m.group(2)),
            "price": float(m.group(3)),
            "game_id": gid_after(r"GRAND PICK — BET: [^@]+@ [\d.]+\*\* \((S\d+-\d+)\)")
                       or gid_fallback("GRAND PICK")}
    m = re.search(r"CONFIDENCE BET \(v1\.1[^)]*\): ([^,]+), (\d+)m @ ([\d.]+)", text)
    if m:
        layer["CONFIDENCE"] = {
            "selection": m.group(1).strip(), "stake_m": int(m.group(2)),
            "price": float(m.group(3)),
            "game_id": gid_after(r"CONFIDENCE BET \(v1\.1[^)]*\): [^@]+@ [\d.]+\*\* \((S\d+-\d+)\)")
                       or gid_fallback("CONFIDENCE BET")}
    # EVERY confidence fire on the slip, in tracker order — a slip can
    # fire the v1.1 rule several times (Slip #36 fires it five times) and
    # each fire is its own called bet at its own called stake. The
    # headline CONFIDENCE entry above stays the first fire.
    fires, seen_fires = [], set()
    for fm in re.finditer(
            r"CONFIDENCE BET \(v1\.1[^)]*\): ([^,]+), (\d+)m @ ([\d.]+)"
            r"(?:\*\*)? \((S\d+-\d+)\)", text):
        key = (fm.group(4), fm.group(1).strip(), fm.group(3))
        if key in seen_fires:
            continue
        seen_fires.add(key)
        fires.append({"selection": fm.group(1).strip(),
                      "stake_m": int(fm.group(2)),
                      "price": float(fm.group(3)),
                      "game_id": fm.group(4)})
    if not fires and "CONFIDENCE" in layer:
        c = layer["CONFIDENCE"]
        fires = [{"selection": c["selection"], "stake_m": c["stake_m"],
                  "price": c["price"], "game_id": c.get("game_id")}]
    if fires:
        layer["CONFIDENCE_FIRES"] = fires
    m = re.search(r"UNDERDOG DESK #(\d+) \(paper[^)]*\): ([^@]+)@ ([\d.]+)", text)
    if m:
        layer["UNDERDOG DESK"] = {
            "selection": m.group(2).strip(), "stake_m": 25,
            "price": float(m.group(3)), "pick_no": int(m.group(1)),
            "game_id": gid_after(r"UNDERDOG DESK #\d+ \(paper[^)]*\)[^@]+@ [\d.]+\*\* \((S\d+-\d+)\)")
                       or gid_fallback(f"DESK #{m.group(1)}", "UNDERDOG DESK")}
    m = re.search(r"DRAW DESK #(\d+) \(paper[^)]*\): ([^@]+)@ ([\d.]+)", text)
    if m:
        layer["DRAW DESK"] = {
            "selection": "Draw", "stake_m": 25,
            "price": float(m.group(3)), "pick_no": int(m.group(1)),
            "game_id": gid_after(r"DRAW DESK #\d+ \(paper[^)]*\)[^@]+@ [\d.]+\*\* \((S\d+-\d+)\)")
                       or gid_fallback(f"DRAW DESK #{m.group(1)}", "DRAW DESK")}
    return layer


def parse_user_bets(text):
    """The user's own reported bets: [{selection, stake_m, price, game_id}].
    Trackers with 'None reported on this slip' yield an empty list."""
    if not text:
        return []
    idx = -1
    for marker in ("User's own bets", "USER-PLACED BETS"):
        idx = text.find(marker)
        if idx != -1:
            break
    if idx == -1:
        return []
    bets = []
    for line in text[idx:].split("\n")[1:]:
        if line.startswith("## ") or line.startswith("### "):
            break
        m = re.match(r"- (.+?) — (?:(\d+)m|amount NOT stated[^@]*?) @ ([\d.]+) \((S\d+-\d+)\)", line)
        if m:
            bets.append({"selection": m.group(1).strip(),
                         "stake_m": int(m.group(2)) if m.group(2) else None,
                         "price": float(m.group(3)), "game_id": m.group(4)})
    return bets


def slip_context(number, relpath):
    text = read_text(os.path.join(BACKTEST, relpath)) if relpath else None
    ctx = {"text": text, "games_table": {}, "graded": {}, "scores": {},
           "record": {}, "tips": {}, "bet_layer": {}, "user_bets": [],
           "date": None, "json_games": {}, "ledger_bets": [],
           "confidence_fires": [], "chosen_bets": [], "detail": {}}
    if text is None:
        # No tracker file (JSON-only lock — the early-lock lane writes
        # none): the tracker parses below all degrade to empty on an
        # empty text, while the JSON-derived context (games, bet
        # layer, chosen bets, detail, tips, and the lock-file date
        # fallback) is tracker-independent and must still run.
        text = ""
        ctx["text"] = text
    ctx["games_table"] = parse_games_table(text)
    ctx["json_games"] = parse_slip_json_games(number, text)
    ctx["graded"] = parse_results_table(text)
    ctx["scores"] = parse_final_scores(text)
    # the proving validation record's graded outcomes, for games the
    # tracker table does not carry (item 179). Kept APART from
    # ctx["graded"]/ctx["scores"] on purpose: the bankroll settles off
    # the tracker grade alone, so this display-layer record can never
    # move a settled field — it only fills the slip games' missing
    # winners, final scores and outcomes where the grade exists.
    ctx["record"] = parse_validation_results(number, ctx["json_games"])
    ctx["bet_layer"] = parse_bet_layer(text, ctx["games_table"])
    # the multi-fire confidence list rides beside the bet layer (the
    # layer itself stays kind -> bet dict for every other consumer)
    ctx["confidence_fires"] = ctx["bet_layer"].pop("CONFIDENCE_FIRES", [])
    # slips locked in the JSON bet-layer form (Slip #37 onward) record
    # their calls structured in the lock file: fill any kind the
    # tracker parse did not find (the tracker always wins where it
    # speaks) and take the every-pick ledger bets. Slips locked in
    # the tracker form return empty structures here — no change.
    json_layer, json_ledger_bets, json_fires = parse_json_bet_layer(number)
    for kind, bet in json_layer.items():
        ctx["bet_layer"].setdefault(kind, bet)
    ctx["ledger_bets"] = json_ledger_bets
    if not ctx["confidence_fires"] and json_fires:
        ctx["confidence_fires"] = json_fires
    # Additional CHOSEN BET (named-gap) calls: structured lock data wins;
    # a tracker's explicit recorded-chosen section fills any game the
    # locks do not carry (the re-derived slips 45-48 case). De-duplicated
    # by game so the slip-40 overlap between the two sources counts once.
    chosen_by_gid = {}
    for b in parse_json_chosen_bets(number):
        chosen_by_gid.setdefault(b["game_id"], b)
    for b in parse_recorded_chosen_bets(text):
        chosen_by_gid.setdefault(b["game_id"], b)
    ctx["chosen_bets"] = list(chosen_by_gid.values())
    ctx["user_bets"] = parse_user_bets(text)
    bet_gids = {b.get("game_id") for b in ctx["bet_layer"].values()}
    bet_gids |= {b.get("game_id") for b in ctx["user_bets"]}
    bet_gids |= {f.get("game_id") for f in ctx["confidence_fires"]}
    bet_gids |= {b.get("game_id") for b in ctx["chosen_bets"]}
    ctx["detail"] = parse_game_detail(number, bet_gids)
    ctx["tips"] = parse_tip_times(number)
    # The slip's date lives in the header's title segment. Parenthetical
    # annotations on the same line are provenance, not the slip date —
    # the daily-assembly headers carry "(daily slip assembly, user
    # directive 2026-11-16)", and a bare first-ISO-token search returns
    # that directive date for any words-dated daily header (Slip #49's
    # "Tue Dec 1, 2026" title exported as 2026-11-16). Strip the
    # annotations before searching; if the title segment then yields
    # nothing, fall back to the raw line (previous behaviour).
    header = text.split("\n", 1)[0]
    title = re.sub(r"\([^)]*\)", " ", header)
    for line in (title, header):
        m = DATE_RE.search(line)
        if m:
            ctx["date"] = m.group(1)
            break
        # some tracker headers print the date in words ("Wednesday
        # Nov 18, 2026") instead of ISO — parse that form too, from
        # the same first line, so a slip's date is never silently
        # None (Slip #36's header is the case on file)
        months = {name: i + 1 for i, name in enumerate(
            ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
             "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
        mw = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
                       r"[a-z]*\s+(\d{1,2}),\s+(\d{4})",
                       line)
        if mw:
            ctx["date"] = (f"{int(mw.group(3)):04d}-"
                           f"{months[mw.group(1)]:02d}-"
                           f"{int(mw.group(2)):02d}")
            break
    if not ctx["date"]:
        # Fallbacks for headers the two forms above cannot read, in
        # record order: (a) the header's own words in the other orders
        # real trackers use — a range takes its FIRST day ("Nov 9-10,
        # 2026", Slip #12; "Thu/Fri Nov 12-13, 2026", Slip #23) and
        # day-first ("Sat 14 Nov 2026", Slip #28); (b) the lock JSON's
        # own locked_at, read in Calgary time (America/Edmonton).
        # Nothing is invented: every value comes from the slip's own
        # tracker header or its own lock file.
        months = {name: i + 1 for i, name in enumerate(
            ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
             "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
        mon = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
        for pat, order in (
                (mon + r"[a-z]*\s+(\d{1,2})(?:\s*[-–]\s*\d{1,2})?,\s+(\d{4})",
                 "mdy"),
                (r"(\d{1,2})\s+" + mon + r"[a-z]*\s+(\d{4})", "dmy")):
            mw = re.search(pat, header)
            if mw:
                if order == "mdy":
                    mo, dy, yr = months[mw.group(1)], mw.group(2), mw.group(3)
                else:
                    dy, mo, yr = mw.group(1), months[mw.group(2)], mw.group(3)
                ctx["date"] = (f"{int(yr):04d}-{int(mo):02d}-"
                               f"{int(dy):02d}")
                break
    if not ctx["date"] and ctx["tips"]:
        # A slip locked ahead of its slate (the early-lock lane) has
        # no tracker header to date it, and its lock stamp falls on
        # the evening before the games. The slip's date is its slate
        # day: the Calgary date of its first kickoff, from the lock
        # files' own recorded tip times.
        first_tip = min(ctx["tips"].values())
        ctx["date"] = first_tip.astimezone(EDMONTON).date().isoformat()
    if not ctx["date"]:
        for rel in sorted(SLIP_JSONS.get(number, [])):
            try:
                with open(os.path.join(BACKTEST, "data_core", rel),
                          encoding="utf-8") as fh:
                    lock = json.load(fh)
            except (OSError, ValueError):
                continue
            raw = lock.get("locked_at") if isinstance(lock, dict) else None
            if not raw:
                continue
            dt = None
            try:
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                for fmt in ("%Y-%m-%d %H:%M CST", "%Y-%m-%d %H:%M %Z"):
                    try:
                        dt = datetime.strptime(str(raw), fmt).replace(
                            tzinfo=EDMONTON)
                        break
                    except ValueError:
                        continue
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=EDMONTON)
                ctx["date"] = dt.astimezone(EDMONTON).date().isoformat()
                break
    return ctx


def pick_won(pick, winner_text):
    """True/False if the graded winner text settles the pick, else None."""
    if not winner_text or not pick:
        return None
    w = winner_text.upper()
    if pick.strip().upper() == "DRAW":
        return "DRAW" in w
    return pick.strip().upper() in w


def _bet_row(slip_no, ctx, slip, kind, selection, stake, price, game_id, paper,
             headline=True):
    game_name = ctx["games_table"].get(game_id, {}).get("game") \
        or ctx["json_games"].get(game_id, {}).get("game")
    tip = ctx["tips"].get(game_id)
    result = None
    # the slip-level graded result names ONE bet per kind (the headline);
    # extra confidence fires settle on their own games below, never by
    # inheriting the headline fire's result.
    res = (slip.get("results") or {}).get(RESULT_KEY.get(kind, "")) or {} \
        if headline else {}
    if res.get("result") in ("WON", "LOST"):
        result = res["result"]
    elif game_id in ctx["graded"]:
        won = pick_won(selection, ctx["graded"][game_id])
        if won is not None:
            result = "WON" if won else "LOST"
    elif (ctx.get("record") or {}).get(game_id, {}).get("winner"):
        # the validation record grades this game even where the
        # tracker table never carried it (item 179) — same pick_won
        # discipline, on the record's tracker-style winner text.
        won = pick_won(selection, ctx["record"][game_id]["winner"])
        if won is not None:
            result = "WON" if won else "LOST"
    pnl = None
    if result is not None:
        status = "ENDED"
        if stake is not None and price is not None:
            pnl = round(stake * (price - 1), 2) if result == "WON" else -float(stake)
    elif tip is not None:
        status = "UPCOMING" if tip > datetime.now(tz=timezone.utc) else "IN PLAY"
    else:
        status = "IN PLAY"
    return {"slip": slip_no, "game_id": game_id, "game": game_name,
            "pick": selection, "stake_m": stake, "price": price, "kind": kind,
            "paper": paper, "status": status, "result": result, "pnl_m": pnl,
            "fire": None,
            "final_score": (ctx["scores"].get(game_id)
                            or (ctx.get("record") or {}).get(
                                game_id, {}).get("score"))
            if game_id else None,
            "tip_at": edmonton_iso(tip) if tip else None}


def build_bets(slips, contexts):
    rows = []
    for slip in slips:
        n = slip["number"]
        ctx = contexts[n]
        for kind in BET_KIND_ORDER[:-1]:
            if kind == "CONFIDENCE":
                # one row per fire — every fire is its own called bet
                fires = ctx["confidence_fires"] or (
                    [ctx["bet_layer"]["CONFIDENCE"]]
                    if ctx["bet_layer"].get("CONFIDENCE") else [])
                for i, f in enumerate(fires):
                    row = _bet_row(n, ctx, slip, kind, f["selection"],
                                   f["stake_m"], f["price"], f.get("game_id"),
                                   paper=False, headline=(i == 0))
                    row["fire"] = i + 1
                    rows.append(row)
                continue
            b = ctx["bet_layer"].get(kind)
            if not b:
                continue
            rows.append(_bet_row(n, ctx, slip, kind, b["selection"], b["stake_m"],
                                 b["price"], b.get("game_id"),
                                 paper=kind in ("UNDERDOG DESK", "DRAW DESK")))
        for ub in ctx["user_bets"]:
            rows.append(_bet_row(n, ctx, slip, "USER BET", ub["selection"],
                                 ub["stake_m"], ub["price"], ub.get("game_id"),
                                 paper=False))
    return rows


def build_bankroll(slips, contexts):
    """The LIVE bankroll — a tracked ledger of the slips' chosen calls,
    in three separately labelled layers: the grand pick, EVERY
    confidence fire, and the additional CHOSEN BET (named-gap) calls,
    each at its called stake as recorded in the tracker or the lock
    file's bet_layer block. A lock's chosen_bets list also names its
    grand-pick/confidence constituents; those are counted only under
    their own kinds here, never duplicated as CHOSEN BETs. (User
    ruling 2026-11-19: the per-game flat-25m ledger_bet rows in the
    lock files are the strategies' measurement layer and never enter
    this ledger.)
    Scope (user directive 2026-11-18, v8 —
    supersedes the original Slip-#36-first scope): every slip DATED
    on/after the reset date in bankroll_config.json — the billion is
    the system's ledger from the reset day itself, so the slips of
    2026-11-18 (Slips #33, #34, #35 graded, #36 pending at the time of
    the change) all count, and future slips join automatically by
    date. The rule is keyed to the slip's date, never to a hardcoded
    slip number. The Underdog Desk is paper by design: it rides on
    the cards but is EXCLUDED here, and the exclusion is listed in
    paper_excluded. A slip's bets sit in pending until the slip's
    tracker is GRADED — the two-source grade is the only settlement
    event; the live overlay never settles the bankroll. Nothing is
    invented: a graded bet whose game cannot be settled from the
    graded record is reported under unsettled_m, never guessed."""
    cfg = load_bankroll_config()
    start = cfg.get("start_m")
    reset = cfg.get("reset_date") or DEFAULT_BANKROLL_CONFIG["reset_date"]
    ledger, pending, paper_excluded = [], [], []
    history = []
    scoped = []
    out_of_scope = []
    balance = start
    settled_pnl = 0.0
    settled_staked = 0.0
    wins = losses = 0
    pending_m = 0
    unsettled_m = 0
    for slip in sorted(slips, key=lambda s: s["number"]):
        n = slip["number"]
        ctx = contexts.get(n, {})
        sdate = ctx.get("date")
        if not sdate or sdate < reset:
            out_of_scope.append({
                "slip": n, "date": sdate,
                "reason": ("no date on the tracker — cannot be placed "
                           "in the date scope" if not sdate else
                           "dated before tracking began")})
            continue
        scoped.append(n)
        layer = ctx.get("bet_layer", {})
        counted = []
        if layer.get("GRAND PICK"):
            counted.append(("GRAND PICK", layer["GRAND PICK"]))
        fires = ctx.get("confidence_fires") or (
            [layer["CONFIDENCE"]] if layer.get("CONFIDENCE") else [])
        counted += [("CONFIDENCE", f) for f in fires]
        counted += [("CHOSEN BET", b)
                    for b in ctx.get("chosen_bets") or []]
        # CHOSEN CALLS ONLY (user ruling 2026-11-19, superseding the
        # 2026-11-18 every-pick ledger for this site ledger): the
        # per-game ledger_bet rows the lock files record are the
        # strategies' flat-25m measurement layer — they figure ROI
        # in the programme's own books and are NOT counted here.
        # This ledger counts only the bets the user actually rides:
        # the grand pick, every confidence fire, and the additional
        # named-gap chosen bets, at their called stakes.
        for kind in ("UNDERDOG DESK", "DRAW DESK"):
            if layer.get(kind):
                paper_excluded.append({
                    "slip": n, "kind": kind,
                    "pick": layer[kind]["selection"],
                    "price": layer[kind]["price"]})
        graded_slip = slip.get("status") == "GRADED"
        for kind, b in counted:
            stake, price = b.get("stake_m"), b.get("price")
            if not graded_slip:
                pending.append({
                    "slip": n, "kind": kind, "game_id": b.get("game_id"),
                    "pick": b["selection"], "stake_m": stake, "price": price,
                    "status": slip.get("status")})
                if stake:
                    pending_m += stake
                continue
            won = pick_won(b["selection"],
                           ctx["graded"].get(b.get("game_id")))
            if won is None and kind == "GRAND PICK":
                res = (slip.get("results") or {}).get("grand_pick") or {}
                if res.get("result") in ("WON", "LOST"):
                    won = res["result"] == "WON"
            if won is None or stake is None or price is None:
                unsettled_m += stake or 0
                continue
            pnl = round(stake * (price - 1), 2) if won else -float(stake)
            settled_pnl = round(settled_pnl + pnl, 2)
            settled_staked = round(settled_staked + float(stake), 2)
            if balance is not None:
                balance = round(balance + pnl, 2)
            if won:
                wins += 1
            else:
                losses += 1
            ledger.append({
                "slip": n, "kind": kind, "game_id": b.get("game_id"),
                "pick": b["selection"], "stake_m": stake, "price": price,
                "result": "WON" if won else "LOST", "pnl_m": pnl,
                "balance_after_m": balance})
            # history point for the balance chart: the running settled
            # PnL after this bet, stamped at the slip's own date (the
            # finest timestamp the record carries — date-only stamps
            # sit at 00:00, same convention as the activity feed).
            # balance_m stays null while no start_m is configured,
            # exactly as the ledger's balance_after_m does.
            history.append({
                "at": f"{sdate}T00:00:00-06:00",
                "settled_pnl_m": settled_pnl,
                "balance_m": balance})
    settled = wins + losses
    return {
        "start_m": start,
        "reset_date": reset,
        "tracking_since": reset,
        "since": reset,
        "first_tracked_slip": min(scoped) if scoped else None,
        "scoped_slips": scoped,
        "out_of_scope": out_of_scope,
        "balance_m": balance,
        "settled_pnl_m": settled_pnl,
        "settled_staked_m": settled_staked,
        "roi_pct": (round(settled_pnl / settled_staked * 100, 2)
                    if settled_staked else None),
        "wins": wins,
        "losses": losses,
        "record": f"{wins}-{losses}",
        "winrate_pct": round(wins / settled * 100, 2) if settled else None,
        "pending_m": pending_m,
        "pending": pending,
        "ledger": ledger,
        "history": history,
        "paper_excluded": paper_excluded,
        "unsettled_m": unsettled_m,
        "note": ("Chosen calls only — the grand pick, every confidence "
                 "fire, and every additional named-gap chosen bet at "
                 "their called stakes, on every slip dated from the "
                 "start of tracking onward. The strategies' flat-25m "
                 "measurement rows and the paper desks never enter "
                 "this ledger."),
    }


# --------------------------------------------------------------------------
# forward standings
# --------------------------------------------------------------------------

DESK_TOTAL_RE = re.compile(r"Graded:\s*(\d+)\s*·\s*Won:\s*(\d+)\s*·\s*P&L:\s*([+\-−][\d.]+)m")


def parse_desk(relpath):
    text = read_text(os.path.join(BACKTEST, relpath))
    if text is None:
        return None
    m = DESK_TOTAL_RE.search(text)
    if not m:
        return None
    graded, won = int(m.group(1)), int(m.group(2))
    return {"wins": won, "losses": graded - won, "pnl_m": money(m.group(3))}


def parse_forward():
    fwd = {"chosen_bets": None, "confidence": None,
           "underdog_desk": parse_desk("underdog_desk_record.md"),
           "draw_desk": parse_desk("draw_desk_record.md")}
    # chosen-bet + confidence lifetime lines are restated in the newest tracker
    for rel in ("data_badminton/tracking_slip34_nov17.md",
                "data_badminton/tracking_slip33_nov17.md"):
        text = read_text(os.path.join(BACKTEST, rel))
        if text is None:
            continue
        m = re.search(r"chosen-bet record[^*]*\*\*(\d+)-(\d+), \+([\d.]+)m\*\*", text)
        if m and fwd["chosen_bets"] is None:
            fwd["chosen_bets"] = {"wins": int(m.group(1)), "losses": int(m.group(2)),
                                  "pnl_m": num(m.group(3))}
        m = re.search(r"Confidence line[^*]*\*\*(\d+)-(\d+), \+([\d.]+)m\*\*", text)
        if m and fwd["confidence"] is None:
            fwd["confidence"] = {"wins": int(m.group(1)), "losses": int(m.group(2)),
                                 "pnl_m": num(m.group(3))}
        if fwd["chosen_bets"] and fwd["confidence"]:
            break
    return fwd


# --------------------------------------------------------------------------
# stakehunter — sizing-rule findings from stakehunter_log.md verdicts
# --------------------------------------------------------------------------

_SH_RULE_RE = re.compile(
    r"\*\*([A-Z]\d+(?:-[A-Z]+)?)\s+([A-Z0-9 '&×+\-/]+?)\s*—\s*([^*]{0,70}?)\*\*")


def parse_stakehunter():
    """Findings/refutations from the verdicts (Step 4) section of every
    completed Stakehunter cycle. Defensive: returns empty on any failure."""
    empty = {"latest_cycle": None, "findings": []}
    text = read_text(os.path.join(BACKTEST, "stakehunter_log.md"))
    if not text:
        return empty
    findings = []
    latest = None
    try:
        cycles = re.split(r"^## CYCLE (\d+)", text, flags=re.M)
        # cycles = [pre, num, body, num, body, ...]
        for i in range(1, len(cycles) - 1, 2):
            cyc_no = int(cycles[i])
            body = cycles[i + 1]
            v_idx = body.find("Step 4")
            if v_idx == -1:
                continue  # cycle still in progress — no verdicts yet
            verdicts = body[v_idx:]
            end = verdicts.find("\n---")
            if end != -1:
                verdicts = verdicts[:end]
            latest = cyc_no if latest is None else max(latest, cyc_no)
            for m in _SH_RULE_RE.finditer(verdicts):
                rid, rname, tag = m.group(1), clean(m.group(2)), m.group(3).lower()
                if "not a finding" in tag or "no finding" in tag or "refuted" in tag:
                    status = "NOT A FINDING" if "finding" in tag else "REFUTED"
                elif "finding" in tag:
                    status = "FINDING"
                else:
                    continue
                tail = verdicts[m.end():]
                stop = re.search(r"\n\s*(?:\d+\.\s+\*\*|- \*\*|\*\*REFUTED|\*\*STAKEHUNTER)",
                                 tail)
                if stop:
                    tail = tail[:stop.start()]
                verdict = clean(tail).strip(" .")
                if len(verdict) > 230:
                    verdict = verdict[:227].rsplit(" ", 1)[0] + "…"
                findings.append({"id": rid, "name": rname.strip(),
                                 "cycle": cyc_no, "status": status,
                                 "verdict": verdict})
        findings.sort(key=lambda f: (-f["cycle"], f["id"]))
        return {"latest_cycle": latest, "findings": findings}
    except Exception:
        return empty


# --------------------------------------------------------------------------
# vault — COUNT ONLY. The main vault is counted by lines and its contents
# are never parsed. The re-derived sidecar is the one exception: it is
# parsed and validated (schema, provenance, unique game ids) before any
# of its rows may add to the count, and it is never appended to the main
# vault file.
# --------------------------------------------------------------------------

RE_DERIVED_VAULT_FILE = "vault_games_rederived_43_48.csv"
RE_DERIVED_VAULT_PRICE_SOURCE = "frozen_export_2026-11-30"


def _vault_line_count(path):
    try:
        n = 0
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                n += chunk.count(b"\n")
        return max(n - 1, 0)  # minus header row
    except OSError:
        return None


def _staged_vault_count(main_path, staged_path):
    """Rows in the re-derived vault sidecar that may be counted.

    All-or-nothing validation: the sidecar's header must match the main
    vault's exactly, every row must be well-formed, carry the recorded
    re-derivation provenance in price_source, and introduce a game_id
    not already in the main vault or earlier in the sidecar. Any defect
    returns 0 — the sidecar is never partially trusted."""
    try:
        with open(main_path, newline="", encoding="utf-8") as fh:
            main_reader = csv.DictReader(fh)
            main_fields = main_reader.fieldnames
            main_ids = {row.get("game_id") for row in main_reader}
        with open(staged_path, newline="", encoding="utf-8") as fh:
            staged_reader = csv.DictReader(fh)
            if staged_reader.fieldnames != main_fields:
                return 0
            seen, count = set(), 0
            for row in staged_reader:
                if None in row or any(v is None for v in row.values()):
                    return 0
                gid = row.get("game_id")
                if row.get("price_source") != RE_DERIVED_VAULT_PRICE_SOURCE \
                        or not gid or gid in main_ids or gid in seen:
                    return 0
                seen.add(gid)
                count += 1
            return count
    except (OSError, ValueError, csv.Error):
        return 0


def vault_count():
    path = os.path.join(BACKTEST, "vault", "vault_games.csv")
    count = _vault_line_count(path)
    if count is None:
        return None
    staged = os.path.join(BACKTEST, "vault", RE_DERIVED_VAULT_FILE)
    if os.path.exists(staged):
        count += _staged_vault_count(path, staged)
    return count


# --------------------------------------------------------------------------
# integrity — native build from the Integrity Auditor's log
# (data_core/integrity_auditor_log.md). The section reports the auditor's
# LATEST run: run number, run time, claims sampled, canaries run and the
# findings filed, all parsed from that run's own section of the log.
# Two count-bearing strings are re-derived live at export time (the
# behaviour the auditor's sweeps repeatedly verified the site block
# against): the vault seal, computed from the current ledger/vault id
# sets, and the registry DB variant-row count, read read-only from
# mutation_core.db.
#
# Honest limits, by source:
# - claims_checked is parsed from the run's "Claims sampled (N ...)"
#   heading. (The pre-reset exporter's block carried null here — the
#   understatement Run 85's own Finding 4 files. The native build fixes
#   it from the source.)
# - canary_broken is NOT emitted: its source
#   (integrity_canary_ledger.md) is not in the restored backtest, and
#   the frozen list cannot be re-derived from the log without
#   adjudicating 85 runs of verdicts — it is provably not the set of
#   all canary-broken gates (totals_freeze_gate and
#   grading_latency_gate are absent from it despite Run-85 breaks).
# - the registry mirror (mutation_registry.md) is also missing from
#   the restore, so no PASS / content-verified claim is made for it:
#   the field reports UNVERIFIABLE with the live DB count.
# - finding summaries are extracted from the log itself (the canary
#   bullets carry the (Fn) tags; the site-sweep paragraph carries the
#   integrity-block finding). The fuller intake wording lived in
#   discovery_intake.md, which is not restored.
# --------------------------------------------------------------------------

INTEGRITY_LOG_REL = "data_core/integrity_auditor_log.md"


def _integrity_latest_run(text):
    """(run_number, header_line, section_text) of the log's last run."""
    matches = list(re.finditer(r"(?m)^## Run (\d+)\b", text))
    if not matches:
        return None
    m = matches[-1]
    header_end = text.find("\n", m.start())
    header = text[m.start():header_end if header_end >= 0 else len(text)]
    return int(m.group(1)), header, text[m.start():]


def _integrity_last_run_iso(header):
    """ISO timestamp for a run header ('## Run 85 — 2026-11-24 13:15 CST
    (America/Regina)'), in the header's own named zone — the zone the
    auditor recorded the run in."""
    dm = re.search(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})", header)
    if not dm:
        return None
    tz = EDMONTON
    zm = re.search(r"\((America/[\w/]+)\)", header)
    if zm:
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(zm.group(1))
        except Exception:
            tz = EDMONTON
    try:
        dt = datetime(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)),
                      int(dm.group(4)), int(dm.group(5)), tzinfo=tz)
    except ValueError:
        return None
    return dt.isoformat(timespec="seconds")


def _integrity_canary_bullets(section):
    """(bullet_texts, heading_line) of the run's 'Canaries run'
    subsection; ([], None) when the subsection is absent."""
    m = re.search(r"(?m)^### Canaries run[^\n]*$", section)
    if not m:
        return [], None
    rest = section[m.end():]
    nxt = re.search(r"(?m)^### ", rest)
    body = rest[:nxt.start()] if nxt else rest
    bullets, cur = [], None
    for line in body.splitlines():
        if line.startswith("- "):
            if cur is not None:
                bullets.append(cur)
            cur = line[2:].strip()
        elif cur is not None and line.strip():
            cur += " " + line.strip()
    if cur is not None:
        bullets.append(cur)
    return bullets, m.group(0)


def _staged_vault_ids(main_path, staged_path, main_ids):
    """game_ids of the re-derived vault sidecar, under the SAME
    all-or-nothing validation _staged_vault_count applies (header match,
    well-formed rows, recorded provenance, unique ids not already in
    the main vault). Any defect -> empty set: the sidecar is never
    partially trusted."""
    try:
        with open(main_path, newline="", encoding="utf-8") as fh:
            main_fields = csv.DictReader(fh).fieldnames
        with open(staged_path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames != main_fields:
                return set()
            seen = set()
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    return set()
                gid = row.get("game_id")
                if row.get("price_source") != RE_DERIVED_VAULT_PRICE_SOURCE \
                        or not gid or gid in main_ids or gid in seen:
                    return set()
                seen.add(gid)
            return seen
    except (OSError, ValueError, csv.Error):
        return set()


def _integrity_vault_seal():
    """Live seal check, in the frozen block's format. 'Ledger' ids are
    the ledger file's ids net of graduated vault rows (the fitted
    set); 'vault' ids are the vault file's ids plus the validated
    re-derived sidecar's — the same sets vault_count() counts. The
    seal holds when no fitted id appears in the vault and no
    still-sealed vault id has leaked into the ledger (graduated rows
    sit in the ledger by design since the 2026-12-01 opening)."""
    try:
        with open(os.path.join(BACKTEST, "ledger_games.csv"),
                  newline="", encoding="utf-8") as fh:
            ledger_ids = {row.get("game_id") for row in csv.DictReader(fh)}
        main_path = os.path.join(BACKTEST, "vault", "vault_games.csv")
        with open(main_path, newline="", encoding="utf-8") as fh:
            main_rows = list(csv.DictReader(fh))
        main_ids = {row.get("game_id") for row in main_rows}
        graduated = {row.get("game_id") for row in main_rows
                     if (row.get("graduated_on") or "").strip()}
        vault_ids = set(main_ids)
        staged = os.path.join(BACKTEST, "vault", RE_DERIVED_VAULT_FILE)
        if os.path.exists(staged):
            vault_ids |= _staged_vault_ids(main_path, staged, main_ids)
        ledger_ids.discard(None)
        vault_ids.discard(None)
        graduated.discard(None)
    except (OSError, ValueError, csv.Error):
        return None
    fitted = ledger_ids - graduated
    sealed = vault_ids - graduated
    leak = (fitted & vault_ids) | (sealed & ledger_ids)
    if leak:
        return (f"BREACHED (ledger {len(fitted)} ids ∩ vault "
                f"{len(vault_ids)} ids = {len(leak)})")
    return (f"INTACT (ledger {len(fitted)} ids ∩ vault "
            f"{len(vault_ids)} ids = 0)")


def _integrity_registry():
    """Registry clause. The DB side is counted live and read-only
    (mutation_registry variant rows — the census
    registry_mirror_check.py compares the mirror against). The
    markdown mirror itself (mutation_registry.md at the backtest
    root) is missing from the restore, so no PASS / content-verified
    claim can be made for it."""
    try:
        import sqlite3
        con = sqlite3.connect(
            "file:" + os.path.join(BACKTEST, "data_core",
                                   "mutation_core.db") + "?mode=ro",
            uri=True)
        try:
            db_rows = con.execute(
                "SELECT COUNT(*) FROM mutation_registry "
                "WHERE kind='variant'").fetchone()[0]
        finally:
            con.close()
    except Exception:
        return None
    mirror = os.path.join(BACKTEST, "mutation_registry.md")
    if not os.path.exists(mirror):
        return (f"UNVERIFIABLE (mirror mutation_registry.md missing "
                f"from restore; DB variant rows {db_rows:,})")
    return (f"UNVERIFIABLE (mirror present; content check requires "
            f"registry_mirror_check.py; DB variant rows {db_rows:,})")


def parse_integrity():
    """Native integrity section from the auditor's log; None when the
    log is missing or its latest run cannot be parsed (the caller then
    falls back to the double-gated carry-forward, which itself stops
    the moment the log exists)."""
    path = os.path.join(BACKTEST, INTEGRITY_LOG_REL)
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None
    latest = _integrity_latest_run(text)
    if latest is None:
        return None
    run_no, header, section = latest

    claims = None
    m = re.search(r"Claims sampled \((\d+)", section)
    if m:
        claims = int(m.group(1))

    bullets, heading = _integrity_canary_bullets(section)
    canary_gates = canary_fixtures = None
    if heading is not None:
        hm = re.search(r"\(([^)]*)\)", heading)
        inner = hm.group(1) if hm else ""
        gm = re.search(r"(\d+)", inner)
        if gm:
            canary_gates = int(gm.group(1))
        fm = re.search(r"(\d+) fixtures", inner)
        if fm:
            canary_fixtures = int(fm.group(1))
        elif bullets:
            canary_fixtures = len(bullets)

    findings = {}
    for bullet in bullets:
        fm = re.search(r"\(F(\d+)\)", bullet)
        if fm:
            summary = re.sub(r"\s*\(F\d+\)", "", bullet)
            summary = re.sub(r"\s+([.,;])", r"\1", summary).strip()
            findings[int(fm.group(1))] = summary
    sm = re.search(r"integrity F(\d+) \(([^)]*)\)", section)
    if sm and int(sm.group(1)) not in findings:
        findings[int(sm.group(1))] = \
            "Site integrity block — " + sm.group(2).strip()
    findings_list = [{"n": n, "summary": findings[n]}
                     for n in sorted(findings)]
    m = re.search(r"Findings filed: (\d+)", section)
    findings_count = int(m.group(1)) if m else (len(findings_list) or None)

    vault_seal = _integrity_vault_seal()
    registry = _integrity_registry()

    receipts_clauses = []
    if re.search(r"court receipt (VALID|PASS)\b[^;]*?exit 0", section):
        receipts_clauses.append(
            "court receipt PASS (verify_court_state.py exit 0)")
    if registry is not None:
        receipts_clauses.append("registry " + registry)
    if vault_seal is not None:
        receipts_clauses.append("vault seal " + vault_seal)
    receipts = "; ".join(receipts_clauses) if receipts_clauses else None

    out = {"source": INTEGRITY_LOG_REL, "run": run_no,
           "last_run": _integrity_last_run_iso(header),
           "claims_checked": claims,
           "canary_gates": canary_gates,
           "canary_fixtures": canary_fixtures}
    if vault_seal is not None:
        out["vault_seal"] = vault_seal
    if registry is not None:
        out["registry"] = registry
    if receipts is not None:
        out["receipts"] = receipts
    out["findings"] = findings_list
    out["findings_count"] = findings_count
    return out


# --------------------------------------------------------------------------
# agents — network-visual nodes
# --------------------------------------------------------------------------

def parse_agents(kings, challengers, stakehunter=None):
    by_court = {k["court"]: k for k in kings if k}
    agents = []
    now = datetime.now(tz=timezone.utc)
    for name in ["Legacy", "Regime", "Quantum", "Selector", "Vanguard",
                 "Arena", "Discovery", "Edge Finder", "Loss Autopsy",
                 "Stakehunter"]:
        fname = LOG_FILES[name]
        path = os.path.join(BACKTEST, fname)
        last = file_mtime_iso(path)
        status = "idle"
        try:
            age_min = (now - datetime.fromtimestamp(
                os.path.getmtime(path), tz=timezone.utc)).total_seconds() / 60
            status = "active" if age_min <= 90 else "idle"
        except OSError:
            last = None
        headline = None
        if name in by_court:
            k = by_court[name]
            headline = (f"{k['name']} — {k['wins']}-{k['losses']}, "
                        f"{k['roi_pct']:+.2f}% fitted ROI") if k.get("roi_pct") is not None else k["name"]
        elif name == "Arena":
            text = read_text(path, tail_bytes=300_000) or ""
            m = re.findall(r"champion (ARENA-[A-Z0-9\-]+)", text)
            headline = f"Sitting champion: {m[-1]}" if m else None
        elif name == "Discovery":
            text = read_text(path, tail_bytes=300_000) or ""
            m = re.findall(r"## CYCLE (\d+)", text)
            headline = f"Latest search cycle: {m[-1]}" if m else None
        elif name == "Edge Finder":
            text = read_text(path, tail_bytes=400_000) or ""
            m = re.findall(r"\bP(\d{2,3})\b", text[-200_000:])
            headline = f"Latest filing: P{max(int(x) for x in m)}" if m else None
        elif name == "Loss Autopsy":
            n = len(challengers)
            headline = (f"{n} gate-clearing challenger(s) banked "
                        f"(AUTOPSY-6, AUTOPSY-7)") if n else "No challenger yet"
        elif name == "Stakehunter":
            sh = stakehunter or {}
            n_find = sum(1 for f in sh.get("findings", [])
                         if f.get("status") == "FINDING")
            headline = (f"Cycle {sh.get('latest_cycle')}: {n_find} sizing "
                        f"finding(s) banked (proposals only)") if sh.get("latest_cycle") \
                else "No completed cycle yet"
        agents.append({"name": name, "role": AGENT_ROLES[name],
                       "status": status, "last_activity": last,
                       "headline": headline})
    agents.append({"name": "Research Director", "role": AGENT_ROLES["Research Director"],
                   "status": "daily", "last_activity": None,
                   "headline": "Daily brief at 08:15 AM Calgary time"})
    return agents


# --------------------------------------------------------------------------
# hero — the newest slip's card, derived from the slip data built above
# --------------------------------------------------------------------------

def _hero_pick_result(pick, home, away, home_score, away_score):
    """WON/LOST for one pick against a final score, or None when the
    score cannot settle it. The pick must name the home team, the
    away team or the draw exactly — a result is never guessed (the
    same discipline the page's chosen-bet cards apply)."""
    if pick is None or home_score is None or away_score is None:
        return None
    p = str(pick).strip()
    if p.upper() == "DRAW":
        return "WON" if home_score == away_score else "LOST"
    if home and p == home:
        return "WON" if home_score > away_score else "LOST"
    if away and p == away:
        return "WON" if away_score > home_score else "LOST"
    return None


def _row_teams(row):
    """(home, away) team names for one games_list row — the frozen
    detail first, then the graded score split, then the fixture
    string's ' v ' split. Shared by the hero game-state block and
    the per-game display verdict so the two can never resolve a
    game's teams differently."""
    det = row.get("detail") or {}
    gs = row.get("graded_score") or {}
    home = det.get("home") or gs.get("home")
    away = det.get("away") or gs.get("away")
    if not home or not away:
        parts = str(row.get("game") or "").split(" v ")
        if len(parts) == 2:
            home = home or parts[0].strip() or None
            away = away or parts[1].strip() or None
    return home, away


def _display_verdict(row):
    """LOOK-27 (owner complaint, 2026-12-13): the DISPLAY-ONLY
    verdict for one games_list row's own pick — "WON" / "LOST" /
    None. The graded outcome, where the tracker grade has landed,
    is the truth and is mirrored exactly. Otherwise the verdict is
    read off the SAME display_final_score the game cards print,
    via _hero_pick_result — the one read-off rule the hero block
    already uses: the pick must name the home team, the away team
    or the draw exactly, so a totals / spread / otherwise ambiguous
    pick gets NO verdict rather than an invented one. Display only:
    this never touches settlement — outcome / winner / pnl stay
    with the two-source grade alone, exactly as display_final_score
    already does."""
    if not isinstance(row, dict):
        return None
    outcome = row.get("outcome")
    if outcome in ("WON", "LOST"):
        return outcome
    if row.get("display_state") != "final":
        return None
    fs = row.get("display_final_score")
    if not fs:
        return None
    m = re.match(r"^(\d+)-(\d+)$", str(fs).strip())
    if not m:
        return None
    home, away = _row_teams(row)
    return _hero_pick_result(row.get("pick"), home, away,
                             int(m.group(1)), int(m.group(2)))


def _hero_game_state(row, pick, price, stake):
    """LOOK-26 (owner complaint, 2026-12-13): the clock-and-verdict
    block for one hero-area bet — tip time, state (scheduled / live /
    final), the current or final score, the winner, and once final
    this pick's result and its money on the flat hero stake
    (+stake x price - stake on a win, -stake on a loss). Derived
    ONLY from the bet's own games_list row — the single source of
    truth the slip accordions render from — never hardcoded and
    never re-derived from a second path. Settlement discipline is
    unchanged: where the row carries the graded winner text, the
    result follows it via pick_won (the exporter's own rule); the
    live overlay's score settles the DISPLAY verdict only where no
    grade exists yet, exactly as display_final_score already does.
    A game the row cannot place carries state None and no invented
    fields."""
    if not isinstance(row, dict):
        return None
    live = row.get("live") or {}
    gs = row.get("graded_score") or {}
    home, away = _row_teams(row)
    state = {"game_id": row.get("game_id"), "tip_at": row.get("tip_at"),
             "state": None, "home": home, "away": away,
             "home_score": None, "away_score": None,
             "final_score": None, "winner": None, "result": None,
             "pnl_usd": None, "clock": None, "period": None,
             "detail": None}
    graded_winner = row.get("winner")
    live_state = live.get("state")
    if graded_winner or live_state == "final":
        state["state"] = "final"
    elif live_state == "in":
        state["state"] = "live"
    elif live_state == "scheduled":
        state["state"] = "scheduled"
    elif row.get("tip_at"):
        try:
            tip = datetime.fromisoformat(str(row["tip_at"]))
            if tip.tzinfo is None:
                tip = tip.replace(tzinfo=EDMONTON)
            if tip > datetime.now(tz=timezone.utc):
                state["state"] = "scheduled"
        except ValueError:
            pass
    if state["state"] in ("live", "final"):
        hs, aws = live.get("home_score"), live.get("away_score")
        if hs is None:
            hs, aws = gs.get("home_score"), gs.get("away_score")
        if hs is None and row.get("final_score"):
            m2 = re.match(r"^(\d+)-(\d+)$",
                          str(row["final_score"]).strip())
            if m2:
                hs, aws = int(m2.group(1)), int(m2.group(2))
        state["home_score"], state["away_score"] = hs, aws
        state["clock"] = live.get("clock")
        state["period"] = live.get("period")
        state["detail"] = live.get("detail")
    if state["state"] == "final":
        state["final_score"] = row.get("display_final_score") \
            or row.get("final_score")
        hs, aws = state["home_score"], state["away_score"]
        if state["final_score"] is None and hs is not None \
                and aws is not None:
            state["final_score"] = f"{hs}-{aws}"
        if hs is not None and aws is not None:
            state["winner"] = home if hs > aws else (
                away if aws > hs else "Draw")
        result = None
        if graded_winner:
            won = pick_won(pick, graded_winner)
            if won is not None:
                result = "WON" if won else "LOST"
        if result is None:
            result = _hero_pick_result(pick, home, away, hs, aws)
        state["result"] = result
        if result is not None and price is not None \
                and stake is not None:
            state["pnl_usd"] = round(stake * (price - 1), 2) \
                if result == "WON" else -float(stake)
    return state


def build_hero(slips, contexts, bust_courts=None):
    """Hero block for the newest slip, derived ONLY from that slip's own
    built data (never hardcoded): slip/date/status from the slip entry,
    grand_pick from its GRAND PICK top-3 row (falling back to the parsed
    grand_pick joined to its games_list row for the fixture name), and
    court_agrees from the frozen per-game king picks in the slip context
    detail — a game where >= 4 kings took the same side (the threshold
    the site's own empty-state copy states), and chosen_bets /
    chosen_shortfall from the slip's own lock files
    (parse_json_chosen_set) for the "Your bets to place" panel. The
    hero slip is the newest LOCKED slip: a slip only carries a lock
    status (LOCKED / PART-GRADED / GRADED) because its own lock
    record or tracker lock line states it, so an unlocked draft or
    research placeholder — no lock, no lock status — can never
    become hero. The hero's grand_pick is that slip's own, and it
    is null when the slip carries none: since §5 rule 29 (the
    grower rule, CONTINUITY item 406) a locked slip may carry no
    grand pick at all (slips 70+ lock with chosen + grand pick
    stamped empty when no ranked grower could name a pick), and the
    hero still follows the slip — the page renders a null grand
    pick as its empty state, and the slip's stamped shortfall
    reason rides in chosen_shortfall. (Derivation changed
    2026-12-19: the previous newest-slip-WITH-a-grand-pick rule
    froze the hero on slip 69 once slips 70-72 locked pick-less,
    and the refresh bridge's gate correctly refused to publish.)
    Returns None only when no locked slip exists, so a source-less
    run emits no hero rather than a fabricated one.

    Wave 1 item 3 (§5 rule 21, 2026-12-04): bust courts never vote —
    court_agrees counts LIVING kings only, and "of" is the living
    count. The frozen per-game detail keeps every court's pick as
    record (the kings cards label the busts); only the agreement
    count filters. A missing/empty bust set means no filter (old
    behaviour), so a board-less run cannot invent a bust.

    best_king is deliberately None: the frozen example's best_king is
    keyed to the Era-2 board (basis "era2"), which this exporter does
    not build (parse_forward carries no era2 block), and its picks list
    is empty on a graded slip, so no derivation rule can be verified
    from the one example on record. The site renders a null best_king
    exactly as it renders the frozen empty-picks one ("None today")."""
    if not slips:
        return None
    # Hero is the newest LOCKED slip. Scanning newest-first and
    # requiring a lock status means an unlocked research placeholder
    # for the NEXT slip — no lock, no lock status — can never shadow
    # the live hero and null the export (that froze the site on
    # 2026-12-01 when slip-50 research files appeared during the
    # slip-50 build). The grand pick is the selected slip's own and
    # may be None (a §5 rule 29 grower lock): the hero follows the
    # slip, never an older slip's pick.
    slip = None
    gp = None
    for cand in sorted(slips, key=lambda s: s["number"], reverse=True):
        if cand.get("status") not in ("LOCKED", "PART-GRADED", "GRADED"):
            continue
        cand_gp = None
        for t in cand.get("top3") or []:
            if t.get("kind") == "GRAND PICK" and t.get("pick"):
                cand_gp = {"game": t.get("game"), "pick": t["pick"],
                           "price": t.get("price"),
                           "game_id": t.get("game_id")}
                break
        if cand_gp is None and cand.get("grand_pick"):
            sel = cand["grand_pick"].get("selection")
            cand_gp = {"game": None, "pick": sel,
                       "price": cand["grand_pick"].get("price"),
                       "game_id": None}
        if cand_gp is not None and not cand_gp.get("game") \
                and cand_gp.get("pick"):
            # the top-3 row's fixture name rides on its game_id, which a
            # tracker can fail to record; the slip's own games list
            # carries the same pick with its fixture — join on the pick,
            # invent nothing.
            joined = next(
                (g for g in cand.get("games_list")
                 or [] if g.get("pick") == cand_gp["pick"]), None)
            if joined is not None:
                cand_gp["game"] = joined.get("game")
                cand_gp["game_id"] = joined.get("game_id")
        if cand_gp is not None and not cand_gp.get("game_id") \
                and cand_gp.get("game"):
            # a grand pick recorded without its game_id (the parsed
            # grand_pick fallback) still joins to its games_list row
            # by the fixture name the join above recovered.
            cand_gp["game_id"] = next(
                (g.get("game_id") for g in cand.get("games_list")
                 or [] if g.get("game") == cand_gp["game"]), None)
        slip, gp = cand, cand_gp
        break
    if slip is None:
        return None
    ctx = contexts.get(slip["number"]) or {}
    games_by_id = {g.get("game_id"): g for g in slip.get("games_list") or []}
    agrees = []
    bust = bust_courts or set()
    for gid, det in (ctx.get("detail") or {}).items():
        kings = [k for k in (det or {}).get("kings") or []
                 if k.get("court") not in bust]
        if len(kings) < 4:
            continue
        by_side = {}
        for k in kings:
            if k.get("pick"):
                by_side.setdefault(k["pick"], []).append(k)
        for side, ks in by_side.items():
            if len(ks) >= 4:
                agrees.append({
                    "game": games_by_id.get(gid, {}).get("game"),
                    "side": side, "price": ks[0].get("price"),
                    "agree": len(ks), "of": len(kings)})
    chosen_set, chosen_shortfall = parse_json_chosen_set(slip["number"])
    # LOOK-26: every hero-area bet carries its clock-and-verdict
    # block, joined to its games_list row by game_id — the grand
    # pick and each chosen bet alike, from the one derivation. A
    # slip with no grand pick (a §5 rule 29 grower lock) exports
    # grand_pick as null — the stamped empty state; there is no
    # pick to carry a game_state.
    if gp is not None:
        gp["game_state"] = _hero_game_state(
            games_by_id.get(gp.get("game_id")), gp.get("pick"),
            gp.get("price"), HERO_STAKE_USD)
    for bet in chosen_set or []:
        bet["game_state"] = _hero_game_state(
            games_by_id.get(bet.get("game_id")), bet.get("pick"),
            bet.get("price"), HERO_STAKE_USD)
    return {"slip": slip["number"], "date": slip.get("date"),
            "status": slip.get("status"), "grand_pick": gp,
            "court_agrees": agrees, "best_king": None,
            "stake_usd": HERO_STAKE_USD,
            "chosen_bets": chosen_set,
            "chosen_shortfall": chosen_shortfall}


# --------------------------------------------------------------------------
# carry-forward — research / integrity / forward sections whose
# programme sources are not restored yet
# --------------------------------------------------------------------------

def _previous_status():
    """The status.json beside this script (the last published export),
    or None. Read before main() writes anything."""
    try:
        with open(os.path.join(SITE_DIR, "status.json"),
                  encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _carry_forward(prev, key, source_rels):
    """Copy prev[key] through UNCHANGED, and only when (a) a previous
    status exists and carries the section, and (b) every known source
    file for the section is missing from BACKTEST. The copied block
    keeps its own internal timestamps (integrity run date, research
    agents' last_activity, exam graded_on) — nothing in it is refreshed
    or re-dated, and no freshness is claimed for it. As soon as a source
    file reappears the carry stops and a real parser owns the section
    (parse_integrity / parse_forward)."""
    if not prev:
        return None
    section = prev.get(key)
    if not section:
        return None
    for rel in source_rels:
        if rel and os.path.exists(os.path.join(BACKTEST, rel)):
            return None
    return section


# --------------------------------------------------------------------------
# live feeds for the command-centre tabs (2026-12-01): the Forward
# Proving Loop board, the per-sport ledger summary, CLV watcher
# captures, and the event stream. Every feed reads a real programme
# source; a missing or unparseable source yields None / an empty
# structure for that feed — never an invented number.
# --------------------------------------------------------------------------

def parse_proving_board():
    """The Forward Proving Loop board, embedded verbatim from its own
    file (data_core/proving/proving_board.json). Forward records ONLY:
    the board's own charter keeps fitted numbers off it, the exporter
    adds nothing to it, and the page renders it apart from the kings'
    fitted lines."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "proving_board.json")
    try:
        with open(path, encoding="utf-8") as fh:
            board = json.load(fh)
    except (OSError, ValueError):
        return None
    return board if isinstance(board, dict) else None


def _annotate_board_legs(proving):
    """Leaders-board eligibility (CONTINUITY item 533, owner complaint
    2026-12-31): attach each board candidate's reliability legs
    (payer / placeable) from reliability_card.json, plus the card's
    full-pass list. The Leaders board may only rank strategies a
    person could actually bet: a measuring tool (beat-the-close —
    payer FAIL, placeable FAIL) or a retired name must never wear
    the leader crown or carry a "makes picks" tag. A missing or
    unreadable card leaves the board unannotated, and the page
    falls back to its previous behaviour — nothing is invented."""
    if not isinstance(proving, dict):
        return proving
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "reliability_card.json")
    try:
        with open(path, encoding="utf-8") as fh:
            card = json.load(fh)
    except (OSError, ValueError):
        return proving
    if not isinstance(card, dict):
        return proving
    legs = {}
    for r in card.get("candidates") or []:
        if isinstance(r, dict) and r.get("id"):
            legs[r["id"]] = r.get("legs") or {}
    full_pass = set(card.get("full_pass") or [])
    for c in proving.get("candidates") or []:
        if not isinstance(c, dict):
            continue
        lg = legs.get(c.get("id"))
        if lg is None:
            continue
        c["board_legs"] = {"payer": lg.get("payer"),
                           "placeable": lg.get("placeable")}
        c["full_pass"] = c.get("id") in full_pass
    proving["full_pass"] = sorted(full_pass)
    return proving


def parse_top_performer(proving=None):
    """TOP PERFORMER section (owner directive 2026-12-20, CONTINUITY
    item 432): every graph and chart on the site displays the top
    performer. Derived at export time from the proving board: the
    board's own `challenger` field names the current leader — never
    hard-coded here, so when the leader changes the site follows on
    the next export. Every figure comes from the leader's own graded
    receipts (candidate.receipts): bets, wins, losses and profit at
    the board's flat 25m stake, converted to the site's $5-flat
    dollars (dollars = pnl_m / 5), plus a per-slip series with the
    running total. A missing board, no challenger, a leader absent
    from the board, or a leader with no usable receipts yields None
    and the page simply has no top-performer chart — nothing is
    invented."""
    if not isinstance(proving, dict):
        return None
    leader_id = proving.get("challenger")
    # Leaders-board eligibility (item 533): the board's challenger is
    # named on record alone and can be a measuring tool nobody can
    # bet (beat-the-close held it at +22.01% while failing the payer
    # and placeable legs). The site's top performer must be bettable:
    # when the challenger fails either leg, the crown passes to the
    # reliability card's full-pass leader; if there is none, there is
    # no top performer — nothing is invented. When no candidate
    # carries legs at all (card missing), the challenger stands as
    # before.
    def _cand(cid):
        for c in proving.get("candidates") or []:
            if isinstance(c, dict) and c.get("id") == cid:
                return c
        return None

    def _bettable(cid):
        c = _cand(cid)
        if c is None:
            return False
        lg = c.get("board_legs") or {}
        return lg.get("payer") == "PASS" and lg.get("placeable") == "PASS"

    _annotated = any(isinstance(c, dict) and "board_legs" in c
                     for c in proving.get("candidates") or [])
    if leader_id and _annotated and not _bettable(leader_id):
        leader_id = None
        for fid in proving.get("full_pass") or []:
            if _bettable(fid):
                leader_id = fid
                break
    if not leader_id:
        return None
    cand = None
    for c in proving.get("candidates") or []:
        if isinstance(c, dict) and c.get("id") == leader_id:
            cand = c
            break
    if cand is None:
        return None
    receipts = []
    for r in cand.get("receipts") or []:
        if not isinstance(r, dict):
            continue
        gid = r.get("game_id") or ""
        pnl = r.get("pnl_m")
        if not gid or not isinstance(pnl, (int, float)):
            continue
        head = str(gid).split("-")[0]
        if len(head) < 2 or not head[1:].isdigit():
            continue
        receipts.append((int(head[1:]), r))
    if not receipts:
        return None
    wins = sum(1 for _, r in receipts if r.get("result") == "won")
    losses = sum(1 for _, r in receipts if r.get("result") == "lost")
    bets = len(receipts)
    total_m = sum(r["pnl_m"] for _, r in receipts)
    roi_pct = round(total_m / (25.0 * bets) * 100, 2) if bets else 0.0
    by_slip = {}
    for slip_no, r in receipts:
        row = by_slip.setdefault(slip_no, {"slip": slip_no, "bets": 0,
                                           "wins": 0, "losses": 0,
                                           "_m": 0.0})
        row["bets"] += 1
        if r.get("result") == "won":
            row["wins"] += 1
        elif r.get("result") == "lost":
            row["losses"] += 1
        row["_m"] += r["pnl_m"]
    series = []
    cum_m = 0.0
    for slip_no in sorted(by_slip):
        row = by_slip[slip_no]
        cum_m += row["_m"]
        series.append({
            "slip": slip_no,
            "bets": row["bets"],
            "wins": row["wins"],
            "losses": row["losses"],
            "profit_usd": round(row["_m"] / 5.0, 2),
            "cumulative_usd": round(cum_m / 5.0, 2),
        })
    return {
        "id": leader_id,
        "name": cand.get("name") or leader_id,
        "plain_name": FOLLOW_ALONG_PLAIN_NAMES.get(leader_id),
        "priced": bets,
        "wins": wins,
        "losses": losses,
        "roi_pct": roi_pct,
        "profit_usd": round(total_m / 5.0, 2),
        "series": series,
        "source": ("data_core/proving/proving_board.json — the board's "
                   "challenger (current leader) and its graded receipts"),
        "as_of": proving.get("generated_at"),
    }


# Proving Lane block (Wave 8 item 1's display, CONTINUITY item 465;
# owner ask 2026-12-22): the 24-seat tournament ladder, derived at
# export time from data_core/proving/proving_lane.json (the lane's
# own ranked roster) and reliability_card.json (the full-pass list)
# — never hard-coded here, so when the lane reseeds the site follows
# on the next export. MOVEMENT: this exporter keeps a dated snapshot
# of the roster in data_core/proving/proving_lane_history.jsonl —
# one line per lane board, keyed by the lane file's
# board_generated_at, appended the first time an export sees a new
# board stamp (the lane regenerates nightly with the proving board,
# so the history grows one line a night). Each seat's movement is
# read against the previous snapshot: "up"/"down" by seats climbed
# or lost, "new" when it was not seated before, and seats that fell
# out are named under `dropped`. The first snapshot ever has nothing
# before it: every seat reads "first" (first seating), stated
# plainly. A missing or unreadable lane file yields None and the
# page simply has no lane section — nothing is invented.
_LANE_LEG_ORDER = ("payer", "placeable", "halves", "floor",
                   "best3", "toll")


def _lane_leg_state(raw):
    if raw == "PASS":
        return "pass"
    if raw == "FAIL":
        return "fail"
    return "notyet"


def parse_proving_lane():
    lane_path = os.path.join(BACKTEST, "data_core", "proving",
                             "proving_lane.json")
    card_path = os.path.join(BACKTEST, "data_core", "proving",
                             "reliability_card.json")
    hist_path = os.path.join(BACKTEST, "data_core", "proving",
                             "proving_lane_history.jsonl")
    try:
        with open(lane_path) as fh:
            lane = json.load(fh)
    except Exception:
        return None
    if not isinstance(lane, dict) or not lane.get("roster"):
        return None
    full_pass = []
    living = None
    card_names = {}
    try:
        with open(card_path) as fh:
            card = json.load(fh)
        if isinstance(card, dict):
            full_pass = [x for x in (card.get("full_pass") or [])
                         if isinstance(x, str)]
            living = card.get("living_candidates")
            for c in card.get("candidates") or []:
                if isinstance(c, dict) and c.get("id"):
                    card_names[c["id"]] = c.get("name") or c["id"]
    except Exception:
        pass
    if not full_pass:
        kl = lane.get("kill_line_800") or {}
        full_pass = [x for x in (kl.get("reliability_full_pass") or [])
                     if isinstance(x, str)]
    full_pass_set = set(full_pass)
    roster = [r for r in lane.get("roster") or []
              if isinstance(r, dict) and r.get("id")]
    roster_ids = [r["id"] for r in roster]
    board_stamp = lane.get("board_generated_at")

    # --- movement snapshots (best effort; a failed history read or
    # write never breaks the export — seats ship without arrows) ---
    snapshots = []
    try:
        with open(hist_path) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    snap = json.loads(line)
                except Exception:
                    continue
                if isinstance(snap, dict) and snap.get("roster_ids"):
                    snapshots.append(snap)
    except Exception:
        snapshots = []
    prev = None
    match_idx = None
    for i, snap in enumerate(snapshots):
        if board_stamp and snap.get("board_generated_at") == board_stamp:
            match_idx = i
    if match_idx is None:
        prev = snapshots[-1] if snapshots else None
        try:
            snap = {"date": edmonton_iso(datetime.now(timezone.utc))[:10],
                    "board_generated_at": board_stamp,
                    "roster_ids": roster_ids}
            with open(hist_path, "a") as fh:
                fh.write(json.dumps(snap) + "\n")
            snapshots.append(snap)
        except Exception:
            pass
    elif match_idx > 0:
        prev = snapshots[match_idx - 1]
    prev_rank = {}
    if prev:
        for i, rid in enumerate(prev.get("roster_ids") or []):
            prev_rank[rid] = i + 1

    name_by_id = dict(card_names)
    for r in roster:
        name_by_id[r["id"]] = r.get("name") or r["id"]
    for r in lane.get("waiting_room") or []:
        if isinstance(r, dict) and r.get("id"):
            name_by_id.setdefault(r["id"], r.get("name") or r["id"])

    seats = []
    for i, r in enumerate(roster):
        rank = i + 1
        legs_in = r.get("card_legs") or {}
        legs = [{"key": k, "state": _lane_leg_state(legs_in.get(k))}
                for k in _LANE_LEG_ORDER]
        if prev is None:
            movement = {"move": "first"}
        elif r["id"] not in prev_rank:
            movement = {"move": "new"}
        else:
            delta = prev_rank[r["id"]] - rank
            if delta > 0:
                movement = {"move": "up", "seats": delta}
            elif delta < 0:
                movement = {"move": "down", "seats": -delta}
            else:
                movement = {"move": "same"}
        seats.append({
            "rank": rank,
            "id": r["id"],
            "name": r.get("name") or r["id"],
            "status": r.get("status"),
            "priced": r.get("priced"),
            "roi_pct": r.get("roi_pct"),
            "standard_clv_pp": r.get("standard_clv_pp"),
            "legs": legs,
            "legs_pass": sum(1 for lg in legs
                             if lg["state"] == "pass"),
            "full_pass": r["id"] in full_pass_set,
            "movement": movement,
        })
    dropped = []
    if prev:
        now_set = set(roster_ids)
        for rid, rk in sorted(prev_rank.items(),
                              key=lambda kv: kv[1]):
            if rid not in now_set:
                dropped.append({"id": rid,
                                "name": name_by_id.get(rid, rid),
                                "prev_rank": rk})
    kill = lane.get("kill_line_800") or {}
    kill_status = kill.get("status") or ""
    kill_word = (kill_status.split(" — ")[0].strip()
                 if kill_status else None)
    return {
        "seats": seats,
        "seat_count": len(seats),
        "full_pass": full_pass,
        "waiting_count": len(lane.get("waiting_room") or []),
        "living_candidates": living,
        "fresh_games_available": lane.get("fresh_games_available"),
        "games_to_800": lane.get("games_to_800"),
        "kill_line_status": kill_word,
        "kill_line_text": kill_status or None,
        "dropped": dropped,
        "movement_basis": ("first seating" if prev is None else
                           "the board of " +
                           str((prev.get("date") or
                                prev.get("board_generated_at") or ""))[:10]),
        "as_of": board_stamp,
        "source": ("data_core/proving/proving_lane.json + "
                   "reliability_card.json — the lane's own ranked "
                   "roster; movement vs proving_lane_history.jsonl"),
    }


# Picker Contracts block (CONTINUITY item 471; owner ask
# 2026-12-22: "how do you start signing people that can hold this
# job" + he still could not see hero cards of the strategies or
# the tournament ladder): who is signed to what in the hunt for a
# daily picker, derived at export time from reliability_card.json
# (the six-check card), grower_ranking.json (who last held the
# grower/picker job) and proving_lane.json (the sharp-book score)
# — every tier computed from the card, never hard-coded, so the
# signing class reseeds itself on the next export. Tiers:
#   HEAD_PICKER        full six-check pass AND >=100 priced AND
#                      bettable before the game AND payer named
#                      AND grower-eligible (active, >=80 priced,
#                      both halves positive, second half at least
#                      as strong as the first — §5 rule 29).
#   SIGNED_SPECIALIST  full six-check pass but short of the head
#                      job (under the 100-bet bar, or not a
#                      grower) — signed, and followed, as a
#                      specialist.
#   TRIALIST           payer named + bettable + both halves pass
#                      + >=20 priced, with the legs it still
#                      fails or cannot yet be judged on named.
#   SCOUT_ONLY         profit % positive but the payer check or
#                      the bettable check fails — it can be
#                      watched and followed; it cannot pick.
#   LOST_THE_JOB       held the grower/picker job on the last
#                      grower ranking and no longer qualifies.
# Display/data only: no candidate, spec, status, proof bar,
# rule 29 or pick seating is touched by this block.
_PICKER_LEG_PLAIN = {
    "payer": "who pays is named",
    "placeable": "can be bet before the game",
    "halves": "both halves of its record make money",
    "floor": "its worst stretch still makes money",
    "best3": "still profits with its three best days removed",
    "toll": "beats the book's fee",
}
_PICKER_LEG_FAIL_PLAIN = {
    "payer": "no payer is named for it",
    "placeable": "it cannot be bet before the game",
    "halves": "its two halves no longer both make money",
    "floor": "its worst stretch loses money",
    "best3": "its profit vanishes with its three best days removed",
    "toll": "it does not beat the book's fee",
}
_PICKER_TIER_LABELS = {
    "HEAD_PICKER": "Head picker — holds the job",
    "SIGNED_SPECIALIST": "Signed specialist",
    "TRIALIST": "On trial",
    "SCOUT_ONLY": "Scout only — cannot pick",
    "LOST_THE_JOB": "Lost the job",
}


def _picker_grower_eligible(entry):
    det = entry.get("detail") or {}
    h1 = det.get("half1_roi_pct")
    h2 = det.get("half2_roi_pct")
    return (entry.get("status") == "active"
            and (entry.get("priced") or 0) >= 80
            and isinstance(h1, (int, float))
            and isinstance(h2, (int, float))
            and h1 > 0 and h2 > 0 and h2 >= h1)


def parse_picker_contracts():
    card_path = os.path.join(BACKTEST, "data_core", "proving",
                             "reliability_card.json")
    grower_path = os.path.join(BACKTEST, "data_core", "proving",
                               "grower_ranking.json")
    lane_path = os.path.join(BACKTEST, "data_core", "proving",
                             "proving_lane.json")
    try:
        with open(card_path) as fh:
            card = json.load(fh)
    except Exception:
        return None
    if not isinstance(card, dict) or not card.get("candidates"):
        return None
    full_pass_set = set(x for x in (card.get("full_pass") or [])
                        if isinstance(x, str))
    prev_holders = set()
    try:
        with open(grower_path) as fh:
            grower = json.load(fh)
        for g in (grower.get("growers") or []):
            if isinstance(g, dict) and g.get("id") and g.get("is_grower"):
                prev_holders.add(g["id"])
    except Exception:
        pass
    clv_by_id = {}
    board_stamp = None
    fresh = card.get("fresh_games_available")
    try:
        with open(lane_path) as fh:
            lane = json.load(fh)
        board_stamp = lane.get("board_generated_at")
        if fresh is None:
            fresh = lane.get("fresh_games_available")
        for r in (lane.get("roster") or []) + (lane.get("waiting_room") or []):
            if isinstance(r, dict) and r.get("id"):
                clv_by_id[r["id"]] = r.get("standard_clv_pp")
    except Exception:
        pass

    def build_entry(c, tier, note, needs):
        legs_in = c.get("legs") or {}
        legs = [{"key": k, "state": _lane_leg_state(legs_in.get(k))}
                for k in _LANE_LEG_ORDER]
        return {
            "id": c.get("id"),
            "name": c.get("name") or c.get("id"),
            "tier": tier,
            "tier_label": _PICKER_TIER_LABELS[tier],
            "status": c.get("status"),
            "priced": c.get("priced"),
            "W": c.get("W"),
            "L": c.get("L"),
            "roi_pct": c.get("roi_pct"),
            "standard_clv_pp": clv_by_id.get(c.get("id")),
            "legs": legs,
            "legs_pass": sum(1 for lg in legs if lg["state"] == "pass"),
            "legs_failing": [_PICKER_LEG_PLAIN[lg["key"]] for lg in legs
                             if lg["state"] == "fail"],
            "legs_pending": [_PICKER_LEG_PLAIN[lg["key"]] for lg in legs
                             if lg["state"] == "notyet"],
            "note": note,
            "needs": needs,
        }

    head_picker = None
    signed, trialists, scouts, lost = [], [], [], []
    for c in card.get("candidates") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        cid = c["id"]
        legs = c.get("legs") or {}
        priced = c.get("priced") or 0
        roi = c.get("roi_pct")
        full = (cid in full_pass_set
                or all(legs.get(k) == "PASS" for k in _LANE_LEG_ORDER))
        grower_ok = _picker_grower_eligible(c)
        to_100 = max(0, 100 - priced)
        if (full and priced >= 100 and legs.get("placeable") == "PASS"
                and legs.get("payer") == "PASS" and grower_ok):
            note = ("Holds the daily picker job: passed all six checks "
                    "with %d priced bets, can be bet before the game, "
                    "who pays is named, and its record is still "
                    "growing." % priced)
            head_picker = build_entry(c, "HEAD_PICKER", note, [])
            continue
        if full:
            needs = []
            if to_100:
                needs.append("%d more priced bets to the 100-bet bar"
                             % to_100)
            if not grower_ok:
                needs.append("a growing record — both halves positive "
                             "with the second half at least as strong "
                             "as the first")
            note = ("Passed all six checks — signed. It cannot hold "
                    "the head picker job yet: "
                    + ("; ".join(needs) if needs else "it is signed "
                       "as a specialist")
                    + ". It bets only its own spots, and it is "
                      "followed on those spots.")
            signed.append(build_entry(c, "SIGNED_SPECIALIST", note,
                                      needs))
            continue
        if cid in prev_holders and not grower_ok:
            failing = [_PICKER_LEG_FAIL_PLAIN[k] for k in _LANE_LEG_ORDER
                       if legs.get(k) == "FAIL"]
            note = ("It held the daily picker job as the top-ranked "
                    "grower, and lost it: its record has since "
                    "slipped to %s%%"
                    % (("%+.2f" % roi) if isinstance(roi, (int, float))
                       else "—")
                    + ((" — it now fails on: " + "; ".join(failing))
                       if failing else "")
                    + ". Under the grower rule it gets the job back "
                      "only by qualifying as a grower again at a "
                      "lock.")
            needs = ["qualify as a grower again at a lock — both "
                     "halves positive, second half at least as "
                     "strong as the first"]
            lost.append(build_entry(c, "LOST_THE_JOB", note, needs))
            continue
        if (legs.get("payer") == "PASS"
                and legs.get("placeable") == "PASS"
                and legs.get("halves") == "PASS" and priced >= 20):
            missing = []
            for k in _LANE_LEG_ORDER:
                st = legs.get(k)
                if st == "FAIL":
                    missing.append("still fails — "
                                   + _PICKER_LEG_FAIL_PLAIN[k])
                elif st != "PASS":
                    if k == "floor" and priced < 50:
                        missing.append("its worst-stretch check "
                                       "needs 50 priced bets before "
                                       "it can be judged — %d more "
                                       "bets" % (50 - priced))
                    else:
                        missing.append("not enough bets yet to "
                                       "judge: "
                                       + _PICKER_LEG_PLAIN[k])
            if to_100:
                missing.append("%d more priced bets to the 100-bet "
                               "bar" % to_100)
            note = ("On trial for the picker job: who pays is "
                    "named, it can be bet before the game, and both "
                    "halves of its record make money. Still to "
                    "prove: "
                    + ("; ".join(missing) if missing else "nothing "
                       "but the 100-bet bar") + ".")
            trialists.append(build_entry(c, "TRIALIST", note,
                                         missing))
            continue
        if (isinstance(roi, (int, float)) and roi > 0
                and (legs.get("payer") == "FAIL"
                     or legs.get("placeable") == "FAIL")):
            why = []
            if legs.get("placeable") == "FAIL":
                why.append("its pick is only known at the closing "
                           "price, so the bet can never be placed "
                           "before the game")
            if legs.get("payer") == "FAIL":
                why.append("nobody has been named as paying for "
                           "its edge")
            note = ("Profitable on paper, but it cannot pick: "
                    + "; and ".join(why)
                    + ". A scout — it shows where the money sits; "
                      "it cannot hold the picker job.")
            scouts.append(build_entry(c, "SCOUT_ONLY", note,
                                      ["a way to name its bet before "
                                       "the game and a named payer "
                                       "before it could ever pick"]))
            continue
    signed.sort(key=lambda e: (-(e["priced"] or 0),
                               -(e["roi_pct"] or 0)))
    trialists.sort(key=lambda e: (6 - e["legs_pass"],
                                  len(e["legs_failing"]),
                                  -(e["priced"] or 0)))
    scouts.sort(key=lambda e: (-(e["priced"] or 0),
                               -(e["roi_pct"] or 0)))
    lost.sort(key=lambda e: (-(e["priced"] or 0)))
    return {
        "head_picker": head_picker,
        "signed_specialist": signed,
        "trialists": trialists,
        "scout_only": scouts,
        "scout_only_count": len(scouts),
        "lost_the_job": lost,
        "counts": {
            "head_picker": 1 if head_picker else 0,
            "signed_specialist": len(signed),
            "trialists": len(trialists),
            "scout_only": len(scouts),
            "lost_the_job": len(lost),
        },
        "full_pass": [x for x in (card.get("full_pass") or [])
                      if isinstance(x, str)],
        "fresh_games_available": fresh,
        "as_of": board_stamp or card.get("generated_from_board_at"),
        "source": ("data_core/proving/reliability_card.json + "
                   "grower_ranking.json + proving_lane.json — "
                   "tiers computed at export time, CONTINUITY "
                   "item 471"),
    }


# Follow-along display (user-directed 2026-12-03, CONTINUITY SS2):
# plain names for the strategy blocks. A name is a headline, so no
# bare code-names — the code rides along in the block's small print
# for the record. Any future strategy without an entry here falls
# back to a spelled-out version of its code.
FOLLOW_ALONG_PLAIN_NAMES = {
    "forward-1": "The simple rule",
    "inverse-vanguard": "Bet against Vanguard",
    "cupdog": "Cup-game underdogs",
    "select-gap20": "The model disagrees — big gap (20 points)",
    "select-gap10": "The model disagrees — gap of 10 points",
    "anti-portfolio": "Bet against the kings when 3 of 5 agree",
    "anti-portfolio-2": "Bet against the kings when 4 or 5 agree",
    "steam-late": "Late price surges",
    "stake-kelly25": "The simple rule, stake sized by confidence",
    "rest-edge": "The fresher team (more rest days)",
    "totals-gap": "Score-total gap — middle bar (5 points)",
    "totals-gap-p3": "Score-total gap — low bar (3 points)",
    "totals-gap-p7": "Score-total gap — high bar (7 points)",
    "totals-extreme-fade": "Fade extreme score totals",
    "weather-fade-dog": "Fade the underdog in dog weather",
    "longshot-fade-4": "Fade the huge outsiders (priced 4.0 or more)",
    "injury-adj": "Adjusted for injury news",
    "fade-late-drift": "Fade late price drift",
    "ensemble-7030": "Model and market blended, 70/30",
    "existence-1": "The existence gap",
    "trap-fav-fade": "Fade trap favourites",
    "unanim-fade": "Fade the pick everyone agrees on",
    "confluence-2": "Two signals pointing the same way",
    "anchor-price": "Start from the sharp price",
    "anchor-news": "Sharp price, moved only for team news",
    "anchor-rest": "Sharp price, moved only for rest",
    "sharp-fade-3": "Fade sharp price moves (3% or more)",
    "sharp-follow-3": "Follow sharp price moves (3% or more)",
    "ml-shadow-2": "The learning model's shadow picks",
    "ml-shadow": "The learning model's shadow picks (first version)",
    "margin-elo": "The ratings-margin model",
    "market-blend-8515": "Market blend — 85/15",
    "market-blend-5050": "Market blend — half and half",
    "vgdog-homefav": "Vanguard's underdog flips against home favourites",
    "draw-hedge": "The draw hedge",
    "draw-consensus-4": "The draw, when 4 kings agree",
    "witness-calm": "Only when every price agrees",
    "beat-the-close": "Beat the final price",
    "stale-price-hunter": "Hunt stale prices",
    "soccer-poisson": "The soccer score model",
    "basketball-points": "Basketball points model",
    "opener-value": "Opening-price value",
    "market-selector": "Best market in the game",
    "totals-line-gap": "Score-total lines that disagree",
    "spread-line-gap": "Handicap lines that disagree",
    "lineup-window": "The line-up window",
    "goalie-backup": "Back-up goalie playing",
    "meta-follower": "Follow the crowd of strategies",
    "pinn-gap3": "Our price vs the sharp book (3 points)",
    "mirror-pinn": "Copy the sharp book",
    "fade-regime": "Bet against the Grand King",
    "fade-grand": "Bet against the Grand Pick",
    "hotking-50": "The in-form king",
    "dissent-vg": "Where Vanguard disagrees",
    "dissent-3": "Where 3 kings disagree",
    "unanim-follow": "Follow the pick everyone agrees on",
    "homedog-rest": "Rested home underdogs",
    "draw-band": "Draws in the price band",
    "draw-value": "Draw value",
    "lastgame-fade": "Fade the last game of the day",
    "boredom-1": "The boredom pick",
    "conf-band": "The confidence band",
    "letdown": "The let-down spot",
    "cup-fav-fade": "Fade cup favourites",
    "leftovers": "The leftovers",
    "fade-all": "Fade everything",
    "steam-violent": "Violent price surges, faded",
    "weather-under": "Weather unders",
    "travel-fade": "Fade the travelling team",
    "pinn-leads": "The sharp book leads, we follow",
    "marquee-fade": "Fade the marquee team",
    "congestion-fade": "Fade the congested team",
    "tz-fade": "Fade the time-zone traveller",
    "draw-consensus-afcon": "The draw — Africa Cup games",
    "draw-consensus-intl-friendly": "The draw — friendly games",
    "coherence": "Prices that agree with each other",
    "follow-the-book": "Follow the book's own move",
    "extreme-move-follow": "Follow extreme price moves",
    "lonely-price": "The lonely price",
    "anti-book": "Bet against the book",
    "price-recency-fade": "Fade the most recent price move",
    "prop-value": "Player-prop value",
    "star-out-fade": "Fade the team missing its star",
    "halftime-value": "Half-time value",
    "second-half-totals": "Second-half score totals",
    "live-lag": "The live lag",
    "portfolio-top3": "The top-3 portfolio",
    "futures-value": "Season-long value",
    "first-half-totals": "First-half score totals",
    "weather-fade-dog": "Fade the underdog in dog weather",
    "legacy-tightenovr93": "The Legacy king",
    "regime-tightenovr93": "The Grand King (Regime)",
    "quantum-sitting": "The Quantum king",
    "selector-g456-r4": "The Selector king",
    "vanguard-sitting": "The Vanguard king",
    "nothing-portfolio": "The do-nothing portfolio",
    "coinflip-ctrl": "The coin flip (control)",
    "weighted-coin": "The weighted coin (control)",
}


def _follow_along_plain_name(cand):
    cid = cand.get("id") or ""
    if cid in FOLLOW_ALONG_PLAIN_NAMES:
        return FOLLOW_ALONG_PLAIN_NAMES[cid]
    words = cid.replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else "Strategy"


def parse_follow_along(proving, hero):
    """The follow-along section (user-directed 2026-12-03):
    the strategies currently IN PROFIT on fresh graded games,
    best careful score first, at most 10, each with up to 3 of
    its own picks on the featured slip — DISPLAY ONLY. The desk,
    the Grand Pick and the chosen-three machinery are untouched;
    this section reads the proving board (membership + records)
    and proving/follow_along.json (the lock-time picks pass,
    follow_along_picks.py) and invents nothing: a missing picks
    file yields None and the page keeps its old lead block."""
    if not isinstance(proving, dict):
        return None
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "follow_along.json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    slips = (doc or {}).get("slips") or {}
    if not slips:
        return None
    hero_no = (hero or {}).get("slip")
    if hero_no is not None and str(hero_no) in slips:
        slip_key = str(hero_no)
    else:
        slip_key = max(slips, key=lambda k: int(k))
    slip_doc = slips[slip_key]
    games = slip_doc.get("games") or {}
    cand_picks = slip_doc.get("candidates") or {}

    members = []
    for cand in proving.get("candidates") or []:
        # King bust (§5 rule 21, 2026-12-04): a bust king's picks
        # never feed the follow-along / Bet of the Day blocks, even
        # if its shadow record later claws back into profit — the
        # seat is gone until a brand-new strategy earns one.
        if (cand.get("king_bust") or {}).get("bust"):
            continue
        fr = cand.get("forward_record") or {}
        roi = fr.get("roi_pct")
        priced = fr.get("priced") or 0
        if roi is None or roi <= 0 or priced <= 0:
            continue
        members.append((cand, fr))
    total_positive = len(members)
    members.sort(key=lambda cf: (
        -(cf[0].get("shrunk_roi_pct")
          if cf[0].get("shrunk_roi_pct") is not None else -1e9)))
    strategies = []
    for cand, fr in members[:10]:
        entry = cand_picks.get(cand.get("id")) or {}
        picks = []
        for p in entry.get("picks") or []:
            g = games.get(p.get("game_id")) or {}
            fixture = ""
            if g.get("home") and g.get("away"):
                fixture = f"{g['away']} @ {g['home']}"
            picks.append({
                "game_id": p.get("game_id"),
                "label": p.get("label"),
                "price": p.get("price"),
                "fixture": fixture,
                "tip_at": g.get("kickoff_utc"),
                "sport": g.get("sport"),
                "league": g.get("league"),
            })
        roi = fr.get("roi_pct")
        strategies.append({
            "id": cand.get("id"),
            "plain_name": _follow_along_plain_name(cand),
            "code_name": cand.get("name") or cand.get("id"),
            "W": fr.get("W") or 0,
            "L": fr.get("L") or 0,
            "priced": fr.get("priced") or 0,
            "roi_pct": roi,
            "made_per_100_usd": round(roi, 2) if roi is not None else None,
            "proven": (fr.get("priced") or 0) >= 100,
            "fires_on_slip": entry.get("fires") or 0,
            "picks_status": entry.get("status") or "",
            "picks": picks,
        })
    return {
        "slip": slip_doc.get("slip"),
        "date": slip_doc.get("date"),
        "stamp": slip_doc.get("stamp"),
        "total_positive": total_positive,
        "strategies": strategies,
    }


FOLLOW_LIST_FIRST_SLIP = 59
FOLLOW_LIST_SPECIALIST_MAX_PRICED = 60
FOLLOW_LIST_SPECIALIST_CAP = 5


def _fl_tip_key(iso):
    """Sort key for a start time in either of the feed's shapes
    (Edmonton ISO with offset, or UTC with a Z). Unparseable or
    missing times sort last, never crash."""
    if not iso:
        return float("inf")
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return float("inf")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _fl_norm_label(s):
    return " ".join(str(s or "").split()).casefold()


def parse_lead_card(hero, slips):
    """The proven leader's card for the follow list (owner
    Today-page spec, 2026-12-30; CONTINUITY item 545): the ONE
    strategy that has passed every reliability leg
    (reliability_card.json full_pass[0]) leads the day's follow
    list with EVERY one of its fires across ALL of the day's
    slips — not just the hero slip the follow list was built
    from. For draws-only-soccer the frozen fire rule is read
    straight off the locked slip files: a soccer game whose
    de-vigged draw share is >= 27% is a fire, and a share inside
    the 30-33 band carries the golden-corner tag (the owner's
    richest-slice rider, 2026-12-30). Any other leader yields
    None — no fire rule is invented for a strategy whose frozen
    spec this builder does not carry. DISPLAY ONLY; nothing
    here changes any bet or record."""
    if not isinstance(hero, dict):
        return None
    date = hero.get("date")
    if not date:
        return None
    try:
        with open(os.path.join(BACKTEST, "data_core", "proving",
                               "reliability_card.json")) as f:
            card = json.load(f)
    except Exception:
        return None
    full_pass = card.get("full_pass") or []
    if not full_pass or full_pass[0] != "draws-only-soccer":
        return None
    rec = None
    for c in card.get("candidates") or []:
        if isinstance(c, dict) and c.get("id") == "draws-only-soccer":
            rec = c
            break
    day_slips = sorted({s.get("number") for s in slips or []
                        if isinstance(s, dict)
                        and s.get("date") == date
                        and isinstance(s.get("number"), int)})
    if isinstance(hero.get("slip"), int) and hero["slip"] not in day_slips:
        day_slips.append(hero["slip"])
        day_slips.sort()
    fires = []
    seen = set()
    for no in day_slips:
        for suffix in ("", "_soccer"):
            path = os.path.join(BACKTEST, "data_core", "slips",
                                f"slip{no}{suffix}.json")
            try:
                with open(path) as f:
                    doc = json.load(f)
            except Exception:
                continue
            games = doc if isinstance(doc, list) else doc.get("games") or []
            for g in games:
                if not isinstance(g, dict):
                    continue
                if (g.get("sport") or "").lower() != "soccer":
                    continue
                share = g.get("draw_devig_pct")
                if not isinstance(share, (int, float)) or share < 27.0:
                    continue
                key = (no, g.get("game_id"))
                if g.get("game_id") and key in seen:
                    continue
                seen.add(key)
                tip_at = g.get("kickoff_utc")
                try:
                    from datetime import datetime as _dt
                    from zoneinfo import ZoneInfo as _ZI
                    tip_at = _dt.fromisoformat(
                        str(tip_at).replace("Z", "+00:00")).astimezone(
                            _ZI("America/Edmonton")).isoformat()
                except Exception:
                    tip_at = g.get("kickoff_utc")
                fires.append({
                    "slip": no,
                    "game_id": g.get("game_id"),
                    "fixture": (f"{str(g.get('away') or '').strip()} @ "
                                f"{str(g.get('home') or '').strip()}"),
                    "tip_at": tip_at,
                    "sport": "Soccer",
                    "league": g.get("league"),
                    "pick": "Draw",
                    "price": g.get("draw_price"),
                    "share_pct": share,
                    "golden": 30.0 <= share <= 33.0,
                })
    fires.sort(key=lambda b: b.get("tip_at") or "")
    return {
        "strategy_id": "draws-only-soccer",
        "plain_name": _follow_along_plain_name({"id": "draws-only-soccer"}),
        "date": date,
        "slips": day_slips,
        "priced": (rec or {}).get("priced"),
        "W": (rec or {}).get("W"),
        "L": (rec or {}).get("L"),
        "roi_pct": (rec or {}).get("roi_pct"),
        "fires": fires,
    }


def build_follow_list_text(follow_list, lead_card=None):
    """Copy-all text block for the follow list (Programme 3
    item 30): one numbered plain-text line per bet — game, start
    in Calgary time, pick, price, who called it — so the whole
    card pastes into any notes app or message in one copy.
    DISPLAY ONLY, built from the follow_list the exporter just
    computed; a bet with no recorded price prints 'price not
    recorded' rather than inventing one."""
    from datetime import datetime as _dt
    lines = [f"SLIP {follow_list.get('slip')} — FOLLOW LIST "
             f"({follow_list.get('date')})"]
    n = 0

    def _line(b, who):
        nonlocal n
        n += 1
        tip = b.get("tip_at") or ""
        try:
            tip = _dt.fromisoformat(tip).strftime("%a %I:%M %p")
            tip = f"{tip} Calgary"
        except ValueError:
            pass
        price = b.get("price")
        price_txt = (f"@ {price}" if isinstance(price, (int, float))
                     else "@ price not recorded")
        return (f"{n}. {b.get('fixture')} — {tip} — pick: "
                f"{b.get('pick')} {price_txt} — {who}")

    for b in (lead_card or {}).get("fires") or []:
        who = f"proven leader ({lead_card.get('plain_name')})"
        if b.get("golden"):
            who += " — GOLDEN CORNER"
        lines.append(_line(b, who))
    for b in follow_list.get("main_card") or []:
        who = "desk chosen bet"
        if b.get("kind"):
            who += f" ({b['kind']})"
        extra = b.get("also_called_by") or []
        if extra:
            who += "; also called by: " + ", ".join(
                str(x.get("plain_name") or x.get("id") or x)
                if isinstance(x, dict) else str(x) for x in extra)
        lines.append(_line(b, who))
    for b in follow_list.get("specialist_calls") or []:
        who = "called by: " + ", ".join(
            str(s.get("plain_name") or s.get("id") or "")
            for s in b.get("strategies") or [])
        lines.append(_line(b, who))
    return "\n".join(lines)


def parse_follow_list(proving, hero, slips, bankroll):
    """The follow list (owner-directed 2026-12-11, CONTINUITY §8
    item 261): ONE numbered list of the day's followable bets for
    the featured slip, in two parts — the desk's official chosen
    bets (the main card, from the slip's own bet layer, the same
    rows the bankroll pending list carries) and the SPECIALIST
    CALLS: strategies with fewer than 60 priced bets on their
    whole fresh record that are in profit on that record and have
    a pick on this slip, the five best by careful score. A
    specialist pick that duplicates a main-card pick (same game,
    same side) appears once, on the main card, with the specialist
    named on it; two specialists calling the same game and side
    share one line naming both. DISPLAY ONLY — nothing here
    changes any bet or record. Every figure comes from the
    proving board and the lock-time picks pass
    (proving/follow_along.json); nothing is hand-entered and
    nothing is invented: a missing picks entry simply leaves the
    specialist part empty, which the page states plainly.

    The panel starts with slip 59 (the first slip locked after
    the build); earlier slips yield None and the page is
    unchanged for them."""
    if not isinstance(hero, dict):
        return None
    hero_no = hero.get("slip")
    if not isinstance(hero_no, int) or hero_no < FOLLOW_LIST_FIRST_SLIP:
        return None
    slip = None
    for s in slips or []:
        if isinstance(s, dict) and s.get("number") == hero_no:
            slip = s
            break
    games_by_id = {}
    for g in (slip or {}).get("games_list") or []:
        if isinstance(g, dict) and g.get("game_id"):
            games_by_id[g["game_id"]] = g

    def fixture_of(game_id, fa_game):
        g = games_by_id.get(game_id) or {}
        det = g.get("detail") or {}
        if det.get("home") and det.get("away"):
            return f"{det['away']} @ {det['home']}", g.get("tip_at")
        if g.get("game"):
            return g["game"], g.get("tip_at")
        fg = fa_game or {}
        if fg.get("home") and fg.get("away"):
            return (f"{fg['away']} @ {fg['home']}",
                    fg.get("kickoff_utc"))
        return "", (g.get("tip_at") or fg.get("kickoff_utc"))

    # ---- the main card: the desk's official chosen bets ----
    rows = [p for p in ((bankroll or {}).get("pending") or [])
            if isinstance(p, dict) and p.get("slip") == hero_no]
    if not rows and slip:
        rows = [{ "kind": c.get("kind"), "pick": c.get("pick"),
                  "price": c.get("price"),
                  "game_id": c.get("game_id")}
                for c in (slip.get("choices") or slip.get("top3")
                          or []) if isinstance(c, dict)]
    main_card = []
    for r in rows:
        fixture, tip_at = fixture_of(r.get("game_id"), None)
        g = games_by_id.get(r.get("game_id")) or {}
        main_card.append({
            "game_id": r.get("game_id"),
            "fixture": fixture,
            "tip_at": tip_at,
            "sport": g.get("sport"),
            "league": g.get("league"),
            "pick": r.get("pick"),
            "price": r.get("price"),
            "kind": r.get("kind"),
            "also_called_by": [],
        })
    main_card.sort(key=lambda b: _fl_tip_key(b.get("tip_at")))
    # LOOK-23: name the graduate behind a graduate_first main-card
    # bet, joined from the slip's own chosen set (the lock files'
    # recorded "graduate" field, carried by parse_json_chosen_set)
    # on game + pick. A row with no recorded graduate stays as it
    # was — the join never guesses.
    try:
        _cs, _sf = parse_json_chosen_set(hero_no)
    except Exception:
        _cs = []
    _grad_by_key = {}
    for _cb in _cs or []:
        if _cb.get("graduate"):
            _grad_by_key[(_cb.get("game_id"),
                          _fl_norm_label(_cb.get("pick")))] = \
                _cb["graduate"]
    for b in main_card:
        _gid = _grad_by_key.get((b.get("game_id"),
                                 _fl_norm_label(b.get("pick"))))
        if _gid:
            b["graduate"] = _gid
    main_keys = {}
    for b in main_card:
        main_keys[(b.get("game_id"), _fl_norm_label(b.get("pick")))] = b

    # ---- the specialist calls ----
    specialists_selected = []
    specialist_calls = []
    fa_doc = None
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "follow_along.json")
    try:
        with open(path, encoding="utf-8") as fh:
            fa_doc = json.load(fh)
    except (OSError, ValueError):
        fa_doc = None
    fa_slips = (fa_doc or {}).get("slips") or {}
    fa_slip = fa_slips.get(str(hero_no)) or {}
    fa_games = fa_slip.get("games") or {}
    fa_cands = fa_slip.get("candidates") or {}
    eligible = []
    if isinstance(proving, dict):
        for cand in proving.get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            # King bust (§5 rule 21): a bust king's picks never
            # feed a follow panel, same as the follow-along.
            if (cand.get("king_bust") or {}).get("bust"):
                continue
            fr = cand.get("forward_record") or {}
            priced = fr.get("priced") or 0
            roi = fr.get("roi_pct")
            if not (0 < priced < FOLLOW_LIST_SPECIALIST_MAX_PRICED):
                continue
            if roi is None or roi <= 0:
                continue
            entry = fa_cands.get(cand.get("id")) or {}
            picks = entry.get("picks") or []
            if not picks:
                continue
            eligible.append((cand, fr, picks))
    eligible.sort(key=lambda cf: (
        -(cf[0].get("shrunk_roi_pct")
          if cf[0].get("shrunk_roi_pct") is not None else -1e9),
        -(cf[1].get("roi_pct") or 0),
        cf[0].get("id") or ""))
    spec_keys = {}
    for cand, fr, picks in eligible[:FOLLOW_LIST_SPECIALIST_CAP]:
        roi = fr.get("roi_pct")
        stat = {
            "id": cand.get("id"),
            "plain_name": _follow_along_plain_name(cand),
            "roi_pct": roi,
            "made_per_100_usd": round(roi, 2) if roi is not None
                                else None,
            "priced": fr.get("priced") or 0,
            "W": fr.get("W") or 0,
            "L": fr.get("L") or 0,
            "careful_pct": cand.get("shrunk_roi_pct"),
        }
        specialists_selected.append(stat)
        for p in picks:
            gid = p.get("game_id")
            label = p.get("label")
            key = (gid, _fl_norm_label(label))
            if key in main_keys:
                names = main_keys[key]["also_called_by"]
                if stat["plain_name"] not in names:
                    names.append(stat["plain_name"])
                continue
            if key in spec_keys:
                line = spec_keys[key]
                if stat["id"] not in [s["id"]
                                      for s in line["strategies"]]:
                    line["strategies"].append(stat)
                continue
            fixture, tip_at = fixture_of(gid, fa_games.get(gid))
            g = games_by_id.get(gid) or {}
            line = {
                "game_id": gid,
                "fixture": fixture,
                "tip_at": tip_at,
                "sport": g.get("sport") or (fa_games.get(gid) or {}
                                            ).get("sport"),
                "league": g.get("league") or (fa_games.get(gid) or {}
                                              ).get("league"),
                "pick": label,
                "price": p.get("price"),
                "strategies": [stat],
            }
            spec_keys[key] = line
            specialist_calls.append(line)
    specialist_calls.sort(key=lambda b: _fl_tip_key(b.get("tip_at")))
    return {
        "slip": hero_no,
        "date": hero.get("date") or (slip or {}).get("date"),
        "main_card": main_card,
        "specialist_calls": specialist_calls,
        "specialists_selected": specialists_selected,
        "specialist_max_priced": FOLLOW_LIST_SPECIALIST_MAX_PRICED,
        "specialist_cap": FOLLOW_LIST_SPECIALIST_CAP,
    }


def parse_proven_leader(proving=None):
    """The proven-leader section (owner-directed 2026-12-06,
    CONTINUITY §8 item 132): the tester with the best real score
    among those with 100+ priced fresh games, with ALL of its
    picks on the current slip. Reads proving/proven_leader.json
    (built at lock by data_core/proving/proven_leader.py from the
    board + frozen intake rows) and invents nothing: a missing
    file yields None and the page simply has no panel.

    Wave 5 item 3 fix (2026-12-07, CONTINUITY §8 item 172): the
    lock-time file's leader FIGURES are a lock-time snapshot —
    proven_leader.py runs only at lock and the grading chain
    never re-runs it, so after grading the panel kept reading
    the pre-grading board (+27.61% on 136) while the leaderboard
    beside it read the graded board (+20.15% on 175). The picks
    and the leader identity stay exactly as locked; only the
    figures are refreshed here from the CURRENT proving board
    for the same leader id, with the lock-time figures preserved
    on the record as leader.lock_time_figures. A missing board
    or a leader no longer on the board leaves the file's figures
    untouched — nothing is invented."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "proven_leader.json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    if not doc or not doc.get("leader") or not doc.get("picks"):
        return None
    if isinstance(proving, dict):
        leader = doc["leader"]
        for cand in proving.get("candidates") or []:
            if cand.get("id") != leader.get("id"):
                continue
            fr = cand.get("forward_record") or {}
            if fr.get("priced") is None:
                break
            leader["lock_time_figures"] = {
                "roi_pct": leader.get("roi_pct"),
                "shrunk_roi_pct": leader.get("shrunk_roi_pct"),
                "W": leader.get("W"), "L": leader.get("L"),
                "priced": leader.get("priced"),
                "as_of": doc.get("generated_at"),
            }
            leader["roi_pct"] = fr.get("roi_pct")
            leader["shrunk_roi_pct"] = cand.get("shrunk_roi_pct")
            leader["W"] = fr.get("W")
            leader["L"] = fr.get("L")
            leader["priced"] = fr.get("priced")
            leader["figures_board_generated_at"] = (
                proving.get("generated_at"))
            break
    return doc


def _expected_max_normal(n):
    """E[max of n independent standard normals] — the Blom
    plotting-position approximation, stdlib only."""
    if n <= 1:
        return 0.0
    from statistics import NormalDist
    return NormalDist().inv_cdf((n - 0.375) / (n + 0.25))


def parse_desk_process(proving, slips=None):
    """Owner programme 2026-12-10 (CONTINUITY §8 items 230 + 232):
    desk-process measurement computed from the proving board's own
    receipts — display data only; no board figure is changed.

    THE SCALED LUCK BAR (item 230): for every candidate with
    receipts, the profit percentage the LUCKIEST of N no-skill
    pickers would be expected to reach while making the same
    number of bets at the same recorded prices. Null model: a
    no-skill pick wins with probability 1/price (fair odds), so
    each bet's profit, in stake units, has mean 0 and variance
    exactly (price - 1); the picker's total is normal by
    summation, and the best-of-N expectation is the standard
    extreme-value approximation. N = the number of ACTIVE
    candidates on the board, so the bar grows as the field grows
    — with many strategies running, a good-looking record has to
    clear a higher bar before it means anything.

    TEAM OVERLAP (item 232): for the top candidates by priced
    volume (with receipts), every pair's record on the games BOTH
    played: shared games, both won, both lost, split decisions,
    and the share of shared games where their results agreed —
    two strategies that win and lose on the same games are one
    bet wearing two coats.

    GRADUATION REHEARSAL (site item 10): the standing graduate,
    legacy-tightenovr93, followed exactly — a flat $5 on every
    one of its graded receipts, no picking and choosing. The
    end figure is $100 plus the summed flat-$5 profit; it must
    reconcile with the candidate's own proving wallet line on
    the board (start $100, balance = start + profit at the
    board's 25m = $5 stake).

    SPECIALIST DIGEST (site item 11): the quiet strategies —
    fewer than 60 priced games on their whole record — that
    actually fired in the last 7 days, and what each made at a
    flat $5. Computed from GRADED receipts only: a receipt's
    slip is read off its game id (S<slip>-<game>), slip dates
    come from the parsed slips, and the window is the 7 days
    ending on the newest graded slip's date."""
    if not isinstance(proving, dict):
        return None
    cands = [c for c in (proving.get("candidates") or [])
             if isinstance(c, dict)]
    if not cands:
        return None
    active = [c for c in cands if c.get("status") == "active"]
    n_testers = len(active) or len(cands)
    emax = _expected_max_normal(n_testers)
    luck = {}
    for c in cands:
        prices = []
        for r in c.get("receipts") or []:
            p = r.get("price")
            if isinstance(p, (int, float)) and p > 1.0:
                prices.append(float(p))
        if len(prices) < 5:
            continue
        var = sum(p - 1.0 for p in prices)
        sd_roi = (var ** 0.5) / len(prices)
        luck[c.get("id")] = {
            "bets": len(prices),
            "luck_roi_pct": round(emax * sd_roi * 100.0, 2),
        }
    # team overlap: top 12 by priced volume among receipt carriers
    def _priced(c):
        return (c.get("forward_record") or {}).get("priced") or 0
    top = sorted([c for c in cands if c.get("receipts")],
                 key=_priced, reverse=True)[:12]
    results = {}
    for c in top:
        d = {}
        for r in c.get("receipts") or []:
            res = r.get("result")
            if res in ("won", "lost") and r.get("game_id"):
                d[r["game_id"]] = (res == "won")
        results[c.get("id")] = d
    pairs = []
    for i in range(len(top)):
        for j in range(i + 1, len(top)):
            a, b = top[i].get("id"), top[j].get("id")
            da, db = results.get(a) or {}, results.get(b) or {}
            shared = set(da) & set(db)
            if not shared:
                continue
            bw = sum(1 for g in shared if da[g] and db[g])
            bl = sum(1 for g in shared if not da[g] and not db[g])
            pairs.append({
                "a": a, "b": b, "shared": len(shared),
                "both_won": bw, "both_lost": bl,
                "split": len(shared) - bw - bl,
                "agree_pct": round(100.0 * (bw + bl) / len(shared), 1),
            })
    # graduation rehearsal: the standing graduate followed
    # exactly, flat $5 on every graded receipt.
    rehearsal = None
    grad = next((c for c in cands
                 if c.get("id") == "legacy-tightenovr93"), None)
    if grad is not None:
        bets = won = lost = 0
        profit = 0.0
        for r in grad.get("receipts") or []:
            p = r.get("price")
            res = r.get("result")
            if res not in ("won", "lost"):
                continue
            if not (isinstance(p, (int, float)) and p > 1.0):
                continue
            bets += 1
            if res == "won":
                won += 1
                profit += 5.0 * (float(p) - 1.0)
            else:
                lost += 1
                profit -= 5.0
        if bets:
            rehearsal = {
                "id": grad.get("id"),
                "plain": _follow_along_plain_name(grad),
                "bets": bets,
                "won": won,
                "lost": lost,
                "stake_usd": 5.0,
                "start_usd": 100.0,
                "profit_usd": round(profit, 2),
                "end_usd": round(100.0 + profit, 2),
                "wallet_balance_usd": (grad.get("wallet") or {}).get(
                    "balance_usd"),
            }
    # specialist digest: quiet strategies (whole record under
    # 60 priced games) that fired in the last 7 days, graded
    # receipts only, flat $5.
    digest = None
    slip_dates = {}
    for s in slips or []:
        if not isinstance(s, dict):
            continue
        n = s.get("number")
        d = s.get("date")
        if isinstance(n, int) and isinstance(d, str) and d:
            slip_dates[n] = d

    def _receipt_slip(r):
        m = re.match(r"S(\d+)-", str(r.get("game_id") or ""))
        return int(m.group(1)) if m else None

    graded_slips = set()
    for c in cands:
        for r in c.get("receipts") or []:
            n = _receipt_slip(r)
            if n is not None:
                graded_slips.add(n)
    dated_graded = [n for n in graded_slips if n in slip_dates]
    if dated_graded:
        from datetime import date as _date
        newest = max(dated_graded)
        try:
            end_d = _date.fromisoformat(slip_dates[newest])
            start_d = end_d - timedelta(days=6)
            window = {n for n, d in slip_dates.items()
                      if start_d <= _date.fromisoformat(d) <= end_d}
        except ValueError:
            window = set()
        if window:
            fired = []
            for c in cands:
                fr = c.get("forward_record") or {}
                priced_all = fr.get("priced") or 0
                if priced_all >= 60:
                    continue
                bets = won = lost = 0
                made = 0.0
                for r in c.get("receipts") or []:
                    if _receipt_slip(r) not in window:
                        continue
                    p = r.get("price")
                    res = r.get("result")
                    if res not in ("won", "lost"):
                        continue
                    if not (isinstance(p, (int, float)) and p > 1.0):
                        continue
                    bets += 1
                    if res == "won":
                        won += 1
                        made += 5.0 * (float(p) - 1.0)
                    else:
                        lost += 1
                        made -= 5.0
                if bets:
                    fired.append({
                        "id": c.get("id"),
                        "plain": _follow_along_plain_name(c),
                        "priced": priced_all,
                        "bets": bets,
                        "won": won,
                        "lost": lost,
                        "made_usd": round(made, 2),
                    })
            fired.sort(key=lambda f: (-f["made_usd"], f["id"] or ""))
            digest = {
                "newest_slip": newest,
                "window_start": start_d.isoformat(),
                "window_end": end_d.isoformat(),
                "fired": fired,
            }
    return {
        "testers_active": n_testers,
        "graduate_rehearsal": rehearsal,
        "specialist_digest": digest,
        "registrations": {
            "open": True,
            "since": "2026-12-11",
            "note": "The owner lifted the registration freeze "
                    "early on 2026-12-10 (CONTINUITY item 229); "
                    "new strategies register under the "
                    "mechanism-first rule (item 231).",
        },
        "luck_bar": luck,
        "team_overlap": {
            "strategies": [{
                "id": c.get("id"),
                "plain": _follow_along_plain_name(c),
                "priced": _priced(c),
            } for c in top],
            "pairs": pairs,
        },
    }


def _ledger_closing_prices():
    """Programme 3 Block B (item 18): the recorded closing prices
    (the price at game time) from the graded ledger — the same
    ledger rows the proving harness scores. Returns
    {game_id: {"fav": float|None, "dog": float|None,
               "fav_team": str, "dog_team": str}} or {} when the
    ledger cannot be read, so the caller ships nothing rather
    than a guess. The ledger carries no closing draw price, so
    draw picks honestly have no closing-price cover here."""
    path = os.path.join(BACKTEST, "ledger_games.csv")
    out = {}
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                gid = row.get("game_id")
                if not gid:
                    continue
                def _num(key):
                    try:
                        v = float(row.get(key) or "")
                    except (TypeError, ValueError):
                        return None
                    return v if v > 1.0 else None
                out[gid] = {
                    "fav": _num("closing_price_fav"),
                    "dog": _num("closing_price_dog"),
                    "fav_team": row.get("favourite_team") or "",
                    "dog_team": row.get("dog_team") or "",
                }
    except (OSError, ValueError):
        return {}
    return out


def parse_judging_instruments(proving, desk_process, lane3):
    """SLIP SELECT Full-Send Programme 3, Block B — JUDGING
    INSTRUMENTS (items 18, 19, 20). Display only: no board figure,
    luck bar or graduation rule is changed by anything here.

    ITEM 18 — THE CLOSING-PRICE SCOREBOARD: per candidate, its
    record against the closing price (the price at game time).
    The beat rate and covered count come from the board's own
    closing-price lens (clv_lens, computed by clv_lens.py from the
    graded rows). The average price edge per bet — how much
    better, in percent, the price it took was than the game-time
    price, averaged over its covered bets — is computed here by
    joining the candidate's own graded receipts to the ledger's
    recorded closing prices, and is published ONLY where that
    join reproduces the lens's covered count and beat count
    exactly (a bench-verified join; see the Block B bench), or,
    for candidates the lens has no deriver for, where the join
    itself covers at least 5 bets (labelled as receipt-joined).
    Candidates with no closing-price cover are listed as not
    covered; an edge is never invented.

    ITEM 19 — THE CORRELATION-HONEST LUCK BAR: the scaled luck
    bar (item 230) charges for every active candidate as if each
    were a separate try. The board's own overlap data says some
    are near-copies. From the graded receipts, take the
    measurable field — candidates with at least 20 recorded
    favourite/underdog picks — and every pair sharing at least
    10 games: the correlation of their pick patterns (favourite
    = 1, underdog = 0) on the shared games. Pairs sharing fewer
    than 10 games are counted as uncorrelated (stated on the
    face: their picks barely meet). The effective number of
    separate tries in the measurable field is
    N^2 / (N + 2 * sum of pairwise correlations) — the standard
    effective-count formula for correlated tries. Candidates
    outside the measurable field are counted at full face value
    (the cautious choice: it keeps the honest bar higher). Both
    bars are published for the leader; the honest bar is the
    LOWER of the two whenever the field really is correlated,
    because fewer separate tries means luck's best expected
    score is a little lower. This is an indicator, not law.

    ITEM 20 — THE PEEK-PROOF CHECK: an always-valid evidence
    number (an e-value) for the leader, built bet by bet in
    graded order from its receipts. Each bet compares the fair
    chance implied by its own price (1 / price) with a fixed,
    pre-set hopeful chance 5 points of the remaining way higher;
    a win multiplies the evidence by hopeful/fair, a loss by
    (1-hopeful)/(1-fair). Because the hopeful chance is fixed
    before any bet is read, the running product stays honest no
    matter how often it is looked at — daily peeking cannot
    inflate it. 20 or more counts as strong evidence (the
    always-valid mirror of the usual 1-in-20 line). Indicator
    only; the graduation law is unchanged."""
    if not isinstance(proving, dict):
        return None
    cands = [c for c in (proving.get("candidates") or [])
             if isinstance(c, dict)]
    if not cands:
        return None
    closing = _ledger_closing_prices()

    # ---------- item 18: closing-price scoreboard ----------
    scoreboard = []
    for c in cands:
        lens = c.get("clv_lens") or {}
        picks = lens.get("picks") or 0
        # receipts joined to the ledger closing prices
        j_cov = j_pos = 0
        j_edge_sum = 0.0
        for r in c.get("receipts") or []:
            row = closing.get(r.get("game_id") or "")
            price = r.get("price")
            if row is None or not isinstance(price, (int, float)):
                continue
            side = r.get("pick")
            if side not in ("fav", "dog"):
                pt = r.get("pick_team") or ""
                if pt and pt == row.get("fav_team"):
                    side = "fav"
                elif pt and pt == row.get("dog_team"):
                    side = "dog"
                else:
                    continue
            cp = row.get(side)
            if cp is None:
                continue
            j_cov += 1
            if price > cp:
                j_pos += 1
            j_edge_sum += (float(price) / cp - 1.0) * 100.0
        lens_cov = lens.get("clv_priced") or 0
        lens_pos = lens.get("clv_positive") or 0
        entry = {
            "id": c.get("id"),
            "plain": _follow_along_plain_name(c),
            "picks": picks,
            "covered": 0,
            "beat": 0,
            "beat_rate_pct": None,
            "avg_edge_pct": None,
            "source": None,
            "note": lens.get("note") or "",
        }
        if "struck at the closing price by design" in (lens.get("note") or ""):
            # its price IS the game-time price, so the edge is
            # zero by construction — shown as such, never as a
            # 0% beat rate
            entry["covered"] = lens_cov
            entry["beat"] = lens_pos
            entry["avg_edge_pct"] = 0.0
            entry["source"] = "board closing-price lens"
            entry["struck_at_close"] = True
        elif lens_cov > 0 and lens.get("clv_positive_rate_pct") is not None:
            entry["covered"] = lens_cov
            entry["beat"] = lens_pos
            entry["beat_rate_pct"] = lens.get("clv_positive_rate_pct")
            entry["source"] = "board closing-price lens"
            if j_cov == lens_cov and j_pos == lens_pos and j_cov:
                entry["avg_edge_pct"] = round(j_edge_sum / j_cov, 2)
        elif j_cov >= 5:
            entry["covered"] = j_cov
            entry["beat"] = j_pos
            entry["beat_rate_pct"] = round(100.0 * j_pos / j_cov, 1)
            entry["avg_edge_pct"] = round(j_edge_sum / j_cov, 2)
            entry["source"] = "receipts joined to recorded closing prices"
        scoreboard.append(entry)
    scoreboard.sort(key=lambda e: (-(e["covered"] or 0),
                                   -(e["avg_edge_pct"] or 0),
                                   e["id"] or ""))

    # ---------- leader (items 19 + 20) ----------
    leader_id = None
    if isinstance(lane3, dict):
        leader_id = ((lane3.get("prosecution") or {})
                     .get("candidate_id"))
    leader = next((c for c in cands if c.get("id") == leader_id),
                  None)
    if leader is None:
        pool = [c for c in cands
                if ((c.get("forward_record") or {}).get("priced")
                    or 0) >= 100]
        if pool:
            leader = max(pool, key=lambda c: (
                (c.get("forward_record") or {}).get("roi_pct")
                or -1e9))
    if leader is None:
        return {"clv_scoreboard": scoreboard}
    leader_id = leader.get("id")
    fr = leader.get("forward_record") or {}
    leader_roi = fr.get("roi_pct")

    # ---------- item 19: correlation-honest luck bar ----------
    import math as _math
    def _pick_vec(c):
        d = {}
        for r in c.get("receipts") or []:
            if r.get("pick") in ("fav", "dog") and r.get("game_id"):
                d[r["game_id"]] = 1 if r["pick"] == "fav" else 0
        return d
    vecs = {}
    for c in cands:
        v = _pick_vec(c)
        if len(v) >= 20:
            vecs[c.get("id")] = v
    meas_ids = sorted(vecs)
    n_meas = len(meas_ids)
    rho_sum = 0.0
    pairs_measured = 0
    pairs_total = n_meas * (n_meas - 1) // 2
    strongest = None
    for i in range(n_meas):
        for j in range(i + 1, n_meas):
            a, b = meas_ids[i], meas_ids[j]
            da, db = vecs[a], vecs[b]
            shared = set(da) & set(db)
            if len(shared) < 10:
                continue
            xa = [da[g] for g in shared]
            xb = [db[g] for g in shared]
            ma = sum(xa) / len(xa)
            mb = sum(xb) / len(xb)
            va = sum((x - ma) ** 2 for x in xa)
            vb = sum((x - mb) ** 2 for x in xb)
            if va <= 0 or vb <= 0:
                continue
            rho = (sum((x - ma) * (y - mb) for x, y in zip(xa, xb))
                   / _math.sqrt(va * vb))
            rho_sum += rho
            pairs_measured += 1
            if strongest is None or rho > strongest["rho"]:
                strongest = {"a": a, "b": b, "shared": len(shared),
                             "rho": round(rho, 3)}
    n_eff_meas = None
    if n_meas:
        denom = n_meas + 2.0 * rho_sum
        n_eff_meas = (n_meas * n_meas / denom) if denom > 0 else float(n_meas)
        n_eff_meas = max(1.0, min(float(n_meas), n_eff_meas))
    testers = (desk_process or {}).get("testers_active") or len(
        [c for c in cands if c.get("status") == "active"]) or n_meas
    n_eff_total = None
    if n_eff_meas is not None:
        n_eff_total = max(1.0, (testers - n_meas) + n_eff_meas)
    luck = (desk_process or {}).get("luck_bar") or {}
    leader_luck = luck.get(leader_id) or {}
    bar_old = leader_luck.get("luck_roi_pct")
    bar_honest = None
    if bar_old is not None and testers > 1 and n_eff_total:
        # same per-bet spread as the published bar, re-scaled by
        # the effective count's expected-max factor alone
        e_old = _expected_max_normal(testers)
        e_new = _expected_max_normal(n_eff_total)
        if e_old > 0:
            bar_honest = round(bar_old * e_new / e_old, 2)
    honest = {
        "testers_counted_before": testers,
        "measurable_strategies": n_meas,
        "pairs_measured": pairs_measured,
        "pairs_total": pairs_total,
        "effective_in_measurable": (round(n_eff_meas, 1)
                                    if n_eff_meas is not None else None),
        "effective_total": (round(n_eff_total, 1)
                            if n_eff_total is not None else None),
        "strongest_pair": strongest,
        "leader_id": leader_id,
        "leader_roi_pct": leader_roi,
        "bar_before_pct": bar_old,
        "bar_honest_pct": bar_honest,
        "leader_clears_before": (leader_roi is not None
                                 and bar_old is not None
                                 and leader_roi > bar_old),
        "leader_clears_honest": (leader_roi is not None
                                 and bar_honest is not None
                                 and leader_roi > bar_honest),
        "direction_plain": None,
    }
    if bar_old is not None and bar_honest is not None:
        if bar_honest < bar_old:
            honest["direction_plain"] = (
                "The honest bar is LOWER than the old bar: some "
                "strategies pick so alike that they are really "
                "fewer separate tries than the headcount, and "
                "fewer separate tries means the luckiest no-skill "
                "run is expected to reach a little less.")
        elif bar_honest > bar_old:
            honest["direction_plain"] = (
                "The honest bar is HIGHER than the old bar: the "
                "measurable strategies pick differently enough "
                "that the field counts as more separate tries "
                "than the raw headcount suggested.")
        else:
            honest["direction_plain"] = (
                "The honest bar matches the old bar: measured "
                "pick overlap does not change the count of "
                "separate tries.")

    # ---------- item 20: peek-proof evidence for the leader ----------
    def _receipt_key(r):
        m = re.match(r"S(\d+)-(\d+)", str(r.get("game_id") or ""))
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    log_e = 0.0
    seq_bets = 0
    for r in sorted(leader.get("receipts") or [], key=_receipt_key):
        price = r.get("price")
        res = r.get("result")
        if res not in ("won", "lost"):
            continue
        if not (isinstance(price, (int, float)) and price > 1.0):
            continue
        fair = 1.0 / float(price)
        hopeful = min(0.99, fair + 0.05 * (1.0 - fair))
        if res == "won":
            log_e += _math.log(hopeful / fair)
        else:
            log_e += _math.log((1.0 - hopeful) / (1.0 - fair))
        seq_bets += 1
    e_value = round(_math.exp(log_e), 2) if seq_bets else None
    sequential = {
        "leader_id": leader_id,
        "bets": seq_bets,
        "e_value": e_value,
        "strong_line": 20,
        "strong": bool(e_value is not None and e_value >= 20),
        "plain": (
            "Peek-proof evidence: " + (
                "not enough graded bets yet to read."
                if e_value is None else
                ("%.2f — strong evidence (20 or more) that this "
                 "record is not just luck, and safe to check every "
                 "day: looking often cannot inflate it."
                 % e_value) if e_value >= 20 else
                ("%.2f — not strong yet (strong is 20 or more). "
                 "It is safe to check every day: looking often "
                 "cannot inflate this number." % e_value))),
    }
    return {
        "clv_scoreboard": scoreboard,
        "honest_luck_bar": honest,
        "sequential": sequential,
        "leader_id": leader_id,
    }


def parse_strategy_meta():
    """Registry facts the strategy pages need (owner programme
    2026-12-10): each candidate's recorded mechanism statement,
    its registration date, and whether it was registered under
    the mechanism-first rule (§5 rule 23) — read verbatim from
    data_core/proving/candidates.json."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "candidates.json")
    try:
        with open(path, encoding="utf-8") as fh:
            reg = json.load(fh)
    except (OSError, ValueError):
        return None
    out = {}
    for c in reg.get("candidates") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        out[c["id"]] = {
            "mechanism": c.get("mechanism"),
            "registered_on": c.get("registered_on"),
            "mechanism_first": bool(c.get("mechanism_first")),
        }
    return out or None


def parse_strategy_history(proving):
    """LOOK-13 "FOLLOW A STRATEGY" (owner-directed 2026-12-07,
    CONTINUITY §8 item 175): the per-game facts the strategy view
    needs beside the proving board's own receipts, which already
    ride inside status.proving. For every fresh graded game: the
    recorded kickoff (the locked slip JSONs, read exactly as
    parse_tip_times reads them), the home/away names (the same
    files) and the final score (the grading record,
    data_core/proving/validation/results_slip<N>.json, where that
    file carries scores — slip 49's carries winners only, so its
    games export no score and the page shows the result without
    one). Nothing is computed or invented: a game with no recorded
    kickoff exports no tip; a game with no recorded score exports
    no score.

    Also: when follow_along.json (the lock-time picks pass) covers
    a slip NEWER than the newest graded slip, that slip's picks
    ride along as next_slip, so a strategy's bets on a locked but
    ungraded slip can show as TO BET the moment the lock-time pass
    has run. While the newest lock-time slip is already graded
    (the normal state), next_slip is absent and the page's
    latest-slip section is the newest graded slip, off the
    receipts."""
    if not isinstance(proving, dict):
        return None
    fresh = proving.get("fresh_game_ids") or []
    if not fresh:
        return None
    by_slip = {}
    for gid in fresh:
        m = re.match(r"S(\d+)-", str(gid))
        if m:
            by_slip.setdefault(int(m.group(1)), []).append(gid)
    if not by_slip:
        return None
    games = {}
    for n in sorted(by_slip):
        tips = parse_tip_times(n)
        homes = {}
        for rel in SLIP_JSONS.get(n, []):
            try:
                with open(os.path.join(BACKTEST, "data_core", rel),
                          encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            gl = data.get("games", []) if isinstance(data, dict) else []
            if not isinstance(gl, list):
                gl = []
            for g in gl:
                gid = g.get("game_id")
                if gid and g.get("home") and g.get("away"):
                    homes[gid] = (g["home"], g["away"])
        scores = {}
        try:
            with open(os.path.join(
                    BACKTEST, "data_core", "proving", "validation",
                    f"results_slip{n}.json"), encoding="utf-8") as fh:
                scores = (json.load(fh) or {}).get("scores") or {}
        except (OSError, ValueError):
            scores = {}
        for gid in by_slip[n]:
            e = {}
            if tips.get(gid) is not None:
                e["tip"] = edmonton_iso(tips[gid])
            if gid in homes:
                e["home"], e["away"] = homes[gid]
            sc = scores.get(gid)
            if isinstance(sc, dict) \
                    and isinstance(sc.get("home_pts"), (int, float)) \
                    and isinstance(sc.get("away_pts"), (int, float)):
                e["hs"] = sc["home_pts"]
                e["as"] = sc["away_pts"]
            games[gid] = e
    out = {"games": games, "graded_through_slip": max(by_slip)}
    try:
        with open(os.path.join(BACKTEST, "data_core", "proving",
                               "follow_along.json"),
                  encoding="utf-8") as fh:
            fa = json.load(fh)
    except (OSError, ValueError):
        fa = None
    fa_slips = (fa or {}).get("slips") or {}
    if fa_slips:
        newest_fa = max(int(k) for k in fa_slips)
        if newest_fa > out["graded_through_slip"]:
            sd = fa_slips[str(newest_fa)] or {}
            cands = {}
            for cid, entry in (sd.get("candidates") or {}).items():
                picks = []
                # EVERY pick the strategy fires on this slip
                # (all_picks, written by the lock-time pass since
                # 2026-12-07): the strategy view leads with the
                # full day so the owner can follow a strategy
                # 100%. The top-3 "picks" list is the
                # follow-along panel's, not this section's; it
                # remains the fallback for older pass files.
                full = (entry or {}).get("all_picks")
                if not full:
                    full = (entry or {}).get("picks") or []
                for p in full:
                    picks.append({"game_id": p.get("game_id"),
                                  "label": p.get("label"),
                                  "price": p.get("price")})
                if picks:
                    cands[cid] = {"picks": picks}
            gmeta = {}
            for gid, g in (sd.get("games") or {}).items():
                gmeta[gid] = {"home": g.get("home"),
                              "away": g.get("away"),
                              "tip": g.get("kickoff_utc"),
                              "sport": g.get("sport"),
                              "league": g.get("league")}
            out["next_slip"] = {"slip": newest_fa,
                                "date": sd.get("date"),
                                "games": gmeta, "candidates": cands}
    return out


def _strategy_scope_text(cand):
    """One strategy's "Built for" scope, in plain words, derived
    ONLY from its registered spec in the proving registry: the
    spec's league field, its recorded cup-league fields, its
    family and kind, and its market fields. A restriction is
    claimed only where those fields record it; anything else
    falls back to the sport scope alone ("All sports"). No
    purpose is invented for a spec that does not record one."""
    spec = cand.get("spec") or {}
    kind = spec.get("kind") or ""
    family = cand.get("family") or ""
    # --- sport scope ---
    if spec.get("league") == "NBA":
        sport = "Basketball only"
    elif kind == "draw_consensus_league":
        # the spec's league field names a soccer competition
        # (AFCON Qualification, International Friendly)
        sport = "Soccer only"
    elif family.startswith("soccer-") or kind.startswith("soccer_"):
        sport = "Soccer only"
    elif family.startswith("nba-") or kind.startswith("basketball_"):
        sport = "Basketball only"
    elif family.startswith("nhl-"):
        sport = "Hockey only"
    elif spec.get("cup_leagues_named"):
        # the spec's own cup-league fields name soccer cup
        # competitions (Copa del Rey, DFB Pokal, ...)
        sport = "Soccer only"
    elif kind in ("draw_consensus", "draw_band", "draw_value"):
        # the draw is a soccer outcome in this programme: the
        # registered mechanisms record that these rules fire on
        # soccer games (a draw cannot be picked in the other
        # sports' rows)
        sport = "Soccer only"
    else:
        sport = "All sports"
    # --- kind of bet, only where the spec plainly records it ---
    bet = None
    if kind in ("draw_consensus", "draw_consensus_league",
                "draw_band", "draw_value"):
        bet = "draw bets"
    elif kind == "cup_dog":
        bet = "underdog bets in cup games"
    elif kind == "cup_fav_fade":
        bet = "bets against cup favourites"
    elif kind == "homedog_rest":
        bet = "home underdog bets"
    elif kind == "goalie_backup":
        bet = "bets against teams starting a backup goalie"
    elif "totals" in kind or "totals" in family:
        bet = "totals bets"
    elif spec.get("market") == "points":
        bet = "player points bets"
    elif spec.get("markets"):
        bet = "season bets"
    elif kind == "inverse_vanguard":
        bet = "bets against the Vanguard king's picks"
    elif kind == "fade_king":
        bet = "bets against the Grand King's picks"
    elif kind == "slate_fade_fav":
        bet = "bets against the favourite"
    elif kind == "spread_line_gap":
        bet = "handicap bets"
    return sport + (" · " + bet if bet else "")


def parse_strategy_scopes():
    """LOOK-13 strategy-view follow-up (owner-approved 2026-12-07,
    CONTINUITY §8 item 180): the per-strategy "Built for" line for
    the strategy view header — what each strategy is built for,
    read off its registered spec in data_core/proving/
    candidates.json by _strategy_scope_text. Returns
    {candidate_id: scope text}, or None when the registry cannot
    be read, so the page simply omits the line on an old or
    partial feed. Purely additive: no existing field changes."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "candidates.json")
    try:
        with open(path, encoding="utf-8") as fh:
            reg = json.load(fh)
    except (OSError, ValueError):
        return None
    cands = reg.get("candidates") if isinstance(reg, dict) else None
    if not isinstance(cands, list):
        return None
    out = {}
    for cand in cands:
        if isinstance(cand, dict) and cand.get("id"):
            out[cand["id"]] = _strategy_scope_text(cand)
    return out or None


KING_BUST_PLAIN_NAMES = {
    "legacy-tightenovr93": "The Legacy king",
    "regime-tightenovr93": "The Grand King (Regime)",
    "quantum-sitting": "The Quantum king",
    "selector-g456-r4": "The Selector king",
    "vanguard-sitting": "The Vanguard king",
}


def parse_king_bust(proving):
    """The king-bust section (§5 rule 21, user-approved
    2026-12-04): read off the proving board's own king_bust
    fields — computed by the harness from each king's wallet,
    never hand-flagged here. A missing board yields None."""
    if not isinstance(proving, dict):
        return None
    board_block = proving.get("king_bust")
    if not isinstance(board_block, dict):
        return None
    kings = []
    for cand in proving.get("candidates") or []:
        kb = cand.get("king_bust")
        if not isinstance(kb, dict):
            continue
        fr = cand.get("forward_record") or {}
        kings.append({
            "id": cand.get("id"),
            "court": cand.get("court"),
            "plain_name": KING_BUST_PLAIN_NAMES.get(
                cand.get("id"), cand.get("id")),
            "bust": bool(kb.get("bust")),
            "frozen_balance_usd": kb.get("frozen_balance_usd"),
            "balance_usd": (cand.get("wallet") or {}).get(
                "balance_usd"),
            "bust_date": kb.get("bust_date"),
            "W": fr.get("W") or 0,
            "L": fr.get("L") or 0,
            "priced": fr.get("priced") or 0,
            "roi_pct": fr.get("roi_pct"),
        })
    if not kings:
        return None
    return {"rule": board_block.get("rule"),
            "seat_note": board_block.get("seat_note"),
            "kings": kings}


def parse_graveyard():
    """The proving graveyard (round-2 brainstorm #1/#27): killed
    candidates and refuted families with their causes of death,
    embedded from its machine source (data_core/proving/
    graveyard.json). A missing source yields None — never an
    invented tombstone."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "graveyard.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(
            data.get("entries"), list):
        return None
    return {"entries": data["entries"], "rule": data.get("rule")}


def parse_self_check(proving=None, shipped_sports=None):
    """The nightly self-check verdict (round-3 brainstorm #2/#27):
    proving/self_check.json, written by data_core/proving/
    self_check.py, which re-derives the board and the settled
    figures from the raw graded rows. A missing file yields None —
    the page then shows no verdict either way, never an invented
    pass.

    Wave 7 item 2 freshness fix: the checker's published_board item
    compares the board file against the status.json ON DISK — the
    PREVIOUS publish — so on grading night it honestly fails against
    the old publish and the exporter then shipped that stale FAIL
    beside the NEW board indefinitely (checked_at 2026-12-08T00:03
    carried into every later publish). When this exporter ships a
    proving board, the published_board item is therefore re-derived
    HERE against the board actually being shipped: proving_board.json
    is re-read at this moment and compared candidate by candidate
    (forward_record, fresh count, board stamp). The nightly
    checked_at and every other item stay exactly as the checker
    wrote them; the refresh carries its own stamp,
    published_board_refreshed_at, and ok is recomputed as
    (all items) AND liar_test_ok. If no board is being shipped,
    published_board reads False — a status without the board never
    carries a stale pass.

    Item 235 ledger_totals freshness fix (same shape, second item):
    the checker's ledger_totals item ALSO reads the status.json ON
    DISK — its published_sports_match compares the raw ledger counts
    against the PREVIOUS publish's sports section — so on grading
    night (slip 57 graded 00:36, checker ran 00:38, previous publish
    still on the 206 board) it honestly failed, and every later
    publish shipped the new, matching sports beside that stale FAIL
    (self-check ok False on the live page while a fresh check_all()
    against the current publish passes every item). When this
    exporter ships a status, ledger_totals is therefore re-derived
    HERE against THIS status: the raw ledger is re-counted at this
    moment (graded/priced per sport, priced = a recorded favourite
    or dog price rides on the row — the checker's own rule), the
    row total must equal baseline + fresh, the shipped board's
    fresh count must equal the ledger's fresh count, and the sports
    section being shipped must equal the ledger counts. The refresh
    carries its own stamp, ledger_totals_refreshed_at; the nightly
    checked_at and every other item stay as written. If no board or
    no sports section is being shipped, ledger_totals reads False —
    a status that ships neither never carries a stale pass."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "self_check.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or "ok" not in data:
        return None
    items = data.get("items") or {}
    out = {
        "ok": bool(data.get("ok")),
        "checked_at": data.get("checked_at"),
        "items": {k: bool(v.get("ok")) for k, v in items.items()
                  if isinstance(v, dict)},
        "liar_test_ok": bool((data.get("liar_test") or {}).get("ok")),
    }
    if "published_board" in out["items"]:
        shipped_ok = False
        if isinstance(proving, dict):
            try:
                with open(os.path.join(BACKTEST, "data_core", "proving",
                                       "proving_board.json"),
                          encoding="utf-8") as fh:
                    board_file = json.load(fh)
            except (OSError, ValueError):
                board_file = None
            if isinstance(board_file, dict):
                file_by_id = {c.get("id"): c.get("forward_record")
                              for c in board_file.get("candidates", [])
                              if isinstance(c, dict)}
                ship_by_id = {c.get("id"): c.get("forward_record")
                              for c in proving.get("candidates", [])
                              if isinstance(c, dict)}
                shipped_ok = (
                    ship_by_id == file_by_id
                    and proving.get("fresh_games_available")
                    == board_file.get("fresh_games_available")
                    and proving.get("generated_at")
                    == board_file.get("generated_at"))
        out["items"]["published_board"] = bool(shipped_ok)
        out["published_board_refreshed_at"] = edmonton_iso(
            datetime.now(tz=timezone.utc))
        out["ok"] = bool(all(out["items"].values())
                         and out["liar_test_ok"])
    if "ledger_totals" in out["items"]:
        totals_ok = False
        if isinstance(proving, dict) and shipped_sports is not None:
            try:
                with open(os.path.join(BACKTEST, "ledger_games.csv"),
                          newline="", encoding="utf-8") as fh:
                    ledger_rows = list(csv.DictReader(fh))
                with open(os.path.join(BACKTEST, "data_core", "proving",
                                       "baseline_game_ids.json"),
                          encoding="utf-8") as fh:
                    baseline_ids = set(json.load(fh)["game_ids"])
            except (OSError, ValueError, KeyError):
                ledger_rows, baseline_ids = None, None
            if ledger_rows is not None:
                counts = {}
                fresh_n = 0
                for row in ledger_rows:
                    sport = (row.get("sport") or "").strip() or "unknown"
                    c = counts.setdefault(sport, {"graded": 0, "priced": 0})
                    c["graded"] += 1
                    if (row.get("favourite_price_recorded")
                            or row.get("dog_price_recorded")):
                        c["priced"] += 1
                    if row.get("game_id") not in baseline_ids:
                        fresh_n += 1
                ship = {}
                for entry in shipped_sports:
                    if isinstance(entry, dict) and entry.get("sport"):
                        ship[entry["sport"]] = {
                            "graded": entry.get("graded"),
                            "priced": entry.get("priced")}
                totals_ok = (
                    len(ledger_rows) == len(baseline_ids) + fresh_n
                    and proving.get("fresh_games_available") == fresh_n
                    and ship == counts)
        out["items"]["ledger_totals"] = bool(totals_ok)
        out["ledger_totals_refreshed_at"] = edmonton_iso(
            datetime.now(tz=timezone.utc))
        out["ok"] = bool(all(out["items"].values())
                         and out["liar_test_ok"])
    return out


def parse_corrections():
    """Corrections — what we got wrong (round-3 brainstorm #4):
    proving/corrections.json is the machine source; every
    correction gets an entry the day it is found (PROVING.md rule
    10) and entries are never removed. Missing source yields
    None — the page says so, never an invented clean record."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "corrections.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(
            data.get("entries"), list):
        return None
    return {"entries": data["entries"], "rule": data.get("rule")}


def live_standing_for(pick, home, away, live):
    """Round-9: where a chosen bet stands RIGHT NOW on the live
    score — {"standing": "winning"|"losing"|"level", "side":
    "home"|"away"|"draw", "pick_score": n, "opp_score": n} — or
    None when it honestly cannot be computed: no live read, the
    game has not started, the scores are absent, or the pick
    names neither team nor the draw. A team pick is winning
    while its team leads, losing while it trails, level while
    tied; a Draw pick is winning while the score is level and
    losing otherwise. Display only — settlement never reads
    this (grading stays the two-source act it has always been).
    """
    if not live or live.get("state") not in ("in", "final"):
        return None
    hs, as_ = live.get("home_score"), live.get("away_score")
    if not isinstance(hs, int) or not isinstance(as_, int):
        return None
    if not pick:
        return None
    p = str(pick).strip()

    def is_team(name):
        if not name:
            return False
        pn, nn = _norm_team(p), _norm_team(str(name))
        return bool(pn) and bool(nn) and (pn == nn or pn in nn
                                          or nn in pn)

    if p.upper() == "DRAW":
        return {"standing": "winning" if hs == as_ else "losing",
                "side": "draw", "pick_score": hs, "opp_score": as_}
    if is_team(home):
        mine, theirs = hs, as_
        side = "home"
    elif is_team(away):
        mine, theirs = as_, hs
        side = "away"
    else:
        return None
    standing = ("winning" if mine > theirs else
                "losing" if mine < theirs else "level")
    return {"standing": standing, "side": side,
            "pick_score": mine, "opp_score": theirs}


_HALFTIME_CACHE = None


def halftime_captures():
    """{(slip_no, game_id): capture row} from the frozen halftime
    captures (round-9: data_core/halftime/*.jsonl — the score at
    the break plus, where the routes served them, the book's
    live read and the second-half lines). Cached per export run;
    an absent directory is an empty map, never an error."""
    global _HALFTIME_CACHE
    if _HALFTIME_CACHE is not None:
        return _HALFTIME_CACHE
    out = {}
    hdir = os.path.join(BACKTEST, "data_core", "halftime")
    try:
        names = sorted(os.listdir(hdir))
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".jsonl"):
            continue
        try:
            with open(os.path.join(hdir, name), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    gid = r.get("game_id")
                    if gid:
                        out[(r.get("slip"), gid)] = {
                            "home_pts": r.get("ht_home_pts"),
                            "away_pts": r.get("ht_away_pts"),
                            "captured_at": r.get("captured_at"),
                            "score_source": r.get("score_source"),
                            "book_ml_home": r.get("espn_live_ml_home"),
                            "book_ml_away": r.get("espn_live_ml_away"),
                            "book_ml_draw": r.get("espn_live_ml_draw"),
                            "book_total_line": r.get(
                                "espn_live_total_line"),
                            "ml_home": r.get("ht_ml_home_price"),
                            "ml_away": r.get("ht_ml_away_price"),
                            "ml_draw": r.get("ht_ml_draw_price"),
                            "spread_line_home": r.get(
                                "ht_spread_line_home"),
                            "total_line": r.get("ht_total_line"),
                            "total_over": r.get(
                                "ht_total_over_price"),
                            "total_under": r.get(
                                "ht_total_under_price"),
                            "lines_source": r.get("ht_source"),
                            "lines_status": r.get("ht_lines_status"),
                        }
        except OSError:
            continue
    _HALFTIME_CACHE = out
    return out


def parse_player_watch(hero):
    """Player watch (round-8, 2026-12-02): the availability names
    frozen on the hero slip's own locked record — who might not
    play, in plain words. Source: the slip JSONs' availability_news
    blocks, exactly as frozen at lock (a RECORDED dict with events).
    A slip whose blocks were never captured yields an EMPTY items
    list with the plain note — the card on Today says so out loud
    rather than hiding (the site reflection law: absence is shown,
    never papered over). Returns None only when there is no hero
    slip at all."""
    if not hero or not hero.get("slip"):
        return None
    number = hero["slip"]
    items = []
    games_with_news = 0
    by_gid = {}
    for rel in SLIP_JSONS.get(number, []):
        try:
            with open(os.path.join(BACKTEST, "data_core", rel),
                      encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        games = data.get("games") if isinstance(data, dict) else None
        if not isinstance(games, list):
            continue
        for g in games:
            gid = g.get("game_id")
            if not gid:
                continue
            # freeze-step files repeat the slip's games; keep one
            # record per game, preferring the one whose frozen
            # availability block is a real recorded dict.
            prev = by_gid.get(gid)
            if prev is None or (not isinstance(
                    prev.get("availability_news"), dict)
                    and isinstance(g.get("availability_news"), dict)):
                by_gid[gid] = g
    for gid, g in by_gid.items():
            block = g.get("availability_news")
            if not isinstance(block, dict) or not block.get("events"):
                continue
            games_with_news += 1
            for ev in block["events"]:
                side = (ev.get("side") or "").strip().lower()
                team = g.get("home") if side == "home" else \
                    g.get("away") if side == "away" else None
                status = ev.get("official_status") or {
                    "OUT": "Out", "DOUBTFUL": "Doubtful",
                    "RETURNS": "Back from injury"}.get(
                        (ev.get("news_status") or "").strip().upper(),
                        ev.get("news_status") or "")
                items.append({
                    "game_id": g.get("game_id"),
                    "game": f"{g.get('away')} @ {g.get('home')}",
                    "player": ev.get("player"),
                    "team": team,
                    "status": status,
                    "reason": ev.get("reason"),
                })
    rank = {"Out": 0, "Doubtful": 1, "Questionable": 2}
    items.sort(key=lambda it: (rank.get(it["status"], 3),
                               it["game_id"] or "",
                               it["player"] or ""))
    return {"slip": number, "items": items,
            "games_with_news": games_with_news,
            "games_total": len(by_gid),
            "source": "the slip's own frozen availability record, "
                      "captured at lock"}


def parse_system_health(proving, out_path):
    """System health signals (round-3 brainstorm #6/#7): how old
    the newest graded data is, and how long it had been since the
    previous publish when this export ran (the publish heartbeat).
    The page turns these into plain words: a freeze banner when
    the self-check fails, 'No new results since …' when graded
    data is over 48h old while a slip is still outstanding, and
    'System paused' when the heartbeat itself is over 48h old.
    Ages are computed here, at export time, in Calgary time."""
    now = datetime.now(tz=timezone.utc)
    health = {"board_generated_at": None, "board_age_hours": None,
              "previous_publish_age_hours": None}
    gen = (proving or {}).get("generated_at")
    if gen:
        try:
            board_at = datetime.fromisoformat(gen)
            health["board_generated_at"] = gen
            health["board_age_hours"] = round(
                (now - board_at.astimezone(timezone.utc))
                .total_seconds() / 3600.0, 2)
        except ValueError:
            pass
    try:
        with open(out_path, encoding="utf-8") as fh:
            prev = json.load(fh)
        prev_at = datetime.fromisoformat(prev["generated_at"])
        health["previous_publish_age_hours"] = round(
            (now - prev_at.astimezone(timezone.utc))
            .total_seconds() / 3600.0, 2)
    except (OSError, ValueError, KeyError):
        pass
    # Capture-arm backstop (Wave 1 item 1, slip 53; Wave 3 item 2
    # repointed it at slip 54; 2026-12-07: BACKSTOP_STATUS now
    # resolves to the NEWEST slip's status file, so this strip
    # follows the live backstop instead of naming a retired one):
    # the watcher writes its status every 5-minute cycle; a
    # missing or unparseable file simply leaves the key out (old
    # behaviour). A DONE arm (its work complete) counts as
    # healthy, never as stale.
    try:
        with open(BACKSTOP_STATUS, encoding="utf-8") as fh:
            bs = json.load(fh)
        arms = bs.get("arms") or {}
        dc = bs.get("done_check") or {}
        health["arm_backstop"] = {
            "slip": bs.get("slip"),
            "checked_at": bs.get("generated_at"),
            "arms_ok": bool(arms) and all(
                (a or {}).get("state") in ("ok", "done")
                for a in arms.values()),
            "arms": {k: (v or {}).get("state")
                     for k, v in arms.items()},
            "restarts_this_cycle": bs.get("restarts_this_cycle", 0),
            "ghost": (bs.get("ghost") or {}).get("state"),
            # Wave 4 item 2 (done-aware judge): the trail's own
            # completion accounting, so the live strip can say how
            # much of the trail is provably done — a finished trail
            # reads DONE, never stale.
            "trail_done": dc.get("trail_done_games"),
            "trail_eligible": dc.get("trail_eligible_games"),
            "trail_not_trackable": dc.get("trail_not_trackable_games"),
            "trail_done_complete": dc.get("trail_done_complete"),
        }
    except (OSError, ValueError, AttributeError):
        pass
    return health


def parse_slate_risk(slips, hero, bust_courts=None):
    """Slate correlation alarm data (round-2 brainstorm #16) for the
    hero slip, computed from the exported games_list king picks.
    v1 proxy: a game is 'shared-mechanism' when >= 4 of the recorded
    LIVING kings took the same side (same team, or the draw); the alarm
    fires at >= 8 such games on the slate. Games with fewer than 4
    recorded living king picks cannot qualify. Nothing is invented: a
    hero slip with no games_list yields None. Wave 1 item 3 (§5 rule
    21): bust courts never vote — the same filter as build_hero, so a
    TRUE alarm can never be carried by dead kings."""
    if not hero or not hero.get("slip"):
        return None
    slip = next((s for s in slips if s.get("number") == hero["slip"]),
                None)
    if not slip or not slip.get("games_list"):
        return None
    shared = 0
    max_agree = 0
    counted = 0
    bust = bust_courts or set()
    for g in slip["games_list"]:
        det = g.get("detail") or {}
        kings = [k for k in det.get("kings") or []
                 if k.get("court") not in bust]
        if len(kings) < 4:
            continue
        counted += 1
        votes = {}
        for k in kings:
            pick = (k.get("pick") or "").strip()
            if not pick:
                continue
            if pick.upper() == "DRAW":
                side = "draw"
            elif pick == det.get("home"):
                side = "home"
            elif pick == det.get("away"):
                side = "away"
            else:
                continue
            votes[side] = votes.get(side, 0) + 1
        if not votes:
            continue
        top = max(votes.values())
        max_agree = max(max_agree, top)
        if top >= 4:
            shared += 1
    return {"slip": hero["slip"], "games": len(slip["games_list"]),
            "games_with_4plus_king_picks": counted,
            "shared_mechanism_games": shared, "max_agree": max_agree,
            "alarm": shared >= 8, "alarm_threshold": 8,
            "method": ("v1 proxy: games where >= 4 recorded LIVING "
                       "kings share one side (same team or the draw); "
                       "bust kings (§5 rule 21) do not vote")}


def parse_circuit_breaker(forward, proving):
    """Circuit-breaker flags (round-2 brainstorm #15): any wallet at
    <= 60% of its peak is flagged. Era 2 wallets start at $100
    (balance_usd = 100 + pnl_m/5 on the era's unit scale; peak v1 =
    the $100 start, intra-history peaks not recorded). Proving
    wallets carry their own flag on the board (board_extras); the
    flagged ids are mirrored here for the Overview strip. Display
    only — no staking anywhere changes."""
    out = {"rule": ("flagged at balance <= 60% of peak (v1 peak = "
                    "the $100 start; intra-history peaks are not "
                    "recorded, so flags can only under-fire)"),
           "era2": [], "proving_flagged": []}
    era2 = (forward or {}).get("era2") or {}
    rows = []
    if era2.get("chosen_bets"):
        rows.append(("The Desk — Chosen Bets", era2["chosen_bets"]))
    for k in era2.get("kings") or []:
        rows.append((k.get("court"), k))
    for name, r in rows:
        pnl = r.get("pnl_m")
        if name is None or not isinstance(pnl, (int, float)):
            continue
        bal = round(100.0 + pnl / 5.0, 2)
        out["era2"].append({"name": name, "balance_usd": bal,
                            "flagged": bal <= 60.0})
    if proving:
        for c in proving.get("candidates") or []:
            if c.get("circuit_breaker"):
                out["proving_flagged"].append(c.get("id"))
    if not out["era2"] and not out["proving_flagged"]:
        return None
    return out


def parse_sports_summary():
    """Per-sport graded/priced counts from the programme ledger
    (ledger_games.csv). Every ledger row is a graded game; a row is
    priced when a recorded favourite or dog price rides on it."""
    path = os.path.join(BACKTEST, "ledger_games.csv")
    counts = {}
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                sport = (row.get("sport") or "").strip().lower()
                if not sport:
                    continue
                c = counts.setdefault(
                    sport, {"sport": sport, "graded": 0, "priced": 0})
                c["graded"] += 1
                if (row.get("favourite_price_recorded") or "").strip() or \
                        (row.get("dog_price_recorded") or "").strip():
                    c["priced"] += 1
    except OSError:
        return []
    return sorted(counts.values(),
                  key=lambda c: (-c["graded"], c["sport"]))


def _iso_to_edmonton(ts):
    """An offset/UTC ISO timestamp -> Edmonton ISO; None if unparseable."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return edmonton_iso(dt)


def load_clv_captures():
    """CLV watcher receipts (data_core/clv_receipts.jsonl), grouped by
    (slip number, game_id) with captures in time order. Only CAPTURED
    receipts carry prices; anything else is ignored, never guessed."""
    path = os.path.join(BACKTEST, "data_core", "clv_receipts.jsonl")
    grouped = {}
    try:
        fh = open(path, encoding="utf-8")
    except OSError:
        return grouped
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("outcome") != "CAPTURED":
                continue
            m = re.search(r"slip(\d+)", str(r.get("slip") or ""))
            gid = r.get("game_id")
            if not m or not gid:
                continue
            grouped.setdefault((int(m.group(1)), gid), []).append({
                "captured_at": _iso_to_edmonton(
                    r.get("captured_at") or r.get("receipt_at")),
                "source": r.get("source"),
                "prices": {"home": r.get("home"), "away": r.get("away"),
                           "draw": r.get("draw")},
            })
    for caps in grouped.values():
        caps.sort(key=lambda c: c["captured_at"] or "")
    return grouped


def clv_block(captures, pick, locked_price, home_name, away_name):
    """One game's CLV block from its watcher captures: capture count,
    first/latest capture times, the latest captured prices, and — when
    the card pick's side is known — the pick's locked price against
    its latest captured price. A capture is a capture: nothing here
    claims to be the final close."""
    if not captures:
        return None
    latest = captures[-1]
    block = {
        "source": latest.get("source"),
        "captures": len(captures),
        "first_captured_at": captures[0].get("captured_at"),
        "latest_captured_at": latest.get("captured_at"),
        "latest_prices": latest.get("prices"),
        "pick_locked_price": locked_price,
        "pick_latest_price": None,
        "pick_move_pct": None,
    }
    side = None
    if pick and home_name and pick == home_name:
        side = "home"
    elif pick and away_name and pick == away_name:
        side = "away"
    if side and locked_price:
        lp = (latest.get("prices") or {}).get(side)
        if lp:
            block["pick_latest_price"] = lp
            block["pick_move_pct"] = round((lp / locked_price - 1) * 100, 2)
    return block


def parse_lane3_studies():
    """LANE 3 STUDIES (existence-list programme, 2026-12-11): the
    standing studies computed by data_core/proving/lane3_studies.py
    from the proving board's own receipts — the leader prosecution
    (L27), per-candidate split halves (L16) and recent form (L19),
    the top-five portfolio line (L20), the anti-champion study
    line (L31), the disagreement study (L25), the shadow ledger
    line (L21) and the factory line (L23). Display only: the file
    is read exactly as the studies script wrote it; a missing or
    unreadable file ships nothing, never a guess."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "lane3_studies.json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def parse_who_pays():
    """THE WHO-PAYS LEDGER (2026-12-13, item 275): every strategy
    on the board with one plain line naming who is on the other
    side of its bets, derived by data_core/proving/who_pays.py
    from the strategy's own paperwork only — its rule-23
    mechanism statement or its frozen spec. Where neither names
    a payer the line reads "Payer not named" and the strategy is
    flagged into the rent list's inputs. Display only; a missing
    file ships nothing, never a guess."""
    path = os.path.join(BACKTEST, "data_core", "proving",
                        "who_pays.json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def build_followed_sources():
    """FOLLOWED SOURCES (pivot machinery — spec
    pivot_machinery_2026-12-17.md §3; ACTIVATED 2026-12-18,
    CONTINUITY item 372): the corpse-following lane's own
    scoreboard. Every source the forward lane follows — the
    artisanal snapshot sources from the lane's daily manifests,
    the bettingexpert leaderboard layer from its registry, and
    the two walled sources standing at not_captured — with its
    followed record on OUR snapshots: priced / wins / losses /
    pushes, both scores (null until the first priced pick
    grades), the $100-wallet line, and the lane's own clock
    (days followed, first / last snapshot).

    The record fields read zero today because they ARE zero:
    no followed pick has ever been graded — the first Monday
    forward grade is 2026-12-21 and is pace-only by the lane's
    own filing, and a pick counts as forward evidence only when
    our first snapshot of it predates its kickoff (the
    leaderboard layer's day-one bank is the platforms' history:
    triage context, never evidence). Archive grades confer
    nothing and are never printed as a followed record; they
    appear, labelled as archive grades, only inside the notes.
    Missing lane files thin the section; they never break the
    export."""
    empty = {"sources": [], "totals": {"sources_tracked": 0,
                                       "graduated": 0,
                                       "forward_priced": 0}}
    try:
        corpses = os.path.join(BACKTEST, "data_core", "proving",
                               "external_corpses")
        fwd = os.path.join(corpses, "forward")
        days = []
        if os.path.isdir(fwd):
            days = sorted(d for d in os.listdir(fwd)
                          if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d))
        manifests = {}
        for d in days:
            try:
                with open(os.path.join(fwd, d, "manifest.json"),
                          encoding="utf-8") as fh:
                    manifests[d] = (json.load(fh).get("sources")
                                    or {})
            except (OSError, ValueError):
                manifests[d] = {}

        def blank(name, capture_status, status, note,
                  ok_days):
            return {
                "source": name,
                "capture_status": capture_status,
                "status": status,
                "priced": 0, "wins": 0, "losses": 0, "pushes": 0,
                "real_score_pct": None, "careful_score_pct": None,
                "pnl_m": 0.0,
                "days_followed": len(ok_days),
                "first_snapshot": ok_days[0] if ok_days else None,
                "last_snapshot": ok_days[-1] if ok_days else None,
                "note": note}

        # (manifest keys, display name, standing note) — the
        # notes are the filed mock's (pivot_bench/
        # followed_sources_section_mock.json), updated only where
        # the manifest itself moved.
        artisanal = [
            (["zulubet_today", "zulubet_yesterday"],
             "ZuluBet TOP tips",
             "WATCH #1 — archive grade +15.24% stands on "
             "SITE-class evidence (UNVERIFIED); forward lane is "
             "its judge"),
            (["superior_top_picks", "superior_accumulator",
              "superior_vip"], "Superior Tips",
             "COLLECTING — archive grade: no lead (16 priced, "
             "split halves disagree)"),
            (["hadaf"], "HADAF",
             "COLLECTING — archive grade: no lead (-6.07% on "
             "202 priced)"),
            (["clawsportbot"], "ClawSportBot",
             "COLLECTING — archive grade: no lead (split-half "
             "disagrees)"),
            (["arsims"], "ArSims Dixon-Coles",
             "COLLECTING — archive grade: no lead (-5.37% on "
             "86 priced)"),
            (["punditbench"], "PunditBench (43 models)",
             "COLLECTING — no model of 43 cleared its bar on "
             "archive evidence"),
            (["barttorvik"], "BartTorvik",
             "COLLECTING — lines are evidence only from our own "
             "dated snapshots"),
            (["covers_consensus"], "Covers consensus", None),
            (["forebet"], "Forebet",
             "NOT CAPTURED — HTTP 403, recorded, not evaded"),
            (["predictz"], "PredictZ",
             "NOT CAPTURED — HTTP 403, recorded, not evaded"),
            (["moneypuck"], "MoneyPuck",
             "NOT CAPTURED — site terms require approval; "
             "owner-gated, never wired"),
        ]
        sources = []
        for keys, name, note in artisanal:
            ok_days = [d for d in days
                       if any((manifests[d].get(k) or {})
                              .get("status") == "ok" for k in keys)]
            latest = {}
            for d in reversed(days):
                for k in keys:
                    if k in manifests[d]:
                        latest = manifests[d][k] or {}
                        break
                if latest:
                    break
            capture_status = latest.get("status") or "missing"
            if name == "ZuluBet TOP tips":
                status = "watch" if ok_days else "not_captured"
            elif ok_days:
                status = "collecting"
            else:
                status = "not_captured"
            if note is None:  # Covers: name the failure date
                note = (f"NOT CAPTURED — capture failed "
                        f"{days[-1] if days else 'on record'}, "
                        f"recorded in the manifest, not chased")
            sources.append(blank(name, capture_status, status,
                                 note, ok_days))

        # The leaderboard layer: one followed source per
        # registry tipster (entries flagged alias_of grade as
        # part of their aliased source and are not listed).
        registry = {}
        try:
            with open(os.path.join(corpses,
                                   "leaderboard_registry.json"),
                      encoding="utf-8") as fh:
                registry = (json.load(fh).get("tipsters") or {})
        except (OSError, ValueError):
            registry = {}
        layer_note = (
            "COLLECTING — bettingexpert leaderboard layer; a "
            "pick counts as forward evidence only when our "
            "first snapshot of it predates its kickoff")
        for cid in sorted(registry):
            e = registry[cid] or {}
            if e.get("alias_of"):
                continue
            note = layer_note
            if e.get("deleted_account"):
                note += ("; platform account deleted/renamed — "
                         "keyed by guid")
            first = e.get("first_seen")
            last = e.get("last_seen")
            span = []
            if first and last:
                try:
                    d0 = datetime.fromisoformat(first).date()
                    d1 = datetime.fromisoformat(last).date()
                    span = [first] * ((d1 - d0).days + 1)
                    span[-1] = last
                except ValueError:
                    span = []
            row = blank(cid, "ok", "collecting", note, span)
            row["first_snapshot"] = first
            row["last_snapshot"] = last
            sources.append(row)

        # The two walled sources: standing verdicts from the
        # leaderboard manifest, listed so the scoreboard names
        # what it cannot follow.
        lb = {}
        if days:
            try:
                with open(os.path.join(
                        fwd, days[-1], "leaderboard",
                        "leaderboard_manifest.json"),
                        encoding="utf-8") as fh:
                    lb = json.load(fh).get("sources") or {}
            except (OSError, ValueError):
                lb = {}
        for key, name, note in [
                ("tips_gg", "tips.gg",
                 "NOT CAPTURED — behind a bot wall (Cloudflare "
                 "403); stopped, not evaded — re-checking the "
                 "wall is an overseer decision"),
                ("oddsportal_community", "OddsPortal community",
                 "NOT CAPTURED — community pages render as JS "
                 "shells to a plain fetch; the OddsHarvester "
                 "route is a separate overseer decision, not "
                 "taken")]:
            if key in lb:
                sources.append(blank(
                    name, (lb[key] or {}).get("status")
                    or "blocked", "not_captured", note, []))

        return {"sources": sources,
                "totals": {
                    "sources_tracked": len(sources),
                    "graduated": sum(1 for s in sources
                                     if s["status"] == "graduated"),
                    "forward_priced": sum(s["priced"]
                                          for s in sources)}}
    except Exception:  # the export never dies on this section
        print("followed_sources: build failed, shipping empty",
              file=sys.stderr)
        return empty


def parse_feed_health():
    """FEED HEALTH (existence-list L29, 2026-12-11): a heartbeat
    stamp for every capture feed, read from the feed's own capture
    artefacts — never from the exporter's clock alone. A feed with
    no artefact on record reads "no stamp on record". Any feed
    whose last success is older than its expected window is named
    in `silent`. Windows: the price, totals-freeze, closing-price
    and watcher feeds are expected on every slip day (26 hours
    covers a late lock); the news feed is expected within 48
    hours."""
    import glob as _glob
    dc = os.path.join(BACKTEST, "data_core")
    now = datetime.now(tz=timezone.utc)

    def _parse(ts):
        if not isinstance(ts, str) or not ts:
            return None
        try:
            d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    def _mtime_iso(path):
        try:
            return datetime.fromtimestamp(
                os.path.getmtime(path), tz=timezone.utc)
        except OSError:
            return None

    def _newest(pattern):
        files = _glob.glob(pattern)
        if not files:
            return None
        return max(files, key=lambda p: os.path.getmtime(p))

    feeds = {}

    def _add(key, label, stamp_dt, window_h, source):
        age_h = None
        if stamp_dt is not None:
            age_h = round((now - stamp_dt).total_seconds() / 3600.0, 1)
        feeds[key] = {
            "label": label,
            "last_success_at": (edmonton_iso(stamp_dt)
                                if stamp_dt else None),
            "last_success_stamp": ("no stamp on record"
                                   if stamp_dt is None else None),
            "age_hours": age_h,
            "expected_within_hours": window_h,
            "silent": stamp_dt is None or age_h > window_h,
            "source": source,
        }

    # prices: the newest locked slip's own lock stamp
    lock = _newest(os.path.join(dc, "slips", "slip*_LOCKED.json"))
    stamp = None
    if lock:
        try:
            with open(lock, encoding="utf-8") as fh:
                stamp = _parse(json.load(fh).get("locked_at"))
        except (OSError, ValueError):
            stamp = None
        if stamp is None:
            stamp = _mtime_iso(lock)
    _add("prices", "Prices (slip locks)", stamp, 26,
         os.path.basename(lock) if lock else None)
    # totals freeze: the newest freeze verdict's written stamp
    verd = _newest(os.path.join(dc, "slips",
                                "slip*_totals_freeze_verdict.json"))
    stamp = None
    if verd:
        try:
            with open(verd, encoding="utf-8") as fh:
                stamp = _parse(json.load(fh).get("written_at"))
        except (OSError, ValueError):
            stamp = None
        if stamp is None:
            stamp = _mtime_iso(verd)
    _add("totals_freeze", "Totals freeze at lock", stamp, 26,
         os.path.basename(verd) if verd else None)
    # news: the newest news report artefact (its file stamp is the
    # only stamp the artefact carries)
    news = _newest(os.path.join(dc, "news_report_*.json"))
    _add("news", "News reports", _mtime_iso(news) if news else None,
         48, os.path.basename(news) if news else None)
    # hockey closes: the closing-price index the round-11 studies
    # build over the watcher receipts (hockey closes ride it)
    ci = os.path.join(dc, "proving", "closing_index.json")
    _add("hockey_closes", "Hockey closing prices",
         _mtime_iso(ci) if os.path.exists(ci) else None, 26,
         "closing_index.json")
    # watcher closing prices: the last receipt in the watcher log
    clv_path = os.path.join(dc, "clv_receipts.jsonl")
    stamp = None
    if os.path.exists(clv_path):
        try:
            with open(clv_path, encoding="utf-8") as fh:
                tail = fh.read().strip().splitlines()
            if tail:
                stamp = _parse(json.loads(tail[-1]).get("captured_at"))
        except (OSError, ValueError):
            stamp = None
    _add("clv", "Watcher closing prices", stamp, 26,
         "clv_receipts.jsonl")
    silent = [f["label"] for f in feeds.values() if f["silent"]]
    return {"generated_at": edmonton_iso(now), "feeds": feeds,
            "silent": silent,
            "note": "Each stamp is read from that feed's own "
                    "capture files. A feed with no capture file "
                    "on record reads 'no stamp on record'."}


def build_events(activity, clv_by_game, slips_by_number):
    """The event stream for the Activity tab: the programme activity
    entries (the same logs parse_activity already reads) reshaped to
    {at, kind, agent, title, detail}, plus one event per game holding
    CLV watcher captures, stamped at the real capture time. Newest
    first."""
    events = []
    for a in activity or []:
        events.append({
            "at": a.get("at"), "kind": a.get("kind"),
            "agent": a.get("agent"), "title": a.get("title"),
            "detail": a.get("summary"),
        })
    for (n, gid), block in sorted(clv_by_game.items()):
        if not block:
            continue
        slip = slips_by_number.get(n) or {}
        game = next((g for g in slip.get("games_list") or []
                     if g.get("game_id") == gid), {})
        lp = block.get("latest_prices") or {}
        detail = (f"Watcher capture via {block.get('source')}: "
                  f"home {lp.get('home')} / away {lp.get('away')}"
                  + (f" / draw {lp.get('draw')}" if lp.get("draw") else "")
                  + f" · {block.get('captures')} capture(s) on file")
        if block.get("pick_move_pct") is not None:
            detail += (f" · card pick {block.get('pick_locked_price')} → "
                       f"{block.get('pick_latest_price')} "
                       f"({block['pick_move_pct']:+.2f}%)")
        events.append({
            "at": block.get("latest_captured_at"), "kind": "clv_capture",
            "agent": "CLV Watcher",
            "title": f"CLV capture — {game.get('game') or gid} (Slip #{n})",
            "detail": detail,
        })
    events.sort(key=lambda e: e["at"] or "", reverse=True)
    return events[:40]


# --------------------------------------------------------------------------
# LOOK-29 (2026-12-15): the REAL-MONEY reverse-Vanguard stream. DI
# Quantum Core's Bet365 process places flat 20-cent bets copying every
# INVERSE-VANGUARD pregame pick, in the gaps between DI's own games,
# and reports back one JSON record per card game in
# data_core/reverse_vanguard_placements.jsonl. Only a record with
# status PLACED and a non-empty bet_ref counts as a hit. Results are
# settled HERE, conservatively, against the graded ledger: a placed
# bet matches a graded game only when its date equals the slip's date
# AND its two normalised team names equal the ledger row's two teams;
# anything else stays "pending" — an outcome is never guessed. Money
# is real dollars end to end (never the paper scoreboard's units) and
# is never blended into any paper total. The comparison series share
# one start line: both lines begin at $0 on the stream's start date
# (the date of the first PLACED record) — the paper line is
# INVERSE-VANGUARD's graded paper profit from that date onward on the
# flat $5 basis (receipt pnl_m x 0.20), rebased to $0; the real line
# is the 20-cent stream's own settled profit at Bet365 prices.
# --------------------------------------------------------------------------

RV_PLACEMENTS = os.path.join(
    BACKTEST, "data_core", "reverse_vanguard_placements.jsonl")
RV_STATUSES = ("PLACED", "NOT_OFFERED", "MISSED_WINDOW", "FAILED")


def _rv_teams(game_label):
    """The two normalised team names of a fixture label ('A v B',
    'A vs B', 'A at B', 'A @ B'), or None when the label does not
    split into exactly two sides — an unsplittable label never
    matches, so its bet stays pending."""
    if not game_label:
        return None
    label = f" {game_label} "
    for sep in (" v ", " vs ", " at ", " @ "):
        if sep in label:
            parts = label.split(sep)
            if len(parts) != 2:
                return None
            a, b = _norm_team(parts[0]), _norm_team(parts[1])
            return (a, b) if a and b else None
    return None


def _rv_graded_index(slip_dates):
    """(date, frozenset(teams)) -> normalised winning team name (or
    'draw'), from the graded ledger. The ledger carries no date, so
    the date is the slip's own date, read off the slip list. A key
    claimed by two different winners is marked 'AMBIG' and settles
    nothing."""
    out = {}
    for gid, (code, fav, dog) in _ledger_winners().items():
        m = re.match(r"S(\d+)-", gid or "")
        if not m:
            continue
        date = slip_dates.get(int(m.group(1)))
        fav_n, dog_n = _norm_team(fav), _norm_team(dog)
        if not date or not fav_n or not dog_n or fav_n == dog_n:
            continue
        winner = {"fav": fav_n, "dog": dog_n}.get(code, "draw")
        key = (date, frozenset((fav_n, dog_n)))
        out[key] = winner if key not in out else (
            out[key] if out[key] == winner else "AMBIG")
    return out


def build_reverse_vanguard_block(records, graded_index, paper_by_date):
    """The reverse_vanguard feed block. records is None when the
    placements file does not exist (stream not started), else the
    parsed JSONL rows in file order. graded_index is
    _rv_graded_index's map. paper_by_date is a list of
    (date, pnl_usd) for the leader's graded paper receipts."""
    counts = {s.lower(): 0 for s in RV_STATUSES}
    counts["placed_no_ref"] = 0
    bets, hits = [], []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        status = str(rec.get("status") or "").strip().upper()
        if status not in RV_STATUSES:
            continue
        bet = {
            "date": rec.get("date"),
            "game": rec.get("game"),
            "pick": rec.get("pick"),
            "recorded_price": rec.get("recorded_price"),
            "bet365_price": rec.get("bet365_price"),
            "bet_ref": rec.get("bet_ref"),
            "stake": rec.get("stake"),
            "status": status,
            "reason": rec.get("reason"),
            "placed_at_utc": rec.get("placed_at_utc"),
            "hit": False,
            "result": None,
            "return": None,
        }
        if status == "PLACED" and str(rec.get("bet_ref") or "").strip():
            bet["hit"] = True
            hits.append(bet)
            counts["placed"] += 1
        elif status == "PLACED":
            counts["placed_no_ref"] += 1
        else:
            counts[status.lower()] += 1
        bets.append(bet)
    # settle the hits against the graded record — conservatively
    settled_staked = settled_returned = pending_staked = 0.0
    won = lost = pending = 0
    for bet in hits:
        result = None
        teams = _rv_teams(bet.get("game"))
        if teams and bet.get("date"):
            winner = graded_index.get(
                (bet["date"], frozenset(teams)))
            pick_n = _norm_team(bet.get("pick"))
            if winner and winner != "AMBIG" and pick_n:
                if pick_n == "draw":
                    result = "won" if winner == "draw" else "lost"
                elif pick_n in teams:
                    result = "won" if pick_n == winner else "lost"
        stake = bet.get("stake")
        stake = float(stake) if isinstance(stake, (int, float)) else 0.0
        if result == "won":
            price = bet.get("bet365_price")
            bet["return"] = round(
                stake * float(price), 2) if isinstance(
                price, (int, float)) else None
            if bet["return"] is None:
                result = None
            else:
                bet["result"] = "won"
                won += 1
                settled_staked += stake
                settled_returned += bet["return"]
        elif result == "lost":
            bet["result"] = "lost"
            bet["return"] = 0.0
            lost += 1
            settled_staked += stake
        if bet["result"] is None:
            bet["result"] = "pending"
            pending += 1
            pending_staked += stake
    start_date = None
    for bet in hits:
        d = bet.get("date") or str(bet.get("placed_at_utc") or "")[:10]
        if d and (start_date is None or d < start_date):
            start_date = d
    if records is None:
        state = "not_started"
    elif hits:
        state = "live"
    else:
        state = "armed"
    # the two race lines, both from $0 on the start date
    real_series, paper_series = [], []
    if start_date:
        real_series = [{"date": start_date, "value": 0.0}]
        cum = 0.0
        settled = sorted(
            (b for b in hits if b["result"] in ("won", "lost")),
            key=lambda b: (b.get("date") or "",
                           b.get("placed_at_utc") or ""))
        for bet in settled:
            cum = round(cum + (bet["return"] or 0.0)
                        - float(bet.get("stake") or 0.0), 2)
            real_series.append({"date": bet.get("date"), "value": cum})
        paper_series = [{"date": start_date, "value": 0.0}]
        cum = 0.0
        for date, pnl in sorted(paper_by_date or []):
            if date and date >= start_date:
                cum = round(cum + pnl, 2)
                paper_series.append({"date": date, "value": cum})
    net = round(settled_returned - settled_staked, 2)
    return {
        "state": state,
        "start_date": start_date,
        "counts": counts,
        "bets": bets,
        "bets_hit": len(hits),
        "played": won + lost,
        "won": won,
        "lost": lost,
        "pending": pending,
        "missed_not_offered": counts["not_offered"],
        "missed_window": counts["missed_window"],
        "total_staked": round(settled_staked + pending_staked, 2),
        "settled_staked": round(settled_staked, 2),
        "pending_staked": round(pending_staked, 2),
        "total_returned": round(settled_returned, 2),
        "net": net,
        "profit_pct": round(net / settled_staked * 100, 2)
        if settled_staked > 0 else None,
        "real_series": real_series,
        "paper_series": paper_series,
    }


def parse_reverse_vanguard(slips, proving):
    """Read DI's placements file (absent = the stream has not
    started) and build the block, with the graded index and the
    leader's paper receipts dated by their slips."""
    slip_dates = {s["number"]: s.get("date") for s in slips}
    records = None
    if os.path.exists(RV_PLACEMENTS):
        records = []
        try:
            with open(RV_PLACEMENTS, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        records.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            records = None
    paper_by_date = []
    for cand in (proving or {}).get("candidates") or []:
        if cand.get("id") != "inverse-vanguard":
            continue
        for r in cand.get("receipts") or []:
            m = re.match(r"S(\d+)-", str(r.get("game_id") or ""))
            if not m or r.get("pnl_m") is None:
                continue
            date = slip_dates.get(int(m.group(1)))
            if date:
                paper_by_date.append((date, round(r["pnl_m"] * 0.2, 2)))
    return build_reverse_vanguard_block(
        records, _rv_graded_index(slip_dates), paper_by_date)


# --------------------------------------------------------------------------
# LOOK-30 "THE EDGE HUNT" (owner order 2026-12-16, voice: display
# the edge-discovery work on the site, with moving graphs). One
# additive block, computed at export from the real records and
# nothing else:
#   fresh    — the proving board's fresh-games count against the
#              two pre-registered lines: 400 (prove-or-park, item
#              291's backstop) and 1,000 (the binding verdict).
#   funnel   — the discovery funnel, every stage a true count
#              recomputed here: registered candidates
#              (candidates.json) -> payer named (who_pays.json,
#              recounted from its own candidate rows) -> rehearsal
#              passed (a PASS verdict in the registry's own
#              rehearsal records) -> blind tested / blind passed
#              (families in walk_forward_report.json's runs).
#   chapters — the chapter bank from the lane's spend ledger:
#              spends recorded, chapters in the bank, distinct
#              chapters used, distinct chapters left.
#   verdicts — the newest blind-test verdicts from the lane's
#              report (family, chapter, priced bets, the flat
#              per-$100 figure the lane itself graded, verdict).
#   fronts   — the six Edge Programme fronts, read from the seed
#              file proving/edge_programme_status.json when it
#              exists; the overseer updates that file as fronts
#              land. Missing file = no fronts key, never a guess.
# --------------------------------------------------------------------------

def _eh_plain_name(candidate_id, family):
    for key in (candidate_id, family):
        if key and key in FOLLOW_ALONG_PLAIN_NAMES:
            return FOLLOW_ALONG_PLAIN_NAMES[key]
    raw = candidate_id or family or ""
    return raw.replace("-", " ").replace("_", " ").strip().title() \
        if raw else "Unnamed strategy"


def _eh_load_json(relpath):
    try:
        with open(os.path.join(BACKTEST, relpath), encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc


def _eh_coverage(proving):
    """Programme #5 item 3: of the games we lock (the proving
    board's fresh set), how many carry a sharp closing price in
    the ledger — the board's own coverage definition (a sharp
    closing pair, closing_price_fav / closing_price_dog, stands
    on the game's ledger row). Returns None when the count
    cannot be read; the pane then simply omits the card."""
    ids = proving.get("fresh_game_ids") or []
    if not ids:
        return None
    want = set(ids)
    seen = covered = 0
    try:
        with open(os.path.join(BACKTEST, "ledger_games.csv"),
                  encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("game_id") not in want:
                    continue
                seen += 1
                cf = (row.get("closing_price_fav") or "").strip()
                cd = (row.get("closing_price_dog") or "").strip()
                if cf and cd:
                    covered += 1
    except (OSError, ValueError):
        return None
    if not seen:
        return None
    return {"locked_games": seen,
            "sharp_priced": covered,
            "pct": round(100.0 * covered / seen, 1),
            "label": "games the sharp book also priced"}


_EH_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _eh_fmt_date(d):
    return "%s %d, %d" % (_EH_MONTHS[d.month - 1], d.day, d.year)


def _eh_verdict_date(proving, slips):
    """Consistency wave item 8 — THE VERDICT DATE, PRINTED: the
    road to the pre-registered 1,000-fresh-game verdict, as a
    RANGE, never a single fake-precise date. The slow end runs
    at the trailing pace (the fresh games the last 14 days of
    graded slips added, counted off the ledger over the board's
    own fresh set, dated by the slips' own dates); the fast end
    runs at double that pace — from slip 65 the day's games lock
    as TWO slips under the mechanical split, the split-era
    expected rate. Returns None when any input cannot be read;
    the pane then simply omits the card."""
    fresh = proving.get("fresh_games_available")
    ids = proving.get("fresh_game_ids") or []
    if not isinstance(fresh, (int, float)) or not ids \
            or fresh >= 1000:
        return None
    dates = {}
    for s in slips or []:
        num = s.get("number")
        raw = s.get("date")
        if num is None or not raw:
            continue
        try:
            dates[int(num)] = datetime.strptime(
                str(raw)[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
    per_day = {}
    try:
        want = set(ids)
        with open(os.path.join(BACKTEST, "ledger_games.csv"),
                  encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("game_id") not in want:
                    continue
                m = re.match(r"S(\d+)", row.get("slip") or "")
                if not m:
                    continue
                d = dates.get(int(m.group(1)))
                if d is not None:
                    per_day[d] = per_day.get(d, 0) + 1
    except OSError:
        return None
    if not per_day:
        return None
    anchor = max(per_day)
    window_start = anchor - timedelta(days=13)
    trailing = sum(c for d, c in per_day.items() if d >= window_start)
    if trailing <= 0:
        return None
    trailing_rate = trailing / 14.0
    forward_rate = trailing_rate * 2.0
    remaining = 1000 - int(fresh)
    today = datetime.now(tz=timezone.utc) \
        .astimezone(EDMONTON).date()
    late = today + timedelta(days=-(-remaining * 14 // trailing))
    early = today + timedelta(days=-(-remaining * 14 // (2 * trailing)))
    line = ("1,000-game verdict: about %s to %s at the current pace"
            % (_eh_fmt_date(early), _eh_fmt_date(late)))
    method = (
        "Counted honestly, as a range — never one date pretending "
        "to be exact. The last 14 days of graded slips added %d new "
        "games, about %d a day, and %d games are still to go. From "
        "tonight the day's games lock as two slips instead of one, "
        "so the early end of the range runs at double pace, about "
        "%d a day; the late end keeps today's pace. The verdict "
        "lands the day the counter reaches 1,000 — the dates move "
        "as the pace moves."
        % (trailing, round(trailing_rate), remaining,
           round(forward_rate)))
    return {"fresh": int(fresh),
            "target": 1000,
            "remaining": remaining,
            "trailing_games_14d": trailing,
            "trailing_per_day": round(trailing_rate, 1),
            "forward_per_day": round(forward_rate, 1),
            "date_early": early.isoformat(),
            "date_late": late.isoformat(),
            "line": line,
            "method": method}


def parse_edge_hunt(proving, slips=None):
    """LOOK-30: the edge-discovery block. Returns None when the
    proving board itself is missing (the pane then stays empty —
    no board, no hunt numbers worth printing)."""
    if not proving:
        return None
    fresh = proving.get("fresh_games_available")
    if not isinstance(fresh, (int, float)):
        return None
    prov = os.path.join("data_core", "proving")
    registry = _eh_load_json(os.path.join(prov, "candidates.json")) or {}
    cand_rows = registry.get("candidates") or []
    registered = len(cand_rows)
    rehearsal_passed = 0
    for row in cand_rows:
        rec = row.get("rehearsal")
        if isinstance(rec, dict) and rec.get("verdict") == "PASS":
            rehearsal_passed += 1
    who = _eh_load_json(os.path.join(prov, "who_pays.json")) or {}
    who_rows = who.get("candidates") or []
    if who_rows:
        payer_named = sum(1 for r in who_rows if r.get("payer_named"))
    else:
        payer_named = who.get("named_count") or 0
    report = _eh_load_json(os.path.join(prov,
                                         "walk_forward_report.json")) \
        or {}
    runs = report.get("runs") or []
    tested_families = set()
    passed_families = set()
    for r in runs:
        fam = r.get("family") or r.get("candidate_id")
        if not fam:
            continue
        tested_families.add(fam)
        if r.get("verdict") == "BLIND-PASS":
            passed_families.add(fam)
    verdicts = []
    for r in sorted(runs, key=lambda x: str(x.get("run_at") or ""),
                    reverse=True):
        priced = r.get("priced")
        verdict = r.get("verdict") or ""
        if verdict == "BLIND-PASS":
            plain = "Passed the blind test"
        elif verdict == "BLIND-FAIL":
            plain = ("Too few bets to judge — counted as a fail"
                     if isinstance(priced, (int, float)) and priced < 30
                     else "Failed the blind test")
        elif verdict == "UNSCORABLE":
            plain = "Could not be scored"
        else:
            plain = verdict.replace("-", " ").title()
        verdicts.append({
            "candidate_id": r.get("candidate_id"),
            "family": r.get("family"),
            "name": _eh_plain_name(r.get("candidate_id"),
                                   r.get("family")),
            "chapter": r.get("test_segment"),
            "priced": priced,
            "won": r.get("W"),
            "lost": r.get("L"),
            "per_100": r.get("roi_pct"),
            "verdict": verdict,
            "verdict_plain": plain,
            "run_at": r.get("run_at"),
        })
        if len(verdicts) >= 12:
            break
    ledger = _eh_load_json(os.path.join(
        prov, "walk_forward_spend_ledger.json")) or {}
    entries = ledger.get("entries") or []
    segments = (report.get("segmentation") or {}).get("segments") or []
    chapters_total = sum(1 for s in segments
                         if str(s.get("segment_id") or "")
                         .startswith("CH-"))
    used = {e.get("segment_id") for e in entries
            if str(e.get("segment_id") or "").startswith("CH-")}
    block = {
        "fresh_games": fresh,
        "fresh_targets": [400, 1000],
        "funnel": [
            {"stage": "registered", "label": "Ideas registered",
             "count": registered},
            {"stage": "payer_named",
             "label": "Payer named — who pays is written down",
             "count": payer_named},
            {"stage": "rehearsal_passed",
             "label": "Passed the rehearsal screen",
             "count": rehearsal_passed},
            {"stage": "blind_tested",
             "label": "Blind-tested on games they had never seen",
             "count": len(tested_families)},
            {"stage": "blind_passed", "label": "Passed the blind test",
             "count": len(passed_families)},
        ],
        "chapters": {
            "spends": len(entries),
            "total": chapters_total,
            "used": len(used),
            "left": max(0, chapters_total - len(used)),
        },
        "verdicts": verdicts,
    }
    seed = _eh_load_json(os.path.join(prov,
                                      "edge_programme_status.json"))
    if isinstance(seed, dict) and seed.get("fronts"):
        block["fronts"] = seed["fronts"]
        block["fronts_updated_at"] = seed.get("updated_at")
    coverage = _eh_coverage(proving)
    if coverage is not None:
        block["coverage"] = coverage
    verdict_date = _eh_verdict_date(proving, slips)
    if verdict_date is not None:
        block["verdict_date"] = verdict_date
    return block


# --------------------------------------------------------------------------

def build_fastlane_crowning():
    """Plain-English fast-lane crowning note (wave T1 item 4,
    2026-12-19), read from the graduation fast-lane's own output
    (data_core/proving/graduation_fastlane.json, written by
    graduation_fastlane.py --write and re-read weekly by the
    improvement loop). One sentence per candidate whose verdict
    is CLEARS THE BAR, carrying the fast-lane's own numbers —
    and, from the filed records, its red-team verdict
    (grower_ranking.json) and its rule-27 payer status
    (who_pays.json), so the sentence can never read as more
    than the fast-lane said. No clearer on file: the sentence
    says so. Missing/unparseable sources degrade to a plain
    'not read' sentence, never a crash."""
    base = os.path.join(BACKTEST, "data_core", "proving")
    try:
        with open(os.path.join(base, "graduation_fastlane.json"),
                  encoding="utf-8") as fh:
            lane = json.load(fh)
    except (OSError, ValueError):
        return ("The graduation fast-lane has not been read yet "
                "— no crowning note on file.")
    redteam = {}
    try:
        with open(os.path.join(base, "grower_ranking.json"),
                  encoding="utf-8") as fh:
            gr = json.load(fh)
        for m in gr.get("all_metrics") or []:
            redteam[m.get("id")] = m.get("redteam_verdict")
    except (OSError, ValueError):
        pass
    payers = {}
    try:
        with open(os.path.join(base, "who_pays.json"),
                  encoding="utf-8") as fh:
            wp = json.load(fh)
        for c in wp.get("candidates") or []:
            payers[c.get("id")] = c
    except (OSError, ValueError):
        pass
    clearers = [r for r in lane.get("reads") or []
                if r.get("verdict") == "CLEARS THE BAR"]
    read_day = (lane.get("generated_at") or "")[:10]
    if not clearers:
        return (f"No candidate clears the graduation fast-lane "
                f"bar yet (last read {read_day}).")
    out = []
    for r in clearers:
        s = (f"{r.get('name')} clears the graduation fast-lane "
             f"bar as written ({r.get('priced')} priced, real "
             f"score {r.get('real_roi_pct')}%, careful score "
             f"{r.get('careful_roi_pct')}%, halves "
             f"{r.get('half1_roi_pct')}% to "
             f"{r.get('half2_roi_pct')}%, corroboration "
             f"{round((r.get('corroboration_share') or 0) * 100, 2)}% "
             f"from {r.get('corroboration_from')}) — fast-lane "
             f"read {read_day}.")
        caveats = []
        rt = redteam.get(r.get("id"))
        if rt and rt != "CLEAN":
            caveats.append(f"the red team has it {rt}")
        wp = payers.get(r.get("id")) or {}
        if wp and not wp.get("payer_named"):
            caveats.append(
                f"its payer is unnamed under rule 27 (payer "
                f"filing item {wp.get('filing_item')}), so its "
                f"counting stays blocked")
        if caveats:
            s += (" Honest caveats, unchanged: " + "; ".join(caveats)
                  + " — a fast-lane clearance, not a crown and "
                    "not proof.")
        out.append(s)
    return " ".join(out)


def main():
    out_path = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else OUT_DEFAULT
    kings = parse_kings()
    challengers = parse_autopsy_challengers()
    trackers, jsons = discover_slips()
    # the slip-JSON consumers below read the SLIP_JSONS global directly;
    # refresh it in place so discovered lock files reach them all.
    SLIP_JSONS.clear()
    SLIP_JSONS.update(jsons)
    slips = [parse_slip(n, rel) for n, rel in sorted(trackers.items())]
    contexts = {n: slip_context(n, rel) for n, rel in trackers.items()}
    overlays = build_live_overlays(slips, contexts)
    clv_captures = load_clv_captures()
    clv_by_game = {}
    newest = max(trackers) if trackers else None
    for slip in slips:
        ctx = contexts[slip["number"]]
        slip["date"] = ctx["date"]
        total = slip.get("games")
        # graded for display = the tracker grade plus the validation
        # record's outcomes for games the tracker never carried
        # (item 179); the bankroll's settlement count is computed
        # separately, off the tracker grade alone, in build_bankroll.
        graded_ids = (set(ctx["graded"]) | set(ctx["record"])) \
            & (set(ctx["games_table"]) | set(ctx["json_games"]))
        ended = total if (slip.get("status") == "GRADED" and total is not None) \
            else len(graded_ids)
        slip["games_status"] = {"games_total": total, "games_ended": ended}
        # per-game list for the slip accordions + the Record Book: id,
        # fixture, tip time, league, sport, card pick + its frozen price,
        # and — only where the tracker grades the game — the winner, the
        # final score and the card pick's outcome. Ungraded games carry
        # outcome None (the site shows AWAITING); nothing is invented.
        glist = []
        all_gids = sorted(set(ctx["games_table"]) | set(ctx["json_games"]))
        for gid in all_gids:
            g = ctx["games_table"].get(gid, {})
            tip = ctx["tips"].get(gid)
            rec = ctx["record"].get(gid) or {}
            winner = ctx["graded"].get(gid) or rec.get("winner")
            jg = ctx["json_games"].get(gid, {})
            pick = jg.get("pick") or g.get("pick")
            outcome = None
            if winner and pick:
                won = pick_won(pick, winner)
                if won is not None:
                    outcome = "WON" if won else "LOST"
            glist.append({
                "game_id": gid,
                "game": g.get("game") or jg.get("game"),
                "time": g.get("time") or jg.get("time"),
                "tip_at": edmonton_iso(tip) if tip else None,
                "status": "ENDED" if winner else "PENDING",
                "winner": winner,
                "final_score": ctx["scores"].get(gid) or rec.get("score"),
                # the graded score split (home/away names + points)
                # from the validation record, for the page's Final
                # lines on games the live overlay never saw; None
                # wherever the record carries no score.
                "graded_score": rec.get("graded_score"),
                "bet_call": g.get("bet_call"),
                "league": jg.get("league") or g.get("league"),
                "sport": jg.get("sport"),
                "pick": pick,
                "price": jg.get("price"),
                "outcome": outcome,
                "live": overlays.get(slip["number"], {}).get(gid),
                **_display_fields(overlays.get(slip["number"], {}).get(gid)),
                # frozen detail rides only on ungraded slips — that is
                # where the ticket detail panels live; graded games keep
                # their official record and stay lean.
                "detail": ctx["detail"].get(gid)
                if slip.get("status") != "GRADED" else None,
            })
        # CLV watcher captures ride on the game rows they belong to —
        # additive only, and only where a real CAPTURED receipt exists.
        for g in glist:
            caps = clv_captures.get((slip["number"], g["game_id"]))
            if caps:
                det = ctx["detail"].get(g["game_id"]) or {}
                g["clv"] = clv_block(caps, g.get("pick"), g.get("price"),
                                     det.get("home"), det.get("away"))
                clv_by_game[(slip["number"], g["game_id"])] = g["clv"]
        # Round-9 (display only): each game row's own pick gets its
        # live standing on the current score, and the frozen
        # halftime capture rides the row where one exists.
        ht_map = halftime_captures()
        for g in glist:
            det = ctx["detail"].get(g["game_id"]) or {}
            jg = ctx["json_games"].get(g["game_id"], {})
            # LOOK-27 (display only): every finished game row carries
            # its pick's verdict read off the displayed final score,
            # so the game cards can show WON / LOST before the grade
            # lands; None wherever the score cannot settle the pick.
            g["display_verdict"] = _display_verdict(g)
            g["live_standing"] = live_standing_for(
                g.get("pick"), jg.get("home") or det.get("home"),
                jg.get("away") or det.get("away"), g.get("live"))
            ht = ht_map.get((slip["number"], g["game_id"]))
            if ht:
                g["halftime"] = ht
        slip["games_list"] = glist
        if total is None and glist:
            total = len(glist)
            slip["games_status"] = {"games_total": total, "games_ended": ended}
        # DISPLAY-ONLY progress from the live overlay: how many games the
        # ESPN feed already shows final / in play. games_ended above stays
        # the graded count — the overlay never settles anything.
        slip["games_status"]["games_live_final"] = sum(
            1 for g in glist if (g.get("live") or {}).get("state") == "final")
        slip["games_status"]["games_live_in"] = sum(
            1 for g in glist if (g.get("live") or {}).get("state") == "in")
        if True:
            # the ranked top-3 calls PER SLIP: grand pick, confidence,
            # underdog desk — parsed from each slip's own tracker bet
            # layer, never hardcoded. Every slip gets its own board.
            top3 = []
            for rank, kind in enumerate(["GRAND PICK", "CONFIDENCE", "UNDERDOG DESK"], 1):
                b = ctx["bet_layer"].get(kind)
                if not b:
                    continue
                gid = b.get("game_id")
                top3.append({"rank": rank, "kind": kind, "game_id": gid,
                             "game": ctx["games_table"].get(gid, {}).get("game")
                             or ctx["json_games"].get(gid, {}).get("game"),
                             "pick": b["selection"], "stake_m": b["stake_m"],
                             "price": b["price"], "paper": kind == "UNDERDOG DESK"})
            if top3:
                slip["top3"] = top3
            # the slip's full CHOICES board: the grand pick, EVERY
            # confidence fire and the desk pick, in call order — the
            # site renders one slim row per choice from this list (the
            # Top 3 stays as the ranked headline trio).
            raw_choices = []
            grand = ctx["bet_layer"].get("GRAND PICK")
            if grand:
                raw_choices.append(("GRAND PICK", None, grand))
            cfires = ctx["confidence_fires"] or (
                [ctx["bet_layer"]["CONFIDENCE"]]
                if ctx["bet_layer"].get("CONFIDENCE") else [])
            for i, f in enumerate(cfires):
                raw_choices.append(("CONFIDENCE", i + 1, f))
            desk = ctx["bet_layer"].get("UNDERDOG DESK")
            if desk:
                raw_choices.append(("UNDERDOG DESK", None, desk))
            built = []
            for rank, (kind, fire, b) in enumerate(raw_choices, 1):
                gid = b.get("game_id")
                built.append({
                    "rank": rank, "kind": kind, "fire": fire,
                    "game_id": gid,
                    "game": ctx["games_table"].get(gid, {}).get("game")
                            or ctx["json_games"].get(gid, {}).get("game"),
                    "pick": b["selection"], "stake_m": b["stake_m"],
                    "price": b["price"], "paper": kind == "UNDERDOG DESK"})
            if built:
                slip["choices"] = built
    bets = build_bets(slips, contexts)
    # Display-only live overlay on the flat bet rows too (the page's flow
    # strip and Vault tab read bets directly): same discipline as
    # everywhere — additive fields only, settlement fields untouched.
    for row in bets:
        lv = overlays.get(row["slip"], {}).get(row["game_id"])
        row["live"] = lv
        row.update(_display_fields(lv))
    # Live state for the Top-3 hero cards (the Top 3 ARE the live board):
    # each top-3 entry joins its called bet row (same slip/game/kind) for
    # status / result / pnl / final score / tip time, and the user's own bet
    # on the same game + pick rides along as a marker. Nothing is invented —
    # a field with no source row stays None.
    called_by = {(b["slip"], b["game_id"], b["kind"]): b for b in bets
                 if b["kind"] != "USER BET"}
    user_by_game = {}
    for b in bets:
        if b["kind"] == "USER BET":
            user_by_game.setdefault((b["slip"], b["game_id"]), []).append(b)

    def join_live(slip, t):
        ctx = contexts[slip["number"]]
        row = called_by.get((slip["number"], t["game_id"], t["kind"]))
        for field in ("status", "result", "pnl_m", "final_score", "tip_at"):
            t[field] = row[field] if row else None
        t["live"] = overlays.get(slip["number"], {}).get(t["game_id"])
        t.update(_display_fields(t["live"]))
        det = ctx["detail"].get(t["game_id"]) or {}
        jg = ctx["json_games"].get(t["game_id"]) or {}
        t["live_standing"] = live_standing_for(
            t.get("pick"), jg.get("home") or det.get("home"),
            jg.get("away") or det.get("away"), t["live"])
        t["reason"] = det.get("bet_call") \
            if slip.get("status") != "GRADED" else None
        t["user_bet"] = False
        t["user_stake_m"] = None
        t["user_price"] = None
        for ub in user_by_game.get((slip["number"], t["game_id"]), []):
            if ub["pick"] == t["pick"]:
                t["user_bet"] = True
                t["user_stake_m"] = ub["stake_m"]
                t["user_price"] = ub["price"]
                break

    for slip in slips:
        for t in slip.get("top3") or []:
            join_live(slip, t)
        for t in slip.get("choices") or []:
            join_live(slip, t)
    stakehunter = parse_stakehunter()
    activity = parse_activity()
    proving = _annotate_board_legs(parse_proving_board())
    prev = _previous_status()
    # Wave 1 item 3 (§5 rule 21): the bust set for the vote gates,
    # read off the proving board itself (the same source
    # parse_king_bust uses below) — bust courts never vote in the
    # hero agreement counts or the slate-risk alarm. A missing board
    # yields an empty set: no filter, old behaviour, nothing invented.
    _kb_early = parse_king_bust(proving)
    bust_courts = {k["court"] for k in (_kb_early or {}).get("kings")
                   or [] if k.get("bust")} if _kb_early else set()
    # research: carried forward unchanged from the previous published
    # status while — and only while — its programme source (the source
    # path the section itself declares) is missing. Integrity is built
    # natively first (see below); its carry-forward is a fallback for
    # while the auditor's log is missing.
    integrity_src = (prev.get("integrity") or {}).get("source") \
        if prev else None
    research_src = ((prev.get("research") or {}).get("exam") or {}).get(
        "source") if prev else None
    research = _carry_forward(prev, "research",
                               [research_src or
                                "exam_set/exam_results_2026-11-21.json"])
    # integrity: built natively by parse_integrity() whenever the
    # auditor's log exists; the double-gated carry-forward below is
    # only the fallback while that source is missing (or unparseable —
    # the carry's own gate stops it the moment the source exists, so a
    # parse failure omits the section rather than reviving the frozen
    # block).
    integrity = parse_integrity()
    if integrity is None:
        integrity = _carry_forward(prev, "integrity",
                                    [integrity_src or
                                     "data_core/integrity_auditor_log.md"])
    # forward: the SAME double gate as research/integrity above. The
    # frozen block declares its source as forward_leaderboard.json
    # (at the BACKTEST root, where the programme's own board tooling
    # reads/writes it). While — and only while — that source is absent,
    # the previous published block is copied through unchanged: it
    # keeps its own board definition and timestamps, and no freshness
    # is claimed for it. As soon as the source reappears the carry
    # stops and parse_forward() owns the section again.
    forward_src = (prev.get("forward") or {}).get("source") \
        if prev else None
    forward = _carry_forward(prev, "forward",
                             [forward_src or "forward_leaderboard.json"])
    if forward is None:
        forward = parse_forward()
    status = {
        "generated_at": edmonton_iso(datetime.now(tz=timezone.utc)),
        "kings": kings,
        "agents": parse_agents(kings, challengers, stakehunter),
        "stakehunter": stakehunter,
        "activity": activity,
        "events": build_events(
            activity, clv_by_game, {s["number"]: s for s in slips}),
        "sports": parse_sports_summary(),
        "slips": slips,
        "bets": bets,
        "bankroll": build_bankroll(slips, contexts),
        "forward": forward,
        "vault": {"count": vault_count(), "next_opening": NEXT_VAULT_OPENING},
        "autopsy_challengers": challengers,
        "hero": build_hero(slips, contexts, bust_courts),
    }
    if proving is not None:
        status["proving"] = proving
    follow_along = parse_follow_along(proving, status["hero"])
    if follow_along is not None:
        status["follow_along"] = follow_along
    proven_leader = parse_proven_leader(proving)
    if proven_leader is not None:
        status["proven_leader"] = proven_leader
    # Item 432 (owner directive 2026-12-20): the top performer the
    # site's graphs and charts display — additive only; no other
    # block reads it and no gate-checked field changes.
    top_performer = parse_top_performer(proving)
    if top_performer is not None:
        status["top_performer"] = top_performer
    # Item 465 (owner ask 2026-12-22): the Proving Lane tournament
    # ladder — additive only; no other block reads it and no
    # gate-checked field changes.
    proving_lane = parse_proving_lane()
    if proving_lane is not None:
        status["proving_lane"] = proving_lane
    # Item 471 (owner ask 2026-12-22): the Picker Contracts signing
    # class — additive only; no other block reads it and no
    # gate-checked field changes.
    picker_contracts = parse_picker_contracts()
    if picker_contracts is not None:
        status["picker_contracts"] = picker_contracts
    lead_card = parse_lead_card(status["hero"], slips)
    if lead_card is not None:
        status["lead_card"] = lead_card
    follow_list = parse_follow_list(proving, status["hero"], slips,
                                    status["bankroll"])
    if follow_list is not None:
        status["follow_list"] = follow_list
        status["follow_list_text"] = build_follow_list_text(
            follow_list, lead_card)
    strategy_history = parse_strategy_history(proving)
    if strategy_history is not None:
        status["strategy_history"] = strategy_history
    desk_process = parse_desk_process(proving, slips)
    if desk_process is not None:
        status["desk_process"] = desk_process
    lane3 = parse_lane3_studies()
    if lane3 is not None:
        status["lane3_studies"] = lane3
    judging = parse_judging_instruments(proving, desk_process, lane3)
    if judging is not None:
        status["judging"] = judging
    who_pays = parse_who_pays()
    if who_pays is not None:
        status["who_pays"] = who_pays
    scorecard = build_scorecard(slips, contexts, proving,
                                status["bankroll"])
    if scorecard is not None:
        status["scorecard"] = scorecard
    # LOOK-29: the real-money reverse-Vanguard stream — additive
    # only; always emitted (its state field carries not_started /
    # armed / live), and no other block reads it.
    status["reverse_vanguard"] = parse_reverse_vanguard(slips, proving)
    # LOOK-30: the edge-hunt block — additive only, no other block
    # reads it; absent when the proving board itself is missing.
    edge_hunt = parse_edge_hunt(proving, slips)
    if edge_hunt is not None:
        status["edge_hunt"] = edge_hunt
    status["feed_health"] = parse_feed_health()
    # Graduation fast-lane crowning note (wave T1 item 4,
    # 2026-12-19): additive only, no other block reads it. The
    # plain-English sentence the site prints the day a candidate
    # clears the fast-lane's FULL bar — carrying the fast-lane's
    # own verdict AND the honest caveats (red-team verdict and
    # rule-27 payer status from the filed records), so a
    # clearance is never printed as a crown.
    status["fastlane_crowning"] = build_fastlane_crowning()
    # Pivot machinery (activated 2026-12-18, CONTINUITY item
    # 372): the followed-sources scoreboard — additive only, no
    # other block reads it; always emitted (an empty lane
    # prints its honest zeros).
    status["followed_sources"] = build_followed_sources()
    strategy_meta = parse_strategy_meta()
    if strategy_meta is not None:
        status["strategy_meta"] = strategy_meta
    strategy_scopes = parse_strategy_scopes()
    if strategy_scopes is not None:
        status["strategy_scopes"] = strategy_scopes
    king_bust = parse_king_bust(proving)
    if king_bust is not None:
        status["king_bust"] = king_bust
        # Annotate the kings cards with the same bust state, by
        # court, so every surface tells the same story.
        bust_by_court = {k["court"]: k for k in king_bust["kings"]}
        for k in status["kings"]:
            kb = bust_by_court.get(k.get("court"))
            if kb is not None:
                k["bust"] = kb["bust"]
                k["bust_frozen_balance_usd"] = kb[
                    "frozen_balance_usd"]
                k["bust_date"] = kb["bust_date"]
    graveyard = parse_graveyard()
    if graveyard is not None:
        status["graveyard"] = graveyard
    slate_risk = parse_slate_risk(slips, status["hero"], bust_courts)
    if slate_risk is not None:
        status["slate_risk"] = slate_risk
    circuit_breaker = parse_circuit_breaker(forward, proving)
    if circuit_breaker is not None:
        status["circuit_breaker"] = circuit_breaker
    self_check = parse_self_check(proving, status["sports"])
    if self_check is not None:
        status["self_check"] = self_check
    corrections = parse_corrections()
    if corrections is not None:
        status["corrections"] = corrections
    player_watch = parse_player_watch(status["hero"])
    if player_watch is not None:
        status["player_watch"] = player_watch
    status["system_health"] = parse_system_health(proving, out_path)
    # Round-9 (display only): the live standing of every open
    # bankroll bet, computed from the exported game rows' live
    # reads — the war room renders it beside each of today's bets.
    _games_by_key = {}
    for _s in status["slips"]:
        for _g in _s.get("games_list") or []:
            _games_by_key[(_s["number"], _g.get("game_id"))] = _g
    for _p in status["bankroll"].get("pending") or []:
        _g = _games_by_key.get((_p.get("slip"), _p.get("game_id"))) \
            or {}
        _det = _g.get("detail") or {}
        _p["live_standing"] = live_standing_for(
            _p.get("pick"), _det.get("home"), _det.get("away"),
            _g.get("live"))
    if research is not None:
        status["research"] = research
    if integrity is not None:
        status["integrity"] = integrity
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(status, fh, indent=2, ensure_ascii=False)
    live = [k for k in kings if k]
    print(f"status.json written: {len(live)}/5 kings, "
          f"{len(status['activity'])} activity events, "
          f"{len(status['slips'])} slips, vault {status['vault']['count']}, "
          f"{len(challengers)} autopsy challengers, "
          f"{len(bets)} bet rows, bankroll balance "
          f"{status['bankroll']['balance_m']}m (settled "
          f"{status['bankroll']['settled_pnl_m']}m, pending "
          f"{status['bankroll']['pending_m']}m) -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
