# Synthetic voters

Live at https://simulacraamericana.com

Built by Cameron Feather: https://cameronfeather.com

Started in October 2026 and developed privately before this public release.

A page that replays American presidential elections and reruns them with one
thing changed: who could vote, who lived where, what people cared about, or
who was on the ballot.

Every election opens as it happened. A calibrated statistical backbone decides
the counts and reproduces the certified returns. Synthetic voters, interviewed
in both worlds, supply only within-person changes and the quotes. Every result
carries a confidence tier, and `DISCLOSURES.md` records what is assumed rather
than known.

Read `VALIDITY.md` for what the system can and cannot claim.

## Typed what-ifs: two agents and a person

Words the page doesn't recognise go to two tool-calling agents (Python, the
Messages API) and then to a person:

- **The research agent** (`simharness/agent.py`) compiles the words into a
  change, researches it, stages it, registers it, runs the interviews and builds
  the year's bundle, choosing the order itself.
- **The review agent** (`simharness/review.py`) reads the built bundle beside what
  is served, the compiled change, the evidence, the research agent's steps and the
  checks, and reports findings for the approver.
- **A person** approves or rejects each bundle (`run held`, `run approve`,
  `run reject`; in production `scripts/held.sh`). Nothing either agent builds goes
  live before that (`SIMULACRA_AGENT_PUBLISH=ask`).

Permission tiers are enforced in code, not the prompt: every tool has a tier
(read, spend, write, publish), each agent may call only its own tools in its own
tiers (the review agent: read only), and approval is a tier no agent has. Every
paid call of both agents is priced and counted against the text's ceiling and the
daily and monthly caps: the interviews and each review turn are priced before they
are sent and refused when they don't fit, and any stage that crosses the ceiling
stops the text there. Every model turn and
tool call is traced, and either agent's run can be replayed against a new model
from the recorded tool results. See `docs/harness/README.md`, "The research and
review agents".

## Layout

| Path | What |
|---|---|
| `src/` | The SvelteKit page (TypeScript, Svelte 5) and the robot narrator (`src/lib/robot`) |
| `serve/` | The API server: serves the published per-year bundles under `/api/simulacra` |
| `simharness/` | The simulation harness (Python): backbone, interviews, what-ifs, evaluation, the research and review agents |
| `tests/` | Harness tests (pytest). Page and server tests sit next to their code (vitest) |
| `configs/`, `profiles/`, `whatifs/` | Run configs, per-election profiles, compiled what-ifs and their evidence |
| `METHOD.md`, `EVAL.md` | How the backbone works, and the 1920 prototype's results, failures included |
| `VALIDITY.md`, `DISCLOSURES.md` | What the system can claim, and the log of every known flaw |
| `docs/harness/README.md` | Running the harness: stages, typed what-ifs, interview runs |

## Run it

```sh
pnpm install
pnpm serve          # API on :8787
pnpm dev            # page on :5173, proxies /api to :8787
```

`?sample=1` runs the page on an invented stand-in model, with no server, and
`?year=1896` opens a given year. `pnpm tsx scripts/model-check.ts` prints the
stand-in model's outcome for every story what-if.

## Checks

```sh
pnpm lint && pnpm check && pnpm size && pnpm test
python -m pip install -e '.[test]' && python -m pytest -q
```

The rules every change follows are in `AGENTS.md`, and the vocabulary is in `CONTEXT.md`.
