"""
LearnWithMe MCP Server — inspect-ai evaluation

Evaluates the MCP server tools (add, multiply, save_note, get_note, delete_note)
by connecting to the running server via streamable-http transport.

Usage:
    # Make sure the MCP server is running first:
    #   cd .. && ./run.sh
    #
    # Then run the eval:
    #   inspect eval eval.py --model openai/gpt-4o
    #   inspect eval eval.py --model anthropic/claude-sonnet-4-6
"""

from inspect_ai import Task, eval, task
from inspect_ai.dataset import Sample
from inspect_ai.scorer import match
from inspect_ai.solver import generate, use_tools
from inspect_ai.tool import mcp_server_http, mcp_tools


MCP_SERVER_URL = "http://localhost:3001/mcp"


def learnwithme_tools():
    """Return MCP tools from the LearnWithMe server."""
    return mcp_tools(mcp_server_http(url=MCP_SERVER_URL))


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------

SAMPLES = [
    # Math tools
    Sample(
        input="Use the add tool to add 7 and 5, then tell me the result.",
        target="12",
    ),
    Sample(
        input="Use the multiply tool to multiply 6 and 9, then tell me the result.",
        target="54",
    ),
    # Note tools
    Sample(
        input=(
            "Save a note with title 'shopping' and content 'milk, eggs, bread'. "
            "Then retrieve the note titled 'shopping' and tell me its content."
        ),
        target="milk, eggs, bread",
    ),
    Sample(
        input=(
            "Save a note titled 'reminder' with content 'call dentist'. "
            "Then delete the note titled 'reminder'. "
            "Confirm the deletion was successful."
        ),
        target="deleted",
    ),
]


# ---------------------------------------------------------------------------
# Task
# ---------------------------------------------------------------------------


@task
def learnwithme_mcp_eval() -> Task:
    """Evaluate LearnWithMe MCP server tools with an LLM agent."""
    return Task(
        dataset=SAMPLES,
        solver=[
            use_tools(learnwithme_tools()),
            generate(),
        ],
        scorer=match(location="any", ignore_case=True),
    )


if __name__ == "__main__":
    # Quick local run: inspect eval eval.py --model <model>
    results = eval(learnwithme_mcp_eval(), model="anthropic/claude-haiku-4-5-20251001")
    print(results)
