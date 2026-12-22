"""Settings wire DTOs and command exposure; no Qt, UI or service imports.

This describes the existing version-1 wire format. Runtime validation and state
ownership stay in the host/adapters. Generated clients must not expose native
file/window commands through the renderer request API.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

JsonValue = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
Scalar = str | int | float | bool | None
Provider = Literal["codex", "claude_code", "antigravity"]
ElementKind = Literal["pattern", "ornament", "photo", "frame", "sticker"]
Page = Literal[
    "home",
    "pet",
    "bubble",
    "widget",
    "usage",
    "activity",
    "integration",
    "app",
    "about",
]


class Empty(TypedDict):
    pass


class Context(TypedDict, total=False):
    petId: str
    revision: int
    epoch: int


class Appearance(TypedDict):
    theme: Literal["system", "light", "dark"]
    material: Literal["acrylic", "mica", "none"]
    lightOpacity: int
    darkOpacity: int
    reduceMotion: bool


class EffectiveAppearance(Appearance):
    effectiveTheme: Literal["light", "dark"]
    effectiveMaterial: Literal["acrylic", "mica", "none"]
    highContrast: bool


DoubleClickAction = Literal[
    "settings_home", "codex", "claude", "claude_desktop", "antigravity", "wave_only"
]
HotkeyStatus = Literal["unassigned", "registered", "in_use", "invalid", "unavailable"]


class Option(TypedDict):
    value: Scalar
    label: str
    disabled: NotRequired[bool]


class ControlBase(TypedDict):
    key: str
    label: str
    group: str
    groupId: NotRequired[str]
    min: NotRequired[float]
    max: NotRequired[float]
    step: NotRequired[float]
    unit: NotRequired[str]
    options: NotRequired[list[Option]]
    presets: NotRequired[list[Option]]
    description: NotRequired[str | None]
    effectiveValue: NotRequired[float]
    fallbackLabel: NotRequired[str]
    disabled: NotRequired[bool]


class BooleanControl(ControlBase):
    kind: Literal["bool"]
    value: bool


class NumberControl(ControlBase):
    kind: Literal["range", "pet_size", "number"]
    value: float


class OptionalControl(ControlBase):
    kind: Literal["optional_number"]
    value: float | None


class SelectControl(ControlBase):
    kind: Literal["select"]
    value: str | float


class ColorControl(ControlBase):
    kind: Literal["color"]
    value: str


class HotkeyControl(ControlBase):
    kind: Literal["hotkey"]
    value: str
    status: HotkeyStatus


Control = (
    BooleanControl
    | NumberControl
    | OptionalControl
    | SelectControl
    | ColorControl
    | HotkeyControl
)


class Startup(TypedDict):
    supported: bool
    enabled: bool
    matches_current_app: bool


class Animation(TypedDict):
    label: str
    value: str


class UpdateState(TypedDict):
    state: Literal[
        "idle",
        "checking",
        "current",
        "available",
        "downloading",
        "preparing",
        "installing",
        "staged",
        "error",
    ]
    version: str
    page_url: str
    received: int
    total: int
    message: str
    can_install: bool
    retry: Literal["", "check", "download"]
    auto_check: bool
    auto_install: bool


class AboutLinks(TypedDict):
    repository: str
    releaseNotes: str
    changelog: str
    issues: str
    license: str


class ThirdPartyNotice(TypedDict):
    name: str
    license: str


class AboutInfo(TypedDict):
    version: str
    edition: Literal["pet-only", "pet-assistant"]
    whatsNewVersion: str
    whatsNew: list[str]
    links: AboutLinks
    thirdParty: list[ThirdPartyNotice]
    licensesAvailable: bool


class SettingsSnapshot(TypedDict):
    version: str
    revision: int
    epoch: int
    edition: Literal["pet-only", "pet-assistant"]
    pet: PetSnapshot
    controls: list[Control]
    bubbleControls: list[Control]
    doubleClickAction: DoubleClickAction
    appearance: Appearance
    startup: Startup
    hardwareAcceleration: bool
    animations: list[Animation]
    update: UpdateState
    language: LanguageState
    about: AboutInfo


class Saved(TypedDict):
    saved: bool


class Mutation(Saved):
    snapshot: SettingsSnapshot


class Pending(TypedDict):
    pending: bool


class Opened(TypedDict):
    opened: bool


class Accepted(TypedDict):
    accepted: bool


class AssistantMutation(Accepted):
    saved: bool
    epoch: int


class PetCatalogEntry(TypedDict):
    id: str
    name: str
    description: str
    thumbnail: str
    source: Literal["user", "bundled", "external"]
    canDelete: bool
    deletionReason: str


class PetCatalog(TypedDict):
    entries: list[PetCatalogEntry]
    order: list[str]
    hidden: list[str]
    sort: Literal["name", "custom"]
    revision: int
    petId: str


class Size(TypedDict):
    width: int
    height: int


class Bounds(Size):
    x: int
    y: int


class PetPreview(TypedDict):
    petId: str
    revision: int
    image: str
    sourceSize: Size
    contentBounds: Bounds
    cropBounds: Bounds
    appearanceId: NotRequired[str | None]


class PetTrashEntry(TypedDict):
    trashId: str
    id: str
    name: str
    deletedAt: str
    bytes: int
    thumbnail: str
    state: Literal["moving", "trashed", "restoring", "deleting"]


class PetTrashCatalog(TypedDict):
    entries: list[PetTrashEntry]
    offset: int
    total: int
    totalBytes: int
    issues: list[str]
    revision: int
    petId: str


PetBatchAction = Literal["move", "restore", "delete"]


class PetBatchResult(TypedDict):
    id: str
    name: str
    status: Literal["pending", "succeeded", "failed", "notStarted"]
    code: str
    message: str
    trashId: NotRequired[str]


class PetBatchJob(TypedDict):
    undoIds: list[str]
    jobId: str
    operationKey: str
    action: PetBatchAction
    state: Literal["running", "completed", "cancelled", "failed"]
    total: int
    processed: int
    succeeded: int
    failed: int
    message: str
    code: str
    results: list[PetBatchResult]


class BatchResponse(TypedDict):
    job: PetBatchJob | None
    snapshot: SettingsSnapshot


class PetPreparation(TypedDict):
    token: str
    name: str
    thumbnail: str
    spriteVersion: int
    appearanceChoices: NotRequired[list[PetAppearanceChoice]]
    description: NotRequired[str]
    source: NotRequired[str]
    warnings: NotRequired[list[str]]
    omittedThemeReferences: NotRequired[bool]


class PetImportJob(TypedDict):
    jobId: str
    state: Literal["preparing", "ready", "error", "cancelled"]
    received: int
    total: int
    error: str
    prepared: NotRequired[PetPreparation]


class ImportJobId(TypedDict):
    jobId: str


class ImportCommand(TypedDict):
    command: str


class InstalledPetId(TypedDict):
    id: str


class InstalledPet(TypedDict):
    id: str
    name: str
    description: str
    error: str


InstalledPetList = list[InstalledPet]


class ImportThumbnail(TypedDict):
    image: str


class ImportPreviewRequest(TypedDict):
    token: str
    state: str
    appearanceId: NotRequired[str]


class ImportPreview(TypedDict):
    image: str
    frames: int
    interval: int


class Cancelled(TypedDict):
    cancelled: Literal[True]


class PetRegistration(Mutation):
    id: str
    name: str
    alreadyExists: NotRequired[bool]
    restoreRequired: NotRequired[bool]
    trashId: NotRequired[str]


class TrashMutation(Mutation, total=False):
    id: str
    name: str
    trashId: str
    deleted: int
    failed: list[str]


class RestoredPet(Mutation):
    id: str
    name: str


class Element(TypedDict):
    id: str
    name: str
    kind: str
    # PNG data URL at most 96px, and the image's own size.
    thumbnail: str
    width: int
    height: int


class ElementImported(TypedDict):
    id: str
    # Every image of a multi-file pick, drop or paste, in order.
    ids: NotRequired[list[str]]


class ElementUsage(TypedDict):
    pets: list[str]
    designs: list[str]


class BubbleThemeEntry(TypedDict):
    id: str
    name: str
    savedAt: str
    # PNG data URL of the design's short notice, or "".
    thumbnail: str


class BubbleThemeList(TypedDict):
    themes: list[BubbleThemeEntry]


class BubbleThemeId(TypedDict):
    id: str


class BubbleThemeLoaded(TypedDict):
    theme: SpeechBubbleTheme
    # The name a theme file carried; "" for library themes.
    name: str


class BubbleThemePackaged(Saved):
    # Library-only fields a pet package cannot carry.
    omitted: list[str]


class BubbleThemeSave(TypedDict):
    name: str
    theme: SpeechBubbleTheme


class ThemeFile(TypedDict):
    path: str
    name: NotRequired[str]
    theme: NotRequired[SpeechBubbleTheme]


class ThemeLimit(TypedDict):
    min: float
    max: float
    step: float
    unit: str


class ThemePreset(TypedDict):
    id: str
    label: str
    values: ThemeBase


class BubbleEditor(TypedDict):
    theme: SpeechBubbleTheme
    packageTheme: SpeechBubbleTheme
    revision: int
    petId: str
    elements: list[Element]
    # Built-in ornaments as "ornament:" layer images, drawn in theme colors.
    ornaments: list[Element]
    choices: dict[str, list[str]]
    limits: dict[str, ThemeLimit]
    labels: dict[str, dict[str, str]]
    presets: list[ThemePreset]
    # Images of this pet's own frame ("pkg:" ids) and its layers as decor.
    packageImages: list[Element]
    packageDecor: list[BubbleDecorLayer]
    # The pet frame's inner line, halo and text spacing as theme values, the
    # starting point when a theme sets its own.
    frameValues: dict[str, Scalar]


class BubbleBox(TypedDict):
    x: float
    y: float
    width: float
    height: float


class BubbleLayerBox(BubbleBox):
    id: str
    rotation: float
    anchorX: float
    anchorY: float


class BubbleGeometry(TypedDict):
    width: float
    height: float
    body: BubbleBox
    # The background photo's box; None when there is none or it is tiled.
    background: BubbleBox | None
    layers: list[BubbleLayerBox]


class BubbleRender(TypedDict):
    image: str
    theme: SpeechBubbleTheme
    # In 100% pixels; the image is pixelRatio times larger.
    geometry: BubbleGeometry
    pixelRatio: int


class PetId(TypedDict):
    petId: str


class PetPreviewRequest(PetId):
    appearanceId: NotRequired[str]


class SelectPet(Context):
    id: str


class Offset(TypedDict, total=False):
    offset: int


class Token(TypedDict):
    token: str


class RegisterPet(Token):
    name: NotRequired[str]


class CatalogSave(Context):
    sort: Literal["name", "custom"]
    order: list[str]
    hidden: list[str]


class TrashMove(Context):
    id: str
    replacementId: NotRequired[str]


class TrashId(Context):
    trashId: str


class BatchStart(Context):
    action: PetBatchAction
    ids: list[str]
    operationKey: str
    replacementId: NotRequired[str]


class BatchQuery(Context, total=False):
    jobId: str


class ThemeRequest(Context):
    theme: SpeechBubbleTheme


class RenderTheme(ThemeRequest):
    sample: NotRequired[Literal["notice", "long", "project"]]
    pixelRatio: NotRequired[Literal[1, 2, 4, 8]]


class ElementDelete(Context):
    reference: str


class PetAction(Context):
    action: Literal[
        "recenter",
        "recall",
        "movement_test",
        "visibility",
        "restore",
        "folder",
        "resume",
        "durations_reset",
        "duration_overrides_reset",
        "animation",
        "preview",
        "snooze",
    ]
    state: NotRequired[str]
    minutes: NotRequired[Literal[15, 30, 60]]


class BooleanSetting(Context):
    key: Literal[
        "always_on_top",
        "activity_labels",
        "shadow",
        "fade",
        "idle",
        "movement",
        "bubbles",
        "update_auto_check",
        "update_auto_install",
        "startup",
        "click_through",
        "click_through_bubbles",
        "settings_hardware_acceleration",
    ]
    value: bool


class NumberSetting(Context):
    key: Literal[
        "opacity",
        "animation_speed",
        "width",
        "look",
        "bubble_scale",
        "bubble_duration",
    ]
    value: int


class DurationSetting(Context):
    key: Literal[
        "duration:result",
        "duration:general",
        "duration:schedule",
        "duration:completion",
    ]
    value: int | None


class StringSetting(Context):
    key: Literal[
        "screen",
        "bubble_theme",
        "appearance:theme",
        "appearance:material",
        "languagePack",
        "pet_appearance",
        "pet_appearance_interval",
        "pet_appearance_order",
    ]
    value: str


class AppearanceNumber(Context):
    key: Literal["appearance:lightOpacity", "appearance:darkOpacity"]
    value: int


class AppearanceBoolean(Context):
    key: Literal["appearance:reduceMotion"]
    value: bool


class AppearanceSetting(Context):
    key: Literal["appearance"]
    value: Appearance


class DoubleClickSetting(Context):
    key: Literal["double_click_action"]
    value: DoubleClickAction


class HotkeySetting(Context):
    key: Literal["click_through_hotkey"]
    value: str


SettingRequest = (
    DoubleClickSetting
    | HotkeySetting
    | BooleanSetting
    | NumberSetting
    | DurationSetting
    | StringSetting
    | AppearanceNumber
    | AppearanceBoolean
    | AppearanceSetting
)


class NavigationAck(TypedDict):
    navigationId: str


class Confirmed(TypedDict):
    confirmed: bool


class Route(TypedDict):
    page: Page
    section: NotRequired[str]
    navigationId: NotRequired[str]
    notice: NotRequired[NoticeRecord]
    filter: NotRequired[str]


class LocalizedMessage(TypedDict):
    value: str | dict[str, str]
    plural: str


class LocalizationBootstrap(TypedDict):
    packId: str
    locale: str
    messages: dict[str, LocalizedMessage]


class LanguageState(TypedDict):
    current: str
    selected: str
    locale: str
    restartRequired: bool
    recovered: bool


class LanguagePackProblem(TypedDict):
    key: str
    code: Literal[
        "unknown",
        "invalid_entry",
        "invalid_revision",
        "invalid_placeholder",
        "invalid_plural",
        "unexpected_plural",
        "invalid_text",
    ]


class LanguagePackInfo(TypedDict):
    id: str
    name: str
    locale: str
    author: str
    version: str
    official: bool
    error: str
    translated: int
    untranslated: int
    total: int
    outdated: int
    issues: list[str]
    problems: list[LanguagePackProblem]
    problemCount: int
    fallback: str
    fallbackCount: int
    selectable: bool


LanguagePackList = list[LanguagePackInfo]


class LanguagePackCopy(Mutation):
    id: str
    packs: LanguagePackList


class Ready(TypedDict):
    connected: bool
    localization: LocalizationBootstrap
    edition: NotRequired[Literal["pet-only", "pet-assistant"]]
    route: NotRequired[Route | None]
    tabs: NotRequired[dict[str, str]]
    appearance: EffectiveAppearance


class Topics(TypedDict, total=False):
    topics: list[Literal["settings", "usage", "activity"]]


class Subscribed(TypedDict):
    subscribed: bool


class Visibility(TypedDict):
    visible: bool


class WindowState(TypedDict, total=False):
    x: int
    y: int
    width: int
    height: int
    maximized: bool


class SaveWindow(TypedDict):
    state: WindowState


class ViewTabs(TypedDict):
    """Tabs chosen in this run, by screen; kept while the renderer is retired."""

    tabs: dict[str, str]


class FilePath(TypedDict):
    path: str


class ImportOptions(TypedDict, total=False):
    # Cut transparent margins; make white touching the edges transparent.
    trim: bool
    clearWhite: bool


class ImportElement(FilePath, ImportOptions):
    kind: ElementKind


class PetLinkPair(TypedDict):
    fromPetId: str
    toPetId: str


class PetLinkFiles(PetLinkPair):
    paths: list[str]


class PetLinkSource(TypedDict):
    id: str
    name: str
    thumbnail: str
    # Why the pet cannot be a look; "" when it can.
    problem: str
    hasBubble: bool
    # Made by joining pets, so it can be opened for editing.
    joined: bool


class PetLinkTransition(PetLinkPair):
    frames: int
    intervalMs: int
    resized: bool


class PetLinkTransitions(TypedDict):
    transitions: list[PetLinkTransition]


class PetLinkSources(PetLinkTransitions):
    entries: list[PetLinkSource]
    maxLooks: int


class PetLinkPreview(TypedDict):
    start: str
    end: str
    frames: list[str]
    intervalMs: int
    kind: Literal["drawn", "reversed", "fade"]


class PetLinkLook(TypedDict):
    petId: str
    label: str


class PetLinkInterval(PetLinkPair):
    intervalMs: int


class PetLinkAuto(TypedDict):
    minSeconds: int
    maxSeconds: int
    order: Literal["random", "sequence"]


class PetLinkCreate(TypedDict):
    looks: list[PetLinkLook]
    defaultPetId: str
    name: str
    bubblePetId: str
    intervals: list[PetLinkInterval]
    auto: PetLinkAuto
    # A joined pet the result replaces: settings move over, the old one goes to trash.
    replacePetId: NotRequired[str]


class PetLinkDraft(PetLinkTransitions):
    looks: list[PetLinkLook]
    sources: list[PetLinkSource]
    defaultPetId: str
    name: str
    bubblePetId: str
    auto: PetLinkAuto


class Invalidation(TypedDict):
    topics: list[str]
    epoch: int


class NavigateEvent(TypedDict):
    event: Literal["navigate"]
    data: Route


class InvalidateEvent(TypedDict):
    event: Literal["invalidate"]
    data: Invalidation


class VisibilityEvent(TypedDict):
    event: Literal["visibility"]
    data: bool


class AppearanceEvent(TypedDict):
    event: Literal["appearance"]
    data: EffectiveAppearance


SettingsEvent = NavigateEvent | InvalidateEvent | VisibilityEvent | AppearanceEvent


@dataclass(frozen=True)
class Command:
    """Wire type names and least-privilege exposure; not an execution registry."""

    request: str
    response: str
    caller: Literal["renderer", "main"] = "renderer"
    edition: Literal["both", "pet-assistant"] = "both"


COMMANDS = {
    "language.list": Command("Empty", "LanguagePackList"),
    "language.refresh": Command("Empty", "LanguagePackList"),
    "language.bootstrap": Command("Empty", "LocalizationBootstrap", "main"),
    "language.open_folder": Command("Empty", "Opened", "main"),
    "language.copy": Command("Context", "LanguagePackCopy"),
    "settings.snapshot": Command("Empty", "SettingsSnapshot"),
    "settings.set": Command("SettingRequest", "Mutation"),
    "pet.catalog": Command("Empty", "PetCatalog"),
    "pet.preview": Command("PetPreviewRequest", "PetPreview"),
    "pet.select": Command("SelectPet", "Mutation"),
    "pet.import.commit": Command("RegisterPet", "PetRegistration"),
    "pet.import.cancel": Command("Token", "Cancelled"),
    "pet.import.start": Command("ImportCommand", "PetImportJob"),
    "pet.import.status": Command("ImportJobId", "PetImportJob"),
    "pet.import.stop": Command("ImportJobId", "Cancelled"),
    "pet.import.installed": Command("Empty", "InstalledPetList"),
    "pet.import.installed.thumbnail": Command("InstalledPetId", "ImportThumbnail"),
    "pet.import.installed.start": Command("InstalledPetId", "PetImportJob"),
    "pet.import.preview": Command("ImportPreviewRequest", "ImportPreview"),
    "pet.link.sources": Command("Empty", "PetLinkSources"),
    "pet.link.load": Command("PetId", "PetLinkDraft"),
    "pet.link.preview": Command("PetLinkPair", "PetLinkPreview"),
    "pet.link.transition.clear": Command("PetLinkPair", "PetLinkTransitions"),
    "pet.link.reset": Command("Empty", "Cancelled"),
    "pet.link.create": Command("PetLinkCreate", "PetRegistration"),
    "pet.catalog.save": Command("CatalogSave", "Mutation"),
    "pet.trash.list": Command("Offset", "PetTrashCatalog"),
    "pet.trash.move": Command("TrashMove", "TrashMutation"),
    "pet.trash.restore": Command("TrashId", "RestoredPet"),
    "pet.trash.delete": Command("TrashId", "TrashMutation"),
    "pet.trash.empty": Command("Context", "TrashMutation"),
    "pet.trash.batch.start": Command("BatchStart", "BatchResponse"),
    "pet.trash.batch.status": Command("BatchQuery", "BatchResponse"),
    "pet.trash.batch.cancel": Command("BatchQuery", "BatchResponse"),
    "pet.action": Command("PetAction", "Mutation"),
    "bubble.editor": Command("Empty", "BubbleEditor"),
    "bubble.render": Command("RenderTheme", "BubbleRender"),
    "bubble.save": Command("ThemeRequest", "Mutation"),
    "bubble.reset": Command("Context", "Mutation"),
    "element.delete": Command("ElementDelete", "Mutation"),
    "element.usage": Command("ElementDelete", "ElementUsage"),
    "element.open_folder": Command("Empty", "Opened"),
    "bubble.theme.list": Command("Empty", "BubbleThemeList"),
    "bubble.theme.save": Command("BubbleThemeSave", "BubbleThemeList"),
    "bubble.theme.load": Command("BubbleThemeId", "BubbleThemeLoaded"),
    "bubble.theme.delete": Command("BubbleThemeId", "BubbleThemeList"),
    "update.check": Command("Empty", "Pending"),
    "update.download": Command("Empty", "Pending"),
    "update.apply": Command("Empty", "Pending"),
    "update.cancel": Command("Empty", "Pending"),
    "update.open": Command("Empty", "Opened"),
    "about.open_licenses": Command("Empty", "Opened"),
    "app.quit": Command("Empty", "Accepted"),
    "app.restart": Command("Empty", "Accepted"),
    "navigation.ack": Command("NavigationAck", "Confirmed"),
    "window.subscribe": Command("Topics", "Subscribed"),
    "window.visibility": Command("Visibility", "Visibility", "main"),
    "window.state": Command("SaveWindow", "Saved", "main"),
    "window.restore": Command("Empty", "WindowState", "main"),
    "window.tabs": Command("ViewTabs", "Saved"),
    "file.import": Command("ImportElement", "ElementImported", "main"),
    "file.pet.prepare": Command("FilePath", "PetPreparation", "main"),
    "file.pet.start": Command("FilePath", "PetImportJob", "main"),
    "file.pet.cancel": Command("Empty", "Cancelled", "main"),
    "file.link.transition": Command("PetLinkFiles", "PetLinkTransition", "main"),
    "file.export": Command("FilePath", "Saved", "main", "pet-assistant"),
    "file.theme.export": Command("ThemeFile", "Saved", "main"),
    "file.theme.import": Command("FilePath", "BubbleThemeLoaded", "main"),
    "file.theme.package": Command("ThemeFile", "BubbleThemePackaged", "main"),
}


class UsageWindow(TypedDict):
    used_percent: float | None
    remaining_percent: float | None
    window_duration_mins: int | None
    resets_at: str | None
    estimated: bool


class RateLimitBucket(TypedDict):
    limit_id: str
    limit_name: str | None
    plan_type: str | None
    primary: UsageWindow | None
    secondary: UsageWindow | None
    credit_balance: float | None
    has_credits: bool | None
    unlimited_credits: bool | None
    spend_control_reached: bool | None
    reached_type: str | None
    individual_limit: str | None
    individual_used: str | None
    individual_remaining_percent: float | None
    individual_resets_at: str | None


class UsageLimitOption(TypedDict):
    key: str
    label: str
    limit_id: str
    slot: str
    window: UsageWindow
    name: str


class AccountUsageSummary(TypedDict):
    lifetime_tokens: int | None
    peak_daily_tokens: int | None
    longest_running_turn_sec: int | None
    current_streak_days: int | None
    longest_streak_days: int | None


class DailyUsageBucket(TypedDict):
    start_date: str
    tokens: int | None


class TaskUsageRecord(TypedDict):
    completed_at: str
    account_hash: str
    thread_hash: str
    outcome: str
    input_tokens: int | None
    net_new_input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    estimated_credits_micros: int | None
    estimated_usd_micros: int | None
    model: str | None
    reasoning_effort: str | None
    speed: str | None
    data_quality: str
    turn_hash: str
    source_version: int
    quality_reason: str


class UsageAvailability(TypedDict):
    state: str
    message: str


class UsageRefreshState(TypedDict):
    request_id: int
    state: str
    phase: str
    message: str
    completed_at: str | None


class ResetCredit(TypedDict):
    status: Literal["available", "redeeming", "redeemed", "unknown"]
    granted_at: str | None
    expires_at: str | None
    title: str
    description: str


class UsageSnapshot(TypedDict):
    project_mode: bool
    projects: list[ProjectUsageSummary]
    project_search: str
    project_order: str
    project_custom_order: list[str]
    project_offset: int
    projects_has_more: bool
    project_count: int
    selected_project_key: str
    conversation_mode: bool
    conversations: list[ConversationUsage]
    conversation_search: str
    conversation_order: str
    conversation_offset: int
    conversations_has_more: bool
    selected_conversation: ConversationUsage | None
    selected_thread_hash: str
    conversation_status: str
    device_legacy_records: list[TaskUsageRecord]
    device_history_message: str
    availability: UsageAvailability
    account_hash: str
    buckets: list[RateLimitBucket]
    summary: AccountUsageSummary
    daily_buckets: list[DailyUsageBucket]
    recent_tasks: list[TaskUsageRecord]
    latest_tasks: list[TaskUsageRecord]
    recovery_pending: list[tuple[str, str]]
    legacy_tasks: list[TaskUsageRecord]
    task_history_managed: bool
    task_history_search: str
    task_history_order: str
    task_history_limit: int
    task_history_has_more: bool
    hourly_activity: list[HourlyActivityBucket]
    observed_today_tokens: int | None
    last_sample_at: str | None
    quota_hourly_activity: list[HourlyQuotaBucket]
    trend_hours: dict[str, JsonValue] | None
    trend_quota: dict[str, JsonValue] | None
    observed_today_percent_points: float | None
    selected_quota_observation_count: int
    quota_last_sample_at: str | None
    selected_quota_key: str
    reset_credit_count: int | None
    reset_credits: list[ResetCredit] | None
    last_updated_at: str | None
    storage_error: str
    clearing_history: bool
    history_message: str
    refresh: UsageRefreshState
    account_checking: bool
    account_email: str
    account_plan: str


class HourlyActivityBucket(TypedDict):
    hour_start: str
    tokens: int | None
    observed_intervals: int


class HourlyQuotaBucket(TypedDict):
    hour_start: str
    percent_points: float | None
    observed_intervals: int


class ClaudeCodeUsageSnapshot(TypedDict):
    availability: UsageAvailability
    projects: list[ProjectUsageSummary]
    project_search: str
    project_order: str
    project_offset: int
    projects_has_more: bool
    project_count: int
    selected_project_key: str
    conversations: list[ConversationUsage]
    conversation_search: str
    conversation_order: str
    conversation_offset: int
    conversations_has_more: bool
    selected_thread_hash: str
    recent_tasks: list[TaskUsageRecord]
    latest_tasks: list[TaskUsageRecord]
    task_history_search: str
    task_history_order: str
    task_history_limit: int
    task_history_has_more: bool
    import_remaining: int
    history_message: str
    buckets: list[RateLimitBucket]
    limits_observed_at: str | None
    today_hourly_tokens: list[int | None]
    trend_hours: dict[str, JsonValue] | None
    trend_quota: dict[str, JsonValue] | None
    daily_tokens: list[tuple[str, int]]
    account_hash: str


class PetAppearanceChoice(TypedDict):
    id: str
    label: str


class PetAppearanceAuto(TypedDict):
    min_seconds: int
    max_seconds: int
    order: str


class PetAppearanceStatus(TypedDict):
    mode: str
    current_id: str
    target_id: str | None
    transitioning: bool
    pending: bool
    choices: list[PetAppearanceChoice]
    interval: str
    order: str
    package_auto: PetAppearanceAuto


class PetSnapshot(TypedDict):
    pet_id: str
    display_name: str
    visual_state: str
    active_count: int
    visible: bool
    always_on_top: bool
    bubbles_enabled: bool
    activity_labels_enabled: bool
    idle_activities_enabled: bool
    auto_movement_enabled: bool
    appearance: NotRequired[PetAppearanceStatus | None]
    pet_width: int
    look_range: int
    bubble_scale: int
    bubble_duration_seconds: int
    bubble_theme_mode: str
    bubbles_snoozed: bool
    bubble_snooze_remaining_minutes: int
    bubble_duration_policy: BubbleDurationPolicy
    working_sources: list[str]
    opacity_percent: int
    animation_speed_percent: int
    shadow: bool
    fade: bool
    click_through: bool
    click_through_bubbles: bool


class HistoryEntry(TypedDict):
    occurred_at: str
    kind: str
    result: str
    summary: str
    action_token: str
    source: str
    group: Literal["notice", "attention", "progress", "completion"]


class NoticeRecord(TypedDict):
    recorded_at: str
    source: str
    message: str
    urgency: str
    record_id: str
    category: str
    replacement_key: str
    action_token: str
    delivery: str
    confirmed: bool


class ThemeBase(TypedDict):
    """Design values a preset sets; the pet frame and user images stay."""

    background: str
    border: str
    text: str
    shadow: str
    shadow_alpha: int
    radius: int
    border_width: float
    shape: str
    tail: str
    gradient: str
    fill_end: str
    border_style: str
    header_style: str
    pattern: str
    ornament_left: str
    ornament_right: str
    ornament_scale: int
    glow: bool
    fill_opacity: int
    minimum_width: int
    maximum_width: int
    horizontal_padding: int
    stack_alignment: str
    text_alignment: str
    text_bold: bool
    gradient_angle: int
    pattern_tile_size: int
    pattern_opacity: int


class BubbleDecorLayer(TypedDict):
    id: str
    name: str
    image: str
    placement: str
    anchor: str
    x: float
    y: float
    width: float
    height: float
    rotation: float
    mirror: bool
    flip_y: bool
    alpha: int
    tint: str
    repeat: str
    repeat_gap: float
    repeat_inset: float
    hidden: bool


class SpeechBubbleTheme(ThemeBase):
    frame_style: str
    background_image: str
    background_fit: str
    background_opacity: int
    background_focus_x: int
    background_focus_y: int
    background_zoom: int
    background_tile_size: int
    background_blur: int
    background_overlay: int
    background_x: float
    background_y: float
    background_width: int
    background_height: int
    frame_image: str
    frame_slice: int
    package_layers: bool
    decor: list[BubbleDecorLayer]
    inner_border_custom: bool
    inner_border_color: str
    inner_border_alpha: int
    halo_custom: bool
    halo_color: str
    halo_alpha: int
    halo_width: float
    halo_offset_y: float
    halo_grow: float
    content_custom: bool
    content_top: int
    content_bottom: int
    content_left: int


class BubbleDurationPolicy(TypedDict):
    common: int
    result: int | None
    general: int | None
    schedule: int | None
    completion: int | None


class ConversationUsage(TypedDict):
    thread_hash: str
    title: str
    project_key: str
    project_name: str
    completed_at: str
    task_count: int
    measured_count: int
    unavailable_count: int
    legacy_count: int
    total_tokens: int | None


class ProjectUsageSummary(TypedDict):
    project_key: str
    name: str
    conversation_count: int
    matched_count: int
    completed_at: str


class DailyPoint(TypedDict):
    date: str
    tokens: int | None
    average: float | None


class DailyTrend(TypedDict):
    days: list[DailyPoint]
    total: int | None
    average: float | None
    peak_date: str | None


class HourTrend(TypedDict):
    hours: list[int | None]
    total: int | None
    peak_hour: int | None
    average_days: int
    date: str
    average: list[float | None] | None
    versus_average: float | None


class QuotaTrend(TypedDict):
    points: list[tuple[str, float]]
    resets: list[str]
    now_remaining: float | None
    spent: float | None
    observed: int
    group: NotRequired[str]


class ProviderTrend(TypedDict):
    enabled: bool
    hours: HourTrend | None
    quota: dict[str, QuotaTrend]
    daily: DailyTrend


class Trends(TypedDict):
    now_hour: int
    codex: ProviderTrend
    claude_code: ProviderTrend
    antigravity: ProviderTrend


class DeviceActivityColumn(TypedDict):
    key: Literal["total", "codex", "claude_code", "antigravity"]
    label: str
    tokens: int | None
    decrease: float | None
    window: str


class DeviceActivity(TypedDict):
    columns: list[DeviceActivityColumn]
    last_at: str | None


class LimitGroup(TypedDict):
    key: str
    label: str
    limits: list[UsageLimitOption]


class WidgetEmphasisOption(TypedDict):
    key: str
    label: str
    limit_id: str
    slot: Literal["primary", "secondary"]
    observed: bool


class ProviderWidgetEmphasis(TypedDict):
    provider: Provider
    label: str
    enabled: bool
    mode: str
    auto_excluded: list[str]
    options: list[WidgetEmphasisOption]


class WidgetEmphasisDetail(TypedDict):
    providers: list[ProviderWidgetEmphasis]


class ProviderWidgetEmphasisUpdate(TypedDict):
    provider: Provider
    mode: str
    auto_excluded: NotRequired[list[str]]


class ClaudeUsage(TypedDict):
    data: ClaudeCodeUsageSnapshot
    status_line: str | None


class AntigravityUsageSnapshot(ClaudeCodeUsageSnapshot):
    quota_poll_failed: bool


class AntigravityUsage(TypedDict):
    data: AntigravityUsageSnapshot
    status_line: str | None
    cli_detected: bool
    quota_poll_minutes: int


class UsageResponse(TypedDict):
    epoch: int
    enabled: bool
    claude_code_enabled: bool
    antigravity_enabled: bool
    any_enabled: bool
    data: UsageSnapshot
    limits: list[UsageLimitOption]
    limit_groups: list[LimitGroup]
    widget_emphasis_detail: WidgetEmphasisDetail
    controls: list[Control]
    hours: list[int]
    trends: Trends
    device_activity: DeviceActivity
    claude_code: ClaudeUsage | None
    antigravity: AntigravityUsage | None


class ActivityRow(TypedDict):
    title: str
    state: str
    label: str
    action_token: str


class ActivityProject(TypedDict):
    key: str
    label: str
    source: str
    summary: str
    rows: list[ActivityRow]


class ActivityResponse(TypedDict):
    epoch: int
    entries: list[HistoryEntry]
    projects: list[ActivityProject]
    notices: list[NoticeRecord]


class InstallStatus(TypedDict):
    state: str
    message: str
    installed_events: int
    expected_events: int
    detected: NotRequired[bool]


class StatusLineLayout(TypedDict):
    color: bool
    reset_times: bool
    lines: list[list[str]]


class StatusLine(TypedDict):
    state: str
    message: str
    has_original: bool
    observed_at: str | None
    layout: StatusLineLayout


class ClaudeIntegration(TypedDict):
    active: bool
    install: InstallStatus
    work_minutes: int
    waiting_minutes: int
    status_line: StatusLine | None


class AntigravityStatusLine(TypedDict):
    state: str
    message: str
    has_original: bool
    observed_at: str | None


class AntigravityIntegration(TypedDict):
    active: bool
    install: InstallStatus
    work_minutes: int
    waiting_minutes: int
    quota_poll_minutes: int
    cli_detected: bool
    status_line: AntigravityStatusLine | None


class TrustDiagnostic(TypedDict, total=False):
    valid: bool
    approved_count: int
    expected_count: int
    possibly_stale: bool


class MonitorDiagnostic(TypedDict, total=False):
    active: bool
    attached: bool
    tracked_files: int
    active_turns: int
    detected_count: int


class EnvironmentDiagnostic(TypedDict, total=False):
    detected: bool


class ProviderDiagnostic(TypedDict, total=False):
    last_hook_received_at: str | None
    transcript_monitor: MonitorDiagnostic
    turn_end_monitor: MonitorDiagnostic


class Diagnostics(TypedDict, total=False):
    last_error: str
    claude_code: ProviderDiagnostic
    claude_code_transcript: MonitorDiagnostic
    antigravity: ProviderDiagnostic
    antigravity_transcript: MonitorDiagnostic
    global_hook_trust: TrustDiagnostic
    jsonl_monitor: MonitorDiagnostic
    codex_environment: EnvironmentDiagnostic
    last_received_at: str | None
    last_transport: str
    schedule_event_count: int
    providers: dict[str, ProviderDiagnostic]


class StorageStatus(TypedDict):
    available: bool
    message: str
    recovered_path: str | None
    code: str


class ConnectionAlert(TypedDict):
    tool: Provider
    kind: Literal["broken", "found"]


class LogGroup(TypedDict):
    source: str
    reason: str
    count: int


class LogPeriod(TypedDict):
    errors: int
    warnings: int
    recoveries: int
    lastError: str
    short: bool
    restores: int
    refusals: int
    groups: list[LogGroup]


class LogReport(TypedDict):
    bytes: int
    limit: int
    oldest: str
    latest: str
    excluded: int
    unavailable: bool
    day: LogPeriod
    week: LogPeriod
    busy: bool
    writeFailed: bool
    partial: bool
    remaining: int
    developer: bool


class LogTrace(TypedDict):
    enabled: bool


class IntegrationResponse(TypedDict):
    diagnostics: Diagnostics
    codex_active: bool
    codex_detected: bool
    status: str
    install: InstallStatus
    storage: StorageStatus
    claude_code: ClaudeIntegration | None
    antigravity: AntigravityIntegration | None
    # Tools the connection watch asks to (re)connect.
    connection_alerts: list[ConnectionAlert]


class WidgetPreview(Size):
    image: str
    sample: bool


class WidgetPreviewRequest(TypedDict, total=False):
    sample: bool
    expanded: bool


class UsageBoolean(Context):
    key: Literal[
        "quiet_summary",
        "daily_summary_claude_code",
        "daily_summary_antigravity",
        "widget_visible",
        "widget_tasks",
        "widget_today",
        "widget_click_through",
    ]
    value: bool


class UsageNumber(Context):
    key: Literal["widget_opacity", "widget_scale", "chart_days", "daily_summary_hour"]
    value: int


class UsageString(Context):
    key: Literal[
        "widget_shape",
        "widget_emphasis",
        "widget_reset_display",
        "widget_material",
        "widget_theme",
        "widget_color",
        "widget_click_through_hotkey",
    ]
    value: str


class UsageHours(Context):
    key: Literal["widget_hours"]
    value: list[int]


class UsageProviderEmphasis(Context):
    key: Literal["widget_emphasis_provider"]
    value: ProviderWidgetEmphasisUpdate


UsageSetting = (
    UsageBoolean | UsageNumber | UsageString | UsageHours | UsageProviderEmphasis
)


class QueryOptions(Context, total=False):
    provider: Provider
    search: str
    offset: int


class ProjectQuery(QueryOptions):
    kind: Literal["projects"]
    order: NotRequired[Literal["recent", "name", "custom"]]


class ConversationQuery(QueryOptions):
    kind: Literal["conversations"]
    order: NotRequired[Literal["recent", "top"]]


class TaskQuery(QueryOptions):
    kind: Literal["tasks"]
    order: NotRequired[Literal["recent", "top", "time_asc", "input", "output"]]
    limit: NotRequired[int]


UsageQuery = ProjectQuery | ConversationQuery | TaskQuery


class UsageSelect(Context):
    kind: Literal["project", "conversation"]
    key: str
    provider: NotRequired[Provider]


class UsageMove(Context):
    key: str
    direction: Literal[-1, 1]


class UsageAction(Context):
    action: Literal[
        "refresh",
        "clear",
        "clear_device",
        "reset_widget",
        "reset_style",
        "reset_scale",
        "reset_hours",
        "reset_position",
    ]
    provider: NotRequired[Provider]


class ToolPreview(Context):
    operation: Literal["enable", "disable"]
    provider: Provider


class HookPreview(Context):
    operation: Literal["install", "repair", "remove"]
    provider: NotRequired[
        Literal[
            "codex",
            "claude_code",
            "claude_code_status_line",
            "antigravity",
            "antigravity_status_line",
        ]
    ]


IntegrationPreview = ToolPreview | HookPreview


class Plan(TypedDict):
    token: str
    canApply: bool
    changes: list[str]
    warnings: list[str]


class TimeoutSetting(Context):
    key: Literal[
        "claude_code_work_minutes",
        "claude_code_waiting_minutes",
        "antigravity_work_minutes",
        "antigravity_waiting_minutes",
        "antigravity_quota_poll_minutes",
    ]
    value: int


class LayoutSetting(Context):
    key: Literal["status_line_layout"]
    value: StatusLineLayout


IntegrationSetting = TimeoutSetting | LayoutSetting

COMMANDS.update(
    {
        "usage.snapshot": Command("Empty", "UsageResponse", edition="pet-assistant"),
        "usage.widget_preview": Command(
            "WidgetPreviewRequest", "WidgetPreview", edition="pet-assistant"
        ),
        "usage.set": Command(
            "UsageSetting", "AssistantMutation", edition="pet-assistant"
        ),
        "usage.query": Command(
            "UsageQuery", "AssistantMutation", edition="pet-assistant"
        ),
        "usage.select": Command(
            "UsageSelect", "AssistantMutation", edition="pet-assistant"
        ),
        "usage.move": Command(
            "UsageMove", "AssistantMutation", edition="pet-assistant"
        ),
        "usage.action": Command(
            "UsageAction", "AssistantMutation", edition="pet-assistant"
        ),
        "activity.snapshot": Command(
            "Empty", "ActivityResponse", edition="pet-assistant"
        ),
        "activity.clear": Command(
            "Context", "AssistantMutation", edition="pet-assistant"
        ),
        "activity.confirm_all": Command(
            "Context", "AssistantMutation", edition="pet-assistant"
        ),
        "activity.open": Command("Token", "Opened", edition="pet-assistant"),
        "diagnostics.snapshot": Command("Empty", "LogReport", edition="pet-assistant"),
        "diagnostics.refresh": Command("Empty", "LogReport", edition="pet-assistant"),
        "diagnostics.trace": Command("LogTrace", "LogReport", edition="pet-assistant"),
        "diagnostics.open_folder": Command("Empty", "Opened", edition="pet-assistant"),
        "diagnostics.clear": Command("Confirmed", "LogReport", edition="pet-assistant"),
        "integration.snapshot": Command(
            "Empty", "IntegrationResponse", edition="pet-assistant"
        ),
        "integration.preview": Command(
            "IntegrationPreview", "Plan", edition="pet-assistant"
        ),
        "integration.apply": Command(
            "Token", "AssistantMutation", edition="pet-assistant"
        ),
        "integration.set": Command(
            "IntegrationSetting", "AssistantMutation", edition="pet-assistant"
        ),
    }
)
