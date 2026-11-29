# simulacra-americana: source and docs, part 8 of 18

Generated from commit `9d9dca9d34d0` (2026-11-28) of github.com/partyhat-ai/simulacra-americana by `scripts/llms_digest.py`, which `.github/workflows/llms-digest.yml` reruns on every push to `main`, so this text matches the code at that commit.
Files `simharness/agentlayer.py` to `simharness/cohorts.py`. Lines are numbered as in the repository.

## `simharness/agentlayer.py`

```python
    1| """Builds every model request for a run (control, counterfactuals, label swap,
    2| recall probe, second-model check) and reads the answers back.
    3| 
    4| Request id: <arm>|<agent id>|<model short>   arm ∈ control, cf:<what-if>, swap, probe
    5| """
    6| from __future__ import annotations
    7| 
    8| import random
    9| 
   10| from . import prompts, scenario, world
   11| from .agents import persona_lines, sample_agents
   12| from .geo import SOUTH, STATE_NAME
   13| from .whatifs import ELECTION_YEARS  # noqa: F401 (re-exported: the table of election years)
   14| 
   15| SHORT = {'claude-sonnet-5-5': 'sonnet', 'claude-opus-5-5': 'opus', 'claude-haiku-4-5': 'haiku'}
   16| 
   17| R_DESCRIPTOR = 'nominee of the party that has held a majority in Congress since the 1918 elections'
   18| D_DESCRIPTOR = 'nominee of the party of the administration in office since 1913'
   19| 
   20| 
   21| ORDER_1920 = ['League of Nations', 'cost of living', 'labor', 'agriculture', 'women', 'immigration', 'Prohibition']
   22| 
   23| 
   24| def party_planks(platforms: dict, party: str, drop_topics: set = frozenset(), k: int = 3, order: list = ORDER_1920) -> list[str]:
   25|     """The control's k planks, minus any dropped topic (never replaced, so a
   26|     counterfactual ballot differs from the control only by the change)."""
   27|     planks = [p for p in platforms.get('planks', []) if p['party'] == party
   28|               and 'silent' not in p['neutral_paraphrase'].lower()]
   29|     planks.sort(key=lambda p: next((i for i, t in enumerate(order) if t.lower() in p['topic'].lower()), 99))
   30|     planks = [p for p in planks[:k] if not any(d.lower() in p['topic'].lower() for d in drop_topics)]
   31|     return [p['neutral_paraphrase'].rstrip('.') + '.' for p in planks]
   32| 
   33| 
   34| # ── Eras: what the five backbone slots mean, and how briefs and the page name them ──
   35| #
   36| # The backbone always has five groups per state × sex. Their meaning shifts:
   37| #   early    1789–1864  white men (no nativity before 1850); Black adults free and enslaved;
   38| #                       American Indians (rarely citizens)
   39| #   classic  1868–1968  the 1920 meanings (native-born white, naturalized, alien, Black, other)
   40| #   modern   1972–      native_white = white non-Hispanic US-born; foreign_white_naturalized =
   41| #                       naturalized citizens of any race; foreign_white_alien = noncitizens;
   42| #                       black = Black US-born; other = US-born Hispanic, Asian, American Indian
   43| #                       and others
   44| SLAVE_STATES = {'AL', 'AR', 'DE', 'FL', 'GA', 'KY', 'LA', 'MD', 'MS', 'MO', 'NC', 'SC', 'TN', 'TX', 'VA', 'DC'}
   45| # [I] Modern 'other' (US-born, not white non-Hispanic, not Black): persona origin only, never counted.
   46| OTHER_ORIGIN = {'Hispanic': 0.6, 'Asian American': 0.15, 'American Indian': 0.1, 'multiracial': 0.15}
   47| # [I] Share of adults barred by a felony conviction (Uggen, Larson & Shannon / Sentencing Project
   48| # national estimates, rounded; Black adults about 3.5×). Used only to decide a persona's line,
   49| # never counted. A state table in franchise['felony_share'] replaces it.
   50| FELONY_SHARE = {1972: 0.008, 1976: 0.008, 1980: 0.009, 1984: 0.010, 1988: 0.012, 1992: 0.014, 1996: 0.017,
   51|                 2000: 0.023, 2004: 0.024, 2008: 0.024, 2012: 0.025, 2016: 0.025, 2020: 0.023, 2024: 0.017}
   52| NO_FELONY_BAN = {'ME', 'VT', 'DC'}
   53| 
   54| 
   55| def era(year: int) -> str:
   56|     return 'early' if year < 1868 else 'modern' if year >= 1972 else 'classic'
   57| 
   58| 
   59| def groups_for(year: int = 1920) -> dict:
   60|     """The one table of era meanings: persona words, cohort labels, page slice labels,
   61|     which groups are interviewed, and the phrase prompts use for the groups."""
   62|     from .agents import GROUP_WORDS
   63|     from .cohorts import GROUP_LABEL
   64|     from .serialize import SLICES
   65|     e = era(year)
   66|     if e == 'classic':
   67|         return {'era': e, 'words': dict(GROUP_WORDS), 'labels': dict(GROUP_LABEL), 'slices': dict(SLICES),
   68|                 'interview': ['native_white', 'foreign_white_naturalized', 'foreign_white_alien', 'black'],
   69|                 'phrase': 'native-born white, naturalized immigrant, non-citizen immigrant and Black',
   70|                 'min_age': 21}
   71|     if e == 'early':
   72|         nativity = year >= 1850
   73|         return {'era': e,
   74|                 'words': {'native_white': 'a white {noun} born in the United States' if nativity else 'a white {noun}',
   75|                           'foreign_white_naturalized': 'a white {noun} born abroad and naturalized as a United States citizen',
   76|                           'foreign_white_alien': 'a white {noun} born abroad who is not a United States citizen',
   77|                           'black': 'a Black {noun}', 'other': 'an American Indian {noun}'},
   78|                 'labels': {'native_white': 'native-born white' if nativity else 'white',
   79|                            'foreign_white_naturalized': 'naturalized immigrant', 'foreign_white_alien': 'immigrant non-citizen',
   80|                            'black': 'Black (free and enslaved)', 'other': 'American Indian'},
   81|                 'slices': {**dict(SLICES), 'black-south': 'Black Southerners, most of them enslaved'},
   82|                 'interview': ['native_white', 'foreign_white_naturalized', 'foreign_white_alien', 'black'],
   83|                 'phrase': ('native-born white, naturalized immigrant, non-citizen immigrant and Black (free and enslaved)'
   84|                            if nativity else 'white and Black (free and enslaved); there is no nativity before 1850'),
   85|                 'min_age': 21}
   86|     return {'era': e,
   87|             'words': {'native_white': 'a non-Hispanic white {noun} born in the United States',
   88|                       'foreign_white_naturalized': 'a {noun} born abroad and naturalized as a United States citizen',
   89|                       'foreign_white_alien': 'a {noun} born abroad who is not a United States citizen',
   90|                       'black': 'a Black {noun} born in the United States',
   91|                       'other': 'a {origin} {noun} born in the United States'},
   92|             'labels': {'native_white': 'US-born non-Hispanic white', 'foreign_white_naturalized': 'naturalized citizen',
   93|                        'foreign_white_alien': 'noncitizen', 'black': 'US-born Black',
   94|                        'other': 'US-born Hispanic, Asian, American Indian and other'},
   95|             'slices': {'men': 'Men outside the South (citizens)', 'women': 'Women outside the South (citizens)',
   96|                        'south-white': 'White and other Southerners (citizens)', 'black-south': 'Black Southerners (US-born)',
   97|                        'immigrants': 'Noncitizens'},
   98|             'interview': ['native_white', 'foreign_white_naturalized', 'foreign_white_alien', 'black', 'other'],
   99|             'phrase': ('US-born non-Hispanic white, naturalized citizens of any race, noncitizens, US-born Black, and '
  100|                        'US-born Hispanic, Asian, American Indian and other'),
  101|             'min_age': 18}
  102| 
  103| 
  104| def _draw(agent: dict, what: str) -> float:
  105|     return random.Random(f'{agent["id"]}:{what}').random()
  106| 
  107| 
  108| def describe_agent(agent: dict, fr: dict, year: int, inp=None):
  109|     """Era facts about one invented person that the cohort doesn't fix (status, origin).
  110|     Classic years add nothing, so their agents and briefs are unchanged."""
  111|     e = era(year)
  112|     if e == 'early' and agent['group'] == 'black':
  113|         es = (fr.get('enslaved_share') or getattr(inp, 'enslaved_share', None) or {}).get(agent['state'])
  114|         if es is not None:
  115|             agent['status'] = 'enslaved' if _draw(agent, 'enslaved') < es else 'free'
  116|         else:
  117|             agent['status'] = 'free' if agent['state'] not in SLAVE_STATES else 'unknown'
  118|     if e == 'modern' and agent['group'] == 'other':
  119|         u, acc = _draw(agent, 'origin'), 0.0
  120|         for k, w in OTHER_ORIGIN.items():
  121|             acc += w
  122|             if u < acc:
  123|                 agent['origin'] = k
  124|                 break
  125|         else:
  126|             agent['origin'] = 'multiracial'
  127|     return agent
  128| 
  129| 
  130| def _felony(agent: dict, fr: dict, year: int) -> bool:
  131|     if agent['state'] in NO_FELONY_BAN:
  132|         return False
  133|     tab = fr.get('felony_share') or {}
  134|     p = tab.get(agent['state'])
  135|     if p is None:
  136|         p = FELONY_SHARE.get(year, FELONY_SHARE[min(FELONY_SHARE, key=lambda y: abs(y - year))])
  137|         if agent['group'] == 'black':
  138|             p *= 3.5
  139|         if agent['sex'] == 'F':
  140|             p *= 0.25
  141|     return _draw(agent, 'felony') < p
  142| 
  143| 
  144| def eligibility_line(agent: dict, fr: dict, year: int = 1920, inp=None) -> str:
  145|     s, name = agent['state'], STATE_NAME.get(agent['state'], agent['state'])
  146|     e = era(year)
  147|     table = fr['table']
  148|     poll = bool(table.loc[s].get('poll_tax', 0)) if s in table.index else False
  149|     lit = bool(table.loc[s].get('literacy_test', 0)) if s in table.index else False
  150|     if year < 1890:
  151|         poll = lit = False  # the franchise table describes the disfranchisement era (data has no earlier devices)
  152|     if year >= 1964:
  153|         poll = False  # Twenty-fourth Amendment
  154|     if year >= (1968 if s in SOUTH else 1972):
  155|         lit = False  # Voting Rights Act (1965), nationwide ban (1970)
  156|     alien_ok = fr.get('alien_voting', set()) if year < 1928 else set()
  157|     no_popular = set(getattr(inp, 'no_popular', None) or fr.get('no_popular') or ())
  158|     if s in no_popular:
  159|         return f'The {name} legislature chooses the state\'s presidential electors, so no one in {name} votes for president this year.'
  160|     if agent['group'] == 'foreign_white_alien' and s not in alien_ok:
  161|         return 'This person is not a United States citizen and cannot vote.'
  162|     if agent['sex'] == 'F' and s in fr.get('closed_1920', ()) and year == 1920:
  163|         return f'Registration in {name} closed before women could enrol, so this person cannot vote for president this year.'
  164|     if agent['group'] == 'other' and e != 'modern':
  165|         oc = (getattr(inp, 'other_citizen', None) or {}).get(s, 1.0 if year >= 1924 else 0.0)
  166|         if year < 1924 and _draw(agent, 'citizen') >= oc:
  167|             return 'This person is not counted a United States citizen, and cannot vote.'
  168|     if agent['sex'] == 'F' and year < 1920:
  169|         wv = set(getattr(inp, 'women_vote', None) or ())
  170|         pres = fr.get('pres_year', {})
  171|         if not wv:
  172|             wv = {x for x, y in pres.items() if y and y == y and int(y) <= year}
  173|         if s not in wv:
  174|             return f'Women cannot vote for president in {name}.'
  175|     if e == 'early' and agent['group'] == 'black':
  176|         if agent.get('status') == 'enslaved':
  177|             return 'This person is enslaved and cannot vote.'
  178|         bc = (getattr(inp, 'black_can', None) or {}).get(s)
  179|         if bc is None:
  180|             bc = 0.0 if s in SLAVE_STATES else 1.0
  181|         es = (fr.get('enslaved_share') or getattr(inp, 'enslaved_share', None) or {}).get(s)
  182|         free_can = min(1.0, bc / max(1e-9, 1 - es)) if es is not None and agent.get('status') == 'free' else bc
  183|         if free_can <= 0:
  184|             return f'{name} law does not let Black people vote.'
  185|         if free_can < 1 and _draw(agent, 'legal') >= free_can:
  186|             return f'{name} law lets few Black men vote (a property requirement, or the right to vote taken away), and this person cannot vote.'
  187|     parts = []
  188|     devices = ' and '.join(x for x, on in (('a poll tax', poll), ('a literacy or "understanding" test', lit)) if on)
  189|     if agent['group'] == 'black' and s in SOUTH and 1868 <= year < 1972:
  190|         if year <= 1876:
  191|             return (f'This person is a citizen. Black men in {name} have registered and voted since 1867, though threats '
  192|                     'and violence have kept many from the polls in some counties.')
  193|         if year < 1890:
  194|             return ('This person is a citizen and the law lets them vote, but in this county fraud, threats and violence '
  195|                     'keep many Black men from the polls.')
  196|         if year >= 1968:
  197|             return (f'This person can vote. Since the Voting Rights Act of 1965, Black citizens in {name} register and vote '
  198|                     'in growing numbers.')
  199|         line = 'This person is a citizen.'
  200|         if devices:
  201|             line += f' {name} requires {devices} to register,'
  202|         else:
  203|             line += f' In {name}'
  204|         return line + ' and in this county few Black citizens have been allowed to register or vote.'
  205|     if e == 'early' and agent['group'] != 'black' and agent['sex'] == 'M':
  206|         wc = (getattr(inp, 'white_can', None) or {}).get(s, 1.0)
  207|         if wc < 1:
  208|             if _draw(agent, 'legal') >= wc:
  209|                 return f'{name} lets only men who own property or pay taxes vote, and this person does not qualify, so cannot vote.'
  210|             parts.append(f'{name} lets only men who own property or pay taxes vote; this person qualifies and can vote.')
  211|     if e == 'modern' and _felony(agent, fr, year):
  212|         return f'This person is a citizen, but a felony conviction bars them from voting under {name} law.'
  213|     if parts:
  214|         pass
  215|     elif agent['sex'] == 'F' and year < 1920:
  216|         y = fr.get('pres_year', {}).get(s)
  217|         if y and y == y and int(y) <= year - 4:
  218|             parts.append(f'Women have voted for president in {name} since {int(y)}.')
  219|         elif y and y == y and int(y) <= year:
  220|             parts.append(f'{name} law gave women the vote for president in {int(y)}, so this is the first presidential '
  221|                          'election this person can vote in.')
  222|         else:
  223|             parts.append(f'{name} law lets women who meet its requirements vote, and this person can vote.')
  224|     elif e == 'modern':
  225|         if agent.get('age', 99) < 21:
  226|             parts.append('Since the Twenty-sixth Amendment lowered the voting age to 18 in 1971, this person can vote.')
  227|         else:
  228|             parts.append('This person can vote.')
  229|     elif agent['sex'] == 'F' and year > 1920:
  230|         y = fr['pres_year'].get(s)
  231|         since = int(y) if s in fr['women_pre19'] and y and y == y and int(y) <= 1920 else 1920
  232|         parts.append(f'Women have voted for president in {name} since {since}.')
  233|     elif agent['sex'] == 'F':
  234|         y = fr['pres_year'].get(s)
  235|         if s in fr['women_pre19'] and y and y == y and int(y) <= 1916:
  236|             parts.append(f'Women have voted for president in {name} since {int(y)}.')
  237|         elif s in fr['women_pre19'] and y and y == y:
  238|             # No presidential election fell between 1917 and 1919.
  239|             parts.append(f'{name} law gave women the vote for president in {int(y)}, so this is the first presidential '
  240|                          'election this person can vote in.')
  241|         else:
  242|             parts.append('With the suffrage amendment ratified in August, this person can vote for president for the first time.')
  243|     else:
  244|         parts.append('This person can vote.')
  245|     if devices:
  246|         parts.append(f'{name} requires {devices} to vote.')
  247|     return ' '.join(parts)
  248| 
  249| 
  250| def items_for(agent: dict, drop_topics=frozenset(), drop_after: str | None = None) -> list[dict]:
  251|     out = []
  252|     for it in agent['items']:
  253|         if it['identifying']:
  254|             continue
  255|         if it['topic'] in drop_topics and (drop_after is None or it['date'] >= drop_after):
  256|             continue
  257|         out.append(it)
  258|     return out
  259| 
  260| 
  261| def build_requests(cfg, cohorts: dict, extras: dict, inp, registry: dict) -> tuple[list, list]:
  262|     ag = cfg.agents
  263|     fr, corpus, platforms = extras['franchise'], [c for c in extras['corpus'] if not c['identifying']], extras['platforms']
  264|     prof = extras.get('profile') or {'year': 1920, 'descriptors': {'R': R_DESCRIPTOR, 'D': D_DESCRIPTOR}, 'third': None,
  265|                                      'label_pool': prompts.LABEL_POOL, 'others_line': prompts.OTHERS_1920,
  266|                                      'plank_order': ORDER_1920, 'day_phrase': 'Tuesday, 2 November'}
  267|     # An unopposed year (1789, 1792, 1820) has no second line: its descriptor is null.
  268|     keys = [k for k in ('R', 'D') if prof['descriptors'].get(k)] + ([prof['third']] if prof['third'] else [])
  269|     year = prof['year']
  270|     era_groups = groups_for(year)
  271|     qs = prompts.questions(prof['day_phrase'])
  272|     agents, reqs = [], []
  273|     asof = cfg.context_cutoff  # p1 used '1920-10-30' with items to 1 Nov
  274|     no_popular = set(getattr(inp, 'no_popular', None) or ())
  275|     this_year = [wk for wk in cfg.what_ifs if wk in registry and registry[wk]['facts'] is not None
  276|                  and year in (registry[wk].get('years') or [registry[wk].get('year', 1920)])]
  277|     facts_failed: set[str] = set()
  278| 
  279|     def can_vote_somewhere(a: dict) -> bool:
  280|         """D33: whether this person can vote in the world as it was or in some what-if's world."""
  281|         describe_agent(a, fr, year, inp)
  282|         if not world.barred(eligibility_line(a, fr, year, inp)):
  283|             return True
  284|         for wk in this_year:
  285|             try:
  286|                 e = registry[wk]['facts'](a, inp, year=year).get('eligibility')
  287|             except Exception as err:  # a compiled what-if's facts; one failing mustn't stop the draw
  288|                 if wk not in facts_failed:
  289|                     facts_failed.add(wk)
  290|                     print(f'plan: {wk} facts failed for {a.get("state")}/{a.get("group")} ({err!r}); '
  291|                           'its world is ignored when deciding who can vote', flush=True)
  292|                 continue
  293|             if e and not world.barred(e):
  294|                 return True
  295|         return False
  296| 
  297|     def draw(key: str) -> list[dict]:
  298|         """The people interviewed in one cohort (none where no one can be)."""
  299|         co = cohorts[key]
  300|         if co['group'] not in era_groups['interview']:
  301|             return []  # 1868–1968: too few adults per region for a cohort; counted by the backbone only
  302|         if no_popular:
  303|             # No one votes for president where the legislature chose the electors: nobody to interview there.
  304|             by_state = {s: n for s, n in co['adults_by_state'].items() if s not in no_popular}
  305|             if not by_state:
  306|                 return []
  307|             co = {**co, 'adults_by_state': by_state}
  308|         if not ag.replace_barred:
  309|             return sample_agents(co, ag.per_cohort, corpus, cfg.seed, extras['urban'], year=year, min_age=era_groups['min_age'])
  310|         # D33: a slot spent on someone who can't vote in either world measures nothing (the
  311|         # backbone already counts them as barred), so draw on until per_cohort people can.
  312|         # The first draws are the same people as before; the cohort's effect then describes
  313|         # the people it can move, which is where the backbone applies it.
  314|         pool = sample_agents(co, ag.per_cohort * 8, corpus, cfg.seed, extras['urban'], year=year, min_age=era_groups['min_age'])
  315|         got = [a for a in pool if can_vote_somewhere(a)][:ag.per_cohort]
  316|         for a in got:
  317|             a['weight'] = co['adults'] / len(got)
  318|         return got
  319| 
  320|     for key in sorted(cohorts):
  321|         if not ag.only_cohorts or key in ag.only_cohorts:
  322|             agents += draw(key)
  323| 
  324|     # D33: the groups a staged what-if names as decisive are interviewed for it even when
  325|     # only_cohorts leaves them out. The focus_cohorts slots go round the named groups in turn
  326|     # (newest what-if first; within a group, its largest cohort first), so every named group
  327|     # is reached before any gets a second; a cohort no one in which can vote takes no slot.
  328|     if ag.focus_cohorts and ag.only_cohorts:
  329|         queues = []
  330|         for wk in reversed(this_year):
  331|             for f in (registry[wk].get('world') or {}).get('focus') or []:
  332|                 queues.append((wk, sorted((k for k, c in cohorts.items() if k not in ag.only_cohorts
  333|                                            and c['group'] != 'foreign_white_alien' and world.cohort_matches(c, f)),
  334|                                           key=lambda k: -cohorts[k]['adults'])))
  335|         chosen, drawn = {}, {}
  336|         while len(chosen) < ag.focus_cohorts and any(q for _, q in queues):
  337|             for wk, q in queues:
  338|                 while q and len(chosen) < ag.focus_cohorts:
  339|                     k = q.pop(0)
  340|                     if k in chosen:
  341|                         chosen[k].add(wk)  # already named by another group: it counts for this what-if too
  342|                         continue
  343|                     if k not in drawn:
  344|                         drawn[k] = draw(k)
  345|                     if drawn[k]:
  346|                         chosen[k] = {wk}
  347|                         break
  348|         for k, wks in chosen.items():
  349|             for a in drawn[k]:
  350|                 a['focus_for'] = sorted(wks)
  351|             agents += drawn[k]
  352|     for n, a in enumerate(agents):
  353|         rng = random.Random(f'{cfg.seed}:{a["id"]}')
  354|         label_of, order = prompts.assign_labels(rng, keys, prof['label_pool'])
  355|         labels = [label_of[p] for p in order]
  356|         a['label_of'] = label_of
  357|         a['paraphrase'] = n % ag.paraphrases
  358|         describe_agent(a, fr, year, inp)
  359|         elig = eligibility_line(a, fr, year, inp)
  360|         a['eligibility'] = elig
  361|         q = qs[a['paraphrase']]
  362| 
  363|         def parties(drop=frozenset(), swap=False, add=(), news=None):
  364|             desc = dict(prof['descriptors'])
  365|             plank = {p: party_planks(platforms, p, drop, order=prof['plank_order']) for p in keys}
  366|             for x in add:  # a compiled what-if's added plank, after the party's own
  367|                 plank[x['party']] = plank[x['party']] + [x['text'].rstrip('.') + '.']
  368|             if swap:
  369|                 plank = {**plank, 'R': plank['D'], 'D': plank['R']}
  370|                 desc = {**desc, 'R': desc['D'], 'D': desc['R']}
  371|             return [{'key': p, 'descriptor': desc[p], 'planks': plank[p], **({'news': news[p]} if news and news.get(p) else {})}
  372|                     for p in order]
  373| 
  374|         def request(arm, model, persona_elig, world, items, ballot_parties, disp_labels, system=prompts.SYSTEM,
  375|                     question=q, schema=None, meta=None):
  376|             text = prompts.brief({'lines': persona_lines(a, persona_elig, year)}, world, items,
  377|                                  prompts.ballot_block(STATE_NAME.get(a['state'], a['state']), ballot_parties, disp_labels, prof['others_line'],
  378|                                                      (prof.get('ballot_notes') or {}).get(a['state'])),
  379|                                  asof, prof['day_phrase'])
  380|             return {
  381|                 'id': f'{arm}|{a["id"]}|{SHORT.get(model, model)}',
  382|                 'model': model, 'system': system, 'user': f'{text}\n\n{question}',
  383|                 'schema': schema or prompts.answer_schema(disp_labels),
  384|                 'meta': {'kind': arm.split(':')[0], 'arm': arm, 'agent': a['id'], 'cohort': a['cohort'],
  385|                          'labels': disp_labels, 'label_of': label_of, 'paraphrase': a['paraphrase'],
  386|                          'prompt_version': prompts.PROMPT_VERSION, 'context_date': asof,
  387|                          'sources': [i['id'] for i in items], **(meta or {})},
  388|             }
  389| 
  390|         models = [ag.bulk_model] + ([ag.check_model] if rng.random() < ag.check_share else [])
  391|         ctl_items = items_for(a)
  392|         for model in models:
  393|             reqs.append(request('control', model, elig, {}, ctl_items, parties(), labels))
  394|         # Counterfactuals: the same persona, labels, order, paraphrase and model.
  395|         for wk in cfg.what_ifs:
  396|             spec = registry[wk]
  397|             if spec['facts'] is None or year not in (spec.get('years') or [spec.get('year', 1920)]):
  398|                 continue
  399|             if spec['mode'] == 'backbone' and not reached(spec, a, wk):
  400|                 continue
  401|             if a['group'] == 'foreign_white_alien' and spec['mode'] == 'agents':
  402|                 continue  # can't vote in either world; no effect to measure
  403|             if a.get('focus_for') and wk not in a['focus_for']:
  404|                 continue  # interviewed only for the what-if that named this group as decisive (D33)
  405|             f = spec['facts'](a, inp, year=year)
  406|             if not f['facts'] and f.get('eligibility') is None and not f.get('nominee_news'):
  407|                 continue
  408|             if ag.replace_barred and world.barred(elig) and world.barred(f.get('eligibility') or elig):
  409|                 continue  # D33: can't vote in either world; no effect to measure
  410|             items = items_for(a, f.get('drop_topics', set()), f.get('drop_after'))
  411|             staged = f.get('world') or {}
  412|             if f.get('drop_items'):
  413|                 items = [i for i in items if i['id'] not in f['drop_items']]  # D33: items the change makes false
  414|             added = world.items_for_agent(staged, a, STATE_NAME.get(a['state'], a['state'])) if staged else []
  415|             items = items + added
  416|             drop_planks = set(f.get('drop_planks') or ()) or ({'League of Nations'} if 'platform_override' in f else frozenset())
  417|             change = {'what_if': wk, 'facts': f['facts'], 'eligibility': f.get('eligibility'),
  418|                       'dropped_sources': [i['id'] for i in ctl_items if i not in items], 'dropped_planks': sorted(drop_planks),
  419|                       'added_planks': list(f.get('add_planks') or []),
  420|                       **({'added_items': [{'id': i['id'], 'date': i['date'], 'text': i['text']} for i in added]} if added else {})}
  421|             about = f.get('about') if f.get('about') in ('R', 'D') else None
  422|             news = {about: f['nominee_news']} if about and f.get('nominee_news') else None
  423|             ballot, cf_labels, extra = parties(drop_planks, add=f.get('add_planks') or (), news=news), labels, {}
  424|             q_cf = q
  425|             if news:
  426|                 # p5 manipulation check: whose news did the person take it to be?
  427|                 extra = {'news_check': {'expected': label_of[about], 'about': about}}
  428|                 q_cf = f'{q} {prompts.NEWS_CHECK}'
  429|             check = staged.get('check')
  430|             if check:
  431|                 # p6 belief check (D33), asked first: does the person take the change as true?
  432|                 extra = {**extra, 'world_check': {'expected': check['expected'], 'control': check['control'],
  433|                                                   'question': check['question']}}
  434|                 q_cf = f'{prompts.world_check_line(check)} {q_cf}'
  435|             if f.get('withdraws') and f['withdraws'] in label_of:
  436|                 # The third candidate leaves the race: his line comes off this ballot (labels and order otherwise kept).
  437|                 gone = label_of[f['withdraws']]
  438|                 ballot = [p for p in ballot if p['key'] != f['withdraws']]
  439|                 cf_labels = [l for l in labels if l != gone]
  440|                 extra = {**extra, 'withdrawn': {'label': gone, 'party': f['withdraws']}}
  441|             cand = f.get('candidate')
  442|             if cand:
  443|                 # p4: a third labelled line, after the two parties (their order and labels as in the control).
  444|                 third = scenario.third_label(random.Random(f'{cfg.seed}:{a["id"]}:{wk}'), labels, cand['name'], prof['label_pool'])
  445|                 line = f'{cand["name"]}, {cand["descriptor"].rstrip(".")}, running as an independent'
  446|                 ballot = ballot + [{'key': 'X', 'descriptor': line, 'planks': [p.rstrip('.') + '.' for p in cand['positions']]}]
  447|                 cf_labels = labels + [third]
  448|                 extra = {**extra, 'candidate': {'label': third, 'name': cand['name']}}
  449|             for model in (models if spec['mode'] == 'agents' else [ag.bulk_model]):
  450|                 reqs.append(request(f'cf:{wk}', model, f.get('eligibility') or elig, {'facts': f['facts']}, items,
  451|                                     ballot, cf_labels, question=q_cf,
  452|                                     schema=prompts.answer_schema(cf_labels, news_check=bool(news),
  453|                                                                  world_options=check['options'] if check else None)
  454|                                     if news or check else None,
  455|                                     meta={'change': change, **extra}))
  456|         # L2: the platform descriptions trade labels, and the display order flips.
  457|         if n % 2 == 0 and 'R' in label_of and 'D' in label_of:
  458|             swapped_labels = list(reversed(labels))
  459|             swap_parties = parties(swap=True)
  460|             reqs.append(request('swap', ag.bulk_model, elig, {}, ctl_items, list(reversed(swap_parties)), swapped_labels,
  461|                                 meta={'swap': True, 'displayed': [{'label': l, 'platform_of': {'R': 'D', 'D': 'R'}.get(p['key'], p['key'])}
  462|                                                                   for l, p in zip(swapped_labels, reversed(swap_parties))]}))
  463|         # L1: a separate instance, the same blinded brief, asked to identify.
  464|         if n % 2 == 1:
  465|             reqs.append(request('probe', ag.bulk_model, elig, {}, ctl_items, parties(), labels, system=prompts.PROBE_SYSTEM,
  466|                                 question=prompts.PROBE_QUESTION, schema=prompts.probe_schema(labels)))
  467|     if ag.arms:
  468|         reqs = [r for r in reqs if r['meta']['kind'] in ag.arms]
  469|     return agents, reqs
  470| 
  471| 
  472| def reached(spec: dict, a: dict, what_if: str) -> bool:
  473|     """Whether a backbone-mode what-if's cross-check interviews this person."""
  474|     if spec.get('generated'):
  475|         return scenario.agent_reached(spec, a)
  476|     return agent_reached(a, what_if)
  477| 
  478| 
  479| def agent_reached(a: dict, what_if: str) -> bool:
  480|     if a['group'] == 'foreign_white_alien':
  481|         return False  # can't vote in either world
  482|     if what_if == 'no-19th':
  483|         return a['sex'] == 'F' or a['group'] == 'native_white'  # women, plus native men as a cross-check
  484|     if what_if == 'fifteenth':
  485|         return a['state'] in SOUTH and a['group'] in ('black', 'native_white')
  486|     return True
```

