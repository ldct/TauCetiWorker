# Repeated stale review selection — November 17, 2026

Read-only investigation, 04:19–04:24 UTC. No production settings, credentials,
admissions, caches, deployed code or running rounds were changed.

## Confirmed cause of the repeated skips

The shared GitHub state's compact **survey projection disagrees with its own
issue-comment responses**. This is not an inference authentication or quota
failure. The pre-launch check correctly prevents duplicate reviews.

| PR | Current PR head / newest comment scoreboard | Survey scoreboard head |
| --- | --- | --- |
| #38767 | `301b8433eab7cd2255a4a6018c4e6905e2484694` | `44580ae948eb3b729661506706dadbac1c5d1739` |
| #38720 | `3adb9d3daeb3e9f2f8e8d4cbf55cd1f21e563bca` | `ca81c3249db071abbdda3675413322ad58bbd007` |

Evidence was read from existing local response files, without issuing service
or provider requests:

```text
~/.local/state/tauceti/github-shared/gateway/*/responses/*.json
```

Match `query.operation == "survey"`, and `query.operation == "issue_comments"`
with `query.args.number` equal to the PR number. The survey has both history
completeness flags true for these rows.

At 04:20 UTC the survey revision was 9863876; corresponding comment responses
were revision 9863929. At 04:22 UTC another cached survey, revision 9863997,
retained the same wrong heads. Global revision advancement does not establish
that each derived PR projection has been repaired.

The current-head scoreboard comments are #6849075207 for #38767 (updated
November 14 at 20:25:52 UTC), and #6865175986 for #38720 (updated November 13
at 21:19:26 UTC). These are not reviews that landed during this investigation.

### Why the worker never learns

1. `survey.py` seeds `ReviewState` from the compact service response.
2. `review_state.py:gh_meta()` prefers complete seeded facts over local
   scoreboard cache files. The wrong old head makes each PR actionable.
3. `work_units.py:_still_actionable_direct()` forces a comment read and removes
   the seed for this pass. The comment reduction finds a completed review at
   the current head, so dispatch correctly declines before inference.
4. The next round seeds the same incorrect compact facts again. The corrected
   local cache cannot override them.

Installed `survey.py` and `review_state.py` were byte-identical to this checkout.
Deleting local caches or reauthenticating would not repair the authoritative
survey projection.

## Offline verification

An offline reproduction used the cached rows/comments, actual `ReviewState`,
`Candidate`, and `_still_actionable_direct`, plus temporary cache directories
and a fake comment transport. For both PRs it asserted:

```text
seed survey -> old clean head, unlike candidate head
dispatch fresh check -> current clean head, returns False before PR-header read
seed same survey next round -> old clean head again
```

Full-snapshot classification with zeroed test counters offered #38720, #38767
and #40543. Replacing only the two incorrect metadata payloads with the
comment-derived reductions removed #38720 and #38767, retaining #40543.
This was a diagnostic, not a production cache rewrite. Actual logs at 04:23
showed a normal one-candidate previous-reviewer first-refusal delay of about
one minute; repairing churn does not itself create more eligible work.

`tests/compact_surveys.py` passed. `tests/review_state_freshness.py` passed
with `TAUCETI_GITHUB_STATE_URL=''`, its legacy direct-cache mode. Running that
legacy test with the default shared service enabled first produced eleven
cache-expectation mismatches; those are not evidence of a new production
authentication failure.

## Suspected service-side mechanism — not production-verified

Cached TauCetiTools service source contains a lost-invalidation race:

- `repository.ts:surveyRows()` calculates a projection, then schedules an
  optional/background `rebuildSurvey(number, capturedData)`.
- A newer comment mutation can update fragments and mark the parent dirty
  before that background write runs.
- `rebuildSurvey()` stores the captured old payload and unconditionally deletes
  `survey_dirty`, potentially erasing the newer invalidation.
- Later surveys trust the hydrated old projection; the dirty-only alarm repair
  no longer sees it. An unchanged-resource refresh can return without repairing
  the projection.

