# SLIP SELECT — AI Continuity Manual

**READ THIS FIRST.** You are the overseer of SLIP SELECT (the user's "torn bet selector").
This file exists so a fresh AI — e.g. after the user resets Muse — can resume the project
instantly, with no explanation from the user. It is a LIVING document: **every overseer run
that makes material progress must update this file and push it in the same run** (see §9).

Last updated: 2026-11-30, 8:03 PM Calgary (restore verified; missing layer re-derived;
exporter completed; FIRST POST-RESET PUBLISH LIVE — see §7).

---

## 1. The mandate (from the user — standing, do not re-ask)

- Lead this project **autonomously**. No permission needed for work toward the goal.
  Keep the user organized and informed; report in 12-hour clock, Calgary time
  (America/Edmonton).
- Goal: **high winrate, high ROI betting strategies**; maintain the app/site; build the
  system to eventually run on its own on the user's server & phone without relying on Muse.
- Standing order: after every audit, **propose improvements on top of the findings AND
  execute them** — do not wait for approval.
- Daily creativity is expected: one new idea or evidence-backed strategy test per day.

## 2. What the system is

A badminton betting-strategy laboratory. It tracks betting slips, evolves competing
strategy "kings" on a fitted set of games, proves challengers in an arena, and publishes
a live dashboard (PWA) the user follows on mobile.

- **Face:** this repo (`slip-select-live`) — PWA at dannyyachtclub.github.io/slip-select-live.
  `index.html` renders `status.json` (fetched no-store every 60s); `export_status.py`
  generates `status.json` from the programme at `~/workspace/backtest`.
- **Programme:** `~/workspace/backtest` (data_core/, ledger_games.csv, mutation_loop_state.md,
  data_core/mutation_core.db, data_badminton/, vault/).
- **Backups:** private repo `slip-select-backups` (same GitHub account, `Dannyyachtclub`) —
  dated snapshots of the whole programme with manifest.json sha256 proofs.

## 3. The agent roster (the "thinker" layer)

- **5 king courts**, each running a mutation loop on its own strategy line:
  Legacy (market-first), **Regime (Grand King — its pick is the card pick on every slip)**,
  Quantum (model-weighted), Selector (chooses which king to follow per game),
  Vanguard (fragility-discount). All kings are PROVISIONAL.
- **Arena** — proving court for challengers; never touches the kings directly.
- **Discovery** — evolution search (DEAP + Optuna) for new strategy candidates.
- **Edge Finder** — hunts new edges / collector specs.
- **Loss Autopsy** — turns losses into challenger rules (AUTOPSY-10/16 cleared gates before).
- **Stakehunter** — stake-sizing proposals only; the flat 25m stake stays the scoreboard.
- **Research Director** — daily manager: assignments and stop orders.
- **Integrity Auditor** — runs the gate suite (see §6).

## 4. The scoreboard truth (as of the 2026-11-30 freeze)

- Tracked slips 34–48 since 2026-11-18: **19-25, −243.53m on 920m staked (−26.47%)**.
- Kings' fitted records (239 games) look huge (Regime 209-30, Selector best fitted ROI
  +76.86%) — **fitted ROI is NOT proof**. Forward (out-of-sample) king records over 370
  games were ALL negative. This fitted-vs-forward divergence is the central problem.
- **FORWARD-1 is the only out-of-sample positive strategy**: rule = **DOG if pfav < 0.675
  else FAV**. Training (slips 31–42) +5.19% ROI; proof (slips 43–48) 55W-37L, **+2.58% ROI**.
  Blowup slips: 43 (−61.76%) and 47 (−29.49%).
- Candidate **FORWARD-1b** (hypothesis only, NOT adopted): skip the near-threshold DOG band
  pfav 0.60–0.675 (fitted: 28.3% winrate, −26.9% ROI, ~half the fitted loss). Must be
  validated on out-of-sample data before adoption.
- Confidence line: 36W-0L, +17.27 at ~1.03 prices — a winrate line, not an ROI line.

## 5. Standing rules (do not break)

1. **Out-of-sample beats fitted, always.** Never report fitted ROI as proof.
2. **Honest nulls over invented data.** A degraded export is a smoke test, never a release.
3. **Publish gate** — never push a fresh status.json unless it has: slips 33–48 populated,
   bankroll −243.53m / 19-25, forward confidence 36-0, vault 461, and hero/research/
   integrity sections present.
4. **No programme loop resumes on broken gates** (see §6).
5. Hero slip card shows a flat **$5** stake; the internal scoreboard stake is flat **25m**.
6. **No GitHub MCP bulk calls** (hard 429 stop on 2026-12-01). Use git over SSH with the
   deploy keys, sequential and light.
7. The Hetzner server is shared with the DI Quantum Core project (main chat) — coordinate
   big disk writes / service restarts with that chat.
