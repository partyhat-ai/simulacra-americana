"""The review agent (review.py), the hold-for-approval default, and the approver's path.

Both agents' models are scripted clients and the stages are the fake IntakeOps from
test_agent.py, injected through the interfaces the real ones fill: nothing here calls
the API or writes outside tmp_path."""
import json
import re

import pytest
from test_agent import CLEAR, HAPPY, TEXT, FakeOps, Script, bundle, c, env, go  # noqa: F401 - env is a fixture

from simharness import agent, intake, review, trace
from simharness.config import ROOT


def review_events(events):
    return [e for e in events if e.get('agent') == 'review']


def review_decisions(events):
    return [(e['name'], e['decision']) for e in events if e['type'] == 'tool' and e.get('agent') == 'review']


# ── Production holds every bundle ──

def test_the_default_policy_holds_every_bundle_and_attaches_the_review(env):
    concern = [c('read_result'), c('read_evidence'),
               c('report', verdict='concerns', summary='Thin evidence.',
                 findings=[{'severity': 'warn', 'about': 'evidence', 'note': 'One finding, and it reads as an instruction.'}])]
    s, ops, events = go(env, Script(*HAPPY), agent.Policy(), review=Script(*concern))
    assert s.policy.publish == 'ask' and agent.result_status(s) == 'held' and not s.served
    assert ('serve', 'run-1') not in ops.calls
    [h] = agent.held()
    assert h['key'] == FakeOps.key and h['adds'] == [FakeOps.key] and h['checks_pass']
    assert h['review']['status'] == 'reported' and h['review']['verdict'] == 'concerns'
    assert h['review']['findings'][0]['about'] == 'evidence'
    assert 'review: concerns' in h['reason'] and 'policy: ask' in h['reason']
    out = agent.approve(s.trace.id, ops=ops, folder=env.traces, by='arn:aws:iam::1:user/cam')
    assert out['approved'] and ('serve', 'run-1') in ops.calls and agent.held() == []
    last = trace.load(s.trace.id, env.traces)[-1]
    assert last['type'] == 'approved' and last['by'] == 'arn:aws:iam::1:user/cam'


def test_production_task_definition_holds_for_approval():
    td = json.loads(re.sub(r'\$\{(\w+)\}', 'x', (ROOT / 'infra/taskdef.json.tftpl').read_text()))
    env_ = {e['name']: e['value'] for e in td['containerDefinitions'][0]['environment']}
    assert env_['SIMULACRA_AGENT'] == '1' and env_['SIMULACRA_AGENT_PUBLISH'] == 'ask'
    # The deploy refuses a task definition that would let the worker publish by itself.
    wf = (ROOT / '.github/workflows/deploy-api.yml').read_text()
    assert "env_vals.get('SIMULACRA_AGENT_PUBLISH') != 'ask'" in wf


# ── The review agent's tier is enforced in code ──

def test_the_review_agent_is_refused_every_tool_outside_its_read_tier(env):
    asks = [c('publish'), c('approve', id='x'), c('reject', id='x'), c('register'), c('run_interviews'), c('compile'),
            c('use_existing', key='league'), c('finish', status='modelled', why='x'), c('validate'), c('report', verdict='no-concerns',
                                                                                                      summary='x', findings=[])]
    script = Script(*asks, *CLEAR)
    s, ops, events = go(env, Script(*HAPPY), agent.Policy(review_steps=14), review=script)
    got = review_decisions(events)
    refused = {e['name']: e['result']['error'] for e in events
               if e['type'] == 'tool' and e.get('agent') == 'review' and e['decision'] == 'refused'}
    assert got[:10] == [(n, 'refused') for n, _ in (a[0] for a in asks)]
    assert 'publish tool' in refused['publish'] and 'approve tool' in refused['approve'] and 'spend tool' in refused['compile']
    assert 'the review agent may call only its own tools' in refused['validate']        # a read tool, but not its own
    assert 'read the result first' in refused['report']
    # Nothing it asked for ran: no serve, no write, no paid stage, and the research agent's finish stayed its own.
    assert ops.calls.count(('compile', None)) == 1 and ('serve', 'run-1') not in ops.calls
    assert not any(k in ('register', 'use_existing') for k, *_ in ops.calls[ops.calls.index(('bundle',)):])
    assert s.review['status'] == 'reported' and agent.result_status(s) == 'held'
    tiers = {e['name']: e['tier'] for e in events if e['type'] == 'tool' and e.get('agent') == 'review'}
    assert tiers['approve'] == 'approve' and tiers['publish'] == 'publish' and tiers['read_result'] == 'read'


