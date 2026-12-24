# List bot

A GitHub Actions workflow ([`list-bot.yml`](../.github/workflows/list-bot.yml)) that keeps the episode lists and their wiki pages up to date.

## When it runs

- **Mondays at 19:00 Amsterdam time.** It follows summer time.
- **On demand:** Actions → *List bot* → *Run workflow*. Tick *Dry run* to see what it would do without changing anything.
- **When lists change on main**, for example after you merge a pull request. Then it only updates the wiki.

## What it does

1. It reads every list in `config.yml` and looks up each show on [TVmaze](https://www.tvmaze.com) by its TVDB id.
2. For each show that is still running, it adds every episode TVmaze lists after the last one in the file, including announced episodes. Untitled ones go in as `TBA`. It also fills in titles for earlier `TBA` entries. It only ever adds episodes of shows already in a list. A brand-new spin-off still needs a person.
3. It places episodes according to the list's `mode`:
   - `airdate`: by exact TVmaze air time. Episodes that have already aired never move. Upcoming ones are kept in air-time order, so a date change on TVmaze moves them too.
   - `append`: right after the show's last episode. This is for timeline lists.
   - `manual`: nothing is added. New episodes are reported instead.
4. **Lists:** until `approve_until` (2027-01-31) the changes arrive as one pull request, `Weekly list update`, which is rebuilt from main every week. After that date they are committed straight to main.
5. **Wiki:** the Episodes and Seasons columns and the "**N episodes total.**" line are kept in step with main. The wiki only changes once the list change is on main. Everything else on a page is left alone.
6. **Decisions:** anything it shouldn't guess goes into one open issue labelled `needs-decision`. You get a notification for new items only. Examples:
   - new episodes for `manual` lists
   - numbering that doesn't line up with TVmaze (add a `tvmaze_extra` entry)
   - a season gap
   - a show that ended while its wiki page still says it is running
   - a change in a community source: the One Chicago sheet, the Star Trek Viewing Guide or the Walking Dead chronology

   After checking a source change, run the workflow with *Acknowledge sources* ticked.

## Settings

Everything lives in [`config.yml`](config.yml): the mode and wiki page for each list, the TVmaze split shows, episodes to ignore, and the watched sources. The bot's memory of the source fingerprints is kept on the `bot-state` branch.

Run it locally with `pip install pyyaml` and then `python automation/kometa_bot.py update`. Use `git diff` to see the result.

## Handing the decisions to Claude

Comment `@claude` on the `needs-decision` issue, for example "@claude handle these". The `Claude` workflow ([`claude.yml`](../.github/workflows/claude.yml)) then works through the items using the rules in [`CLAUDE.md`](../CLAUDE.md). It opens a pull request for list changes, edits the wiki where needed and replies in the issue. This needs the `CLAUDE_CODE_OAUTH_TOKEN` secret, made with `claude setup-token`.
