"""Who gets the graphics card next. No clock and no network: callers pass in both."""

from dataclasses import dataclass


@dataclass(eq=False)
class Ticket:
    """One piece of work, such as a chat message or an image job."""

    engine: str
    arrived: float
    model: str | None = None


@dataclass(frozen=True)
class Workload:
    """Work an engine knows about from its own queue, whether or not it has asked for the card."""

    running: int = 0
    queued: int = 0


@dataclass(frozen=True)
class Admit:
    tickets: tuple[Ticket, ...]


@dataclass(frozen=True)
class SwitchTo:
    ticket: Ticket


@dataclass(frozen=True)
class Wait:
    look_again: bool = False
    """True when the holder's own queue is the reason, because nobody announces changes to it."""


type Decision = Admit | SwitchTo | Wait


class Line:
    """One line for every engine.

    The engine with the card keeps it while it has work. Once another engine has waited longer
    than `patience_s`, the card moves on after the work that is already running.
    """

    def __init__(self, patience_s: float) -> None:
        self._patience_s = patience_s
        self.holder: str | None = None
        self.running: list[Ticket] = []
        self.waiting: list[Ticket] = []
        self._held_since = 0.0
        self._served = False

    def join(self, ticket: Ticket) -> None:
        self.waiting.append(ticket)

    def leave(self, ticket: Ticket) -> None:
        for tickets in (self.running, self.waiting):
            if ticket in tickets:
                tickets.remove(ticket)

    def start(self, ticket: Ticket) -> None:
        self.waiting.remove(ticket)
        self.running.append(ticket)
        self._served = True

    def give_card_to(self, engine: str | None, now: float) -> None:
        self.holder = engine
        self._held_since = now
        self._served = False

    def waiting_for(self, engine: str | None) -> tuple[Ticket, ...]:
        return tuple(t for t in self.waiting if t.engine == engine)

    @property
    def could_switch(self) -> bool:
        """Whether the holder's own queue matters for the next decision."""
        return not self.running and self._next_in_line() is not None

    def decide(self, now: float, workload: Workload) -> Decision:
        mine = self.waiting_for(self.holder)
        other = self._next_in_line()
        if other is None:
            return Admit(mine) if mine else Wait()
        time_is_up = self._served and self._waited(other, now) >= self._patience_s
        if mine and not time_is_up:
            return Admit(mine)
        if self.running:
            return Wait()
        # A job that waits for its turn is also "running" in its engine's own queue.
        if workload.running > len(mine) or (workload.queued and not time_is_up):
            return Wait(look_again=True)
        return SwitchTo(other)

    def _next_in_line(self) -> Ticket | None:
        return next((t for t in self.waiting if t.engine != self.holder), None)

    def _waited(self, ticket: Ticket, now: float) -> float:
        # Counted from the last switch at the earliest, so every engine gets a fair stretch.
        return now - max(ticket.arrived, self._held_since)
