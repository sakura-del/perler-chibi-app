import asyncio
import base64
import hashlib
import io
import logging
import os
import sqlite3
import time
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageFilter, ImageOps

from bg_removal import remove_background_cached

load_dotenv()
logger = logging.getLogger("perler_api")
logging.basicConfig(level=logging.INFO)

DB_PATH = os.getenv("DB_PATH", "cards.db")
REDRAW_CACHE_DIR = Path(
    os.getenv("REDRAW_CACHE_DIR", str(Path(__file__).resolve().parent / ".redraw_cache"))
)
REDRAW_CACHE_TTL_SECONDS = int(os.getenv("REDRAW_CACHE_TTL_SECONDS", str(24 * 3600)))


class ClientDisconnectedError(Exception):
    """客户端在 AI 重绘完成前主动断开连接，用于触发任务取消与自动退还卡密次数"""

STYLE_PROMPTS: dict[str, str] = {
    "chibi": (
        "Transform the subject(s) in this photo into a cute chibi 2D flat cel-shaded "
        "character illustration designed specifically for perler bead-art color quantization.\n"
        "Strict visual rules:\n"
        "1. Composition: Enlarge head/face proportions (cute big-head 2-head-tall chibi character), "
        "centered illustration directly on a pure solid #FFFFFF white background "
        "(keep >=10% pure white margin on all four sides so the character does not touch the frame).\n"
        "2. Crisp Bold Closed Linework & No Border Artifacts: Use a clean, bold, solid dark outer contour "
        "(8-12px width at 1024px) and crisp, continuous closed interior lines for eyes, mouth, ears, and clothing "
        "(5-8px width at 1024px). Strictly NO sketch dashes, NO soft pencil gray anti-aliased halos, and "
        "NO single stray whiskers, loose hairs, or floating dots extending outside the main closed silhouette "
        "(for cats/pets, tuck short whisker hints cleanly inside the cheek shape or omit detached whiskers). "
        "STRICTLY NO white sticker offset border, NO outer die-cut line, NO double outline, "
        "NO contour halo, NO drop shadow, and NO props or floor.\n"
        "3. Pure Flat Cel Coloring: STRICT hard-edge flat solid color blocks only (around 10-12 distinct solid colors, "
        "NO gradients, NO airbrushing, NO volumetric or soft ambient gray shading, NO noise). "
        "For white-furred pets, keep >75% of the body pure clean white or creamy off-white (#FFFFFF / #FFFDF0) "
        "with only <15% crisp hard-edge pale gray shadow accents tucked under ears, chin, or paws — "
        "NEVER cover white fur in muddy mid-gray or brown-gray shading. "
        "Use natural warm skin tone clearly distinct from pure white eyes or white shirts.\n"
        "4. STRICT COAT, HAIR & MARKING FIDELITY: Preserve the EXACT fur colors, stripe/spot pattern, ear shape, "
        "hairstyle, glasses, outfit color, and eye iris color of the original photo "
        "(e.g. a brown/gray tabby cat MUST stay brown/gray tabby — NEVER turn a tabby into calico or orange; "
        "a black-and-white dog MUST stay black-and-white). NEVER substitute generic cartoon colors.\n"
        "5. EYES & DARK FUR SEPARATION: Draw LARGE expressive eyes (>= 1/7 of head width) with pure solid black "
        "pupils/outlines (#0D0D0D), crisp oversized pure-white catchlight highlights (bold 20-28px solid white dots "
        "at 1024px so they never disappear after pixelation), and clearly visible iris color or white sclera. "
        "ONLY for pure jet-black fur or jet-black hair, paint the black coat/hair in neutral dark charcoal gray (#484848, NO blue tint) — "
        "visibly lighter than the pure black (#0D0D0D) pupils and eye outlines — so eyes NEVER merge into black fur. "
        "For brown, chestnut, auburn, or dark burgundy hair/fur, STRICTLY preserve rich warm brown or deep burgundy-brown hues "
        "(NEVER turn brown hair into gray and NEVER shift dark burgundy into bright neon red).\n"
        "6. DO NOT draw fake pixel grids, bead textures, or halftone dots."
    ),
    "portrait": (
        "Transform the subject(s) in this photo into a crisp Korean webtoon / manhwa style "
        "2D flat cel-shaded bust illustration designed specifically for perler bead-art color quantization.\n"
        "Strict visual rules:\n"
        "1. Tight Upper-Chest Bust Composition: Close-up head-and-shoulders bust framing where the subject(s)' heads, "
        "faces, and key hand gestures fill >=80% of the canvas area. Tightly crop out excess empty headspace above the hair "
        "and cut off excess plain lower torso/dark sweaters below the upper chest/collar. "
        "For 2-3 person group photos, frame heads closely side-by-side in a compact upper-chest cluster so every face is large and legible. "
        "Keep a clean 6-8% pure solid #FFFFFF white margin on top and sides, neatly closing the bottom shoulders/collar cleanly. "
        "Preserve natural head-to-body ratio, hand gestures, glasses, and warm expressions.\n"
        "2. Bold Clean Closed Linework & No Border Artifacts: Use a crisp, continuous, solid dark espresso outer silhouette outline "
        "(8-12px width at 1024px) and clear, continuous closed internal feature/clothing lines for eyebrows, eye frames, glasses, "
        "pupils, nose tip, smiling lips, shirt collar, and finger separations (5-8px width at 1024px). "
        "Keep sclera bright white and clearly bounded by closed lines so eyes never melt together. "
        "Strictly NO sketchy broken dashes, NO soft gray pencil halos, and NO stray loose hairs sticking outside the silhouette. "
        "STRICTLY NO white sticker offset border, NO outer die-cut line, NO double outline, "
        "NO contour halo, NO drop shadow, and NO extra background props.\n"
        "3. Clean Flat Korean Manhwa Coloring (16-22 Solid Colors): STRICT hard-edge flat solid cel-shaded color blocks only "
        "(NO gradients, NO airbrushing, NO volumetric soft shading, NO photographic noise). "
        "Give clear rosy coral-pink lips, subtle warm peach cheek blush, distinct white sclera and crisp dark pupils, "
        "clean light shirts with minimal crisp fold lines, and 2-3 hard-edge tonal layers for hair and clothing on a pure solid #FFFFFF white background. "
        "REPLACE any plaid, checkered, gingham, or striped shirt textures with a clean SOLID plain single-color shirt (e.g. solid light gray, solid cream, or solid navy) — STRICTLY ZERO plaid lines, ZERO checkerboard, and ZERO dense grid patterns on clothes.\n"
        "4. Traits: Accurately preserve hairstyle, bangs, hair color, glasses, expression, couple/group interaction, and clothing hues.\n"
        "5. DO NOT draw fake pixel grids, bead textures, or halftone dots."
    ),
}

