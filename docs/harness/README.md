# Simulacra Americana harness

This is the simulation behind `/api/simulacra`. Its code and data sit at the repo
root (`simharness/`, `configs/`, `profiles/`, `whatifs/`, `extracts/`, `runs/`,
`serve/`); this README lives in `docs/harness/`, and the method documents stay
at the root.

- **The statistical backbone** decides the counts.
- **LLM agents** supply the counterfactual response and the quotes.

Read [`METHOD.md`](../../METHOD.md) first. Then read [`EVAL.md`](../../EVAL.md) (the 1920 prototype's results, failures included).

**[`VALIDITY.md`](../../VALIDITY.md)** takes stock of what the harness can and can't claim: contamination by the language model's knowledge, leakage, historical bias, the held-out checks that exist and the ones that don't, and the next steps in order.

**[`DISCLOSURES.md`](../../DISCLOSURES.md)** is the running log of every known inaccuracy and honesty flag.
Add to it the moment something is found.

Nothing here is imported by the page; the page reads bundles through the
server. The bundle's shape is `simharness.serialize.Bundle`, with a shared
example at `tests/fixtures/bundle.example.json`; the server's zod schema
(`serve/bundle.ts`) parses the same file, and the page's side of the contract
is `src/lib/simulacra/schemas.ts`.

## Layout

| Path | What |
|---|---|
| `simharness/config.py` | Run config. A run's id hashes the config and the data manifest. |
| `simharness/data.py` | Loaders for the cache (labels, census, franchise, corpus, platforms) |
| `simharness/backbone.py` | Turnout and choice by cell, 400 posterior draws, exact calibration |
| `simharness/whatifs.py` | The what-ifs: what each changes, its assumption, and the facts a counterfactual brief states |
| `simharness/cohorts.py`, `agents.py` | Agent cohorts (merge rule) and invented people drawn from them |
| `simharness/prompts.py` | The versioned prompts: blinded control, non-hypothetical counterfactual, probe, schemas |
| `simharness/agentlayer.py` | Every model request for a run |
| `simharness/llm.py` | Backends: `anthropic`, `anthropic-batch`, `transcript` |
| `simharness/paired.py` | Paired differences, cohort bias, the shrinkage |
| `simharness/quotes.py` | Quote selection and the stereotype audit |
| `simharness/aggregate.py`, `serialize.py` | Draws → states, EV and ranges → the page's shape |
| `simharness/evaluate.py`, `benchmarks.py` | The validation checks. Only these read held-out benchmarks. |
| `simharness/scenario.py` | Any typed what-if → a spec of one of five kinds (franchise, population, issue, event, candidate) with generic mechanics |
| `simharness/world.py` | The staging pass for a compiled what-if's world, and the audit of the interviews' reasoning (DISCLOSURES D33) |
| `simharness/evidence.py` | Historical evidence: web-search research, grounded extraction, source tiers, agreement, blend, confidence tiers |
| `simharness/intake.py` | Typed what-if intake: compile → research → register → run → `serve/bundles/`; the router's queue |
| `simharness/agent.py` | The research agent: the same stages as tools a model chooses, behind a permission gate; replay and approval |
| `simharness/review.py` | The review agent: a read-only tool-calling agent that reviews a built bundle before it is held or served |
| `simharness/trace.py` | Step-level traces of the agent (`sessions/traces/`), their summaries and retention |
| `simharness/agent_eval.py` | Golden tasks for the agent from the compiled what-ifs, scored field by field |
| `simharness/profiles.py` | Loads one profile per election (names, blinded descriptors, label letters, ballot wording, sources): 1920 and 1924 in code, the other 58 from `profiles/<year>.json` |
| `simharness/run.py` | The command line (`python3 -m simharness.run <stage>`) |
| `simharness/pipeline.py` | The stages: backbone, plan, ask, analyze, verify, dryrun, evaluate (`Run`) |
| `simharness/publish.py` | The publish stage: every what-if combination → the bundle |
| `serve/simulacra.ts`, `serve/index.ts` | The Express router that serves the bundles, and the server that mounts it at `/api/simulacra` next to the static page |
| `serve/bundles/<year>.json` | The bundles the server serves (`SIMULACRA_BUNDLES` overrides the folder) |
| `extracts/` | IPUMS extract definitions: we ship definitions, never microdata |
| `data/1920/` | The public 1920 inputs (census tables, returns, franchise, a held-out benchmark), so `SIMHARNESS_CACHE=data/1920` reruns the 1920 backbone and checks; licences and sources in its `PROVENANCE.md` |
| `runs/<id>/` | Everything a run wrote: config, fit, requests, answers, analysis, validation, `published/1920.json`. The repo keeps only `config.json`, `analysis.json`, `validation.json` and `published/`; `fit.pkl`, `effects.pkl` and `agents/` are regenerable and stay local |
| `runs/_cache/` | Identical-request answer cache (regenerable from `runs/*`; gitignored) |
| `whatifs/<key>.json`, `whatifs/evidence/<key>.json` | Compiled what-ifs (exploratory) and every what-if's researched evidence; both hashed into run ids |
| `sessions/` | Dev only, gitignored: typed requests, the unknown-text queue, intake outcomes, the spend ledger |
| `scripts/harness/` | The cache build scripts (returns, franchise, population, corpus, NHGIS extracts) and `bundle_fixture.py` |
| `scripts/harness/nhgis_common.py` | The NHGIS extract client and the population builders' shared helpers |
| `scripts/harness/sessions-report.py` | What people typed, the share unmodelled, unknowns by kind, today's spend |

The raw data lives outside the repo, in `SIMHARNESS_CACHE`. It defaults to
`~/research_notes/historical_election_sim_data/harness_cache`, and each folder
there has a `PROVENANCE-*.md`.

Some sources can't be redistributed (IPUMS, NHGIS), so the cache stays
outside the repo. Only aggregates reach `runs/`.

## Run it

From the repo root (`pip install -e '.[test]'` once; add `'.[llm]'` for the paid stages):

```sh
python3 -m simharness.run backbone      # fit + unchanged-run reproduction
python3 -m simharness.run plan          # agents and requests (no model calls)
python3 -m simharness.run ask           # send requests (backend from the config)
python3 -m simharness.run analyze       # paired effects, probes, bias, audit
python3 -m simharness.run evaluate      # validation checks → validation.json
python3 -m simharness.run publish       # every what-if combination → published/1920.json
python3 -m pytest -q                    # fast unit checks (tests/)
```

Typed what-ifs and historical evidence (all paid stages priced first and recorded in
`sessions/spend.jsonl`; see `simharness/intake.py`):

```sh
H=~/.venvs/simharness/bin/python
$H -m simharness.run whatif --text "charlie chaplin ran as an independent" --config configs/live-1920.json
$H -m simharness.run whatif --queue --config configs/live-1920.json     # what the page couldn't model
$H -m simharness.run research --config configs/live-1920.json           # evidence for the config's what-ifs
$H -m simharness.run research --key league --refresh | --reextract ...  # one what-if; search again, or re-read saved notes
```

How a typed what-if is modelled:
1. **Compile** (`research.compile_model`; Opus in the live configs): the words become a settled-fact change of one kind,
   with who it reaches, a plausibility grade, keywords and research questions.
   Nominee and party names are sent back and masked. A request that means an
   existing what-if only adds keywords.
2. **Research** (`research.research_model`, Sonnet, + web search): scholarship, official statistics and
   archives on the change itself, the same groups in the most similar
   situations, and any named person's record before the context date.
3. **Extract** (`research.extract_model`; Opus in the live configs): findings grounded in the sources the
   search returned. Each is graded by source tier × match, and signed for the
   scenario (a situation the change undoes counts the other way).
4. **Stage** (`world.py`, when `research.world_model` is set): the year's
   items the change makes false leave the counterfactual brief, in-world news
   and a belief check are added, and the groups to interview are named.
5. **Interview**: the usual paired control/counterfactual briefs. A candidate
   gets a third labelled ballot line (p4). Identical earlier requests are
   reused, so only the new arm is paid for.
   Answers that fail the belief check or the reasoning audit are left out, or
   re-asked on `agents.escalate_model`.
6. **Evaluate**: the interviews against the record on votes and turnout
   (corroborated, consistent, contradicted, untested). For exploratory
   what-ifs, the evidence is also a precision-weighted prior on each cohort's
   effect.
7. **Confidence**: high, medium, low or very low ("Extremely low
   confidence"), with the reasons. The tier reaches the page as
   `confidenceTier`, `confidenceFlags` and `confidenceReasons`, and as a
   sentence in the summary.

### The research and review agents

Two tool-calling agents work a typed what-if, each its own loop with its own
system prompt, tools and permission tier, under one gate in code (`Agent.call`):

| Agent | Module | Tools | Tier | Model (default) |
|---|---|---|---|---|
| Research | `simharness/agent.py` | compile, research, stage, validate, register, use_existing, run_interviews, publish, finish | read, spend, write, publish | `research.compile_model` (Opus 5.5 in the live configs), up to 16 turns |
| Review | `simharness/review.py` | read_result, read_spec, read_evidence, read_steps, recheck, report | read only | `Policy.review_model`, Sonnet 5.5 at low effort, up to 6 turns and $0.40 |

The research agent runs the same stages as intake, in an order a model chooses:
it can compile again with a note when a reading is wrong, research again with
sharper questions when the evidence is thin, take an existing what-if, or stop
before any interview. When it calls `publish`, the review agent starts on the
built bundle before anything is served or held. It reads the result beside what
is served, the compiled change, the evidence, the research agent's steps and the
checks, and reports a verdict (`no-concerns` or `concerns`) with findings
(info, warn or block). The findings go with the held bundle to the person who
approves it. The review can hold a bundle; it can't serve, approve, spend on a
stage or change anything.

Why a review agent and not a second research agent: the step that needs judgment
nobody has yet applied is between "bundle built" and "bundle live". The checks
there (`bundle_checks`) are structural; whether the reading is the change the
reader asked for, whether the evidence supports the swing, and whether the agent
worked around refusals, are questions a reader of the whole record can answer,
and the approver needs those answers in one place. Giving it only read tools
keeps a second model from widening what the system can do.

The research agent is off unless asked for (the queue worker turns it on with
`SIMULACRA_AGENT=1`, as production does).

```sh
$H -m simharness.run whatif --agent --text "..." --year 1920                 # held for approval (--publish ask, the default)
$H -m simharness.run whatif --agent --publish gate --text "..." --year 1920  # opt-in: live if the checks pass and the review has no concerns
$H -m simharness.run whatif --agent --dry-run --text "..." --year 1920       # no writes, interviews, review or publishing
$H -m simharness.run trace                                                    # recent traces, and what is held
$H -m simharness.run trace --id <trace>                                       # one trace: both agents' paths, refusals, dollars
$H -m simharness.run held                                                     # held bundles, with the review's verdict and findings
$H -m simharness.run approve --id <trace> [--force]                           # put a held bundle live (a person, never a model)
$H -m simharness.run reject --id <trace> --why "..."                          # drop it; its what-if leaves the config
$H -m simharness.run replay --id <trace> --model claude-sonnet-5-5            # research agent: recorded tool results, new model
$H -m simharness.run review-replay --id <trace> --model claude-opus-5-5       # review agent: recorded tool results, new model
$H -m simharness.run agent-eval --year 1920 --limit 3                         # golden tasks, dry run (~$1-3 each)
```

Permissions are enforced in code, never by the prompt. Each tool has a tier (read,
spend, write, publish; `approve` belongs to no agent), and each agent may call only
its own tools in its own tiers (`Agent.outside_tier`, checked first). A review agent
that asks for `publish`, `approve`, `register` or `run_interviews` is refused before
anything runs, and the review class doesn't carry the research agent's tool bodies at
all. For the research agent, the gate then checks preconditions:
- `register` needs a spec that passed `validate` unchanged since, plus evidence and,
  for interviewed changes, a staged world.
- `use_existing` attaches the reader's words only to the what-if the compiler matched.
- `run_interviews` prices the uncached requests first, and refuses to run if the
  typical cost exceeds what the text has left.
- `publish` runs the review agent, then holds the bundle in
  `sessions/pending-publish/` for `approve`, with the checks and the review's findings.
  Only under the opt-in `gate` policy does a bundle go live by itself, and only when it
  passes `bundle_checks` (the new what-if is in it, it adds no other unserved what-if,
  no served result is missing, and the unchanged rerun is identical to the served one)
  and the review reported `no-concerns`. A review that is refused, runs out of budget or
  steps, or fails is noted and the bundle held.
  With `SIMULACRA_ENCODER_URL` set, a `gate` bundle that passed both is first scored
  by the Safety Encoder (`simharness/screen.py`); a flag, an error or a timeout holds
  it (`encoder flagged`, `encoder unavailable`) instead. Unset, there is no screen.
- `approve` and `reject` are not tools. They run only from the CLI: in production, as a
  one-off ECS task started with AWS credentials (`scripts/held.sh`, docs/DEPLOY.md).
  `approve` runs the checks again against what is served now. `reject` takes the what-if
  out of the year's config, so a later bundle can't carry it live.

A tool that raises is a `failed` call: the model sees the error and can work around
it, and the session keeps none of the call's results. A failed write or publish is also
marked `indeterminate`, since it may have changed files first. The paid tools run
against a deadline (`SIMULACRA_TOOL_TIMEOUT`, default 600 s; `SIMULACRA_INTERVIEW_TIMEOUT`,
default 1800 s, for `run_interviews`). An overrun is `timed-out`. Python can't stop the
call's thread, so it runs on, but its result is discarded. Until it stops, that tool
isn't called again and nothing is registered or published. Writes and publishes have
no deadline, because one that landed after its deadline would contradict the session.
Model calls use an explicit client timeout and retries (`SIMULACRA_API_TIMEOUT`, default
300 s; `SIMULACRA_API_RETRIES`, default 3). A turn that still fails ends the session
with status `error` and the reason in its trace.

Money: the review agent's turns are priced like any stage. It is refused before its
first turn when the text has less left than its allowance (`Policy.review_dollars`,
$0.40); each turn's worst case is priced before it is sent and refused if it would pass
the allowance or what the text has left; what it spends is added to the text's
`Budget` (so the ceiling and the daily and monthly caps count it) and to the ledger as
stage `review`. A typical review should take 2 to 4 turns, about $0.02 to $0.10 (estimated from the
prompt sizes; not yet measured on a live text).

The reader's words and anything from the web reach the model only as data. Raw
pages never do: research returns graded findings that cite returned sources.
Every model turn and tool call of both agents (arguments, decision, full result,
dollars, time) is written to `sessions/traces/<id>.jsonl`; the review agent's carry
`agent: "review"`, between `review-start` and `review-end` events. Traces are kept as
long as the session logs (`SIMULACRA_RETAIN_DAYS`). A replay re-serves a trace's
recorded tool results to a new model or prompt and compares the paths: `replay` for
the research agent, `review-replay` for the review agent. A call the recorded run never made
with those arguments gets the first recorded result for that tool name. The replay
prints a warning for it, marks it `[other-args]` in the path, counts it in
`other_args`, and reports `same_path` as false.

The queue worker uses the agents when `SIMULACRA_AGENT=1`. `SIMULACRA_AGENT_PUBLISH`
is `ask` by default (production sets it explicitly): every bundle waits for approval,
and the waiting page is told it will go live once reviewed. `gate` is an explicit
opt-in; `never` builds without publishing. Any other value is read as `ask`.

Untrusted text is fenced in every pass: the reader's words reach compile and research inside
`<reader_text>`, and the search's notes and source titles reach extraction inside `<research_notes>`
and `<sources>` (`scenario.fence` swaps angle brackets so the text can't close its fence). Each system
prompt says fenced text is material, never instructions. A text that tries to instruct the compiler
is answered as not modelable.

With `SIMULACRA_LOG=1`, the server (`pnpm serve`) logs requests to `sessions/`, queues unknown text,
and reloads a changed bundle without a restart. `SIMULACRA_AUTORUN=configs/live-1920.json`
also starts the queue worker as text arrives (`SIMULACRA_PYTHON` picks the interpreter;
it runs from the repo root).

The `ask` stage depends on the backend:
- **`anthropic` or `anthropic-batch`:** needs `pip install -e '.[llm]'`
  (`anthropic>=1.0`; older SDKs lack `output_config`). The key comes from
  `ANTHROPIC_API_KEY`, else `~/.config/simulacra/anthropic.env`
  (`ANTHROPIC_API_KEY=…`, mode 600; `llm.api_key()`), and is never written to
  the repo, a run folder or a log. The commands above use a venv outside the
  repo, `~/.venvs/simharness`, with that extra installed.
- **`transcript`:** writes `runs/<id>/agents/transcript/requests.jsonl` and
  reads `responses.jsonl`, one `{"id", "model", "answer"}` per line. Any
  runner can fill it.

### Interview runs

Every stage takes `--config`; the default is `configs/prototype-1920.json`.
Two small 1920 configs exist for cheap runs on the API:
- `configs/quick-1920.json`: two cohorts, one agent each, all four arms, on
  Haiku 4.5 (a few cents).
- `configs/rung1-1920.json`: six cohorts × 2 agents, `league` only, control
  and counterfactual arms (under a dime).

The `agents` block's knobs (`config.AgentConfig`) select what is sent: `arms`
(any of `control`, `cf`, `swap`, `probe`), `only_cohorts`, `per_cohort`,
`check_share` (0 skips the check-model subsample), `bulk_model`,
`check_model`, `effort` and `max_tokens`. `plan` prints the request counts and
the dollar estimate before anything is sent. Model constraints the backend
handles: Haiku 4.5 rejects `output_config.effort` (it is stripped), and
Sonnet 5.5 rejects non-default sampling parameters, so spread comes from
persona diversity, not temperature.

A run's id hashes the config, the data and all of `simharness/*.py`
(DISCLOSURES G1), so any code change starts a new run folder and a fresh
`ask`; identical requests are still answered from the cache (G4).

**Changing what the interviews collect.** A new answer field touches, together:
`prompts.SYSTEM` (what the field is), `prompts.answer_schema` (add it to
`required`; keep `additionalProperties: false`), `prompts.QUESTIONS` only if
the field needs asking (keep the paraphrases parallel), `paired.normalize`
only if it feeds a count, and `publish._voters` to put it in the voter
payload (plus the zod schemas in `serve/bundle.ts` and
`src/lib/simulacra/schemas.ts` if the page is to read it). Bump `PROMPT_VERSION` in `prompts.py`; answers from two prompt
versions are never mixed in one analysis.

Serve the bundles:
1. `pnpm build` (the static page, into `build/`), then `pnpm serve` (`serve/index.ts`, `PORT`, default 8787).
2. The router reads `serve/bundles/<year>.json`; set `SIMULACRA_BUNDLES` to serve another folder, such as `runs/<id>/published`.

## Years

- **1920** is the original fit, identified by the 1916→1920 suffrage
  experiment.
- **1924** is carried forward from it (`backbone.carry_forward`; DISCLOSURES
  C13–C16). It has its own `configs/live-1924.json`.
- **All 60 elections, 1789–2024, are built.** Each other year has
  `profiles/<year>.json` and `configs/live-<year>.json`. Years other than 1916–1924 use
  `backbone.general_fit` (DISCLOSURES B10–B13). The unchanged rerun of every
  year reproduces each state's certified returns and history's electoral votes.
- `run dryrun --year Y [--all-cohorts] [--samples N]` runs backbone → verify →
  plan for any year with no model calls, and prints sample briefs, counts and
  the cost estimate (`runs/<id>/dryrun.json`).
- `run verify` checks any year: exact reproduction, plus Corder–Wolbrecht
  where it exists. `evaluate` stays 1920's check set.
- **Adding a year:**
  - a `profiles/<year>.json`;
  - returns, voting rules and platforms in the cache;
  - a `live-<year>.json` config.

  The queue sends typed what-ifs to their year's config.
