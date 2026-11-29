"""Approval of a held bundle: a person's, never a model's (agent.held, agent.approve, agent.reject).

Split from agent.py (AGENTS.md: no file over 1,000 lines); agent.py re-exports these names, so
`agent.approve, agent.reject, agent.held and agent.pending` keep working. Names from agent.py are read through the module at call time, so a
test that patches agent.PENDING is seen here too. agent.py imports this module last, after every
name it defines, so import agent (not this module) first.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from . import agent, intake, trace

# ── Approval of a held bundle: a person's, never a model's ──
#
# Nothing below is a tool. No agent's tool set holds approve or reject, their tier (approve) is in no
# agent's `allowed`, and no tool's do_ method reaches these functions: they run only from the CLI
# (python -m simharness.run held|approve|reject), which in production is a one-off ECS task started
# with the operator's AWS credentials (scripts/held.sh, docs/DEPLOY.md "Approving what the agent built").

TRACE_ID = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}')


def _held_path(trace_id: str) -> Path:
    if not TRACE_ID.fullmatch(trace_id or ''):
        raise SystemExit(f'{trace_id!r} is not a trace id (like 20261128T120000Z-0123abcd)')
    p = agent.PENDING / f'{trace_id}.json'
    if not p.exists():
        raise SystemExit(f'nothing held for {trace_id}')
    return p


def pending() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(agent.PENDING.glob('*.json'))] if agent.PENDING.exists() else []


def held() -> list[dict]:
    """What an approver reads: every held bundle, why it waits, what it would put live, and the review's findings."""
    out = []
    for h in pending():
        r = h.get('review') or {}
        out.append({'trace': h['trace'], 'year': h['year'], 'key': h['key'], 'text': h.get('text'), 'at': h.get('at'),
                    'reason': h.get('reason'), 'adds': h.get('adds'),
                    'checks_pass': bool((h.get('checks') or {}).get('ok')),
                    'failed_checks': [c['check'] for c in (h.get('checks') or {}).get('checks', []) if not c['ok']],
                    'review': {'status': r.get('status'), 'verdict': r.get('verdict'), 'summary': r.get('summary'),
                               'findings': r.get('findings') or [], 'why': r.get('why'), 'dollars': r.get('dollars')}})
    return out


def _note(trace_id: str, folder: Path | None, row: dict):
    tp = trace.path_of(trace_id, folder)
    if tp.exists():
        with open(tp, 'a') as f:
            f.write(json.dumps({'seq': None, **row, 'at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}) + '\n')


def approve(trace_id: str, force: bool = False, ops: agent.IntakeOps | None = None, folder: Path | None = None,
            by: str | None = None) -> dict:
    """Put a held bundle live, after the checks pass again against what is served now (force: even if not)."""
    ops = ops or agent.IntakeOps()
    p = _held_path(trace_id)
    h = json.loads(p.read_text())
    bundle, served = Path(h['bundle']), ops.served(h['year'])
    checks = agent.bundle_checks(json.loads(bundle.read_text()), json.loads(served.read_text()) if served.exists() else None, h['key'])
    if not checks['ok'] and not force:
        return {'approved': False, 'checks': checks['checks'], 'held_because': h.get('reason')}
    ops.serve(h['run'], bundle, h['year'])
    p.unlink()
    forced = force and not checks['ok']
    _note(trace_id, folder, {'type': 'approved', 'forced': forced, 'by': by})
    # A bundle the encoder held (reason 'encoder flagged' or 'encoder unavailable') is not screened again:
    # approving it is the review the hold asked for.
    return {'approved': True, 'forced': forced, 'year': h['year'], 'key': h['key'], 'run': h['run'],
            'held_because': h.get('reason')}


def reject(trace_id: str, why: str, ops: agent.IntakeOps | None = None, folder: Path | None = None, by: str | None = None) -> dict:
    """Drop a held bundle. Its what-if leaves the year's config unless it is already live, so no later
    bundle carries it; the spec stays in whatifs/, and the record moves to pending-publish/rejected/."""
    ops = ops or agent.IntakeOps()
    if not (why or '').strip():
        raise SystemExit('say why it is rejected (--why)')
    p = _held_path(trace_id)
    h = json.loads(p.read_text())
    served = ops.served(h['year'])
    live = h['key'] in ((json.loads(served.read_text()) if served.exists() else {}).get('runs') or {})
    removed = False
    if h.get('key') and not live and h.get('config') and Path(h['config']).exists():
        removed = intake._remove_from_config(Path(h['config']), h['key'])
    gone = agent.PENDING / 'rejected'
    gone.mkdir(parents=True, exist_ok=True)
    (gone / p.name).write_text(json.dumps(h | {'rejected': why[:400], 'by': by}, indent=1))
    p.unlink()
    _note(trace_id, folder, {'type': 'rejected', 'why': why[:400], 'by': by, 'unregistered': removed})
    return {'rejected': True, 'year': h['year'], 'key': h['key'], 'removed_from_config': removed}
