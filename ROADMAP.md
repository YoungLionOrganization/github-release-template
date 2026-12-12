# github-release-template · roadmap

## Proposed delivery order

Use the linked checks to identify gaps first. If the current implementation already passes, record the evidence and skip the change. These proposals carry no release commitment.

1. Keep CI and artifact workflows on one target matrix. [Checks 1.1 and 1.2](ARCHITECTURE.md#L15-L27)
2. Bind validation output to a single source and run ID. [Checks 2.1 and 2.2](ARCHITECTURE.md#L29-L41)
3. Exercise repository routing with analytics both enabled and disabled. [Checks 3.1 and 3.2](ARCHITECTURE.md#L43-L55)

## Verification plan

Baseline `a2448d010b`. Read the [architecture preamble](ARCHITECTURE.md#system-boundary) and [agent rules](AGENTS.md). These proposed checks track evidence separately from feature delivery. Existing release plans and policies retain their priority.

Start with 1.1. Use its baseline for downstream comparisons. Within each group establish the normal case before the edge case. Record revision, environment, path, input and observed result beside each completed leaf. Keep partial work open and add child IDs without renumbering. Recheck parents after every change.

- [ ] 1.0 Target matrix — [contract](ARCHITECTURE.md#L15-L19)
  - [ ] 1.1 Compare all six expected artifacts with the actual target matrix. [Evidence criteria](ARCHITECTURE.md#L21-L23)
  - [ ] 1.2 Flag an artifact whose executable architecture disagrees with its label. [Evidence criteria](ARCHITECTURE.md#L25-L27)

- [ ] 2.0 Candidate integrity — [contract](ARCHITECTURE.md#L29-L33)
  - [ ] 2.1 Validate a complete candidate in the non-publishing path. [Evidence criteria](ARCHITECTURE.md#L35-L37)
  - [ ] 2.2 Change one byte in a test archive and require validation to stop. [Evidence criteria](ARCHITECTURE.md#L39-L41)

- [ ] 3.0 Download routing — [contract](ARCHITECTURE.md#L43-L47)
  - [ ] 3.1 Resolve two configured repositories with analytics disabled. [Evidence criteria](ARCHITECTURE.md#L49-L51)
  - [ ] 3.2 Check an unknown repository cannot inherit another repository’s destination. [Evidence criteria](ARCHITECTURE.md#L53-L55)
