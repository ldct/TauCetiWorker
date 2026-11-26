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

A second one-shot review used `--pace 0:85,100:100` without
`--ignore-quota`. At 04:38 UTC the deployed classifier reported `under-pace`
(69% used versus 87.1% allowed), and the worker proceeded to review
selection. Sampled candidates were already reviewed and unchanged. The
operator stopped the test with SIGTERM; no new publication was observed.
The test's pacing override did not change fleet settings.
