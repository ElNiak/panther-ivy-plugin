# bgp-clean-layer fixture

Minimal BGP layer chain: three small layers to try a verification on.

## Contents

- `bgp_header_message.ivy` — BGP header layer (RFC 4271 Section 4.1)
- `bgp_open_message.ivy` — OPEN message layer (RFC 4271 Section 4.2)
- `bgp_keepalive_message.ivy` — KEEPALIVE layer (RFC 4271 Section 4.4)

The three files together exercise the header to (open + keepalive) chain — the smallest BGP slice that supports a verify Phase 4 / G4 SOUND outcome.

## Source

Files were copied, without modification, from
`panther/plugins/services/testers/panther_ivy/protocol-testing/bgp/bgp_stack/`
and are kept here as a stable copy; the live files have changed since.
