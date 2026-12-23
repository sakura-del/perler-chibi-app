import asyncio
import base64
import io
import logging
import os
import sqlite3
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager, contextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from PIL import Image, ImageFilter, ImageOps

from bg_removal import remove_background_cached

load_dotenv()
logger = logging.getLogger("perler_api")
logging.basicConfig(level=logging.INFO)

DB_PATH = os.getenv("DB_PATH", "cards.db")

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
        "For black/dark-furred pets or jet-black hair, paint the dark fur/hair in neutral dark charcoal gray (#484848, strictly neutral gray with NO blue tint) — "
        "visibly lighter than the pure black (#0D0D0D) pupils and eye outlines — so eyes NEVER merge into dark fur.\n"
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
        "Simplify any fine plaid, gingham, stripes, or busy small fabric textures into solid color blocks or wide simple bold stripes (>= 60px wide at 1024px) — STRICTLY NO tiny checkerboard or dense grid patterns on clothes.\n"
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
        "\nPET SUBJECT PRIORITY: Strictly preserve THIS exact pet's original coat colors, tabby/spot/blaze markings, "
        "ear shape, nose color, and iris color — NEVER turn a gray/brown tabby into an orange or calico cat, and "
        "NEVER invent markings not in the photo. Paint dark/black fur in neutral dark charcoal gray (#484848, NO blue tint) lighter "
        "than pure black (#0D0D0D) eyes/outlines, and draw oversized solid white eye catchlights and pink tongue/nose "
        "so facial features stay unmistakable at 52-104 bead grid resolution."
    ),
    "couple": (
        "\nCOUPLE / TWO-PERSON FRAMING: Frame both faces large and close together side-by-side filling >=78% of "
        "canvas width so neither person's face becomes tiny. Keep beards neatly bounded from eyes and mouth. "
        "If anyone wears glasses, draw simplified bold dark frames with wide bright white sclera and clear dark "
        "pupils inside so eyeglasses NEVER break into scattered dots at 104x104. "
        "Simplify any fine plaid/striped shirts into clean solid colors or very large bold blocks (NO tiny dense checkerboard)."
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
    """初始化卡密数据库表并开启 WAL 并发模式"""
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
        conn.commit()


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


@app.post("/api/chibi-redraw")
async def chibi_redraw(
    card_code: str = Form(...),
    style: str = Form("chibi"),
    target_size: int = Form(104),
    subject_type: str = Form("auto"),
    file: UploadFile = File(...),
):
    """扣减 1 次卡密额度并调用模型重绘为纯白底平涂图（chibi/portrait），失败或断连取消时自动回滚额度"""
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
    provider_name, provider = get_active_provider()

    try:
        with consume_one_credit(card_code) as remaining_credits:
            out_png = await provider.to_chibi_png(
                normalized_png,
                style=clean_style,
                target_size=clean_target_size,
                subject_type=clean_subject,
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("AI 重绘失败，已自动回滚卡密次数: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="AI 生成超时或照片未通过合规校验，本次未扣除卡密次数，请换一张清晰照片重试",
        ) from exc

    return JSONResponse(
        {
            "credits_left": remaining_credits,
            "provider": provider_name,
            "image_base64": "data:image/png;base64," + base64.b64encode(out_png).decode(),
        }
    )