SMALL_BOARD_KEYCHAIN_ADDENDUM = (
    "\n6. CRITICAL FOR 52x52 MICRO-GRID: Frame as a tight big-head avatar / collar-up bust where head(s) occupy "
    "65%-75% of subject height. Crop right below collar/upper shoulders — DO NOT include hands holding trays/bowls, "
    "extended selfie arms, or large plain dark lower sweaters. "
    "Enlarge eyes and pupils with clear white sclera highlights. Interior facial lines (eyebrows, eyelids, nose, lips) "
    "MUST be thin-to-medium clean shapes (3-5px at 1024px) with wide skin/white spacing (>= 28px gap at 1024px) "
    "so features NEVER fuse into a solid black mask when downsampled to 52x52. If wearing glasses, draw clean simplified "
    "frames with huge bright eye space inside and keep eyebrows clearly above the frame. Simplify flower crowns or hair "
    "accessories into 2-3 bold distinct color blocks."
)

CHIBI_52_HEAD_COMPOSITION = (
    "1. CLOSE-UP BIG-HEAD KEYCHAIN COMPOSITION (CRITICAL FOR 52x52 MICRO-GRID): Draw ONLY the oversized cute chibi "
    "head and face (with at most a tiny neck/collar hint at the very bottom — STRICTLY NO full body, NO legs, NO paws, "
    "NO sitting torso). The head MUST occupy 74%-82% of the canvas height, centered directly on a pure solid #FFFFFF "
    "white background (keep 10% pure white margin on all four sides). Make eyes extra large with crisp oversized pure-white "
    "catchlights, distinct nose, and joyful mouth so every facial feature remains unmistakable at 52x52."
)

