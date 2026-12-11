"""Read and edit image regions on ``flow.google.com``'s image detail page.

Measured live on 2026-12-11 against
``/project/<project_id>/edit/<media_id>`` (en-US, Chrome, Flow's migrated frontend):

* The Select tool is ``button[aria-label="Select"]``; Flow remembers the mode, so it may
  already carry ``aria-pressed="true"`` when the page loads (select mode persists per
  account). Clicking it starts automatic segmentation ("Finding segments", 5-15 s).
* Each segmented object is ``button.segment-box[aria-label="<object name>"]`` with a
  ``getBoundingClientRect``; the labels are model-generated and follow the image.
* Selecting one opens the floating editor:
  ``div.ProseMirror[contenteditable="true"][aria-label^="Describe changes"]`` plus the
  ``Edit / Extract / Color / Remove`` actions.
* Submit is two-stage: ``button[aria-label="Start generation"]`` stages the change and
  adds ``Apply N change(s)`` to the page; **that** button sends the billed ``ogiZ0b``.
  Flow prefixes the region label to the prompt itself ("Red cube: make it ..."), so only
  the user's text is typed.
* The ``ogiZ0b`` reply already carries the finished image: a record whose slot 0 is the
  new media id, whose details (slot 6, index 0) hold the signed ``flow-content.google``
  URL at index 13, and whose slot 8 holds ``[width, height]``. It is a *pending* shape
  compared with a plain i2i reply, so :func:`region_edit_reply` reads it directly
  instead of going through :func:`batchexecute.image_records`.

The direct i2i equivalent (``gflow image i2i`` with the source as ``--ref``) is *not*
used here: Flow's own region submit references the source by its **workflow** id (the
media id at slot 0 of the detail record) and carries a region block with the label and
pixel bbox. A plain i2i body cannot express that block, so it is only an approximation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import structlog
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from gflow_cli.api.image import Aspect, ImageRegion
from gflow_cli.api.transports._common import raise_if_known_landing, safe_page_url
from gflow_cli.api.transports._mc_common import (
    _submit_refusal,  # pyright: ignore[reportPrivateUsage]
    promo_dismissed,
)
from gflow_cli.api.transports.batchexecute import discovery_head, parse_frames
from gflow_cli.api.transports.migrated_upscale import CLICK_TIMEOUT_MS
from gflow_cli.errors import (
    ConfigurationError,
    GFlowError,
    TransportTimeoutError,
    UiSelectorDriftError,
    WireFormatError,
    nothing_submitted,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from playwright.async_api import Locator, Page, Response

log = structlog.get_logger(__name__)

#: The image detail page; the same editor URL the extend flow uses.
IMAGE_DETAIL_URL = "https://flow.google.com/project/{project_id}/edit/{media_id}"
#: The region submit. Its reply is the finished image (see the module docstring).
REGION_EDIT_RPCID = "ogiZ0b"
#: The detail page's own read; any of the load's replies can name the media's workflow id.
DETAIL_READ_RPCIDS = ("Zzl0ze", "vrrFtb")

SELECT_BUTTON = 'button[aria-label="Select"]'
SEGMENT_BOX = "button.segment-box[aria-label]"
REGION_PROMPT = 'div.ProseMirror[contenteditable="true"][aria-label^="Describe changes"]'
EDIT_BUTTON = 'button[aria-label="Edit"]'
START_GENERATION = 'button[aria-label="Start generation"]'
APPLY_CHANGE = re.compile(r"Apply\s+\d+\s+changes?", re.IGNORECASE)
STAGE_CONTAINER = ".stage-container"
HISTORY_IMAGE = "img.image.clickable"

#: Flow's own segmentation budget: 5-15 s measured; 45 s leaves room for a cold load.
SEGMENTS_TIMEOUT_S = 45.0
#: The staged change's Apply button appears within a couple of seconds.
APPLY_TIMEOUT_MS = 20_000
#: A region edit is an image: measured ~10 s end to end; 5 min is the stated ceiling.
RESULT_TIMEOUT_S = 300.0
#: How long the detail page's own read may take to name the media's workflow id.
DETAIL_READ_TIMEOUT_S = 20.0

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_URL_PREFIX = "https://"

#: Every aspect Flow's image settings offer, by the ratio the pixels actually have.
_ASPECT_RATIOS: tuple[tuple[Aspect, float], ...] = (
    (Aspect.SQUARE, 1.0),
    (Aspect.LANDSCAPE, 16 / 9),
    (Aspect.PORTRAIT, 9 / 16),
    (Aspect.LANDSCAPE_FOUR_THREE, 4 / 3),
    (Aspect.PORTRAIT_THREE_FOUR, 3 / 4),
    (Aspect.LANDSCAPE_THREE_TWO, 3 / 2),
    (Aspect.PORTRAIT_TWO_THREE, 2 / 3),
    (Aspect.LANDSCAPE_FIVE_FOUR, 5 / 4),
    (Aspect.PORTRAIT_FOUR_FIVE, 4 / 5),
    (Aspect.ULTRAWIDE, 21 / 9),
    (Aspect.PORTRAIT_ONE_FOUR, 1 / 4),
    (Aspect.LANDSCAPE_FOUR_ONE, 4 / 1),
    (Aspect.PORTRAIT_ONE_EIGHT, 1 / 8),
    (Aspect.LANDSCAPE_EIGHT_ONE, 8 / 1),
)


def aspect_for_dimensions(width: int, height: int) -> Aspect:
    """The Flow aspect a ``width`` x ``height`` image has, nearest by log ratio.

    The direct i2i shape carries the aspect as its own slot; sending the source's own
    aspect is what keeps the edit from reframing it. Falls back to ``16:9`` only for
    nonsensical dimensions.
    """
    if width <= 0 or height <= 0:
        return Aspect.LANDSCAPE
    ratio = width / height
    return min(_ASPECT_RATIOS, key=lambda pair: abs(math.log(ratio / pair[1])))[0]


@dataclass(frozen=True)
class MediaInfo:
    """What the direct route needs from the detail page: the media's workflow and size."""

    workflow_id: str
    width: int
    height: int


