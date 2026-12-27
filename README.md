# QueryPilot

A PostgreSQL index advisor that proves its recommendations. Rules and a fine-tuned LLM propose B-tree indexes, a learned ranker orders them, and a sandboxed Postgres measures whether they actually help.

**Models propose, Postgres decides.** Every speedup shown is measured; estimates are labelled as estimates.

Status: early development (phase 0). See [SPEC.md](SPEC.md) for the design and [docs/decisions.md](docs/decisions.md) for the reasoning behind it.

## Quick start

Requires Docker and [uv](https://docs.astral.sh/uv/).

```sh
make up       # start the app and sandbox databases
make check    # lint, type check, unit tests
```

## Licence

MIT
