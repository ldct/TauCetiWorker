# Review Git cache compaction — November 24, 2026 UTC

Root started at 92% used, with 3.2 GiB available. The worker's 5.9 GiB
admission guard was rejecting new rounds (exit 76). Native cleanup had run
successfully and reported no discarded trees or recovery backlog. The large
consumer this time was per-slot bare review Git caches, not discarded scratch.

Cleaned the Go build cache, pruned unused uv cache entries, and ran apt's
package cache cleanup. Repacked the largest bare review Git repository in
slots 01–04 under each slot's round lock using `git repack -a -d
--keep-unreachable`, without changing refs or pruning unreachable objects.
All four repacks succeeded. The first slot's cache went from about 2.4 GiB to
332 MiB. Root ended at 81% used with 7.3 GiB available. No worker settings,
admission guards, or timers changed.