@dataclass(frozen=True)
class RegionEditReply:
    """The finished image an ``ogiZ0b`` region submit returned."""

    media_id: str
    image_url: str
    width: int
    height: int


def _drift(detail: str, *, route: str, remediation: str | None = None) -> UiSelectorDriftError:
    """A pre-submit UI failure: nothing reached Flow, so it is not charged."""
    return UiSelectorDriftError(
        detail=detail,
        route=route,
        charged="no",
        remediation_hint=remediation
        or (
            "Flow's image editor changed. Run `gflow image regions <mediaId> --project <id>` "
            "to check the Select tool and segment list, and report the failure with the page "
            "URL if it persists."
        ),
    )


async def open_image_detail(
    page: Page, *, project_id: str, media_id: str, route: str
) -> None:
    """Navigate to the media's detail page and wait for the editor stage."""
    target = IMAGE_DETAIL_URL.format(project_id=project_id, media_id=media_id)
    with nothing_submitted():
        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=45_000)
        except PlaywrightTimeoutError as exc:
            await raise_if_known_landing(page, requested=target, at=route)
            raise _drift(
                f"{route}: {safe_page_url(target)} did not finish loading",
                route=route,
            ) from exc
        try:
            await page.locator(STAGE_CONTAINER).first.wait_for(state="visible", timeout=20_000)
        except PlaywrightTimeoutError as exc:
            await raise_if_known_landing(page, requested=target, at=route)
            raise _drift(
                f"{route}: the image editor stage never rendered on {safe_page_url(page.url)} "
                "(a public/landing page or a moved editor)",
                route=route,
            ) from exc


