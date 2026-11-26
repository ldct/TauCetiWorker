# Codex pacing check — November 26, 2026

A one-shot Codex review without `--ignore-quota` exited 75 at 04:36:36 UTC
before selecting a review. Replaying that round's cached usage response
through the deployed worker's quota classifier confirmed `over-pace`: the
seven-day window was 13.8% elapsed with 69% used, versus a 9.2% allowance
under the default `60:40` curve. The provider reported no hard limit, and
31% remaining was above the worker's 10% reserve. Authentication was working.

At unchanged usage, the pacer projected eligibility around November 30 at
18:45 UTC ahead of the December 2 05:25 UTC reset. Further usage can move
that estimate later. No fleet or quota settings changed in this diagnosis.