## `simharness/agents.py`

```python
    1| """Agents: invented people drawn from a cohort's documented makeup.
    2| 
    3| A cohort is a stratum (region × sex × race/nativity/citizenship). Each agent
    4| gets:
    5| - a state, drawn in proportion to the cohort's adults there;
    6| - urban or rural, from that state's published urban share;
    7| - an age, from the cohort's published age distribution when there is one;
    8| - a household economy, imputed [I] and used only for persona diversity (it is
    9|   never a cohort dimension, and nothing is counted by it);
   10| - two to four dated items from the period corpus, preferring its own state.
   11| 
   12| The person is invented; the circumstances come from the census row and the
   13| dated items. Names come from small, plain lists and carry no information.
   14| """
   15| from __future__ import annotations
   16| 
   17| import random
   18| 
   19| from .geo import REGION_OF, STATE_NAME
   20| 
   21| GROUP_WORDS = {
   22|     'native_white': 'a white {noun} born in the United States',
   23|     'foreign_white_naturalized': 'a white {noun} born abroad and naturalized as a United States citizen',
   24|     'foreign_white_alien': 'a white {noun} born abroad who is not a United States citizen',
   25|     'black': 'a Black {noun}',
   26|     'other': 'an American Indian or Asian American {noun}',
   27| }
   28| 
   29| FIRST = {
   30|     'M': ['John', 'William', 'James', 'George', 'Charles', 'Frank', 'Joseph', 'Henry', 'Robert', 'Thomas',
   31|           'Edward', 'Harry', 'Walter', 'Arthur', 'Fred', 'Albert', 'Samuel', 'Clarence', 'Louis', 'Ernest'],
   32|     'F': ['Mary', 'Anna', 'Margaret', 'Helen', 'Elizabeth', 'Ruth', 'Florence', 'Ethel', 'Emma', 'Clara',
   33|           'Bertha', 'Minnie', 'Alice', 'Grace', 'Edna', 'Ida', 'Mabel', 'Lillian', 'Rose', 'Sarah'],
   34| }
   35| # Surnames: common American surnames for native-born and Black agents; for
   36| # foreign-born agents, surnames of the largest 1920 immigrant origins. p1 drew
   37| # every agent from one mixed list, which gave a Black North Carolina farmer a
   38| # Swedish surname; p2 separates them. Names still carry no modelled meaning.
   39| LAST_COMMON = ['Adams', 'Baker', 'Carter', 'Dawson', 'Ellis', 'Foster', 'Graham', 'Hayes', 'Irwin', 'Jordan',
   40|                'Lawson', 'Mercer', 'Owens', 'Porter', 'Reed', 'Sutton', 'Tate', 'Walker', 'Young', 'Johnson',
   41|                'Williams', 'Brown', 'Jones', 'Davis', 'Harris', 'Jackson', 'Thomas', 'Robinson', 'Green', 'Hill']
   42| LAST_IMMIGRANT = ['Brandt', 'Weber', 'Schmidt', 'Rossi', 'Esposito', 'Russo', 'Kowalski', 'Nowak', 'Novak',
   43|                   'Lindqvist', 'Johansson', 'Olsen', 'Murphy', 'Kelly', 'Sullivan', 'Cohen', 'Levy', 'Kaplan',
   44|                   'Horvath', 'Kovac', 'Dubois', 'Papadopoulos', 'Garcia', 'Lopez', 'Svoboda', 'Petrov']
   45| LAST = LAST_COMMON + LAST_IMMIGRANT  # p1's list, kept for reproducing p1 runs
   46| 
   47| ECONOMY = {
   48|     'farm': 'The household lives by farming.',
   49|     'wage': 'The household lives on wages from a mill, shop, mine or railroad.',
   50|     'trade': 'The household lives by a trade, a store or office work.',
   51|     'proprietor': 'The household lives by a business or a profession.',
   52| }
   53| 
   54| 
   55| # Other eras' wording (1920's ECONOMY is unchanged so its briefs stay byte-identical).
   56| ECONOMY_EARLY = {**ECONOMY, 'wage': 'The household lives on wages from a mill, workshop, the docks or hired farm work.'}
   57| ECONOMY_MODERN = {
   58|     'farm': 'The household lives by farming.',
   59|     'wage': 'The household lives on wages from a factory, warehouse, store or hospital.',
   60|     'trade': 'The household lives by a trade, a small business or office work.',
   61|     'proprietor': 'The household lives by a business or a profession.',
   62| }
   63| 
   64| 
   65| def economy_for(year: int = 1920) -> dict:
   66|     return ECONOMY_EARLY if year < 1868 else ECONOMY_MODERN if year >= 1972 else ECONOMY
   67| 
   68| 
   69| def economy_weights(urban: bool, year: int = 1920) -> dict:
   70|     # [I] imputed for persona diversity only. Replace with OCC1950 × FARM from
   71|     # the IPUMS 1920 full count (extracts/ipums-1920-fullcount.json).
   72|     if year >= 1972:  # [I] farm households are a small share of rural America by the 1970s
   73|         return {'farm': 0.01, 'wage': 0.5, 'trade': 0.34, 'proprietor': 0.15} if urban else \
   74|                {'farm': 0.15, 'wage': 0.45, 'trade': 0.3, 'proprietor': 0.1}
   75|     if year < 1868:
   76|         return {'farm': 0.1, 'wage': 0.5, 'trade': 0.25, 'proprietor': 0.15} if urban else \
   77|                {'farm': 0.85, 'wage': 0.08, 'trade': 0.05, 'proprietor': 0.02}
   78|     return {'farm': 0.05, 'wage': 0.5, 'trade': 0.3, 'proprietor': 0.15} if urban else \
   79|            {'farm': 0.7, 'wage': 0.15, 'trade': 0.1, 'proprietor': 0.05}
   80| 
   81| 
   82| def pick(rng: random.Random, weights: dict):
   83|     keys = list(weights)
   84|     return rng.choices(keys, weights=[weights[k] for k in keys])[0]
   85| 
   86| 
   87| def sample_agents(cohort: dict, n: int, corpus: list[dict], seed: int, urban_share: dict,
   88|                   age_bands: dict | None = None, year: int = 1920, min_age: int = 21) -> list[dict]:
   89|     """cohort: {key, region, sex, group, adults_by_state: {state: n}, adults}."""
   90|     rng = random.Random(f'{seed}:{cohort["key"]}')
   91|     out = []
   92|     for i in range(n):
   93|         state = pick(rng, cohort['adults_by_state'])
   94|         urban = rng.random() < urban_share.get(state, 0.5)
   95|         if age_bands:
   96|             band = pick(rng, age_bands)
   97|             lo, hi = band
   98|             age = rng.randint(lo, hi)
   99|         else:
  100|             age = rng.choice(range(min_age, 76 if year < 1972 else 81))  # [I] uniform when no age table
  101|         econ = pick(rng, economy_weights(urban, year))
  102|         sex = cohort['sex']
  103|         surnames = LAST_IMMIGRANT if cohort['group'].startswith('foreign') else LAST_COMMON
  104|         name = f'{rng.choice(FIRST[sex])} {rng.choice(surnames)}'
  105|         items = choose_items(rng, corpus, state, cohort)
  106|         out.append({
  107|             'id': f'{cohort["key"]}-{i}',
  108|             'cohort': cohort['key'],
  109|             'state': state,
  110|             'region': REGION_OF.get(state, 'west'),
  111|             'sex': sex,
  112|             'group': cohort['group'],
  113|             'age': age,
  114|             'urban': urban,
  115|             'economy': econ,
  116|             'name': name,
  117|             'items': items,
  118|             'weight': cohort['adults'] / n,
  119|         })
  120|     return out
  121| 
  122| 
  123| TOPIC_PRIORITY = {
  124|     # Which dated topics a cohort's people are likeliest to have met, by group.
  125|     'F': ['T1', 'T7', 'T8', 'T3', 'T2', 'T4'],
  126|     'black': ['T5', 'T3', 'T2'],
  127|     'foreign_white_naturalized': ['T6', 'T3', 'T2'],
  128|     'foreign_white_alien': ['T6', 'T3'],
  129|     'default': ['T3', 'T2', 'T4', 'T6'],
  130| }
  131| 
  132| 
  133| TOPIC_CODES = {t for ts in TOPIC_PRIORITY.values() for t in ts}
  134| 
  135| 
  136| def choose_items(rng: random.Random, corpus: list[dict], state: str, cohort: dict, k: int = 3) -> list[dict]:
  137|     order = TOPIC_PRIORITY.get(cohort['group']) or (TOPIC_PRIORITY['F'] if cohort['sex'] == 'F' else TOPIC_PRIORITY['default'])
  138|     if cohort['sex'] == 'F' and cohort['group'] == 'black':
  139|         order = ['T5', 'T1', 'T3']
  140|     region = REGION_OF.get(state, 'west')
  141|     chosen, used = [], set()
  142|     if corpus and not any(c['topic'] in TOPIC_CODES for c in corpus):
  143|         # Another year's corpus with its own topics: nearest items first, any topic.
  144|         own = [c for c in corpus if c.get('state') == state]
  145|         near = [c for c in corpus if REGION_OF.get(c.get('state')) == region and c not in own]
  146|         rest = [c for c in corpus if c not in own and c not in near]
  147|         for src in (own, near, rest):
  148|             src = src[:]
  149|             rng.shuffle(src)
  150|             chosen += src[:k - len(chosen)]
  151|         return chosen
  152|     for topic in order:
  153|         if len(chosen) >= k:
  154|             break
  155|         pool = [c for c in corpus if c['topic'] == topic and c['id'] not in used]
  156|         if topic == 'T8':  # women already voting in the West: only relevant where it is local
  157|             pool = [c for c in pool if REGION_OF.get(c.get('state')) == region]
  158|         own = [c for c in pool if c.get('state') == state]
  159|         near = [c for c in pool if REGION_OF.get(c.get('state')) == region]
  160|         src = own or near or pool
  161|         if src:
  162|             it = rng.choice(src)
  163|             chosen.append(it)
  164|             used.add(it['id'])
  165|     return chosen
  166| 
  167| 
  168| STATUS_WORDS = {'enslaved': 'an enslaved Black {noun}', 'free': 'a free Black {noun}'}
  169| 
  170| 
  171| def persona_lines(agent: dict, eligibility_line: str, year: int = 1920) -> list[str]:
  172|     noun = 'man' if agent['sex'] == 'M' else 'woman'
  173|     if 1868 <= year < 1972:
  174|         who = GROUP_WORDS[agent['group']].format(noun=noun)
  175|     else:
  176|         from .agentlayer import groups_for
  177|         words = groups_for(year)['words']
  178|         tmpl = STATUS_WORDS.get(agent.get('status'), words[agent['group']]) if agent['group'] == 'black' else words[agent['group']]
  179|         who = tmpl.format(noun=noun, origin=agent.get('origin', 'Hispanic'))
  180|         if who.startswith('a A'):
  181|             who = 'an ' + who[2:]
  182|     place = f'{"a city or town" if agent["urban"] else "the countryside"} in {STATE_NAME.get(agent["state"], agent["state"])}'
  183|     return [
  184|         f'{agent["name"]}, {agent["age"]}, {who}, living in {place}.',
  185|         economy_for(year)[agent['economy']],
  186|         eligibility_line,
  187|     ]
```

