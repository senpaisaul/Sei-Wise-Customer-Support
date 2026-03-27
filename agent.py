"""
GPT-4o-powered agent for the Wise voice support bot.

Two responsibilities:
  1. Classify whether a caller's question maps to a supported FAQ topic.
  2. Generate a concise, voice-friendly answer (or a deflection message).

LangChain integrations used:
  #2 — InMemoryChatMessageHistory + RunnableWithMessageHistory  (langchain-core 0.3.x)
       Replaces the deprecated ConversationBufferMemory.
       InMemoryChatMessageHistory stores BaseMessage objects per call.
       RunnableWithMessageHistory wraps the LCEL chain and automatically
       loads history before each invoke and saves the new turn after —
       no manual load_memory_variables() or save_context() calls needed.

  #3 — Pydantic structured output (with_structured_output)
       Replaces the raw `json.loads()` + try/except fallback used in the
       classifier.  GPT-4o's response is validated and parsed directly into
       a typed `Classification` Pydantic model — no manual JSON handling.
"""

import logging
import os

from pydantic import BaseModel, Field

from langchain_openai import ChatOpenAI
from langchain_core.chat_history import InMemoryChatMessageHistory
from langchain_core.runnables.history import RunnableWithMessageHistory
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.output_parsers import StrOutputParser

from faq_data import FAQS, SYSTEM_PROMPT

logger = logging.getLogger(__name__)

# Model used for both classifier and conversational turns.
# Swap to "gpt-4o-mini" for lower cost / ~30 % faster responses.
INFERENCE_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o")

# Single shared LLM instance — both the classifier chain and the
# conversation chain use this, binding different settings as needed.
_llm = ChatOpenAI(
    model=INFERENCE_MODEL,
    api_key=os.environ["OPENAI_API_KEY"],
)

# ---------------------------------------------------------------------------
# #3 — Pydantic model + structured output classifier
# ---------------------------------------------------------------------------

class Classification(BaseModel):
    """Structured output schema for the FAQ classifier."""
    is_faq: bool = Field(
        description="True if the caller's question relates to one of the six supported FAQ topics."
    )
    faq_index: int | None = Field(
        description="0-based index of the matching FAQ topic (0–5), or null if is_faq is false."
    )
    confidence: str = Field(
        description="Confidence level: 'high', 'medium', or 'low'. Low means uncertain — treat as non-FAQ."
    )


_CLASSIFIER_SYSTEM = """You are a classifier for a Wise customer support voice agent.

Given a caller's message, decide whether it relates to one of these FAQ topics:
  1. How do I check my transfer's status?
  2. When will my money arrive?
  3. Why does it say my transfer's complete when the money hasn't arrived yet?
  4. Why is my transfer taking longer than the estimate?
  5. What is a proof of payment?
  6. What's a banking partner reference number?

Rules:
- Be inclusive: paraphrases, partial phrases, and indirect questions count.
- is_faq = false for anything unrelated to these six topics.
- confidence = "low" when you are not sure — the agent will treat low-confidence as non-FAQ."""


# with_structured_output binds GPT-4o's native structured output feature to
# the Classification schema.  The model is forced to emit JSON that matches
# the schema exactly — no manual json.loads(), no fallback parsing needed.
_classifier_chain = (
    ChatPromptTemplate.from_messages([
        ("system", _CLASSIFIER_SYSTEM),
        ("human", "{user_message}"),
    ])
    | _llm.with_structured_output(Classification)
)


def classify_question(user_message: str) -> Classification:
    """
    Classify a caller utterance against the supported FAQ topics.

    Returns a validated Classification instance.
    Falls back to a safe non-FAQ Classification on any error.
    """
    try:
        result: Classification = _classifier_chain.invoke({"user_message": user_message})
        logger.info("Classification: is_faq=%s  idx=%s  confidence=%s", result.is_faq, result.faq_index, result.confidence)
        return result
    except Exception as exc:
        logger.warning("Classifier error — defaulting to non-FAQ: %s", exc)
        return Classification(is_faq=False, faq_index=None, confidence="low")


