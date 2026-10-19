# modcruise

Research cruise planning and execution. Pick stations, moorings, and towed sections on a map with
bathymetry, compute the schedule from a per-cruise time model, re-plan at sea when durations slip,
and serve a read-only map with the live ship position to everyone aboard. One application: the
shore plan is version one of the ship plan.

Status: library core under construction. Design in `docs/specs/`.

```sh
uv sync
uv run pytest
```
