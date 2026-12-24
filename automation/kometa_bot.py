#!/usr/bin/env python3
"""List bot for kometa-textfiles.

Subcommands:
  update  Check every list against TVmaze, add new and upcoming episodes,
          fill in TBA titles, and write a change summary plus a
          "needs a decision" report for anything it should not guess.
  wiki    Bring the episode counts on the wiki pages in step with the lists.
  mode    Print "pr" until approve_until in config.yml has passed, then "direct".
  ack     Store the current fingerprints of the community sources.

Show data from TVmaze (https://www.tvmaze.com, CC BY-SA).
"""

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CONFIG = HERE / "config.yml"
USER_AGENT = "kometa-textfiles-list-bot (+https://github.com/MiniMyself/kometa-textfiles)"

ENTRY_RE = re.compile(
    r"^tvdb_episode:(?P<sid>\d+)_(?P<s>\d+)_(?P<e>\d+)(?P<sp>\s+)# "
    r"(?P<prefix>.*?)S(?P<ls>\d+)E(?P<le>\d+)(?P<extra>(?:-E?\d+)?) - (?P<title>.*)$"
)
UNTITLED_RE = re.compile(
    r"^(TBA|TBD|TBC|Untitled.*|Episode\s*#?\s*\d+(\.\d+)?|(Mid-?)?Season (Premiere|Finale)|Series (Premiere|Finale)|Winter (Premiere|Finale))$",
    re.I)
ACTIVE_STATUSES = {"Running", "To Be Determined", "In Development"}
RECENT_DAYS = 120
EASTERN = ZoneInfo("America/New_York")


def load_config():
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def fmt_num(n):
    return f"{n:,}"


# ---------------------------------------------------------------- TVmaze ----

class TVmaze:
    """Small TVmaze client: stays under 20 calls per 10 s and caches per run."""

    def __init__(self, base="https://api.tvmaze.com"):
        self.base = base
        self.last = 0.0
        self.cache = {}

    def get(self, path):
        if path in self.cache:
            return self.cache[path]
        for attempt in range(6):
            wait = 0.55 - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            req = urllib.request.Request(self.base + path, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.load(r)
                self.cache[path] = data
                return data
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    self.cache[path] = None
                    return None
                if e.code == 429 or e.code >= 500:
                    time.sleep(2 + attempt * 3)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 + attempt * 3)
        raise RuntimeError(f"TVmaze kept failing for {path}")


class Series:
    """One TVDB series as TVmaze sees it, in TVDB season numbering."""

    def __init__(self, tvdb, name, status, episodes, tvmaze_ids):
        self.tvdb = tvdb
        self.name = name
        self.status = status
        self.episodes = episodes  # {(s, e): {"name", "airstamp", "airdate"}}
        self.tvmaze_ids = tvmaze_ids

    def latest_airdate(self):
        dates = [v["airdate"] for v in self.episodes.values() if v["airdate"]]
        return max(dates) if dates else None

    def is_active(self, today):
        if self.status in ACTIVE_STATUSES:
            return True
        last = self.latest_airdate()
        return bool(last) and last >= (today - dt.timedelta(days=RECENT_DAYS)).isoformat()


def load_series(tvm, tvdb, cfg, cache):
    if tvdb in cache:
        return cache[tvdb]
    forced = (cfg.get("tvmaze_ids") or {}).get(int(tvdb))
    if forced:
        show = tvm.get(f"/shows/{forced}")
    else:
        show = tvm.get(f"/lookup/shows?thetvdb={tvdb}")
    if not show:
        cache[tvdb] = None
        return None
    parts = [(show["id"], 0)] + [
        (p["tvmaze"], int(p.get("season_offset", 0)))
        for p in (cfg.get("tvmaze_extra") or {}).get(int(tvdb), [])
    ]
    episodes, status, ids = {}, show.get("status"), []
    for tid, offset in parts:
        ids.append(tid)
        if tid != show["id"]:
            extra = tvm.get(f"/shows/{tid}") or {}
            if extra.get("status") in ACTIVE_STATUSES:
                status = extra["status"]
        for ep in tvm.get(f"/shows/{tid}/episodes") or []:
            if ep.get("number") is None or ep.get("season") is None:
                continue
            episodes[(ep["season"] + offset, ep["number"])] = {
                "name": (ep.get("name") or "").strip(),
                "airstamp": ep.get("airstamp"),
                "airdate": ep.get("airdate") or None,
            }
    series = Series(tvdb, show.get("name", tvdb), status, episodes, ids)
    cache[tvdb] = series
    return series