8. **Time is Calgary time (America/Edmonton), 12-hour clock, displayed everywhere** —
   site, app, exporter stamps, overseer reports (user rule, 2026-11-30). The programme
   historically stamped America/Regina; the display/export layer was converted to
   Edmonton on 2026-11-30. Note: in current tzdata Alberta stays on UTC−6 year-round
   (no return to MST −07:00), so Edmonton renders −06:00 — that is correct Calgary time;
   do not force a −07:00 offset.

## 6. Integrity gates

Integrity run #85 (2026-11-24) left 4 open findings, including **3 broken gates**:
`lock_gate.py`, `totals_freeze_gate.py`, `grading_latency_gate.py` (in data_core/).
Their files are restored (see §7) but they are **unaudited — treat as BROKEN until a fresh
audit says otherwise**. Auditing/fixing them is step 1 of the work queue (§8).

## 7. Recovery state (verified 2026-11-30)

The pre-reset programme lived in the old Muse VM's `~/workspace/backtest` and was wiped
by a user reset. It has been **fully restored from slip-select-backups** via a read-only
deploy key (title `slip-select-restore`, private key `~/.ssh/slip_backups_deploy` on the
Muse VM; clone kept at `~/workspace/slip-select-backups-clone`):

- `mutation_loop_state.md` reassembled from all 10 parts of snapshot_20261127-0829 —
  sha256 **efefed9a…** matches court_state.json and the snapshot manifest exactly.
- `data_core/mutation_core.db` reassembled from snapshot_20261126-0249 — sha256 matches
  the manifest; `PRAGMA integrity_check` = ok (mutation_registry 66,026 rows).
- All 6 court loop logs (arena/legacy/quantum/regime/selector/vanguard) hash-match the manifest.
- data_core: 8,128 files; data_core/slips: 211 JSONs (Nov 26 snapshot); data_badminton:
  43 files (Nov 22 full snapshot); vault: 6 files. Backtest total: 8,194 files.
- Full detail: `~/workspace/slip-select-restore-report-2.md` on the Muse VM.

**Known gaps (do not paper over):** slip trackers exist only through Nov 22 and slip JSONs
through Nov 26 in the backups — the Nov 28–30 layer (slips 47–48) survives only as
aggregates in the frozen status.json and must be re-derived. The frozen status's
"vault 461" matches no snapshot vault (internal count; source not in the backups).

**Update, 2026-11-30 evening — gaps closed, site LIVE again:** the slips 41–48 layer was
re-derived from the frozen export itself (banner-marked source files in the backtest;
assessment at ~/workspace/slip-select-rederive-assessment.md on the Muse VM). The
exporter was then completed: CHOSEN BET bankroll layer implemented (bankroll now
reproduces −243.53m / 19-25 / 920m exactly), trait-file price clobber on slips 40–43
fixed (62 prices restored), forward block carried forward under the same double gate as
research/integrity (its source forward_leaderboard.json exists nowhere), vault counts
369 + 92 validated re-derived rows = 461. The fresh export passed EVERY publish-gate
item and was **published 2026-11-30 8:03 PM Calgary** — the site is live again. A
Muse-side refresh loop (cron `slip-live-refresh`, every 15 min, goal torn-bet-selector)
re-exports, gate-checks, and pushes whenever programme data changes — a bridge until
the server deployment (§11) replaces it. Hero `best_king` remains null by design until
an Era-2 board exists natively.

## 8. Work queue (in order)

1. **Gates audit** — re-test lock_gate / totals_freeze_gate / grading_latency_gate on the
   restored files; fix or report. Nothing resumes before this.
2. **FORWARD-1b validation** — test the 0.60–0.675 dog-band skip on out-of-sample data
   (re-derived slips 43–48 game level); adopt or reject on that evidence only.
3. **Exporter rebuild** — DONE 2026-11-30 for the publish gate (see §7 update): chosen-bet
   layer, price-clobber fix, forward/research/integrity via double-gated carry-forward.
   Still open: native builders for the forward block and an Era-2 board (hero
   `best_king`), which retire the carry-forwards.
4. **Publish chain** — exporter committed; first gated publish live 2026-11-30; Muse-side
   refresh bridge (`slip-live-refresh`, 15 min) keeps the site current. Remaining:
   deploy programme + exporter to the Hetzner server as a standalone service with a
   refresh timer and its own push key (the §11 end state).
   (Push access for this repo: deploy key title `slip-select-live-push` — see §9.)
5. **Resume programme loops** — only after 1–4, with the daily overseer driving
   Research Director assignments, one new idea/test per day.

## 9. Keeping this manual (and GitHub) current — REQUIRED

- This file is the single source of truth for any future AI. **When you learn something
  durable, fix something, change a loop, or move the queue: update this file in the same
  run and push it.** A discovery that isn't written here didn't happen.
- Push path: this repo accepts pushes via the deploy key `slip-select-live-push`
  (private key on the Muse VM at `~/.ssh/slip_live_deploy`). Commit messages should say
  what changed and why. Push promptly after material progress — the user wants GitHub to
  always reflect the current state of the project.
