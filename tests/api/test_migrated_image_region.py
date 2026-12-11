"""Unit tests for the image-region transport (flow.google.com detail page).

Pure parsers and matchers only: the browser path is covered by the live verification
recorded in docs/miki/CAPABILITY-MATRIX.md and by the CLI-level fakes.
"""

from __future__ import annotations

import base64
import json

import pytest

from gflow_cli.api.image import Aspect, ImageRegion
from gflow_cli.api.transports.migrated_image_region import (
    _dims_from_jslog,
    aspect_for_dimensions,
    match_region,
    pending_edit,
    region_edit_reply,
    workflow_id_for_media,
)
from gflow_cli.errors import ConfigurationError, WafRejectionError, WireFormatError

_MEDIA = "f01624d0-0002-42fc-baba-04d72dd98e90"
_SOURCE = "9cf4e242-020f-433d-85cd-4658666142a2"
_WORKFLOW = "3203b694-80b4-4020-8e13-a8dbb9bd344f"
_URL = (
    "https://flow-content.google/image/"
    f"{_MEDIA}?Expires=1796996597&KeyName=labs-flow-prod-cdn-key&Signature=abc"
)
_PROJECT = "00000000-0000-4000-8000-000000000001"


def _frame(payload: object) -> str:
    row = json.dumps([["wrb.fr", "Zzl0ze", json.dumps(payload)]])
    return ")]}'\n\n1234\n" + row


def _edit_payload(*, url: str | None = _URL, dims: object = (1344, 756)) -> object:
    """The measured ``ogiZ0b`` region-edit reply shape (2026-12-11)."""
    details = [
        None,
        1652888328,
        None,
        None,
        None,
        None,
        1,
        None,
        38,
        None,
        None,
        _SOURCE,
        None,
        url,
        3,
        None,
        None,
        _MEDIA,
    ]
    record = [
        _MEDIA,
        None,
        _SOURCE,
        None,
        None,
        None,
        [details],
        None,
        list(dims) if isinstance(dims, tuple) else dims,
        None,
        None,
        [None, url],
    ]
    source = [
        [
            _SOURCE,
            None,
            None,
            ["Red cube displayed", [1, 2], None, None, _WORKFLOW, "GUID", [3, 4]],
            _PROJECT,
        ]
    ]
    return [[record], source]


def _edit_frame(*, url: str | None = _URL, dims: object = (1344, 756)) -> str:
    row = json.dumps([["wrb.fr", "ogiZ0b", json.dumps(_edit_payload(url=url, dims=dims))]])
    return ")]}'\n\n1234\n" + row


def _source_node_payload() -> object:
    return [
        None,
        [
            [
                "11111111-1111-4111-8111-111111111111",
                None,
                None,
                ["Other", [1, 2], None, None, _WORKFLOW, "G", [3, 4]],
                _PROJECT,
            ],
            [
                _SOURCE,
                None,
                None,
                ["Red cube displayed", [1, 2], None, None, _WORKFLOW, "G", [3, 4]],
                _PROJECT,
            ],
        ],
    ]


def test_workflow_id_comes_from_the_media_record_metadata() -> None:
    assert workflow_id_for_media(_frame(_source_node_payload()), _SOURCE) == _WORKFLOW


def test_workflow_id_is_none_for_another_media_and_for_garbage() -> None:
    assert workflow_id_for_media(_frame(_source_node_payload()), _MEDIA) is None
    assert workflow_id_for_media("not a batchexecute body", _SOURCE) is None


def test_region_edit_reply_reads_the_pending_edit_shape() -> None:
    reply = region_edit_reply(_edit_frame())
    assert reply.media_id == _MEDIA
    assert reply.image_url == _URL
    assert (reply.width, reply.height) == (1344, 756)


def test_region_edit_reply_rejects_a_reply_without_a_finished_image() -> None:
    text = _edit_frame(url=None)
    with pytest.raises(WireFormatError, match="no finished image record"):
        region_edit_reply(text)


def test_region_edit_reply_raises_the_wire_refusal() -> None:
    status = [
        7,
        None,
        [["type.googleapis.com/google.rpc.ErrorInfo", ["PUBLIC_ERROR_UNUSUAL_ACTIVITY"]]],
    ]
    row = json.dumps([["wrb.fr", "ogiZ0b", None, None, None, status, "generic"]])
    with pytest.raises(WafRejectionError):
        region_edit_reply(")]}'\n\n1234\n" + row)