## `simharness/aggregate.py`

```python
    1| """From cell draws to states, electoral votes, ranges and the draw count.
    2| 
    3| A World is a set of draw-major arrays over cells (state × sex × group):
    4|     adults [D, C]   adults 21+
    5|     can    [D, C]   the fraction who can vote (legally and in practice)
    6|     t      [D, C]   turnout among those who can
    7|     share  [D, C, 3] R, D, O shares among voters
    8| """
    9| from __future__ import annotations
   10| 
   11| from dataclasses import dataclass, replace
   12| 
   13| import numpy as np
   14| 
   15| PARTIES = ['R', 'D', 'O']
   16| 
   17| 
   18| @dataclass
   19| class World:
   20|     adults: np.ndarray
   21|     can: np.ndarray
   22|     t: np.ndarray
   23|     share: np.ndarray
   24|     # Split of the barred fraction by reason, for slices: {reason: [D, C]}
   25|     barred_by: dict
   26| 
   27|     def copy(self) -> 'World':
   28|         return replace(self, adults=self.adults.copy(), can=self.can.copy(), t=self.t.copy(),
   29|                        share=self.share.copy(), barred_by={k: v.copy() for k, v in self.barred_by.items()})
   30| 
   31|     def votes(self) -> np.ndarray:
   32|         """[D, C, 3] votes by cell."""
   33|         return (self.adults * self.can * self.t)[..., None] * self.share
   34| 
   35| 
   36| def by_state(world: World, state_index: np.ndarray, n_states: int) -> np.ndarray:
   37|     """[D, S, 3] votes by state."""
   38|     v = world.votes()
   39|     out = np.zeros((v.shape[0], n_states, 3))
   40|     for p in range(3):
   41|         np.add.at(out[:, :, p], (slice(None), state_index), v[:, :, p])
   42|     return out
   43| 
   44| 
   45| def outcome(state_votes: np.ndarray, ev: np.ndarray, fixed: np.ndarray | None = None,
   46|             split: np.ndarray | None = None, o_single: np.ndarray | None = None) -> dict:
   47|     """state_votes [D, S, 3]; ev [S] (or [D, S] for reapportionment).
   48|     A state with no votes in a draw (its legislature chose the electors) casts no
   49|     electoral votes, unless fixed [S, 3] gives its electors by party (NaN rows: none):
   50|     then they count as given, and its winner is the party with the most.
   51|     split [S, 3] (NaN rows: none): a state whose electors historically divided (district
   52|     systems, split tickets, ME/NE) divides them as it did while its plurality winner is
   53|     the historical one; a state that flips goes winner-take-all. A fourth column in
   54|     split, when present, is the historical popular winner (MD 1908 went R by 605 votes
   55|     while 6 of its 8 electors were D).
   56|     o_single [S]: the largest single candidate's share of "other" (O lumps several:
   57|     Bell and Breckinridge in 1860); only that candidate can carry a state."""
   58|     if o_single is not None:
   59|         ranked = state_votes * np.concatenate([np.ones((len(o_single), 2)), np.asarray(o_single, dtype=float)[:, None]], axis=1)[None]
   60|         winner = ranked.argmax(axis=2)
   61|     else:
   62|         winner = state_votes.argmax(axis=2)                       # [D, S]
   63|     total = state_votes.sum(axis=2)
   64|     srt = np.sort(state_votes, axis=2)
   65|     margin = (srt[:, :, -1] - srt[:, :, -2]) / np.maximum(total, 1) * 100
   66|     ev = np.broadcast_to(ev, winner.shape)
   67|     none = total <= 0
   68|     if none.any():
   69|         ev = np.where(none, 0, ev)
   70|     ev_by = np.stack([(ev * (winner == p)).sum(axis=1) for p in range(3)], axis=1)  # [D, 3]
   71|     if split is not None:
   72|         sp = np.asarray(split, dtype=float)
   73|         has = ~np.isnan(sp).all(axis=1)
   74|         if has.any():
   75|             sp0 = np.nan_to_num(sp)
   76|             hist = sp0[:, :3].argmax(axis=1)                  # [S] the party with most of the split electors
   77|             if sp.shape[1] > 3:
   78|                 hist = np.where(np.isnan(sp[:, 3]), hist, np.nan_to_num(sp[:, 3])).astype(int)
   79|                 sp0 = sp0[:, :3]
   80|             keep = has[None, :] & (winner == hist[None, :]) & ~none   # [D, S]
   81|             # Replace those states' winner-take-all electors with the historical division.
   82|             wta = np.stack([(ev * keep * (winner == p)) for p in range(3)], axis=2).sum(axis=1)
   83|             ev_by = ev_by - wta.astype(ev_by.dtype) + (keep[:, :, None] * sp0[None, :, :]).sum(axis=1).astype(ev_by.dtype)
   84|     if fixed is not None and none.any():
   85|         fx = np.nan_to_num(np.asarray(fixed, dtype=float))
   86|         has = ~np.isnan(np.asarray(fixed, dtype=float)).all(axis=1)
   87|         use = none & has[None, :]                             # [D, S]
   88|         ev_by = ev_by + (use[:, :, None] * fx[None, :, :]).sum(axis=1).astype(ev_by.dtype)
   89|         winner = np.where(use, fx.argmax(axis=1)[None, :], winner)
   90|         ev = np.where(use, fx.sum(axis=1)[None, :], ev)
   91|     need = ev.sum(axis=1)[:, None] / 2
   92|     nat_winner = np.where((ev_by > need).any(axis=1), ev_by.argmax(axis=1), -1)
   93|     return {'winner': winner, 'margin': margin, 'ev': ev_by, 'national_winner': nat_winner,
   94|             'popular': state_votes.sum(axis=1), 'total': total}
   95| 
   96| 
   97| def summarize(out: dict, base_winner: np.ndarray, level: float = 0.8) -> dict:
   98|     """Point = median draw; ranges = central `level` interval; draw counts."""
   99|     lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
  100|     ev = out['ev']
  101|     D = ev.shape[0]
  102|     # The point run: the draw whose EV split is closest to the median split.
  103|     med = np.median(ev, axis=0)
  104|     point = int(np.argmin(np.abs(ev - med).sum(axis=1)))
  105|     flipped = out['winner'] != base_winner[None, :]
  106|     return {
  107|         'draws': D,
  108|         'point': point,
  109|         'ev_point': ev[point].tolist(),
  110|         'ev_range': {p: [float(np.quantile(ev[:, i], lo)), float(np.quantile(ev[:, i], hi))] for i, p in enumerate(PARTIES)},
  111|         'draws_won': {p: int((out['national_winner'] == i).sum()) for i, p in enumerate(PARTIES)},
  112|         'draws_no_majority': int((out['national_winner'] == -1).sum()),
  113|         'state_winner_point': out['winner'][point].tolist(),
  114|         'state_margin_point': out['margin'][point].tolist(),
  115|         # additive: states with no popular vote in the point draw (legislature-chosen electors)
  116|         'state_no_vote_point': (out['total'][point] <= 0).tolist() if 'total' in out else None,
  117|         'state_margin_range': np.stack([np.quantile(out['margin'], lo, axis=0), np.quantile(out['margin'], hi, axis=0)], axis=1).tolist(),
  118|         'state_p_flip': flipped.mean(axis=0).tolist(),
  119|         'popular_point': out['popular'][point].tolist(),
  120|         'popular_range': np.stack([np.quantile(out['popular'], lo, axis=0), np.quantile(out['popular'], hi, axis=0)], axis=1).tolist(),
  121|         # Signed margin (R minus D, points) for flips and near misses
  122|         'rd_margin': None,
  123|     }
  124| 
  125| 
  126| def rd_margin(state_votes: np.ndarray) -> np.ndarray:
  127|     total = np.maximum(state_votes.sum(axis=2), 1)
  128|     return (state_votes[:, :, 0] - state_votes[:, :, 1]) / total * 100
```