def parse_stamp(s):
    if not s:
        return None
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def clean_title(name):
    name = (name or "").strip()
    return "TBA" if not name or UNTITLED_RE.match(name) else name


# ------------------------------------------------------------ list files ----

class Entry:
    def __init__(self, line):
        self.line = line
        self.m = ENTRY_RE.match(line)
        if self.m:
            self.sid = self.m["sid"]
            self.s, self.e = int(self.m["s"]), int(self.m["e"])
            self.title = self.m["title"]
            self.prefix = self.m["prefix"]
        else:
            self.sid = None

    @property
    def key(self):
        return (self.s, self.e)

    def with_title(self, title):
        m = self.m
        line = (f"tvdb_episode:{m['sid']}_{m['s']}_{m['e']}{m['sp']}# "
                f"{m['prefix']}S{m['ls']}E{m['le']}{m['extra']} - {title}")
        return Entry(line)

    @staticmethod
    def new(sid, s, e, prefix, title):
        return Entry(f"tvdb_episode:{sid}_{s}_{e}  # {prefix}S{s:02d}E{e:02d} - {title}")


def read_list(path):
    text = path.read_text(encoding="utf-8")
    trailing_newline = text.endswith("\n")
    lines = text.split("\n")
    if trailing_newline:
        lines = lines[:-1]
    return lines, trailing_newline


def write_list(path, lines, trailing_newline):
    path.write_text("\n".join(lines) + ("\n" if trailing_newline else ""), encoding="utf-8")


def label(series_name, s, e, title=None):
    out = f"{series_name} S{s:02d}E{e:02d}"
    return f"{out} \"{title}\"" if title and title != "TBA" else out


def ranges(keys):
    """[(9, 9), (9, 10), (9, 11)] -> 'S09E09-11'"""
    out, keys = [], sorted(keys)
    i = 0
    while i < len(keys):
        s, e = keys[i]
        j = i
        while j + 1 < len(keys) and keys[j + 1] == (s, keys[j][1] + 1):
            j += 1
        out.append(f"S{s:02d}E{e:02d}" + (f"-{keys[j][1]:02d}" if j > i else ""))
        i = j + 1
    return ", ".join(out)


