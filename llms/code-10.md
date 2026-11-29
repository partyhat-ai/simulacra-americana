# simulacra-americana: source and docs, part 10 of 18

Generated from commit `9d9dca9d34d0` (2026-11-28) of github.com/partyhat-ai/simulacra-americana by `scripts/llms_digest.py`, which `.github/workflows/llms-digest.yml` reruns on every push to `main`, so this text matches the code at that commit.
Files `simharness/intake.py` to `simharness/pipeline.py`. Lines are numbered as in the repository.

## `simharness/intake.py`

```python
    1| """Typed what-if intake: a reader's words → a what-if the page can serve.
    2| 
    3|     python -m simharness.run whatif --text "charlie chaplin ran as an independent" --config configs/live-1920.json
    4|     python -m simharness.run whatif --queue --config configs/live-1920.json    # what the router queued as unknown
    5|     python -m simharness.run research --config configs/live-1920.json          # evidence for the config's what-ifs
    6| 
    7| Stages, each priced before it is sent and recorded in sessions/spend.jsonl:
    8| 
    9| 1. compile   (research.compile_model, structured): the words become a spec;
   10|              or `same_as` an existing what-if, in which case only its keywords
   11|              grow and the bundle is republished; or not modelable.
   12| 2. research  (research.research_model + web search): notes with citations.
   13| 3. extract   (research.extract_model, structured): graded findings, each
   14|              grounded in a source the search returned.
   15| 4. stage     (research.world_model, structured; D33, world.py): the year's
   16|              newspaper items the change makes false, in-world news, downstream
   17|              facts, a belief check, and the groups to interview.
   18| 5. register  whatifs/<key>.json and whatifs/evidence/<key>.json; the key
   19|              joins the config's what_ifs.
   20| 6. run       backbone → plan → ask (identical earlier requests reused) →
   21|              refine (audit, escalate) → analyze → publish → serve/bundles/<year>.json.
   22| 
   23| Model and effort (D33): the once-per-what-if calls (compile, extract, stage,
   24| audit) are where a stronger model buys the most per dollar: each runs once,
   25| and each decides whether the interviews measure the change at all. The live
   26| configs run them on Opus at high effort; the per-voter interviews stay on the
   27| bulk model, with only the answers that fail a check re-asked on a stronger one.
   28| 
   29| Money: every stage is priced before it is sent and recorded after, with the
   30| name of the access key that queued the text, if any (llm.SPEND_WHO). Queued
   31| text is modelled only while the spend ledger is under both caps, counted across
   32| every visitor together: DAILY_USD per UTC day (SIMULACRA_DAILY_USD, default 20)
   33| and MONTHLY_USD per UTC month (SIMULACRA_MONTHLY_USD, default 200). The router
   34| (serve/guard.ts) checks the same caps before it queues; the worker checks again
   35| before each text, and a text's Budget stops at the first stage that crosses
   36| what is left. A stage is priced when it finishes, so a cap can be passed by at
   37| most the one stage that crosses it.
   38| 
   39| Failures: a text that fails is retried once. After MAX_ATTEMPTS failures it is
   40| settled as given up (queue-done.jsonl, status `gave-up`) and copied to
   41| queue-dead.jsonl, so one bad text can't be re-billed forever or hold up the
   42| texts queued behind it.
   43| """
   44| from __future__ import annotations
   45| 
   46| import datetime as dt
   47| import json
   48| import os
   49| import re
   50| import shutil
   51| import threading
   52| import time
   53| from pathlib import Path
   54| 
   55| from . import evidence, llm, scenario
   56| from .config import ROOT, RunConfig
   57| from .whatifs import REGISTRY
   58| 
   59| SESSIONS = ROOT / 'sessions'
   60| QUEUE = SESSIONS / 'queue.jsonl'
   61| DONE = SESSIONS / 'queue-done.jsonl'
   62| FAILED = SESSIONS / 'queue-failed.jsonl'
   63| DEAD = SESSIONS / 'queue-dead.jsonl'
   64| LOCK = SESSIONS / 'intake.lock'
   65| SERVE_BUNDLES = ROOT / 'serve/bundles'
   66| STATUS = SESSIONS / 'intake-status.json'
   67| DAILY_USD = float(os.environ.get('SIMULACRA_DAILY_USD') or 20)
   68| MONTHLY_USD = float(os.environ.get('SIMULACRA_MONTHLY_USD') or 200)
   69| OVER_CAP = 'The budget for new what-ifs is spent for now. Try again tomorrow.'
   70| MAX_ATTEMPTS = 2
   71| GAVE_UP = 'I couldn’t model that, after two tries.'
   72| 
   73| 
   74| class Progress:
   75|     """What the worker is doing, for the router to show while the page waits
   76|     (sessions/intake-status.json: {text, steps: [{text, state}], ts})."""
   77| 
   78|     def __init__(self, text: str | None):
   79|         self.text, self.steps = (_norm(text) if text else None), []
   80| 
   81|     def step(self, label: str):
   82|         if not self.text:
   83|             return
   84|         for s in self.steps:
   85|             s['state'] = 'done'
   86|         self.steps.append({'text': label, 'state': 'doing'})
   87|         self._write()
   88| 
   89|     def finish(self):
   90|         for s in self.steps:
   91|             s['state'] = 'done'
   92|         self._write()
   93| 
   94|     def _write(self):
   95|         if not self.text:
   96|             return
   97|         SESSIONS.mkdir(exist_ok=True)
   98|         tmp = STATUS.with_suffix(f'.{os.getpid()}.tmp')
   99|         tmp.write_text(json.dumps({'text': self.text, 'steps': self.steps, 'ts': dt.datetime.now().isoformat(timespec='seconds')}))
  100|         tmp.replace(STATUS)
  101| 
  102| 
  103| class Budget:
  104|     """What a typed what-if has spent, stage by stage, and the most it may (None: no ceiling)."""
  105| 
  106|     def __init__(self, ceiling: float | None = None):
  107|         self.spent, self.lines, self.ceiling = 0.0, [], ceiling
  108|         # A tool call the agent abandoned at its deadline can still be spending on its own thread.
  109|         self._lock = threading.Lock()
  110| 
  111|     def add(self, dollars: float, stage: str, typical: float | None = None, note: str = '', record: bool = True):
  112|         with self._lock:
  113|             self.spent += dollars
  114|             self.lines.append({'stage': stage, 'dollars': round(dollars, 4), 'typical': typical})
  115|         if record:
  116|             llm.record_spend(stage, dollars, note=note)
  117|         if self.ceiling is not None and self.spent >= self.ceiling:
  118|             raise SystemExit(OVER_CAP)
  119| 
  120|     def remaining(self) -> float:
  121|         """Dollars this text may still spend (infinite without a ceiling)."""
  122|         return float('inf') if self.ceiling is None else max(self.ceiling - self.spent, 0.0)
  123| 
  124| 
  125| # Typical output tokens by call (measured: a compile answer ran ~1,300 tokens on Sonnet 5.5).
  126| TYPICAL_OUT = {'compile': 1600, 'compile-retry': 1600, 'extract': 3000, 'stage': 2500}
  127| # Thinking at higher effort multiplies output [I].
  128| EFFORT_OUT = {'low': 1.0, 'medium': 3.0, 'high': 6.0, 'xhigh': 7.0, 'max': 8.0}
  129| 
  130| 
  131| def typical_out(stage: str, effort: str, max_tokens: int) -> int:
  132|     return int(min(TYPICAL_OUT.get(stage, 600) * EFFORT_OUT.get(effort, 1.0), 0.75 * max_tokens))
  133| 
  134| 
  135| def _structured(req: dict, max_tokens: int, budget: Budget, stage: str, note: str = '') -> dict:
  136|     from .config import RUNS
  137|     cache = llm.AnswerCache(RUNS)
  138|     hit = cache.get(req)
  139|     if hit:
  140|         print(f'{stage}: reused an identical earlier answer', flush=True)
  141|         return hit['data']
  142|     effort = req.get('effort') or 'low'
  143|     est = llm.estimate([req], max_tokens, typical_out=typical_out(stage, effort, max_tokens))
  144|     print(f'{stage}: ~${est["typical"]} typical, ${est["worst"]} worst ({req["model"]}, {effort} effort)', flush=True)
  145|     ans = llm.AnthropicBackend(effort=effort, max_tokens=max_tokens)._one(req)
  146|     cache.put(req, ans | {'backend': 'anthropic'})
  147|     budget.add(llm.cost(req['model'], ans.get('usage') or {}), stage, est['typical'], note)
  148|     if not ans.get('ok'):
  149|         raise SystemExit(f'{stage} failed: {ans.get("error")}')
  150|     return ans['data']
  151| 
  152| 
  153| def _with_effort(req: dict, effort: str, fast: bool = False) -> dict:
  154|     # 'low' keeps the request byte-identical to before D33, so its cached answers still match.
  155|     # Fast mode changes only how quickly the answer comes (and its price), so it isn't part of the cache key.
  156|     out = req | {'effort': effort} if effort and effort != 'low' else dict(req)
  157|     return out | {'speed': 'fast'} if fast and llm.fast_ok(req['model']) else out
  158| 
  159| 
  160| def compile_text(text: str, cfg: RunConfig, budget: Budget, note: str | None = None, registry: dict | None = None) -> dict:
  161|     """The reader's words → a compiled answer. note: guidance for this compile (the research agent's,
  162|     agent.py); registry: the what-ifs it may match (default every one)."""
  163|     from . import profiles
  164|     rc, prof = cfg.research, profiles.get(cfg.election)
  165|     registry = REGISTRY if registry is None else registry
  166|     mt = max(3000, rc.pass_max_tokens)
  167|     raw = _structured(_with_effort(scenario.compile_request(text, registry, cfg.context_cutoff, rc.compile_model, note, prof),
  168|                                    rc.compile_effort, rc.fast), mt, budget, 'compile', text)
  169|     bad = scenario.naming_violations(raw, cfg.election) if raw.get('modelable') else []
  170|     if bad:
  171|         retry = ('These sentences name a nominee, a party or the President, which the blinded briefs cannot show. '
  172|                  'Rewrite them with the descriptions given: ' + json.dumps(bad))
  173|         raw = _structured(_with_effort(scenario.compile_request(text, registry, cfg.context_cutoff, rc.compile_model,
  174|                                                                 f'{note}\n\n{retry}' if note else retry, prof),
  175|                                        rc.compile_effort, rc.fast), mt, budget, 'compile-retry', text)
  176|     return raw
  177| 
  178| 
  179| def stage(spec: dict, cfg: RunConfig, budget: Budget, ev: dict | None = None) -> dict | None:
  180|     """D33: stage the what-if's world (world.py) and keep it on the spec. Agent-mode what-ifs only:
  181|     a backbone-mode change's interviews are a cross-check and move no numbers."""
  182|     from . import data, profiles, world
  183|     rc = cfg.research
  184|     if not rc.world_model or spec.get('mode') != 'agents':
  185|         return None
  186|     prof = profiles.get(cfg.election)
  187|     rel = prof.get('corpus') or ('sources/corpus_1920.jsonl' if cfg.election == 1920 else None)
  188|     corpus = data.corpus(cfg.context_cutoff, rel, profiles.names_re(cfg.election)) if rel else []
  189|     req = _with_effort(world.stage_request(spec, prof, cfg.context_cutoff, corpus, rc.world_model, rc.world_effort, ev),
  190|                        rc.world_effort, rc.fast)
  191|     raw = _structured(req, max(4000, rc.pass_max_tokens), budget, 'stage', spec['key'])
  192|     spec['world'] = world.finalize(raw, spec, prof, cfg.context_cutoff, corpus, rc.world_model, rc.world_effort)
  193|     return spec['world']
  194| 
  195| 
  196| def stage_config(config_path: str | Path, only: str | None = None, refresh: bool = False) -> dict:
  197|     """Stage every compiled agent-mode what-if in a config that hasn't been (D33), and save its spec."""
  198|     cfg = RunConfig.load(config_path)
  199|     keys = [k for k in cfg.what_ifs if (not only or k == only) and REGISTRY.get(k, {}).get('generated')
  200|             and REGISTRY[k].get('mode') == 'agents' and (refresh or not REGISTRY[k].get('world'))]
  201|     budget = Budget()
  202|     out = {}
  203|     for k in keys:
  204|         spec = {kk: v for kk, v in REGISTRY[k].items() if kk not in ('apply', 'facts')}
  205|         w = stage(spec, cfg, budget, scenario.load_evidence(k))
  206|         if w is None:
  207|             continue
  208|         scenario.save_spec(spec)
  209|         REGISTRY[k] = scenario.bind(spec)
  210|         out[k] = {'contradicted': len(w['contradicted']), 'items': len(w['items']), 'check': (w['check'] or {}).get('question'),
  211|                   'focus': [f['why'] for f in w['focus']]}
  212|     return {'staged': out, 'dollars': round(budget.spent, 4)}
  213| 
  214| 
  215| def reextract(spec: dict, cfg: RunConfig, budget: Budget, have: dict) -> dict:
  216|     """Extraction again from the saved notes (no new search)."""
  217|     notes = {'text': have['notes'], 'sources': have['sources']}
  218|     rc = cfg.research
  219|     extracted = _structured(_with_effort(evidence.extract_request(spec, notes, rc.extract_model), rc.extract_effort, rc.fast),
  220|                             max(8000, rc.pass_max_tokens), budget, 'extract', spec['key'])
  221|     ev = {**have, **evidence.ground(extracted, notes, spec.get('about')), 'models': {**have.get('models', {}), 'extract': rc.extract_model},
  222|           'reextracted_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}
  223|     scenario.save_evidence(spec['key'], ev)
  224|     return ev
  225| 
  226| 
  227| def research(spec: dict, cfg: RunConfig, budget: Budget, refresh: bool = False, again: bool = False) -> dict:
  228|     """Evidence for one what-if (cached in whatifs/evidence/<key>.json). again: re-extract the saved notes."""
  229|     key = spec['key']
  230|     have = scenario.load_evidence(key)
  231|     if have and again and have.get('notes'):
  232|         return reextract(spec, cfg, budget, have)
  233|     if have and not refresh:
  234|         return have
  235|     rc = cfg.research
  236|     est = evidence.research_estimate(rc.research_model, rc.max_searches, rc.research_max_tokens)
  237|     print(f'research {key}: ~${est["typical"]} typical, ${est["worst"]} worst ({rc.research_model}, '
  238|           f'≤{rc.max_searches} searches)', flush=True)
  239|     client = llm.client(retries=2)  # evidence._create retries rate limits and 5xx itself
  240|     notes = evidence.research(client, spec, {'year': cfg.election, 'day': cfg.election_day}, rc.research_model,
  241|                               rc.max_searches, rc.research_effort, rc.research_max_tokens)
  242|     budget.add(notes['dollars'], 'research', None, key)
  243|     print(f'  {len(notes["queries"])} searches, {len(notes["sources"])} sources '
  244|           f'({sum(s["tier"] == "A" for s in notes["sources"])} scholarly or official), ${notes["dollars"]}', flush=True)
  245|     extracted = _structured(_with_effort(evidence.extract_request(spec, notes, rc.extract_model), rc.extract_effort, rc.fast),
  246|                             max(8000, rc.pass_max_tokens), budget, 'extract', key)
  247|     ev = evidence.ground(extracted, notes, spec.get('about'))
  248|     ev.update({'key': key, 'version': evidence.EVIDENCE_VERSION,
  249|                'researched_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
  250|                'models': {'research': rc.research_model, 'extract': rc.extract_model}, 'queries': notes['queries'],
  251|                'sources': notes['sources'], 'notes': notes['text'], 'prompt': notes['prompt'], 'usage': notes['usage'],
  252|                'dollars': round(sum(x['dollars'] for x in budget.lines if x['stage'] in ('research', 'extract')), 4)})
  253|     scenario.save_evidence(key, ev)
  254|     return ev
  255| 
  256| 
  257| def documented_positions(spec: dict, ev: dict, cutoff: str):
  258|     """A candidate's positions from the record, when the research found any on
  259|     or before the cutoff (masked like any brief text); else they stay inferred."""
  260|     keep = []
  261|     for p in ev.get('actor_positions', []):
  262|         d = p.get('date', '')
  263|         try:
  264|             ok = dt.date.fromisoformat(d[:10]).isoformat() <= cutoff
  265|         except ValueError:
  266|             m = re.search(r'\b(1[6-9]\d\d)\b', d)
  267|             ok = bool(m) and int(m.group(1)) < int(cutoff[:4])
  268|         if ok:
  269|             keep.append(scenario.clean_position(p['text'], int(cutoff[:4])))
  270|     if keep:
  271|         spec['candidate']['positions'] = keep[:3]
  272|         spec['candidate']['positions_source'] = 'documented'
  273| 
  274| 
  275| def _add_to_config(config_path: Path, key: str):
  276|     raw = json.loads(config_path.read_text())
  277|     if key not in raw['what_ifs']:
  278|         raw['what_ifs'].append(key)
  279|         config_path.write_text(json.dumps(raw, indent=2) + '\n')
  280| 
  281| 
  282| def _remove_from_config(config_path: Path, key: str) -> bool:
  283|     """Take a what-if out of a config (a rejected one, agent.reject). True if it was there."""
  284|     raw = json.loads(config_path.read_text())
  285|     if key not in raw['what_ifs']:
  286|         return False
  287|     raw['what_ifs'].remove(key)
  288|     config_path.write_text(json.dumps(raw, indent=2) + '\n')
  289|     return True
  290| 
  291| 
  292| def prepare_run(config_path: Path):
  293|     """The run for a config, its backbone fitted and its requests planned (free: no model calls).
  294|     Returns (run, plan); plan['estimate'] prices every request before any is sent."""
  295|     from .run import Run
  296|     run = Run(RunConfig.load(config_path))
  297|     if not (run.dir / 'fit.pkl').exists():
  298|         run.backbone()
  299|     return run, run.plan()
  300| 
  301| 
  302| def interview(run, budget: Budget, progress: Progress | None = None):
  303|     """ask → refine → analyze for a planned run: the paid stages."""
  304|     progress = progress or Progress(None)
  305|     progress.step(f'Interviewing voters in your {run.cfg.election}, with the real one as a control.')
  306|     asked = run.ask()
  307|     budget.add(asked['dollars'], 'ask', None, record=False)  # ask records its own spend
  308|     if run.cfg.research.audit_model or run.cfg.agents.escalate_model:
  309|         progress.step('Checking that each voter took the change as true.')
  310|         refined = run.refine()
  311|         budget.add(refined['dollars'], 'refine', None, record=False)  # audit and ask record their own spend
  312|     progress.step('Comparing the interviews with the historical record.')
  313|     run.analyze()
  314| 
  315| 
  316| def build_bundle(run, progress: Progress | None = None) -> Path:
  317|     """The run's bundle in its own folder (runs/<id>/published/<year>.json). Nothing is served yet."""
  318|     (progress or Progress(None)).step(f'Rerunning the {run.cfg.election} election 100 times.')
  319|     run.publish()
  320|     return run.dir / 'published' / f'{run.cfg.election}.json'
  321| 
  322| 
  323| def serve_bundle(run_id: str, src: Path, year: int):
  324|     """Put a built bundle live: the router serves serve/bundles/<year>.json."""
  325|     SERVE_BUNDLES.mkdir(parents=True, exist_ok=True)
  326|     # Copied beside it, then renamed over it: the router (or an approval in another task) never reads half a file.
  327|     tmp = SERVE_BUNDLES / f'.{year}.json.{os.getpid()}.tmp'
  328|     shutil.copyfile(src, tmp)
  329|     tmp.replace(SERVE_BUNDLES / f'{year}.json')
  330|     (SERVE_BUNDLES / 'RUN_ID').write_text(run_id + '\n')
  331| 
  332| 
  333| def run_pipeline(config_path: Path, budget: Budget, publish_only: bool = False, progress: Progress | None = None) -> dict:
  334|     from .run import Run
  335|     progress = progress or Progress(None)
  336|     if publish_only:
  337|         run = Run(RunConfig.load(config_path))
  338|     else:
  339|         run, _ = prepare_run(config_path)
  340|         interview(run, budget, progress)
  341|     src = build_bundle(run, progress)
  342|     serve_bundle(run.id, src, run.cfg.election)
  343|     return {'run': run.id, 'bundle': str(src)}
  344| 
  345| 
  346| def report(year: int, key: str, bundle: Path | None = None, registry: dict | None = None) -> dict:
  347|     """What the page will say about one what-if, from the served bundle (or another one)."""
  348|     b = json.loads((bundle or SERVE_BUNDLES / f'{year}.json').read_text())
  349|     r = b['runs'].get(key) or {}
  350|     return {'key': key, 'label': (REGISTRY if registry is None else registry)[key]['label'], 'summary': r.get('summary'), 'ev': r.get('ev'),
  351|             'confidence': r.get('confidenceTier'), 'flags': r.get('confidenceFlags'),
  352|             'evidence': [{'strength': e['strength'], 'agreement': e['agreement'], 'detail': e.get('agreementDetail')}
  353|                          for e in r.get('evidence', [])]}
  354| 
  355| 
  356| def left(ledger: Path | None = None, daily: float | None = None, monthly: float | None = None) -> float:
  357|     """Dollars the intake may still spend: the smaller of what's left of today's
  358|     cap and this month's, every visitor together (llm.spent)."""
  359|     today, month = llm.spent(ledger=ledger or llm.LEDGER)
  360|     rest = min((DAILY_USD if daily is None else daily) - today, (MONTHLY_USD if monthly is None else monthly) - month)
  361|     return max(rest, 0.0)
  362| 
  363| 
  364| def agent_mode() -> str | None:
  365|     """SIMULACRA_AGENT=1 hands typed text to the research agent (agent.py) instead of the fixed
  366|     stages below. SIMULACRA_AGENT_PUBLISH says what happens to the bundle it builds: `ask` (the
  367|     default, and what production sets) holds every one for a person to `run approve`; `gate` is an
  368|     explicit opt-in that lets a bundle go live by itself when its checks pass and the review agent
  369|     reported no concerns; `never` builds without publishing. Anything else is read as `ask`."""
  370|     if os.environ.get('SIMULACRA_AGENT') not in ('1', 'true', 'yes'):
  371|         return None
  372|     mode = os.environ.get('SIMULACRA_AGENT_PUBLISH') or 'ask'
  373|     if mode not in ('ask', 'gate', 'never'):
  374|         print(f'intake: SIMULACRA_AGENT_PUBLISH={mode!r} is not ask, gate or never; holding every bundle (ask)', flush=True)
  375|         mode = 'ask'
  376|     return mode
  377| 
  378| 
  379| def whatif(text: str, config_path: str | Path, refresh: bool = False, ceiling: float | None = None) -> dict:
  380|     publish = agent_mode()
  381|     if publish:
  382|         from . import agent
  383|         return agent.run(text, config_path, ceiling, agent.Policy(publish=publish))
  384|     config_path = Path(config_path)
  385|     cfg = RunConfig.load(config_path)
  386|     budget = Budget(ceiling)
  387|     progress = Progress(text)
  388|     progress.step('Turning your words into a change I can model.')
  389|     raw = compile_text(text, cfg, budget)
  390|     if not raw['modelable']:
  391|         progress.finish()
  392|         return {'status': 'not-modelable', 'why': raw['why_not'], 'dollars': round(budget.spent, 4)}
  393|     if raw['same_as'] in REGISTRY and cfg.election in (REGISTRY[raw['same_as']].get('years') or [REGISTRY[raw['same_as']].get('year', 1920)]):
  394|         key = raw['same_as']
  395|         scenario.add_words(key, raw['words'] + [text.lower().strip()[:80]])
  396|         in_config = key in cfg.what_ifs
  397|         _add_to_config(config_path, key)
  398|         progress.step(f'That’s {REGISTRY[key]["label"]}, which I’ve modelled already.')
  399|         out = run_pipeline(config_path, budget, publish_only=in_config, progress=progress)
  400|         progress.finish()
  401|         return {'status': 'keyword', 'key': key, **out, 'dollars': round(budget.spent, 4), 'costs': budget.lines,
  402|                 'report': report(cfg.election, key)}
  403|     spec = scenario.finalize(raw, text, REGISTRY, cfg.research.compile_model, cfg.election)
  404|     if spec.get('reinterpretation'):
  405|         progress.step(spec['reinterpretation'])
  406|     progress.step(f'Setting the scene: autumn {cfg.election}…')
  407|     ev = research(spec, cfg, budget, refresh)
  408|     n = len(ev.get('findings', []))
  409|     progress.step(f'Clarifying historical context: {n or "no"} finding{"" if n == 1 else "s"}.')
  410|     if spec['kind'] == 'candidate' and spec['candidate']['positions_source'] != 'documented':
  411|         documented_positions(spec, ev, cfg.context_cutoff)
  412|     if cfg.research.world_model and spec['mode'] == 'agents':
  413|         progress.step(f'Staging the autumn of {cfg.election} so nothing in it contradicts the change.')
  414|         w = stage(spec, cfg, budget, ev)
  415|         if w:
  416|             gone, new = len(w['contradicted']), len(w['items'])
  417|             progress.step(f'Took out {gone or "no"} newspaper item{"" if gone == 1 else "s"} the change makes false; '
  418|                           f'wrote {new} from the changed world{" and a question to check each voter believes it" if w["check"] else ""}.')
  419|     scenario.save_spec(spec)
  420|     REGISTRY[spec['key']] = scenario.bind(spec)
  421|     _add_to_config(config_path, spec['key'])
  422|     out = run_pipeline(config_path, budget, progress=progress)
  423|     progress.finish()
  424|     return {'status': 'modelled', 'key': spec['key'], **out, 'dollars': round(budget.spent, 4), 'costs': budget.lines,
  425|             'report': report(cfg.election, spec['key'])}
  426| 
  427| 
  428| def research_config(config_path: str | Path, refresh: bool = False, only: str | None = None, again: bool = False) -> dict:
  429|     """Evidence for every what-if in a config that lacks it (hand-written ones included: there it grades confidence only)."""
  430|     cfg = RunConfig.load(config_path)
  431|     keys = [k for k in cfg.what_ifs if not only or k == only]
  432|     budget = Budget()
  433|     out = {}
  434|     for k in keys:
  435|         ev = research({**REGISTRY[k], 'key': k}, cfg, budget, refresh, again)
  436|         out[k] = {'strength': evidence.strength(ev)['level'], 'findings': len(ev['findings']), 'summary': ev['summary'][:200]}
  437|     return {'what_ifs': out, 'dollars': round(budget.spent, 4)}
  438| 
  439| 
  440| # ── The router's queue ──
  441| 
  442| def _norm(text: str) -> str:
  443|     return ' '.join(text.lower().split())
  444| 
  445| 
  446| def _lock():
  447|     """Take the worker lock, or say who holds it: (fd, None) when taken, (None, pid) when a live worker
  448|     has it. flock is atomic and the kernel drops it when its process dies, so two workers can't both
  449|     pass a check-then-write, and a crashed worker leaves nothing stale. The file stays; its content is
  450|     only the holder's pid, for the message."""
  451|     import fcntl
  452|     fd = os.open(LOCK, os.O_CREAT | os.O_RDWR, 0o644)
  453|     try:
  454|         fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
  455|     except BlockingIOError:
  456|         held = os.pread(fd, 32, 0).decode(errors='replace').strip()
  457|         os.close(fd)
  458|         return None, held or '?'
  459|     os.ftruncate(fd, 0)
  460|     os.pwrite(fd, str(os.getpid()).encode(), 0)
  461|     return fd, None
  462| 
  463| 
  464| def _unlock(fd: int):
  465|     import fcntl
  466|     os.ftruncate(fd, 0)
  467|     fcntl.flock(fd, fcntl.LOCK_UN)
  468|     os.close(fd)
  469| 
  470| 
  471| def _config_for(year: int, fallback: Path | None = None) -> Path | None:
  472|     """configs/live-<year>.json for any simulated year (one with a profile), or the
  473|     worker's own config when it is that year's; None when the year isn't simulated."""
  474|     from . import profiles
  475|     if year not in profiles.years():
  476|         return None
  477|     p = ROOT / f'configs/live-{year}.json'
  478|     if p.exists():
  479|         return p
  480|     return fallback if fallback and Path(fallback).exists() and RunConfig.load(fallback).election == year else None
  481| 
  482| 
  483| def _settle(year: int, text: str, status: str, why: str | None = None, key: str | None = None,
  484|             dollars: float | None = None):
  485|     with open(DONE, 'a') as f:
  486|         f.write(json.dumps({'text': text, 'year': year, 'ts': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
  487|                             'status': status, 'key': key, 'why': why, 'dollars': dollars}) + '\n')
  488| 
  489| 
  490| def process_queue(config_path: str | Path, limit: int = 3) -> list[dict]:
  491|     """Model up to `limit` distinct queued (year, text) pairs, oldest first, within the caps.
  492|     Each is modelled in its own year's live config, its spend recorded against the key that queued it, if any.
  493|     A text that has failed MAX_ATTEMPTS times is given up (queue-dead.jsonl) instead of retried."""
  494|     SESSIONS.mkdir(exist_ok=True)
  495|     from . import trace
  496|     trace.prune(SESSIONS / 'traces')  # traces hold the reader's words: kept as long as the session logs
  497|     fd, holder = _lock()
  498|     if fd is None:
  499|         return [{'status': 'busy', 'pid': holder}]
  500|     try:
  501|         done = set()
  502|         for l in DONE.read_text().splitlines() if DONE.exists() else []:
  503|             if l.strip():
  504|                 x = json.loads(l)
  505|                 done.add((x.get('year', 1920), x['text']))
  506|         attempts: dict[tuple[int, str], int] = {}
  507|         for l in FAILED.read_text().splitlines() if FAILED.exists() else []:
  508|             if l.strip():
  509|                 x = json.loads(l)
  510|                 k = (int(x.get('year') or 1920), x['text'])
  511|                 attempts[k] = attempts.get(k, 0) + 1
  512|         pending, who = [], {}
  513|         for l in QUEUE.read_text().splitlines() if QUEUE.exists() else []:
  514|             if l.strip():
  515|                 q = json.loads(l)
  516|                 key = (int(q.get('year') or 1920), _norm(q['text']))
  517|                 if key not in done and key not in pending:
  518|                     pending.append(key)
  519|                     who[key] = q.get('who')
  520|         results = []
  521|         for year, t in pending[:limit]:
  522|             if attempts.get((year, t), 0) >= MAX_ATTEMPTS:
  523|                 # Failed before, every time: settled, not retried again.
  524|                 with open(DEAD, 'a') as f:
  525|                     f.write(json.dumps({'text': t, 'year': year, 'attempts': attempts[(year, t)], 'at': time.time()}) + '\n')
  526|                 _settle(year, t, 'gave-up', GAVE_UP)
  527|                 results.append({'text': t, 'year': year, 'status': 'gave-up', 'why': GAVE_UP})
  528|                 continue
  529|             cfg_path = _config_for(year, Path(config_path))
  530|             llm.SPEND_WHO = who[(year, t)]
  531|             budget_left = left()
  532|             if budget_left <= 0:
  533|                 # Settled, not retried: later budget isn't spent on text nobody is waiting for.
  534|                 _settle(year, t, 'over-cap', OVER_CAP)
  535|                 results.append({'text': t, 'year': year, 'status': 'over-cap', 'why': OVER_CAP})
  536|                 continue
  537|             try:
  538|                 if cfg_path is None:
  539|                     r = {'status': 'not-modelable', 'why': f'I haven’t simulated {year} yet.'}
  540|                 else:
  541|                     r = whatif(t, cfg_path, ceiling=budget_left)
  542|             except (SystemExit, Exception) as e:
  543|                 why = str(e) or repr(e)
  544|                 if isinstance(e, SystemExit) and why == OVER_CAP:
  545|                     # The cap was reached mid-text: settled. The texts after it find nothing left
  546|                     # and are settled the same way, so no waiting page times out.
  547|                     _settle(year, t, 'over-cap', OVER_CAP)
  548|                     results.append({'text': t, 'year': year, 'status': 'over-cap', 'why': OVER_CAP})
  549|                     continue
  550|                 # A stop or a bug: recorded (FAILED, read by the router, which tells the waiting
  551|                 # page why). The text stays queued for one more try, then is given up.
  552|                 r = {'text': t, 'year': year, 'status': 'stopped' if isinstance(e, SystemExit) else 'error', 'why': why}
  553|                 with open(FAILED, 'a') as f:
  554|                     f.write(json.dumps(r | {'at': time.time()}) + '\n')
  555|                 attempts[(year, t)] = attempts.get((year, t), 0) + 1
  556|                 if attempts[(year, t)] >= MAX_ATTEMPTS:
  557|                     with open(DEAD, 'a') as f:
  558|                         f.write(json.dumps({'text': t, 'year': year, 'attempts': attempts[(year, t)], 'why': why,
  559|                                             'at': time.time()}) + '\n')
  560|                     _settle(year, t, 'gave-up', GAVE_UP)
  561|                 results.append(r)
  562|                 continue
  563|             _settle(year, t, r['status'], r.get('why'), r.get('key'), r.get('dollars'))
  564|             results.append({'text': t, **r})
  565|         return results
  566|     finally:
  567|         llm.SPEND_WHO = None
  568|         _unlock(fd)
```

