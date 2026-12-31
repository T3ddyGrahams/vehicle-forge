# Contributing to Vehicle Forge

Documentation, translations, synthetic fixtures, usability reports and testing are welcome alongside code changes. You can start without programming or reverse-engineering experience.

## Find and coordinate work

1. Read the [roadmap](ROADMAP.md) and check [open issues](https://github.com/zexrox/vehicle-forge/issues), [P0 issues](https://github.com/zexrox/vehicle-forge/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22priority%3A%20P0%22) and [good first issues](https://github.com/zexrox/vehicle-forge/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22good%20first%20issue%22). P0 is the immediate focus.
2. Before starting, check for an existing assignee, claim comment or linked PR. Comment on the issue with the part you want to take and your approach. Assignment is optional and requires your agreement.
3. Discuss larger changes on their tracking issue before implementation. Use Discord's **#💻・dev-discussion** channel for coordination and summarize decisions on GitHub Issues, where priorities and task status are tracked. Cross-link work in the [companion repository](https://github.com/zexrox/vise-forge/issues).

## Set up and test

Use [the build guide](docs/BUILD.md) and [developer exercise](docs/DEVELOPER.md). A prepared standard CPython 3.12–3.15 x64 environment is sufficient for Studio changes. Run `python tools/regression.py` there and add focused tests. Follow the separate encoder or native diagnostic requirements only for relevant changes. Native checks need [authorized local resources](docs/RESOURCES.md).

Keep the source export, history and CI free of dependency payloads, local approvals, game data and unreviewed binaries. Only the exact [starter](docs/WINDOWS_ENTRY.md) and [encoder](compiler/prebuilt/NOTICES.md) pins are approved [source ZIP exceptions](docs/DISTRIBUTION.md). Require reproducible builds, matching sources, license review and explicit maintainer approval for changes. Preserve credits and pinned inputs. Do not add a runner downloader, automatic host patch, Studio updater or implicit diagnostic dependency. Distinguish provider, executable, title build, component set, observed actions and outstanding work. Coordinate overlapping work with the assigned contributor. Update [the progress registry](docs/PROGRESS.md) using precise evidence.

Use original synthetic fixtures for portable checks. For compatibility reports, include the exact versions, runner fingerprint or pairing status where relevant, Startup ABI, title build, repro steps and sanitized logs. Separate offline checks from native results. Report sensitive defects through [private disclosure](SECURITY.md).

## Track development progress

When a change affects feature acceptance, update the [feature registry](docs/progress.json) with the specific criterion, verified state, linked regression method, issue or PR and documented native evidence where applicable. Read the [progress tracking guide](docs/PROGRESS.md) for calculation rules, validation states and local dashboard generation. Record regressions and unverified behavior explicitly. Issue closure and green CI alone do not establish native functionality.

## Submit a pull request

Fork this repository on GitHub, create a topic branch from the current `main` branch and open a PR against `main`. No collaborator invitation is needed to submit issues or pull requests. First-time contributor workflow runs may require maintainer approval. The normal merge process requires a review, passing Windows checks and resolved conversations. Keep the change focused, use existing code where practical and cover the affected behavior with a regression check. Link the issue, describe user-visible behavior and list exact test commands, results and gaps. Share a rollback plan for format or ABI changes. Review your staged diff before submitting and address Windows CI results or review feedback.

AI-assisted contributions are welcome. Review and understand the entire change, verify any generated claims, and test the behavior before submitting. Be ready to explain your implementation and its trade-offs.

Contribute only code and assets you have rights to submit under this repository's [GPL-3.0-only license](LICENSE). Preserve upstream notices and attribute adapted code. Keep proprietary game resources, extracted data, private paths, credentials and generated binaries out of commits, screenshots and logs.

## Alpha contributions

Start from the current default branch. Keep runner discovery separate from execution and preserve prior profiles. Include a small synthetic regression for the behavior you change. Explain how to reproduce it and which native checks remain open. See [the build guide](docs/BUILD.md) and [security policy](SECURITY.md).

### Alpha review

Use the [runner evidence levels](README.md#supported-runners) when reporting compatibility. Record the title, host, runtime, integration route and the last step actually observed. Use synthetic fixtures or the included example. Include a test that would fail on the old behavior. Keep update fixtures, generated installers and signing material out of contributions.
