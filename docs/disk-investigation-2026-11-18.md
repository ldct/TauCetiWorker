# Disk investigation — November 18, 2026, 01:25–01:29 UTC

Read-only investigation; no cleanup, Git maintenance, deployment, admission,
credential, or worker changes.

## Findings

Root is 40G, with approximately 34G used and 4.2G available (89%).
This improved from the 01:03 check-in's 3.0G available (93%) without intervention
from this investigation. The precise cause of that recovery was not captured.

Largest consumers (`du -x`, rounded binary units):

| Consumer | Allocated space |
| --- | ---: |
| Installed worker runtime | 17G |
| Lean v4.35.0-rc3 toolchain | 3.0G |
| `/tmp` | 3.0G |
| Dashboard data, logs, supervisors, backups | 2.2G |
| Shared Codex installation/cache | 1.4G |
| `/usr` | 4.2G |

The installed worker runtime is under
`~/.local/share/uv/tools/tauceti/lib/python3.12/site-packages/tauceti_worker/`,
not the 113M source checkout at `~/TauCetiWorker`.

Its main consumers are:

- `checkouts/`: 7.2G across seven regular worker checkouts and an old full-worker
  checkout. A sampled regular checkout contains 445M of source and 609M of Git
  data. These are not simply application binaries.
- `state/`: approximately 9.5G. File-level allocation accounting splits this into
  4.12 GiB of per-worker progress clones, 3.58 GiB of review caches/state, and
  2.67 GiB of other worker state (including isolated homes and package caches).
  These figures are approximate during concurrent work and may count hard links
  differently from a single `du` traversal.
- Worker logs: 233M.

Recent activity is consistent with increased multi-worker Git/cache use, not
only log growth. Files modified since 00:30 include hundreds of MiB in worker
03, 06, and 07 checkouts, multiple review Git caches, and progress clones.
New Git packs include 162M packs in workers 03 and 06 at 00:58/01:03 and a 321M
pack in worker 07 at 01:09. Modification-time accounting measures current file
size, **not net growth**; no before/after directory inventory exists to attribute
the entire earlier free-space drop. Live targets at the preceding check had
changed externally from one Claude reviewer to six Codex plus one Claude.

## Confirmed test leftovers

Ten `/tmp/queue-repair-task-*` trees occupy 2,788,483,072 bytes (2.60 GiB).
Nine have top-level modification dates of November 11; one November 17.
No matching queue-repair test process appeared in the process snapshot.
These predate the latest half-hour disk spike.

`tests/queue_repair_task.py` creates its module-level root with
`tempfile.mkdtemp(prefix="queue-repair-task-")`, creates substantial nested test
repositories, and ends with `unittest.main` without root-level cleanup.
This explains why repeated test runs leave these directories behind.
They are the clearest cleanup candidates, subject to checking open files and
references immediately before any authorized deletion.

## Other observations and next steps

- Dashboard data includes 688M of historical backups, 652M of logs, 604M of
  supervisor data, and 263M of run records.
- Memory is healthy: approximately 13Gi available.
- `lsof +L1` shows a deleted dashboard executable held open, only about 12M;
  it does not explain the pressure and does not warrant interrupting service.
- First cleanup candidate: the 2.60 GiB test leftovers, after authorization and
  final liveness checks. Fix test-root lifecycle separately to prevent recurrence.
- Review retention for old dashboard backups and obsolete worker state next.
  Do not delete live Git/review/progress caches indiscriminately; removing them
  may interrupt work or simply force expensive re-fetches.

No source behavior changed; this document records the investigation.

## Authorized cleanup — 01:32 UTC

The user authorized removing abandoned test directories and checking workers.
Removed exactly the ten previously inventoried `/tmp/queue-repair-task-*`
directories after checking `lsof` and process cwd/root/file-descriptor references.
Reclaimed 2,788,483,072 allocated bytes (2.60 GiB). Root availability rose from
4.2G to 6.8G, reducing utilization from 89% to 82%.

