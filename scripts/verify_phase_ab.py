import base64
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import httpx
from dotenv import dotenv_values
from PIL import Image, ImageDraw, ImageFont, ImageOps
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
OUT_DIR = ROOT_DIR / "tests" / "phase_ab_outputs"
SRC_DIR = OUT_DIR / "sources"
AI_DIR = OUT_DIR / "ai_cache"
ARTIFACT_DIR_ENV = os.getenv("ARTIFACT_DIR", "").strip()
ARTIFACT_DIR = Path(ARTIFACT_DIR_ENV) if ARTIFACT_DIR_ENV else None

sys.path.insert(0, str(BACKEND_DIR))
import app as backend_app  # noqa: E402
import gen_cards  # noqa: E402

USER_AGENT = "PerlerPhaseABVerify/1.0 (https://github.com/sakura-del/perler-chibi-app)"

# 与 report.md 完全一致的 5 张公开 CC0 / CC-BY-SA 原图
WIKI_SOURCES = {
    "dog": {
        "file_title": "File:Corgi-Siberian_Husky_Profile.jpg",
        "filename": "dog_husky_corgi.jpg",
    },
    "cat": {
        "file_title": "File:Tabby_cat_with_blue_eyes-3336579.jpg",
        "filename": "cat_tabby_blue_eyes.jpg",
    },
    "single": {
        "file_title": "File:Amairani_Hernandez_at_the_National_Association_of_Hispanic_Journalists_conference_in_2025_05.jpg",
        "filename": "single_portrait.jpg",
    },
    "couple": {
        "file_title": "File:Allef_Vinicius_2017-05-14_(Unsplash).jpg",
        "filename": "couple_glasses_beard.jpg",
    },
    "anime": {
        "file_title": "File:Wikipe-tan_full_length.png",
        "filename": "anime_wikipetan.png",
    },
}

