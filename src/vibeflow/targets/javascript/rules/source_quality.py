"""Populate project quality facts for JavaScript Rule bindings."""
from dataclasses import replace
from functools import wraps
from typing import Any, Mapping

from vibeflow.core.rules import RuleContext, RuleRecord, RuleResult
from vibeflow.targets.shared.rule_support.source_quality import source_quality_handlers


def project_handler(checker):
    @wraps(checker, assigned=(), updated=())
    def check(context: RuleContext, inputs: Mapping[str, RuleRecord], params: Mapping[str, Any]) -> RuleResult:
        if not context.facts.get("evaluate_sources", True):
            return RuleResult(state="unavailable")
        if "source_quality" not in context.facts and "analysis_cache" in context.facts:
            context = replace(context, facts={**context.facts,
                "source_quality": context.facts["analysis_cache"].project_facts(context.facts)})
        return checker(context, inputs, params)
    return check


def javascript_project_bindings():
    return {key: project_handler(checker) for key, checker in source_quality_handlers().items()}