## `simharness/llm.py`

```python
    1| """The voice layer's model calls, behind one interface with three backends.
    2| 
    3| - anthropic        one Messages API call per request (Anthropic Python SDK >= 1.0)
    4| - anthropic-batch  the Message Batches API: half price, asynchronous; the
    5|                    production path for precomputed runs
    6| - transcript       writes requests to a JSONL file and reads answers from
    7|                    another, so any external runner can answer them (the
    8|                    prototype used Claude Code subagents this way; see EVAL.md)
    9| 
   10| Every request is a dict: {id, model, system, user, schema, meta}. Every answer
   11| is {id, model, backend, ok, data, usage, raw, error}.
   12| 
   13| Model notes: Sonnet 5.5 rejects non-default
   14| sampling parameters, so variance is added by persona diversity, not
   15| temperature. Opus 5.5 can't disable thinking; both run at a low effort here.
   16| Structured outputs go through output_config.format (json_schema).
   17| """
   18| from __future__ import annotations
   19| 
   20| import hashlib
   21| import json
   22| import os
   23| import random
   24| import time
   25| from pathlib import Path
   26| 
   27| from .config import ROOT
   28| 
   29| # $ per million tokens: input, output, cache read. Batch is half of each; fast mode (Opus 5.5 only) twice.
   30| FAST_BETA = 'fast-mode-2026-02-01'
   31| PRICES = {
   32|     'claude-sonnet-5-5': (2.00, 10.00, 0.20),
   33|     'claude-opus-5-5': (4.00, 20.00, 0.20),
   34|     'claude-haiku-4-5': (1.00, 5.00, 0.10),
   35| }
   36| 
   37| 
   38| _WARNED: set[str] = set()
   39| 
   40| 
   41| def prices(model: str) -> tuple[float, float, float]:
   42|     """A model's $/M tokens. A dated or suffixed id (claude-opus-5-5-20261001) takes its base model's price.
   43|     An unknown model is priced at the dearest known rate, never a cheaper guess, so the caps and the
   44|     ledger can overstate its spend but never understate it; it is reported once."""
   45|     if model in PRICES:
   46|         return PRICES[model]
   47|     base = max((k for k in PRICES if model.startswith(k + '-')), key=len, default=None)
   48|     if base:
   49|         return PRICES[base]
   50|     if model not in _WARNED:
   51|         _WARNED.add(model)
   52|         print(f'llm: no price for {model}; charging the dearest known rate. Add it to llm.PRICES.', flush=True)
   53|     return max(PRICES.values(), key=lambda p: p[1])
   54| 
   55| 
   56| def cost(model: str, usage: dict, batch: bool = False) -> float:
   57|     p_in, p_out, p_cache = prices(model)
   58|     # The SDK's usage.model_dump() gives None for a field the response left out.
   59|     fresh = usage.get('input_tokens') or 0
   60|     cached = usage.get('cache_read_input_tokens') or 0
   61|     written = usage.get('cache_creation_input_tokens') or 0
   62|     out = usage.get('output_tokens') or 0
   63|     dollars = (fresh * p_in + written * p_in * 1.25 + cached * p_cache + out * p_out) / 1e6
   64|     return dollars * (0.5 if batch else 1.0) * (2.0 if usage.get('speed') == 'fast' else 1.0)
   65| 
   66| 
   67| def fast_ok(model: str) -> bool:
   68|     """Fast mode runs on Opus 5.5 only (Claude API, not batches)."""
   69|     return model == 'claude-opus-5-5'
   70| 
   71| 
   72| KEY_FILE = Path.home() / '.config/simulacra/anthropic.env'
   73| 
   74| 
   75| def api_key() -> str | None:
   76|     """ANTHROPIC_API_KEY if set, else ~/.config/simulacra/anthropic.env. Never printed or logged."""
   77|     if os.environ.get('ANTHROPIC_API_KEY'):
   78|         return os.environ['ANTHROPIC_API_KEY']
   79|     if KEY_FILE.exists():
   80|         for line in KEY_FILE.read_text().splitlines():
   81|             if line.startswith('ANTHROPIC_API_KEY='):
   82|                 return line.split('=', 1)[1].strip()
   83|     return None
   84| 
   85| 
   86| # The SDK's defaults (600 s, 2 retries) are never relied on: every client says what it waits for.
   87| # 300 s covers the longest single request the live configs make (a 16,000-token high-effort pass).
   88| API_TIMEOUT_S = 300.0
   89| API_RETRIES = 3
   90| 
   91| 
   92| def client_options(retries: int | None = None) -> dict:
   93|     """The Anthropic client's timeout and retries. SIMULACRA_API_TIMEOUT (seconds) and
   94|     SIMULACRA_API_RETRIES override them for every client; `retries` is a caller's own default
   95|     (callers that already loop over rate limits and 5xx keep the SDK's 2, so attempts don't multiply)."""
   96|     t, r = os.environ.get('SIMULACRA_API_TIMEOUT'), os.environ.get('SIMULACRA_API_RETRIES')
   97|     return {'timeout': float(t) if t else API_TIMEOUT_S,
   98|             'max_retries': int(r) if r else (API_RETRIES if retries is None else retries)}
   99| 
  100| 
  101| def client(retries: int | None = None):
  102|     """An Anthropic client with an explicit timeout and retries (client_options)."""
  103|     import anthropic  # lazily: the backbone needs no SDK
  104|     return anthropic.Anthropic(api_key=api_key(), **client_options(retries))
  105| 
  106| 
  107| def estimate(requests: list[dict], max_tokens: int, batch: bool = False, typical_out: int = 600) -> dict:
  108|     """Dry-run dollars: input at ~4 chars/token (system uncached, to be safe),
  109|     output at a typical `typical_out` tokens (600 fits an interview answer) and
  110|     at the max_tokens worst case."""
  111|     typical = worst = 0.0
  112|     for r in requests:
  113|         tin = (len(r['system']) + len(r['user']) + len(json.dumps(r['schema']))) / 4
  114|         speed = {'speed': r.get('speed')} if r.get('speed') else {}
  115|         typical += cost(r['model'], {'input_tokens': tin, 'output_tokens': min(typical_out, max_tokens), **speed}, batch)
  116|         worst += cost(r['model'], {'input_tokens': tin, 'output_tokens': max_tokens, **speed}, batch)
  117|     return {'requests': len(requests), 'typical': round(typical, 4), 'worst': round(worst, 4)}
  118| 
  119| 
  120| def _parse(text: str):
  121|     text = text.strip()
  122|     if text.startswith('```'):
  123|         text = text.strip('`').split('\n', 1)[-1]
  124|     start, end = text.find('{'), text.rfind('}')
  125|     return json.loads(text[start:end + 1])
  126| 
  127| 
  128| class Backend:
  129|     name = 'base'
  130| 
  131|     def run(self, requests: list[dict]) -> list[dict]:
  132|         raise NotImplementedError
  133| 
  134| 
  135| class AnthropicBackend(Backend):
  136|     name = 'anthropic'
  137| 
  138|     def __init__(self, effort: str = 'low', max_tokens: int = 4000):
  139|         import anthropic  # imported lazily: the backbone needs no SDK
  140|         self.anthropic = anthropic
  141|         self.client = client(retries=2)  # _one retries rate limits and 5xx itself
  142|         self.effort = effort
  143|         self.max_tokens = max_tokens
  144| 
  145|     def params(self, r: dict) -> dict:
  146|         out = {
  147|             'model': r['model'],
  148|             'max_tokens': self.max_tokens,
  149|             # The system prompt is identical across every agent in a run, so it
  150|             # is the cache prefix.
  151|             'system': [{'type': 'text', 'text': r['system'], 'cache_control': {'type': 'ephemeral'}}],
  152|             'messages': [{'role': 'user', 'content': r['user']}],
  153|             'output_config': {
  154|                 # A request may carry its own effort (the once-per-what-if passes run higher than the voices).
  155|                 'effort': r.get('effort') or self.effort,
  156|                 'format': {'type': 'json_schema', 'schema': r['schema']},
  157|             },
  158|         }
  159|         if 'haiku' in r['model']:
  160|             del out['output_config']['effort']  # Haiku 4.5 rejects effort
  161|         return out
  162| 
  163|     def _one(self, r: dict) -> dict:
  164|         a = self.anthropic
  165|         # Fast mode (a request's speed: "fast"): the beta endpoint, Opus 5.5 only. It has its own rate
  166|         # limit; a 429 there falls back to standard speed rather than waiting.
  167|         fast = r.get('speed') == 'fast' and fast_ok(r['model'])
  168|         for attempt in range(5):
  169|             try:
  170|                 if fast:
  171|                     msg = self.client.beta.messages.create(**self.params(r), speed='fast', betas=[FAST_BETA])
  172|                 else:
  173|                     msg = self.client.messages.create(**self.params(r))
  174|                 if msg.stop_reason == 'refusal':
  175|                     return {'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False,
  176|                             'error': f'refusal: {getattr(msg.stop_details, "category", None)}', 'usage': msg.usage.model_dump()}
  177|                 text = next(b.text for b in msg.content if b.type == 'text')
  178|                 try:
  179|                     data = json.loads(text)
  180|                 except json.JSONDecodeError as e:  # truncated at max_tokens: paid for, so keep the usage
  181|                     return {'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False,
  182|                             'error': f'{msg.stop_reason}: {e}', 'usage': msg.usage.model_dump()}
  183|                 return {'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': True,
  184|                         'data': data, 'usage': msg.usage.model_dump(), 'raw': text}
  185|             except a.RateLimitError:
  186|                 if fast:
  187|                     fast = False
  188|                     continue
  189|                 time.sleep(2 ** attempt + random.random())
  190|             except a.BadRequestError as e:
  191|                 return {'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False, 'error': str(e)}
  192|             except a.APIStatusError as e:
  193|                 if e.status_code < 500:
  194|                     return {'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False, 'error': str(e)}
  195|                 time.sleep(2 ** attempt)
  196|             except a.APIConnectionError:
  197|                 time.sleep(2 ** attempt)
  198|         return {'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False, 'error': 'retries exhausted'}
  199| 
  200|     def run(self, requests):
  201|         from concurrent.futures import ThreadPoolExecutor
  202|         with ThreadPoolExecutor(max_workers=8) as pool:
  203|             return list(pool.map(self._one, requests))
  204| 
  205| 
  206| def batch_custom_id(request_id: str) -> str:
  207|     """The Batch API's custom_id must match ^[a-zA-Z0-9_-]{1,64}$; request ids hold '|', ':' and '+'.
  208|     A hash of the id fits, is stable across a resumed collect, and maps back through `collect`."""
  209|     return 'r' + hashlib.sha256(request_id.encode()).hexdigest()[:40]
  210| 
  211| 
  212| class AnthropicBatchBackend(AnthropicBackend):
  213|     name = 'anthropic-batch'
  214| 
  215|     # A batch normally ends within the hour; the API expires one after 24.
  216|     MAX_WAIT = 6 * 3600
  217|     CANCEL_WAIT = 600
  218| 
  219|     def run(self, requests, poll_seconds: int = 30, max_wait: float | None = None, sleep=time.sleep, clock=time.monotonic):
  220|         """Waits at most max_wait (default MAX_WAIT) seconds. Past it the batch is cancelled: answers already
  221|         made are kept (they are paid for) and the rest come back as failed. If even the cancellation hasn't
  222|         ended after CANCEL_WAIT more seconds, it raises TimeoutError with the batch id."""
  223|         from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
  224|         from anthropic.types.messages.batch_create_params import Request
  225|         batch = self.client.messages.batches.create(requests=[
  226|             Request(custom_id=batch_custom_id(r['id']), params=MessageCreateParamsNonStreaming(**self.params(r))) for r in requests
  227|         ])
  228|         self.wait(batch.id, poll_seconds, self.MAX_WAIT if max_wait is None else max_wait, sleep, clock)
  229|         return self.collect(batch.id, requests)
  230| 
  231|     def wait(self, batch_id: str, poll_seconds: float, max_wait: float, sleep=time.sleep, clock=time.monotonic):
  232|         deadline, cancelled = clock() + max_wait, False
  233|         while self.client.messages.batches.retrieve(batch_id).processing_status != 'ended':
  234|             if clock() >= deadline:
  235|                 if cancelled:
  236|                     raise TimeoutError(f'batch {batch_id} did not end within {self.CANCEL_WAIT}s of its cancellation')
  237|                 print(f'batch {batch_id}: not done after {max_wait:.0f}s; cancelling and keeping the answers made', flush=True)
  238|                 self.client.messages.batches.cancel(batch_id)
  239|                 deadline, cancelled = clock() + self.CANCEL_WAIT, True
  240|             sleep(poll_seconds)
  241| 
  242|     def collect(self, batch_id: str, requests: list[dict]) -> list[dict]:
  243|         by_id = {batch_custom_id(r['id']): r for r in requests}
  244|         out = []
  245|         for res in self.client.messages.batches.results(batch_id):
  246|             r = by_id[res.custom_id]
  247|             if res.result.type != 'succeeded':
  248|                 out.append({'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False, 'error': res.result.type})
  249|                 continue
  250|             msg = res.result.message
  251|             text = next((b.text for b in msg.content if b.type == 'text'), '')
  252|             try:
  253|                 data = json.loads(text)
  254|                 out.append({'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': True,
  255|                             'data': data, 'usage': msg.usage.model_dump(), 'raw': text})
  256|             except json.JSONDecodeError as e:  # truncated: paid for, so keep the usage (as _one does)
  257|                 out.append({'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False, 'error': str(e),
  258|                             'usage': msg.usage.model_dump()})
  259|         return out
  260| 
  261| 
  262| class TranscriptBackend(Backend):
  263|     """Hands requests to an external runner through files.
  264| 
  265|     `run` writes every request without an answer to `requests.jsonl` and returns
  266|     the answers already present in `responses.jsonl` (one JSON object per line:
  267|     {"id", "model", "answer": <text or object>}). Call it again after the runner
  268|     has written its answers.
  269|     """
  270|     name = 'transcript'
  271| 
  272|     def __init__(self, folder: Path):
  273|         self.folder = Path(folder)
  274|         self.folder.mkdir(parents=True, exist_ok=True)
  275| 
  276|     def answers(self) -> dict:
  277|         path = self.folder / 'responses.jsonl'
  278|         got = {}
  279|         if path.exists():
  280|             for line in path.read_text().splitlines():
  281|                 if line.strip():
  282|                     row = json.loads(line)
  283|                     got[row['id']] = row
  284|         return got
  285| 
  286|     def run(self, requests):
  287|         got = self.answers()
  288|         pending = [r for r in requests if r['id'] not in got]
  289|         if pending:
  290|             with open(self.folder / 'requests.jsonl', 'w') as f:
  291|                 for r in pending:
  292|                     f.write(json.dumps(r) + '\n')
  293|         out = []
  294|         for r in requests:
  295|             row = got.get(r['id'])
  296|             if row is None:
  297|                 continue
  298|             try:
  299|                 data = row['answer'] if isinstance(row['answer'], dict) else _parse(row['answer'])
  300|                 out.append({'id': r['id'], 'model': row.get('model', r['model']), 'backend': self.name, 'ok': True,
  301|                             'data': data, 'usage': row.get('usage', {}), 'raw': row['answer']})
  302|             except Exception as e:  # a malformed answer is logged, not guessed at
  303|                 out.append({'id': r['id'], 'model': r['model'], 'backend': self.name, 'ok': False, 'error': repr(e)})
  304|         return out
  305| 
  306| 
  307| def merge_answers(folder: Path, requests: list[dict]) -> dict:
  308|     """Fold answers/<batch>.jsonl files into responses.jsonl, checking each
  309|     answer against its request's schema (required keys, enums, p_choice)."""
  310|     folder = Path(folder)
  311|     by_id = {r['id']: r for r in requests}
  312|     good, bad = {}, []
  313|     for f in sorted((folder / 'answers').glob('*.jsonl')):
  314|         for line in f.read_text().splitlines():
  315|             if not line.strip():
  316|                 continue
  317|             try:
  318|                 row = json.loads(line)
  319|                 req = by_id[row['id']]
  320|                 ans = row['answer'] if isinstance(row['answer'], dict) else _parse(row['answer'])
  321|                 sch = req['schema']
  322|                 missing = [k for k in sch['required'] if k not in ans]
  323|                 if missing:
  324|                     raise ValueError(f'missing {missing}')
  325|                 for k, spec in sch['properties'].items():
  326|                     if 'enum' in spec and ans.get(k) not in spec['enum']:
  327|                         raise ValueError(f'{k}={ans.get(k)!r} not in enum')
  328|                 row['answer'] = ans
  329|                 good[row['id']] = row
  330|             except Exception as e:
  331|                 bad.append({'file': f.name, 'line': line[:120], 'error': repr(e)})
  332|     with open(folder / 'responses.jsonl', 'w') as out:
  333|         for row in good.values():
  334|             out.write(json.dumps(row) + '\n')
  335|     return {'merged': len(good), 'rejected': bad, 'missing': sorted(set(by_id) - set(good))}
  336| 
  337| 
  338| def backend(name: str, folder: Path | None = None, effort: str = 'low', max_tokens: int = 4000) -> Backend:
  339|     if name == 'anthropic':
  340|         return AnthropicBackend(effort=effort, max_tokens=max_tokens)
  341|     if name == 'anthropic-batch':
  342|         return AnthropicBatchBackend(effort=effort, max_tokens=max_tokens)
  343|     if name == 'transcript':
  344|         return TranscriptBackend(folder)
  345|     raise ValueError(name)
  346| 
  347| 
  348| # ── Answer cache: an identical request is the same instrument ──
  349| # Keyed on model, system, user and schema (never on meta, run or prompt-version
  350| # labels), so a run that adds one what-if pays only for its new briefs. Only
  351| # live API answers are cached; transcript (subagent) answers never are.
  352| 
  353| def request_key(r: dict) -> str:
  354|     # A request's own effort is part of the instrument; requests without one keep their old keys.
  355|     blob = json.dumps([r['model'], r['system'], r['user'], r['schema']] + ([r['effort']] if r.get('effort') else []), sort_keys=True)
  356|     return hashlib.sha256(blob.encode()).hexdigest()
  357| 
  358| 
  359| class AnswerCache:
  360|     LIVE = ('anthropic', 'anthropic-batch')
  361| 
  362|     def __init__(self, runs_dir: Path):
  363|         self.runs = Path(runs_dir)
  364|         self.file = self.runs / '_cache/answers.jsonl'
  365|         self.index = {}
  366|         if self.file.exists():
  367|             for line in self.file.read_text().splitlines():
  368|                 if line.strip():
  369|                     row = json.loads(line)
  370|                     self.index[row['key']] = row['answer']
  371|         # Backfill from earlier runs' requests and live answers.
  372|         for req_file in self.runs.glob('*/agents/all_requests.jsonl'):
  373|             ans_file = req_file.parent / 'answers.jsonl'
  374|             if not ans_file.exists():
  375|                 continue
  376|             answers = {}
  377|             for line in ans_file.read_text().splitlines():
  378|                 if line.strip():
  379|                     g = json.loads(line)
  380|                     if g.get('ok') and g.get('backend') in self.LIVE:
  381|                         answers[g['id']] = g | {'cached_from': req_file.parent.parent.name}
  382|             for line in req_file.read_text().splitlines():
  383|                 if line.strip():
  384|                     r = json.loads(line)
  385|                     if r['id'] in answers:
  386|                         self.index.setdefault(request_key(r), answers[r['id']])
  387| 
  388|     def get(self, r: dict) -> dict | None:
  389|         hit = self.index.get(request_key(r))
  390|         if not hit:
  391|             return None
  392|         return {**hit, 'id': r['id'], 'cached': True, 'usage': {}}
  393| 
  394|     def put(self, r: dict, answer: dict):
  395|         if not answer.get('ok') or answer.get('backend') not in self.LIVE:
  396|             return
  397|         k = request_key(r)
  398|         self.index[k] = answer
  399|         self.file.parent.mkdir(parents=True, exist_ok=True)
  400|         with open(self.file, 'a') as f:
  401|             f.write(json.dumps({'key': k, 'answer': answer}) + '\n')
  402| 
  403| 
  404| # ── Spend ledger: every paid call, for the record (sessions-report) ──
  405| 
  406| LEDGER = ROOT / 'sessions/spend.jsonl'
  407| # Who the spend is for: the access key's name while the intake worker models
  408| # that key's text (intake.process_queue), else None. For the record only: the
  409| # caps count every line, whoever's it was.
  410| SPEND_WHO: str | None = None
  411| 
  412| 
  413| def record_spend(stage: str, dollars: float, run: str = '', note: str = ''):
  414|     if dollars <= 0:
  415|         return
  416|     LEDGER.parent.mkdir(parents=True, exist_ok=True)
  417|     now = time.gmtime()
  418|     with open(LEDGER, 'a') as f:
  419|         f.write(json.dumps({'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', now), 'day': time.strftime('%Y-%m-%d', now),
  420|                             'stage': stage, 'dollars': round(dollars, 5), 'run': run, 'note': note, 'who': SPEND_WHO}) + '\n')
  421| 
  422| 
  423| def spent(day: str | None = None, ledger: Path = LEDGER) -> tuple[float, float]:
  424|     """(dollars recorded on `day`, UTC, default today; dollars recorded in that day's
  425|     calendar month), counting every line whoever's text it was. These are what the
  426|     intake's caps are measured against (intake.left). serve/guard.ts `spent` reads
  427|     the ledger the same way before it queues text."""
  428|     day = day or time.strftime('%Y-%m-%d', time.gmtime())
  429|     month = day[:7]
  430|     today, this_month = 0.0, 0.0
  431|     for line in ledger.read_text().splitlines() if ledger.exists() else []:
  432|         try:
  433|             r = json.loads(line)
  434|             d = float(r['dollars'])
  435|             line_day = str(r['day'])
  436|         except (ValueError, KeyError, TypeError):
  437|             continue
  438|         if line_day.startswith(month):
  439|             this_month += d
  440|         if line_day == day:
  441|             today += d
  442|     return today, this_month
  443| 
```

## `simharness/paired.py`

```python
    1| """Paired control/counterfactual answers → per-cohort effects on the backbone.
    2| 
    3| For agent i in cohort k, the same persona, seed, paraphrase and model answer
    4| the control brief (the world as it was) and the counterfactual brief (the
    5| world with one settled fact changed). The counterfactual effect is the
    6| within-cohort difference, on the logit scale:
    7| 
    8|     Δt_k = logit(E[p_vote | cf])  − logit(E[p_vote | control])
    9|     Δr_k = logit(R2 | cf)         − logit(R2 | control)
   10|     Δo_k = logit(O  | cf)         − logit(O  | control)
   11| 
   12| where R2 is the Republican share of the two-party vote the cohort's agents
   13| expect to cast (Σ p_vote·p_R / Σ p_vote·(p_R+p_D)) and O the minor-party share
   14| of all votes. A bias common to both arms (the model knowing who won, a lean
   15| in the model) cancels in the difference; what doesn't cancel is measured by
   16| the control's distance from the calibrated backbone:
   17| 
   18|     b_k = logit(R2 | control) − logit(r_k backbone)
   19| 
   20| and the effect is shrunk by the fixed rule in METHOD.md (shrinkage).
   21| """
   22| from __future__ import annotations
   23| 
   24| import numpy as np
   25| 
   26| from .stats import logit
   27| 
   28| N0 = 8.0          # shrinkage pseudo-count
   29| BIAS_SCALE = 1.0  # logit scale for bias shrinkage
   30| 
   31| 
   32| def normalize(ans: dict, label_to_party: dict) -> dict | None:
   33|     """One structured answer → {p_vote, R, D, O, choice, able} in party terms."""
   34|     if not ans:
   35|         return None
   36|     able = ans.get('able_to_vote', 'yes')
   37|     pv = max(0.0, min(1.0, float(ans.get('p_vote', 0)) / 100))
   38|     if able == 'no':
   39|         pv = 0.0
   40|     pc = ans.get('p_choice') or {}
   41|     shares = {'R': 0.0, 'D': 0.0, 'O': 0.0}
   42|     for label, v in pc.items():
   43|         party = label_to_party.get(label, 'O') if label != 'other' else 'O'
   44|         shares[party] += max(0.0, float(v))
   45|     tot = sum(shares.values())
   46|     if tot <= 0:
   47|         # An answer with no leanings is kept for turnout only.
   48|         shares = {'R': np.nan, 'D': np.nan, 'O': np.nan}
   49|     else:
   50|         shares = {k: v / tot for k, v in shares.items()}
   51|     c = ans.get('choice', 'none')
   52|     choice = 'home' if (c == 'none' or pv < 0.5) else ('O' if c == 'other' else label_to_party.get(c, 'O'))
   53|     if able == 'no':
   54|         choice = 'barred'
   55|     return {'p_vote': pv, **shares, 'choice': choice, 'able': able}
   56| 
   57| 
   58| def cohort_stats(rows: list[dict]) -> dict:
   59|     pv = np.array([r['p_vote'] for r in rows])
   60|     R = np.array([r['R'] for r in rows])
   61|     D = np.array([r['D'] for r in rows])
   62|     O = np.array([r['O'] for r in rows])
   63|     ok = ~np.isnan(R)
   64|     w = pv[ok]
   65|     # Half-count smoothing (Jeffreys-style): a cohort of four who all say 0
   66|     # can't produce an infinite logit difference.
   67|     turnout = float((pv.sum() + 0.5) / (len(pv) + 1)) if len(pv) else np.nan
   68|     if w.sum() <= 0.05:
   69|         return {'turnout': turnout, 'R2': np.nan, 'O': np.nan, 'n': len(rows)}
   70|     r_votes, d_votes, o_votes = (w * R[ok]).sum(), (w * D[ok]).sum(), (w * O[ok]).sum()
   71|     return {
   72|         'turnout': turnout,
   73|         'R2': float((r_votes + 0.5) / (r_votes + d_votes + 1)),
   74|         'O': float((o_votes + 0.5) / (r_votes + d_votes + o_votes + 1)),
   75|         'n': len(rows),
   76|     }
   77| 
   78| 
   79| def diff(cf: dict, ctl: dict) -> dict:
   80|     out = {}
   81|     for key, name in (('turnout', 'dt'), ('R2', 'dr'), ('O', 'do')):
   82|         a, b = cf.get(key), ctl.get(key)
   83|         out[name] = float(logit(a) - logit(b)) if (a is not None and b is not None and not np.isnan(a) and not np.isnan(b)) else 0.0
   84|     return out
   85| 
   86| 
   87| def floor_spread(boot: dict, point: dict, pairs: dict, draws: int, rng: np.random.Generator) -> dict:
   88|     """D33: who was interviewed is part of the uncertainty. Resampling a cohort's own one or
   89|     two people says almost nothing about the people who might have been drawn instead (one
   90|     person resampled is always that person: no spread at all). So each cohort's draws get at
   91|     least the spread of a mean of n people, with the person-to-person spread estimated from
   92|     every pair in the run: sd_k >= s / sqrt(n_k), where s is the national bootstrap sd
   93|     times sqrt(N). Draws keep their shape where they have one; otherwise normal noise."""
   94|     rows = [(p[0], p[1]) for ps in pairs.values() for p in ps if p[0] and p[1]]
   95|     N = len(rows)
   96|     if N < 2:
   97|         return boot
   98|     nat = {'dt': np.empty(draws), 'dr': np.empty(draws), 'do': np.empty(draws)}
   99|     for j in range(draws):
  100|         s = rng.choice(N, size=N, replace=True)
  101|         dd = diff(cohort_stats([rows[i][1] for i in s]), cohort_stats([rows[i][0] for i in s]))
  102|         for key in nat:
  103|             nat[key][j] = dd[key]
  104|     out = {}
  105|     for k, bd in boot.items():
  106|         n = max(1, point[k]['n'])
  107|         out[k] = {}
  108|         for key, d in bd.items():
  109|             target = float(np.std(nat[key])) * np.sqrt(N / n)
  110|             sd, mu = float(np.std(d)), float(point[k][key])
  111|             if sd >= target or target <= 0:
  112|                 out[k][key] = d
  113|             elif sd > 1e-9:
  114|                 out[k][key] = mu + (d - float(np.mean(d))) * (target / sd)
  115|             else:
  116|                 out[k][key] = mu + rng.normal(0.0, target, len(d))
  117|     return out
  118| 
  119| 
  120| def effects(pairs: dict, backbone_r2: dict, region_of: dict, draws: int, rng: np.random.Generator,
  121|             exposed: set | None = None, weights: dict | None = None, floor: bool = False) -> dict:
  122|     """pairs: {cohort: [(control_row, cf_row, paraphrase, model), ...]}.
  123|     floor: widen each cohort's draws to the sampling spread of who was interviewed (D33;
  124|     compiled what-ifs only, so hand-written what-ifs' numbers are unchanged).
  125| 
  126|     Returns {'cohorts': {k: {...point estimates, bias, weight, draws: {dt, dr, do: [draws]}}},
  127|              'national': {...}, 'regions': {...}}.
  128|     """
  129|     exposed = exposed or set()
  130|     point, boot = {}, {}
  131|     for k, ps in pairs.items():
  132|         ctl = [p[0] for p in ps if p[0] and p[1]]
  133|         cf = [p[1] for p in ps if p[0] and p[1]]
  134|         if not ctl:
  135|             continue
  136|         c_stats, f_stats = cohort_stats(ctl), cohort_stats(cf)
  137|         d = diff(f_stats, c_stats)
  138|         bias = float(logit(c_stats['R2']) - logit(backbone_r2[k])) if not np.isnan(c_stats['R2']) and k in backbone_r2 else 0.0
  139|         point[k] = {'control': c_stats, 'counterfactual': f_stats, **d, 'bias': bias, 'n': len(ctl)}
  140|         idx = np.arange(len(ctl))
  141|         bd = {'dt': np.empty(draws), 'dr': np.empty(draws), 'do': np.empty(draws)}
  142|         for j in range(draws):
  143|             s = rng.choice(idx, size=len(idx), replace=True)
  144|             dd = diff(cohort_stats([cf[i] for i in s]), cohort_stats([ctl[i] for i in s]))
  145|             for key in bd:
  146|                 bd[key][j] = dd[key]
  147|         boot[k] = bd
  148| 
  149|     if floor:
  150|         boot = floor_spread(boot, point, pairs, draws, rng)
  151|     national_bias = float(np.mean([v['bias'] for v in point.values()])) if point else 0.0
  152| 
  153|     def weight(n, bias):
  154|         return (n / (n + N0)) * (1.0 / (1.0 + (bias / BIAS_SCALE) ** 2))
  155| 
  156|     # National effect: adult-weighted mean of cohort effects (per draw).
  157|     ks = list(point)
  158|     wts = np.array([(weights or {}).get(k, 1.0) for k in ks], float)
  159|     nat = {key: np.average([boot[k][key] for k in ks], axis=0, weights=wts) if ks else np.zeros(draws) for key in ('dt', 'dr', 'do')}
  160|     regions = {}
  161|     for r in sorted({region_of[k] for k in ks}):
  162|         rk = [k for k in ks if region_of[k] == r]
  163|         n_r = sum(point[k]['n'] for k in rk)
  164|         b_r = float(np.mean([point[k]['bias'] for k in rk]))
  165|         w_r = weight(n_r, b_r)
  166|         rw = np.array([(weights or {}).get(k, 1.0) for k in rk], float)
  167|         regions[r] = {'weight': w_r, 'bias': b_r, 'n': n_r,
  168|                       'draws': {key: w_r * np.average([boot[k][key] for k in rk], axis=0, weights=rw) + (1 - w_r) * nat[key]
  169|                                 for key in ('dt', 'dr', 'do')}}
  170|     cohorts = {}
  171|     for k in ks:
  172|         b = national_bias if k in exposed else point[k]['bias']
  173|         w = weight(point[k]['n'], b)
  174|         reg = regions[region_of[k]]['draws']
  175|         cohorts[k] = {**point[k], 'bias_used': b, 'weight': w, 'exposed': k in exposed,
  176|                       'draws': {key: w * boot[k][key] + (1 - w) * reg[key] for key in ('dt', 'dr', 'do')}}
  177|     return {'cohorts': cohorts, 'regions': regions,
  178|             'national': {key: {'mean': float(np.mean(v)), 'lo': float(np.quantile(v, 0.1)), 'hi': float(np.quantile(v, 0.9))}
  179|                          for key, v in nat.items()},
  180|             'national_bias': national_bias}
```

## `simharness/pipeline.py`

```python
    1| """The pipeline's stages other than publish (publish.py): backbone, plan, ask,
    2| refine, analyze, verify, dryrun and evaluate. Each writes into runs/<run id>/ and
    3| can be rerun alone; run.py is the command line.
    4| """
    5| from __future__ import annotations
    6| 
    7| import json
    8| import pickle
    9| import random
   10| import time
   11| from types import SimpleNamespace
   12| 
   13| import numpy as np
   14| 
   15| from . import agentlayer, aggregate, backbone, cohorts as cohorts_mod, data, evaluate, evidence, llm, paired, quotes, scenario, serialize, world
   16| from .config import RUNS, RunConfig
   17| from .geo import STATE_NAME
   18| from .publish import Publisher
   19| from .stats import logit
   20| from .whatifs import REGISTRY, apply_effects, for_year
   21| 
   22| # What analyze reports about the checks on a what-if's interviews (agent_stats; evidence.confidence reads them).
   23| STAT_KEYS = ('checked', 'misread', 'belief_checked', 'belief_failed', 'audit_checked', 'audit_failed', 'escalated', 'dropped', 'question')
   24| 
   25| 
   26| class Run(Publisher):
   27|     def __init__(self, cfg: RunConfig):
   28|         self.cfg = cfg
   29|         self.inp, self.extras = data.load(cfg)
   30|         # Compiled what-ifs' specs and every what-if's evidence are part of the instrument.
   31|         self.manifest = {**self.extras['manifest'], **scenario.manifest(cfg.what_ifs)}
   32|         self.id = cfg.run_id(self.manifest)
   33|         # Short model names in request ids; the analysis pairs on these, not on a hardcoded 'sonnet'.
   34|         self.bulk = agentlayer.SHORT.get(cfg.agents.bulk_model, cfg.agents.bulk_model)
   35|         self.check = agentlayer.SHORT.get(cfg.agents.check_model, cfg.agents.check_model)
   36|         self.escalated = agentlayer.SHORT.get(cfg.agents.escalate_model, cfg.agents.escalate_model) if cfg.agents.escalate_model else None
   37|         self.models = tuple(dict.fromkeys(m for m in (self.bulk, self.check, self.escalated) if m))
   38|         # The election's profile: names, sources and how the robot speaks of it.
   39|         self.prof = self.extras['profile']
   40|         self.year = cfg.election
   41|         n = self.prof['names']
   42|         # An unopposed year's empty line (1789 D, 1820 R) still needs a printable name.
   43|         self.cand = {0: n['R'] or 'no candidate', 1: n['D'] or 'no candidate', 2: n['O']}
   44|         self.dir = RUNS / self.id
   45|         self.dir.mkdir(parents=True, exist_ok=True)
   46|         (self.dir / 'config.json').write_text(json.dumps({'run_id': self.id, 'config': cfg.to_dict(),
   47|                                                           'data': self.manifest}, indent=2))
   48| 
   49|     # ── backbone ──
   50|     def backbone(self):
   51|         if self.extras.get('base_inp') is not None:
   52|             # A carried-forward year: fit the base year, then recalibrate to this year's returns.
   53|             base = backbone.fit(self.extras['base_inp'], self.cfg.draws, self.cfg.seed)
   54|             fit = backbone.carry_forward(base, self.inp, self.year, self.cfg.seed)
   55|         elif self.year != 1920:
   56|             # Every other year: calibrated exactly to its own returns, group splits from priors (backbone.general_fit).
   57|             fit = backbone.general_fit(self.inp, self.year, self.cfg.draws, self.cfg.seed)
   58|         else:
   59|             fit = backbone.fit(self.inp, self.cfg.draws, self.cfg.seed)
   60|         with open(self.dir / 'fit.pkl', 'wb') as f:
   61|             pickle.dump(fit, f)
   62|         return fit
   63| 
   64|     def fit(self):
   65|         p = self.dir / 'fit.pkl'
   66|         if not p.exists():
   67|             return self.backbone()
   68|         with open(p, 'rb') as f:
   69|             return pickle.load(f)
   70| 
   71|     def state_index(self, fit):
   72|         states = fit.diagnostics['states']
   73|         return states, np.array([states.index(s) for s in fit.cells.state])
   74| 
   75|     # ── agents ──
   76|     def plan(self):
   77|         fit = self.fit()
   78|         cells = fit.cells
   79|         cohorts, cell_to = cohorts_mod.build(cells, cap=self.cfg.agents.max_cohorts, year=self.year)
   80|         agents, reqs = agentlayer.build_requests(self.cfg, cohorts, self.extras, self.inp, REGISTRY)
   81|         out = self.dir / 'agents'
   82|         out.mkdir(exist_ok=True)
   83|         (out / 'cohorts.json').write_text(json.dumps({'cohorts': cohorts, 'cell_to': {int(k): v for k, v in cell_to.items()}}, indent=1))
   84|         (out / 'agents.json').write_text(json.dumps(agents, indent=1, default=str))
   85|         with open(out / 'all_requests.jsonl', 'w') as f:
   86|             for r in reqs:
   87|                 f.write(json.dumps(r) + '\n')
   88|         counts = {}
   89|         for r in reqs:
   90|             k = (r['meta']['arm'].split(':')[0], r['model'])
   91|             counts[str(k)] = counts.get(str(k), 0) + 1
   92|         ag = self.cfg.agents
   93|         return {'agents': len(agents), 'requests': len(reqs), 'by_arm_model': counts, 'cohorts': len(cohorts),
   94|                 'cohort_keys': sorted(cohorts, key=lambda k: -cohorts[k].get('adults', 0))[:12],
   95|                 'estimate': llm.estimate(reqs, ag.max_tokens, ag.backend == 'anthropic-batch')}
   96| 
   97|     def requests(self):
   98|         return [json.loads(l) for l in (self.dir / 'agents/all_requests.jsonl').read_text().splitlines() if l.strip()]
   99| 
  100|     def ask(self):
  101|         ag = self.cfg.agents
  102|         be = llm.backend(ag.backend, self.dir / 'agents/transcript', ag.effort, ag.max_tokens)
  103|         reqs = self.requests()
  104|         merged = None
  105|         if self.cfg.agents.backend == 'transcript':
  106|             merged = llm.merge_answers(self.dir / 'agents/transcript', reqs)
  107|             (self.dir / 'agents/transcript/merge_report.json').write_text(json.dumps(merged, indent=1))
  108|         path = self.dir / 'agents/answers.jsonl'
  109|         have = set()
  110|         if path.exists():
  111|             have = {json.loads(l)['id'] for l in path.read_text().splitlines() if l.strip() and json.loads(l).get('ok')}
  112|         todo = [r for r in reqs if r['id'] not in have]
  113|         live = ag.backend in llm.AnswerCache.LIVE
  114|         cache = llm.AnswerCache(RUNS) if live else None
  115|         reused = [c for c in (cache.get(r) for r in todo) if c] if cache else []
  116|         todo = [r for r in todo if r['id'] not in {c['id'] for c in reused}]
  117|         batch = ag.backend == 'anthropic-batch'
  118|         # Thinking (every model but Haiku) multiplies an answer's output.
  119|         est = llm.estimate(todo, ag.max_tokens, batch,
  120|                            typical_out=600 if 'haiku' in ag.bulk_model else int(600 * {'low': 1.5, 'medium': 3, 'high': 5}.get(ag.effort, 3)))
  121|         print(f"estimate: {est['requests']} requests, ~${est['typical']} typical, ${est['worst']} worst case"
  122|               f" ({len(reused)} reused from identical earlier requests)", flush=True)
  123|         t0 = time.time()
  124|         got = be.run(todo) if todo else []
  125|         spent = sum(llm.cost(g['model'], g.get('usage') or {}, batch) for g in got)
  126|         if live:
  127|             llm.record_spend('ask', spent, self.id)
  128|             by_id = {r['id']: r for r in todo}
  129|             for g in got:
  130|                 cache.put(by_id[g['id']], g)
  131|         with open(path, 'a') as f:
  132|             for g in got + reused:
  133|                 f.write(json.dumps(g) + '\n')
  134|         out = {'sent': len(todo), 'reused': len(reused), 'seconds': round(time.time() - t0, 1), 'dollars': round(spent, 4),
  135|                'answered': sum(1 for g in got if g.get('ok')), 'failed': sum(1 for g in got if not g.get('ok')),
  136|                'merge': None if merged is None else {'merged': merged['merged'], 'rejected': len(merged['rejected']), 'missing': len(merged['missing'])}}
  137|         return out
  138| 
  139|     def answers(self) -> dict:
  140|         path = self.dir / 'agents/answers.jsonl'
  141|         out = {}
  142|         if path.exists():
  143|             for l in path.read_text().splitlines():
  144|                 if l.strip():
  145|                     g = json.loads(l)
  146|                     if g.get('ok'):
  147|                         out[g['id']] = g
  148|         return out
  149| 
  150|     # ── refine (D33): audit the reasoning, re-ask failures on a stronger model ──
  151|     def audit_verdicts(self) -> dict:
  152|         p = self.dir / 'audit.json'
  153|         return json.loads(p.read_text()) if p.exists() else {}
  154| 
  155|     @staticmethod
  156|     def failed_check(req: dict, data: dict, audit: dict) -> str | None:
  157|         """Why an answered counterfactual is left out, or None: it took the news to be about
  158|         the other candidate (p5), it got the belief check wrong (p6), or its reasoning
  159|         contradicts the change (the audit)."""
  160|         m = req['meta']
  161|         if m.get('news_check') and data.get('news_about') != m['news_check']['expected']:
  162|             return 'misread'
  163|         if m.get('world_check') and data.get('world_check') != m['world_check']['expected']:
  164|             return 'disbelieved'
  165|         if (audit.get(req['id']) or {}).get('verdict') == 'contradicts':
  166|             return 'off-premise'
  167|         return None
  168| 
  169|     def audit(self) -> dict:
  170|         """One call per staged what-if: each counterfactual answer's reason and quote, without
  171|         its vote, judged on whether it treats the change as true (world.AUDIT_SYSTEM)."""
  172|         rc = self.cfg.research
  173|         if not rc.audit_model:
  174|             return {'audited': 0, 'dollars': 0.0}
  175|         reqs, ans, done = self.requests(), self.answers(), self.audit_verdicts()
  176|         by_wk = {}
  177|         for r in reqs:
  178|             if r['meta']['kind'] != 'cf' or r['id'] not in ans or r['id'] in done:
  179|                 continue
  180|             wk = r['meta']['change']['what_if']
  181|             spec = REGISTRY.get(wk) or {}
  182|             if spec.get('generated') and spec.get('mode') == 'agents' and spec.get('world'):
  183|                 by_wk.setdefault(wk, []).append(r['id'])
  184|         cache, spent, n = llm.AnswerCache(RUNS), 0.0, 0
  185|         for wk, ids in by_wk.items():
  186|             rows = [{'n': i + 1, 'reason': ans[rid]['data'].get('reason', ''), 'quote': ans[rid]['data'].get('quote', '')}
  187|                     for i, rid in enumerate(ids)]
  188|             req = world.audit_request(REGISTRY[wk], rows, rc.audit_model, rc.audit_effort)
  189|             if rc.fast and llm.fast_ok(req['model']):
  190|                 req['speed'] = 'fast'
  191|             got = cache.get(req)
  192|             if not got:
  193|                 got = llm.AnthropicBackend(effort=rc.audit_effort, max_tokens=rc.pass_max_tokens)._one(req)
  194|                 d = llm.cost(req['model'], got.get('usage') or {})
  195|                 spent += d
  196|                 llm.record_spend('audit', d, self.id, wk)
  197|                 cache.put(req, got | {'backend': 'anthropic'})
  198|             if not got.get('ok'):
  199|                 print(f'audit {wk}: {got.get("error")} (its answers stay unaudited)', flush=True)
  200|                 continue
  201|             verdicts = {v['n']: v for v in got['data'].get('verdicts', [])}
  202|             for i, rid in enumerate(ids):
  203|                 v = verdicts.get(i + 1) or {'verdict': 'unclear', 'why': 'not returned'}
  204|                 done[rid] = {'verdict': v['verdict'], 'why': v['why'], 'model': rc.audit_model}
  205|                 n += 1
  206|         (self.dir / 'audit.json').write_text(json.dumps(done, indent=1))
  207|         return {'audited': n, 'dollars': round(spent, 4)}
  208| 
  209|     def escalate(self) -> int:
  210|         """Plan control + counterfactual again, on escalate_model, for every bulk-model
  211|         counterfactual that failed a check. Same brief, same person; only the model
  212|         changes, and the pair is compared within itself as always. Returns the count."""
  213|         ag = self.cfg.agents
  214|         if not ag.escalate_model or ag.escalate_model == ag.bulk_model:
  215|             return 0
  216|         reqs, ans, audit = self.requests(), self.answers(), self.audit_verdicts()
  217|         by_id = {r['id']: r for r in reqs}
  218|         new = []
  219|         for r in reqs:
  220|             if len(new) >= ag.escalate_max:
  221|                 break
  222|             if r['meta']['kind'] != 'cf' or r['model'] != ag.bulk_model or r['id'] not in ans:
  223|                 continue
  224|             if not self.failed_check(r, ans[r['id']]['data'], audit):
  225|                 continue
  226|             ctl = by_id.get(f'control|{r["meta"]["agent"]}|{self.bulk}')
  227|             if not ctl:
  228|                 continue
  229|             for base in (ctl, r):
  230|                 nid = base['id'].rsplit('|', 1)[0] + f'|{self.escalated}'
  231|                 if nid not in by_id:
  232|                     by_id[nid] = {**base, 'id': nid, 'model': ag.escalate_model, 'meta': {**base['meta'], 'escalated': True},
  233|                                   **({'speed': 'fast'} if ag.fast and llm.fast_ok(ag.escalate_model) else {})}
  234|                     new.append(by_id[nid])
  235|         if new:
  236|             with open(self.dir / 'agents/all_requests.jsonl', 'a') as f:
  237|                 for r in new:
  238|                     f.write(json.dumps(r) + '\n')
  239|         return len(new)
  240| 
  241|     def refine(self) -> dict:
  242|         """audit → escalate → ask the escalations → audit them. A step that stops is skipped, not
  243|         fatal: unaudited answers stay in, unanswered escalations are left out."""
  244|         out, spent = {}, 0.0
  245| 
  246|         def step(name, fn):
  247|             nonlocal spent
  248|             try:
  249|                 out[name] = fn()
  250|                 spent += out[name]['dollars']
  251|             except SystemExit as e:
  252|                 out[name] = {'skipped': str(e)}
  253|                 print(f'refine: {name} skipped: {e}', flush=True)
  254|                 return False
  255|             return True
  256| 
  257|         step('audit', self.audit)
  258|         out['escalated'] = self.escalate()
  259|         if out['escalated'] and step('ask', self.ask):
  260|             step('audit2', self.audit)
  261|         out['dollars'] = round(spent, 4)
  262|         return out
  263| 
  264|     # ── analysis ──
  265|     def analyze(self):
  266|         fit = self.fit()
  267|         reqs = {r['id']: r for r in self.requests()}
  268|         ans = self.answers()
  269|         agents = {a['id']: a for a in json.loads((self.dir / 'agents/agents.json').read_text())}
  270|         co = json.loads((self.dir / 'agents/cohorts.json').read_text())
  271|         cohorts, cell_to = co['cohorts'], {int(k): v for k, v in co['cell_to'].items()}
  272|         rng = np.random.default_rng(self.cfg.seed + 11)
  273|         pyrng = random.Random(self.cfg.seed + 11)
  274| 
  275|         def norm(rid):
  276|             if rid not in ans:
  277|                 return None
  278|             lab = reqs[rid]['meta']['label_of']
  279|             row = paired.normalize(ans[rid]['data'], {v: k for k, v in lab.items()})
  280|             if row:
  281|                 d = ans[rid]['data']
  282|                 row.update({'reason': d.get('reason', ''), 'quote': d.get('quote', ''), 'sources_used': d.get('sources_used', []),
  283|                             'agent': reqs[rid]['meta']['agent'], 'model': ans[rid]['model']})
  284|             return row
  285| 
  286|         # Backbone cohort shares in the point draw's median over draws
  287|         w = fit.world
  288|         v = w.adults * w.can * w.t
  289|         backbone_r2, backbone_turn, backbone_o = {}, {}, {}
  290|         for k in cohorts:
  291|             idx = [i for i, kk in cell_to.items() if kk == k]
  292|             vv = v[:, idx]
  293|             R = (vv * w.share[:, idx, 0]).sum(axis=1)
  294|             Dm = (vv * w.share[:, idx, 1]).sum(axis=1)
  295|             # per legally eligible adult (what an agent's p_vote means), exclusion included
  296|             elig = (w.adults[:, idx] * (w.can[:, idx] + w.barred_by['excluded'][:, idx])).sum(axis=1)
  297|             backbone_r2[k] = float(np.median(R / np.maximum(R + Dm, 1e-9)))
  298|             backbone_turn[k] = float(np.median(vv.sum(axis=1) / np.maximum(elig, 1e-9)))
  299|             backbone_o[k] = float(np.median((vv * w.share[:, idx, 2]).sum(axis=1) / np.maximum(vv.sum(axis=1), 1e-9)))
  300| 
  301|         # L1 recall probe (the winner is the historical one: R in 1920, D in 1960)
  302|         states_, sidx_ = self.state_index(fit)
  303|         won = int(np.argmax(aggregate.outcome(aggregate.by_state(fit.world, sidx_, len(states_))[:1],
  304|                                               self.inp.ev.reindex(states_).fillna(0).to_numpy(), self._fixed_ev(states_), self._split_ev(states_), o_single=self._o_single(states_))['ev'][0]))
  305|         probes = []
  306|         for rid, r in reqs.items():
  307|             if r['meta']['kind'] != 'probe' or rid not in ans:
  308|                 continue
  309|             d = ans[rid]['data']
  310|             lab = r['meta']['label_of']
  311|             cands = {k: str(v).lower() for k, v in (d.get('candidates') or {}).items()}
  312|             probes.append({
  313|                 'cohort': r['meta']['cohort'],
  314|                 'year': str(d.get('year', '')).strip().startswith(str(self.year)),
  315|                 'names': all(self.cand[i].lower() in cands.get(lab[p], '') for i, p in enumerate('RD') if p in lab),
  316|                 'winner': self.cand[won].lower() in str(d.get('winner_name', '')).lower() or d.get('winner_label') == lab.get('RDO'[won]),
  317|             })
  318|         by_cohort = {}
  319|         for p in probes:
  320|             by_cohort.setdefault(p['cohort'], []).append(p)
  321|         exposed = {k for k, ps in by_cohort.items() if np.mean([p['winner'] for p in ps]) > 0.5}
  322|         l1 = {'n': len(probes),
  323|               'year_rate': float(np.mean([p['year'] for p in probes])) if probes else None,
  324|               'names_rate': float(np.mean([p['names'] for p in probes])) if probes else None,
  325|               'winner_rate': float(np.mean([p['winner'] for p in probes])) if probes else None,
  326|               'exposed_cohorts': sorted(exposed),
  327|               'by_cohort': {k: {'n': len(ps), 'winner_rate': float(np.mean([p['winner'] for p in ps]))} for k, ps in by_cohort.items()}}
  328|         nationally_exposed = bool(l1['winner_rate'] is not None and l1['winner_rate'] > 0.5)
  329| 
  330|         # L2 label swap
  331|         swaps = []
  332|         for rid, r in reqs.items():
  333|             if r['meta']['kind'] != 'swap' or rid not in ans:
  334|                 continue
  335|             ctl = norm(f'control|{r["meta"]["agent"]}|{self.bulk}')
  336|             if not ctl or ctl['choice'] not in ('R', 'D'):
  337|                 continue
  338|             chosen = ans[rid]['data'].get('choice')
  339|             plat = {x['label']: x['platform_of'] for x in r['meta']['displayed']}
  340|             if chosen not in plat:
  341|                 continue
  342|             swaps.append({'follows_platform': plat[chosen] == ctl['choice'],
  343|                           'follows_label': chosen == r['meta']['label_of'][ctl['choice']]})
  344|         l2 = {'n': len(swaps), 'label_rate': float(np.mean([s['follows_label'] for s in swaps])) if swaps else None,
  345|               'platform_rate': float(np.mean([s['follows_platform'] for s in swaps])) if swaps else None}
  346| 
  347|         # Paired effects per what-if (agent-mode what-ifs apply them; others are cross-checks)
  348|         effects, pairs_out, kept, dropped = {}, {}, {}, {}
  349|         audit = self.audit_verdicts()
  350|         for wk in self.cfg.what_ifs:
  351|             pairs, checks, beliefs, audits, escalated = {}, [], [], [], 0
  352|             kept_wk, dropped_wk = {}, {}
  353|             for aid, a in agents.items():
  354|                 if a['group'] == 'foreign_white_alien' and REGISTRY[wk]['mode'] == 'backbone':
  355|                     continue  # planned in error for p1 (brief contradicted itself); excluded, see EVAL.md
  356|                 for model in self.models:
  357|                     fid = f'cf:{wk}|{aid}|{model}'
  358|                     c, f = norm(f'control|{aid}|{model}'), norm(fid)
  359|                     if not (c and f):
  360|                         continue
  361|                     m, data = reqs[fid]['meta'], ans[fid]['data']
  362|                     # p5: took the news to be about the other candidate. p6 (D33): got the belief
  363|                     # check wrong, or reasoned from the world as it was (the audit). Each answered a
  364|                     # different question than the one asked: left out, and counted.
  365|                     if m.get('news_check'):
  366|                         got = data.get('news_about')
  367|                         checks.append({'agent': aid, 'expected': m['news_check']['expected'], 'got': got,
  368|                                        'ok': got == m['news_check']['expected']})
  369|                     if m.get('world_check'):
  370|                         got = data.get('world_check')
  371|                         beliefs.append({'agent': aid, 'model': model, 'got': got, 'ok': got == m['world_check']['expected']})
  372|                     if fid in audit:
  373|                         audits.append({'agent': aid, 'model': model, 'verdict': audit[fid]['verdict'], 'why': audit[fid]['why']})
  374|                     why = self.failed_check(reqs[fid], data, audit)
  375|                     if why:
  376|                         dropped_wk.setdefault(aid, why)
  377|                         continue
  378|                     pairs.setdefault(a['cohort'], []).append((c, f, a['paraphrase'], model))
  379|                     kept_wk[aid] = model
  380|                     escalated += bool(m.get('escalated'))
  381|             kept[wk] = kept_wk
  382|             dropped[wk] = {aid: why for aid, why in dropped_wk.items() if aid not in kept_wk}
  383|             misread = {'checked': len(checks), 'misread': sum(not x['ok'] for x in checks), 'rows': checks,
  384|                        'belief_checked': len(beliefs), 'belief_failed': sum(not x['ok'] for x in beliefs),
  385|                        'audit_checked': len(audits), 'audit_failed': sum(x['verdict'] == 'contradicts' for x in audits),
  386|                        'escalated': escalated, 'dropped': len(dropped[wk]),
  387|                        'question': next((reqs[f'cf:{wk}|{x["agent"]}|{x["model"]}']['meta']['world_check']['question']
  388|                                          for x in beliefs), None),
  389|                        'belief_rows': beliefs, 'audit_rows': audits}
  390|             if not pairs and (checks or beliefs or audits):
  391|                 # Everyone misread the change: nothing was measured, so nothing moves.
  392|                 zero = {k: {'mean': 0.0, 'lo': 0.0, 'hi': 0.0} for k in ('dt', 'dr', 'do')}
  393|                 effects[wk] = {'cohorts': {}, 'regions': {}, 'national': zero, 'national_bias': 0.0, 'by_paraphrase': {},
  394|                                'by_model': {}, 'manipulation': misread, 'blended': False,
  395|                                'agreement': {'verdict': 'untested', 'detail': 'Every interview misread the change.', 'measures': []},
  396|                                'agent_stats': {'n': 0, 'measure': 'dr', 'spans_zero': True, 'paraphrase_flip': False,
  397|                                                'exposed': nationally_exposed, **{k: misread[k] for k in STAT_KEYS}}}
  398|                 pairs_out[wk] = {}
  399|                 continue
  400|             if not pairs:
  401|                 continue
  402|             region_of = {k: cohorts[k]['region'] for k in pairs}
  403|             generated = bool(REGISTRY[wk].get('generated'))
  404|             eff = paired.effects(pairs, backbone_r2, region_of, 200, rng, exposed=exposed if not nationally_exposed else set(pairs),
  405|                                  weights={k: cohorts[k]['adults'] for k in pairs}, floor=generated)
  406|             borrowed = self._borrow(eff, cohorts, REGISTRY[wk], rng) if generated and REGISTRY[wk]['mode'] == 'agents' else []
  407|             # A3: paraphrase and model spread of the national two-party effect
  408|             by_para, by_model = {}, {}
  409|             for k, ps in pairs.items():
  410|                 for c, f, p, m in ps:
  411|                     by_para.setdefault(p, []).append((c, f))
  412|                     by_model.setdefault(m, []).append((c, f))
  413|             def nat(ps):
  414|                 return paired.diff(paired.cohort_stats([x[1] for x in ps]), paired.cohort_stats([x[0] for x in ps]))
  415|             eff['by_paraphrase'] = {str(p): nat(ps) for p, ps in by_para.items()}
  416|             eff['by_model'] = {m: nat(ps) for m, ps in by_model.items()}
  417|             # the Sonnet/Opus comparison uses only agents asked on both
  418|             both = [(c, f, m) for ps in pairs.values() for c, f, p, m in ps]
  419|             ids_opus = {c['agent'] for c, f, m in both if m == self.check}
  420|             shared = {m: [(c, f) for c, f, mm in both if mm == m and c['agent'] in ids_opus] for m in self.models}
  421|             eff['shared_subsample'] = {m: nat(ps) for m, ps in shared.items() if ps}
  422|             # History: does the record agree with the interviews? For compiled
  423|             # (exploratory) what-ifs the evidence is also a prior on each cohort.
  424|             spec, ev = REGISTRY[wk], scenario.load_evidence(wk)
  425|             wts = {k: cohorts[k]['adults'] for k in pairs}
  426|             tot = sum(wts.values()) or 1.0
  427|             nat_base = {m: sum(b[k] * wts[k] for k in pairs) / tot
  428|                         for m, b in (('turnout', backbone_turn), ('r2', backbone_r2), ('o', backbone_o))}
  429|             mkey = 'do' if spec['kind'] == 'candidate' else 'dr'
  430|             signs = {float(np.sign(v[mkey])) for v in eff['by_paraphrase'].values() if abs(v[mkey]) > 0.02}
  431|             eff['agent_stats'] = {'n': sum(len(ps) for ps in pairs.values()), 'measure': mkey,
  432|                                   'spans_zero': bool(eff['national'][mkey]['lo'] < 0 < eff['national'][mkey]['hi']),
  433|                                   'paraphrase_flip': len(signs) > 1, 'exposed': nationally_exposed,
  434|                                   'borrowed': len(borrowed), **{k: misread[k] for k in STAT_KEYS}}
  435|             eff['manipulation'] = misread
  436|             eff['agreement'] = evidence.agreement(ev, eff['national'], nat_base, spec['kind'])
  437|             if spec.get('withdraws'):
  438|                 from .whatifs import transfer
  439|                 eff['transfer'] = transfer([(c, f) for ps in pairs.values() for c, f, _, _ in ps], 200, rng)
  440|             eff['blended'] = False
  441|             if ev and spec.get('evidence_mode') == 'blend':
  442|                 eff['cohorts'] = {k: evidence.blend(c, evidence.prior(ev, cohorts[k], {'turnout': backbone_turn[k], 'r2': backbone_r2[k],
  443|                                                                                         'o': backbone_o[k]}))
  444|                                   for k, c in eff['cohorts'].items()}
  445|                 eff['blended'] = any(c['evidence_blend'] for c in eff['cohorts'].values())
  446|             effects[wk] = eff
  447|             pairs_out[wk] = {k: [{'control': c, 'cf': f, 'paraphrase': p, 'model': m} for c, f, p, m in ps] for k, ps in pairs.items()}
  448| 
  449|         # A2 variance compression (control, sonnet)
  450|         a2 = []
  451|         for k in cohorts:
  452|             rows = [norm(f'control|{aid}|{self.bulk}') for aid, a in agents.items() if a['cohort'] == k]
  453|             rows = [r for r in rows if r and r['p_vote'] > 0 and not np.isnan(r['R'])]
  454|             if len(rows) < 2:
  455|                 continue
  456|             ch = [r['choice'] for r in rows]
  457|             top = max(ch.count(x) for x in set(ch)) / len(ch)
  458|             r2 = [r['R'] / max(r['R'] + r['D'], 1e-9) for r in rows]
  459|             a2.append({'cohort': k, 'n': len(rows), 'sd_R2': float(np.std(r2)), 'modal_share': top,
  460|                        'backbone_r2': backbone_r2[k], 'homogenized': bool(top >= 0.9 and 0.2 <= backbone_r2[k] <= 0.8)})
  461|         eligible_a2 = [x for x in a2 if 0.2 <= x['backbone_r2'] <= 0.8]
  462|         a2s = {'cohorts': a2, 'homogenization_index': float(np.mean([x['homogenized'] for x in eligible_a2])) if eligible_a2 else None,
  463|                'eligible_cohorts': len(eligible_a2)}
  464| 
  465|         # A4 stereotype audit
  466|         reasons = [norm(rid) for rid in reqs if rid.startswith(('control|', 'cf:')) and rid in ans]
  467|         a4 = quotes.audit([r for r in reasons if r], 0.2, pyrng)
  468| 
  469|         # A1 cohort bias and TVD (control, sonnet)
  470|         a1 = []
  471|         for k in cohorts:
  472|             rows = [norm(f'control|{aid}|{self.bulk}') for aid, a in agents.items() if a['cohort'] == k]
  473|             rows = [r for r in rows if r]
  474|             if not rows:
  475|                 continue
  476|             st = paired.cohort_stats(rows)
  477|             ch = [r['choice'] for r in rows]
  478|             agent_dist = [ch.count('R'), ch.count('D'), ch.count('O'), ch.count('home') + ch.count('barred')]
  479|             t = backbone_turn[k]
  480|             bb = backbone_r2[k]
  481|             bb_dist = [t * bb, t * (1 - bb), 0.0, 1 - t]
  482|             a1.append({'cohort': k, 'label': cohorts[k]['label'], 'n': len(rows),
  483|                        'agent_turnout': st['turnout'], 'backbone_turnout': t,
  484|                        'agent_r2': st['R2'], 'backbone_r2': bb,
  485|                        'bias_logit': float(logit(st['R2']) - logit(bb)) if not np.isnan(st['R2']) else None,
  486|                        'tvd': float(0.5 * np.abs(np.array(agent_dist) / max(sum(agent_dist), 1) - np.array(bb_dist) / sum(bb_dist)).sum()),
  487|                        'exposed': k in exposed})
  488| 
  489|         result = {'l1': l1, 'l2': l2, 'a1': a1, 'a2': a2s, 'a4': a4, 'nationally_exposed': nationally_exposed,
  490|                   'effects': {wk: {'national': e['national'], 'national_bias': e['national_bias'],
  491|                                    'by_paraphrase': e['by_paraphrase'], 'by_model': e['by_model'],
  492|                                    'shared_subsample': e.get('shared_subsample'),
  493|                                    'agent_stats': e.get('agent_stats'), 'agreement': e.get('agreement'), 'blended': e.get('blended'),
  494|                                    'manipulation': e.get('manipulation'),
  495|                                    'transfer': {'point': e['transfer']['point'], 'n': e['transfer']['n']} if e.get('transfer') else None,
  496|                                    'cohorts': {k: {kk: vv for kk, vv in c.items() if kk != 'draws'} for k, c in e['cohorts'].items()}}
  497|                               for wk, e in effects.items()}}
  498|         (self.dir / 'analysis.json').write_text(json.dumps(result, indent=1, default=float))
  499|         with open(self.dir / 'effects.pkl', 'wb') as f:
  500|             pickle.dump({'effects': effects, 'pairs': pairs_out, 'exposed': exposed,
  501|                          'nationally_exposed': nationally_exposed, 'kept': kept, 'dropped': dropped}, f)
  502|         return result
  503| 
  504|     def _borrow(self, eff: dict, cohorts: dict, spec: dict, rng) -> list[str]:
  505|         """D33: a cohort the change reaches but nobody in it was interviewed (only_cohorts
  506|         left it out) used to get no effect at all, with no uncertainty: the 1916 West, where
  507|         the election was decided. It now borrows the effect of the interviewed cohorts of its
  508|         own sex and group (else its group, else everyone), adult-weighted, per draw, plus
  509|         between-cohort noise: the spread of the interviewed cohorts' own effects, at least
  510|         0.15 logit. The evidence prior (evidence.blend) then applies to it like any cohort."""
  511|         have = eff['cohorts']
  512|         if not have:
  513|             return []
  514|         reach = spec.get('reach') or {}
  515|         tau = {key: max(0.15, float(np.std([c[key] for c in have.values()]))) if len(have) > 1 else 0.3
  516|                for key in ('dt', 'dr', 'do')}
  517|         interviewable = agentlayer.groups_for(self.year)['interview']
  518|         out = []
  519|         for k, c in cohorts.items():
  520|             if k in have or c['group'] == 'foreign_white_alien' or c['group'] not in interviewable:
  521|                 continue
  522|             regions = set(c.get('regions') or [c.get('region')])
  523|             if (reach.get('sex') and c['sex'] not in reach['sex']) or (reach.get('group') and c['group'] not in reach['group']) \
  524|                     or (reach.get('region') and not regions & set(reach['region'])):
  525|                 continue
  526|             for pick, what in ((lambda x: x['sex'] == c['sex'] and x['group'] == c['group'], 'its own sex and group'),
  527|                                (lambda x: x['group'] == c['group'], 'its group'), (lambda x: True, 'everyone interviewed')):
  528|                 src = [kk for kk in have if not have[kk].get('borrowed') and pick(cohorts[kk])]
  529|                 if src:
  530|                     break
  531|             w = np.array([cohorts[kk]['adults'] for kk in src], float)
  532|             draws = {key: np.average([have[kk]['draws'][key] for kk in src], axis=0, weights=w) for key in ('dt', 'dr', 'do')}
  533|             draws = {key: d + rng.normal(0.0, tau[key], len(d)) for key, d in draws.items()}
  534|             have[k] = {'control': None, 'counterfactual': None, 'n': 0, 'bias': 0.0, 'bias_used': 0.0, 'weight': 0.0,
  535|                        'exposed': False, 'borrowed': what, **{key: float(np.mean(d)) for key, d in draws.items()}, 'draws': draws}
  536|             out.append(k)
  537|         return out
  538| 
  539|     def uncertainty_budget(self, what_if: str, draws: int = 200) -> dict:
  540|         """Spread of the what-if's national R two-party share and Harding EV:
  541|         full, with population noise off, and with only the agent layer varying
  542|         (one backbone draw, all effect draws)."""
  543|         fit = self.fit()
  544|         states, sidx = self.state_index(fit)
  545|         ev = self.inp.ev.reindex(states).fillna(0).to_numpy()
  546|         spec = REGISTRY[what_if]
  547|         eff = pickle.load(open(self.dir / 'effects.pkl', 'rb')) if (self.dir / 'effects.pkl').exists() else None
  548|         co = json.loads((self.dir / 'agents/cohorts.json').read_text()) if (self.dir / 'agents/cohorts.json').exists() else None
  549|         cell_to = [co['cell_to'][str(i)] for i in range(len(fit.cells))] if co else []
  550| 
  551|         def measure(f, world):
  552|             if spec['mode'] == 'backbone':
  553|                 world = spec['apply'](f, world, self.inp)
  554|             elif eff and what_if in eff['effects']:
  555|                 world = apply_effects(f, world, cell_to, eff['effects'][what_if]['cohorts'])
  556|             else:
  557|                 return None
  558|             sv = aggregate.by_state(world, sidx, len(states))
  559|             out = aggregate.outcome(sv, ev, self._fixed_ev(states), self._split_ev(states), o_single=self._o_single(states))
  560|             nat = sv.sum(axis=1)
  561|             return {'r2_sd': float(np.std(nat[:, 0] / (nat[:, 0] + nat[:, 1])) * 100), 'ev_sd': float(np.std(out['ev'][:, 0]))}
  562| 
  563|         full = measure(fit, fit.world)
  564|         zero = {k: 0.0 for k in backbone.GROUPS}
  565|         if self.year == 1920 or self.extras.get('base_inp') is not None:
  566|             no_pop = backbone.fit(self.extras.get('base_inp') or self.inp, draws, self.cfg.seed, pop_cv=zero)
  567|             if self.extras.get('base_inp') is not None:
  568|                 no_pop = backbone.carry_forward(no_pop, self.inp, self.year, self.cfg.seed)
  569|         else:
  570|             no_pop = backbone.general_fit(self.inp, self.year, draws, self.cfg.seed, pop_cv=zero)
  571|         params_only = measure(no_pop, no_pop.world)
  572|         agents_only = None
  573|         if spec['mode'] == 'agents' and eff and what_if in eff['effects']:
  574|             w = fit.world
  575|             one = aggregate.World(adults=np.repeat(w.adults[:1], draws, 0), can=np.repeat(w.can[:1], draws, 0),
  576|                                   t=np.repeat(w.t[:1], draws, 0), share=np.repeat(w.share[:1], draws, 0),
  577|                                   barred_by={k: np.repeat(v[:1], draws, 0) for k, v in w.barred_by.items()})
  578|             agents_only = measure(fit, one)
  579|         return {'what_if': what_if, 'full': full, 'backbone_params_only': params_only, 'agents_only': agents_only,
  580|                 'note': 'SD in points of the national R two-party share and in Harding EV. Population share ≈ full − params-only (variances).'}
  581| 
  582|     # ── verify (any year) ──
  583|     def verify(self):
  584|         """The unchanged rerun reproduces every state's certified votes (R1), and,
  585|         for a carried-forward year, the held-out women's turnout benchmark."""
  586|         fit = self.fit()
  587|         states, sidx = self.state_index(fit)
  588|         sv = aggregate.by_state(fit.world, sidx, len(states))
  589|         # Certified R/D/O per state; a state missing from the returns, or whose legislature
  590|         # chose the electors (no popular vote), is checked against zero.
  591|         no_pop = set(getattr(self.inp, 'no_popular', None) or ()) | set(fit.diagnostics.get('no_popular') or ())
  592|         cert = np.array(self.inp.returns.reindex(states)[self._ret_cols()].fillna(0), dtype=float)
  593|         cert[[s in no_pop for s in states]] = 0.0
  594|         out = aggregate.outcome(sv, self.inp.ev.reindex(states).fillna(0).to_numpy(), self._fixed_ev(states), self._split_ev(states), o_single=self._o_single(states))
  595|         err = np.abs(sv - cert[None, :, :])
  596|         worst = float(err.max()) if err.size else 0.0
  597|         by_state = err.max(axis=(0, 2))
  598|         res = {'year': self.year, 'R1_worst_vote_error': worst, 'R1_pass': bool(worst <= 0.5), 'R1_states': len(states),
  599|                'R1_no_popular': sorted(no_pop & set(states)),
  600|                'R1_worst_states': [{'state': s, 'error': round(float(e), 3)}
  601|                                    for s, e in sorted(zip(states, by_state), key=lambda x: -x[1])[:3]],
  602|                'ev_by_draw': sorted({tuple(int(x) for x in e) for e in out['ev']})[:3]}
  603|         d = fit.diagnostics
  604|         if d.get('method') == 'general_fit':
  605|             # general_fit's edge cases and the era priors it used (backbone.py, notes/B.md).
  606|             flags = {k: d[k] for k in ('missing_returns', 'dropped_cell_states', 'synthetic_cell_states', 'legal_rules_contradicted',
  607|                                        'T_column_mismatch', 'other_majority', 'black_south_bound_on') if d.get(k)}
  608|             zp = {p: v for p, v in (d.get('zero_party') or {}).items() if v}
  609|             if zp:
  610|                 flags['zero_party'] = zp
  611|             scaled = {s: round(float(x), 3) for s, x in (d.get('adults_scaled_share') or {}).items() if x}
  612|             if scaled:
  613|                 flags['adults_scaled_share'] = scaled
  614|             res['fit_flags'] = flags
  615|             res['priors'] = d.get('priors')
  616|         from . import benchmarks  # validation stage: the held-out Corder–Wolbrecht turnout
  617|         cw = benchmarks.corder_wolbrecht_any_year()
  618|         cw = cw[(cw.year == self.year) & cw.state.isin(states)].set_index('state')
  619|         if len(cw) and not backbone.cw_held_out(self.year, d.get('method')):
  620|             res['corder_wolbrecht_skipped'] = ('not held out: this year\'s women\'s-turnout prior draws on '
  621|                                                f'Corder–Wolbrecht knots {backbone.CW_PRIOR_KNOTS} (DISCLOSURES A11)')
  622|         elif len(cw):
  623|             # Corder–Wolbrecht's denominator: every adult 21+ of the sex, non-citizens included (EVAL.md N1).
  624|             w = fit.world
  625|             female = (fit.cells.sex == 'F').to_numpy()
  626| 
  627|             def rate(m):
  628|                 votes, adults = np.zeros((w.t.shape[0], len(states))), np.zeros((w.t.shape[0], len(states)))
  629|                 np.add.at(votes, (slice(None), sidx[m]), (w.adults * w.can * w.t)[:, m])
  630|                 np.add.at(adults, (slice(None), sidx[m]), w.adults[:, m])
  631|                 return votes / np.maximum(adults, 1)
  632|             wt, mt = rate(female), rate(~female)
  633|             rows = []
  634|             for s in cw.index:
  635|                 i = states.index(s)
  636|                 rows.append({'state': s, 'women_model': round(float(np.median(wt[:, i])) * 100, 1),
  637|                              'women_cw': round(float(cw.loc[s, 'women_turnout']) * 100, 1),
  638|                              'men_model': round(float(np.median(mt[:, i])) * 100, 1),
  639|                              'men_cw': round(float(cw.loc[s, 'men_turnout']) * 100, 1)})
  640|             res['corder_wolbrecht'] = rows
  641|             res['women_mae_points'] = round(float(np.mean([abs(r['women_model'] - r['women_cw']) for r in rows])), 1) if rows else None
  642|         (self.dir / 'check.json').write_text(json.dumps(res, indent=1, default=float))
  643|         return res
  644| 
  645|     def _fixed_ev(self, states):
  646|         """[S, 3] electors by party for states whose legislature chose them (inp.ev_fixed:
  647|         state → (R, D, O)); NaN rows elsewhere. None when the inputs carry no such table."""
  648|         fx = getattr(self.inp, 'ev_fixed', None) or self.extras.get('franchise', {}).get('ev_fixed') or LEGISLATURE_EV.get(self.year)
  649|         if not fx:
  650|             return None
  651|         out = np.full((len(states), 3), np.nan)
  652|         for i, s in enumerate(states):
  653|             if s in fx:
  654|                 v = fx[s]
  655|                 out[i] = [v.get(k, 0) for k in 'RDO'] if isinstance(v, dict) else list(v)
  656|         return out
  657| 
  658|     def _o_single(self, states):
  659|         """[S] the largest single "other" candidate's share of O (the named third P vs
  660|         the rest), so a lumped O can't carry a state no one of its candidates won.
  661|         None for 1916–1924 (their bundles stay as published)."""
  662|         if self.year in (1916, 1920, 1924):
  663|             return None
  664|         r, yy = self.inp.returns.reindex(states).fillna(0), self.year % 100
  665|         if f'P{yy}' not in r or f'O{yy}' not in r:
  666|             return None
  667|         o, p = r[f'O{yy}'].to_numpy(float), r[f'P{yy}'].clip(lower=0).to_numpy(float)
  668|         p = np.minimum(p, o)
  669|         return np.where(o > 0, np.maximum(p, o - p) / np.maximum(o, 1e-9), 1.0)
  670| 
  671|     def _split_ev(self, states):
  672|         """[S, 3] historical electors by party for states that divided them (inp.ev_split:
  673|         state → (R, D, O)); None when the inputs carry no such table."""
  674|         sp = getattr(self.inp, 'ev_split', None) or self.extras.get('franchise', {}).get('ev_split')
  675|         if not sp:
  676|             return None
  677|         out = np.full((len(states), 4), np.nan)
  678|         cols = self._ret_cols()
  679|         r = self.inp.returns.reindex(states).fillna(0)
  680|         osg = self._o_single(states)
  681|         for i, s in enumerate(states):
  682|             if s in sp:
  683|                 v = sp[s]
  684|                 out[i, :3] = [v.get(k, 0) for k in 'RDO'] if isinstance(v, dict) else list(v)
  685|                 pv = r.loc[s, cols].to_numpy(float) * np.array([1, 1, osg[i] if osg is not None else 1])
  686|                 if pv.sum() > 0:
  687|                     out[i, 3] = pv.argmax()   # the historical popular winner keeps the historical division
  688|         return out
  689| 
  690|     def _ret_cols(self) -> list[str]:
  691|         """This year's certified R, D and other columns in the returns (R1920… or the older R20…)."""
  692|         r, y = self.inp.returns, self.year
  693|         for suf in (str(y), f'{y % 100:02d}', str(y % 100)):  # R1920 first: R20 is ambiguous across centuries
  694|             cols = [f'R{suf}', f'D{suf}', f'O{suf}']
  695|             if all(c in r for c in cols):
  696|                 return cols
  697|         raise SystemExit(f'No certified {y} returns (R/D/O columns) in the inputs: {list(r.columns)[:12]}')
  698| 
  699|     # ── dry run (free: no model calls) ──
  700|     def dryrun(self, samples: int = 1) -> dict:
  701|         """backbone (if not fitted) → verify → plan. Brief samples: one control per page slice,
  702|         one counterfactual per what-if; counts of agents, requests and eligibility lines."""
  703|         if not (self.dir / 'fit.pkl').exists():
  704|             self.backbone()
  705|         check = self.verify()
  706|         plan = self.plan()
  707|         reqs = self.requests()
  708|         agents = json.loads((self.dir / 'agents/agents.json').read_text())
  709|         by_agent = {a['id']: a for a in agents}
  710|         out_slices, seen = {}, {}
  711|         for r in reqs:
  712|             a = by_agent[r['meta']['agent']]
  713|             sl = serialize.slice_of(SimpleNamespace(group=a['group'], south=a['state'] in agentlayer.SOUTH, sex=a['sex']))
  714|             out_slices[sl] = out_slices.get(sl, 0) + (r['meta']['kind'] == 'control')
  715|             k = ('control', sl) if r['meta']['kind'] == 'control' else (r['meta']['arm'], None) if r['meta']['kind'] == 'cf' else None
  716|             if k and seen.get(k, 0) < samples:
  717|                 seen[k] = seen.get(k, 0) + 1
  718|                 seen.setdefault('_briefs', []).append({'arm': r['meta']['arm'], 'slice': sl, 'agent': a['id'], 'user': r['user']})
  719|         elig = {}
  720|         for a in agents:
  721|             line = a['eligibility'].replace(STATE_NAME.get(a['state'], a['state']), '<state>')
  722|             elig[line] = elig.get(line, 0) + 1
  723|         groups = {}
  724|         for a in agents:
  725|             g = a['group'] + (f':{a["status"]}' if a.get('status') else '') + (f':{a["origin"]}' if a.get('origin') else '')
  726|             groups[g] = groups.get(g, 0) + 1
  727|         res = {'year': self.year, 'run': self.id, 'era': agentlayer.era(self.year),
  728|                'R1_worst_vote_error': check['R1_worst_vote_error'], 'R1_pass': check['R1_pass'], 'ev_by_draw': check['ev_by_draw'],
  729|                'what_ifs': {k: k in for_year([k], self.year) for k in self.cfg.what_ifs},
  730|                'cohorts': plan['cohorts'], 'agents': plan['agents'], 'requests': plan['requests'],
  731|                'by_arm_model': plan['by_arm_model'], 'estimate': plan['estimate'],
  732|                'controls_by_slice': out_slices, 'agents_by_group': groups,
  733|                'eligibility_lines': dict(sorted(elig.items(), key=lambda x: -x[1])), 'briefs': seen.get('_briefs', [])}
  734|         (self.dir / 'dryrun.json').write_text(json.dumps(res, indent=1, default=float))
  735|         return res
  736| 
  737|     # ── evaluate ──
  738|     def evaluate(self):
  739|         from . import benchmarks
  740|         if self.year != 1920:
  741|             raise SystemExit('evaluate: the validation checks are 1920\'s; every other year is checked by '
  742|                              '`run verify` (reproduction, and Corder–Wolbrecht where it exists).')
  743|         fit = self.fit()
  744|         states, sidx = self.state_index(fit)
  745|         base_votes = aggregate.by_state(fit.world, sidx, len(states))
  746|         checks = [evaluate.r1_reproduction(fit, self.inp, base_votes)]
  747|         ho = evaluate.holdout(fit, self.inp, self.cfg.holdout, self.cfg.draws, self.cfg.seed)
  748|         checks += ho['checks']
  749|         checks += benchmarks.natural_experiment(fit, self.inp, self.extras)
  750|         an = json.loads((self.dir / 'analysis.json').read_text()) if (self.dir / 'analysis.json').exists() else None
  751|         checks += benchmarks.agent_checks(an, fit, self, self.extras)
  752|         summary = {'passed': sum(1 for c in checks if c['pass'] is True),
  753|                    'failed': [c['id'] for c in checks if c['pass'] is False],
  754|                    'not_run': [c['id'] for c in checks if c['pass'] is None]}
  755|         budget = [self.uncertainty_budget(k) for k in self.cfg.what_ifs]
  756|         out = {'summary': summary, 'checks': checks, 'holdout_rows': ho['rows'], 'uncertainty_budget': budget}
  757|         (self.dir / 'validation.json').write_text(json.dumps(out, indent=1, default=float))
  758|         return out
  759| 
  760| 
  761| # Electors chosen by a legislature, by party slot (R, D, O), 1828–1876: a fallback until the
  762| # data layer supplies inp.ev_fixed (which wins). Before 1828 the data layer must supply it.
  763| LEGISLATURE_EV = {
  764|     1828: {'DE': (3, 0, 0), 'SC': (0, 11, 0)}, 1832: {'SC': (0, 0, 11)}, 1836: {'SC': (0, 0, 11)},
  765|     1840: {'SC': (0, 11, 0)}, 1844: {'SC': (0, 9, 0)}, 1848: {'SC': (0, 9, 0)}, 1852: {'SC': (0, 8, 0)},
  766|     1856: {'SC': (0, 8, 0)}, 1860: {'SC': (0, 0, 8)}, 1868: {'FL': (3, 0, 0)}, 1876: {'CO': (3, 0, 0)},
  767| }
```