# 待跑真机对照用例（聚焦报告里最痛的宠物、52板、78甜点尺寸、情侣韩系/Q版）
TEST_CASES = [
    {
        "id": "01_dog_chibi_104",
        "label": "宠物狗 · AI Q版 · 104",
        "src_key": "dog",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "pet",
        "ai_target_size": 104,
        "board_size": 104,
        "ai_cache_key": "dog_chibi_full",
    },
    {
        "id": "02_dog_chibi_78",
        "label": "宠物狗 · AI Q版 · 78 (甜点)",
        "src_key": "dog",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "pet",
        "ai_target_size": 104,
        "board_size": 78,
        "ai_cache_key": "dog_chibi_full",
    },
    {
        "id": "03_dog_chibi_52",
        "label": "宠物狗 · AI Q版 · 52 (大头挂件)",
        "src_key": "dog",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "pet",
        "ai_target_size": 52,
        "board_size": 52,
        "ai_cache_key": "dog_chibi_52head",
    },
    {
        "id": "04_cat_chibi_104",
        "label": "狸花白猫 · AI Q版 · 104",
        "src_key": "cat",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "pet",
        "ai_target_size": 104,
        "board_size": 104,
        "ai_cache_key": "cat_chibi_full",
    },
    {
        "id": "05_cat_chibi_78",
        "label": "狸花白猫 · AI Q版 · 78 (甜点)",
        "src_key": "cat",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "pet",
        "ai_target_size": 104,
        "board_size": 78,
        "ai_cache_key": "cat_chibi_full",
    },
    {
        "id": "06_single_chibi_78",
        "label": "单人 · AI Q版 · 78 (甜点)",
        "src_key": "single",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "single",
        "ai_target_size": 104,
        "board_size": 78,
        "ai_cache_key": "single_chibi_full",
    },
    {
        "id": "07_couple_korean_104",
        "label": "情侣 · AI 韩系 · 104",
        "src_key": "couple",
        "mode": "korean",
        "ai_style": "portrait",
        "subject_type": "couple",
        "ai_target_size": 104,
        "board_size": 104,
        "ai_cache_key": "couple_korean_104",
    },
    {
        "id": "08_couple_chibi_104",
        "label": "情侣 · AI Q版 · 104",
        "src_key": "couple",
        "mode": "chibi",
        "ai_style": "chibi",
        "subject_type": "couple",
        "ai_target_size": 104,
        "board_size": 104,
        "ai_cache_key": "couple_chibi_104",
    },
    {
        "id": "09_anime_direct_78",
        "label": "动漫 · 直转 · 78",
        "src_key": "anime",
        "mode": "anime",
        "ai_style": None,
        "subject_type": "auto",
        "ai_target_size": 78,
        "board_size": 78,
        "ai_cache_key": None,
    },
]


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_http_ok(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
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


def to_data_uri(raw_bytes: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"


def load_zh_font(size: int):
    for fp in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ):
        if Path(fp).exists():
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def download_wiki_sources(proxy_env: dict[str, str]) -> dict[str, Path]:
    """从 Wikimedia Commons API 下载与 report.md 完全一致的 5 张原图（自动复用已下载缓存）"""
    SRC_DIR.mkdir(parents=True, exist_ok=True)
    resolved: dict[str, Path] = {}
    proxy_url = proxy_env.get("HTTPS_PROXY") or proxy_env.get("HTTP_PROXY") or None

    with httpx.Client(
        timeout=45.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
        proxy=proxy_url,
    ) as client:
        for key, info in WIKI_SOURCES.items():
            dest = SRC_DIR / info["filename"]
            if dest.exists() and dest.stat().st_size > 4096:
                print(f"[SRC] 复用已下载原图: {dest.name}")
                resolved[key] = dest
                continue

            api_url = (
                "https://commons.wikimedia.org/w/api.php?"
                + urllib.parse.urlencode(
                    {
                        "action": "query",
                        "titles": info["file_title"],
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "iiurlwidth": "1200",
                        "format": "json",
                    }
                )
            )
            print(f"[SRC] 正在查询下载 {info['file_title']}...")
            resp = client.get(api_url)
            resp.raise_for_status()
            pages = resp.json().get("query", {}).get("pages", {})
            img_url = None
            for page_obj in pages.values():
                iinfo = page_obj.get("imageinfo") or []
                if iinfo:
                    img_url = iinfo[0].get("thumburl") or iinfo[0].get("url")
                    break
            if not img_url:
                raise RuntimeError(f"未能从 Wikimedia 获取图片地址: {info['file_title']}")
            img_resp = client.get(img_url)
            img_resp.raise_for_status()
            dest.write_bytes(img_resp.content)
            print(f"    -> 已保存: {dest.name} ({len(img_resp.content) // 1024} KB)")
            resolved[key] = dest
    return resolved


def ensure_ai_image(
    api_port: int,
    card_code: str,
    src_path: Path,
    style: str,
    target_size: int,
    subject_type: str,
    save_path: Path,
) -> Path:
    AI_DIR.mkdir(parents=True, exist_ok=True)
    if save_path.exists() and save_path.stat().st_size > 2048:
        print(f"[AI] 复用缓存底图: {save_path.name}")
        return save_path

    print(
        f"[AI] 正在调用真实 Vertex AI 重绘 {save_path.name} "
        f"(style={style}, target_size={target_size}, subject_type={subject_type})..."
    )
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=90)
        upload_bytes = buf.getvalue()

    for attempt in range(4):
        try:
            t0 = time.time()
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(
                    f"http://127.0.0.1:{api_port}/api/chibi-redraw",
                    data={
                        "card_code": card_code,
                        "style": style,
                        "target_size": str(target_size),
                        "subject_type": subject_type,
                    },
                    files={"file": (f"{save_path.stem}.jpg", upload_bytes, "image/jpeg")},
                )
            elapsed = time.time() - t0
            if resp.status_code == 200:
                b64_img = resp.json()["image_base64"].split(",", 1)[1]
                save_path.write_bytes(base64.b64decode(b64_img))
                print(f"    -> 已保存 {save_path.name} (耗时 {elapsed:.1f}s)")
                time.sleep(2.5)
                return save_path
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:220]}")
        except Exception as exc:
            if attempt + 1 < 4:
                wait_s = 10 * (attempt + 1)
                print(f"    [WARN] 重绘异常，{wait_s}s 后重试 ({attempt + 1}/4): {str(exc)[:140]}")
                time.sleep(wait_s)
            else:
                raise
    return save_path