def update_list(path, lcfg, cfg, tvm, cache, today, now, report):
    """Returns a summary dict when the file changed, else None."""
    mode = lcfg.get("mode", "manual")
    lines, trailing = read_list(path)
    items = [Entry(l) if l.startswith("tvdb_episode:") else l for l in lines]
    entries = [x for x in items if isinstance(x, Entry)]
    bad = [x.line for x in entries if not x.m]
    if bad:
        report.append(f"`{path.name}`: couldn't read {len(bad)} line(s), e.g. `{bad[0]}`. List skipped.")
        return None

    rel = str(path.relative_to(REPO))
    ignore = set()
    for k in ("*", rel):
        ignore.update(str(x) for x in ((cfg.get("ignore") or {}).get(k) or []))

    by_sid = {}
    for x in entries:
        by_sid.setdefault(x.sid, []).append(x)

    # Load TVmaze data. airdate lists need every show (to know every air time);
    # the others only need the shows that are still active.
    series = {}
    for sid in by_sid:
        try:
            series[sid] = load_series(tvm, sid, cfg, cache)
        except Exception as exc:  # network trouble for one show shouldn't stop the run
            report.append(f"`{path.name}`: TVmaze couldn't be read for TVDB {sid} ({exc}).")
            series[sid] = None

    added, filled, moved, held = {}, {}, [], {}
    new_entries = {}  # sid -> [Entry]
    for sid, own in by_sid.items():
        srs = series.get(sid)
        if srs is None:
            if sid in series and cache.get(sid) is None:
                report.append(f"`{path.name}`: TVDB {sid} isn't on TVmaze (or the lookup failed), so it isn't checked.")
            continue
        if not srs.is_active(today):
            continue
        present = {x.key for x in own}
        last = max(present, key=lambda k: (k[0] > 0, k))
        if last not in srs.episodes and last[0] > 0:
            report.append(
                f"`{path.name}`: {srs.name} S{last[0]:02d}E{last[1]:02d} (last in the list) isn't on TVmaze under "
                f"that number. TVmaze and TVDB may number this show differently; add a `tvmaze_extra` entry or update by hand."
            )
            continue
        # Fill TBA titles.
        for i, x in enumerate(items):
            if isinstance(x, Entry) and x.sid == sid and x.title.strip().upper() == "TBA":
                tv = srs.episodes.get(x.key)
                if tv and clean_title(tv["name"]) != "TBA":
                    items[i] = x.with_title(clean_title(tv["name"]))
                    filled.setdefault(srs.name, []).append(x.key)
        # New episodes after the last one in the list.
        candidates = sorted(k for k in srs.episodes if k > last and k[0] > 0 and k not in present
                            and f"{sid}_{k[0]}_{k[1]}" not in ignore)
        prefix = max(own, key=lambda x: (x.s > 0, x.key)).prefix
        ok = []
        for k in candidates:
            if k[0] > last[0] + 1:
                held.setdefault(srs.name, []).append(k)
                continue
            ok.append(k)
        if not ok:
            continue
        if mode == "manual":
            eps = ", ".join(label(srs.name, *k, clean_title(srs.episodes[k]["name"])) for k in ok)
            report.append(f"`{path.name}` (placed by hand): new on TVmaze: {eps}.")
            continue
        new_entries[sid] = [Entry.new(sid, k[0], k[1], prefix, clean_title(srs.episodes[k]["name"])) for k in ok]
        added[srs.name] = ok
    for name, keys in held.items():
        report.append(f"`{path.name}`: {name} {ranges(keys)} skip a season on TVmaze, so they weren't added. Check the numbering.")

    if mode == "append":
        for sid, news in new_entries.items():
            idx = max(i for i, x in enumerate(items) if isinstance(x, Entry) and x.sid == sid)
            items[idx + 1:idx + 1] = news
    elif mode == "airdate":
        items, moved = place_by_airtime(items, new_entries, series, lcfg, now, path, report)

    if not (added or filled or moved):
        return None
    out_lines = [x.line if isinstance(x, Entry) else x for x in items]
    for i, l in enumerate(out_lines):
        if l.startswith("# Last updated:"):
            out_lines[i] = f"# Last updated: {today.isoformat()}"
            break
    write_list(path, out_lines, trailing)
    count = sum(1 for l in out_lines if l.startswith("tvdb_episode:"))
    return {"file": rel, "added": added, "filled": filled, "moved": moved,
            "before": len(entries), "after": count}