This exists in cached source revisions `fdacc19`, `7a565ff`, and `b223184`,
under `services/github-state/src/repository.ts`. An offline simulation using
the extracted rebuild method reproduced storing an old projection while
clearing a newer dirty marker. The deployed service revision and database
state were **not inspected**; this is a concrete candidate mechanism, not a
claim that this exact interleaving was observed in production.

## Recommended next step, requiring authorization

Repair the service's materialization/invalidation path: recompute and clear
dirty state atomically, or use a per-parent generation comparison so an old
rebuild cannot clear newer invalidations. Then rebuild affected projections
from already-stored comments, without deleting history or resetting coverage.
Validate ordinary survey/comment consistency and useful completions afterward.

If a worker-side mitigation is needed, retain qualified newer evidence or a
bounded per-head stale-selection suppression without masking new heads or
contests. Do not bypass the pre-launch duplicate-review check, first-refusal
policy or quota guards. No fix or deployment was performed in this investigation.

## Authorized repair

The worker now remembers a successful forced comment read that contradicts the
compact metadata. A versioned, service/repository/PR/facts-bound sidecar contains
only a fingerprint and timestamp, not a verdict. For the same disproved
projection, later rounds omit that PR's compact seed and read its mirrored
issue/review histories normally, including contests. Within-process comment
memoization is cleared at that pass boundary.

The hint expires after the existing metadata backstop (30 minutes by default).
Changed compact facts immediately restore the ordinary optimized path.
New heads, new contests and deleted scoreboards remain discoverable; failed
reads cannot establish a hint or authorize a review from stale disk evidence.
This is not blanket negative caching and does not change quotas or admission.
It repairs contradictions exposed by forced metadata reads, not every possible
unselected or contest-only stale projection.

`tests/review_survey_mismatch.py` covers multi-process rounds, same-instance
passes, new heads/contests, deletion, failed reads, corrected projections,
namespace boundaries, corruption/expiry/clock skew and direct-source isolation.
Ten relevant worker suites pass with the installed production Python/dependency
environment; lint/format checks pass for the changed Python files.

### Deployment and service handoff

Worker commit `25370b2` was applied at **04:32:03 UTC** by atomically replacing
only the tested `review_state.py` module in the existing tool installation.
The old module matched the committed baseline byte-for-byte. This avoids
replacing state directories or dependencies while workers run. Existing
processes keep their imported code; subsequent rounds import the repaired
module. No service restart, drain or target/admission change was needed.

Backup, SHA-256 provenance, pre-deployment state and the service patch are under:

```text
/home/exedev/worker-checkins/repairs/20261117T043203Z/
```

The service repair is committed separately in `/home/exedev/TauCetiTools` as
`b7be2f1d67aa5eee93dfe63f325a48177e6ee24a`:

- Recompute projections under writer ownership, with dirty acknowledgement in
  the same transaction; never persist a payload captured by an older read.
- Successful unchanged/full history verification marks its parent dirty,
  healing existing poisoned materializations from already-stored data through
  ordinary housekeeping, without additional provider requests.
- Changed repaired summaries advance revision so public snapshots/ETags renew;
  unchanged summaries do not manufacture semantic revisions.

Service typecheck, dry-run build and all 49 scheduler tests pass. The seven
new race/healing regressions fail against baseline source and pass with the
fix. Full service suite: 749 passes, 93 PostgreSQL skips, one pre-existing
Node SQLite NUL-compatibility failure reproduced against unmodified baseline.
Real credential-backed PostgreSQL integration was not available.

Shared-service deployment/admin credentials are not available on this VM.
The service commit has **not** been pushed or deployed, and its production
database has not been repaired. The live local worker workaround must not be
reported as a shared-service deployment.

