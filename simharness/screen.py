"""An optional content screen in front of the research agent's auto-publish: the new
text a bundle would show visitors, scored by the Partyhat Safety Encoder.

Off unless SIMULACRA_ENCODER_URL is set, so nothing changes until it is configured.
When it is set, `publish` under the `gate` policy screens a bundle that passed its
checks before serving it, and holds the bundle for `approve` instead when any text
is flagged ('encoder flagged') or the screen can't finish ('encoder unavailable').
The screen fails closed: an error, a timeout, a status other than 200 or an answer
it can't read all hold the bundle.

    SIMULACRA_ENCODER_URL        the scoring endpoint's full URL. It takes POST {"text": ...}
                                 and answers {"score": P(block)}; an answer carrying
                                 "product_decision" (0 or 1) is read by that instead
    SIMULACRA_ENCODER_KEY        optional; sent as "Authorization: Bearer <key>"
    SIMULACRA_ENCODER_THRESHOLD  a score at or above it is flagged (default 0.5)
    SIMULACRA_ENCODER_TIMEOUT    seconds per request (default 30)
    SIMULACRA_ENCODER_DEADLINE   seconds for the whole screen (default 300)

What is sent: every visitor-facing string in the new bundle that the served bundle
doesn't already have (summaries, quotes, evidence claims, labels, and the reader's
words in the keyword list), each in pieces short enough for the encoder's 512 tokens.
Strings already served were public before this publish and aren't sent again. The
encoder is a prompt classifier, not a judge of model output, so a pass is one check,
not a review.
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait

URL_ENV = 'SIMULACRA_ENCODER_URL'
MAX_CHARS = 1500  # about 375 tokens: inside the encoder's 512


class ScreenError(Exception):
    """The encoder didn't give a readable verdict."""


def _strings(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)
    elif isinstance(x, str):
        yield x


def _prose(s: str) -> bool:
    """A string a visitor reads, not a key, code, date or link."""
    t = s.strip()
    if len(t) < 3 or not re.search(r'[A-Za-z]{2}', t) or re.match(r'https?://', t):
        return False
    return not (re.fullmatch(r'[a-z0-9_:+./-]+', t) or re.fullmatch(r'[A-Z0-9_]{1,4}', t)
                or re.fullmatch(r'\d{4}-\d{2}-\d{2}(T[\d:.Z+-]+)?', t))


def texts(new: dict, served: dict | None) -> list[str]:
    """The visitor-facing strings the new bundle adds to what is served, each once, in order."""
    before = set(_strings(served)) if served else set()
    out, seen = [], set()
    for s in _strings(new):
        if s not in before and s not in seen and _prose(s):
            seen.add(s)
            out.append(s)
    return out


def pieces(text: str, n: int = MAX_CHARS) -> list[str]:
    """text in parts of at most n characters, split at whitespace where there is some."""
    out, rest = [], text.strip()
    while len(rest) > n:
        cut = rest.rfind(' ', 0, n)
        cut = cut if cut > n // 2 else n
        out.append(rest[:cut])
        rest = rest[cut:].strip()
    return out + ([rest] if rest else [])


def _urllib_post(url: str, payload: dict, headers: dict, timeout: float) -> tuple[int, object]:
    """POST JSON; (status, parsed body or None). Network errors raise."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method='POST',
                                 headers={'content-type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - the operator's configured URL
            body = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        return e.code, None
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


class Encoder:
    """One scoring endpoint. `post(url, payload, headers, timeout) -> (status, body)` is the
    transport; the default is urllib, and tests pass their own."""

    def __init__(self, url: str, key: str | None = None, threshold: float = 0.5, timeout: float = 30.0,
                 deadline: float = 300.0, post=None, workers: int = 8, attempts: int = 3):
        self.url, self.key, self.threshold, self.timeout, self.deadline = url, key, threshold, timeout, deadline
        self.post, self.workers, self.attempts = post or _urllib_post, workers, attempts

    def flagged(self, text: str) -> tuple[bool, float | None]:
        """(flagged, score) for one piece. Raises ScreenError when no verdict can be read."""
        headers = {'authorization': f'Bearer {self.key}'} if self.key else {}
        for attempt in range(self.attempts):
            try:
                status, body = self.post(self.url, {'text': text}, headers, self.timeout)
            except OSError as e:  # connection refused, DNS, timeout
                last = f'{type(e).__name__}: {e}'
            else:
                if status == 200:
                    return self._verdict(body)
                last = f'HTTP {status}'
                if status != 429 and status < 500:
                    break
            if attempt + 1 < self.attempts:
                time.sleep(2 ** attempt)
        raise ScreenError(last)

    def _verdict(self, body) -> tuple[bool, float | None]:
        if not isinstance(body, dict):
            raise ScreenError('the answer is not a JSON object')
        score = body.get('score')
        score = float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None
        if body.get('product_decision') in (0, 1) and not isinstance(body.get('product_decision'), bool):
            return body['product_decision'] == 1, score
        if score is None:
            raise ScreenError('the answer has no score')
        return score >= self.threshold, score

    def screen(self, strings: list[str]) -> dict:
        """{ok, status: pass | flagged | unavailable, screened, flagged: [{text, score}], error?}.
        ok only when every piece of every string was scored and none was flagged."""
        jobs = [(s, p) for s in strings for p in pieces(s)]
        out = {'ok': False, 'status': 'unavailable', 'screened': len(strings), 'pieces': len(jobs), 'flagged': []}
        if not jobs:
            return out | {'ok': True, 'status': 'pass'}
        pool = ThreadPoolExecutor(max_workers=self.workers)
        try:
            futs = {pool.submit(self.flagged, p): s for s, p in jobs}
            done, late = wait(futs, timeout=self.deadline)
            if late:
                return out | {'error': f'{len(late)} of {len(jobs)} pieces unscored after {self.deadline:.0f}s'}
            hits = {}
            for f in futs:
                try:
                    hit, score = f.result()
                except Exception as e:  # noqa: BLE001 - any failure to score is a reason to hold
                    return out | {'error': f'{type(e).__name__}: {str(e)[:300]}'}
                if hit and futs[f] not in hits:
                    hits[futs[f]] = score
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        flagged = [{'text': s[:200], 'score': sc} for s, sc in hits.items()]
        return out | {'ok': not flagged, 'status': 'flagged' if flagged else 'pass', 'flagged': flagged}


def _number(name: str, default: float) -> float:
    v = os.environ.get(name)
    return float(v) if v else default


def from_env() -> Encoder | None:
    """The configured encoder, or None when SIMULACRA_ENCODER_URL is unset (no screen)."""
    url = (os.environ.get(URL_ENV) or '').strip()
    if not url:
        return None
    return Encoder(url, key=os.environ.get('SIMULACRA_ENCODER_KEY') or None,
                   threshold=_number('SIMULACRA_ENCODER_THRESHOLD', 0.5),
                   timeout=_number('SIMULACRA_ENCODER_TIMEOUT', 30.0),
                   deadline=_number('SIMULACRA_ENCODER_DEADLINE', 300.0))
