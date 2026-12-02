# Native Sites changelog

## 1.0.4 — candidate, NOT PUBLISHED

- CP50–61: bounded completion retries after proven return/exception; retain fail-closed RUNNING; correct MCP metadata, admission errors and cache hints; preserve legacy gateway mode.
- CP69: prevent wide integer-token overflow by exponent-form numeric serialization with existing exact string; cover integral-valued float/exponent operands; preserve ordinary fractional behavior and 26-tool schema.
- CP69: exact rolling sums for long mixed/float windows, with independent Fraction oracle and per-window type compatibility.
- CP69: add boundary and compatibility tests, modernize current documentation and clarify independent evidence scope.
- Open release blockers: hosted termination authority, hosted MCP and ACL, complete consistent D1 backup/restore and hosted rollback. Do not release based on local CI.

## 1.0.3 — observed production

Fixed 23-function CPython WASM registry, 3 native diagnostics, D1 reservation and fencing, conservative active admission recovery, strict JSON and schema limits.
