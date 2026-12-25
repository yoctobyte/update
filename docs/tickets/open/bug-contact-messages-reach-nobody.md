# Nobody is told about a new contact message

- Opened: 2026-12-25

`contact_submit` only stores the message; it is visible in the admin under Opinie. Removal
requests had the same fault, and one waited two months because of it. They send a
notification now (`app/services/removal.py`), contact messages still do not.

Done when: a new message gives the editors a short mail without its text, spam does not
flood them, and a test covers it.

## Log
- 2026-12-25: seen in the code; two unread messages in the database, both spam.
