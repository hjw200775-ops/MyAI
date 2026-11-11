"""Exchange inclination and motivation are separate from topic attention.

Pure, versioned policy; never grants permission or invents observations.
"""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class SocialPolicy:
    version: str = 'b5-social-v1'
    initial_drive: float = .55
    baseline: float = .35
    hourly_retention: float = .9
    max_elapsed_seconds: float = 86400.
    input_drive: float = .65
    minimum_drive: float = .45
    minimum_motivation: float = .2
    sent_factor: float = .5


SOCIAL_POLICY = SocialPolicy()


def projected_drive(drive, updated_at, now):
    if (not all(math.isfinite(x) for x in (drive,updated_at,now))
            or not 0 <= drive <= 1 or now < updated_at):
        raise ValueError('untrusted_social_time_or_drive')
    p = SOCIAL_POLICY
    hours = min(now-updated_at,p.max_elapsed_seconds)/3600
    return p.baseline+(drive-p.baseline)*p.hourly_retention**hours


@dataclass(frozen=True)
class MotivationDecision:
    outcome: str
    reason: str
    policy_version: str = SOCIAL_POLICY.version
    drive: float = 0.
    attention: float = 0.
    score: float = 0.
    candidate: tuple | None = None


def assess_motivation(drive, attention, source_kind):
    if not all(math.isfinite(x) and 0 <= x <= 1 for x in (drive,attention)):
        raise ValueError('invalid_motivation_input')
    score = drive*attention
    reason = ('unsupported_motive_source' if source_kind not in ('character_preference','onboarding') else
              'low_social_drive' if drive<SOCIAL_POLICY.minimum_drive else
              'low_motivation' if score<SOCIAL_POLICY.minimum_motivation else
              'welcome_motive' if source_kind=='onboarding' else 'profile_or_evidence_motive')
    return MotivationDecision('PROPOSE' if reason in ('welcome_motive','profile_or_evidence_motive') else 'SILENT',
                              reason,drive=drive,attention=attention,score=score)