CHIBI_52_HEAD_KEYCHAIN_ADDENDUM = (
    "\n7. CRITICAL FOR 52x52 KEYCHAIN GRID: Do NOT draw legs, paws, or a sitting body — draw a big-head chibi keychain "
    "portrait ONLY so the eyes, nose, and mouth stay huge and unmistakable at 52x52."
)

SUBJECT_ADDENDA: dict[str, str] = {
    "auto": "",
    "pet": (
        "\nPET SUBJECT PRIORITY: Pose the pet FRONT-FACING or in a gentle 3/4 front view so BOTH eyes are large, "
        "symmetrical, and clearly visible (avoid strict side profile that shrinks the eyes). "
        "Strictly preserve THIS exact pet's original coat colors, tabby/spot/blaze markings, "
        "ear shape, nose color, and iris color — NEVER turn a gray/brown tabby into an orange or calico cat, and "
        "NEVER invent markings not in the photo. ONLY for pure black fur, paint it in neutral dark charcoal gray (#484848, NO blue tint) lighter "
        "than pure black (#0D0D0D) eyes/outlines (keep brown/golden/tan fur warm and faithful), and draw oversized solid white eye catchlights and pink tongue/nose "
        "so facial features stay unmistakable at 52-104 bead grid resolution."
    ),
    "couple": (
        "\nCOUPLE / TWO-PERSON FRAMING: Frame both faces large and close together side-by-side filling >=78% of "
        "canvas width so neither person's face becomes tiny. Keep beards neatly bounded from eyes and mouth. "
        "Preserve warm brown/auburn hair in rich warm brown (NEVER desaturate brown hair into gray). "
        "If anyone wears glasses, draw simplified bold dark frames with wide bright white sclera and clear dark "
        "pupils inside so eyeglasses NEVER break into scattered dots at 104x104. "
        "REPLACE any plaid/checkered/striped shirts with clean SOLID plain single-color shirts — ZERO plaid lines or grids."
    ),
    "single": (
        "\nSINGLE PORTRAIT PRIORITY: Keep the subject centered and large with unmistakable facial features, "
        "oversized bright eye catchlights, and clean bold outlines around hands and small accessories."
    ),
}

ALLOWED_SUBJECT_TYPES = set(SUBJECT_ADDENDA.keys())

CHIBI_PROMPT = STYLE_PROMPTS["chibi"]


def get_db_path() -> str:
    """动态获取 SQLite 数据库路径，方便测试与运行时统一读取"""
    return DB_PATH or os.getenv("DB_PATH", "cards.db")


