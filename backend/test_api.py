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
    """为每个测试用例隔离独立的 SQLite 数据库与 24h 重绘缓存目录并启用 mock 模式"""
    db_file = tmp_path / "test_cards.db"
    monkeypatch.setattr(backend_app, "DB_PATH", str(db_file))
    monkeypatch.setattr(backend_app, "REDRAW_CACHE_DIR", tmp_path / "redraw_cache")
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
            async def to_chibi_png(
                self,
                png_bytes: bytes,
                style: str = "chibi",
                target_size: int = 104,
                subject_type: str = "auto",
            ) -> bytes:
                raise RuntimeError("模拟模型超时或内容安全拦截")

        monkeypatch.setattr(
            backend_app,
            "get_active_provider",
            lambda: ("mock", FailingProvider()),
        )

        r_fail = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "force_redraw": "true"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r_fail.status_code == 502
        assert "未扣除卡密次数" in r_fail.json()["detail"]

        r_check = client.get(f"/api/card/{code}")
        assert r_check.status_code == 200
        assert r_check.json()["credits_left"] == 1

        # 4. 恢复 MockProvider，强制重抽耗尽最后 1 次额度
        monkeypatch.undo()
        monkeypatch.setattr(backend_app, "DB_PATH", str(isolated_env[0]))
        monkeypatch.setattr(backend_app, "REDRAW_CACHE_DIR", tmp_path / "redraw_cache")
        monkeypatch.setenv("IMAGE_PROVIDER", "mock")

        r2 = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "force_redraw": "true"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r2.status_code == 200
        assert r2.json()["credits_left"] == 0

        # 5. 额度为 0 后对新请求强制重抽，应返回 402
        r_empty = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "force_redraw": "true"},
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


def test_small_board_prompt_applies_to_all_styles(isolated_env):
    """验证 chibi 52 板走大头挂件约束（78/104 保持二头身）、subject_type 专项注入与非法值校验"""
    assert "CRITICAL FOR 52x52 KEYCHAIN GRID" in backend_app.build_style_prompt("chibi", target_size=52)
    assert "CRITICAL FOR 52x52 KEYCHAIN GRID" not in backend_app.build_style_prompt("chibi", target_size=78)
    assert "CRITICAL FOR 52x52 KEYCHAIN GRID" not in backend_app.build_style_prompt("chibi", target_size=104)
    assert "CRITICAL FOR 52x52 MICRO-GRID" in backend_app.build_style_prompt("portrait", target_size=52)
    assert "CRITICAL FOR 52x52 MICRO-GRID" not in backend_app.build_style_prompt("portrait", target_size=104)
    assert "PET SUBJECT PRIORITY" in backend_app.build_style_prompt("chibi", target_size=78, subject_type="pet")
    assert "COUPLE / TWO-PERSON FRAMING" in backend_app.build_style_prompt("portrait", target_size=104, subject_type="couple")

    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=2, out_dir=str(tmp_path))
    code = open(out_file, "r", encoding="utf-8").readline().strip()
    jpeg_bytes = _make_exif_rotated_jpeg()
    with TestClient(backend_app.app) as client:
        r_bad = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "style": "chibi", "subject_type": "alien"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r_bad.status_code == 400
        assert client.get(f"/api/card/{code}").json()["credits_left"] == 2


def test_consume_credit_rollbacks_on_cancelled_error(isolated_env):
    """验证买家中途关闭网页/断连触发 asyncio.CancelledError (BaseException) 时自动退回 1 次卡密余额"""
    import asyncio

    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=2, out_dir=str(tmp_path))
    code = open(out_file, "r", encoding="utf-8").readline().strip()

    with pytest.raises(asyncio.CancelledError):
        with backend_app.consume_one_credit(code) as remaining:
            assert remaining == 1
            raise asyncio.CancelledError("模拟客户端中途关闭页面断连")

    with TestClient(backend_app.app) as client:
        assert client.get(f"/api/card/{code}").json()["credits_left"] == 2


