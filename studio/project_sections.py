"""One route table for the project rail and the compact inspector.

Diagnostic reports and donor comparisons store stable section IDs. Changing
the visual order must never change where their links take the user.
"""
from enum import IntEnum
from typing import NamedTuple


class Page(IntEnum):
    OVERVIEW = 0
    IMPORT = 1
    MATERIALS = 2
    ANIMATIONS = 3
    INTERIOR = 4
    WHEELS = 5
    DONOR = 6
    HANDLING = 7
    DETAIL = 8      # Deep link into Import
    BUILD = 9
    INSTALLED = 10  # Deep link into Build & Install
    LIGHTING = 11
    ENGINE = 12
    GLASS = 13
    DAMAGE = 14


class Section(NamedTuple):
    page: Page
    label: str
    glyph: str
    panel: str
    tip: str


GROUPS = (
    ("Project", (
        Section(Page.OVERVIEW, "Overview", "overview", "Identity", "Vehicle identity, project details and status"),
        Section(Page.IMPORT, "Import & Geometry", "components", "Model", "Source, components, geometry and levels of detail"),
    )),
    ("Appearance", (
        Section(Page.MATERIALS, "Materials", "materials", "Materials", "Paint, finishes, textures and liveries"),
        Section(Page.LIGHTING, "Lighting", "lighting", "Lighting", "Light properties and live simulation"),
        Section(Page.WHEELS, "Wheels & Suspension", "wheels", "Components", "Wheel source, fitment, tyres, brakes and travel"),
    )),
    ("Vehicle", (
        Section(Page.INTERIOR, "Interior & Seats", "seat", "Components", "Seats, passengers, pedals and steering wheel"),
        Section(Page.ANIMATIONS, "Doors & Panels", "doors", "Components", "Open doors, hood and trunk, review hinges and window travel"),
        Section(Page.GLASS, "Windows & Glass", "glass", "Glass", "Window assignments, tint and breakage"),
        Section(Page.DAMAGE, "Damage & Collision", "damage", "Damage", "Contact hulls, breakable parts and deformation"),
        Section(Page.HANDLING, "Physics & Handling", "physics", "Handling", "Drive profile, suspension and braking"),
        Section(Page.ENGINE, "Engine Sound", "sound", "Engine Sound", "Native sound profiles and synthesized engine preview"),
        Section(Page.DONOR, "Donor Vehicle", "donor", "Profile", "Choose a native vehicle to supply the structure, joints and compatible parts"),
    )),
    ("Output", (
        Section(Page.BUILD, "Build & Install", "build", "Build", "Validate, compile, update and remove vehicles"),
    )),
)
SECTIONS = tuple(item for group, items in GROUPS for item in items)
BY_PAGE = {item.page: item for item in SECTIONS}
ROW = {item.page: i for i, item in enumerate(SECTIONS)}
HEADERS = {ROW[items[0].page]: group.upper() for group, items in GROUPS}
PARENT = {Page.DETAIL: Page.IMPORT, Page.INSTALLED: Page.BUILD}
