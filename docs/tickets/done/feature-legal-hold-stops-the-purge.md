# A legal hold must stop the automatic deletion

- Opened: 2026-12-25

Policy (René): we keep requests and private copies for 2 years, unless there is a court
order to keep them longer. `app/services/retention.py` has no such exception and deletes
everything past its period.

Wanted: mark a request as "keep" in the admin, with a reason and a date to look at it again.
Its copies and holds then stay too. Consider the same for a running claim or complaint, and
for a person who asks us to keep the data for a claim of their own (AVG art. 18). Name the
exception in `/privacy` and `docs/verwerkingsregister.md`.

Not urgent: the first request reaches 2 years in October 2028. Until this exists, an order
to keep something means switching off the `purge_old_records` job by hand.

## Log
- 2026-12-25: opened; checked in the code that there is no exception.
- 2026-12-25: built, in both directions: keep longer (reason and review date, with a reminder by
  mail) and erase sooner. `app/services/retention.py`, `LegalHold`, admin page, `/privacy` and
  the register. Checked with `tests/test_retention.py`.