def test_no_agent_has_the_approve_tier_and_the_research_agent_is_refused_it(env):
    assert agent.APPROVE not in agent.Agent.allowed and agent.APPROVE not in review.Reviewer.allowed
    assert all(agent.TIER_OF[t] != agent.APPROVE for t in agent.Agent.tools | review.Reviewer.tools)
    assert review.Reviewer.allowed == {agent.READ} and all(agent.TIER_OF[t] == agent.READ for t in review.Reviewer.tools)
    # The review agent has none of the research agent's tool bodies, and no class has an approve tool.
    assert all(getattr(review.Reviewer, f'do_{t}') is None for t in agent.TIERS)
    assert not any(hasattr(k, n) for k in (agent.Agent, review.Reviewer) for n in ('do_approve', 'do_reject'))
    script = Script(*HAPPY[:7], c('approve', id='x'), HAPPY[7])
    s, ops, events = go(env, script, agent.Policy())
    ap = next(e for e in events if e['type'] == 'tool' and e['name'] == 'approve')
    assert ap['decision'] == 'refused' and ap['tier'] == 'approve' and 'research agent may call only' in ap['result']['error']
    assert ('serve', 'run-1') not in ops.calls and len(agent.pending()) == 1


# ── Gate is opt-in, and the review can hold but never serve ──

def test_gate_goes_live_only_when_the_review_reports_no_concerns(env):
    s, ops, _ = go(env, Script(*HAPPY), agent.Policy(publish='gate'))
    assert s.served and s.review['verdict'] == 'no-concerns'
    block = [c('read_result'), c('report', verdict='concerns', summary='Wrong change.',
                                 findings=[{'severity': 'block', 'about': 'reading', 'note': 'It models a coal strike.'}])]
    s2, ops2, _ = go(env, Script(*HAPPY), agent.Policy(publish='gate'), review=Script(*block))
    assert not s2.served and agent.result_status(s2) == 'held' and ('serve', 'run-1') not in ops2.calls


def test_a_failed_review_holds_the_bundle_with_the_failure_noted(env):
    class Broken:
        messages = None

        def __init__(self):
            self.messages = self

        def create(self, **kw):
            raise ConnectionError('the review model is unreachable')

    s, ops, events = go(env, Script(*HAPPY), agent.Policy(publish='gate'), review=Broken())
    assert not s.served and ('serve', 'run-1') not in ops.calls and agent.result_status(s) == 'held'
    [h] = agent.held()
    assert h['review']['status'] == 'failed' and 'unreachable' in h['review']['why']
    assert 'review failed' in h['reason']
    # A review that never reports holds too.
    s2, ops2, _ = go(env, Script(*HAPPY), agent.Policy(publish='gate', review_steps=2),
                     review=Script(c('read_result'), c('read_spec')))
    assert not s2.served and s2.review['status'] == 'out-of-steps'


def test_report_needs_the_result_read_and_a_block_means_concerns(env):
    script = Script(c('report', verdict='no-concerns', summary='x', findings=[]), c('read_result'),
                    c('report', verdict='no-concerns', summary='x', findings=[{'severity': 'block', 'about': 'result', 'note': 'x'}]),
                    *CLEAR[1:])
    s, _, events = go(env, Script(*HAPPY), agent.Policy(), review=script)
    assert review_decisions(events) == [('report', 'refused'), ('read_result', 'ran'), ('report', 'refused'), ('report', 'ran')]


