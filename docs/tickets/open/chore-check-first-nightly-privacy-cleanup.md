# Check the first nights of the privacy cleanup

- Opened: 2026-12-25

The job `privacy_cleanup` rewrites old crime texts from 01:10, at most 500 a night; about
2,460 articles and 350 stories to go. The first run is 26 December.

Check: the "Privacy cleanup:" line in the scheduler log, `flask privacy-cleanup --limit 0`
for what is left, and read ten rewritten texts. Also look at about 100 articles written on
25 December before the rule about generally known people: they may leave out a name that
should be there, and the job does not repair that.

## Log
- 2026-12-25: opened.
