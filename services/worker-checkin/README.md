# Worker health check-ins

Requested in Shelley conversation `c4IBUFC` on November 16, 2026.
The systemd user timer starts a Shelley check-in at each UTC half-hour.

## Each check-in

- Read `http://localhost:8000/api/state` and selected recent
  `/api/log/<run-id>` logs. Check manager/dashboard user services
  (`tauceti-manager.service`, `taucetiui.service`), manager faults, worker
  activity, recent useful completions, repeated failures and stalled rounds.
  Compare against the previous entry in `/home/exedev/worker-checkins/LOG.md`.
- Check disk and memory pressure and distinguish expected quota waits,
  claims and first-refusal delays from persistent failure.
- Inspect local quota/authentication metadata without printing credentials or
  authorization codes. Avoid unnecessary provider requests and respect
  telemetry cooldowns. Never interpret a stale usage sample as a live balance.
- Record a concise UTC-dated result in `/home/exedev/worker-checkins/LOG.md`.
  Report actionable problems and any required user intervention. Healthy
  checks only need a terse summary.
- This schedule authorizes monitoring, not unbounded autonomous repairs.
  Do not change targets, pause admissions, drain, bypass guards, deploy code,
  rotate credentials or interrupt rounds. Ask before making consequential
  changes. Follow the repository's production-operation guidance.

## Context (not permanent desired state)

At setup, two Claude review/progress workers were enabled; no build workers.
Claude reauthentication succeeded at 18:58 UTC on November 16. Fresh telemetry
then showed 63% weekly usage against a 91% pacing allowance, and both workers
resumed at 18:59 UTC. Read live targets and quota rather than assuming these
values remain current. The default pacing curve is `60:40`.

## Install / disable

From this repository:

```sh
install -m 0644 services/worker-checkin/shelley-worker-checkin.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user reset-failed shelley-worker-checkin.service
systemctl --user enable --now shelley-worker-checkin.timer
systemctl --user list-timers shelley-worker-checkin.timer
```

Disable with `systemctl --user disable --now shelley-worker-checkin.timer`.
The schedule requires the Shelley server to be running.
