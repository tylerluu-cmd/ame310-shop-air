"""Build mode on the live scene: the parts the player can fit, with their prices, and the changes the scene asks
for.

shop(session) is what the scene's pop-outs and add points offer for a game.BuildSession in its build phase:
every part along the air's path with its catalog options, each with its price and `price_if`, the whole
plant's price if that option were chosen. Every price comes from airlab.catalog (Plan.price() of the changed
plan), so the scene never adds prices up itself. The parts Build mode adds (a second stage, an intercooler, a
second tank, a regulator, more tools) have prices that are game rules, as catalog.py says.

apply(session, change) turns one request from the scene into a new catalog.Plan and hands it to the session.
The request is a small dict with an "action" (see ACTIONS); its values are checked here and by catalog.Plan,
whose errors (airlab.game.GameError) the live screen shows to the player.
"""
from airlab import catalog, game
from airlab.catalog import Plan

ACTIONS = ("set", "stages", "tank", "add_tank", "remove_tank", "regulator", "tool", "add_tool", "remove_tool")
NEW_TANK_WALL = "bare"          # a receiver added on the scene starts with a bare wall (changed in its pop-out)


def _option(o, plan_if: Plan, **extra) -> dict:
    return dict(key=o.key, name=o.name, note=o.note, price=o.price, price_if=plan_if.price(), **extra)


def _tool(t, plan_if: Plan) -> dict:
    return dict(key=t.key, name=t.name, note=t.note, price=t.price, demand=t.demand, P_min=t.P_min,
                price_if=plan_if.price())


def shop(session) -> dict:
    """Everything the build pop-outs offer for this plan (see the module docstring); {} once the run started."""
    if not isinstance(session, game.BuildSession) or session.phase != "build":
        return {}
    plan = session.build
    w = plan.with_option
    tanks = list(plan.tanks)

    def with_tank(i, tank=None, wall=None):
        new = list(tanks)
        new[i] = (tank or new[i][0], wall or new[i][1])
        return w("tanks", tuple(new))

    out = dict(
        plan=plan.as_dict(), price=plan.price(), budget=session.budget, over=session.over_budget,
        max_tanks=catalog.MAX_TANKS, max_tools=catalog.MAX_TOOLS,
        size=[_option(o, w("size", o.key)) for o in catalog.CATALOG["size"]],
        grade=[_option(o, w("grade", o.key)) for o in catalog.CATALOG["grade"]],
        aftercooler=[_option(o, w("aftercooler", o.key)) for o in catalog.CATALOG["cooler"]],
        # a second stage comes with its intercooler choice; price_if is the plant with both
        second_stage=dict(price=next(o.price for o in catalog.STAGE_OPTIONS if o.key == "two"),
                          note=next(o.note for o in catalog.STAGE_OPTIONS if o.key == "two"),
                          one_stage_price_if=w("stages", 1).price()),
        intercooler=[_option(o, w("stages", 2).with_option("intercooler", o.key))
                     for o in catalog.INTERCOOLER_OPTIONS],
        tanks=[dict(index=i, removable=len(tanks) > 1,
                    tank=[_option(o, with_tank(i, tank=o.key)) for o in catalog.CATALOG["tank"]],
                    wall=[_option(o, with_tank(i, wall=o.key)) for o in catalog.CATALOG["wall"]])
               for i in range(len(tanks))],
        add_tank=([_option(o, w("tanks", (*tanks, (o.key, NEW_TANK_WALL)))) for o in catalog.CATALOG["tank"]]
                  if len(tanks) < catalog.MAX_TANKS else []),
        regulator=dict(price=catalog.REGULATOR_PRICE, fitted=plan.regulator,
                       price_if=w("regulator", not plan.regulator).price()),
        tools=[dict(index=i, removable=len(plan.tools) > 1,
                    options=[_tool(t, w("tools", plan.tools[:i] + (t.key,) + plan.tools[i + 1:]))
                             for t in catalog.TOOLS])
               for i in range(len(plan.tools))],
        add_tool=([_tool(t, w("tools", (*plan.tools, t.key))) for t in catalog.TOOLS]
                  if len(plan.tools) < catalog.MAX_TOOLS else []),
    )
    return out


def _index(value, n: int) -> int:
    i = value.get("index")
    if not (isinstance(i, int) and not isinstance(i, bool) and 0 <= i < n):
        raise game.InvalidOption("That part is not on the plant.")
    return i


def apply(session, change: dict) -> None:
    """Fit, change or remove one part of the session's plan, as the scene asked (build phase only)."""
    action = change.get("action")
    if action not in ACTIONS:
        raise game.InvalidOption("Unknown change to the plant.")
    plan: Plan = session.build
    tanks, tools = list(plan.tanks), list(plan.tools)
    opened = list(session.operator["tools_open"])
    if action == "set":
        part = change.get("part")
        if part not in ("size", "grade", "aftercooler", "intercooler"):
            raise game.InvalidOption("That part cannot be set here.")
        new = plan.with_option(part, change.get("key"))
    elif action == "stages":
        n = change.get("n")
        if n not in (1, 2) or isinstance(n, bool):
            raise game.InvalidOption("The compressor has one or two stages.")
        new = plan.with_option("stages", n)
        if n == 2 and change.get("intercooler") is not None:
            new = new.with_option("intercooler", change["intercooler"])
    elif action == "tank":
        i = _index(change, len(tanks))
        tanks[i] = (change.get("tank") or tanks[i][0], change.get("wall") or tanks[i][1])
        new = plan.with_option("tanks", tuple(tanks))
    elif action == "add_tank":
        new = plan.with_option("tanks", (*tanks, (change.get("tank"), NEW_TANK_WALL)))
    elif action == "remove_tank":
        i = _index(change, len(tanks))
        new = plan.with_option("tanks", tuple(t for k, t in enumerate(tanks) if k != i))
    elif action == "regulator":
        new = plan.with_option("regulator", change.get("fitted") is True)
    elif action == "tool":
        i = _index(change, len(tools))
        tools[i] = change.get("key")
        new = plan.with_option("tools", tuple(tools))
    elif action == "add_tool":
        new = plan.with_option("tools", (*tools, change.get("key")))
        opened.append(False)
    else:                                        # remove_tool: the other tools keep their own triggers
        i = _index(change, len(tools))
        new = plan.with_option("tools", tuple(t for k, t in enumerate(tools) if k != i))
        opened = [o for k, o in enumerate(opened) if k != i]
    session.set_plan(new)
    if len(opened) == len(new.tools) and opened != session.operator["tools_open"]:
        session.set_controls(tools_open=opened)
