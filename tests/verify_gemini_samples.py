import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from dotenv import dotenv_values
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
SCREENSHOT_DIR = Path(__file__).resolve().parent / "screenshots"
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"

HUMAN_SAMPLE = FRONTEND_DIR / "docs" / "realistic-source.jpg"
PET_SAMPLE_JPG = Path(__file__).resolve().parent / "fixtures" / "pet-sample.jpg"
PET_SAMPLE_FALLBACK = FRONTEND_DIR / "docs" / "cartoon-source.png"


def load_vertex_config() -> tuple[str, str]:
    """从环境变量或 backend/.env 读取密钥（VERTEX_API_KEY / GEMINI_API_KEY）与锁定模型（默认 gemini-nano-banana-2.1）"""
    dot_env = dotenv_values(BACKEND_DIR / ".env")
    api_key = (
        os.environ.get("VERTEX_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or dot_env.get("VERTEX_API_KEY")
        or dot_env.get("GEMINI_API_KEY")
        or ""
    ).strip()

    if not api_key or api_key in ("your_gemini_api_key_here", "your_vertex_api_key_here"):
        raise RuntimeError("未检测到有效的 VERTEX_API_KEY 或 GEMINI_API_KEY")

    model = (
        os.environ.get("GEMINI_MODEL")
        or os.environ.get("GEMINI_IMAGE_MODEL")
        or dot_env.get("GEMINI_MODEL")
        or dot_env.get("GEMINI_IMAGE_MODEL")
        or "gemini-nano-banana-2.1"
    ).strip()
    return api_key, model


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_http_ok(url: str, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urlopen(url, timeout=2.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError(f"等待服务就绪超时: {url}")


def run_gemini_verification() -> int:
    api_key, model_id = load_vertex_config()
    print(f"[VERTEX] 使用锁定模型: {model_id} (key len={len(api_key)})")

    pet_sample = PET_SAMPLE_JPG if PET_SAMPLE_JPG.exists() else PET_SAMPLE_FALLBACK
    assert HUMAN_SAMPLE.exists() and pet_sample.exists()
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = tmp_dir / "gemini_e2e.db"
        api_port = find_free_port()
        web_port = find_free_port()

        env = os.environ.copy()
        env["DB_PATH"] = str(db_path)
        env["IMAGE_PROVIDER"] = "gemini"
        env["VERTEX_API_KEY"] = api_key
        env["GEMINI_API_KEY"] = api_key
        env["GEMINI_MODEL"] = model_id
        env["GEMINI_IMAGE_MODEL"] = model_id
        env["GEMINI_USE_VERTEX"] = "true"
        env["VITE_API_TARGET"] = f"http://127.0.0.1:{api_port}"

        sys.path.insert(0, str(BACKEND_DIR))
        os.environ["DB_PATH"] = str(db_path)
        import app as backend_app
        import gen_cards

        backend_app.DB_PATH = str(db_path)
        cards_txt = gen_cards.generate_batch(count=1, credits=5, out_dir=str(tmp_dir))
        card_code = Path(cards_txt).read_text(encoding="utf-8").strip().splitlines()[0]
        print(f"[VERTEX] 测试卡密: {card_code} | API:{api_port} WEB:{web_port}")

        backend_proc = subprocess.Popen(
            [str(VENV_PYTHON), "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(api_port)],
            cwd=str(BACKEND_DIR),
            env=env,
        )
        frontend_proc = subprocess.Popen(
            f"npm.cmd run preview -- --host 127.0.0.1 --port {web_port} --strictPort",
            cwd=str(FRONTEND_DIR),
            env=env,
            shell=True,
        )

        try:
            wait_http_ok(f"http://127.0.0.1:{api_port}/api/health")
            wait_http_ok(f"http://127.0.0.1:{web_port}/")

            captured_raw: dict[str, bytes] = {}
            current_tag = {"val": ""}

            with sync_playwright() as p:
                try:
                    browser = p.chromium.launch(headless=True)
                except Exception:
                    browser = p.chromium.launch(headless=True, channel="chrome")
                context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=2,
                )
                page = context.new_page()

                def on_response(resp):
                    if "/api/chibi-redraw" in resp.url:
                        print(f"[VERTEX:{current_tag['val']}] /api/chibi-redraw HTTP {resp.status}")
                        if resp.status == 200:
                            try:
                                body = json.loads(resp.text())
                                b64 = body.get("image_base64", "")
                                if "," in b64:
                                    captured_raw[current_tag["val"]] = base64.b64decode(b64.split(",", 1)[1])
                            except Exception as exc:
                                print("解析响应底图异常:", exc)

                page.on("response", on_response)
                page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")

                page.get_by_label("输入闲鱼卡密").fill(card_code)
                page.get_by_role("button", name="激活").click()
                page.get_by_test_id("card-bound-bar").wait_for(state="visible")

                samples = [
                    ("human", HUMAN_SAMPLE, "gemini_human_long.png"),
                    ("pet", pet_sample, "gemini_pet_long.png"),
                ]
                expected_credits = 5
                for idx, (tag, sample_path, out_name) in enumerate(samples):
                    if idx > 0:
                        time.sleep(2)
                    current_tag["val"] = tag
                    page.locator('input[type="file"]').set_input_files(str(sample_path))
                    page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")

                    # 确保自动镂空背景（省豆模式）开启
                    assert page.get_by_test_id("toggle-remove-bg").get_attribute("aria-checked") == "true"

                    page.get_by_test_id("mode-ai-btn").click()
                    page.wait_for_function(
                        "() => document.querySelector('[data-testid=\"mode-ai-btn\"]')?.disabled === false",
                        timeout=120000,
                    )
                    expected_credits -= 1
                    credits_txt = page.get_by_test_id("credits-left").inner_text()
                    assert str(expected_credits) in credits_txt, f"卡密扣减异常: 期望 {expected_credits}, 实际 {credits_txt}"
                    assert tag in captured_raw, f"[{tag}] AI 生成失败或未返回 200 图像"

                    raw_path = SCREENSHOT_DIR / f"gemini_{tag}_chibi_raw.png"
                    raw_path.write_bytes(captured_raw[tag])
                    with Image.open(raw_path) as raw_im:
                        print(f"[VERTEX:{tag}] AI 原始 Q版图尺寸: {raw_im.size}")

                    page.wait_for_timeout(400)
                    stat_txt = page.get_by_test_id("pattern-stat-badge").inner_text()
                    print(f"[VERTEX:{tag}] AI 精修+自动镂空统计: {stat_txt}")
                    page.screenshot(path=str(SCREENSHOT_DIR / f"gemini_{tag}_ui.png"), full_page=True)

                    page.get_by_test_id("generate-long-image-btn").click()
                    page.get_by_test_id("long-image-modal").wait_for(state="visible")
                    page.wait_for_timeout(300)

                    dims = page.evaluate(
                        """() => {
                            const img = document.querySelector('[data-testid="long-image-result"]');
                            return img ? { w: img.naturalWidth, h: img.naturalHeight, src: img.src } : null;
                        }"""
                    )
                    assert dims and dims["src"].startswith("data:image/png;base64,")
                    assert dims["w"] >= 1200 and dims["h"] > dims["w"], f"长图尺寸异常: {dims}"

                    long_path = SCREENSHOT_DIR / out_name
                    long_path.write_bytes(base64.b64decode(dims["src"].split(",", 1)[1]))
                    print(f"[VERTEX:{tag}] 已保存施工长图 ({dims['w']}x{dims['h']}): {long_path}")

                    page.get_by_role("button", name="返回修改").click()
                    page.get_by_test_id("long-image-modal").wait_for(state="hidden")

                browser.close()
        finally:
            for proc in (backend_proc, frontend_proc):
                if proc.poll() is None and os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
    print("[OK] Vertex AI gemini-nano-banana-2.1 双样张全链路真机验收完成！")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_gemini_verification())
