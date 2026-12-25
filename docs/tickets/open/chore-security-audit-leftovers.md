# Open points from the security audit of March 2026

- Opened: 2026-03-31, moved here 2026-12-25

From `docs/security_audit_2026-03-31.md`: hardening of admin-side URL fetching, trusted
markdown, SVG uploads, and an expiry for opinion edit links. Split off a ticket per point
when work on it starts.

## Log
- 2026-12-25: still there according to the code (SVG is an allowed upload type, markdown is
  not sanitised, edit links have no expiry). URL fetching: a check on private addresses
  exists, whether it covers every path was not looked at.
