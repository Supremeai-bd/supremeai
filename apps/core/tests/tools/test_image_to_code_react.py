# বাংলা মন্তব্য: Image-to-Code টুলের React/Flutter output ফাংশনালিটি টেস্ট।

from unittest.mock import AsyncMock, patch

import pytest
from core.tools.code.image_to_code import ImageToCode


@pytest.fixture
def mock_image_to_code():
    # বাংলা (#1580): test যে class import করে (core.tools.code.*) সেটিই patch — আগে dual-copy path।
    with patch(
        "core.tools.code.image_to_code.ImageToCode._encode_image_file",
        return_value="dummy_base64",
    ):
        yield


@pytest.mark.anyio
@pytest.mark.anyio
async def test_figma_to_react(mock_image_to_code):
    # বাংলা মন্তব্য: Figma/UI screenshot থেকে React component জেনারেশন টেস্ট
    converter = ImageToCode()

    with patch(
        "brain.model_router.ModelRouter.async_route_and_generate",
        new_callable=AsyncMock,
    ) as mock_acompletion:
        mock_acompletion.return_value = {
            "success": True,
            "text": """
import React from 'react';

export function GeneratedComponent() {
    return (
        <div className="container mx-auto p-4">
            <h1 className="text-2xl font-bold">Hello World</h1>
        </div>
    );
}
""",
        }

        result = await converter.figma_to_react("test_image.png", framework="react")

    assert result is not None
    assert "GeneratedComponent" in result.code
    assert "react" in result.framework.lower()


@pytest.mark.anyio
@pytest.mark.anyio
async def test_figma_to_flutter(mock_image_to_code):
    # বাংলা মন্তব্য: Figma/UI screenshot থেকে Flutter widget জেনারেশন টেস্ট
    converter = ImageToCode()

    with patch(
        "brain.model_router.ModelRouter.async_route_and_generate",
        new_callable=AsyncMock,
    ) as mock_acompletion:
        mock_acompletion.return_value = {
            "success": True,
            "text": """
import 'package:flutter/material.dart';

class GeneratedWidget extends StatelessWidget {
    @override
    Widget build(BuildContext context) {
        return Container(
            padding: EdgeInsets.all(16),
            child: Text('Hello World'),
        );
    }
}
""",
        }

        result = await converter.figma_to_react("test_image.png", framework="flutter")

    assert result is not None
    assert "GeneratedWidget" in result.code
    assert "flutter" in result.framework.lower()


@pytest.mark.anyio
@pytest.mark.anyio
async def test_extract_color_palette(mock_image_to_code):
    # বাংলা মন্তব্য: Color palette extraction এবং CSS variable generation টেস্ট
    converter = ImageToCode()

    with patch(
        "brain.model_router.ModelRouter.async_route_and_generate",
        new_callable=AsyncMock,
    ) as mock_acompletion:
        mock_acompletion.return_value = {
            "success": True,
            "text": """
{
    "palette": ["#FF5733", "#33FF57", "#3357FF"],
    "css_variables": {
        "primary": "#FF5733",
        "secondary": "#33FF57"
    }
}
""",
        }

        result = await converter.extract_color_palette("test_image.png")

    assert result is not None
    assert len(result.palette) == 3
    assert result.css_variables["primary"] == "#FF5733"


@pytest.mark.anyio
@pytest.mark.anyio
async def test_detect_component_tree(mock_image_to_code):
    # বাংলা মন্তব্য: Component tree extraction (nested components) টেস্ট
    converter = ImageToCode()

    with patch(
        "brain.model_router.ModelRouter.async_route_and_generate",
        new_callable=AsyncMock,
    ) as mock_acompletion:
        mock_acompletion.return_value = {
            "success": True,
            "text": """
[
    {
        "name": "Container",
        "type": "component",
        "children": [
            {"name": "Header", "type": "component"},
            {"name": "Content", "type": "component"}
        ]
    }
]
""",
        }

        result = await converter.detect_component_tree("test_image.png")

    assert result is not None
    assert len(result.tree) == 1
    assert result.tree[0]["name"] == "Container"


# ————— #2580 C: OCR-first pipeline (vision key ঐচ্ছিক) —————


@pytest.mark.anyio
async def test_ocr_first_path_skips_vision_when_text_found(mock_image_to_code):
    """text-heavy ছবি: local OCR + text LLM — কোনো cloud vision key ছাড়াই।"""
    converter = ImageToCode()
    with (
        patch.object(ImageToCode, "_extract_text_ocr", return_value="Welcome to SupremeAI\nLogin"),
        patch.object(ImageToCode, "_call_text_model", new_callable=AsyncMock) as mock_text,
    ):
        mock_text.return_value = "<div>Welcome to SupremeAI</div>"
        result = await converter.generate_code_from_bytes(b"fake-png-bytes")

    assert result["status"] == "success"
    assert result["pipeline"] == "ocr_text"
    assert "Welcome to SupremeAI" in mock_text.call_args.args[0]
    mock_text.assert_awaited_once()


@pytest.mark.anyio
async def test_empty_ocr_falls_back_to_vision(mock_image_to_code):
    """টেক্সট না পেলে (টেক্সটহীন ছবি) পুরনো vision path — VLM ঐচ্ছিক ফলব্যাক।"""
    converter = ImageToCode()
    with (
        patch.object(ImageToCode, "_extract_text_ocr", return_value=""),
        patch.object(ImageToCode, "_call_vision_model", new_callable=AsyncMock) as mock_vision,
    ):
        mock_vision.return_value = {
            "status": "success",
            "framework": "react",
            "styling": "tailwind",
            "code": "<div />",
        }
        result = await converter.generate_code_from_bytes(b"fake-png-bytes")

    mock_vision.assert_awaited_once()
    assert result["status"] == "success"
    assert result["pipeline"] == "vision"


@pytest.mark.anyio
async def test_no_ocr_text_and_vision_down_is_honest_error(mock_image_to_code):
    """OCR খালি + vision ব্যর্থ → সৎ error; কোনো বানানো কোড ফেরত নয় (zero-stub)।"""
    converter = ImageToCode()
    with (
        patch.object(ImageToCode, "_extract_text_ocr", return_value=""),
        patch.object(ImageToCode, "_call_vision_model", new_callable=AsyncMock) as mock_vision,
    ):
        mock_vision.return_value = {"status": "error", "error": "vision unavailable"}
        result = await converter.generate_code_from_bytes(b"fake-png-bytes")

    assert result["status"] == "error"
    assert "vision unavailable" in result["error"]
    assert "no OCR text found" in result["error"]
    assert "code" not in result


@pytest.mark.anyio
async def test_prefer_vision_skips_ocr(mock_image_to_code):
    """prefer_vision=True পুরনো আচরণ রাখে — OCR কলই হয় না।"""
    converter = ImageToCode()
    with (
        patch.object(ImageToCode, "_extract_text_ocr") as mock_ocr,
        patch.object(ImageToCode, "_call_vision_model", new_callable=AsyncMock) as mock_vision,
    ):
        mock_vision.return_value = {
            "status": "success",
            "framework": "react",
            "styling": "tailwind",
            "code": "<div />",
        }
        result = await converter.generate_code_from_bytes(b"fake-png-bytes", prefer_vision=True)

    mock_ocr.assert_not_called()
    assert result["pipeline"] == "vision"
