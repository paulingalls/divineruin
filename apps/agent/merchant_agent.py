from livekit.agents.llm import ChatContext

from base_agent import BaseGameAgent
from merchant_tools import collect_consignment, conclude_trade, query_merchant_inventory, query_merchant_ledger
from prompt_world import prompts
from purchase_item import purchase_item
from query_tools import query_info
from sell_item import sell_item

MERCHANT_TOOLS = [
    sell_item,
    purchase_item,
    query_info,
    query_merchant_inventory,
    query_merchant_ledger,
    collect_consignment,
    conclude_trade,
]


class MerchantAgent(BaseGameAgent):
    """Guide the player through browsing and trade with a present merchant."""

    def __init__(
        self,
        chat_ctx: ChatContext | None = None,
        *,
        entry_location_id: str | None = None,
        entry_npc_ids: frozenset[str] = frozenset(),
    ) -> None:
        self.entry_location_id = entry_location_id
        self.entry_npc_ids = entry_npc_ids
        super().__init__(instructions=prompts().merchant, tools=MERCHANT_TOOLS, chat_ctx=chat_ctx)
