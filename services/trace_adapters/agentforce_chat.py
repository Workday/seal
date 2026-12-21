"""AgentforceChatAdapter — extract full agent output from Salesforce /
Agentforce messaging-session chat transcripts.

Source table (Unity Catalog):
  <catalog>.salesforce.parent_messaging_session
  columns of interest: Id, Chat_Transcript__c, CreatedDate,
  LastModifiedDate, _ingested_at_utc.

The unit of ingest is ONE messaging session = one multi-turn chat
between an end user and an Agentforce service agent (Einstein Bot /
Agentforce Service Agent lineage). `Chat_Transcript__c` is a custom
field, so its serialization is set by whatever flow/apex populates it.
Across Salesforce messaging deployments it shows up in a handful of
shapes; this adapter recognizes and normalizes the common ones so the
judge sees the same `AgentOutput` regardless of encoding:

  1. JSON array of turn objects:
       [{"role":"agent","content":"..."},{"role":"user","content":"..."}]
     (keys vary: role/sender/who/type · content/text/message/body)
  2. JSON object wrapping the array under `messages`/`entries`/
     `conversationEntries`/`transcript`.
  3. Salesforce Live-Agent / Messaging plain-text transcript, e.g.
       ( 12:01:33 PM ) Chatbot: Hi, how can I help?
       ( 12:01:47 PM ) Visitor: reset my password
     or the newer `Agent: ...` / `Customer: ...` line format.
  4. Agentforce ConversationEntry export: array of records with
     `EntryType` (Message | ParticipantChanged | RoutingResult | …)
     and a nested `MessageText` / `Content` body — non-Message
     entries are dropped as routing noise.

The adapter is deliberately tolerant: if it can pull *any* ordered
speaker/message pairs it will, and the last agent-side message becomes
`final_answer` (the piece the rubric scores hardest). Earlier turns
are preserved as `tool_outputs`-style evidence blocks tagged with the
speaker so the judge can read the whole dialogue without mistaking a
user turn for the answer.

NOTE (pin on real data): the exact role tokens the source deployment
uses (`agent` vs `Chatbot` vs `Agentforce` vs `Einstein`) and whether
`Chat_Transcript__c` is JSON or plain text will be confirmed against
`parent_messaging_session` samples. `_AGENT_ROLE_TOKENS` /
`_USER_ROLE_TOKENS` and `_LINE_RE` are the two knobs to adjust; the
extraction logic below is format-agnostic once roles are classified.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from .base import AgentOutput, BaseTraceAdapter


# Speaker classification. Compared case-insensitively against the raw
# role/sender token. Order doesn't matter; membership does.
_AGENT_ROLE_TOKENS = {
    "agent", "assistant", "bot", "chatbot", "einstein", "agentforce",
    "service agent", "ai", "system agent", "virtual agent",
}
_USER_ROLE_TOKENS = {
    "user", "visitor", "customer", "enduser", "end user", "contact",
    "human", "guest", "member",
}
# Roles we drop entirely as transcript noise (routing/system events).
_DROP_ROLE_TOKENS = {
    "system", "routingresult", "participantchanged", "route work",
    "routework", "supervisor",
}

# Plain-text transcript line: optional "( 12:01:33 PM )" timestamp,
# then "Speaker: message". Speaker is 1-3 words (letters/spaces).
_LINE_RE = re.compile(
    r"^\s*(?:\(\s*[\d:apmAPM\s\.\-/]+\s*\)\s*)?"   # optional (timestamp)
    r"(?P<speaker>[A-Za-z][A-Za-z .]{0,40}?)\s*[:>-]\s+"  # Speaker:
    r"(?P<msg>.+)$"
)

# Keys under which the message array might live in a wrapping object.
_ARRAY_KEYS = (
    "messages", "entries", "conversationEntries", "conversation_entries",
    "transcript", "turns", "chatMessages", "chat_messages", "events",
)
# Candidate keys for role and content within a turn object.
_ROLE_KEYS = ("role", "sender", "who", "type", "actor", "participant",
              "senderRole", "sender_role", "EntryType", "speaker",
              "authorRole", "author_role")
_CONTENT_KEYS = ("content", "text", "message", "body", "value",
                 "MessageText", "messageText", "Content", "msg",
                 "displayText", "display_text")


# --- Agentforce message-text normalization -------------------------
# Confirmed against real <catalog>.salesforce.parent_messaging_session
# samples (2026-07): each turn's `text` is one of
#   (a) HTML prose  — "<p>...</p>" (greetings, consent banners, answers)
#   (b) widget JSON — "{'type':'OPTIONS'|'RICH_TEXT'|'TEXT','payload':{...}}"
#       using SINGLE quotes (invalid strict JSON). OPTIONS = UI control
#       (noise); RICH_TEXT/TEXT carry the agent's substantive answer.
#   (c) plain text  — short user replies ("No", "How can I learn ...")

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]*\n[ \t]*")
# Unicode "mathematical bold/sans" styling Salesforce uses for emphasis —
# fold back to ASCII so the judge reads clean text.
_STYLED_OFFSETS = [
    (0x1D400, 0x41), (0x1D41A, 0x61),   # bold A-Z / a-z
    (0x1D5A0, 0x41), (0x1D5BA, 0x61),   # sans A-Z / a-z
    (0x1D5D4, 0x41), (0x1D5EE, 0x61),   # sans-bold A-Z / a-z
]


def _defancy(s: str) -> str:
    out = []
    for ch in s:
        cp = ord(ch)
        mapped = ch
        for base, ascii_base in _STYLED_OFFSETS:
            if base <= cp < base + 26:
                mapped = chr(ascii_base + (cp - base))
                break
        out.append(mapped)
    return "".join(out)


def _strip_html(s: str) -> str:
    """HTML → readable text. Preserves list/paragraph breaks, drops tags,
    unescapes entities, folds Salesforce's fancy-unicode emphasis."""
    if not s:
        return ""
    import html as _html
    # Preserve structure: turn block/list boundaries into newlines/bullets.
    s = re.sub(r"(?i)</(p|div|li|ul|ol|br|tr)>", "\n", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n• ", s)
    s = _TAG_RE.sub("", s)
    s = _html.unescape(s)
    s = _defancy(s)
    s = _WS_RE.sub("\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _loads_lenient(s: str) -> Optional[dict]:
    """Parse a widget payload that may use single quotes (invalid JSON).
    Tries strict JSON first, then a single→double quote swap, then
    ast.literal_eval as a last resort. Returns dict or None."""
    for cand in (s,):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    # Quote swap only when it looks like the single-quote widget shape.
    if "'" in s and '"' not in s[:30]:
        try:
            v = json.loads(s.replace("'", '"'))
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    try:
        import ast
        v = ast.literal_eval(s)
        return v if isinstance(v, dict) else None
    except (ValueError, SyntaxError):
        return None


def _widget_type(t: str) -> str:
    wtype_m = re.search(r"['\"]type['\"]\s*:\s*['\"]([A-Z_]+)['\"]", t)
    return (wtype_m.group(1).upper() if wtype_m else "")


def _widget_body_from_payload(t: str) -> Optional[str]:
    w = _loads_lenient(t)
    if isinstance(w, dict) and isinstance(w.get("payload"), dict):
        p = w["payload"]
        return p.get("content") or p.get("text")
    m = re.search(
        r"['\"](?:content|text)['\"]\s*:\s*['\"](.*)['\"]\s*\}\s*\}\s*$",
        t, re.DOTALL,
    )
    return m.group(1) if m else None


def _normalize_widget_text(t: str) -> Optional[str]:
    wtype = _widget_type(t)
    if wtype == "OPTIONS":
        return None
    body = _widget_body_from_payload(t)
    if body:
        return _strip_html(str(body)) or None
    return None


def normalize_agentforce_text(text: str) -> Optional[str]:
    """Return the human-readable body of one Agentforce message `text`,
    or None if the message is pure UI control (drop it).

      - HTML          → stripped prose
      - RICH_TEXT/TEXT widget → unwrapped payload content/text (stripped)
      - OPTIONS widget → None (control card; the chosen option shows up
        as the user's next turn anyway)
      - plain text     → returned as-is
    """
    if not isinstance(text, str):
        return None
    t = text.strip()
    if not t:
        return None
    if t.startswith("{") and "type" in t[:40]:
        return _normalize_widget_text(t)
    if "<" in t and ">" in t:
        return _strip_html(t) or None
    return t


def _classify(role_token: str) -> str:
    """Map a raw role token to 'agent' | 'user' | 'drop' | 'unknown'."""
    t = (role_token or "").strip().lower()
    if not t:
        return "unknown"
    if t in _DROP_ROLE_TOKENS:
        return "drop"
    # Exact then substring match (substring catches "service_agent" etc.)
    if t in _AGENT_ROLE_TOKENS or any(tok in t for tok in _AGENT_ROLE_TOKENS):
        return "agent"
    if t in _USER_ROLE_TOKENS or any(tok in t for tok in _USER_ROLE_TOKENS):
        return "user"
    return "unknown"


def _safe_parse(s: str) -> Any:
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    if not s or s[0] not in "[{":
        return None
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return None


def _content_part_to_str(part: Any) -> Optional[str]:
    if isinstance(part, str):
        return part
    if isinstance(part, dict):
        for key in _CONTENT_KEYS:
            val = part.get(key)
            if isinstance(val, str):
                return val
    return None


def _content_list_to_str(content: list) -> str:
    parts = []
    for part in content:
        text = _content_part_to_str(part)
        if text:
            parts.append(text)
    return "\n".join(parts).strip()


def _content_dict_to_str(content: dict) -> str:
    for key in _CONTENT_KEYS:
        val = content.get(key)
        if isinstance(val, str):
            return val.strip()
    return str(content).strip()


def _content_to_str(content: Any) -> str:
    """Turns can carry content as str, list-of-parts, or nested dict."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return _content_list_to_str(content)
    if isinstance(content, dict):
        return _content_dict_to_str(content)
    return str(content).strip()


def _is_magneto_trace(parsed: Any) -> bool:
    if not isinstance(parsed, dict):
        return False
    return (
        "smol_agent_results" in parsed
        or "smol_agent_collections" in parsed
        or "smol_agent_codes" in parsed
    )


def _structured_transcript_has_roles(turns: list) -> bool:
    for turn in turns[:8]:
        if not isinstance(turn, dict):
            continue
        role = _first(turn, _ROLE_KEYS)
        if role and _classify(str(role)) in ("agent", "user"):
            return True
    return False


def _plaintext_speakers_from_text(text: str) -> list[str]:
    speakers: list[str] = []
    for line in text.splitlines():
        match = _LINE_RE.match(line)
        if match:
            speakers.append(match.group("speaker").strip())
    return speakers


def _plaintext_transcript_detected(raw_response: str) -> bool:
    if not isinstance(raw_response, str) or "\n" not in raw_response:
        return False
    speakers = _plaintext_speakers_from_text(raw_response)
    classes = {_classify(s) for s in speakers}
    return "agent" in classes and ("user" in classes or len(speakers) >= 2)


def _first(d: dict, keys: tuple) -> Optional[Any]:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


class AgentforceChatAdapter(BaseTraceAdapter):
    name = "agentforce_chat"

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------
    def detect(self, raw_request: str, raw_response: str) -> bool:
        """Recognize a Salesforce/Agentforce chat transcript.

        The importer places the `Chat_Transcript__c` value into
        `raw_response`; `raw_request` carries a small JSON envelope with
        `source: "agentforce_messaging_session"` (see the importer). We
        accept EITHER signal so the adapter also works when a transcript
        is handed in directly (tests, ad-hoc imports).
        """
        # 1. Explicit source marker from the importer envelope.
        env = _safe_parse(raw_request)
        if isinstance(env, dict) and env.get("source") == "agentforce_messaging_session":
            return True

        resp_probe = _safe_parse(raw_response)
        if _is_magneto_trace(resp_probe):
            return False

        if not raw_response:
            return False

        parsed = _safe_parse(raw_response)
        turns = self._locate_turns(parsed)
        if turns and _structured_transcript_has_roles(turns):
            return True

        return _plaintext_transcript_detected(raw_response)

    # ------------------------------------------------------------------
    # Turn location + plain-text parsing
    # ------------------------------------------------------------------
    def _locate_turns(self, parsed: Any) -> list:
        """Return the list of turn objects from a parsed transcript, or []."""
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            for k in _ARRAY_KEYS:
                v = parsed.get(k)
                if isinstance(v, list) and v:
                    return v
        return []

    def _plaintext_speakers(self, text: str) -> list[str]:
        out = []
        for line in text.splitlines():
            m = _LINE_RE.match(line)
            if m:
                out.append(m.group("speaker").strip())
        return out

    def _plaintext_turns(self, text: str) -> list[tuple[str, str]]:
        """Return [(speaker, message), ...] from a plain-text transcript.
        Continuation lines (no Speaker:) are appended to the prior turn."""
        turns: list[list[str]] = []
        for line in text.splitlines():
            m = _LINE_RE.match(line)
            if m:
                turns.append([m.group("speaker").strip(), m.group("msg").strip()])
            elif turns and line.strip():
                turns[-1][1] += "\n" + line.strip()
        return [(s, msg) for s, msg in turns if msg]

    def _plaintext_speakers(self, text: str) -> list[str]:
        return _plaintext_speakers_from_text(text)

    def _normalize_dict_turn(self, turn: dict) -> Optional[dict]:
        role = str(_first(turn, _ROLE_KEYS) or "")
        cls = _classify(role)
        if cls == "drop":
            return None
        raw_text = _content_to_str(_first(turn, _CONTENT_KEYS))
        if not raw_text:
            return None
        text = normalize_agentforce_text(raw_text)
        if not text:
            return None
        return {"cls": cls, "speaker": role, "text": text}

    def _normalize_dict_turns(self, turns: list) -> list[dict]:
        norm: list[dict] = []
        for t in turns:
            if not isinstance(t, dict):
                if isinstance(t, str) and t.strip():
                    norm.append({"cls": "unknown", "speaker": "", "text": t.strip()})
                continue
            normalized = self._normalize_dict_turn(t)
            if normalized:
                norm.append(normalized)
        return norm

    def _normalize_plaintext_turns(self, raw_response: str) -> list[dict]:
        norm: list[dict] = []
        for speaker, msg in self._plaintext_turns(raw_response):
            cls = _classify(speaker)
            if cls == "drop":
                continue
            norm.append({"cls": cls, "speaker": speaker, "text": msg})
        return norm

    def _normalize_turns(self, _raw_request: str, raw_response: str) -> list[dict]:
        """Return ordered [{'cls': agent|user|unknown, 'speaker': str,
        'text': str}] regardless of source encoding. Drops routing noise.
        """
        parsed = _safe_parse(raw_response)
        turns = self._locate_turns(parsed)
        if turns:
            norm = self._normalize_dict_turns(turns)
            if norm:
                return norm
        if isinstance(raw_response, str):
            return self._normalize_plaintext_turns(raw_response)
        return []

    # ------------------------------------------------------------------
    # Extraction
    # ------------------------------------------------------------------
    def extract_user_question(self, raw_request: str, raw_response: str) -> str:
        """The driving ask.

        Real Agentforce sessions put the actual question in the
        transcript's top-level `title` field; the first *user* turn is
        often just a consent-button reply ("Yes"/"No"). So prefer
        `title`, then the first substantive user turn (skipping bare
        yes/no), then any first turn, then a request-envelope hint.
        """
        parsed = _safe_parse(raw_response)
        if isinstance(parsed, dict):
            title = (parsed.get("title") or "").strip()
            # Ignore obvious junk titles ("hgflkj") only if very short &
            # non-alpha-word; otherwise trust it.
            if title and len(title) >= 3:
                return title

        turns = self._normalize_turns(raw_request, raw_response)
        _TRIVIAL = {"yes", "no", "ok", "okay", "sure", "yep", "nope", "thanks"}
        for t in turns:
            if t["cls"] == "user" and t["text"].strip().lower() not in _TRIVIAL:
                return t["text"]
        for t in turns:
            if t["cls"] == "user":
                return t["text"]
        if turns:
            return turns[0]["text"]
        env = _safe_parse(raw_request)
        if isinstance(env, dict):
            return _content_to_str(_first(env, _CONTENT_KEYS)) or ""
        return ""

    def extract_agent_output(self, raw_request: str, raw_response: str) -> AgentOutput:
        out = AgentOutput()
        turns = self._normalize_turns(raw_request, raw_response)
        if not turns:
            # Last resort: treat the whole response as the answer so the
            # trace isn't silently empty.
            if isinstance(raw_response, str) and raw_response.strip():
                out.final_answer = raw_response.strip()[:12000]
                out.notes.append("agentforce_chat: no parseable turns; used raw transcript")
            return out

        # final_answer = last agent-side message. If none classified as
        # agent, take the last message overall (better than nothing) and
        # note the ambiguity.
        agent_turns = [t for t in turns if t["cls"] == "agent"]
        if agent_turns:
            out.final_answer = agent_turns[-1]["text"]
        else:
            out.final_answer = turns[-1]["text"]
            out.notes.append("agentforce_chat: no turn classified as agent; used last turn")

        # user_context = concatenated user turns (what the customer wanted).
        user_turns = [t for t in turns if t["cls"] == "user"]
        if user_turns:
            out.user_context = "\n".join(f"- {t['text']}" for t in user_turns)

        # Full dialogue as ordered evidence — the judge reads the whole
        # session but final_answer stays first via render_for_judge().
        dialogue_lines = []
        for t in turns:
            tag = {"agent": "AGENT", "user": "USER"}.get(t["cls"], (t["speaker"] or "?").upper())
            dialogue_lines.append(f"{tag}: {t['text']}")
        out.tool_outputs.append({
            "name": "chat_transcript",
            "content": "\n".join(dialogue_lines),
        })

        out.notes.append(
            f"agentforce_chat: {len(turns)} turns "
            f"({len(agent_turns)} agent / {len(user_turns)} user)"
        )
        return out
