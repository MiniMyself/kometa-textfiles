# kometa-textfiles: notes for Claude

Kometa `text_file` lists of TV episodes and movies in watch order, plus a GitHub wiki with one page per list. The maintainer is MiniMyself.

## Repo layout

- `episode-collections/` holds `tvdb_episode:SERIESID_SEASON_EPISODE` lines. `movie-collections/` holds `tmdb:ID` lines. `mixed-playlists/` holds both.
- Every list starts with `# Last updated: YYYY-MM-DD`, then `# Scope: ...`, then a line naming the ordering or source. Each entry ends with two spaces and `# <Show> SxxEyy - <Title>`. Copy the show prefix the file already uses.
- `Big-List.yml`, `Big-List-Timeline.yml`, `Big-List-Playlist.yml` and `Big-List-Playlist-Timeline.yml` reference every list. A new list goes in all four, in `automation/config.yml`, and in the wiki index pages and `_Sidebar`.
- The Star Trek episode-only collections and the mixed Star Trek playlists both exist on purpose: a collection lives in one library, a playlist spans movies and episodes. Don't merge them.

## The list bot

`automation/` plus `.github/workflows/list-bot.yml` run weekly (see `automation/README.md`). The bot handles new TVmaze episodes in `airdate` and `append` lists, TBA titles, and wiki episode counts. It reports everything else in the open `needs-decision` issue. When you are asked to work through that issue:

- **New episodes for a `manual` list:** place them by hand, using that list's source (below).
- **Numbering mismatch:** add a `tvmaze_extra` or `tvmaze_ids` entry in `automation/config.yml`, or fix the list.
- **"Has ended" note:** check that the show really ended. If it did, update the wiki page's Years column and the "still running" sentence. If it didn't (for example, TVmaze moved later seasons to a separate show), add the TVDB id to `still_running` in the config.
- **Community source changed:** compare the source with the list and fix the order. Then tell the maintainer to run the List bot workflow once with "Acknowledge sources" ticked (Actions → List bot → Run workflow) after the fix is merged. A source whose URL changed in `automation/config.yml` needs no acknowledging: the bot starts fresh for the new URL.
- **Done:** an item disappears at the next weekly run once its cause is fixed. Tick nothing by hand.

## Content rules (the maintainer's choices)

- **Source:** TVmaze is the source for air dates and titles. Take series ids and season/episode numbers from TheTVDB. TVmaze sometimes splits one TVDB series: Interview with the Vampire S3 is TVmaze show 92196, "The Vampire Lestat".
- **Upcoming episodes:** add every upcoming episode TVmaze lists, not only aired ones. Untitled ones go in as `TBA`.
- **Air-date lists:** order by exact air time. Two shows on the same night go in time order. Law & Order Toronto goes after the NBC shows on a shared night.
- **One Chicago:** follows a community Google Sheet, id `1d6nnW_I3qrWUujOXi1Db2717wUKX86J4wRZdGOYPDog`. Read one tab as CSV with `gviz/tq?tqx=out:csv&gid=<gid>`; the latest tab's gid is in `automation/config.yml`. Follow the sheet's row order, not its `#` column: moved rows keep their old number. Episodes newer than the sheet follow the weekly Med, Fire, P.D. air order.
- **Star Trek Timelines:** follow the order at startrekviewingguide.com/printable-checklist.html (it has a changelog). New seasons only go in once the guide places them.
- **The Walking Dead:** follows the fandom chronology, Chronological_Episode_Order on walkingdead.fandom.com. Read it through its `api.php?action=parse` URL, because the normal page answers 403.
- **Commits:** set `# Last updated:` to today in every list you change.

## Wiki

The wiki is cloned at `../wiki`; push to `origin master` there. The bot keeps the Episodes and Seasons columns and the `**N episodes total.**` line in step with main, so leave those to it. Edit them by hand only for a brand-new page.

- Keep the total line followed only by which shows are still running and whether the list will grow, plus the sentence about announced episodes already in the file where the page has one.
- No extra trivia, like alternate season titles.
- Push a wiki change only once the matching list change is merged, or when the change doesn't depend on one (for example, a show ended).

## Working on an issue

- Make list changes on a branch and open a pull request with `gh pr create`. The maintainer approves every PR.
- Reply in the issue with what you changed and anything you couldn't settle.
- Keep replies short and plain.
