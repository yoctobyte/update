# Make the new edition (/frontpage) the home page

- Opened: 2026-12-25

René: go live on 1 January 2027 or earlier. The old layout must stay available, for readers
who prefer it and for editors, René included.

Seen on 2026-12-25, on desktop (1440) and phone (500 wide):

1. No way back to the old layout: the edition only links to `/regio`, and it is not one of
   the home page choices in the admin.
2. Slow: 4 to 5.3 s per page in the app. The same selection takes 0.1 s when it fetches ids only, so
   the likely cause is sorting complete rows, texts included (not proven yet).
3. The lead story is the newest one, whatever it is about. At the time of the test it was a
   footballer in Italy, with nothing from Wageningen at the top.
4. Large empty space under the lead story on desktop.
5. No links to search, agenda, submitted pieces, about, privacy or the removal form.
6. Every page says noindex, and articles have a second address (`/frontpage/nieuws/...`)
   without a canonical link to the first.

Done when: these six are solved, `/` can be switched between old and new in the admin (so
going back takes one click), and a reader can choose the old layout without a cookie.

## Log
- 2026-12-25: tested in a browser and measured; nothing changed.
- 2026-12-25: all six built. The slowness was not the row size (point 2 guessed wrong) but the
  join with stories, which started from all 31,000 active stories; 4 s became 0.3 s.
  `/klassiek` is the classic home page at its own address, the choice is kept in localStorage,
  and "Nieuwe voorpagina" is a home page choice in the admin. Noindex goes away by itself when
  that is chosen. Not live yet: René tries it on `/frontpage` first.

Seen on the page, not solved yet:
- The same news can appear twice when two articles are not in one story (landslide in Peru,
  explosion in Arnhem, both on 25 December).
- Some sources have their feed address as name (`https://www.nu.nl/rss`), and that is shown.
