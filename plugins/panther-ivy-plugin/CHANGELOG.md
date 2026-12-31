# Changelog

All notable changes to the `panther-ivy-plugin` Claude Code plugin are recorded here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

Some entries name files that are not part of the published plugin: the folder `evals/`, some tests, and three decision
records (0001, 0016, 0019).

## [Unreleased]

## [0.12.0] — 2026-12-29

### Added
- Tests read every statusline section back with the renderer's own shell functions, and show that a write waits for
  the lock of each of the three files.
- The tool catalog has the fourth mode of `ivy_readback`, `answer`, which keeps what you said of a read-back. The
  parameter guard knows the mode's `witness_hash` and `answer`.
- Tests compare the catalog's texts on read-backs, a view without its graph, the gate's includes, a faulty marker and
  a refused choice of workspace with the engine's own.
- **A prompt says that the hooks cannot start.** When `uv` stops naming a Python in the middle of a session, one line
  at each prompt tells the user and the model the cause and the command to run, until the hooks start again. Where the
  command only shows uv's error, or where a new session is needed, the line says so. Every other hook stays quiet. The
  answer comes from the hook command `prompt/orchestrator-entry.py`, whose limit is now 10 s.
- A commit guard for maintainers, off by default. Once it is on, a branch moves only to content that has passed the
  whole suite against the engine's committed code, and each new commit must have passed its own checks. Any other
  commit or fast-forward is refused at once, with the one command that tests it. The scripts are those of `ivy-lsp`;
  the README says how to switch the guard on and off.
- The glossary gains **Commit guard** and **Receipt**.
- Tests compare the tool catalog's quoted refusals with the engine's own texts, and hold what the toolkit says of
  workspace groups, failed RFC fetches and structural diagnostics.
- A test compares the matcher column of the hooks index with `hooks.json`.
- Tests now hold facts of `evals/` that none held: a splice runs every test command, before and after its write, at
  the root of its worktree; the judge of a search may answer with every slot and the abstain label; a `run`, and a
  `seed-eval` that is no dry run, refuse a surface with no labels; and the routing run's background carries the
  session primer and the conventions excerpt.
- A test keeps each specialist's procedure to the ivy tools that its agent file grants. It reads the pairs from the
  agent files, and lists the four mentions that ask for no call.
- The build lists the axioms of a file when it changes one, and the layers that the 14-layer template still misses at
  its quality gate. The review reads the scope of a test file before it measures its coverage.
- The glossary gains **Dispatch hint**.
- **Three exploring agents run when you ask for them.** A builder, refiner or reviewer with an open point offers the
  exploration as a question. On your yes the main conversation starts three agents with different viewpoints and hands
  their findings back to the specialist. No specialist starts agents of its own.
- Two decision records: a hook records an owed gate and the orchestrator dispatches its critics (0020), and the
  orchestrator owns every dispatch and every critic's evidence (0021).
- **A diagnosis and a repair by triage get their review from the loop.** The hook `record/phase-gates.py` records G7
  when triage writes phase `"2"`, and G8 when it writes `"3"`; a phase `"2"` write that fails records G7 too. The loop
  runs both reviews when triage returns, before it asks about a restart or reports the repair. A vote that is not
  SOUND sends triage out again and holds no other work. A repair that triage calls failed gets no review. Hook
  commands: 83 in 52 matcher groups.
- **`gate_status: "OWED"`: a specialist's reply says that its run made a gate owed.** `claim` names the gate, and
  terminal lines read `(G4 owed)`, `(G5 owed)`, `(G7 owed)` or `(G8 owed)`.
- **`INCONCLUSIVE` is the fifth IUT verdict: the run did not test the implementation, and no violation or crash was
  seen first.** For example the tester was cut off, or it never exercised the behaviour under test. The journal takes
  it without a warning and `PROJECT.md` shows it. After such a run the experimenter hands back the cause and three
  choices for you: repair the test model, run again with more time, or stop. A trace review that abstains does not
  make a run `INCONCLUSIVE`. The experiment style and the glossary's new entry **IUT verdict** list all five.
- **`optimize settle` takes your verdict on an audit row that no marker settled.** Such a row blocked a splice until
  it was audited again. `--verdict pass|fail --reason "..."` writes your answer into the row's `score.json`, with the
  session it is about; a second answer replaces the first and keeps it. Without `--verdict` it shows what the row
  expects and where the session's answer is. A new audit sets the answer aside. The audit and the splice name the
  command.
- **A specialist that reports without its JSON object is asked for it, once.** A PreToolUse hook on `SubagentHandback`
  (`pretooluse/report-object.py`) refuses such a report and names the keys it owes. The next report goes through, and
  a violation is reported as before. A specialist that ends on plain text gets one more turn at its first
  `SubagentStop`. Both share one mark for each agent, the side-state slot `REPORT_ASKED`; when it cannot be saved, the
  report goes through. An empty `{}` counts as no object. Critics, the auditor and a wrong or partial object are
  treated as before.
- **A gate critic resumed after its fan-out closed fills its own unreadable vote.** `record/return-shape.py` reads
  the critic's hand-back, when it stops and at `PostToolUse:SendMessage`, and closes the gate again with a
  `gate_verdict` that `supersedes` the first. The new determination supersedes the old one or closes the question
  ticket; for G1 to G5 a pass turned undecided is withdrawn and asks the user. Not counted, with one line: no
  readable verdict, a vote already read, a newer round, a round settled or rotated out, or a critic whose first call
  left no agent id.
  Closed fan-outs stay a day, at most twelve, in the new side-state slot `CLOSED_ROUNDS`. Hook commands: 81 in 50
  matcher groups.
- While a critic that was sent another message has not been seen to stop, the gate's line says to wait for it, also
  when another critic's answer has closed the gate again. After a SOUND the wait stands in place of `proceed`; any
  other step stays and comes after the wait. When no hook can count that answer, because the gate has no journal row
  or its closed round could not be kept, the line says to count the three replies by hand.
- A message that reaches a critic of an open round gets a line: its vote stands, its stop has just counted the answer,
  it has not stopped yet, or a critic of the round failed without naming its agent and the answer cannot be counted.
  When a critic's stop has counted its later answer, the user reads the gate's line once; the message's result gives
  it to the model alone.
  After a gate has closed again, a further message to that critic is told that its vote stands.
- The line of an abandoned fan-out says that a later reply of its critics is not counted.
- A test holds that no hook names a field that puts text of its own in place of a tool's result.
- A test holds the launcher tests' shared list equal to the servers `.mcp.json` and `.lsp.json` declare.
- A test holds that a `ps` that never answers fails the test that asked, and does not skip it.
- `scripts/owed-gates.py <protocol>` prints the gates owed, held and blocked for this session, and names each ticket
  it could not read or place. When it cannot answer it prints one line, `no answer: <why>`, and exits 1. It takes no
  session id.
- A test refuses an import of one test file by another and names the file, the line and the name.
- A test keeps six retired names out of the repository, such as the `IVY_LSP_WORKSPACE` variable. It reads every
  file git lists and names the line where one is back; the few lines that may hold one are listed with a reason.
- A test holds the tools the engine marks `rendering: hook` equal to the plugin's `PARSED_TOOLS`.
- **The manifest example names the six requirement levels, NONE among them** (2026-10-25).
  `skills/ivy-syntax/references/syntax-examples.md`'s Requirement Manifest section says that an
  entry's `level:` takes one of MUST, MUST NOT, SHOULD, SHOULD NOT, MAY or NONE, and that NONE
  marks an entry whose RFC sentence carries no BCP 14 keyword, admitted only when the sentence
  states exactly what the tagged require checks. The BCP 14 keyword tables and the tool catalog
  are unchanged.
- **The user guide teaches how work is tracked across sessions, and how to ask for a derivation
  dossier** (2026-10-23). `docs/user-guide.md` gains an Explanation section on the record a
  protocol keeps across sessions: an effort, a ticket, a blocker, a claim, a release, a close, fog,
  the Standing report and the Derivation dossier, each as a user meets it, and the rule that a
  user's record acts are put to them as questions, so none can be made in a headless session. It
  also gains a how-to for evaluators (ask for a dossier in prose; what the action returns, where
  the copy is kept, what to read first) and nine glossary entries. `tests/test_user_guide_drift.py`
  holds the glossary to those nine Terms, keeps Standing and Frontier out of it and out of bold,
  and holds the how-to's `location`, `digest` and `counts` to the tool catalog's dossier row.
  `scripts/probe/cases/dossier-on-request.json` types the how-to's request into one headless
  session on a scratch copy of minip whose home holds one seeded determination, with knowledge
  capture and the advisor tool off, and passes when a `dossier.md` with the engine's header lands
  under the home's `.panther-ivy/dossiers/` and the reply says where.
- **The first-run probe types the tutorial into one session, and three harness additions serve it**
  (2026-10-23). `scripts/probe/cases/first-run.json` types the user guide's six tutorial lines into
  one headless session on a scratch copy of minip, with the harness answering each question the
  session asks with its recommended option. Its rows are a first run's acceptance criteria: the
  state row, the `Was` row, the typed twin, the `Next:` line, the G2 record and hook line, the
  verify line and a proposal that parses, the status view's open work, last verify result and
  newest transitions, the coverage answer and the tag on disk, the dispatches, the end state, no
  knowledge-capture record and no refused dispatch; turns 3 and 4 pass on the specialist running or
  on a held gate asking accept or fix. `tests/test_user_guide_drift.py` holds its lines equal to the
  tutorial's typed lines, in order, and `tests/test_first_run_case.py` judges hand-built runs on both
  endings and with each row's evidence taken out. The harness gains a case key `message_wait_s`,
  the seconds each sent line waits for its turn's result (480 by default); `files` and
  `tool_results` checks inside an `any_of` branch, judged over the whole run; and a `transitions`
  turn item, which reads a journal's newest `phase_transition` rows by `ts` and finds them, in
  order, in one text block of the turn. A `files` check that names no path is refused at load.
- **A wire-probe case can answer the questions its session asks** (2026-10-23). A driven case that
  sets the new key `answer_questions` runs its session with the harness as its question host: the
  command line adds `--permission-prompt-tool stdio`, which makes `-p` offer `AskUserQuestion`,
  and `--disallowedTools EnterPlanMode,ExitPlanMode`, so the session's tools differ from any other
  case's by `AskUserQuestion` alone. The driven conversation sends an `initialize` request before
  its first line and answers each permission prompt on stdin: each question of an
  `AskUserQuestion` call gets the option marked "(Recommended)", else the first; every other tool
  is refused with `-p`'s sentence for a tool it names, or with the reason the prompt carries; any
  other request gets an error. `run.json` keeps each question and its answer under `questions`,
  recorded and never judged, and a session that refuses the `initialize` request ends the run as a
  recording error. A one-shot case that sets the key, or a value that is not true or false, is
  VOID at load. The `Session` port's `open` takes `answer_questions` and a `Conversation` gives
  `answered()`; a test holds the README's list of case keys equal to `CASE_KEYS`.
- **A user guide ships with the plugin, and a drift guard keeps it true** (2026-10-23).
  `docs/user-guide.md` is one file in four parts: a tutorial that adds one requirement to minip in
  seven steps and six typed lines, how-to guides starting with troubleshooting, a reference (the
  typed forms, the commands and their arguments, the alias table, the block at the end of a turn,
  the lines the plugin prints, the gates, and every plugin option with its default) and an
  explanation of how the plugin decides what happens next. The plugin's `.gitignore` tracks that one
  file under `docs/`. `tests/test_user_guide_drift.py` checks each claim of the guide that code can
  contradict against its source: the workflows, specialists and routing labels, the `/ivy` grammar,
  every quoted line against the hook or skill that writes it, the glossary against `CONTEXT.md`, the
  tutorial's tag against minip's requirement manifest, the gate table against the gate registry, the
  options and their defaults against `plugin.json`, the commands against their files, and the
  headings the documentation site links to; `tests/test_name_parity.py` reads `docs/` too. The
  repository's root README is now the user's landing page (prerequisites, the local-marketplace
  install, a first prompt, the guide), and its maintainer material moved to the plugin README,
  which `tests/test_readme_counts.py` now reads.
- **The session card and the startup wait name the engine code the MCP server runs** (2026-10-21).
  `workspace/detect.py` adds an `Engine:` clause after `Plugin:`, and `mcp/indexing-wait.py` an
  ` Engine: …` phrase after its Model phrase, both read from this session's MCP server's own
  `[ENGINE]` start-up line through `lib/server_evidence.py` (owner-gated, worded by
  `engine_phrase`), never from a hook's environment: pinned or live, the commit, and the
  uncommitted engine files. The card says `unknown (<why>)` when it finds no such line. The wait
  says it on the lines that carry the Model phrase (the ready line and the `up` deadline line),
  and on the user's line of those same paths as `; engine: …`: `unknown` for a log it read with
  none, and nothing when it read no log. The tool catalog documents the `engine` key `ivy_status`
  returns in both modes.
- **`/ivy status` lists the hand-run maps behind the ticket-claim option** (2026-10-21).
  With `enable_ticket_claim` on, a typed `/ivy status` ends with one row per map of the
  `.scratch/` tracker that has open tickets: how many are open, how many are on its frontier,
  and which this session holds. `statusline/sync.py` reads the ticket headers at that prompt,
  once for both the claim and the rows, and hands the rows to the model under `[ivy-maps]`;
  the orchestrator's status view copies them. With the option off, and for the same request
  made in prose, nothing is listed. A ticket counts as open unless its `Status:` starts with
  `resolved` or `closed`, so a `landed` one is open and still blocks. The frontier follows the
  rule each map's header states, with the links of a `Blocked by:` line resolved, into other
  maps too.
- **Two plugin options turn model and graph pre-warm off** (2026-10-19). `enable_prewarm_model`
  and `enable_prewarm_graph`, both on by default, say whether a server builds its semantic model,
  and the MCP server its requirement graph, in the background at start. The launchers read each
  beside its old variable (`IVY_LSP_PREWARM_MODEL`, `IVY_LSP_PREWARM_GRAPH`): off from either name
  exports the variable as `0` to every server, over an inherited `1`, and on exports nothing. The
  two `"1"` pins leave the ivy-tools block of `.mcp.json`, which until now was the only way to turn
  pre-warm off. Off, the engine logs the stage's `SKIPPED` token, the status bar reads `model:off`,
  and the first ivy-tools call that needs the model or graph starts its build.
- **The event log keeps the name of a typed skill or command** (2026-10-12).
  `observability/observe.py` is registered on `UserPromptExpansion`, in a group with no matcher, so a
  skill or command the user types, of this plugin or any other, leaves a row in `hook-events.jsonl`
  that keeps `command_name`, `command_source` and `expansion_type`, and never the arguments or the
  prompt. Until now a typed name left no row of its own; only the `UserPromptSubmit` row's
  100-character preview of the typed line, which it still keeps, mentioned it. A typed fork skill
  fires no such event and still leaves none.
- **The status bar names the specialist dispatched last, and marks it while it runs** (2026-10-12).
  A new `sp:` segment, right after `wf:`, reads `sp:refiner` for the specialist this session
  dispatched last, inside a workflow or not, `sp:refiner▸` while it runs, and ` +N` for the other
  specialists still running; it also names the maintainer command's agent, `meta`, and is hidden
  when the session dispatched none. `record/agent-dispatch.py` keeps it in a new `specialist`
  Session section of the session's statusline file: the dispatch sets the name, the agent's start
  (a new SubagentStart registration) adds its id to the running list, and its stop removes that
  id. A `--resume` keeps the name and drops the mark. The segment costs no spawn: its values come
  from the `jq` pass the renderer already makes. Glossary: **Specialist** in `CONTEXT.md`.
- **A ticket opened on purpose names its subject and cites the files it came from** (2026-10-12).
  The record action's `open_ticket` takes `subject` (`{kind, value[, file]}`) and `citations`, each a
  `file` citation at a commit (`{path, commit[, lines]}`), resolved when written and kept in the
  ticket's `opened_citations`; the act's description now names the three subject kinds in its
  `open_ticket` and `determine` clauses. The tool catalog's record entry says what the act takes and
  what refuses it, pinned by `tests/test_tool_catalog_open_ticket.py`. Glossary: **Ticket** in
  `CONTEXT.md`.
- **A supersession and a withdrawal are stamped on every record they wrote** (2026-10-12).
  `record/journal-stamp.py` stamped only the record a record act's result names, so the entry a
  supersession writes on each determination it supersedes, and the reopen entry a withdrawal writes
  on the question ticket it reopens, kept a null author for good. The hook now stamps each record
  the result names besides (`superseded_ids`, `question_ticket_id`) in the same record-lock hold, by
  the same rule (only the null fields carrying the act's time), and names each on its `[ivy-stamp]`
  line; one it cannot read is warned about and never holds the act's own record back
  (`lib/record_stamp.py`, `stamp_record(..., also=...)`). A withdrawal that reopens several tickets
  names only the first, so the others stay unstamped. Glossary: **Amendment** and **Citation** in
  `CONTEXT.md`.
- **Every writer resolves each pointer it cites** (2026-10-12). The hook writers (the question
  recorder and the gate tally writer, through `lib/workflow_state/record_writer.py`) read each
  citation's pointer when they write it, through a new `lib/workflow_state/pointer_resolver.py`,
  the hooks' copy of the engine's resolver, its reason sentences held equal to the engine's by
  `tests/test_pointer_resolver_parity.py`. A pointer that does not resolve is kept, marked
  `unresolved` with the reason, and named on the hook's line; the record is still written. A
  journal-row citation keeps a copy of the row's payload unless its writer took one. A
  certification check is resolved through the citation it rests on and marked on its own
  citation. A pointer a hook had no time left to read is marked "not resolved: the writer's time
  budget ran out". The stamping hook completes a user act's citation of the user's answer, which
  the engine writes by row id alone, with this session's id as its `log`, resolves it, and names a
  row it could not find on its `[ivy-stamp]` line. Glossary: **Citation** in `CONTEXT.md`.
- **The orchestrator frames the questions that settle a model** (2026-10-12). `skills/ivy/SKILL.md`
  gains § Asking the user a determination question: a question that settles how a protocol, or the
  plugin, is specified or verified (a modelling choice, an RFC reading, whether a counterexample is
  a defect, the confirmation of a ruling given in prose, a re-ask of an earlier ruling) is asked
  with a framing in the question tool's `metadata.source`, the minimal one shown in place and its
  home always named, so the question recorder writes the answer as the user's determination. A
  specialist's `ask the user: <question>` hand-back is asked the same way, and the specialist is
  dispatched again with the answer. The key table, the citation pointers and an example of each
  kind of determination question are in the new `skills/ivy/references/framing.md`, read when a
  question supersedes, withdraws or corrects, re-asks, leaves a question open, states a
  discrepancy or carries citations. `tests/test_framing_reference.py` holds the reference's keys
  to the framing reader's and reads every example, and the body's skeleton, through it;
  `tests/test_determination_question_in_skill.py` pins the body's sentences. Glossary:
  **Framing** in `CONTEXT.md`.
- **A question the user dismissed is recorded too** (2026-10-12). Dismissing a question tool call
  (Esc, "Chat about this", an empty typed answer, Cancel on the review screen) fires no
  PostToolUse, so `record/askuserquestion.py` also runs on `UserPromptSubmit` and `SessionEnd`
  (`--event`). It reads the turn that just ended from the transcript's tail
  (`lib/transcript_tail.py`, which `lib/ai_stamp.py` now reads its transcript through) and, for
  each dismissed call, writes the call's Question-record row, with no answers, marked `dismissed`,
  keyed by its `tool_use_id` and dated when the user dismissed it, then opens a question ticket for
  each question its framing makes a determination and that targets no earlier one. No
  `question_answered` pointer is journalled: each ticket's own open row records it. A call that
  already has its row is read again for its tickets alone, so a run cut short between the row and
  a ticket leaves that ticket to the next, and no ticket is opened twice. At the next prompt the
  model hears one line naming each ticket and its question's header. The Standing report's and the
  Derivation dossier's "cannot see" list now reads "questions dismissed in a session that ended
  without its end hook". Glossary: **Question record** in `CONTEXT.md`.
- **A gate's GAP tickets refuse its next run** (2026-10-12). While a G1 to G5 gate has a GAP work
  ticket in the home that is neither closed nor deferred (one the gate tally writer opened for a
  finding of an UNSOUND vote), `record/agent-dispatch.py` refuses a critic dispatched for that gate,
  before its tally opens, so a refused fan-out leaves no tally and no verdict behind. The deny
  names each ticket and the two ways to clear it: claim and close it done once the repair fixed its
  finding, or ask the user to defer it. Every such ticket in the home counts, whichever session's
  fan-out opened it, and its gate is read from the ticket file (its copy of the verdict), so a
  rotated journal never releases one. The tickets refuse no specialist: the user's "fix" still
  sends the repairer. The reader is `lib/workflow_state/owed_gates.py::gap_blocked_gates`, over the
  one per-home ticket read `lib/workflow_state/held_claims.py` now shares. The orchestrator's
  § The read and § The hold, and `gate-verdicts.md`, say the same; a wire-probe case,
  `gap-ticket-refuses-gate-rerun`, shows the deny reaching the model. Glossary: **Held gate** in
  `CONTEXT.md`.
- **A determination that cites AI output carries its five certification checks** (2026-10-12).
  `ivy_workflow_state(action="record", act="determine")` takes `ai_output`, the text the model
  produced, keeps it in the home's preserved-output store and cites it. Every writer of a
  determination that cites a preserved AI output (the record action, the gate tally writer for G2
  and G3, the question recorder for a framing) now writes all five checks, b1 to b5, as
  `certification_check` citations whose pointer is the check: an outcome cited by its writer, or
  `not verified: not run at settling`. Only a tool runs b1 and b5 and only the user b4; a check
  claimed by another runner is written `not verified: <runner> may not run bN`, its claimed result
  dropped, with a warning or a dropped-citation note. Beside the AI output, a prompt citation is
  written unresolved, "not preserved", when none is cited. A new act, `attach`, appends late
  evidence, such as a check's later outcome, to a determination already written, with no history
  entry and no journal row. A check that is not an outcome needs only its result, so `runner`,
  `access`, `method` and `pointer` are optional in the record schema. Glossary: **Certification
  check** in `CONTEXT.md`; the tool catalog lists the fields and the act.
- **A gate's vote is recorded as what it settled** (2026-10-12). For the five gates that judge how
  a protocol is specified or verified (G1 to G5), `record/return-shape.py` is now also the gate
  tally writer. Each critic's return keeps its verdict line, its `resolvedModel` and its reply,
  the reply preserved as an agent reply at that return. After the third return's `gate_verdict`,
  `lib/workflow_state/gate_records.py` writes, in the home whose workflow flag the session owns: a
  SOUND or UNSOUND vote as a determination decided by the gate, about the file the dispatch judged
  ("none recorded" when it named none), its question a fixed sentence and its alternatives the
  three verdicts, each argued by its voters' reasons; an UNSOUND vote also opens one work ticket
  per distinct `#NN` at `file:line` its replies cite; an ABSTAIN opens a question ticket instead.
  Each cites the `gate_verdict` row, the critics' replies and dispatch prompts, the judged file's
  content for G2 and G3, and the judged run's preserved output for G4 and G5, which their dispatch
  row now carries as `preserved_output`. A citation whose target was not kept is kept, marked
  unresolved with the reason. The `[ivy-gate]` line names what was recorded. Glossary: **Gate
  fan-out** and **Preserved output** in `CONTEXT.md`; the spec's sections 6.2 and 6.3 say where a
  reply and a run's output are found.
- **A framed question's answer is the user's determination** (2026-10-12). When the asker attaches
  a framing to a question in the question tool's `metadata.source` (version 1, one entry per
  question that is a determination; `lib/workflow_state/framing.py`), `record/askuserquestion.py`
  records each framed question once its Question record row is written. An answer is written as a
  determination decided by the user, with its `decision` pointer row, in the home the framing
  names or the one whose workflow flag the session owns: the card's options as alternatives with
  its `(Recommended)` mark, the picked option without that suffix, the user's notes as the
  rationale, a typed answer as the user's own,
  the session id, the AI stamp, the source version stamp and the framing's citations. "Leave
  open", or no answer, opens a question ticket instead. A question that names determinations
  supersedes them, withdraws them and opens their question again, or corrects one's subject, and
  "Leave open" changes nothing. A re-ask keeps its citation of an old question row only when it
  shows that question as the user saw it. Every fault in a framing is named on the
  `[ivy-question]` line, which goes to the model too when the call carried a framing. The hook's
  timeout rises to 15 s, its new work sharing one 10 s deadline. The writer,
  `lib/workflow_state/record_writer.py`, is the hooks' copy of the engine's record rules, held to
  its citation shapes. Glossary: **Framing** and **Question record** in `CONTEXT.md`; the spec's
  section 8.3 gains the framing's field table.
- **The prompt a model was given is kept whole** (2026-10-11). A new hook,
  `record/prompt-capture.py`, on `UserPromptSubmit` and on `PreToolUse` for `Agent`, keeps the
  user's prompt for each turn and a plugin specialist's or critic's dispatch prompt
  (`tool_input.prompt`) as a preserved output of the `prompt` sub-kind: UTF-8, named by its SHA-256,
  written once under `<home>/.panther-ivy/preserved/prompt/`. It writes only in the home whose
  workflow flag the session owns; a session that owns none, a payload naming no session, an empty
  prompt and any other agent's dispatch keep nothing, and its `[ivy-prompt]` or `[ivy-noop]` line
  says why. It never denies and never speaks to the model. The hooks' own writer of the store,
  `lib/workflow_state/preserved.py`, is held to the engine's. Glossary: **Preserved output** in
  `CONTEXT.md`.
- **The model records its determinations, and amends them, through the record action**
  (2026-10-11). `ivy_workflow_state(action="record")` gains three acts. `determine` writes a
  determination of the model's, or one a tool result settled (`decider`: `model` or `tool`; a tool
  determination must cite a `journal_row` or `preserved_output`): its question, alternatives,
  answer, rationale, subject, open discrepancy and citations, with the session id and AI stamp left
  for the stamping hook and the source version stamp (commit, path, dirty mark) computed by the
  engine. Each gap it names opens a question ticket, and its `decision` pointer row follows. Named
  in `supersedes`, it supersedes heads of the same home under the authority rule. `withdraw` takes
  a model determination back and reopens, or opens, its question ticket; `correct` replaces a
  subject and keeps the old one. Every refusal writes nothing. A user's or a gate's determination
  is not taken, and a `certification_check` citation is not taken yet. Glossary:
  **Determination** and **Withdrawal** in `CONTEXT.md`; the tool catalog lists the acts.
- **A record act is stamped with the session that made it, and its claim shows on the status bar**
  (2026-10-11). The engine writes a record act's session fields `null` and now returns the act's
  timestamp, `at`. `record/journal-stamp.py` fills exactly the `null` fields carrying it (a claim's
  session, the author of a note, a history entry or a citation, a determination's session) under
  the home's record lock, then stamps the act's journal rows as before; a peer's unstamped entry is
  never given this session's id. For a determination it also writes the AI stamp: the model that
  issued the call and every advisor model of the same turn, read from the transcript by the call's
  id, the Claude Code version and the plugin's version and commit. After a claim, a release or a
  close it writes the session's held record tickets to the status bar's `claim`, shown as
  `tk:<home>/<id>` whatever `enable_ticket_claim` says, and clears the ticket from the bar of a
  session whose claim the user ended. The hook's budget on `ivy_workflow_state` is 10 s. New:
  `lib/record_stamp.py`, `lib/ai_stamp.py`; `lib/ticket_claim.py` gains the `record` source.
  Glossary: **Claim** in `CONTEXT.md`.
- **The clear names the ticket claims the session still holds** (2026-10-11). A new PostToolUse
  hook, `record/clear-held-claims.py`, runs on every `ivy_workflow_state(action="clear")`, reads
  every home's tickets, and lists each one whose claim names this session and that has no close,
  with the record-action calls that release it (with a note) or close it, so the model can settle
  each before its turn ends. The clear is never refused for it, and the hook writes nothing. A claim
  whose holder the stamp has not filled is counted on the `[ivy-claims]` line, never named. Glossary:
  **Release** in `CONTEXT.md`.
- **A session cannot act on a ticket another session has claimed** (2026-10-11). A new PreToolUse
  hook on `ivy_workflow_state`, `record/caller-check.py`, denies a `record` call's `release`,
  `close`, `note` or `amend_ticket` when the ticket's claim names a session other than the
  caller's; the denial says that only the user releases another session's claim. The engine cannot
  make this check, because it never learns which session calls it. An act made for the user, an
  unclaimed ticket, the holder's own act and any input the hook cannot read pass. So does a claim
  whose holder is still null: the record action writes it null, and the check bites once the
  stamping hook writes the holder into the ticket. Glossary: **Claim** in `CONTEXT.md`.
- **The engine writes tickets and efforts, through `ivy_workflow_state(action="record")`**
  (2026-10-11). The tool catalog documents the action, its eleven acts, what each refuses and its
  return, including `journal_event_ids` for the four `ticket_*` rows the stamping hook reads, and
  the event-type table names the action as those rows' writer. Nothing in the plugin calls it yet:
  no agent, allow-list or hook matcher changes, because the action rides the tool every specialist
  already holds. Glossary: **Effort**, **Claim**, **Release**, **Close** and **Standing** in
  `CONTEXT.md` now state the refusals the engine enforces.
- **A plugin option turns on RFC offline mode** (2026-10-10).
  `enable_rfc_offline` is a boolean, off by default. When it or `IVY_LSP_RFC_OFFLINE` says on,
  the launchers export `IVY_LSP_RFC_OFFLINE=1` to the language server, the MCP tool server and
  Serena's engine child alike, over an inherited `0`; off, they export nothing, so an
  inherited variable, `.ivy-lsp.yaml` and then the engine's default decide. In the mode no RFC
  is fetched from the network: a cached RFC is served at any age, and an uncached one, or a
  search, is refused with `environment_missing`. A change applies at each server's next start.
  The ivy-toolkit and verification-failures references describe the mode as it now behaves, and
  the tool catalog's `ivy_rfc` entry names the metadata result's `record_fetched_at`. Glossary:
  **RFC offline mode** in `CONTEXT.md`; decision record: ADR 0005.
- **A plugin option stretches every ivy-tools call's budget** (2026-10-10).
  `tool_timeout_scale` is a number from 1 to 10, 1 by default, fractions allowed. The launchers
  hand a value above 1 to the engine as `IVY_LSP_TOOL_TIMEOUT_SCALE`, for the language server,
  the MCP tool server and Serena's engine child alike; a variable already set keeps its value,
  and at 1 nothing is handed, so `.ivy-lsp.yaml` and then the engine's default decide. A value
  that is not a number from 1 to 10 is named in the launcher's log and handed to no server. The
  option has no environment twin, and a change applies at each server's next start. The
  ivy-toolkit references now point to the option instead of a shell variable, which never
  reaches a running server, and give `ivy_verify`'s budget as 900 s and `ivy_iut_test`'s as
  360 s. Glossary: **Tool budget** in `CONTEXT.md`; decision record: ADR 0009, section "Number
  options".
- **A plugin option sets how much parallel work the servers do** (2026-10-10).
  `performance_profile` is a closed choice, `low`, `balanced` or `high`, and `balanced` is the
  default. The launchers expand `low` and `high` into the engine's per-count variables, in the
  order `IVY_LSP_FAST_INDEX_WORKERS` / `IVY_LSP_PARSE_WORKERS` / `IVY_LSP_BULK_WORKERS` /
  `IVY_LSP_COMPILE_WORKERS` / `IVY_LSP_MAX_CONCURRENT_TOOLS`: `low` is 2 / 2 / 2 / 1 / 2 and
  `high` is 8 / 8 / 6 / 2 / 6, the same for the language server, the MCP tool server and
  Serena's engine child. A count already set in its own variable keeps its value. `balanced`
  sets none of them, so `.ivy-lsp.yaml` and then the engine's defaults decide. The option has no
  environment twin, and a change applies from the next session start. Glossary: **Performance
  profile** in `CONTEXT.md`; decision record: ADR 0009.
- **A returning specialist's line names the skills its agent file preloads** (2026-10-10). A
  preloaded skill reaches the specialist inside its own transcript, with no `Skill` call and no
  hook event naming it, so nothing told the user which skills a specialist ran with. When a
  specialist returns, `render/workflow-aware-annotation.py` now puts a second line under its
  `[ivy-state]` agent line, `[ivy-state] <agent>'s agent file preloads: <skill>, …`, read from the
  `skills:` list of `agents/<agent>.md` each time; an agent file it cannot read is a `WARN:` on the
  message and names nothing. The wire case `agent-preload-line` dispatches one specialist headless
  and checks the line.
- **A test holds the parsed-tools matcher to the one list** (2026-10-09). The PostToolUse matcher
  `render/tool-result.py` and `record/workflow-error.py` run on is a string in `hooks.json` that
  names the six tools in `PARSED_TOOLS`, and nothing compared the two: a tool added to one alone
  would run those hooks for nothing, or never be parsed. `tests/test_parity_guard.py` now fails
  when either hook's matcher and the list differ, or the list names a tool the server does not
  declare, and the matcher's anchoring test reads the list instead of typing the six out.
- **A test keeps Stop off the plugin's emit allowlist** (2026-10-09). Context a hook sends on Stop
  re-opens the main model's turn, which ends in another Stop and runs every Stop hook again; a hook
  that does not honour `stop_hook_active` loops. The allowlist left Stop out only by a comment, and
  the delivery-table test still passed with Stop added. `tests/test_injection_ledger.py` now fails
  in that case and says why.
- **The plugin option `startup_wait_seconds` sets how long a session start waits for the Ivy MCP
  server** (2026-10-09). A number from 0 to 10, 10 by default; it can only shorten the wait, and 0
  switches it off: nothing sleeps, and the startup hook takes one look at the evidence already there.
  `IVY_LSP_INDEX_TIMEOUT` still decides first and may lengthen the wait up to 25 s. A value not used
  as written (above its bound, negative or not a number) is a `WARN:` on the session-start line and
  one sentence to the model, at every start while it holds.
- **A gate that did not vote SOUND holds its protocol until the user answers, and only a
  specialist turn drains a gate** (2026-10-08). The orchestrator runs its owed-gate step only on a
  turn that will dispatch the refiner, builder, reviewer or experimenter, for that protocol; any
  other request is answered the same turn and leaves the gate as it was. When a deferred gate
  (G0b, G1 to G5) votes anything but SOUND, the loop reads the dissent, says what it means for the
  model and asks accept or fix, with no second round of critics; the answer is journalled as a
  `gate_verdict` with `vote: user` and releases the hold, which has no time limit
  (`lib/workflow_state/owed_gates.py::held_gates`). The `[ivy-gate]` line and the gate
  directives say so. `record/agent-dispatch.py` refuses those four specialists while the
  workflow's home still owes or holds one of the session's gates, and writes no start row for the
  refused call. `/ivy status` lists owed and held gates. The wire probe gains an `any_of` turn
  entry for a turn with two right endings, and the case `gate-hold-refuses-dispatch`.
- **The workspace card says when the session ran under another workspace root** (2026-10-08).
  A session keeps one Session folder per workspace root, and a launch reads nothing kept under
  another. At session start the hook reads back the `IVY_WORKSPACE_ROOT` lines earlier launches
  left in the env file; when one names another root, the card lists it and says this launch reads
  none of the session's records or state kept under it, and for a root in a worktree names
  `claude --worktree <name> --resume <id>` from the main checkout. The user's line carries a short
  clause. Nothing is said for a launch with no workspace root, or for an earlier directory with no
  workspace marker of its own; an env file that cannot be read is a `WARN:` on the user's line.
- **An outcome end row counts the warnings its run pushed** (2026-10-08). The end row in
  `hook-outcomes.jsonl` gains `warnings`, the number of warnings the run pushed, after `ms` and
  only when there was at least one. It counts what was pushed, not only what a line carried: an
  `exit` or `silent` run never puts its queued warnings on a line, and a crash row is written
  before the crash guard's own line. The `outcome` values are unchanged, so a no-op whose line
  carried a `WARN:` (a refused journal append, say) now reads apart from a clean one.
- **The hook-outcomes report counts the runs that warned** (2026-10-09).
  `/panther-ivy-plugin:hook-outcomes` reads the end row's `warnings`: the header appends
  `N warned` when it is not zero, and the per-hook table gains a `warned` column before
  `outcomes`, 0 shown. A run counts once however many warnings it pushed, and `--agent` narrows
  the count like the others. The record keeps how many warnings a run pushed, never which, and
  a record written before runs counted them shows none.
- **The two record commands count each agent's rows and filter by agent** (2026-10-08).
  `/panther-ivy-plugin:hook-outcomes` and `/panther-ivy-plugin:injections` print an `agents:`
  line under their header, counting the whole record's hook runs or injections per group: `main
  thread` first (a row whose input named no agent, the session's own events included), `no agent
  named (Notification)`, each subagent type with its number of agents, `no type given` (with
  ` (stop only)` for an agent seen only at its stop), and `not recorded (written before rows named
  their agent)` last. `--agent <value>` narrows the report to the rows of one agent: its id, its
  type, or a group's label. The outcome report judges every run on the whole record before the
  filter applies, so a run reads the same with or without it. `lib/hook_utils/agent_groups.py`
  owns the groups and their words for both readers.
- **Each server runs an engine snapshot** (2026-10-08). With a local engine tree, the Language
  Server, the MCP server and Serena's Language Server child each run an export of the engine
  tree's current commit, taken when that server starts, and so does every process the server
  spawns. `scripts/session-snapshot.py --kind engine` exports the `ivy_lsp` package once per commit
  to `<PANTHER root>/.engine-snapshots/<sha>/`, and the launchers put it first on `PYTHONPATH`. An
  uncommitted engine edit no longer reaches a server, and a commit reaches only a server started
  after it. The server is handed `IVY_ENGINE_MODE` (`pinned`, `live-optin`, `live-fallback`),
  `IVY_ENGINE_COMMIT`, `IVY_ENGINE_UNCOMMITTED` and, after a failed export,
  `IVY_ENGINE_SNAPSHOT_ERROR`; its log names the commit. `IVY_ENGINE_LIVE=1` runs the working tree
  on purpose, and a failed export runs it with a line saying why. A snapshot is kept while any
  server started from it runs (`.servers/<pid>.json`, the pid and its process start), and pruned 14
  days after its last start otherwise. With no local engine tree nothing changes. ADR 0008.
- **Every row of the three hook records names its agent** (2026-10-08). The event log
  (`hook-events.jsonl`), the outcome record (`hook-outcomes.jsonl`) and the injection ledger
  (`injections.jsonl`) write `agent_id` and `agent_type` on every row, copied as the hook's input
  carries them and never resolved: inside a subagent they name it, and a row whose input names no
  agent (the main thread, or a `Notification`) holds two empty strings. On `SubagentStart` and
  `SubagentStop` they name the agent the event is about. A row with no `agent_id` key was written
  before this change, or by a session running an older plugin snapshot; rows already on disk are
  not rewritten. A ledger row on a tool event also keeps the call's `tool_use_id`, so an injection
  joins to its tool call and, through the event log, to its agent. An `overdue` row names the
  agent of the run it judges. The glossary's Event log, Outcome record and Ledger entries say so.
- **The Session summary counts every agent the session dispatched** (2026-10-07). The
  session-wide section, `## Files and tools`, gains `- Agents dispatched: <total> (<type>=<n>, …)`
  before its tool-calls line. One `Agent` call is one dispatch, counted when the call is made:
  inside a workflow or not, a plugin agent or any other, so a specialist dispatched outside a
  workflow, a critic and a non-plugin agent are now in the account. A call the runtime then
  refused is counted too. Types are listed most frequent first, a plugin agent under its short
  name; a label a call passed is never shown. A recorded call with no type counts as
  `general-purpose`, the agent it starts; `type not recorded` marks a record that kept the type's
  key and no value. The count is read from the session's own event log, every rotated generation
  included, and never from another session's. A workflow's section still names the specialists
  dispatched in it, from the journal. Glossary: the **Session summary** entry in `CONTEXT.md` now
  says the session-wide section is in every summary and is the whole account when no workflow ran.
  The triage section names its specialists too: `styles/summaries/triage.md` gains the
  `Specialists dispatched` line the five other workflow templates have, and a test holds every
  workflow template to it. A wire-probe case, `summary-agents-line`, reads the agents line from
  a headless session's own summary file.
- **The loop closes a turn with where the work stands and what comes next** (2026-10-07).
  A turn that ends with a workflow active, or in which one ended, closes on a block: a state row,
  `[ivy] <protocol>* · <workflow>/<specialist> · phase <n>`, and a `Next:` sentence taken from a
  table keyed on workflow and phase, with a `Was` row between them only when the workflow, the
  specialist or the phase differs from the state the turn started from. The first turn of a
  conversation with nothing active shows the cold form, `[ivy] <protocol>* · idle`, and says how
  to begin. `/ivy status` reports the state row, open work, the last gate verdict, the last
  verify result and the last three phase transitions by `ts`. When a specialist returns, the loop
  reads the `next_dispatch_hint` of its reply: it dispatches the next specialist in the same turn
  where the request is not done without it, and otherwise writes one proposal line after the
  terminal-state line, `→ /ivy <intent> <protocol>`, and holds; a typed form always wins over a
  proposal. Before a dispatch expected to run more than about 10 seconds the loop announces it on
  `[ivy-loop]`, a prefix of its own beside `[ivy]`, `[ivy-scope]` and `[ivy-resume]`. The four
  lines it wrote under `[ivy-noop]` and `[ivy-gate]` moved there, so a missing hook line again
  means that a hook did not run. Switching workflow is a `set` alone, and the engine records the
  replaced workflow as superseded. The three arms of the resume question carry their typed forms
  (`/ivy resume`, `/ivy <intent> <protocol>`, `/ivy stop`). The loop's Knowledge Gate appends one
  `decision` row and asks no critic before the turn ends.
- **A plugin option names the starting workspace, and its value reaches every server and hook**
  (2026-10-07). `starting_workspace` is a string, empty by default, that names a group of the
  workspace root's `.ivyworkspace` file: the workspace a session starts with when it has chosen
  none of its own. `IVY_STARTING_WORKSPACE`, when it is set and not blank, decides before the
  stored option, for one launch. Each of the three server blocks (`ivy-tools` and `serena` in
  `.mcp.json`, `ivy` in `.lsp.json`) hands its server the stored value as
  `CLAUDE_PLUGIN_OPTION_STARTING_WORKSPACE`, empty while nothing is stored, and a hook receives
  the same name once a value is stored. The hooks' option helper and the launchers' shared script
  each gain one reader, `plugin_string`, which returns the value and the name that supplied it;
  one table of cases holds the two equal, under the C locale and under a UTF-8 one. Each launcher
  logs one line per launch: `Starting workspace: <name> (source: IVY_STARTING_WORKSPACE)`,
  `Starting workspace: <name> (source: the plugin option starting_workspace)`, or `Starting
  workspace: none set`. **No server and no hook acts on the value yet**: a session still starts
  with the workspace last selected under its workspace root, and the readers that make it start
  from the starting workspace land separately. Glossary: **Starting workspace** in `CONTEXT.md`.
  Decision record: `docs/adr/0007-each-session-keeps-its-own-active-workspace.md`.
- **A wire-probe case can assert what a session said, called and was answered** (2026-10-07).
  The probe harness scored hook delivery only. A case may now declare `expect.scored_by:
  "checks"`: its probe verdict is its checks, it reads no delivery and it needs no token.
  `expect.turns` asserts, for one sent message's turn, text the session's own reply must or must
  not hold (a regex or a literal, optionally only what came before the turn's first tool call,
  with named tools ignored) and the tool calls it made, by name and input. A turn is found by the
  user row the case sent, never by counting results, so a peer session's message that takes a
  turn of its own shifts nothing, and a message with no row fails its items. `expect.tool_results`
  counts a named tool's answers that hold every given string, in the parent's transcript or a
  subagent's. `setup.manifest_keys` reads a requirements manifest before anything is launched: a
  missing requirement is a probe FAIL with a run directory and no launch. Two causes now make any
  run VOID before another verdict is read: a `rate_limit_event` whose status is neither `allowed`
  nor `allowed_warning`, and, for a case that names them under `expect.ready`, an MCP server that
  is not connected or a start line that was not printed. `run.json` keeps the messages a run
  sent, and the score names each message the session received that the case did not send,
  without judging it. Every existing case field keeps its meaning. The fields are documented in
  `scripts/probe/README.md`.
- **The orchestrator takes typed forms, and shows a prose turn its typed twin** (2026-10-07).
  `/ivy <intent> [protocol]` starts or switches work, with the intents `build`, `refine`,
  `review`, `experiment` and `triage`; `/ivy status`, `/ivy stop` and `/ivy resume` act on the
  workflow already there, and the skill's `argument-hint` offers all eight. On a prose turn that
  routes to a specialist, the loop's first line is the form it derived, `→ /ivy <intent>
  <protocol>   (say "no" to change it)`, written before any tool call other than the load of the
  skill, so a wrong reading costs one word and not a turn. Two intents that both fit are offered
  as two typed forms; a request with no typed form (a knowledge question, workspace control,
  non-Ivy work, a request to edit the plugin) gets no twin. Naming a protocol that is a workspace
  group other than the active one sets the workspace and is announced as `[ivy-scope] workspace →
  <protocol> (widen with /clear-workspace)`, a prefix the loop writes and no hook emits. Each
  twin leaves one `decision` row in the journal with `kind: "classification"`: the opening of the
  message capped at 512 bytes, the twin, the route and, on a correction, the `event_id` of the
  row it overrides. The knowledge-capture extractor skips rows of that kind, so a record of
  routing never arms the knowledge gate. `/ivy status` reports the workflow, phase and protocol
  of one protocol's home and nothing more. The skill's workspace sentence names no group and
  points at `ivy_workspace(action="list")`.
- **The status bar shows the ticket a session holds** (2026-10-07). A window that holds a ticket
  shows `tk:<map>/<number>` right after its session badge, for example `S:3ca0 ·
  tk:route-audit/07`, and ` +N` when it holds N more. The map name is cut to 20 characters with
  `…`, as `test:` cuts a file name, and the number is printed as stored. A window that holds none
  shows no token, and there is no `tk:?`. The value is the `claim` Session section that the
  plugin option `enable_ticket_claim` records (the next entry), so with the option off no window
  shows one. A render reads it in the `jq` pass the session file already gets and spawns nothing
  new. A `claim` that is not a list of tickets, each with a map and a number, hides the token and
  leaves the other segments as they are.
- **A plugin option records the ticket a session holds** (2026-10-06). `enable_ticket_claim` is a
  boolean that is off by default, with `PANTHER_IVY_TICKET_CLAIM` as its environment twin: an on
  from either name wins. With it on, a hook reads the ticket headers of the tracker of hand-run
  maps above the session's directory (`.scratch/<map>/issues/*.md` under the nearest directory
  that holds `.scratch/<map>/map.md`) and records, in the session's own statusline file, each
  ticket whose `Status:` is `open` or `claimed` and whose `Claimed:` line carries the session's
  full id. Nothing shorter than the full id matches: a session's name can pass to another live
  session, and its id cannot. The value is read at session start and right after a Write or an
  Edit of a ticket (new hook `statusline/claim.py`), and at every prompt and turn end
  (`statusline/sync.py`, whose line gains a `claim` clause and whose two gate lines now read
  `model+claim+mcp not refreshed`). An edit that itself writes a `Claimed:` line without the id
  draws one notice, to the user and to the model. A new launch of a session clears the server
  sections of its file and keeps `claim`. The status bar shows the value as its `tk:` token (the
  entry above). Glossary: **Session section** in `CONTEXT.md`.
- **A plugin option turns knowledge capture off** (2026-10-06). `enable_knowledge_capture` is a
  boolean that is on by default, with `IVY_DISPATCH_G6` as its environment twin: an off from
  either name wins, and the variable now accepts `0`, `false`, `no` and `off`, where only `0`
  counted. The Stop hook `record/turn-end.py` reads the switch where the record would be written.
  While it is off the hook writes no `gate_dispatched{gate=g6}`, and its `[ivy-session]` line ends
  `G6: off by <name>; nothing recorded`, naming the name that says off. Off stops new records
  only: one already in the journal stays owed, and candidates seen while off are offered again
  once the gate is back on. The orchestrator no longer checks the variable itself, so a
  switched-off gate no longer leaves a record owed. Glossary: **Knowledge capture** in
  `CONTEXT.md`.
- **The statusline cache rulings** (hook-review map ticket 39, 2026-09-22, landing ticket 19's R2,
  R4, R5, R6 and R7; R3 landed with journal map 17 the same day). **Server facts are
  workspace-wide (R2)**: `mcp`, `lsp` and `workspace` describe the one server and root a
  workspace has, so `lib/statusline_cache/shared.py` files them in the `default` partition
  whatever `ivy_workspace` selects (`WORKSPACE_WIDE_SECTIONS`, `_group_for_section`; a mixed
  `update_sections` splits into one locked write per file), the callers stop passing a group
  (`mcp/health.py`, `mcp/indexing-ready.py`), and the renderer reads both partitions — the
  `default` file for the server segments, the group file for the workflow ones, one `jq` pass per
  existing file and the cold-start visual only when neither exists. Until then `health.py` filed
  the one server's status under `bgp/` while the renderer read one file, so the `mcp` segment of
  every non-default selection showed whatever a default-partition session had last written.
  **`last_checked_at` is re-stamped on every write (R5)** unless the caller's own data carries it;
  it was tested against the merged dict, which froze the stamp at the first write — `bgp`'s sat at
  2026-05-04. **The two orphan writes go (R6)**: `record/skill-invocation.py`'s `active_skill` and
  `render/workflow-aware-annotation.py`'s `active_agent` had no reader, and the skill hook's line
  now ends in the T1 clause for the flag it still touches; `health.py` and `indexing-wait.py` cite
  their writes too, which drains the write-discipline ratchet to `posttooluse/lint/ivy.py`.
  **`migrate_legacy_cache` is retired (R4)**: ticket 19 found no legacy `<hash>/statusline.json`
  in 24 cache directories while the migration ran on every SessionStart; a legacy file on disk is
  left where it is. **The residue sweep also removes a dead workspace cache (R7)** — a
  `cache/<hash>/` whose `default/statusline.json` records a `workspace.root` that no longer exists;
  no root, no file or unreadable is kept and counted, the caller's own never removed — and the
  SessionEnd hook removes the ending session's own overlay directory from every group partition
  (`clear_session_overlays`, payload key only). Glossary: **workspace-wide section** and
  **per-protocol section** in `CONTEXT.md`. Wire probes `cache-shared-sections` and
  `cache-sweep-and-legacy`, red on a `git archive` freeze of `d79d13c` and green on the landed tree.
- **One session-id rule: the id is bare, passed down, resolved in one written order, and never
  `unknown`** (journal map ticket 19, 2026-09-22, landing ticket 11's seven rulings — the map's
  last landing; ivy-lsp `08401a2`). Three resolvers carried three orders, and the
  SessionStart hook published a fourth form of the id: `workspace/detect.py` wrote
  `%Y-%m-%dT%H%M-<id>` to the env file and to two session files (one keyed on the detected root,
  one on `resolve_workspace_root()`), the engine hashed its file on `$IVY_WORKSPACE_ROOT or cwd`
  and re-resolved on every log record through a 5 s cache, a dead engine `resolve_session_id`
  ranked `CLAUDE_SESSION_ID` first, and both bash launchers fell back to a list of their own that
  ended in `echo "unknown"` — which the launcher's non-empty check accepted, so `sessions/unknown/`
  was what an unresolved launch wrote into. Now: the order is written once, in
  `lib/hook_utils/session.py::resolve_session_id_with_source`'s docstring (payload,
  `IVY_SESSION_ID`, `CLAUDE_SESSION_ID`, `CLAUDE_CODE_SESSION_ID`, the file keyed on the resolved
  workspace root, unresolved); the engine's `get_session_id` mirrors it, returns `None` when
  nothing resolves, and `__main__` **pins** the answer once at startup (`pin_session_id`; the cache
  and the dead resolver are gone); `workspace-common.sh::resolve_session_id` is a caller of the
  Python resolver only — it sets `RESOLVED_SESSION_ID` and `RESOLVED_SESSION_SOURCE` and echoes
  nothing (a `$(…)` capture would run it in a subshell and lose the source), or returns 1 — and
  `start-ivy-server.sh` / `start-serena.sh` log `Session id resolved:
  <id> (source: …)` or `Session id unresolved`, creating no directory and exporting nothing on the
  latter; the engine's unresolved process gets a disabled logger, one warning, and a rotating log
  at `<tempdir>/ivy-lsp-<pid>.log`. `workspace/detect.py` publishes the **bare** id, writes **one**
  session file keyed on `resolve_workspace_root()` (unlinking the detected-root one), and creates
  `sessions/by-start/<stamp>-<id>` → `../<id>` beside the session directory it now makes at
  SessionStart (idempotent per id). Tests: `tests/test_session_id_order_parity.py` (the two
  docstrings equal, the two resolvers agreeing on id and source for every line of the order, no
  bash copy), `tests/test_session_id_publication.py` (the bare env-file line, one session file,
  the link, idempotence), four new `tests/test_start_ivy_server.py` cases (inherited, delegated
  with its source, no source → no directory, the literal `unknown` refused), and the engine's
  rewritten `test_session_observability.py` (the `sessions/unknown/` assertion inverted on purpose).
  Docs: the README's `IVY_SESSION_ID` / `CLAUDE_SESSION_ID` rows, internals §11.1, and
  `hooks/scripts/observability/README.md` § "How a session is named". Wire probe `session-id-bare`.
- **G1 and G6 are recorded by hooks at their triggers** (hook-review map ticket 33, 2026-09-22,
  landing ticket 15's rulings). From 2026-09-11 the orchestrator was told to write both gates'
  `gate_dispatched` itself. Neither instruction ever executed: 16 blueprint-done sets and 306 turn
  ends, zero rows. Meanwhile every gate with a hook writer had records.
  - **G1.** The new PostToolUse hook `record/g1-blueprint-done.py`, on `mcp__.*ivy_workflow_state`,
    appends `gate_dispatched{g1, artifact: <home>/.panther-ivy/build-state.yaml}` when the engine
    accepts a `set` to `phase=blueprint-done`. `methodology` comes from the build state, and the
    session rides the envelope, so G1 drains through Phase 1.4's `owed_gates` like g0b/g2–g5. It is
    idempotent per session with no time window, via `owed_gates(…, window_hours=None)`, which is new.
  - **G6.** `record/turn-end.py` counts `apply_dedup(extract_candidates(journal, since, T))` after
    each `turn_end`. On a non-empty batch it appends `gate_dispatched{g6, candidate_count, since_ts,
    turn_end_ts}` at every such turn end; that is ruling 2, which overrides the cross-map note. The
    `[ivy-session]` line now always says which happened, `G6: no fresh candidates` included.
  - **Registry.** The three fields are optional `gate_dispatched` fields in the hook registry and the
    engine mirror (ivy-lsp, same ticket), which turns `test_full_payload_schema_matches_across_repos`
    green again.
  - **One writer per gate.** Phase 1.4's G1 step 0 and the G6 branch's step 8 are deleted. The G6
    branch now pairs the newest hook-written record against a later g6 verdict and rebuilds its
    batch from that record's window. `_JOURNALLED_GATES` stays `{g0, g7, g8}`, now pinned directly.
  - **Also fixed.** `knowledge_capture` no longer offers G6's own `gate_verdict` as a candidate.
    That verdict sits on the new window's inclusive lower bound, so an unsound G6 verdict would
    otherwise have re-armed G6 at every later turn end.
- **One resolver names the session directory, and observability is on by default on both
  surfaces** (journal map ticket 18, 2026-09-22, landing ticket 10's rulings 1, 2 and 4 and its
  landing assumption; plugin `1865aa0`; ivy-lsp `b6ae0cc`). `scripts/start-ivy-server.sh` computed
  its own `${IVY_WORKSPACE_ROOT}/.observability/sessions/${IVY_SESSION_ID}` for the main log and
  the debug trace while the engine it launched resolved its `events.jsonl` through
  `IVY_OBSERVABILITY_DIR` — one session, two roots, which is what the four 2026-09-18/21 probe
  sessions holding only a launcher log were. `workspace-common.sh` gains
  `resolve_session_log_dir`, shaped like `resolve_session_id`: one `python3 -c` call into the
  hooks' `lib.hook_utils.resolve_log_dir`, the old expression surviving only as a fallback the
  launcher names in its log (`session dir resolved by bash fallback`). `IVY_OBSERVABILITY_DIR`
  therefore redirects every file of a session and an isolated run leaves nothing in the live tree
  (the `journal-stamp-engine-row` probe now asserts it). The launcher's PID and heartbeat
  directories honour `IVY_LSP_PID_DIR` (which `cleanup/stale-pids.py` already did — the two
  disagreed) and `IVY_LSP_SESSIONS_DIR`, so `tests/test_start_ivy_server.py` runs the real script
  without touching `/tmp`. `tests/test_log_dir_parity.py` pins the plugin resolver equal to the
  engine's on the two levels the launcher reaches and records the tempdir level as a by-design
  difference it never reaches, and pins `IVY_OBSERVABILITY_ENABLED`'s default `1` on both surfaces:
  the engine's used to follow `IVY_LSP_DEBUG_LOG`, so Serena's `IvyLanguageServer`, spawned with no
  environment, was the one server writing no events; the same spawn's fallback log is now named
  `ivy-<mode>-<ts>-<pid>.log` as the launcher names it, not `ivy-lsp.log`. Docs: the README's env
  rows, and `hooks/scripts/observability/README.md` names the three spawn paths and the one
  precedence. 19's launcher lines are untouched.
- **The observability stream mirrors WARNING and above, and one reaper sweeps per-session
  residue** (journal map ticket 17, 2026-09-22, landing ticket 09's two rulings; plugin `41b66e3`
  code, `210f56b` config/docs/probe; ivy-lsp `6b971e4`). The engine's `SessionJsonLogHandler`
  mirrored every root log record into `events.jsonl` at DEBUG, so the stream was a JSON twin of
  `ivy-lsp.log`: 79% of a measured 17,925-row stream was DEBUG and the 113 real warnings were 0.6%
  of it. The handler's level now comes from `IVY_OBSERVABILITY_LOG_LEVEL` (default `WARNING`; a new
  `userConfig.observability_log_level` row wired through `settings.json`, `.mcp.json` and
  `.lsp.json`; `IVY_LSP_DEBUG_LOG=1` keeps the text log at full verbosity), the structured `mcp`
  and `analysis` rows never pass through it, and `describe_logging_config` reports the level.
  `workspace/detect.py`'s SessionStart sweep — which existed as `_prune_old_sessions` and keyed on
  the directory's own mtime, deleted the calling session's directory on a resume older than a
  week, looked only under the workspace root, ignored the statusline overlay directories
  `journaling-internals.md` §12.5 promised a reaper for, and said nothing — is now
  `_sweep_session_residue`: the observability root resolves as `resolve_log_dir` does
  (`IVY_OBSERVABILITY_DIR`, else the detected root), every foreign directory whose **newest entry**
  (`lib.side_state.newest_mtime`, promoted from the side-state reaper's `_newest_mtime`) is older
  than seven days goes, under that root and under every `cache/<ws>/<group>/sessions` of the
  statusline cache; the caller's own directories (its bare id, any `<stamp>-<id>` of it,
  `$IVY_SESSION_ID`) never go; the `by-start/` index ticket 19 adds is skipped and its dangling
  links are unlinked; no symlink is followed; a payload with no session id sweeps nothing and warns.
  The `[ivy-workspace]` status line gains `[ivy-cleanup] swept N observability session dir(s), M
  statusline overlay dir(s)` only when something was removed. Docs: internals §11.1 (two families,
  two clocks), §12.3 and §12.5 (the reaper has a name), the README env table, the `[ivy-workspace]`
  row here. Tests: `tests/test_session_residue_sweep.py` (eleven, in-process and through
  `run_hook`) and the engine's mirror-level tests. Wire probe `observability-sweep` PASS: a
  three-week-old foreign directory is gone after SessionStart, a three-week-old directory whose file
  was written today stays, the run's own directory stays (the case redirects the observability root
  into scratch, because the headless Bash sandbox refuses writes under the harness's run directory).
- **The render, statusline and prompt family's unowned findings** (hook-review map ticket 31,
  2026-09-22). **The session summary had never worked in the real topology**: `find_modified_ivy_files`
  ran its three `git` calls with no `cwd=`, and every hook's cwd is the PANTHER superproject, where
  a `.ivy` edit moves only the `panther_ivy` gitlink — so the Stop summary no-opped after every real
  edit ever made. The calls now run in the workspace root `workspace_root.py` resolves, return
  absolute paths (so `build_summary` can read them from any cwd), and take 2 s each rather than 5
  under a 10 s Stop registration; `main.py` shows each lint line relative to that root. Pinned by a
  superproject/submodule fixture — the flat-repo cases stay green. **The SessionStart primer stopped
  teaching workflow names that do not exist**: `NO_FIX_WITHOUT_VERIFY (verify)` → `(refine)` and
  `NO_LAYER_WITHOUT_SCAFFOLD (build)` → `(scaffold)`, delivered 20× in 14 sessions, and
  `test_iron_law_card_parity.py` now pins *both* the primer and the card to each law's `workflow=`
  attribute in `iron-laws.md`, so a workflow rename carries them along instead of leaving them
  behind. **`render/workflow-aware-annotation.py` says where it wrote**: the `.ivy` branch emits
  `[ivy-state] recorded test_file <basename> to <overlay path>` on both branches — inside a workflow
  it replaces an `[ivy-noop]` that denied a write which had just happened; outside one the
  orientation hint stays in `additionalContext` — and with no workspace root it says
  `not recorded (no workspace)` rather than naming a file nothing wrote. **A timed-out or vacuous
  verify that names no isolate renders `*`**, the journal's own sentinel, where `render/tool-result.py`
  said `unknown`. **`prompt/style.py` surfaces only this session's return-shape violations**: the
  predicate is the ENVELOPE `session_id` that journal ticket 14 stamps and ticket 29 pinned — an
  unstamped row is "not mine" (§4.3), and a row carrying the id in its payload instead is ignored
  with a warning naming the drifted writer; before this a peer's violation was injected into this
  session's model as its own. **`workspace/scope.py`'s docstring says what the hook is** — an
  orientation hint and the iron laws' only live delivery, warning permanently (ticket 18 ruling 1) —
  dropping the promotion clause and a `blocking` keyword argument that never existed;
  `tests/test_workspace_scope.py` now cites that ruling instead of a file that is gone. Two of the
  ticket's sites landed elsewhere and are recorded, not redone: `statusline/sync.py`'s destination
  resolver and this hook's `WorkflowContext.visible(payload_session_id(...))` call, both journal map
  ticket 16 at plugin `ac98a6b`. **The write-discipline lint resolves import aliases**: a writer
  bound as `update_overlay_from_hook as _overlay_update` was invisible to
  `test_observability_write_discipline.py`, which matched the called name and never what the import
  bound, so the annotation hook's overlay write went unchecked; `update_overlay_from_hook` and
  `mark_session_activity` are now write names. Resolving aliases exposed six uncited writers, not
  the two the plan predicted — the two are fixed here and the other four (`mcp/health.py`,
  `mcp/indexing-wait.py`, `posttooluse/lint/ivy.py`, `record/skill-invocation.py`) sit in the
  lint's `_KNOWN_UNCITED_WRITERS` ratchet, which fails on a stale entry so the set only shrinks;
  ticket 39 owns the first, second and fourth through R2 and R6. **`mcp/activity.py` reports its
  write**: `[ivy-activity] recorded 1 activity signal (mcp:<tool>) to side-state slot
  SESSION_ACTIVITY`, the slot standing in for a path exactly as the watermark hook's line does
  (a slot has no caller-visible path; `SideState.path()` is for append-logs), and
  `not recorded (session unknown)` when the payload names no session; until then the action path
  was an `[ivy-noop]`, a write calling itself a no-op.
- **A journal row is filed by the workflow it belongs to, never by the workspace** (journal map
  ticket 16, 2026-09-22, landing ticket 06's eight rulings; plugin `ac98a6b` code, `2056597` docs,
  `8d933dd` probes; ivy-lsp `ab75700` + `54077aa`). The hook resolver used to go artifact path →
  own flag → the workspace's `active_group` → a scan of every flag → the `protocol-testing/` root,
  which filed a minip workflow's G3 on a bgp test file in bgp, where minip's `owed_gates` never read
  it, and let a critic fan-out's workspace switch redirect a peer's bgp gate into minip. Now
  `lib/workflow_state/context.py::journal_destination(protocol, session_id)` is explicit protocol →
  the one flag this session owns → `None`, with no artifact step, no workspace file and no scan;
  `find_protocol_dir` and `resolve_protocol_from_workspace` are gone with their exports, while
  `protocol_from_path` stays for the drift hooks, which name the protocol a call is *about*.
  `find_active_flags()` sweeps every home — every `protocol-testing/<protocol>/` with a flag plus
  the **plugin home**, `protocol-testing/.panther-ivy/`, addressed as `protocol="plugin"` for work
  that concerns no protocol — and `home_label` / `protocol_dir_for` / `PLUGIN_HOME` name them.
  `WorkflowContext.current(protocol, session_id)` is the writers' resolver;
  `WorkflowContext.visible(session_id)` (own flag, else the only flag there is, else nothing) is
  the render hooks' (`tool-result`, `summary/main`, `workflow-aware-annotation`); `prompt/style.py`
  stays strict to the session's own flag. Writers: `posttooluse/gates/run-gate.py` drops its
  `artifact_hint` (the edited file is the row's `artifact`, never its address);
  `record/workflow-error.py` and `mcp/retry.py` pass the tool's `protocol` and the payload's
  session id; `record/workflow-session.py` requires `tool_input.protocol` and, before stamping,
  ends this session's flag in every *other* home with `workflow_ended {superseded}` (one session,
  one flag); `cleanup/stale-workflow.py` sweeps every home, decides each flag on its own and
  reports the sweep in one `[ivy-cleanup]` envelope whose one T2 clause names every journal an
  `expired` end row reached (no PROJECT.md for the plugin home); `statusline/sync.py` mirrors own
  flag → the active group's → the sole flag; `render/project-md.py` drops the `active_group`
  fallback and renders nothing for a call naming no protocol or `plugin`. On the engine every
  write — `set`, `clear`, `set_build`, `append_journal` — is **refused without `protocol`** (reads
  keep the workspace scope), a write under a root with no `protocol-testing/` says so, and
  `ivy_verify` takes an optional `protocol` and writes no `verify_result` without it (`warnings`
  says why); `lib/hook_utils/tool_params.py` declares it. Docs: contract §1 "Where a row goes",
  writers §3 "Destination", internals §4.3 / §10.2 / §10.5, the consumer table in
  `postuse-hook-ordering.md`, every documented `ivy_verify(` names `protocol`,
  `meta-self-mod-ops` sets `protocol="plugin"`, `CONTEXT.md` gains Home / Plugin home /
  Destination / Workspace, and `docs/adr/0003-rows-are-filed-by-workflow-never-by-workspace.md`
  records the three rejected shapes. Tests: fixture flags are stamped and payloads carry the
  session id (an unstamped flag is nobody's), `test_protocol_dir_concurrency.py` is rewritten
  around `journal_destination` and guards that no journal writer resolves its home bare. Wire
  probes `plugin-home-g0b` (a `plugin` session's G0b lands in the plugin home while the workspace
  names bgp) and `cross-protocol-verify` (a minip workflow's `ivy_verify` on a bgp file journals in
  minip) both PASS. History stays as written. Closes hook-review 29 item 3 and map #1's
  `active_group` HIGH.
- **The `record/` family's three unowned findings** (hook-review ticket 29, 2026-09-22). `turn_end`'s
  **`clean` is derived** instead of asserted: it was a literal `True` with a comment saying no
  turn-level error state was reachable from a Stop hook — true when written, untrue once ticket 37
  put the outcome record on disk, so all 306 archived rows call their turn clean, crashes included.
  New `lib/hook_utils/unfinished.py::turn_clean` answers ticket 11's ruling 7 from a bounded tail of
  that record: false when, since the previous `turn_end`, a hook's end row read `crash` or `silent`,
  or a run started and never finished within its `hooks.json` budget. It anchors on the newest end
  row of `record/turn-end.py` itself, so a crash marks *its own* turn and not the rest of the
  session; it derives unfinished-ness rather than trusting `overdue` rows (ticket 12's amendment —
  Stop runs in parallel with `observe.py`, so that row may not exist yet); it takes **no lock**,
  because `append_record` holds the record's own and `flock` would deadlock the hook against its
  own writes; and it never raises, returning `(True, ["clean unknown: …"])` — unknown is not dirty,
  and is not silent either. The reasons ride the line, not the payload (`clean` stays a bool; a new
  field would need both repos' registries): `[ivy-session] recorded clean=false (crash:
  mcp/health.py; unfinished: posttooluse/lint/python-format.py); turn_end appended to journal at …`.
  `record/askuserquestion.py` **stops claiming records it did not write**: `_append_jsonl` returned
  `None` both when no directory resolved and when the write raised, and both rendered as `recorded …
  to (no log dir)` — a T1 persistence claim for data that reached no file, naming a cause that was
  not the cause. A failed write now reads `[ivy-question] JSONL write FAILED at <path>: <err> — N
  question(s), M answer(s) NOT recorded (id=…)` and never begins with `recorded`; `(no log dir)`
  means only that no directory resolved. That log was also **unbounded** (2.90 MB across three files
  in the live tree) because it is not a side-state slot — it lives under a protocol directory — so
  the new public `lib.side_state.rotate_log(path, *, max_bytes, backups)` lends it the one rotation
  implementation under the same lock, at the slots' own 5 MiB × 5 generations, creating nothing when
  the file is absent. `record/skill-invocation.py`'s references listing **names the cap that
  actually stopped it**: `_load_references` breaks on the file-count cap and on the char budget and
  blamed the budget for both, so six tiny files were reported as exceeding 8000 characters; it now
  returns which one stopped it and the listing and the `[references-cap-hit]` stderr line say
  `exceeded the 5-file auto-load cap` or `exceeded the 8000-char auto-load budget` accordingly. Its
  dead `journal_suffix = ""`, interpolated into three messages since the journal write was removed,
  is gone with the unused `import os` in both record hooks. Three sibling sites of the same ticket
  landed elsewhere and are recorded here only: `record/workflow-error.py`'s G4 artifact (journal map
  15, `e9d6431`), `record/workflow-session.py:70`'s protocol resolution (plugin `244f772`), and
  `record/return-shape.py`'s `session_id` stamp (journal map 14, `43e0616`) — whose envelope-key
  placement this landing pins in `tests/test_return_shape.py`.
- **Unfinished-run detection** (hook-review ticket 12's rulings, landed by ticket 38, 2026-09-22).
  Ticket 37 made a killed hook's timeout *visible after the fact* — a `start` row with no `end` row
  in `hook-outcomes.jsonl` — but only to someone who ran
  `/panther-ivy-plugin:hook-outcomes` and asked. `observability/observe.py` now notices it by
  itself at the next event of the same session: the new `lib/hook_utils/unfinished.py` reads a
  bounded 512 KiB tail of the record under its own lock sidecar, writes one `overdue` row per run
  past its registration's `timeout` (`{…, "phase": "overdue", "budget_s", "by":
  "observability/observe.py"}`, no margin), and hands back what to say. The user gets an
  unfilterable `[ivy-hook] UNFINISHED <hook> <event>: did not finish within its <N> s budget` on
  every such run; the model gets `[ivy-hook] <hook> did not finish on <event> within its <N> s
  budget: its gate or effect did not happen` once per session per `(hook, argv)` — for
  `mcp/health.py` and `mcp/indexing-ready.py`, `…: the readiness check did not run; the call was
  allowed (tool <tool>, tool_use_id <id>)` — on the events whose envelope carries
  `additionalContext` and never inside a subagent. All of it rides the ONE envelope the observer
  already emits, the circuit breaker's included. The reconcile has a 0.5 s wall-clock ceiling under
  observe's tightest (2 s SessionEnd) registration and reports overrunning it as `[ivy-hook]
  reconcile skipped: …` rather than going quiet; it writes nothing under
  `IVY_OBSERVABILITY_ENABLED=0` or for a payload naming no session. `scripts/render-hook-outcomes.py`
  now distinguishes a run the observer *found* unfinished (`UNFINISHED - found <HH:MM:SS> by <by>,
  <N> s budget`) from one nobody has noticed yet, and `late` narrows to a run that carried an
  `overdue` row and ended anyway. New slot `RECONCILE_ANCHOR`; the budget table moves out of the
  reader into `unfinished.py` so the surface that judges a run and the surface that reports it read
  one table. Glossary term *Unfinished run* in `CONTEXT.md`; `output-style.md` drops its claim that
  `~/.claude/debug/<session uuid>.txt` tells a timeout from a never-invoked hook — ticket 12
  measured that it logs no hook start, timeout or kill.
- `gate_dispatched.artifact` is a filesystem path to the one thing the gate judged, never free
  text (journal map ticket 15 landing 04's rulings, 2026-09-21): G4 records `ivy_verify`'s
  `relative_path` resolved against the workspace root and `null` when absent, never the protocol
  directory (all 24 archived G4 rows carry the directory — hook-review 29 item 1); G0b records the
  plan file and puts the action it judges in the new optional `observed_action` (free text, 500-char
  cap); G5 records `output_dir` or `null`. `methodology` is closed to `{nct, nact, nsct}` and
  omitted when the writer has no value. Both registries gain `_FIELD_SHAPES`: an `artifact` holding
  a newline or more than 1,024 characters is moved into a warning and written as `null`.
  `owed_gates` rows carry `observed_action`. Rows on disk are not retro-edited. Wire-probed by
  `scripts/probe/cases/g0b-observed-action.json`. (The g0/g7/g8 sentinel strings in
  `record/agent-dispatch.py` become `null` in a follow-up, once hook-review 28's edit of that file
  lands.)
- **The outcome record** (hook-review ticket 11's rulings, landed by ticket 37, 2026-09-21).
  `run_hook_main` writes a `start` row before every hook's `main` and an `end` row after it to
  `.observability/sessions/<sid>/hook-outcomes.jsonl` (the `HOOK_OUTCOMES` slot, rotated like
  `hook-events.jsonl`): `outcome` is `context` / `message` / `noop` / `deny` / `silent` / `crash`
  / `exit`, with `exc`, `at`, `code` and a 200 B `detail` when relevant, and `tool` +
  `tool_use_id` on tool events. A start row with no end row past the registration's timeout is a
  timeout's evidence. A crash is now also told to the model once per session per (hook, exception
  type), on the events whose envelope carries `additionalContext` and never inside a subagent.
  `session/start/check-hook-paths.py` leaves the tree check's summary on its own end row.
  `/panther-ivy-plugin:hook-outcomes` renders the two tables (`scripts/render-hook-outcomes.py`).
  `mcp/indexing-wait.py`'s dormant SIGTERM handler is deleted (ticket 12 ruling 9): it ended in
  `sys.exit(0)` and would have forged an `exit` end row for a run the runtime had killed.
- Every journal row carries `session_id` as a sixth envelope key beside `event_id` (journal
  map tickets 02 → 14, 2026-09-21): the bare Claude Code session id of the writer, or `null`.
  Hook writers take it from their own payload (`payload_session_id`); the engine writes `null`
  and returns the `event_id`(s) it wrote, and the new PostToolUse hook
  `record/journal-stamp.py` (`[ivy-stamp]`) rewrites exactly those rows under `journal_lock`.
  The payload-level stamp the four gate handlers and the G4 writer used to put in
  `gate_dispatched` is gone; `owed_gates` reads the envelope. Rows on disk from before the key
  read as `null` = "not mine".
- `lib/side_state/`: one owner for the thirteen per-session files hooks share between
  processes — session key from the payload (unknown fails closed), six kinds, three of them
  (counter, document, tally) taking a `flock` across the whole read-modify-write, per-slot
  durability, TTL, rotation and reaping. Glossary terms *side-state* and
  *slot* in `CONTEXT.md`; ADR-0002 (hooks never import the engine).
- **The drift card's two remaining surfaces (ticket 11 Landing 2).** Landing 1 computed staleness
  and showed it at session entry; it is now also said at the two moments it changes or matters.
  `posttooluse/drift/ivy-edit.py` reports when a `.ivy` edit has just invalidated the protocol's
  last recorded verdict — deriving the protocol from the *edited* path, not the active workspace,
  so editing one protocol never reports freshness about another. `pretooluse/drift-advisory.py`
  states both index and result staleness immediately before a verdict-bearing call, on an anchored
  matcher naming only `ivy_verify` and `ivy_compile` — exactly the two tools that write
  fingerprints, so it can never warn about a staleness the ledger cannot describe. It is deduped
  per session per subject and re-announces on a worsening, because repeating it before every call
  trains the reader to skip it while going quiet on a worsening loses the warning when it counts.
  Both warn and never block.
- Decision record 0022: the plugin's own Python starts through one script.
- For contributors: where a sandbox closes uv's cache, the README says how to fill another folder without the network
  and name it in `UV_CACHE_DIR`. The commit guard hands that variable on to the tests.

### Changed
- Triage, the error reference and the README files say what follows when the ivy-tools server has ended. In an
  interactive session its tools are missing until you reconnect it with `/mcp`; only in a headless session does the
  next ivy-tools call start it again, once. When a call answers that the server has disconnected, triage counts it as
  down without a second call, quotes that answer in its diagnosis, and does not go back to the diagnosis once the
  repair has begun.
- A hook names a statusline section and one catalogue (`lib/statusline_cache/catalogue.py`) says which file it is in,
  whether it is stamped, whether it can be provisional and what a new launch does to it. Hooks write, clear and read
  through one handle, `Statusline(session_id, group)`. The files and the bar are unchanged.
- The warning about a statusline section that could not be read names the section and no longer a function. The
  workflow mirror now gives it too when it cannot open the group file.
- The tool catalog, the error reference, the timing reference and the user guide follow the engine. A read-back
  counts only while its assertion stands, and `ivy_coverage` reports `confirmed`, `disputed` and `unconfirmed` in
  place of `judged` and `unjudged`. Every mode of `ivy_visualize` says when the requirement graph is not ready. A
  build names a folder that it cannot read and a faulty `.ivyworkspace`. The MCP server reads a new index at its
  next call, whichever process built it, so `/mcp` is no longer needed after a build, unless the server's first load
  of the stored indexes failed. Without `workspace_groups`, each protocol's folder is the group of the layers that lie
  in it, and a Language Server's own port takes no choice of workspace. The catalog lists what each action of
  `ivy_workspace` returns.
- The tool catalog says how the gate of `ivy_quality` finds an include. In a workspace with layers, a file outside
  every one of them reaches only its own folder and the library, so a new protocol needs its layer in `.ivyworkspace`.
  In one without layers, the file of any protocol resolves an include of its name.
- The timing reference counts `ivy_diagnostics(mode="full")` and `ivy_visualize(mode="summary")` as slow, as the tool
  catalog does, and gives the readings behind it: half of the calls end within a tenth of a second. It says that an
  instant tool answers within a second in about 19 of 20 calls.
- The tool catalog says what a write whose process was killed leaves in `.ivy-index/`, and which of those files may
  be deleted by hand.
- The hooks and the outcomes report read a time that ends in `Z` as it stands, because they run under Python 3.11.
- The line of a gate critic that starts in the background gives the time of its launch, in UTC.
- The glossary's entries **Resumption**, **Abandoned fan-out** and **Read-back** say what the hooks and the engine do
  now.
- The `[ivy-params]` card says that the server refuses a call with a parameter the tool does not declare, and runs
  nothing. It also says what a result in place of the refusal means: the running engine is another version than the
  plugin's, and an older one dropped the parameter. The card said that the call runs with defaults.
- The recovery card for a failed `ivy_index` advises no new build after a timeout or an answer that reads
  `still_computing`, because the build goes on. It names the job, the progress view and
  `ivy_index(protocol="<protocol>", action="stop")`. Every recovery card names a refused parameter among the failures
  that the same call cannot repair.
- The recovery card for `ivy_index`, and the `[ivy-params]` card on a call of it, say that a server whose `ivy_index`
  lists no `action` builds instead, so `/mcp` comes first there. Hooks are read anew at each call, while a server keeps
  the engine that it was started with.
- The refine procedure stops at Phase 3 when the reply of a compile is lost while the engine lives, and points to
  `ivy_status(mode="progress")`.
- The tool catalog describes `ivy_index` anew: its three actions, a build that outlives its call, how a second call
  joins it, what ends it, what a write that was cut leaves, what an index that could not be written looks like
  (`failed`, ERROR `internal_error`), and which server uses the new index when. The error reference, the timing
  reference and the user guide follow. The catalog also
  says what every tool does with a parameter it does not have, where `ivy_coverage` takes its requirements from in a
  call without a protocol, and how `ivy_visualize`, `ivy_quality` and `ivy_analysis(mode="scope")` name a file.
- The error reference and the tool catalog name a closed terminal (SIGHUP) among the ends after which the engine asks
  a running experiment to stop.
- The glossary's **Progress record** names the jobs of an index build.
- The README lists the mode `progress` of `ivy_status`.
- The hooks' index freshness follows the engine: an excluded folder below another excluded one changes nothing, and an
  exclusion of the place that a linked protocol folder leads to does not make its index stale.
- The propagation procedure clears the active workspace, asks again and sets it back when files outside it were left
  unread. The review procedure reads the module before it calls an instance's variable unguarded.
- The error reference and the tool catalog say where a lost `ivy_iut_test` experiment writes, and when it stops with
  its engine.
- The session card, the drift advisory and the readiness check of the tool calls treat a stored index as `stale_major`
  when a folder that can hold its files is excluded since its build, or no longer is. The card and the advisory name
  the folders and a faulty marker. When no file changed, the card names the folders before the count, and the advisory
  says that results count other folders than the workspace does now. An `.ivyworkspace` that is a link to nothing
  counts as faulty, as in the engine.
- The read-back auditor's prompt, its agent file and the journaling contract say that its input opens with `Event of
  the predicate: <event>` when the predicate watches one. The line holds names of the code and nothing from a comment
  or a path.
- A call whose Ivy engine ended is made once more, unchanged, and then left: the refine procedure, the retry card, the
  verify guidance and the error reference follow the engine's new answer, INCOMPLETE `aborted` without a Recoverable
  line. When the reply of that second call is lost while the engine lives, the call is looked up before the stop. The
  advice for a lost reply covers only an engine that still runs.
- The plugin's test suite needs Python 3.11 or newer, the version the hooks run under; under an older one it stops at
  once with one line. The README says how to make the environment.
- The tool catalog follows the engine: one rule for the folders that every tool leaves out, requirement manifests that
  could not be read, unguarded variables that an instance makes, and what `ivy_propagation` left unread.
- The folder that a session's files fall back to in the temporary folder is named `ivy-observability-<user id>`, in
  the hooks, the launchers and the engine. Files in the old `ivy-observability` folder are not read any more. A
  session that is open during the update and uses that folder starts with empty records, and its servers write in the
  old folder until it is restarted.
- The three critics of the plan gate G0 are numbered like those of the other gates. Critics described without a number
  close a gate only when all three are dispatched in one message; otherwise the gate stays owed.
- `/set-workspace` names no workspace group in its help; it points to `ivy_workspace(action="list")`.
- A launch logs one line when `IVY_WORKSPACE_ROOT` names no existing folder, and says on standard error where the
  session's files are when the temporary folder is the folder it started in.
- The type checker's settings name Python 3.11, the least version the repository requires, and a test holds the two
  equal.
- The session card and the gates read a stored index at format 37, the format the engine now writes. An index stored
  at any other format shows as stale, with both numbers named, until it is built again.
- An index that was copied or renamed with its protocol folder shows as stale, for the engine refuses it. Files in a
  folder that the build was told to exclude no longer count as not indexed, so a new index of such a protocol is
  fresh.
- The triage procedure no longer looks for a port conflict when the MCP server is dead: that server speaks over stdio
  and binds no port. It says what a port file is, who removes a stale one, and that PID files are in the Session
  folders. The G7 critic's prompt agrees about ports.
- The triage texts say how a dead Language Server comes back: Claude Code starts a crashed one again at the next LSP
  request, up to three times. One that stays down comes back with `/reload-plugins` or a fresh session; one that runs
  and does not answer, with a fresh session.
- The error reference says what a user can do about a sidecar of another workspace root: start a fresh session in the
  right folder. The number to test with `ps -p` is the one inside the PID file, not the one in its name, and the
  engine is no longer named among those who remove stale files.
- At the clear, the line of `clear-held-claims.py` says how to put right a tickets folder that it could not list, as
  the record hooks do: move the file in its place, repair the link, or change the permissions.
- The tool catalog says which folders the search for requirement manifests skips, by name and by the project's
  setting, and what `ivy_manifest` answers when a folder may not be read.
- The tool catalog says which errors of the public-action probe stay on their isolate, and that an RFC host that sends
  a fetch on to a malformed address reads ERROR `invalid_argument`.
- After an `ivy_verify` that gives no verdict, the hooks give the refine procedure's steps. When a lost reply is lost
  again, `ivy_status(mode="progress")` decides whether to call one last time. A lost reply that is not recoverable, a
  cancelled call and a tool that failed stop the caller. An aborted run, or one that waited too long for a slot, is
  called once more. A refused call is still corrected and made again.
- Only its owner can open a Session folder (mode 0700), and the hooks, the server launchers and the status bar create
  their files in it with 0600. A launcher's log without a session, in `/tmp` or where you name it, gets 0600 too. A
  session start in a workspace also closes the older Session folders of that workspace that the `by-start/` index
  lists; any other keeps its mode until a hook or a launcher writes to it. The folders above keep theirs. If the file
  system refuses the mode, the write still happens, and a launcher says so once in its log.
- A withdrawal and a dismissed question that cannot list a home's tickets folder say how to repair it. They named the
  error alone.
- The tool catalog tells what a failed RFC search, a port out of range, a refused redirect, a declared type of another
  form, a `close_effort` over an unreadable tickets folder and a report narrowed to an effort read. It says that
  structural diagnostics with no include resolver count as evaluated, never as discharged.
- The copy of the engine's outcome contract follows the engine: the index freshness `absent` is no longer handled.
- The tool catalog says that a Language Server whose process pool breaks reads the files without a result one by one,
  and no longer lists a pool that gives back too little among the ways the deep index ends early.
- The tool catalog says where the suggestion for a misspelt include comes from: a file of the workspace (of the active
  one alone when one is set), else a module of the library folder that includes are read from, by one rule of
  nearness.
- The tool catalog and the error reference say that `ivy_verify`, `ivy_compile`, `ivy_model_info` and
  `ivy_assumptions` refuse a file that is no `.ivy` file. The catalog says how a fan-out reads when an error of Ivy's
  own ended its probe.
- The error reference says that a delegated call is answered at once when its sidecar's process ends.
- The tool catalog says that an `ivy_assumptions` call ends its running compile when it is cancelled or its budget
  runs out. The timing reference says that each event loop of a server has its own slots for tool calls, and that they
  follow a changed limit.
- When the reply of a verification is lost twice, the refine procedure asks the engine about the call
  (`ivy_status(mode="progress")`). If the call is still in flight or done, refine makes it once more and then stops;
  if not, it stops and says so. It stopped at the second loss before. A lost reply that reads `**Recoverable**: false`
  stops it at once.
- The hook runs of the two key/value tool test files go through `tests/_hook_run.run_hook_script`.
- `optimize seed-eval` takes its judge from the function that builds the search's judge, so both score one rubric
  against one list of labels.
- The tool catalog says that a Language Server that may start no process pool reads the files of its deep index one by
  one, and no longer lists a refused pool among the ways the run ends early.
- The tool catalog says that a mistyped include is an error with its suggestion, for a workspace file and for a module
  of Ivy's library, and that no tool reads a requirements manifest in a folder the project excludes.
- The tool catalog says what a client's cancel stops, how long the run has to end, and which `verify_result` row a
  cancelled `ivy_verify` leaves. The journal rule says why that row's `session_id` stays null.
- The copy of the outcome contract follows the engine: a crash on an exception class defined inside a function is
  named.
- The tool catalog and the error reference follow the engine's refusals: a workspace with no groups and an RFC fetch
  with no network read ERROR `environment_missing`. They also say how `ivy_diagnostics` uses `min_severity` and
  `layers` in structural mode, and which types `ivy_propagation(mode="serdes")` knows.
- The warning about a citation that a hook writes names the closed folder or file and its remedy, in the engine's
  words.
- The tool catalog names the refusals of `ivy_workflow_state` over a folder it cannot use: which folder, what is wrong
  with it and the remedy where one is known, for a write, a read, a record act, a record that cannot be reached and a
  withdrawal that cannot list the tickets. It also names the refusal of a manifest that may not be read.
- Sixteen more test helpers start their hook through `tests/_hook_run.run_hook_script`. The two shared helpers of the
  observer's tests now use the suite's own Python; the runs written inside a test still start `python3` from `PATH`.
- The tests of the scaffold reader, the `.ivy` structure check, the drift advisory, the result renderer and the hooks
  index cross only the public interface. One held name is left, in the outcome parity check.
- The tests of `evals/` cross only its public interface: they run `audit`, `seed-eval`, `run` and `splice`, a search's
  own evaluator, and `complete()` of the two CLI wrappers, instead of naming private functions and values.
- After a refused `ivy_verify`, G4 says to correct the call. Refine corrects its own bad argument and recompiles once,
  and stops when Ivy crashed or the server is at fault. When a compile folder cannot be prepared twice for the same
  cause, it hands back the question whether to rebuild the index: it cannot ask the user itself.
- A refused argument stays in the journal and is no longer offered as a lesson.
- The retry hook suggests no retry for a refused call, a `timeout` above the tool's budget included. When a retry
  fails too, a specialist ends its run with a `triage:` hint, and only the main conversation asks the user.
- The experimenter, not the refiner, compares the messages of a run on the wire with the number of iterations.
- When a run did not test the implementation, the main conversation asks you what follows and acts on the answer.
- **`/nct-health` ends with one independent review.** Triage writes the raw outputs to a file, and a second triage
  agent that has not seen the run judges them. It replaces the reviews that followed each phase of the check.
- `ivy-meta-agent` makes a plugin edit itself and audits it twice, and its journal is always the plugin's own.
- **The main conversation makes every dispatch and asks every question.** A specialist that needs another agent, or
  your answer, ends with one line that says so. The refiner, the experimenter and triage no longer hold `Agent`, and
  no procedure tells a specialist to start an agent, wait for an answer or run one in the background.
- The refiner runs the tests that its dispatch names, or every test of the protocol when it names none.
- **Each specialist holds the tools its procedure names.** All six read the server status and the workspace and may
  load a deferred tool. The builder may run shell commands and read an RFC. The reviewer may not edit or write files.
  The reviewer and triage keep no memory of their own; an existing `.claude/agent-memory-local/` folder stays unread.
- A call that names a value a tool does not take reads ERROR `invalid_argument`, and a missing path `file_not_found`.
  `internal_error` is now the server's own fault, or a failure that no other reason names. An Ivy that died on a
  Python exception reads `ivy_crashed`.
- **The tool catalog names the reads that a broken state folder refuses.** `ivy_workflow_state`'s `get`, `get_build`
  and `get_journal` answer `success: false`, with the path and the remedy, when `.panther-ivy` is no folder, is a link
  that leads nowhere or cannot be entered, or when the home folder cannot be entered. Its text on
  `ivy_manifest(mode="staleness")` says that a manifest whose root is no mapping is unreadable, and so not measured.
- The build procedure says that an effort is open when its `closed_at` is absent or null.
- **The loop runs every owed gate, one at a time, when a specialist returns and before it sends one out.** Until now
  it ran one gate per turn, and only before a dispatch, so a result could be reported before its review.
- **No specialist runs its own critics.** The gate sections of scaffold-ops, refine-ops, experiment-ops and triage-ops
  are gone. The builder ends its run after each change, and triage ends at its diagnosis with the restart question.
  The refiner and the experimenter run to their end.
- **`ivy_iut_test` is the one way the experimenter runs a test.** The route through `panther run` in Bash is gone. A
  run that needs longer raises `tool_timeouts.ivy_iut_test` in `.ivy-lsp.yaml`.
- `record/g1-blueprint-done.py` is now `record/phase-gates.py`.
- **An open GAP ticket refuses its gate only on the file its vote judged.** A G1 to G4 critic of another file runs.
  The file and the home are those of the dispatch row that the critic's tally binds to, so the refusal now also holds
  after the specialist has cleared its workflow flag. A G5 ticket still refuses every trace review, because each run
  has a folder of its own. A critic whose file is not known waits on every ticket of its gate. The refusal names the
  file, and `scripts/owed-gates.py` prints `blocked: <gate> on <file> by <ticket ids>`.
- The tool catalog says what an unreadable record gives: `ivy_manifest` names a manifest that does not load in
  `refresh`'s `warnings` and counts it as not evaluated in `staleness`; `ivy_workflow_state` refuses every write, the
  dossier and the Standing report over a broken state folder, and the acts that file a ticket when the tickets folder
  can take none. The Standing report's `counts` have `unreadable_folders`.
- **39 hook-test runners share one function.** 37 test files and two shared helpers each had their own copy of the
  `run_hook` fixture's code. They now call `run_hook_script` in `tests/_hook_run.py`, which the fixture returns. It
  takes arguments for the hook, variables to leave out, a whole environment, and a raw run that returns the process
  whatever its exit code; a test holds each option. Eleven helpers named `_run` that do another job have a name that
  says it. No test changes its id or what it asserts. Runners under other names keep their own call.
- Tests drop a loaded module through `drop_modules` in `tests/_module_table.py`, which takes its submodules with it. A
  test refuses a removal from `sys.modules` written by hand and names the file, the line and the code. The tests of
  the tree check put back the modules they drop, so tests that run after them in the same process no longer fail.
- An open audit row blocks a splice only when it could be a regression. A row that the seed failed or the candidate
  passed counts as compared, although the other side has no verdict.
- The payload list of a `gate_verdict` row names all thirteen optional fields that the contract's event table documents;
  it lacked eight. `.claude/rules/gate-verdicts.md` points to that table. A test compares the two; no warning changes.
- The tool catalog says once, for every reply that carries `deep_index_ended_early`, that its text prints the line
  `**Deep index ended early**` with the counts. It said so for `ivy_model_info` alone.
- **`scripts/owed-gates.py` says `blocked: none known` when it could not read a ticket and no other blocks a gate.** A
  line names the file, and the exit code is 0. A ticket with broken YAML gave `blocked: none`; one that is not UTF-8,
  or holds a date that does not exist, gave `no answer` and exit code 1. The list of blocked gates does not change.
- The tool catalog says that the paths in `ivy_visualize`'s summary are relative to the workspace root, and that
  `ivy_model_info` names the file it ran on and says when the deep index ended early.
- A whole-tree test run from a folder that git ignores reads the files there; before, some passed on an empty list
  and others failed.
- The tool catalogue says that the `force_tier` setting, too, can refuse to replace a fully parsed index.
- The loop skill runs that script to read a protocol's gates; the model no longer writes the Python itself. The hand
  count of a critic vote runs it again before it writes a `gate_verdict`, and says when it cannot settle the matter.
- The two knowledge-capture steps that call the library each give their own command, and tests run both. The vote
  command accepts spaces and lower case.
- The tool catalog says what a fan-out answers when Ivy goes missing during the call, and that a refused run names
  only its own Ivy module.
- The table that classifies a reply's status in the hooks' rendered-result reader takes its five words from the
  outcome contract, not from a copy.
- Helpers that several test files use live in `tests/_shared_helpers.py`, the documented tool parameters among them.
- Tests that need the real process table skip where `ps` cannot be read, instead of failing there. The skip is
  decided by trying `ps`, in `tests/_ps.py`; a `ps` that starts and never answers fails the test.
- The tests of seven hook modules reach them only through their public names, most by running the hook's `main()`.
- Twenty entries leave the list of allowed private reaches.
- The session summary counts an agent call that named no type, or a blank one, as `general-purpose`.
- An old event row with neither a type nor its key list is counted there too.
- `type not recorded` still counts a call whose row kept the type's key and no value; `no type given` is gone from
  that line.
- A critic's verdict also counts after "Final verdict:", in a table cell, after "(1)" and in a ticked box.
- "Verdict: UNSOUND" in ordinary letters counts when it is the whole line.
- A verdict a critic only quotes no longer counts: the reply is UNREADABLE and votes ABSTAIN.
- When several lines give the verdict, the tally keeps the first that names a finding, or a later one that repeats it
  with its place; a table or a sentence is read only when no line starts with the token.
- A gate record keeps each critic's reason from its JUSTIFICATION: or REASON: label, else from its verdict line.
- Gate records, gaps and `disagreements` name a critic by its dispatch number and agent id.
- A gate determination's `models` also list the advisors that answered inside each critic.
- The critic agents and the contract's template say JUSTIFICATION:, the label the gate rubrics use.
- `outcome_contract.py` is re-copied from the engine: only its docstrings and its recorded hash changed.
- The tool catalog and the error reference quote the engine's new "Ivy cannot run here: ..." refusal, which names every
  Ivy module that does not import.
- The tool catalog quotes `ivy_compile`'s "Invalid Ivy parameter" refusal as the engine words it.
- The statusline's `test` segment shows only this session's own current test file for the selected workspace.
- It is hidden when there is none; a file name an earlier version left in the shared cache is no longer shown.
- A `.ivy` edit whose hook input names no session records no current test file, and the hook's line says so.
- `tests/fixtures/ivy_structure_cases.json` holds the engine to the lint hook's reading of Ivy quoted symbols: three
  cases no longer differ and six are new. One difference is left: the hook compares brace counts, the engine tracks
  depth. The hook's behaviour is unchanged; its docstring now names that difference.
- **G2 and G3 audit only the files of the workflow's own protocol.** An `.ivy` file whose real path lies outside
  `protocol-testing/<protocol>/` is owed to no gate and journals nothing: the user gets a `not owed on <file>` line, and
  the model one sentence saying that no gate audits it. Another spelling of the directory on a disk that ignores case
  still counts as inside. The user guide's gate table and its list of
  printed lines say so. A session with two active workflows is told so, not that none is active.
- **The session summary reads the `#lang` header as the lint hook and the engine do.** A header after
  leading whitespace, or of any Ivy version, is no longer reported missing, and `#lang` text that does
  not open the file no longer passes. `tests/fixtures/ivy_structure_cases.json` now holds the summary
  to the same cases as the hook.
- An `ivy_iut_test` run that did not test the implementation is journalled as a finding, "the run did not test the
  implementation: <cause>", which knowledge capture skips. `/nct-iut-test` gains an INCOMPLETE template.
- **The hook library's list of ops skills is read from the skills on disk.** `OPS_SKILLS` in
  `lib/workflow_state/context.py` is computed at import from the plugin's `skills/*-ops`
  directories by a new public helper, `ops_skills(plugin_root)`, instead of typed by hand. The
  root comes from the file's own location, so no plugin environment is needed; a missing or
  unreadable `skills/` gives an empty set.
- The tool catalog's `ivy_compile` errors no longer describe a Docker route: `environment_missing` quotes the
  server's current message and says to install Ivy into its interpreter, and "Docker setup failed" is gone.
  The rendered-result roundtrip test's sample error is now "File not found", which the server still returns.
- The list of private harness names that the plugin's tests reach (`tests/_private_name_reach_allowlist.py`) says
  which of them are kept. Five of its subjects were changes that are not planned, while the file called every subject
  an open change. Each now reads `kept: … is not planned`. No entry is added or removed.
- **The suite's skips hide no failure, and every expected failure is strict.** A style hook that prints nothing now
  fails `tests/test_compose_style.py`, and a missing `python3` fails the hook tests of `tests/test_observability.py`;
  both skipped before. A dead expected failure in `tests/test_side_state_seam.py` is deleted. `pytest.ini` sets
  `xfail_strict = true`. The new `tests/test_skip_discipline.py` fails on a skip that is not named there with the
  machine or checkout fact it rests on, on a named skip that is gone or whose condition's text changed, and on an
  expected failure that is not strict. Two skips of `tests/test_user_guide_drift.py` are named as known exceptions.
- The SessionEnd cleanup's docstring (`hooks/scripts/cleanup/ivy-lsp.py`) names the hook that removes a stale
  workspace port file: the plugin's liveness hook, `mcp/health.py`. It named ivy-lsp's health module, and no engine
  code unlinks a stale workspace port file. Words only.
- The retry hook's docstring (`hooks/scripts/mcp/retry.py`) and its row in `hooks/scripts/mcp/README.md` say why the
  hook asks the model to retry rather than calling the tool itself. They said the hook protocol has no re-invoke
  primitive. A `type: "mcp_tool"` handler can call a tool, but it would repeat every failed call its matcher selects,
  with nobody judging the cause first, and the model would not see a successful reply. Words only.
- The plugin's copy of the stored-index format (`hooks/scripts/lib/freshness.py`) and the probe case that pins it
  (`scripts/probe/cases/card-index-dot-directory-rule.json`) move to 30 with ivy-lsp, whose stored model now carries
  a format stamp of its own; an index stored at 29 now reads as stale.
- The plugin's copy of the stored-index format (`hooks/scripts/lib/freshness.py`) and the probe case that pins it
  (`scripts/probe/cases/card-index-dot-directory-rule.json`) move to 29 with ivy-lsp, whose stored model now holds
  the calls made through a local copied from a formal or a local; an index stored at 28 now reads as stale.
- The plugin's copy of the stored-index format (`hooks/scripts/lib/freshness.py`) and the probe case that pins it
  (`scripts/probe/cases/card-index-dot-directory-rule.json`) move to 28 with ivy-lsp, whose stored model now holds
  the calls made through a local initialised by a bare field read; an index stored at 27 now reads as stale.
- **`ivy_status`'s catalog entry describes its progress mode, the catalog says when a repeat call is answered from
  an earlier run, and both parameter tables hold `call_id`** (2026-11-12). The engine now lists every call and job
  it runs or has just finished with `ivy_status(mode="progress")`, one record by `call_id`, and answers a repeat
  call of its 14 read-only tools from an earlier or concurrent run of the same call while nothing that run is dated
  by has changed. `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_status` entry gains the mode, `call_id`,
  the records' fields, every `extra` key and the closed phase set, the poll table's Notes column and its texts, the
  host merge, the argument error and a Concurrency row saying the tool takes no concurrency slot; a new intro
  paragraph names the 14 tools, what the same call is, which results are kept and for how long, what voids them,
  how a waiting retry reads, and that a recovered `ivy_verify` answer keeps the earlier run's journal ids and
  not-journalled warnings only for a call of that run's own session and `protocol`; and the reply-header and
  lost-in-flight text name `recovered_from`, `completed_at` and `recoverable` and quote the retry clause a lost
  reply's message now ends with while `progress_retention` is above 0, a retention of 0 turning recovery off, with
  `recoverable` false for every tool and no clause. `hooks/scripts/record/workflow-error.py` tells a lost
  `ivy_verify` reply that a retry recovers to retry the same call unchanged, never to narrow `isolate`, and
  `hooks/scripts/mcp/retry.py`'s card says the same before its timeout advice. `call_id` joins `ivy_status` in
  `hooks/scripts/lib/hook_utils/tool_params.py` and in `tests/test_documented_tool_params.py`'s own snapshot.
  `hooks/scripts/lib/outcome_contract.py` is the engine's `outcome.py` again, byte for byte, its reply header now
  writing **Recovered from**, **Completed at** and **Recoverable**, which the hooks' readers keep in the header and
  leave out of the verdict line.
  `tests/test_tool_catalog_progress_and_recovery.py` holds the entry to the engine's phase set, covered tools and
  retry clause. `CONTEXT.md` gains **Recovered result** and **Progress record**.
- **Both pre-warm options are off by default, and the MCP server loads its stored indexes at the first
  call that needs them** (2026-11-10). `enable_prewarm_model` and
  `enable_prewarm_graph` default to false in `plugin.json`, and their descriptions say what off now
  means: the ivy-tools MCP server reads every protocol's manifest at start, loads nothing more, and
  loads its stored indexes at the first call that needs them, unless one is out of date or was built
  by another engine, which pre-warms as before; on, a stage also loads the stored indexes at start.
  `scripts/workspace-common.sh`'s `export_prewarm_stages` takes `export_rfc_offline`'s shape: either
  name saying on exports the variable as `1`, over an inherited `0`; off, nothing is exported, so the
  engine's default decides. `tests/test_prewarm_options.py` holds the new rule;
  `tests/test_manifests.py` the defaults and descriptions. The probe cases `prewarm-model-option-on`
  and `prewarm-graph-option-on` replace the two option-off cases (a stored true reaches the server),
  and `prewarm-options-both-off` now reads a deferred start; each of the three was run red on the plugin
  as it was and green on this change. The README
  and user-guide option tables, `CONTEXT.md`'s Pre-warm entry, `lib/server_evidence.py`'s token notes,
  the statusline README and the probe README say the same; two test fixtures carry the engine's new
  `[MCP-PREWARM-SKIPPED]` line. The status bar and the startup wait keep reading the existing `off`
  token.
- The plugin's copy of the stored-index format (`hooks/scripts/lib/freshness.py`) and the probe case that pins it
  (`scripts/probe/cases/card-index-dot-directory-rule.json`) move to 27 with ivy-lsp Engine Landing 418, whose stored
  requirements now hold Ivy's printed text of a quantified, bound or `isa` formula where they held an object address
  that changed on every build; an index stored at 26 now reads as stale.
- The plugin's copy of the stored-index format (`hooks/scripts/lib/freshness.py`) and the probe case that pins it
  (`scripts/probe/cases/card-index-dot-directory-rule.json`) move to 26 with ivy-lsp Engine Landing 414, which gives
  a struct's fields their rows and a method call through a field chain its `CALLS` edge; an index stored at 25 now
  reads as stale.
- The plugin's copy of the stored-index format (`hooks/scripts/lib/freshness.py`) and the probe case that pins it
  (`scripts/probe/cases/card-index-dot-directory-rule.json`) move to 25 with ivy-lsp Engine Landing 416, which puts
  a protocol file's module-copy action rows on the copy's `instance` line; an index stored at 24 now reads as stale.
- **A builder an owed gate stops records phase 3 and ends on `Phase 3 INCOMPLETE`, and 42's hold arms on a claim
  beside a gate row** (2026-11-08, workflow-navigation-landing 50). On round four an owed G3 stopped a builder before
  its compile; the skill gave that exit no record, so it released its ticket, cleared at the loop's `"0"` and printed
  an improvised `Phase 3 HELD` (47's F2), and another builder obeyed the bare "END THE TURN" with no clear at all (F6).
  `posttooluse/gates/gate_handlers.py`'s G2 and G3 directives, for a builder subagent under `build` alone, now name
  the gate-stopped exit step by step with the protocol, the file and the effort filled: settle the ticket (a G2
  compiles, then closes `done` or releases; a G3 releases without compiling), read `action="standing"`, `set` `"3"`,
  the `completed` clear, `[ivy-build] Phase 3 INCOMPLETE (G<n> owed on <file>).` and a `build: after G<n> votes, …`
  hint (47's R2, R6; the user's plan-time rulings P-a and P-b); `RECORD_AND_DEFER` is unchanged for every other caller
  and for G4. `skills/scaffold-ops/SKILL.md` § Phase 3 gains "When an owed gate stops this dispatch", and § Phase 4
  ends a dispatch only once the effort's standing report lists no open work ticket, a ticket closed `abandoned` or
  `out_of_scope` counting as settled (R1, R7, P-c); its terminal state, flow and Red Flags follow (R3).
  `pretooluse/builder-clear-phase.py` also arms on a work-ticket claim of the dispatch beside a G2 or G3
  `gate_dispatched` row of it, however the claim ended, so a claim followed by `ask the user:` with no write still
  passes (R5, P-d). The next-step table's build `3` cell reads "after `Phase 3 INCOMPLETE`, the gate the line names,
  then the builder resumes", with an example (R9); `journaling-contract.md` §5 and §8 follow; and the definition of a
  phase keeps "the last phase finished" with this exit as its one exception in `CONTEXT.md`, the orchestrator, §10.1
  twice, the user guide and the statusline README (R11, P-e).
- **The reviewer records the phases it finishes, and its terminal line names the last one** (2026-11-08,
  workflow-navigation-landing 49). `skills/review-ops/SKILL.md` wrote `"0"` to `"2"` while its own example line and
  `journaling-contract.md` §8's read `[ivy-review] Phase 3 PASS.`, so a review's state row and its line disagreed (48's
  R1). Every review now ends through one "Close the review" step: it records `"4"` when Phase 4 (Trace analysis) ran,
  whatever G5's verdict, otherwise `"3"`, immediately before the `completed` clear, then prints `[ivy-review] Phase 3
  PASS.` or `[ivy-review] Phase 4 PASS (G5 SOUND, 2-of-3).` with G5's own verdict and vote (the user's plan-time
  rulings P1.1 and P1.3). None of Phase 3's ends and none of Phase 4's branches clears on its own any more; Phase 4
  runs after the findings are presented and before the ERROR checkpoint, as the Process Flow digraph already drew it,
  so its finding joins the list the user picks from; a dispatch that stops before Phase 3 names the last phase it
  recorded, `[ivy-review] Phase <n> INCOMPLETE (<why>).` The orchestrator's next-step table reads review `2` report the
  findings · `3` · `4`, and the user guide's Step 5 shows `review/reviewer · phase 3`. §8 keeps its one review example
  (P1.2). §8's opening sentence, the `[ivy-journal]` row of `.claude/rules/output-style.md` and
  `skills/meta-self-mod-ops/SKILL.md`'s close said the terminal line comes before the clear, against §5's steps; all
  three now put the clear first (P2, raised from adjacent text). `tests/test_the_reviewer_records_the_phases_it_finishes.py`
  reads the shipped text, red first.
- **The index freshness's copy of the stored-index format is 24, as the engine's, whose stored semantic model now
  holds every method call made through a value** (2026-11-07). A call such as `salt.append(0xc3)` now calls the
  action `append` of `salt`'s sort. The engine stores format 24, so `INDEX_FORMAT_VERSION` in `lib/freshness.py`
  follows, and so does the manifest the wire-probe case `card-index-dot-directory-rule.json` seeds. A stored index
  built before, at format 23, reads `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the
  drift advisory until a build rebuilds it.
- **A builder's first blueprint stops at phase 2 for G1, and a hook holds the effort's first work claim until G1
  has voted** (2026-11-07, workflow-navigation-landing 46). 43's rulings, landed red first. `skills/scaffold-ops/SKILL.md`
  § Phase 2 Step 5 now ends the dispatch that writes a build effort's first blueprint: `set "2"`, the `completed`
  clear, `[ivy-build] Phase 2 PASS (G1 owed).`, and a reply whose `claim` names the effort and its count of work
  tickets, with `gate_status` `NOT_APPLICABLE` (the user's ruling P5: 43's D1 said `OWED`, which the closed set in
  `hooks/scripts/lib/return_shape.py` refuses) and the hint `build: Phase 3 of effort <effort id>, once G1 has
  voted`. Its HARD-GATE says the user's determinations do not exempt a first blueprint (R1) and that a later
  dispatch in the same effort owes no G1 (R3). The "Situation Briefing — Blueprint Approval" is removed (R4), and
  § Entry modes resumes a dispatch that follows an answered `ask the user:` at the step after the question it
  answered (R2, R7). `skills/ivy/SKILL.md` relays the blueprint with G1's vote, its tickets read from
  `ivy_workflow_state(action="standing", effort_id=…)` (P2), and dispatches Phase 3 with no question on SOUND; its
  `ask the user:` re-dispatch names the resume step. The new PreToolUse hook `pretooluse/builder-claim-g1.py`
  (marker `[ivy-g1]`, P3) denies a builder's work-ticket claim in an effort with no G1 vote, from any session,
  newer than the effort's `opened_at` (P1): with G1 owed to this session its reason says to end the dispatch, and
  otherwise it names `set(build, "2")` first, at any phase (P4); a journal rotated past the effort's opening
  passes. `hooks/hooks.json` holds 80 commands. scaffold-ops' Inline-patterns line no longer calls G1 an MPE
  pattern (P6).
- **The experimenter and triage record the phases they finish, and each terminal line names the phase the state
  row reads** (2026-11-07, workflow-navigation-landing 44). 40's R2, which 42 landed for the builder, now holds for
  the two specialists that still left their last phases unrecorded (40's R7). `skills/experiment-ops/SKILL.md`
  closes Phases 4, 5 and 6 with their `set`, and both of Phase 7's branches end through a new "Close Phase 7" step:
  `set "7"`, the `completed` clear, then `[ivy-experiment] Phase 7 PASS (G5 SOUND, 2-of-3).`, the run's
  classification staying in the reply's `claim` (the user's plan-time ruling P3); a dispatch that stopped earlier
  names the last phase it recorded. `skills/triage-ops/SKILL.md` records `"1"` before a healthy direct run's clear
  and ends on `[ivy-triage] Phase 1 PASS (stack healthy).`; records `"3"` at the end of Phase 3's recovery check,
  before G8 (P2, the position Wiring Gaps 123's phase table assumes); and ends on `[ivy-triage] Phase 3 PASS (G8
  SOUND, 2-of-3).` after a verified repair, `[ivy-triage] Phase 3 FAIL (<component> still down).` after one that did
  not take, and `[ivy-triage] Phase 1 INCOMPLETE (<why>).` on a skip at the Phase 2 briefing (P1), in place of
  `[ivy-triage] Repair complete.`, which named no phase. Preflight still writes nothing. The orchestrator's
  next-step table gains experiment `4` to `7` and triage `3`, and `journaling-contract.md` §8's examples read the new
  lines. 42's clear-phase deny is not extended to either specialist (P4).
  `tests/test_experimenter_and_triage_record_their_last_phases.py` reads the shipped text, red first.
- **The first-run case judges a `Was` row by the change, the state row by its terminal line, and a held gate
  by its card and answer** (2026-11-06, workflow-navigation-landing 45). On 15's third round the probe failed
  three checks written for a flow the loop no longer has: turn 1 runs the whole build, its questions answered in
  the turn (41's R1), and a held gate is asked on a card and answered in the turn, so on Fix the builder repairs
  and the verify waits a turn (R4). The wire probe gains a turn item, `block`, with two checks
  (`scripts/probe/wire_probe/`, the row grammar in `_case_format.py`): `was_row`, a `Was` row present exactly
  when the turn's state row differs in workflow, specialist or phase from the last one an earlier turn showed,
  naming that state (R5); and `state_row`, the state row naming the workflow and phase of the turn's last
  terminal-state line (R6). `scripts/probe/cases/first-run.json` carries both on turns 1 to 4 in place of its
  `Was` checks; turn 3's builder bound moves into "verified" (R3); both "held at a gate" branches, which read
  "accept or fix" in the prose, become "held and fixed": an `AskUserQuestion` card naming accept and fix, the
  `gate_verdict` append with vote `user` and answer `fix`, the builder dispatched, the turn's specialist not, and
  a `build/builder` state row (R2, R3, R9). `docs/user-guide.md` Steps 1, 3 and 4 and the hold paragraph follow
  the new flow (R7). A re-score of a copy of the relaunch fails on the phase rows of turns 1 to 3 alone, the
  `phase 0` beside `[ivy-build] Phase 4 PASS.` that 42 fixed (R10).
- **A builder records the phase it finished, and a hook holds a completed clear that skips it** (2026-11-06,
  workflow-navigation-landing 42). On 15's third round every build turn's state row read `build/builder · phase 0`
  beside `[ivy-build] Phase 4 PASS.`: no builder had called `set`, and the skill wrote its `"3"` only in a reference
  no builder read (40's R1). `skills/scaffold-ops/SKILL.md` § Phase 4, now "Hand off to verify", opens with
  `set build "3"`, clears, and ends on `[ivy-build] Phase 3 PASS.` (R2, R4); every dispatch that edited and compiled a
  layer, a gap pass or a repair after a held gate included, ends through it (R6); Phase 6 writes `set "6"` before
  its clear (R11), and the orchestrator's next-step table gains the builder's `6`. `references/layer-scaffolding.md`
  keeps no copy of the write. A new PreToolUse hook,
  `pretooluse/builder-clear-phase.py` (`[ivy-phase]`), denies a builder's `clear(outcome="completed")` while the
  build flag reads below `"3"` once that builder dispatch closed a work ticket `done`, the dispatch bounded by this
  session's latest `agent_dispatch_start` row naming the builder; its reason names the `set` to make first (R5, and
  the user's plan-time rulings P1 and P2). Every other clear passes on an `[ivy-noop]` line, the targeted-fix entry
  included (R9). `journaling-contract.md` §1 says the ops-skill sets each phase it finishes, §5 names the one
  refusal of a clear, and §8's example and the methodology walkthrough read Phase 3. `hooks.json` holds 79 commands.
- **The index freshness's copy of the stored-index format is 23, as the engine's, whose stored semantic model now
  holds the calls made in a library module's body** (2026-11-06). A protocol file's copy of a library module (from
  `ivy/include/1.7`, such as `instance net : udp_impl(...)`) calls what the library module's body calls, as a copy
  of a protocol module already did. The engine stores format 23, so `INDEX_FORMAT_VERSION` in `lib/freshness.py`
  follows, and so does the manifest the wire-probe case `card-index-dot-directory-rule.json` seeds. A stored index
  built before, at format 22, reads `stale_major` on the readiness gate, the SessionStart card's `Index:` line and
  the drift advisory until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 22, as the engine's, whose stored semantic model now
  holds the calls made in a module's body** (2026-11-06). Each instance's copy of a module's action calls what the
  module's body calls. The engine stores format 22, so `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so
  does the manifest the wire-probe case `card-index-dot-directory-rule.json` seeds. A stored index built before, at
  format 21, reads `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The question recorder and the gate tally writer store a subject's file from the Workspace root, and a corrected subject is stamped again** (2026-11-06,
  wiring-gaps 129). Thirteen protocol determinations carried a null source stamp because their file was
  written PANTHER-root- or protocol-relative, and the recorder's gap reached only the user's line
  (128's F2, F4). A new helper, `lib/workflow_state/workspace_file.py` (mirrored by the engine's
  `ivy_lsp/mcp/tools/workspace_file.py`), stores a file relative to the Workspace root when it resolves
  under it and absolute when it lies outside, and places a file given in another form: as given, from
  its last `protocol-testing/` segment, then under `protocol-testing/`; one no candidate names is
  written as given. Every subject write goes through it (`record_writer.write_determination`, its gap
  tickets, `open_ticket`, the question a `withdraw` opens, `correct_subject`), and
  `record_writer.place_file_citations` places a framed `file` citation's path through the resolver,
  as given first, so a pointer at a commit is tried at that commit. The recorder's clause names what a
  file was placed from, and a stamp gap on a subject naming a file now reaches the asker's context as
  well as the user's line. `correct_subject` stamps the new subject again and keeps the displaced stamp
  as the `correction` entry's `displaced_source_stamp` (a new optional `history_entry` field in both
  `record_schema.py`). The gate tally writer names the judged file from the root in the subject's file
  and value, the question, the ABSTAIN ticket's text and the `decision` row's summary (the
  `gate_dispatched` row keeps its absolute `artifact`), and a GAP ticket's file is placed, its value
  `<file>:<line>`. The cases are `tests/fixtures/workspace_file_cases.json`, kept in both repositories
  and held byte-equal by `tests/test_workspace_file_parity.py`. `CONTEXT.md` gains **Source stamp**.
- **A prose turn writes its classification row first, and a hook shows the typed twin** (2026-11-05,
  workflow-navigation-landing 39). On 15's second round a loaded orchestrator journalled the right
  twin and printed it in no run, so the twin left the model's text (37's R1 to R5 and R8).
  `prompt/orchestrator-entry.py` records a prose prompt in a new side-state slot,
  `CLASSIFICATION_OWED` (twenty-two slots), and a typed `/ivy`, scope command or plugin command ends
  it. While it is set, `pretooluse/orchestrator-entry.py` denies every other main-thread ivy-tools
  call and `.ivy` write, and `record/agent-dispatch.py` a plugin specialist's or critic's dispatch
  before any write it makes, with `lib/orchestrator_entry.py::CLASSIFICATION_DENY_REASON`, which
  names the append (39's P1); the append itself, plan mode, a subagent's call and a payload naming no
  session pass. A new PostToolUse hook on `ivy_workflow_state`, `record/typed-twin.py` (P3), ends
  the slot when the engine accepts the row and, on the turn's first row of a specialist route (a
  two-forms pick included, P4), shows `[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change
  it)` to the user; a twin that names no protocol takes the session's selected workspace (P5).
  `skills/ivy/SKILL.md`'s step 2, its classification record (every prose turn that uses an ivy tool,
  `twin` on the five routes only), its examples, its closing section and `LOADED_LINE` say so
  (P2). The wire probe's judge reads a hook's user line from the transcript's hook rows with two new
  turn items, `hook_says` (optionally `before_first_ivy_call_that_ran`, which skips a call a
  backstop held and reports how many were) and `hook_lacks`; the first-run case's four prose turns
  move to them and check that the session writes no twin of its own, and the collapsed-table,
  orphan-list and scoped-matrix cases allow `ivy_workflow_state`. Tests:
  `tests/test_classification_first.py`, `tests/test_wire_probe_turns.py` (`TestWhatAHookToldTheUser`),
  `tests/test_first_run_case.py`, `tests/test_entry_grammar.py`.
- **The plugin reads a scoped coverage matrix that lists only its scope's rows** (2026-11-05,
  engine-landing 156). Over any reading but the whole model, the engine's `ivy_coverage(mode="matrix")`
  keeps one row per requirement with an assertion site in the scope and names the others under
  `unasserted_ids`, counted by `unasserted_total`, rendered after the table as
  `### No assertion in this scope (N)`; `max_items` cuts that list too, and the whole result keeps every
  row. `skills/ivy-toolkit/references/tool-catalog.md` (the matrix's Returns row, When to use and
  `max_items`) and `styles/overlays/review.md`'s matrix line describe it. A new wire-probe case,
  `scripts/probe/cases/scoped-matrix-reaches-the-model.json`, has a session on a scratch copy of bgp
  read that count from a matrix scoped to `bgp_stack/bgp_notification_message.ivy`; before 156 the
  reply listed every requirement as a row and gave no such count.
- **refine-ops diagnoses only a compile FAIL; a compile that did not finish and a tool failure take
  branches of their own** (2026-11-04, engine-landing 407). `skills/refine-ops/SKILL.md`'s Phase 3
  sends only a FAIL `diagnostic_error` to the diagnose branch. "On a compile that did not finish"
  (every INCOMPLETE) recompiles once on `aborted` or `queue_timeout`, never on `timeout` (it names
  `compile_timeout`, which applies at each server's next start: `/mcp` for a compile the MCP process
  runs, a fresh session for one the session's Language Server runs), and stops on `cancelled` or a
  second INCOMPLETE. "On a tool failure" (every other ERROR) corrects a bad path and recompiles once
  on `internal_error`, and stops on Ivy not importable or an install mismatch, naming triage in
  `next_dispatch_hint`. Neither counts a Phase 7 attempt or reaches Phase 4; a stop ends as Phase 7's
  abandon does. The terminal HARD-GATE allows the `triage:` hint, the refine overlay's hand-off table
  routes it to ivy-triage-agent, and the Process Flow gains the edge. The tool catalog, the error
  reference (§5's cause names the compile folder; §7) and the timing table give `ivy_compile`'s budget
  as `compile_timeout` + 60, 360 s at the default.
- **An orphan requirement is judged against the workspace's declarations, and the stored index is at
  format 21** (2026-11-04, engine-landing 405). The engine judges `ivy_coverage(mode="gaps")`'s
  `orphanRequirements`, its `summary.totalActions` and the `ivy.monitor.orphanedHook` hint against the
  semantic model's action declarations, by qualified name, in any protocol, and no longer against
  the requirement graph's action nodes; an orphan's reason reads "No declaration of action 'X' in the
  workspace's parsed source". With no declaration to judge against, or on a Language Server while a
  workspace file its passes reach is not analysed, the list, its total and `summary.orphanReqCount`
  are left out and a `warnings` entry says orphans were not judged. An action declared inside a `...`
  continuation object keeps every enclosing object's name, so the stored index moves to format 21:
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds (raw text edits; the cases are hand-formatted JSON). An
  index stored at 20 reads `stale_major` until a build rebuilds it. The tool catalog's gaps rows say
  what an orphan is, that a judged orphan is a model fault or a parse gap, and that an absent list
  was not judged; review-ops' coverage step says the same.
- **A loaded orchestrator writes its typed twin before its first call, and a main-thread load
  carries the twin line in place of the completion gate** (2026-11-04, workflow-navigation-landing
  36). `skills/ivy/SKILL.md`'s step 2 says the twin is the first text written after the body
  arrives, before any tool call, a ToolSearch schema fetch included; the body now ends by restating
  it ("Your next move on a prose turn"); and its typed-turn paragraph says a turn opened by typing
  another of the plugin's commands writes no twin. `record/skill-invocation.py` inlines no
  `references/*.md` on a main-thread load of `panther-ivy-plugin:ivy` and sends the load line
  (`lib/orchestrator_entry.py::LOADED_LINE`) in their place, except when the payload's
  `permission_mode` is `plan` or the turn was opened by a typed plugin command; a subagent's load
  keeps the preload that carries the ops-skills' completion gate. `prompt/orchestrator-entry.py`
  records that turn in a new side-state slot, `PLUGIN_COMMAND_TURN` (twenty-one slots), which
  lifts no backstop and ends at the next prompt; the command test moved from the skill hook into
  `lib/orchestrator_entry.py::is_plugin_command`. Tests: `tests/test_orchestrator_entry.py`
  (`TestLoadLine`, the plugin-command turn) and `tests/test_entry_grammar.py` (the three texts).
- **The plugin reads an ivy-tools reply that states each fact once and renders its rows as tables**
  (2026-11-04, engine-landing 402). The engine now leaves `ivy_verify`'s and `ivy_compile`'s
  `error_summary` out when another field states it, so on a typical failure the summary reaches a
  hook as the reply header's `**Detail**` (`RenderedResult.error`) and `error_summary` is None; the
  parser is unchanged. `tests/test_rendered_result_roundtrip.py`'s compile-fail, failing-run and
  timed-out pins read the summary from `error` and pin `error_summary is None`; a summary nothing else
  states still prints as `### Error Summary`. The tool catalog, the error reference, the G4 critic
  prompt, the debugging methodology, refine-ops' worked example, `.claude/rules/postuse-hook-ordering.md`
  and `/nct-iut-test` describe the new shape: no body line repeats a header value (Duration, Target,
  Isolate, File); diagnostics are a `| Severity | Location | Message |` table, identical ones collapsed
  with `count` and `seen_in`; a fan-out's `runs` table; a `### Failed Checks` table; `ivy_iut_test`'s
  Detail is the stderr's last non-empty line, with no `Error` section repeating it; `ivy_assumptions`'
  audit has no `errors`; coverage's coarse and unresolvable tags are a `tag_warnings` list rendered as
  a `### Tag Warnings` table, `stats` has one `uncovered_ids` (`_uncovered_ids_full` is gone), gaps'
  three lists are tables under headings with no count, files are named relative to the workspace root,
  and there is no `Analysed files` row; a capped table ends with `*… and N more rows*` and a cut cell
  with `…`; and the 2 MB backstop names a cut list's length as `total_layers`, `total`,
  `actions_total` or `patterns_total`, with no `totalCount` or `truncated`. A new wire-probe case,
  `scripts/probe/cases/collapsed-table-reaches-the-model.json`, has a session on a scratch copy of
  bgp read the first site of the coarse tag `rfc4271:6.8` from `ivy_coverage`'s Tag Warnings table;
  before 402 the reply named no site.
- **review-ops and the orchestrator read an RFC section's model information, and sample-verify quotes
  with `analyze=false`** (2026-11-04, Model Information 16). review-ops' Coverage path gains a step:
  for the sections the dispatch or the user names, or else the 5 sections holding the most uncovered
  MUST requirements (each requirement's section from its gaps row or its manifest entry; the sections
  left out are listed with their counts), it calls `ivy_rfc(mode="section", protocol=…)` and reports
  the normative statements that link to no requirement (WARNING for MUST and MUST NOT, INFO for SHOULD,
  SHOULD NOT and MAY), the requirements whose `link_state` is not `linked` (WARNING) and the unlisted
  lines (INFO), counted from the preserved whole result when the body is cut. Before a builder dispatch
  whose request or effort goal names an RFC section, the orchestrator passes that section's requirements
  that are not covered and its unlinked statements in a new optional dispatch field, `rfc_section`,
  which `.claude/rules/agent-dispatch.md`'s schema and the builder's `<dispatch-context>` gain;
  scaffold-ops starts the layers' work from it, tags each line written for one of its requirements,
  and reports the unlinked statements back, never into a manifest. `skills/ivy/references/sample-verify.md`
  reads an RFC quote with `analyze=false`, and `timing-and-concurrency.md` no longer says `ivy_rfc`
  skips the sidecar. The schema's table gains its missing `iut_target` and `experiment_config` rows,
  and `tests/test_dispatch_context_schema.py` holds the block, its table and every specialist's block
  to one set of fields.
- An ivy-tools reply that leaves part of its result out now ends with one closing line, which the rendered-result
  parser reads and strips before it parses the body's sections, so it never leaks into `error_summary`:
  `Cut at N of M characters. ` when the engine's body cut fired (`truncated` is set only then), then
  ``The whole result: `<path>` (K bytes, JSON).``, `The whole result is the preserved output named above.` or
  `The whole result was not kept: <why>.`. It replaces the old "*Truncated at N chars…*" trailer, whose copy in the
  test seeds moves with it and is pinned against the engine's own. G3's directive and its critic rubric send critics
  to every uncovered id under the `### Uncovered (all N)` heading of `ivy_coverage(mode="stats", compact=False)`.
  The tool catalog says where every tool's whole result is kept (the Session folder's `whole_result`, or the
  preserved output, whose pointer now carries `path`), that `max_items=0` lifts every formatter's row cap, and the
  new counts (`uncovered_ids_total`, `unresolved_total`, `files_total`, an IUT tail's `*_total`); `/nct-iut-test`
  names the tails' new titles.
- **The index freshness's copy of the stored-index format is 20, as the engine's, whose stored semantic model now
  holds every inline call** (2026-11-03). An action named inside an expression in an action's body (an assignment's
  right side, a condition, a requirement, a call's argument) gives a `CALLS` edge, as a `call` statement does. The
  engine stores format 20, so `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the
  wire-probe case `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 19, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory until a build
  rebuilds it.
- **`ivy_rfc`'s catalog entry says where a section's model information is read** (2026-11-03). The
  call stays in the MCP process; with `analyze` and an active workspace its model half is one sub-call
  to the server a delegated `ivy_coverage` call reaches, and the block's `route` reads `own` or `slot`
  (`graph` `language_server`), or `local` with the reason it was read in the MCP process. A model half
  not back in time, or lost, withholds the block: INCOMPLETE `still_computing`, partial, with the
  warning texts the catalog quotes. The reading line above the table ends with where the block was
  read. `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_rfc` rows (Returns (section), Model
  information, its text, Concurrency) say so; `hooks/scripts/lib/outcome_contract.py` is the engine's
  `outcome.py` again, byte for byte, its section outcome now reading a withheld model half.
- **`ivy_rfc`'s catalog entry describes the model information its section reply now carries, how a
  client reads it and when the whole result is kept, and both parameter tables hold `max_items` and
  `protocol`** (2026-11-03). With `analyze` and an active workspace, an `ivy_rfc` section reply carries
  `model_information`, the section's requirements as the workspace's model holds them, read as one
  `ivy_coverage` call reads, and each normative statement's `links`; its text shows the block first as
  one compact table, and a reply whose text leaves part of its result out keeps the whole result in
  the preserved-output store of the protocol the new `protocol` argument names.
  `skills/ivy-toolkit/references/tool-catalog.md` lists the block's keys, its outcomes, the warnings
  of a block withheld or left out, the text a client reads and the keeping rule; `max_items` (default
  4) and `protocol` join `ivy_rfc` in `hooks/scripts/lib/hook_utils/tool_params.py` and in
  `tests/test_documented_tool_params.py`'s own snapshot. `hooks/scripts/lib/outcome_contract.py` is
  the engine's `outcome.py` again, byte for byte, now with `ivy_rfc`'s own outcome builder.
- **The index freshness's copy of the stored-index format is 19, as the engine's, whose stored
  semantic model now keeps only `CALLS` edges** (2026-10-30). The model's other edge types are gone,
  and a call is wired from the declaration whose body holds it to every holder of the name Ivy
  resolves, in the caller's file and then its file scope. The engine stores format 19, so
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 18, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 18, as the engine's, whose stored
  requirement records now keep their manifest entry's note and witness** (2026-10-29). Each
  `RfcRequirement` a protocol's stored index holds now also carries the `note` and `witness` of the
  requirements-manifest entry it came from. The engine stores format 18, so `INDEX_FORMAT_VERSION`
  in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 17, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it. A new test in `tests/test_freshness.py` reads every probe case's seeded
  `.ivy-index/manifest.json` and pins its format to the copy, so a case a later bump leaves behind
  fails offline instead of only on a live wire-probe run.
- **Every hook reads an ivy-tools reply through its reply header; the JSON parse path is gone**
  (2026-10-29). The engine now replies in markdown that opens with a reply header and sends no
  `structuredContent` on stdio, so the model reads the formatters and a hook receives the reply's
  text blocks. `lib/hook_utils/rendered_result.py` reads the header through the vendored
  `parse_reply_header` (`lib/outcome_contract.py`, byte-identical to the engine's
  `ivy_lsp/mcp/outcome.py`): `reply_header()` replaces `structured_object()`, `RenderedResult.header`
  replaces `fenced_json`, and a reply with no header reads `UNKNOWN`. `record/journal-stamp.py`,
  `record/g1-blueprint-done.py`, `record/workflow-error.py`, `posttooluse/gates/gate_handlers.py`
  (G5 takes the run's artifacts from the header, and an IUT summary is named by its file) and
  `observability/observe.py` (which records the header's `outcome` and the banner's pairs as
  `banner`, in place of `_context`) all read the header. The skills, rules, commands and tool catalog
  that told a reader to take a field from the reply's JSON now name the header line instead.
- **The toolkit's references and refine-ops say how `ivy_compile` runs now that library staging is
  retired** (2026-10-29). Every compile runs in its own compile folder, removed when it ends with its
  output, so no binary is kept: `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_compile` entry
  says so in its first line and its notes, drops `staging_warnings?` from its Returns row, and reads
  ERROR `staging_failed` as "the compile folder could not be prepared" (a layered file this server has
  no layer folder linking yet, or a failed link); its "When to use" line and the selection table no
  longer say it is needed before `ivy_iut_test`, which builds its own binary in Docker.
  `error-reference.md` §5 and refine-ops' "On a staging failure" branch give the new cause and
  remedy: recompile once the server has finished starting, and rebuild the index if the cause
  repeats. The quic worked example's compile reply no longer shows a `binary` key. The vendored
  outcome contract's comment on `staging_failed` follows; `CONTRACT_VERSION` stays 1.0.0. The
  engine's own change, the same day, is in ivy-lsp's CHANGELOG.
- **The hooks parse `ivy_manifest` like the other key/value tools: a validate FAIL is journalled
  as a finding, and the digest counts the manifests checked and measured** (2026-10-29).
  `lib/hook_utils/parsed_tools.py`'s `KV_SUMMARY_TOOLS` gains `ivy_manifest` and `FINDING_PHRASES`
  gains "the manifest validation failed"; `hooks/hooks.json`'s parsed-tools PostToolUse matcher
  names the tool, so `record/workflow-error.py` and `render/tool-result.py` read its results
  (`record/journal-stamp.py`, on the same matcher, finds no row to stamp). Inside an active
  workflow a validate FAIL is journalled as "the manifest validation failed: <detail>" with
  `"finding": true`, which knowledge capture skips; an ERROR and a refused `refresh` keep "MCP tool
  returned failure"; a PASS, a VACUOUS and `info` journal nothing. The user-only `[ivy-render]`
  line reads validate `Manifests=N, Not valid=k, Not checked=m`, info `Manifests=N`, and staleness
  `Measured`, `Not measured` and `No metadata`, plus, on a PASS only, `Stale=` naming the stale
  manifests ("; "-joined, three at most then `+k more`, or `none`). Every count comes from the
  outcome's evidence, never from the reply's `all_valid`, which is true when nothing was checked.
  The three-name cap is now one constant, `rendered_result.NAMES_SHOWN_PER_LINE`, which the verdict
  line's nothing-to-prove clause shares. `tests/test_manifest_kv_tool.py` pins each journal row and
  digest line against verbatim server replies and the engine's own outcome builders.
  `.claude/rules/output-style.md`'s `[ivy-render]` row names all five key/value tools (it omitted
  `ivy_assumptions`). No engine change.
- **The toolkit's references and refine-ops say how `ivy_compile` reads a library staging that
  refused or failed** (2026-10-28). For `target=test` the engine copies the test's workspace layer
  into Ivy's include folder for the run; a file of the same name with different bytes, or a copy
  that fails, now refuses the compile as ERROR `staging_failed`, with nothing compiled.
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_compile` entry gains `staging_warnings?`
  and `staging_failed?` in its Returns row, reads that ERROR first in its Outcome paragraph, as a
  tool failure and not a verdict on the model, and gains an Errors bullet with its remedy: remove
  or rename the colliding file, or fix the include folder's permissions, then recompile.
  `error-reference.md` §5 names the reason in its Cause and a Recovery step. refine-ops' Phase 3
  gains an "On a staging failure" branch that says so in the reply, asks the user for that fix and
  recompiles without counting an attempt, never the diagnose branch. The vendored outcome contract
  and the journal's event-value vocabulary carry the new reason; `CONTRACT_VERSION` stays 1.0.0.
  The engine's own change, the same day, is in ivy-lsp's CHANGELOG.
- **The tool catalog says a no-requirement coverage reply in the analysis window carries the window
  advice, and that `k of n` counts the start's Tier 1 pass too** (2026-10-28).
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_coverage` entry follows ivy-lsp's
  engine-landing 383: a VACUOUS `no_obligations` reply from `stats` or `matrix` whose
  `analysed.files < analysed.of` now carries the window advice, as any reply in the window does (the
  outcome, its detail and its order are unchanged), in the analysed-files row and both statements of
  the no-requirement row; and the "still analysing" advice's `k of n` is the progress of the pass that
  runs, the Tier 1 pass a start or a Re-index makes over its covered files or the background bulk
  pass.
- **The tool catalog's `ivy_coverage` entry says what `coarse_matches` counts and how the coarse-tag
  warnings read** (2026-10-28). The engine now counts one per RFC tag site that credits nothing,
  coarse or unresolvable, in `stats` and `matrix` alike (bgp's matrix read 196 coarse links, now 34 sites,
  as `stats`), and gives each distinct such tag one warning naming its site count, sorted by tag, that
  tells the requirements no tag in the reading credits from those an exact tag elsewhere in the reading
  credits. A new **Returns (coarse and unresolvable tags)** row states the unit and the four warning
  texts, and **Returns (no requirement to cover)** says `coarse_matches` counts every site in `stats` and
  `matrix`. The outcome's `coarse_tag_match` qualifier still reads `coarse_matches`, so a `matrix` reading
  whose only such tags are unresolvable now carries it, as `stats` did.
- **The tool catalog says how `ivy_manifest`'s validate reads a requirement's `level`**
  (2026-10-28). The `ivy_manifest` entry in `skills/ivy-toolkit/references/tool-catalog.md` says a
  level is valid when it is a canonical BCP 14 keyword or one of its synonyms, case ignored; that a
  synonym, `NOT RECOMMENDED` (read as `SHOULD NOT`) among them, is an `info` line
  `"Level normalized: …"`, first in `info` and never a warning; and that a missing, empty or null
  level is a warning and loads as `MUST`. Its Outcome paragraph no longer says a synonym is a
  warning. The engine's own change, the same day, is in ivy-lsp's CHANGELOG.
- The tool catalog's `ivy_search` entry says which records carry Ivy's printed form. A new **Two
  forms of formula text** paragraph says that a record's `formula_text` is Ivy's printed form
  wherever Ivy's parser read the file and the statement as written where the lexer scan read it,
  and shows the printed form with an example: names and numerals quoted, a comparison written as a
  prefix call, formal parameters marked `fml:` and locals `loc:`, so `src = x` reads
  `=('fml:src', 'x')`. A name, dotted or not, matches both forms; a query holding an operator or an
  argument list can miss a printed record. The printed form is not Ivy source: before reusing a
  result's predicate, read the file at its `file:line`. The entry's first paragraph now asks for a
  word or name that would literally appear, not a phrase. The tool table's `ivy_search` row is
  unchanged.
- `ivy_assumptions` is parsed as a key/value tool: the PostToolUse matcher names it, its digest
  shows `Trusted` and `Axioms`, read by presence so `Trusted=False` and `Axioms=0` show, and its FAIL
  is journalled as a finding, "the assumptions audit failed: <detail>", with `"finding": true`, which
  knowledge capture skips; its ERROR and INCOMPLETE still journal "MCP tool returned failure:
  <detail>", and `ivy_compile`'s FAIL still journals "compilation failed: <detail>" as a candidate.
  `compile_error` leaves the journal's `verify_result` reasons and the vendored outcome contract.
  refine-ops' Phase 3 reads a missing host header as ERROR `environment_missing` for any header,
  where it read only a lone `linux/if_packet.h` error, its diagnose branch is "On compile FAIL", and
  Phase 4's gate excepts that ERROR; the tool catalog's `ivy_compile` and `ivy_assumptions` entries
  and error-reference's compile section name their statuses and reasons.
- **The tool catalog says what a coverage matrix row holds, and that `max_items` cuts each row's
  sites to 4** (2026-10-28). `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_coverage`
  entry changes in two places. Its **Returns (matrix)** row now names a row's keys, `{ id, rfc,
  section, level, text, covered, assertions, assertions_total }`, and a site's, `{ file, line,
  exact }`, with `exact` false for a coarse tag's site; it says the sites are sorted exact first,
  then by file, then by line, in every reply (a cut reply, a `max_items=0` reply and the uncut copy
  in `preserved_output`), and that `assertions_total`, the number of a row's sites before any cut,
  is always present and reads 0 when the row has none. Its **Other parameters** paragraph now says
  that `max_items` above 0 cuts the `matrix` rows as before (`matrix_truncated` and `matrix_total`
  present only when rows are cut) and also each row's `assertions` to 4 whatever `max_items` is,
  that every count of a `matrix` reply, its warnings and its outcome are taken before the cuts, and
  that 0 disables every cut `max_items` makes. What that paragraph says of `gaps`, `diff` and
  `stats` is unchanged.
- **The tool catalog gives `ivy_manifest`'s outcome per mode** (2026-10-28). The `ivy_manifest`
  entry in `skills/ivy-toolkit/references/tool-catalog.md` gains two outcome paragraphs, each
  counted in manifests (`evidence.kind` `files`). Validate reads FAIL `check_failed` when a
  manifest has a warning, PASS when none does and at least one was checked, ERROR
  `environment_missing` when no text check could run, with the unchecked manifests in
  `evidence.unevaluated`, and VACUOUS `empty_scope` or `no_obligations` when no manifest matched,
  where `all_valid` still reads `true`. Staleness is a report, never a FAIL: PASS when at least one
  manifest was measured, whatever `is_stale` says, with the stale ones in `evidence.witness.stale`;
  VACUOUS `no_obligations` when none records anything to measure; ERROR `environment_missing` when
  something was measurable and nothing was measured, and when the server has no RFC service. Info
  and refresh keep the generic outcome. **Errors** gains `"RFC service not initialized."` and
  refresh's offline refusal, the refresh row of the table gains `source_hash`, and "When to use"
  says a gate reads the outcome, not `all_valid` alone. The engine's own change, the same day, is
  in ivy-lsp's CHANGELOG.
- A FAIL from `ivy_quality`'s gate or from `ivy_diagnostics` is journalled as a finding, in the
  tool's own words: "the quality gate failed: <detail>" or "diagnostics found errors: <detail>",
  from a new `FINDING_PHRASES` table in `lib/hook_utils/parsed_tools.py`, with `"finding": true`
  on the `error` row. Knowledge capture skips a row carrying that marker, so a gate check the spec
  has not met yet, or an error diagnostic, no longer asks for a learning at every turn end; a
  detail that mentions a timeout is still a finding. An ERROR or INCOMPLETE from either tool still
  journals "MCP tool returned failure: <detail>", a verdict tool's FAIL is unchanged and stays a
  candidate, the digest is unchanged, and the SessionEnd summary still counts findings among its
  errors. The tool catalog's `ivy_quality` and `ivy_diagnostics` entries name each mode's statuses
  and reasons (`ivy_diagnostics` with one Returns row per mode); triage's Step 6 says a FAIL
  carrying diagnostics means the tool works and only ERROR or INCOMPLETE is a tool failure; and
  review-ops says the gate's tool outcome is PASS or FAIL `gate_failed`, cited as evidence for the
  reviewer's own verdict.
- The verdict line and the G4 directive read an isolate Ivy finds nothing to prove in. The engine now
  reads an isolate Ivy enters and finds no property, invariant or assertion in as VACUOUS
  `no_obligations` and names such isolates (or, in the per-action fan-out, actions) under
  `outcome.evidence.witness.no_obligations`; a fan-out passes over them. The vendored
  `lib/outcome_contract.py` follows the engine byte for byte, and `RenderedResult` reads the witness
  through it, the first hook-side runtime import of the contract. Any PASS whose witness names units
  now ends its verdict line with `-- N isolate(s) held nothing to prove: a, b, c, +k more`, three
  names at most; wherever the line quotes the engine's detail, its full clause is cut the same way.
  The G4 directive's step 5 is chosen by reason: `empty_scope` keeps its text, and `no_obligations`
  asks the critics whether the isolate should hold properties before SOUND; a PASS with empty units
  adds a line naming them all. The tool catalog's `ivy_verify` entry gains a **Nothing to prove**
  paragraph; `journaling-writers.md`, `refine-ops` and `output-style.md` say what is journalled and
  rendered for such units.
- **The tool catalog says what a Language Server's search and test-scope readers answer while its
  deep index runs** (2026-10-27). `skills/ivy-toolkit/references/tool-catalog.md` gains a **Deep
  index window** paragraph: a run of the deep index re-reads the active workspace's test entry
  points and verification harnesses from the server's start or a Re-index until its thread ends,
  however it ends. Inside it `ivy_search`, `ivy_analysis`' scope mode and `ivy_coverage` given a
  test entry point or a verification harness the run is re-reading answer INCOMPLETE
  `still_computing` with the run's count of files re-read, `ivy_model_info`'s `redirect` reads
  `pending (requirement graph waiting for the deep index, …)`, and `ivy_diagnostics`' coverage layer
  keeps its hints and adds a `layer_errors` note; after a run that ended with files unread those
  replies carry `deep_index_ended_early: { reread, of }`; a sidecar's requirement graph reads
  `building` while a Re-index scans. The catalog's passages on the coverage scope reading, ERROR
  `no_test_scope`, ERROR `no_coverage_baseline`, `ivy_search`'s concurrency and the coverage
  scoping table name the window. The engine's own change, the same day, is in ivy-lsp's CHANGELOG.
- **The tool catalog says `ivy_manifest`'s validate checks each requirement's text against its RFC
  section** (2026-10-27). The `ivy_manifest` entry in `skills/ivy-toolkit/references/tool-catalog.md`
  gives the validate reply as `{ results: [{ path, valid, warnings, info }], total_manifests,
  all_valid }`. A new paragraph says what validate now checks, as the engine's validate does. Each
  requirement's `text`, with whitespace runs collapsed and case kept, must be a substring of its
  section as `ivy_rfc` serves it. The served RFC's content hash must match the manifest's recorded
  `content_hash`. A missing text, a missing or empty section, or a hash that differs is a warning,
  so `valid` reads false. The new `info` list ("Source unrecorded", "Not checked", "Not checked:
  not an RFC") is never a warning and never a pass. Validate reads the RFC as `ivy_rfc` does and is
  never refused in RFC offline mode. Staleness now asks the RFC Editor only about an `rfc:` that
  names an RFC. "When to use" adds that validate catches requirement texts that are not copies of
  their section.
- The tool catalog's `_context` paragraph says what a delegated result carries when another
  session's Language Server answers a session that has a Language Server of its own: one
  `slot_host_answered:` entry in `warnings`, naming that server's session and port, the session's
  own port and why its own server did not answer, shown once in the text; and that a held sidecar
  host whose `/health` times out is now kept as busy, up to the longest runner deadline plus the
  delegation margin, so `route` stays `"own"` while the session's own Language Server runs a long
  call.
- **The Ivy syntax reference says an RFC tag's section can be an appendix** (2026-10-27). The Tag ID
  Convention table in `skills/ivy-syntax/references/syntax-examples.md` gives a tag's section as
  a section number or an appendix id, one capital letter then optional `.number` groups (`:4.1`,
  `:A`, `:A.1`), as the RFC parser numbers appendix sections; a named part may follow either, as
  in `rfc4271:E:tcp_md5`. Look-alikes such as `A1`, `TODO` or a lowercase `a.1` are not appendix
  ids. The `[rfcNNNN:X.Y]` placeholders elsewhere are unchanged.
- **The pattern guide and the tool catalog say what a scaffolded protocol's author writes**
  (2026-10-27). `skills/specification-patterns/references/pattern-library-detail.md`'s
  Composition Rules and its "Adding patterns to a new protocol" paragraph, and the tool catalog's
  `ivy_patterns` scaffold line, say that scaffold covers the pattern files only: the author writes
  the protocol's types, application and packet layers, its utilities and its test entry, and each
  pattern template's new `# Author writes:` header section names the author files it includes and
  the names it uses from them.
- **The tool catalog says an RFC section's text is cleaned.** `ivy_rfc`'s entry says, as the tool's
  own description does, that a section's text, in get and section modes, and its normative
  statements come with page furniture (the footer ending "[Page N]", the form feed and the running
  header) stripped and line-end splits rejoined.
- The tool catalog and review-ops say that an `ivy_coverage` call with a protocol, named or inferred, and no `relative_path` reads only that protocol's folder (`read_as: "protocol"`), and that a protocol with no requirement gets one summary tag warning in place of one per tag: the banner's Scope forms, the scope-reading, analysed-files, workspace-files and no-requirement-to-cover rows, the `diff` row (a whole-model baseline against a protocol reading draws the differing-reading warning), the Scoping and Other parameters paragraphs, and the Coverage Tool Scoping table and its `read_as` list; `protocol` no longer "does not narrow the tags". review-ops' no-path `gaps` call covers the protocol's folder, not the whole model.
- **The tool catalog's `ivy_quality` entry states the reply each mode builds and drops the
  `context` parameter, which the tool no longer takes.** Its suggestions Returns row said only
  `{ suggestions, total }`; it now names each item's keys, the `context` object (`file`, `line`,
  `action`) and the optional `total` and `truncated`, and the gate row names each check's fields and
  the optional skipped-file keys. The paragraph under the table names the three suggestion types
  the tool returns, `uncovered_action`, `unguarded_state` and `pattern_hint`, with what each means,
  and says every item's `line` counts from 1 and is 0 when it has no location, and that `priority`
  is `high`, `medium` or `low`; it no longer names `missing_guard` or `state_var`, which only the
  Language Server's own request builds. The documented-parameter list follows the dropped
  `context`.
- **The toolkit's references no longer make `ivy_index` a prerequisite of other tools.** They say
  what it does: it builds or checks a protocol's stored index (`.ivy-index/`) and never reloads a
  Language Server's semantic model or requirement graph. They also say when it changes what a later
  call reads, on either route, the Language Server's or the MCP process's: a `.ivy` file added since
  the server started becomes listed and resolvable once it has run. tool-catalog.md's `ivy_index`
  entry, its `ivy_status`, `ivy_visualize` and `ivy_quality` rows and error-reference.md's
  model-not-ready entry drop the advice to run it, and the quick reference's `ivy_index` row says
  what it does and when to use it. review-ops handles a test file's `no_test_scope` refusal by
  reporting the protocol-wide figure and the cause the refusal named.
- The ivy-toolkit references describe how the requirement graph's readers now wait and answer. `ivy_search`, `ivy_analysis(mode="scope")`, `ivy_model_info`'s redirect, `ivy_diagnostics`' coverage layer, `ivy_coverage`'s extraction tiers and scope reading, and the proxy behind `ivy_visualize`, `ivy_quality` and `ivy_coverage`'s gaps read the graph's build status first: they wait at most 5 s only for a build they start (a graph not built, queued behind the stored-index load, or failed past its cooldown), and answer a running build, one queued behind another build, or a failure at once; on a Language Server's sidecar route they answer INCOMPLETE `still_computing` while the server initialises. tool-catalog.md and error-reference.md §1 quote the new not-ready answers, typed from the graph's status (INCOMPLETE `still_computing` while it is not built, queued or building; ERROR `model_not_ready` when its build failed or no graph is held), none of which advises `ivy_index`; a placed test with no graph gets that answer rather than ERROR `no_test_scope`, which keeps two causes; and `ivy_diagnostics`' coverage layer reports a `layer_errors` entry instead of skipping silently. timing-and-concurrency.md adds that a model build failed past its cooldown is retried by the next reader.
- **The toolkit's references say that `ivy_verify(fan_out=True)` runs the isolates Ivy itself would
  check, read from the public-action probe, not from the semantic model.** tool-catalog.md's
  `ivy_verify` Fan-out paragraph said "each declared isolate" and listed five skip reasons, four of
  them about a model that was not built, held no isolate row, had not analysed the closure, or
  could not read its analysis record. The engine now takes the list from the probe's load of the
  entry point, on the stdio MCP process and a Language Server alike, so the paragraph says what
  runs (every isolate the probe lists but `this`, an `extract` and a `trusted` isolate, under Ivy's
  full names, some of which hold brackets and cannot be passed back as `isolate=`), that the probe
  is shared and cached with the per-action fan-out and its time comes out of `timeout`, the one
  remaining skip reason, "ivy_check would check no isolate of this file or its includes but the
  top-level scope", whose whole-file run is cached, and the four outcomes reached with no check
  run when the probe gives no list. The Returns rows gain `probe_seconds`, and the Journalling
  paragraph's no-check-ran sentence covers both fan-outs. error-reference.md's Model Not Ready
  section drops its `ivy_verify(fan_out=True)` entry, and timing-and-concurrency.md's
  model-dependency list its fan-out bullet: the fan-out no longer reads the model.
- **The toolkit's catalog quotes `ivy_patterns` scaffold's refusals as the engine now words them,
  so "pass one of `available`" holds** (2026-10-27).
  `skills/ivy-toolkit/references/tool-catalog.md`'s scaffold error bullets described four texts:
  "Unknown pattern" with an `available` that listed `include_chain`, which scaffold then refused;
  "No templates found for pattern '<p>' with options", one text for three causes; and "patterns
  directory not found" and "pattern_catalog.yaml not found", which also stood for a catalog that
  did not parse. They now quote the engine's eight: an unknown pattern and a pattern with no
  pattern template, each naming the patterns scaffold fills (`available`, six in the corpus,
  `include_chain` not among them); a pattern scaffold has no reading for; a `wire_format` or
  `role_type` naming no pattern template, with the values the catalog accepts; the patterns
  folder and the catalog, each with what is wrong; a key the call reads that the catalog does
  not name; and each bad pattern template, by its path, one line each, which refuses the whole
  call with no `files`. Every one stays ERROR `internal_error`.
- **The toolkit's references say that a Language Server whose semantic model holds no isolate row
  runs a fan-out whole, uncached** (2026-10-26).
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_verify` Fan-out table had four skip
  reasons, so a Language Server whose model holds no row of kind `isolate` of any file (its
  analysis writes none) was read as one whose file declares no isolate. The table now has five: after
  the not-built row comes `"the server's semantic model holds no isolate of any file, so this file's
  isolates could not be read"`, given on a Language Server only, checked before the server's
  analysis record is read, and not cached. The "no isolate is declared", "has not analysed" and
  "could not tell" rows each say they cannot be given on such a server, and the paragraph under the
  table says a run degraded for any of the last three reasons is never stored; after the new reason
  it fans out only once the model holds an isolate row, and the stdio MCP process never gives it.
  `skills/ivy-toolkit/references/error-reference.md`'s `ivy_verify(fan_out=True)` entry names three
  uncached cases instead of two, the new one first.
- **The toolkit's references say `ivy_rfc`'s section mode takes an appendix id as well as a section
  number** (2026-10-26). `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_rfc` entry says its
  `section` parameter is a section number such as `"6.2"`, or an appendix id such as `"A.1"`: the
  engine's RFC parser reads an appendix heading as a section, so `mode="section"` serves an
  appendix by its id, as the engine's own `section` parameter description says.
- **The toolkit's references say why no analysis pass will reach a file, and what will** (2026-10-26).
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_coverage` analysis-window entry says that
  on a Language Server whose analysis pass is turned off (`IVY_LSP_BULK_ANALYSIS=0`) the one
  `warnings` entry is `"This server's analysis pass is turned off (IVY_LSP_BULK_ANALYSIS=0): …"`
  in every phase; that otherwise it opens with today's indexing, analysing or idle text while a pass
  still reaches some unanalysed file, or with `"U of M files in this scope are not analysed, and the
  counts read the analysed files only."` when none does, then names the files outside the active
  workspace, which no analysis pass covers (only once the deep index has finished, and never with no
  active workspace set), and the files whose analysis failed in the latest bulk pass (`parse_error`
  or `unreadable`, the first three by sorted path, grouped by cause, then `and N more`); that each
  file has one cause, the pass turned off, then outside, then failed; and that the advice is to open
  the file, start a session whose active workspace covers it, or fix the failed file, never to run
  `ivy_index`. Its `ivy_diagnostics` semantic-layer entry gives the three matching `layer_errors`
  texts, the outside one only once the deep index has finished, and keeps today's for a file a pass
  will still reach. `error-reference.md`'s `ivy_diagnostics` bullet and Recovery step 1 name the
  three causes and their advice, and `timing-and-concurrency.md` no longer says a file left
  unanalysed is analysed at the server's next start whatever the cause. The stdio MCP process gives
  none of these.
- **The toolkit's references say how `ivy_coverage` answers a protocol with no requirement to cover, and that `matrix` counts the resolved protocol's own requirements** (2026-10-26).
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_coverage` entry gains a `Returns (no
  requirement to cover)` row: on a protocol that resolves, whose folder exists under
  `protocol-testing/` and none of whose requirements manifests lists a requirement, `stats` answers
  VACUOUS `no_obligations` (next action `fix_scope`) with the detail `"<reading>, so there is no
  requirement to cover: this is a fact about the protocol, not about coverage"`, `<reading>` being
  the folder reading that ERROR `no_requirements` quotes; `total` and the
  read-back counts read 0, with no "Coverage cannot be computed" warning, and no baseline
  is stored; the reading comes behind the not-ready answers and the scope-read refusals and ahead
  of the analysis window and the index-freshness readings; an analysed untagged path scope stays
  VACUOUS `empty_scope` and an untagged path scope in the window stays INCOMPLETE
  `still_computing`; `matrix` answers the same outcome as `stats` over an empty matrix; `gaps`
  reads no RFC requirement, carries the detail as a warning and keeps its own outcome; a `protocol`
  that names no folder is not such a protocol. The entry's read-back, diff and analysed-files
  rows name the exceptions on such a protocol (the read-back counts 0 with no warning, no
  baseline from a `no_obligations` run, no window advice for `stats` and `matrix` and `gaps`' own
  INCOMPLETE outcome in the window); **When to use** no longer says `matrix` lists every protocol's
  requirements whatever `protocol` says, but that it lists the resolved protocol's own requirements;
  **Other parameters** says `protocol` selects the manifests `matrix` counts against too; and the
  `no_requirements` error entry says only `diff` refuses such a protocol.
  `skills/review-ops/SKILL.md`'s coverage step says the matrix lists the named protocol's own
  requirements, cut at 50 rows, rather than every protocol's. `hooks/scripts/lib/outcome_contract.py`
  is the engine's `outcome.py` byte for byte, gaining the `no_obligations` branch of
  `compute_coverage_outcome` and its new self-hash.
- **The toolkit's references say how long a tool waits for a model or graph build** (2026-10-26).
  `skills/ivy-toolkit/references/timing-and-concurrency.md`'s model-dependency section says that a
  tool needing the semantic model, finding it not built or its build queued behind the stored-index
  load, requests the build and waits at most 5 s for it, during the load and after it, then answers
  not ready while the build runs on (`ivy_coverage`: INCOMPLETE `still_computing`); that
  `ivy_coverage` finding a build running, or queued behind another build, answers at once; that
  every requirement-graph reader, `ivy_visualize`, `ivy_quality` and `ivy_coverage`'s gaps among
  them, waits at most 5 s for the graph build it starts or finds running; that no build is
  cancelled, the MCP server's start-up pre-warm still waits for its builds, and a Language Server's
  sidecar route answers at once. The `still_computing` entries of `tool-catalog.md` and
  `error-reference.md` no longer say the first build can take minutes: a protocol without a usable
  stored index is rebuilt from its source files, in seconds for a small protocol and in more than
  ten minutes for the largest.
- **The tool catalog says which template placeholders a scaffold leaves unfilled** (2026-10-26).
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_patterns` entry gives each scaffold file
  `unfilled_placeholders: [{ name, description }]` in its Returns row. Its scaffold Parameters row
  says that only the first element of `variant_names` fills `{variant_name}` and only the first of
  `roles` fills `{role}`, and that an omitted one leaves its placeholder unfilled, with no default
  fill. Its When-to-use line no longer calls the source ready to edit. It says the source is not
  ready to use as is: each file's `unfilled_placeholders` names, in first-use order, the `{name}`
  placeholders left in its `content`, each with the template header's description (or null), and
  each must be filled before the file is used. No parameter, type or default changed.
- The QUIC examples of `ivy-syntax`'s two references, the methodology's RFC-to-Ivy mapping and the
  toolkit's LSP patterns name the requirements of QUIC's manifest by their named ids
  (`rfc9000:12.3:no_packet_number_reuse`), the form every entry of that manifest now takes, and each
  example is true: its tag names an entry exactly, its quoted RFC line is that entry's sentence as
  served, and its `require` is one the QUIC model carries with that tag. The mapping's three
  examples whose quoted lines were not RFC 9000 text (a MAX_STREAMS send limit, a Handshake packet
  before the server's Initial, an ACK of the latest packet) are replaced by the model's packet
  number reuse, CRYPTO-in-0-RTT and non-empty payload checks; the tag table gains the name
  component; the manifest example is a real entry, its text and level agreeing; the LSP walkthrough
  adds `rfc9000:7.3:cid_params_match_initial_cids`, which the model leaves uncovered.
- The skills, agents and rules say "RFC tag" for a `# [rfcNNNN:X.Y]` label, as the engine's
  glossary does, and stop prescribing a tag on every assertion: an assertion that checks a
  requirement carries its RFC tag, one that only relates to a requirement carries none, and a
  trivial one (`require true`) credits nothing even when tagged. `ivy-syntax`'s reference names its
  sections "RFC Tag Annotations" and "RFC Tag Syntax"; the methodology's rationalisation table,
  mistakes, checklist and quick reference, and the reference's workflow step and best practice,
  say the same; the debugging table names only orphaned RFC tags on the `ivy-lsp-semantic` source,
  the engine no longer hinting at a missing tag, and the scoring table no longer lists untagged
  assertions; the debugging environment's gaps step writes or tags the assertion that checks each
  uncovered requirement.
- The tool catalog's `ivy_visualize` entry says which test scope a view takes, from the
  request alone: `relative_path` scopes it when it names a test entry point or a
  verification harness; `action_file` with no `relative_path` gives the file's own test
  scope when it has one, and otherwise an unscoped view with every action's `direction`
  null, never the scope of a test that includes the file (the entry said an arbitrary one
  was taken); the active test scopes a view only when neither is given, and only the editor
  sets one. It points to `ivy_analysis(mode="scope")` for the tests that hold a file and
  their roles.
- The tool catalog says an action or a state variable is named within its protocol: its
  `id` in `ivy_visualize`'s `dependencies` and `state_machine` views is
  `<protocol>/<qualified name>`, two protocols declaring one qualified name are two nodes or
  rows, and every entry for one carries `protocol`, the directory directly under
  `protocol-testing/` that holds its file (apt's system models belong to apt), while `label`,
  `name`, `actionName` and `qualifiedName` stay bare. The `ivy_visualize` Returns rows and
  Entries paragraph, the `ivy_quality` suggestions and `ivy_coverage`'s `gaps` entries name
  the field, and `gaps` judges an orphan requirement against its own protocol's actions. The
  documented parameters do not change.
- The tool catalog's `ivy_analysis` entry says what `mode="scope"` returns for each kind of
  file: a file with its own test scope gets that test scope's figures, named in
  `test_scope`; a stack file gets the tests that hold it and their roles in `mirror_roles`,
  and no single test's figures. It adds the ERROR `model_not_ready` refusal given when no
  requirement graph is available, and an empty `endpoint_mirrors` now reads as "no test
  scope holds the file" rather than "not a test entry point". The tool-selection table no
  longer calls the mode "workspace scope".
- The tool catalog's `ivy_visualize` entry says `action_file` keeps only the actions
  whose own file is that file, compared as real paths, so a file of the same name in
  another directory, such as a system model's, is another file; it no longer says the
  match falls back to a basename or path suffix. The `ivy_visualize` and `ivy_quality`
  Errors lists gain the ERROR `file_not_found` refusal of an `action_file` or a
  suggestions `relative_path` that names no file, or names a directory, its detail
  naming each place looked at, in order, and what is there.
- **The tool catalog's `ivy_status` entry says what health reports while the stored indexes load**
  (2026-10-24). The engine's MCP process registers its tools before its background thread has
  loaded the stored indexes, and a model or graph build started in that window now waits for the
  load to end instead of rebuilding every protocol from source. Two new rows name what health
  shows meanwhile: `workspace_context` reads `loading (<s.s> s so far)` beside `loaded`,
  `unavailable (<error>)` and `unavailable (not loaded)`, and `model_status` reads
  `{ state: "queued", waiting_for: "stored_index_load", waited_s }`, where `waited_s` is the
  seconds the stored-index load has run so far. `ivy_status` never waits for the load.
- The tool catalog's `ivy_coverage` entry names the reply's `scope_reading`, how
  `relative_path` was read (a test's test scope, a directory, one file, or the whole
  model), `diff`'s two readings and the warning when they differ, and the new ERROR
  `no_test_scope` refusal of a path placed and named as a test that holds no test
  scope. Its scoping paragraph and the Coverage Tool Scoping table call what a test is
  read as its test scope. The `_context` paragraph says `_context` is the workspace
  metadata alone and that the banner's Scope part, read from `scope_reading`, replaces
  the Mirror part. `outcome_contract.py` is the engine's copy with the new reason, and
  the journal registry accepts it.
- **The index freshness's copy of the stored-index format is 5, as the engine's** (2026-10-24).
  The engine stores format 5: every line it takes from a declaration regex is the declaration's own
  line, where a row stored at format 4 could name the blank line before it. `INDEX_FORMAT_VERSION`
  in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index at format 4 reads `stale_major` on the
  readiness gate, the SessionStart card's `Index:` line and the drift advisory until a build
  rebuilds it.
- **The tool catalog says how ivy-tools results count lines** (2026-10-23). Every ivy-tools result
  now counts a line of an `.ivy` file from 1, in its structured fields and its rendered text alike,
  as an editor and the `Read` tool do, and the catalog says so once, beside the workspace context:
  a line of 0 means the item has no location; the two line inputs, `ivy_readback(mode="prepare")`
  and `ivy_quality(mode="suggestions")`, take a line counted from 1; and a requirement or invariant
  id of the form `<path>:<n>` in `ivy_visualize` and in the `orphanRequirements` of
  `ivy_coverage(mode="gaps")` is a graph key that keeps the 0-based line it was built with, so the
  row's `line` is the location. The `ivy_search` entry says its file:line id counts from 1, and
  the `ivy_quality` parameters row says the same of `line`.
- **Coverage is read for the protocol under review** (2026-10-23). The reviewer's skill, the tool
  catalog and two toolkit walk-throughs, the methodology's quality-score table, the debugging
  guide, the G3 test-spec gate's card, its critic rubric and verifier pattern #304 told a model to
  read coverage from `ivy_coverage(mode="matrix")`. The matrix lists every protocol's requirements
  in the model, cut at 50 rows, so in a checkout that holds several protocols a review of one
  showed another's rows, and a G3 critic named a percentage over every protocol's requirements.
  Each text now asks for the protocol under review. The reviewer calls `gaps` with `protocol`,
  then `stats` with the protocol and the path under review, reports a result that is not `fresh`
  as read with its `index_freshness` beside it, and on a test file that fails for want of a full
  index repeats `stats` on the protocol directory. The G3 card gathers `stats` with the protocol
  and the test file and `compact=False`, so the critics see every uncovered id; when the server
  has no full index loaded it builds every protocol's index with `ivy_index()` and calls again,
  and if that call fails the same way it uses the protocol directory and tells the critics the
  figure is protocol-wide. The critics find an assertion's site by Grep for its tag. The catalog
  now says that `protocol` selects the requirement manifests and does not narrow the tags, which
  only the path does, and that an omitted `protocol` is inferred from the path or from the one
  indexed protocol. The reviewer's manifest call names `mode="manifest"`, the parameter
  `ivy_extract_requirements` has, in place of `output="manifest"`.
- **The tool catalog says how `ivy_assumptions` compiles on a sidecar** (2026-10-23). Its
  `Concurrency` row said the tool compiles only through the MCP process's own compile manager,
  and its one no-manager error said "compiler manager". The row now names both routes: the MCP
  process compiles through its own compile manager on the tool thread pool, and a call made on a
  Language Server's sidecar compiles through a compile manager the sidecar builds for itself at
  its first such call, with the same `compile_timeout`, `compile_cache_ttl`, `compile_workers` and
  `compile_queue_timeout` keys, on its event loop's default thread pool, never through the
  Language Server's own. The cache, the turn-taking of calls on one file and the queue budget are
  the same on both. The error rows quote the MCP process's error as it now reads, "no compile
  manager", and add the sidecar's two: no workspace index yet (nothing is built; call again once
  the Language Server has started indexing) and a compile manager it could not build (nothing is
  kept, the next call tries again, and the Language Server's log says why). The tool stays
  `local_only`, and its parameters, budget and result are unchanged.
- **The tool catalog says `ivy_assumptions` is answered from the compile cache** (2026-10-22).
  Its `Concurrency` row said every call compiles fresh with no cache. The engine's compile cache
  now keys each compile on the file's include closure by content, so a call is answered from the
  cache while the file and every file its includes reach are byte-for-byte unchanged and the
  entry is younger than `compile_cache_ttl` (default 600 s, `IVY_LSP_COMPILE_CACHE_TTL`), and
  compiles afresh otherwise, whatever made the change. Same-file calls still take turns, calls on
  different files still run at once, and the tool's parameters are unchanged.
- **A wire probe's record says how its recording ended, and the judge reads it** (2026-10-21).
  However a recording ends, `run.json` is rewritten with `returncode` (absent when the main
  session never ran), `seconds`, `ended_at` and the messages actually sent, with `no_result`
  naming a turn that got no result, and scratch is copied into the record. An error in the wire
  probe's own work after the first session started (a `KILL:` or `ARM` line it could not perform,
  a failed write, a bug) is kept as `recording_error`, its traceback printed on stderr, and the
  record scored: `FAIL (recording error: <directive or kind> at message N: <text>)`, exit 1, where
  it was a traceback before. A VOID cause still wins over it. An operator's Ctrl-C and a launched
  recording with no `ended_at` are VOID; a one-shot run killed at its wall clock and a sent
  message with no result are INCONCLUSIVE; a session that answered every message but would not
  exit is FAIL; a seed that exits non-zero stops the run, FAIL. A `run.json` lacking a key the
  judge needs is VOID instead of a `KeyError`. A `SLEEP:` line that is no number of seconds, and an
  `arm.executable` entry nothing creates, are refused before launch. Scoring a saved record applies
  the same reading, so a record left by an interrupted recording, once scored as a finished one,
  is now VOID.
- **A stale port file is removed only as it was read, and a refused sidecar port counts no
  strike** (2026-10-21). The liveness check (`mcp/health.py`) removes this workspace's stale port
  file only while it still holds the port and the mtime it was read with, so a new host of the
  workspace that rewrote the file during the check's connect keeps it; `PortEvidence` now carries
  that port and mtime (`port_number`, `mtime_ns`). A fresh port file whose port refuses, under a
  Tier 1 that cannot decide, still records `down` with `tcp-unreachable`, but takes no strike
  toward the breaker, since this session's MCP server then runs the call itself: the count is
  left as it stands, neither bumped nor reset, and a count already at 3 still denies. The
  `[ivy-health]` line reads `(tcp-unreachable; no strike for a refused port, N of 3 recorded)`,
  and the model's hint says the call runs without the sidecar. The wire probe `mcp-health-deny`
  is renamed `mcp-health-refused-port-no-strike` and asserts that every call is allowed; the new
  `mcp-health-deny-after-failed-relaunch` reaches the deny on a dead server's strikes and then
  over a refused port.
- **A local engine tree's servers start from its Python 3.11 environment** (2026-10-21). With a
  local engine tree, `scripts/start-ivy-server.sh` starts both servers, the MCP server and the
  Language Server, from `<engine tree>/.venv-3.11/bin/ivy_lsp`, on Python 3.11, where it started
  `.venv/bin/ivy_lsp` on Python 3.10. A tree without `.venv-3.11` goes to the local-source `uvx`,
  even when it still holds the older `.venv`, which is no longer started. A running server keeps
  its interpreter: the MCP server moves at its next `/mcp` reconnect, the Language Server at the
  session's next start. The `force_reinstall` option's description and the README name
  `.venv-3.11`.
- **The references say how `ivy_assumptions` now runs** (2026-10-21). The engine made it
  `local_only`: it is never delegated to a Language Server sidecar, and compiles the file in a
  subprocess through the MCP process's own compile manager, in the file's own workspace layer,
  fresh on every call; calls on one file take turns. The tool catalog's entry gives its new budget,
  `compile_timeout` + 60 s (360 s at defaults) scaled by `tool_timeout_scale`, in place of 120 s,
  splits its errors into a real compile error, a compile that produced no result
  (`Could not build a module snapshot: <what happened>; nothing was audited.`), a process with no
  compile manager, and a read failure, and says each axiom reads `[label] formula`. The timing
  reference lists it among the local-only tools, notes that it is not fast, and gives it a row in
  the timeout table. The G4 rubric no longer calls it the one tool that is not local-only (that is
  `ivy_diagnostics`), and the G0 and G1 rubrics forbid any tool their `<allowed_tools>` block does
  not list, in place of "any tool that spawns a subprocess outside the local_only set", which now
  admitted it.
- **One rule gives the `mcp` statusline section its value, and a dead MCP server is `died` on
  every line** (2026-10-21). `hooks/scripts/lib/server_evidence.py` gains `mcp_section`, beside
  `model_section` and `lsp_section`: the startup wait (`mcp/indexing-wait.py`) and the liveness
  check (`mcp/health.py`) hand it what they read and record the value it returns. The liveness
  check named a dead process by a token of its own where the startup wait said `died`; both now
  say `died`, so the `[ivy-health]` line reads `liveness check FAILED: this session's MCP server
  process is dead (died; strike N of 3)` and the recorded section's `last_error` follows. No other
  value either hook records changes. "An `unknown` never replaces a recorded `down`" moves beside
  the heal, in `lib/mcp_heal.py`, and a new test holds the rule's statuses to those the status bar
  draws.
- **The wire probe records a Probe case in one call, and its script is the command line only**
  (2026-10-21). `scripts/probe/wire_probe/` now holds `record(case, out, *, overrides, roots,
  session, timeout, dry_run)`: it loads and stages the case, builds and seeds the scratch tree,
  runs the session through the `Session` port and drives it line by line (`SLEEP:`, `ARM`,
  `KILL:`), puts the teardown files back, reaps the `{live_pid}` sleeper and writes the Probe
  record. `scripts/probe/wire-probe.py` keeps every flag and its `run`, `score` and `list-cases`
  commands, and is now only the command line over `record` and `judge`. For every shipped case the
  command, environment, lines sent, run record and output are unchanged.
- **The server blocks no longer blank `CLAUDE_SESSION_ID`, and the Language Server block sets no
  workspace hint** (2026-10-20). Both env blocks of `.mcp.json` (ivy-tools and serena) set
  `CLAUDE_SESSION_ID` to an empty string, which the session-id resolver skips, so the entries
  changed no launch's id; they only hid a value the user's shell exports. They are gone: a
  `CLAUDE_SESSION_ID` the shell exports now reaches both servers, and the one written order
  (`hook_utils.session.resolve_session_id_with_source`) ranks it above Claude Code's own
  `CLAUDE_CODE_SESSION_ID`. `.lsp.json` loses `IVY_LSP_WORKSPACE_HINT`: the launcher exports
  `IVY_WORKSPACE_ROOT` on every launch and the engine's workspace detection reads that first, so
  no launch read the hint. `tests/test_manifests.py` holds both files to the removals.
- **A Probe case carrying a key the harness does not read is VOID** (2026-10-19).
  `wire_probe.load` refuses, before anything is launched, a case file with a top-level key outside
  `CASE_KEYS` or a key outside its block's list in `expect`, `setup`, `seed` or `arm`
  (`BLOCK_KEYS`, both in `scripts/probe/wire_probe/_case_format.py`); `env` and `settings` stay
  open. The refusal names the key and the keys allowed there. Until now such a key was ignored,
  so a misspelt `max_turn` or `allowed_tool` ran a case other than the one written, and three keys
  the run writes for itself (`add_dirs`, `settings_file`, `live_pid`) reached the run from a case
  file; all nine of the run's own keys are now refused there. The 18 note keys 11 shipped cases
  carried, which nothing read, are deleted; no shipped case changes behaviour. The probe README's
  "Writing a case" lists the keys.
- **`set_build` keeps the hand-kept blocks a write leaves out, and refuses a change to one**
  (2026-10-12). `set_build` wrote the given state over the whole of `build-state.yaml`, so every
  caller re-sent every key to keep the `decisions`, `layers`, `tracks` and `open_items` blocks. A
  state that leaves one of those four out now keeps the block on disk exactly as written; a state
  that changes one, or names one the file never had, is refused with nothing written, and the
  refusal names each key. A file that cannot be read, or is not a mapping, is never written over.
  Every other key is still written as given. The orchestrator's build-effort step, scaffold-ops'
  build-state step, the tool catalog and the `state` field's description say to leave the four out;
  pinned by `tests/test_build_blueprint_is_tickets.py`. Glossary: **Build state** in `CONTEXT.md`.
- **The skill hook sees a skill or command the user types, and a bare name of the plugin's**
  (2026-10-12). `record/skill-invocation.py` ran on a `Skill` tool call only, so a typed
  `/panther-ivy-plugin:<name>` got no line and did not set the session-activity flag. It is now
  also registered on `UserPromptExpansion` with the matcher `^panther-ivy-plugin:`: a typed skill,
  command or `context: fork` skill gives `[ivy-skill] <name> typed by the user` and sets the flag,
  and another plugin's typed name sets nothing. A command, typed or called through the tool, is
  named `[ivy-skill] command <name> ...` and gets no reference load. A bare `Skill` name is the
  plugin's when its own `skills/<name>/` or `commands/<name>.md` holds it: the runtime's
  `commandName` is the name as sent. A preloaded skill and a `paths:` activation are still not
  seen, and the hook's docstring says so.
- **The exploration critic reads prior-session blockers from the build effort alone** (2026-10-12).
  A home's pending `tracks` and `open_items` entries are migrated into tickets, and the blocks stay
  only as history, so `skills/ivy/references/critic_prompts/g1_exploration.md` no longer reads
  them: check 4 (prior-session blockers) reads the build effort's open tickets only, and check 5
  (track status honesty, which read the `tracks` block) is gone. The inputs list says the legacy
  blocks are history no check reads. Pinned by `tests/test_build_blueprint_is_tickets.py`.
- **Three hook docstrings state the subset their tag or line reaches** (2026-10-12).
  `prompt/style.py` and `lib/style_utils.py::compose_style` say that the `[ACTIVE SPECIALIST]`
  tag marks a specialist only when its dispatch row is among the last 200 journal rows and no
  older than the workflow's start, and only when the workflow's overlay has a section for it.
  `journaling/contract-inject.py` says that its `[ivy-journal]` line names plugin agents only,
  that a start it cannot identify gets an `[ivy-journal] ERROR` line, and that a non-plugin agent
  gets only an `[ivy-noop]` line. `record/skill-invocation.py` no longer says the statusline
  renderer reads an `active_skill` section; nothing in the plugin reads one. No behaviour changes.
- **Only the user defers, and a deferred site is one `# DEFERRED t-<id>` line** (2026-10-12). Every
  skill, rule and hook text that let the model "DEFERRED-promote" a `[GAP: #NN]` finding now says
  to fix it or ask the user whether to defer it; on the answer the record action's `defer` act (or
  `open_ticket` with `deferred`, when no ticket stands behind the defect) is written citing it, and
  the site carries one `# DEFERRED t-<ticket id>` line naming the work ticket and nothing after the
  id. The dated `// DEFERRED YYYY-MM-DD: <reason>` (Ivy reads only `#` as a comment), the bare
  `// DEFERRED` and the claim table's `# DEFERRED(<date>)` are gone. The iron-law card, the G2
  dispatch directive, the G4 rubric and verifier pattern #403 name the one line, and the session
  summary counts only it as a deferral. On the lines rewritten, `// RESOLVED` and `// TODO` became
  `#`. `tests/test_deferred_locator_form.py` keeps the other forms out of the skills, rules and
  hooks. Glossary: **Standing** in `CONTEXT.md`.
- **A `decision` row is a determination's pointer and nothing else** (2026-10-12). No skill, rule,
  agent or hook text tells the model to append one any more: the record action, the question
  recorder and the gate tally writer write it, each with the determination it points at, and
  `determination_id` is now required on it in both registries (a row without one is still written,
  with a warning). What the instructions used to journal there is a `progress` kind: a Knowledge
  Gate's lesson is `candidate_learning`, the orchestrator's routing row is `classification` (its
  keys unchanged), a skip, an abandon, a revert or a re-dispatch is `escalation`, and meta's and
  reference-drift's notes are `work_note`. The knowledge-capture extractor reads
  `candidate_learning` rows and no longer reads `decision` rows; a learning journalled as a
  `decision` row before this change is not offered to it. The five ops-skills' "Decisions"
  paragraph routes by who settles the choice: the model records a determination through the record
  action, a choice the user must settle is returned to the loop to be asked as a framed question,
  and a routing choice records nothing. G0b's UNSOUND override is an accept, journalled as the
  hold's answer (`gate_verdict`, vote `user`), with nothing else appended. Glossary: **Knowledge
  capture** in `CONTEXT.md`. Probe case `g0b-override-is-the-holds-answer`.
- **A build's blueprint is the build effort's work tickets** (2026-10-11). Before it dispatches a
  build, the orchestrator asks the user to open a build effort when the protocol has no open one,
  reads the answer's row id from the session's `questions.jsonl`, writes `open_effort` citing it,
  and names the effort in `build-state.yaml` as `effort`; a declined question dispatches no build.
  scaffold-ops opens one work ticket per planned file in that effort, with build order as blockers,
  claims each before writing it, compiles with `protocol` so the output is preserved, and closes it
  done citing `.panther-ivy/preserved/<sub_kind>/<digest>` (or `abandoned`). The attempt counter's
  key is the file's stem. A new build writes no `layers` and no `decisions`; every `set_build`
  carries the keys already on disk through unchanged, so a block written before stays as written.
  Resume, the build overlay's progress table and the G0, G1 and G2 critic rubrics read the effort's
  tickets; G1 still reads a legacy `open_items` block as history. Glossary: **Build state** and
  **Effort** in `CONTEXT.md`.
- **The wire probe reaches `claude` through one port** (2026-10-11). `scripts/probe/wire_probe/`
  now holds `Session` and `Conversation`, the wire probe's port to the `claude` process, and
  `ClaudeCLI`, the adapter that starts the real command line. `run_case` takes a `session`
  keyword and uses `ClaudeCLI` when it is left out, so a test hands it a scripted session in
  place of patching the script. A driven case still sends one line per turn and waits up to
  480 s for that turn's result; closing still waits 60 s and records `returncode: null` for a
  process it had to kill; a one-shot run killed at its timeout still records `-1`. The command,
  environment, lines sent, run record and output of every case are unchanged, but for one order:
  when `claude` has already exited as a line is sent, `sent message N` is now printed before the
  traceback rather than not at all.
- **The wire probe's judge is one call** (2026-10-11). The scoring half of
  `scripts/probe/wire-probe.py` now lives in the package beside it, `scripts/probe/wire_probe/`,
  behind `judge(out, *, projects=None)`: it reads a Probe record and the session's transcripts,
  writes `verdict.json`, and returns the verdict, the exit code and the lines that report it,
  printing nothing. `projects` is where transcripts are read, `~/.claude/projects` by default,
  resolved when the call is made. `score --run` and the end of `run` print those lines once
  judging ends rather than as it goes, so an error raised mid-judgement leaves no partial
  report; for every saved Probe record the output, the exit code and `verdict.json` are
  unchanged.
- **The plan gate dispatches in its own turn, and the hand-off pair retires** (2026-10-11).
  After the plan gate returns SOUND, the orchestrator sets the plan's workflow at the
  `phase_before_plan` its `plan_approved` row records and dispatches that workflow's specialist in
  the same turn. It writes no `pending_dispatch`, and the next turn no longer consumes one. With
  that, nothing is instructed to write `pending_dispatch` or `workflow_resumed`, so both leave the
  journal registry: a write of either is refused as an unknown event type, as `context_switch` has
  been. Archived rows of both stay readable, and a `pending_dispatch` written under its old `reason`
  field now reads back as written. The hook library's `append_pending_dispatch`, which had no
  caller, is gone. The plan-fidelity gate's SOUND routing reads "proceed", and a knowledge-capture
  batch that abstains twice is recorded ABSTAIN and is not offered again. `[ivy-resume]` stays, as
  the SessionStart hook's line when it leaves an active workflow to the PROJECT.md warm-resume.
  Glossary: **Release** and **Detail** in `CONTEXT.md`.
- **The server blocks no longer set the engine's worker counts** (2026-10-10). `.lsp.json` set
  8 / 8 / 6 / 2 for the language server, and `.mcp.json` set 4 / 4 / 4 / 2 with 4 concurrent
  tools for the MCP tool server. At the default `performance_profile` both run the engine's own
  counts: 4, half the machine's cores, 4, 2 and 4. The `high` profile gives the language server
  its former row, and an `.ivy-lsp.yaml` can set the counts, which the blocks used to override.
- **The `.ivy` lint hook reports to a subagent only, and reads native blocks and the header as the
  engine does** (2026-10-10). The main session receives the Language Server's push diagnostics for its
  own edits, so `posttooluse/lint/ivy.py` now answers a main-session write with one `[ivy-noop]`
  line, `<file>: main session; …`, and still marks the session active; a subagent, which receives no
  push diagnostics for its edits, gets the findings as before. A file the hook cannot read, an
  undecodable one included, is reported in both. Braces inside a `<<< … >>>` native block are no
  longer counted (over the committed models the hook reported an imbalance in 32 files the engine
  finds balanced), a quoted symbol ends at its line as the Ivy lexer reads it, and the `#lang`
  header is accepted after leading whitespace and in any version. `tests/fixtures/ivy_structure_cases.json`
  holds the hook's reading and the engine's together, case by case, and names where they still
  differ. A main session whose Language Server is not running gets no structural line at all. The
  wire cases `lint-speaks-in-subagents` and `drift-surfaces` read the hook from a subagent's write.
- **Each session's hooks and status bar read that session's own workspace selection**
  (2026-10-09). A session's selection is `workspace.json` in its Session folder, written by its
  own MCP server; the hooks now read it there, and a session that never chose takes the starting
  workspace (`IVY_STARTING_WORKSPACE`, else the plugin option `starting_workspace`), resolved
  against the workspace root's groups. A peer session's `ivy_workspace` call no longer changes
  this session's edit-scope warning, drift advisory, indexing-ready gate, start-up line or status
  bar. The hooks' one reader is `lib.hook_utils.session_selection`; `resolve_workspace_state_path`,
  `read_active_workspace`, `resolve_active_group_for_hook` and `statusline_cache._resolve_active_group`
  are gone, and nothing reads `<workspace root>/.ivy-workspace-state.json` any more. The
  session-start card says which selection the session has: its own choice, the starting
  workspace, its own clearing, or none, naming the option when nothing is stored and saying so
  when the stored name is no group of this workspace. The status bar takes its group from a new
  `selection` Session section (`group`, `set_by`) that the session-start and `ivy_workspace` hooks
  write; `workspace` in the `default` partition keeps `root` and `detected_at` only. The start-up
  line's `Active workspace:` suffix no longer reads `IVY_ACTIVE_WORKSPACE`, and
  `render/project-md.py` finds the workspace root by the launcher's rule instead of through the
  old file, so it no longer does nothing in a workspace that never had one. The test suite clears
  an inherited `IVY_STARTING_WORKSPACE` for every test. A session launched on an older plugin
  snapshot keeps the old readers until it ends.
- **`cleanup/stale-pids.py`'s docstring says who ends a Language Server that lost its parent**
  (2026-10-09). The orphan sweep takes only a server told to serve this workspace root by its
  `--workspace` flag, so one Serena started, which carries none, is never its candidate. The
  docstring now says that the engine's parent watchdog ends such a server a few seconds after
  it is reparented, and that the flag rule is kept on purpose. No behaviour changes.
- **Ivy server PID files and the session heartbeat live in the session's Session folder**
  (2026-10-09). The launcher writes `<mode>-<root hash>-<session>-<pid>.pid` into the session's
  folder as soon as the folder is known, before its log opens, and touches `heartbeat` there at each
  launch with an id of its own; the heartbeat is kept after the server exits. A launch with no
  session of its own (no id, or one borrowed from the shared hint file) writes neither.
  `IVY_LSP_PID_DIR` and `IVY_LSP_SESSIONS_DIR` are retired: `IVY_OBSERVABILITY_DIR` redirects both
  files with the rest of the session's records. The session's own readers (the MCP health check, the
  startup wait, the statusline's `mcp` segment, the launcher's restart kill) read its folder. The
  sweeps (the launcher's, `cleanup/stale-pids.py`, `cleanup/ivy-lsp.py`) walk the Session folders of
  their own workspace root and remove dead files of that root's hash only; another root's are left
  and counted. The orphan sweep's tracked set also reads the root's own `.observability/sessions`,
  and the SessionEnd teardown reads the session's own folder first. The hooks' session-hint writer
  and reader follow `IVY_LSP_RUNTIME_DIR` (default `/tmp`), as the engine's reader does. The wire
  probe's `KILL:` lines find their target in the run's Session folders and refuse an observability
  directory outside the run directory and its scratch; a case that still sets `IVY_LSP_PID_DIR` is
  refused. A session started before this change keeps its PID file in `/tmp/ivy-lsp-pids` until its
  servers relaunch.
- **Serena's launcher log is a file in its session's folder** (2026-10-09). `scripts/start-serena.sh`
  wrote `${IVY_LSP_LOG_DIR:-/tmp}/serena-<ts>-<pid>.log` for every launch and looked its session up
  only after its three early exits. It now looks the session up first and writes
  `serena-<ts>-<pid>.log` into the Session folder, beside the servers' logs. A launch with no
  workspace above its start directory files it in the temp fallback folder the hooks use. Lines
  logged before the path is final are kept and written first, as `start-ivy-server.sh` does, and a
  launcher that ends before its log is open leaves them in the no-session file. With no session the
  log is still one file in the launcher's log directory. Each early exit (`panther-serena`,
  `serena-mcp-server` or `ivy_lsp` not found) now writes its reason into the log as well as to its
  error output; two of the three used to leave only a bare connection failure. Serena's own log
  directory is unchanged, and the tests that start the launcher keep its files inside their
  temporary directory.
- **The tool catalog documents the `_context` block, and what a delegated result carries**
  (2026-10-09). `skills/ivy-toolkit/references/tool-catalog.md` gains a paragraph under its
  header notes: the fields a result carries while a workspace is active, the banner built from
  them, and the calling session's block plus `route` and `host_session_id` on a result the MCP
  server delegated to a Language Server, with the banner's `Sidecar host` part. Until now the
  catalog never named `_context`.
- **A refiner that cannot ask reports its diagnosis and stops, and the loop dispatches no
  builder** (2026-10-09). The refiner agent holds no `AskUserQuestion`, so its Phase 6 checkpoint
  and Phase 7 fix-strategy briefing never reached the user, and its normal FAIL exit requested a
  fix nobody had chosen. `skills/refine-ops/SKILL.md` Phase 6 gains "When you cannot ask": on every
  route into Phase 6 (a FAIL, an UNSOUND verdict or an ABSTAIN) the refiner writes its diagnosis and
  the Fix Strategy briefing into its reply, a structural fix among its options, requests no fix,
  clears the workflow and returns a `null` hint. A dispatch that carries the fix the user chose
  resumes at Phase 7, so the attempt cap still counts it. The loop's return rule in
  `skills/ivy/SKILL.md` relays such a briefing and dispatches no builder, and the refine overlay's
  hand-off table gains the `null` row. Pinned by
  `tests/test_refine_ops_reports_a_fail_when_it_cannot_ask.py`.
- **The refiner reads a lone missing-Linux-header compile error as generation passed, and
  verifies** (2026-10-09). On a host whose C++ build cannot include `linux/if_packet.h` (every
  test on the standard library's `udp_impl` meets it), `ivy_compile` returns exactly one error with
  `source: cpp_compiler` naming that header, although Ivy's front-end check and C++ generation
  passed. `skills/refine-ops/SKILL.md` Phase 3 now reads that one result as passed, says so in the
  reply, and moves to Phase 4, whose HARD-GATE excepts it; any other compile error keeps the
  diagnose branch. The refiner holds no `AskUserQuestion`, so at Phase 2 it takes every test of the
  protocol, names them, and writes the Situation Briefing into its reply instead of waiting. The
  toolkit's quick reference now puts `ivy_compile` before `ivy_verify`, the order the refine
  workflow runs them in. Pinned by `tests/test_refine_ops_host_header_error.py`.
- **The startup wait's default fell from 20 s to 10 s, and every wait it makes is charged inside
  its budget** (2026-10-09). The semantic model now takes minutes to build, so the wait usually
  ended on its deadline having learned only that the tools were registered. The LSP's 5 s wait after
  a ready server no longer runs past the budget, so the hook stays 5 s under its 30 s registration at
  the 25 s clamp. The budget is read inside the hook's crash guard, so a fractional value no longer
  stops the hook at import.
- **A model nobody requested reads `off` at once, and the startup wait does not wait for it**
  (2026-10-09). With `IVY_LSP_PREWARM_MODEL=0` the engine now logs `[INDEX-MODEL-SKIPPED]` at the
  pre-warm thread's start. The bar's `model` section and the startup wait's phrase read it as `off`
  (` Model: off (pre-warm not requested; it builds at the first tool call that needs it).`), where
  they read `building` for the whole graph stage. Registered tools now finish the startup wait in
  that one case, since no model is on its way; the LSP's grace still follows. The token is never
  evidence that a model exists, so the readiness check on an ivy-tools call is unchanged. A model a
  tool call builds later and lands past its deadline still reads `ready`.
- **The tool references send a reader to `full_output` for the checker's whole output**
  (2026-10-08). `ivy_verify` now keeps the whole output in a file in the session's Session folder
  whenever its result leaves `raw_output` out or cuts it, and names the file in a new
  `full_output` field. `skills/ivy-toolkit/references/tool-catalog.md` lists the field and says
  what it holds, and `error-reference.md` no longer tells a reader to call again with
  `compact=false` to see the raw output.
- **The hooks tree check runs under one 6 s budget, and a skipped check reaches the model**
  (2026-10-08). The SessionStart self-test and the PostToolUse check share one budget, held in
  `lib/hook_utils/tree_check.py`; it was 3 s, and under a session start's load about one start in
  eight ran out of it. `check-hook-paths.py`'s registration rises from 5 s to 10 s, keeping 4 s
  above the budget. A skipped check is now told to the model as well as the user, and a check cut
  short after it found broken scripts lists them and says it did not finish. The PostToolUse check
  now leaves its summary on its outcome-record end row, as the SessionStart one does.
- **The orchestrator's routing text routes 75 of 78 specialist prompts** (2026-10-08). The
  dispatch table and the routing rules in `skills/ivy/SKILL.md` were rewritten where the routing
  harness (`evals/gepa_routing/`) showed prompts going to the wrong place. The refiner now takes
  compiling or verifying a model when no implementation under test is named, and a request to run
  verification by name. The experimenter takes configuring a run and the errors in a run's output
  directory. The reviewer takes a protocol's requirement manifest. Writing RFC rules into a model
  as Ivy code is builder, while listing or tracing them stays review. Whether the plugin's own LSP
  or MCP server is working is triage, and how it works is knowledge. An Ivy experiment run under
  PANTHER is in scope, and changing PANTHER's own code is not. A resume prompt re-dispatches the
  active workflow's specialist instead of being answered inline. On the harness the text scores 75
  of 78 positives on two runs (it scored 65), with abstain 32 of 32 and no-dispatch 15 of 20
  reported apart. The knowledge table is unchanged.
- **The annotation hook's agent line says the agent returned** (2026-10-08). PostToolUse of
  `Agent` fires after the dispatched agent has finished, so the `[ivy-state]` line no longer calls
  it active: `[ivy-state] agent returned: <type>, target_file=<file or <n/a>>` inside a workflow
  (it read `active-agent=<type>, …`) and `[ivy-state] agent returned outside workflow: <type>`
  outside one (it read `agent dispatched outside workflow: <type>`). The line still fires at the
  same event for the same agents, and the hint the model gets outside a workflow is unchanged.
- **A session's statusline files live in its Session folder** (2026-10-08). The session file is
  `statusline-session.json` and the session's Current test file is `statusline-current-test.json`,
  both at the top level of the folder the session's records are in
  (`$IVY_OBSERVABILITY_DIR/sessions/<sid>/`, else `<root>/.observability/sessions/<sid>/`), where
  they were `cache/<hash>/sessions/<sid>/session.json` and one
  `cache/<hash>/<group>/sessions/<sid>/overlay.json` per group. The current-test file keeps one
  entry per group, `{"version": 1, "groups": {"<group>": {"test_file": {...}}}}`, so a group switch
  shows the new group's test. Neither file carries a `root` stamp. The writers are handed the
  launcher's root, which is the protocol directory from a start four or more levels below one, or
  inside a `panther_ivy` checkout outside PANTHER; a root with no Workspace root still writes
  nothing anywhere and says so. The renderer finds the folder in bash, by the same root rule
  (`workspace.sh::statusline_session_folder`), with no Python call and no temp step;
  `tests/test_statusline_session_folder_parity.py` pins the two. The group files stay in the
  cache. The code's "overlay" names follow the file: `current_test.py`, `current_test_path_for`,
  `update_current_test`, `read_current_test`, `clear_current_test`, the `_from_hook` wrappers, and
  the renderer's `statusline_current_test_load`. Sessions on an older plugin snapshot keep writing
  the old cache paths until they end, and the SessionStart sweep drains them as before.
- **The statusline's debug log is `statusline.log` in the Session folder** (2026-10-08), unrotated,
  once the render has found the folder and it exists; before that, and for a render with no root,
  no session id or no folder yet, it is still `~/.claude/panther-ivy-plugin/logs/statusline.log`,
  rotated at 1 MiB with two kept.
- **A server launcher's failed Python call says so, with its error output, and names its
  stand-in** (2026-10-08). `scripts/workspace-common.sh` asks the plugin's Python code for the
  workspace root, the real path of the start directory, the session id and the session folder.
  Each of those calls used to discard its error output, and when one failed the launcher took a
  stand-in silently, save the session folder's `session dir resolved by bash fallback: <dir>`.
  Now a call that exits non-zero writes one line to the launcher's own log, `<call> (<module>)
  FAILED; its stand-in is <stand-in>: <reason>`, followed by every line of the call's error
  output; `<reason>` is that output's last line, or the exit status when there is none. A call
  that exits 0 has answered and logs nothing. Both server launchers log these lines; a line from
  before the log is open is written first into it, as every early line is. The stand-ins
  themselves are unchanged. When the workspace-root call fails, the launcher now walks for a
  PANTHER tree directly instead of asking the resolver a second time. The old
  `session dir resolved by bash fallback` line is gone. The glossary gains **Server launcher**
  and **Stand-in**.
- **The hooks read a workflow journal with PyYAML's C parser, and require it** (2026-10-08).
  `lib/workflow_state/schema.py::load_entries`, which every hook read of a journal goes through,
  parses with `yaml.CSafeLoader` instead of `yaml.safe_load`: on a 185-row journal one parse fell
  from a median 456 ms to 22 ms, and a turn end with a workflow active parses that journal four
  times. There is no fallback. Where PyYAML was built without the C parser, the read raises
  `JournalParserMissingError`, whose message names the journal, the PyYAML version, the Python and
  the command that reinstalls PyYAML from a wheel; it is looked up at the read, never at import, so
  the crash guard reports it. It is not the unreadable-journal error and is never caught as one, so
  no append renames a healthy journal aside. The four journal reads that caught every exception
  (`session_rows` in `render/summary/helpers.py`, the G0 branch of `record/agent-dispatch.py`, and
  the two reads in `prompt/style.py`) let this one error through and still catch the rest. The
  writer is unchanged, so no byte on disk changes, and so are the hooks' other YAML reads. The
  README's new Requirements section says what a session loses without the C parser.
- **A session's Question record is one `questions.jsonl` in its Session folder** (2026-10-07).
  Every answered `AskUserQuestion` is now one row of that file, whatever workflow the session is
  running: `record/askuserquestion.py` no longer files by workflow, and writes nothing into a
  workflow home or at the workspace root. `workflow`, `phase` and `protocol_dir` stay in the row
  whenever a workflow context exists, and the row's keys are unchanged. The hook takes the folder
  from the side-state package (`side_state(payload).session_folder()`, new), so
  `IVY_OBSERVABILITY_DIR`, the workspace root and the temp fallback are the store's to resolve:
  with no workspace root the row is now written in the temp fallback, where it used to be
  skipped. A payload that names no session writes no row and no journal pointer, and the line
  reads `[ivy-question] N question(s), M answer(s) NOT recorded (the hook input names no
  session)`; it used to keep the row with `"session_id": null`. The journal's
  `progress{kind: question_answered}` pointer keeps its payload and is written only when the row
  was: a failed write no longer leaves a pointer to nothing. `(no log dir)` and `; session not
  stamped (…)` are gone from the hook's lines. The record is written whatever
  `IVY_OBSERVABILITY_ENABLED` says, is bounded at 5 MiB × 5 generations as before, and lasts as
  long as its Session folder. The `askuserquestion-log.jsonl` files already on disk are the
  Question history: nothing reads, moves or deletes them, and a session started from an older
  copy of the plugin keeps appending to them until it ends. A `question_answered` entry
  journalled before this change resolves there, by `record_id`. Glossary: the **Question
  record** entry in `CONTEXT.md` now says a session has one in each of its Session folders.
- **A session's transient side-state is kept in its Session folder, and nothing removes it
  sooner** (2026-10-07). What a session's hooks keep between runs for their own later reading (a
  gate's verdicts so far, the dispatch registry, the line-dedup marks, the activity flag, the
  plan-approved watermark) moves from `<tempdir>/claude-ivy/<session id>/` to the top level of
  the session's Session folder, beside its records, and lasts exactly as long as that folder.
  The session's own end no longer removes it, and another session's start no longer removes it
  after six idle hours: `reap_own`, `reap_foreign` and the slot attribute `survives_session_end`
  are gone, and so are the side-state clauses of the two `[ivy-cleanup]` lines. A resumed launch
  therefore reads back what the earlier launch left. Two slots describe a launch's servers and
  start afresh at each new launch, the indexing gate's denial count and the MCP health strikes:
  the startup wait clears them as soon as the payload names the session, and its
  `[ivy-indexing]` line then carries `; cleared the previous launch's denial count and MCP health
  strikes`, naming only what was there. `IVY_SIDE_STATE_ROOT` is no longer read;
  `IVY_OBSERVABILITY_DIR` redirects records and transients alike. `signals.log`, the opt-in log
  of activity signals, is a record now and rotates at 5 MiB with five generations. One corner
  is refused, for a transient alone: with no override and no workspace root, a temp directory
  that is the working directory keeps no transient, and the store says so. Until now that case
  was not refused, and the store wrote into `<cwd>/claude-ivy`. **Nothing already on disk is
  moved or deleted**: a session launched before this change keeps the old directory for as long
  as it lives, and one resumed after it starts without its earlier transients.
- **A specialist returns to the loop instead of queueing the next workflow** (2026-10-07).
  The five ops-skills and their references no longer tell a specialist to append a
  `pending_dispatch` and wait for the next turn. A specialist clears its flag, ends on its
  terminal-state line, `[ivy-<workflow>] {phase} {verdict}.`, and names what should run next
  in the `next_dispatch_hint` of its reply; the loop dispatches in the same turn. A refiner's
  fix request rides its reply (the file, the line, the concrete change) and the builder's
  targeted-fix entry reads it from the dispatch prompt, so the `phase_hint` vocabulary is
  gone from the skills. A Knowledge Gate no longer pauses for the knowledge-capture vote: it
  appends one `decision` row, a candidate learning, and the work goes on. `verify` no longer
  stands for a workflow (it is `refine`), the text saying G2 and G3 do not fire outside a
  build is removed with the duty to re-run them, and the reviewer reads the G5 verdict where
  it used to dispatch the gate. A passing verify writes phase `"4"`. The journaling
  contract's terminal gate (section 5) has three steps and the line's format (section 8)
  carries no next-action sentence; the six agent files, the maintainer skill, five more
  rules, the skills README and the methodology walkthrough say the same. The plan gate still
  writes `pending_dispatch` and the orchestrator still consumes it.
  `tests/test_ops_skill_terminal_state.py` holds the skills and these texts to it.
- **The session summary is kept current at each turn end** (2026-10-07). `record/turn-end.py`,
  the Stop hook, now rewrites `session-summary.md` in the session's observability directory at
  each turn end of a session that touched Ivy, with a workflow or without one, and the SessionEnd
  hook writes it a last time. Every SessionEnd hook shares one short budget, and a cancelled exit
  could cut the summary hook before it wrote, so a session could end with no summary. The write
  is reported as the last clause of the turn-end line: `recorded session summary (N workflow
  section(s)) to <file>`, `session summary NOT written to <file>`, or `session summary: nothing
  to report, not written`. With Ivy activity and no workflow that line now starts `[ivy-session]
  activity recorded; no orchestrator workflow — skipping journal append; …` when a file was
  written or a write failed, and stays `[ivy-noop]` only when nothing was written. At a turn end
  the build's three `git` calls share one 2.5 s deadline; a build that runs out leaves the
  earlier file in place, and the clause names the cause. In the file, a workflow that has not
  ended reads `outcome: still active`, where it read `still active at session end`. A turn end
  of a session that touched Ivy takes longer by the time of the build, about one second on a
  workspace with three journals. Glossary: **Session summary** in `CONTEXT.md`.
- **The session-start sweep removes Session folders by size, never by age** (2026-10-07). A
  Session folder (`.observability/sessions/<id>/`, or under `IVY_OBSERVABILITY_DIR`) is no longer
  removed seven days after its last write. `workspace/detect.py` removes whole folders of other
  sessions only while the folders of one workspace root together exceed the **folder cap**, the
  least recently written first, and stops once the total is at or under it. It never removes
  the calling session's folder, one written in the last 24 hours, or one the `by-start/` index
  does not list; all three still count toward the total. A removal is permanent: the folder's
  logs, records and answered questions go with it. With the default cap nothing is removed
  until a root holds 10 GB, so folders older than a week now stay.
  - **The cap is the plugin option `session_folders_cap_gb`**: a number from 1 to 1000, in decimal
    gigabytes (1 GB = 1,000,000,000 bytes), default 10, fractions allowed. Its variable is
    `IVY_SESSION_FOLDERS_CAP_GB`, which decides before the stored option when it is set. A
    positive number outside the range moves to the nearest bound; zero, a negative or a
    non-number is ignored and the next source decides. Each is a `WARN:` on the session-start
    line, at every start while it holds. No value turns the sweep off.
  - **Each removal leaves a row** in `removals.jsonl` beside the folders: `ts`, `session_id`,
    `bytes`, `question_rows`, `removed_by`, `newest_entry`, `cap_bytes` and `total_before`. The
    file rotates at 5 MiB with five generations and is written whatever the observability switch
    says. A row that cannot be written does not hold the removal back, and the line names the
    folder.
  - **The statusline's per-session directories follow their session's folder**, where they kept
    seven days of their own. One goes in the pass that removes its folder, or once it is a day
    old when the root stamped in its file holds no folder for its session; one with no stamp
    goes after a day. Clearing at session end is unchanged.
  - **The `by-start/` link is written whatever the observability switch says**, because the
    servers' logs go into the session's folder whatever it says, and a folder with no link is
    never removed.
  - **When the root the sweep reads is not the root the session's records land under**, no
    folder is sized or removed, and a `WARN:` names both roots if the read root holds a folder.
  - **The `[ivy-cleanup]` clause** reads `Session folders <total>, folder cap <cap>: swept N
    Session folder(s) (<size>), M statusline session dir(s); recorded N removal(s) to <path>`,
    with `still over the cap: …` while the root stays over it. A sweep that removes nothing
    under the cap still says nothing.
  - A session launched from an older copy of the plugin keeps the seven-day rule for as long as
    it runs that copy.

  Glossary: **Sweep**, **Folder cap** and **Removal record** in `CONTEXT.md`. Decision record:
  `docs/adr/0006-session-folders-go-by-size-never-by-age.md`.
- **Phases are written as "0" to "7"** (2026-10-06). A phase value is the number of the last
  phase a specialist finished, written as a string, and the word labels are retired (`init`,
  `scoped`, `blueprint-done`, `preflight-done`, `diagnose`, `framed` and the rest). Each
  documented write in the six ops-skills keeps its place and takes the number of the phase
  section it closes; the opening write is `"0"` for every specialist and for the orchestrator.
  The hook `record/g1-blueprint-done.py` records G1 as owed on an accepted `set` with
  `workflow="build"` and `phase="2"`, the builder's write at the end of its blueprint phase. It
  keyed on the label `blueprint-done` and never read the workflow; its file name and its
  `trigger` value are unchanged. A workflow that has just started sits at `"0"` and is shown as
  that workflow: the PROJECT.md renderer read a flag at `"0"` as `mode: idle` and its validator
  refused any other mode there, so such a workflow was never offered for resume. "Idle implies
  phase 0" still holds. Nothing rewrites a label already in a live flag or a journal row, and a
  session still holding the old skill text owes no G1 for a `blueprint-done` write. The engine
  is unchanged: it stores any non-empty string and refuses a phase given as a number.
  `tests/test_documented_tool_params.py` holds every documented phase write to the numerals.
  Glossary: **Phase** in `CONTEXT.md`.
- **A launch leaves one log, in its session's own directory** (2026-10-06).
  `scripts/start-ivy-server.sh` keeps the lines it logs before it knows its session and writes
  them as the first lines of that session's `ivy-<mode>-<ts>-<pid>.log`; it no longer leaves a
  file holding only those lines in `${IVY_LSP_LOG_DIR:-/tmp}`. A launch whose session does not
  resolve writes one file there and hands the engine its path as `IVY_LSP_LOG_FILE`, so the
  server writes that file and opens none of its own. An `IVY_LSP_LOG_FILE` set in the launcher's
  environment names that one file, and receives nothing when a session resolves. A launcher that
  exits before its log is open still writes what it logged, to the same file. **A session started
  outside any workspace keeps one directory**: its hooks already file their records in
  `<tempdir>/ivy-observability/sessions/<id>/`, and the launcher now puts the server's logs there
  and hands the engine that root as `IVY_OBSERVABILITY_DIR` unless one is set, so the directory
  the session started in gains no `.observability/`.
- `hook-dedup.json`, `mcp-health-state.json`, `plan-approved-watermark.json`,
  `indexing-deny-count` and `inferred-protocol.json` moved from `.observability/sessions/<sid>/`
  to the transient root `<tempdir>/claude-ivy/<sid>/`.
- `lib/hook_utils/session.py` no longer imports `ivy_lsp`; the workspace session file is read
  locally with the same hash rule.
- `lib/gate_tally.py::pending_gate` takes the tallies it is given rather than reading storage
  of its own; its caller passes the `GATE_TALLY` slot's contents.
- **A session no longer deletes its own active-workflow flag** (ticket 18).
  `cleanup/stale-workflow.py` unlinked any flag older than 2 h with no ownership check at all, and
  a `--resume` **reuses** the session id — so a session resuming its own work past the window had
  its own flag deleted by its own hook and cold-started instead of warm-resuming. The clear now
  requires the flag to be stale **and not this session's own**; an owned stale flag takes the defer
  path and says the expiry was declined. A foreign stale flag still expires at 2 h, so the
  anti-zombie property `journaling-internals.md` §10.5 protects is intact for every other session.
  Absence of the `session_id` stamp reads as *not ours*, never as a match — the field is absent,
  never stale, in the window between the MCP tool's write and the stamping hook.
- **`mcp/indexing-ready.py`'s signal 2 now grades the offline index instead of noticing it**
  (ticket 11 R4). It was `any(manifest.json exists)` — bare existence, which certified readiness
  from an empty manifest, one left by a build that never finished, or one describing a tree edited
  out from under it. It now fires only on `fresh` or `stale_minor`, and grades the active group's
  protocol rather than any protocol at all. **This is a behaviour change, not only a bug fix:**
  signal 2 sits on a deny path, so an index that has drifted past the 10 % threshold no longer
  satisfies it and falls through to the other signals and then to the deny/degrade logic. The
  previous behaviour was not more permissive — it allowed calls against an index describing a tree
  that no longer existed.
- **The `STALENESS_RULE` iron law is now computed, not just recited.** The law — *a tool result for
  `F` is stale if `F`, or any file in its include closure, changed after the result's timestamp* —
  shipped as prose only, so nothing ever evaluated it and the model was asked to police itself. Two
  verdicts now appear on the SessionStart card, both graded `fresh | stale_minor | stale_major |
  absent` at the engine's own 10% threshold so a hook and `ivy_index(action="status")` cannot disagree
  about the same tree:
  - **Index freshness**, from `.ivy-index/manifest.json` — 1.9 ms over bgp's 50 files, no `ivy_lsp`
    import (the one this hook removed cost 7.6 s of a 10 s timeout). It also counts `.ivy` files on
    disk the manifest has never seen, which the engine's own check misses because it iterates the
    manifest: **apt has 30 such files and reports `fresh` today**.
  - **Result freshness**, from a new engine-written **fingerprint ledger** at
    `.ivy-index/result_fingerprints.jsonl`. A change to the verified file itself is always
    `stale_major`, whatever the closure ratio says — its verdict was proved about bytes that no
    longer exist.

  The line is labelled `Last tool result (engine ledger)` because it answers a *different question*
  from `Last verify:` beside it: what the engine last ran, versus what the workflow recorded in
  PROJECT.md. They disagree routinely — a verify outside an active workflow is journalled nowhere,
  so bgp's PROJECT.md reads `NOT_RUN` while the ledger holds real results — and the card reports
  both with their sources named rather than composing one from the other.

  Each of the card's four lines is now guarded separately: apt's PROJECT.md carries `phase: 0` and
  raises a schema error, which under the previous single guard also suppressed the index line that
  had a genuine `stale_minor` to report.
- **`teardown` in the wire-probe harness** — paths snapshotted before a run and restored after it,
  bytes *and* `mtime`, in a `finally` so a timeout still restores. It is what lets a case exercise a
  real tool on a real tracked target without the probe becoming the reason the tree changed.
- **Injection visibility — a user can now see what the hooks put in front of the model.** The two
  hook output channels never met: `systemMessage` reaches the terminal and never the model,
  `additionalContext` reaches the model and never the user, so the model's own briefing was invisible
  to the person supervising it. Landed in `lib/hook_utils/io.py::emit_hook_output`, so all 54
  injecting call sites inherit it without changing one of them:
  - a **per-line size suffix** — `[ivy-laws] … -> model 1.6 KB`, or `-> model DROPPED (<Event>)`;
  - a **per-session ledger** at `.observability/sessions/<sid>/injections.jsonl`, one row per
    injection, carrying `emitted` and `delivers_to`;
  - a **`WARN`** when an injection will not reach its intended reader, with different text for "this
    plugin's allowlist dropped it" and "the runtime rejects this event outright";
  - a **full mirror** behind `user_config.injection_mirror` → `IVY_INJECTION_MIRROR` (default off —
    `record/skill-invocation.py` injects up to 8 KB and would flood the scrollback);
  - **`/panther-ivy-plugin:injections`**, which renders the ledger via `scripts/render-injections.py`.

  `delivers_to` is an enum (`parent` / `continuation-main` / `continuation-subagent` / `none`), not a
  boolean: `SubagentStop` delivers only to the *ended subagent*, so "the runtime could have delivered
  this" would be a false reassurance about reaching the orchestrator. The ledger and the suffix are
  unconditional (the ledger honours `IVY_OBSERVABILITY_ENABLED`); only the mirror is switched.

- **BREAKING — one scope name across the ivy-tools MCP surface.** Five tools renamed parameters, a
  hard cutover with no aliases:

  | Tool | Was | Now |
  |---|---|---|
  | `ivy_coverage` | `relative_path` + `test_file` | `relative_path` only |
  | `ivy_visualize` | `view`, `test_file`, `file_path` | `mode`, `relative_path`, `action_file` |
  | `ivy_quality` | `file_path` | `relative_path` |
  | `ivy_extract_requirements` | `output` | `mode` (now a `Literal`) |
  | `ivy_workspace` | `target` | `group` **or** `relative_path` |

  `ivy_compile`'s `target` is unrelated and unchanged. `ivy_coverage.relative_path` is a superset of
  the two parameters it replaces: a directory scopes by prefix, a known test entry point scopes to
  its transitive include closure, anything else scopes to that one file. The old pair was documented
  as "`test_file` wins when both are set", which was true for only two of the four modes — `gaps`
  dropped `relative_path` and `diff` dropped `test_file`, both silently. `ivy_workspace` splits
  rather than merges because a `.endswith(".ivy")` sniff was deciding which of two meanings `target`
  had; passing both new parameters is now an explicit error.

  **The new ivy-lsp refuses an old name** and lists the right ones. An older ivy-lsp drops it
  silently and falls back to the default: asking `ivy_visualize` for the state machine under the
  retired `view` keyword then returns the *dependencies* view. Update call sites.
  `tests/test_documented_tool_params.py` finds them inside this plugin.
- **Workflow state model refactored (cluster 1 of the 2026-04-23 workflow audit follow-ups).** The `active-workflow` YAML schema drops `invocation_depth` and `caller`, reducing to three fields: `workflow`, `phase`, `started`. Workflow composition now rides on a new `pending_dispatch` journal event: a workflow that needs another workflow to run next appends `pending_dispatch(target_workflow=<next>, reason=<why>)` and clears its own flag; navigate's Phase 1 Step 2c consumes the event (same-turn when the harness routes in-line, next-turn otherwise), writes a paired `workflow_resumed` idempotency marker, and dispatches the target. `track-workflow-skill.py` simplifies to a single-branch overwrite pattern (same-workflow re-entry remains a no-op to preserve `started`). `WorkflowContext` drops the same fields; legacy `invocation_depth`/`caller` keys in older YAML are surfaced once as unknown-field WARNs and then ignored.
- Every workflow's "On Completion" prose is a single action: append an optional `pending_dispatch`, then clear the active-workflow flag. No more decrement/restore branches. Rule #37 ("every workflow returns to navigate on completion") is canonical and unqualified.
- `reflection-patterns` Pattern A (Reflection Gate) fires unconditionally. The "Skip check if `invocation_depth > 0`" step is removed — every workflow is a top-level frame from the state machine's perspective, so there is no sub-workflow to skip for.
- Triage gains a mode-based invocation split: `args="preflight"` runs Phase 1 read-only as a caller-inline health check (no state writes, no dispatch); `args="full-health-check"` runs the 9-step deep runbook; direct invocation runs the full Phase 1–3 cycle interactively. Navigate, verify, build, and review's preflight steps call `Skill(skill="panther-ivy-plugin:workflow-triage", args="preflight")` with no caller/depth bookkeeping.

  > **Names in the entries above are pre-rename and no longer resolve.** They are left as written because they describe what those changes did at the time, but do not copy a call site out of them: the mode-first rename that followed made `workflow-triage` → `triage-ops`, `verify` → `refine-ops` (split with `experiment-ops`), `build` → `scaffold-ops`, `review` → `review-ops`, and folded `navigate` into the `ivy` orchestrator. `reflection-patterns` no longer exists at all — the Reflection Gate is inlined into the ops-skills that use it. `track-workflow-skill.py` was removed (see the `.backup/2026-04-28/` line below), but its behaviour was later re-introduced as `hooks/scripts/record/skill-invocation.py`, so read that file rather than assuming the capability went with the name. Current names: `skills/README.md`.
- The tool catalog says that a protocol's folder that is a link is searched for requirement manifests.
- The tool catalog says what `ivy_coverage`, `ivy_manifest`, `ivy_readback` and `ivy_visualize` answer when a folder
  cannot be searched for requirement manifests or is left out of the search, and that a repeat call sees a change of
  permissions.
- The tool catalog, the error reference and the refine procedure say that an experiment may still run after its engine
  ended.
- The tool catalog lists two more reasons why the output of a run was not kept: the run ended before any of its output
  arrived, or the call ended before it had a whole output.
- The tool catalog says what a fan-out answers when Ivy dies or exits while the public-action probe builds one
  isolate: only that isolate is affected, and a probe that Ivy died in is not cached.
- Triage makes the request that starts a dead language server again itself. Its texts agree that Claude Code starts an
  exited MCP server at the next ivy-tools call of a headless session, and that this needs no yes from the user. The
  manual steps look for `uvx` only when the launcher uses it.
- The commit guard prints one line before a run when neither `timeout` nor `gtimeout` is there: the test that needs
  one fails without naming the cause. The README says how to finish a refused `git rebase --apply` and which git
  versions report an alias of the branch.
- Every hook, and every other place where the plugin runs its own Python, starts through `scripts/start-python.sh`. It
  asks `uv` for a Python 3.11 with PyYAML and `pyflakes`, so the `python3` on your `PATH` no longer matters. Install
  Python once with `uv python install 3.11`: the script never downloads it. Without it no hook runs, and the start of
  the session, or the next prompt of an open one, says so with the command to run. Restart every open session after
  the update; until then it keeps its old hook commands, which still work.
- When PyYAML lacks its C parser, the journal's error names the PyYAML it loaded and `uv cache clean pyyaml` as the
  fix.

### Removed
- The refiner's section on edits outside the workspace, because it cannot edit, and the background compile and verify
  sections, because no specialist can start an agent.
- `outcome_contract.py`, the byte copy of the engine's outcome contract, follows it: `next_action` and two
  branches no caller reached are gone. No hook read them.
- The tool catalog no longer gives a "next action" token beside 14 outcomes: no reply carries one.
- Three constants nothing used (`NON_VERDICT_OUTCOMES`, `_REGISTRATION_S`, `EXIT_UNCAUGHT`) are gone.
- The return-shape hook no longer has a branch for a tally of more than three critics; no return can store one.
- The ruff hook's text no longer repeats its 15 s registration: it points at the `timeout` in `hooks.json`.
- **SessionStart no longer writes the unread `workspace` statusline section**, and the Workspace-wide home goes: shared
  sections follow the selected group. A cache directory now appears when a workflow is recorded, or a test file by a
  session with no id. Three rare bars change. With no `default/` file, a session with no id, or whose own status file
  cannot be created, reads `[ivy: initializing]`. A bar that reads an unreadable `default/` file keeps
  `[ivy: cache error]` until the next write to that file, because a session start no longer always writes one.
- `NOT_RUN` is no longer a journal `verify_result` status, and is no longer read as `INCOMPLETE`.
- PROJECT.md treats a `NOT_RUN` row as an unknown status: it warns and shows no timestamp or isolate.
- A `FAIL` row with no reason no longer opens a counterexample in PROJECT.md.
- **`.lsp.json` no longer sets `IVY_MCP_PORT`** (2026-10-25). The engine dropped the variable and
  its `--mcp-port` flag: a Language Server's sidecar binds a port the operating system picks, and
  the hooks already read that port from the slot files. The tool catalog's `ivy_compile`
  concurrency row now says a sidecar's MCP client connects to the port the slot file names.
- **No ivy-tools tool takes `scope` any more** (2026-10-24). The engine retired `scope=` on
  `ivy_coverage`, `ivy_verify`, `ivy_compile`, `ivy_diagnostics` and `ivy_analysis`: it resolved a
  test's name to the first loaded protocol's test of that name, so a quic test's name reached apt's
  mirror. A test is named by its path in `relative_path`. The hook table
  (`lib/hook_utils/tool_params.py`) and the documented-parameters snapshot drop it, so a call that
  still passes `scope` now gets the `[ivy-params]` warning. The tool catalog drops it from the five
  parameter rows and from its scoping notes, and its `_context` paragraph no longer lists
  `ivy_role` or `tests_role`, which no result carries now. G4's critic prompt no longer lists
  `scope, scope_role` in `ivy_verify`'s return, and four PostToolUse fixtures drop their
  `"scope": ""` input key.
- **The side-state store no longer warns about a row's size** (2026-10-21).
  `append_record` used to push `[ivy-side-state] <slot>: row exceeds 1 KB; O_APPEND atomicity is
  not guaranteed` for any row over 1 KB, and it rode most failed `Bash` calls and every ivy-tools
  result, because the observer's own caps sit above that bound. The row is still appended whole by
  one unlocked write in append mode, with the lock taken for rotation alone; the comment beside the
  append now says what was measured of concurrent appends, in place of an atomicity promise for
  rows under 1 KB. Those runs' outcome end rows no longer carry `warnings: 1`, so the warned column
  of `/panther-ivy-plugin:hook-outcomes` no longer counts them. The probe case
  `hook-outcomes-warning-count` now triggers its warning with an `IVY_SESSION_FOLDERS_CAP_GB` that
  is not a number, at session start.
- **The hook library's three uncalled workflow-state writers are gone** (2026-10-21).
  `lib/workflow_state` no longer has `set_active_workflow`, `update_workflow_phase` or
  `set_scaffold_state`: the engine's `ivy_workflow_state` (`set`, `set_build`) writes the
  active-workflow flag and `build-state.yaml`, and nothing outside the tests called the hook
  copies. The hooks still read both files, and stamp and clear the flag. A test that needs a flag
  seeds it through `tests/_active_workflow.py`, in the shape the engine's `set` writes.
- **A workflow run with no summary template is left out of the Session summary, and a warning
  says so** (2026-10-20). `render/summary/build.py` no longer renders such a run under a generic
  `## <workflow> (<home>)` heading with its outcome: the run gets no section and is not counted,
  and a `WARN:` on the turn-end and SessionEnd lines names the workflow, its home and the template
  path it looked for, once per workflow and home. Only a workflow name outside the six known ones,
  or a plugin root without `styles/summaries/<workflow>.md`, reaches it. `_FALLBACK_RUN_TEMPLATE`
  is gone.
- **An old `session_end` journal row is read as written** (2026-10-20). The hooks' read doors
  (`get_journal_entries`, the `skip_if` precondition of `append_journal_event`, and the gate
  tally's dispatch binding) and the engine's `ivy_workflow_state(action="get_journal")` no longer
  report a row written under the turn-end row's old name, `session_end`, as `turn_end`; it comes
  back exactly as written, as a row of a retired type always has. Only rows written before
  2026-09-21 carry the old name, and no reader picks them out by type: the turn-end hook matches
  its own session's rows. `alias_legacy_entry` and the engine's `_alias_legacy_entry` are gone.
- **The observer's skip list and its two environment variables** (2026-10-13).
  `observability/observe.py` no longer reads `IVY_OBSERVABILITY_SKIP_TOOLS` or
  `IVY_OBSERVABILITY_ALL_TOOLS`. Its default list (Read, Grep, Glob, LS) never fired: the hook's
  PreToolUse and PostToolUse registrations never deliver those tools, and its PostToolUseFailure
  branch never consulted the list. Nothing in the plugin set either variable, and the event log's
  rows do not change.
- **PROJECT.md's `deferred_layers`, `progress{kind: defer_layer}` and `gate_dispatched.layer`**
  (2026-10-12). A build's blueprint is work tickets, and a deferred layer is a work ticket marked
  deferred, so PROJECT.md lists none: `PROJECT_MD_KEYS` has nine keys, and
  `scripts/render-project-md.py` no longer reads `progress{kind: defer_layer}`, which nothing wrote.
  A PROJECT.md rendered before still carries the key, and its loader refuses it until the renderer
  writes the file again, at the protocol's next workflow `set` or `clear` or by running the script.
  The G2 hook no longer resolves a layer from `build-state.yaml: layers`: its `gate_dispatched` row
  carries no `layer`, which leaves both journal registries (a writer that still sends it is warned
  and its row written), and its directive has no `Layer:` line. The `build-state-layer` wire-probe
  case now checks the g2 row's methodology, and that no row names the layer beside a `layers` block
  written before.
- **The server launcher's `IVY_LSP_WORKSPACE` export** (2026-10-11). `start-ivy-server.sh` hands
  its server the detected root as `IVY_WORKSPACE_ROOT` alone; no engine has read the old name since
  the engine's workspace root took one name. A server already running keeps the variable it
  inherited until its next start, which is harmless because nothing reads it.
- **The parameter card's hint for a retired parameter name** (2026-10-08). An ivy-tools call that
  carries `target` or `protocol` on `ivy_workspace`, `target` on `ivy_verify`, or `payload` on
  `ivy_workflow_state` still gets the `[ivy-params]` card, which names the dropped key and lists
  the declared parameters; it no longer adds a `<key>= -> use <declared>` line for these four. The
  table behind it goes from `lib/hook_utils/tool_params.py`. A near-miss by spelling still gets
  its suggestion, and the hook still warns and never denies.
- **SessionEnd no longer removes a session's statusline files** (2026-10-08). They are kept with
  the Session folder, like the session's side-state, and `cleanup/ivy-lsp.py`'s line no longer
  carries `N statusline overlay dir(s) removed` or `; statusline session file removed`.
  `statusline_cache.clear_session_overlays` and `clear_session_file` are gone. A new launch still
  clears the session file's server sections at the startup wait's first look.
- **`PANTHER_IVY_STATUSLINE_SESSION_PATH` and `PANTHER_IVY_STATUSLINE_OVERLAY_PATH`** (2026-10-08).
  A test redirects `IVY_OBSERVABILITY_DIR` instead; `PANTHER_IVY_STATUSLINE_CACHE_ROOT` and
  `PANTHER_IVY_STATUSLINE_CACHE_PATH` stay for the group files.
- **The cold-start "Which mode?" menu** (2026-10-07). The loop classifies a request from what the
  user typed, so a menu of three modes asked for what it already decides. The cold form of the
  block says how to begin.
- **The `-latest.log` links** (2026-10-06). The launcher no longer writes `ivy-lsp-latest.log`,
  `ivy-lsp-lsp-latest.log` or `ivy-mcp-latest.log`, and `cleanup/stale-pids.py` no longer unlinks
  them; `IVY_LSP_LOG_PATH` and `IVY_MCP_LOG_PATH`, which moved the swept paths, are read by
  nothing. A link named whichever server started last on the machine, so it could be another
  session's; a session's logs are found in its own directory. A link already on disk is left
  alone, and a session running an older copy of the plugin keeps writing them until it ends.
- `_session_activity_path`, `_hook_dedup_cache_path`, `get_mcp_health_state_path`,
  `read/write_mcp_health_state`, `get_plan_approved_watermark_path`, `resolve_sessions_dir`,
  `gate_tally`'s storage functions (`open_gate`, `record_verdict`, `read_tally`, `clear_gate`),
  `log_event._maybe_rotate`, `_retire_legacy_deny_counter`.

### Fixed
- **A server that is down no longer keeps the agent that repairs it from starting.** A request in your own words waits
  for its classification row, which only the `ivy-tools` server writes. While this session certainly has no such server
  running, an edit of a `.ivy` file and the start of an agent are now allowed; the hold is back with the server, and it
  stands wherever the state cannot be told. A dead server whose process number went to another program holds nothing.
  The refusal also names `/ivy triage`, which needs no row.
- **A system without `shasum` gets its server.** The launcher takes `sha256sum` instead, and without either it starts
  the server and says in its log what is missing. The status bar takes `sha1sum`. A `shasum` that is there but does not
  run, as one without its Perl, counts as missing.
- **A hook that only reads git no longer takes the index lock**, so your own `git add` or `git commit` beside it does not
  fail on `index.lock`. The session summary asks `git status` for changed files, because `git diff` writes the index.
  Like the other hooks, it no longer follows a `GIT_DIR` or `GIT_WORK_TREE` of your shell; your git configuration, also
  one named by `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_COUNT` or `git -c`, applies to every hook, and so does
  `GIT_DISCOVERY_ACROSS_FILESYSTEM`.
- **A changed file whose name is not UTF-8 no longer stops a hook.** The summary shows such a name with its bytes
  spelled out.
- A specialist is told the whole path of the journaling contract. It was given `${CLAUDE_PLUGIN_ROOT}`, which nobody
  fills in inside a hook's text.
- `/injections` and `/hook-outcomes` read a session id given as their first argument. They read `$1`, which is the
  second one.
- The user guide says that whole prompts are saved during a workflow, where they and the other records lie, and what
  the event log keeps.
- The commands `/set-workspace` and `/clear-workspace`, the README files, the user guide and the tool catalog say what
  a workspace scope does: replies name its group, include-name collisions are ranked by it and `ivy_rfc` shows its
  model. They said that verification, diagnostics and coverage always follow it; an answer covers the scope alone only
  while a Language Server that started with the same scope gives it. The README also said that edits outside the scope
  are blocked; they draw a warning.
- The session-start card and the edit hook say what a workspace does to an edit: one outside it draws a warning and is
  not blocked. They spoke of restricting edits and of edit isolation.
- **A resumed critic's answer fills its own unreadable vote, also while its round is open.** A gate critic that gave
  an unreadable reply, or whose call failed, and is resumed with `SendMessage` now replaces its own `UNREADABLE` vote
  when it stops. Until now such an answer was counted only in a closed round, and only when the message waited for
  it, so a gate could read SOUND over that critic's UNSOUND. A message to a critic of an open round that has stopped
  without a readable verdict says to wait for its answer before the gate is acted on.
- **A prompt of yours no longer throws away a round of critics that still run.** The round stays open while one of
  its background or resumed critics has not been seen to stop, and one line says so: `[ivy-gate] <G> fan-out kept
  (<k> of 3 returned): ...`. It ends at a prompt that finds no dispatch, resumption or vote of it in the last ten
  minutes.
- The session-start line for a `uv` that cannot make the hooks' environment says that its command only shows uv's
  error, that a new session helps once that error is gone, and that the session must start from a shell without the
  variable if a variable of your shell is the cause. It told you to run the command and start a new session, which
  gave the same line again. The user guide says so too.
- `/hook-outcomes` no longer fails on a row whose time is not text.
- A hook whose file is gone, or a `start-python.sh` that an update has half written, no longer ends with exit code 2,
  which refuses a prompt or a tool call.
- `start-python.sh` asks uv once, not twice, when uv finds no Python 3.11, and reads the cause from that answer.
- `start-python.sh` says that uv did not answer only when uv is still running. A child of a uv wrapper that keeps
  writing to the error output no longer holds up the start of a hook.
- The MCP servers and the language server start with `bash -p`, so a `BASH_ENV` file that prints no longer writes into
  their protocol stream. A `PATH` that is set only in such a file no longer reaches the servers.
- No empty log stays after a launch on a full disk. The hooks that wait for a server took one for a server that was
  starting.
- The Serena launcher sends all that `uv sync` prints to its log. Some of it went to the server's protocol stream.
- A very long reason for a failed engine snapshot no longer stops the server from starting. The server gets its first
  500 bytes, and the launch log has the whole text.
- A gate critic that Claude Code runs in the background is counted when it stops, from its text or its hand-back. Its
  Agent call returns as it starts; that launch was tallied UNREADABLE, so three launches closed the gate as ABSTAIN
  before any critic had answered. A launch is now no vote and no violation, and one that the hook cannot keep is told
  to the orchestrator. The line of a launch names the dispatch whose `gate_verdict` is to be read, so an earlier
  round's verdict in the same journal is not taken for this one's.
- A `[Cross-session delivery notice]` (a message to another session was held, denied or dropped) is no longer taken
  for a request of the user: it owes no classification row and discards no open gate fan-out.
- The commit guard's refusal shows a command that installs the pins of the content under test when the main checkout
  has other ones, and shows a fault that the environment's Python writes beside its answer. A test run whose JUnit
  report cannot be read, or holds no test, no longer passes it.
- The session-start answer names a command that helps when a uv setting forbids uv's own Python 3.11 (`export
  UV_PYTHON_PREFERENCE=system`), and when `no-cache` in `uv.toml` makes an older uv delete the hooks' environment (`uv
  self update`, or take the line out). In the second case the hooks failed before without that answer. A `uv.toml` of
  your own project is no longer named as the cause, and the answer comes in time even when uv hangs.
- The plugin's commands that read a record, such as `/hook-outcomes` and `/injections`, give their answer whatever
  your shell settings are: a file named by `BASH_ENV` or an exported `SHELLOPTS` could print into it or leave it
  empty. Hooks also run when `SHELLOPTS` is exported and `uv` is a bash script.
- A fan-out that starts while an abandoned one of its gate is still open, its critics numbered and sent as 1, 2, 3,
  begins from an empty tally, and a critic of the older round that returns late is not counted. A critic's vote counts
  once. Two old votes and a new one could close a gate as SOUND that two of three new critics had judged UNSOUND. The
  line of the dispatch says which open round was dropped.
- A notice that Claude Code delivers as a prompt (a background task's result, an agent's message, another session's
  idle notice) no longer discards a gate's tally that is short of three. A prompt of the user still discards one of
  which nothing runs any more, with its `[ivy-gate] ... fan-out abandoned` line.
- When the store refuses a critic's vote, the line says so instead of naming another reason.
- An idle notice that says the session exited, holds no subscription, or that the subscription expired, and one whose
  quoted report holds a line break, no longer counts as a request that owes a classification row.
- A full disk no longer ends the launch of a server, and what the disk refused no longer reaches the server's standard
  output, also when standard error is on that disk or the launcher ends early. The Serena launcher also goes on when
  its log or its Session folder cannot be made. The log then goes to `IVY_LSP_LOG_DIR` or the temporary folder, else
  nowhere, and one line on standard error names the place.
- The launcher of a disabled Serena exits 0 also when its standard error is closed or cannot be written.
- A failed Python call or engine export with a very long error output no longer uses up the time Claude Code waits for
  a server.
- An empty PID file that a launcher left behind goes at a session's start once it is five minutes old.
- The toolkit's timing reference gives the engine's time budgets: 900 s for `ivy_verify` and 360 s for `ivy_iut_test`,
  where it read 600 s and 180 s, and rows for `ivy_search` and `ivy_readback`. A test holds the table to the engine's.
- A launcher that clears old PID files passes over an empty one. It took it for the file of a dead process, so a
  server that started at the same moment could lose its PID file.
- The prompts of the two triage critics say that a server which took its session id from the shared hint file logs in
  the folder of the last session to start in the workspace, which may not be its own session's.
- The journaling contract names every word a terminal-state line may carry: `INCOMPLETE`, `ERROR` and `VACUOUS` too.
- The toolkit's error reference names an unreachable MCP server's PID file and log, and the port files of the Language
  Servers' sidecars, as the launcher and the engine write them, and says to delete none of them.
- 45 wire-probe cases open the message that calls an ivy-tools tool or writes an .ivy file with the orchestrator's
  typed name, so the entry hook no longer denies the call that the case is about. Three cases get their .ivy file from
  the harness and no longer from a seed session. A test plays each such case through the hooks.
- The two triage critics look for a server's log and PID file in its Session folder, where the servers write them, and
  no longer under /tmp. They also know the two launches that write no PID file. The evidence of the descriptions
  surface cites sections instead of line numbers that had moved.
- refine says what to do when a verify gives no pass and no failure. A run that did not finish or could not run is
  tried once more when that can help, and otherwise stops Phase 4 without a diagnosis, an attempt or a G4 review; a
  failed check that a cut run already lists is named. A VACUOUS run finished and proved nothing: it is no pass, and G4
  is owed on it.
- A journal rotation that wrote its archive and could not write the journal no longer archives the same rows again on
  a later day. The next rotation leaves out the rows that its own archive or the newest earlier one holds, and writes
  no archive when none is left. An earlier archive that cannot be read is passed over with a warning.
- A journal row that cannot be read no longer stops a hook. A row that is no mapping, or whose payload is text or a
  list, made the prompt's overlay, `PROJECT.md`, the G0b gate and a critic's dispatch by id fail, and a G0 dispatch
  lose its plan file; a null payload stopped `PROJECT.md` too. The hooks and scripts that read the journal now take
  their rows through `schema.readable_rows`, which passes over such a row without a warning and reads a null payload
  as an empty one. Appends, stamps, rotations and a citation keep the row as it is.
- An empty newest row of a type no longer hides the good row before it. `PROJECT.md`'s verdict and run of an
  implementation, the plan of G0 and G0b, and the outcome in the session summary pass over a row whose payload is
  empty or null.
- A journal rotation takes an empty `event_id` as none, and compares such a row whole. It was taken for any archived
  row with an empty id, and was then lost.
- Six wire-probe cases that dispatch a gate critic or a specialist open with the typed `/panther-ivy-plugin:ivy`, so
  no entry hook refuses the dispatch. The probe README says why, and that a scripted session's agents never call
  `SubagentHandback`.
- A critic's late reply writes a determination that names its Claude Code version. The row of the call that resumed
  the critic is written only when its hooks have ended, so the version now comes from the newest earlier row of the
  same transcript, and the gate's records wait for no row. Any AI stamp whose own row is missing takes it this way.
- The experiment style and the experimenter name the result file that PANTHER writes,
  `analysis/ivy_tester_results.json`. They named `test-results.yaml` and `test_results.yaml`, which no run leaves.
- Pattern `#500` also covers a verdict that does not fit the trace: the trace never exercises the behaviour under
  test, or it shows a violation or a crash that the verdict misses.
- The rules say what a trace review decides: SOUND when the logs bear out the verdict that the run reported, UNSOUND
  when they do not. A run that found a violation, or that tested nothing, can be SOUND too.
- Triage asks whether `/mcp` has reconnected the ivy-tools server, and goes on when you say so. It used to wait for an
  answer that could not reach it.
- Triage never kills a server or removes its files: its text allowed both in one place and forbade them in another.
  When the tools do not come back, it proposes a fresh Claude Code session.
- The first build of a new protocol makes its folder first, in place of a stop at a refused call.
- Triage reads the age of a server log on Linux as well as on macOS.
- Two test files put the hook library back as they found it. They left a second copy of the warning list behind, and a
  test of a warning in `tests/test_workflow_state.py` could go red with the order of the tests.
- A withdrawal that reopens a question ticket no longer moves a null `claim` into the ticket's history. A null claim
  counts as absent, as it does for the engine; anything else under `claim` is kept in the history as before.
- A session that resumes its own fresh workflow is no longer told that it is past the 2h window.
- A workflow file that nests too deep to be written back is a warning when the session is stamped onto it.
- A journal rotation tried again on the same day after a failed write archives only the rows its archive lacks.
- **A journal row that cannot be read no longer costs the turn end.** The session summary passes over a row that is
  not a mapping, or whose payload is neither empty nor a mapping. The functions that build the knowledge batch pass
  over a row that is not a mapping or whose payload is not one, a missing or null payload among them.
- **The optimize probe does not launch beside a workflow it could not see.** It refuses a `protocol-testing` root that
  it may not list, and another session's workflow in the plugin home. After the run it keeps a workflow that another
  session set and stamped meanwhile.
- **A builder that an owed gate stops is told to name every file of its change.** The gate's text and the refusal of
  its clear named one file. The refusal's line to the user now ends `after an owed gate stopped it (G2 owed on <file>,
  <file>)`.
- **A verdict closes its gate only on the file it judged.** One vote on a model file used to settle every earlier edit
  of any other file, so a layer could pass that no critic had read. The same holds for a hold and your answer to it,
  and for a refusal, which now names each file. A verdict that names no dispatch settles one file: the one its gate
  was last asked about before it. An absolute and a relative path of one file count as one file.
- **Every finished test run gets its own trace review.** A run that did not finish is skipped once a later run of the
  same test on the same implementation finished.
- **A GAP ticket whose citations have the wrong shape no longer hides the other GAP tickets of its home.** It crashed
  the dispatch hook. Now a warning names its file as an unreadable one, and the other tickets still refuse their gate.
  `scripts/owed-gates.py` names the file too, prints its lists and exits 0.
- **The G5 trace prompt names the verdicts that a run can have.** It listed `VIOLATION_FOUND`, which PANTHER never
  writes, and left out `NON_COMPLIANT`, `TESTER_CRASH`, `IUT_CRASH` and `INCONCLUSIVE`. It now has a case for each. An
  `INCONCLUSIVE` run gets `SOUND` when the streams confirm it and `UNSOUND` when they show a violation or a crash;
  `ABSTAIN` stays the vote of a critic that cannot decide. After a failed compile two streams are enough. Tests hold
  the list and the cases to the plugin's own set of IUT verdicts.
- **A state folder that cannot be written no longer stops a hook that appends to the journal.** The append warns with
  the journal's path and the reason, and the hook goes on. The session-start sweep reaches the later homes, and a turn
  end still writes the summary. A rotation there ends with a warning too. The hook after a `set` says what became of
  this session's flags in other homes also when it cannot write its own stamp. The hook that stamps records and rows
  says which it could not stamp. The optimize probe does not launch beside a protocol folder it may not search.
- **A gate whose `gate_dispatched` row could not be written is no longer said to be in the journal.** G0b, G2, G3, G4
  and G5 say `gate_dispatched append REJECTED` on their line. Their directive tells the model that no later turn finds
  the gate by itself and that the final reply must name it.
- **A damaged journal row no longer stops the G6 count.** A `summary`, `text`, `pattern`, `patterns` or `key` of
  another type is offered as text, and a captured id of another type is passed over.
- **A ticket's `close` counts only when it is a mapping.** A claimed ticket whose close is null or text is still held.
  A GAP ticket with text in that place blocks its gate again, and one with an empty mapping no longer does. A question
  with a null close is open: a late critic reply counts for it, and the hooks can close it. They refuse to close one
  that holds another value there, and they keep that value.
- The record stamp and the caller check call a ticket or determination behind a link that leads nowhere unreadable,
  not missing. The caller check says so too when the home's state folder is such a link.
- A state folder that may be written but not listed no longer turns a write that was done into a failed one. The
  warning for a broken journal moved aside no longer says that a fresh journal was started.
- **Rows recorded while G6 votes are put to a vote.** The next batch started at the time of the vote, so a learning
  recorded between the end of the voted batch and the vote was offered in none. It now starts where that batch ended,
  read from the record the verdict names; a verdict that names none keeps the old rule. The skill asks for the
  record's `event_id` in each G6 critic's description and in a verdict written by hand. A malformed reply of G6's own
  critic is no candidate.
- **A damaged or closed state folder stops fewer hooks.** A journal nested too deep to be written back is moved aside
  as one with broken YAML is; when only the new row is too deep, the journal stays. A rotation with a half too deep to
  be written, or an archive folder that is a link to nothing, is skipped and leaves both files as they are. A clear
  that cannot write the journal warns. A start time without an offset is read as UTC. A damaged line of
  `questions.jsonl` hides no other row. The hooks' record writer calls a ticket or determination behind a link that
  leads nowhere unreadable, not missing.
- **A workflow is called expired or superseded only when its flag is gone.** The session-start sweep and the `set`
  hook said so even when the flag could not be removed. They now say that it still stands, and when its end was not
  written.
- **The probes refuse a file they cannot read instead of ending in an error.** The optimize probe does not launch
  beside a closed state folder or a journal it may not read. The wire probe counts YAML that cannot be built as a
  failed check.
- **A specialist's whole JSON object is the one read.** An object inside it is no longer taken in its place, so a
  report wrapped in another object is now a violation. A brace inside a text of the report no longer hides it. A
  report nested too deep for the parser, or whose `gate_status` is a list, is recorded as a violation instead of
  ending the hook. Many fences that are never closed no longer slow the read down, and the fence that closes a code
  block no longer makes the object after it a fenced one. An object in a ```json fence still wins over a bare one, and
  the last bare object over an earlier one.
- **A gate closed again by a late critic reply counts as one round.** The next G6 batch starts at the first verdict of
  that vote, so a learning recorded before the reply is still offered. An unsound vote is one candidate learning, and
  the Session summary lists the vote once, with its last verdict. A late reply about an older plan no longer keeps G0b
  silent for a newer one. The rules say that resuming a critic is no retry and that a superseding ABSTAIN is no new
  cycle.
- A time limit that ends a side-state write no longer leaves a temporary file beside the slot.
- **A late reply to an earlier effort's G1 no longer lets a builder pass G1.** The reply closes the old vote again in
  a new journal row. The builder's claim check took that row for a vote on the new effort and let its first work claim
  through. It now counts such a row only when the effort already has a vote of its own.
- **A state file that YAML cannot build is unreadable, as one with broken YAML is.** A tag with a value it cannot take
  (`!!bool x`, an empty `!!int`), a number too large for a float and very deep nesting raised out of the hooks'
  readers of the workflow file, tickets, records, the journal and `build-state.yaml`. They now share one list of
  errors, and the messages name the kind. An append moves such a journal aside; a deeply nested one is read, but
  nothing can be appended to it. An audit probe is refused, not ended in an error, while such a workflow file stands.
- **A workflow file or folder that cannot be read no longer stops a hook.** A file that is not UTF-8 or holds a date
  that does not exist, and a `.panther-ivy` folder that may not be searched, ended the dispatch hook and most others
  that read the file in an error. They now find no active workflow, and the session card says what is wrong.
  PROJECT.md is still written. The question recorder opens no ticket when it cannot list the tickets folder, names a
  ticket file it cannot read when it finds no match, and goes on after a refused write. A clear that cannot delete the
  flag warns.
- `optimize audit` and `optimize splice --stage branch` end an unusable `audit_rows.json` with one line that names the
  file and what is wrong, and exit 1; a malformed or empty one ended in a traceback. The splice still stops before it
  touches git. A link that leads nowhere is such a file; the splice used to go on without the row list. A row's `id`
  must be a string. `optimize label --stage select` ends the same way.
- `optimize surface-lint` refuses every `audit_rows.json` that the audit refuses, an empty row list and a link that
  leads nowhere among them; the splice and the audit stop on such a file. A surface with no such file still lints
  clean.
- **A journal behind a link that leads nowhere, or in a state folder that may not be searched, is an unreadable one.**
  The link used to read as no journal, and the folder raised out of the readers. Now each hook that reads such a link
  says what it says for broken YAML, and the search for a critic's dispatch names the home. An append moves the link
  aside to a `.corrupt-<stamp>` name; in such a folder an append warns and writes nothing. `scripts/owed-gates.py`
  prints `no answer: <why>` and exits 1 for such a link, where it exited 0.
- **A withdrawal says what it could not read.** It names each ticket file it could not read, and each one citing the
  determination whose id or history has a wrong shape. It cannot reopen those, so it opens a new question unless
  another ticket was reopened. When the tickets folder cannot be listed it is refused before anything is written.
  Before, such a folder and most wrong shapes raised an error once the withdrawal was written, and the question was
  not asked again; a ticket with another ticket's id was written over that ticket's file.
- The builder's clear check names each ticket file it could not find or read. The clear passes or is denied as before.
- **A side-state file whose bytes are no text no longer crashes a hook.** It reads as corrupt, so as absent, with a
  warning, as a file that does not parse already did.
- **An empty `{}` in a specialist's report no longer hides its JSON object.** The stop check took the last bare object
  that parsed, so a quoted Ivy stub such as `= {}` after the report's own object read as five missing keys. The check
  also pairs braces in one pass: 20 KB of open braces took seconds to read and now takes about a millisecond.
- `optimize splice` no longer passes its audit clause on partial audits. It compares every row of the surface's
  `audit_rows.json`, needs at least one compared row, and names apart the rows not scored by both audits and those
  that no marker settled. Before, only regressions counted. A row off the list counts only when both audits scored it.
  `optimize audit --rows N` says that its audit is partial and still exits 0.
- An audit in a run folder that is used again renames the candidate's earlier `score.json` files to
  `score.earlier-N.json` before its first row and prints how many, so no older score is read as its own. The other
  candidate's stay. `optimize report` no longer says that the audits were not run: it says they were not compared.
- **A journal or ticket file that is not UTF-8, or holds a date that does not exist, is handled as broken YAML is.**
  It used to raise out of the readers. Now the hooks say that the journal is unreadable, and an append moves it aside
  to a `.corrupt-<stamp>` file and starts a fresh one. The builder's claim check, the holder check of a ticket act,
  the record stamp and the record writer treat such a file the same way. Journals and tickets are read as UTF-8
  whatever the locale, so a hand-edited one is not taken for a broken one.
- **A tickets folder that cannot be listed is no longer read as a home with no ticket.** `scripts/owed-gates.py`
  prints `no answer: <why>` and exits 1, where it printed `blocked: none` and exited 0. The dispatch hook lets a
  gate's critic through and warns that a ticket may still block it. The clear names the home whose claims it could
  not judge. A link that leads nowhere counts as such a folder; a missing folder is still normal and stays silent.
- The `ivy-claude` launcher ignores an inherited `GIT_DIR` or `GIT_WORK_TREE`, which could make it run another
  repository's commit or report a wrong count of uncommitted changes.
- A probe session that cannot be stopped voids its row and says so, even if a result lands late. The audit keeps the
  rows already done and starts no further session; the canary fails for the same reason. `optimize audit` then names
  the rows not run and exits 2, and its refusal after a failed canary no longer blames the matcher.
- A probe that gave its result has 30 s to end by itself and is then stopped, so the checkout is read after its last
  write. `score.json` records `isolation.session_stopped`. A result that lands in the wait's last pause counts.
- One defect that critics cite in different path forms opens one work ticket, not one per form. Places are compared
  after the file is placed from the workspace root, as the ticket's subject already was. The first critic's reason
  stays. A path that names no file keeps the critic's spelling. Two lines, or two patterns, still open two tickets.
- A critic's finding whose pattern has a hyphen or a slash is read, so it opens its work ticket. The verdict line's
  parser took only letters and digits after `#`; it now also takes `#G7-03`, `#contract-divergence` and the pair
  `#0b1/#0b5`. A range such as `#200-249` is still no pattern.
- A server no longer pins a commit for an engine folder that is not the top of its own git work tree, such as a
  copied submodule. It runs the folder in place, says so on standard error and reports the count as `unknown`.
- The export script `session-snapshot.py` ignores an inherited `GIT_DIR` or `GIT_WORK_TREE`, for the engine and
  for the plugin.
- The ticket-claim tests pass after a test file that drops `lib.*` from the module table.
- The auditor check sees a verdict wrapped in emphasis, such as `_VERDICT_SOUND(...)_` or `**VERDICT:** SOUND`.
- The return hook's "not a gate critic return" line names the default agent when a call gives no agent type.
- The audit probe's stop waits until the probe's process group is gone: up to 10 s, then a kill, then at most 5 s.
- A running program that was given the ended probe's process id is not signalled.
- Two tests of the probe runner pass in any checkout, not only the one their recordings were made in.
- The statusline keeps the `test` segment when the workspace's shared cache file is unreadable and the session's own
  file is not.
- `hook-lifecycle.md` counts the eight hook-rendered tools it lists.
- **Stopping an audit probe also ends the children of a probe that already exited.** `terminate` looked the process
  group up from the pid, which fails once the probe is gone, so a child such as an MCP server could keep running in
  the live checkout. It now signals the group directly. `tests/test_optimize_probe_launcher.py` runs the real launch,
  wait and stop against a small program it writes, never the `claude` CLI.
- **A broken reader of process start times fails the snapshot export and is named.** `scripts/session-snapshot.py` read
  every error as "no such process". Only a hook library that cannot be loaded (a failed import, a syntax error, an
  unreadable file) still reads so: the server keeps its pinned engine and nothing is said. On any other error of the
  library the export exits 1 with one line naming it, and the launcher starts the server on the live engine tree.
- **The launcher names an engine commit only for an engine folder at the top of its own work tree.** For a plain copy
  inside another repository, or a copy of a submodule, git answered for another folder, so a live server reported a
  commit and an uncommitted count that were not the engine's. The commit is now unset and the count `unknown`. An
  inherited `GIT_DIR` or `GIT_WORK_TREE` no longer redirects the question. A symlinked checkout still names its
  commit, and a pinned server is unchanged (`scripts/workspace-common.sh`).
- A subagent sent back to hand its report over is no longer read at the stop that is sent back.
  A stop with no message and no hand-back says why nothing was read, instead of "reply conforms".
- A critic report that quotes another verdict is read by the verdicts that start a line, marked up or labelled; if they
  differ the strictest counts, and the `gate_verdict` row names the critic in `disagreements`.
- The event log records a handed-back report's length, marked `handed_back`, instead of 0.
- **The first-run probe's turn 4 reads the reviewer's markdown coverage reply** (2026-11-05,
  workflow-navigation-landing 38). Its "reviewed" ending wanted an `ivy_coverage` result holding
  `"manifests":["protocol-testing/minip/minip1_requirements.yaml"]` and `"uncovered_ids":[]`, the
  compact JSON a transcript kept before Engine Landing 154; a transcript now keeps the markdown
  reply, so the ending could never pass and turn 4 passed only through "held at a gate".
  `scripts/probe/cases/first-run.json` now wants the stats reply's full bar line
  `[####################] 100.0%` and its Manifests bullet for
  `protocol-testing/minip/minip1_requirements.yaml`, both in one result; the gaps reply names no
  manifest. `tests/test_first_run_case.py` feeds the reviewer the engine's own replies, recorded on a
  copy of minip (`tests/fixtures/posttooluse/ivy_coverage_*_minip_*.transcript.json`), and its A8
  rows fail a trivially tagged clause, a reply naming no manifest, an untagged scope and the gaps
  reply alone; `tests/test_rendered_result_roundtrip.py` re-renders each recording with today's
  engine and holds the case's strings to it.
- **`record/return-shape.py` reads a subagent that ends by calling `SubagentHandback` from its
  hand-back, never from the pointer** (2026-10-29, hook-review ticket 48). A critic's `Agent` result
  then keeps the whole report in `handbackReport.text` under `handback: "send"`, and its `content`
  holds only the pointer naming where the report went. The critic read took `content`, so three live
  G0 fan-outs tallied `UNREADABLE` x3 while their reports split UNSOUND/UNSOUND/SOUND,
  SOUND/SOUND/UNSOUND and UNSOUND x3. It now takes `handbackReport.text` when `handback` is
  `"send"`, and an empty hand-back is tallied `UNREADABLE`, never read from the pointer, with the
  reason `the hand-back report is empty (handback is "send", handbackReport.text holds no text);
  contract §6.2 requires a VERDICT_* token`. A specialist's or the auditor's stop after a hand-back
  carries an empty `last_assistant_message`, which §6.1 and §6.3 called conforming; the stop read
  now takes the last `SubagentHandback` call's `input.message` in the last 256 KiB of the
  subagent's own transcript, and only when the stop names both its agent id and its session id
  (without both the path is the parent session's transcript). A stop with neither a message nor a
  hand-back is still no violation. `tests/test_gate_tally.py::TestAHandedBackReportIsTheReply` and
  `tests/test_return_shape.py::TestAHandedBackReplyIsReadAtSubagentStop` cover the two reads;
  `journaling-contract.md` §6 and §6.2 and `CONTEXT.md`'s **Hand-back** say the same.
- **The health hook counts log records, not lines that contain a word, and `/nct-health` Step 4
  fails only on a CRITICAL record** (2026-10-29). A record of the engine's log is a timestamped
  header line and the untimestamped lines under it, such as a traceback. `mcp/health.py` counts a
  record once, and only at ERROR or CRITICAL: a CRITICAL record is a crash, and an ERROR record is a
  timeout, a connection error or other by its header message's words, never by its traceback's.
  DEBUG, INFO and WARNING records count nothing, so the MCP client's DEBUG dump of a sidecar reply
  that quotes the tool catalog no longer reads `[ivy-health] 1 recent errors (1 crashes …)` over a
  healthy server, and a `[SIDECAR-ERROR]` warning, after which the call runs locally, is no error.
  Lines with no header above them in the tail count nothing, and the PID-start floor keeps or drops a
  record whole, by its header's time. A record the launcher writes twice still counts twice. Step 4
  of `skills/triage-ops/references/full-health-check.md` counts the Language Server log's records
  whose level field is `CRITICAL`, the shutdown-noise filter kept: over the 885 Language Server logs
  in the session folders the old count failed 11, all falsely, and the new one fails none.
  `CONTEXT.md` defines **Log record**.
- **The index freshness's copy of the stored-index format is 17, as the engine's, whose stored rows
  now mark `synthetic` exactly when Ivy's parser invented the row's name** (2026-10-28). The monitors
  of a library module's expansion (`after vector[t].get`) are no longer marked, an unlabelled
  formula's counter name (`prop27`) is, and an unlabelled `invariant` expanded at an `instance` line
  stores the keyword `invariant`, so a protocol's stored rows change. The engine stores format 17, so
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 16, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 16, as the engine's, whose stored
  semantic model now gives every declaration row its own node** (2026-10-28). Two declarations of
  one name on one line (an instance and the type its module declares as `this`, or two members of
  one module instance) each keep a node, under an id of the row's file, line, qualified name and
  class, and a replaced node leaves no stale entry, so a protocol's stored model changes. The engine
  stores format 16, so `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the
  manifest the wire-probe case `card-index-dot-directory-rule.json` seeds. A stored index built
  before, at format 15, reads `stale_major` on the readiness gate, the SessionStart card's `Index:`
  line and the drift advisory until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 15, as the engine's, whose stored
  semantic model now takes each node's kind from its row's declaration keyword** (2026-10-27). A
  monitor's or an `implement`'s own row no longer makes a node, and a function records its return
  sort, so a protocol's stored model changes. The engine stores format 15, so
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 14, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 14, as the engine's, which records
  each row's declaration keyword** (2026-10-27). Every row of a protocol's stored index now also
  holds `decl_keyword`, the keyword its declaration is written with. The engine stores format 14,
  so `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe
  case `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 13, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 13, as the engine's, which keeps the
  standard library's declarations apart** (2026-10-27). A protocol's stored index now also holds
  the declarations Ivy places in the standard-library files of its include closure, such as the
  rows of a `vector[X]` expansion, in a file of their own that only navigation reads, and its
  manifest vouches for every library file of that closure, the library's own includes too. The
  engine stores format 13, so `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does
  the manifest the wire-probe case `card-index-dot-directory-rule.json` seeds; `vouched_files`'
  docstring names the wider vouch. A stored index built before, at format 12, reads `stale_major`
  on the readiness gate, the SessionStart card's `Index:` line and the drift advisory until a
  build rebuilds it.
- **The index freshness's copy of the stored-index format is 12, as the engine's, which gives a
  local variable no row** (2026-10-27). The engine's lexer scan, which reads a file Ivy's parser
  cannot, gave a `var` inside an action's, a monitor's or an `implement`'s body a row, and named an
  unlabelled `property`, `axiom`, `conjecture` or `invariant` by its formula's first name. It now
  gives neither a row, and names an `invariant` or a `theorem` by its label, so a protocol's stored
  lexer-read rows change. The engine stores format 12, so `INDEX_FORMAT_VERSION` in
  `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 11, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The index freshness's copy of the stored-index format is 11, as the engine's, which reads a
  file on an include cycle once** (2026-10-27). A file whose includes lead back to itself was
  parsed with a second copy of itself spliced in, so each of its own symbol and requirement rows
  was stored twice in the protocol's stored index. The engine now reads such a file once, as
  itself, so it stores each of those rows once. A file's stored rows also no longer hold a
  standard-library expansion that the second copy had placed in it, such as the rows of a
  `vector[X]`. The engine stores format 11, so `INDEX_FORMAT_VERSION` in `lib/freshness.py`
  follows, and so does the manifest the wire-probe case `card-index-dot-directory-rule.json`
  seeds. A stored index built before, at format 10, reads `stale_major` on the readiness gate, the
  SessionStart card's `Index:` line and the drift advisory until a build rebuilds it.
- **The tool catalog says a server's workspace files follow the disk** (2026-10-27).
  `skills/ivy-toolkit/references/tool-catalog.md`'s `ivy_coverage` section gains a
  **Returns (workspace files)** row (every tool call, and in a Language Server every open,
  change and save, looks at the layer folders and reads the list again when one moved; a
  Language Server analyses an added file unopened and forgets a removed one; the stdio MCP
  process lists only), says that every reading credits RFC tags only from the workspace files
  it counts, drops the one-file reading of a file outside the workspace (now refused), and
  documents two refusals of `relative_path`: ERROR `file_not_found` for a path that names no
  file and ERROR `no_files_matched` for a file that is no workspace file, with their texts, in
  its Errors, Scoping paragraph and Coverage Tool Scoping table. `ivy_diagnostics`' Errors gain
  the semantic layer's error for an `.ivy` file that is no workspace file and has no rows.
  `ivy_index`'s **When to use** and its quick-reference row no longer say it lists a `.ivy` file
  added since the server started: the next tool call does.
- **The index freshness's copy of the stored-index format is 10, as the engine's, whose monitor
  requirements name the declared target** (2026-10-26). Ivy's parser makes each `before`, `after`,
  `around` or `implement` block a mixer action named after its target, and names the declared target
  by a method the engine read as an attribute. So on a file Ivy parses, each monitor requirement
  named its target by the mixer's own name: `path_attr_origin_handle` for
  `before path_attr.origin.handle`, `a.other_x` for `before other.x` inside `object a`,
  `vector[t].spec.set` for the vector library's monitor of `vector[t].set`. That served false
  `ivy.action.noMonitor` and `ivy.monitor.orphanedHook` hints, as on bgp's speaker-behaviour file,
  and requirement-graph action nodes nothing declares. Each now names the declared, fully qualified
  target, as does each `mixee` of the `ivy/compiledModel` reply, which held a method's text. The
  engine stores format 10, so `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the
  manifest the wire-probe case `card-index-dot-directory-rule.json` seeds. A stored index built
  before, at format 9, reads `stale_major` on the readiness gate, the SessionStart card's `Index:`
  line and the drift advisory until a build rebuilds it.
- **`ivy_readback`'s refusal where a server's tools hold no stored-index context carries ERROR
  `no_stored_index`, in the vendored outcome contract, the journal's reasons and the tool catalog,
  which gains an `ivy_readback` section** (2026-10-25). `hooks/scripts/lib/outcome_contract.py`
  stays the engine's `outcome.py` byte for byte, now with `no_stored_index` in its ERROR set
  (neither partial nor cacheable); `lib/workflow_state/context.py` lists it among the journal's
  outcome reasons. The catalog's `ivy_coverage` entry says what the counts of read-backs read when no
  read-back index was consulted and where the warning's cause comes from; its new `ivy_readback`
  section gives the modes, their parameters and returns, and every refusal, with the four
  `no_stored_index` texts by cause, none advising `ivy_index` where it would reload nothing. The
  Quick Tool Reference lists `ivy_readback`.
- **The pattern library reference names the pattern templates' real files and scaffolds one
  pattern per call** (2026-10-25). `skills/specification-patterns/references/pattern-library-detail.md`
  named the entity templates `*_template.ivy` where the files are `*_template.ivy.template`, and
  documented `ivy_patterns(mode="scaffold", pattern="all")`, for which the catalog holds no pattern
  ("Unknown pattern: all"). It now gives one scaffold call per pattern in the order of its
  Composition Rules: variants, entity, serdes and shim, then the optional monitors and module. With
  the corpus catalog now naming the real files, each of those calls returns its templates' content.
- **The index freshness's copy of the stored-index format is 9, as the engine's, whose lexer scan
  and regex tier give an export or import the rows Ivy's parser gives** (2026-10-25). Below Ivy's
  parser, for a file it cannot parse (mid-edit, or through an include's syntax error), the engine
  named the row of an `export action f` or `import action f` after the keyword `action` and gave
  the action no row of its own, cut a dotted `export frame.ack.handle` to its first part, and at its
  regex tier gave no export or import row at all. Both tiers now give the action's own row and the
  export's or import's row, each named by the action, and a dotted export its whole or nested name,
  as the parser does; hover reads an export's row as its statement and a lexer-scan action row as
  the parser's. The engine stores format 9, so `INDEX_FORMAT_VERSION` in `lib/freshness.py`
  follows, and so does the manifest the wire-probe case `card-index-dot-directory-rule.json` seeds.
  A stored index built before, at format 8, reads `stale_major` on the readiness gate, the
  SessionStart card's `Index:` line and the drift advisory until a build rebuilds it.
- **The tool references say what a Language Server's coverage, diagnostics and verify answer while
  its semantic model fills** (2026-10-25). The catalog's `ivy_coverage` entry gains the `analysed`
  key every mode now carries and the window reply: INCOMPLETE `still_computing` with the counts
  kept over the analysed files and one advice warning, quoted verbatim, told apart from the
  model-building refusal that has `success: false` and no counts; a `stats` then stores no
  baseline, and a `diff` answers "Coverage not compared" before its baseline lookup. The
  `ivy_diagnostics` entry gives the semantic layer's "not analysed yet" error, and the `ivy_verify`
  entry the fan-out skip reasons for a file whose includes are not analysed yet or whose analysis
  record could not be read, neither of which is cached. `error-reference.md` §1 and
  `timing-and-concurrency.md` follow, and a fast Language Server coverage reply is no longer
  promised to be complete. The vendored `outcome_contract.py` is the engine's new `outcome.py`.
- **`ivy_coverage`'s two diff refusals carry their own ERROR reasons, `no_requirements` and
  `no_coverage_baseline`, in the vendored outcome contract, the journal's reasons and the tool
  catalog** (2026-10-25). The engine no longer types them `internal_error`, the server's own
  fault. `hooks/scripts/lib/outcome_contract.py` stays the engine's `outcome.py` byte for byte, now
  with both reasons in its ERROR set (neither partial nor cacheable); `lib/workflow_state/context.py`
  lists both among the journal's outcome reasons. The catalog's two `ivy_coverage` Errors entries
  lead with their reasons and quote the new messages: `no_requirements` names where it looked (the
  protocol's folder, or the workspace when no protocol resolves or the protocol names no folder),
  and `no_coverage_baseline` says the baseline is held by the server process that answered the
  statistics run. The message `No requirements found` is gone.
- **The index freshness's copy of the stored-index format is 8, as the engine's, whose action
  symbols sit on their declaration lines** (2026-10-25). The engine now puts every declared
  action's symbol on its declaration line, the line of its own `action` or `method` keyword. It put
  an action whose body is one statement on that statement's line, one to five lines lower, and an
  object or variant member on the first same-named declaration in the file, so that every QUIC
  frame variant's `handle` sat on one line. Mixer rows and instance expansions keep their lines. So
  the outline, go-to-definition, the requirement graph's action nodes and the hints on them, and the
  semantic model's `call` references name the declaration line. The engine stores format 8, so
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 7, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift advisory
  until a build rebuilds it.
- **The Language Server Serena starts runs with the settings Claude Code's runs with**
  (2026-10-25). Serena starts its Ivy Language Server with its own environment, so `.mcp.json`'s
  `serena` block is all that server gets. The block now passes the `observability_enabled` and
  `observability_log_level` options, `IVY_LSP_ACTIVITY_LEVEL=file`, `IVY_LSP_DEBUG_LOG=1` and
  `IVY_LSP_DEBOUNCE_DELAY=0.15`, as `.lsp.json` does: that server's log carries the engine's DEBUG
  lines, and its trace goes to the session's `debug-trace.log`. A test holds every `.lsp.json`
  variable in the `serena` block with the same value, except `CLAUDE_PLUGIN_OPTION_FORCE_REINSTALL`,
  which only the launcher's uvx branch reads.
- **The tool catalog's `ivy_coverage` entry says what `diff` does with an empty scope**
  (2026-10-25). The `Returns (diff)` row says every `stats` run stores its scope's baseline, an
  empty scope's included, that `diff` compares an empty reading like any other, and gives the
  warning each empty side adds. `"No requirements found"` now reads as the engine answers it: no
  requirement manifest is loaded, answered before the baseline lookup, so a `stats` would not
  help. `"No coverage baseline cached"` names its remaining cause: the process that answered holds
  no `stats` for the scope, as when another session's server or a server since restarted
  answered it.
- **The tool catalog's `ivy_patterns` Errors list states what each mode returns** (2026-10-25).
  Every line now matches a reply the tool gives. A `mode` outside the five is refused by the MCP
  layer before the tool runs, so the old `"Unknown mode '<m>'"` line never applied; a protocol name
  that is not a bare identifier is refused in every mode; analyze, validate and compare say
  `"Protocol directory not found for '<p>'"` where check says `"Protocol directory not found:
  protocol-testing/<p>"`; analyze returns `"Unknown pattern: <x>"` too, with no `available` and no
  `did_you_mean`, where scaffold's carries both and `available` names all seven patterns,
  `include_chain` among them; and compare's missing reference folder, scaffold's missing
  `pattern`, its `"No templates found for pattern '<p>' with options"`, and its missing patterns
  folder or catalog are listed. The "Template substitution failure" line goes, since no code path
  gives it. Each line says which replies also carry `mode`.
- **The tool catalog says `ivy_coverage`'s `diff` returns a refusal of the current coverage as
  itself, before it looks for a baseline** (2026-10-25). The engine's `diff` now returns the current
  computation's refusal unchanged whenever that computation refused (`success: false`): INCOMPLETE
  `still_computing` while the model is not ready, whether the MCP process is still loading its
  stored indexes or the model build waits behind another build; ERROR `model_not_ready` for a failed
  build; the message `stats` gives for a `relative_path` that fails validation; and ERROR
  `no_test_scope`, the only one returned ahead of the lookup before. The `ivy_coverage` entry's
  **Errors** list now says that `"No coverage baseline cached"` means the model answered and no
  `mode="stats"` result is held for that `relative_path` and `protocol`, and that it never stands
  in for a refusal, which until now it did with advice that could not help.
- **The tool catalog, error-reference.md and timing-and-concurrency.md stop promising a "Model is
  still building" refusal, and say what each tool answers while the model or the requirement graph
  is not ready** (2026-10-25). The three references no longer promise `"Model is still building"` →
  retry in 30 s, or `retry_after_seconds`, which no tool ever sent: the engine's readiness gate never
  fired and is removed, with the `needs_model` metadata key. Each tool's entry now states its own
  answer. `ivy_coverage` answers INCOMPLETE `still_computing` ("Semantic model is currently
  building", or "Semantic model build is queued, waiting for …", the stored-index load among the
  waits) and ERROR `model_not_ready` ("Semantic model unavailable") when the build failed.
  `ivy_diagnostics`'s semantic layer waits up to 5 s, then adds a `layer_errors` entry and returns
  the other layers' diagnostics; structural mode needs no model. `ivy_analysis` scope mode answers
  ERROR `model_not_ready`, `ivy_visualize` INCOMPLETE `still_computing` or ERROR `model_not_ready`
  over its empty shapes, and `ivy_quality` suggestions mode an empty list with `context: null` and no
  marker, which does not prove there is nothing to suggest.
  `ivy_propagation` reads only the files and never waits on either. error-reference.md section 1 and
  timing-and-concurrency.md's model-dependency section are rewritten to match, and the Concurrency
  rows that named `needs_model` read `standard`.
- **The tool catalog says the requirements view's tag lists hold RFC tags only, and the index
  freshness's copy of the stored-index format is 7, as the engine's** (2026-10-25). The engine now
  keeps a bracket label only when it is an RFC tag, a document id and a section such as
  `rfc9000:4.1`; a local requirement label, one that cites an item of a requirement list written in
  a comment of the model such as `[8]`, is kept by neither store and credits nothing, so quic's
  summary no longer credits two requirements through the local labels `[6]` and `[8]`. The
  `ivy_visualize` entry's **Totals** now says that each action's `rfcTags` and each monitor entry's
  `bracketTags` in `mode="requirements"` hold RFC tags only, coarse or unresolvable ones included,
  never a local requirement label. The engine stores format 7, so `INDEX_FORMAT_VERSION` in
  `lib/freshness.py` follows, and so does the manifest the wire-probe case
  `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 6, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift
  advisory until a build rebuilds it.
- **The tool catalog names the tester role values, each the tester's own part, and the index
  freshness's copy of the stored-index format is 6, as the engine's** (2026-10-24). The engine's
  tester role is now the tester's own part in a test, as the behavior files the test includes name
  it: a server test includes the client behavior, so its tester reads `client`, where every stored
  client or server value named the implementation's part, and a BGP speaker test reads `peer`
  where it read `unknown`. The `ivy_analysis` entry's scope keys name the values `client`,
  `server`, `mim`, `peer` and `unknown` and what each means, for `mirror_roles` and for
  `tester_role`, the same reading for the file's own test scope. The engine stores format 6, so
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` follows, and so does the manifest the wire-probe
  case `card-index-dot-directory-rule.json` seeds. A stored index built before, at format 5, reads
  `stale_major` on the readiness gate, the SessionStart card's `Index:` line and the drift
  advisory until a build rebuilds it.
- The tool catalog's `ivy_patterns` entry states the order validate lists its issues in: by
  severity, then by the check that raised the issue, in the order the checks run, then by
  `related`, then by message, then by file and line, the same in every run. The engine now sorts
  them so; before, the order followed the process's string hash seed.
- **The LSP reference no longer lists a diagnostics request that Claude Code never sends**
  (2026-10-24). `skills/ivy-toolkit/references/lsp-coordination.md`'s LSP Operations table drops
  its `textDocument/diagnostic` row, and its first sentence says the Ivy LSP's diagnostics reach
  Claude Code by push. Claude Code's LSP tool has no diagnostics operation and its handshake
  declares no pull capability, so the engine pushes a document's diagnostics to it; a client that
  does pull, such as vscode-ivy, now gets them only by pull.
- The tool catalog's `ivy_patterns` entry now states the reply each mode builds, as the engine's
  tool description does. It no longer claims keys no reply carries (`total_patterns`,
  `validation_summary`, `comparison`, `source`, `file_suggestion`): analyze lists its `summary` by
  kind and its `patterns` rows, validate its `issues` and `issue_count`, compare each kind's two
  counts and delta, check its 14-layer figures, and scaffold its generated `files`, with every
  reply's `mode` and `outcome`, 1-based lines, and a completed validate run reading PASS whatever
  its issues. Its validate line names the four checks the code runs, with their severities, in
  place of checks it never ran.
- **The index freshness reads an index stored in another format as out of date, as the engine does**
  (2026-10-24). The engine loads a stored index only when its manifest's `version` is its
  `INDEX_FORMAT_VERSION`, and its `check_status` reads any other `stale_major`, every file the
  manifest vouches for counted as changed, so a build of all protocols rebuilds it.
  `lib/freshness.py`'s `index_freshness` never read `version`, so after a format bump an index the
  engine will not load read fresh for the readiness gate (`mcp/indexing-ready.py`), the
  SessionStart card's `Index:` line and the drift advisory. It now reads an index stored in another
  format, or with no format number, `stale_major` over every file the manifest vouches for, own and
  foreign, walks nothing, and says why in its detail, which the card and the advisory print:
  `Index: stale_major -- 26 of 26 files differ from the manifest (stored in index format 3; the
  engine loads only format 4).` An empty or unreadable manifest stays `absent`, and an index at the
  engine's format is graded by its files as before. The format number is a copy,
  `INDEX_FORMAT_VERSION` in `lib/freshness.py` (a hook must not import the engine), which
  `tests/test_freshness.py` pins to the engine's line by text; the test fixtures that write a
  manifest import it, and the wire-probe case `card-index-dot-directory-rule.json` seeds it.
- **The index freshness counts the files outside a protocol that its stored include graph names**
  (2026-10-24). A stored index's manifest lists, under `foreign_files` beside `files`, every file of
  another protocol or of the standard library that its stored include graph names, and the engine's
  two staleness checks count both maps, in their changes and in their total. `lib/freshness.py`'s
  `index_freshness` counted `files` only, so an edited quic file that apt's graph names left apt's
  index stale for the engine and fresh for the readiness gate (`mcp/indexing-ready.py`), the
  SessionStart card's `Index:` line and the drift advisory. It now counts both maps by the engine's
  rule, joining a foreign key onto the protocol directory without lexical normalization, as the
  engine does, and its total counts own and foreign files (bgp's 50 is 56). The walk for `.ivy`
  files the manifest never saw stays over the protocol's own directory. `tests/test_freshness.py`
  holds a removed, an edited and a malformed foreign entry to a change, an untouched one to
  `fresh`, and a protocol directory reached through a symlink to the engine's reading.
- **compact-sweep-scope's PID-file and denial-count checks can fail again** (2026-10-22). Both read
  files no hook touches: a PID file seeded with an all-zero workspace hash in a scratch that was no
  Workspace root, so the compaction's sweep walked nothing, and a `{scratch}/indexing-deny-count`
  left from before the counter became the session's `INDEXING_DENY` slot. The case now seeds
  `protocol-testing/.keep`, so scratch is the root and the sweep walks this session's own MCP
  server PID file, and after the compaction it asserts the sweep's `PID file(s) kept: liveness
  undetermined` line in `debug.txt`. Its `arm` block, not a model
  turn, makes the fake `ps` executable and writes 4 into the session's denial-count slot after
  startup; the case checks the count after the compaction, and
  `tests/test_indexing_wait_final_verdict.py` pins the arm to the slot's file.
  `health-liveness-unknown`'s description loses two cites of deleted case notes and a sentence
  naming a slot that no longer exists. No hook changes.
- **Five wire-probe cases read this session's statusline file where the hooks write it** (2026-10-22).
  The session file is `statusline-session.json` at the top of the session's Session folder, and
  five shipped cases still named the statusline cache's old per-session layout, which nothing
  writes. The snapshots of `mcp-relaunch-fails-at-start` and `mcp-health-deny-after-failed-relaunch`
  printed `session-file none` on every run, and the last turns of `mcp-pretooluse-after-mcp-death`
  and `mcp-indexing-ready-indexing-deny` printed nothing; each now reads the file in the Session
  folder, beside the session's PID files. Two checks could only miss and can pass again:
  `mcp-indexing-ready-indexing-deny`'s stream check, which reads that last turn, and
  `cache-shared-sections`' `debug.txt` check, which named the old file. No hook changes.
- **A Language Server joins its session whatever the user's locale** (2026-10-21). The `.lsp.json`
  launcher takes its session id from Claude Code's own record of its parent process only when the
  record's `procStart` equals that process's start as `ps` prints it. `ps` printed it in the user's
  locale, the day before the month under `en_NZ` and its like, against the record's month-first
  form, so no record ever matched: every Language Server took its id from the shared hint, and
  wrote no PID file, heartbeat or pointer. `ps` now runs in the C locale
  (`lib/hook_utils/session.py::process_start_utc`).
- **No rule, glossary entry or docstring says an old `session_end` journal row is read as
  `turn_end`** (2026-10-21). Eight texts still described the read alias that the Removed entry
  for `alias_legacy_entry` took away: `journaling-contract.md` §1, `journaling-writers.md` §3,
  `journaling-internals.md` §4.2, `output-style.md`'s `[ivy-session]` row, the tool catalog's
  `turn_end` row, **Turn end** in `CONTEXT.md`, `append_journal_event`'s `skip_if` docstring and
  one test's docstring. Each now says an old row is read back as written, under its own name.
- **The plugin root is the plugin when `CLAUDE_PLUGIN_ROOT` is unset** (2026-10-21).
  `lib/style_utils.py::resolve_plugin_root()` now falls back to the directory holding
  `.claude-plugin/plugin.json` when the variable is unset or blank. Since the module moved into
  `hooks/scripts/lib/` it had fallen back to `hooks/`, one level short, so a hook started without
  the variable composed no style overlay, left every workflow out of the Session summary and named
  no skill an agent file preloads. Claude Code sets the variable for every hook, so no session
  under it reached the fallback.
- **A hook run whose outcome record could not be set up or started says so** (2026-10-21).
  Every hook run builds its outcome record and writes the record's start row before the hook's
  own work begins. A failure of either was written to stderr alone, which nobody sees for a hook
  that exits 0, so a run left unrecorded, or without the start row that is a timeout's only
  trace, looked like any other. Each failure is still noted on stderr and still never stops the
  hook, and the run's user line now leads with `WARN: [ivy-hook] outcome record failed while
  being set up (<Type>: <text>); this run is not recorded`, or `… failed at its start row
  (<Type>: <text>); a timeout of this run would leave no trace`. A failed end row, written
  after the line, stays a stderr note.
- **The style overlay says when it could not read the journal** (2026-10-21).
  `prompt/style.py` reads the workflow journal twice at each prompt: for the return-shape
  violations not yet surfaced to the model, and for the specialist whose section it marks active.
  A failed read of either was swallowed, so a lost violation notice or a lost highlight looked the
  same as a journal with nothing to report. Each read still falls back and the overlay still
  composes, but the run's user line now carries `[ivy-style] <function>: the journal was not read
  (<Type>: <exc>); …`, naming what was not done. A PyYAML with no C parser still reaches the crash
  guard.
- **The retry card no longer says triage hands control back with `pending_dispatch`**
  (2026-10-21). The first of the three options `mcp/retry.py` offers after a second failure now
  says that when triage returns, the work continues at the current phase, as
  `.claude/rules/mcp-tool-reliability.md` does. It said triage "emits
  pending_dispatch(<caller>, reason='post-triage-repair')", a row no triage writes, for an event
  both registries have retired.
- **A gate tally files in the home of the dispatch it answers** (2026-10-19). The orchestrator
  drains a G1–G5 gate when its specialist returns, and the specialist has cleared its workflow flag
  by then, so a tally that looked up the live flag for its home kept no reply and wrote no
  `gate_verdict`, determination or ticket at that drain. Now the first critic's dispatch binds the
  gate's tally to the `gate_dispatched` row the fan-out answers: the row whose `event_id` the
  critics' `description` names (`G4 critic 1 (dispatch <event_id>)`), else this session's one
  unpaired, still-owed dispatch of that gate across every home (`bind_dispatch` in
  `lib/workflow_state/owed_gates.py`). The binding is kept beside the entries in the gate's
  `GATE_TALLY` value, which is now one object (the side-state TALLY kind admits an object as well
  as a list). Every preserved reply, the §6.2 violation row, the `gate_verdict` (which now carries
  `dispatch_event_id`) and the gate tally writer's records go to that row's home with its
  `workflow` and `phase`, whatever flag is live, for G0b, G1–G5 and G6. A fan-out bound to nothing
  writes nothing and its lines say why, ending `no record written (no dispatch row bound: <why>)`.
  G0, G7 and G8 file by the flag as before. `skills/ivy/SKILL.md` Phase 1.4 names the dispatch row's
  `event_id` in each critic's description, and its fallback `gate_verdict` carries
  `dispatch_event_id`, `workflow` and `phase` in its payload. `newest_dispatch` is gone: the gate
  tally writer takes the bound row. Glossary: **Gate fan-out** in `CONTEXT.md`.
- **A determination written under a session snapshot names the snapshot's commit** (2026-10-19).
  A session launched through `ivy-claude` runs an export of one plugin commit under
  `<PANTHER root>/.plugin-snapshots/<sha>/`, which is no checkout, so `git` run there named the
  repository around it: the AI stamp's `plugin_commit` was PANTHER's commit, marked dirty. A new
  reader, `lib/plugin_snapshot.py`, recognises a snapshot by its path and reads its commit from the
  `.session-snapshot.json` the export writes (or the directory's name when that file is absent),
  without running `git`. The AI stamp then names that commit and `plugin_dirty: false`; a
  plugin-topic source stamp names it at `plugins/panther-ivy-plugin`, clean; and a snapshot whose
  commit cannot be read names none, and the hook's line says why. The card's `Plugin:` line reads
  the same reader, and says `identity not read` where an unreadable manifest used to stop it. The
  engine keeps its own copy, `ivy_lsp/mcp/tools/plugin_snapshot.py`, for its plugin-topic source
  stamp and the dossier's `Plugin:` line, which reads `<sha> (snapshot, clean)`; a test holds the
  names both copies read equal to the ones the export writes. A root that is not a snapshot is
  stamped as before.
- **A framed question answered through Remote Control is framed from its input as issued** (2026-10-19).
  `record/askuserquestion.py` now also runs on PreToolUse (`--event PreToolUse`, matcher
  `AskUserQuestion`, 5 s), before the tool runs, and keeps every question call's `questions`, and
  its `metadata` when the call has that key, in a new side-state slot, `ISSUED_QUESTIONS`, under the
  call's `tool_use_id`. It never decides whether the question is asked, and its `[ivy-question]`
  line says what it kept or why not. When an answer arrives without a `metadata` key, the recorder
  reads that kept input first (`framing read from the call as issued, kept at PreToolUse`), and the
  call's transcript row only when none was kept or the one kept cannot be read; the line names which
  it read. A kept input without metadata is an ordinary unframed question, and no row is read. A
  live Remote Control answer has been seen framed this way, so a framed question may be answered in
  the local terminal or through Remote Control; the framing reference, the `[ivy-question]` row of
  `output-style.md` and the decision-provenance spec now say so.
- **An answer that arrives without its framing says why it is unframed** (2026-10-19).
  A remote client hands the question tool's answer back with an input rebuilt from what it
  rendered, without the call's `metadata`, so such an answer is recorded as an ordinary question.
  `record/askuserquestion.py` now looks for the framing and the questions in the call's own
  transcript row (`lib/ai_stamp.py::find_call_input`) whenever the answer carries no `metadata`
  key, and frames the call from it when the row is there, saying
  `framing read from the call's transcript row`. Otherwise its `[ivy-question]` line says why the
  call is unframed: the row carries no metadata either (an ordinary unframed question), the row was
  not found within 1 s, or the hook input names no transcript row. On a Remote Control answer the
  row has been seen not to be readable yet when the hook runs, so such an answer still writes no
  determination; answer a framed question in the local terminal. A `metadata` key that is present
  is read as before.
- **The observer says when its MCP failure check did not finish, and a raising event-log write is a crash** (2026-10-13).
  `observability/observe.py` counts each failed ivy-tools call and, at the third in a row, warns
  that the MCP server may have crashed. A failure inside that check was swallowed, so a dying server
  could go unreported with no trace. The check still falls back, and the run's user line now
  carries `[ivy-obs] _handle_mcp_health_circuit_breaker: the MCP failure check did not finish
  (<Type>: <exc>); this failure may be uncounted and a server-may-be-crashed warning lost`. A
  failure inside the warning's own emit, once it has begun, leaves no line to ride and is counted on
  the outcome record's end row alone: a second envelope on that stream is what the single-envelope
  tests exist to catch. The `try` around the event-log write is gone: `log_event` catches its own
  failures and never raises, so a raise there now reaches the crash guard as
  `[ivy-hook] ERROR observe: …` instead of a silent `not logged`.
- **The statusline cache says when a hook's read of its session file fails** (2026-10-13).
  `read_session_section_from_hook` still reads a session file it cannot open as an absent
  section, and the run's user line now carries `[ivy-statusline] read_session_section_from_hook:
  the <section> section was not read (<Type>: <exc>); treated as absent`. The helper that names a
  write's sections for the unread-write check now catches only the `TypeError` of a call its
  writer's declared signature rejects; any other error reaches the crash guard instead of reading
  as `?`.
- **The G0 dispatch says when it could not read the approved plan** (2026-10-13).
  `record/agent-dispatch.py` records a G0 critic fan-out as `gate_dispatched`, with the
  `plan_file` of the last `plan_approved` row as its `artifact`. A failed read of that row was
  swallowed, so the row's null `artifact` looked the same as a plan that names no file. The read
  still falls back and the row is still written, but the run's user line now carries
  `[ivy-dispatch] _journal_gate_dispatched: the last plan_approved row was not read (<Type>:
  <exc>); gate_dispatched g0 written with no plan file`. A PyYAML with no C parser still reaches
  the crash guard.
- **A dispatch that names no agent type is named by the default agent** (2026-10-13).
  Two `[ivy-noop]` lines about an `Agent` call with no `subagent_type` now name `general-purpose`, the
  agent Claude Code starts for it, as the dispatch hook's own lines already did: `record/prompt-capture.py`
  read `prompt not preserved (an unnamed is a absent agent; …)` and now reads `prompt not preserved
  (general-purpose is a non-plugin agent; …)`, and `render/workflow-aware-annotation.py` read
  `non-plugin agent dispatch (unspecified)`, or `(   )` for a blank type, and now reads
  `non-plugin agent dispatch (general-purpose)`. One helper, `lib.hook_utils.called_agent_type`, applies
  the default before the type is classified; what either hook keeps or writes is unchanged.
- **Every wire-probe case keeps its statusline cache in scratch, and no shipped case repeats a
  harness default** (2026-10-12). The harness now sets `PANTHER_IVY_STATUSLINE_CACHE_ROOT` to
  `{scratch}/statusline-cache` for every case that does not name it, live cwd included: a live-cwd
  probe inherited the variable, so its SessionStart `workspace` write landed in the live cache
  every live session's bar reads. 47 shipped cases lose the lines that repeated a default -- the
  runtime directory with its `run/.keep` seed (the harness now makes `run/` for them), the
  workspace root under a scratch cwd, the cache root, and a blank `IVY_SESSION_ID` (the session now
  gets none rather than a blank one, which every reader treats alike) -- and their descriptions say
  the harness gives them. `tests/test_wire_probe_cli.py` fails on a shipped case that repeats one,
  and `scripts/probe/README.md` lists what the harness sets for every case.
- **The index freshness verdict's walk has a budget** (2026-10-11).
  `lib/freshness.py::index_freshness` decides whether a protocol's `.ivy-index/` still
  describes the tree, and counted the `.ivy` files on disk its manifest never saw with an
  unbounded walk, inside three hooks that cannot report their own timeout: the SessionStart
  card, the ivy-tools readiness gate and the drift advisory before `ivy_verify` and
  `ivy_compile`. It now takes them from `walk_ivy_files`, the walker `count_ivy_files` also
  counts over, and stops after `INDEX_WALK_BUDGET_S`, 1 s. A walk cut short decides nothing
  it has not proved: a `stale_major` its partial count already reached stands, with its
  unindexed count marked `+`; anything gentler grades `absent` with a detail, which the card
  prints as `Index: undecided -- <detail>.` and the readiness gate refuses. By the walker's
  rule a `.ivy` file under a dot-directory or `__pycache__` no longer counts as one the index
  missed, as the engine's own source walks skip dot-directories; on the PANTHER tree there is
  no such file. The wire case `card-index-dot-directory-rule` checks the line the card
  delivers.
- **A wire-probe case refused before launch exits 2, VOID** (2026-10-11).
  `scripts/probe/wire-probe.py` refuses a case it cannot run before it starts a
  session: a missing or invalid case file, a malformed `expect` or `setup`, a tree
  copy it cannot make, an ARM line without its `arm` block. Its docstring promises
  exit 2 for such a run, which says nothing about the plugin, but each refusal exited
  1, the FAIL code, because Python exits 1 for a `SystemExit` that carries text. The
  command line now turns a `VOID:` refusal into exit 2 with the same text on stderr.
  Usage errors, every verdict and an error raised mid-run keep their codes.
- **The session-start card's model count has a budget** (2026-10-10). The SessionStart card
  counted every `.ivy` file under `protocol-testing/` with an unbounded walk, inside a hook
  registered for 10 s that cannot report its own timeout, so a large or network-backed tree
  could cost the whole card. It now counts with `lib/freshness.py::count_ivy_files`, the
  walk the startup wait's `(N .ivy files)` suffix already used, moved there from that hook:
  it stops after 0.25 s, and a walk cut short reads `Models: N+ .ivy files`, a lower bound.
  By the same rule a `.ivy` file under a dot-directory or `__pycache__` is not counted, and
  no symlinked directory is descended; on the PANTHER tree both rules count the same files.
  The wire case `card-ivy-count-rule` checks the count the card delivers.
- **The unfinished-run notice warns when its de-duplication fails, and lets a broken import
  crash** (2026-10-10). `lib/hook_utils/unfinished.py::model_notice` caught every exception
  around its lazy import of `io.py` and gave no notice; it now catches `ImportError` alone, so
  any other failure there reaches the crash guard and is recorded as a crash. When its
  once-per-session de-duplication fails, the notice is still told, as before, and the run's user
  line now carries `[ivy-hook] model_notice: the notice's de-duplication failed (<Type>: <exc>);
  told anyway`. Both handlers leave the silent-handler test's `WAITING` set.
- **A verdict tool's failure is journalled in that tool's own words, and the six parsed tools are
  one list** (2026-10-09). `record/workflow-error.py` journalled a failed `ivy_iut_test` run, and
  every `ivy_verify` or `ivy_compile` FAIL on the shape the runtime delivers, as `MCP tool returned
  failure: <detail>`, the pattern a tool that broke gets, and filed a FAIL whose detail mentioned a
  timeout as `Operation timed out`. A verdict tool's FAIL now reads `<phrase>: <detail>`
  (`verification failed`, `compilation failed`, `the run failed against the implementation`, the
  verdict line's own words); the outcome contract's ERROR, a result from a server that predates
  the contract and a key/value tool's failure keep `MCP tool returned failure`. The six tools the
  two PostToolUse result hooks parse are now one list, `PARSED_TOOLS` in
  `lib/hook_utils/parsed_tools.py`, which `render/tool-result.py` and `record/workflow-error.py`
  both read.
- **A Language Server Serena starts imports Ivy from the source tree, and refuses Ivy work on a
  copy** (2026-10-09). `scripts/start-serena.sh` named no Ivy tree, so its `ivy_lsp` child imported
  the copy of Ivy installed in panther-serena's environment, which cannot load the BGP and apt
  models (its `network_implementation` takes one parameter fewer than they pass). It now puts the
  workspace's panther_ivy directory on `PYTHONPATH`, behind the engine's entry and in front of
  site-packages, and exports `IVY_LSP_REFUSE_ON_MISMATCH=1`, so a child that still imports a copy
  refuses Ivy work instead of answering from it. The entry is added by one function in
  `scripts/workspace-common.sh`, `prepend_panther_ivy_to_pythonpath`, which `start-ivy-server.sh`
  calls too; it never writes an empty entry. `start-ivy-server.sh`'s own line wrote one whenever no
  `PYTHONPATH` came in, which put the server's working directory on its search path. The engine's
  install check now judges a process against the `ivy/` package directory itself, so the copy reads
  as a mismatch (the `ivy_install` entry in `skills/ivy-toolkit/references/tool-catalog.md` says
  where the root lies). The launch harness of `tests/test_performance_profile.py` moved to
  `tests/_launchers.py`; pinned by `tests/test_launcher_ivy_tree_path.py`.
  `start-serena.sh`'s last entry, Serena's own source, no longer leaves an empty one behind it either.
- **A whole-isolate `ivy_verify` verdict line names the isolate the run evaluated** (2026-10-09).
  `ivy_verify(isolate="this")` that passed reached the model as `PASS: * (…)`, and `*` is the
  journal's spelling of "no single isolate". The outcome contract leaves `subject` off a
  completed PASS or FAIL on purpose, since the evaluated isolates are in `evidence.subjects`; the
  result reader now takes the isolate from there when `checks` evidence names exactly one. It
  never takes it from the call's `isolate=`, and a load failure's evidence, which names files,
  never labels the line. A run that names no isolate and checks several still reads `*`.
- **The bar's `lsp` segment reads this Claude Code process's own Language Server, after a `/clear`
  and with Serena on** (2026-10-09). A `/clear` starts a new session in the same process, and the
  Language Server keeps logging into the earlier session's folder, so the bar read `not started`
  over a running server; with Serena on, it read Serena's Language Server instead. The `.lsp.json`
  launcher now leaves `<runtime dir>/ivy-lsp-<workspace hash>-<Claude Code pid>.pointer`, naming
  its log and the start of Claude Code's record of its parent, and every reader of `lsp` trusts
  its own parent's pointer while that record carries the same start. With no trusted pointer only
  a log the launcher wrote in this session's folder counts; a Language Server Serena started is no
  `lsp` evidence, so Signal 1 does not fire on it and `lsp` reads `not started`. `lsp` is now also
  refreshed at every prompt and turn end, and `cleanup/stale-pids.py` removes the pointers no
  reader can trust any more. The sentence that a `/clear` can keep the id is gone from the docs.
- **A server launched under an id read from the shared hint file neither ends nor can be ended by
  the session that id names** (2026-10-09). With no session variable and no record of its parent,
  `scripts/start-ivy-server.sh` takes its id from `/tmp/ivy-session-<hash>.id`, which names the last
  session to start in the workspace. With that id as its PID tag, the restart kill ended that
  session's live server, and that session's own restart (for `mcp`, its SessionEnd cleanup too)
  could end this one. Such a launch now tags its PID file and heartbeat `unknown`, so it ends no
  older server, as a launch with no id already did, and logs one line naming the borrowed id. The
  id still names its log folder, whose readers already refuse a borrowed id.
- **The delivery table records three more events as measured, and a SubagentStart injection as
  delivered to the subagent it starts** (2026-10-08). `_RUNTIME_DELIVERY` in
  `lib/hook_utils/io.py` gains `PermissionRequest`, `PreCompact` and `SessionEnd`, each an explicit
  `none`: on the wire the runtime refuses the `additionalContext` envelope on all three, and the
  entry now tells that measurement apart from an event nobody has measured, which still reads
  `none` by default. `SubagentStart` reads `subagent` instead of `parent`: its context reaches the
  started subagent's first turn and never the model that dispatched it, so its injection-ledger
  rows no longer claim a delivery to the parent. The `/injections` report reads the same (it
  shows the target only on a dropped row), and the `formatting-card` wire-probe case now also
  checks the ledger row.
- **A recorded `mcp` `down` stays until there is evidence of life** (2026-10-08). After this
  session's MCP server died and its relaunch failed, the bar read `mcp:?` from the third
  ivy-tools call on, for a server that stayed dead: `mcp/health.py`, finding neither a PID file
  nor a port file, wrote `unknown` over the `down` it had recorded, and the statusline showed a
  cached `down` only beside a dead PID file. That branch now writes nothing over a `down`, under
  the cache lock, so the record keeps its `last_error` and its time, and the line ends
  `mcp left down (no evidence of life since it was recorded)`; the model's hint for a PID file
  whose liveness `ps` could not read says the same. The statusline shows a cached `down` with no
  PID file of this session's as `down ⚠`. A live server of this session's, the heal once a
  server newer than the record is alive, a new launch or the session's end still clears it. Any
  other record is still written `unknown`, a PID file whose liveness cannot be determined still
  renders `?`, and the breaker counts and resets as before.
- **The loop reads this session's id through the plugin's one resolver, from its own environment
  alone** (2026-10-07). The orchestrator skill told the loop to read `IVY_SESSION_ID` from
  `os.environ` in a `python3` child of the Bash tool, where that name is never set. So in every
  session the loop skipped its owed-gate read and its knowledge-capture read and said that owed
  gates were not read. It now calls `lib.hook_utils.session.session_id_from_own_environment()`,
  which asks the resolver and keeps the answer only when `IVY_SESSION_ID`, `CLAUDE_SESSION_ID` or
  `CLAUDE_CODE_SESSION_ID` in that process's environment supplied it. Any other source is refused
  and named: the workspace's session file names whichever session started last, which can be a
  peer. The two skip lines are reworded to carry the refused source, `[ivy-loop] owed-gate drain
  skipped: this session's id did not come from its own environment (source: <source>), …` and
  the `G6 skipped` line in the same words. With the read working the loop fans out one owed gate
  per turn, oldest first; a typed `/ivy status` lists the owed gates and fans out none. The triage
  skill's log check takes the id from the same call, in place of a shell expansion that had an
  order of its own. When it cannot name this session's log directory it reads no log, and a folder
  with no Language Server log is a warning that says what it does not show, no longer a failed
  step: a server started before a `/clear` keeps logging under the earlier session's folder. The
  runbook's log step uses the directory the check printed. The resolver, its written order and
  every hook are unchanged.
- **Every `Agent` call leaves a dispatch-registry entry, and the list of three agent names is
  gone** (2026-10-07). A start and a stop carry one value: the type for a call made without a
  name, the label for one made under a name. The dispatch hook filed an entry only for a named
  call, and the classifier knew `Explore`, `general-purpose` and `Plan` from a hand-kept list, so
  any other type dispatched without a name (`claude`, `claude-code-guide`, a fork) drew
  `[ivy-journal] ERROR no dispatch-registry entry …` at its start and the matching `WARN` at its
  stop. The hook now files the type under the label, when the call has one, and under the type
  itself, and the list is deleted: the three names resolve through their entries like any other
  type. A value that holds a colon is another plugin's type by its shape, because a label cannot
  hold one; it files nothing and needs no entry. A call that names no type is the default agent:
  it is filed as `general-purpose`, and its dispatch no longer draws `WARN: [ivy-dispatch] no
  agent identity on PreToolUse`. The loud line now means one thing: no dispatch of this session
  filed the value. Nothing removes an entry, so for a given type the line fires only when no
  dispatch of the session has filed that type yet. A label spelled exactly like a bare type
  shares that type's entry, and the later dispatch wins. The return-shape no-op names a type
  found under its own name once, without "dispatched as". The wire-probe case
  `agent-outside-the-roster` expects the plain no-ops for an unnamed `claude`, and a second case,
  `agent-kinds-leave-entries`, reads three unnamed dispatches in one session: one of Claude
  Code's own types, another plugin's, and a call that names no type.
- **The annotation hook asks the shared classifier what an agent is** (2026-10-07). At the return
  of an `Agent` call, `render/workflow-aware-annotation.py` kept its own copy of the six specialist
  names and took only a type that began with `panther-ivy-plugin:` for one of the plugin's agents.
  The shared classifier (`lib.hook_utils.classify_type`) holds the one roster and reads a roster
  name with or without that prefix, so the two could disagree. The hook now asks the classifier,
  and its two private names, `_SPECIALIST_AGENTS` and `_PLUGIN_AGENT_PREFIX`, are gone. For a type
  that carries the prefix, for any other agent and for a call that names no type, nothing changes.
  A roster name written without the prefix is now read as the plugin's: a specialist marks session
  activity, and a specialist, a critic or the read-back auditor gets the `[ivy-state]` line where
  it got the no-op "non-plugin agent dispatch (…)". No such call has been recorded, so the cases
  are in `tests/test_post_write_workflow_aware.py`.
- **The session-start card lists the workspace's own groups** (2026-10-07). With no workspace
  set, the card ended on a list written in the hook, "Available: quic, apt, apt_quic, minip, bgp,
  coap, scaffolds", whatever workspace it had detected; `apt_quic` is not a group the PANTHER
  workspace file defines. The card now reads the names from the detected workspace's
  `.ivyworkspace` file and lists them in the file's order, so in PANTHER it ends "Available: quic,
  apt, minip, bgp, coap, scaffolds." Where the file is absent, does not parse, defines no group,
  or holds a name that is empty or carries whitespace or a control character, the card names none
  and says "List this workspace's groups with `ivy_workspace(action="list")`." The file's loader
  moved from `workspace/scope.py` to `lib/workspace_root.py` as `load_ivyworkspace`, so the card
  and the scope hook read the file through one function. `tests/test_card_workspace_groups.py`
  holds the cases, among them that no string the hook holds names a group; the wire-probe case
  `card-workspace-groups` reads the sentence in a workspace that defines two made-up groups.
- **The session primer names no workspace group** (2026-10-07). The overview every session
  receives at start listed seven groups, "quic, apt, apt_quic, minip, bgp, coap, scaffolds". The
  primer is a constant, so it cannot know the workspace at hand, and `apt_quic` is not a group
  the PANTHER workspace file defines. Its Workspace paragraph now says "List this workspace's
  groups with `ivy_workspace(action="list")`." and names none. Two tests in
  `tests/test_iron_law_card_parity.py` pin the sentence: it carries the call and enumerates
  nothing.
- **A dispatch of an agent that is not the plugin's no longer draws a warning or an error**
  (2026-10-06). Three hook scripts decide what kind of agent an event is about, and they now ask
  one resolver in `lib/hook_utils/agent_identity.py`. A type of another plugin, or one of Claude
  Code's own, dispatched through the `Agent` tool is a **non-plugin agent** by rule: it no longer
  draws `WARN: [ivy-dispatch] unrecognized agent_type=…`, at its dispatch or at the stop of a
  dispatch made under a name. An agent the Workflow tool starts no longer draws
  `[ivy-journal] ERROR … contract NOT injected` at its start, nor a registry-miss `WARN` at its
  stop. One line stays loud and says only what the event shows: `[ivy-journal] ERROR no
  dispatch-registry entry for agent_type='<value>'; if it is a specialist dispatched by name, it
  started without its contract`, with the matching `WARN` at the stop. It fires for a bare value
  that no dispatch of the session filed. The return-shape no-op names the value it is about, and the stop that
  carries no agent type says only that. The lines say "non-plugin agent" where they said "generic
  agent". Glossary: **Non-plugin agent** in `CONTEXT.md`.
- **The last four ambient-session writers follow the payload-session rule** (hook-review map
  ticket 47, 2026-09-29, applying ticket 44's rule as 46 extended it). Each took its session from
  `resolve_session_id`, which falls through a payload naming none (absent, `""`, `"None"`,
  `"null"`, `"unknown"`) to `IVY_SESSION_ID` or the workspace session file — a peer's id — and
  the side-state store keys every slot that way, so each fix is a guard at the caller on
  `payload_session_id`. **Flag stamp**: `record/workflow-session.py` ended the peer's flag in
  every other home with `workflow_ended {superseded}` and stamped the new flag with the peer's
  id; a sessionless `set` now stamps nothing and supersedes nothing, `[ivy-noop] the hook input
  names no session — <workflow> in <home> left unstamped; nothing superseded`. **Summary**:
  `render/summary/main.py` read the peer's journal rows as activity and wrote the peer's
  `SESSION_SUMMARY`; it now stops with `[ivy-noop] the hook input names no session — no summary
  written`, replacing the old `session unknown` branch. **Prompt**: `prompt/style.py` could
  delete the peer's in-flight `GATE_TALLY` and composed the peer's overlay; it now stops with
  `[ivy-noop] the hook input names no session — no fan-out discarded, no overlay composed`.
  **Questions**: `record/askuserquestion.py` stamped the peer's id into the JSONL record, and its
  workflow lookup kept a literal `"unknown"` as an id; it now computes the payload's session once,
  keeps the record with `"session_id": null` (the user's ruling), and its line — recorded or
  FAILED — gains `; session not stamped (the hook input names no session)`. `_build_record` takes
  `session_id` in place of `hook_input`. The unreachable sessionless guards in `turn-end.py`'s
  `_record_g6` and `unfinished.py`'s `turn_clean` are kept and commented.
  `tests/test_hook_utils.py::test_fail_closed_when_session_id_unknown` is retired: it patched
  `resolve_session_id`, which no longer decides fail-closed, and ticket 46's
  `test_an_ambient_session_is_not_this_runs` pins the payload side. Two citations of
  `journaling-contract.md` §11 now name `journaling-internals.md`.
- **The remaining per-session side-state follows the payload-session rule** (hook-review map
  ticket 46, 2026-09-29, applying ticket 44's rule to the sites 44 left). A hook run reads and
  writes per-session state under the session its payload names, or not at all; a payload naming
  none (absent, `""`, `"None"`, `"null"`, `"unknown"`) used to fall through to `IVY_SESSION_ID` or
  the workspace session file and so touched another session's state. **Activity flag**:
  `mark_session_activity` returns whether the flag is set and writes nothing for a sessionless
  payload; `is_session_active` answers False for one. `record/skill-invocation.py` and
  `mcp/activity.py` report that return instead of the store's key, so a sessionless call reads
  `activity not recorded (the hook input names no session)`, not `recorded`. **Stop**:
  `record/turn-end.py` stops with `[ivy-noop] the hook input names no session — skipping summary`
  before the activity check, and matches flags by `payload_session_id` — a literal `"unknown"`
  closed out a flag stamped `unknown` as this turn's. **Dedupe slots**: `emit_dedup`'s `HOOK_DEDUP`
  and `unfinished.model_notice`'s `CRASH_NOTICED` write nothing for a sessionless payload and emit
  every time. **Statusline overlay**: the `.ivy` branch of `render/workflow-aware-annotation.py`
  takes the shared cache for `"unknown"` instead of creating `sessions/unknown/overlay.json`; its
  module docstring no longer says the in-workflow branch "exits silently". `turn_clean`'s
  unreachable `record is None` branch, which returned a silent clean verdict, now raises into its
  `except` arm and reads `clean unknown: RuntimeError: the outcome record resolved no path`. `tests/test_gates_registry.py` builds its subprocess env per call
  with the per-test `IVY_OBSERVABILITY_DIR` / `IVY_SIDE_STATE_ROOT` redirects, which its
  import-time env lacked (three `run-gate.py` rows reached the live record on 2026-09-29).
- **Gate fan-out rulings** (hook-review map ticket 42, 2026-09-23, landing ticket 27's R2–R8). **The critic count moved to `PostToolUse:Agent` (R2)**: `record/return-shape.py` gains
  `--event PostToolUse` and `--event PostToolUseFailure` on matcher `Agent`, and each return names
  its own gate by the dispatch `description`; `lib/gate_tally.pending_gate` is gone with no shim.
  On SubagentStop, which carries no description, a return was attributed to "the one open gate",
  so two open gates, or one stalled gate, silenced the tally for the rest of the session.
  SubagentStop's critic branch is now a noop; the §6.1 and §6.3 read-backs are unchanged. **An
  unreadable reply votes ABSTAIN (R4, R8)**: no `VERDICT_*` token, an empty reply, a result that is
  not `completed`, or an errored critic is tallied as `UNREADABLE`, journalled as
  `return_shape_violation`, and counted as ABSTAIN, so a fan-out always closes on its third return;
  `tally` keeps `UNREADABLE` literally, and an ABSTAIN decided with one carries
  `abstain_reason: unreadable_reply`. Until then a prose reply was never tallied and its gate
  stalled at two of three with no `gate_verdict` (probe `gate-fanout-unreadable-RED2-e94f204`).
  **The `[ivy-gate]` line reaches the model (R6)**: it is emitted as `systemMessage` and
  `additionalContext`, and `skills/ivy/SKILL.md` routes on it instead of aggregating by hand —
  hand aggregation is the fallback for a third return that brought no line. **Abandoned fan-outs
  are discarded (R5)**: `prompt/style.py` deletes a tally short of three of which nothing runs any more
  at the next user prompt, writes no verdict, and tells the user and the model `[ivy-gate] <G> fan-out abandoned
  (<k> of 3 returned); tally discarded, gate still owed`. **An unknown
  plugin agent gets an ERROR, not the critic stub (R3)**: `journaling/contract-inject.py` emits
  `[ivy-journal] ERROR: unknown panther-ivy-plugin agent <name>; contract NOT injected` and injects
  nothing, and a roster test holds `agents/*.md` equal to the three registries. Gate critics are no
  longer retried one at a time (a retry would be a fourth vote). Rules, `SKILL.md`,
  `parallel-dispatch.md`, the auditor agent and `CONTEXT.md` (R7's three new terms: gate fan-out,
  unreadable reply, abandoned fan-out) are updated with dated corrections; hooks count 58 / 42.
- **Lint, drift, pretooluse and gate-handler defects** (hook-review ticket 30, 2026-09-22; each
  site RED-first). `posttooluse/lint/python-format.py` runs ruff **once** (`--fix --output-format
  concise`, 10 s inside its 15 s registration, pinned to `hooks.json` by a test): two 10 s spawns
  could overrun and be SIGTERMed with nothing emitted. "N issues auto-fixed" is ruff's own applied
  count, not the pre-pass estimate (which counted unsafe fixes and missed fix-created findings); a
  rewrite ruff did not count is still reported, and a file with findings left is no longer called
  "clean". Its scope fallback also catches `RuntimeError`/`ValueError` (a looping plugin root
  crashed it). `posttooluse/lint/ivy.py` strips strings and comments in one pass, so `"#"` no
  longer yields a false `Unbalanced braces`; an empty file is still checked for its header; a file
  it cannot read marks no session activity. `pretooluse/drift-advisory.py` grades the protocol of
  the call's `relative_path` (the active group only when the call names no file), grades before
  taking the slot lock, and touches no side-state when nothing is stale.
  `posttooluse/drift/ivy-edit.py` locates `protocol-testing/` on the path as named before resolving
  symlinks. `pretooluse/block-direct-ivy.py` counts a tool only in command position (quoted text,
  arguments, comments and heredoc bodies no longer draw the suggestion table) and records on the
  outcome row when a tool was merely named. `posttooluse/gates/gate_handlers.py` prints the
  `tool_input_digest` its G0b ABSTAIN routing asks for, numbers the G2/G3 steps without a gap,
  orders G0b's journal timestamps as instants and names an unreadable one instead of crashing.
  Two sites changed no code: G2 and G3 can never both be owed by one file (their predicates are
  exact complements, now pinned by a test), and G5's dispatch measured 0.14–0.18 s against a
  full-size journal inside its 15 s registration.
  Probe cases: `drift-surfaces` extended; `python-format-budget`, `g0b-digest` and
  `block-direct-ivy-quoted` added.
- **The hooks read the build state from the file the engine writes** (hook-review ticket 41's
  ruling, landed by ticket 43, 2026-09-22). `lib/workflow_state/context.py` named
  `scaffold-state.yaml`, a file nothing in production writes: the engine's `set_build` writes
  `build-state.yaml`, and the hooks' own writer `set_scaffold_state` has no production caller. So
  from 2026-05-01 six readers read nothing. `posttooluse/gates/gate_handlers.py` lost G2's `layer`
  and G2/G3/G5's `methodology`, and G2/G3 fell back to the directory name for `protocol`.
  `record/workflow-error.py` lost G4's `protocol` and `methodology`. `render/summary/` lost the
  layer table and the decisions check. Every `gate_dispatched` row since then carries no `layer`
  and no `methodology`, and G2's directive said "Layer: unknown". The constant is now
  `_BUILD_STATE_FILE = "build-state.yaml"`, value and identifier. ADR 0001 made *build* the
  workflow's current name, so the hooks adopt the engine's filename: no engine change, no file move.
  `scripts/migrate-build-state.sh` is deleted without being run, because it would have moved the
  engine's live file out from under it. Every live mention of the filename follows: rules, READMEs,
  skills, critic prompts, styles, test fixtures. Function and module names (`get_scaffold_state*`,
  `scaffold.py`, `scaffold-ops`) and the workflow value `scaffold` wait for workflow-navigation's
  rename, and dated records stay as written. `tests/test_build_state_filename_parity.py` pins the
  hook constant to the engine's by reading the engine source, and checks that a bgp-shaped
  `build-state.yaml` gives G2 its layer and G4 its methodology. Glossary term *Build state* in
  `CONTEXT.md`. Wire-probed by `scripts/probe/cases/build-state-layer.json`. This also makes one
  failure reachable: the engine's non-atomic `set_build` write can now be read mid-write, and a torn
  read degrades to `None` plus one warning through `get_scaffold_state_safe`.
- The critic tally could lose a verdict under parallel SubagentStop and then never close
  the gate; it is locked, then migrated to the `GATE_TALLY` slot.
- `hook-dedup`, the indexing deny counter, drift-advisory's announced map and the MCP
  circuit breaker were unlocked read-modify-writes; each decision now runs under its slot's lock.
- Per-session state is reaped: the owning session removes its directory at SessionEnd,
  and SessionStart sweeps foreign directories older than six hours. The reaper two docs
  described (`_reap_stale_deny_counters`) had never existed.
- **Cluster 3 (bundled):** `build` workflow gains a Phase 0 plan-mode preamble matching verify's and review's treatment. Build no longer attempts to scaffold or compile `.ivy` files when plan mode is active; instead it routes to Plan-Author drafting with a `plan_approved` handoff.
- **Cluster 4 (bundled):** verify Phase 5 IUT testing now runs unconditionally on Phase 4 PASS. The pre-existing `invocation_depth > 0` skip guard — which had caused IUT testing to be silently bypassed in `build → verify` chains — is deleted. Any verify run reaching Phase 4 PASS proceeds through Phase 5.
- **Cluster 2/5 (bundled):** every workflow's "On Completion" prose is now one line; navigate's orphaned "Task 3" and "defined later in this skill" anchor references are replaced with explicit section-heading links; the `"navigate/init"` shorthand string in the Phase 1 Step 1 note is rewritten to the explicit `workflow="workflow-navigate", phase="init"` pair.
- A background task's result, an agent's message and the notice that another session went idle no longer restart a
  turn. Claude Code delivers them as prompts, also in the middle of a turn, and each one asked for a new
  classification row and held the next ivy-tools call. A message from another session still counts as a prompt.
- No test starts the real `claude` in place of its stand-in. A stand-in did not run where the Python's path holds a
  space, and the search went on to the real program. The stand-ins are shell scripts now, and a test that starts
  `claude` from the caller's search path fails.
- The plugin's copy of the outcome contract reads a Python traceback as the engine does. A crash is named by its
  exception when a word such as `OK` stands between two frames, and an error of Ivy's behind an indentation, a prefix
  or the margin of an exception group is no crash.
- The server starts when its log or its Session folder cannot be opened. The launcher says so in one line and logs to
  the temporary folder, or nowhere. Without a usable Session folder there is no PID file and no heartbeat, and outside
  any workspace nothing is written in the start directory while a temporary folder can be written.
- An empty PID file that a launcher left when it died is removed once it is more than five minutes old.
- An `ivy_verify` on an action that Ivy does not export (`unknown_action`) is treated as a refused call: the text says
  to correct the name, and no retry is suggested.
- The toolkit's references give `ivy_extract_requirements` the tier that the engine applies, `fast`, and a test
  compares both references with the engine.
- The texts of `/set-workspace` give the starter workspace group its present name, `new_prot`.

### Security
- **No text from outside reaches Python as source.** `scripts/workspace-common.sh` pasted paths and the content of
  `/tmp/ivy-session-<hash>.id` into the programs it gave to Python, so another user of the machine could run code
  through a planted file. Each program is now fixed text that gets its values as arguments, and Python no longer takes
  modules from the folder a server starts in, nor in the commands that the skills give.
- **A file in a folder that all users can write to is read only when it is yours.** The session id file, the port file
  and the Language Server pointer in the temporary folder are read only when they are regular files of the same user
  that have no second name, and an id only when it is a plain name; they are written without following a link. On a
  computer that you share with other users, set `IVY_LSP_RUNTIME_DIR` to a folder that only you can open. A folder for
  logs that another user placed there is passed over.
- **A folder that all users can write to is not taken for a workspace, and the launchers and hooks run nothing from
  it**, with or without the sticky bit of `/tmp`. The search for a workspace, a checkout, an engine or a `.venv` passes
  it over, and a checkout that stands in it counts only when that is your own, your own link to a folder of yours, or a
  real folder of root's, which another user cannot normally make. A link or a file of root's does not count. The
  same holds for each folder above the checkout that stands in an open folder. A root that you name is asked on the path
  as you write it and as it really is, not at links in between; one with `..` directly behind a link is not used to find
  code, and the log says so; the same holds for the program folder of an engine that `IVY_LSP_DEV_ROOT` names. A session that starts in a folder through a link starts in the real folder, whoever
  made the link. For the engine and Serena the launchers look above the real folder first and then above the link, where
  the same rule holds. The workspace itself is looked for above the real folder: when it lies above the link, name it in
  `IVY_WORKSPACE_ROOT`. The launchers look at the checkout, its `ivy`, the engine and its `ivy_lsp`, Serena and its `src`, and the program
  folders (`.venv` and `.venv-3.11`, their `bin` and the program in it). They do not look at what lies deeper. The
  server still gets the folder that the session starts in as its place to work. The launcher's log names what was not
  used, or says that `find`, which the check needs, is missing. A link of your own
  that stands in a closed folder below the checkout is followed when it leads to a closed folder, so know who owns the
  place that it leads to. If your own workspace is such a folder, close it with `chmod o-w <folder>`.
- **A way out for a drive that shows every folder as open**, only where nobody else can really write: set
  `IVY_WORKSPACE_ROOT` to the folder that holds `protocol-testing/` or `.ivyworkspace`. Of the folders above only those
  of another user are then refused, and a folder that goes on `PATH` or `PYTHONPATH` also when anything directly in it
  is another user's. On a drive that shows another owner than you for everything, this does not help. Nor does it when
  the checkout, or a folder above it, is another user's in an open folder: the launcher's log then says so.
- **A git call that only reads starts no file system monitor**, a command that a repository's own configuration can
  name, and asks no bare repository. A clone can hold a folder that git takes for one, and the configuration in it can
  name any command. That holds for the hooks, the launchers, the status line and the snapshot script.
- **A link that a repository brought along does not lead the log folder out of the workspace.** When `.observability` or
  a folder in it is a symbolic link that git holds, and it leads out, the session's files go to the temporary folder, as
  they do without a workspace. The engine writes to the same folder. A link that you made yourself is followed; when
  git gives no answer, the link is not followed. The index `by-start` is not used when it is a link, and the record
  of removed folders is not written through one.
- **A citation is not resolved through a link that leads out of a protocol's own `.panther-ivy/`**, nor through one that
  the repository brought along and that leads out of the workspace, and the text of a prompt or an output is not stored
  behind such a link. The plugin's hooks still read and write the journal, the active workflow, tickets and records
  behind it. The ivy-tools server refuses them and names the link, so put the folder itself in the link's place. A
  citation gives a commit by its id only.
- **The log of a launch without a session is a new file.** Its name in `/tmp` could be foreseen, and a link put there
  first sent the lines into another file.
- The lines that the session start writes to Claude Code's environment file quote every value for the shell.

### Migration notes
- **Claude Code 2.1.271 or later is needed.** An older one cannot load the plugin, because the option
  `performance_profile` offers fixed choices.
- **`uv` and Python 3.11 are needed.** Run `uv python install 3.11` once: the hooks never download Python, and without
  it no hook runs. Their first start needs the network for two small packages.
- **Finish or clear a workflow that is still open before you update.** The workflow `scaffold` is now `build`, and a
  record with the old name is reported as malformed. Start again with `/ivy build <protocol>`.
- **Choose your workspace again** with `/set-workspace`, or set the option `starting_workspace`. The choice that was
  stored once for the whole checkout is no longer read.
- **Models are prepared at the first call that needs one**, not when the server starts. Turn on `enable_prewarm_model`
  and `enable_prewarm_graph` for the old behaviour.
- **Log folders stay until together they exceed 10 GB**, no longer for 7 days. `session_folders_cap_gb` sets the limit.
- The options `statusline_mode` and `statusline_debug` are gone. Set `PANTHER_IVY_STATUSLINE_MODE` and
  `PANTHER_IVY_STATUSLINE_DEBUG` under `env` in your `settings.json`.
- **Reconnect `ivy-tools` with `/mcp` in every session that is open during the update.** An MCP server keeps the
  engine it was started with. One from before this release ignores the parameter `action` of `ivy_index`, so a check
  or a stop would start a build. The changes to `hooks.json`, `.mcp.json` and `.lsp.json` take effect at the next
  session start or plugin reload: until then an open session keeps its old hook commands and its Language Server.
- **Build every stored index again**, with `ivy_index(protocol="all")` or in a shell. The engine reads format 37
  alone. Until then an index reads `stale_major`, and a server reads the sources instead.
- `set_active_workflow()` no longer accepts `invocation_depth` or `caller` keyword arguments. Callers that passed them hit `TypeError`; they should drop the arguments.
- A stored `active-workflow` YAML file from a prior session that still contains `invocation_depth` and `caller` is tolerated: the unknown keys are dropped with a one-shot WARN on `sys.stderr`. No migration script is required.
- `pending_dispatch` TTL: pending-dispatch entries older than the 2-hour staleness threshold (the same threshold as `active-workflow`) are ignored by navigate's Phase 1 Step 2c. A stalled chain left over from a prior session is not resumed silently.

## [0.11.0] — 2026-04-28 — Orchestrator refactor (approach E)

### Added
- `skills/ivy/` orchestrator skill (single entry point).
- 6 workflow ops-skills (`triage-ops`, `scaffold-ops`, `refine-ops`, `experiment-ops`, `review-ops`, `meta-self-mod-ops`).
- 6 workflow specialist agents (`ivy-{triage,builder,refiner,experimenter,reviewer,meta}-agent`).
- 3 gate-critic agents (`g-plan-critic`, `g-fidelity-critic`, `g-knowledge-critic`).
- `scripts/migrate-active-workflow.sh` one-shot YAML schema migration.
- `systemMessage` output key on every kept hook with non-trivial output (Phase D table).

### Changed
- 7 `knowledge-*` skills renamed to bare names (`ivy-toolkit`, `ivy-syntax`, etc.) and restructured to thin SKILL.md (≤80 LOC) + on-demand references/.
- Hook footprint slimmed from 34 to 28 scripts.
- Rewrote directives in 4 gate-firing scripts (dropped reflection-patterns reference, renamed workflow filter).
- `check-workspace-scope.py` deny message uses `ivy_workspace` MCP tool.
- `inject-using-plugin.sh` primer points at `panther-ivy-plugin:ivy` orchestrator.
- 5 of 13 `.claude/rules/` rewritten (iron-laws, gap-markers, output-style, postuse-hook-ordering, skill-conventions).

### Removed
- `routing-rules.json` (programmatic dispatch deprecated; orchestrator description owns activation).
- 6 hook scripts (`compose-style`, `route-user-prompt`, `track-workflow-skill`, `auto-load-skill-references`, `interaction-checkpoint`, `tip-shown`) → `.backup/2026-04-28/`.
- 5 commands (`nct-check`, `nct-compile`, `nct-learn`, `nct-model-info`, `nct-observability`).
- 3 output styles (`ivy-default`, `ivy-audit`, output-styles/README.md).
- 11 deprecated skills (`workflow-*`, `cross-cutting-*`, `meta-using-panther-ivy-plugin`, `meta-plugin-self-mod`) → `.backup/2026-04-28/skills/`.
- 4 deprecated specialist agents (`spec-analyst`, `model-reviewer`, `traceability-agent`, `plugin-conventions-reviewer`) → `.backup/2026-04-28/agents/`.

### Migration notes
- Run `scripts/migrate-active-workflow.sh <protocol-testing-root>` once to rewrite `.panther-ivy/active-workflow` files from `workflow: workflow-verify` schema to `workflow: verify`.
- Workspace scope via `ivy_workspace(action='set'|'clear', group='<name>')` MCP tool, not slash commands. [This release shipped that parameter as `target=`; it was renamed and split in the scope-name consolidation of 0.12.0, above.] Workflow tracking via `ivy_workflow_state(action='set', workflow='<name>', phase='<phase>', protocol='<name>')` MCP tool (separate from `ivy_workspace`).
- Stale `panther-ivy-plugin 2/` duplicate tree left untouched per the standing memory rule on backup retention.

## [0.10.0] — 2026-04-21

### Removed
- `ivy-lsp` plugin entry. The Ivy LSP is already declared in this plugin's own `.lsp.json`; the duplicate entry was incomplete (no `plugin.json`, missing launcher `lsp-start.sh`) and has been dropped from `marketplace.json`.
- `session-retrospective` skill. Its behavior is merged into `knowledge-capture`, which is now user-invocable.

### Changed
- `knowledge-capture` is now user-invocable and covers both session learning capture and skill/reference auditing. All existing workflow phases and `/nct-learn` continue to load this skill unchanged.
- Workflow-state lookups in hook scripts now use the new `WorkflowContext.current()` classmethod on `hooks/scripts/workflow_state.py`. The underlying primitives (`find_protocol_dir`, `get_active_workflow`) are unchanged. Note: `current()` returns `None` when the active-workflow YAML is missing the required `workflow` or `phase` keys, even if `find_protocol_dir` resolves — this protects callers from partial/corrupt state files. Unknown YAML keys are silently dropped so schema additions don't crash the dataclass.
- Plugin version is now declared only in `.claude-plugin/plugin.json`. The marketplace entry no longer sets a `version` field, per the Claude Code plugin docs' recommendation to avoid silent drift.

### Not addressed
- Known reliability issues flagged in `REVIEW.md` (shell quoting in `scripts/workspace-common.sh`, `cleanup-ivy-lsp.sh` session-isolation bug, 8 failing tests, wider skill audit) remain open. They will be handled in a follow-up reliability-hardening release.