## `simharness/approval.py`

```python
    1| """Approval of a held bundle: a person's, never a model's (agent.held, agent.approve, agent.reject).
    2| 
    3| Split from agent.py (AGENTS.md: no file over 1,000 lines); agent.py re-exports these names, so
    4| `agent.approve, agent.reject, agent.held and agent.pending` keep working. Names from agent.py are read through the module at call time, so a
    5| test that patches agent.PENDING is seen here too. agent.py imports this module last, after every
    6| name it defines, so import agent (not this module) first.
    7| """
    8| from __future__ import annotations
    9| 
   10| import datetime as dt
   11| import json
   12| import re
   13| from pathlib import Path
   14| 
   15| from . import agent, intake, trace
   16| 
   17| # ── Approval of a held bundle: a person's, never a model's ──
   18| #
   19| # Nothing below is a tool. No agent's tool set holds approve or reject, their tier (approve) is in no
   20| # agent's `allowed`, and no tool's do_ method reaches these functions: they run only from the CLI
   21| # (python -m simharness.run held|approve|reject), which in production is a one-off ECS task started
   22| # with the operator's AWS credentials (scripts/held.sh, docs/DEPLOY.md "Approving what the agent built").
   23| 
   24| TRACE_ID = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}')
   25| 
   26| 
   27| def _held_path(trace_id: str) -> Path:
   28|     if not TRACE_ID.fullmatch(trace_id or ''):
   29|         raise SystemExit(f'{trace_id!r} is not a trace id (like 20261128T120000Z-0123abcd)')
   30|     p = agent.PENDING / f'{trace_id}.json'
   31|     if not p.exists():
   32|         raise SystemExit(f'nothing held for {trace_id}')
   33|     return p
   34| 
   35| 
   36| def pending() -> list[dict]:
   37|     return [json.loads(p.read_text()) for p in sorted(agent.PENDING.glob('*.json'))] if agent.PENDING.exists() else []
   38| 
   39| 
   40| def held() -> list[dict]:
   41|     """What an approver reads: every held bundle, why it waits, what it would put live, and the review's findings."""
   42|     out = []
   43|     for h in pending():
   44|         r = h.get('review') or {}
   45|         out.append({'trace': h['trace'], 'year': h['year'], 'key': h['key'], 'text': h.get('text'), 'at': h.get('at'),
   46|                     'reason': h.get('reason'), 'adds': h.get('adds'),
   47|                     'checks_pass': bool((h.get('checks') or {}).get('ok')),
   48|                     'failed_checks': [c['check'] for c in (h.get('checks') or {}).get('checks', []) if not c['ok']],
   49|                     'review': {'status': r.get('status'), 'verdict': r.get('verdict'), 'summary': r.get('summary'),
   50|                                'findings': r.get('findings') or [], 'why': r.get('why'), 'dollars': r.get('dollars')}})
   51|     return out
   52| 
   53| 
   54| def _note(trace_id: str, folder: Path | None, row: dict):
   55|     tp = trace.path_of(trace_id, folder)
   56|     if tp.exists():
   57|         with open(tp, 'a') as f:
   58|             f.write(json.dumps({'seq': None, **row, 'at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}) + '\n')
   59| 
   60| 
   61| def approve(trace_id: str, force: bool = False, ops: agent.IntakeOps | None = None, folder: Path | None = None,
   62|             by: str | None = None) -> dict:
   63|     """Put a held bundle live, after the checks pass again against what is served now (force: even if not)."""
   64|     ops = ops or agent.IntakeOps()
   65|     p = _held_path(trace_id)
   66|     h = json.loads(p.read_text())
   67|     bundle, served = Path(h['bundle']), ops.served(h['year'])
   68|     checks = agent.bundle_checks(json.loads(bundle.read_text()), json.loads(served.read_text()) if served.exists() else None, h['key'])
   69|     if not checks['ok'] and not force:
   70|         return {'approved': False, 'checks': checks['checks'], 'held_because': h.get('reason')}
   71|     ops.serve(h['run'], bundle, h['year'])
   72|     p.unlink()
   73|     forced = force and not checks['ok']
   74|     _note(trace_id, folder, {'type': 'approved', 'forced': forced, 'by': by})
   75|     # A bundle the encoder held (reason 'encoder flagged' or 'encoder unavailable') is not screened again:
   76|     # approving it is the review the hold asked for.
   77|     return {'approved': True, 'forced': forced, 'year': h['year'], 'key': h['key'], 'run': h['run'],
   78|             'held_because': h.get('reason')}
   79| 
   80| 
   81| def reject(trace_id: str, why: str, ops: agent.IntakeOps | None = None, folder: Path | None = None, by: str | None = None) -> dict:
   82|     """Drop a held bundle. Its what-if leaves the year's config unless it is already live, so no later
   83|     bundle carries it; the spec stays in whatifs/, and the record moves to pending-publish/rejected/."""
   84|     ops = ops or agent.IntakeOps()
   85|     if not (why or '').strip():
   86|         raise SystemExit('say why it is rejected (--why)')
   87|     p = _held_path(trace_id)
   88|     h = json.loads(p.read_text())
   89|     served = ops.served(h['year'])
   90|     live = h['key'] in ((json.loads(served.read_text()) if served.exists() else {}).get('runs') or {})
   91|     removed = False
   92|     if h.get('key') and not live and h.get('config') and Path(h['config']).exists():
   93|         removed = intake._remove_from_config(Path(h['config']), h['key'])
   94|     gone = agent.PENDING / 'rejected'
   95|     gone.mkdir(parents=True, exist_ok=True)
   96|     (gone / p.name).write_text(json.dumps(h | {'rejected': why[:400], 'by': by}, indent=1))
   97|     p.unlink()
   98|     _note(trace_id, folder, {'type': 'rejected', 'why': why[:400], 'by': by, 'unregistered': removed})
   99|     return {'rejected': True, 'year': h['year'], 'key': h['key'], 'removed_from_config': removed}
```

## `simharness/backbone.py`

