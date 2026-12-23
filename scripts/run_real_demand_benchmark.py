import argparse
import base64
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import dotenv_values
from PIL import Image, ImageDraw, ImageFont, ImageOps
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
REAL_ORDERS_DIR = ROOT_DIR / "tests" / "real_orders"
AI_CACHE_DIR = REAL_ORDERS_DIR / ".ai_cache"
REPORT_HTML = ROOT_DIR / "tests" / "benchmark_report.html"
REPORT_FULL_PNG = ROOT_DIR / "tests" / "benchmark_report_full.png"
REPORT_PART1_PNG = ROOT_DIR / "tests" / "benchmark_report_part1.png"
REPORT_PART2_PNG = ROOT_DIR / "tests" / "benchmark_report_part2.png"
BENCH_OUTPUTS_DIR = ROOT_DIR / "tests" / "benchmark_outputs"
SOURCES_JSON = REAL_ORDERS_DIR / "sources.json"
CARTOON_MEME_BASE = FRONTEND_DIR / "docs" / "cartoon-source.png"

sys.path.insert(0, str(BACKEND_DIR))
import app as backend_app  # noqa: E402
import gen_cards  # noqa: E402

USER_AGENT = "PerlerRealDemandBenchmark/1.0 (https://github.com/perler-chibi-app; research)"

CASES = [
    {
        "id": "01_black_pet",
        "title": "① 纯黑猫/黑狗实拍",
        "mode": "chibi",
        "ai_style": "chibi",
        "queries": ["black cat close up portrait photo", "black cat face portrait", "black dog portrait"],
    },
    {
        "id": "02_white_pet_light_bg",
        "title": "② 白毛犬猫（浅色背景）",
        "mode": "chibi",
        "ai_style": "chibi",
        "queries": ["white cat white background portrait", "white samoyed dog snow", "white kitten indoor"],
    },
    {
        "id": "03_glasses_pose_indoor",
        "title": "③ 戴眼镜+手势室内亚洲人像",
        "mode": "korean",
        "ai_style": "portrait",
        "queries": ["asian woman wearing glasses smiling portrait", "east asian person glasses portrait", "woman glasses peace sign selfie"],
    },
    {
        "id": "04_fair_idol_closeup",
        "title": "④ 冷白皮爱豆/女生特写",
        "mode": "realistic",
        "ai_style": None,
        "queries": ["young korean woman portrait closeup indoor", "east asian woman portrait studio light", "japanese woman smiling closeup portrait"],
    },
    {
        "id": "05_wechat_meme_jpeg",
        "title": "⑤ 微信带字/灰底包浆表情包",
        "mode": "anime",
        "ai_style": None,
        "queries": [],
    },
    {
        "id": "06_anime_gradient_hair",
        "title": "⑥ 复杂渐变发色二次元头像",
        "mode": "anime",
        "ai_style": None,
        "queries": ["Wikipe-tan", "anime girl colorful hair", "Chibi anime illustration"],
    },
    {
        "id": "07_trio_group_photo",
        "title": "⑦ 三人同框合照",
        "mode": "korean",
        "ai_style": "portrait",
        "queries": ["three friends smiling selfie portrait", "three asian women friends photo", "group of three friends portrait"],
    },
    {
        "id": "08_couple_daily",
        "title": "⑧ 情侣日常合照",
        "mode": "korean",
        "ai_style": "portrait",
        "queries": ["happy asian couple smiling portrait", "young couple selfie cafe", "couple portrait smiling outdoor"],
    },
]

BAD_TITLE_WORDS = (
    "logo", "icon", "diagram", "map", "chart", "flag", "painting", "engraving",
    "sketch", "statue", "sculpture", "coin", "stamp", "poster", "book", "page",
    "pdf", "djvu", "svg", "tiff", "plaque", "sign", "screenshot", "graph",
    "coat of arms", "symbol", "cartoon"  # 二次元用例另行放行
)


def find_existing_order_file(case_id: str) -> Path | None:
    prefix = case_id[:3]
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        exact = REAL_ORDERS_DIR / f"{case_id}{ext}"
        if exact.exists() and exact.stat().st_size > 2048:
            return exact
    for p in sorted(REAL_ORDERS_DIR.glob(f"{prefix}*")):
        if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and p.stat().st_size > 2048:
            return p
    return None


def http_get_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_bytes(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def search_wikimedia_image(query: str, allow_illustration: bool = False) -> tuple[str, str] | None:
    """检索 Wikimedia Commons 公开真实照片/插画并返回 (download_url, title)"""
    params = urllib.parse.urlencode({
        "action": "query",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrsearch": query,
        "gsrlimit": "15",
        "prop": "imageinfo",
        "iiprop": "url|size|mime",
        "iiurlwidth": "960",
        "format": "json",
    })
    url = f"https://commons.wikimedia.org/w/api.php?{params}"
    data = http_get_json(url)
    pages = list((data.get("query") or {}).get("pages", {}).values())
    pages.sort(key=lambda x: x.get("index", 999))

    for page in pages:
        title = page.get("title", "")
        title_l = title.lower()
        if any(w in title_l for w in BAD_TITLE_WORDS):
            if not (allow_illustration and w == "cartoon"):
                continue
        if not allow_illustration and any(w in title_l for w in ("drawing", "illustration", "anime", "manga", "chibi", "vector")):
            continue
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = info.get("mime", "")
        if mime not in ("image/jpeg", "image/png"):
            continue
        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        if w < 360 or h < 360:
            continue
        ratio = max(w / h, h / w)
        if ratio > 1.85:
            continue
        dl_url = info.get("thumburl") or info.get("url")
        if dl_url:
            return dl_url, title
    return None


def make_wechat_meme_jpeg(out_path: Path) -> str:
    """制作真实微信转发包浆表情包：灰底 #EDEDED + 中文字气泡 + 低画质 JPEG 压缩噪点"""
    canvas = Image.new("RGB", (640, 640), (237, 237, 237))
    draw = ImageDraw.Draw(canvas)

    # 底部仿微信白底带阴影对话气泡
    draw.rounded_rectangle([90, 502, 550, 594], radius=24, fill=(255, 255, 255), outline=(212, 212, 212), width=3)
    draw.polygon([(300, 502), (340, 502), (320, 482)], fill=(255, 255, 255))

    # 贴入仓库现存真实简笔表情图
    with Image.open(CARTOON_MEME_BASE) as src:
        src = src.convert("RGBA")
        # 白色底抠为轻微透明，保留浅灰微信背景质感
        datas = src.getdata()
        new_data = []
        for r, g, b, a in datas:
            if r > 246 and g > 246 and b > 246:
                new_data.append((237, 237, 237, 255))
            else:
                new_data.append((r, g, b, a))
        src.putdata(new_data)
        src.thumbnail((430, 430), Image.Resampling.LANCZOS)
        px = (640 - src.width) // 2
        py = 44
        canvas.paste(src.convert("RGB"), (px, py))

    # 渲染清晰中文文字（使用 Windows 系统微软雅黑）
    font = None
    for fpath in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ):
        if Path(fpath).exists():
            font = ImageFont.truetype(fpath, 46)
            break
    if font is None:
        font = ImageFont.load_default()
    text = "收到！马上拼"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((640 - tw) // 2, 548 - th // 2 - 4), text, fill=(32, 32, 32), font=font)

    # 故意执行二次低画质 JPEG 压缩（模拟微信群多次转发包浆块效应）
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=24)
    with Image.open(io.BytesIO(buf.getvalue())) as mid:
        mid.save(out_path, format="JPEG", quality=22)
    return "synthetic_wechat_meme_from_cartoon-source.png (JPEG q=22)"


