"""Deterministic attention policy. Scores never grant sending permission."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class AttentionPolicy:
    version: str = 'b4-attention-v1'
    half_life_seconds: float = 21600.
    max_elapsed_seconds: float = 86400.
    initial_score: float = .5
    minimum_score: float = .1
    input_score: float = .7
    evidence_score: float = .9
    sent_factor: float = .1


ATTENTION_POLICY = AttentionPolicy()


def decayed_score(score, updated_at, now):
    if (not all(math.isfinite(x) for x in (score,updated_at,now))
            or not 0 <= score <= 1 or now < updated_at):
        raise ValueError('untrusted_attention_time_or_score')
    elapsed = min(now-updated_at,ATTENTION_POLICY.max_elapsed_seconds)
    return score * 2**(-elapsed/ATTENTION_POLICY.half_life_seconds)
