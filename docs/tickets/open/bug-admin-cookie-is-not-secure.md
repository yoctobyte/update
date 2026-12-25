# The admin session cookie lacks the Secure flag

- Opened: 2026-03-31, moved here 2026-12-25

`SESSION_COOKIE_SECURE` defaults to false and is not set on the server. Set it to true in
production, and check that logging in still works. Source: `docs/security_audit_2026-03-31.md`.

## Log
- 2026-12-25: still true, seen in the response headers of the login page.
