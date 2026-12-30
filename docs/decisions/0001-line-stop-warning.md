# Warn of line stops instead of predicting engine life

Status: accepted, December 30, 2026

## Context

The first plan predicted the remaining useful life of turbofan engines. The goal is an agent that shows an understanding of defense manufacturing on data that can be public. NASA's engine data has no parts, suppliers, or orders, and a life estimate alone leaves little for an agent to do.

## Options

| Option | Why not first |
|---|---|
| Turbofan remaining useful life | Mostly a forecasting model |
| Notices of discontinued parts | The notice states its own deadline, so there is little to predict |
| Contract clause flowdown | A contracts task more than a manufacturing one |
| **Line-stop early warning** | Chosen |

## Decision

Build an early warning for parts shortages on a made-up commercial engine assembly, and test whether supplier messages and agents add value over simpler approaches.

## Consequences

- All data is generated, so results show method, not real-world accuracy.
- [How results are judged](../evaluation.md) is fixed before the generator is written.
- Handling notices of discontinued parts can be added later as another kind of event.
