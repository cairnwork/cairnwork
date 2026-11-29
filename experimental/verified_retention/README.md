# Verified run retention (experimental)

Owner and expiry: see `OWNER` and `EXPIRES`. Default off; set
`CAIRNWORK_EXPERIMENTAL_VERIFIED_RETENTION=1` to retain completed candidate runs before scratch
cleanup. Records are stored in `<state>/verified-retention` (0700 directories, 0600 files), keyed
by notary attempt id. Patches up to 256 KiB are retained; larger patches store only their SHA-256
and size. Each record includes environment versions, backend, the final 64 KiB of available
verifier logs, and only the deferred test commit hash. Records expire after 14 days and the store
is capped at 500 MiB, pruning oldest first. Use `python -m experimental.verified_retention extend
<state-dir> <attempt-id>` to exempt a record from TTL pruning.
