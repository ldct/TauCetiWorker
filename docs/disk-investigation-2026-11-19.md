# Worker disk pressure — November 19, 2026

Root was 96% used with 1.9 GiB available. The three enabled Codex review
slots were retrying with exit 76: the disk guard needs 5.9 GiB free.
The installed worker runtime occupied about 24 GiB (16 GiB worker state,
7.6 GiB checkouts). The immediate reclaimable cause was discarded review
workspaces in the first three worker states: eight near-full trees around
0.7 GiB each, plus partially removed trees. The native cleanup timer had
not been installed, so discarded trees were accumulating. `/tmp` was only
410 MiB; old dashboard logs and backups were not the main cause this time.

Ran `tauceti cleanup --all-data-roots` (native locking and retention).
It exited successfully with no reported errors or queued discarded trees
remaining. Available bytes rose from 1,962,987,520 to 8,005,697,536
(1.8 to 7.5 GiB; 81% used). Installed and enabled the native hourly
`tauceti-cleanup.timer` (also enables event-triggered cleanup requests).
This is storage maintenance, not the Shelley worker check-in timer, which
remains disabled. No fleet targets, admission settings, guards, deployed
code, or credentials changed; no rounds were interrupted.
