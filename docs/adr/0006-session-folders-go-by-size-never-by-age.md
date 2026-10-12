---
status: accepted
date: 2026-10-07
---

# Session folders go by size, never by age

A **Session folder** (`.observability/sessions/<id>/`, or under `IVY_OBSERVABILITY_DIR`) holds what
the plugin's hooks and servers write on one session's behalf: the servers' logs, the event and
outcome records, and, once its own change lands, the record of the questions put to the user and
the answers given. The session-start hook `workspace/detect.py` removed another session's folder
seven days after its last write. That rule was written when a folder held logs. It became the rule
for the only machine copy of the user's answers the day those were ruled to live in the folder.

We decided that a Session folder is one unit that goes whole or stays whole, and that only size
removes one:

- The hook removes whole folders of other sessions only while the Session folders of one workspace
  root together exceed the **folder cap**, the least recently written first, and stops once the
  total is at or under the cap. Age alone never removes a folder.
- It never removes the calling session's own folder, one written in the last 24 hours, or one the
  `by-start/` index does not list. All three count toward the total. The hook writes the index
  link for every session, whatever the observability switch says.
- The cap is the plugin option `session_folders_cap_gb`: 10 by default, from 1 to 1000, in decimal
  gigabytes, fractions allowed. `IVY_SESSION_FOLDERS_CAP_GB` decides before the stored option when
  it is set. A number outside the range moves to the nearest bound; zero, a negative or a
  non-number is no opinion. No value turns the sweep off.
- Each removal appends a row to the **removal record**, `removals.jsonl` beside the folders. A row
  that cannot be written does not hold the removal back.
- A statusline per-session directory of the cache lasts as long as its session's Session folder.
- When the root the hook reads is not the root the session's records land under, it removes
  nothing and says so.

The same day a second decision was taken that this one makes safe: a session's transient
side-state moves into its Session folder and is kept exactly as long as the folder, so neither the
removal at session end nor the six-hour removal of other sessions' transients survives. Both of
those removals have ended; the move into the folder is a separate change.

## Considered options

**Keep an age rule.** Seven days since the newest entry, as before; thirty days; or seven days
with a cap beside it. Rejected for a size cap alone, which was chosen with its trade-off stated:
a quiet week keeps old logs, and a busy day removes yesterday's. The one-day floor below then
took the second half of that away.

**Remove a folder in part.** Sweep the bulky logs and keep the Question record; or copy the
question rows to one long-lived file per workspace and then remove the folder; or put the logs and
the records under two budgets. Rejected for the whole folder, chosen with its cost stated: older
answers exist nowhere, and a pointer to one dangles. Asked which files would stay if some did, the
user chose every record-kind file, so no one kind of record is singled out.

**Sweep nothing.** Rejected. The folders of the workspace this was decided in grew by about
99 MB a day.

**No floor, or a floor that asks whether the session's process is alive.** Rejected for a floor
of one day since the last write.

**A constant in the code, or a variable with no manifest entry.** Rejected for a plugin option
with a default. Defaults of 2, 5 and 20 GB were put beside 10.

**Remove a folder the index does not list, like any other.** Rejected: such a folder is counted
and never removed. So that this leaves the cap working for a session run with observability off,
the index is written whatever that switch says: the launcher opens a server's log in the session's
folder without reading the switch, and a folder with no link would never go. What is left without
a link is a directory somebody made by hand under `sessions/`, or one whose session start never
ran.

**Judge a statusline directory by the calling session's root.** One session's start walks every
workspace's cache and reads only its own root's folders, so this would let a session in one
workspace clear another's directories after a single quiet day. Rejected for the root stamped in
the directory's own file. Narrowing the walk to the calling workspace's cache was rejected too.

**Never remove a folder whose removal cannot be recorded.** Rejected: a full disk is the likeliest
reason a row cannot be written, and it would switch the cap off exactly then.

**When the two roots differ, sweep one of them anyway.** Either the root the records land under,
or the root the hook detected. Rejected: a destructive pass does not run on a root the session
cannot show it writes to.

**Let the larger of the two names win, or the stored option.** Rejected for the order the other
numeric options have: a value set for one run overrides the stored setting.

**Take any positive number as given.** Rejected for the clamp: no source can make the cap smaller
than 1 GB, so a slip of the hand cannot remove every folder older than a day.

## Consequences

**A session's records last exactly as long as its folder.** At the growth measured on 2026-10-06
a 10 GB cap keeps roughly a hundred days. Nothing holds an answer longer than its folder. A reader
that follows a pointer to a missing folder finds, in the removal record, that the cap removed it
and when, and not merely that it is absent.

**Nothing is removed for a long time, and old folders now exist.** The same workspace held
717.7 MB in 206 folders on 2026-10-07, about seven percent of the default cap. Anything that
assumed at most a week of folders is wrong from this change on.

**A session launched from an older copy of the plugin keeps the seven-day rule** for as long as it
runs that copy ([ADR 0004](0004-sessions-run-a-pinned-session-snapshot.md)): it still removes a
foreign folder a week after its last write, answers included.

**A lowered cap removes real records.** A test or a probe redirects both the Session folders
(`IVY_OBSERVABILITY_DIR`) and the statusline cache (`PANTHER_IVY_STATUSLINE_CACHE_ROOT`) before it
sets `IVY_SESSION_FOLDERS_CAP_GB`. Size is the sum of the files' sizes, so a sparse file takes a
probe past 1 GB without using disk.

**A folder with no index link stays until someone removes it by hand.** When such folders, the
caller's own and the last day's keep a root over its cap, the session-start line says the root is
over the cap and why.

**Another workspace that redirects its records looks folderless from here.** A statusline
directory stamped with a root is looked up under that root's `.observability/sessions`; only the
calling session's own root is looked up where its records really land. So the statusline
directories of a workspace that sets `IVY_OBSERVABILITY_DIR` go after a day when a session of
another workspace starts.

**The temporary fallback tree is never swept.** With no workspace root the folders are written
under the temp directory, and they last as long as the operating system lets them.

**Two sessions that start in the same instant can each record the same removal.** The pass takes
no lock across sessions, and the second finds the folder already gone.

**The pass costs a walk of every folder at every session start.** Measured on 2026-10-07: 16.6 ms
to size the 206 folders and 2,210 files above; on a synthetic root at the cap, 2,800 folders and
30,800 files, 257 to 286 ms when nothing is removed and 409 ms when a tenth of the root is. The
hook is registered with a ten-second timeout.

**The dead-workspace pass is unchanged**: a cache directory whose every stamped root is gone still
goes whole.