def place_by_airtime(items, new_entries, series, lcfg, now, path, report):
    """Place new episodes by air time and keep not-yet-aired episodes in air-time order.

    Aired entries already in the list never move. Each new or upcoming entry goes
    right after the last entry that airs at or before it.
    """
    same_day_last = {str(x) for x in (lcfg.get("same_day_last") or [])}

    def key(x):
        srs = series.get(x.sid)
        tv = srs.episodes.get(x.key) if srs else None
        stamp = parse_stamp(tv["airstamp"]) if tv else None
        if stamp is None:
            return None
        # Same US Eastern evening first, then shows that go last that evening, then exact time.
        return (stamp.astimezone(EASTERN).date(), 1 if x.sid in same_day_last else 0, stamp)

    fixed, floating = [], []
    for x in items:
        if isinstance(x, Entry):
            k = key(x)
            if k and k[2] > now:
                floating.append(x)
                continue
        fixed.append(x)
    old_floating = [x.line for x in floating]
    n_old = len(floating)
    for news in new_entries.values():
        floating.extend(news)

    dated = sorted((x for x in floating if key(x)), key=lambda x: key(x))
    undated = [x for x in floating if not key(x)]
    # Never put a show's episodes out of their own order; that means odd TVmaze dates.
    for x in dated:
        later = [y for y in fixed + dated if isinstance(y, Entry) and y.sid == x.sid and y.s > 0 and x.s > 0
                 and y.key > x.key and key(y) and key(y) < key(x)]
        if later:
            report.append(f"`{path.name}`: TVmaze air dates would put {x.prefix}S{x.s:02d}E{x.e:02d} after a later "
                          f"episode of the same show. Upcoming episodes were left in their current order.")
            dated, undated = [], list(floating)
            break

    result = list(fixed)
    for x in dated:
        kx = key(x)
        pos = None
        for j in range(len(result) - 1, -1, -1):
            y = result[j]
            if isinstance(y, Entry):
                ky = key(y)
                if ky is not None and ky <= kx:
                    pos = j + 1
                    break
        if pos is None:  # nothing earlier with a known time: put it after the last entry
            pos = max((j for j, y in enumerate(result) if isinstance(y, Entry)), default=len(result) - 1) + 1
        result.insert(pos, x)
    if undated:
        names = [f"{x.prefix}S{x.s:02d}E{x.e:02d}".strip() for x in undated[n_old if not dated and len(undated) == len(floating) else 0:]
                 if x in floating[n_old:] and not key(x)]
        if names:
            report.append(f"`{path.name}`: no air date on TVmaze yet for {', '.join(names)}, so they went to the end of the list.")
        last = max((j for j, y in enumerate(result) if isinstance(y, Entry)), default=len(result) - 1)
        result[last + 1:last + 1] = undated

    old_lines = [x.line if isinstance(x, Entry) else x for x in items]
    new_lines = [x.line if isinstance(x, Entry) else x for x in result]
    added_lines = {x.line for news in new_entries.values() for x in news}
    moved = [l for l in new_lines if l not in added_lines] != old_lines
    return result, moved


# ----------------------------------------------------------- community ----