def init_db() -> None:
    """初始化卡密数据库表与 24 小时重绘结果幂等缓存表，并开启 WAL 并发模式"""
    REDRAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS redeem_cards (
                code TEXT PRIMARY KEY,
                credits_left INTEGER NOT NULL CHECK(credits_left >= 0),
                total_credits INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS redraw_cache (
                cache_key TEXT PRIMARY KEY,
                card_code TEXT NOT NULL,
                client_request_id TEXT,
                style TEXT NOT NULL,
                provider TEXT NOT NULL,
                file_path TEXT NOT NULL,
                created_ts REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_redraw_cache_req ON redraw_cache(card_code, client_request_id)"
        )
        conn.commit()


def _make_redraw_cache_key(
    card_code: str,
    style: str,
    target_size: int,
    subject_type: str,
    normalized_png: bytes,
) -> str:
    """按卡密 + 风格 + 构图尺寸分桶 + 主体类型 + 原图内容哈希计算 24 小时幂等缓存键"""
    size_bucket = "52" if target_size <= 64 else "full"
    img_hash = hashlib.sha256(normalized_png).hexdigest()
    raw = f"{card_code}|{style}|{size_bucket}|{subject_type}|{img_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_cached_redraw(cache_key: str) -> tuple[bytes, str] | None:
    """读取 24 小时内的有效重绘缓存 PNG，过期或文件缺失则返回 None"""
    now = time.time()
    cutoff = now - REDRAW_CACHE_TTL_SECONDS
    with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
        row = conn.execute(
            "SELECT file_path, provider, created_ts FROM redraw_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    if not row:
        return None
    file_path, provider_name, created_ts = Path(row[0]), str(row[1]), float(row[2])
    if created_ts < cutoff or not file_path.is_file():
        return None
    try:
        return file_path.read_bytes(), provider_name
    except OSError:
        return None


def _load_redraw_by_request_id(card_code: str, client_request_id: str) -> tuple[bytes, str, str] | None:
    """按卡密与前端请求 ID 查询 24 小时内已完成但因断网未收到的重绘结果"""
    clean_req = client_request_id.strip()
    if not clean_req:
        return None
    cutoff = time.time() - REDRAW_CACHE_TTL_SECONDS
    with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
        row = conn.execute(
            """
            SELECT file_path, provider, style, created_ts
            FROM redraw_cache
            WHERE card_code = ? AND client_request_id = ?
            ORDER BY created_ts DESC LIMIT 1
            """,
            (card_code.strip().upper(), clean_req),
        ).fetchone()
    if not row:
        return None
    file_path, provider_name, style_name, created_ts = (
        Path(row[0]),
        str(row[1]),
        str(row[2]),
        float(row[3]),
    )
    if created_ts < cutoff or not file_path.is_file():
        return None
    try:
        return file_path.read_bytes(), provider_name, style_name
    except OSError:
        return None


def _save_cached_redraw(
    cache_key: str,
    card_code: str,
    client_request_id: str,
    style: str,
    provider_name: str,
    png_bytes: bytes,
) -> None:
    """将重绘成品原子落盘并记录到 SQLite，顺手清理超 24 小时的过期缓存"""
    REDRAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target_path = REDRAW_CACHE_DIR / f"{cache_key}.png"
    tmp_path = REDRAW_CACHE_DIR / f"{cache_key}.{os.getpid()}.tmp"
    tmp_path.write_bytes(png_bytes)
    os.replace(tmp_path, target_path)

    now = time.time()
    cutoff = now - REDRAW_CACHE_TTL_SECONDS
    with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
        expired = conn.execute(
            "SELECT file_path FROM redraw_cache WHERE created_ts < ?", (cutoff,)
        ).fetchall()
        conn.execute("DELETE FROM redraw_cache WHERE created_ts < ?", (cutoff,))
        conn.execute(
            """
            INSERT OR REPLACE INTO redraw_cache
                (cache_key, card_code, client_request_id, style, provider, file_path, created_ts)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cache_key,
                card_code.strip().upper(),
                client_request_id.strip() or None,
                style,
                provider_name,
                str(target_path),
                now,
            ),
        )
        conn.commit()
    for (old_path_str,) in expired:
        try:
            old_path = Path(old_path_str)
            if old_path != target_path and old_path.is_file():
                old_path.unlink(missing_ok=True)
        except OSError:
            pass


async def _wait_for_client_disconnect(request: Request, poll_interval: float = 0.25) -> None:
    """主动轮询 ASGI receive 队列，检测客户端中途断开连接并立即唤醒"""
    while True:
        if await request.is_disconnected():
            return
        await asyncio.sleep(poll_interval)


async def _run_with_disconnect_guard(request: Request, coro):
    """在执行耗时的上游 AI 调用期间并行监听客户端断连；一旦断开立即取消任务并抛错退次"""
    if await request.is_disconnected():
        coro.close()
        raise ClientDisconnectedError("请求开始前客户端已断开连接")

    gen_task = asyncio.create_task(coro)
    watch_task = asyncio.create_task(_wait_for_client_disconnect(request))
    try:
        done, _ = await asyncio.wait(
            {gen_task, watch_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if watch_task in done and not gen_task.done():
            gen_task.cancel()
            await asyncio.gather(gen_task, return_exceptions=True)
            raise ClientDisconnectedError("客户端在 AI 生成完成前主动断开连接")
        out = await gen_task
        if await request.is_disconnected():
            raise ClientDisconnectedError("客户端在回传结果前已断开连接")
        return out
    finally:
        if not watch_task.done():
            watch_task.cancel()
            await asyncio.gather(watch_task, return_exceptions=True)


@contextmanager
def consume_one_credit(card_code: str):
    """使用 BEGIN IMMEDIATE 事务实现跨版本兼容的原子预扣费，内部抛错时自动补偿退回 1 次额度"""
    code = card_code.strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="请输入闲鱼卡密")

    db_path = get_db_path()
    conn = sqlite3.connect(db_path, timeout=10.0, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT credits_left FROM redeem_cards WHERE code = ?", (code,)
        ).fetchone()
        if row is None:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="卡密无效，请核对闲鱼自动发货信息")
        if row[0] <= 0:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise HTTPException(status_code=402, detail="该卡密的 AI 精修次数已用完")

        remaining = row[0] - 1
        conn.execute(
            "UPDATE redeem_cards SET credits_left = ? WHERE code = ?",
            (remaining, code),
        )
        conn.execute("COMMIT")
    except HTTPException:
        raise
    except Exception as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        logger.exception("扣减卡密额度时发生数据库异常: %s", exc)
        raise HTTPException(status_code=500, detail="卡密校验繁忙，请稍后重试")
    finally:
        conn.close()

    try:
        yield remaining
    except BaseException:
        # 下游 AI 生成失败或客户端中途断开取消（asyncio.CancelledError），均自动补偿退回 1 次额度
        with sqlite3.connect(db_path, timeout=10.0) as rollback_conn:
            rollback_conn.execute(
                "UPDATE redeem_cards SET credits_left = credits_left + 1 WHERE code = ?",
                (code,),
            )
            rollback_conn.commit()
        raise


def normalize_input_image(raw_bytes: bytes, max_side: int = 1024) -> bytes:
    """矫正手机照片 EXIF 旋转角度，合成白底 RGB 并限制最大边长"""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[3])
                im = bg
            else:
                im = im.convert("RGB")
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            im.save(out, format="PNG")
            return out.getvalue()
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail="无法解析上传的图片文件，请换一张 JPG/PNG 重试"
        ) from exc


def build_style_prompt(
    style: str, target_size: int = 104, subject_type: str = "auto"
) -> str:
    """根据风格、目标板子尺寸与主体类型构建提示词（chibi 52 板走大头挂件，78/104 保持完整二头身）"""
    base = STYLE_PROMPTS.get(style, CHIBI_PROMPT)
    if style == "chibi" and target_size <= 64:
        base = base.replace(
            "1. Composition: Enlarge head/face proportions (cute big-head 2-head-tall chibi character), "
            "centered illustration directly on a pure solid #FFFFFF white background "
            "(keep >=10% pure white margin on all four sides so the character does not touch the frame).",
            CHIBI_52_HEAD_COMPOSITION,
        )
    parts = [base]
    clean_subject = (subject_type or "auto").strip().lower()
    subject_note = SUBJECT_ADDENDA.get(clean_subject, "")
    if subject_note:
        parts.append(subject_note)
    if target_size <= 64:
        if style == "chibi":
            parts.append(CHIBI_52_HEAD_KEYCHAIN_ADDENDUM)
        elif style == "portrait":
            parts.append(SMALL_BOARD_KEYCHAIN_ADDENDUM)
    return "".join(parts)


class ImageEditProvider(ABC):
    """图像重绘模型抽象基类"""

    @abstractmethod
    async def to_chibi_png(
        self,
        png_bytes: bytes,
        style: str = "chibi",
        target_size: int = 104,
        subject_type: str = "auto",
    ) -> bytes:
        pass


class MockImageProvider(ImageEditProvider):
    """本地联调与自动化测试专用：不消耗外部 API，生成 1:1 纯白底平涂色块图"""

    async def to_chibi_png(
        self,
        png_bytes: bytes,
        style: str = "chibi",
        target_size: int = 104,
        subject_type: str = "auto",
    ) -> bytes:
        with Image.open(io.BytesIO(png_bytes)) as im:
            smoothed = im.filter(ImageFilter.MedianFilter(size=5))
            quantized = smoothed.quantize(
                colors=10, method=Image.Quantize.MEDIANCUT
            ).convert("RGB")
            side = max(quantized.width, quantized.height, 256)
            square = Image.new("RGB", (side, side), (255, 255, 255))
            offset_x = (side - quantized.width) // 2
            offset_y = (side - quantized.height) // 2
            square.paste(quantized, (offset_x, offset_y))
            out = io.BytesIO()
            square.save(out, format="PNG")
            return out.getvalue()


class GeminiImageProvider(ImageEditProvider):
    """基于 Google Vertex AI / Gemini 多模态图像编辑接口的 Q 版重绘实现（含 thinking_level 自动降级）"""

    _supports_thinking_low: bool = True

    def __init__(self) -> None:
        from google import genai

        self.genai = genai
        self.api_key = os.getenv("VERTEX_API_KEY") or os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise RuntimeError("未配置 VERTEX_API_KEY")
        self.use_vertex = bool(os.getenv("VERTEX_API_KEY")) or (
            os.getenv("GEMINI_USE_VERTEX", "true").lower() == "true"
        )
        self.model = (
            os.getenv("GEMINI_MODEL")
            or os.getenv("GEMINI_IMAGE_MODEL")
            or "gemini-nano-banana-2.1"
        )

    def _build_config(self, include_thinking: bool):
        from google.genai import types

        cfg_kwargs: dict = {
            "response_modalities": ["IMAGE"],
            "image_config": types.ImageConfig(
                aspect_ratio="1:1",
                image_size="1K",
            ),
        }
        if include_thinking:
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="low")
        return types.GenerateContentConfig(**cfg_kwargs)

    async def to_chibi_png(
        self,
        png_bytes: bytes,
        style: str = "chibi",
        target_size: int = 104,
        subject_type: str = "auto",
    ) -> bytes:
        from google.genai import types

        prompt = build_style_prompt(style, target_size, subject_type)
        contents = [
            types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
            prompt,
        ]
        async with self.genai.Client(
            vertexai=self.use_vertex, api_key=self.api_key
        ).aio as aclient:
            try:
                config = self._build_config(
                    include_thinking=type(self)._supports_thinking_low
                )
                resp = await aclient.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                err_str = str(exc).lower()
                is_param_err = (
                    "thinking" in err_str
                    or "invalid_argument" in err_str
                    or "400" in err_str
                    or "validationerror" in type(exc).__name__.lower()
                )
                if type(self)._supports_thinking_low and is_param_err:
                    logger.warning(
                        "thinking_level='low' 参数不受支持，自动降级重试: %s", exc
                    )
                    type(self)._supports_thinking_low = False
                    config = self._build_config(include_thinking=False)
                    resp = await aclient.models.generate_content(
                        model=self.model,
                        contents=contents,
                        config=config,
                    )
                else:
                    raise

        parts = getattr(resp, "parts", None)
        if not parts and getattr(resp, "candidates", None):
            candidate = resp.candidates[0]
            if getattr(candidate, "content", None) and getattr(
                candidate.content, "parts", None
            ):
                parts = candidate.content.parts
        if parts:
            for part in parts:
                if getattr(part, "inline_data", None) and part.inline_data.data:
                    return part.inline_data.data
        raise RuntimeError("模型未返回有效图像（可能触发了人像或版权安全过滤）")


class OpenAIImageProvider(ImageEditProvider):
    """基于 OpenAI 图像编辑接口的备用 Q 版重绘实现"""

    def __init__(self) -> None:
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])
        self.model = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
        self.quality = os.getenv("OPENAI_IMAGE_QUALITY", "low")

    async def to_chibi_png(
        self,
        png_bytes: bytes,
        style: str = "chibi",
        target_size: int = 104,
        subject_type: str = "auto",
    ) -> bytes:
        prompt = build_style_prompt(style, target_size, subject_type)
        file_obj = io.BytesIO(png_bytes)
        file_obj.name = "input.png"
        kwargs = {
            "model": self.model,
            "image": file_obj,
            "prompt": prompt,
            "size": "1024x1024",
        }
        if self.quality:
            kwargs["quality"] = self.quality
        resp = await self.client.images.edit(**kwargs)
        b64_data = resp.data[0].b64_json
        if not b64_data:
            raise RuntimeError("OpenAI 接口未返回有效图像数据")
        return base64.b64decode(b64_data)


def get_active_provider() -> tuple[str, ImageEditProvider]:
    """根据环境变量选择当前启用的图像生成 Provider"""
    name = os.getenv("IMAGE_PROVIDER", "gemini").strip().lower()
    if name == "mock":
        return name, MockImageProvider()
    if name == "openai":
        return name, OpenAIImageProvider()
    return "gemini", GeminiImageProvider()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Perler Chibi Card API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health():
    """健康检查端点"""
    return {"status": "ok", "provider": os.getenv("IMAGE_PROVIDER", "gemini")}


@app.get("/api/card/{code}")
async def check_card(code: str):
    """查询卡密剩余次数与总额度"""
    clean_code = code.strip().upper()
    with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
        row = conn.execute(
            "SELECT credits_left, total_credits FROM redeem_cards WHERE code = ?",
            (clean_code,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="卡密不存在，请检查是否多输了空格")
    return {"code": clean_code, "credits_left": row[0], "total_credits": row[1]}


@app.post("/api/remove-bg")
async def remove_bg(file: UploadFile = File(...)):
    """零卡密扣次的本地语义抠图 + 边缘去溢色接口（带 SHA-256 原子磁盘缓存）"""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="请上传有效图片文件")
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="图片体积请控制在 10MB 以内")

    # 快速校验图片是否可解码
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im.verify()
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail="无法解析上传的图片文件，请换一张 JPG/PNG 重试"
        ) from exc

    try:
        png_bytes, provider_name, cached = await asyncio.to_thread(
            remove_background_cached, raw_bytes
        )
    except Exception as exc:
        logger.exception("语义抠图失败: %s", exc)
        raise HTTPException(
            status_code=500, detail="背景抠图服务暂时繁忙，请稍后重试"
        ) from exc

    return JSONResponse(
        {
            "provider": provider_name,
            "cached": cached,
            "image_base64": "data:image/png;base64," + base64.b64encode(png_bytes).decode(),
        }
    )


@app.get("/api/redraw-job/{request_id}")
async def get_redraw_job(request_id: str, card_code: str):
    """供前端页面刷新/重进后自动找回 24 小时内已完成但因断网未收到的 AI 底图（零扣次）"""
    clean_code = card_code.strip().upper()
    with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
        card_row = conn.execute(
            "SELECT credits_left FROM redeem_cards WHERE code = ?",
            (clean_code,),
        ).fetchone()
    if not card_row:
        raise HTTPException(status_code=404, detail="卡密不存在")

    found = _load_redraw_by_request_id(clean_code, request_id)
    if not found:
        return JSONResponse({"found": False, "credits_left": card_row[0]})

    png_bytes, provider_name, style_name = found
    return JSONResponse(
        {
            "found": True,
            "cached": True,
            "style": style_name,
            "credits_left": card_row[0],
            "provider": provider_name,
            "image_base64": "data:image/png;base64," + base64.b64encode(png_bytes).decode(),
        }
    )


@app.post("/api/chibi-redraw")
async def chibi_redraw(
    request: Request,
    card_code: str = Form(...),
    style: str = Form("chibi"),
    target_size: int = Form(104),
    subject_type: str = Form("auto"),
    client_request_id: str = Form(""),
    force_redraw: bool = Form(False),
    file: UploadFile = File(...),
):
    """扣减 1 次卡密额度并调用模型重绘（支持 24h 幂等缓存复用与实时客户端断连检测自动退次）"""
    clean_code = card_code.strip().upper()
    if not clean_code:
        raise HTTPException(status_code=400, detail="请输入闲鱼卡密")
    clean_style = style.strip().lower()
    if clean_style not in STYLE_PROMPTS:
        raise HTTPException(status_code=400, detail="不支持的重绘风格，请选择 chibi 或 portrait")
    clean_subject = (subject_type or "auto").strip().lower()
    if clean_subject not in ALLOWED_SUBJECT_TYPES:
        raise HTTPException(status_code=400, detail="不支持的主体类型，请选择 auto / pet / couple / single")
    clean_target_size = max(32, min(256, int(target_size or 104)))

    raw_bytes = await file.read()
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="图片体积请控制在 10MB 以内")

    normalized_png = normalize_input_image(raw_bytes, max_side=1024)
    cache_key = _make_redraw_cache_key(
        clean_code, clean_style, clean_target_size, clean_subject, normalized_png
    )

    # 1. 非强制重抽时优先命中 24 小时服务端幂等缓存（重试零扣次、零模型成本）
    if not force_redraw:
        cached_hit = _load_cached_redraw(cache_key)
        if cached_hit is not None:
            with sqlite3.connect(get_db_path(), timeout=10.0) as conn:
                card_row = conn.execute(
                    "SELECT credits_left FROM redeem_cards WHERE code = ?", (clean_code,)
                ).fetchone()
            if card_row is not None:
                cached_png, cached_provider = cached_hit
                logger.info("命中 24h 重绘幂等缓存，免扣次直接返回: card=%s style=%s", clean_code, clean_style)
                return JSONResponse(
                    {
                        "credits_left": card_row[0],
                        "provider": cached_provider,
                        "cached": True,
                        "image_base64": "data:image/png;base64," + base64.b64encode(cached_png).decode(),
                    }
                )

    provider_name, provider = get_active_provider()

    try:
        with consume_one_credit(clean_code) as remaining_credits:
            out_png = await _run_with_disconnect_guard(
                request,
                provider.to_chibi_png(
                    normalized_png,
                    style=clean_style,
                    target_size=clean_target_size,
                    subject_type=clean_subject,
                ),
            )
    except ClientDisconnectedError:
        logger.warning(
            "客户端中途断开连接，已取消上游 AI 重绘并自动退还 1 次卡密额度: card=%s style=%s",
            clean_code,
            clean_style,
        )
        return Response(status_code=499)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("AI 重绘失败，已自动回滚卡密次数: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="AI 生成超时或照片未通过合规校验，本次未扣除卡密次数，请换一张清晰照片重试",
        ) from exc

    # 生成成功并确认客户端仍在线后落盘 24h 缓存，防止响应回传瞬间断网导致结果丢失
    try:
        _save_cached_redraw(
            cache_key=cache_key,
            card_code=clean_code,
            client_request_id=client_request_id,
            style=clean_style,
            provider_name=provider_name,
            png_bytes=out_png,
        )
    except Exception as exc:
        logger.warning("写入 24h 重绘缓存失败（不影响本次返回）: %s", exc)

    return JSONResponse(
        {
            "credits_left": remaining_credits,
            "provider": provider_name,
            "cached": False,
            "image_base64": "data:image/png;base64," + base64.b64encode(out_png).decode(),
        }
    )
