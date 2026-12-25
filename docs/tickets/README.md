# Tickets

One Markdown file per ticket. **The folder is the status**, `git mv` is the only state change:

| Folder | Meaning |
| --- | --- |
| `open/` | To do. A ticket that waits for a decision says so in `Waits for:`. |
| `done/` | Finished; the log names the commit and how it was checked. |
| `rejected/` | Not doing it; the log says why. |

What is open: `ls docs/tickets/open`. What waits for René: `grep -l "Waits for: René" docs/tickets/open/*`.

File name: `<type>-<slug>.md`, type is `bug`, `feature`, `chore` or `decide`. It never changes.

    # Short title

    - Opened: 2026-12-25
    - Waits for: René            (only when it does; put the question in the text)

    What is wrong or wanted, what was checked and how, when it is done.

    ## Log
    - 2026-12-25: what happened.

## Rules

- **This repository is public.** No names, addresses or texts from requests, no article
  numbers of removed articles, no recipe for an open security hole.
- Look first: `grep -ril <word> docs/tickets`. Then file it, small is fine.
- File what was seen or asked for, not what might be nice. Say what you checked yourself
  and what you only read.
- Before starting, check that the problem still exists.
- Move the ticket in the same commit as the fix.
- Ideas and wishes from René become a ticket when they are said, not after the current job.

## Kept out on purpose (lessons from the pxx tracker)

No priority numbers (nearly everything ended up at the same value), no folder per topic or
priority (dozens of them, and nobody knew where to file), no generated overview (stale,
and slow to rebuild). If `open/` gets too long to read, close tickets before adding structure.
