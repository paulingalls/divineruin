import functools
from typing import cast

from livekit.agents import AgentSession, ConversationItemAddedEvent, llm
from livekit.agents.voice import SpeechHandle
from livekit.agents.voice.agent_activity import _SpeechHandleContextVar

from play_event_writer import PlayEventWriter
from session_data import SessionData

_STAGES = (
    "transcription_delay",
    "end_of_turn_delay",
    "on_user_turn_completed_delay",
    "llm_node_ttft",
    "llm_node_ttfs",
    "tts_node_ttfb",
    "playback_latency",
)


def observe_reply_latency(session: AgentSession, userdata: SessionData, writer: PlayEventWriter) -> None:
    @session.on("conversation_item_added")
    def on_item(event: ConversationItemAddedEvent) -> None:
        message = event.item
        if not isinstance(message, llm.ChatMessage) or message.role != "user":
            return
        # The emitting task can be scheduling a turn while another handle owns playout.
        handle = _SpeechHandleContextVar.get(None)
        if handle is None or handle.input_details.modality != "audio":
            return
        handle.add_done_callback(
            functools.partial(
                _record_reply,
                writer,
                userdata.acting_player_id,
                type(session.current_agent).__name__,
                message.metrics,
                session.output.audio is not None,
            )
        )


def _record_reply(
    writer: PlayEventWriter,
    player_id: str,
    agent_type: str,
    user_metrics: llm.MetricsReport,
    has_audio_output: bool,
    handle: SpeechHandle,
) -> None:
    data: dict = {"agent_type": agent_type}
    metrics = dict(user_metrics)
    # LiveKit also timestamps the first text token when the reply has no audio output.
    for item in handle.chat_items if has_audio_output else ():
        if isinstance(item, llm.ChatMessage) and item.role == "assistant" and "started_speaking_at" in item.metrics:
            metrics.update(item.metrics)
            # Not the SDK's e2e_latency: another speech during a tool wait replaces its session-wide stop time.
            if (stopped := user_metrics.get("stopped_speaking_at")) is None:
                data["outcome"] = "unmeasured"
            else:
                data.update(outcome="spoken", duration_ms=(item.metrics["started_speaking_at"] - stopped) * 1000)
            break
    else:
        if not handle.interrupted:
            return
        data["outcome"] = "interrupted"

    data["stages_ms"] = {stage: cast(float, metrics[stage]) * 1000 for stage in _STAGES if stage in metrics}
    writer.submit(player_id, "latency", data)
