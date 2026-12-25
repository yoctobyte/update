# Delete private copies of removed texts after 90 days, and switch the purge job on

- Opened: 2026-12-25

Keeping something removed means remembering what it was. That is fair for the block rules
(`takedown_rules`) and for the requests (2 years, see `/privacy`). It is weaker for two files
that only exist to undo a mistake and are never cleaned up:

- `data/<town>/takedowns/*.json`: full originals of removed articles
- `data/<town>/privacy-cleanup.jsonl`: old texts replaced by the nightly rewrite

Questions:

1. Delete both after 90 days? (proposal: yes; the block rules stay)
2. Switch on `purge_old_records`? It carries out the periods promised in `/privacy`, but is
   registered paused (`next_run_time=None`) and has never run. On 2026-12-25 it would have
   deleted one unpublished opinion older than 90 days and nothing else. Does René want to
   read that one first?

Done when: both files have an age limit in the purge job, the job runs daily, a test covers
both, and `docs/verwerkingsregister.md` names the period.

## Log
- 2026-12-25: opened from a conversation with René. Nothing changed yet.
- 2026-12-25: decided by René: keep the data for legal purposes, schedule its deletion at the
  end of that period, and say that backups may still hold it. So not 90 days but the 2 years
  already promised for the requests. Built in `app/services/retention.py`; first run
  1 January 2027. Checked with `tests/test_retention.py`.