def compute_report_metrics(stats: dict) -> dict:
    """按 report.md 相同口径统计 4-邻域孤立单颗占比、最少色颗数、8-连通分量"""
    w = int(stats["width"])
    h = int(stats["height"])
    cells = stats["cells"]
    rows = stats["rows"]
    total = int(stats["totalBeads"])
    colors = int(stats["colorsUsed"])
    sorted_rows = sorted(rows, key=lambda r: r["count"])
    min_row = sorted_rows[0] if sorted_rows else {"code": "-", "count": 0}
    under_3 = [r for r in rows if int(r["count"]) < 3]

    iso4 = 0
    zero8 = 0
    for y in range(h):
        for x in range(w):
            cid = cells[y * w + x]
            if not cid:
                continue
            same4 = 0
            if x > 0 and cells[y * w + x - 1] == cid:
                same4 += 1
            if x < w - 1 and cells[y * w + x + 1] == cid:
                same4 += 1
            if y > 0 and cells[(y - 1) * w + x] == cid:
                same4 += 1
            if y < h - 1 and cells[(y + 1) * w + x] == cid:
                same4 += 1
            if same4 == 0:
                iso4 += 1
                same8 = 0
                for dy in (-1, 0, 1):
                    ny = y + dy
                    if ny < 0 or ny >= h:
                        continue
                    for dx in (-1, 0, 1):
                        if dx == 0 and dy == 0:
                            continue
                        nx = x + dx
                        if nx < 0 or nx >= w:
                            continue
                        if cells[ny * w + nx] == cid:
                            same8 += 1
                if same8 == 0:
                    zero8 += 1

    return {
        "width": w,
        "height": h,
        "colors": colors,
        "total": total,
        "min_code": min_row["code"],
        "min_count": int(min_row["count"]),
        "under_3_count": len(under_3),
        "under_3_desc": "、".join(f"{r['code']}×{r['count']}" for r in under_3),
        "iso4_ratio": (iso4 / total) if total > 0 else 0.0,
        "zero8_ratio": (zero8 / total) if total > 0 else 0.0,
    }


