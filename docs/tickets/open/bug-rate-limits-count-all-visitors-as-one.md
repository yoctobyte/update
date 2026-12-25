# Rate limits count all visitors together

- Opened: 2026-12-25

Behind the Cloudflare tunnel and nginx every request reaches Flask from 127.0.0.1, and
`get_remote_address` is the limiter key. One busy visitor can therefore use up a limit for
everybody. The removal form already uses `CF-Connecting-IP` (`_visitor` in main/views.py).
The contact form, opinion forms and admin login do not.

Only trust that header when the request really came through the tunnel. For the admin login
that matters most.

Done when: each public form counts per visitor and a test shows it.

## Log
- 2026-12-25: read in the code and the nginx config, not reproduced with a real lockout.
