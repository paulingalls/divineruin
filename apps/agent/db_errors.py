"""Database error handling utilities."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

from livekit.agents.llm import ToolError

import conditions

logger = logging.getLogger("divineruin.db_errors")

T = TypeVar("T")


def validated_player_conditions(player: dict, player_id: str) -> list[dict]:
    """Validate a player's stored conditions at a tool boundary, raising a DM-narratable ToolError
    on a corrupt row (M4.4 story-008, concern 988e3e4f55ea).

    Tolerates a JSON-null value (``conditions`` can be stored null) and returns the validated list.
    The shared guard for every read site that feeds conditions into get_condition_effects — combat
    START load and the out-of-combat skill/save/discover resolvers — so a corrupt row fails loud
    with a friendly message instead of a raw KeyError deep in the resolver."""
    try:
        return conditions.validate_conditions(player.get("conditions") or [])
    except ValueError as e:
        raise ToolError(f"Player '{player_id}' has corrupt stored conditions: {e}") from e


class DatabaseError(Exception):
    """Base exception for database errors that should be communicated to the player."""

    def __init__(self, message: str, user_message: str, operation: str):
        super().__init__(message)
        self.user_message = user_message
        self.operation = operation


class DatabaseConnectionError(DatabaseError):
    """Database connection failed."""

    def __init__(self, operation: str, original_error: Exception):
        super().__init__(
            f"Database connection failed during {operation}: {original_error}",
            "I'm having trouble accessing the game data right now. Please try again in a moment.",
            operation,
        )
        self.original_error = original_error


class DatabaseTimeoutError(DatabaseError):
    """Database query timed out."""

    def __init__(self, operation: str, original_error: Exception):
        super().__init__(
            f"Database query timed out during {operation}: {original_error}",
            "That's taking longer than expected. Let me try again...",
            operation,
        )
        self.original_error = original_error


class DatabaseNotFoundError(DatabaseError):
    """Required data not found in database."""

    def __init__(self, operation: str, entity_type: str, entity_id: str):
        super().__init__(
            f"Required {entity_type} '{entity_id}' not found during {operation}",
            f"I can't find that {entity_type} in my records. Something may have gone wrong.",
            operation,
        )
        self.entity_type = entity_type
        self.entity_id = entity_id


class DatabaseIntegrityError(DatabaseError):
    """Database constraint violation or data integrity issue."""

    def __init__(self, operation: str, original_error: Exception):
        super().__init__(
            f"Database integrity error during {operation}: {original_error}",
            "Something unexpected happened with the game data. Let me help you recover from this.",
            operation,
        )
        self.original_error = original_error


async def with_db_error_handling(
    operation: str,
    db_call: Callable[[], Any],
    *,
    allow_none: bool = False,
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> Any:
    """
    Execute a database call with comprehensive error handling.

    Args:
        operation: Human-readable operation name (e.g., "get_player", "update_inventory")
        db_call: Async callable that performs the database operation
        allow_none: If True, None return is acceptable; if False, raises DatabaseNotFoundError
        entity_type: Type of entity being queried (for error messages)
        entity_id: ID of entity being queried (for error messages)

    Returns:
        Result of db_call

    Raises:
        DatabaseError: One of the specific database error types
    """
    try:
        result = await db_call()

        # Check for None when it's not allowed
        if result is None and not allow_none:
            if entity_type and entity_id:
                raise DatabaseNotFoundError(operation, entity_type, entity_id)
            else:
                raise DatabaseNotFoundError(operation, "data", "unknown")

        return result

    except DatabaseError:
        # Re-raise our custom errors
        raise

    except TimeoutError as e:
        logger.error("Database timeout in %s: %s", operation, e, exc_info=True)
        raise DatabaseTimeoutError(operation, e) from e

    except ConnectionError as e:
        logger.error("Database connection error in %s: %s", operation, e, exc_info=True)
        raise DatabaseConnectionError(operation, e) from e

    except Exception as e:
        # Catch-all for unexpected errors
        logger.error("Unexpected database error in %s: %s", operation, e, exc_info=True)
        raise DatabaseIntegrityError(operation, e) from e


class DatabaseToolError(ToolError):
    """A failed database operation with a DM-facing message."""


def db_tool(func: Callable[..., Any]) -> Callable[..., Any]:
    """
    Decorator for tool functions that handles database errors by raising ToolError.

    Wraps the tool function to catch DatabaseError/Timeout/Connection exceptions and
    re-raise them as ToolError (ADR 0002) so the framework surfaces the user-facing
    message to the LLM, which communicates it to the player in character.

    Usage:
        @db_tool
        async def my_tool(...) -> str:
            # database operations
            return json.dumps({"result": ...})
    """

    @wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return await func(*args, **kwargs)
        except DatabaseError as e:
            logger.warning(
                "Database error in %s: %s (user message: %s)",
                func.__name__,
                e,
                e.user_message,
            )
            raise DatabaseToolError(e.user_message) from e
        except TimeoutError as e:
            logger.error("Database timeout in %s: %s", func.__name__, e, exc_info=True)
            raise DatabaseToolError(DatabaseTimeoutError(func.__name__, e).user_message) from e
        except ConnectionError as e:
            logger.error("Database connection error in %s: %s", func.__name__, e, exc_info=True)
            raise DatabaseToolError(DatabaseConnectionError(func.__name__, e).user_message) from e
        except json.JSONDecodeError as e:
            # A corrupted stored game-data row (json.loads in db_content_queries) is a DATA
            # error, not a programming bug — surface a clean ToolError instead of a raw stack.
            # Narrow on JSONDecodeError (not broad ValueError) so logic bugs still fail loud.
            logger.error("Corrupted game data (JSON) in %s: %s", func.__name__, e, exc_info=True)
            raise DatabaseToolError(DatabaseIntegrityError(func.__name__, e).user_message) from e

    return wrapper
