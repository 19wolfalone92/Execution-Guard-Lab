# Execution Guard Lab

Independent bounded deterministic computation and verification service for ChatGPT MCP.

**Production: 1.0.3. Candidate: 1.0.4 (unpublished; draft PR #2; release HOLD).**
The production statement is scoped to the most recent direct health observation on 2026-12-02, not a continuous deployment assertion. Do not deploy or merge on the basis of local tests alone.

## Current implementation

The supported native Sites path is [`sites/`](sites/README.md): CPython 3.13.17 compiled to WebAssembly, WASI, JavaScript Worker, 23 bounded Python functions and 3 native diagnostics. There is no arbitrary code execution, remote filesystem, network access from the computation registry, or persistent project memory. Access is private through the authorized Sites gateway. Admission is transactional D1, four active operations and 160 admissions/60 seconds. RUNNING is never reclaimed by time alone.

- [Tool catalog and input/output schemas](sites/worker/catalog.json) (23 core tools; three diagnostics in `sites/worker/handler.js`).
- [Native architecture, build and integration](sites/README.md).
- [Precision and MCP number representation](sites/PRECISION.md).
- [Security, recovery, release evidence and rollback gates](sites/OPERATIONS.md).
- [Candidate changelog](sites/CHANGELOG.md).
- [Pinned dependencies](sites/runtime/deps.json), [source validation](sites/scripts/verify-source.py), [CI](.github/workflows/native-sites.yml).

Build in the documented Linux x86-64, Python 3.13.17 / Node 24 environment. Existing native CI tests source identity, schema equivalence, real reactor and MCP transport. The local and historical tests do not establish hosted ACL, termination authority, D1 recovery or rollback.

`lab.py`, `extensions.py` and `integrated/core/src/optimized.py` are canonical sources; the native guest mirrors them. Earlier local, HTTP, OAuth, and cloud-runtime files and reports are historical unless explicitly qualified for the native Sites path. The historical 0.3.0 root README is preserved in [the previous revision](https://github.com/19wolfalone92/Execution-Guard-Lab/blob/5ccf090a3d89e2b35014bf2ed64db93ffcc169d1/README.md). Historical acceptance files and manifests must not be interpreted as current release approval.

## Trust model

Lab verifies supplied values and content integrity. Matching hashes or declared PASS statuses do not prove external execution. Obtain current CI/runtime evidence independently through an authorized connector; pin the repository, commit/tree and run identity; verify the artifact bytes; then record the scoped findings in Execution Guard Pro. Unverified mandatory criteria block release. See `sites/OPERATIONS.md`.
