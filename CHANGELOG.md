# Changelog

Changes you would notice as someone who runs this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- A message that names only a week no longer replaces an exact planning date in that week.
- Inspection holds and releases apply to a quantity, not the whole order.
- Alternates no longer include stock that is reserved, needed elsewhere, or of the wrong revision.
- Claims are rejected when the message gives another year, one date for both parts of a split, or no separate quantity.
- Forecasts give no date when nothing supports one, and a revised date is not delayed again.
- The spending cap holds across overlapping runs and failed calls.

### Added

- LangSmith tracing with common personal data masked, and optional OpenTelemetry traces, metrics, and logs.
- An early preview of an agent with two subagents that recommends which part to chase, which you can open in LangSmith Studio. It has not been compared with the baselines.
- A command that replays scenarios and compares warnings with and without supplier messages.
- Claim extraction from supplier messages, with a check against the quoted text and a spending cap.
- A forecast of when an order will arrive, with a range, and a command that scores it.
- A calculation of which operations cannot start, and which substitutes could cover them.
- A generator for an invented assembly line, its supplier messages, and a separate answer key.
- A new direction: early warning for parts shortages on an assembly line, with a proposal and evaluation rules.
- An MIT license.
- Issue and pull request templates, CI, a release workflow, and a contributing guide.