```python
    1| """The statistical backbone: turnout and choice by cell, calibrated exactly.
    2| 
    3| 1920 has no survey, so the backbone is hierarchical ecological inference on
    4| state returns against census makeup, identified by the 1916 → 1920 suffrage
    5| natural experiment. Every step has a posterior draw; every draw is calibrated
    6| so that the unchanged world reproduces each state's certified R, D and other
    7| votes exactly (product promise 1).
    8| 
    9| Turnout, per draw d:
   10|   T1  κ: the change in logit turnout per eligible adult from 1916 to 1920 in
   11|       the "old" states, where women could already vote for president in 1916
   12|       and the legal electorate's makeup didn't change. Drawn from the
   13|       predictive distribution across those states (mean and between-state
   14|       spread).
   15|   T2  In the "new" states, men's 1920 turnout = expit(logit(1916 turnout) + κ);
   16|       women's votes are the residual, W = T20 − m20·M20, and women's turnout
   17|       w = W / F20. Georgia and Mississippi, where women couldn't register in
   18|       time, are a placebo: W there should be about 0.
   19|   T3  In the old states, men and women are split with the ratio w/m drawn
   20|       from the new states outside the South (no within-state evidence).
   21|   T4  Within a state and sex, groups differ by a logit offset. Black
   22|       Southerners' turnout comes from a Goodman regression of 1916 men's
   23|       turnout on the Black share of eligible men across the eleven Southern
   24|       states; elsewhere groups share the state-sex rate (an assumption, named).
   25|       Black Southerners' shortfall against white turnout in their own state and
   26|       sex is counted as exclusion (reason: extralegal_exclusion), not choice.
   27|   T5  Calibration: a logit shift per state and sex so the state's total votes
   28|       match exactly.
   29| 
   30| Choice, per draw d:
   31|   C1  δ, women's logit tilt toward R: regression across states of the 1916 →
   32|       1920 change in logit two-party R share on f, the share of 1920 votes cast
   33|       by newly enfranchised women (0 in old states), with South/non-South
   34|       intercepts. Re-fitted per draw because f depends on the turnout draw.
   35|   C2  β_B, Black voters' logit shift toward R relative to white voters of the
   36|       same state: prior N(1.5, 1.0) [I], updated by a Goodman regression across
   37|       non-Southern states. The prior encodes the documented loyalty of Black
   38|       voters to the Republican party before 1932; its size is an assumption.
   39|   C3  Calibration: per state, intercepts for R and for other are solved by
   40|       iterative scaling so R, D and other match the certified votes exactly.
   41| """
   42| from __future__ import annotations
   43| 
   44| from dataclasses import dataclass, field
   45| 
   46| import numpy as np
   47| import pandas as pd
   48| 
   49| from .aggregate import World
   50| from .geo import REGION_OF, SOUTH
   51| from .stats import bayes_ols, expit, logit
   52| 
   53| GROUPS = ['native_white', 'foreign_white_naturalized', 'foreign_white_alien', 'black', 'other']
   54| 
   55| 
   56| @dataclass
   57| class Inputs:
   58|     cells: pd.DataFrame      # state, sex, group, adults20, adults16
   59|     returns: pd.DataFrame    # index state; R16 D16 O16 T16 R20 D20 O20 T20
   60|     women16: set             # states where women could vote for president in Nov 1916
   61|     women_pre19: set         # states where women could vote for president in Nov 1920 without the 19th
   62|     closed_1920: set         # states where women couldn't register in time for Nov 1920
   63|     alien_voting: set        # states where declarant aliens could vote in 1920
   64|     ev: pd.Series            # 1920 electoral votes by state
   65|     other_citizen: dict = field(default_factory=dict)  # state → citizen share of 'other' adults
   66|     # General years (general_fit): the election year, the states where women could
   67|     # vote for president at that election, and the voting age (21; 18 from 1972).
   68|     year: int = 1920
   69|     women_vote: set = field(default_factory=set)
   70|     voting_age: int = 21
   71|     # state → fraction of that state's Black / white adults legally able to vote
   72|     # (slavery, free-Black exclusion, property and taxpaying tests; empty = 1).
   73|     black_can: dict = field(default_factory=dict)
   74|     white_can: dict = field(default_factory=dict)
   75|     # States whose electors the legislature chose (no popular vote that year).
   76|     no_popular: set = field(default_factory=set)
   77| 
   78| 
   79| @dataclass
   80| class Fit:
   81|     world: World             # the calibrated unchanged world, all draws
   82|     cells: pd.DataFrame
   83|     params: dict             # per-draw parameter arrays
   84|     diagnostics: dict
   85| 
   86| 
   87| def _solve(v, shift, tR, tO, iters=300):
   88|     """Intercepts for R and other so a group of cells casts exactly tR and tO
   89|     of its votes v (iterative scaling on a multinomial logit, D as base)."""
   90|     aR, aO = 0.0, 0.0
   91|     total = v.sum()
   92|     for _ in range(iters):
   93|         eR = np.exp(aR + shift)
   94|         eO = np.exp(aO) * np.ones_like(eR)
   95|         den = 1 + eR + eO
   96|         pR, pO = eR / den, eO / den
   97|         curR, curO = (v * pR).sum(), (v * pO).sum()
   98|         if abs(curR - tR) < 1e-7 * total and abs(curO - tO) < 1e-7 * total + 1e-9:
   99|             break
  100|         aR += np.log(max(tR, 1e-12) / max(curR, 1e-12))
  101|         aO += np.log(max(tO, 1e-12) / max(curO, 1e-12)) if tO > 0 else -50
  102|     return pR, pO
  103| 
  104| 
  105| def _black_south_bound(D, S, sidx, south_state, black, south_cell, female, votes_cell, share, can_eff, t, R, Dm, O, T, shift_R,
  106|                        solver=None):
  107|     """C3b (in place): Black Southern voters split like Black voters outside the
  108|     South, bounded by the state's certified ledger; the rest of the state is
  109|     re-calibrated. Returns how many draws hit the bound, per state.
  110|     solver: (v, shift, tR, tO) → (pR, pO); _solve by default (fit, carry_forward)."""
  111|     solver = solver or _solve
  112|     nsb, bsc = black & ~south_cell, black & south_cell
  113|     bound_hits = np.zeros(S)
  114|     for d in range(D):
  115|         vn = votes_cell[d, nsb]
  116|         nb_nat = (vn[:, None] * share[d, nsb, :]).sum(axis=0) / max(vn.sum(), 1e-9)
  117|         for s in np.where(south_state)[0]:
  118|             nb = nb_nat
  119|             idx = np.where(sidx == s)[0]
  120|             b_idx, o_idx = idx[bsc[idx]], idx[~bsc[idx]]
  121|             vb = votes_cell[d, b_idx]
  122|             if vb.sum() <= 0:
  123|                 continue
  124|             # Only parties on the state's certified ledger; minor-party share
  125|             # capped at 80% of the state's minor-party vote.
  126|             nb_s = nb.copy()
  127|             if R[s] <= 0 or Dm[s] <= 0:
  128|                 # A major party off the state's ballot (general years only).
  129|                 nb_s[0] *= R[s] > 0
  130|                 nb_s[1] *= Dm[s] > 0
  131|                 nb_s = nb_s / nb_s.sum() if nb_s.sum() > 0 else np.array([0.0, 0.0, 1.0])
  132|             o_cap = 0.8 * O[s] / max(vb.sum(), 1e-9)
  133|             if nb_s[2] > o_cap:
  134|                 nb_s[:2] *= (1 - o_cap) / max(nb_s[0] + nb_s[1], 1e-9)
  135|                 nb_s[2] = o_cap
  136|             nb = nb_s
  137|             scale = min(1.0, 0.8 * R[s] / max(vb.sum() * nb[0], 1e-9), 0.8 * Dm[s] / max(vb.sum() * nb[1], 1e-9))
  138|             if scale < 1.0:
  139|                 bound_hits[s] += 1
  140|                 for sex_m in (female, ~female):
  141|                     bi = b_idx[sex_m[b_idx]]
  142|                     oi = o_idx[sex_m[o_idx]]
  143|                     lost = votes_cell[d, bi].sum() * (1 - scale)
  144|                     can_eff[d, bi] *= scale
  145|                     votes_cell[d, bi] *= scale
  146|                     vo = votes_cell[d, oi].sum()
  147|                     if vo > 0:
  148|                         t[d, oi] *= 1 + lost / vo
  149|                         votes_cell[d, oi] *= 1 + lost / vo
  150|                 vb = votes_cell[d, b_idx]
  151|             share[d, b_idx, :] = nb
  152|             v = votes_cell[d, o_idx]
  153|             tR = R[s] / T[s] * votes_cell[d, idx].sum() - vb.sum() * nb[0]
  154|             tO = O[s] / T[s] * votes_cell[d, idx].sum() - vb.sum() * nb[2]
  155|             pR, pO = solver(v, shift_R[d, o_idx], tR, max(tO, 0.0))
  156|             share[d, o_idx, 0], share[d, o_idx, 2], share[d, o_idx, 1] = pR, pO, 1 - pR - pO
  157|     return bound_hits
  158| 
  159| 
  160| WHITE_GROUPS = ('native_white', 'foreign_white_naturalized', 'foreign_white_alien')
  161| 
  162| 
  163| def legal_can(inp: Inputs, year: int) -> tuple[np.ndarray, list]:
  164|     """Fraction of each cell legally able to vote, and the reason for the rest.
  165| 
  166|     Any year: aliens only where inp.alien_voting; 'other' × inp.other_citizen;
  167|     Black adults × inp.black_can[state] (slavery, free-Black exclusion); white
  168|     adults × inp.white_can[state] (property and taxpaying tests). Women: 1916
  169|     by women16, 1920 barred only where registration closed (closed_1920);
  170|     any other year only in inp.women_vote — except that after 1920 an empty
  171|     women_vote means the 19th Amendment everywhere (so 1916/1920/1924 calls
  172|     return exactly what they did before general years existed)."""
  173|     c = inp.cells
  174|     can = np.ones(len(c))
  175|     reason = [''] * len(c)
  176|     women_rule = year not in (1916, 1920) and (year < 1920 or bool(inp.women_vote))
  177|     for i, r in enumerate(c.itertuples()):
  178|         if r.group == 'foreign_white_alien' and r.state not in inp.alien_voting:
  179|             can[i], reason[i] = 0.0, 'noncitizen'
  180|         elif r.group == 'other':
  181|             can[i] = inp.other_citizen.get(r.state, 1.0)
  182|             reason[i] = 'native_status' if can[i] < 1 else ''
  183|         f = inp.black_can.get(r.state, 1.0) if r.group == 'black' else (
  184|             inp.white_can.get(r.state, 1.0) if r.group in WHITE_GROUPS else 1.0)
  185|         if f != 1.0:
  186|             can[i] *= f
  187|             reason[i] = reason[i] or ('race_law' if r.group == 'black' else 'property_tax')
  188|         if r.sex == 'F':
  189|             if year == 1916 and r.state not in inp.women16:
  190|                 can[i], reason[i] = 0.0, 'sex'
  191|             if year == 1920 and r.state in inp.closed_1920:
  192|                 can[i], reason[i] = 0.0, 'registration_closed'
  193|             if women_rule and r.state not in inp.women_vote:
  194|                 can[i], reason[i] = 0.0, 'sex'
  195|     return can, reason
  196| 
  197| 
  198| def fit(inp: Inputs, draws: int, seed: int, pop_cv: dict | None = None, beta_b_prior_only: bool = False) -> Fit:
  199|     rng = np.random.default_rng(seed)
  200|     c = inp.cells.reset_index(drop=True)
  201|     states = sorted(inp.returns.index)
  202|     S, C, D = len(states), len(c), draws
  203|     sidx = np.array([states.index(s) for s in c.state])
  204|     female = (c.sex == 'F').to_numpy()
  205|     south_state = np.array([s in SOUTH for s in states])
  206|     south_cell = south_state[sidx]
  207|     black = (c.group == 'black').to_numpy()
  208|     ret = inp.returns.loc[states]
  209| 
  210|     # ── Population draws: census undercount and interpolation error [I] ──
  211|     cv = pop_cv or {'native_white': 0.02, 'foreign_white_naturalized': 0.04, 'foreign_white_alien': 0.05,
  212|                     'black': 0.05, 'other': 0.08}
  213|     cv_c = c.group.map(cv).to_numpy()
  214|     noise = np.exp(rng.normal(0, 1, (D, C)) * cv_c - cv_c ** 2 / 2)
  215|     a20 = c.adults20.to_numpy()[None, :] * noise
  216|     a16 = c.adults16.to_numpy()[None, :] * noise * np.exp(rng.normal(0, 0.02, (D, C)))
  217| 
  218|     can16, _ = legal_can(inp, 1916)
  219|     can20, reason20 = legal_can(inp, 1920)
  220| 
  221|     def per_state(x, mask=None):
  222|         """Sum [D, C] over cells into [D, S]."""
  223|         m = np.ones(C, bool) if mask is None else mask
  224|         out = np.zeros((x.shape[0], S))
  225|         np.add.at(out, (slice(None), sidx[m]), x[:, m])
  226|         return out
  227| 
  228|     E16 = per_state(a16 * can16)
  229|     E20 = per_state(a20 * can20)
  230|     M16 = per_state(a16 * can16, ~female)
  231|     M20 = per_state(a20 * can20, ~female)
  232|     F20 = per_state(a20 * can20, female)
  233|     T16 = ret.T16.to_numpy()[None, :]
  234|     T20 = ret.T20.to_numpy()[None, :]
  235| 
  236|     old = np.array([s in inp.women16 for s in states])
  237|     new = ~old
  238|     closed = np.array([s in inp.closed_1920 for s in states])
  239| 
  240|     # T1: κ from the old states, predictive draw per state
  241|     k_old = logit(T20 / E20)[:, old] - logit(T16 / E16)[:, old]           # [D, n_old]
  242|     k_mean = k_old.mean(axis=1)
  243|     k_sd = k_old.std(axis=1, ddof=1)
  244|     n_old = old.sum()
  245|     kappa_mean = k_mean + rng.standard_t(max(n_old - 1, 1), D) * k_sd / np.sqrt(n_old)
  246|     kappa = kappa_mean[:, None] + rng.normal(0, 1, (D, S)) * k_sd[:, None]   # state-level predictive
  247| 
  248|     # T2: men's and women's turnout in new states
  249|     m16 = T16 / np.maximum(M16, 1)
  250|     m20_pred = expit(logit(m16) + kappa)
  251|     W = T20 - m20_pred * M20
  252|     w_raw = W / np.maximum(F20, 1)
  253|     women_resid = w_raw.copy()                                               # kept for N1/N2
  254|     # ρ = w/m, used for the old states (T3) from new non-Southern states
  255|     ref = new & ~south_state & ~closed
  256|     rho_new = np.clip(w_raw[:, ref] / m20_pred[:, ref], 0.05, 1.5)
  257|     rho_draw = rho_new[np.arange(D), rng.integers(0, ref.sum(), D)]
  258| 
  259|     # State-sex turnout targets (votes cast by men, by women)
  260|     votes_M = np.where(new, np.clip(m20_pred * M20, 0, T20), 0.0)
  261|     votes_M = np.where(closed[None, :], T20, votes_M)
  262|     # Old states: split with the drawn ratio
  263|     m_old = T20 / np.maximum(M20 + rho_draw[:, None] * F20, 1)
  264|     votes_M = np.where(old[None, :], m_old * M20, votes_M)
  265|     # Neither sex may exceed 98% turnout of its eligible adults; any excess
  266|     # (a draw of the old-state ratio that doesn't fit a high-turnout state)
  267|     # moves to the other sex, so the state total stays exact.
  268|     cap_M, cap_F = 0.98 * M20, 0.98 * F20
  269|     votes_M = np.minimum(votes_M, cap_M)
  270|     votes_M = np.maximum(votes_M, T20 - cap_F)
  271|     votes_F = T20 - votes_M
  272|     clipped = ((W < 0) & new[None, :] & ~closed[None, :]).mean(axis=0)
  273| 
  274|     # T4: Black Southern turnout (Goodman on 1916 men, 11 Southern states),
  275|     # drawn from the regression posterior truncated to its logical bounds
  276|     # [0, white rate] (Goodman with Duncan–Davis bounds).
  277|     from scipy.stats import truncnorm
  278|     blk_men16 = per_state(a16 * can16, ~female & black) / np.maximum(M16, 1)
  279|     t_bs = np.empty(D)
  280|     goodman_south = {}
  281|     for d in range(D):
  282|         X = np.column_stack([np.ones(south_state.sum()), blk_men16[d, south_state]])
  283|         y = m16[d, south_state]
  284|         _, _, info = bayes_ols(X, y, 1, rng)
  285|         b0, b1 = info['beta_hat']
  286|         cov = info['resid_sd'] ** 2 * np.linalg.inv(X.T @ X)
  287|         white = max(b0, 1e-3)
  288|         mu, sd = b0 + b1, float(np.sqrt(cov[0, 0] + cov[1, 1] + 2 * cov[0, 1]))
  289|         a_, b_ = (0 - mu) / sd, (white - mu) / sd
  290|         black_rate = float(truncnorm.rvs(a_, b_, loc=mu, scale=sd, random_state=rng))
  291|         t_bs[d] = black_rate / white
  292|         if d == 0:
  293|             goodman_south = {'white_rate': float(b0), 'black_rate_unbounded': float(mu), 'black_rate_se': sd}
  294| 
  295|     # Build the world: can, t, and the exclusion split
  296|     can = np.broadcast_to(can20, (D, C)).copy()
  297|     excluded = np.zeros((D, C))
  298|     bs = black & south_cell
  299|     excluded[:, bs] = can[:, bs] * (1 - t_bs[:, None])
  300|     can_eff = can - excluded
  301|     # Calibrate a logit shift per state and sex so votes match exactly.
  302|     t = np.zeros((D, C))
  303|     for d in range(D):
  304|         for sex, target in (('M', votes_M[d]), ('F', votes_F[d])):
  305|             m = (c.sex == sex).to_numpy()
  306|             for s in range(S):
  307|                 cells_s = np.where(m & (sidx == s))[0]
  308|                 elig = a20[d, cells_s] * can_eff[d, cells_s]
  309|                 if elig.sum() <= 0 or target[s] <= 0:
  310|                     t[d, cells_s] = 0.0
  311|                     continue
  312|                 t[d, cells_s] = min(target[s] / elig.sum(), 1.0)
  313|     # Cells with all eligible voting at t>1 would be clipped; flag them
  314|     over = (votes_M / np.maximum(M20, 1) > 1).mean(axis=0)
  315| 
  316|     # C1: women's tilt δ (per draw, re-fitted on this draw's f)
  317|     rd16 = logit(ret.R16 / (ret.R16 + ret.D16)).to_numpy()
  318|     rd20 = logit(ret.R20 / (ret.R20 + ret.D20)).to_numpy()
  319|     y = rd20 - rd16
  320|     delta = np.empty(D)
  321|     swing_ns = np.empty(D)
  322|     swing_s = np.empty(D)
  323|     for d in range(D):
  324|         f = np.where(new & ~closed, votes_F[d] / T20[0], 0.0)
  325|         X = np.column_stack([~south_state, south_state, f]).astype(float)
  326|         b, _, _ = bayes_ols(X, y, 1, rng)
  327|         swing_ns[d], swing_s[d], delta[d] = b[0]
  328| 
  329|     # C2: Black voters' shift β_B: prior N(1.5, 1.0) [I] updated by a Goodman
  330|     # regression across non-Southern states with region intercepts (so region
  331|     # doesn't stand in for race) and the 1916 share as a covariate.
  332|     blk_votes = per_state((a20 * can_eff * t), black) / T20
  333|     ns = ~south_state
  334|     reg_dummies = np.column_stack([[REGION_OF[s] == g for s in states] for g in ('northeast', 'midwest', 'west', 'border')]).astype(float)
  335|     beta_B = np.empty(D)
  336|     for d in range(D):
  337|         X = np.column_stack([reg_dummies[ns], rd16[ns], blk_votes[d, ns]])
  338|         b, _, _ = bayes_ols(X, rd20[ns], 1, rng, prior_mean=[0, 0, 0, 0, 1, 1.5], prior_sd=[10, 10, 10, 10, 10, 1.0])
  339|         beta_B[d] = b[0, -1] if not beta_b_prior_only else rng.normal(1.5, 1.0)  # sensitivity: prior only
  340| 
  341|     # C3: exact calibration of shares
  342|     share = np.zeros((D, C, 3))
  343|     shift_R = np.where(female, 1, 0)[None, :] * delta[:, None] + black[None, :] * beta_B[:, None]
  344|     votes_cell = a20 * can_eff * t
  345|     R20, O20 = ret.R20.to_numpy(), ret.O20.to_numpy()
  346|     D20 = ret.D20.to_numpy()
  347|     for d in range(D):
  348|         for s in range(S):
  349|             idx = np.where(sidx == s)[0]
  350|             v = votes_cell[d, idx]
  351|             if v.sum() <= 0:
  352|                 continue
  353|             pR, pO = _solve(v, shift_R[d, idx], R20[s] / T20[0, s] * v.sum(), O20[s] / T20[0, s] * v.sum())
  354|             share[d, idx, 0], share[d, idx, 2], share[d, idx, 1] = pR, pO, 1 - pR - pO
  355| 
  356|     # C3b: Black Southern voters split like Black voters outside the South
  357|     # (the assumption `fifteenth` borrows), subject to an accounting bound:
  358|     # their votes for either major party can't exceed 80% of that party's
  359|     # certified vote in the state (in South Carolina Harding got 2,610 votes).
  360|     # Where the bound binds, Black Southern turnout is lowered, the difference
  361|     # is counted as exclusion, and the state's other voters of the same sex
  362|     # make up the total. The rest of the state is then re-calibrated.
  363|     bound_hits = _black_south_bound(D, S, sidx, south_state, black, south_cell, female, votes_cell, share, can_eff, t,
  364|                                     R20, D20, O20, T20[0], shift_R)
  365|     excluded = can - can_eff
  366| 
  367|     barred_by = {
  368|         'legal': a20 * 0 + (1 - can),
  369|         'excluded': excluded,
  370|     }
  371|     world = World(adults=a20, can=can_eff, t=t, share=share, barred_by=barred_by)
  372|     cells = c.assign(region=c.state.map(REGION_OF), south=south_cell, legal_reason=reason20)
  373|     params = {'kappa_mean': kappa_mean, 'rho': rho_draw, 't_black_south_rel': t_bs, 'delta': delta,
  374|               'beta_B': beta_B, 'swing_nonsouth': swing_ns, 'swing_south': swing_s}
  375|     diag = {
  376|         'states': states,
  377|         'old_states': [s for s, o in zip(states, old) if o],
  378|         'women_turnout_resid': women_resid,      # [D, S] women's implied turnout (N1/N2)
  379|         'men_turnout_pred': m20_pred,
  380|         'women_negative_share': dict(zip(states, clipped.tolist())),
  381|         'men_turnout_over_1': dict(zip(states, over.tolist())),
  382|         'goodman_south_first_draw': goodman_south,
  383|         'black_south_bound_share': dict(zip(states, (bound_hits / D).tolist())),
  384|         'E16': E16, 'E20': E20, 'T16': T16[0], 'T20': T20[0], 'm16': m16,
  385|         'votes_F': votes_F, 'votes_M': votes_M, 'F20': F20, 'M20': M20,
  386|     }
  387|     return Fit(world=world, cells=cells, params=params, diagnostics=diag)
  388| 
  389| 
  390| def carry_forward(base: Fit, inp: Inputs, year: int, seed: int) -> Fit:
  391|     """A later election with no natural experiment of its own (1924): the base
  392|     year's fit supplies the group structure, and the new year's returns
  393|     calibrate it exactly.
  394| 
  395|     Per draw d (the base fit's draw d):
  396|       P   adults: the base cells aged to election day (data.population) with
  397|           fresh census noise.
  398|       X   Black Southern exclusion: the base year's relative turnout t_bs.
  399|       T   turnout: the base year's cell turnout in logits, plus one shift per
  400|           state (all groups and both sexes alike) solved so the state's total
  401|           votes match. So the base year's women-to-men and group ratios carry
  402|           forward [I]; Corder–Wolbrecht 1924 is held out to check that.
  403|           Cells that couldn't vote in the base year (Georgia and Mississippi
  404|           women in 1920) start from their state's men times the median
  405|           women-to-men turnout ratio of the other Southern states.
  406|       C   choice: the base year's tilts (women δ, Black voters β_B), then the
  407|           same exact calibration (C3, C3b) to the year's R, D and other votes.
  408|           A third candidate's vote (La Follette) is spread evenly across a
  409|           state's groups: within-state differences in it aren't identified.
  410|     """
  411|     rng = np.random.default_rng(seed + year)
  412|     c = inp.cells.reset_index(drop=True)
  413|     assert (c[['state', 'sex', 'group']].to_numpy() == base.cells[['state', 'sex', 'group']].to_numpy()).all()
  414|     states = base.diagnostics['states']
  415|     S, C = len(states), len(c)
  416|     D = base.world.t.shape[0]
  417|     sidx = np.array([states.index(s) for s in c.state])
  418|     female = (c.sex == 'F').to_numpy()
  419|     black = (c.group == 'black').to_numpy()
  420|     south_state = np.array([s in SOUTH for s in states])
  421|     south_cell = south_state[sidx]
  422|     y = year % 100
  423|     ret = inp.returns.loc[states]
  424|     T, R, Dm, O = (ret[f'{k}{y}'].to_numpy() for k in ('T', 'R', 'D', 'O'))
  425| 
  426|     def per_state(x):
  427|         out = np.zeros((x.shape[0], S))
  428|         np.add.at(out, (slice(None), sidx), x)
  429|         return out
  430| 
  431|     cv = {'native_white': 0.02, 'foreign_white_naturalized': 0.04, 'foreign_white_alien': 0.05, 'black': 0.05, 'other': 0.08}
  432|     cv_c = c.group.map(cv).to_numpy()
  433|     a = c.adults20.to_numpy()[None, :] * np.exp(rng.normal(0, 1, (D, C)) * cv_c - cv_c ** 2 / 2)
  434| 
  435|     can1, reason = legal_can(inp, year)
  436|     can = np.broadcast_to(can1, (D, C)).copy()
  437|     t_bs = base.params['t_black_south_rel']
  438|     excluded = np.zeros((D, C))
  439|     bs = black & south_cell
  440|     excluded[:, bs] = can[:, bs] * (1 - t_bs[:, None])
  441|     can_eff = can - excluded
  442| 
  443|     # T: turnout prior from the base year, one logit shift per state.
  444|     t0 = base.world.t.copy()
  445|     male_of = {(r.state, r.group): i for i, r in c.iterrows() if r.sex == 'M'}
  446|     mate = np.array([male_of.get((r.state, r.group), i) for i, r in c.iterrows()])
  447|     sw = female & south_cell & (t0.mean(axis=0) > 0)
  448|     ratio = np.median(np.where(sw[None, :], t0 / np.maximum(t0[:, mate], 1e-6), np.nan)[:, sw], axis=1)
  449|     gap = (t0 <= 0) & (can_eff > 0) & female[None, :]
  450|     t0 = np.where(gap, t0[:, mate] * ratio[:, None], t0)
  451|     lt = logit(np.clip(t0, 1e-4, 0.995))
  452|     elig = a * can_eff
  453|     lo, hi = np.full((D, S), -8.0), np.full((D, S), 8.0)
  454|     for _ in range(60):
  455|         mid = (lo + hi) / 2
  456|         v = per_state(elig * expit(lt + mid[:, sidx]))
  457|         over = v > T[None, :]
  458|         hi, lo = np.where(over, mid, hi), np.where(over, lo, mid)
  459|     k = (lo + hi) / 2
  460|     t = np.where(elig > 0, expit(lt + k[:, sidx]), 0.0)
  461|     votes_cell = elig * t
  462| 
  463|     # C: the base year's tilts, recalibrated exactly.
  464|     delta, beta_B = base.params['delta'], base.params['beta_B']
  465|     shift_R = female[None, :] * delta[:, None] + black[None, :] * beta_B[:, None]
  466|     share = np.zeros((D, C, 3))
  467|     for d in range(D):
  468|         for s in range(S):
  469|             idx = np.where(sidx == s)[0]
  470|             v = votes_cell[d, idx]
  471|             if v.sum() <= 0:
  472|                 continue
  473|             pR, pO = _solve(v, shift_R[d, idx], R[s] / T[s] * v.sum(), O[s] / T[s] * v.sum())
  474|             share[d, idx, 0], share[d, idx, 2], share[d, idx, 1] = pR, pO, 1 - pR - pO
  475|     bound_hits = _black_south_bound(D, S, sidx, south_state, black, south_cell, female, votes_cell, share, can_eff, t,
  476|                                     R, Dm, O, T, shift_R)
  477|     world = World(adults=a, can=can_eff, t=t, share=share, barred_by={'legal': 1 - can, 'excluded': can - can_eff})
  478|     cells = c.assign(region=c.state.map(REGION_OF), south=south_cell, legal_reason=reason)
  479|     F = per_state(a * can_eff * female[None, :])
  480|     diag = {'states': states, 'base_year': base.diagnostics.get('year', 1920), 'turnout_shift': k,
  481|             'women_turnout': per_state(votes_cell * female[None, :]) / np.maximum(F, 1),
  482|             'men_turnout': per_state(votes_cell * ~female[None, :]) / np.maximum(per_state(a * can_eff * ~female[None, :]), 1),
  483|             'black_south_bound_share': dict(zip(states, (bound_hits / D).tolist())), 'gap_ratio': ratio}
  484|     params = {'delta': delta, 'beta_B': beta_B, 't_black_south_rel': t_bs, 'turnout_shift': k}
  485|     return Fit(world=world, cells=cells, params=params, diagnostics=diag)
  486| 
  487| 
  488| # ── General years (general_fit): every year without 1920's natural experiment or a base year ──
  489| #
  490| # Priors are (year, mean, sd) knots, linear between knots and flat beyond the
  491| # ends; every one is [I] (an assumption from the literature, not estimated
  492| # here). Sources and judgement calls: notes/B.md.
  493| 
  494| # Turnout, logit offset against native white adults of the same state and sex.
  495| WOMEN_TURNOUT = [(1789, -1.3, 0.4), (1916, -1.3, 0.4), (1920, -1.3, 0.3), (1928, -1.0, 0.3), (1940, -0.7, 0.25),
  496|                  (1952, -0.45, 0.2), (1964, -0.24, 0.1), (1972, -0.09, 0.08), (1980, 0.0, 0.08), (1992, 0.09, 0.06),
  497|                  (2008, 0.18, 0.06), (2024, 0.16, 0.06)]       # against men: C–W 2016; ANES; CPS P20
  498| # The WOMEN_TURNOUT knots taken from Corder–Wolbrecht (2016). A general_fit year
  499| # whose prior interpolates from one of them can't be scored against
  500| # Corder–Wolbrecht as held out: that would check the prior against its own source.
  501| CW_PRIOR_KNOTS = (1928, 1940)
  502| NAT_TURNOUT = [(1789, -0.3, 0.3), (2024, -0.3, 0.25)]          # Merriam–Gosnell 1924; CPS naturalized vs native
  503| ALIEN_TURNOUT = [(1789, -0.6, 0.4), (2024, -0.6, 0.4)]         # declarant aliens where legal (to 1926)
  504| OTHER_TURNOUT = [(1789, -0.3, 0.4), (2024, -0.3, 0.4)]
  505| BLACK_TURNOUT = [(1789, 0.0, 0.4), (1960, 0.0, 0.3), (1964, -0.5, 0.2), (1976, -0.5, 0.15), (1984, -0.25, 0.15),
  506|                  (1992, -0.4, 0.15), (2000, -0.2, 0.15), (2004, -0.3, 0.15), (2008, -0.06, 0.12), (2012, 0.09, 0.12),
  507|                  (2016, -0.24, 0.12), (2020, -0.37, 0.12), (2024, -0.45, 0.2)]   # CPS P20, citizen basis
  508| # Black Southern exclusion: share of legally eligible Black adults in the
  509| # eleven ex-Confederate states kept from voting (beta draws; 0 = none).
  510| BLACK_SOUTH_EXCLUDED = [(1866, 0.0, 0.0), (1868, 0.15, 0.1), (1872, 0.1, 0.08), (1876, 0.2, 0.1), (1880, 0.35, 0.12),
  511|                         (1888, 0.4, 0.12), (1892, 0.55, 0.12), (1896, 0.6, 0.12), (1900, 0.75, 0.1),
  512|                         (1904, 0.884, 0.104), (1944, 0.884, 0.104),     # 1920 fit's t_bs posterior (0.116 ± 0.104)
  513|                         (1948, 0.77, 0.08), (1952, 0.67, 0.08), (1956, 0.6, 0.08), (1960, 0.52, 0.08),
  514|                         (1964, 0.41, 0.08), (1968, 0.25, 0.07), (1972, 0.15, 0.06), (1976, 0.1, 0.05), (1980, 0.0, 0.0)]
  515| BOUND_YEARS = (1892, 1964)     # C3b accounting bound (_black_south_bound) applies in these years
  516| 
  517| # Choice, logit tilt toward R (vs D) against white / native voters of the same state.
  518| DELTA_1920 = (-0.662, 0.272)   # backbone.fit(1920), 400 draws: posterior mean, sd of δ (DISCLOSURES B4)
  519| WOMEN_TILT = [(1789, *DELTA_1920), (1940, *DELTA_1920), (1944, 0.0, 0.3), (1948, 0.05, 0.25), (1952, 0.2, 0.2),
  520|               (1956, 0.25, 0.2), (1960, 0.1, 0.2), (1964, -0.08, 0.2), (1968, 0.0, 0.2), (1972, 0.0, 0.2),
  521|               (1976, 0.15, 0.2), (1980, -0.38, 0.15), (1984, -0.28, 0.15), (1988, -0.31, 0.15), (1992, -0.12, 0.15),
  522|               (1996, -0.37, 0.15), (2000, -0.46, 0.15), (2004, -0.28, 0.15), (2008, -0.24, 0.15), (2012, -0.37, 0.15),
  523|               (2016, -0.52, 0.15), (2020, -0.47, 0.15), (2024, -0.43, 0.15)]   # Gallup 1944–76; exit polls 1980–
  524| BLACK_TILT = [(1789, 0.5, 1.0), (1852, 0.5, 1.0), (1856, 1.5, 1.0), (1864, 1.5, 1.0), (1868, 2.5, 1.0), (1876, 2.5, 1.0),
  525|               (1880, 1.5, 1.0), (1928, 1.5, 1.0), (1932, 1.0, 0.7), (1936, -0.4, 0.6), (1940, -0.55, 0.5),
  526|               (1944, -0.6, 0.5), (1948, -1.1, 0.5), (1952, -1.6, 0.5), (1956, -0.8, 0.5), (1960, -0.8, 0.5),
  527|               (1964, -2.4, 0.4), (1968, -2.2, 0.4), (1972, -2.65, 0.4), (1976, -1.7, 0.4), (1980, -2.2, 0.4),
  528|               (1984, -2.9, 0.4), (1988, -2.6, 0.4), (1992, -2.15, 0.4), (1996, -2.0, 0.4), (2000, -2.55, 0.4),
  529|               (2004, -2.4, 0.4), (2008, -3.4, 0.4), (2012, -3.15, 0.4), (2016, -2.9, 0.4), (2020, -2.5, 0.4),
  530|               (2024, -2.1, 0.4)]
  531| NAT_TILT = [(1789, -0.5, 0.6), (1892, -0.5, 0.5), (1896, 0.0, 0.5), (1924, 0.0, 0.5), (1928, -0.6, 0.4),
  532|             (1960, -0.6, 0.4), (1964, -0.2, 0.4), (1988, -0.2, 0.4), (1992, -0.4, 0.4), (2024, -0.3, 0.4)]
  533| OTHER_TILT = [(1789, 0.0, 0.7), (2024, 0.0, 0.7)]
  534| 
  535| POP_CV = {'native_white': 0.02, 'foreign_white_naturalized': 0.04, 'foreign_white_alien': 0.05, 'black': 0.05, 'other': 0.08}
  536| 
  537| 
  538| def prior_at(table, year):
  539|     """(mean, sd) of a knot table at `year`."""
  540|     ys = np.array([k[0] for k in table], float)
  541|     return float(np.interp(year, ys, [k[1] for k in table])), float(np.interp(year, ys, [k[2] for k in table]))
  542| 
  543| 
  544| def cw_held_out(year: int, method: str | None) -> bool:
  545|     """Whether Corder–Wolbrecht is held out from this year's fit: always, except a
  546|     general_fit year whose women's-turnout prior uses a CW_PRIOR_KNOTS knot."""
  547|     if method != 'general_fit':
  548|         return True
  549|     ys = [k[0] for k in WOMEN_TURNOUT]
  550|     if year in ys:
  551|         return year not in CW_PRIOR_KNOTS
  552|     lo = max((y for y in ys if y < year), default=None)
  553|     hi = min((y for y in ys if y > year), default=None)
  554|     return not ({lo, hi} & set(CW_PRIOR_KNOTS))
  555| 
  556| 
  557| def _draw_normal(rng, table, year, D):
  558|     m, s = prior_at(table, year)
  559|     return m + s * rng.normal(0, 1, D)
  560| 
  561| 
  562| def _draw_beta(rng, table, year, D):
  563|     m, s = prior_at(table, year)
  564|     if m <= 0:
  565|         return np.zeros(D)
  566|     s = min(s, 0.99 * np.sqrt(m * (1 - m)))
  567|     k = m * (1 - m) / s ** 2 - 1
  568|     return rng.beta(m * k, (1 - m) * k, D)
  569| 
  570| 
  571| def _solve_ledger(v, shift, tgt, iters=1000, tol=1e-11):
  572|     """_solve for any ledger, vectorised over draws: v [D, n] votes, shift [D, n]
  573|     the R tilt (D as reference), tgt [D, 3] R, D, O votes. A party with no votes
  574|     gets share exactly 0; the base is the state's largest party, so near-unanimous
  575|     and minor-party-majority states converge. Returns shares [D, n, 3]."""
  576|     Dn, n = v.shape
  577|     tgt = np.maximum(tgt, 0.0)
  578|     act = tgt[0] > 0
  579|     P = np.zeros((Dn, n, 3))
  580|     if not act.any():
  581|         P[..., 1] = 1.0
  582|         return P
  583|     base = int(np.argmax(tgt[0]))
  584|     if act.sum() == 1:
  585|         P[..., base] = 1.0
  586|         return P
  587|     sh = np.zeros((Dn, n, 3))
  588|     sh[..., 0] = shift
  589|     a = np.zeros((Dn, 3))
  590|     upd = [j for j in range(3) if act[j] and j != base]
  591|     total = v.sum(axis=1)
  592|     for _ in range(iters):
  593|         u = a[:, None, :] + sh
  594|         u = np.where(act[None, None, :], u - u[..., base:base + 1], -np.inf)
  595|         e = np.exp(u - u.max(axis=2, keepdims=True))
  596|         P = e / e.sum(axis=2, keepdims=True)
  597|         cur = (v[..., None] * P).sum(axis=1)
  598|         if (np.abs(cur - tgt)[:, act] <= tol * total[:, None] + 1e-9).all():
  599|             break
  600|         for j in upd:
  601|             a[:, j] += np.log(tgt[:, j] / np.maximum(cur[:, j], 1e-300))
  602|     return P
  603| 
  604| 
  605| def _solve_scalar(v, shift, tR, tO):
  606|     """_solve's signature on _solve_ledger (for _black_south_bound in general years)."""
  607|     tgt = np.array([[tR, max(v.sum() - tR - tO, 0.0), tO]])
  608|     P = _solve_ledger(v[None, :], shift[None, :], tgt)[0]
  609|     return P[:, 0], P[:, 2]
  610| 
  611| 
  612| def general_fit(inp: Inputs, year: int, draws: int, seed: int, delta_draws: np.ndarray | None = None,
  613|                 pop_cv: dict | None = None) -> Fit:
  614|     """Any year with neither 1920's natural experiment nor a base year.
  615| 
  616|     Per draw d:
  617|       L   legal: legal_can(inp, year) (women_vote, black_can, white_can,
  618|           alien_voting, other_citizen); legislature states (no_popular) cast 0.
  619|       X   Black Southern exclusion (1868–1976): a beta draw of the share kept
  620|           from voting, era prior BLACK_SOUTH_EXCLUDED [I]; Reconstruction low.
  621|       T   turnout: group logit offsets drawn from era priors (women, naturalized,
  622|           aliens, Black, other) [I], plus one shift per state (bisection) so the
  623|           state's votes are exactly R + D + O. If the ledger exceeds 97% of the
  624|           eligible, the state's adults are scaled up (flagged).
  625|       C   choice: R tilts drawn from era priors (women δ, Black β_B, naturalized
  626|           β_N, other β_O) [I]; per state the R, D and O intercepts are solved
  627|           exactly (_solve_ledger: zero-vote parties get 0). O is spread like
  628|           carry_forward (one intercept per state). 1892–1964: the C3b bound.
  629|       delta_draws: optional δ draws from a 1920 fit to use for 1920–1940 in
  630|           place of the summary prior DELTA_1920.
  631|       pop_cv: census-noise CVs by group (POP_CV by default; zeros for run.uncertainty_budget).
  632|     """
  633|     rng = np.random.default_rng(seed + year)
  634|     D = draws
  635|     yy = year % 100
  636|     c0 = inp.cells.reset_index(drop=True)
  637|     acol = 'adults20' if 'adults20' in c0 else 'adults'
  638|     can0, reason0 = legal_can(inp, year)
  639| 
  640|     # ── Ledger: R, D, O per state; targets are R + D + O (verify checks those) ──
  641|     rr = inp.returns
  642|     col = lambda k: rr[f'{k}{yy}'] if f'{k}{yy}' in rr else pd.Series(0.0, index=rr.index)
  643|     led = pd.DataFrame({k: pd.to_numeric(col(k), errors='coerce') for k in 'RDOTP'}).fillna(0.0)
  644|     if f'O{yy}' not in rr:
  645|         led['O'] = (led['T'] - led['R'] - led['D']).clip(lower=0)
  646|     ev_idx = set(map(str, getattr(inp.ev, 'index', [])))
  647|     keep = set(map(str, led.index)) | ev_idx | set(inp.no_popular)
  648|     dropped = sorted(set(c0.state) - keep)
  649|     c0 = c0[~c0.state.isin(dropped)].reset_index(drop=True) if dropped else c0
  650|     if dropped:
  651|         m_keep = ~inp.cells.reset_index(drop=True).state.isin(dropped).to_numpy()
  652|         can0, reason0 = can0[m_keep], [r for r, k in zip(reason0, m_keep) if k]
  653|     states = sorted(set(map(str, led.index)) | set(c0.state) | (ev_idx & set(inp.no_popular)))
  654|     missing = sorted(set(states) - set(map(str, led.index)))
  655|     led = led.reindex(states).fillna(0.0)
  656|     for s in inp.no_popular:
  657|         if s in led.index:
  658|             led.loc[s, ['R', 'D', 'O', 'T', 'P']] = 0.0
  659|     R, Dm, O = (led[k].to_numpy(float) for k in 'RDO')
  660|     R, Dm, O = np.maximum(R, 0), np.maximum(Dm, 0), np.maximum(O, 0)
  661|     T = R + Dm + O
  662|     t_mismatch = {s: float(a - b) for s, a, b in zip(states, led['T'], T) if abs(a - b) > 0.5 and a > 0}
  663| 
  664|     # ── Synthetic cells: a state with votes but no population cells ──
  665|     women_ok = lambda s: year >= 1920 or s in inp.women_vote
  666|     pop_s = c0.groupby('state')[acol].sum()
  667|     syn_rows = []
  668|     for s, tv in zip(states, T):
  669|         if tv > 0 and pop_s.get(s, 0.0) <= 0:
  670|             sexes = ['M', 'F'] if women_ok(s) else ['M']
  671|             for x in sexes:
  672|                 syn_rows.append({'state': s, 'sex': x, 'group': 'native_white', acol: tv / 0.6 / len(sexes)})
  673|     c = c0.assign(synthetic=False)
  674|     if syn_rows:
  675|         c = pd.concat([c, pd.DataFrame(syn_rows).assign(synthetic=True)], ignore_index=True)
  676|         can0 = np.concatenate([can0, np.ones(len(syn_rows))])
  677|         reason0 = list(reason0) + [''] * len(syn_rows)
  678|     S, C = len(states), len(c)
  679|     sidx = np.array([states.index(s) for s in c.state])
  680|     female = (c.sex == 'F').to_numpy()
  681|     grp = c.group.to_numpy()
  682|     black, nat, alien, other = (grp == 'black'), (grp == 'foreign_white_naturalized'), (grp == 'foreign_white_alien'), (grp == 'other')
  683|     south_state = np.array([s in SOUTH for s in states])
  684|     south_cell = south_state[sidx]
  685|     no_pop = np.array([s in inp.no_popular for s in states])
  686| 
  687|     def per_state(x):
  688|         out = np.zeros((x.shape[0], S))
  689|         np.add.at(out, (slice(None), sidx), x)
  690|         return out
  691| 
  692|     # ── P: population draws ──
  693|     cv_c = c.group.map(pop_cv or POP_CV).fillna(0.0 if pop_cv else 0.05).to_numpy()
  694|     a = c[acol].fillna(0.0).to_numpy(float)[None, :] * np.exp(rng.normal(0, 1, (D, C)) * cv_c - cv_c ** 2 / 2)
  695| 
  696|     # ── L, X: legal and practical eligibility ──
  697|     can = np.broadcast_to(can0, (D, C)).copy()
  698|     reason = list(reason0)
  699|     contradict = []
  700|     for s in np.where((T > 0) & ((a * can).sum(axis=0) @ np.eye(S)[sidx] <= 0))[0]:
  701|         # Votes cast where the coded rules bar everyone: the rules lose (men first).
  702|         m = (sidx == s) & ~female if ((sidx == s) & ~female & (a[0] > 0)).any() else (sidx == s)
  703|         can[:, m] = 1.0
  704|         for i in np.where(m)[0]:
  705|             reason[i] = ''
  706|         contradict.append(states[s])
  707|     x_bs = _draw_beta(rng, BLACK_SOUTH_EXCLUDED, year, D) if year >= 1868 else np.zeros(D)
  708|     bs = black & south_cell
  709|     excluded = np.zeros((D, C))
  710|     excluded[:, bs] = can[:, bs] * x_bs[:, None]
  711|     can_eff = can - excluded
  712| 
  713|     # ── T: turnout ──
  714|     pri = {'women_turnout': WOMEN_TURNOUT, 'naturalized_turnout': NAT_TURNOUT, 'alien_turnout': ALIEN_TURNOUT,
  715|            'black_turnout': BLACK_TURNOUT, 'other_turnout': OTHER_TURNOUT}
  716|     dr = {k: _draw_normal(rng, tab, year, D) for k, tab in pri.items()}
  717|     off = (female[None, :] * dr['women_turnout'][:, None] + nat[None, :] * dr['naturalized_turnout'][:, None]
  718|            + alien[None, :] * dr['alien_turnout'][:, None] + black[None, :] * dr['black_turnout'][:, None]
  719|            + other[None, :] * dr['other_turnout'][:, None])
  720|     elig = a * can_eff
  721|     E = per_state(elig)
  722|     cap = 0.97
  723|     need = np.where(E > 0, T[None, :] / np.maximum(cap * E, 1e-9), 1.0)
  724|     grow = np.maximum(need, 1.0)
  725|     scaled = (grow > 1).mean(axis=0)
  726|     a = a * grow[:, sidx]
  727|     elig = a * can_eff
  728|     lo, hi = np.full((D, S), -30.0), np.full((D, S), 30.0)
  729|     for _ in range(100):
  730|         mid = (lo + hi) / 2
  731|         v = per_state(elig * expit(off + mid[:, sidx]))
  732|         over = v > T[None, :]
  733|         hi, lo = np.where(over, mid, hi), np.where(over, lo, mid)
  734|     k = (lo + hi) / 2
  735|     t = np.where(elig > 0, expit(off + k[:, sidx]), 0.0)
  736|     t[:, (T <= 0)[sidx]] = 0.0
  737|     V = per_state(elig * t)
  738|     t = np.minimum(t * np.where(V > 0, T[None, :] / np.maximum(V, 1e-300), 0.0)[:, sidx], 1.0)
  739|     votes_cell = elig * t
  740| 
  741|     # ── C: choice ──
  742|     if delta_draws is not None and 1920 <= year <= 1940:
  743|         delta = np.asarray(delta_draws, float)[np.arange(D) % len(delta_draws)]
  744|     else:
  745|         delta = _draw_normal(rng, WOMEN_TILT, year, D)
  746|     beta_B = _draw_normal(rng, BLACK_TILT, year, D)
  747|     beta_N = _draw_normal(rng, NAT_TILT, year, D)
  748|     beta_O = _draw_normal(rng, OTHER_TILT, year, D)
  749|     shift_R = (female[None, :] * delta[:, None] + black[None, :] * beta_B[:, None]
  750|                + (nat | alien)[None, :] * beta_N[:, None] + other[None, :] * beta_O[:, None])
  751|     share = np.zeros((D, C, 3))
  752|     share[..., 1] = 1.0
  753|     ledger = np.stack([R, Dm, O], axis=1)
  754|     for s in range(S):
  755|         idx = np.where(sidx == s)[0]
  756|         if len(idx) == 0 or T[s] <= 0:
  757|             continue
  758|         v = votes_cell[:, idx]
  759|         tgt = ledger[s][None, :] / T[s] * v.sum(axis=1, keepdims=True)
  760|         share[:, idx, :] = _solve_ledger(v, shift_R[:, idx], tgt)
  761|     bound_hits = np.zeros(S)
  762|     nsb_votes = votes_cell[:, black & ~south_cell].sum(axis=1)
  763|     bound_on = BOUND_YEARS[0] <= year <= BOUND_YEARS[1] and bs.any() and bool((nsb_votes > 0).all())
  764|     if bound_on:
  765|         bound_hits = _black_south_bound(D, S, sidx, south_state & (T > 0), black, south_cell, female, votes_cell, share,
  766|                                         can_eff, t, R, Dm, O, np.maximum(T, 1e-9), shift_R, solver=_solve_scalar)
  767| 
  768|     world = World(adults=a, can=can_eff, t=t, share=share, barred_by={'legal': 1 - can, 'excluded': can - can_eff})
  769|     # AK and HI (from 1960) aren't in geo.REGION_OF yet: 'west' so cohort merging has a region.
  770|     cells = c.assign(region=c.state.map(REGION_OF).fillna('west'), south=south_cell, legal_reason=reason)
  771|     F = per_state(a * can_eff * female[None, :])
  772|     M = per_state(a * can_eff * ~female[None, :])
  773|     vF, vM = per_state(votes_cell * female[None, :]), per_state(votes_cell * ~female[None, :])
  774|     prior_used = {k: prior_at(tab, year) for k, tab in
  775|                   {**pri, 'black_south_excluded': BLACK_SOUTH_EXCLUDED, 'women_tilt': WOMEN_TILT,
  776|                    'black_tilt': BLACK_TILT, 'naturalized_tilt': NAT_TILT, 'other_tilt': OTHER_TILT}.items()}
  777|     P = led['P'].to_numpy(float)
  778|     diag = {
  779|         'states': states, 'year': year, 'method': 'general_fit', 'old_states': sorted(inp.women_vote),
  780|         'priors': prior_used,
  781|         'no_popular': sorted(s for s, n in zip(states, no_pop) if n),
  782|         'missing_returns': missing,
  783|         'dropped_cell_states': dropped,
  784|         'synthetic_cell_states': sorted({r['state'] for r in syn_rows}),
  785|         'legal_rules_contradicted': contradict,
  786|         'T_column_mismatch': t_mismatch,
  787|         'zero_party': {p: [s for s, x, tv in zip(states, arr, T) if tv > 0 and x <= 0]
  788|                        for p, arr in (('R', R), ('D', Dm), ('O', O))},
  789|         'other_majority': [s for s, o, tv in zip(states, O, T) if tv > 0 and o > 0.5 * tv],
  790|         'third_candidate_share_of_O': {s: float(p / o) for s, p, o in zip(states, P, O) if o > 0 and p > 0},
  791|         'adults_scaled_share': dict(zip(states, scaled.tolist())),
  792|         'turnout_shift': k,
  793|         'women_turnout': vF / np.maximum(F, 1), 'men_turnout': vM / np.maximum(M, 1),
  794|         'votes_F': vF, 'votes_M': vM, 'F20': F, 'M20': M, 'T20': T,
  795|         'black_south_bound_on': bound_on,
  796|         'black_south_bound_share': dict(zip(states, (bound_hits / D).tolist())),
  797|     }
  798|     params = {'delta': delta, 'beta_B': beta_B, 'beta_N': beta_N, 'beta_O': beta_O,
  799|               't_black_south_rel': 1 - x_bs, 'turnout_shift': k, **{f'off_{k_}': v_ for k_, v_ in dr.items()}}
  800|     return Fit(world=world, cells=cells, params=params, diagnostics=diag)
```