def fingerprint(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read().decode("utf-8", "replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", body, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return hashlib.sha256(text.encode()).hexdigest()


def check_sources(cfg, state_dir, report, ack=False):
    if not state_dir:
        return
    state_file = Path(state_dir) / "sources.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    changed = False
    for name, src in (cfg.get("sources") or {}).items():
        try:
            fp = fingerprint(src["url"])
        except Exception as exc:
            report.append(f"Couldn't read the community source `{name}` ({exc}).")
            continue
        old = state.get(name)
        if old is not None and old.get("url", src["url"]) != src["url"]:
            old = None  # the source moved: start again from the new page
        if old is None or ack:
            if not old or old.get("hash") != fp:
                state[name] = {"hash": fp, "url": src["url"], "since": now_utc().date().isoformat()}
                changed = True
        elif old.get("hash") != fp:
            lists = ", ".join(f"`{Path(l).name}`" for l in src.get("lists", []))
            report.append(f"Community source **{name}** changed ({src['url']}). Check the order of {lists}, "
                          f"then run the workflow with \"acknowledge sources\" ticked.")
    if changed:
        state_file.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


# ------------------------------------------------------------------ wiki ----

ROW_LINK_RE = re.compile(r"thetvdb\.com/dereferrer/series/(\d+)")


def split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render_table(rows, aligns):
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    widths = [max(w, 3) for w in widths]
    out = []
    for n, r in enumerate(rows):
        if n == 1:
            cells = []
            for w, a in zip(widths, aligns):
                if a == "right":
                    cells.append("-" * (w - 1) + ":")
                elif a == "center":
                    cells.append(":" + "-" * (w - 2) + ":")
                elif a == "left":
                    cells.append(":" + "-" * (w - 1))
                else:
                    cells.append("-" * w)
            out.append("| " + " | ".join(cells) + " |")
        else:
            out.append("| " + " | ".join(c.rjust(w) if a == "right" else c.ljust(w)
                                         for c, w, a in zip(r, widths, aligns)) + " |")
    return out


def sync_page(page_path, list_path, report):
    lines, trailing = read_list(list_path)
    counts, seasons = {}, {}
    total = movies = 0
    for l in lines:
        m = ENTRY_RE.match(l)
        if m:
            total += 1
            counts[m["sid"]] = counts.get(m["sid"], 0) + 1
            if int(m["s"]) > 0:
                seasons.setdefault(m["sid"], set()).add(int(m["s"]))
        elif l.startswith("tmdb:"):
            movies += 1

    text = page_path.read_text(encoding="utf-8")
    plines = text.split("\n")
    i, changed = 0, False
    while i < len(plines):
        if plines[i].startswith("|") and i + 1 < len(plines) and re.match(r"^\|[\s:\-|]+\|$", plines[i + 1].strip()):
            start = i
            while i < len(plines) and plines[i].startswith("|"):
                i += 1
            block = plines[start:i]
            rows = [split_row(l) for l in block]
            header = rows[0]
            if "Episodes" not in header or any(len(r) != len(header) for r in rows):
                continue
            aligns = []
            for c in rows[1]:
                aligns.append("center" if c.startswith(":") and c.endswith(":") else
                              "right" if c.endswith(":") else "left" if c.startswith(":") else None)
            ep_col = header.index("Episodes")
            se_col = header.index("Seasons") if "Seasons" in header else None
            touched = False
            for r, raw in zip(rows[2:], block[2:]):
                m = ROW_LINK_RE.search(raw)
                if not m or m.group(1) not in counts:
                    continue
                sid = m.group(1)
                want = fmt_num(counts[sid])
                if r[ep_col] != want:
                    r[ep_col] = want
                    touched = True
                if se_col is not None and seasons.get(sid):
                    sm = re.match(r"^(\d+)(?:–(\d+))?(.*)$", r[se_col])
                    if sm:
                        lo, hi = min(seasons[sid]), max(seasons[sid])
                        new = (f"{lo}" if lo == hi else f"{lo}–{hi}") + sm.group(3)
                        if new != r[se_col]:
                            r[se_col] = new
                            touched = True
            if touched:
                plines[start:i] = render_table(rows, aligns)
                changed = True
            continue
        i += 1
    text2 = "\n".join(plines)
    text2, n1 = re.subn(r"\*\*[\d,]+ episodes total\.\*\*", f"**{fmt_num(total)} episodes total.**", text2)
    text2, n2 = re.subn(r"\*\*[\d,]+ items total \([\d,]+ movies?, [\d,]+ episodes\)\.\*\*",
                        f"**{fmt_num(total + movies)} items total ({fmt_num(movies)} movies, {fmt_num(total)} episodes).**",
                        text2)
    if text2 != text:
        page_path.write_text(text2, encoding="utf-8")
        return True
    return False


# ------------------------------------------------------------ commands ----

def cmd_update(args):
    cfg = load_config()
    tvm = TVmaze()
    cache, report, changes = {}, [], []
    now = now_utc()
    today = now.date()
    for rel, lcfg in cfg["lists"].items():
        if args.only and rel not in args.only:
            continue
        path = REPO / rel
        if not path.exists():
            report.append(f"`{rel}` is in config.yml but not in the repo.")
            continue
        res = update_list(path, lcfg or {}, cfg, tvm, cache, today, now, report)
        if res:
            changes.append(res)
            print(f"updated {rel}: {res['before']} -> {res['after']}", file=sys.stderr)

    # Shows that ended while their wiki page still calls them running.
    if args.wiki_dir:
        wiki = Path(args.wiki_dir)
        not_ended = {str(x) for x in (cfg.get("still_running") or [])}
        for rel, lcfg in cfg["lists"].items():
            page = (lcfg or {}).get("wiki")
            if not page or not (wiki / page).exists():
                continue
            for line in (wiki / page).read_text(encoding="utf-8").split("\n"):
                m = ROW_LINK_RE.search(line)
                if not m or not line.startswith("|"):
                    continue
                srs = cache.get(m.group(1))
                if srs and srs.status == "Ended" and m.group(1) not in not_ended and re.search(r"\|\s*\d{4}–\s*\|", line):
                    report.append(f"Wiki `{page[:-3]}`: {srs.name} has ended on TVmaze, but the page still shows it as "
                                  f"running. Update its Years column and the \"still running\" sentence.")
    check_sources(cfg, args.state_dir, report)

    # Write outputs.
    body = []
    if changes:
        body.append("| List | Change | Episodes |")
        body.append("| --- | --- | --- |")
        for c in changes:
            parts = []
            for name, keys in c["added"].items():
                parts.append(f"added {name} {ranges(keys)}")
            for name, keys in c["filled"].items():
                parts.append(f"titles for {name} {ranges(keys)}")
            if c["moved"]:
                parts.append("upcoming episodes re-ordered by air time")
            body.append(f"| `{Path(c['file']).name}` | {'; '.join(parts)} | "
                        f"{fmt_num(c['before'])} → {fmt_num(c['after'])} |")
    Path(args.summary).write_text("\n".join(body) + ("\n" if body else ""), encoding="utf-8")
    seen, uniq = set(), []
    for r in report:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    Path(args.report).write_text("".join(f"- [ ] {r}\n" for r in uniq), encoding="utf-8")
    print(f"{len(changes)} list(s) changed, {len(uniq)} item(s) need a decision", file=sys.stderr)


def cmd_wiki(args):
    cfg = load_config()
    wiki = Path(args.wiki_dir)
    report, changed = [], []
    for rel, lcfg in cfg["lists"].items():
        page = (lcfg or {}).get("wiki")
        if not page:
            continue
        if not (wiki / page).exists():
            print(f"wiki page missing: {page}", file=sys.stderr)
            continue
        if sync_page(wiki / page, REPO / rel, report):
            changed.append(page)
    for p in changed:
        print(f"updated wiki {p}")


def cmd_mode(args):
    until = load_config().get("approve_until")
    if isinstance(until, str):
        until = dt.date.fromisoformat(until)
    print("pr" if until and now_utc().date() <= until else "direct")


def cmd_ack(args):
    report = []
    check_sources(load_config(), args.state_dir, report, ack=True)
    for r in report:
        print(r, file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("update")
    u.add_argument("--summary", default="summary.md")
    u.add_argument("--report", default="report.md")
    u.add_argument("--wiki-dir")
    u.add_argument("--state-dir")
    u.add_argument("--only", nargs="*")
    w = sub.add_parser("wiki")
    w.add_argument("--wiki-dir", required=True)
    sub.add_parser("mode")
    a = sub.add_parser("ack")
    a.add_argument("--state-dir", required=True)
    args = p.parse_args()
    {"update": cmd_update, "wiki": cmd_wiki, "mode": cmd_mode, "ack": cmd_ack}[args.cmd](args)


if __name__ == "__main__":
    main()
