import argparse
import base64
import io
import json
import math
import os
import random
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from dotenv import dotenv_values
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
SHOWCASE_DIR = ROOT_DIR / "xianyu_showcase"
ASSETS_DIR = SHOWCASE_DIR / "assets"
PET_SOURCE = ROOT_DIR / "tests" / "fixtures" / "pet-sample.jpg"
EXISTING_CAT_RAW = ROOT_DIR / "tests" / "screenshots" / "gemini_pet_chibi_raw.png"
DEMO_KOREAN_PATH = FRONTEND_DIR / "public" / "demos" / "demo-korean.png"
DEMO_REALISTIC_PATH = FRONTEND_DIR / "public" / "demos" / "demo-realistic.jpg"
KOREAN_V2_FLAG = ASSETS_DIR / "couple_korean_v2.flag"

sys.path.insert(0, str(BACKEND_DIR))
import app as backend_app  # noqa: E402
import gen_cards  # noqa: E402


def load_vertex_creds() -> tuple[str, str]:
    """读取 Vertex AI 密钥与锁定模型 ID"""
    dot_env = dotenv_values(BACKEND_DIR / ".env")
    api_key = (
        os.environ.get("VERTEX_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or dot_env.get("VERTEX_API_KEY")
        or dot_env.get("GEMINI_API_KEY")
        or ""
    ).strip()
    if not api_key:
        raise RuntimeError("未配置 VERTEX_API_KEY 或 GEMINI_API_KEY")
    model = (
        os.environ.get("GEMINI_MODEL")
        or os.environ.get("GEMINI_IMAGE_MODEL")
        or dot_env.get("GEMINI_MODEL")
        or dot_env.get("GEMINI_IMAGE_MODEL")
        or "gemini-nano-banana-2.1"
    ).strip()
    return api_key, model


def call_vertex_image(
    api_key: str,
    model_id: str,
    contents: list,
    aspect_ratio: str = "1:1",
    max_retries: int = 4,
) -> bytes:
    """调用 Vertex AI gemini-nano-banana-2.1 生成或重绘底图（含 429 退避重试）"""
    client = genai.Client(vertexai=True, api_key=api_key)
    for attempt in range(max_retries):
        try:
            resp = client.models.generate_content(
                model=model_id,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=aspect_ratio, image_size="1K"),
                    thinking_config=types.ThinkingConfig(thinking_level="low"),
                ),
            )
            parts = getattr(resp, "parts", None)
            if not parts and getattr(resp, "candidates", None):
                cand = resp.candidates[0]
                if getattr(cand, "content", None) and getattr(cand.content, "parts", None):
                    parts = cand.content.parts
            if parts:
                for part in parts:
                    if getattr(part, "inline_data", None) and part.inline_data.data:
                        return part.inline_data.data
            raise RuntimeError("Vertex AI 未返回有效图像数据")
        except Exception as exc:
            err_msg = str(exc)
            is_retryable = any(
                k in err_msg
                for k in (
                    "429",
                    "RESOURCE_EXHAUSTED",
                    "RemoteProtocolError",
                    "incomplete chunked read",
                    "peer closed connection",
                    "Server disconnected",
                    "Connection reset",
                    "503",
                    "504",
                    "ReadTimeout",
                )
            )
            if is_retryable and attempt + 1 < max_retries:
                wait_sec = 6 * (attempt + 1) if ("429" not in err_msg and "RESOURCE_EXHAUSTED" not in err_msg) else 15 * (attempt + 1)
                print(f"    [WARN] Vertex AI 瞬时错误，等待 {wait_sec}s 后重试 ({attempt + 1}/{max_retries}): {err_msg[:120]}")
                time.sleep(wait_sec)
                continue
            raise
    raise RuntimeError("Vertex AI 重试后仍未成功")


