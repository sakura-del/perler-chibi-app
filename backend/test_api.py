import base64
import io
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import app as backend_app
import gen_cards


def _make_exif_rotated_jpeg() -> bytes:
    """构造带 EXIF Orientation=6 (顺时针90度旋转) 的测试图片：原始存储宽80高160，转正后宽160高80"""
    img = Image.new("RGB", (80, 160), (245, 220, 190))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 20, 70, 140], fill=(210, 60, 80))
    draw.ellipse([20, 40, 60, 100], fill=(40, 90, 200))

    exif = Image.Exif()
    exif[274] = 6  # Orientation = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """为每个测试用例隔离独立的 SQLite 数据库并启用 mock 模式"""
    db_file = tmp_path / "test_cards.db"
    monkeypatch.setattr(backend_app, "DB_PATH", str(db_file))
    monkeypatch.setenv("IMAGE_PROVIDER", "mock")
    backend_app.init_db()
    return db_file, tmp_path


def test_gen_cards_and_card_query(isolated_env):
    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=5, credits=2, out_dir=str(tmp_path))

    with open(out_file, "r", encoding="utf-8") as f:
        codes = [line.strip() for line in f if line.strip()]

    assert len(codes) == 5
    assert len(set(codes)) == 5
    pattern = re.compile(r"^PD2-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}$")
    for code in codes:
        assert pattern.match(code), f"卡密格式不符: {code}"

    with TestClient(backend_app.app) as client:
        resp = client.get(f"/api/card/{codes[0]}")
        assert resp.status_code == 200
        assert resp.json() == {"code": codes[0], "credits_left": 2, "total_credits": 2}

        not_found = client.get("/api/card/PD2-AAAA-BBBB")
        assert not_found.status_code == 404


def test_exif_normalization():
    raw = _make_exif_rotated_jpeg()
    normalized = backend_app.normalize_input_image(raw, max_side=1024)
    with Image.open(io.BytesIO(normalized)) as im:
        assert im.format == "PNG"
        # Orientation=6 转正后宽应大于高 (160x80)
        assert im.width == 160
        assert im.height == 80


def test_redraw_credit_deduction_rollback_and_exhaustion(isolated_env, monkeypatch):
    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=2, credits=2, out_dir=str(tmp_path))
    with open(out_file, "r", encoding="utf-8") as f:
        code = f.readline().strip()

    jpeg_bytes = _make_exif_rotated_jpeg()

    with TestClient(backend_app.app) as client:
        # 1. 初次查卡余额为 2
        r0 = client.get(f"/api/card/{code}")
        assert r0.status_code == 200
        assert r0.json()["credits_left"] == 2

        # 2. 正常调用 mock 重绘，扣减为 1，返回有效 1:1 PNG DataURL
        r1 = client.post(
            "/api/chibi-redraw",
            data={"card_code": code},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["credits_left"] == 1
        assert body1["provider"] == "mock"
        assert body1["image_base64"].startswith("data:image/png;base64,")

        b64_payload = body1["image_base64"].split(",", 1)[1]
        with Image.open(io.BytesIO(base64.b64decode(b64_payload))) as out_im:
            assert out_im.format == "PNG"
            assert out_im.width == out_im.height

        # 3. 模拟下游模型抛出 RuntimeError，验证返回 502 且额度自动回滚保持为 1
        class FailingProvider(backend_app.ImageEditProvider):
            async def to_chibi_png(self, png_bytes: bytes) -> bytes:
                raise RuntimeError("模拟模型超时或内容安全拦截")

        monkeypatch.setattr(
            backend_app,
            "get_active_provider",
            lambda: ("mock", FailingProvider()),
        )

        r_fail = client.post(
            "/api/chibi-redraw",
            data={"card_code": code},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r_fail.status_code == 502
        assert "未扣除卡密次数" in r_fail.json()["detail"]

        r_check = client.get(f"/api/card/{code}")
        assert r_check.status_code == 200
        assert r_check.json()["credits_left"] == 1

        # 4. 恢复 MockProvider，耗尽最后 1 次额度
        monkeypatch.undo()
        monkeypatch.setattr(backend_app, "DB_PATH", str(isolated_env[0]))
        monkeypatch.setenv("IMAGE_PROVIDER", "mock")

        r2 = client.post(
            "/api/chibi-redraw",
            data={"card_code": code},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r2.status_code == 200
        assert r2.json()["credits_left"] == 0

        # 5. 额度为 0 后再次请求，应返回 402
        r_empty = client.post(
            "/api/chibi-redraw",
            data={"card_code": code},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r_empty.status_code == 402
        assert "已用完" in r_empty.json()["detail"]

        # 6. 上传损坏的图片应返回 400 且不扣卡
        r_bad_img = client.post(
            "/api/chibi-redraw",
            data={"card_code": code},
            files={"file": ("broken.png", b"not-an-image", "image/png")},
        )
        assert r_bad_img.status_code == 400


def test_gemini_thinking_level_fallback(isolated_env, monkeypatch):
    """验证当 thinking_level='low' 触发 400 参数异常时自动降级重试且不重复扣卡"""
    import asyncio
    from types import SimpleNamespace

    monkeypatch.setenv("VERTEX_API_KEY", "dummy-vertex-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-nano-banana-2.1")
    backend_app.GeminiImageProvider._supports_thinking_low = True

    calls: list[bool] = []
    out_buf = io.BytesIO()
    Image.new("RGB", (128, 128), (255, 255, 255)).save(out_buf, format="PNG")
    fake_png = out_buf.getvalue()

    class FakeModels:
        async def generate_content(self, model, contents, config):
            has_thinking = getattr(config, "thinking_config", None) is not None
            calls.append(has_thinking)
            if has_thinking:
                raise ValueError("400 INVALID_ARGUMENT: thinking_level is not supported")
            return SimpleNamespace(
                parts=[SimpleNamespace(inline_data=SimpleNamespace(data=fake_png))]
            )

    class FakeAioClient:
        def __init__(self):
            self.models = FakeModels()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeClient:
        def __init__(self, **kwargs):
            assert kwargs.get("vertexai") is True
            assert kwargs.get("api_key") == "dummy-vertex-key"
            self.aio = FakeAioClient()

    provider = backend_app.GeminiImageProvider()
    monkeypatch.setattr(provider.genai, "Client", FakeClient)

    result1 = asyncio.run(provider.to_chibi_png(fake_png))
    assert result1 == fake_png
    assert calls == [True, False]
    assert backend_app.GeminiImageProvider._supports_thinking_low is False

    # 第二次调用应直接跳过 thinking_config
    result2 = asyncio.run(provider.to_chibi_png(fake_png))
    assert result2 == fake_png
    assert calls == [True, False, False]


def test_style_prompt_and_validation(isolated_env):
    """验证无贴纸模切边提示词以及 style=chibi/portrait 参数校验"""
    for key in ("chibi", "portrait"):
        prompt = backend_app.STYLE_PROMPTS[key]
        assert "NO white sticker offset border" in prompt
        assert "NO outer die-cut line" in prompt

    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=2, out_dir=str(tmp_path))
    code = open(out_file, "r", encoding="utf-8").readline().strip()
    jpeg_bytes = _make_exif_rotated_jpeg()

    with TestClient(backend_app.app) as client:
        r_bad = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "style": "invalid_style"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r_bad.status_code == 400
        assert client.get(f"/api/card/{code}").json()["credits_left"] == 2

        r_ok = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "style": "portrait"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["credits_left"] == 1