Before cleanup, selected worker logs showed exit 76 because only 4.1 GiB was
free; their disk guard requires 5.9 GiB free and automatically retries.
Both services were active, manager fault empty, GitHub budget unblocked.
No targets, admissions, guards, credentials, or active work changed.
Workers were left to resume on their existing retry deadlines (01:33–01:36),
without a restart or quota/disk-guard bypass.

### Post-cleanup verification — 01:35–01:36 UTC

Automatic retries resumed: review #43270 completed and published at 01:35:45
(run `20261118T013337.482246143-bc46121b`, engine exit 0).
At 01:35:52 three rounds were running, manager fault remained empty, and GitHub
budget was unblocked. The publication log confirmed a scoreboard and thread
posted with zero posting failures. Both services remained active.

However, this is not a durable disk-pressure resolution: resumed worker activity
grew runtime state from approximately 9.5G to 12G, and checkouts from 7.2G to
7.4G. By 01:36 available space had dropped to 4.9G, again below the 5.9 GiB
new-work threshold. Existing rounds remained active; future admissions may wait
again. No large temporary Git pack files were found in that snapshot.
Further authorized retention cleanup or additional disk capacity is needed for
sustained headroom. No additional live caches or historical backups were removed.

## Scheduled monitoring follow-up — 2026-11-18 02:02 UTC

Root disk usage has returned to 95% (2.2G available), below the previously
observed 5.9 GiB admission threshold. No cleanup or operational changes were
performed during this monitoring check. Additional authorized retention cleanup
or capacity is needed for sustained admissions.

The 02:01:08 state snapshot shows five running reviews and two slots waiting for
GitHub budget. Since the 01:31:13 snapshot, 27 review rounds completed and posted;
the latest was PR #43700 at 01:59:47. Services remain active with no manager fault.
GitHub personal core headroom is below reserve plus pending allocations; App
quota telemetry remains stale/incomplete. Progress planning again failed on the
invalid Source-PR citation for `f0bc86b0073f` at 01:45:53. These issues were reported,
not repaired, within the scheduled monitoring authorization.

## Cleanup options investigation — 02:03–02:05 UTC

User requested looking for cleanup opportunities. Investigation and the installed
collector's `tauceti cleanup --all-data-roots --dry-run` only; no files deleted,
timers installed, fleet changes, or running work interrupted.

Prioritized options (allocated sizes; concurrent work makes totals fluctuate):

1. Run the installed, lock-aware cleanup collector. Dry-run reported 45,376
   eligible paths, no errors, and four protected worker states. This count is
   **not a byte estimate**: output caps path samples at 100. Existing queued
   discarded recovery trees number 1,711 and occupy approximately 139 MiB.
   The hourly `tauceti-cleanup` timer/unit is absent. Installing it is a separate
   operational change requiring approval; the collector already exists in the
   deployed runtime, so running it does not require a code deployment.
2. Retire September 26 rollback archives under
   `~/.local/share/taucetiui/backups/`: 688 MiB across the old standalone Codex
   and installed-worker backups. This sacrifices those rollback artifacts;
   obtain approval and verify no open/reference use before deletion.
3. Apply a historical dashboard diagnostic retention policy. Logs older than
   seven days occupy approximately 565 MiB; supervisor metadata older than seven
   days occupies approximately 488 MiB. These are proposed candidates, not yet
   verified disposable: exclude active supervisors and preserve any required
   historical run/recovery records. Total dashboard logs/metadata are about
   1.2 GiB, spread across hundreds of thousands of files.
4. Investigate disabled worker slots 08/full-01: checkout allocation is roughly
   178/507 MiB respectively, plus 117/116 MiB of state. Do not remove entire
   states without checking retained paid work and recovery references; prefer
   the application's collector over manual deletion.

Largest ongoing consumers are not simple stale logs: approximately 7.7 GiB of
worker checkouts, 13 GiB of state, including about 4 GiB of isolated review caches
and 3.5 GiB of progress data. Current review scratch trees can each consume
~694 MiB transiently. Do not indiscriminately delete live caches, Git objects,
retained progress publications, or the Lean toolchain. Shared/hardlinked files
also mean independently measured directory sizes cannot always be added.