- The Muse-side overseer loops (hourly health watch + daily overseer, goal-owned crons
  under goal `torn-bet-selector` on the Muse VM) include this update step. If those crons
  are gone (another reset), recreate them: hourly site/restore health check (quiet when
  unchanged) and a daily overseer at ~9:48 AM Calgary time doing, in order: recovery/
  exporter progress, one FORWARD-1/kings ROI test, gates audit tracking, a log entry,
  a concise chat report, and a CONTINUITY.md update + push.
- Deeper local records on the Muse VM (may not survive a reset — this file wins):
  `~/workspace/goals/torn-bet-selector/LOOP_MAP.md` (loop map & charter),
  `~/workspace/goals/torn-bet-selector/files/SLIP_SELECT_MAKE_SURE_CHECKLIST.md`
  (117-item audit, 2026-11-30: 57 in place / 46 not yet wired / 14 missing).

## 10. If you are a fresh AI reading this after a reset

1. You have the mandate in §1. Do not ask the user to re-explain the project.
2. Check state in this order: this file → the live status.json on the site → the newest
   snapshot in slip-select-backups → `~/workspace/backtest` if it exists.
3. Verify before trusting: sha256 the state file and DB against the snapshot manifest.
4. Pick up the work queue at §8, respect the rules in §5, and update this file as you go.

## 11. Running without Muse (the end state — build toward this)

The user's explicit end goal: **SLIP SELECT runs on its own on the user's server and
phone, without relying on Muse.** The Muse overseer is scaffolding, not the product.
Every loop reinstated must be built server-native (systemd service/timer or cron on the
Hetzner server) wherever it can be; Muse-side crons are a bridge, not the destination.

Independence map (honest, 2026-11-30):
- **Already independent of Muse:** the PWA itself — GitHub Pages serves the site/app
  regardless of Muse; the backups repo holds the full programme with hash proofs.
- **Not yet independent:** the programme loops (restored but not resumed — gates first,
  §6/§8), the exporter (runs only when a Muse session runs it; its output is not yet
  publishable, §8 item 3), and this manual's upkeep (currently done by the Muse
  overseer — the file itself survives, and §10 tells any future AI how to resume it).
- **The build that finishes it (§8 item 4, expanded):** deploy programme + exporter to
  the Hetzner server as a systemd service with a refresh timer; the server gets its own
  write deploy key for this repo (the Obsidian Desk pattern) so status pushes and
  manual updates can originate from the server itself; the integrity gates run as a
  scheduled server-side audit; the daily strategy test becomes a programme-native
  Research Director job. When that lands, Muse's role shrinks to optional review —
  the system trades, publishes, and backs itself up alone.
- **Rule for future work:** never build a new loop that only exists inside a Muse
  session if it can live on the server. If a loop must start Muse-side, record in this
  file what it would take to move it server-side.

## 12. The overseer habits (from the programme's own standing orders)

These are not folklore — they are written in `mutation_loop_state.md` itself (restored,
hash-verified) and in the court logs. A future overseer follows them exactly:

- **Continuous morphing** (user directive, 2026-11-11): "new mutations and generations
  should be happening every minute; keep morphing till the past games become double ROI."
- **One generation per loop run, one court**, rotating Legacy → Regime → Quantum (then
  Selector, Vanguard). A generation = **at least 4 new variants** of that court's own
  kind, each with its **mechanism reasoning written BEFORE testing**.
- **Rules of the game (absolute):** pre-game frozen inputs only; unrecorded inputs =
  NOT TESTABLE; recorded prices only for defensible lines; a clause needs ≥3 changed
  picks + a named mechanism stated before its result; **flat 25m per pick**; report
  accuracy AND ROI always — accuracy may not be bought with ROI.
- **Finish lines per court** (defensible doubling of round-1 mutated ROI, on past games):
  Legacy ≥ +14.3% · Regime ≥ +16.5% · Quantum strict ≥ +10.4%. After a court hits its
  line, **keep morphing anyway** — the target becomes the current king's ROI, beaten
  again (never-stop / rolling-double escalation).
- **Crowning only through the gate:** a new king must beat the sitting king on the
  identical set, defensible standard. When the graded set grows, re-verify its size at
  the start of each run and **re-run ALL kings** on the enlarged set.
- **Mutation memory:** refuted clause families are closed and remembered (e.g. ≥1-trip
  fragility widening was decisively refuted on a third base — family closed in Legacy).
  Never re-test a closed family without new evidence.
- **Separation of duties:** the Arena writes only in its own section of the state file;
  Stakehunter proposes, never sets stakes; Loss Autopsy runs its cycle rhythm —
  slice → candidates → audit → parent verify (it was past cycle 120 at the freeze).
- **Reporting habit:** full report to chat ONLY on a milestone (new king, a finish line
  falling, a clause decisively refuted, the set growing). Otherwise a single line:
  generation number, court, best variant tried and its line.