def fetch_specific_wikimedia_file(filename: str) -> tuple[str, str] | None:
    params = urllib.parse.urlencode({
        "action": "query",
        "titles": f"File:{filename}",
        "prop": "imageinfo",
        "iiprop": "url|size|mime",
        "iiurlwidth": "960",
        "format": "json",
    })
    data = http_get_json(f"https://commons.wikimedia.org/w/api.php?{params}")
    for page in (data.get("query") or {}).get("pages", {}).values():
        infos = page.get("imageinfo") or []
        if infos:
            info = infos[0]
            return info.get("thumburl") or info.get("url"), page.get("title", filename)
    return None


def prepare_real_orders() -> dict[str, Path]:
    """准备 8 大真实需求场景测试图集（优先使用用户自备图）"""
    REAL_ORDERS_DIR.mkdir(parents=True, exist_ok=True)
    AI_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    sources = json.loads(SOURCES_JSON.read_text(encoding="utf-8")) if SOURCES_JSON.exists() else {}
    resolved: dict[str, Path] = {}

    for case in CASES:
        cid = case["id"]
        existing = find_existing_order_file(cid)
        if existing:
            resolved[cid] = existing
            print(f"[PREP] 复用已有真实图: {existing.name}")
            continue

        if cid == "05_wechat_meme_jpeg":
            out_path = REAL_ORDERS_DIR / f"{cid}.jpg"
            src_info = make_wechat_meme_jpeg(out_path)
            resolved[cid] = out_path
            sources[cid] = src_info
            print(f"[PREP] 已生成微信包浆灰底表情包: {out_path.name}")
            continue

        hit = None
        if cid == "06_anime_gradient_hair":
            # 优先拉取 Wikimedia Commons 高精细彩色渐变二次元角色 Wikipe-tan
            for fname in ("Wikipe-tan_full_length.png", "Wikipe-tan_face.png", "Wikipe-tan_2022.png"):
                try:
                    hit = fetch_specific_wikimedia_file(fname)
                    if hit:
                        break
                except Exception:
                    pass

        if not hit:
            allow_illus = cid == "06_anime_gradient_hair"
            for q in case["queries"]:
                try:
                    hit = search_wikimedia_image(q, allow_illustration=allow_illus)
                    if hit:
                        break
                except Exception as exc:
                    print(f"    [WARN] 搜索失败 {q}: {exc}")

        if not hit:
            raise RuntimeError(f"未能获取场景 {cid} 的公开真实测试图，请手动放入 {REAL_ORDERS_DIR}")

        dl_url, title = hit
        raw = download_bytes(dl_url)
        ext = ".png" if cid == "06_anime_gradient_hair" and dl_url.lower().endswith(".png") else ".jpg"
        out_path = REAL_ORDERS_DIR / f"{cid}{ext}"
        with Image.open(io.BytesIO(raw)) as im:
            im = ImageOps.exif_transpose(im)
            if ext == ".png":
                im.convert("RGBA").save(out_path, format="PNG")
            else:
                im.convert("RGB").save(out_path, format="JPEG", quality=92)
        resolved[cid] = out_path
        sources[cid] = f"{title} | {dl_url}"
        print(f"[PREP] 已下载 {out_path.name} <- {title}")

    SOURCES_JSON.write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8")
    return resolved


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


def file_to_thumb_data_uri(path: Path, max_side: int = 360) -> str:
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=86)
        return to_data_uri(buf.getvalue(), "image/jpeg")


