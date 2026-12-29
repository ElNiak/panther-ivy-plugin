---
name: propagation-patterns
description: "Use when propagating field or variant changes across Ivy spec layers. Provides type-change impact analysis patterns and Ivy-to-C++ encoding tables."
user-invocable: false
---

# Propagation Patterns

**Type:** flexible — adapt principles to context.

**Journal:** read-only knowledge skill. Per `.claude/rules/journaling-contract.md` §1, this skill does NOT write to `.panther-ivy/workflow-journal.yaml`; the orchestrator and the 6 ops-skills (scaffold-ops / refine-ops / experiment-ops / review-ops / triage-ops / meta-self-mod-ops) are the writer surfaces.

Use this skill when propagating an Ivy type change to serializer/deserializer state machines. It provides the exact C++ patterns, encoding conventions, and asymmetry warnings needed to generate correct edits.

## Authority Rule

The `ivy_propagation(mode="impact", ...)` tool output is the **single source of truth** for which files to edit. When its `warnings`, which open the reply, count files outside the active workspace, clear the workspace (`ivy_workspace(action="clear")`) and ask again before editing: those files are not in the answer. Set the workspace again after that answer. Do the same when the call is refused with `no_files_matched` and the text says `filtered to the active workspace` or `in the active workspace`. This skill does not independently classify files.

- Only edit files listed in `auto_propagate`. Never edit `manual_review` or `unaffected` files.
- For each `manual_review` file, present its `reason` string to the user before proceeding.
- For hardcoded constants encountered during editing, always warn the user even if the file
  is in `auto_propagate` — `ivyc` cannot validate a semantic constant.

<!-- Inlined 2026-09-09 from .claude/rules/propagation-authority.md, whose `**/*.ivy`,
     `**/*.cpp` and `**/*.h` globs resolve plugin-root-relative and so never matched a real
     model or serializer. The skill body is delivered on invocation; the glob was not. -->

## Ivy Type-to-C++ Encoding Table

| Ivy Type | Byte Count | Ser Method | Deser Method | State Name Convention |
|---|---|---|---|---|
| `byte` | 1 | `setn(res, 1)` | `getn(res, 1)` | `{prot}_s_{field_name}` |
| `stream_data` / `cid` | variable | byte-by-byte loop via `data_remaining` | byte-by-byte loop via `data_remaining` | `{prot}_s_{field_name}` |
| `microseconds` / timestamp | 8 | `setn(res, 8)` | `getn(res, 8)` + check for `reverse_bytes` | `{prot}_s_{field_name}` |
| `pkt_num` / integer | 1-4 | `setn(res, N)` | `getn(res, N)` | `{prot}_s_{field_name}` |
| `frame.arr` | variable | `open_tag`/`close_tag` dispatch | `open_tag`/`close_tag` dispatch | `{prot}_s_payload` |

## Add-Field Pattern

To add a new scalar field to a struct type:

1. **Type definition file:** Add `field_name : ivy_type` to the struct body at the specified position.

2. **Serializer:** Add enum state `{prot}_s_{field_name}` to the enum. Add a `case` in `set()` that calls `setn(res, byte_count)` and transitions to the next state. Update the **preceding** state's transition target to point to the new state.

3. **Deserializer:** Mirror the serializer changes but use `getn(res, byte_count)` instead of `setn`. Check the existing deserializer for byte-order handling conventions (e.g., `reverse_bytes` for multi-byte fields) and apply the same convention to the new field.

4. **Hardcoded counters:** Check the deserializer for hardcoded payload length values (e.g., `payload_length = 12`) and fixed iteration caps (e.g., `current_ping_size == 5`). Adding a field changes the wire length, so these constants may need updating. `ivyc` compilation will NOT catch incorrect hardcoded values. Always flag these for the user. See `references/minip-examples.md` for the MiniP Add-Field worked example (enum, init-transition, new case, deserializer mirror).

## Add-Variant Pattern

To add a new frame variant to a variant type:

1. **Variant type definition file:** Add a new nested object inside the parent type's object block:
   ```ivy
   object {variant_name} = {
       variant this of {parent} = struct {
           field_name : field_type
       }
   }
   ```
   Note: Ivy uses `variant this of frame = struct { ... }` syntax, NOT `type this = struct { ... }` for variant members.

2. **Serializer `open_tag()`:** Add a new case for `tag == N` that sets `frame_type` to the wire type code and transitions to the variant's initial state. Add the variant's field states to the enum and `set()`.

3. **Deserializer `open_tag()`:** Add a new `if (frame_type == 0xNN)` branch that transitions to the variant's initial state and returns the tag index. Add the variant's field states to `get()`.

4. **Tag index rule:** Must be the next sequential integer after the last existing variant. The variant's declaration order in the Ivy source must match its tag integer in the C++ `open_tag()` dispatch.

5. **Iteration caps:** Check the deserializer for hardcoded iteration limits (e.g., `current_ping_size == 5`). Adding a new variant may require updating these caps. See `references/minip-examples.md` for the MiniP Add-Variant worked example (Ivy definition, tag dispatch in ser/deser, state transitions).

## Ser/Deser Asymmetry Warnings

These asymmetries apply across all protocols. Always check for them:

- **Not mirrors.** Serializer and deserializer are NOT symmetric. Always read both files before editing either one.
- **Byte-order handling.** Check for `reverse_bytes()` in the existing deserializer. If multi-byte fields use it, apply the same convention to new fields.
- **State count differences.** State counts may differ between ser and deser (e.g., QUIC: 55 ser states vs 53 deser states). Do not assume they match.
- **Counter management.** The `data_remaining` counter management differs between ser and deser for variable-length fields.
- **Hardcoded constants (MiniP-specific).** See `references/minip-examples.md` for the `payload_length = 12` and `current_ping_size == 5` semantic constants that `ivyc` cannot validate.

## Integration

- **LOADED BY:** build workflow (Phase 3 Write when a type change affects serializers across layers), refine workflow (Phase 6 Diagnose when a failure traces to an asymmetry between ser and deser).
- **CALLS:** `ivy_propagation` (impact mode) as the authoritative impact source — for the invocation shape, load the ivy-toolkit skill via `Skill(skill="panther-ivy-plugin:ivy-toolkit")` and consult its tool-invocation-examples reference.

**Related skills:**
- **`specification-patterns`** — 14-layer template and where serializer files sit in it.
- **`ivy-syntax`** — load this skill via the `Skill` tool and consult its `references/serializer-patterns.md` for the C++ state-machine internals.
- **`ivy-toolkit`** — `ivy_propagation` tool parameters.