def test_region_edit_reply_ignores_a_source_only_reply() -> None:
    with pytest.raises(WireFormatError):
        region_edit_reply(_edit_frame(dims="1344x756"))


def _queued_frame(*, dims: object = None) -> str:
    """The queued ack: a new media record whose details carry no CDN URL."""
    details = [
        None,
        658141923,
        None,
        None,
        None,
        None,
        1,
        None,
        38,
        None,
        None,
        _SOURCE,
    ]
    record = [
        "0e8f273a-926c-4959-979b-1274cdb93de5",
        None,
        _SOURCE,
        None,
        None,
        None,
        [details],
        None,
        dims,
        None,
        None,
        [None, None],
    ]
    source = [[_SOURCE, None, None, ["Red cube"], _PROJECT]]
    row = json.dumps([["wrb.fr", "ogiZ0b", json.dumps([[record], source])]])
    return ")]}'\n\n1234\n" + row


def test_pending_edit_names_the_queued_media_when_the_ack_has_no_image() -> None:
    queued = pending_edit(_queued_frame(), source_media_id=_SOURCE)
    assert queued is not None
    assert queued.media_id == "0e8f273a-926c-4959-979b-1274cdb93de5"
    assert (queued.width, queued.height) == (0, 0)


def test_pending_edit_reads_dims_when_the_queued_ack_carries_them() -> None:
    queued = pending_edit(_queued_frame(dims=[1344, 756]), source_media_id=_SOURCE)
    assert queued is not None
    assert (queued.width, queued.height) == (1344, 756)


def test_pending_edit_ignores_a_reply_for_another_source() -> None:
    assert pending_edit(_queued_frame(), source_media_id=_MEDIA) is None


def test_dims_from_the_stage_jslog_blob() -> None:
    blob = base64.b64encode(
        json.dumps([200, 64, None, None, None, [1344, 756]]).encode()
    ).decode()
    assert _dims_from_jslog(f"378560;track:impression;flow_ve:{blob};mutable:true;index:0") == (
        1344,
        756,
    )
    assert _dims_from_jslog(None) is None
    assert _dims_from_jslog("no blob here") is None


@pytest.mark.parametrize(
    ("width", "height", "aspect"),
    [
        (1344, 756, Aspect.LANDSCAPE),
        (756, 1344, Aspect.PORTRAIT),
        (1024, 1024, Aspect.SQUARE),
        (1365, 768, Aspect.LANDSCAPE),
        (768, 1365, Aspect.PORTRAIT),
        (2016, 864, Aspect.ULTRAWIDE),
        (0, 0, Aspect.LANDSCAPE),
    ],
)
def test_aspect_for_dimensions(width: int, height: int, aspect: Aspect) -> None:
    assert aspect_for_dimensions(width, height) is aspect


def _regions() -> list[ImageRegion]:
    return [
        ImageRegion("Optical breadboard", (100, 270, 771, 303)),
        ImageRegion("Red cube", (341, 234, 288, 268)),
        ImageRegion("Optical mount", (100, 173, 70, 178)),
        ImageRegion("Optical mount", (800, 100, 40, 40)),
    ]


def test_match_region_trims_and_case_folds_the_label() -> None:
    index, region = match_region(_regions(), region="  red CUBE ", region_index=None)
    assert index == 1
    assert region.label == "Red cube"


def test_match_region_prefers_the_first_duplicate_label() -> None:
    index, _ = match_region(_regions(), region="optical mount", region_index=None)
    assert index == 2


def test_match_region_uses_the_0_based_index() -> None:
    index, region = match_region(_regions(), region="ignored", region_index=3)
    assert index == 3
    assert region.bbox == (800, 100, 40, 40)


def test_match_region_rejects_an_out_of_range_index() -> None:
    with pytest.raises(ConfigurationError, match="out of range"):
        match_region(_regions(), region="Red cube", region_index=9)


def test_match_region_reports_the_labels_flow_did_find() -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        match_region(_regions(), region="Green cube", region_index=None)
    detail = str(excinfo.value)
    assert "Green cube" in detail
    assert "Red cube" in detail
    assert "--region-index" in str(excinfo.value.remediation_hint)
