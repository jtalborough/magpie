"""Studio file formats and their one-way translation to a Places tree."""

from __future__ import annotations

import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .locations import Location

BinKey = Annotated[str, StringConstraints(pattern=r"^MPB:[A-Z2-7]{16}$")]
Depth = Annotated[int, Field(ge=1, le=3)]
Width = Annotated[int, Field(ge=1, le=5)]
Height = Literal[4, 5, 6]
Pockets = Literal["none", "corners", "all"]
Marking = Literal["qr", "words", "both"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


# The offline Word-list.json maps 32 × 32 adjective/animal pairs to unique labels.
_ADJECTIVES = (
    "SWIFT CALM BOLD TINY HAPPY KEEN SUNNY MERRY WILD KIND "
    "COOL SMART SLY WISE BUSY BRAVE GOOD QUIET PROUD FAIR "
    "QUICK WARM GLAD LIGHT LOUD FREE SHARP SAFE LUCKY FIERY "
    "WITTY DARK "
).split()
_ANIMALS = (
    "FOX BEAR OWL YAK FROG MOUSE CRAB BEE MOTH HORSE "
    "HARE SWAN GOAT SEAL DOG DUCK HAWK WOLF TOAD TROUT "
    "DEER KOI LYNX WHALE MOOSE RAM CAT TIGER PIG LION "
    "PONY GOOSE "
).split()
_VERBS = (
    "JUMPS PLAYS NAPS WAVES SINGS HOPS RUNS EATS RESTS DIGS "
    "HUMS WALKS HIDES POSES SITS GRINS STAYS RACES RISES STEPS "
    "YAWNS DIPS SKIPS BOWS WAITS ROLLS LEAPS ROAMS WAKES TURNS "
    "DINES NODS "
).split()
BIN_NAMES = frozenset(
    f"{adj} {animal} {_VERBS[(i + j) % 32]}"
    for i, adj in enumerate(_ADJECTIVES)
    for j, animal in enumerate(_ANIMALS)
)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Position(Record):
    drawer: str = Field(max_length=24)
    x: int = Field(ge=0, lt=6)
    y: int = Field(ge=0, lt=3)
    r: int = Field(ge=0, le=1)


class PrintedBin(Record):
    key: BinKey
    name: str = Field(pattern=r"^[A-Z]{2,5} [A-Z]{2,5} [A-Z]{2,5}$")
    n: int = Field(ge=1, le=6)
    m: Depth
    u: Height
    mode: Marking
    magnets: Pockets
    home: Position | None = None
    plan: Position | None = None
    away: bool = False
    sample: bool = False


# Pre-R1 pull handles cover the first row in these legacy drawers.
_LEGACY = {
    "A": 1,
    "B": 1,
    "C": 1,
    "T": 3,
    "D2": 2,
    "D4": 4,
    "D5": 5,
    "D04": 3,
    "D05": 3,
    "D10": 3,
    "D15": 3,
}


class BinList(Record):
    version: Literal[4]
    revision: int = Field(ge=0)
    items: list[PrintedBin] = Field(max_length=1024)

    @model_validator(mode="after")
    def validate_positions(self) -> Self:
        if any(
            len({getattr(item, field) for item in self.items}) != len(self.items)
            for field in ("name", "key")
        ):
            raise ValueError("Bin names and IDs must be unique.")
        sets = {}
        occupied = set()
        for item in self.items:
            if item.name not in BIN_NAMES:
                raise ValueError("Unknown Studio bin name.")
            if item.away and not item.home:
                raise ValueError("Set a home before marking a bin away.")
            for kind in ("plan", "home"):
                pos = getattr(item, kind)
                if pos is None:
                    continue
                drawer = pos.drawer
                match = re.fullmatch(r"S([1-9][0-9]{0,6})-([1-5]{1,6})-([A-F])", drawer)
                first = 0
                if match:
                    number, widths, letter = match.groups()
                    index = ord(letter) - ord("A")
                    if (
                        index >= len(widths)
                        or sum(map(int, widths)) > 6
                        or sets.setdefault(number, widths) != widths
                    ):
                        raise ValueError("Invalid or inconsistent drawer set.")
                    width = int(widths[index])
                elif kind == "home" and drawer in _LEGACY:
                    width = _LEGACY[drawer]
                    first = int(len(drawer) == 3)
                else:
                    raise ValueError("Unknown drawer.")
                n, m = (item.m, item.n) if pos.r else (item.n, item.m)
                if pos.x + n > width or pos.y < first or pos.y + m > 3:
                    raise ValueError("Bin extends past the drawer.")
                cells = {
                    (kind, drawer, x, y)
                    for x in range(pos.x, pos.x + n)
                    for y in range(pos.y, pos.y + m)
                }
                if occupied & cells:
                    raise ValueError("Bins overlap.")
                occupied.update(cells)
        return self


class Rectangle(Record):
    d: int = Field(ge=0, lt=6)
    x: int = Field(ge=0, lt=6)
    y: int = Field(ge=0, lt=3)
    n: Width
    m: Depth


class Bay(Record):
    format: Literal["magpie-r1-layout-v1"]
    scope: Literal["row"]
    widths: list[Width] = Field(min_length=1, max_length=6)
    bins: list[Rectangle] = Field(min_length=1, max_length=18)
    height: Height
    pockets: Pockets
    markings: Marking | Literal["plain"]

    @model_validator(mode="after")
    def validate_layout(self) -> Self:
        if sum(self.widths) != 6:
            raise ValueError("A bay has six slots.")
        cells = set()
        for box in self.bins:
            if box.d >= len(self.widths) or box.x + box.n > self.widths[box.d] or box.y + box.m > 3:
                raise ValueError("Bin extends past its drawer.")
            occupied = {
                (box.d, x, y)
                for x in range(box.x, box.x + box.n)
                for y in range(box.y, box.y + box.m)
            }
            if occupied & cells:
                raise ValueError("Bins overlap.")
            cells.update(occupied)
        if len(cells) != 18:
            raise ValueError("Every drawer cell needs a bin.")
        return self


class Cabinet(Record):
    format: Literal["magpie-cabinet-v1"]
    frame: Literal["open", "back"]
    guidance: Literal["guided", "flex", "deep"]
    rod: Literal["quarter", "wide", "empty"]
    include: Literal["frame", "drawers", "all"]
    bays: int = Field(ge=1, le=12)
    levels: int = Field(ge=1, le=12)
    rows: list[Annotated[list[Bay], Field(max_length=12)]] = Field(max_length=12)

    @model_validator(mode="after")
    def validate_rows(self) -> Self:
        if self.guidance == "deep" and self.frame != "open":
            raise ValueError("The 4 mm universal guides require an open frame.")
        if len(self.rows) != self.levels or any(len(row) != self.bays for row in self.rows):
            raise ValueError("Row and bay counts must match the cabinet.")
        return self


class Link(Record):
    row: int = Field(ge=0, lt=12)
    bay: int = Field(ge=0, lt=12)
    bin: int = Field(ge=0, lt=18)
    key: BinKey


class Draft(Record):
    name: Name
    plan: Cabinet
    links: list[Link] = Field(default_factory=list, max_length=1024)

    @model_validator(mode="after")
    def validate_name(self) -> Self:
        if not self.name.isprintable():
            raise ValueError("Use a single line for the cabinet name.")
        return self

    def resolve(self, items: list[dict]) -> dict:
        """Only explicitly linked, owned identities can become shared destinations."""
        by_key = {item["key"]: item for item in items}
        selected = {}
        for link in self.links:
            address = (link.row, link.bay, link.bin)
            item = by_key.pop(link.key, None)
            if item is None or address in selected:
                raise ValueError("Select a different bin from My bins for each position.")
            try:
                bay = self.plan.rows[link.row][link.bay]
                box = bay.bins[link.bin]
            except IndexError:
                raise ValueError("The linked position is outside this cabinet.") from None
            if (box.n, box.m, bay.height) != (item["n"], item["m"], item["u"]):
                raise ValueError("The linked bin must match the width, depth and height.")
            selected[address] = item
        return selected

    def counts(self) -> dict[str, int]:
        bays = [bay for row in self.plan.rows for bay in row]
        return dict(
            rows=self.plan.levels,
            bays=len(bays),
            drawers=sum(len(bay.widths) for bay in bays),
            bins=sum(len(bay.bins) for bay in bays),
            linked=len(self.links),
        )

    def places(self, plan_id: str, parent_id: str | None, selected: dict) -> list[Location]:
        """Order parents before children. Row zero is bottom, y zero is front."""

        def container(code, kind, parent, label, cols, rows, **position):
            return Location(
                id=code,
                type=kind,
                label=label,
                parent_id=parent,
                accepts_items=False,
                grid={"cols": cols, "rows": rows},
                **position,
            )

        root = f"studio-{plan_id}"
        places = [container(root, "cabinet", parent_id, self.name, 1, self.plan.levels)]
        for r, row in enumerate(self.plan.rows):
            shelf = f"{root}-r{r + 1:02}"
            places.append(
                container(shelf, "shelf", root, f"Row {r + 1}", self.plan.bays, 1, col=0, row=r)
            )
            for c, bay in enumerate(row):
                base = f"{shelf}-b{c + 1:02}"
                places.append(
                    container(base, "organizer", shelf, f"Bay {c + 1}", 6, 1, col=c, row=0)
                )
                offset = 0
                for d, width in enumerate(bay.widths):
                    drawer = f"{base}-d{d + 1}"
                    places.append(
                        container(
                            drawer,
                            "drawer",
                            base,
                            f"Drawer {chr(65 + d)}",
                            width,
                            3,
                            col=offset,
                            row=0,
                            w=width,
                        )
                    )
                    offset += width
                for i, box in enumerate(bay.bins):
                    drawer = f"{base}-d{box.d + 1}"
                    item = selected.get((r, c, i))
                    depths = ("Front", "Middle", "Back")
                    depth = depths[box.y]
                    if box.m == 2:
                        depth = ("Front two rows", "Back two rows")[box.y]
                    elif box.m == 3:
                        depth = "Full depth"
                    columns = str(box.x + 1) if box.n == 1 else f"{box.x + 1}–{box.x + box.n}"
                    position = f"{depth} · {columns}"
                    places.append(
                        Location(
                            id=item["key"] if item else f"{drawer}-b{i + 1:02}",
                            parent_id=drawer,
                            type="bin",
                            label=item["name"] if item else position,
                            col=box.x,
                            row=box.y,
                            w=box.n,
                            h=box.m,
                            accepts_items=True,
                            placement_notes=f"{position}. Gridfinity {box.n} × {box.m}, {bay.height}U.",
                        )
                    )
        return places
