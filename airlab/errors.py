"""Errors for invalid player actions. game.py re-exports them (game.GameError and so on); catalog.Plan raises
them too, so a Build-mode plan that cannot be built is reported in the same way as any other invalid action."""


class GameError(Exception):
    """Base class for invalid player actions."""


class EquipmentLocked(GameError):
    """Equipment can only change in the build phase (or in a slot the mission leaves open)."""


class InvalidControl(GameError):
    """A control value out of range, of the wrong type, locked by the mission, or unknown."""


class InvalidOption(GameError):
    """An unknown equipment slot, catalog option or mission."""


class OverBudget(GameError):
    """The run cannot start while the equipment costs more than the budget."""


class WrongPhase(GameError):
    """The action does not apply to the session's current phase."""
