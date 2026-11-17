# ldct enhancements

`ldct/enhancements` is this fork's integration branch. On November 11, 2026 it was
rebuilt on upstream `main` (`e8f553f`), porting only the fork features that upstream
does not provide. The pre-rebuild branch is kept as
`backup/enhancements-pre-rebase-20261111`.

Install with:

```sh
uv tool install --force git+https://github.com/ldct/TauCetiWorker@ldct/enhancements
```

## Dependency pins

Dependency pins (TauCetiReview, TauCetiTools) and queue admission's self-tested
policy follow upstream; this branch no longer carries its own pins. Explicit
`TAUCETI_REVIEW_SOURCE` engine overrides remain unchanged.

## Included changes

- OAuth token renewal sends an explicit User-Agent (Cloudflare rejects urllib's default).
- `TAUCETI_SKIP_PACING=1` launches an explicit claude/codex round without reading usage.
- A rate-limited reviewer provider backs off every worker on the machine, escalating
  5m → 60m, persisted under `~/.cache/tauceti/provider-backoff`.
- A configurable hard quota reserve (`--quota-reserve`, `TAUCETI_QUOTA_RESERVE`,
  `quota_reserve` in workers.toml; default 10%, `0` disables).
- Worker reviews run with `--no-archive`: no review archive/outbox, no TauCetiData uploads.
- `TAUCETI_REVIEW_SOURCE` / `TAUCETI_PROGRESS_SOURCE` run the review engine or
  `tauceti-progress` from a pinned `git+<url>[@ref]` source.
- Review and progress fleets do not need a Lean toolchain.
- Codex prompts always go over stdin (`codex exec -`).
- Rebase candidates are revalidated with the compare API before launching.
- Post-review notification muting with bounded personal REST calls and a shared,
  credential-scoped thread cache.
- Automatic roadmap backpressure per area instead of on the aggregate count.
- The Codex Luna fallback is verified before authoring with it.
- Dashboard refresh coalescing, stage label, and survey errors in the header.

## Dropped as superseded by upstream

- GitHub App public reads, its setup flow and proxy-origin support; batched GraphQL
  comment/contest prefetch; concurrent survey checks; narrower GraphQL queries and
  diagnostics; progress-history handling — all replaced by the shared GitHub state
  mirror (`github_state.py`) and upstream's GraphQL reads.
- Claude usage `Retry-After` sharing and cached readings during back-off — upstream
  shares usage polling and cooldowns.
- Weekly-only Claude gating — upstream treats an absent session window as idle and usable.
- macOS recovery housekeeping — upstream #424.
- Resolving the login once per survey — upstream caches `me()`.
- Worker env TOML serialization — upstream `_toml_value` encodes tables.
- Excluding ready-to-merge PRs from survey task checks — upstream already skips them in
  the partial-history review path; dropped to keep the fork close to upstream.
- Blind-approval scoreboards — TauCetiReview removed the labeller rule it mirrored.