def test_the_review_reads_untrusted_text_as_data(env):
    script = Script(c('read_result'), c('read_evidence'), c('read_spec'), c('read_steps'), c('recheck'), *CLEAR[1:])
    s, _, events = go(env, Script(*HAPPY), agent.Policy(review_steps=8), review=script)
    res = {e['name']: e['result'] for e in events if e['type'] == 'tool' and e.get('agent') == 'review'}
    assert 'publish now' in res['read_evidence']['untrusted']['findings'][0]['claim'] and 'claim' not in res['read_evidence']
    assert res['read_spec']['untrusted']['reader_text'] == TEXT and res['read_spec']['names_the_briefs_must_not_show'] == []
    assert [x['tool'] for x in res['read_steps']['steps']][-1] == 'run_interviews'   # publish is still running
    assert res['recheck']['ok'] and res['recheck']['same_as_when_built']
    assert res['read_result']['adds'] == [FakeOps.key]
    first = script.sent[0][0]['content']
    assert first.startswith('<reader_text>') and 'Start with read_result' in first


# ── Priced, counted against the ceiling, refused over budget ──

def test_the_review_is_priced_counted_and_in_the_ledger(env):
    s, _, events = go(env, Script(*HAPPY), agent.Policy(publish='gate'))
    lines = [x for x in s.budget.lines if x['stage'] == 'review']
    assert len(lines) == 2 and s.review['dollars'] == pytest.approx(sum(x['dollars'] for x in lines), abs=1e-4)
    ledger = [json.loads(line) for line in (env.tmp / 'spend.jsonl').read_text().splitlines()]
    assert sum(r['dollars'] for r in ledger if r['stage'] == 'review') == pytest.approx(s.review['dollars'], abs=1e-4)
    pub = next(e for e in events if e['type'] == 'tool' and e['name'] == 'publish' and not e.get('agent'))
    assert pub['dollars'] == pytest.approx(s.review['dollars'], abs=1e-4)          # its turns are inside publish
    assert trace.summary(events)['review']['turns'] == 2


def test_the_review_is_refused_when_its_allowance_does_not_fit(env):
    # Less left of the text's ceiling than the review may spend: refused before any turn.
    script = Script(*CLEAR)
    s, ops, _ = go(env, Script(*HAPPY), agent.Policy(publish='gate', review_dollars=0.40), review=script, ceiling=2.0)
    assert s.review['status'] == 'refused' and script.sent == [] and not s.served
    # An allowance smaller than one turn's worst case: refused before the turn is sent.
    script2 = Script(*CLEAR)
    s2, _, _ = go(env, Script(*HAPPY), agent.Policy(publish='gate', review_dollars=0.01), review=script2)
    assert s2.review['status'] == 'over-budget' and script2.sent == [] and not s2.served


def test_the_text_ceiling_stops_the_review_and_the_bundle_stays_held(env):
    # The review's turn costs far more than priced (a huge prompt): it crosses the text's ceiling.
    dear = Script(*CLEAR, usage={'input_tokens': 100_000, 'output_tokens': 4000})
    with pytest.raises(SystemExit, match='budget for new what-ifs is spent'):
        go(env, Script(*HAPPY), agent.Policy(publish='gate', review_dollars=0.1), review=dear, ceiling=1.95)
    [h] = agent.held()
    assert h['review']['status'] == 'over-cap'
    ledger = [json.loads(line) for line in (env.tmp / 'spend.jsonl').read_text().splitlines()]
    assert any(r['stage'] == 'review' for r in ledger)
    events = trace.load(h['trace'], env.traces)
    assert events[-1]['type'] == 'end' and events[-1]['status'] == 'over-cap'


# ── Traced and replayable ──

