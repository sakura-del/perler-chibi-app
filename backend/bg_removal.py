import hashlib
import io
import logging
import os
import threading
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger("perler_api.bg")

BACKEND_DIR = Path(__file__).resolve().parent
BG_MODEL_DIR = BACKEND_DIR / ".bg_models"
BG_CACHE_DIR = BACKEND_DIR / ".bg_cache"
DEFAULT_MODEL_FILENAME = "isnet-general-use.onnx"
DEFAULT_MODEL_URL = (
    "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
)

_session_lock = threading.Lock()
_ort_session = None
_ort_input_name: str | None = None
_ort_model_path: str | None = None


def get_bg_provider() -> str:
    """读取当前语义抠图 Provider：onnx（默认）或 mock（单元测试/CI）"""
    return os.getenv("BG_PROVIDER", "onnx").strip().lower()


def try_extract_native_rgba(raw_bytes: bytes, max_side: int = 1024) -> np.ndarray | None:
    """若原图自带有效透明通道（如二次元 RGBA 立绘/头像），保留原轮廓并二值化 Alpha 后直通返回，避免拍白送入 ONNX 误抠碎"""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = ImageOps.exif_transpose(im)
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        if not has_alpha:
            return None
        rgba = im.convert("RGBA")
        rgba.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        arr = np.asarray(rgba, dtype=np.uint8).copy()
        transparent_ratio = float(np.mean(arr[:, :, 3] < 240))
        opaque_ratio = float(np.mean(arr[:, :, 3] >= 128))
        if transparent_ratio >= 0.03 and opaque_ratio >= 0.15:
            binary_alpha = np.where(arr[:, :, 3] >= 128, 255, 0).astype(np.uint8)
            arr[binary_alpha == 0, :3] = 0
            arr[:, :, 3] = binary_alpha
            return arr
    return None


def load_exif_rgb_array(raw_bytes: bytes, max_side: int = 1024) -> np.ndarray:
    """EXIF 方向矫正并保留原始色彩，限制最大边长后返回 uint8 RGB 数组"""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        return np.asarray(im, dtype=np.uint8)


def _resolve_model_path() -> Path:
    """按环境变量 -> backend/.bg_models -> ~/.u2net 顺序定位 ONNX 模型文件"""
    env_path = os.getenv("BG_MODEL_PATH", "").strip()
    if env_path:
        return Path(env_path)
    local_path = BG_MODEL_DIR / DEFAULT_MODEL_FILENAME
    if local_path.exists() and local_path.stat().st_size > 1_000_000:
        return local_path
    home_cache = Path.home() / ".u2net" / DEFAULT_MODEL_FILENAME
    if home_cache.exists() and home_cache.stat().st_size > 1_000_000:
        return home_cache
    return local_path


