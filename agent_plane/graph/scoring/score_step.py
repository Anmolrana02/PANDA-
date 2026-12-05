"""The SCORE step (spec 05-scoring D-1): score the report with the pinned trust rules."""

from pathlib import Path
from typing import Any

from agent_plane.graph.eva.eva_planner import check_rule_versions
from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.scoring.acl_engine import ConfidencePolicy, score_report
from agent_plane.graph.state import CaseState, move_to
from common.states import AgentCaseState
from data_plane.seed.load_seed import load_active_rules, rule_versions

__all__ = ["make_score_step"]


def make_score_step(trust_path: Path, supplement_path: Path, policy: ConfidencePolicy) -> Step:
    """Check the pinned rule versions, load the rules, score every row and the case."""

    async def score(state: CaseState) -> dict[str, Any]:
        check_rule_versions(state, rule_versions(trust_path, supplement_path))
        if state.report is None:
            raise ValueError("SCORE needs a validation report")
        rules = load_active_rules(trust_path, supplement_path)
        scored, case_score = score_report(state.report, state, rules, policy)
        return {
            "status": move_to(state, AgentCaseState.SCORING),
            "report": scored,
            "case_score": case_score,
        }

    return score