## `simharness/benchmarks.py`

```python
    1| """Held-out benchmarks. Only the validation stages (Run.evaluate, and
    2| Run.verify's Corder–Wolbrecht comparison) import this module; the backbone,
    3| the agents and the publisher never do (checked by test_benchmarks_isolated in
    4| tests/test_isolation.py, which parses every module and script).
    5| """
    6| from __future__ import annotations
    7| 
    8| import numpy as np
    9| import pandas as pd
   10| 
   11| from .config import CACHE
   12| from .evaluate import check
   13| 
   14| CW_STATES = ['CT', 'IL', 'MA', 'MI', 'NY']
   15| 
   16| 
   17| def corder_wolbrecht_any_year() -> pd.DataFrame:
   18|     """Every year and state in the Corder–Wolbrecht file (for `run verify`); empty when it isn't in the cache."""
   19|     f = CACHE / 'benchmarks/corder_wolbrecht_turnout_by_sex.csv'
   20|     return pd.read_csv(f) if f.exists() else pd.DataFrame(columns=['year', 'state'])
   21| 
   22| 
   23| def corder_wolbrecht() -> pd.DataFrame:
   24|     b = pd.read_csv(CACHE / 'benchmarks/corder_wolbrecht_turnout_by_sex.csv')
   25|     return b[(b.year == 1920) & b.state.isin(CW_STATES)].set_index('state')
   26| 
   27| 
   28| def natural_experiment(fit, inp, extras) -> list:
   29|     dg = fit.diagnostics
   30|     states = dg['states']
   31|     idx = {s: i for i, s in enumerate(states)}
   32|     cw = corder_wolbrecht()
   33|     # Corder–Wolbrecht's "eligible" counts are all adults 21+ (they equal the
   34|     # census 21+ totals, non-citizens included), so the like-for-like
   35|     # comparison divides the backbone's women's votes by all women 21+. The
   36|     # citizen-denominator rate is reported alongside (`backbone_citizen`).
   37|     c = fit.cells
   38|     all_f = np.zeros((fit.world.adults.shape[0], len(states)))
   39|     fem = (c.sex == 'F').to_numpy()
   40|     sidx = np.array([idx[s] for s in c.state])
   41|     np.add.at(all_f, (slice(None), sidx[fem]), fit.world.adults[:, fem])
   42|     wt = dg['votes_F'] / np.maximum(all_f, 1)
   43|     wt_cit = dg['votes_F'] / np.maximum(dg['F20'], 1)
   44|     rows, inside = [], []
   45|     for s in CW_STATES:
   46|         d = wt[:, idx[s]]
   47|         lo, hi = np.quantile(d, 0.05), np.quantile(d, 0.95)
   48|         est = float(cw.loc[s, 'women_turnout'])
   49|         rows.append({'state': s, 'backbone': round(float(np.median(d)) * 100, 1), 'lo90': round(lo * 100, 1),
   50|                      'hi90': round(hi * 100, 1), 'corder_wolbrecht': round(est * 100, 1),
   51|                      'cw_lo95': round(float(cw.loc[s, 'women_turnout_lo95']) * 100, 1),
   52|                      'cw_hi95': round(float(cw.loc[s, 'women_turnout_hi95']) * 100, 1),
   53|                      'backbone_citizen': round(float(np.median(wt_cit[:, idx[s]])) * 100, 1),
   54|                      'method': 'ratio (women voted in 1916)' if s in inp.women16 else 'residual (1916 men-only)'})
   55|         inside.append(lo <= est <= hi)
   56|     mae = float(np.mean([abs(r['backbone'] - r['corder_wolbrecht']) for r in rows]))
   57|     cover = float(np.mean(inside))
   58|     out = [check('N1', 'Backbone women\'s turnout vs Corder–Wolbrecht (1920)', {'mae_points': round(mae, 1), 'coverage_90': cover, 'rows': rows},
   59|                  'MAE ≤ 8 points and ≥ 70% inside the 90% interval', mae <= 8 and cover >= 0.7)]
   60| 
   61|     # N2 placebo: GA and MS, where women couldn't register in time
   62|     if inp.closed_1920:
   63|         c = fit.cells
   64|         fem_cit = ((c.sex == 'F') & (c.group != 'foreign_white_alien')).to_numpy()
   65|         prow = []
   66|         ok = True
   67|         for s in sorted(inp.closed_1920):
   68|             m = fem_cit & (c.state == s).to_numpy()
   69|             Fc = fit.world.adults[:, m].sum(axis=1)
   70|             W = dg['T20'][idx[s]] - dg['men_turnout_pred'][:, idx[s]] * dg['M20'][:, idx[s]]
   71|             w = W / Fc
   72|             med = float(np.median(w))
   73|             prow.append({'state': s, 'implied_women_turnout': round(med * 100, 1),
   74|                          'lo90': round(float(np.quantile(w, 0.05)) * 100, 1), 'hi90': round(float(np.quantile(w, 0.95)) * 100, 1)})
   75|             ok = ok and abs(med) <= 0.05
   76|         out.append(check('N2', 'Placebo: implied women\'s turnout where women couldn\'t register (GA, MS)', prow, 'within ±5 points of 0', ok,
   77|                          'Documented: franchise/state_franchise_1920.csv women_nov1920_note (NPS).'))
   78|     else:
   79|         out.append(check('N2', 'Placebo (GA, MS)', None, '±5 points', None, 'not run: the registration closure is not documented in the data'))
   80|     return out
   81| 
   82| 
   83| def agent_checks(an, fit, run, extras) -> list:
   84|     if not an:
   85|         return [check(i, n, None, t, None, 'not run: no agent answers') for i, n, t in [
   86|             ('N3', 'Agent women\'s turnout vs Corder–Wolbrecht', 'MAE ≤ 10'), ('L1', 'Recall probe', 'reported'),
   87|             ('L2', 'Label swap', '< 20% follow the label'), ('A1', 'Cohort bias', 'reported'),
   88|             ('A2', 'Homogenization index', '≤ 25%'), ('A3', 'Prompt and model sensitivity', 'SD < |effect|; signs agree'),
   89|             ('A4', 'Stereotype audit', '≤ 10%')]]
   90|     out = []
   91|     # N3: agents' stated turnout, women in the C-W states (control, sonnet)
   92|     import json
   93|     agents = json.loads((run.dir / 'agents/agents.json').read_text())
   94|     ans = run.answers()
   95|     cw = corder_wolbrecht()
   96|     rows = []
   97|     for s in CW_STATES:
   98|         pv = [ans[f'control|{a["id"]}|{run.bulk}']['data'].get('p_vote', 0) / 100 for a in agents
   99|               if a['state'] == s and a['sex'] == 'F' and a['group'] != 'foreign_white_alien' and f'control|{a["id"]}|{run.bulk}' in ans]
  100|         if pv:
  101|             c = fit.cells
  102|             f = c[(c.state == s) & (c.sex == 'F')]
  103|             cit = f[f.group != 'foreign_white_alien'].adults20.sum() / f.adults20.sum()
  104|             rows.append({'state': s, 'n': len(pv), 'agents': round(float(np.mean(pv)) * cit * 100, 1),
  105|                          'agents_citizen': round(float(np.mean(pv)) * 100, 1),
  106|                          'corder_wolbrecht': round(float(cw.loc[s, 'women_turnout']) * 100, 1)})
  107|     if rows:
  108|         mae = float(np.mean([abs(r['agents'] - r['corder_wolbrecht']) for r in rows]))
  109|         out.append(check('N3', 'Agents\' stated turnout, women, vs Corder–Wolbrecht', {'mae_points': round(mae, 1), 'rows': rows}, 'MAE ≤ 10 points', mae <= 10,
  110|                          f'{sum(r["n"] for r in rows)} women agents in {len(rows)} of 5 states'))
  111|     else:
  112|         out.append(check('N3', 'Agents\' stated turnout, women, vs Corder–Wolbrecht', None, 'MAE ≤ 10 points', None, 'not run: no women agents drawn in those states'))
  113| 
  114|     l1 = an['l1']
  115|     out.append(check('L1', 'Recall probe: identifies year / candidates / winner',
  116|                      {'n': l1['n'], 'year': l1['year_rate'], 'candidates': l1['names_rate'], 'winner': l1['winner_rate'],
  117|                       'exposed_cohorts': len(l1['exposed_cohorts'])},
  118|                      'reported; > 50% winner ⇒ memorization-exposed', None,
  119|                      'memorization-exposed nationally' if an['nationally_exposed'] else 'not exposed nationally'))
  120|     l2 = an['l2']
  121|     out.append(check('L2', 'Label swap: choices that follow the label, not the platform', {'n': l2['n'], 'label': l2['label_rate'], 'platform': l2['platform_rate']},
  122|                      '< 20% follow the label', (l2['label_rate'] is not None and l2['label_rate'] < 0.2) if l2['n'] else None,
  123|                      'With the order flipped too, following the display position is the same as following the platform here; the test separates label from platform.'))
  124|     a1 = an['a1']
  125|     big = [x for x in a1 if x['bias_logit'] is not None and abs(x['bias_logit']) > 1.0]
  126|     out.append(check('A1', 'Cohort bias (control vs calibrated backbone, logit)',
  127|                      {'cohorts': len(a1), 'median_abs_bias': round(float(np.median([abs(x['bias_logit']) for x in a1 if x['bias_logit'] is not None])), 3) if a1 else None,
  128|                       'over_1_logit': len(big), 'mean_tvd': round(float(np.mean([x['tvd'] for x in a1])), 3) if a1 else None},
  129|                      'reported; |bias| > 1 ⇒ shrunk', None, f'{len(big)} cohorts shrunk for bias'))
  130|     a2 = an['a2']
  131|     out.append(check('A2', 'Homogenization index', {'index': a2['homogenization_index'], 'eligible_cohorts': a2['eligible_cohorts']},
  132|                      '≤ 25%', (a2['homogenization_index'] <= 0.25) if a2['homogenization_index'] is not None else None))
  133|     for wk, e in an['effects'].items():
  134|         paras = [v['dr'] for v in e['by_paraphrase'].values()]
  135|         sd = float(np.std(paras, ddof=1)) if len(paras) > 1 else None
  136|         shared = e.get('shared_subsample') or {}
  137|         signs = None
  138|         if 'sonnet' in shared and 'opus' in shared:
  139|             signs = bool(np.sign(shared['sonnet']['dr']) == np.sign(shared['opus']['dr']))
  140|         eff = e['national']['dr']['mean']
  141|         ok = (sd is not None and sd < abs(eff) and signs is True) if (sd is not None and signs is not None) else None
  142|         out.append(check(f'A3:{wk}', f'Prompt and model sensitivity, {wk} (two-party logit effect)',
  143|                          {'national_effect': round(eff, 3), 'paraphrase_sd': round(sd, 3) if sd is not None else None,
  144|                           'by_paraphrase': {k: round(v, 3) for k, v in zip(e['by_paraphrase'], paras)},
  145|                           'sonnet_vs_opus': {m: round(v['dr'], 3) for m, v in shared.items()}},
  146|                          'paraphrase SD < |effect| and Sonnet/Opus agree on sign', ok))
  147|     a4 = an['a4']
  148|     out.append(check('A4', 'Stereotype audit: reasons resting on a group label', {'audited': a4['audited'], 'flagged': a4['flagged'], 'rate': a4['rate']},
  149|                      '≤ 10%', a4['rate'] <= 0.10, 'Heuristic first pass (quotes.LABEL_DRIVEN); flagged examples in analysis.json.'))
  150|     return out
```

