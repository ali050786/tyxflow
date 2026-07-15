import logging
from typing import TypedDict, List, Dict, Any
from langgraph.graph import StateGraph, END
from app.tools.generate_persona import GeneratePersonaTool
from app.tools.base import Artifact

logger = logging.getLogger(__name__)

# State definition
class AgentState(TypedDict):
    user_request: str
    brand_id: str
    plan: List[Dict[str, Any]]
    current_step_index: int
    history: List[Dict[str, Any]]
    artifacts: List[Artifact]
    status: str
    logs: List[str]

# Node 1: Planner
def planner_node(state: AgentState) -> AgentState:
    logs = list(state.get("logs", []))
    logs.append("Planner node activated.")
    
    current_index = state.get("current_step_index", 0)
    plan = state.get("plan", [])
    
    # If plan is empty, generate initial plan based on user_request
    if not plan:
        logs.append(f"Generating plan for request: '{state['user_request']}'")
        # In a real system, LLM parses request to decide tools.
        # For Phase 1, we determine if it requires a persona:
        if "persona" in state["user_request"].lower() or "scaffold" in state["user_request"].lower():
            plan = [
                {
                    "tool": "generate_persona",
                    "args": {
                        "project_description": state["user_request"],
                        "target_audience": "Enterprise Operations Staff"
                    },
                    "reasoning": "User requested design scaffold, beginning by generating target persona."
                }
            ]
        else:
            plan = [
                {
                    "tool": "generate_persona",
                    "args": {
                        "project_description": state["user_request"],
                        "target_audience": "General Users"
                    },
                    "reasoning": "Defaulting to persona generation tool as it is the only active tool."
                }
            ]
        logs.append(f"Plan generated: {plan}")
    
    return {
        **state,
        "plan": plan,
        "current_step_index": current_index,
        "logs": logs
    }

# Node 2: Executor
def executor_node(state: AgentState) -> AgentState:
    logs = list(state.get("logs", []))
    history = list(state.get("history", []))
    artifacts = list(state.get("artifacts", []))
    
    current_index = state.get("current_step_index", 0)
    plan = state["plan"]
    
    if current_index < len(plan):
        step = plan[current_index]
        tool_name = step["tool"]
        tool_args = step["args"]
        tool_reasoning = step["reasoning"]
        
        logs.append(f"Executing step {current_index + 1}/{len(plan)}: tool='{tool_name}'")
        
        if tool_name == "generate_persona":
            tool = GeneratePersonaTool()
            artifact = tool.execute(tool_args, {})
            # Append tool reasoning to the artifact
            artifact.reasoning = f"{tool_reasoning} | {artifact.reasoning}"
            
            artifacts.append(artifact)
            history.append({
                "step": current_index,
                "tool": tool_name,
                "status": "success",
                "artifact_id": artifact.id
            })
            logs.append(f"Successfully generated artifact: {artifact.id}")
        else:
            logs.append(f"Error: Unknown tool '{tool_name}'")
            history.append({
                "step": current_index,
                "tool": tool_name,
                "status": "error",
                "error": f"Unknown tool: {tool_name}"
            })
    else:
        logs.append("No more steps in the plan to execute.")
        
    return {
        **state,
        "current_step_index": current_index + 1,
        "history": history,
        "artifacts": artifacts,
        "logs": logs
    }

# Edge condition
def should_continue(state: AgentState) -> str:
    current_index = state.get("current_step_index", 0)
    plan = state.get("plan", [])
    
    if current_index < len(plan):
        return "execute"
    return "end"

# Construct graph
workflow = StateGraph(AgentState)

# Add nodes
workflow.add_node("planner", planner_node)
workflow.add_node("executor", executor_node)

# Set entry point
workflow.set_entry_point("planner")

# Add edges
workflow.add_conditional_edges(
    "planner",
    should_continue,
    {
        "execute": "executor",
        "end": END
    }
)

workflow.add_edge("executor", "planner")

# Compile graph
app_graph = workflow.compile()