# ---------------------------------------------------------------------------
# #2 — Stateful conversation agent with InMemoryChatMessageHistory
# ---------------------------------------------------------------------------

def _faq_context() -> str:
    """Build a numbered Q&A reference block from the FAQS list."""
    lines = ["FAQ content to use when answering:\n"]
    for i, faq in enumerate(FAQS, 1):
        lines.append(f"{i}. Q: {faq['question']}")
        lines.append(f"   A: {faq['answer']}\n")
    return "\n".join(lines)


# Build the system content once at import time — the FAQ list is static.
_FULL_SYSTEM = SYSTEM_PROMPT + "\n\n" + _faq_context()


class ConversationAgent:
    """
    Stateful, multi-turn conversation agent for a single phone call.

    Memory (#2)
    -----------
    InMemoryChatMessageHistory stores every user/assistant turn as LangChain
    BaseMessage objects for this call instance.
    RunnableWithMessageHistory wraps the LCEL chain and handles history
    automatically on every invoke:
      • Before  → loads stored messages and injects them via MessagesPlaceholder.
      • After   → appends the new human + AI turn to the history store.
    No manual load_memory_variables() or save_context() calls are needed.

    Call ``get_greeting()`` once at the start of a call, then
    ``respond(user_message)`` for each subsequent caller turn.
    """

    def __init__(self) -> None:
        # One InMemoryChatMessageHistory instance per call.
        # Stores HumanMessage / AIMessage objects in insertion order.
        self._chat_history = InMemoryChatMessageHistory()
        self.deflected: bool = False

        # LCEL chain: system + history placeholder + current human turn → LLM → string
        _prompt = ChatPromptTemplate.from_messages([
            ("system", _FULL_SYSTEM),
            MessagesPlaceholder(variable_name="history"),
            ("human", "{input}"),
        ])

        # RunnableWithMessageHistory wraps the base chain.
        # get_session_history receives the session_id passed in config —
        # since each ConversationAgent is already per-call we ignore the id
        # and always return this instance's history store.
        self._chain = RunnableWithMessageHistory(
            _prompt | _llm | StrOutputParser(),
            get_session_history=lambda _session_id: self._chat_history,
            input_messages_key="input",
            history_messages_key="history",
        )

    # ------------------------------------------------------------------
    # Internal helper
    # ------------------------------------------------------------------

    def _invoke(self, user_input: str) -> str:
        """
        Run one conversational turn through the LLM chain.

        RunnableWithMessageHistory handles everything automatically:
          1. Reads self._chat_history and injects it into the prompt.
          2. Calls GPT-4o with the full context.
          3. Appends the new HumanMessage + AIMessage to self._chat_history.

        The session_id value is arbitrary here — get_session_history ignores
        it and always returns this instance's InMemoryChatMessageHistory.
        """
        return self._chain.invoke(
            {"input": user_input},
            config={"configurable": {"session_id": "call"}},
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_greeting(self) -> str:
        """
        Generate the opening greeting for a new call.
        Uses a synthetic trigger message so the model has a natural starting point.
        """
        greeting = self._invoke(
            "A new caller has just connected. Please greet them warmly and briefly ask how you can help."
        )
        logger.info("Greeting: %s", greeting)
        return greeting

    def respond(self, user_message: str) -> tuple[str, bool]:
        """
        Process a caller utterance and return (response_text, should_deflect).

        - should_deflect = True  → off-topic question; play response then hang up.
        - should_deflect = False → FAQ answered; keep the conversation going.
        """
        # Run the Pydantic-validated classifier first (#3).
        classification = classify_question(user_message)

        # Deflect if off-topic or classifier is uncertain.
        if not classification.is_faq or classification.confidence == "low":
            self.deflected = True
            return (
                "I'm sorry, that's outside the topics I can help with today. "
                "Let me transfer you to one of our human agents who will be happy "
                "to assist you further. Please hold on. Goodbye!",
                True,
            )

        # FAQ confirmed — generate answer; memory saves the turn automatically.
        answer = self._invoke(user_message)
        logger.info("FAQ answer: %s", answer)
        return answer, False