def ensure_ai_cache(api_port: int, card_code: str, resolved: dict[str, Path]) -> dict[str, Path]:
    """为 5 个 AI 场景统一复用/生成一张高质量完整底图（{cid}_{style}_104.png，不再使用截断版 _52.png）"""
    import shutil

    cached_map: dict[str, Path] = {}
    ai_cases = [c for c in CASES if c["ai_style"]]

    for idx, case in enumerate(ai_cases):
        cid = case["id"]
        style = case["ai_style"]
        src_path = resolved[cid]
        legacy_104 = AI_CACHE_DIR / f"{cid}_{style}.png"
        path_104 = AI_CACHE_DIR / f"{cid}_{style}_104.png"

        if not path_104.exists() and legacy_104.exists() and legacy_104.stat().st_size > 2048:
            shutil.copy2(legacy_104, path_104)
            print(f"[AI] 复用旧版 104 底图缓存: {legacy_104.name} -> {path_104.name}")

        if path_104.exists() and path_104.stat().st_size > 2048:
            print(f"[AI] 复用完整底图缓存: {path_104.name}")
            cached_map[cid] = path_104
            continue

        print(
            f"[AI] ({idx + 1}/{len(ai_cases)}) 正在调用真实后端重绘 {src_path.name} "
            f"(style={style}, target_size=104)..."
        )
        with Image.open(src_path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            img_buf = io.BytesIO()
            im.save(img_buf, format="JPEG", quality=90)
            upload_bytes = img_buf.getvalue()

        for attempt in range(4):
            try:
                import httpx
                with httpx.Client(timeout=120.0) as client:
                    resp = client.post(
                        f"http://127.0.0.1:{api_port}/api/chibi-redraw",
                        data={"card_code": card_code, "style": style, "target_size": "104"},
                        files={"file": (f"{cid}.jpg", upload_bytes, "image/jpeg")},
                    )
                if resp.status_code == 200:
                    b64_img = resp.json()["image_base64"].split(",", 1)[1]
                    path_104.write_bytes(base64.b64decode(b64_img))
                    cached_map[cid] = path_104
                    print(f"    -> 已缓存 AI 底图: {path_104.name}")
                    time.sleep(3.0)
                    break
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:180]}")
            except Exception as exc:
                if attempt + 1 < 4:
                    wait_s = 12 * (attempt + 1)
                    print(f"    [WARN] 重绘异常，等待 {wait_s}s 重试 ({attempt + 1}/4): {str(exc)[:120]}")
                    time.sleep(wait_s)
                else:
                    raise
    return cached_map