At 04:34 UTC, slots 1, 2 and 4 logged explicit re-reading of the two
inconsistent projections, classified them out, and no longer attempted either
review. Slot 3 completed the pre-deployment review of #43401 successfully, then
learned both mismatches on its first new round. The remaining offered review
was legitimately deferred by previous-reviewer preference; progress remained
below its eight-hour cadence. Admissions stayed enabled at four Claude review
workers and zero build workers, with no manager fault or service restart.
All 16 new regression tests also passed against the installed module itself.

At **04:35:09 UTC**, all four slots had completed rounds explicitly re-reading
both inconsistent histories without attempting either stale review. Services
remained active with zero restarts, unchanged targets and no manager fault.
The preserved #43401 review finished at 04:32:52 UTC: scoreboard plus two
thread actions, zero publication failures. Its existing rubric-drift and
notification-unsubscribe warnings remain separate carryovers, not part of
this repair. Post-deployment state and per-slot verification are retained in
the deployment receipt directory above.

### Why the repaired fleet was still idle at 04:41 UTC

**Superseded as a fleet-wide eligibility explanation by the audit below.**
These were the only candidates surviving the installed, outdated readiness gate,
not the only PRs reviewable under current upstream policy.

Recent rounds consistently report two real review candidates, both deferred
by the existing **20-minute** previous-reviewer preference. Offline replay of
the cached survey with production counters identifies #38091 (preferred
reviewer `chrisflav`, window ends 04:52:04 UTC) and #43228 (`kim-em`, ends
04:54:33 UTC). No review is immediately available to `ldct` under that policy.
Progress remains not due (6.8 hours against an eight-hour cadence), and this
fleet is review/progress-only. GitHub is unblocked, services are active and
there is no manager fault. Fixing the two false candidates did not remove
reviewer-affinity waits or guarantee continuous useful completions.

### 04:47 UTC: outdated self-tested policy hides hundreds of reviews

The operator challenged the assumption that the large open inventory contained
only two reviewable PRs. A full read-only eligibility replay establishes a
second, larger local starvation cause: installed TauCetiTools is pinned to
`7a565ff35a63599e715611e4fecfb2f5c74d698d`, whose
`self_tested.accepted()` still requires a successful `self-tested/<PR>` receipt
on the current head.

Upstream commit `def9021ac89df2b3f9b3db992817510def87a567`, dated
**November 15, 2026, 23:26:47 UTC**, changed that function to accept the persistent
declaration for review scheduling without the old receipt. Admission consumers
separately validate membership and source scope; this scheduling signal is not
merge authority. The local worker already delegates this decision to Tools,
so an outdated dependency changes eligibility without any worker source diff.

Snapshot revision **9865918**, observed November 17 at 04:46:46 UTC, contains
3,180 open PRs (inventory verified at 04:30:20 UTC). Replay used the actual
installed `classify_survey`, read-only production counters, known stale
scoreboard corrections for #38720/#38767, and no pending-publication receipts:

| Same snapshot and counters | Installed policy | Current upstream `accepted()` |
| --- | ---: | ---: |
| Review candidates | 2 | 836 |
| Offered after reviewer affinity | 0 | 833 |
| `awaiting-review` candidates | 0 | 728 |

There are 743 `awaiting-review` PRs in this later snapshot; all fail the
installed readiness predicate. With the current upstream scheduling signal,
728 are actionable and 15 already have completed current-head reviews without
new contests. The earlier bounded sample had 738 such PRs; the count increased
during the live audit. Results agree across all inspected worker counter
directories. No error-budget or contest-cap suppression explains the missing
834 candidates.

The total is a **cached-survey counterfactual, not 836 independently verified
live GitHub histories**. A bounded direct GitHub batch checked eight sample
heads, labels and commit-status histories: all matched their mirrored heads,
all carried `self-tested`, four had no statuses and four had failed legacy
build statuses. Complete direct issue-comment histories independently confirm:

- #41885: current head `f5407ff74682d68e1942d504f3082102a302d5cb`;
  its only scoreboard describes older head
  `61a10db9872a25228f463566a54818292327b001`.
- #43458: current head `48740881997591507a7094d6f5b63e1d2d490d02`;
  no issue comments or scoreboard.

