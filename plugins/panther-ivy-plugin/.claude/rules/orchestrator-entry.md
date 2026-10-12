<purpose>
**This is a maintainer reference. The operative copy is `skills/ivy/SKILL.md` § "The entry promise".**

Everything under `.claude/rules/` is delivered by a `paths:` glob, and a `paths:` glob fires on a
**Read of a matching file** — never at session entry, which is when an entry promise would have to be
read to be kept. Shipping the promise here alone would deliver a promise nobody reads, which is the
defect this plugin has already paid for three times (`plan-mode.md`, `gate-verdicts.md`,
`iron-laws.md` all claimed a delivery they did not have).

So this file states the promise for a maintainer settling an argument about what was owed; the
orchestrator body states it where it runs. Change both together.
</purpose>

# The orchestrator entry promise

Ruled by wayfinder map #3, ticket 02 (`.scratch/what-actually-fires/issues/`, at the worktree
root), 2026-09-10, across eight user decisions. Cited as text rather than linked: `.scratch/` is
untracked and worktree-local, so no committed relative link to it can resolve.

## The promise

> **A session that touches Ivy loads the orchestrator body once, at entry, whichever door it came
> through — and loads it again when the SessionStart primer re-fires after a context loss.**

Four clauses, each of which was a live ambiguity before it was ruled:

| clause | ruling | why it is not the obvious reading |
|---|---|---|
| **"touches Ivy"** | an `ivy_*` MCP tool call **or** a `.ivy` file edit (D4) | The antecedent is about *intent*, not about which tool opened the session. |
| **"whichever door"** | door-agnostic (D1, D3) | The promise is that the **body is loaded**, not that a particular tool was called. Half of the sessions that keep it were opened by another tool entirely. |
| **"once, at entry"** | once per session (D2) | A `Skill` invocation injects the body into context, where it **persists** — so entering once already satisfies `skills/ivy/SKILL.md`'s "load-bearing every turn". Measured: all 34 of 34 firing sessions invoked it exactly once, so the rival "every turn" reading has **zero** instances. |
| **"and again on re-fire"** | the SessionStart primer re-fire is the re-entry trigger (D2, D5) | The two readings diverge **only when context is lost**. The primer already re-fires after a compaction; ignoring it is now a named defect rather than acceptable behaviour. |

## What this promise is NOT

- **Not a claim about activation.** How the harness *selects* this skill is a separate question, and
  `skills/ivy/SKILL.md`'s `description:` is the surface that governs it. That string is deliberately
  **left unedited** by this ruling: separating the promise (what is owed) from the activation surface
  (how selection happens) is the confusion ticket 02 existed to resolve, and editing a string under
  measurement makes any later activation change uninterpretable.
- **Not a compliance rate.** The promise is kept in 33 of 51 sessions that touch Ivy — **64.7 %**.
  Never quote 68.6 % as compliance, and never quote the 18.4 % firing rate as though it answered this
  question: they have different denominators and answer different questions. Ask which question is
  being asked before quoting a number.

## Known defect class

The SessionStart primer **re-fires after `/compact` and is ignored**. That is the re-entry trigger
this promise names, so an ignored re-fire is a broken promise rather than a cosmetic miss. The 18
historical sessions carrying it are a **regression check, not a fix list** (D8) — do not go back and
"fix" them.