def test_remove_bg_defringe_and_zero_credit(isolated_env, monkeypatch, tmp_path):
    """验证去溢色硬边函数与免费 /api/remove-bg 接口（零扣卡、硬二值 Alpha、清除薄荷绿光晕与底角暗角）"""
    import numpy as np
    import bg_removal

    monkeypatch.setenv("BG_PROVIDER", "mock")
    monkeypatch.setattr(bg_removal, "BG_CACHE_DIR", tmp_path / "bg_cache")

    # 构造合成图：浅蓝背景 + 中心棕色圆(模拟头发) + 外圈 3px 半透明薄荷绿光晕 + 右下角游离浅蓝暗角
    size = 128
    rgb = np.full((size, size, 3), (170, 215, 225), dtype=np.uint8)
    alpha_f = np.zeros((size, size), dtype=np.float32)

    yy, xx = np.ogrid[:size, :size]
    dist = np.sqrt((xx - 64) ** 2 + (yy - 60) ** 2)
    # 中心棕色头发核
    hair_core = dist <= 26
    rgb[hair_core] = (72, 46, 32)
    alpha_f[hair_core] = 1.0
    # 外圈 3px 薄荷绿反光溢色壳层
    halo_ring = (dist > 26) & (dist <= 30)
    rgb[halo_ring] = (145, 220, 175)
    alpha_f[halo_ring] = 0.65
    # 右下角游离浅蓝暗角碎片（应被底部角落规则剔除）
    corner_blob = (yy >= size - 20) & (xx >= size - 22)
    rgb[corner_blob] = (135, 185, 230)
    alpha_f[corner_blob] = 0.85

    # 1. 直接验证 defringe_and_harden_rgba
    cleaned = bg_removal.defringe_and_harden_rgba(rgb, alpha_f)
    assert cleaned.shape == (size, size, 4)
    unique_alphas = set(np.unique(cleaned[:, :, 3]).tolist())
    assert unique_alphas.issubset({0, 255})
    assert unique_alphas == {0, 255}

    fg = cleaned[:, :, 3] == 255
    green_spill = fg & (
        cleaned[:, :, 1].astype(np.int16) > cleaned[:, :, 0].astype(np.int16) + 10
    ) & (cleaned[:, :, 1] > cleaned[:, :, 2])
    assert int(green_spill.sum()) == 0, "薄荷绿溢色像素应被 100% 净化为内部棕发色"
    assert int(cleaned[size - 5:, size - 5:, 3].sum()) == 0, "右下角游离暗角应被剔除"

    # 2. 通过 API 验证 /api/remove-bg 零扣卡、缓存命中且输出合法 RGBA 硬边 PNG
    _, db_tmp = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=3, out_dir=str(db_tmp))
    code = open(out_file, "r", encoding="utf-8").readline().strip()

    buf = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, format="PNG")
    img_bytes = buf.getvalue()

    with TestClient(backend_app.app) as client:
        r1 = client.post(
            "/api/remove-bg",
            files={"file": ("hair.png", img_bytes, "image/png")},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["provider"] == "mock"
        assert body1["cached"] is False
        assert body1["image_base64"].startswith("data:image/png;base64,")

        out_rgba = np.asarray(
            Image.open(io.BytesIO(base64.b64decode(body1["image_base64"].split(",", 1)[1])))
        )
        assert out_rgba.shape[2] == 4
        assert set(np.unique(out_rgba[:, :, 3]).tolist()).issubset({0, 255})
        fg_out = out_rgba[:, :, 3] == 255
        green_out = fg_out & (
            out_rgba[:, :, 1].astype(np.int16) > out_rgba[:, :, 0].astype(np.int16) + 10
        ) & (out_rgba[:, :, 1] > out_rgba[:, :, 2])
        assert int(green_out.sum()) == 0

        # 第二次请求命中 SHA-256 磁盘缓存
        r2 = client.post(
            "/api/remove-bg",
            files={"file": ("hair.png", img_bytes, "image/png")},
        )
        assert r2.status_code == 200
        assert r2.json()["cached"] is True

        # 卡密额度必须保持 3 次不变
        assert client.get(f"/api/card/{code}").json()["credits_left"] == 3


def test_remove_bg_preserves_native_rgba_alpha(isolated_env, monkeypatch, tmp_path):
    """验证自带透明通道的 RGBA 二次元图片直通保留原始 Alpha 轮廓且不扣卡"""
    import numpy as np
    import bg_removal

    monkeypatch.setenv("BG_PROVIDER", "mock")
    monkeypatch.setattr(bg_removal, "BG_CACHE_DIR", tmp_path / "bg_cache")

    # 构造 100x100 RGBA 图：外圈全透明，中心 40x40 实心色块（故意与底角无关且带内部浅色块）
    arr = np.zeros((100, 100, 4), dtype=np.uint8)
    arr[30:70, 30:70] = (120, 180, 210, 255)
    arr[42:58, 42:58] = (252, 252, 252, 255)
    expected_alpha = arr[:, :, 3].copy()

    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")
    rgba_bytes = buf.getvalue()

    _, db_tmp = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=2, out_dir=str(db_tmp))
    code = open(out_file, "r", encoding="utf-8").readline().strip()

    with TestClient(backend_app.app) as client:
        resp = client.post(
            "/api/remove-bg",
            files={"file": ("anime_rgba.png", rgba_bytes, "image/png")},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["image_base64"].startswith("data:image/png;base64,")
        out_rgba = np.asarray(
            Image.open(io.BytesIO(base64.b64decode(body["image_base64"].split(",", 1)[1])))
        )
        assert out_rgba.shape == (100, 100, 4)
        assert np.array_equal(out_rgba[:, :, 3], expected_alpha)
        assert client.get(f"/api/card/{code}").json()["credits_left"] == 2


def test_redraw_24h_cache_and_job_recovery(isolated_env, monkeypatch):
    """验证 24 小时同图幂等缓存零扣次复用、client_request_id 断网自动找回，以及 force_redraw 正常扣次"""
    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=2, out_dir=str(tmp_path))
    code = open(out_file, "r", encoding="utf-8").readline().strip()
    jpeg_bytes = _make_exif_rotated_jpeg()

    provider_calls = 0
    real_mock = backend_app.MockImageProvider()

    class CountingProvider(backend_app.ImageEditProvider):
        async def to_chibi_png(
            self,
            png_bytes: bytes,
            style: str = "chibi",
            target_size: int = 104,
            subject_type: str = "auto",
        ) -> bytes:
            nonlocal provider_calls
            provider_calls += 1
            return await real_mock.to_chibi_png(
                png_bytes, style=style, target_size=target_size, subject_type=subject_type
            )

    monkeypatch.setattr(
        backend_app, "get_active_provider", lambda: ("mock", CountingProvider())
    )

    with TestClient(backend_app.app) as client:
        # 1. 首次调用：正常扣 1 次，模型调用 1 次
        r1 = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "client_request_id": "req-recover-001"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["credits_left"] == 1
        assert b1["cached"] is False
        assert provider_calls == 1

        # 2. 同图未传 force_redraw 重试：命中 24h 缓存，0 扣次且不再调用上游模型
        r2 = client.post(
            "/api/chibi-redraw",
            data={"card_code": code},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["credits_left"] == 1
        assert b2["cached"] is True
        assert b2["image_base64"] == b1["image_base64"]
        assert provider_calls == 1

        # 3. 模拟切屏/断网刷新通过 GET /api/redraw-job/{request_id} 免费找回成品
        r_job = client.get(f"/api/redraw-job/req-recover-001?card_code={code}")
        assert r_job.status_code == 200
        jb = r_job.json()
        assert jb["found"] is True
        assert jb["credits_left"] == 1
        assert jb["image_base64"] == b1["image_base64"]

        # 4. 显式 force_redraw=true 再抽 1 次：正常扣 1 次并调用上游模型
        r3 = client.post(
            "/api/chibi-redraw",
            data={"card_code": code, "force_redraw": "true"},
            files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert r3.status_code == 200
        assert r3.json()["credits_left"] == 0
        assert r3.json()["cached"] is False
        assert provider_calls == 2


def test_real_tcp_client_disconnect_cancels_and_refunds(isolated_env, monkeypatch):
    """启动真实 uvicorn 服务模拟买家请求 0.4s 后强制断开 TCP 连接，验证上游任务立即取消且自动退还卡密次数"""
    import asyncio
    import socket
    import threading
    import time
    import httpx
    import uvicorn

    _, tmp_path = isolated_env
    out_file = gen_cards.generate_batch(count=1, credits=2, out_dir=str(tmp_path))
    code = open(out_file, "r", encoding="utf-8").readline().strip()
    jpeg_bytes = _make_exif_rotated_jpeg()

    started = threading.Event()
    cancelled = threading.Event()
    finished = threading.Event()

    class SlowProvider(backend_app.ImageEditProvider):
        async def to_chibi_png(
            self,
            png_bytes: bytes,
            style: str = "chibi",
            target_size: int = 104,
            subject_type: str = "auto",
        ) -> bytes:
            started.set()
            try:
                await asyncio.sleep(6.0)
                finished.set()
                return png_bytes
            except asyncio.CancelledError:
                cancelled.set()
                raise

    monkeypatch.setattr(
        backend_app, "get_active_provider", lambda: ("mock", SlowProvider())
    )

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    config = uvicorn.Config(
        backend_app.app, host="127.0.0.1", port=port, log_level="error"
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    try:
        for _ in range(50):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started, "测试 uvicorn 服务未能在超时内启动"

        # 客户端发请求后 0.45s 主动超时断开 TCP（复现 curl/浏览器中途断开）
        with pytest.raises(httpx.ReadTimeout):
            httpx.post(
                f"http://127.0.0.1:{port}/api/chibi-redraw",
                data={"card_code": code, "style": "chibi"},
                files={"file": ("portrait.jpg", jpeg_bytes, "image/jpeg")},
                timeout=httpx.Timeout(connect=5.0, read=0.45, write=5.0, pool=5.0),
            )

        assert started.is_set(), "慢速上游模型调用未触发"
        assert cancelled.wait(timeout=2.5), "客户端断开后后端未及时取消正在运行的 AI 任务"
        assert not finished.is_set(), "已断开的请求不应继续跑完模型"

        # 稍等退次事务提交后查询卡密余额，必须保持为 2 次（未被白扣）
        time.sleep(0.2)
        check_resp = httpx.get(f"http://127.0.0.1:{port}/api/card/{code}", timeout=5.0)
        assert check_resp.status_code == 200
        assert check_resp.json()["credits_left"] == 2
    finally:
        server.should_exit = True
        server_thread.join(timeout=5.0)