def to_normalized_png(raw_bytes: bytes, max_side: int = 1024) -> bytes:
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_http_ok(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urlopen(url, timeout=2.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError(f"等待服务就绪超时: {url}")


def launch_browser(p):
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        return p.chromium.launch(headless=True, channel="chrome")


def to_data_uri(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def generate_wood_background(width: int, height: int, seed: int = 42, tone: str = "warm") -> Image.Image:
    """纯 Pillow 程序化生成柔和天然橡木纹底板（零 AI 幻觉）"""
    rng = random.Random(seed)
    if tone == "light":
        base_r, base_g, base_b = 223, 198, 166
        grain_amp = 15
    else:
        base_r, base_g, base_b = 198, 162, 122
        grain_amp = 18

    # 用较小的横向条纹噪声插值生成细腻木纹纤维，速度快且自然
    sw, sh = max(160, width // 4), max(160, height // 4)
    row_offsets = [rng.uniform(-1.0, 1.0) for _ in range(sh)]
    img = Image.new("RGB", (sw, sh))
    px = img.load()
    plank_h = max(24, sh // 6)

    for y in range(sh):
        plank_idx = y // plank_h
        plank_shift = (plank_idx % 3 - 1) * 5
        is_seam = (y % plank_h) == 0 and y > 0
        wave_base = math.sin(y * 0.16 + plank_idx * 1.9) * 0.6 + row_offsets[y] * 0.4
        for x in range(sw):
            fiber = (
                math.sin((x * 0.025) + wave_base * 2.2) * 0.5
                + math.sin((y * 0.48) + math.sin(x * 0.015) * 3.1) * 0.5
            )
            delta = fiber * grain_amp + plank_shift + (rng.uniform(-2.0, 2.0))
            if is_seam:
                delta -= 24
            r = max(0, min(255, int(base_r + delta)))
            g = max(0, min(255, int(base_g + delta * 0.88)))
            b = max(0, min(255, int(base_b + delta * 0.72)))
            px[x, y] = (r, g, b)

    wood = img.resize((width, height), Image.Resampling.BICUBIC)
    wood = wood.filter(ImageFilter.GaussianBlur(radius=0.8))

    # 叠加柔和窗光渐暗晕影，增强中心拼豆视觉焦点
    vignette = Image.new("L", (width, height), 0)
    vd = ImageDraw.Draw(vignette)
    vd.ellipse(
        [-width * 0.12, -height * 0.12, width * 1.12, height * 1.12],
        fill=0,
    )
    # 轻微边缘暗角
    overlay = Image.new("RGBA", (width, height), (36, 22, 10, 0))
    ov_px = overlay.load()
    cx, cy = width * 0.46, height * 0.44
    max_d = math.hypot(width * 0.62, height * 0.62)
    step = 4
    small_ov = Image.new("RGBA", (width // step + 1, height // step + 1), (0, 0, 0, 0))
    sp = small_ov.load()
    for sy in range(small_ov.height):
        for sx in range(small_ov.width):
            dx = sx * step - cx
            dy = sy * step - cy
            t = min(1.0, math.hypot(dx, dy) / max_d)
            alpha = int(max(0.0, (t - 0.35) / 0.65) ** 1.6 * 62)
            sp[sx, sy] = (38, 22, 10, alpha)
    overlay = small_ov.resize((width, height), Image.Resampling.BILINEAR)
    del ov_px
    return Image.alpha_composite(wood.convert("RGBA"), overlay)


def compose_pixel_accurate_wood_board(
    beads_rgba_path: Path,
    out_path: Path,
    canvas_size: tuple[int, int] = (1200, 1200),
    fill_ratio: float = 0.90,
    tone: str = "warm",
    seed: int = 42,
) -> None:
    """将前端透明背景微熔圆豆 PNG 100% 像素级精确贴合至程序化木纹底板（零 AI 变形）"""
    cw, ch = canvas_size
    bg = generate_wood_background(cw, ch, seed=seed, tone=tone)

    with Image.open(beads_rgba_path) as raw:
        beads = raw.convert("RGBA")
        # 裁去透明外留白，让主体拼豆饱满撑满摆盘
        bbox = beads.getbbox()
        if bbox:
            pad = max(4, min(beads.size) // 60)
            crop_box = (
                max(0, bbox[0] - pad),
                max(0, bbox[1] - pad),
                min(beads.width, bbox[2] + pad),
                min(beads.height, bbox[3] + pad),
            )
            beads = beads.crop(crop_box)

        scale = min((cw * fill_ratio) / beads.width, (ch * fill_ratio) / beads.height)
        tw = max(1, int(round(beads.width * scale)))
        th = max(1, int(round(beads.height * scale)))
        # 使用高质量 Lanczos 缩小（保持圆形微熔与深缝清晰锐利）
        beads_resized = beads.resize((tw, th), Image.Resampling.LANCZOS)

        px = (cw - tw) // 2
        py = (ch - th) // 2

        # 精确贴合 alpha 形状生成柔和底部立体接触投影
        alpha = beads_resized.split()[3]
        shadow_layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        shadow_color = Image.new("RGBA", (tw, th), (24, 14, 6, 118))
        shadow_layer.paste(shadow_color, (px + 10, py + 14), mask=alpha)
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=14))

        composed = Image.alpha_composite(bg, shadow_layer)
        composed.alpha_composite(beads_resized, dest=(px, py))
        composed.convert("RGB").save(out_path, format="PNG", optimize=True)


def prepare_closeup_crops() -> tuple[Path, Path]:
    """从原始照片裁剪紧凑头肩特写（人脸占画幅高度 >= 60%）"""
    couple_src = ASSETS_DIR / "couple_source.jpg"
    couple_closeup = ASSETS_DIR / "couple_closeup_source.jpg"
    with Image.open(couple_src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        # 裁掉多余头顶背景与底部毛衣，突出双人头部五官与比心手势
        box = (int(w * 0.04), int(h * 0.06), int(w * 0.96), int(h * 0.96))
        cropped = im.crop(box)
        cropped.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        cropped.save(couple_closeup, format="JPEG", quality=93)

    girl_src = ASSETS_DIR / "asian_girl_source.jpg"
    girl_closeup = ASSETS_DIR / "asian_girl_closeup.jpg"
    with Image.open(girl_src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        # 头肩怼脸大特写（人脸占高度约 62%+）
        box = (int(w * 0.14), int(h * 0.11), int(w * 0.88), int(h * 0.72))
        cropped = im.crop(box)
        cropped.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        cropped.save(girl_closeup, format="JPEG", quality=93)

    return couple_closeup, girl_closeup


def generate_base_ai_assets(api_key: str, model_id: str, force_ai: bool) -> None:
    """准备特写原图、新版韩系情侣漫改底图、橘猫 Q版底图与原创可爱表情包原图"""
    # 清理旧的 AI 二次生图桌面幻觉文件
    for old_desk in ASSETS_DIR.glob("desk_*_real.png"):
        old_desk.unlink(missing_ok=True)
        print(f"    -> 已移除旧 AI 桌面幻觉文件: {old_desk.name}")

    girl_src = ASSETS_DIR / "asian_girl_source.jpg"
    if not girl_src.exists():
        raise RuntimeError(f"缺少亚洲女生原图: {girl_src}")
    couple_src = ASSETS_DIR / "couple_source.jpg"
    if not couple_src.exists():
        raise RuntimeError(f"缺少情侣合照原图: {couple_src}")

    couple_closeup, girl_closeup = prepare_closeup_crops()
    print(f"[1/6] 已裁剪紧凑头肩特写: {couple_closeup.name}, {girl_closeup.name}")

    couple_korean = ASSETS_DIR / "couple_korean_raw.png"
    need_korean_v2 = force_ai or (not couple_korean.exists()) or (not KOREAN_V2_FLAG.exists())
    if need_korean_v2:
        print("[2/6] 正在调用 gemini-nano-banana-2.1 (新版特写描边 Prompt) 重新生成情侣韩系漫改底图...")
        couple_png = to_normalized_png(couple_closeup.read_bytes(), max_side=1024)
        out = call_vertex_image(
            api_key,
            model_id,
            [
                types.Part.from_bytes(data=couple_png, mime_type="image/png"),
                backend_app.STYLE_PROMPTS["portrait"],
            ],
            aspect_ratio="1:1",
        )
        couple_korean.write_bytes(out)
        KOREAN_V2_FLAG.write_text("v2-closeup-espresso-outline\n", encoding="utf-8")
        print(f"    -> 已保存新版情侣韩系漫改: {couple_korean}")
    else:
        print(f"[2/6] 复用新版情侣韩系漫改底图: {couple_korean}")

    cat_chibi = ASSETS_DIR / "cat_chibi_raw.png"
    if not cat_chibi.exists() or force_ai:
        if EXISTING_CAT_RAW.exists() and not force_ai:
            cat_chibi.write_bytes(EXISTING_CAT_RAW.read_bytes())
            print(f"[3/6] 复用橘猫 Q版底图: {cat_chibi}")
        else:
            print("[3/6] 正在调用 gemini-nano-banana-2.1 生成橘猫 Q版底图...")
            cat_png = to_normalized_png(PET_SOURCE.read_bytes(), max_side=1024)
            out = call_vertex_image(
                api_key,
                model_id,
                [
                    types.Part.from_bytes(data=cat_png, mime_type="image/png"),
                    backend_app.STYLE_PROMPTS["chibi"],
                ],
                aspect_ratio="1:1",
            )
            cat_chibi.write_bytes(out)
    else:
        print(f"[3/6] 复用橘猫 Q版底图: {cat_chibi}")

    meme_src = ASSETS_DIR / "meme_source.png"
    if force_ai or not meme_src.exists():
        print("[4/6] 正在调用 gemini-nano-banana-2.1 生成高人气原创萌趣表情包贴纸...")
        meme_prompt = (
            "A super cute, popular Korean/Japanese style kawaii bunny sticker character making a joyful finger heart "
            "and cheerful wink with bright rosy cheeks, wearing a pastel sky-blue bow tie and holding a tiny coral-red heart. "
            "Centered character directly on a pure solid #FFFFFF white background (keep >=10% white margin on all four sides). "
            "Bold uniform crisp dark espresso outlines (6px width), flat vibrant macaron solid color blocks only "
            "(10-12 distinct solid colors, NO gradients, NO shading blur, NO shadows, NO text, NO watermark, NO white offset border)."
        )
        raw = call_vertex_image(api_key, model_id, [meme_prompt], aspect_ratio="1:1")
        with Image.open(io.BytesIO(raw)) as im:
            im.convert("RGB").save(meme_src, format="PNG")
        print(f"    -> 已保存原创表情包原图: {meme_src}")
    else:
        print(f"[4/6] 复用原创表情包原图: {meme_src}")

    # 同步更新前端静态示例图并重建产物
    with Image.open(couple_korean) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((512, 512), Image.Resampling.LANCZOS)
        im.save(DEMO_KOREAN_PATH, format="PNG", optimize=True)
    with Image.open(girl_closeup) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((512, 512), Image.Resampling.LANCZOS)
        im.save(DEMO_REALISTIC_PATH, format="JPEG", quality=90)
    print(f"    -> 已同步 demo-korean.png 与 demo-realistic.jpg，正在重建前端 dist...")
    subprocess.run("npm.cmd run build", cwd=str(FRONTEND_DIR), shell=True, check=True)


def collect_frontend_renders() -> dict:
    """启动真实前后端产物，采集微熔圆豆透明图、156×156 怼脸写实图、局部色号放大与手机截图"""
    print("[5/6] 正在启动本地前后端采集新版饱满微熔圆豆与清晰色号渲染...")
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = tmp_dir / "showcase_cards.db"
        api_port = find_free_port()
        web_port = find_free_port()

        env = os.environ.copy()
        env["DB_PATH"] = str(db_path)
        env["IMAGE_PROVIDER"] = "mock"
        env["VITE_API_TARGET"] = f"http://127.0.0.1:{api_port}"
        backend_app.DB_PATH = str(db_path)
        cards_txt = gen_cards.generate_batch(count=1, credits=5, out_dir=str(tmp_dir))
        card_code = Path(cards_txt).read_text(encoding="utf-8").strip().splitlines()[0]

        api_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(api_port)],
            cwd=str(BACKEND_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        web_proc = subprocess.Popen(
            f"npm.cmd run preview -- --host 127.0.0.1 --port {web_port} --strictPort",
            cwd=str(FRONTEND_DIR),
            env=env,
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        meta_summary: dict = {}
        try:
            wait_http_ok(f"http://127.0.0.1:{api_port}/api/health")
            wait_http_ok(f"http://127.0.0.1:{web_port}/")

            with sync_playwright() as p:
                browser = launch_browser(p)
                page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)

                # --- 第一段：常规 URL 采集高清晰度手机界面实录 ---
                page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")
                page.get_by_test_id("demo-cases-bar").wait_for(state="visible")
                page.screenshot(path=str(ASSETS_DIR / "mobile_home_large.png"))

                # 激活卡密解锁全量色号
                page.get_by_label("输入闲鱼卡密").fill(card_code)
                page.get_by_role("button", name="激活", exact=True).click()
                page.get_by_test_id("card-bound-bar").wait_for(state="visible")

                # 1) 采集 156×156 亚洲女生头肩怼脸写实图 + 眉眼唇 400% 色号圆图
                page.locator('input[type="file"]').set_input_files(str(ASSETS_DIR / "asian_girl_closeup.jpg"))
                page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                prev_stat = page.get_by_test_id("pattern-stat-badge").inner_text()
                page.get_by_test_id("scene-realistic").click()
                page.wait_for_function(
                    "(prev) => { const el = document.querySelector('[data-testid=\"pattern-stat-badge\"]'); return el && el.textContent && el.textContent.trim().includes('156') && el.textContent.trim() !== prev; }",
                    arg=prev_stat,
                    timeout=15000,
                )
                page.wait_for_timeout(300)
                real_stat = page.get_by_test_id("pattern-stat-badge").inner_text()
                real_chips = page.eval_on_selector_all(
                    '[data-testid="mini-usage-strip"] .mini-chip',
                    """els => els.map(e => ({
                        code: e.querySelector('.mini-code').textContent.trim(),
                        count: e.querySelector('.mini-count').textContent.trim(),
                        hex: e.querySelector('.mini-swatch').style.backgroundColor
                    }))""",
                )
                page.get_by_test_id("view-realistic-btn").click()
                page.wait_for_timeout(300)
                real_beads_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                (ASSETS_DIR / "girl_realistic_156_beads.png").write_bytes(
                    base64.b64decode(real_beads_url.split(",", 1)[1])
                )

                page.get_by_test_id("view-chart-btn").click()
                page.wait_for_timeout(300)
                real_chart_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                real_chart_bytes = base64.b64decode(real_chart_url.split(",", 1)[1])
                (ASSETS_DIR / "girl_realistic_156_chart.png").write_bytes(real_chart_bytes)
                with Image.open(io.BytesIO(real_chart_bytes)) as cim:
                    cw, ch = cim.size
                    crop_size = min(460, cw, ch)
                    # 精准对准头肩特写脸部眉眼与唇部区域
                    left = max(0, int((cw - crop_size) * 0.50))
                    top = max(0, int((ch - crop_size) * 0.43))
                    cim.crop((left, top, left + crop_size, top + crop_size)).save(
                        ASSETS_DIR / "girl_realistic_156_zoom.png", format="PNG"
                    )
                meta_summary["girl_realistic_156"] = {"stat": real_stat, "chips": real_chips}
                print(f"    -> 1:1 怼脸写实 (156×156): {real_stat}")

                # 2) 用常规模式展示情侣漫改长图导出弹窗截图
                def load_ai_into_idb(raw_path: Path, scene_kind: str, use_transparent: bool):
                    target_url = f"http://127.0.0.1:{web_port}/" + ("?showcaseTransparent=1" if use_transparent else "")
                    if page.url != target_url:
                        page.goto(target_url, wait_until="networkidle")
                    data_url = "data:image/png;base64," + base64.b64encode(raw_path.read_bytes()).decode("ascii")
                    page.evaluate(
                        """([url, kind]) => new Promise((resolve, reject) => {
                            localStorage.setItem('pd_last_ai_scene', kind);
                            const req = indexedDB.open('PerlerChibiCacheDB', 1);
                            req.onupgradeneeded = () => {
                                if (!req.result.objectStoreNames.contains('images')) req.result.createObjectStore('images');
                            };
                            req.onsuccess = () => {
                                const tx = req.result.transaction('images', 'readwrite');
                                tx.objectStore('images').put(url, 'latest_ai_chibi_data_url');
                                tx.oncomplete = () => resolve();
                                tx.onerror = () => reject(tx.error);
                            };
                            req.onerror = () => reject(req.error);
                        })""",
                        [data_url, scene_kind],
                    )
                    page.goto(target_url, wait_until="networkidle")
                    page.get_by_role("button", name="♻️ 使用上次 AI 底图（免费重算）").click()
                    page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                    page.wait_for_timeout(320)

                # 先在常规模式采一张情侣漫改导出弹窗手机截图
                load_ai_into_idb(ASSETS_DIR / "couple_korean_raw.png", "korean", use_transparent=False)
                page.get_by_test_id("view-chart-btn").click()
                page.wait_for_timeout(180)
                page.get_by_test_id("generate-long-image-btn").click()
                page.get_by_test_id("long-image-modal").wait_for(state="visible")
                page.wait_for_timeout(300)
                page.screenshot(path=str(ASSETS_DIR / "mobile_modal_large.png"))
                long_src = page.get_by_test_id("long-image-result").get_attribute("src")
                (ASSETS_DIR / "couple_korean_long.png").write_bytes(
                    base64.b64decode(long_src.split(",", 1)[1])
                )
                page.get_by_role("button", name="返回修改").click()
                page.get_by_test_id("long-image-modal").wait_for(state="hidden")

                # --- 第二段：透明背景模式导出 100% 像素级圆豆图供木纹摆盘合成 ---
                # 3) 情侣韩系漫改（强制验证 >= 16 色）
                load_ai_into_idb(ASSETS_DIR / "couple_korean_raw.png", "korean", use_transparent=True)
                couple_stat = page.get_by_test_id("pattern-stat-badge").inner_text()
                couple_colors = int(re.search(r"(\d+)色", couple_stat).group(1))
                couple_chips = page.eval_on_selector_all(
                    '[data-testid="mini-usage-strip"] .mini-chip',
                    """els => els.map(e => ({
                        code: e.querySelector('.mini-code').textContent.trim(),
                        count: e.querySelector('.mini-count').textContent.trim(),
                        hex: e.querySelector('.mini-swatch').style.backgroundColor
                    }))""",
                )
                page.get_by_test_id("view-realistic-btn").click()
                page.wait_for_timeout(260)
                couple_beads_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                (ASSETS_DIR / "couple_korean_beads_rgba.png").write_bytes(
                    base64.b64decode(couple_beads_url.split(",", 1)[1])
                )
                page.get_by_test_id("view-chart-btn").click()
                page.wait_for_timeout(220)
                couple_chart_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                (ASSETS_DIR / "couple_korean_chart.png").write_bytes(
                    base64.b64decode(couple_chart_url.split(",", 1)[1])
                )
                meta_summary["couple_korean"] = {"stat": couple_stat, "chips": couple_chips, "color_count": couple_colors}
                print(f"    -> 情侣韩系漫改 (104×104 保线控色): {couple_stat} | 前12色={len(couple_chips)}")
                if couple_colors < 16:
                    raise RuntimeError(f"情侣韩系漫改色数未达标（要求 >= 16 色），实际: {couple_stat}")

                # 4) 橘猫 7 色 Q 版透明圆豆图
                load_ai_into_idb(ASSETS_DIR / "cat_chibi_raw.png", "chibi", use_transparent=True)
                cat_stat = page.get_by_test_id("pattern-stat-badge").inner_text()
                cat_chips = page.eval_on_selector_all(
                    '[data-testid="mini-usage-strip"] .mini-chip',
                    """els => els.map(e => ({
                        code: e.querySelector('.mini-code').textContent.trim(),
                        count: e.querySelector('.mini-count').textContent.trim(),
                        hex: e.querySelector('.mini-swatch').style.backgroundColor
                    }))""",
                )
                page.get_by_test_id("view-realistic-btn").click()
                page.wait_for_timeout(260)
                cat_beads_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                (ASSETS_DIR / "cat_chibi_beads_rgba.png").write_bytes(
                    base64.b64decode(cat_beads_url.split(",", 1)[1])
                )
                meta_summary["cat_chibi"] = {"stat": cat_stat, "chips": cat_chips}
                print(f"    -> 橘猫 Q版镂空: {cat_stat} | {len(cat_chips)}色")

                # 5) 原创可爱表情包 1:1 动漫直转透明圆豆图 + 局部放大色号图
                page.goto(f"http://127.0.0.1:{web_port}/?showcaseTransparent=1", wait_until="networkidle")
                page.locator('input[type="file"]').set_input_files(str(ASSETS_DIR / "meme_source.png"))
                page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                page.get_by_test_id("scene-anime").click()
                page.wait_for_timeout(260)
                meme_stat = page.get_by_test_id("pattern-stat-badge").inner_text()
                meme_chips = page.eval_on_selector_all(
                    '[data-testid="mini-usage-strip"] .mini-chip',
                    """els => els.map(e => ({
                        code: e.querySelector('.mini-code').textContent.trim(),
                        count: e.querySelector('.mini-count').textContent.trim(),
                        hex: e.querySelector('.mini-swatch').style.backgroundColor
                    }))""",
                )
                page.get_by_test_id("view-realistic-btn").click()
                page.wait_for_timeout(260)
                meme_beads_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                (ASSETS_DIR / "meme_anime_beads_rgba.png").write_bytes(
                    base64.b64decode(meme_beads_url.split(",", 1)[1])
                )
                page.get_by_test_id("view-chart-btn").click()
                page.wait_for_timeout(220)
                meme_chart_url = page.evaluate(
                    "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                )
                meme_chart_bytes = base64.b64decode(meme_chart_url.split(",", 1)[1])
                with Image.open(io.BytesIO(meme_chart_bytes)) as cim:
                    cw, ch = cim.size
                    crop_size = min(440, cw, ch)
                    left = (cw - crop_size) // 2
                    top = int((ch - crop_size) * 0.44)
                    cim.crop((left, top, left + crop_size, top + crop_size)).save(
                        ASSETS_DIR / "meme_anime_zoom.png", format="PNG"
                    )
                meta_summary["meme_anime"] = {"stat": meme_stat, "chips": meme_chips}
                print(f"    -> 原创表情包 1:1 直转: {meme_stat}")

                browser.close()
        finally:
            for proc in (api_proc, web_proc):
                if proc.poll() is None:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )

    # 100% 像素级木纹手工摆盘合成（无任何 AI 幻觉变形）
    compose_pixel_accurate_wood_board(
        ASSETS_DIR / "couple_korean_beads_rgba.png",
        ASSETS_DIR / "board_couple_wood.png",
        canvas_size=(1200, 1472),
        fill_ratio=0.90,
        tone="light",
        seed=101,
    )
    compose_pixel_accurate_wood_board(
        ASSETS_DIR / "cat_chibi_beads_rgba.png",
        ASSETS_DIR / "board_cat_wood.png",
        canvas_size=(1140, 760),
        fill_ratio=0.78,
        tone="warm",
        seed=202,
    )
    compose_pixel_accurate_wood_board(
        ASSETS_DIR / "meme_anime_beads_rgba.png",
        ASSETS_DIR / "board_meme_wood.png",
        canvas_size=(1140, 760),
        fill_ratio=0.84,
        tone="light",
        seed=303,
    )
    print("    -> 已完成 100% 像素级木纹手工摆盘合成（零 AI 幻觉）")

    (ASSETS_DIR / "meta_summary.json").write_text(
        json.dumps(meta_summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return meta_summary


def render_showcase_posters(meta_summary: dict) -> None:
    """按闲鱼 TOP 爆款「满屏视觉大片」规范合成 4 张 1200×1600 套图"""
    print("[6/6] 正在渲染 4 张 1200×1600 满屏爆款视觉套图...")

    uris = {
        "couple_src": to_data_uri(ASSETS_DIR / "couple_closeup_source.jpg"),
        "couple_board": to_data_uri(ASSETS_DIR / "board_couple_wood.png"),
        "girl_src": to_data_uri(ASSETS_DIR / "asian_girl_closeup.jpg"),
        "girl_beads_156": to_data_uri(ASSETS_DIR / "girl_realistic_156_beads.png"),
        "girl_zoom_156": to_data_uri(ASSETS_DIR / "girl_realistic_156_zoom.png"),
        "cat_src": to_data_uri(PET_SOURCE),
        "cat_board": to_data_uri(ASSETS_DIR / "board_cat_wood.png"),
        "meme_src": to_data_uri(ASSETS_DIR / "meme_source.png"),
        "meme_board": to_data_uri(ASSETS_DIR / "board_meme_wood.png"),
        "meme_zoom": to_data_uri(ASSETS_DIR / "meme_anime_zoom.png"),
        "m_home": to_data_uri(ASSETS_DIR / "mobile_home_large.png"),
        "m_modal": to_data_uri(ASSETS_DIR / "mobile_modal_large.png"),
    }

    couple_stat = meta_summary["couple_korean"]["stat"]
    couple_chips = meta_summary["couple_korean"]["chips"]
    real_stat = meta_summary["girl_realistic_156"]["stat"]
    cat_stat = meta_summary["cat_chibi"]["stat"]
    cat_chips = meta_summary["cat_chibi"]["chips"]
    meme_stat = meta_summary["meme_anime"]["stat"]

    def render_palette_strip(chips: list[dict], limit: int = 10) -> str:
        items = []
        for c in chips[:limit]:
            items.append(
                f'<div class="sw-item">'
                f'<span class="sw-dot" style="background:{c["hex"]}"></span>'
                f'<b>{c["code"]}</b>'
                f'</div>'
            )
        return "".join(items)

    def render_bom_chips(chips: list[dict], limit: int = 8) -> str:
        items = []
        for c in chips[:limit]:
            items.append(
                f'<div class="bom-chip">'
                f'<span class="bom-dot" style="background:{c["hex"]}"></span>'
                f'<b>{c["code"]}</b><em>{c["count"]}</em>'
                f'</div>'
            )
        return "".join(items)

    base_css = """
      * { box-sizing: border-box; margin: 0; padding: 0; }
      html, body {
        width: 1200px;
        height: 1600px;
        overflow: hidden;
        font-family: "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", system-ui, sans-serif;
        color: #1F1B18;
      }
      .poster {
        width: 1200px;
        height: 1600px;
        position: relative;
        overflow: hidden;
      }
    """

    # 1. 爆款满屏封面：01_cover_all_in_one.png（情侣 18+色韩系拼豆大图撑满 82%+ 画面）
    html_01 = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
      {base_css}
      .poster {{
        background: #D9C3A3;
      }}
      .hero-bg {{
        position: absolute;
        inset: 0;
        width: 1200px;
        height: 1472px;
        object-fit: cover;
        object-position: center 42%;
      }}
      .top-shade {{
        position: absolute;
        top: 0; left: 0; right: 0; height: 220px;
        background: linear-gradient(180deg, rgba(24,14,6,0.48), rgba(24,14,6,0));
        pointer-events: none;
      }}
      .sticker-top-left {{
        position: absolute;
        top: 34px;
        left: 34px;
        background: #FF4D2E;
        color: #FFFFFF;
        padding: 16px 30px;
        border-radius: 22px;
        font-size: 48px;
        font-weight: 900;
        letter-spacing: 1px;
        border: 5px solid #FFFFFF;
        box-shadow: 0 14px 32px rgba(20, 10, 4, 0.34);
        transform: rotate(-2deg);
      }}
      .stat-top-right {{
        position: absolute;
        top: 44px;
        right: 34px;
        background: rgba(24, 20, 18, 0.88);
        color: #FFE49E;
        padding: 12px 22px;
        border-radius: 999px;
        font-size: 26px;
        font-weight: 900;
        border: 3px solid rgba(255,255,255,0.85);
        box-shadow: 0 10px 24px rgba(0,0,0,0.28);
      }}
      .sticker-bottom-left {{
        position: absolute;
        left: 34px;
        bottom: 164px;
        background: #1C1917;
        color: #FFFFFF;
        padding: 16px 26px;
        border-radius: 18px;
        border: 4px solid #FFE14D;
        box-shadow: 0 14px 28px rgba(0,0,0,0.34);
      }}
      .sticker-bottom-left .big {{
        font-size: 34px;
        font-weight: 900;
        color: #FFE14D;
        letter-spacing: 0.8px;
      }}
      .sticker-bottom-left .sub {{
        margin-top: 4px;
        font-size: 22px;
        font-weight: 700;
        color: #F5F2EE;
      }}
      .orig-pip {{
        position: absolute;
        right: 34px;
        bottom: 158px;
        width: 268px;
        height: 268px;
        border-radius: 26px;
        overflow: hidden;
        border: 7px solid #FFFFFF;
        box-shadow: 0 18px 40px rgba(0, 0, 0, 0.42);
        background: #FFFFFF;
      }}
      .orig-pip img {{
        width: 100%;
        height: 100%;
        object-fit: cover;
      }}
      .orig-pip span {{
        position: absolute;
        left: 0; right: 0; bottom: 0;
        background: rgba(20, 16, 14, 0.82);
        color: #FFFFFF;
        font-size: 21px;
        font-weight: 800;
        text-align: center;
        padding: 6px 0;
      }}
      .palette-bar {{
        position: absolute;
        left: 0; right: 0; bottom: 0;
        height: 128px;
        background: #1E1A18;
        border-top: 4px solid #FFFFFF;
        padding: 14px 24px;
        display: flex;
        flex-direction: column;
        justify-content: space-between;
      }}
      .palette-head {{
        display: flex;
        justify-content: space-between;
        align-items: center;
        font-size: 20px;
        font-weight: 800;
        color: #FFE49E;
      }}
      .palette-row {{
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
      }}
      .sw-item {{
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: rgba(255,255,255,0.12);
        border: 1px solid rgba(255,255,255,0.22);
        border-radius: 999px;
        padding: 6px 12px 6px 7px;
      }}
      .sw-dot {{
        width: 24px;
        height: 24px;
        border-radius: 50%;
        border: 2px solid rgba(255,255,255,0.85);
      }}
      .sw-item b {{
        font-family: monospace;
        font-size: 19px;
        font-weight: 800;
        color: #FFFFFF;
      }}
    </style></head><body><div class="poster">
      <img class="hero-bg" src="{uris['couple_board']}" />
      <div class="top-shade"></div>

      <div class="sticker-top-left">来图秒出拼豆图纸</div>
      <div class="stat-top-right">实测 {couple_stat}</div>

      <div class="sticker-bottom-left">
        <div class="big">真人写实 · 韩系漫改 · 萌宠Q版</div>
        <div class="sub">24h 拍下秒发免排单 · 五大品牌色卡 0 扣次秒切</div>
      </div>

      <div class="orig-pip">
        <img src="{uris['couple_src']}" />
        <span>情侣实拍原图</span>
      </div>

      <div class="palette-bar">
        <div class="palette-head">
          <span>真实 MARD 基础实色映射（眉眼唇线 &amp; 比心手指完整保留）</span>
          <span>长按保存图纸 + 精确采购单</span>
        </div>
        <div class="palette-row">
          {render_palette_strip(couple_chips, limit=9)}
        </div>
      </div>
    </div></body></html>"""

    # 2. 1:1 怼脸写真高精挂画专场：02_realistic_1to1.png（单张 156×156 大图撑满 78%+）
    html_02 = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
      {base_css}
      .poster {{
        background: #231F1D;
      }}
      .full-beads {{
        position: absolute;
        inset: 0;
        width: 1200px;
        height: 1480px;
        object-fit: cover;
        object-position: center 44%;
        background: #F2EFEA;
      }}
      .top-banner {{
        position: absolute;
        top: 28px; left: 28px; right: 28px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 16px;
      }}
      .title-pill {{
        background: rgba(24, 20, 18, 0.90);
        color: #FFFFFF;
        padding: 15px 28px;
        border-radius: 20px;
        border: 3px solid #FF5B37;
        font-size: 38px;
        font-weight: 900;
        box-shadow: 0 12px 28px rgba(0,0,0,0.34);
      }}
      .title-pill span {{ color: #FFE14D; }}
      .spec-pill {{
        background: #FF5B37;
        color: #FFFFFF;
        padding: 13px 22px;
        border-radius: 999px;
        border: 3px solid #FFFFFF;
        font-size: 24px;
        font-weight: 900;
        box-shadow: 0 10px 24px rgba(0,0,0,0.28);
        white-space: nowrap;
      }}
      .orig-pip {{
        position: absolute;
        left: 34px;
        bottom: 156px;
        width: 248px;
        height: 248px;
        border-radius: 24px;
        overflow: hidden;
        border: 6px solid #FFFFFF;
        box-shadow: 0 18px 36px rgba(0,0,0,0.45);
      }}
      .orig-pip img {{ width: 100%; height: 100%; object-fit: cover; }}
      .orig-pip span {{
        position: absolute; bottom: 0; left: 0; right: 0;
        background: rgba(20,16,14,0.82); color: #FFF;
        font-size: 20px; font-weight: 800; text-align: center; padding: 6px 0;
      }}
      .loupe-wrap {{
        position: absolute;
        right: 34px;
        bottom: 152px;
        width: 318px;
        height: 318px;
        border-radius: 50%;
        overflow: hidden;
        border: 8px solid #FFE14D;
        box-shadow: 0 20px 44px rgba(0,0,0,0.48);
        background: #FFFFFF;
      }}
      .loupe-wrap img {{ width: 100%; height: 100%; object-fit: cover; }}
      .loupe-label {{
        position: absolute;
        right: 68px;
        bottom: 478px;
        background: #1C1917;
        color: #FFE14D;
        padding: 8px 18px;
        border-radius: 999px;
        font-size: 22px;
        font-weight: 900;
        border: 2px solid #FFE14D;
        box-shadow: 0 8px 20px rgba(0,0,0,0.34);
      }}
      .bottom-bar {{
        position: absolute;
        left: 0; right: 0; bottom: 0;
        height: 120px;
        background: #1C1917;
        border-top: 4px solid #FF5B37;
        padding: 0 36px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        color: #FFFFFF;
      }}
      .bb-main {{
        font-size: 29px;
        font-weight: 900;
      }}
      .bb-main em {{ font-style: normal; color: #FFE14D; }}
      .bb-sub {{
        font-size: 22px;
        font-weight: 700;
        color: #E8DFD4;
      }}
    </style></head><body><div class="poster">
      <img class="full-beads" src="{uris['girl_beads_156']}" />

      <div class="top-banner">
        <div class="title-pill">1:1 <span>照片级</span> 真人写实挂画</div>
        <div class="spec-pill">{real_stat.split(' · ')[0]} · 高清九拼</div>
      </div>

      <div class="orig-pip">
        <img src="{uris['girl_src']}" />
        <span>头肩特写原图</span>
      </div>

      <div class="loupe-label">400% 放大 · 眼唇清晰色号</div>
      <div class="loupe-wrap">
        <img src="{uris['girl_zoom_156']}" />
      </div>

      <div class="bottom-bar">
        <div class="bb-main">保黑位不发灰 · <em>{real_stat}</em></div>
        <div class="bb-sub">激活卡密无限转写实 · 最高支持 208×208</div>
      </div>
    </div></body></html>"""

    # 3. 双爆款：03_couple_and_chibi.png（上：橘猫 7色 Q版镂空；下：原创表情包 1:1 锐利直转）
    html_03 = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
      {base_css}
      .poster {{
        background: #F6EFE4;
        padding: 28px 30px;
        display: flex;
        flex-direction: column;
        gap: 24px;
      }}
      .band {{
        flex: 1;
        position: relative;
        border-radius: 28px;
        overflow: hidden;
        border: 4px solid #FFFFFF;
        box-shadow: 0 14px 32px rgba(40, 24, 12, 0.16);
        background: #E8D5BC;
      }}
      .band img.board {{
        width: 100%;
        height: 100%;
        object-fit: cover;
      }}
      .band-tag {{
        position: absolute;
        top: 22px; left: 22px;
        background: #1C1917;
        color: #FFFFFF;
        padding: 12px 22px;
        border-radius: 16px;
        font-size: 30px;
        font-weight: 900;
        border: 3px solid #FFE14D;
        box-shadow: 0 10px 22px rgba(0,0,0,0.28);
      }}
      .band-tag.coral {{ border-color: #FFFFFF; background: #FF4D2E; }}
      .band-stat {{
        position: absolute;
        top: 26px; right: 22px;
        background: rgba(255,255,255,0.95);
        color: #165B45;
        padding: 10px 20px;
        border-radius: 999px;
        font-size: 22px;
        font-weight: 900;
        box-shadow: 0 8px 18px rgba(0,0,0,0.18);
      }}
      .mini-orig {{
        position: absolute;
        left: 24px;
        bottom: 94px;
        width: 184px;
        height: 184px;
        border-radius: 20px;
        overflow: hidden;
        border: 5px solid #FFFFFF;
        box-shadow: 0 12px 26px rgba(0,0,0,0.3);
        background: #FFFFFF;
      }}
      .mini-orig.lower {{ bottom: 26px; }}
      .mini-orig img {{ width: 100%; height: 100%; object-fit: cover; }}
      .mini-orig span {{
        position: absolute; left: 0; right: 0; bottom: 0;
        background: rgba(0,0,0,0.74); color: #FFF;
        font-size: 17px; font-weight: 800; text-align: center; padding: 4px 0;
      }}
      .bom-bar {{
        position: absolute;
        left: 20px; right: 20px; bottom: 18px;
        background: rgba(255, 255, 255, 0.96);
        border-radius: 16px;
        padding: 10px 14px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
        box-shadow: 0 8px 20px rgba(0,0,0,0.18);
      }}
      .bom-title {{
        font-size: 18px;
        font-weight: 900;
        color: #1F1B18;
        white-space: nowrap;
      }}
      .bom-list {{
        display: flex;
        align-items: center;
        gap: 6px;
        flex-wrap: nowrap;
      }}
      .bom-chip {{
        display: inline-flex;
        align-items: center;
        gap: 4px;
        background: #FAF6F0;
        border: 1.5px solid #DFD4C4;
        border-radius: 999px;
        padding: 4px 9px 4px 5px;
        font-size: 15.5px;
        white-space: nowrap;
      }}
      .bom-dot {{ width: 15px; height: 15px; border-radius: 50%; border: 1px solid rgba(0,0,0,0.22); }}
      .bom-chip b {{ font-family: monospace; font-weight: 900; color: #1F1B18; }}
      .bom-chip em {{ font-style: normal; color: #5C534C; font-weight: 700; }}
      .meme-zoom {{
        position: absolute;
        right: 26px;
        bottom: 26px;
        width: 224px;
        height: 224px;
        border-radius: 50%;
        overflow: hidden;
        border: 6px solid #FFE14D;
        box-shadow: 0 14px 30px rgba(0,0,0,0.34);
        background: #FFFFFF;
      }}
      .meme-zoom img {{ width: 100%; height: 100%; object-fit: cover; }}
      .meme-zoom-tag {{
        position: absolute;
        right: 52px;
        bottom: 258px;
        background: #1C1917;
        color: #FFE14D;
        padding: 5px 14px;
        border-radius: 999px;
        font-size: 18px;
        font-weight: 800;
      }}
    </style></head><body><div class="poster">
      <div class="band">
        <img class="board" src="{uris['cat_board']}" />
        <div class="band-tag">🐱 萌宠 Q版 · 极简省一半豆</div>
        <div class="band-stat">实测 {cat_stat}</div>
        <div class="mini-orig">
          <img src="{uris['cat_src']}" />
          <span>橘猫实拍原图</span>
        </div>
        <div class="bom-bar">
          <span class="bom-title">MARD主色清单:</span>
          <div class="bom-list">
            {render_bom_chips(cat_chips, limit=7)}
          </div>
        </div>
      </div>

      <div class="band">
        <img class="board" src="{uris['meme_board']}" />
        <div class="band-tag coral">🐰 卡通/表情包 · 1:1 锐利直转</div>
        <div class="band-stat">实测 {meme_stat}</div>
        <div class="mini-orig lower">
          <img src="{uris['meme_src']}" />
          <span>表情包原图</span>
        </div>
        <div class="meme-zoom-tag">清晰单格色号</div>
        <div class="meme-zoom">
          <img src="{uris['meme_zoom']}" />
        </div>
      </div>
    </div></body></html>"""

    # 4. 2 台大尺寸高清手机实录：04_brands_and_mobile.png
    html_04 = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
      {base_css}
      .poster {{
        background: linear-gradient(160deg, #FFF8EE 0%, #F5EADE 100%);
        padding: 44px 42px 38px;
        display: flex;
        flex-direction: column;
        justify-content: space-between;
      }}
      .header {{ text-align: center; }}
      .kicker {{
        display: inline-block;
        padding: 9px 24px;
        border-radius: 999px;
        background: #FFEBE5;
        border: 2px solid #F6B9A8;
        color: #C93D20;
        font-size: 24px;
        font-weight: 900;
        margin-bottom: 14px;
      }}
      h1 {{
        font-size: 56px;
        font-weight: 900;
        color: #1F1B18;
      }}
      h1 span {{ color: #FF4D2E; }}
      .phones-2 {{
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 34px;
        align-items: center;
        justify-items: center;
        margin: 16px 0;
      }}
      .p-col {{
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: 14px;
      }}
      .p-label {{
        background: #1C1917;
        color: #FFE14D;
        padding: 10px 26px;
        border-radius: 999px;
        font-size: 25px;
        font-weight: 900;
      }}
      .p-label.coral {{ background: #FF4D2E; color: #FFFFFF; }}
      .bezel {{
        width: 492px;
        height: 1018px;
        background: #1A1716;
        border-radius: 52px;
        padding: 15px;
        box-shadow: 0 28px 54px rgba(32, 20, 12, 0.28);
      }}
      .screen {{
        width: 100%;
        height: 100%;
        border-radius: 38px;
        overflow: hidden;
        background: #FAF7F2;
      }}
      .screen img {{
        width: 100%;
        height: 100%;
        object-fit: cover;
        object-position: top center;
      }}
      .brand-strip {{
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 14px;
      }}
      .b-pill {{
        background: #FFFFFF;
        border: 2px solid #E5D9C8;
        border-radius: 18px;
        padding: 18px 20px;
        font-size: 23px;
        font-weight: 900;
        color: #1F1B18;
        display: flex;
        align-items: center;
        gap: 12px;
        box-shadow: 0 8px 18px rgba(40, 26, 14, 0.06);
      }}
      .b-dot {{
        width: 36px; height: 36px;
        border-radius: 11px;
        background: #FF4D2E;
        color: #FFFFFF;
        display: inline-flex; align-items: center; justify-content: center;
        font-weight: 900; flex-shrink: 0;
      }}
    </style></head><body><div class="poster">
      <div class="header">
        <div class="kicker">微信 / 闲鱼直接打开 · 免下载 App · 免注册</div>
        <h1>五大色卡 <span>0 扣次秒切</span></h1>
      </div>

      <div class="phones-2">
        <div class="p-col">
          <div class="p-label">① 传图或试玩 3 大实测案例</div>
          <div class="bezel"><div class="screen"><img src="{uris['m_home']}" /></div></div>
        </div>
        <div class="p-col">
          <div class="p-label coral">② 长按存高清图纸 + 采购清单</div>
          <div class="bezel"><div class="screen"><img src="{uris['m_modal']}" /></div></div>
        </div>
      </div>

      <div class="brand-strip">
        <div class="b-pill"><span class="b-dot">✓</span>MARD / COCO / 漫漫 / 盼盼 / 咪小窝</div>
        <div class="b-pill"><span class="b-dot">✓</span>激活送无限次 1:1 写实与动漫导图</div>
        <div class="b-pill"><span class="b-dot">✓</span>换板子尺寸 / 色卡 / 控色全程 0 扣次</div>
        <div class="b-pill"><span class="b-dot">✓</span>AI 生成失败自动秒退卡密次数</div>
      </div>
    </div></body></html>"""

    pages_spec = [
        ("01_cover_all_in_one.png", html_01),
        ("02_realistic_1to1.png", html_02),
        ("03_couple_and_chibi.png", html_03),
        ("04_brands_and_mobile.png", html_04),
    ]

    with sync_playwright() as p:
        browser = launch_browser(p)
        page = browser.new_page(viewport={"width": 1200, "height": 1600}, device_scale_factor=1)
        for fname, html in pages_spec:
            page.set_content(html, wait_until="load")
            page.wait_for_timeout(160)
            out_file = SHOWCASE_DIR / fname
            page.screenshot(path=str(out_file), full_page=False)
            with Image.open(out_file) as im:
                assert im.size == (1200, 1600), f"{fname} 尺寸异常: {im.size}"
            print(f"    -> 已导出 1200×1600 满屏套图: {out_file}")
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="生成零幻觉满屏视觉版闲鱼上架展示套图（4 张 1200x1600）")
    parser.add_argument("--force-ai", action="store_true", help="强制重新调用 Vertex AI 生成底图素材")
    args = parser.parse_args()

    SHOWCASE_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    api_key, model_id = load_vertex_creds()
    print(f"[INFO] 使用模型 {model_id} 开始制作零幻觉满屏闲鱼展示套图...")

    generate_base_ai_assets(api_key, model_id, force_ai=args.force_ai)
    meta_summary = collect_frontend_renders()
    render_showcase_posters(meta_summary)

    print("[OK] 全部 4 张 1200×1600 新版满屏闲鱼展示套图已生成完毕！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
