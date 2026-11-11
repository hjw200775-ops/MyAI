"""Pure, trusted topic definitions; no model calls, database or permissions.

Definitions are local profile data, never accepted from a user/model proposal.
The shared vocabulary also powers control classification. New vocabularies must
be added here so generation and boundaries cannot disagree about topic IDs.
"""
from dataclasses import dataclass


TOPIC_ALIASES = {'study': ('作业','考试','学习','功课','习题','考试准备'),
                 'cake': ('蛋糕','甜点','糕点')}


def topics_in(text):
    return frozenset(topic for topic, aliases in TOPIC_ALIASES.items()
                     if any(alias in text for alias in aliases))


@dataclass(frozen=True)
class EvidenceRule:
    statement: str
    stance: str
    reason: str
    version: str


@dataclass(frozen=True)
class TopicPolicy:
    topic: str
    label: str
    source_ref: str
    stance: str
    reason: str
    opening: str
    evidence_rules: tuple = ()

    def evidence(self, text):
        # Full-statement matching intentionally excludes quotes, negation and
        # appended instructions. No arbitrary user text becomes a template.
        normalized = text.strip().rstrip('。.!！')
        return next((r for r in self.evidence_rules if normalized == r.statement), None)

    def feedback(self, text, rejected):
        if rejected:
            return 'dismissed'
        for label in TOPIC_ALIASES[self.topic]:
            if text == f'我同意你对{label}的看法':
                return 'accepted'
            if text == f'我不同意你对{label}的看法':
                return 'disagreed'
        mentioned = topics_in(text)
        if self.topic in mentioned:
            return 'responded'
        return 'changed_topic' if mentioned or '天气' in text else 'unknown'


def validate_policies(specs):
    specs = tuple(specs)
    if len({s.topic for s in specs}) != len(specs) or len({s.source_ref for s in specs}) != len(specs):
        raise ValueError('duplicate_topic_policy')
    for spec in specs:
        if spec.topic not in TOPIC_ALIASES or spec.label not in TOPIC_ALIASES[spec.topic]:
            raise ValueError('topic_requires_shared_boundary_vocabulary')
        texts = (spec.stance,spec.opening,*(r.stance for r in spec.evidence_rules))
        if any(topics_in(text)-{spec.topic} for text in texts):
            raise ValueError('cross_topic_template')
        if topics_in(spec.opening)!={spec.topic}:
            raise ValueError('opening_requires_known_topic')
        if not all((spec.source_ref,spec.stance,spec.reason,spec.opening)):
            raise ValueError('incomplete_topic_policy')
        if len({r.statement for r in spec.evidence_rules}) != len(spec.evidence_rules):
            raise ValueError('ambiguous_evidence_rule')
        if any(not all((r.statement,r.stance,r.reason,r.version)) for r in spec.evidence_rules):
            raise ValueError('incomplete_evidence_rule')
        if any(topics_in(r.statement)!={spec.topic} for r in spec.evidence_rules):
            raise ValueError('evidence_requires_known_topic')
    return specs
