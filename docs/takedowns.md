# Names in the news and removal requests

## Before publication (automatic)

- `app/services/privacy.py` holds the editorial rules: no names or initials of suspects,
  convicts, victims, witnesses or relatives; people who are generally known are named, and so
  are people whose name the police publish; no verdict that the source does not report.
- Every text about a crime or court case gets a second review by the writing model, then a
  code check. On a problem or doubt a stronger model (`LLM_REVIEW_MODEL`) takes over. A text that still breaks the rules is not published. After five attempts the
  article is dropped (`skip_extraction`); look for "held back" in the scheduler log.
- The outlet's own headline and text are never shown, only our rewrite.

The code check knows "Voornaam X." and "X.Y.". A full name in the source is caught by the
model only, so the removal form stays necessary.

Texts from before these rules (25 December 2026) are rewritten at night by the
`privacy_cleanup` job, newest first. `flask privacy-cleanup --limit 0` counts what is left;
the replaced texts are in `data/<town>/privacy-cleanup.jsonl`.

## Requests through the form (automatic part)

`app/services/removal.py` runs every minute in the scheduler:

1. `LLM_REVIEW_MODEL` judges the request: `hide` (reasonable, about a private person),
   `human` (an editor should look) or `spam`.
2. On `hide` the article and its copies are hidden for now (`app/services/hold.py`): 404,
   gone from listings and search, texts kept in `article_holds`. Limits: one article per
   request, a sender we can reach, 5 per day, never again after an editor put it back.
3. The sender gets a confirmation, the editors a notification. Mails never repeat what the
   sender wrote. Probable spam gets no mail, but stays visible in the admin.

An editor decides in `/admin/verwijdering`: show again, or remove for good (this also blocks
the URL). The answer to the sender is written by hand.

Mail needs an SMTP user: run `./setmail.sh` on the server (stored in `.env` only). Without
it everything works except the mails; requests older than 3 days get no late confirmation.

nginx must cache 404 and 410 as well (`proxy_cache_valid 404 410 60s`), or it keeps
serving the old copy of a hidden page.

## When a request comes in by mail

1. Take the article down first when the person is a private individual; decide afterwards.
   A takedown can be undone from `data/<town>/takedowns/`.
2. Look for more articles about the same case, including ones still in the queue.
3. Dry run, check the list, then repeat with `--apply`:

       TOWN=wageningen SCHEDULER=off .venv/bin/flask --app wsgi takedown ID... \
           --block-url site.nl/nieuws/ITEMNUMBER/ --block-words "Voornaam Plaats" \
           --reason "request by mail, DATE"

   Block the item number, not the whole URL: outlets change the rest. A rare first name can
   be a rule by itself; check first how many articles contain it.
4. Open the URL twice, a minute apart (must be 410 the second time: nginx first serves its
   old copy once), then ask Google to remove it (Search Console, Removals).
5. Answer the sender: what was done, and that Google needs some time.

Never put names from a request in code, commits or this repository (it is on GitHub).

## Keeping and deleting

We keep requests and the originals of removed texts for legal purposes, and delete them by
themselves after two years (`app/services/retention.py`, daily at 06:30). Block rules stay.
An order or a running claim
can ask for longer or shorter: `/admin/verwijdering`, "Langer bewaren of eerder wissen". For a
request that came by mail, keep the article numbers. Backups can hold data longer. After restoring one, repeat every takedown that is newer than
the backup: both the article and its block rule come back in their old state.
