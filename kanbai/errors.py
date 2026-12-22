"""Exception types raised across kanbai."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Card


class KanbaiError(Exception):
    """Base class for all recoverable kanbai errors (shown to the user as a message)."""


class BoardNotFoundError(KanbaiError):
    """Raised when no `.kanbai/` board can be found from the current directory."""

    def __init__(self) -> None:
        super().__init__("No kanbai board found. Run `kanbai init` in your project root first.")


class CardNotFoundError(KanbaiError):
    """Raised when a card id cannot be resolved on the board."""

    def __init__(self, card_id: str) -> None:
        self.card_id = card_id
        super().__init__(f"No card found with id '{card_id}'.")


class ColumnNotFoundError(KanbaiError):
    """Raised when a column name is not part of the board configuration."""

    def __init__(self, column: str, columns: list[str]) -> None:
        self.column = column
        super().__init__(f"Unknown column '{column}'. Valid columns: {', '.join(columns)}.")


class InvalidPriorityError(KanbaiError):
    """Raised when a priority value is not one of low / medium / high."""

    def __init__(self, value: str) -> None:
        self.value = value
        super().__init__(f"Invalid priority '{value}'. Use one of: low, medium, high.")


class InvalidTypeError(KanbaiError):
    """Raised when a card type is not one of the board's configured types."""

    def __init__(self, value: str, valid_types: list[str]) -> None:
        self.value = value
        super().__init__(f"Invalid type '{value}'. Use one of: {', '.join(valid_types)}.")


class CardsInReviewError(KanbaiError):
    """Raised when closing the sprint is blocked by cards still awaiting approval."""

    def __init__(self, count: int) -> None:
        self.count = count
        noun = "card" if count == 1 else "cards"
        super().__init__(
            f"{count} {noun} still in review — approve or move them before closing the sprint."
        )


class PendingNoticesError(KanbaiError):
    """Raised when closing the sprint is blocked by done cards whose notice was not passed on."""

    def __init__(self, cards: Sequence[Card]) -> None:
        self.cards = list(cards)
        noun = "card has" if len(self.cards) == 1 else "cards have"
        lines = [f"{len(self.cards)} done {noun} a pending notice — pass it on before closing:"]
        lines += [f"  {card.id} {card.title}: {card.notice}" for card in self.cards]
        lines.append("Then run `kanbai edit <id> --notice-sent` for each one.")
        super().__init__("\n".join(lines))


class HubAlreadyRunningError(KanbaiError):
    """Raised by `kanbai hub start` when the hub daemon is already running."""

    def __init__(self, pid: int, host: str, port: int) -> None:
        self.pid = pid
        super().__init__(
            f"Hub already running (pid {pid}) at http://{host}:{port}. "
            "Stop it first with `kanbai hub stop`."
        )


class HubNotRunningError(KanbaiError):
    """Raised by `kanbai hub stop` when there is no running hub daemon."""

    def __init__(self) -> None:
        super().__init__("Hub is not running. Start it with `kanbai hub start`.")


class HubPersistError(KanbaiError):
    """Raised by `kanbai hub start --persist` when the hub can't be set to survive a reboot."""


class RemoteAPIError(KanbaiError):
    """Raised by `RemoteBoard` when the hosted API is unreachable or returns an error.

    ``status_code`` is ``None`` for network-level failures (DNS, connection refused,
    timeout) that never got an HTTP response at all.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


class HostUnreachableError(RemoteAPIError):
    """The hosted server could not be reached: a network failure (DNS, refused, timeout) or a
    non-API reply (e.g. a VPN/firewall/proxy block page) instead of the API's JSON.

    Every board on the same server will fail the same way, so batch operations can skip them.
    """
