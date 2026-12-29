# panther-ivy-plugin

A Claude Code plugin for authoring and verifying formal Ivy protocol specifications. This file is
the canonical glossary: when a term here conflicts with wording in a skill, a rule, the README or the
user guide, this file wins and the other should be corrected.

It currently covers the **navigation vocabulary** — how a user asks for work and how the plugin
reports what it is doing. Other domain areas (the Ivy language itself, most of the adversarial
gates) are not glossaried yet; add them here as they are settled, never in a skill. The first gate
terms — how a gate's three critics are counted — are under "How a gate's critics are counted". The
layer template's terms are under "How a protocol model is laid out", and the terms for Ivy code in
shipped text under "Ivy code in shipped text". What counts as shipped, and the two installs a
user can run, are under "What ships, and to whom". What shipped text may contain is under "What
shipped text may say". What a commit to this repository must pass is under "What a commit to the plugin
must pass".

## Language

### How work is asked for and reported

**Intent**:
A bounded, documented thing a user asks the plugin to do, stated in their own phrasing. The plugin
classifies an intent and routes it; a user never names a destination.
_Avoid_: task (taken by study participants' tasks and by Claude Code's own task tooling), goal,
request, command.

**Workflow**:
The arc a piece of work follows from a stated intent to its completion. There are five — **build**,
**refine**, **review**, **triage**, **experiment** — and each has its own work steps, gate question
and completion state. A workflow is not a place: nobody navigates to one, and nobody picks one.
_Avoid_: mode, stage, activity, pipeline.

**Specialist**:
The agent doing the work at this moment: **builder**, **refiner**, **reviewer**, **experimenter** or
**triage**. A specialist stays active across turns and is re-checked every turn. Its name is shown to
a user as *state* — what is happening — and never offered as a choice. The status bar's `sp:` segment
names the specialist dispatched last in this window and marks it with `▸` while it runs; ` +N` counts
the other specialists still running. The segment also names **meta**, the agent of the maintainer
command, which is not a specialist.
_Avoid_: mode, agent (too general), role, worker.

**The loop**:
The plugin's per-turn procedure: read the turn, classify the intent, route to a specialist, run,
gate the result, re-check. It runs every turn, including turns where nothing changes.
_Avoid_: the orchestrator's workflow, the state machine, the dispatch pipeline.

**Orchestrator entry**:
The moment a session loads the orchestrator's body (`panther-ivy-plugin:ivy`) in its main thread,
by a `Skill` call or by the user typing `/ivy`. The entry promise says it comes before the
session's first ivy-tools call or `.ivy` edit, and again after a compaction. The hooks record it in
the side-state slot `ORCHESTRATOR_ENTERED`; until it is recorded, each prompt carries the **prompt
line** asking for it and the **backstop** denies a main-thread ivy-tools call or `.ivy` write. A
scope command the user typed (`/set-workspace`, `/clear-workspace`) is not an entry and needs none.
_Avoid_: activation (how the harness selects a skill is a different question), routing (what the
loop does after entry), loading a skill (any skill loads; only this one is an entry).

**Typed twin**:
The typed form of a request made in prose, `/ivy <intent> <protocol>`: the command the user could
have typed for what they asked. Since Workflow Navigation Landing 39 the model writes none; a prose
turn's first ivy-tools call is its classification row, and a hook shows the twin it carries,
`[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change it)`, before any work starts. Only
the five workflows' routes have one; a knowledge question, a change of workspace, a status or a
stop asked in prose has none. A "no" corrects it.
_Avoid_: echo (the hook's mechanism, not the thing shown), proposal (the line after a verdict that
suggests the next step), suggestion.

**Phase**:
A specialist's own internal step, numbered 0 through 7. The number recorded is that of
the last phase the specialist finished, written as a string; 0 means none is finished yet. One
exception: a builder that an owed gate stops in Phase 3 records 3, and its terminal line calls
that phase `INCOMPLETE`. Phases are a specialist's business; a user sees one only as progress,
never as something to set.
_Avoid_: step, stage, state.

**Stage**:
A numbered stage of a methodology — NCT's ten, NACT's nine, NSCT's eight. Stages are taught in the
manual and are never recorded as plugin state.
_Avoid_: phase, step.

**Step**:
An ordinary numbered step in a documented procedure, such as the nine steps of trace analysis or the
nine steps of the health runbook. A step is never a phase and never a stage.
_Avoid_: using it for either numbered ladder above.

### How a reply is shaped

Ruled by the Style composition map, ticket "What each surface owns" (2026-09-23). A reply is shaped
by two layers that compose, and each dimension of a reply has exactly one owner.

**Output style**:
The session-wide base that shapes every reply: its voice, its teaching floor, and how things are
cited and formatted. There is one, **Ivy Guided**. It names the dimensions it yields to a workflow
overlay. A user chooses it; it is not imposed. It shapes the main conversation only: a specialist or
a critic never sees it, and receives the formatting rules another way.
_Avoid_: style (alone), persona, mode.

**Workflow overlay**:
The per-workflow layer composed on top of the output style for as long as a workflow is active. It
owns the reply's verbosity, tone and structure, the sections a reply in that workflow must contain,
how tool results are presented, and the workflow's hand-off table. Only the loop reads it, never a
specialist. It opens by naming what it overrides, and it never carries a next step for the user.
There is one per workflow. Inside it, a section per specialist says how that specialist's returns are
shown, and the section for the most recently dispatched specialist is the active one. A session with
no active workflow gets no overlay.
_Avoid_: style overlay, mode overlay, workflow style.

**Hand-off table**:
A workflow overlay's list of which specialist the loop dispatches next, on which outcome. It informs
the loop's routing decision; it never makes it.
_Avoid_: pending dispatch, routing rules, transition table.

**Dispatch hint**:
What a specialist returns when its work needs another agent or the user's answer, since it can call
neither: `<intent>: <what to do>`, `ask the user: <question>`, or nothing. The orchestrator makes that
dispatch or asks that question, then dispatches the specialist again when its work is not done.
_Avoid_: return-and-ask, callback.

**Teaching floor**:
What the output style keeps whatever a workflow overlay says:
- the state-by-state walkthrough of a counterexample;
- a one-sentence gloss of an Ivy construct on first use;
- saying what a result means, not only what it reports;
- announcing an edit to a specification before making it;
- telling a counterexample to induction apart from a reachable state before calling it a defect.

A terse overlay is terse *around* the floor, never instead of it.
_Avoid_: base voice, minimum explanation.

**Verdict line**:
The one line stating how a verification or compile ended, in the outcome contract's own words (pass,
fail, vacuous, incomplete, error), or *unknown* when the result cannot be read. It says the same thing
in every workflow; how a workflow presents it is the overlay's business.
_Avoid_: rendered result, tool renderer, status line.

**Session summary**:
The account of a session, kept current at each turn end while the session touches Ivy and written a
last time when it ends: one section for each workflow the session ran, then a session-wide section,
which is the whole account when it ran none. Its file is named on the turn-end line. The model never
sees it.
_Avoid_: turn summary, stop summary, recap.

