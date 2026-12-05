"""Node 7, outreach: stage the reviewer tasks and set the final state (spec 05-scoring D-4).

No email yet (cut list): the staged actions saved with the report are what the
portal shows. The final state is returned last, after both saves.
"""

from typing import Any

from agent_plane.graph.action.action_staging import stage_actions
from agent_plane.graph.langgraph_flow import Step
from agent_plane.graph.routing.router import Route, terminal_status
from agent_plane.graph.state import CaseState, move_to
from agent_plane.ledger.ledger_writer import CaseStore

__all__ = ["make_outreach_step"]


def make_outreach_step(store: CaseStore) -> Step:
    """Stage one action per finding that isn't CONFIRMED, save them, then finish the case."""

    async def outreach(state: CaseState) -> dict[str, Any]:
        if state.report is None or state.route is None or not state.report_saved:
            raise ValueError("OUTREACH needs a saved, routed report")
        route = Route(state.route)
        actions = stage_actions(state.report, route)
        await store.save_staged_actions(
            state.case_id, [action.model_dump(mode="json") for action in actions]
        )
        return {"status": move_to(state, terminal_status(route)), "staged_actions": actions}

    return outreach
