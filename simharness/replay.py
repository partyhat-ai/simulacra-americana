"""Replay: a trace's recorded tool results answered to a new model's choices (agent.Recorded, agent.replay).

Split from agent.py (AGENTS.md: no file over 1,000 lines); agent.py re-exports these names, so
`agent.replay and agent.Recorded` keep working. Names from agent.py are read through the module at call time, so a
test that patches agent.PENDING is seen here too. agent.py imports this module last, after every
name it defines, so import agent (not this module) first.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import agent, trace

# ── Replay: a trace's recorded tool results, a new model's choices ──

class Recorded:
    """Answers one agent's tool calls from a trace: the first unused call with the same name and
    arguments, else the first unused one with the same name; else it can't.

    The second case answers a call with a result its arguments didn't produce (a compile
    with a different note, research with other questions). It is warned about, listed in
    `other_args`, marked in the replay's trace, and makes `replay()`'s same_path False."""
    agent = 'research'
    tag: dict = {}

    def __init__(self, s: agent.Session, events: list[dict]):
        self.s, self.left = s, [e for e in events if e['type'] == 'tool' and e.get('agent', 'research') == self.agent]
        self.other_args: list[dict] = []

    def done(self, name: str, args: dict, decision: str):
        if name == 'finish' and decision != 'unrecorded':
            self.s.outcome = {'status': args.get('status'), 'why': args.get('why') or ''}

    def call(self, name: str, args: dict) -> dict:
        pick = next((e for e in self.left if e['name'] == name and trace.digest(e['args']) == trace.digest(args)), None)
        match = 'same-args'
        if pick is None:
            pick, match = next((e for e in self.left if e['name'] == name), None), 'other-args'
            if pick is not None:
                self.other_args.append({'name': name, 'args': args, 'recorded_args': pick['args']})
                print(f'replay: {name} called with arguments the recorded run never used; answering with the '
                      f'recorded result for {json.dumps(pick["args"], default=str)[:200]}', file=sys.stderr, flush=True)
        if pick is None:
            result, decision = {'error': f'{name} was not called in the recorded run, so a replay cannot answer it'}, 'unrecorded'
        else:
            self.left.remove(pick)
            result, decision = pick['result'], pick['decision']
        self.done(name, args, decision)
        self.s.trace.event('tool', **self.tag, name=name, args=args, tier=agent.TIER_OF.get(name), decision=decision, result=result,
                           result_hash=trace.digest(result), dollars=0, replay=match if pick else None)
        return {'decision': decision, **result}


def replay(trace_id: str, model: str | None = None, client=None, folder: Path | None = None) -> dict:
    events = trace.load(trace_id, folder)
    st = events[0]
    pol = agent.Policy(**{**st.get('policy', {}), 'model': model or st.get('model')})
    s = agent.start(st['text'], st['config'], None, pol, folder=folder, kind='replay', parent=trace_id)
    rc = s.cfg.research
    rec = Recorded(s, events)
    try:
        agent.loop(s, rec.call, client or agent._client(), pol.model, rc.compile_effort, max(8000, rc.pass_max_tokens))
    except SystemExit as e:
        s.outcome = s.outcome or {'status': 'stopped', 'why': str(e)}  # a ModelCallFailed has set `error` already
    s.trace.event('end', status=(s.outcome or {}).get('status'), why=(s.outcome or {}).get('why'), dollars=round(s.budget.spent, 4))
    s.progress.finish()
    new = trace.load(s.trace.id, folder)
    a, b = trace.tool_path(events), trace.tool_path(new)
    # tool_path marks an other-args answer, so its path already differs; the explicit check keeps same_path honest
    # even if that marking changes.
    return {'trace': s.trace.id, 'parent': trace_id, 'model': pol.model, 'same_path': a == b and not rec.other_args,
            'other_args': len(rec.other_args), 'other_args_calls': rec.other_args,
            'original': a, 'replay': b, 'original_outcome': trace.summary(events)['outcome'],
            'replay_outcome': (s.outcome or {}).get('status'), 'dollars': round(s.budget.spent, 4)}