async def ensure_select_mode(page: Page, *, route: str) -> None:
    """Turn Flow's Select tool on; it may already be on (the mode persists per account)."""
    select = page.locator(SELECT_BUTTON).first
    if not await select.count():
        raise _drift(f"{route}: no {SELECT_BUTTON} on {safe_page_url(page.url)}", route=route)
    if await select.get_attribute("aria-pressed") == "true":
        return
    try:
        await select.click(timeout=CLICK_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        # Measured 2026-12-11: `.rail-hot-zone` (the left navigation rail) intercepts
        # pointer events at the button's centre. The click itself lands with force.
        try:
            await select.click(timeout=CLICK_TIMEOUT_MS, force=True)
        except PlaywrightTimeoutError as exc:
            raise _drift(
                f"{route}: the Select tool did not respond to a click on "
                f"{safe_page_url(page.url)}",
                route=route,
            ) from exc


async def wait_for_segments(
    page: Page, *, route: str, timeout_s: float = SEGMENTS_TIMEOUT_S
) -> None:
    """Wait for Flow's automatic segmentation to finish and render its boxes."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        if await page.locator(SEGMENT_BOX).count():
            return
        await asyncio.sleep(0.5)
    try:
        body = await page.evaluate("() => document.body.innerText.slice(0, 4000)")
    except PlaywrightError:
        body = ""
    finding = "Finding segments" in str(body)
    raise _drift(
        f"{route}: Flow rendered no {SEGMENT_BOX} within {timeout_s:.0f}s after Select "
        f"was enabled on {safe_page_url(page.url)} "
        f"(still finding segments: {'yes' if finding else 'no'})",
        route=route,
    )


async def read_segments(page: Page) -> list[ImageRegion]:
    """Every rendered segment box as ``{label, bbox}``, in DOM order."""
    raw = cast(
        "list[dict[str, Any]]",
        await page.eval_on_selector_all(
            SEGMENT_BOX,
            """els => els.map(e => {
                const r = e.getBoundingClientRect();
                return {label: e.getAttribute('aria-label') || '',
                        bbox: [r.x, r.y, r.width, r.height]};
            })""",
        ),
    )
    regions: list[ImageRegion] = []
    for item in raw:
        box = cast("list[Any]", item.get("bbox") or [])
        if len(box) != 4:
            continue
        regions.append(
            ImageRegion(
                label=str(item.get("label") or ""),
                bbox=(int(box[0]), int(box[1]), int(box[2]), int(box[3])),
            )
        )
    if not regions:
        raise _drift(
            f"migrated image regions: segment boxes vanished while reading them on "
            f"{safe_page_url(page.url)}",
            route="image_regions",
        )
    return regions


async def list_regions_in_page(
    page: Page,
    *,
    project_id: str,
    media_id: str,
    timeout_s: float = SEGMENTS_TIMEOUT_S,
) -> list[ImageRegion]:
    """Open the media's detail page, run Select, and read every segment box."""
    async with promo_dismissed(page):
        await open_image_detail(
            page, project_id=project_id, media_id=media_id, route="image_regions"
        )
        await ensure_select_mode(page, route="image_regions")
        await wait_for_segments(page, route="image_regions", timeout_s=timeout_s)
        regions = await read_segments(page)
    log.info(
        "migrated_image_region.regions",
        media_id=media_id,
        project_id=project_id,
        count=len(regions),
    )
    return regions


def match_region(
    regions: list[ImageRegion], *, region: str, region_index: int | None
) -> tuple[int, ImageRegion]:
    """The ``(index, region)`` the caller asked for.

    Matched by 0-based ``region_index`` first, else by trimmed, case-insensitive label.
    Duplicate labels are possible (two "Optical mount" boxes); the first in DOM order
    wins, which is the order ``gflow image regions`` lists them in.
    """
    if region_index is not None:
        if not 0 <= region_index < len(regions):
            raise ConfigurationError(
                detail=(
                    f"--region-index {region_index} is out of range: this image has "
                    f"{len(regions)} region(s) (0-{len(regions) - 1})."
                ),
                remediation_hint="Run `gflow image regions <mediaId> --project <id>` to list them.",
            )
        return region_index, regions[region_index]
    wanted = region.strip().casefold()
    if not wanted:
        raise ConfigurationError(
            detail="--region must name a region label (or use --region-index).",
            remediation_hint="Run `gflow image regions <mediaId> --project <id>` to list labels.",
        )
    for index, candidate in enumerate(regions):
        if candidate.label.strip().casefold() == wanted:
            return index, candidate
    available = ", ".join(repr(r.label) for r in regions[:20]) or "(none)"
    more = "" if len(regions) <= 20 else f", and {len(regions) - 20} more"
    raise ConfigurationError(
        detail=(
            f"No region labelled {region!r} on this image. Flow found: {available}{more}."
        ),
        remediation_hint=(
            "Region labels are generated per image and change with the image. Run "
            "`gflow image regions <mediaId> --project <id>` and pass one of the labels, or "
            "use --region-index N (0-based)."
        ),
    )


async def _click_or_drift(target: Locator, *, what: str, page: Page, route: str) -> None:
    """Click, falling back to a forced click when a page overlay intercepts pointers."""
    try:
        await target.click(timeout=CLICK_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        try:
            await target.click(timeout=CLICK_TIMEOUT_MS, force=True)
        except PlaywrightTimeoutError as exc:
            raise _drift(
                f"{route}: {what} did not respond to a click on {safe_page_url(page.url)}",
                route=route,
            ) from exc


async def _fill_region_prompt(page: Page, prompt: str, *, route: str) -> None:
    """Type the user's prompt into the floating region editor (Flow adds the label prefix)."""
    from gflow_cli.api.transports._mc_page_guards import insert_prompt_text

    box = page.locator(REGION_PROMPT).first
    try:
        await box.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeoutError as exc:
        raise _drift(
            f"{route}: the region editor ({REGION_PROMPT}) did not open after selecting a "
            f"segment on {safe_page_url(page.url)}",
            route=route,
        ) from exc
    await _click_or_drift(box, what="the region prompt box", page=page, route=route)
    await insert_prompt_text(page, prompt, selector=REGION_PROMPT)


async def _stage_and_apply(page: Page, *, route: str) -> None:
    """Click Start generation, then the Apply button it stages."""
    start = page.locator(START_GENERATION).first
    if not await start.count():
        raise _drift(
            f"{route}: no {START_GENERATION} on {safe_page_url(page.url)}",
            route=route,
        )
    await _click_or_drift(start, what="the Start generation control", page=page, route=route)
    apply = page.locator("button").filter(has_text=APPLY_CHANGE).first
    try:
        await apply.wait_for(state="visible", timeout=APPLY_TIMEOUT_MS)
    except PlaywrightTimeoutError as exc:
        raise _drift(
            f"{route}: Flow staged no change (no 'Apply N change' button) after Start "
            f"generation on {safe_page_url(page.url)}; nothing was submitted",
            route=route,
        ) from exc
    await _click_or_drift(apply, what="the Apply change control", page=page, route=route)


def workflow_id_for_media(text: str, media_id: str) -> str | None:
    """The workflow id in a project/detail read for ``media_id``, or ``None``.

    The measured record shape is
    ``[media_id, null, null, [title, [t], null, null, workflow_id, guid, [t]], project_id]``,
    whose metadata puts the workflow id at index 4 (``Zzl0ze`` project listing and
    ``vrrFtb`` detail read).
    """
    for _rpcid, payload in parse_frames(text):
        found = _find_media_node(payload, media_id)
        if found is not None:
            return found
    return None


def _find_media_node(node: object, media_id: str) -> str | None:
    if isinstance(node, list):
        items = cast("list[Any]", node)
        if len(items) >= 4 and items[0] == media_id:
            meta = items[3]
            if isinstance(meta, list) and len(meta) > 4:
                workflow = cast("list[Any]", meta)[4]
                if isinstance(workflow, str) and _UUID.match(workflow):
                    return workflow
        for child in items:
            found = _find_media_node(child, media_id)
            if found is not None:
                return found
    return None


def _dims_from_jslog(value: str | None) -> tuple[int, int] | None:
    """The ``[width, height]`` a stage's ``jslog`` analytics blob carries."""
    if not value or "flow_ve:" not in value:
        return None
    blob = value.split("flow_ve:", 1)[1].split(";", 1)[0]
    try:
        data = json.loads(base64.b64decode(blob + "=" * (-len(blob) % 4)))
    except (ValueError, TypeError):
        return None
    dims: list[tuple[int, int]] = []

    def walk(node: object) -> None:
        if isinstance(node, list):
            items = cast("list[Any]", node)
            if (
                len(items) == 2
                and type(items[0]) is int
                and type(items[1]) is int
                and items[0] > 0
                and items[1] > 0
            ):
                dims.append((items[0], items[1]))
            for child in items:
                walk(child)

    walk(data)
    return dims[-1] if dims else None


async def _stage_dimensions(page: Page) -> tuple[int, int] | None:
    """The open media's pixel size, from the stage's own analytics blob or its image."""
    try:
        jslog = await page.locator(STAGE_CONTAINER).first.get_attribute("jslog")
    except PlaywrightError:
        jslog = None
    dims = _dims_from_jslog(jslog)
    if dims is not None:
        return dims
    try:
        raw = cast(
            "list[dict[str, Any]]",
            await page.eval_on_selector_all(
                HISTORY_IMAGE,
                """els => els.map(e => ({w: e.naturalWidth, h: e.naturalHeight}))
                        .filter(o => o.w > 0 && o.h > 0)""",
            ),
        )
    except PlaywrightError:
        return None
    for item in raw:
        return (int(item["w"]), int(item["h"]))
    return None


async def read_media_info(
    page: Page,
    *,
    project_id: str,
    media_id: str,
    timeout_s: float = DETAIL_READ_TIMEOUT_S,
) -> MediaInfo | None:
    """The media's workflow id and pixel size from its detail page, or ``None``.

    ``None`` means the page did not expose what the direct i2i shape needs; the caller
    falls back to the two-stage region editor rather than guessing.
    """
    loop = asyncio.get_running_loop()
    found: asyncio.Future[str] = loop.create_future()

    async def on_response(response: Response) -> None:
        url = str(getattr(response, "url", ""))
        if "batchexecute" not in url:
            return
        if not any(f"rpcids={rpcid}" in url for rpcid in DETAIL_READ_RPCIDS):
            return
        try:
            text = await response.text()
        except Exception as exc:  # noqa: BLE001 - an evicted body is not a failure here
            log.debug("migrated_image_region.detail_body_unreadable", error=str(exc))
            return
        workflow = workflow_id_for_media(text, media_id)
        if workflow and not found.done():
            found.set_result(workflow)

    page.on("response", on_response)
    try:
        async with promo_dismissed(page):
            await open_image_detail(
                page, project_id=project_id, media_id=media_id, route="image_region_edit"
            )
            try:
                workflow = await asyncio.wait_for(found, timeout_s)
            except TimeoutError:
                # A landing page raises the account-specific error; otherwise the caller
                # falls back to the region editor, which reports the real drift itself.
                await raise_if_known_landing(
                    page,
                    requested=IMAGE_DETAIL_URL.format(project_id=project_id, media_id=media_id),
                    at="image_region_edit",
                )
                log.info("migrated_image_region.no_workflow_id", media_id=media_id)
                return None
            dims = await _stage_dimensions(page)
            if dims is None:
                log.info("migrated_image_region.no_stage_dimensions", media_id=media_id)
                return None
    finally:
        page.remove_listener("response", on_response)
    return MediaInfo(workflow_id=workflow, width=dims[0], height=dims[1])


def _edit_record(payload: object) -> RegionEditReply | None:
    if isinstance(payload, list):
        items = cast("list[Any]", payload)
        if len(items) >= 9 and isinstance(items[0], str) and _UUID.match(items[0]):
            details = _first_detail(items[6])
            url = _detail_url(details)
            dims = _dims_slot(items)
            if url is not None and dims is not None:
                return RegionEditReply(
                    media_id=items[0], image_url=url, width=dims[0], height=dims[1]
                )
        for child in items:
            found = _edit_record(child)
            if found is not None:
                return found
    return None


def _dims_slot(items: list[Any]) -> tuple[int, int] | None:
    """The record's ``[width, height]``: slot 8 as measured, else its first such pair."""
    if len(items) > 8 and _is_dims(items[8]):
        dims = cast("list[Any]", items[8])
        return (int(dims[0]), int(dims[1]))
    for child in items:
        if _is_dims(child):
            dims = cast("list[Any]", child)
            return (int(dims[0]), int(dims[1]))
    return None


def _is_dims(node: object) -> bool:
    return (
        isinstance(node, list)
        and len(node) == 2
        and type(cast("list[Any]", node)[0]) is int
        and type(cast("list[Any]", node)[1]) is int
        and cast("list[Any]", node)[0] > 0
        and cast("list[Any]", node)[1] > 0
    )


def _first_detail(container: object) -> list[Any] | None:
    if isinstance(container, list) and container and isinstance(container[0], list):
        return cast("list[Any]", container[0])
    return None


def _detail_url(details: list[Any] | None) -> str | None:
    """The signed CDN URL at details[13] (measured), else the first HTTPS URL there."""
    if details is not None:
        if len(details) > 13:
            value = details[13]
            if isinstance(value, str) and value.startswith(_URL_PREFIX):
                return value
        for value in details:
            if isinstance(value, str) and value.startswith(_URL_PREFIX):
                return value
    return None


def region_edit_reply(text: str) -> RegionEditReply:
    """The finished region edit in an ``ogiZ0b`` reply; raises on refusal or drift."""
    refusal = _submit_refusal(text, (REGION_EDIT_RPCID,))
    if refusal is not None:
        raise refusal
    for rpcid, payload in parse_frames(text):
        if rpcid != REGION_EDIT_RPCID:
            continue
        found = _edit_record(payload)
        if found is not None:
            return found
    raise WireFormatError(
        detail=(
            "the region edit submit returned no finished image record "
            "(new media id + details[13] URL + [width, height])"
        ),
        route=f"batchexecute:{REGION_EDIT_RPCID}",
    )


@dataclass(frozen=True)
class PendingEdit:
    """A region submit Flow queued: the new media id, and its size when the ack knows it."""

    media_id: str
    width: int
    height: int


def pending_edit(text: str, *, source_media_id: str) -> PendingEdit | None:
    """The queued new-media id in an ``ogiZ0b`` ack that carries no finished image yet.

    Measured 2026-12-11: the same endpoint sometimes answers with a record whose details
    (slot 6) name the source at index 11 but hold no CDN URL, and whose slot 8 may be
    absent; the page then polls until the image is ready. The record's slot 0 is still the
    new media id, which the project listing resolves to an image URL once it is ready.
    """
    for _rpcid, payload in parse_frames(text):
        found = _pending_record(payload, source_media_id)
        if found is not None:
            return found
    return None


def _pending_record(node: object, source_media_id: str) -> PendingEdit | None:
    if isinstance(node, list):
        items = cast("list[Any]", node)
        if len(items) >= 7 and isinstance(items[0], str) and _UUID.match(items[0]):
            source = items[2]
            details = _first_detail(items[6])
            if source == source_media_id or (
                details is not None
                and len(details) > 11
                and details[11] == source_media_id
            ):
                dims = _dims_slot(items)
                return PendingEdit(
                    media_id=items[0],
                    width=dims[0] if dims else 0,
                    height=dims[1] if dims else 0,
                )
        for child in items:
            found = _pending_record(child, source_media_id)
            if found is not None:
                return found
    return None


async def _finished_reply_for_pending(
    page: Page,
    *,
    project_id: str,
    pending: PendingEdit,
    found: asyncio.Future[RegionEditReply],
    deadline: float,
) -> RegionEditReply:
    """Poll the project listing until Flow lists the queued media's image URL."""
    from gflow_cli.api.transports.migrated_character import read_project

    while asyncio.get_running_loop().time() < deadline:
        if found.done():
            return await found
        try:
            read = await read_project(page, project_id, timeout_s=30.0)
        except GFlowError as exc:
            log.info(
                "migrated_image_region.project_read_retry",
                media_id=pending.media_id,
                error_class=type(exc).__name__,
            )
        else:
            url = read.media_urls.get(pending.media_id)
            if url:
                log.info("migrated_image_region.pending_resolved", media_id=pending.media_id)
                return RegionEditReply(
                    media_id=pending.media_id,
                    image_url=url,
                    width=pending.width,
                    height=pending.height,
                )
        await asyncio.sleep(3)
    if found.done():
        return await found
    raise WireFormatError(
        detail=(
            f"the region edit finished as media {pending.media_id}, but Flow's project "
            "listing never exposed its image URL within the timeout"
        ),
        route="image_region_edit",
    )


async def region_edit_in_page(
    page: Page,
    *,
    project_id: str,
    media_id: str,
    region: str,
    prompt: str,
    region_index: int | None = None,
    timeout_s: float = RESULT_TIMEOUT_S,
) -> RegionEditReply:
    """Drive the two-stage region edit on the image detail page and read its result."""
    route = "image_region_edit"
    pending: list[str] = []
    queued: list[PendingEdit] = []
    loop = asyncio.get_running_loop()
    found: asyncio.Future[RegionEditReply] = loop.create_future()

    async def on_response(response: Response) -> None:
        url = str(getattr(response, "url", ""))
        if "batchexecute" not in url or f"rpcids={REGION_EDIT_RPCID}" not in url:
            return
        try:
            text = await response.text()
        except Exception as exc:  # noqa: BLE001 - evicted body; the timeout reports it
            log.debug("migrated_image_region.submit_body_unreadable", error=str(exc))
            return
        try:
            reply = region_edit_reply(text)
        except WireFormatError as exc:
            # Measured 2026-12-11: Flow may queue the edit and answer without an image yet;
            # the new media id still tells the caller what to poll for.
            queued_edit = pending_edit(text, source_media_id=media_id)
            if queued_edit is not None:
                queued.append(queued_edit)
            pending.append(text)
            log.warning(
                "migrated_image_region.queued_reply",
                chars=len(text),
                queued=queued_edit.media_id if queued_edit else None,
                error=str(exc)[:200],
            )
            return
        except GFlowError as exc:  # a refusal: the first outcome wins
            if not found.done():
                found.set_exception(exc)
            return
        if not found.done():
            found.set_result(reply)

    async with promo_dismissed(page):
        await open_image_detail(page, project_id=project_id, media_id=media_id, route=route)
        await ensure_select_mode(page, route=route)
        await wait_for_segments(page, route=route)
        regions = await read_segments(page)
        target_index, chosen = match_region(regions, region=region, region_index=region_index)
        log.info(
            "migrated_image_region.selected",
            media_id=media_id,
            label=chosen.label,
            bbox=list(chosen.bbox),
        )

        boxes = page.locator(SEGMENT_BOX)
        await _click_or_drift(
            boxes.nth(target_index), what=f"the {chosen.label!r} segment", page=page, route=route
        )
        await _fill_region_prompt(page, prompt, route=route)

        page.on("response", on_response)
        try:
            await _stage_and_apply(page, route=route)
            deadline = loop.time() + timeout_s
            try:
                # A finished-image ack normally arrives within seconds.
                reply = await asyncio.wait_for(asyncio.shield(found), min(30.0, timeout_s))
            except TimeoutError:
                if queued:
                    # The ack queued the edit without an image URL: the project listing
                    # exposes the URL once Flow finishes rendering it.
                    reply = await _finished_reply_for_pending(
                        page,
                        project_id=project_id,
                        pending=queued[-1],
                        found=found,
                        deadline=deadline,
                    )
                elif pending:
                    raise WireFormatError(
                        detail=(
                            f"the region edit submit ({REGION_EDIT_RPCID}) returned "
                            f"{len(pending)} reply body(ies), none with a finished image "
                            "record (new media id + CDN URL + [width, height])"
                        ),
                        route=f"batchexecute:{REGION_EDIT_RPCID}",
                        discovery={
                            "responses": len(pending),
                            "last_head": discovery_head(pending[-1]),
                        },
                    ) from None
                else:
                    raise TransportTimeoutError(
                        detail=(
                            f"Timed out after {timeout_s:.0f}s waiting for the region edit "
                            f"({REGION_EDIT_RPCID}) response from Flow"
                        ),
                        route=route,
                        charged="maybe",
                        remediation_hint=(
                            "The change was submitted, so check the project for the new image "
                            "before re-running; a re-run submits and spends another image."
                        ),
                    ) from None
        finally:
            page.remove_listener("response", on_response)
    log.info(
        "migrated_image_region.completed",
        source_media_id=media_id,
        media_id=reply.media_id,
        width=reply.width,
        height=reply.height,
    )
    return reply
