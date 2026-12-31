# Changelog

Changes you would notice as someone who runs this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- An agent with two subagents that recommends which part to chase, which you can open in LangSmith Studio.
- A command that replays scenarios and compares warnings with and without supplier messages.
- Claim extraction from supplier messages, with a check against the quoted text and a spending cap.
- A forecast of when an order will arrive, with a range, and a command that scores it.
- A calculation of which operations cannot start, and which substitutes could cover them.
- A generator for an invented assembly line, its supplier messages, and a separate answer key.
- A new direction: early warning for parts shortages on an assembly line, with a proposal and evaluation rules.
- An MIT license.
- Issue and pull request templates, CI, a release workflow, and a contributing guide.
