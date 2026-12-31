# Framing a determination question

The question recorder writes the user's answer as a **determination** only when the question call
carries a **framing**: which of the call's questions are determinations, and for each one its
subject, its home and how it relates to earlier rulings. Without one, the answer is an ordinary
question row and nothing later can cite it as the user's ruling.

The orchestrator body, § Asking the user a determination question, holds the minimal framing. Read
this file when the question supersedes, withdraws or corrects an earlier determination, re-asks an
earlier ruling, offers a "Leave open" option, states an open discrepancy, or carries citations or
gaps.

## Contents

- Where the framing goes
- The keys
- Citation pointers
- What the recorder does with it
- Examples: a specification question beside a routing one; a ruling given in prose; a re-ask; an
  open discrepancy with "Leave open" and a gap; a supersession that may withdraw; a correction

## Where the framing goes

The framing is one JSON object, serialized to a string, in the question tool's `metadata.source`:

```text
AskUserQuestion(questions=[...], metadata={"source": "<the framing as a JSON string>"})
```

It holds one entry per question of the call that is a determination. A question with no entry is an
ordinary question, so one call may ask a determination question beside a routing one. A call that
asks no determination question carries no `metadata`.

## The keys

| Key | Level | Rule |
|---|---|---|
| `framing_version` | top | Required, `1`. Absent or any other value: the call has no framing at all. |
| `questions` | top | The entries. An entry's presence makes its question a determination. |
| `index` | entry | Required. The question's 0-based position in the call. Out of range, or named by two entries: that question is unframed. |
| `subject` | entry | Required. `{kind, value[, file]}`. `kind` is `requirement_tag` (`value` a tag such as `rfc4271:6.8`), `file_symbol` (`value` a symbol, `file` the file that declares it) or `plugin_topic` (`value` the topic). `file` is relative to the workspace root, `protocol-testing/<protocol>/…` (absolute only for a file outside it). A `file` in another form is placed: as given, then from its last `protocol-testing/` segment, then under `protocol-testing/`, the first that names a file being stored in that form, and the clause says `subject file placed from '<given>' as '<stored>'`; one no candidate names is written as given with a null stamp, and the clause and the asker's context say so. A `file` citation's `path` is placed the same way, through the resolver. Name `file` beside a requirement tag or a symbol: the recorder stamps that file's commit, and without it the source version is not stamped. When you have not read the file that carries the tag, Grep the tag under `protocol-testing/<protocol>/` first. |
| `home` | entry | A protocol name or `plugin`. Name it every time: absent, the home whose workflow flag this session owns is used, and a session that owns none has the question skipped with a warning. |
| `summary` | entry | Optional. The pointer row's one-line gist. Absent, it is `<header>: <answer>`. Never the rationale. |
| `open_discrepancy` | entry | Optional. A conflict you noticed and the user may leave open. State it in the question text too, so the user sees it before answering. |
| `leave_open` | entry | Optional. The label of an option, exactly as on the card, that leaves the question open. Picking it writes no determination and opens a question ticket; the choice may be settled later. |
| `recommended` | entry | Optional. Mark the recommended option on the card with the `(Recommended)` suffix and leave this key out. Given, it names that option's text without the suffix; the card's mark wins a disagreement and the line warns. |
| `citations` | entry | Optional. `[{kind, pointer[, note]}]`, the evidence the question rests on (pointers below). A malformed citation is dropped and named; the determination is still written. |
| `gaps` | entry | Optional. `[text, …]`. Each text opens one question ticket, for something the answer leaves undecided. |
| `reask` | entry | Optional. `{row_id, home}` for a row of a home's Question history, or `{row_id, log}` for a row of another session's Question record (`log` is that session's id). Kept as a citation only when this question reproduces the old one. |
| `supersedes` | entry | Optional. Determination ids (`d-` and 12 hex characters), heads of the same home: the answer writes one determination superseding each. |
| `withdraw` | entry | Optional, only beside `supersedes`. The label of the option that withdraws every target instead; picking it writes no determination. |
| `correct` | entry | Optional. `{determination_id, option_label}`. Picking that option replaces the target's subject with this entry's `subject`; any other answer writes nothing. Never beside `supersedes` or `withdraw`. |

## Citation pointers

| Citation kind | Pointer keys |
|---|---|
| `file` | `path`; optionally `commit`, `lines`, `dirty`, `digest` |
| `journal_row` | `home`, `event_id` |
| `determination` | `home`, `id` |
| `question_record` | `row_id`; optionally `log` or `home` |
| `preserved_output` | `digest`, `size`, `sub_kind` |

## What the recorder does with it

- **The card is what the user saw.** Each option's label (without the `(Recommended)` suffix) is the
  alternative's text and its description is the argument made for it. The recorded answer drops the
  suffix.
- **The user's own words.** Text typed into "Other" is recorded as the user's own answer; a note on
  the answer is the rationale, "not given" when there is none.
- **A fault costs only its question.** A source that is not JSON, not an object or not version 1
  leaves the whole call unframed. Any other fault leaves only that question unframed; a key the
  table does not name is named on the line and dropped.
- **The `[ivy-question]` line** that follows the answer names each determination and ticket written,
  and every part of the framing it could not read.
- **A remote answer keeps the framing.** An answer given through Remote Control reaches the
  recorder without `metadata`. Before the question was shown, the recorder kept the call's input as
  issued, framing included, and it frames the answer from that, so the user may answer a framed
  question in the local terminal or through Remote Control. Only when nothing was kept does it look
  in the call's own transcript row, which on a Remote Control answer has been seen not to be
  readable yet; the question is then recorded as an ordinary one, and the `[ivy-question]` line says
  why.

## Examples

Each example below is the call's `questions` and the framing for them; the framing is what goes,
serialized, into `metadata.source`.

**A specification question beside a routing one.** Only the first question is a determination, so
the framing has one entry. It names a summary and cites the clause it rests on.

```json
{
  "questions": [
    {
      "question": "When two BGP connections to the same peer collide, which one does the model keep?",
      "header": "Collision",
      "multiSelect": false,
      "options": [
        {"label": "Higher BGP Identifier (Recommended)", "description": "RFC 4271 §6.8 keeps the connection opened by the speaker with the higher BGP Identifier."},
        {"label": "Newer connection", "description": "Keeps the connection whose OPEN arrived last; simpler, not what §6.8 says."}
      ]
    },
    {
      "question": "Verify the model now, or keep building first?",
      "header": "Next",
      "multiSelect": false,
      "options": [
        {"label": "Verify now", "description": "Dispatch the refiner on bgp."},
        {"label": "Keep building", "description": "Dispatch the builder for the next layer."}
      ]
    }
  ],
  "framing": {
    "framing_version": 1,
    "questions": [
      {
        "index": 0,
        "subject": {"kind": "requirement_tag", "value": "rfc4271:6.8", "file": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"},
        "home": "bgp",
        "summary": "Collision: keep the connection of the higher BGP Identifier",
        "citations": [
          {"kind": "file", "pointer": {"path": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"}, "note": "collision_detect returns the loser"}
        ]
      }
    ]
  }
}
```

**A ruling the user gave in prose.** The user said it in a message; echo it back as a confirmation
with the alternatives you see, so the answer, not your reading of the message, is the ruling.

```json
{
  "questions": [
    {
      "question": "You said a collision is resolved inside collision_detect, not by a separate action. Record that as your ruling?",
      "header": "Confirm",
      "multiSelect": false,
      "options": [
        {"label": "Yes, inside collision_detect (Recommended)", "description": "As you said it."},
        {"label": "No, a separate action", "description": "collision_resolved stays the place that settles it."}
      ]
    }
  ],
  "framing": {
    "framing_version": 1,
    "questions": [
      {
        "index": 0,
        "subject": {"kind": "file_symbol", "value": "collision_detect", "file": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"},
        "home": "bgp"
      }
    ]
  }
}
```

**A re-ask of an earlier ruling.** The user ruled before the record existed. Reproduce the old
question as the user saw it, with its alternatives, their arguments and its recommended mark, and
quote the user's old notes in the question text; add no recommendation of your own. `reask` names
the row the old question is in.

```json
{
  "questions": [
    {
      "question": "Earlier you ruled on the hold timer floor, with the note \"three seconds, as the RFC says\". Does that ruling stand?",
      "header": "Hold timer",
      "multiSelect": false,
      "options": [
        {"label": "Three seconds (Recommended)", "description": "A non-zero Hold Time below three seconds is refused, as RFC 4271 §4.2 requires."},
        {"label": "Any non-zero value", "description": "Accepts what the implementation sends."}
      ]
    }
  ],
  "framing": {
    "framing_version": 1,
    "questions": [
      {
        "index": 0,
        "subject": {"kind": "requirement_tag", "value": "rfc4271:4.2", "file": "protocol-testing/bgp/bgp_stack/bgp_open_message.ivy"},
        "home": "bgp",
        "recommended": "Three seconds",
        "reask": {"row_id": "9166bf414e18", "home": "bgp"}
      }
    ]
  }
}
```

**An open discrepancy, "Leave open" and a gap.** The question states the conflict, so the user sees
it before answering; "Leave open" writes no determination and opens a question ticket; the gap opens
a ticket whatever the answer.

```json
{
  "questions": [
    {
      "question": "The model latches second_open_seen on any second OPEN, but RFC 4271 §6.8 speaks only of an OPEN on a colliding connection. Narrow the latch to collisions?",
      "header": "Second OPEN",
      "multiSelect": false,
      "options": [
        {"label": "Narrow it (Recommended)", "description": "Latch only when the OPEN arrives on a colliding connection."},
        {"label": "Keep it wide", "description": "Any second OPEN latches, as the model does today."},
        {"label": "Leave open", "description": "Decide later; a question ticket holds it."}
      ]
    }
  ],
  "framing": {
    "framing_version": 1,
    "questions": [
      {
        "index": 0,
        "subject": {"kind": "requirement_tag", "value": "rfc4271:6.8", "file": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"},
        "home": "bgp",
        "open_discrepancy": "The latch is wider than the clause it cites.",
        "leave_open": "Leave open",
        "gaps": ["Which NOTIFICATION subcode the losing connection is closed with."]
      }
    ]
  }
}
```

**A supersession that may withdraw.** The answer replaces an earlier determination; one option
withdraws it instead. Cite the determination you are replacing.

```json
{
  "questions": [
    {
      "question": "Your earlier ruling keeps the newer connection on a collision. RFC 4271 §6.8 keeps the higher BGP Identifier. Replace the ruling?",
      "header": "Replace",
      "multiSelect": false,
      "options": [
        {"label": "Higher BGP Identifier (Recommended)", "description": "Supersede the ruling with what §6.8 says."},
        {"label": "Withdraw the ruling", "description": "No ruling on collisions until one is made."}
      ]
    }
  ],
  "framing": {
    "framing_version": 1,
    "questions": [
      {
        "index": 0,
        "subject": {"kind": "requirement_tag", "value": "rfc4271:6.8", "file": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"},
        "home": "bgp",
        "supersedes": ["d-3f2a9c1b7e40"],
        "withdraw": "Withdraw the ruling",
        "citations": [
          {"kind": "determination", "pointer": {"home": "bgp", "id": "d-3f2a9c1b7e40"}},
          {"kind": "journal_row", "pointer": {"home": "bgp", "event_id": "fd946308b27e"}}
        ]
      }
    ]
  }
}
```

**A correction of a subject.** The ruling stands; it was filed under the wrong subject. Only the
option the entry names applies the correction.

```json
{
  "questions": [
    {
      "question": "The collision ruling is filed under rfc4271:6.7. It concerns §6.8. Correct its subject?",
      "header": "Subject",
      "multiSelect": false,
      "options": [
        {"label": "Correct it to 6.8 (Recommended)", "description": "The ruling's subject becomes rfc4271:6.8."},
        {"label": "Leave the subject", "description": "Nothing changes."}
      ]
    }
  ],
  "framing": {
    "framing_version": 1,
    "questions": [
      {
        "index": 0,
        "subject": {"kind": "requirement_tag", "value": "rfc4271:6.8", "file": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"},
        "home": "bgp",
        "correct": {"determination_id": "d-3f2a9c1b7e40", "option_label": "Correct it to 6.8 (Recommended)"}
      }
    ]
  }
}
```
