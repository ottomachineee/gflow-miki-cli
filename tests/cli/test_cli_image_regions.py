"""CLI tests for `gflow image regions` and `gflow image region-edit`."""

from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from click.testing import CliRunner

from gflow_cli.api.image import ImageRegion, Model, RegionEditResult
from gflow_cli.api.submit_policy import BrowserVisibility

_MEDIA_ID = "3a56bb5e-92a2-44f4-9992-3c6a9bf0cd14"
_PROJECT_ID = "ffb768fb-cf2d-48b7-a135-92978667c37d"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "home"
    (root / "profile_default").mkdir(parents=True)
    monkeypatch.setenv("GFLOW_CLI_HOME", str(root))
    return root


def _mock_client(
    *,
    regions: list[ImageRegion] | None = None,
    media_name: str = "new-media-uuid",
    width: int = 1344,
    height: int = 756,
) -> MagicMock:
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.visibility = BrowserVisibility.HEADED
    client.list_image_regions = AsyncMock(return_value=regions or [])

    async def _edit(**kwargs: object) -> RegionEditResult:
        out_dir = Path(str(kwargs["out_dir"]))
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"{media_name}.jpg"
        target.write_bytes(b"\xff\xd8\xff" + b"\x00" * 16)
        return RegionEditResult(
            media_name=media_name,
            local_path=target,
            width=width,
            height=height,
            region=str(kwargs["region"]),
            prompt=str(kwargs["prompt"]),
            route="direct",
            image_url="https://flow-content.google/image/new?Signature=abc",
        )

    client.region_edit_image = AsyncMock(side_effect=_edit)
    return client


def _invoke(
    runner: CliRunner,
    args: list[str],
    *,
    client: MagicMock | None = None,
    catalog_project: str | None = None,
):
    from gflow_cli.cli import main

    with ExitStack() as stack:
        stack.enter_context(
            patch("gflow_cli.cli_image._lookup_project_in_catalog", return_value=catalog_project)
        )
        if client is not None:
            stack.enter_context(patch("gflow_cli.cli_image.FlowApiClient", return_value=client))
        else:
            stack.enter_context(patch("gflow_cli.cli_image.FlowApiClient"))
        return runner.invoke(main, args, catch_exceptions=False)


def test_regions_json_lists_labels_and_boxes(home: Path) -> None:
    client = _mock_client(
        regions=[
            ImageRegion("Optical breadboard", (100, 270, 771, 303)),
            ImageRegion("Red cube", (341, 234, 288, 268)),
        ]
    )
    result = _invoke(
        CliRunner(),
        ["image", "regions", _MEDIA_ID, "--project", _PROJECT_ID, "--json"],
        client=client,
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "ok"
    assert data["media_id"] == _MEDIA_ID
    assert data["project_id"] == _PROJECT_ID
    assert data["regions"] == [
        {"label": "Optical breadboard", "bbox": [100, 270, 771, 303]},
        {"label": "Red cube", "bbox": [341, 234, 288, 268]},
    ]
    assert client.list_image_regions.await_args.kwargs == {
        "media_id": _MEDIA_ID,
        "project_id": _PROJECT_ID,
    }


def test_regions_table_names_each_region(home: Path) -> None:
    client = _mock_client(regions=[ImageRegion("Red cube", (341, 234, 288, 268))])
    result = _invoke(
        CliRunner(), ["image", "regions", _MEDIA_ID, "--project", _PROJECT_ID], client=client
    )
    assert result.exit_code == 0, result.output
    assert "Red cube" in result.output
    assert "341, 234, 288, 268" in result.output


def test_regions_resolves_the_project_from_the_catalog(home: Path) -> None:
    client = _mock_client(regions=[ImageRegion("Red cube", (1, 2, 3, 4))])
    result = _invoke(
        CliRunner(),
        ["image", "regions", _MEDIA_ID, "--json"],
        client=client,
        catalog_project=_PROJECT_ID,
    )
    assert result.exit_code == 0, result.output
    assert client.list_image_regions.await_args.kwargs["project_id"] == _PROJECT_ID


def test_regions_fails_fast_without_a_project(home: Path) -> None:
    with patch("gflow_cli.cli_image.FlowApiClient") as fake_client:
        result = _invoke(
            CliRunner(), ["image", "regions", _MEDIA_ID, "--json"], catalog_project=None
        )
    assert result.exit_code == 2, result.output
    assert "--project" in result.output
    fake_client.assert_not_called()


def test_regions_rejects_a_malformed_media_id(home: Path) -> None:
    result = _invoke(
        CliRunner(), ["image", "regions", "not-a-uuid", "--project", _PROJECT_ID]
    )
    assert result.exit_code == 2, result.output


def test_region_edit_json_downloads_and_reports_the_result(
    home: Path, tmp_path: Path
) -> None:
    client = _mock_client()
    out = tmp_path / "edits"
    result = _invoke(
        CliRunner(),
        [
            "image",
            "region-edit",
            _MEDIA_ID,
            "--project",
            _PROJECT_ID,
            "--region",
            "Red cube",
            "--prompt",
            "make it glossy blue glass",
            "--out",
            str(out),
            "--json",
        ],
        client=client,
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "ok"
    assert data["media_id"] == _MEDIA_ID
    assert data["project_id"] == _PROJECT_ID
    assert data["media_name"] == "new-media-uuid"
    assert data["local_path"] == str(out / "new-media-uuid.jpg")
    assert (out / "new-media-uuid.jpg").is_file()
    assert data["width"] == 1344
    assert data["height"] == 756
    assert data["region"] == "Red cube"
    assert data["prompt"] == "make it glossy blue glass"
    assert data["route"] == "direct"
    kwargs = client.region_edit_image.await_args.kwargs
    assert kwargs["media_id"] == _MEDIA_ID
    assert kwargs["project_id"] == _PROJECT_ID
    assert kwargs["region"] == "Red cube"
    assert kwargs["prompt"] == "make it glossy blue glass"
    assert kwargs["route"] == "auto"
    assert kwargs["model"] is Model.NARWHAL


def test_region_edit_matches_by_index_when_no_label(home: Path, tmp_path: Path) -> None:
    client = _mock_client()
    result = _invoke(
        CliRunner(),
        [
            "image",
            "region-edit",
            _MEDIA_ID,
            "--project",
            _PROJECT_ID,
            "--region-index",
            "2",
            "--prompt",
            "make it glossy",
            "--out",
            str(tmp_path / "out"),
            "--json",
        ],
        client=client,
    )
    assert result.exit_code == 0, result.output
    assert client.region_edit_image.await_args.kwargs["region_index"] == 2


def test_region_edit_requires_a_region_or_an_index(home: Path, tmp_path: Path) -> None:
    result = _invoke(
        CliRunner(),
        [
            "image",
            "region-edit",
            _MEDIA_ID,
            "--project",
            _PROJECT_ID,
            "--prompt",
            "make it glossy",
        ],
        client=_mock_client(),
    )
    assert result.exit_code == 2, result.output
    assert "--region" in result.output


def test_region_edit_rejects_an_empty_prompt(home: Path) -> None:
    result = _invoke(
        CliRunner(),
        [
            "image",
            "region-edit",
            _MEDIA_ID,
            "--project",
            _PROJECT_ID,
            "--region",
            "Red cube",
            "--prompt",
            "   ",
        ],
        client=_mock_client(),
    )
    assert result.exit_code == 2, result.output