def fit_square(im: Image.Image, size: int, bg=(250, 248, 244)) -> Image.Image:
    box = Image.new("RGB", (size, size), bg)
    cp = im.convert("RGB")
    cp.thumbnail((size - 12, size - 12), Image.Resampling.LANCZOS)
    box.paste(cp, ((size - cp.width) // 2, (size - cp.height) // 2))
    return box


def build_contact_sheet(records: list[dict], out_path: Path) -> None:
    row_h = 300
    thumb = 264
    pad = 24
    header_h = 84
    w = 1360
    h = header_h + len(records) * row_h + pad

    canvas = Image.new("RGB", (w, h), (252, 250, 246))
    draw = ImageDraw.Draw(canvas)
    f_h = load_zh_font(28)
    f_title = load_zh_font(22)
    f_body = load_zh_font(18)
    f_small = load_zh_font(16)

    draw.rectangle([0, 0, w, header_h], fill=(31, 27, 24))
    draw.text(
        (pad, 24),
        "Phase A + B 实测翻车图真机回归对照（原图 → AI 底图 → 新版拼豆成品）",
        fill=(255, 255, 255),
        font=f_h,
    )

    for idx, rec in enumerate(records):
        y0 = header_h + idx * row_h
        if idx % 2 == 1:
            draw.rectangle([0, y0, w, y0 + row_h], fill=(246, 242, 235))
        draw.line([(0, y0 + row_h - 1), (w, y0 + row_h - 1)], fill=(224, 217, 206), width=1)

        with Image.open(rec["src_path"]) as s_im:
            canvas.paste(fit_square(ImageOps.exif_transpose(s_im), thumb), (pad, y0 + 18))

        x_ai = pad + thumb + 20
        if rec["ai_path"]:
            with Image.open(rec["ai_path"]) as a_im:
                canvas.paste(fit_square(a_im, thumb, bg=(255, 255, 255)), (x_ai, y0 + 18))
        else:
            draw.rounded_rectangle(
                [x_ai, y0 + 18, x_ai + thumb, y0 + 18 + thumb],
                radius=10,
                fill=(240, 236, 229),
                outline=(210, 202, 192),
            )
            draw.text((x_ai + thumb // 2, y0 + row_h // 2), "纯本地直转\n(无 AI)", fill=(120, 112, 102), font=f_body, anchor="mm")

        x_bead = x_ai + thumb + 20
        with Image.open(rec["bead_path"]) as b_im:
            canvas.paste(fit_square(b_im, thumb), (x_bead, y0 + 18))

        x_txt = x_bead + thumb + 28
        m = rec["metrics"]
        draw.text((x_txt, y0 + 28), rec["label"], fill=(31, 27, 24), font=f_title)
        draw.text(
            (x_txt, y0 + 74),
            f"{m['width']}×{m['height']} · {m['colors']}色 · {m['total']}颗",
            fill=(55, 48, 42),
            font=f_body,
        )
        iso_color = (20, 115, 72) if m["iso4_ratio"] <= 0.025 else (188, 52, 34)
        draw.text(
            (x_txt, y0 + 114),
            f"4邻域孤立单颗: {m['iso4_ratio']*100:.2f}%  (0度: {m['zero8_ratio']*100:.2f}%)",
            fill=iso_color,
            font=f_body,
        )
        min_color = (20, 115, 72) if m["min_count"] >= 3 else (188, 52, 34)
        draw.text(
            (x_txt, y0 + 154),
            f"最少色号: {m['min_code']} × {m['min_count']}颗  (<3颗色数: {m['under_3_count']})",
            fill=min_color,
            font=f_body,
        )
        est_h = m["total"] / 900.0
        draw.text(
            (x_txt, y0 + 194),
            f"预计拼装工时: {est_h:.1f}h  ·  主体标签: {rec['subject_type']}",
            fill=(110, 100, 90),
            font=f_small,
        )

    canvas.save(out_path, format="PNG")
    print(f"[OK] 已生成 Phase A+B 回归对照长图: {out_path}")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dot_env = dotenv_values(BACKEND_DIR / ".env")
    proxy_env = {k: v for k, v in dot_env.items() if k in ("HTTPS_PROXY", "HTTP_PROXY") and v}
    sources = download_wiki_sources(proxy_env)

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = tmp_dir / "phase_ab_cards.db"
        api_port = find_free_port()
        web_port = find_free_port()

        env = os.environ.copy()
        env["DB_PATH"] = str(db_path)
        env["IMAGE_PROVIDER"] = dot_env.get("IMAGE_PROVIDER", "gemini")
        env["BG_PROVIDER"] = "onnx"
        env["VITE_API_TARGET"] = f"http://127.0.0.1:{api_port}"
        for k in ("VERTEX_API_KEY", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_IMAGE_MODEL", "HTTPS_PROXY", "HTTP_PROXY"):
            if dot_env.get(k):
                env[k] = dot_env[k]

        backend_app.DB_PATH = str(db_path)
        cards_txt = gen_cards.generate_batch(count=1, credits=30, out_dir=str(tmp_dir))
        card_code = Path(cards_txt).read_text(encoding="utf-8").strip().splitlines()[0]

        api_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(api_port)],
            cwd=str(BACKEND_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
        )
        web_proc = subprocess.Popen(
            f"npm.cmd run preview -- --host 127.0.0.1 --port {web_port} --strictPort",
            cwd=str(FRONTEND_DIR),
            env=env,
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
        )

        records: list[dict] = []
        try:
            wait_http_ok(f"http://127.0.0.1:{api_port}/api/health")
            wait_http_ok(f"http://127.0.0.1:{web_port}/")

            # 先生成/复用所有去重后的 AI 底图（共 6 张）
            ai_paths: dict[str, Path] = {}
            for tc in TEST_CASES:
                ck = tc["ai_cache_key"]
                if not ck or ck in ai_paths:
                    continue
                ai_paths[ck] = ensure_ai_image(
                    api_port=api_port,
                    card_code=card_code,
                    src_path=sources[tc["src_key"]],
                    style=tc["ai_style"],
                    target_size=tc["ai_target_size"],
                    subject_type=tc["subject_type"],
                    save_path=AI_DIR / f"{ck}.png",
                )

            with sync_playwright() as p:
                browser = launch_browser(p)
                page = browser.new_page(viewport={"width": 430, "height": 900}, device_scale_factor=2)
                page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")
                page.get_by_label("输入闲鱼卡密").fill(card_code)
                page.get_by_role("button", name="激活", exact=True).click()
                page.get_by_test_id("card-bound-bar").wait_for(state="visible")

                def wait_board(expected_longest: int):
                    page.wait_for_function(
                        """(target) => {
                            const s = window.__PERLER_BENCH_STATS__;
                            return s && s.totalBeads > 0 && Math.max(s.width, s.height) === target;
                        }""",
                        arg=expected_longest,
                        timeout=20000,
                    )
                    page.wait_for_timeout(180)

                def inject_ai(path_obj: Path, kind: str):
                    data_url = to_data_uri(path_obj.read_bytes(), "image/png")
                    page.evaluate(
                        """([url, k]) => new Promise((resolve, reject) => {
                            localStorage.setItem('pd_last_ai_scene', k);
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
                        [data_url, kind],
                    )
                    page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")
                    page.get_by_role("button", name="♻️ 使用上次 AI 底图（免费重算）").click()
                    page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                    page.wait_for_timeout(200)

                for tc in TEST_CASES:
                    src_path = sources[tc["src_key"]]
                    ai_path = ai_paths.get(tc["ai_cache_key"]) if tc["ai_cache_key"] else None
                    if ai_path:
                        inject_ai(ai_path, tc["mode"])
                    else:
                        page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")
                        page.locator('input[type="file"]').set_input_files(str(src_path))
                        page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                        page.wait_for_selector(
                            '[data-testid="pattern-preview-canvas"][data-bg-ready="1"]',
                            timeout=180000,
                        )
                        page.get_by_test_id("scene-anime").click()
                        page.wait_for_timeout(200)

                    page.get_by_test_id(f"board-size-{tc['board_size']}").click()
                    wait_board(tc["board_size"])
                    page.get_by_test_id("view-realistic-btn").click()
                    page.wait_for_timeout(180)
                    raw_stats = page.evaluate("() => window.__PERLER_BENCH_STATS__")
                    bead_url = page.evaluate(
                        "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                    )
                    bead_out = OUT_DIR / f"{tc['id']}.png"
                    bead_out.write_bytes(base64.b64decode(bead_url.split(",", 1)[1]))
                    metrics = compute_report_metrics(raw_stats)
                    print(
                        f"  [{tc['id']}] {metrics['width']}×{metrics['height']} {metrics['colors']}色 {metrics['total']}颗 "
                        f"| 4邻域孤立={metrics['iso4_ratio']*100:.2f}% (0度={metrics['zero8_ratio']*100:.2f}%) "
                        f"| 最少色={metrics['min_code']}×{metrics['min_count']} (<3颗={metrics['under_3_count']})"
                    )
                    records.append(
                        {
                            "id": tc["id"],
                            "label": tc["label"],
                            "subject_type": tc["subject_type"],
                            "src_path": src_path,
                            "ai_path": ai_path,
                            "bead_path": bead_out,
                            "metrics": metrics,
                        }
                    )

                browser.close()
        finally:
            for proc in (api_proc, web_proc):
                if proc.poll() is None:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.STDOUT,
                    )

    sheet_path = OUT_DIR / "phase_ab_contact_sheet.png"
    build_contact_sheet(records, sheet_path)
    (OUT_DIR / "phase_ab_metrics.json").write_text(
        json.dumps(
            [{"id": r["id"], "label": r["label"], "metrics": r["metrics"]} for r in records],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if ARTIFACT_DIR is not None and ARTIFACT_DIR.exists():
        (ARTIFACT_DIR / "phase_ab_contact_sheet.png").write_bytes(sheet_path.read_bytes())
        print(f"[OK] 已同步长图至 Artifact 目录: {ARTIFACT_DIR / 'phase_ab_contact_sheet.png'}")


if __name__ == "__main__":
    main()
