"""DSPy-based agent replica service for white-box simulation testing.

Reconstructs an agent from its SEAL definition (system prompt + tools + data)
as a DSPy module, producing a LangChain-compatible callable that IntellAgent
can use as the chatbot-under-test.

ADR-026: Agent-Replica Simulation via IntellAgent Delegation
"""

from typing import Dict, List, Optional, Callable
import json

try:
    import dspy
    DSPY_AVAILABLE = True
except ImportError:
    DSPY_AVAILABLE = False

try:
    from langchain_core.messages import AIMessage, HumanMessage
    LANGCHAIN_AVAILABLE = True
except ImportError:
    LANGCHAIN_AVAILABLE = False


def _build_dspy_classes():
    """Build DSPy classes lazily so module loads even when dspy is not installed."""

    class AgentReplicaSignature(dspy.Signature):
        """An AI agent that responds to user messages following its system prompt and policies."""
        system_prompt = dspy.InputField(desc="The agent's system prompt defining behavior and policies")
        conversation_history = dspy.InputField(desc="Previous messages in the conversation")
        user_message = dspy.InputField(desc="The latest user message to respond to")
        available_tools = dspy.InputField(desc="JSON description of tools the agent can use")
        response = dspy.OutputField(desc="The agent's response to the user")

    class AgentReplicaModule(dspy.Module):
        """DSPy module that emulates an agent from its definition."""

        def __init__(self, system_prompt: str, tools: list, sample_data: dict = None):
            super().__init__()
            self.system_prompt = system_prompt
            self.tools = tools
            self.sample_data = sample_data or {}
            self.respond = dspy.ChainOfThought(AgentReplicaSignature)

        def forward(self, user_message: str, conversation_history: str = "") -> str:
            tools_desc = json.dumps(self.tools, indent=2) if self.tools else "No tools available"
            result = self.respond(
                system_prompt=self.system_prompt,
                conversation_history=conversation_history,
                user_message=user_message,
                available_tools=tools_desc,
            )
            return result.response

    return AgentReplicaSignature, AgentReplicaModule


class AgentReplicaService:
    """Builds DSPy-based agent replicas from SEAL agent definitions."""

    def build_replica(self, agent_definition: dict):
        """Build a DSPy agent replica from an agent definition.

        Args:
            agent_definition: {
                system_prompt: str,
                tools: list of tool schemas,
                sample_data: dict of table data,
            }

        Returns:
            AgentReplicaModule instance
        """
        if not DSPY_AVAILABLE:
            raise ImportError("dspy-ai is required for agent replica mode. pip install dspy-ai")

        _, agent_replica_module_cls = _build_dspy_classes()
        return agent_replica_module_cls(
            system_prompt=agent_definition.get("system_prompt", ""),
            tools=agent_definition.get("tools", []),
            sample_data=agent_definition.get("sample_data", {}),
        )

    def build_langchain_chatbot(self, agent_definition: dict) -> Callable:
        """Build a LangChain-compatible chatbot from an agent definition.

        Returns a callable that accepts a list of LangChain messages and returns
        an AIMessage, compatible with IntellAgent's dialog manager expectations.
        """
        if not LANGCHAIN_AVAILABLE:
            raise ImportError("langchain-core is required. pip install langchain-core")

        replica = self.build_replica(agent_definition)

        def chatbot(messages: list) -> AIMessage:
            user_msg = ""
            history_parts = []
            for msg in messages:
                if isinstance(msg, HumanMessage):
                    history_parts.append(f"User: {msg.content}")
                    user_msg = msg.content
                elif isinstance(msg, AIMessage):
                    history_parts.append(f"Assistant: {msg.content}")

            history = "\n".join(history_parts[:-1]) if len(history_parts) > 1 else ""
            response = replica.forward(user_message=user_msg, conversation_history=history)
            return AIMessage(content=response)

        return chatbot
