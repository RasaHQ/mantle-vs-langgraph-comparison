"""Bind the reference prompts, signatures and domain operations to native tools."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool
from pydantic import BaseModel

from langgraph_native.prompts import (
    ACCOUNT_ADVISORY,
    BILL_INQUIRY,
    BILL_UNAVAILABLE,
    CARD_ADVISORY,
    CARD_REPLACE,
    CARD_SELECT,
    ORDER_STATUS,
    SIM_MANAGEMENT,
    SUPERVISOR,
)
from langgraph_native.state import (
    ACCOUNT_ADVISORY as ACCOUNT_ID,
)
from langgraph_native.state import (
    BILL_INQUIRY as BILL_ID,
)
from langgraph_native.state import (
    CARD_ADVISORY as CARD_ADVISORY_ID,
)
from langgraph_native.state import (
    CARD_DISAMBIGUATE,
    CardReplace,
)
from langgraph_native.state import (
    CARD_REPLACE as CARD_ID,
)
from langgraph_native.state import (
    ORDER_STATUS as ORDER_ID,
)
from langgraph_native.state import (
    SIM_MANAGEMENT as SIM_ID,
)
from langgraph_native.tooling import (
    SUPERVISOR as SUPERVISOR_NODE,
)
from langgraph_native.tooling import (
    NoArgs,
    ToolSpec,
    cancel_tool,
    cannot_help_tool,
    finish_tool,
    handoff_tool,
    search_tool,
    transfer_back_tool,
)
from langgraph_native.tools import (
    account_advisory,
    card_advisory,
    card_replace,
    card_select,
    order_status,
)
from langgraph_native.tools import sim_management as sim_tools
from langgraph_native.tools.card_replace import GATES as CARD_GATES

from langgraph_native.specialists import (
    _Account, _Card, _CardName, _Fraud, _Incident, _OptionalAccount, _Order,
    _OrderId, _Reason, _Select, _Shipping, _Sim, _Target, _TargetCard, _Transaction,
    _Verdict, _Wallet, _lock_confirm_values, _sim_confirm_values, _transfers,
    _wallet_confirm_values,
)

from .operations import make_tool

BLOCK_FLOW = "block_check"


def _run(function: Any):
    def run(memory: dict, arguments: dict) -> Any:
        return function(memory, **arguments)

    return run


def _spec(
    name: str,
    description: str,
    skill_id: str,
    function: Any,
    schema: type[BaseModel] = NoArgs,
    **extra: Any,
) -> BaseTool:
    return make_tool(
        ToolSpec(
            name=name,
            description=description,
            skill_id=skill_id,
            run=_run(function),
            args_schema=schema,
            **extra,
        )
    )


def _shared(skill_id: str) -> list[BaseTool]:
    return [
        search_tool(),
        finish_tool(skill_id),
        transfer_back_tool(skill_id),
        cancel_tool(skill_id),
    ]


def specialist_policies(mcp_tools: list[BaseTool]) -> dict:
    """The reference prompts, tool declarations and gates shared by native adapters."""
    card_tools = [
        _spec(
            "check_account_eligibility",
            "Check whether the account can have a card replaced.",
            CARD_ID,
            card_replace.check_account_eligibility,
        ),
        _spec(
            "record_reason",
            "Record why the card is being replaced.",
            CARD_ID,
            card_replace.record_reason,
            _Reason,
        ),
        handoff_tool(
            "choose_card",
            "Hand off to card selection. Do not ask which card yourself.",
            CARD_DISAMBIGUATE,
        ),
        _spec(
            "check_card_eligibility",
            "Check whether this card can be replaced.",
            CARD_ID,
            card_replace.check_card_eligibility,
            _Card,
        ),
        _spec(
            "load_recent_transactions",
            "Load the recent charges and show them to the customer.",
            CARD_ID,
            card_replace.load_recent_transactions,
            _Card,
        ),
        _spec(
            "get_transaction_details",
            "Get one charge by its id.",
            CARD_ID,
            card_replace.get_transaction_details,
            _Transaction,
        ),
        _spec(
            "record_transactions_verdict",
            "Record whether the charges look familiar.",
            CARD_ID,
            card_replace.record_transactions_verdict,
            _Verdict,
        ),
        _spec(
            "report_fraudulent_transactions",
            "Report the charges the customer says are not theirs.",
            CARD_ID,
            card_replace.report_fraudulent_transactions,
            _Fraud,
        ),
        _spec(
            "check_damaged_replacement_scope",
            "Check for authorized users on a damaged card.",
            CARD_ID,
            card_replace.check_damaged_replacement_scope,
            _Card,
        ),
        _spec(
            "record_replace_target",
            "Record who needs the damaged card replaced.",
            CARD_ID,
            card_replace.record_replace_target,
            _Target,
        ),
        _spec(
            "record_lock_declined",
            "Record that the customer does not want the card locked.",
            CARD_ID,
            card_replace.record_lock_declined,
        ),
        _spec(
            "lock_card",
            "Lock the card. For a lost or not-received card the tool asks the "
            "customer first; do not ask yourself.",
            CARD_ID,
            card_replace.lock_card,
            _Card,
            confirm="utter_confirm_lock",
            denial="utter_lock_declined",
            confirm_values=_lock_confirm_values,
            confirm_when=card_replace.lock_needs_consent,
            on_decline=lambda memory, args: CardReplace.changes(
                wants_card_locked=False
            ),
        ),
        _spec(
            "check_wallet_eligibility_and_status",
            "Check digital-wallet eligibility for this card.",
            CARD_ID,
            card_replace.check_wallet_eligibility_and_status,
            _Card,
        ),
        _spec(
            "provision_digital_wallet",
            "Offer to add the card to Apple Pay or Google Pay, and add it if "
            "the customer agrees. The tool asks; do not ask yourself.",
            CARD_ID,
            card_replace.provision_digital_wallet,
            _Wallet,
            confirm="utter_offer_wallet",
            denial="utter_wallet_declined",
            confirm_values=_wallet_confirm_values,
            on_decline=lambda memory, args: CardReplace.changes(wallet_declined=True),
            override_answer=lambda text: (
                "yes" if card_replace.named_wallet(text) else None
            ),
            use_answer=lambda args, text: {
                **args,
                "wallet_provider": card_replace.named_wallet(text)
                or args.get("wallet_provider"),
            },
        ),
        _spec(
            "record_wallet_declined",
            "Record that the customer does not want a digital wallet.",
            CARD_ID,
            card_replace.record_wallet_declined,
        ),
        _spec(
            "check_rush_shipping_eligibility",
            "Check whether rush shipping is available.",
            CARD_ID,
            card_replace.check_rush_shipping_eligibility,
            _Card,
        ),
        _spec(
            "record_shipping_type",
            "Record rush or standard shipping.",
            CARD_ID,
            card_replace.record_shipping_type,
            _Shipping,
        ),
        _spec(
            "process_card_replacement",
            "Place the replacement order. Do not ask the customer to confirm first.",
            CARD_ID,
            card_replace.process_card_replacement,
            _Order,
            confirm="utter_confirm_order",
            denial="utter_order_cancelled",
            confirm_values=lambda memory, args: {
                "shipping_type": args["shipping_type"]
            },
        ),
        *_shared(CARD_ID),
    ]
    select_tools = [
        _spec(
            "get_customer_cards",
            "Fetch the customer's cards.",
            CARD_DISAMBIGUATE,
            card_select.get_customer_cards,
        ),
        _spec(
            "select_card",
            "Record the card the customer means and return to the replacement.",
            CARD_DISAMBIGUATE,
            card_select.select_card,
            _Select,
            goto=CARD_ID,
            completes=True,
        ),
        *_shared(CARD_DISAMBIGUATE),
    ]
    advisory_tools = [
        _spec(
            "get_available_cards",
            "List the cards the bank offers.",
            CARD_ADVISORY_ID,
            card_advisory.get_available_cards,
        ),
        _spec(
            "get_card_details",
            "Get fees, rewards, and benefits for one card.",
            CARD_ADVISORY_ID,
            card_advisory.get_card_details,
            _CardName,
        ),
        _spec(
            "get_spending_summary",
            "Get the customer's spending by category.",
            CARD_ADVISORY_ID,
            card_advisory.get_spending_summary,
        ),
        _spec(
            "get_rewards_earned",
            "Get the rewards earned on the current card.",
            CARD_ADVISORY_ID,
            card_advisory.get_rewards_earned,
        ),
        _spec(
            "calculate_rewards_projection",
            "Project rewards on another card from their spending.",
            CARD_ADVISORY_ID,
            card_advisory.calculate_rewards_projection,
            _TargetCard,
        ),
        *_shared(CARD_ADVISORY_ID),
    ]
    account_tools = [
        _spec(
            "get_account_balance",
            "Get one account's balance.",
            ACCOUNT_ID,
            account_advisory.get_account_balance,
            _Account,
        ),
        _spec(
            "get_rate_history",
            "Get the last six months of rate changes.",
            ACCOUNT_ID,
            account_advisory.get_rate_history,
            _Account,
        ),
        _spec(
            "get_interest_rates",
            "Get current interest rates.",
            ACCOUNT_ID,
            account_advisory.get_interest_rates,
            _OptionalAccount,
        ),
        *_shared(ACCOUNT_ID),
    ]
    order_tools = [
        _spec(
            "get_orders",
            "Fetch the customer's recent orders.",
            ORDER_ID,
            order_status.get_orders,
        ),
        _spec(
            "get_order_details",
            "Get tracking and delivery details for one order.",
            ORDER_ID,
            order_status.get_order_details,
            _OrderId,
        ),
        *_shared(ORDER_ID),
    ]
    sim_tools_bound = [
        _spec(
            "record_incident",
            "Record lost or stolen and give the matching advice once.",
            SIM_ID,
            sim_tools.record_incident,
            _Incident,
        ),
        _spec(
            "get_device_recovery_status",
            "Check whether Find My is enabled. Lost devices only.",
            SIM_ID,
            sim_tools.get_device_recovery_status,
        ),
        handoff_tool(
            "start_block_sim",
            "Check the SIM, ask the customer, and block it if they agree.",
            BLOCK_FLOW,
        ),
        _spec(
            "get_device_info",
            "Get the IMEI, serial number, and eSIM support. Speaks them once.",
            SIM_ID,
            sim_tools.get_device_info,
        ),
        _spec(
            "record_sim_type",
            "Record the replacement the customer asked for.",
            SIM_ID,
            sim_tools.record_sim_type,
            _Sim,
        ),
        _spec(
            "order_replacement_sim",
            "Order the recorded replacement SIM. Do not ask to confirm first.",
            SIM_ID,
            sim_tools.order_replacement_sim,
            confirm="utter_confirm_sim_order",
            denial="utter_sim_order_cancelled",
            confirm_values=_sim_confirm_values,
        ),
        *_shared(SIM_ID),
    ]
    bill_names = frozenset(tool.name for tool in mcp_tools)
    return {
        SUPERVISOR_NODE: (None, SUPERVISOR, [*_transfers(), search_tool(), cannot_help_tool()], {}, frozenset()),
        CARD_ID: (CARD_ID, CARD_REPLACE, card_tools, CARD_GATES, frozenset()),
        CARD_DISAMBIGUATE: (CARD_DISAMBIGUATE, CARD_SELECT, select_tools, card_select.GATES, frozenset()),
        CARD_ADVISORY_ID: (CARD_ADVISORY_ID, CARD_ADVISORY, advisory_tools, {}, frozenset()),
        ACCOUNT_ID: (ACCOUNT_ID, ACCOUNT_ADVISORY, account_tools, account_advisory.GATES, frozenset()),
        ORDER_ID: (ORDER_ID, ORDER_STATUS, order_tools, {}, frozenset()),
        SIM_ID: (SIM_ID, SIM_MANAGEMENT, sim_tools_bound, sim_tools.GATES, frozenset()),
        BILL_ID: (
            BILL_ID, BILL_INQUIRY if mcp_tools else f"{BILL_INQUIRY}\n\n{BILL_UNAVAILABLE}",
            [*mcp_tools, *_shared(BILL_ID)], {}, bill_names,
        ),
    }