def _ensure_model_downloaded(model_path: Path) -> Path:
    """若本地不存在 ONNX 权重，自动使用 httpx（继承 HTTPS_PROXY）流式下载并原子落盘"""
    if model_path.exists() and model_path.stat().st_size > 1_000_000:
        return model_path

    model_url = os.getenv("BG_MODEL_URL", DEFAULT_MODEL_URL).strip() or DEFAULT_MODEL_URL
    model_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = model_path.with_name(f"{model_path.name}.tmp_{os.getpid()}_{threading.get_ident()}")
    logger.info("正在下载轻量语义抠图模型 %s -> %s", model_url, model_path)
    try:
        with httpx.Client(follow_redirects=True, timeout=180.0, trust_env=True) as client:
            with client.stream("GET", model_url) as resp:
                resp.raise_for_status()
                with open(tmp_path, "wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
        if tmp_path.stat().st_size < 1_000_000:
            raise RuntimeError("下载的 ONNX 模型文件体积异常过小")
        os.replace(tmp_path, model_path)
        logger.info("模型下载完成: %s (%.1f MB)", model_path.name, model_path.stat().st_size / (1024 * 1024))
        return model_path
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _get_ort_session():
    """获取线程安全的全局单例 onnxruntime.InferenceSession"""
    global _ort_session, _ort_input_name, _ort_model_path
    target_path = _resolve_model_path()
    with _session_lock:
        if _ort_session is not None and _ort_model_path == str(target_path):
            return _ort_session, _ort_input_name

        import onnxruntime as ort

        resolved = _ensure_model_downloaded(target_path)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        session = ort.InferenceSession(
            str(resolved),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        _ort_session = session
        _ort_input_name = session.get_inputs()[0].name
        _ort_model_path = str(resolved)
        logger.info("已加载 ONNX 抠图会话: %s (input=%s)", resolved.name, _ort_input_name)
        return _ort_session, _ort_input_name


def _predict_alpha_onnx(rgb: np.ndarray) -> np.ndarray:
    """使用 ISNet-general-use ONNX 模型推理 1024×1024 软掩码并缩放回原尺寸"""
    h, w = rgb.shape[:2]
    session, input_name = _get_ort_session()

    resized = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_LINEAR)
    inp = resized.astype(np.float32) / 255.0
    # ISNet 标准化：(x - 0.5) / 1.0
    inp = (inp - 0.5) / 1.0
    inp = np.transpose(inp, (2, 0, 1))[np.newaxis, ...]

    outputs = session.run(None, {input_name: inp})
    pred = np.squeeze(outputs[0][:, 0, :, :])
    p_min = float(pred.min())
    p_max = float(pred.max())
    if p_max - p_min > 1e-6:
        pred = (pred - p_min) / (p_max - p_min)
    else:
        pred = np.zeros_like(pred, dtype=np.float32)

    alpha = cv2.resize(pred.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip(alpha, 0.0, 1.0)


def _predict_alpha_mock(rgb: np.ndarray) -> np.ndarray:
    """单元测试与离线 CI 专用的确定性四角背景距离 Alpha 估计器"""
    h, w = rgb.shape[:2]
    corners = np.array(
        [rgb[0, 0], rgb[0, w - 1], rgb[h - 1, 0], rgb[h - 1, w - 1]],
        dtype=np.float32,
    )
    rgb_f = rgb.astype(np.float32)
    dists = np.min(
        np.linalg.norm(rgb_f[:, :, None, :] - corners[None, None, :, :], axis=3),
        axis=2,
    )
    # 距离 <= 18 判为背景(0.0)，>= 55 判为前景核(1.0)，中间区间保留过渡态供去溢色流程验证
    alpha = np.clip((dists - 18.0) / (55.0 - 18.0), 0.0, 1.0)
    return alpha.astype(np.float32)


def _is_cyan_green_halo(rgb: np.ndarray) -> np.ndarray:
    """识别容易由影棚绿/青幕反射产生的异常青绿光晕像素"""
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    return (g > r + 10) & (g > b)


def defringe_and_harden_rgba(rgb: np.ndarray, alpha_float: np.ndarray) -> np.ndarray:
    """游离底角暗角剔除 + 前景核最近邻外推去溢色 + 青绿发丝反光压制 + 硬边二值 Alpha"""
    h, w = rgb.shape[:2]
    hard_fg = (alpha_float >= 0.38).astype(np.uint8)

    # 1. 8-连通组件过滤：保留最大主块，以及面积 >= 主块*2.5% 且不紧贴画布底角的有效块
    num_labels, comp_labels, stats, _ = cv2.connectedComponentsWithStats(
        hard_fg, connectivity=8
    )
    kept_fg = np.zeros((h, w), dtype=np.uint8)
    if num_labels > 1:
        areas = stats[1:, cv2.CC_STAT_AREA]
        main_label = int(np.argmax(areas)) + 1
        main_area = int(stats[main_label, cv2.CC_STAT_AREA])
        min_keep_area = max(1, int(main_area * 0.025))

        for lbl in range(1, num_labels):
            x = int(stats[lbl, cv2.CC_STAT_LEFT])
            y = int(stats[lbl, cv2.CC_STAT_TOP])
            bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
            bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
            area = int(stats[lbl, cv2.CC_STAT_AREA])

            if lbl == main_label:
                kept_fg[comp_labels == lbl] = 1
                continue

            touches_bottom_corner = (y + bh >= h) and (x == 0 or x + bw >= w)
            if area >= min_keep_area and not touches_bottom_corner:
                kept_fg[comp_labels == lbl] = 1
    else:
        kept_fg = hard_fg

    if not np.any(kept_fg):
        return np.zeros((h, w, 4), dtype=np.uint8)

    # 2. 构建不受背景溢色污染的 inner_core（alpha >= 0.90 且腐蚀 5 次）
    kernel_3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    core_cand = ((alpha_float >= 0.90) & (kept_fg == 1)).astype(np.uint8)
    if int(core_cand.sum()) < 20:
        core_cand = kept_fg.copy()

    # 排除明显的青绿高明度溢色点进入供体核，防止核本身向发丝外推绿边
    r_i = rgb[:, :, 0].astype(np.int16)
    g_i = rgb[:, :, 1].astype(np.int16)
    b_i = rgb[:, :, 2].astype(np.int16)
    lum_i = 0.299 * r_i + 0.587 * g_i + 0.114 * b_i
    core_cyan = (g_i > r_i + 12) & (g_i > b_i + 8) & (lum_i > 120)
    core_clean_cand = core_cand.copy()
    core_clean_cand[core_cyan] = 0
    if int(core_clean_cand.sum()) >= 50:
        core_cand = core_clean_cand

    inner_core = core_cand
    for iters in (5, 3, 2, 1):
        eroded = cv2.erode(core_cand, kernel_3, iterations=iters)
        if int(eroded.sum()) >= 20:
            inner_core = eroded
            break

    # 3. 最近邻距离变换映射：将外围 (kept_fg & ~inner_core) 壳层 RGB 替换为最近干净前景核像素
    out_rgb = rgb.copy()
    dist_src = (inner_core == 0).astype(np.uint8)
    _, labels = cv2.distanceTransformWithLabels(
        dist_src, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    ys, xs = np.nonzero(inner_core)
    if len(ys) > 0:
        core_labels = labels[ys, xs]
        lut_rgb = np.zeros((int(labels.max()) + 1, 3), dtype=np.uint8)
        lut_rgb[core_labels] = rgb[ys, xs]
        nearest_core_rgb = lut_rgb[labels]

        shell_mask = (kept_fg == 1) & (inner_core == 0)
        out_rgb[shell_mask] = nearest_core_rgb[shell_mask]

        # 4. 额外青绿/黄绿反光压制：检查最外 10px 轮廓（匹配绿墙漫反射 p90=10px）邻接深色发丝时是否仍有异常青绿/橄榄反光
        outer_10px = (kept_fg == 1) & (cv2.erode(kept_fg, kernel_3, iterations=10) == 0)
        r_o = out_rgb[:, :, 0].astype(np.int16)
        g_o = out_rgb[:, :, 1].astype(np.int16)
        b_o = out_rgb[:, :, 2].astype(np.int16)
        lum_o = 0.299 * r_o + 0.587 * g_o + 0.114 * b_o
        hair_green_spill = (
            _is_cyan_green_halo(out_rgb)
            | ((g_o > r_o + 3) & (g_o > b_o + 4) & (lum_o < 165))
            | ((g_o >= r_o - 2) & (g_o > b_o + 14) & (lum_o < 155))
        )
        # 为深色发丝准备更干净的深色核供体（规避发梢偶发绿反光）
        dark_core = (inner_core == 1) & (lum_i < 115) & (~_is_cyan_green_halo(rgb))
        if np.any(dark_core):
            _, dark_labels = cv2.distanceTransformWithLabels(
                (dark_core == 0).astype(np.uint8),
                cv2.DIST_L2,
                5,
                labelType=cv2.DIST_LABEL_PIXEL,
            )
            dys, dxs = np.nonzero(dark_core)
            dark_lut = np.zeros((int(dark_labels.max()) + 1, 3), dtype=np.uint8)
            dark_lut[dark_labels[dys, dxs]] = rgb[dys, dxs]
            nearest_dark_rgb = dark_lut[dark_labels]
            nearest_gray = (
                0.299 * nearest_core_rgb[:, :, 0].astype(np.float32)
                + 0.587 * nearest_core_rgb[:, :, 1].astype(np.float32)
                + 0.114 * nearest_core_rgb[:, :, 2].astype(np.float32)
            )
            halo_fix = outer_10px & hair_green_spill & (nearest_gray < 105.0)
            out_rgb[halo_fix] = nearest_dark_rgb[halo_fix]
        else:
            # 无深色核时退回用最近核心色压制异常青绿
            halo_fix = outer_10px & _is_cyan_green_halo(out_rgb)
            out_rgb[halo_fix] = nearest_core_rgb[halo_fix]

    # 5. 硬边开运算清理单像素毛刺，Alpha 严格二值化为 {0, 255}
    clean_mask = cv2.morphologyEx(kept_fg * 255, cv2.MORPH_OPEN, kernel_3)
    binary_alpha = np.where(clean_mask >= 128, 255, 0).astype(np.uint8)
    out_rgb[binary_alpha == 0] = 0

    rgba = np.dstack([out_rgb, binary_alpha])
    return rgba


def remove_background_cached(raw_bytes: bytes) -> tuple[bytes, str, bool]:
    """带 SHA-256 原子磁盘缓存的免费语义抠图入口，返回 (png_bytes, provider, cache_hit)"""
    provider = get_bg_provider()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    BG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = BG_CACHE_DIR / f"{digest}_{provider}.png"

    if cache_path.exists() and cache_path.stat().st_size > 128:
        return cache_path.read_bytes(), provider, True

    native_rgba = try_extract_native_rgba(raw_bytes, max_side=1024)
    if native_rgba is not None:
        rgba = native_rgba
    else:
        rgb = load_exif_rgb_array(raw_bytes, max_side=1024)
        if provider == "mock":
            alpha_float = _predict_alpha_mock(rgb)
        else:
            alpha_float = _predict_alpha_onnx(rgb)
        rgba = defringe_and_harden_rgba(rgb, alpha_float)
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG")
    png_bytes = buf.getvalue()

    tmp_path = cache_path.with_name(f"{cache_path.name}.tmp_{os.getpid()}_{threading.get_ident()}")
    try:
        tmp_path.write_bytes(png_bytes)
        os.replace(tmp_path, cache_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return png_bytes, provider, False