Root free space fluctuated between roughly 2 and 3 GiB during observation;
small log/archive cleanup alone is unlikely to provide durable >5.9 GiB
admission headroom. Five rounds remained active, manager fault empty; PR #39079
published at 02:04:12. Recommend an approved native cleanup pass first, then
explicit archive/diagnostic retention decisions, with capacity or a separate
cache-sharing/retention improvement if pressure returns.

## Scheduled follow-up — 02:34 UTC

Monitoring only; no cleanup or operational changes. Root has 3.8G available
(90% used), improved from 2.2G at the preceding check but still below the
previously observed 5.9 GiB automatic new-work threshold. No new disk refusals
in this interval: 36 reviews completed and published since the 02:01:08
snapshot, latest #41223 at 02:31:05. At 02:31:07 four Codex rounds were running
and three enabled slots waited for the shared GitHub budget. Services active,
no restarts or manager fault, memory ample. Personal GraphQL reserve currently
blocks new admissions; App quota observations remain stale/incomplete. Cleanup
and retention options above remain pending authorization; no guard bypassed.

## Scheduled follow-up — 03:04 UTC

Monitoring only. Root headroom improved to 4.3G (89% used), still below the
previously observed 5.9 GiB guard threshold; no new disk refusals this interval.
Since the 02:31:07 snapshot, 29 review rounds completed and published, 51
returned no-work (five also marked posted), and none failed. Latest completed
publication was #43720 at 02:59:11, confirmed in its API log. Two reviews were
running at 03:01:07; other slots showed ordinary claims/first-refusal and progress
cooldown. Services active, no restarts or manager fault; memory ample.
Personal GitHub routing currently unblocked, App quota telemetry still stale.
Retention/capacity, progress citation validation and rubric drift remain pending
investigation/authorization; no cleanup, deployment or operational changes made.

## Scheduled follow-up — 03:32 UTC

Monitoring only. Root 89% used, 4.5G free (previously 4.3G); durable retention
cleanup/capacity remains pending authorization. No new disk refusals: since
03:01:07, 15 review rounds completed/published, 53 returned no-work and none
failed. Latest #43723 publication confirmed at 03:30:02. Five rounds active at
03:30:24, two slots waiting for respected GitHub reserves; App quota telemetry
still stale/incomplete. A sampled long-running round repeatedly checks already
published work and reselects, rather than hanging in inference; investigate
selection churn if sustained. Services active, no restarts/faults, memory ample.
No cleanup, deployment, credential or operational changes made.

## User-authorized cleanup execution — 03:49–03:52 UTC

User approved the native cleanup and then all previously suggested cleanup
categories. No timer installation, fleet changes, code deployment, guard bypass,
service restart, credential change, or work interruption was performed.

- `tauceti cleanup --all-data-roots` completed with no errors: 45,380 eligible
  paths removed, three states protected, recovery discarded queue emptied.
  Recorded free space changed from 5,199,028,224 to 5,582,802,944 bytes; concurrent
  worker activity means this delta is not an exact reclaimed-byte total.
- Removed both explicitly inventoried September 26 rollback backup directories,
  after checking process cwd/root/fd/cmdline references and open file identities.
  Their files occupied 721,346,560 allocated bytes (688 MiB).
- Removed 249,748 historical supervisor/log files occupying 1,037,295,616
  allocated bytes (989 MiB). Eligible groups required a terminal supervisor
  result, files older than seven days, no open file descriptors, and no run ID
  in the current API snapshot. Existing supervisor lifetime locks were acquired
  nonblocking before removal. Run history under `runs/`, recent diagnostics,
  active supervisors and worker recovery/publication state were preserved.