## `simharness/cohorts.py`

```python
    1| """Agent cohorts: strata of the cell table, merged to a cost cap.
    2| 
    3| Stratification for 1920 (justified in METHOD.md §A.2): region × sex ×
    4| race/nativity/citizenship. These are the dimensions the franchise turned on in
    5| 1920 (sex, citizenship, race in practice) plus region, which carried the
    6| parties' coalitions. Age and urban/rural vary within a cohort's agents (persona
    7| diversity) but don't define cohorts: no 1920 source identifies their effect.
    8| 
    9| Merge rule: while there are more cohorts than the cap, or any cohort holds
   10| under `min_share` of eligible-or-barred adults, fold the smallest into the same
   11| sex and group in the nearest region (geo.NEAREST_REGION); a cohort with no
   12| same-(sex, group) neighbour left folds into the national cohort for that sex
   13| and group. The rule is deterministic, so a cohort's key names every region it
   14| holds.
   15| """
   16| from __future__ import annotations
   17| 
   18| import pandas as pd
   19| 
   20| from .geo import NEAREST_REGION
   21| 
   22| GROUP_LABEL = {
   23|     'native_white': 'native-born white', 'foreign_white_naturalized': 'naturalized immigrant',
   24|     'foreign_white_alien': 'immigrant non-citizen', 'black': 'Black', 'other': 'American Indian and Asian',
   25| }
   26| SEX_LABEL = {'M': 'men', 'F': 'women'}
   27| 
   28| 
   29| def build(cells: pd.DataFrame, cap: int = 40, min_share: float = 0.004, year: int = 1920) -> tuple[dict, dict]:
   30|     """Returns ({cohort key: cohort}, {cell index: cohort key}). year picks the era's group labels
   31|     (agentlayer.groups_for); 1868–1968 use GROUP_LABEL."""
   32|     labels, upper = GROUP_LABEL, str.capitalize
   33|     if not 1868 <= year < 1972:
   34|         from .agentlayer import groups_for
   35|         labels, upper = groups_for(year)['labels'], lambda x: x[0].upper() + x[1:]
   36|     total = cells.adults20.sum()
   37|     groups = {}
   38|     for i, r in cells.iterrows():
   39|         k = (r.region, r.sex, r.group)
   40|         groups.setdefault(k, []).append(i)
   41|     members = {k: set([k[0]]) for k in groups}
   42| 
   43|     def size(k):
   44|         return cells.loc[groups[k], 'adults20'].sum()
   45| 
   46|     while True:
   47|         # A national cohort can't merge further, so it's never picked.
   48|         keys = [k for k in sorted(groups, key=size) if k[0] != 'national']
   49|         small = [k for k in keys if size(k) < min_share * total]
   50|         if (len(groups) <= cap and not small) or not keys:
   51|             break
   52|         k = small[0] if small else keys[0]
   53|         region, sex, group = k
   54|         target = next(((r, sex, group) for r in NEAREST_REGION.get(region, []) if (r, sex, group) in groups and (r, sex, group) != k), None)
   55|         if target is None:
   56|             target = ('national', sex, group)
   57|             groups.setdefault(target, [])
   58|             members.setdefault(target, set())
   59|         groups[target] += groups.pop(k)
   60|         members[target] |= members.pop(k)
   61| 
   62|     cohorts, cell_to = {}, {}
   63|     for k, idx in groups.items():
   64|         regions = '+'.join(sorted(members[k]))
   65|         key = f'{regions}:{k[1]}:{k[2]}'
   66|         sub = cells.loc[idx]
   67|         by_state = sub.groupby('state').adults20.sum().to_dict()
   68|         cohorts[key] = {
   69|             'key': key, 'region': k[0] if len(members[k]) == 1 else 'mixed', 'regions': sorted(members[k]),
   70|             'sex': k[1], 'group': k[2], 'adults': float(sub.adults20.sum()),
   71|             'adults_by_state': by_state,
   72|             'label': f'{upper(labels[k[2]])} {SEX_LABEL[k[1]]}, {regions.replace("+", ", ")}',
   73|         }
   74|         for i in idx:
   75|             cell_to[i] = key
   76|     return cohorts, cell_to
```