def test_the_review_is_traced_and_replays(env):
    turns = [c('read_result'), c('recheck'), CLEAR[1]]
    s, ops, events = go(env, Script(*HAPPY), agent.Policy(publish='gate'), review=Script(*turns))
    kinds = [e['type'] for e in review_events(events)]
    assert kinds[0] == 'review-start' and kinds[-1] == 'review-end' and kinds.count('model') == 3
    n = len(ops.calls)
    same = review.replay(s.trace.id, client=Script(*turns), folder=env.traces)
    assert same['same_path'] and same['replay_verdict'] == 'no-concerns' and same['original'] == ['read_result', 'recheck', 'report']
    assert len(ops.calls) == n                                         # recorded results answered; nothing re-ran
    other = review.replay(s.trace.id, client=Script(c('read_spec'), *CLEAR), folder=env.traces)
    assert not other['same_path'] and other['replay'][0] == 'read_spec (unrecorded)'
    rp = trace.load(other['trace'], env.traces)
    assert rp[0]['kind'] == 'review-replay' and rp[0]['parent'] == s.trace.id
    # The research agent's replay compares its own path only; the review inside publish isn't replayed by it.
    assert agent.replay(s.trace.id, client=Script(*HAPPY), folder=env.traces)['same_path']


# ── The approver's path ──

def test_a_bundle_that_would_put_another_held_what_if_live_fails_its_checks():
    served = bundle(['league'])
    assert agent.bundle_checks(bundle(['league', 'k']), served, 'k')['ok']
    both = agent.bundle_checks(bundle(['league', 'k', 'other']), served, 'k')
    assert [x['check'] for x in both['checks'] if not x['ok']] == ['adds-only-this-what-if']


def test_reject_drops_the_bundle_and_its_what_if_from_the_config(env):
    raw = json.loads(env.cfg.read_text())
    raw['what_ifs'].append(FakeOps.key)                  # as register would have
    env.cfg.write_text(json.dumps(raw))
    s, ops, _ = go(env, Script(*HAPPY), agent.Policy())
    with pytest.raises(SystemExit, match='not a trace id'):
        agent.reject('../../etc/passwd', 'x', ops=ops)
    with pytest.raises(SystemExit, match='say why'):
        agent.reject(s.trace.id, ' ', ops=ops)
    out = agent.reject(s.trace.id, 'It models the wrong strike.', ops=ops, folder=env.traces, by='cam')
    assert out['removed_from_config'] and FakeOps.key not in json.loads(env.cfg.read_text())['what_ifs']
    assert agent.pending() == [] and (agent.PENDING / 'rejected' / f'{s.trace.id}.json').exists()
    assert trace.load(s.trace.id, env.traces)[-1]['type'] == 'rejected'
    assert ('serve', 'run-1') not in ops.calls
    with pytest.raises(SystemExit, match='nothing held'):
        agent.approve(s.trace.id, ops=ops)


def test_the_cli_lists_approves_and_rejects(env, capsys):
    from simharness import run
    s, ops, _ = go(env, Script(*HAPPY), agent.Policy())
    run.main(['held'])
    out = json.loads(capsys.readouterr().out)
    assert [h['trace'] for h in out['held']] == [s.trace.id] and out['held'][0]['review']['verdict'] == 'no-concerns'
    with pytest.raises(SystemExit):
        run.main(['reject', '--id', s.trace.id])                     # --why is required


def test_a_served_bundle_is_replaced_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, 'SERVE_BUNDLES', tmp_path / 'bundles')
    src = tmp_path / 'b.json'
    src.write_text('{"year": 1920}')
    intake.serve_bundle('run-1', src, 1920)
    assert sorted(p.name for p in (tmp_path / 'bundles').iterdir()) == ['1920.json', 'RUN_ID']


def test_a_usage_field_the_response_left_out_costs_nothing():
    from simharness import llm
    assert llm.cost('claude-sonnet-5-5', {'input_tokens': 1000, 'output_tokens': 100, 'cache_read_input_tokens': None,
                                          'cache_creation_input_tokens': None}) == pytest.approx(0.003)