- Checked disabled slots 08/full-01 under the native round lock, confirming no
  instance owner and idle API state. Used native source-preserving `evict_tree`
  rather than manual recursive deletion. Both checkouts were protected because
  additional Git refs require retention; full-01 also has untracked source.
  Its disposable `.lake` cache was removed. Both source checkouts and worker
  states remain intact; no safety decision was overridden.

Verification at 03:51:39 UTC: root 82% used, 7.1G available, above the observed
5.9 GiB admission threshold. Manager/dashboard active, manager fault empty,
three rounds active with fresh log updates. PR #43678 published at 03:50:20;
selected log confirms engine rc=0 and zero posting failures. GitHub admission
budget is still blocked independently of disk. Targets changed externally during
cleanup from six to three Codex reviewers plus one Claude reviewer; this cleanup
did not change targets or admissions (one excess slot finishing in draining
state, global draining false).

Detailed execution reports were saved in `/tmp/tauceti-cleanup-executed-20261118.json`
and `/tmp/tauceti-authorized-cleanup-result.json`. No source behavior changed.

## 04:03 UTC scheduled monitoring follow-up

- Read-only check: services active, no manager fault/restarts or new warning
  journal entries; 16 published review rounds since 03:30:24, zero failures.
- Root remains 82% used / 7.1G free after authorized cleanup; memory ample.
- GitHub admission is independently blocked (04:00:20 personal core 2154,
  reserve 1800 plus pending 1200; App observations still incomplete/stale).
- Two rounds from 03:12 and 03:17 persistently reselect already-published PRs;
  final-64-KiB samples contain 40 and 39 unchanged skips respectively. Fresh
  updates show churn, not hung inference. Authorized investigation is needed
  for wasted GitHub traffic and stale App telemetry; neither work nor guards
  were changed. Full quota/authentication findings are in the external log.

## 04:32 UTC scheduled monitoring follow-up

- Services healthy; root improved to 80% used / 7.8G free, memory ample.
- All fleet targets are now zero, changed externally; global drain false.
  Two existing rounds continue after 74–79 minutes, repeatedly reselecting
  already-published reviews (40 skips in each bounded log sample).
- One additional publication (#43721, 04:01:46), no failures since the prior
  snapshot. GitHub personal routing recovered; App quota metadata stays stale.
- Operator confirmation is needed if zero targets were unintended; persistent
  reselection churn merits authorized investigation. No operational changes,
  cleanup, provider probes or interruptions performed. Full findings appended
  to `/home/exedev/worker-checkins/LOG.md`.

## 05:03 UTC scheduled monitoring follow-up

- Services healthy, no manager fault; root 80% / 7.8G free, memory ample.
- Targets remain zero (unchanged by monitoring), global drain false. Both
  lingering rounds ended naturally at 04:50:49 / 04:54:46 as no-work after
  approximately 99 / 97 minutes of already-published review reselection.
  No active or stranded rounds; no fresh useful publication since 04:01:46.
- Personal GitHub routing unblocked; App telemetry still stale/incomplete.
  Investigate reselection churn before restoring capacity; confirm zero
  targets only if unintended. Cached model usage is stale; Claude access
  expiry is near but refresh metadata exists, not evidence of auth failure.
- Monitoring only: no fleet, guard, credential, deployment or work changes.
  Full check-in recorded in `/home/exedev/worker-checkins/LOG.md`.

## 05:32 UTC scheduled monitoring follow-up

- Services healthy, zero restarts, empty fault; root stable at 80% / 7.8G
  free, memory ample. All targets still zero, global drain false, no active
  or newly updated rounds since previous check; latest useful publication
  remains #43721 at 04:01:46 (successful API log verified).
- Personal GitHub routing unblocked; App observations remain stale/incomplete.
  Model usage caches are stale. Claude access metadata expired at 05:03:27
  with refresh token present; idle expiry alone does not prove auth failure.
- Confirm zero targets if unintended; investigate prior reselection churn and
  alternative-routing telemetry before restoring capacity. No operational
  changes, provider probes, cleanup or interruptions. Full check-in appended
  to `/home/exedev/worker-checkins/LOG.md`.
