"""Who is out there, what you can fly and what you can bolt onto it. Numbers only, no behaviour."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple

SENSORS, SHIELDS, ENGINES, GUNS = range(4)
SYSTEM_NAMES = ("Sensors", "Shields", "Engines", "Guns")
SYSTEM_SHORT = ("Sens", "Shld", "Eng", "Guns")
SYSTEM_LINES = ("Hγ 434 nm", "O III 501 nm", "Na 589 nm", "Hα 656 nm")
MAX_PIPS = 4

# What each system does at 0..5 pips. The fifth column is only reached with an overdriven bus.
FIRE_RATE = (0.34, 0.66, 1.0, 1.38, 1.75, 2.0)
COOLING = (0.40, 0.70, 1.0, 1.45, 1.95, 2.3)
SHIELD_REGEN = (0.0, 1.6, 4.0, 9.0, 15.0, 19.0)
SHIELD_CAP = (0.35, 0.72, 1.0, 1.2, 1.4, 1.55)
SHIP_SPEED = (4.6, 6.8, 8.4, 9.8, 11.2, 12.4)
DASH_TIME = (0.0, 3.0, 2.1, 1.5, 1.1, 0.9)          # seconds to recharge; 0 means no dash
WARNING = (0.30, 0.52, 0.76, 1.08, 1.45, 1.8)        # seconds of landing marks before impact
LOCK_TIME = (0.0, 1.5, 0.95, 0.6, 0.4, 0.3)         # 0 means seekers cannot lock
REGEN_DELAY = 2.3                                   # seconds without a hit before the shield recovers
# How each sector scales hostile hull, rate of fire and damage.
TOUGHNESS = (1.6, 2.3, 3.1, 3.8, 4.5, 5.2)
TEMPO = (1.5, 1.85, 2.2, 2.4, 2.6, 2.8)            # how often they fire
HARM = (2.5, 3.1, 3.7, 4.2, 4.7, 5.2)
CRITICAL = (1.0, 1.0, 1.15, 1.32, 1.5, 1.62)        # damage when the shot is dead centre


@dataclass(frozen=True)
class Hull:
    id: str
    name: str
    line: str
    hull: float
    shield: float
    damage: float
    interval: float
    heat: float
    seekers: int
    nova: float
    pips: Tuple[int, int, int, int]
    trait: str


HULLS: Dict[str, Hull] = {h.id: h for h in (
    Hull("vanguard", "Vanguard", "Patrol cutter. Good at everything, best at nothing.",
         100, 50, 1.0, 0.165, 8.5, 3, 7, (2, 2, 2, 2), "Rerouting power is instant"),
    Hull("wraith", "Wraith", "Courier with the plating stripped out.",
         70, 36, 1.35, 0.150, 10.0, 2, 6, (1, 1, 3, 3), "Dashing fires a free volley"),
    Hull("aegis", "Aegis", "Salvage tug. Slow to turn and hard to kill.",
         130, 72, 1.15, 0.215, 9.5, 4, 11, (2, 3, 1, 2), "Nova also restores 20 shield"),
)}


@dataclass(frozen=True)
class Kind:
    id: str
    name: str
    faction: str
    hp: float
    radius: float
    score: int
    cost: int               # what it takes out of an encounter's budget
    speed: float
    tactic: str = ""


@dataclass(frozen=True)
class Faction:
    id: str
    name: str
    line: str
    tactic: str
    answer: str


FACTIONS: Dict[str, Faction] = {f.id: f for f in (
    Faction("wreckers", "Wreckers", "Salvage crews who stopped waiting for things to break.",
            "They dive, fire at where you are and break off when you aim at them. Hookships steal salvage and run.",
            "Power to guns. Kill them on the way in and shoot the thief first."),
    Faction("line", "The Line", "A navy that kept its orders after it lost its country.",
            "They hold formation and fire one volley together. A Warden shields every ship in the formation but itself.",
            "Power to sensors. Read the gap in the volley, then break the Warden."),
    Faction("choir", "The Choir", "Machines that learned to fly by copying whoever they met.",
            "They fire at where you will be. Leeches knock out power. Kill one Mote and the charge jumps to the next.",
            "Power to engines. Change direction late and let the swarm chain."),
)}

KINDS: Dict[str, Kind] = {k.id: k for k in (
    Kind("jackal", "Jackal", "wreckers", 3.0, 1.15, 100, 2, 17.0, "Dives, fires three, breaks off"),
    Kind("hookship", "Hookship", "wreckers", 4.5, 1.2, 160, 3, 13.0, "Steals drifting salvage"),
    Kind("bruiser", "Bruiser", "wreckers", 15.0, 1.9, 320, 6, 7.0, "Shotgun volleys at short range"),
    Kind("lineman", "Lineman", "line", 4.5, 1.2, 130, 3, 11.0, "Fires with the formation"),
    Kind("warden", "Warden", "line", 11.0, 1.7, 340, 5, 8.0, "Shields the others"),
    Kind("lancer", "Lancer", "line", 7.5, 1.35, 260, 5, 6.0, "Charges one fast beam"),
    Kind("mote", "Mote", "choir", 2.0, 0.95, 80, 1, 14.0, "Leads your movement"),
    Kind("leech", "Leech", "choir", 7.0, 1.35, 240, 4, 9.0, "Shorts out a power pip"),
    Kind("mirror", "Mirror", "choir", 10.0, 1.4, 380, 6, 0.0, "Flies your course reversed"),
    Kind("rock", "Asteroid", "none", 5.0, 1.5, 40, 1, 15.0, "Does not care about you"),
    Kind("crate", "Cargo crate", "none", 3.0, 1.2, 60, 1, 9.0, "Holds salvage"),
    # Boss parts
    Kind("magpie", "The Magpie", "wreckers", 280.0, 4.4, 2500, 0, 0.0),
    Kind("succession", "Line of Succession", "line", 190.0, 4.8, 2500, 0, 0.0),
    Kind("node", "Shield node", "line", 40.0, 1.5, 300, 0, 0.0),
    Kind("conductor", "The Conductor", "choir", 230.0, 4.0, 2500, 0, 0.0),
)}

BOSSES = {"wreckers": "magpie", "line": "succession", "choir": "conductor"}
BOSS_LINES = {
    "magpie": ("A hauler wearing nine other ships.", ("Throws its cargo at you", "Launches fighters from the hold", "Burns its engines and rams")),
    "succession": ("Its captain died years ago. The next in line took over, and the next.", ("Two nodes keep the core sealed", "Sweeps the sky with fire", "Broadsides, top deck then bottom")),
    "conductor": ("The first voice. The others sing along.", ("Rings with one gap", "Spirals that drain your power", "Keeps time, and speeds up")),
}


@dataclass(frozen=True)
class Module:
    id: str
    name: str
    text: str
    cap: int = 1
    rare: bool = False
    locked: int = 0         # marks needed to add it to the pool; 0 means available from the start


MODULES: Dict[str, Module] = {m.id: m for m in (
    Module("prism", "Split prism", "Guns fire one more bolt. Each bolt loses 22% damage.", 2),
    Module("lens", "Long pulse", "+30% gun damage, +12% heat.", 3),
    Module("phase", "Phase rounds", "Bolts pass through one more target.", 2),
    Module("plumbing", "Cold plumbing", "Guns cool 30% faster.", 2),
    Module("burnin", "Burn-in", "+45% gun damage while heat is over half."),
    Module("vent", "Emergency vent", "Overheating clears every hostile shot near you."),
    Module("field", "Thick field", "+18 maximum shield.", 3),
    Module("recoil", "Recoil plate", "When your shield breaks it throws a free nova."),
    Module("siphon", "Siphon", "Each kill restores 4 shield.", 2),
    Module("afterburn", "Afterburn", "Dashing dumps 45 heat."),
    Module("slipstream", "Slipstream", "Grazes recharge the dash and add 60% more nova charge."),
    Module("rack", "Twin rack", "Each launch sends a second seeker for free."),
    Module("forge", "Seeker forge", "+2 seekers at the start of every fight.", 2),
    Module("paint", "Target paint", "Seeker hits make the target take 60% more damage for 4 s."),
    Module("bank", "Capacitor bank", "Nova charges 40% faster.", 2),
    Module("control", "Damage control", "Shorted pips come back twice as fast. Repairs 6 hull after a fight."),
    Module("cell", "Spare cell", "+1 pip of reactor power.", 2, rare=True),
    Module("rig", "Scavenger rig", "+35% salvage.", 2),
    # Bought in the hangar
    Module("overdrive", "Overdriven bus", "A system at 4 pips runs as if it had 5.", locked=60),
    Module("echo", "Echo chamber", "Nova fires again 0.6 s later at half strength.", locked=60),
    Module("ram", "Ram scoop", "Dashing through a ship deals 8 damage and costs nothing.", locked=90),
    Module("static", "Static hull", "Every graze arcs 1.5 damage to the nearest enemy.", locked=90),
    Module("arsonist", "Arsonist", "Kills made while overheated or over 80 heat explode.", locked=120),
    Module("ghost", "Second wind", "Once per run, survive a killing hit with 25 hull.", rare=True, locked=150),
)}

# Hangar upgrades that are not modules: a different way to start.
DOCTRINES: Dict[str, Tuple[str, str, int]] = {
    "standard": ("Standard fit", "No changes.", 0),
    "scout": ("Scout fit", "Start with Slipstream. 15 less hull.", 80),
    "gunnery": ("Gunnery fit", "Start with Long pulse and Split prism. No seekers.", 100),
    "engineer": ("Engineer fit", "Start with a ninth pip and Damage control. 20% less gun damage.", 140),
}

DEPTHS = (
    ("Charted", "The game as designed."),
    ("Uncharted", "Enemies have 15% more hull."),
    ("Dark", "Also: landing marks show 20% later."),
    ("Hostile", "Also: every fight has one more wave."),
    ("Starved", "Also: stations charge 40% more."),
    ("Drowned", "Also: you start with 7 pips."),
)


@dataclass(frozen=True)
class Choice:
    label: str
    text: str
    need: str = ""                          # "salvage:20", "seekers:1", "modules:1" or ""


@dataclass(frozen=True)
class Event:
    id: str
    name: str
    text: str
    choices: Tuple[Choice, ...] = field(default_factory=tuple)


# Outcomes live in campaign.py under the same ids. Odds shown here are the odds used there.
EVENTS: Dict[str, Event] = {e.id: e for e in (
    Event("beacon", "Distress beacon", "A freighter is broadcasting on an old frequency. The hull is whole and the lights are on.", (
        Choice("Answer it", "60%: the crew gives you a module. 40%: it is bait and Wreckers attack."),
        Choice("Send a seeker past it", "Costs a seeker. You learn which it is, and bait gets ambushed for 30 salvage.", "seekers:1"),
        Choice("Log it and leave", "Nothing happens."))),
    Event("reactor", "Derelict reactor", "A dead survey ship, still warm. Its reactor core would fit yours, badly.", (
        Choice("Pull the core", "+1 pip of power. Lose 22 hull getting it out."),
        Choice("Strip the hull", "+28 salvage."),
        Choice("Leave it", "Nothing happens."))),
    Event("checkpoint", "The Line's checkpoint", "Four ships hold a border that no longer exists. They want papers or a fee.", (
        Choice("Pay the fee", "They wave you through and refill your seekers.", "salvage:18"),
        Choice("Run it", "Fight the picket. Winning pays a module."),
        Choice("Go around", "Lose 10 hull in the debris."))),
    Event("song", "Open channel", "The Choir is singing on every band. If you listen, it will know your ship.", (
        Choice("Listen", "Learn a module. Lose 10 maximum shield for the run."),
        Choice("Sing back", "50%: nova starts full in every fight this sector. 50%: lose 15 hull."),
        Choice("Close the channel", "Nothing happens."))),
    Event("wager", "A Wrecker's wager", "One pilot, no guns out. She will flip a coin for salvage if you will.", (
        Choice("Bet 15", "50%: win 40. 50%: lose 15.", "salvage:15"),
        Choice("Bet your seekers", "50%: win a module. 50%: lose every seeker."),
        Choice("Decline", "She salutes and leaves you 5 salvage."))),
    Event("graveyard", "Quiet battlefield", "Thousands of hulls, all facing the same way. Every one has something worth taking. Some are mined.", (
        Choice("Dig", "+16 salvage. 25% chance of a mine: lose 14 hull. The risk goes up each time."),
        Choice("Move on", "Keep what you have."))),
    Event("surgeon", "Refit yard", "A yard that works fast and asks nothing. They want one of your modules as payment.", (
        Choice("Trade one", "Lose a random module, then choose two new ones.", "modules:1"),
        Choice("Hull work", "Repair 35 hull.", "salvage:12"),
        Choice("Leave", "Nothing happens."))),
    Event("flare", "Flare star", "The star is about to throw off its skin. You can hide behind the moon or fly through it.", (
        Choice("Fly through", "Next fight starts with nova full and no shield."),
        Choice("Take shelter", "Repair 10 hull while you wait."))),
    Event("deserter", "The deserter", "A Line officer wants passage. In return, the formation orders for the next picket.", (
        Choice("Take him aboard", "The next fight has one wave fewer."),
        Choice("Sell him back", "+22 salvage. Bosses gain 8% hull this run."),
        Choice("Refuse", "Nothing happens."))),
    Event("ice", "Comet ice", "Clean water ice, a kilometre of it. It will quench anything.", (
        Choice("Pack the coolant loops", "Guns cool 12% faster for the run."),
        Choice("Sell it", "+16 salvage."))),
    Event("echoes", "Your own transponder", "A wreck is broadcasting your registration. It has been here for ninety years.", (
        Choice("Board it", "Find a rare module. Lose 12 maximum hull."),
        Choice("Read the log", "It lists every ship on this chart. The sector's nodes are revealed."),
        Choice("Do not look", "Repair 8 hull. You feel better."))),
)}

SECTOR_NAMES = ("Pale Meridian", "Ember Reach", "Ion Veil", "Titan's Rest", "The Long Shelf", "Halcyon Drift",
                "Saltglass", "Cinder Row", "The Quiet Arm")
NODE_NAMES = {
    "fight": "Hostile contact", "elite": "Heavy contact", "event": "Unknown signal",
    "station": "Station", "field": "Debris field", "boss": "Flagship",
}