def crop_subject_zoom(chart_bytes: bytes, crop_size: int = 420) -> bytes:
    """在 104×104 施工色号图主体有豆区域质心偏上位置裁剪高清局部放大图（聚焦五官/文字）"""
    with Image.open(io.BytesIO(chart_bytes)) as im:
        im = im.convert("RGB")
        cw, ch = im.size
        # 粗采样寻找非纯白背景格大致包围盒
        small = im.resize((max(1, cw // 8), max(1, ch // 8)), Image.Resampling.NEAREST)
        sw, sh = small.size
        px = small.load()
        xs, ys = [], []
        for y in range(4, sh - 4):
            for x in range(4, sw - 4):
                r, g, b = px[x, y]
                # 排除白底与淡灰坐标外框
                if not (r > 246 and g > 246 and b > 246):
                    xs.append(x)
                    ys.append(y)
        if xs and ys:
            min_y, max_y = min(ys) * 8, max(ys) * 8
            cx = int((sum(xs) / len(xs)) * 8)
            cy = int(min_y + (max_y - min_y) * 0.40)
        else:
            cx, cy = cw // 2, int(ch * 0.44)

        cs = min(crop_size, cw, ch)
        left = max(0, min(cw - cs, cx - cs // 2))
        top = max(0, min(ch - cs, cy - cs // 2))
        out = io.BytesIO()
        im.crop((left, top, left + cs, top + cs)).save(out, format="PNG")
        return out.getvalue()


def compute_structural_metrics(stats: dict, mode: str, expected_board: int) -> dict:
    """计算 4 项一票否决级空间结构硬指标"""
    import math

    w = int(stats.get("width") or 0)
    h = int(stats.get("height") or 0)
    cells = stats.get("cells") or []
    color_meta = stats.get("colorMeta") or {}
    total = sum(1 for c in cells if c)
    if w <= 0 or h <= 0 or len(cells) != w * h or total == 0:
        return {
            "connected_components_8": 0,
            "tiny_island_count": 0,
            "diag_bridge_count": 0,
            "spatial_speckle_ratio": 1.0,
            "isolated_zero_ratio": 1.0,
            "edge_aa_halo_ratio": 1.0,
            "enclosed_void_count": 0,
            "enclosed_void_ratio": 0.0,
            "bottom_dark_ratio": 0.0,
            "board_fill_ratio": 0.0,
            "cyan_green_halo_ratio": 0.0,
            "corner_blue_bg_ratio": 0.0,
            "white_fur_ratio": 0.0,
            "bg_waste_flag": False,
        }

    # 1. 8-连通分量数与悬空碎岛（< 6 颗）统计
    seen = [False] * (w * h)
    comps = 0
    tiny_island_count = 0
    for start in range(w * h):
        if not cells[start] or seen[start]:
            continue
        comps += 1
        comp_size = 0
        stack = [start]
        seen[start] = True
        while stack:
            curr = stack.pop()
            comp_size += 1
            cx = curr % w
            cy = curr // w
            for dy in (-1, 0, 1):
                ny = cy + dy
                if ny < 0 or ny >= h:
                    continue
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nx = cx + dx
                    if nx < 0 or nx >= w:
                        continue
                    ni = ny * w + nx
                    if cells[ni] and not seen[ni]:
                        seen[ni] = True
                        stack.append(ni)
        if comp_size < 6:
            tiny_island_count += 1

    # 1b. 纯对角脆弱单点桥接数
    diag_bridges = 0
    for y in range(h - 1):
        for x in range(w - 1):
            a = bool(cells[y * w + x])
            b = bool(cells[y * w + x + 1])
            c = bool(cells[(y + 1) * w + x])
            d = bool(cells[(y + 1) * w + x + 1])
            if (a and d and not b and not c) or (b and c and not a and not d):
                diag_bridges += 1

    # 2. 空间麻点噪点率（4邻域无同色，且8邻域同色度 != 2）及真正孤立散点率（same8 == 0）
    speckle_count = 0
    isolated_zero_count = 0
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
            if same4 > 0:
                continue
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
            if same8 != 2:
                speckle_count += 1
            if same8 == 0:
                isolated_zero_count += 1

    # 3. 边缘抗锯齿脏豆率
    def in_2x2_solid(x: int, y: int, cid: str) -> bool:
        for oy in (-1, 0):
            for ox in (-1, 0):
                bx, by = x + ox, y + oy
                if bx < 0 or by < 0 or bx + 1 >= w or by + 1 >= h:
                    continue
                if (
                    cells[by * w + bx] == cid
                    and cells[by * w + bx + 1] == cid
                    and cells[(by + 1) * w + bx] == cid
                    and cells[(by + 1) * w + bx + 1] == cid
                ):
                    return True
        return False

    axis_pairs = (
        ((-1, 0), (1, 0)),
        ((0, -1), (0, 1)),
        ((-1, -1), (1, 1)),
        ((-1, 1), (1, -1)),
    )
    halo_count = 0
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            p_id = cells[y * w + x]
            if not p_id or in_2x2_solid(x, y, p_id):
                continue
            p_meta = color_meta.get(p_id)
            if not p_meta:
                continue
            p_lab = p_meta["lab"]
            p_chroma = math.hypot(p_lab[1], p_lab[2])
            for (dx1, dy1), (dx2, dy2) in axis_pairs:
                id1 = cells[(y + dy1) * w + (x + dx1)]
                id2 = cells[(y + dy2) * w + (x + dx2)]
                if not id1 or not id2 or id1 == p_id or id2 == p_id:
                    continue
                m1 = color_meta.get(id1)
                m2 = color_meta.get(id2)
                if not m1 or not m2:
                    continue
                l1, l2 = m1["lab"], m2["lab"]
                a_lab, b_lab = (l1, l2) if l1[0] <= l2[0] else (l2, l1)
                if b_lab[0] - a_lab[0] < 25:
                    continue
                vL, vA, vB = b_lab[0] - a_lab[0], b_lab[1] - a_lab[1], b_lab[2] - a_lab[2]
                len_sq = vL * vL + vA * vA + vB * vB
                if len_sq < 1e-4:
                    continue
                dL, dA, dB = p_lab[0] - a_lab[0], p_lab[1] - a_lab[1], p_lab[2] - a_lab[2]
                t = (dL * vL + dA * vA + dB * vB) / len_sq
                if t < 0.12 or t > 0.88:
                    continue
                d_perp = math.sqrt((dL - t * vL) ** 2 + (dA - t * vA) ** 2 + (dB - t * vB) ** 2)
                if d_perp < 16 and not (p_chroma > 36 and d_perp > 8):
                    halo_count += 1
                    break

    # 4a. 内部封闭空洞检查
    ext_empty = [False] * (w * h)
    q = []
    for x in range(w):
        for idx in (x, (h - 1) * w + x):
            if not cells[idx] and not ext_empty[idx]:
                ext_empty[idx] = True
                q.append(idx)
    for y in range(h):
        for idx in (y * w, y * w + w - 1):
            if not cells[idx] and not ext_empty[idx]:
                ext_empty[idx] = True
                q.append(idx)
    while q:
        curr = q.pop()
        cx, cy = curr % w, curr // w
        if cx > 0 and not cells[curr - 1] and not ext_empty[curr - 1]:
            ext_empty[curr - 1] = True
            q.append(curr - 1)
        if cx < w - 1 and not cells[curr + 1] and not ext_empty[curr + 1]:
            ext_empty[curr + 1] = True
            q.append(curr + 1)
        if cy > 0 and not cells[curr - w] and not ext_empty[curr - w]:
            ext_empty[curr - w] = True
            q.append(curr - w)
        if cy < h - 1 and not cells[curr + w] and not ext_empty[curr + w]:
            ext_empty[curr + w] = True
            q.append(curr + w)
    enclosed_void = sum(1 for i in range(w * h) if not cells[i] and not ext_empty[i])
    enclosed_void_ratio = enclosed_void / (total + enclosed_void)

    # 4b. 底部暗色大块废豆 & 背景墙废豆检查
    y_start = int(h * 0.70)
    bottom_non_null = 0
    bottom_dark = 0
    for y in range(y_start, h):
        for x in range(w):
            cid = cells[y * w + x]
            if not cid:
                continue
            bottom_non_null += 1
            meta = color_meta.get(cid)
            if meta and meta["lab"][0] < 22:
                bottom_dark += 1
    bottom_dark_ratio = (bottom_dark / bottom_non_null) if bottom_non_null > 0 else 0.0
    bg_waste_flag = False
    if mode in ("realistic", "korean"):
        if bottom_dark_ratio > 0.55 and (bottom_dark / total) > 0.28:
            bg_waste_flag = True
        if expected_board == 104 and mode == "realistic" and total > 7400:
            bg_waste_flag = True

    # 白毛占比全图统计；青绿/浅蓝背景溢色仅统计紧邻透明背景的最外 2 格轮廓圈（避免误判头发内部暗部色号）
    ring1 = [False] * (w * h)
    for y in range(h):
        for x in range(w):
            idx = y * w + x
            if not cells[idx]:
                continue
            if x == 0 or x == w - 1 or y == 0 or y == h - 1:
                ring1[idx] = True
                continue
            touches_ext = False
            for dy in (-1, 0, 1):
                ny = y + dy
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    if ext_empty[ny * w + (x + dx)]:
                        touches_ext = True
                        break
                if touches_ext:
                    break
            if touches_ext:
                ring1[idx] = True

    outer_2_ring = list(ring1)
    for y in range(h):
        for x in range(w):
            idx = y * w + x
            if not cells[idx] or ring1[idx]:
                continue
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
                    if ring1[ny * w + nx]:
                        outer_2_ring[idx] = True
                        break
                if outer_2_ring[idx]:
                    break

    white_count = 0
    cyan_green_count = 0
    corner_blue_count = 0
    for idx, cid in enumerate(cells):
        if not cid:
            continue
        meta = color_meta.get(cid)
        if not meta:
            continue
        lab = meta["lab"]
        if lab[0] >= 88 and math.hypot(lab[1], lab[2]) < 14:
            white_count += 1
        if outer_2_ring[idx]:
            if lab[1] < -6:
                cyan_green_count += 1
            # 避开深紫红衣物(L*偏低)，精确统计外缘影棚浅蓝背景豆(L*>55, a*<10, b*<-8)
            if lab[0] > 55 and lab[1] < 10 and lab[2] < -8:
                corner_blue_count += 1
    white_fur_ratio = white_count / total
    board_fill_ratio = total / (w * h)

    return {
        "connected_components_8": comps,
        "tiny_island_count": tiny_island_count,
        "diag_bridge_count": diag_bridges,
        "spatial_speckle_ratio": speckle_count / total,
        "isolated_zero_ratio": isolated_zero_count / total,
        "edge_aa_halo_ratio": halo_count / total,
        "enclosed_void_count": enclosed_void,
        "enclosed_void_ratio": enclosed_void_ratio,
        "bottom_dark_ratio": bottom_dark_ratio,
        "board_fill_ratio": board_fill_ratio,
        "cyan_green_halo_ratio": cyan_green_count / total,
        "corner_blue_bg_ratio": corner_blue_count / total,
        "white_fur_ratio": white_fur_ratio,
        "bg_waste_flag": bg_waste_flag,
    }


def analyze_stats(stats: dict, mode: str, expected_board: int) -> dict:
    rows = stats.get("rows") or []
    total = int(stats.get("totalBeads") or 0)
    colors_used = int(stats.get("colorsUsed") or len(rows))
    sorted_rows = sorted(rows, key=lambda r: r["count"])
    min_row = sorted_rows[0] if sorted_rows else None
    tiny_rows = [r for r in rows if int(r["count"]) <= 2]
    dark_count = sum(int(r["count"]) for r in rows if float(r.get("labL", 100)) < 22)
    dark_ratio = (dark_count / total) if total > 0 else 0.0
    max_single_dark = max(
        (int(r["count"]) for r in rows if float(r.get("labL", 100)) < 22),
        default=0,
    )
    single_dark_ratio = (max_single_dark / total) if total > 0 else 0.0
    est_hours = total / 900.0
    struct = compute_structural_metrics(stats, mode, expected_board)
    return {
        "width": stats.get("width", 0),
        "height": stats.get("height", 0),
        "total": total,
        "colors": colors_used,
        "min_code": min_row["code"] if min_row else "-",
        "min_count": int(min_row["count"]) if min_row else 0,
        "tiny_rows": tiny_rows,
        "dark_ratio": dark_ratio,
        "single_dark_ratio": single_dark_ratio,
        "est_hours": est_hours,
        "rows": rows,
        **struct,
    }


def evaluate_alerts(
    case_id: str,
    mode: str,
    size_a: int,
    stat_a: dict,
    size_b: int,
    stat_b: dict,
) -> list[str]:
    """按画风分轨规格的真实结构红线判定（多人合照放宽填充率至 0.85；04 仅查外 2 格轮廓圈溢色）"""
    alerts: list[str] = []
    is_group = case_id in ("07_trio_group_photo", "08_couple_daily")
    max_fill = 0.85 if is_group else 0.72
    specs = ((f"{size_a}×{size_a}", stat_a, size_a), (f"{size_b}×{size_b}", stat_b, size_b))

    for label, s, sz in specs:
        if s["total"] < 200:
            alerts.append(f"FAIL {label} 疑似抠穿（总豆数仅 {s['total']}）")
        if s["tiny_island_count"] > 0:
            alerts.append(f"FAIL {label} 存在悬空碎岛（<6颗数量={s['tiny_island_count']}）")
        if s["diag_bridge_count"] > 0:
            alerts.append(f"FAIL {label} 存在纯对角脆弱桥接（{s['diag_bridge_count']}处）")
        if mode == "anime":
            if s["connected_components_8"] > 3:
                alerts.append(f"FAIL {label} 动漫/表情包碎块过多（8-连通分量={s['connected_components_8']} > 3）")
        else:
            if s["connected_components_8"] != 1:
                alerts.append(f"FAIL {label} 主体断连（8-连通分量={s['connected_components_8']}，必须为1）")
        if sz >= 104 and s["isolated_zero_ratio"] >= 0.008:
            alerts.append(f"FAIL {label} 真孤立杂豆率过高（{s['isolated_zero_ratio']*100:.2f}% >= 0.8%）")
        if s["edge_aa_halo_ratio"] >= 0.015:
            alerts.append(f"FAIL {label} 边缘抗锯齿脏豆过高（{s['edge_aa_halo_ratio']*100:.2f}% >= 1.5%）")
        if s["enclosed_void_ratio"] > 0.03 or s["enclosed_void_count"] > 35:
            alerts.append(f"FAIL {label} 主体内部空洞（{s['enclosed_void_count']}颗 / {s['enclosed_void_ratio']*100:.1f}%）")
        if s["board_fill_ratio"] > max_fill:
            alerts.append(f"FAIL {label} 满盘废豆率过高（填充率 {s['board_fill_ratio']*100:.1f}% > {int(max_fill*100)}%）")
        if sz == 104 and not is_group and s["total"] > 7500:
            alerts.append(f"FAIL {label} 总豆数超标（{s['total']}颗 > 7500颗）")
        if s["dark_ratio"] > 0.75 or s["single_dark_ratio"] > 0.75:
            alerts.append(f"FAIL {label} 疑似黑煤球（深黑占比 {s['dark_ratio']*100:.1f}%）")
        if case_id == "04_fair_idol_closeup":
            spill = s["cyan_green_halo_ratio"] + s["corner_blue_bg_ratio"]
            if spill >= 0.003:
                alerts.append(
                    f"FAIL {label} 外2格轮廓溢色残留（青绿={s['cyan_green_halo_ratio']*100:.2f}%, "
                    f"浅蓝={s['corner_blue_bg_ratio']*100:.2f}%, 合计 {spill*100:.2f}% >= 0.30%）"
                )

    ref_label, ref_stat = (f"{size_b}×{size_b}", stat_b) if size_a == 52 else (f"{size_a}×{size_a}", stat_a)
    if ref_stat["tiny_rows"]:
        desc = "、".join(f"{r['code']}×{r['count']}" for r in ref_stat["tiny_rows"][:5])
        alerts.append(f"WARN {ref_label} 存在碎杂色（<=2颗）：{desc}")
    return alerts


def run_benchmark(prepare_only: bool = False) -> None:
    resolved = prepare_real_orders()
    if prepare_only:
        print("[OK] 已完成 8 张真实需求原图准备（--prepare-only）。")
        return

    dot_env = dotenv_values(BACKEND_DIR / ".env")
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = tmp_dir / "bench_cards.db"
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
        cards_txt = gen_cards.generate_batch(count=1, credits=50, out_dir=str(tmp_dir))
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

        results: list[dict] = []
        try:
            wait_http_ok(f"http://127.0.0.1:{api_port}/api/health")
            wait_http_ok(f"http://127.0.0.1:{web_port}/")

            ai_cache_map = ensure_ai_cache(api_port, card_code, resolved)

            print("[BENCH] 正在驱动前端真实核心引擎执行 52×52 与 104×104 批量压测...")
            with sync_playwright() as p:
                browser = launch_browser(p)
                page = browser.new_page(viewport={"width": 430, "height": 900}, device_scale_factor=2)
                page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")

                # 激活测试卡密，解锁所有色号网格与完整导出 stats
                page.get_by_label("输入闲鱼卡密").fill(card_code)
                page.get_by_role("button", name="激活", exact=True).click()
                page.get_by_test_id("card-bound-bar").wait_for(state="visible")

                def wait_board_rendered(expected_longest: int):
                    page.wait_for_function(
                        """(target) => {
                            const s = window.__PERLER_BENCH_STATS__;
                            return s && s.totalBeads > 0 && Math.max(s.width, s.height) === target;
                        }""",
                        arg=expected_longest,
                        timeout=15000,
                    )
                    page.wait_for_timeout(160)

                def inject_ai_base(path_obj: Path, kind: str):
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

                for case in CASES:
                    cid = case["id"]
                    mode = case["mode"]
                    src_path = resolved[cid]
                    ai_path = ai_cache_map.get(cid)
                    # 按画风分轨压测：Q版/动漫测 52 + 104；韩系漫改/写实测 104 + 156（52 必须禁用）
                    size_a, size_b = (52, 104) if mode in ("chibi", "anime") else (104, 156)

                    if ai_path:
                        inject_ai_base(ai_path, mode)
                    else:
                        page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")
                        page.locator('input[type="file"]').set_input_files(str(src_path))
                        page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                        page.wait_for_selector(
                            '[data-testid="pattern-preview-canvas"][data-bg-ready="1"]',
                            timeout=180000,
                        )
                        btn_id = "scene-realistic" if mode == "realistic" else "scene-anime"
                        page.get_by_test_id(btn_id).click()
                        page.wait_for_timeout(240)

                    if mode in ("korean", "realistic"):
                        assert page.get_by_test_id("board-size-52").is_disabled(), (
                            f"{cid} ({mode}) 必须禁用 52×52 单板按钮"
                        )
                    else:
                        assert not page.get_by_test_id("board-size-52").is_disabled(), (
                            f"{cid} ({mode}) 应开放 52×52 单板按钮"
                        )

                    # 规格 A（基础规格：52 或 104）
                    page.get_by_test_id(f"board-size-{size_a}").click()
                    wait_board_rendered(size_a)
                    page.get_by_test_id("view-realistic-btn").click()
                    page.wait_for_timeout(160)
                    stat_a_raw = page.evaluate("() => window.__PERLER_BENCH_STATS__")
                    beads_a_url = page.evaluate(
                        "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                    )
                    zoom_url_104 = None
                    if size_a == 104:
                        page.get_by_test_id("view-chart-btn").click()
                        page.wait_for_timeout(180)
                        zoom_url_104 = page.evaluate(
                            "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                        )

                    # 规格 B（进阶规格：104 或 156）
                    page.get_by_test_id(f"board-size-{size_b}").click()
                    wait_board_rendered(size_b)
                    page.get_by_test_id("view-realistic-btn").click()
                    page.wait_for_timeout(200)
                    stat_b_raw = page.evaluate("() => window.__PERLER_BENCH_STATS__")
                    beads_b_url = page.evaluate(
                        "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                    )
                    if zoom_url_104 is None:
                        page.get_by_test_id("view-chart-btn").click()
                        page.wait_for_timeout(180)
                        zoom_url_104 = page.evaluate(
                            "() => document.querySelector('[data-testid=\"pattern-preview-canvas\"]').toDataURL('image/png')"
                        )

                    zoom_bytes = crop_subject_zoom(
                        base64.b64decode(zoom_url_104.split(",", 1)[1]),
                        crop_size=420,
                    )

                    # 保存独立渲染图供逐张肉眼自检
                    BENCH_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
                    (BENCH_OUTPUTS_DIR / f"{cid}_{size_a}.png").write_bytes(
                        base64.b64decode(beads_a_url.split(",", 1)[1])
                    )
                    (BENCH_OUTPUTS_DIR / f"{cid}_{size_b}.png").write_bytes(
                        base64.b64decode(beads_b_url.split(",", 1)[1])
                    )
                    (BENCH_OUTPUTS_DIR / f"{cid}_zoom.png").write_bytes(zoom_bytes)

                    sa = analyze_stats(stat_a_raw, mode, size_a)
                    sb = analyze_stats(stat_b_raw, mode, size_b)
                    alerts = evaluate_alerts(cid, mode, size_a, sa, size_b, sb)

                    print(
                        f"  [{cid}] mode={mode} | {size_a}: {sa['width']}×{sa['height']} {sa['colors']}色 {sa['total']}颗 "
                        f"(连通={sa['connected_components_8']} 碎岛={sa['tiny_island_count']} 桥={sa['diag_bridge_count']} "
                        f"0度={sa['isolated_zero_ratio']*100:.2f}% AA={sa['edge_aa_halo_ratio']*100:.2f}% 填充={sa['board_fill_ratio']*100:.1f}% "
                        f"外2格绿={sa['cyan_green_halo_ratio']*100:.2f}% 外2格蓝={sa['corner_blue_bg_ratio']*100:.2f}%) "
                        f"| {size_b}: {sb['width']}×{sb['height']} {sb['colors']}色 {sb['total']}颗 "
                        f"(连通={sb['connected_components_8']} 碎岛={sb['tiny_island_count']} 桥={sb['diag_bridge_count']} "
                        f"0度={sb['isolated_zero_ratio']*100:.2f}% AA={sb['edge_aa_halo_ratio']*100:.2f}% 填充={sb['board_fill_ratio']*100:.1f}% "
                        f"白={sb['white_fur_ratio']*100:.1f}% 外2格绿={sb['cyan_green_halo_ratio']*100:.2f}% 外2格蓝={sb['corner_blue_bg_ratio']*100:.2f}%) "
                        f"| 告警: {len(alerts)}"
                    )

                    results.append({
                        "id": cid,
                        "title": case["title"],
                        "mode": mode,
                        "size_a": size_a,
                        "size_b": size_b,
                        "src_uri": file_to_thumb_data_uri(src_path, 320),
                        "ai_uri": file_to_thumb_data_uri(ai_path, 320) if ai_path else None,
                        "beads_a_uri": beads_a_url,
                        "beads_b_uri": beads_b_url,
                        "zoom104_uri": to_data_uri(zoom_bytes, "image/png"),
                        "sa": sa,
                        "sb": sb,
                        "alerts": alerts,
                    })

                browser.close()
        finally:
            for proc in (api_proc, web_proc):
                if proc.poll() is None:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )

    # 生成自包含 HTML 报告与完整/分段长截图
    render_report_html(results)
    capture_report_screenshots()

    # 保存一份轻量化 JSON 指标摘要方便核对
    summary_path = ROOT_DIR / "tests" / "benchmark_summary.json"
    summary_keys = (
        "width", "height", "total", "colors", "min_code", "min_count",
        "dark_ratio", "est_hours", "connected_components_8", "tiny_island_count", "diag_bridge_count",
        "spatial_speckle_ratio", "isolated_zero_ratio", "edge_aa_halo_ratio", "enclosed_void_count",
        "bottom_dark_ratio", "board_fill_ratio", "cyan_green_halo_ratio", "corner_blue_bg_ratio",
        "white_fur_ratio", "bg_waste_flag",
    )
    summary_data = [
        {
            "id": r["id"],
            "title": r["title"],
            "mode": r["mode"],
            "size_a": r["size_a"],
            "size_b": r["size_b"],
            "sa": {k: r["sa"][k] for k in summary_keys},
            "sb": {k: r["sb"][k] for k in summary_keys + ("tiny_rows",)},
            "alerts": r["alerts"],
        }
        for r in results
    ]
    summary_path.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 质检报告已生成: {REPORT_HTML}")
    print(f"[OK] 指标摘要已生成: {summary_path}")


def render_report_html(results: list[dict]) -> None:
    total_cases = len(results)
    alert_cases = sum(1 for r in results if any(a.startswith("FAIL") for a in r["alerts"]))
    pass_cases = total_cases - alert_cases
    avg_ha = sum(r["sa"]["est_hours"] for r in results) / max(1, total_cases)
    avg_hb = sum(r["sb"]["est_hours"] for r in results) / max(1, total_cases)

    rows_html = []
    for r in results:
        has_fail = any(a.startswith("FAIL") for a in r["alerts"])
        has_alert = bool(r["alerts"])
        status_cls = "status-alert" if has_fail else ("status-pass" if not has_alert else "status-alert")
        status_label = "❌ FAIL" if has_fail else ("⚠️ 提示" if has_alert else "✓ PASS")
        alert_list_html = "".join(f"<li>{a}</li>" for a in r["alerts"])
        ai_cell = (
            f'<img class="thumb" src="{r["ai_uri"]}" alt="AI底图" />'
            if r["ai_uri"]
            else '<div class="na-box">纯本地直算<br/>无AI底图</div>'
        )
        mode_map = {
            "chibi": "AI 萌系 Q版",
            "korean": "AI 韩系漫改",
            "realistic": "1:1 真人写实",
            "anime": "1:1 动漫直转",
        }
        sa, sb = r["sa"], r["sb"]
        size_a, size_b = r["size_a"], r["size_b"]
        ref_stat = sb if size_a == 52 else sa
        rows_html.append(f"""
        <tr class="{'row-alert' if has_fail else ''}">
          <td class="col-meta">
            <div class="case-title">{r['title']}</div>
            <div class="case-mode">{mode_map.get(r['mode'], r['mode'])} · <code>{r['id']}</code></div>
            <span class="badge {status_cls}">{status_label}</span>
            {f'<ul class="alert-list">{alert_list_html}</ul>' if has_alert else ''}
          </td>
          <td><img class="thumb" src="{r['src_uri']}" alt="原图" /></td>
          <td>{ai_cell}</td>
          <td>
            <img class="thumb bead-thumb" src="{r['beads_a_uri']}" alt="{size_a}x{size_a}" />
            <div class="stat-line"><b>{sa['width']}×{sa['height']}</b> · {sa['colors']}色 · {sa['total']}颗</div>
            <div class="sub-line">连通 <b>{sa['connected_components_8']}</b> · 桥 {sa['diag_bridge_count']} · 填充 {sa['board_fill_ratio']*100:.1f}% · 0度 {sa['isolated_zero_ratio']*100:.2f}%</div>
          </td>
          <td>
            <img class="thumb bead-thumb" src="{r['beads_b_uri']}" alt="{size_b}x{size_b}" />
            <div class="stat-line"><b>{sb['width']}×{sb['height']}</b> · {sb['colors']}色 · {sb['total']}颗</div>
            <div class="sub-line">连通 <b>{sb['connected_components_8']}</b> · 桥 {sb['diag_bridge_count']} · 填充 {sb['board_fill_ratio']*100:.1f}% · 0度 {sb['isolated_zero_ratio']*100:.2f}%</div>
          </td>
          <td>
            <img class="thumb zoom-thumb" src="{r['zoom104_uri']}" alt="104局部放大" />
            <div class="stat-line">最少色: <b>{ref_stat['min_code']} × {ref_stat['min_count']}颗</b></div>
            <div class="sub-line">104×104 预计 <b>{ref_stat['est_hours']:.1f}h</b>（900颗/h）</div>
          </td>
        </tr>
        """)

    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>8 大真实需求场景批量压测看板</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 24px 28px;
    background: #F6F2EB;
    color: #211D1A;
    font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif;
  }}
  .header {{
    background: #1F1B18;
    color: #FFFFFF;
    border-radius: 18px;
    padding: 22px 28px;
    margin-bottom: 20px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
  }}
  .header h1 {{ margin: 0 0 6px; font-size: 28px; }}
  .header p {{ margin: 0; color: #D8CEC2; font-size: 14px; }}
  .kpis {{ display: flex; gap: 14px; }}
  .kpi {{
    background: rgba(255,255,255,0.1);
    border: 1px solid rgba(255,255,255,0.18);
    border-radius: 12px;
    padding: 10px 18px;
    text-align: center;
    min-width: 112px;
  }}
  .kpi strong {{ display: block; font-size: 24px; color: #FFE14D; }}
  .kpi.alert strong {{ color: #FF7861; }}
  .kpi span {{ font-size: 12px; color: #E5DCD0; }}
  table {{
    width: 100%;
    border-collapse: separate;
    border-spacing: 0 12px;
  }}
  thead th {{
    text-align: center;
    font-size: 14px;
    font-weight: 800;
    color: #544B44;
    padding: 8px 6px;
  }}
  thead th:first-child {{ text-align: left; padding-left: 16px; }}
  tbody tr {{
    background: #FFFFFF;
    box-shadow: 0 6px 18px rgba(34, 22, 12, 0.06);
  }}
  tbody tr.row-alert {{
    background: #FFF6F4;
    outline: 2.5px solid #E54835;
  }}
  tbody td {{
    padding: 14px 10px;
    text-align: center;
    vertical-align: top;
  }}
  tbody td:first-child {{
    border-radius: 14px 0 0 14px;
    text-align: left;
    padding-left: 16px;
  }}
  tbody td:last-child {{ border-radius: 0 14px 14px 0; }}
  .col-meta {{ width: 250px; }}
  .case-title {{ font-size: 16px; font-weight: 900; margin-bottom: 6px; color: #1F1B18; }}
  .case-mode {{ font-size: 12px; color: #6E655E; margin-bottom: 10px; }}
  .case-mode code {{ background: #F1ECE3; padding: 1px 6px; border-radius: 4px; }}
  .badge {{
    display: inline-block;
    padding: 4px 11px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 800;
  }}
  .status-pass {{ background: #E3F6EE; color: #146347; }}
  .status-alert {{ background: #FFE0DA; color: #B52618; }}
  .alert-list {{
    margin: 8px 0 0;
    padding-left: 16px;
    font-size: 12px;
    color: #B52618;
    font-weight: 700;
    line-height: 1.45;
  }}
  .thumb {{
    width: 210px;
    height: 210px;
    object-fit: contain;
    border-radius: 10px;
    border: 1px solid #E5DDD2;
    background: #F4F1EC;
    display: block;
    margin: 0 auto 8px;
  }}
  .zoom-thumb {{ object-fit: cover; border: 2px solid #E85D3F; }}
  .na-box {{
    width: 210px;
    height: 210px;
    border-radius: 10px;
    border: 1.5px dashed #D3C9BC;
    background: #FAF7F2;
    color: #8A8076;
    font-size: 13px;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 0 auto;
    line-height: 1.5;
  }}
  .stat-line {{ font-size: 13px; color: #211D1A; margin-bottom: 3px; }}
  .sub-line {{ font-size: 12px; color: #6B625A; }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <h1>8 大真实需求场景分轨压测看板（Q版/动漫 52·104 ｜ 韩系/写实 104·156）</h1>
      <p>遵守像素物理边界：chibi 保持完整二头身坐姿；korean/chibi 仅裁纯白空边不腰斩；04 溢色仅统计最外 2 格轮廓圈；多人合照填充上限 85%</p>
    </div>
    <div class="kpis">
      <div class="kpi"><strong>{total_cases}</strong><span>总场景数</span></div>
      <div class="kpi"><strong>{pass_cases}</strong><span>零FAIL达标</span></div>
      <div class="kpi {'alert' if alert_cases else ''}"><strong>{alert_cases}</strong><span>FAIL场景</span></div>
      <div class="kpi"><strong>{avg_ha:.1f}h / {avg_hb:.1f}h</strong><span>均值基础/进阶工时</span></div>
    </div>
  </div>
  <table>
    <thead>
      <tr>
        <th>场景与自动告警</th>
        <th>输入原图</th>
        <th>AI 底图（如有）</th>
        <th>基础规格成品（Q版/动漫 52 · 漫改/写实 104）</th>
        <th>进阶规格成品（Q版/动漫 104 · 漫改/写实 156）</th>
        <th>104×104 色号放大 &amp; 清单</th>
      </tr>
    </thead>
    <tbody>
      {"".join(rows_html)}
    </tbody>
  </table>
</body>
</html>"""
    REPORT_HTML.write_text(html, encoding="utf-8")


def capture_report_screenshots() -> None:
    with sync_playwright() as p:
        browser = launch_browser(p)
        page = browser.new_page(viewport={"width": 1560, "height": 1150}, device_scale_factor=1)
        page.goto(REPORT_HTML.resolve().as_uri(), wait_until="load")
        page.wait_for_timeout(300)
        page.screenshot(path=str(REPORT_FULL_PNG), full_page=True)

        total_h = int(page.evaluate("() => document.documentElement.scrollHeight"))
        mid_y = total_h // 2
        page.screenshot(path=str(REPORT_PART1_PNG), clip={"x": 0, "y": 0, "width": 1560, "height": min(mid_y + 20, total_h)})
        page.evaluate(f"() => window.scrollTo(0, {max(0, mid_y - 40)})")
        page.wait_for_timeout(120)
        page.screenshot(path=str(REPORT_PART2_PNG), full_page=False)
        # 为下半段重新用 full_page clip 确保 5~8 行完整不截断
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(100)
        page.screenshot(path=str(REPORT_PART2_PNG), clip={"x": 0, "y": max(0, mid_y - 40), "width": 1560, "height": total_h - max(0, mid_y - 40)}, full_page=True)
        browser.close()
    print(f"[OK] 已生成完整与分段质检截图: {REPORT_FULL_PNG.name}, {REPORT_PART1_PNG.name}, {REPORT_PART2_PNG.name}")


def main() -> int:
    parser = argparse.ArgumentParser(description="8 大真实需求场景批量压测看板")
    parser.add_argument("--prepare-only", action="store_true", help="仅下载/准备 8 张真实测试原图供核验")
    args = parser.parse_args()
    run_benchmark(prepare_only=args.prepare_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
