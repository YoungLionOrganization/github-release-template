# github-release-template · architecture

Inspected [a2448d010b](https://github.com/YoungLionOrganization/github-release-template/commit/a2448d010beacaa142c06232bbb5f6a1a6ffb8a3) on main. Read [agent rules](AGENTS.md) before editing. Use the IDs in the [roadmap](ROADMAP.md#verification-plan) to select the relevant section.

## System boundary

A reusable platform workflow builds the sample CLI. A separate workflow assembles immutable candidate artifacts. Publication consumes a selected build run. The packages worker routes download requests.

**Local references** — [releases/release.py](releases/release.py), [packages/worker.js](packages/worker.js).

**Verification entry point** — Validate release metadata with releases/release.py, run the CMake tests and exercise candidate validation without publishing.

Each section identifies the implementation or distribution surface and the behavior to preserve. The two checks are acceptance criteria. They do not certify the baseline.

## 1. Target matrix

[.github/workflows/platform-build.yml](.github/workflows/platform-build.yml) · [src/main.cpp](src/main.cpp)

The same platform definition serves CI and packaging across three OS families and two CPU architectures.

### 1.1 Baseline

Compare all six expected artifacts with the actual target matrix.

### 1.2 Boundary case

Flag an artifact whose executable architecture disagrees with its label.

## 2. Candidate integrity

[releases/release.py](releases/release.py) · [.github/workflows/publish-release.yml](.github/workflows/publish-release.yml)

A run ID, source revision, sizes and digests identify the candidate under review.

### 2.1 Baseline

Validate a complete candidate in the non-publishing path.

### 2.2 Boundary case

Change one byte in a test archive and require validation to stop.

## 3. Download routing

[packages/worker.js](packages/worker.js)

Routing must work independently of optional download analytics.

### 3.1 Baseline

Resolve two configured repositories with analytics disabled.

### 3.2 Boundary case

Check an unknown repository cannot inherit another repository’s destination.