Thus lack of reviewable work was not established and is contradicted by both
the policy replay and direct examples. The first repair stopped stale-candidate
churn but did **not** resolve the fleet's larger starvation problem.

This audit made no fleet, dependency, credential, admission or policy changes
and no LLM/provider probes. The obsolete gate remains installed. Evidence is
retained under `/home/exedev/worker-checkins/audits/20261117T044700Z/`.

### 05:05 UTC: dependency refresh activated live

The operator authorized updating dependencies. Commit
`d5cb481036152f77785ededaebe2e611f2982ac9` updates the package and source shim
to Tools `e4ed3eab96457b7425b494b0ea1952319f1d12d6` and the package's Review
dependency to `04517015e663937bbfbd67c1bc4030ab8a67cba0`.
These form a coherent upstream pair: that latest Review revision explicitly
requires Tools `e4ed3eab`, which includes the persistent-declaration fix.
Attempting Tools HEAD `3dcc24c` with that Review pin correctly failed dependency
resolution because of conflicting Git URLs; no override was forced.
The ignored local `uv.lock` was regenerated in accordance with repository
conventions. The configured OAuth-patched `TAUCETI_REVIEW_SOURCE` was not changed.

Dependency testing exposed a separate authority boundary: the queue also called
Tools' `accepted()` assuming it required a receipt. Its use was replaced with an
explicit exact-PR/current-head successful receipt plus requested-label check,
preserving existing queue authority rather than granting admission from a
review-scheduling declaration. Negative receipt and label tests were added,
and the queue policy digest versions this gate. The earlier stale-projection
regression module is now also registered in `tests/run-all`.

Validation:

- Exact resolved environment: scheduling, compact/direct parity, all 16
  stale-projection tests and 113 queue admission/adapter/planning/state tests pass.
- Full suite: **207 modules passed, four failed**. All four failed modules
  (`activity`, `activity_costs`, `activity_incremental`,
  `queue_repair_experiment`) also fail with the old dependency environment on
  an immutable archive of the pre-update commit. Activity assertion sets vary
  between runs; this is not a claim of identical failures or a completely green
  suite. The artifact-cleanup assertion fails identically.
- Ruff lint/format, dependency compatibility, wheel content hashes, CLI help
  and existing-state-root/subprocess inheritance checks pass.
- Independent review found no blocker in the dependency/authority changes or
  versioned live activation.

At **05:05:10 UTC**, the three global CLI launchers were atomically switched
to a separately installed, committed wheel and resolved dependencies:

```text
/home/exedev/.local/share/tauceti-worker/releases/20261117-dependencies/
```

Launchers explicitly retain the existing data root through
`TAUCETI_LEGACY_DATA_ROOT`. The old uv tool environment and its state were
**not replaced or deleted**; it intentionally still contains the old dependency
metadata and is not the active CLI environment. Existing round interpreters
were not interrupted. Deployment receipts, launcher rollback targets, wheel
hashes, resolved requirements and test evidence are retained at:

```text
/home/exedev/worker-checkins/repairs/20261117T050510Z-dependencies/
```

By **05:06:43 UTC**, all four review workers were active, running the new
versioned interpreter against their original isolated homes and state. New
survey rounds reported **791 review candidates**, selected actual reviews
(including #42701, #42550 and #40701), and reached successful model output.
The earlier two stale-projection safeguards remained active. Manager and
dashboard stayed active with zero restarts, four Claude review/zero build
targets, admissions enabled, and no fault or drain.

At **05:07:31 UTC**, the first newly admitted round finished successfully:
slot 4 reviewed #40701, published its output, reported engine exit code zero,
and returned normally while the other three reviews continued. The existing
bounded-notification lookup warning did not invalidate publication. The
activation receipt records no active rounds at the exact swap instant
(admissions were never paused); no round was interrupted by deployment.
The successful new publication, interpreter-path verification and preserved
state confirm useful work rather than merely an increased candidate count.
