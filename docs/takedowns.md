# Names in the news and removal requests

## Before publication (automatic)

- `app/services/privacy.py` holds the editorial rules: no names or initials of suspects,
  convicts, victims, witnesses or relatives; public figures in their public role and people
  the police name themselves are the exception; no verdict that the source does not report.
- Every text about a crime or court case gets a second review by the writing model, then a
  code check. On a problem or doubt a stronger model (`LLM_REVIEW_MODEL`) takes over. A text that still breaks the rules is not published. After five attempts the
  article is dropped (`skip_extraction`); look for "held back" in the scheduler log.
- The outlet's own headline and text are never shown, only our rewrite.

The code check knows "Voornaam X." and "X.Y.". A full name in the source is caught by the
model only, so the removal form stays necessary.

Texts from before these rules (25 December 2026) are rewritten at night by the
`privacy_cleanup` job, newest first. `flask privacy-cleanup --limit 0` counts what is left;
the replaced texts are in `data/<town>/privacy-cleanup.jsonl`.

## When a request comes in

1. Take the article down first when the person is a private individual; decide afterwards.
   A takedown can be undone from `data/<town>/takedowns/`.
2. Look for more articles about the same case, including ones still in the queue.
3. Dry run, check the list, then repeat with `--apply`:

       TOWN=wageningen SCHEDULER=off .venv/bin/flask --app wsgi takedown ID... \
           --block-url site.nl/nieuws/ITEMNUMBER/ --block-words "Voornaam Plaats" \
           --reason "request by mail, DATE"

   Block the item number, not the whole URL: outlets change the rest. A rare first name can
   be a rule by itself; check first how many articles contain it.
4. Delete that page from the nginx cache: it keeps serving the old copy after a 410.
5. Open the URL (must be 410), ask Google to remove it (Search Console, Removals).
6. Answer the sender: what was done, and that Google needs some time.

Never put names from a request in code, commits or this repository (it is on GitHub).