**Recovered result**:
An answer to a call of one of the 14 read-only ivy-tools taken from an earlier or concurrent run of
the same call, because that run kept its result and nothing the result is dated by has changed
since: the workspace's `.ivy` files and requirement manifests and the model's builds, or, for a
verification, the files it checked. It is that run's result, verdict included, and its reply header
names the run (**Recovered from**) and when it finished (**Completed at**). No work runs for it, so
the engine writes no journal row for it. A recovered verification carries the run's journal row ids,
and its warnings that a row was not journalled, only to a call of the run's own session and
`protocol`; any other call gets it without them. It says which run it came from, never that an
earlier reply was lost. With a `progress_retention` of 0 nothing is kept, so no answer is recovered.
_Avoid_: cached result (the verification cache's own), retried result, `recovered` (a coverage
diff's list of requirements newly covered).

**Progress record**:
One work item of the engine, as `ivy_status(mode="progress")` lists it: a tool call, by its call
id, or a job, by a stable id (`semantic_model`, `requirement_graph`, `index:<protocol>` or
`index:all` for a build of stored indexes, or a Language Server's own `compile:<file>`). It says
where it runs (this server, or the Language Server it delegates to), a call's arguments, its
phase from the closed set `queued`, `staging`, `running`, `reporting`, `done`, `failed` and
`cancelled`, a free-text detail, how long it has run and how much of its deadline is
left, and, in its notes, the facts it keeps beside them: the run a recovered call was answered from,
the delegating call a Language Server's record runs for, a call that was not sent to its host, a
compile cache hit, a superseded build, a build past its deadline, and how long a job waited before
it ran. A finished one stays listed for `progress_retention` seconds, 900 by default. Its phase is
not a specialist's **Phase**, and the record is not the workflow journal's `progress` row, which the
model and the hooks append to the journal.
_Avoid_: progress row (the journal's), task, in-flight entry; phase alone, for the record's.

### How a workflow ends, and how the journal says why

A value drawn from a fixed list is a closed vocabulary, whether a hook or the engine *computes* it or a
person or a model *picks* it; text a model or a person *authors* is free, sits beside a closed field,
and is never the verdict.

**Outcome**:
Why a workflow ended, recorded on its `workflow_ended` journal row by the clear itself — never
appended by hand. One of a closed set: **completed** (an ops-skill's terminal gate), **abandoned**
(a user or a specialist gave it up), **expired** (silent past the 2 h window and not this session's
own), **superseded** (a different workflow was set over it), plus **unspecified**, the fallback the
clear writes with a warning when its caller named none. Computed by the actor that clears; never
offered as a choice.
_Avoid_: result, status (taken by tool outcomes), verdict (taken by gates), reason.

**Reason**:
The closed-vocabulary word a hook or the engine attaches to *why* a row has the status it has —
`session_end.reason` (`clean_stop` / `stale_workflow`), `verify_result.reason` (the outcome
contract's taxonomy: `check_failed`, `timeout`, `empty_scope`, …). A reason is computed, enumerable
and enforced on write; it is never free text.
_Avoid_: using it for model-authored explanation (that is **detail**); cause, note.

**Detail**:
Free text a model or a person authored, riding beside a closed field to say more than the vocabulary
can — capped at 500 characters with a visible ` …[truncated]` marker, never dropped, never parsed by
a reader, and never the verdict. `workflow_ended.detail` and `progress.detail` are details.
_Avoid_: reason, message, summary (taken by `decision`).

**Turn end**:
The journal row the Stop hook writes when a turn ends while a workflow is active — `turn_end`, with
a closed `reason` of `clean_stop` or `stale_workflow`. One per turn, so a session leaves many; it
says nothing about the session ending. Named `session_end` until 2026-09-21: the old name is never
written again, and a row already on disk under it is read back as written.
_Avoid_: session end (that is the `SessionEnd` *hook event*, a different thing), stop.

**IUT verdict**:
What one run of a test against an implementation comes to, recorded on its `iut_result` journal row.
One of a closed set: **NO_VIOLATION_FOUND**, **NON_COMPLIANT**, **TESTER_CRASH**, **IUT_CRASH** or
**INCONCLUSIVE**. INCONCLUSIVE means this run did not test the implementation, and no violation or
crash was seen first: for example the tester never finished, it stopped on its own generator limit,
or it finished without exercising the behaviour under test. PANTHER's grade names the cause; the last
case is judged from the trace. Always qualified: a bare *verdict* is a gate's, and a **probe
verdict** has an INCONCLUSIVE of its own.
_Avoid_: verdict alone, outcome (why a workflow ended), status (a tool's), ABSTAIN (a gate verdict: a
trace review that cannot decide leaves the IUT verdict as it is).

### How a decision is recorded

*(Ruled by the Decision Provenance map, tickets 04, 05, 06, 07, 08 and 11, 2026-10-05. Decided, not
landed: nothing writes a determination yet.)*

**Determination**:
A question about how a protocol — or, in the plugin home, the plugin itself — is specified or
verified, together with how it was settled: the alternatives considered, the answer, who settled it,
why, and on what evidence. One question makes one determination. A routing or navigation choice is
not one, and a tool result alone is evidence until it settles a question someone posed. Kept in its
home and never rotated. The model writes its own determinations, and those a tool result settled,
through the record action, each gap it leaves opening a question ticket; the user's and a gate's are
written by the hooks that see them settle.
_Avoid_: decision (the journal event below), ruling (the maps' word for a question the user settled;
not a plugin term), decision record (the plugin's name for an ADR), resolution, verdict (a gate's),
outcome (a workflow's).

**Rationale**:
The decider's own reason for a determination's answer, in the decider's words. The argument made for
each alternative rides on that alternative and is never the rationale; a decider who gave no reason
leaves a rationale that says so rather than one borrowed from an argument.
_Avoid_: reason (a closed word a hook or the engine computes), detail (free text beside a closed
journal field), context (the free text of a `decision` event written before the pointer existed).

**Subject**:
What a determination is about: a requirement tag when there is one, otherwise a file and symbol,
otherwise a plugin topic. It is data inside the determination and the key that joins determinations
on one topic — never its address, which is its home. The file it names is stored relative to the
Workspace root when it lies under it, absolute when it lies outside; every writer places a file given
in another form (as given, from its last `protocol-testing/` segment, or under `protocol-testing/`),
writes one it cannot place as given, and says which to the asker.
_Avoid_: topic alone, target, destination (the home a row is filed in).

**Source stamp**:
The commit, the path within its repository and the dirty mark of the file a determination's subject
names, taken when the determination settled or its subject was last corrected; null, with the reason,
when that file cannot be found.
_Avoid_: AI stamp (the models and versions that answered).

**`decision` event**:
The journal row that points at a determination: a one-line gist and the determination's id, as an
index line points at what it summarises. The name predates the determination and is kept because
journal history stays as written; rows written before the pointer existed are free notes and are read
back as such.
_Avoid_: reading the row as the determination itself.

**Framing**:
What the asker attaches to a question when posing it, so that the question can become a
determination: that it is one, its subject, the home it names if it names one, and any discrepancy
the asker saw and is leaving open, which the question itself also states. It may also name the
reserved "Leave open" option, and, for an amendment, the determinations the question changes and
the option that withdraws them or corrects one's subject. A question put to the user without a
framing makes no determination. The question recorder writes the user's answer to a framed question
as a determination, and opens a question ticket instead when the user leaves it open or does not
answer it; a framing it cannot read is named on its line, and makes nothing. The orchestrator
attaches a framing to each specification or verification question it puts to the user, a
specialist's handed-back choice and the confirmation of a ruling given in prose included.
_Avoid_: declaration (an Ivy declaration, or a side-state slot's), metadata (where a framing
travels, not what it is).

**Settling moment**:
The point at which a determination's question is settled, and the only point at which the
determination is written: the user's answer, the user's confirmation of a ruling first given in
prose or found in history, the model's own choice, or the vote that completes a gate's fan-out. What
follows from it is evidence or an amendment, never a condition of writing it.
_Avoid_: turn (no turn owns a determination), consequence.

**Decider**:
Who settled a determination: the user, a gate, the model, or a tool. There is exactly one, the party
whose act is the determination's settling moment; whoever proposed the answer is read from the
alternative marked as recommended, never recorded as a second decider. A tool is the decider only
when its result settles a question someone posed. A gate decides only when its vote completes SOUND
or UNSOUND, since an ABSTAIN settles nothing. A question left open has no decider, and a question
the user delegates is settled later by whoever it was delegated to.
_Avoid_: attribution (ambiguous between this and Contribution), writer (who records a
determination, which for a tool is not its decider), author, actor, ruling (the maps' word for a
question the user settled).

**Contribution**:
Whose share a determination's answer is, read from its decider and from how the answer relates to
the alternative marked as recommended: human-authored (the user wrote their own answer),
human-chosen (the user picked an alternative that was not recommended, or one where none was),
human-ratified (the user took the recommendation), AI-settled (the model or a gate decided), or
tool-settled (a tool's result settled it). Derived and never stored, so it cannot disagree with the
determination it describes.
_Avoid_: attribution, decider (who settled it, not whose share the answer is), modification (what
the user changed in their own answer).

**Amendment**:
A change recorded on a determination after its settling moment, kept inside the determination: a
supersession, a withdrawal or a correction. Each amendment says who made it, when and why, and keeps
whatever it displaced, so nothing the determination ever held is lost; its standing (current,
superseded or withdrawn) is read from its amendments, never kept beside them. Evidence added later is
not an amendment, and neither is a determination's first write. A session's amendment names
that session on each record it wrote: the determination it amends, each determination a
supersession names, and the question ticket a withdrawal reopens (the first, when it reopens
several).
_Avoid_: edit, revision, update, correction (one kind of amendment).

**Supersession**:
A later determination answering the same question again, naming the determinations it supersedes;
each one named records that it was superseded, and by which. Only a determination not already
superseded can be named, so an answer never forks; a withdrawn one can, which gives its reopened
question an answer. The user may supersede any determination, and any other decider only one of its
own kind, except that the model may supersede an answer the user wrote themselves, which is how a
deferral or delegation the user typed is settled.
_Avoid_: replacement, override, superseded (as a workflow's outcome: a workflow another was set over),
attempt, retry, iteration as relations between determinations (a retry with new output is a
supersession; the refine loop's fix-attempt counter counts fix tries on one test file and is a
different thing).

**Withdrawal**:
An amendment that takes a determination's answer back with nothing in its place, so its question is
open again. It is final: the answer returns only through a supersession of the withdrawn
determination. It carries the withdrawer's rationale, or says that none was given. The question
ticket whose close cited the withdrawn answer is reopened, or, when none did, a new one is opened.
The model withdraws only its own determinations.
_Avoid_: retraction, voiding, leave open (the reserved alternative, which settles nothing and changes
nothing).

**Correction**:
An amendment that fixes a determination's subject without touching its answer, keeping the subject it
replaced. The subject is the only part a correction can reach, because it is the asker's text; the
source stamp is taken again from the new subject's file, the stamp it displaced kept beside the
displaced subject. Everything else a hook computed stays as written, and so does a discrepancy the
decider saw in the question.
_Avoid_: amendment (the general term), edit, fix.

**Citation**:
One piece of a determination's evidence: a closed kind, a pointer that names the store and home it
points into, and a free note. A citation of a journal row carries a copy of that row as it stood when
cited; one that does not resolve when written is kept and marked unresolved. Every writer resolves
each pointer as it writes it: a certification check through the one citation it rests on, marked on
its own citation; a question row cited by its row id alone, as the engine cites the user's answer,
once the stamping hook has named the session whose Question record holds it; and a pointer a
hook writer had no time left to read is marked unresolved for that reason. Whether the evidence
was run, read or reported is read from its kind, never stored.
_Avoid_: evidence path (a specialist's returned path:line list), server evidence, reference, source.

**Certification check**:
One of the five checks AI-generated output must pass (compilation, traceability, consistency, expert
review, test execution), and what a determination records about it: the result in the words of
whoever ran it, or "not verified" and why; who ran it, under what access, by what method; any
anomaly. A determination citing AI output carries all five: the writer records each check it was
given and writes "not verified: not run at settling" for the rest. Each check has fixed runners
(only a tool compiles and executes tests, only the user gives expert review); a check claimed by
another runner is written "not verified: <runner> may not run" that check, its claimed result not
kept. A later outcome is appended to the determination as late evidence.
_Avoid_: outcome (a workflow's), result, finding (it has a severity), check alone (ivy_check, the
tree check).

**Traceability chain**:
How a requirement is followed to the evidence that it holds: from its RFC section to the Ivy
predicates that formalise it, then to the test scenarios that check those predicates, and on to each
scenario's verdict. It is the test-coverage evidence (ATE_COV) a Common Criteria evaluator reads. The
record holds it as two halves, the specification link and the test link, joined through the
determination's subject. There is no traceability field: each half rides the certification check
that covers it.
_Avoid_: traceability alone (the certification check, or this chain), trace (a counterexample's, or
an implementation run's), chain alone (a determination's supersession chain), traceability matrix (a
view drawn from the chain).

**Specification link**:
The first half of a traceability chain: from a requirement to every Ivy predicate site tagged with it,
each marked as an exact or a prefix match, and as vacuous when its predicate asserts nothing. The
traceability check carries it, naming every site beside a pointer to the result of whoever ran the
check. It is the functional-specification evidence (ADV_FSP).
_Avoid_: coverage (a figure computed over many requirements), annotation (the bracket tag itself),
mapping.

**Test link**:
The second half of a traceability chain: from a predicate site to the test scenarios that check it,
and each scenario's verdict. The test-execution check carries it, naming the test entry point beside a
pointer to the run's preserved output. Which sites a test checks is worked out, never stored: a site
counts when it lies in the test entry point's include closure at the commit the test ran at, and a
site that moved since the traceability check named it is marked. It completes the chain and is no
evidence class of its own.
_Avoid_: test coverage alone, test trace, current test file (the file this session last edited).

**Preserved output**:
Raw text kept whole and never rotated, named by its content digest: a prompt, an AI output, an
agent's reply, a tool's output or a derivation dossier. A citation carries its digest and size, so
the text it names cannot change underneath it. Every run of `ivy_verify`, `ivy_compile`,
`ivy_iut_test` and `ivy_coverage` keeps its whole output as one, in the home its `protocol` names,
and its result's `preserved_output` gives the digest, or says why nothing was kept. The user's
prompt for each turn, and the dispatch prompt of each plugin specialist or critic, is kept as a
prompt in the home whose workflow flag the session owns; a session that owns none keeps no prompt.
In a gate fan-out that settles a specification or verification question, each critic's reply is
kept as an agent's reply at its own return, and the file a modelling or test-spec gate judged is
kept as an AI output when the vote completes; a verification or trace-analysis gate's dispatch row
carries the judged run's preserved output, which its determination cites.
_Avoid_: artifact (a gate's judged path), raw output (a tool result's truncated field), log,
attachment.

**Derivation dossier**:
A home's determinations, optionally narrowed to one effort or to one subject prefix, reproduced word
for word by the engine for a reader who has never seen the harness: each subject's current answer,
then every determination on its chain oldest first, with what each cites reproduced beside a caption
naming its source, every gap marked where it occurs, and the home's open tickets listed as its
limitations, together with what the record cannot see. No model writes any of it. Every pointer is
read again when it is written, so a citation whose target has gone since reads "unresolvable now",
apart from one already unresolved when it was cited. Each reproduced block is compared byte for byte
with its source, and the header says how many matched. A preserved output larger than 64 KiB is
carried beside the dossier rather than reproduced in it. Each run is kept as a preserved output and
copied, with the preserved outputs it references, into a dated directory in its home.
_Avoid_: spec (an Ivy specification, or a design spec), summary (the Session summary), report (the
Standing report, which serves the session and the user), collapse (the act, not what it emits), pack,
attachment.

**Record lock**:
The one lock a home has for its determinations, tickets and efforts: the sidecar `records.lock` in
its `.panther-ivy/`, named the same by the hooks and by the engine and held for every write of one
of them. It is taken before the journal's lock, and a record's journal row is appended inside its
hold; a thread holding the journal's lock that asks for it, or a thread asking again for a lock it
holds, is refused at once rather than left waiting forever.
_Avoid_: claim (a session's hold on a ticket), journal lock (the journal's own sidecar), lock alone.

### How work is tracked across sessions

*(Ruled by the Decision Provenance map, ticket 09, 2026-10-05; Release by its ticket 12, 2026-10-06.
Landed in part: the engine's record action writes tickets and efforts, and a hook fills in the
session that acted and shows its claims on the status bar; no hook opens one yet.)*

**Effort**:
A piece of work too large for one session, run through the plugin's own workflows: a goal, the
tickets filed in it, its fog, and notes. The user opens and closes an effort, directly or by
confirming the model's proposal; the model then writes the act, citing the question record that holds
the user's answer, and an act made for the user that cites none is refused. An effort that still
holds an open ticket does not close. What it has settled, what is left and what it ruled out are read
from its tickets, never kept beside them. A build runs in a **build effort**, which the build state
names; the orchestrator asks the user to open it before it dispatches the build, since a specialist
cannot ask.
_Avoid_: map (the hand-run wayfinder maps, which are not efforts), track (the hand-written
`build-state.yaml` word that efforts replace), workflow (one intent's arc; a workflow run is how a
work ticket gets done), project.

**Ticket**:
One unit of tracked work sized to one session, in an effort or loose in its home. A ticket is a
**question** (settled by a determination), **research** (answered by findings, which are evidence
and not a determination) or **work** (done, with its evidence cited). It is opened on purpose, or by
the plugin itself when a question settles nothing, a determination is withdrawn or leaves a gap, a
gate marks a defect, or work is deferred. A ticket opened on purpose may name its subject and cite
the files it came from, each at the commit that held it.
_Avoid_: task (taken by study participants' tasks and by Claude Code's own task tooling), item,
issue, step (a documented procedure's).

**Blocker**:
A ticket another ticket waits on, in any home, named by its home and id. A ticket is blocked while
any of its blockers is not closed.
_Avoid_: dependency (the hand-written `dependency_order` blockers replace), prerequisite, parent.

**Claim**:
A session's record that it is working a ticket, with the clock time, made before its first write for
the ticket. A session that plans the ticket in plan mode, where nothing may be written, claims right
after the plan is approved, before any other write, and while it plans tells its peer sessions by
message which ticket it is planning. A ticket has at most one claim, and a blocked or closed ticket cannot be claimed; a blocker that cannot
be read counts as not closed. A claim never expires: it ends
only when the ticket closes or the claim is released, and an old one shows its age. While a ticket
is claimed, only its holder or the user may release it, close it, add a note to it or amend it: the
plugin refuses any other session's such act before it reaches the engine, and lets an act through
when the claim's holder is not yet known. The engine cannot name the session that claims, so a hook writes it in
right after the claim; until then the claim names no session. The claiming session's status bar
shows the ticket as `tk:<home>/<id>` until the claim ends, whatever the ticket-claim option says,
and a claim the user ends is cleared from its holder's bar too.
_Avoid_: lock, assignment, ownership (a workflow's, which a session's own flag settles).

**Release**:
A session's explicit end of its claim on a ticket without closing it, with a note saying what landed
and what is left; a release with no note is refused. The ticket returns to the frontier, and the next
session to take it claims it afresh. When a session clears its workflow, it is told each claim it
still holds, so it can release or close it before its turn ends; the clear itself goes ahead.
_Avoid_: hand-off (the hand-off table's, between specialists inside one turn), pending dispatch (a retired
journal event), unclaim, yield.

**Close**:
The explicit act that ends a ticket, by the session holding its claim or by the user: who closed it,
when, one of **done**, **out of scope** or **abandoned**, free detail, and citations. A question
closed as done cites the determination that settled it; research closed as done cites its findings;
either closed as done with nothing cited is refused. Withdrawing that determination reopens the
question.
_Avoid_: outcome (why a workflow ended, computed by the clear), reason (computed by a hook),
resolution, settling (a determination's).

**Standing**:
Where a determination or a ticket stands, read from its own history and never kept beside it. A
determination is current, superseded or withdrawn. A ticket is open, blocked, claimed or closed; a
work ticket kept open past its gate is also marked deferred, with the date. Only the user defers, and
only a work ticket. The deferred site in a model then carries one `# DEFERRED t-<id>` line naming that
ticket and nothing after the id.
_Avoid_: status (taken by tool outcomes), state, phase, stage.

**Frontier**:
The tickets of a home or an effort that are open, not blocked and not claimed: what a session can
take now. Read from the tickets, never kept.
_Avoid_: backlog, queue, next steps.

**Fog**:
Free text on an effort naming work it can tell is coming but cannot yet phrase as a ticket. Fog
becomes tickets as other tickets close. Work ruled beyond the goal is not fog; it is a ticket closed
out of scope.
_Avoid_: backlog, TODO, gap (what a determination leaves unspecified, which opens a question
ticket).

**Standing report**:
What a home answers, for a session or the user, when asked what is still undecided there, what is
still to do and who decided the rest. It lists the open question and research tickets with each open
effort's fog, then the open work tickets, then each subject's current answer with its decider and
contribution. A gate's latest determination is listed once per subject and gate, with how many came
before, and marked when the file it judged has changed since; two current answers on one subject
are listed together as a prompt to check, never as a verdict. It is worked out afresh every time it
is asked and never kept. It can be narrowed to one effort, whose answers it reaches only through the
closes of that effort's question tickets, and a limit shortens a section while saying how many lines
it left out. It always says what it cannot see (questions asked without a framing, determinations
refused because they named no home, questions dismissed in a session that ended without its end
hook, and rulings and gate verdicts from before the record began) and how much its home's store of preserved outputs holds.
_Avoid_: status report (status is taken by tool outcomes), summary, ledger (the injection record),
PROJECT.md (which says where a workflow is, not what is undecided), index (an effort's list of its
tickets).

### Where a journal row goes

Ruled by the Journal and Observability Integrity map, ticket 06 (2026-09-21), landed by ticket 16
(2026-09-22): a row is filed by the workflow it belongs to, never by where the model happened to be
looking.

**Home**:
The directory whose `.panther-ivy/` holds a workflow's flag and journal: a protocol directory, or
the plugin home for work that concerns no protocol. Its four record directories (`determinations/`,
`tickets/`, `efforts/` and `preserved/`) are tracked in git, so a committed record survives a clean;
everything else under `.panther-ivy/`, temporary files and lock sidecars beside a record included,
is ignored.
_Avoid_: protocol dir (that is one kind of home, not the concept), location, target.

**Plugin home**:
`protocol-testing/.panther-ivy/`, addressed as `protocol="plugin"`. Plugin self-maintenance keeps
its flag and journal there; it has no PROJECT.md.
_Avoid_: meta home (**meta** is the workflow's name, not the home's address), root, workspace home.

**Destination**:
The home a row is filed in: the home of the workflow it belongs to — the protocol a writer names,
or the flag this session owns — never derived from the workspace selection, and never from the
path of the artifact the row is about.
_Avoid_: resolution (an implementation word), routing, fallback.

**Workspace**:
The engine's include scope and the statusline's partition key, chosen by each session for itself;
a scoping setting, not an attribution. Selecting one says what that session's tools look at, not
whose work a row is. A session that has never chosen starts from the **starting workspace**.
A session's choice is a file in its Session folder, written by its own MCP server and read by its
own hooks; a peer session's switch changes neither.
_Avoid_: active protocol, current protocol, context.

**Starting workspace**:
The workspace a session starts with when it has chosen none of its own: the one the user names in
a plugin option, the same for every session of that user, or none. A session's own choice, and
its clearing of one, last across its launches; the starting workspace is read only by a session
that never chose.
_Avoid_: default workspace (`default` names a partition, and an option has a default of its own),
last selection.

**Workspace root**:
The directory that holds `protocol-testing/` (in PANTHER, `panther_ivy/`); its real path keys the
statusline cache. A protocol directory is never one, even with its own `.ivyworkspace`. The
exceptions, for hooks and servers alike, are a start inside a protocol directory of a `panther_ivy`
checkout outside PANTHER and a start four or more levels below `protocol-testing/`: there the
protocol directory is the root.
_Avoid_: project root, ivy root.

**Statusline section**:
One named piece of what the status bar shows. A hook names a section; which file it is in, whether a
write stamps it, whether it may be provisional and what a new launch does to it belong to the
section's entry in the catalogue, never to the hook. The renderer keeps its own copy of the filing.
_Avoid_: segment (what the bar draws from it), cache key, field.

**Partition**:
One of a workspace's statusline cache files, where the per-protocol section is filed: one per
selected group, and `default` for a session that has selected none. A session's own statusline files
are not partitions and are not in the cache: they are in its Session folder (see **Session section**).
While the session's own file is readable, an unreadable partition blanks only the workflow segment on the bar.
_Avoid_: bucket, cache file.

**Session section**:
A statusline section that describes this session's own state, filed in the session's statusline
file in its Session folder, whatever workspace is selected. Three describe its servers: `mcp`, `lsp`, and `model`, the MCP
server's semantic model. A fourth, `claim`, names the tickets the session holds, each entry
naming its source. The hand-run wayfinder maps under `.scratch/` are one source, read behind the
plugin option `enable_ticket_claim`; the plugin's own record of tickets is another once
something writes it. The section is absent when the session holds none. A fifth, `selection`,
holds the **workspace** the session has selected: its `group` (empty for none) and how it was
set; the session's hooks write it at session start and after every `ivy_workspace` call, and the
renderer takes its partition key from it. Each session runs its
own servers and
holds its own claims, so two sessions of one workspace keep two answers; the hook review's ruling
that the server sections were workspace-wide is reversed for them (statusline-renderer map,
ticket 10). A new launch of the same session starts with no server section, and still holds its
claims.
_Avoid_: private section, overlay section.

**Launch**:
One start of Claude Code under a session id; a `--resume` begins a new launch of the same session.
A `/clear` is not one: it starts a new session, under a new id, in the same Claude Code process.
That process's servers either follow it or stay with the process: the MCP server is ended and
started again under the new id, and its Language Server keeps running as it was.
_Avoid_: run (an optimisation run).

**Server launcher**:
One of the two scripts that start a server the plugin runs: `scripts/start-ivy-server.sh` (the
ivy-tools MCP server and the Language Server) and `scripts/start-serena.sh` (Serena). Both source
`scripts/workspace-common.sh`, which asks the plugin's Python code for the workspace root, the
session id and the session folder, and each writes its own log.
_Avoid_: launcher alone (the session launcher and the Python launcher are other scripts), wrapper.

**Runtime directory**:
The one directory where processes that share no Session folder find each other: the Language Server's
pointer to its log, the MCP server's port file, and the hint naming the session that last started in a
workspace. The engine, the hooks and the server launchers each compute it the same way, so it is one
machine-wide directory, never a per-process or per-user temporary directory.
_Avoid_: temp dir, `/tmp` (its default, not what it is), Session folder (one session's own records).

**Stand-in**:
What a server launcher takes in place of the answer of a call it delegates to Python, when that call
fails: the bash walk for a PANTHER tree, then the start directory typed `fallback`; the start
directory's path as given; no session id; or the bash expression for the session folder. The
launcher's log names the failed call and its stand-in, then holds all of the call's error output.
_Avoid_: fallback (the type of a start directory with no workspace above it), bash fallback.

**Per-protocol section**:
A statusline cache section that follows the selected workspace and is filed under that group's
partition. There is one, `workflow`.
_Avoid_: group section, protocol section.

**Current test file**:
The .ivy file this session last wrote or edited in the selected workspace. The statusline marks it
when the file no longer exists.
_Avoid_: active test, focus file, test_file (its key in the file that holds it).

### Methodologies

**NCT**:
Compliance testing — does the implementation do what the standard requires?

**NACT**:
Security testing — what does the implementation do under adversarial input?

**NSCT**:
Simulation — how does the implementation behave in a modelled network?

### How a protocol model is laid out

**Layer template**:
The plugin's own convention for dividing a protocol model into layers: fourteen named layers, and
six named additions for protocols that need them. It is a vocabulary, never a checklist: a protocol
takes the layers it needs, and a model is not incomplete for lacking one. It is not part of NCT,
NACT or NSCT as published. Only its application, security, frame, packet and protection layers
follow a published structure, McMillan and Zuck's for QUIC. Its one list is in the
`specification-patterns` skill. Test specifications are not a layer; they include a model's layers
and exercise them.
_Avoid_: 14-layer template (fourteen is a count, not the name), NCT template, canonical template,
layer checklist.

**Layer**:
One row of the layer template: a named part of a protocol model, such as types, frame or entity
behaviour. A layer's number is a label and its place in a suggested build order, never a statement
of what depends on what; the include graph says that.
_Avoid_: layer alone for the engine's other senses, which are always qualified: a *staging layer*
is a directory the include resolver stages, and a *diagnostic layer* is one pass of
`ivy_diagnostics`. Never a model file: the old `layers` map in `build-state.yaml` was keyed by
file, test specifications among them, and a file is named by its path.

**Standard library**:
The Ivy files an `include` falls back to when the name is not in the working directory. The one the
plugin teaches, and judges its own statements against, is the source tree of the Ivy in the user's
PANTHER checkout. A released package's copy is a snapshot of it; where the two differ, the snapshot
is the one that is wrong.
_Avoid_: the installed package's copy as an authority.

### Ivy code in shipped text

**Snippet**:
An Ivy code fence in shipped text. Its fence says what it is: a complete file, a **fragment**, or a
block exempt from checking, with the reason.

**Fragment**:
A snippet that is not a complete Ivy file: declarations, a formula, statements or a monitor. It is
checked after being wrapped according to its kind.

**Failing example**:
A snippet Ivy must reject, shown with the message Ivy must give. It never shares a fence with the
correct form.
_Avoid_: counterexample (the verifier's: a state or trace that violates a property), anti-pattern
(a modelling or process habit), negative example.

### What the hooks put in front of the model

*(Added by the hook-to-tool-contract effort, ticket 08, 2026-09-10.)*

**Injection**:
One emit of `additionalContext` by one hook on one event. An injection has an
emission (did the hook write it), a delivery (did the runtime hand it to a model, and to
*which* model) and a size. The two are independent: a hook can emit an injection the runtime
never delivers, which is why the ledger records both.
_Avoid_: "context" alone, which also names the model's whole window; "message", which is the
user-facing `systemMessage` channel that never reaches the model.

**Ledger**:
The per-session record of injections, at
`.observability/sessions/<sid>/injections.jsonl`, written by `emit_hook_output`. It is the
*output* side of hook observability and sits beside — never inside — `observe.py`'s
`hook-events.jsonl`, which records hook *input*. The two cannot merge: each hook invocation is
its own process, so the observer cannot see what another hook emitted. A row names the agent its
hook's input names, and on a tool event it keeps the call's id, so an injection joins to its tool
call.
_Avoid_: "log", which in this plugin means the MCP/LSP server logs; "journal", which is
`.panther-ivy/workflow-journal.yaml` and records workflow events, not injections.
Unqualified, "ledger" means this one. The engine writes a second, unrelated one — always say
**fingerprint ledger** for that, never "the ledger".

**Result fingerprint**:
What one tool result was proved against: the verified file's SHA-256, hashed *before* the run, plus
an mtime for every file in its include closure. Written by the engine to
`<protocol>/.ivy-index/result_fingerprints.jsonl` — the **fingerprint ledger**, append-only, latest
record per key — and read by hooks. A fingerprint carries no result, so it can date a verdict but
never serve one; that is the distinction which keeps a stale PASS from being replayed. The key is
the four-part `(abs_path, isolate, action, seed)`, written `<abs_path> NUL <isolate> NUL <action>
NUL <seed>`; a two-part record from before the widening reads as that isolate with no action and
seed 0, and a record with an action is shown labelled "action A of isolate I", never as the
isolate's (Engine Landing 67 R5/R6).
_Avoid_: "cache", which is the engine's in-memory map keyed by the same `(abs_path, isolate,
action, seed)` and *can* serve a result; "ledger" unqualified, which is the injections one above.

**Index freshness** / **result freshness**:
The two questions a drift card answers. *Index freshness* is whole-protocol — does `.ivy-index/`
still describe this tree? *Result freshness* is per-file — is the last recorded result still about
the bytes on disk? Both grade `fresh | stale_minor | stale_major | absent` on changed files over
total at the engine's own 10% threshold, so a hook and `ivy_index(action="status")` cannot
disagree about the same tree. A change to the verified file itself is always `stale_major`,
whatever the ratio says. An index stored in another format or built for a protocol of another
name, or one for which a folder that can hold its files is excluded since its build or no longer
is, is `stale_major` whatever its files say.
_Avoid_: "stale" as a bare adjective — it hides which of the two subjects is meant, and which
grade. Never read `absent` as `fresh`: it means nothing was recorded, not that nothing changed.
Freshness is also **not** a verdict — a `fresh` INCOMPLETE is a timeout whose bytes have not moved.

**Non-plugin agent**:
An agent whose type is not on the plugin's roster and does not carry the `panther-ivy-plugin:`
prefix: another plugin's agent, one of Claude Code's own, or one the Workflow tool starts. The hooks
give it no contract and no line of its own. It is known by rule, never from a list.
_Avoid_: generic agent, built-in agent, outside agent.

**Default agent**:
The agent Claude Code starts for an `Agent` call that names no type: `general-purpose`. The hooks
name such a call by it, and treat it as a **Non-plugin agent**.
_Avoid_: unnamed agent, absent agent, unspecified agent.

**Hand-back**:
A subagent's final report delivered by its own hand-back call, not as the result of the dispatch that
started it. The dispatch's result then carries the whole report in `handbackReport.text` and, in its
`content`, only a pointer naming the subagent; the report is also kept in that subagent's transcript.
A reader of a reply reads the hand-back, never the pointer. An
agent that ends without one, such as a fork or a named teammate, is read from its last message.
_Avoid_: hand-off (a workflow passing to its next specialist), the pointer (the sentence in the
result that says where the hand-back went), return (the reply however it arrived).

**Resumption**:
An agent that has already returned, sent a message and run again under the same agent id and the
same transcript. It starts and stops again, and hands back again; the message's result carries the
pointer, not the dispatch's, and can come back while the agent still runs. A resumed gate critic
finishes the one vote it was dispatched to cast: its readable verdict takes the place of its own
unreadable vote, whether its round is still open or has closed, and never of a vote that already read
a verdict. It is counted when the critic stops, or at the message's result when its round has closed.
_Avoid_: retry and re-dispatch (a new dispatch, with a new agent id: a further voter), follow-up.

### What the hooks read from the engine's log

*(Added by the hook-to-tool-contract effort, ticket 19, 2026-09-18.)*

**Readiness sentinel**:
A bracketed token the engine writes to its own log, which a hook polls to infer the server's state —
`[MCP-READY]`, `[INDEX-MODEL-READY]`, `[MCP-PREWARM-DONE]`. It is the only contract between the two
repositories on this path, so each sentinel asserts exactly **one** outcome: a token logged on both
success and failure cannot be read, and its reader ends up matching message wording it does not own.
The pre-warm sentinels come at three levels — *start*, *stage* (one per stage: READY or FAILED for
a requested stage, SKIPPED for one that was not, logged at the thread's start) and *thread*
(exactly one per run: SKIPPED, DONE or FAILED). Only the stage-level model sentinels speak for a
model: READY says one exists, and the model's SKIPPED says none is coming, never that one exists;
DONE means every *requested* stage produced a value, which says nothing about a stage that was
switched off.
_Avoid_: "marker", which is the `[ivy-*]` prefix a hook prints for the user; "signal", which in the
readiness hook is one of the three numbered *ways* readiness is established, only one of which reads
a sentinel; "log line", which is the prose around the token and is never matched.

**Pre-warm**:
A server building its semantic model and its requirement graph in the background at start, before
any tool asks for them. Each is a *pre-warm stage*, not a methodology **Stage**; a pre-warm stage
that was not requested logs that it was skipped, and is built at the first tool call that needs it.
In the MCP server a pre-warm also covers the stored-index load: with no stage requested, the server
reads every protocol's manifest at start, loads nothing more, and loads its stored indexes at the
first call that needs them, unless a stored index is out of date or was built by another engine,
which pre-warms both stages. Both stages are off by
default; the plugin options `enable_prewarm_model` and `enable_prewarm_graph`, or
`IVY_LSP_PREWARM_MODEL=1` and `IVY_LSP_PREWARM_GRAPH=1`, turn a stage on; only the MCP server has
a graph stage.
_Avoid_: warm-up, preload; a bare "stage".

*(The four terms below were ruled by the hook-to-tool-contract effort, ticket 15, 2026-09-18; **Log owner**, the fifth, by its ticket 23 on 2026-09-23; **Log record**, the sixth, on 2026-10-29.)*

**Server evidence**:
Everything a hook can read about the MCP server's state without asking it: its readiness sentinels,
its PID files, its sidecar port file, and the LSP's indexed-file count. It is typed by *kind*: a
sentinel says the server reached one stage (tools registered, a model warm), a PID says a process is
alive, a port says a socket answers. It is never a verdict; each hook decides which kinds satisfy its
own question. Each server **Session section** (`mcp`, `lsp`, `model`) takes its value from this
evidence by one rule, whichever hook writes it: a reading, never a gate. It is *defined once*: every
hook that reads it goes through one module, which owns the
sentinels, the log paths it reads and the log-owner gate. Defined once is not read once — hooks that
fire together still each read the same files, in their own processes. The cleanup hooks keep their
own paths, because they sweep those files rather than read evidence from them.
_Avoid_: "readiness" for the whole of it (one hook's question, below); "health" (another hook's);
"state", which is the side-state family.

**Preflight chain**:
The three hooks that run before every ivy-tools call, each owning one question in escalating
severity: is the call *well-formed* (warns, never denies), is the server *alive* (denies hard), is
the index *ready* (denies, then degrades to an advisory). They share one matcher and nothing else.
_Avoid_: "the trio" or "readiness trio" — the three ask different questions, and the startup wait is
not one of them.

**Startup wait**:
The hook that blocks once at session entry, first for a short grace while this session's server
appears, then until it shows a real readiness signal, and never denies anything. It runs only with
a **Workspace root**. A different event from the chain, with different failure semantics. Its
budget is 10 s by default, and every wait it makes is charged inside it; the **Plugin option**
`startup_wait_seconds` can only shorten it, and 0 switches it off.
_Avoid_: calling it a preflight hook, or "the fourth link".

**Liveness** / **readiness**:
Two of the chain's questions, never one. *Liveness*: is there a server process to talk to — a live
PID, or a socket that answers? *Readiness*: can the index and the model answer — the LSP has indexed,
an offline index is usable, a model is warm? A live-but-not-ready server is a real state, measured
about ten seconds wide on a cold start, and a verdict that merges the two cannot express it. A
liveness that cannot be established is *undetermined* — not dead.
_Avoid_: "ready" for a server that is merely up; "down" for one whose liveness could not be checked.

**Relaunch**:
Claude Code starting a new MCP server for this session, on the next ivy-tools call, after the
previous one died. It does so in a headless session only: in an interactive one the tools are
missing until the user's `/mcp`. The session and its **Launch** are the same: nothing was resumed
and nothing was cleared. It is also not the user's own `/mcp` restart, which the user asks for while
a server may still be alive. A relaunch and a restart each leave a second PID file and a second MCP
log for one session.
_Avoid_: restart (the user's `/mcp`); reconnect; a new launch.

**Log owner**:
The server process that wrote a server log. A server log is named after its owner,
`ivy-<mode>-<timestamp>-<pid>.log`. A log whose owner is gone describes a *previous* server and
is not read. An owner that cannot be seen is *undetermined*, like any liveness that cannot be
established. Its log is still read, and a line built from it names the doubt; the statusline,
which shows a bare state rather than a line, is the one reader that does not.
_Avoid_: "writer" for a process that merely appends to the file; "stale" for a log whose owner is
only undetermined.

**Log record**:
One entry of a server's log: a timestamped header line naming its logger and level, and the
untimestamped lines under it, such as a traceback. Its level is the header's.

### What the hooks keep between processes

*(Added by the side-state deepening, 2026-09-16.)*

**Side-state**:
State a hook keeps for one session so that a later hook process can find it — a gate's verdicts so
far, whether the session has touched Ivy, which specialist a named dispatch was. It belongs to one
session and lives beside the journal, never in it; the ledger is one piece of it. A piece is either
*transient* (read back and overwritten by the session's own later hook runs, and of no use to
anything else) or a *record* (kept to be read later, as the ledger is). Both are kept in the
session's Session folder and last exactly as long as it does; nothing removes a transient sooner.
A transient that describes a launch's servers starts afresh at each new launch.
Say **session side-state** when the scope needs stating. *(Transients kept with the Session folder,
and defined by who reads them, by the Session Folder map's ticket 07, 2026-10-06; landed by
that map's tickets 22 and 23, 2026-10-07.)*
_Avoid_: "cache" (the engine's in-memory result map), "log" (the server logs), "journal" (the shared
workflow record, which is never side-state), "temp state", "scratch", "side channel".

**Slot**:
One named piece of side-state. A hook names a slot; where it lives, how it is guarded and when it
expires belong to the slot's declaration, never to the hook.
_Avoid_: state file, marker file, flag file (a flag is one kind of slot, not the family).

**Event log**:
A record-kind slot of side-state in which the observer writes a row for a hook event of a
session: which event fired, on which tool when there is one, and a short summary of what the
event's input said. It is `hook-events.jsonl` in the session's Session folder. It records what a
hook was *given*; the ledger records what a hook put in front of the model, and the outcome record
how each hook run ended. It is a stated subset, never the whole of a session: the observer is
registered for some tools only, and it writes no row when the input names no session. A row names
the agent its event's input names: the id and the type exactly as carried, each empty when the
input carries none.
_Avoid_: hook log, log (the servers'), journal (the workflow's record), ledger (the injection
record).

**Outcome record**:
A record-kind slot of side-state in which every hook run writes a start row and an end row saying
which hook ran, on which event, how it ended and how long it took. A start row with no end row,
older than the run's timeout, is the evidence a timeout leaves. *(Ruled by the hook review's
ticket 11, 2026-09-21.)* Each row names the agent its hook's input names, as the event log does.
_Avoid_: hook log; ledger (the injection record above, which says what reached the model, never
how a run ended).

**Unfinished run**:
A hook run whose start row has no end row and whose budget has passed (its registration's timeout,
or at SessionEnd the one budget those hooks share) — the shape a run killed by the runtime leaves
behind, since a hook cannot report its own timeout. It is a
*judgement about an absence*, so it is only ever made by something else, at a later moment: the
observer makes it at the next event of the session and records it as an `overdue` row naming who
judged it and against which budget. A run that carries an `overdue` row and an end row after it was
merely *late*. *(Ruled by the hook review's ticket 12, 2026-09-21.)*
_Avoid_: timed-out run, hung hook.

**Build state**:
The per-protocol record the build workflow keeps: the protocol, the methodology, when the build
started, and the build effort it works in. It lives in `<protocol>/.panther-ivy/build-state.yaml`,
written by the engine's `set_build` and read by the hooks. A build's plan and progress are not kept
here: each planned file is a work ticket in the build effort, build order is its blockers, and a file
compiled closes its ticket done, citing the compile. A `layers`, `decisions`, `tracks` or
`open_items` block written before stays exactly as written: a `set_build` that leaves it out keeps
it, and one that changes it, or names one the file never had, is refused. *(Ruled by the hook review's ticket 41,
2026-09-22.)*
_Avoid_: scaffold state.

**Session folder**:
The one directory that belongs to a session and holds what the plugin's hooks and servers write on
that session's behalf. A session has exactly one for each workspace root it runs under, whatever
workflow it runs and across every launch under that root. A launch that resolves another workspace
root has a folder of its own there, and reads nothing from the first. Each server writes into the
folder of the session it belongs to, whichever session asked
for the work: a tool call one session's server runs for another is recorded in the asking
session's folder by that session's own server, and the server that ran it keeps its own log of
the run. A file that belongs to one session and is kept anywhere else is an exception somebody
ruled. One server is such an exception without moving: Claude Code's Language Server belongs to
the Claude Code process that started it, and keeps writing into the folder of the session that
was current at its start, so after a `/clear` the session it serves has another folder.
The sweep removes it whole, never in part, so everything in it lasts exactly as long as it does,
except a kind that keeps a bound of its own: the oldest **full outputs** can go sooner.
Its files sit at its top level, one flat list, and are told apart by their names.
*(Named by the Session Folder map at charting, 2026-10-06; what it holds beyond the records and the
server logs is that map's to rule; removed whole, never in part, by that map's ticket 04 the same
day; kept flat by that map's ticket 13, 2026-10-08.)*
_Avoid_: observability directory (its name on disk, not the concept), session log directory (it
holds more than logs), session directory, home (a workflow's, which several sessions share).

**Question record**:
A session's record of the questions put to the user and the answers given, one row each time the
user is asked. A session has one in each of its Session folders, so one for each workspace root it
runs under, whatever workflow it was running. It says what was asked and what was answered, and
nothing about what that settled: it is
not a determination, and a row needs no framing. A question the user dismissed gets its row too,
written afterwards from the transcript, at the next prompt or at the session's end: it holds no
answer, is marked dismissed, is dated when the user dismissed it, and names the call it records,
so the call is never given a second row. It is not side-state, and *record* in its name is
the plain word, not side-state's record kind: it is kept for people and for a later reading of
history. One hook reads one row of it back: the question recorder, checking that a re-ask which
cites a row, by its id and its session's id, shows the user that row's question as the user saw it,
and keeping the citation only if it does. *(Named by the Session Folder map at charting, 2026-10-06;
ruled one per session and outside side-state by that map's ticket 03 the same day.)*
_Avoid_: question log (**log** is the servers'), ledger (the injection record), question ticket (a
**ticket** whose kind is question, which a determination settles), decision (the journal event).

**Full output**:
The file in a session's Session folder that holds the whole of the checker's output for a verify
result that does not carry it, because the result's raw output was dropped or cut. The result
names the file. It is named by its content, so the same output is one file however often it is
returned, and it is written by the session's own server, whichever server ran the check. It keeps
a bound of its own, under which the oldest are removed first, so one can be gone before its folder
is; running the check again writes it again. It is not a **preserved output**, which is never
rotated and is what a determination cites. *(Ruled by the Session Folder map's ticket 20,
2026-10-07; landed by that map's ticket 34, 2026-10-08, where the result's field naming it is
`full_output`.)*
_Avoid_: raw output (the result's field, which may be cut or absent), log (the servers'),
preserved output, verify log, output file.

**Question history**:
The question rows written before a session's questions went to its Question record, kept exactly as
written in the files they were filed in then: one in each workflow home that asked, and one at the
workspace root. It is not a Question record. Nothing writes to it once no running session uses a
plugin from before the per-session record, and nothing reads it but a person, a later reading of
history, or a writer resolving a citation of one row by its id. A session that asked both before
and after has rows in both. It exists only under a workspace root where the plugin ran before the
per-session record, and it lasts as long as that checkout. *(Ruled by the Session Folder map's ticket 05, 2026-10-06.)*
_Avoid_: question log (**log** is the servers'), archive (the journal's), old Question record (it
never was one).

**Sweep**:
The removal, at a session's start, of other sessions' Session folders. A folder goes whole or stays
whole. The sweep removes folders only while the Session folders of one workspace root together
exceed the folder cap, the least recently written first, and it never removes the calling session's
own folder, one written in the last day, or one the `by-start/` index does not list. Age alone never
removes a folder. A statusline per-session directory of the cache goes with its session's Session
folder.
_Avoid_: prune, purge, retention, reap; cleanup (the family of hooks the sweep runs in).

**Folder cap**:
The size the Session folders of one workspace root may reach together before the sweep removes any.
It is a plugin option, 10 GB by default. It bounds the folders together, never one folder. *(Ruled
by the Session Folder map's ticket 04, 2026-10-06.)*
_Avoid_: quota, budget (a hook run's time allowance), retention period (no age rule exists).

**Removal record**:
The sweep's record of each Session folder it removed: whose folder, when, how large, how many
question rows it held, and which session's sweep removed it. It is kept beside the Session folders
and not in one, because it belongs to no session. It is what tells a folder the sweep removed from
one that never existed. *(Ruled by the Session Folder map's ticket 04, 2026-10-06.)*
_Avoid_: tombstone, sweep log (**log** is the servers'), eviction record.

### What the hook review says about a hook

*(Added by the Hook Review and Repair effort, ticket 08, 2026-09-18.)*

**Registration**:
One command entry inside a `hooks[]` array of `hooks/hooks.json` — one script invocation the
runtime will make on one event for one matcher. A script registered under three matchers is three
registrations; a matcher group holding four commands is four. It is the unit every hook count is
stated in, and a count is meaningless without the date and the manifest it was taken from.
_Avoid_: "hook" for the count (a hook is the script, and one script can hold many registrations);
"entry" or "matcher" (a matcher group is one level up and can hold several).

**Hook verdict**:
The review's judgement on one hook script, one of exactly four words. *Sound*: it does what it
claims and the evidence agrees. *Defective*: it is measurably wrong. *Incomplete*: a job it states
is unfinished or deferred. *Unobservable*: no evidence surface can show whether it works — which is
a finding about the surfaces, not an absence of one about the script. A verdict names the state it
was read at, carries a confidence and a severity, and is never a bare word. The multi-lens review's
**lens verdict** reuses these four words for every lens.
_Avoid_: PASS / FAIL (a tool outcome), SOUND / UNSOUND / ABSTAIN (a gate verdict), and "reviewed"
without a verdict.

**Tree check**:
The static self-check that every script the manifest registers imports, and that no name any
hook script uses is undefined. It runs at every session start and again in the session that
edits a hook file, and it reports to the user and to the model. It never blocks: a hook it names
still runs and fails open.
_Avoid_: lint (the per-file style pass), health check (the engine's), self-test, smoke test.

**Broken tree**:
The state of the hooks tree in which the tree check has a finding — a registered script that
does not import, or a name a script uses that nothing defines. A broken tree is a window between
two saves in a shared checkout, not a bad commit (every measured instance was mid-edit), and
every session sharing the checkout is inside the window at once.
_Avoid_: inconsistent tree (keep "broken" for the reported state), crash (what one hook does
inside the window), dirty tree (git's word for uncommitted work, which is normal here).

**Silent broad handler**:
An `except Exception`, `except BaseException` or bare `except` whose body neither pushes a warning,
nor logs at WARNING or above, nor re-raises. Some still report another way, by what they return or
print; the others hide the failure they catch. Each one in the harness either stays, with the way it
reports or the reason it may not written down, or is to warn, narrow or go.
_Avoid_: "silent handler" alone (`silent` is also how an **outcome record** ends a run that emitted
nothing); swallowed exception.

**Crash guard**:
The catch around every hook's main function. An exception that escapes the hook is recorded as a
crash and reported, and the hook still exits cleanly: it fails open, so a broken hook never blocks
the event it is registered on. The handlers inside it, and the outcome record's own, are the last
line of defence: a failure there has no channel left to report on.
_Avoid_: wrapper.

**Session snapshot**:
An export of one commit of the plugin, taken from the plugin repo's `HEAD` when a session is
launched through `scripts/launch/ivy-claude`, that the session runs for its whole life. It lives at
`<PANTHER root>/.plugin-snapshots/<sha>/` and never contains an uncommitted edit, so a session
running one is outside every broken-tree window. Committing is promoting: the next launch takes the
new commit (ADR 0004). It is no checkout, so what it records names the commit its
`.session-snapshot.json` gives, clean, never the repository around it: a determination's AI stamp,
a plugin-topic source stamp and a dossier's `Plugin:` line.
_Avoid_: frozen copy (the GEPA harness's copy of the working tree, which can hold uncommitted
edits); **copied install** (the plugin in Claude Code's own versioned cache, which is neither
this nor the live tree).

**Live tree**:
The plugin's checked-out working tree, where edits land. It is inconsistent between the first and
the last write of a change that spans several files. A session runs it when launched with
`IVY_PLUGIN_LIVE=1` (a landing session), when the snapshot export fails, or when it was not
launched through `ivy-claude` at all, and the card's `Plugin:` line says which.
_Avoid_: working copy, dev tree, "the plugin" (ambiguous between this, a snapshot and a **copied
install**).

**Engine snapshot**:
An export of one commit of the engine package (`ivy_lsp`) that a server the plugin starts, and every
process that server spawns, runs from the server's start to its exit. The server's launcher takes the
engine tree's current commit when that server starts, exports it once per commit to
`<PANTHER root>/.engine-snapshots/<sha>/`, and puts the export first on the search path, so a pinned
server never runs an uncommitted engine edit. Committing is promoting: a server started after a
commit runs it, and one already running keeps its own. A server is **pinned** (it runs its
snapshot), **live by choice** (launched with `IVY_ENGINE_LIVE=1`, it runs the engine's working tree)
or **live after a failed export** (the working tree runs, and the launcher's log says why). With no
local engine tree a server runs a published release and has no snapshot (ADR 0008). Each server's
own start-up line names the commit and mode it runs, or that it was not told. `ivy_status` names the
commit of the server that answers and of the Language Server its delegated calls go to, and says
whether they differ; it never states a match it cannot establish. The session card names the mode,
the commit and the uncommitted engine file count of this session's MCP server.
_Avoid_: session snapshot (the plugin's own export, one per session launch); frozen copy (a copy of a
working tree, uncommitted edits included).

### What the multi-lens review says about an artifact

**Multi-lens review**:
A judgement of everything panther-ivy-plugin, ivy-lsp and the Serena fork's Ivy tools ship, artifact
by artifact, under seven lenses. It decides what is wrong and plans the repairs; it lands nothing
itself.
_Avoid_: review alone (the **review** workflow and its reviewer specialist), audit (the **audit
probe**), hook review (the earlier, hook-only effort whose verdict words it reuses).

**Lens**:
One question the multi-lens review asks of every artifact. There are seven: *delivery* (does it
reach the reader it is written for, when, and through which channel), *behaviour* (does it do what
it says), *best practice* (does it follow Anthropic's current guidance, size limits included),
*interconnection* (are its cross-references, single sources of truth and dependencies sound, and
does it duplicate or collide with anything), *audience* (is it written for an external user),
*Ivy-domain correctness* (is its Ivy content true), and *packaging* (should an install carry it).
_Avoid_: dimension, perspective, pass; check (a tool's word, and the tree check's).

**Findings ledger**:
The multi-lens review's record, one row per finding: the artifact, the lens, a verdict word, a
severity and a confidence. Severity is *high*, *medium* or *low*: the level of the case observed
comes first, and any condition that would change it follows. Confidence is *high* when the evidence
was observed (a tool output, a probe, a measurement), *medium* when it was read from source without
running anything, and *low* when it was inferred. A findings-ledger row is never printed as an
`ERROR:` or `WARN:` finding line: those lines are a specialist's reply format, and their
ERROR / WARNING / INFO severity is never the ledger's.
_Avoid_: ledger alone (the injection **ledger**), verdicts table, issue list.

**Inspection**:
The record that one artifact was read under one lens at one commit. It is what tells an artifact
judged clean from one nobody looked at: a lens with no finding means *sound* only where an
inspection says the artifact was read.
_Avoid_: coverage (RFC requirement coverage, which `ivy_coverage` measures), reading (the blind
read-back), "reviewed".

**Lens verdict**:
The judgement on one artifact under one lens, in the hook verdict's four words plus *not
applicable*. It is derived, never written by hand. A finding itself is only ever *defective*,
*incomplete* or *unobservable*, and the verdict takes the strongest of its findings' words in that
order, whatever their severities. With no finding, it is *sound* when an inspection covers the
artifact, and *not applicable* when the lens does not apply to that artifact's family or kind.
_Avoid_: PASS / FAIL (a tool outcome), SOUND / UNSOUND / ABSTAIN (a gate verdict), and "reviewed"
without a verdict.

### What ships, and to whom

**Shipped**:
Text that reaches an external user's machine through a supported install: the tracked files of the
plugin repo and of ivy-lsp in the user's PANTHER checkout, the Serena fork's Ivy additions (and
nothing else of the fork, which is upstream's), and every string the engine or those additions
serve. Shipped text is either **reader-facing** or **carried**. Text that exists only in pushed git
history, or only in untracked or ignored files, is not shipped.
_Avoid_: published (visible on GitHub, which history-only text also is), installed (one install's
files), released.

**Reader-facing text**:
Shipped text the product addresses to a reader: a component Claude Code loads, a string the engine
or the fork serves, or a document a user is sent to. It is written for an external user or for
their model. Whether it arrives is a separate question, the *delivery* lens's: reader-facing text
that reaches nobody is a finding, not carried text. One file can hold both kinds: a hook script's
injected strings are reader-facing and its comments are carried.
_Avoid_: delivered (an **injection**'s delivery is the runtime handing it to a model, which either
happened or did not); model-facing when the reader is a person.

**Carried text**:
Shipped text that nothing sends a reader to: tests, evaluation fixtures, backups, source comments,
design records. A user's model can still meet it through its own search of the checkout.
_Avoid_: dead, internal, unshipped.

**In-place install**:
The plugin loaded from the user's own PANTHER checkout, through a marketplace added from that
directory. Nothing is copied, so the plugin's directory sits under the user's working directory. It
is the install a user is meant to make, and the one a finding is judged on.
_Avoid_: dev checkout; **live tree** (the maintainer's working tree, where edits land).

**Copied install**:
The plugin loaded from Claude Code's own versioned cache, copied there from the GitHub marketplace,
by a user who still works in a PANTHER checkout. The copy can be a different commit from the
checkout's. A session with no PANTHER checkout runs neither install and is unsupported.
_Avoid_: installed copy, cache install; "the plugin" for either install without saying which.

**Plugin directory**:
The marketplace `source` directory: what a **copied install** copies and what both installs load. It
holds the product only, meaning what a component, a hook or a launcher runs and what a reader is sent to.
Maintainer material (tests, evaluations, maintainer scripts, audit reports) lives beside it in the
plugin repo. There it is **carried text** in the **in-place install** and absent from a copied one.
_Avoid_: plugin repo (the repository around it); plugin root, except as the value of
`${CLAUDE_PLUGIN_ROOT}`.

### What shipped text may say

**Authoring policy**:
The rules for what **shipped** text may contain. It binds **reader-facing text** and **carried
text** and nothing else: a commit message, or a file that is not shipped, is outside it.
_Avoid_: style guide (the output style shapes a reply, not a file), prose policy, hygiene rules.

**Motivation**:
A statement, in shipped text, of why a constraint or an instruction exists. It is in the present
tense and is true of the code, or of the reader's situation, today. It never says how the text or
the code came to be.
_Avoid_: rationale (the decider's reason for a **determination**'s answer), reason (a closed word a
hook or the engine computes), justification, explanation.

**Provenance note**:
Text that says where a line, a rule or a decision came from: the work item, plan or decision that
produced it, the session or run that measured it, a commit, or the date on which it was decided,
measured or landed. Shipped text carries none; a commit message is where it belongs. A changelog
entry and a decision record keep their own dates.
_Avoid_: citation (one piece of a **determination**'s evidence), attribution, source line.

**History note**:
Text that says what something used to be, do or say, or when it changed. Outside a changelog and a
decision record, which exist to say what changed and why, shipped text carries none. A name that is
no longer used, and that a reader can still meet, is given once, in the present tense, with the name
that replaces it.
_Avoid_: changelog (the file where a change a user can observe is listed), deprecation note, legacy
note.

**Historical document**:
A shipped document whose job is to say what was planned or found at one time: a plan or a
specification whose work is done, or a dated report. It is left as written, and no reader-facing
text sends a reader to it.
_Avoid_: decision record (an ADR, which the authoring policy binds), archive, legacy doc.

**Shipped-text lint**:
The test, one per repository, that reads every shipped file for what the **authoring policy** lets a
pattern decide, and fails on a hit. Two files sit beside it. The **baseline** lists the hits the
text held when the lint arrived; it only shrinks, and an entry that no longer matches a line fails.
The **allow-list** holds the reviewed exceptions, one line of text each, naming the exception it
claims; it is not debt, and an entry that no longer matches fails too. What a pattern cannot decide
is printed in a report and never fails.
_Avoid_: whitelist, ignore list, suppression.

### How a gate's critics are counted

*(Added by the Hook Review and Repair effort, ticket 42, 2026-09-23.)*

**Gate fan-out**:
The three critics dispatched for one gate in one turn, whose descriptions all name that gate. A
hook counts each return into that gate's tally and, on the third, writes the gate's one verdict and
tells both the user and the model the outcome and the next step. A launch, the `Agent` result of a
critic that runs in the background, is no return and no vote: that critic votes at its SubagentStop,
and when it is the third, only the user is told and the model reads the verdict in the journal. The
fan-out is the unit of one vote; three critics dispatched for two gates are not one fan-out. For the
five gates that judge how a protocol is specified or verified (exploration, modelling, test spec,
verification and trace analysis), each return also keeps its verdict line, its labelled reason, the critic's number and
model and its whole reply, and the vote writes what it settled beside the verdict: a SOUND or
UNSOUND vote is a determination the gate
decided, about the file the dispatch judged, and an UNSOUND one also opens a work ticket for each
distinct defect, a pattern at a place, that its replies cite; an ABSTAIN settles nothing and opens a
question ticket. A tally's home is the home of the dispatch it answers: the fan-out of a gate whose
dispatch was recorded before it opened is bound to that record, and its verdict and records go
there, whichever workflow is live when the vote closes.
_Avoid_: "the vote" (the rule applied to a closed tally, not the dispatch), "the critics" alone
(which does not say they belong to one gate and one turn), review (a specialist's work).

**Unreadable reply**:
A critic reply the tally cannot read a verdict from: one that gives no verdict of its own (a quoted
one does not count), including an empty reply, an empty hand-back, a hand-back the reader could not
find, a critic that did not complete, and a critic that errored; a launch is none of
these, nor is a critic in the background that stops with no report: that one gives no vote and no
violation, and its gate stays owed. The reply is recorded as `UNREADABLE`, counts as ABSTAIN in the vote, and is journalled as a
return-shape violation, so a fan-out whose three dispatches the tally records still closes on its third return.
_Avoid_: malformed reply (a malformed reply can still carry a token and be counted), missing vote
(it is a vote — an ABSTAIN), failed critic (the critic may have run to completion).

**Abandoned fan-out**:
A gate fan-out still missing a reply when nothing of it runs any more: its turn is over, usually
because it was interrupted, and no critic of it runs in the background or after a resumption. It gives
no verdict, and the gate stays owed; it is fanned out again from an empty tally. A prompt of the user
discards it, and both the user and the model are told; when the gate is fanned out again before that,
the new fan-out normally drops it. A fan-out with a critic that has not been seen to stop is not
abandoned, and a prompt of the user keeps it. Not every critic's end can be seen, so it counts as
abandoned at a prompt that finds no dispatch, resumption or vote of it in the last ten minutes. A
notice that Claude Code delivers as a prompt never discards one.
_Avoid_: stale tally, timed-out tally (time alone ends none: a prompt of the user or the gate's next
fan-out does), partial verdict (nothing is decided from it).

**Held gate**:
A gate on a protocol's work (plan fidelity, exploration, modelling, test spec, verification, trace
analysis; never the two that judge triage) whose fan-out for this session did not vote SOUND, and
whose question the user has not answered yet. It holds back specialist work on its protocol, and
only there, until the user answers accept or fix; the answer is journalled as the gate's verdict
with the vote `user`, and either answer releases the hold. A hold has no time limit. An UNSOUND
vote's GAP tickets outlast the answer: while one is open and not deferred, the gate itself may not
run again on the file it judged and its critics are refused; on another file it runs. A trace
analysis waits on every file, since each judges a new run. A ticket clears when it is closed after
the repair fixed its finding, or when the user defers it.
_Avoid_: blocked gate (the protocol's specialist work waits, not the gate), failed gate (an
ABSTAIN is not a failure), owed gate (an owed gate has not been fanned out yet).

**Knowledge capture**:
The gate that judges which candidate learnings in a home's journal are worth keeping. A candidate
learning is a journal row that records what a phase taught (a `candidate_learning` progress row,
written at a Knowledge Gate), an error, a fix attempt, or another gate's UNSOUND verdict; a
`decision` row is never one, since it points at a determination. When a **turn end** is written and
the journal holds fresh ones, the plugin
records that the gate is owed, and its **gate fan-out** runs on a later turn in which the loop has
no workflow to resume.
_Avoid_: G6 for what the gate does (it is the gate's id, in journal rows and hook lines);
"candidate" alone (also an optimisation candidate).

### How a tagged assertion is read back

**Read-back**:
A plain-prose rendering of what one tagged assertion literally asserts, written by an auditor that
sees only the comment-masked source and the event the assertion watches, never the RFC sentence, then
put to the user beside that sentence. The user's answer to that comparison, *matches*, *does not
match* or *unsure*, is kept with it for that one requirement, and goes when a new rendering takes the
place of this one. A covered requirement is *confirmed* when the user said that every current
read-back of it matches, *disputed* when one does not, and *unconfirmed* otherwise. A read-back is
held against the sources by keyword, predicate, the event it watches (`before send`) and the
if/else/while tests around it: it stops counting once one of them changes or the assertion loses its
tag. It is a rendering, never a verdict, and it changes no coverage figure.
_Avoid_: judged (it counted renderings, not answers), verdict (a gate's), faithfulness check.

### How a live session is probed

*(Added by the Workflow navigation effort, ticket 12, 2026-10-06.)*

**Wire probe**:
A scripted headless session launched from one case file and judged from what it left behind: its
event stream, its debug log, its transcripts and its scratch files. Nobody watches it run.
_Avoid_: probe alone where an **audit probe** could be meant, test (the pytest suite), eval, harness
alone (the hook-and-gate scaffolding).

**First-run probe**:
The wire probe that types the user guide's tutorial as a participant would, into a session that
never sees the guide, on a scratch copy of the demo protocol. Its PASS is the go for a change to
what a newcomer meets.
_Avoid_: acceptance probe (it names the job, and the acceptance surface also holds the audit
probes), tutorial test, smoke test.

**Probe verdict**:
What one wire probe comes to: **PASS**, **FAIL** (the plugin loaded and the run did not do what its
case expects: an expectation unmet, or a **recording error**), **VOID** (it says nothing about the
plugin, and is launched again) or **INCONCLUSIVE** (the turn cap or the clock ended it). Always
qualified: a bare *verdict* is a gate's.
_Avoid_: verdict alone, outcome (why a workflow ended), status (a tool's), ABSTAIN (a gate verdict;
a probe never abstains).

**Probe case**:
The JSON file that fully specifies one wire probe: what its session is sent, what is armed or killed
between turns, and what its probe record must show.
_Avoid_: case alone where a test case could be meant, scenario, fixture.

**Probe record**:
The directory one wire probe writes: its run file, event stream, debug log, stderr, scratch copy and
observability folder. With the session's transcripts, and for a case run in a live directory the
files its checks name there, it is everything its probe verdict is judged from; judging it again
launches nothing and costs nothing.
_Avoid_: run directory (a **run** is an optimisation), record alone (a side-state record), output
directory, results.

**Recording error**:
An error in the wire probe's own work after its first session started: a `KILL:` or `ARM` line it
could not perform, a write that failed, a bug in the recorder. The probe record is completed with
it, under `recording_error`, before the error goes on, and its probe verdict is FAIL unless a VOID
cause holds.
_Avoid_: harness error (bare *harness* is the plugin's scaffolding), probe error.

### Optimising the plugin's own text

*(The optimisation harness is not part of the published plugin; its words are kept because other
entries refer to them.)*

*(Added by the GEPA context-optimisation effort at charting, 2026-09-11.)*

**Surface**:
A bounded, extractable region of model-facing text with its own extractor, guards, dataset,
evaluator and audit set — a skill's description field, a tool docstring, one hook's injection.
_Avoid_: prompt (too narrow — a docstring is a surface), component; "region" names a slice
*inside* a surface, never the surface.

**Run**:
One optimisation of one surface under one locked configuration; it owns one output directory
and ends in a recorded decision.
_Avoid_: experiment (PANTHER's word), pipeline.

**Optimisation harness**:
The code that performs runs. Always qualified: bare *harness* already names the plugin's
hook-and-gate scaffolding.
_Avoid_: harness alone, pipeline, optimiser (that is gepa's search backend).

**Audit probe**:
A full headless session launched on one labelled row and scored from its transcript. A fidelity
check on a candidate, never the signal that selects one. The manual fresh-session *probe* is the
same measurement done by hand.
_Avoid_: eval (gepa's word for one judge call).

**Splice**:
Writing a candidate back into its surface's source through that surface's writer, on a branch,
for a human to approve.
_Avoid_: apply, deploy, merge.

### What a commit to the plugin must pass

**Commit guard**:
The two git hooks and the command under `.githooks/` that let one branch move only to content that has
passed the whole suite. The command (`group`) tests content beforehand and writes a **receipt** for it;
the git hooks only look the receipt up. It is off until a repository's git configuration names the
branch, so a user's copy never runs it. Always say "git hook" here: "hook" alone is a Claude Code hook.
_Avoid_: pre-commit, commit check, gate (a gate is an adversarial review).

**Receipt**:
The file that says that one content passed the whole suite, with the numbers of tests run and skipped. It
is named by the plugin's git tree and the engine's, not by a commit: a new message for the same content
needs no second run, and an engine that moved needs one. The receipt of one commit's own checks is a
different file: it never stands in for this one, and this one stands in for it.
_Avoid_: stamp (a source stamp or an AI stamp), verdict, determination.

### How a user configures the plugin

*(Added by the Statusline Repair effort, ticket 15, 2026-10-03, from ticket 16's ruling 8.)*

**Plugin option**:
A value the user sets for the plugin in Claude Code's plugin configuration. Each boolean one has an
environment-variable twin, and a value that moves the behaviour away from its default wins from
either (ADR 0005).
_Avoid_: userConfig entry (the manifest key that declares one), user setting (the user's own
`settings.json`).

**Performance profile**:
The plugin option that sets how much parallel work each server the plugin starts may do: `low`,
`balanced` or `high`. At `balanced` the servers keep their own defaults. A count a developer sets
in its own environment variable still wins for that count.
_Avoid_: worker preset, concurrency mode.

**Tool budget**:
The longest one ivy-tools call may run in the server that runs it. A caller's `timeout` above
the tool's budget is refused before anything runs. A plugin option stretches every tool's budget
together.
_Avoid_: timeout (the caller's argument), deadline (the model build's).

**RFC offline mode**:
The state in which the engine fetches no RFC from the network. Every tool that needs
an RFC's text or record is served from the cache or a local file, whatever the entry's
age, or is refused with an error that names the mode. The plugin option
`enable_rfc_offline` or `IVY_LSP_RFC_OFFLINE` turns it on.
_Avoid_: offline (alone); "offline index", which is about the index on disk, not the
network.

## Deliberate exceptions

These are exceptions on purpose: each was kept although a cleaner alternative was possible.

- **`triage` is both a workflow and a specialist.** The one place the two layers share a word.
  Coining "triager" was rejected as not worth renaming the triage agent and its dispatch table.
- **`idle` is a workflow value that names no arc.** It means no workflow is running, and it keeps
  every reader on a single code path instead of a null case.
- **`meta` is a reserved, non-routed value.** Plugin self-maintenance is stamped with it and is
  reachable by command, but it is not one of the five workflows a user can reach, and it is never
  offered as an intent.
- **`scaffold` survives in unrelated senses** — the pattern tool's scaffold mode, and "scaffolding"
  as an act — neither of which is a workflow or a specialist. The *workflow* formerly called
  scaffold is **build**, and its specialist is **builder**.
- **`mode` remains a parameter name on several MCP tools.** There it selects a tool's behaviour and
  has nothing to do with workflows. It is no longer a word for a workflow or a specialist anywhere
  else.
- **The journal's `workflow` key is authoritative for the workflow name**, and the active specialist
  travels alongside it rather than in that key. The two are recorded separately because a user is
  shown both.
