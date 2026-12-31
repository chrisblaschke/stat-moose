# Known gaps

## Known rare cases, left as they are (December 28, 2026)

- A player from before 1970-71 against "the East" or "the West": conferences didn't exist yet. A range that starts earlier silently leaves those seasons out (Wilt Chamberlain vs. the East, 1965-66 to 1972-73), and questions by age or season number are refused for players who debuted before then.
- All-time answers against a conference start in 1970-71, but the note gives missing box scores as the reason.
- A conference ranking against one named team before 1970-71: the suggestion offered also drops that team.
- `build_seeds()`: if ESPN fails for 1985, 1987, 1988 or 1995 on a brand-new install, that season's tie order stays incomplete. Delete `cache/ask/seeds.json` and rebuild.
- "Read as" can start with a team's current name when the answer uses its old one.
