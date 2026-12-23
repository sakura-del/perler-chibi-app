import base64
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
SCREENSHOT_DIR = Path(__file__).resolve().parent / "screenshots"
TEST_PORTRAIT = FRONTEND_DIR / "docs" / "realistic-source.jpg"
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"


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


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def launch_browser(p):
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        return p.chromium.launch(headless=True, channel="chrome")


def run_e2e() -> None:
    assert TEST_PORTRAIT.exists(), f"测试人像文件不存在: {TEST_PORTRAIT}"
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = tmp_dir / "e2e_cards.db"

        api_port = find_free_port()
        web_port = find_free_port()

        env = os.environ.copy()
        env["DB_PATH"] = str(db_path)
        env["IMAGE_PROVIDER"] = "mock"
        env["BG_PROVIDER"] = "mock"
        env["VITE_API_TARGET"] = f"http://127.0.0.1:{api_port}"

        sys.path.insert(0, str(BACKEND_DIR))
        os.environ["DB_PATH"] = str(db_path)
        import app as backend_app
        import gen_cards

        backend_app.DB_PATH = str(db_path)
        cards_txt = gen_cards.generate_batch(count=1, credits=1, out_dir=str(tmp_dir))
        card_code = Path(cards_txt).read_text(encoding="utf-8").strip().splitlines()[0]
        print(f"[E2E] 生成测试卡密(1次AI额度): {card_code} | API:{api_port} WEB:{web_port}")

        backend_proc = subprocess.Popen(
            [str(VENV_PYTHON), "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(api_port)],
            cwd=str(BACKEND_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        frontend_proc = subprocess.Popen(
            f"npm.cmd run preview -- --host 127.0.0.1 --port {web_port} --strictPort",
            cwd=str(FRONTEND_DIR),
            env=env,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

        try:
            wait_http_ok(f"http://127.0.0.1:{api_port}/api/health")
            wait_http_ok(f"http://127.0.0.1:{web_port}/")
            assert backend_proc.poll() is None, "后端测试进程异常退出"
            assert frontend_proc.poll() is None, "前端测试进程异常退出"
            print("[E2E] 前后端服务已就绪")

            redraw_requests: list[str] = []
            console_errors: list[str] = []

            with sync_playwright() as p:
                browser = launch_browser(p)
                context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=2,
                )
                page = context.new_page()
                page.on(
                    "request",
                    lambda req: redraw_requests.append(req.url)
                    if "/api/chibi-redraw" in req.url
                    else None,
                )
                page.on("pageerror", lambda err: console_errors.append(str(err)))

                page.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")

                # 1. 验证默认参数：78x78 甜点尺寸(含成品厘米数) + 208x208 存在 + <=24色 + 主体胶囊 + 四大画风入口 + 五大品牌选项
                assert "active" in (page.get_by_test_id("board-size-78").get_attribute("class") or "")
                assert "约20cm" in page.get_by_test_id("board-size-78").inner_text()
                page.get_by_test_id("board-size-208").wait_for(state="visible")
                page.get_by_test_id("subject-type-bar").wait_for(state="visible")
                for sub_id in ("subject-auto", "subject-pet", "subject-couple"):
                    page.get_by_test_id(sub_id).wait_for(state="visible")
                assert "active" in (page.get_by_test_id("difficulty-24").get_attribute("class") or "")
                for sc in ("scene-realistic", "scene-anime", "scene-korean", "scene-chibi"):
                    page.get_by_test_id(sc).wait_for(state="visible")
                brand_values = page.eval_on_selector_all(
                    '[data-testid="brand-select"] option',
                    "opts => opts.map(o => o.value)",
                )
                for expected in ("MARD", "COCO", "MANMAN", "PANPAN", "MIXIAOWO"):
                    assert expected in brand_values, f"缺少品牌 {expected}: {brand_values}"

                overflow = page.evaluate(
                    "() => document.documentElement.scrollWidth > window.innerWidth"
                )
                assert not overflow, "首页在 390x844 视口存在横向溢出"

                # 1.5 验证首屏 3 个免卡密实测案例一键体验（零后端请求、不锁定色号）
                page.get_by_test_id("demo-cases-bar").wait_for(state="visible")
                page.get_by_test_id("demo-case-cat").click()
                page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                demo_stat = page.get_by_test_id("pattern-stat-badge").inner_text()
                cat_color_count = int(re.search(r"(\d+)色", demo_stat).group(1))
                assert "78×78" in demo_stat and 6 <= cat_color_count <= 14, f"橘猫案例统计异常: {demo_stat}"
                assert page.get_by_test_id("card-lock-overlay").count() == 0, "实测案例不应锁定"

                page.get_by_test_id("demo-case-realistic").click()
                page.wait_for_timeout(240)
                assert "active" in (page.get_by_test_id("board-size-156").get_attribute("class") or "")
                assert "active" in (page.get_by_test_id("difficulty-24").get_attribute("class") or "")
                assert page.get_by_test_id("toggle-dithering").get_attribute("aria-checked") == "true"
                assert page.get_by_test_id("toggle-remove-bg").get_attribute("aria-checked") == "true"

                page.get_by_test_id("demo-case-korean").click()
                page.wait_for_timeout(180)
                assert "active" in (page.get_by_test_id("difficulty-24").get_attribute("class") or "")
                page.get_by_test_id("view-realistic-btn").click()
                page.wait_for_timeout(100)
                page.get_by_test_id("view-chart-btn").click()
                page.wait_for_timeout(100)
                assert len(redraw_requests) == 0, "免卡密实测案例不应触发后端请求"
                print(f"[E2E] 3个免卡密实测案例与拟真成品图切换验证通过: {demo_stat}")

                # 刷新恢复未选图状态，继续后续测试
                page.reload(wait_until="networkidle")
                print("[E2E] 四大场景入口 + 104/208 尺寸 + 五大色卡验证通过")

                # 2. 未选图直接点击「动漫/表情包」触发文件选择框 -> 上传自己照片触发防白嫖锁定验证
                with page.expect_file_chooser() as fc_info:
                    page.get_by_test_id("scene-anime").click()
                fc_info.value.set_files(str(TEST_PORTRAIT))

                page.get_by_test_id("uploaded-photo-card").wait_for(state="visible")
                page.get_by_test_id("original-thumb").wait_for(state="visible")
                page.get_by_role("button", name="更换照片").wait_for(state="visible")
                page.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")

                # 未激活卡密上传自己照片：默认在拟真圆豆成品页，可免费验货；切到施工色号网格应显示锁定遮罩
                assert "active" in (page.get_by_test_id("view-realistic-btn").get_attribute("class") or "")
                page.get_by_test_id("view-chart-btn").click()
                page.get_by_test_id("card-lock-overlay").wait_for(state="visible")
                locked_codes = page.eval_on_selector_all(
                    '[data-testid="mini-usage-strip"] .mini-code',
                    "els => els.map(e => e.textContent.trim())",
                )
                assert all(c == "**" for c in locked_codes), f"未激活卡密不应泄露色号: {locked_codes}"

                # 未激活卡密点击导出长图应被拦截
                page.get_by_test_id("generate-long-image-btn").click()
                page.wait_for_timeout(120)
                assert page.get_by_test_id("long-image-modal").count() == 0, "未激活卡密不应导出长图"
                print("[E2E] 未激活卡密：拟真成品免费验货 + 色号遮罩防白嫖拦截验证通过")

                # 测试切换到「1:1 真人写实」自动设为 156×156、禁用 52×52 与 78×78、<=24色、开启细腻抖动及 208×208 规格
                page.get_by_test_id("scene-realistic").click()
                page.wait_for_timeout(240)
                assert "active" in (page.get_by_test_id("board-size-156").get_attribute("class") or "")
                assert page.get_by_test_id("board-size-52").is_disabled(), "写实模式应禁用 52×52 单板"
                assert page.get_by_test_id("board-size-78").is_disabled(), "写实模式应禁用 78×78 中板"
                assert "需104四拼起" in page.get_by_test_id("board-size-52").inner_text()
                assert page.get_by_test_id("toggle-remove-bg").get_attribute("aria-checked") == "true"
                assert "active" in (page.get_by_test_id("difficulty-24").get_attribute("class") or "")
                assert page.get_by_test_id("toggle-dithering").get_attribute("aria-checked") == "true"
                page.get_by_test_id("board-size-208").click()
                page.wait_for_timeout(280)
                stat_208 = page.get_by_test_id("pattern-stat-badge").inner_text()
                assert "208" in stat_208, f"208×208 切换未生效: {stat_208}"
                # 切回 104×104 与动漫模式，确认 52×52 与 78×78 恢复可用
                page.get_by_test_id("board-size-104").click()
                page.get_by_test_id("scene-anime").click()
                page.wait_for_timeout(180)
                assert not page.get_by_test_id("board-size-52").is_disabled(), "动漫模式应开放 52×52 单板"
                assert not page.get_by_test_id("board-size-78").is_disabled(), "动漫模式应开放 78×78 甜点尺寸"

                stat_text = page.get_by_test_id("pattern-stat-badge").inner_text()
                assert "104×" in stat_text, f"默认应按 104 长边出图，实际: {stat_text}"

                # 3. 激活卡密：立即解锁色号网格、释放真实色号与无限本地导出
                page.get_by_label("输入闲鱼卡密").fill(card_code)
                page.get_by_role("button", name="激活", exact=True).click()
                page.get_by_test_id("card-bound-bar").wait_for(state="visible")
                assert "1" in page.get_by_test_id("credits-left").inner_text()
                page.get_by_test_id("view-chart-btn").click()
                page.wait_for_timeout(120)
                assert page.get_by_test_id("card-lock-overlay").count() == 0, "激活卡密后锁定遮罩应立即消失"

                # 验证默认 MARD 基础实色 221 色模式：绝不包含 P/Q/R/T/Y/ZG 特殊补充色号
                mard_codes = page.eval_on_selector_all(
                    '[data-testid="mini-usage-strip"] .mini-code',
                    "els => els.map(e => e.textContent.trim())",
                )
                assert len(mard_codes) > 0 and all(c != "**" for c in mard_codes)
                for mc in mard_codes:
                    assert not re.match(r"^(P|Q|R|T|Y|ZG)\d+", mc, re.I), f"默认基础实色不应含特殊豆色号: {mc}"

                # 验证自动镂空背景开关默认开启，关闭后豆子颗数明显增加
                beads_with_cutout = int(re.search(r"(\d+)颗", stat_text).group(1))
                bg_toggle = page.get_by_test_id("toggle-remove-bg")
                assert bg_toggle.get_attribute("aria-checked") == "true"
                bg_toggle.click()
                page.wait_for_timeout(150)
                stat_keep = page.get_by_test_id("pattern-stat-badge").inner_text()
                beads_without_cutout = int(re.search(r"(\d+)颗", stat_keep).group(1))
                assert beads_without_cutout > beads_with_cutout, (
                    f"镂空背景应减少豆子颗数: 镂空={beads_with_cutout}, 保留背景={beads_without_cutout}"
                )
                bg_toggle.click()
                page.wait_for_timeout(150)

                page.screenshot(path=str(SCREENSHOT_DIR / "01_home_default_104.png"), full_page=True)
                print(f"[E2E] 激活解锁 + 自动镂空省豆({beads_with_cutout} vs {beads_without_cutout})验证通过: {mard_codes[:6]}")

                # 4. 验证 400% 放大查看 104x104 单格色号文字不糊、不溢出卡片
                page.get_by_test_id("zoom-preset-400").click()
                page.wait_for_timeout(200)
                canvas_dims = page.evaluate(
                    """() => {
                        const c = document.querySelector('[data-testid="pattern-preview-canvas"]');
                        const vp = document.querySelector('[data-testid="canvas-viewport"]');
                        vp.scrollLeft = Math.max(0, (vp.scrollWidth - vp.clientWidth) / 2);
                        vp.scrollTop = Math.max(0, (vp.scrollHeight - vp.clientHeight) * 0.42);
                        return {
                            intrinsicW: c.width,
                            intrinsicH: c.height,
                            docOverflow: document.documentElement.scrollWidth > window.innerWidth,
                            vpScrollW: vp.scrollWidth,
                            vpClientW: vp.clientWidth,
                        };
                    }"""
                )
                assert canvas_dims["intrinsicW"] >= 2000, f"104x104 画布分辨率偏低: {canvas_dims}"
                assert not canvas_dims["docOverflow"], "放大 400% 后页面发生横向溢出"
                assert canvas_dims["vpScrollW"] > canvas_dims["vpClientW"], "400% 缩放后应可在预览框内平移"
                page.get_by_test_id("canvas-viewport").scroll_into_view_if_needed()
                page.screenshot(path=str(SCREENSHOT_DIR / "02_zoom_400_codes.png"))
                page.get_by_test_id("zoom-preset-100").click()
                print(f"[E2E] 104x104 400% 放大查色号与防溢出验证通过: {canvas_dims}")

                # 5. 切换国内五大品牌验证实时色号变化与 MARD 全量切换，全程零后端请求
                page.get_by_test_id("mard-all-btn").click()
                page.wait_for_timeout(100)
                page.get_by_test_id("mard-basic-btn").click()
                page.wait_for_timeout(100)
                for brand_id in ("COCO", "MANMAN", "PANPAN", "MIXIAOWO", "MARD"):
                    page.get_by_test_id("brand-select").select_option(brand_id)
                    page.wait_for_timeout(120)
                    codes = page.eval_on_selector_all(
                        '[data-testid="mini-usage-strip"] .mini-code',
                        "els => els.map(e => e.textContent.trim())",
                    )
                    assert len(codes) > 0, f"{brand_id} 未生成色号统计"
                    if brand_id in ("PANPAN", "MIXIAOWO"):
                        assert any(re.fullmatch(r"\d+", c) for c in codes), f"{brand_id} 应含纯数字色号: {codes}"
                assert len(redraw_requests) == 0, f"切品牌不应调用后端重绘: {redraw_requests}"
                print("[E2E] 国内五大品牌色卡本地切换零扣次验证通过")

                # 5.5 Phase C 验证 1：点击色号一键整色替换（合并减色 + 搜索 + 恢复原色）
                stat_before = page.evaluate("() => window.__PERLER_BENCH_STATS__")
                colors_before = stat_before["colorsUsed"]
                beads_before = stat_before["totalBeads"]
                assert colors_before >= 3, f"整色替换前色数不足: {colors_before}"

                first_chip = page.locator('[data-testid^="usage-chip-"]').first
                first_chip.click()
                replace_modal = page.get_by_test_id("color-replace-modal")
                replace_modal.wait_for(state="visible")
                page.screenshot(path=str(SCREENSHOT_DIR / "06_color_replace_modal.png"))

                # 测试色号搜索过滤
                search_input = page.get_by_test_id("replace-color-search")
                search_input.fill("H7")
                page.wait_for_timeout(80)
                assert page.locator('[data-testid^="replace-palette-"]').count() >= 1
                search_input.fill("")
                page.wait_for_timeout(80)

                # 点击当前图纸已有相近色第一项进行合并减色
                page.locator('[data-testid^="replace-inpattern-"]').first.click()
                page.wait_for_timeout(150)
                assert replace_modal.count() == 0, "点击替换后弹窗应自动关闭"
                stat_after = page.evaluate("() => window.__PERLER_BENCH_STATS__")
                assert stat_after["colorsUsed"] == colors_before - 1, (
                    f"合并减色后应减少1色: {colors_before} -> {stat_after['colorsUsed']}"
                )
                assert stat_after["totalBeads"] == beads_before, (
                    f"整色替换不应改变总豆数: {beads_before} -> {stat_after['totalBeads']}"
                )
                assert page.get_by_test_id("reset-color-overrides-btn").is_visible()

                # 点击恢复原色
                page.get_by_test_id("reset-color-overrides-btn").click()
                page.wait_for_timeout(150)
                stat_restored = page.evaluate("() => window.__PERLER_BENCH_STATS__")
                assert stat_restored["colorsUsed"] == colors_before
                assert stat_restored["totalBeads"] == beads_before
                assert len(redraw_requests) == 0
                print(
                    f"[E2E] 一键整色替换与恢复原色验证通过: {colors_before}色 -> {stat_after['colorsUsed']}色 -> {stat_restored['colorsUsed']}色 (总豆数恒定 {beads_before})"
                )

                # 5.6 Phase C 验证 2：A4 1:1 分页打印 PDF 导出、翻页预览、2.6/5.0mm 切换与 PDF 1.4 字节结构校验
                page.get_by_test_id("open-pdf-export-btn").click()
                pdf_modal = page.get_by_test_id("pdf-export-modal")
                pdf_modal.wait_for(state="visible")
                page.get_by_test_id("pdf-page-img").wait_for(state="visible", timeout=15000)
                page.wait_for_timeout(200)

                meta_26 = page.get_by_test_id("pdf-plan-meta").inner_text()
                assert "1页总览清单" in meta_26 and "分板" in meta_26, f"PDF 分页文案异常: {meta_26}"
                page.screenshot(path=str(SCREENSHOT_DIR / "07_pdf_modal_mobile.png"))

                # 保存第 1 页总览与第 2 页分板原图供肉眼核验
                p1_src = page.get_by_test_id("pdf-page-img").get_attribute("src") or ""
                (SCREENSHOT_DIR / "08_pdf_page1_cover.jpg").write_bytes(
                    base64.b64decode(p1_src.split(",", 1)[1])
                )
                page.get_by_test_id("pdf-next-page").click()
                page.wait_for_timeout(150)
                p2_title = page.get_by_test_id("pdf-page-indicator").inner_text()
                assert "第 2/" in p2_title and "分板" in p2_title, f"翻页标题异常: {p2_title}"
                p2_src = page.get_by_test_id("pdf-page-img").get_attribute("src") or ""
                assert p2_src != p1_src, "翻页后图片应切换为第 2 页分板"
                (SCREENSHOT_DIR / "09_pdf_page2_tile.jpg").write_bytes(
                    base64.b64decode(p2_src.split(",", 1)[1])
                )

                # 切换 5.0mm 大豆验证分页重算，再切回 2.6mm 并真实触发下载校验二进制 PDF
                page.get_by_test_id("pdf-pitch-5").click()
                page.wait_for_timeout(500)
                page.get_by_test_id("pdf-page-img").wait_for(state="visible", timeout=15000)
                meta_50 = page.get_by_test_id("pdf-plan-meta").inner_text()
                assert meta_50 != meta_26, f"切换 5.0mm 后物理尺寸与页数应更新: {meta_26} vs {meta_50}"

                page.get_by_test_id("pdf-pitch-2.6").click()
                page.wait_for_timeout(500)
                page.get_by_test_id("pdf-page-img").wait_for(state="visible", timeout=15000)

                with page.expect_download() as dl_info:
                    page.get_by_test_id("download-pdf-btn").click()
                download = dl_info.value
                assert download.suggested_filename.endswith(".pdf"), f"下载文件名异常: {download.suggested_filename}"
                pdf_tmp_path = SCREENSHOT_DIR / "exported_test_a4.pdf"
                download.save_as(str(pdf_tmp_path))
                pdf_bytes = pdf_tmp_path.read_bytes()
                assert pdf_bytes.startswith(b"%PDF-1.4"), "PDF 文件头不合规"
                assert b"%%EOF" in pdf_bytes[-32:], "PDF 文件尾缺失 %%EOF"
                assert b"/MediaBox [0 0 595.28 841.89]" in pdf_bytes, "PDF A4 物理尺寸 MediaBox 不准确"
                assert b"/Filter /DCTDecode" in pdf_bytes, "PDF 缺失高清图像流"
                assert b"xref\n" in pdf_bytes, "PDF 缺失交叉引用表 xref"
                page_count_match = re.search(rb"/Count (\d+)", pdf_bytes)
                assert page_count_match and int(page_count_match.group(1)) >= 2, "PDF 页数异常"
                print(
                    f"[E2E] A4 1:1 分页打印 PDF 验证通过: {download.suggested_filename} "
                    f"({int(page_count_match.group(1))}页, {len(pdf_bytes)//1024}KB)"
                )
                page.get_by_test_id("close-pdf-modal-btn").click()
                page.wait_for_timeout(120)

                # 6. 点击「AI 韩系漫改」注入 800ms 延迟测试 AI Loading 态，将卡密 AI 额度消耗至 0
                def delay_redraw(route):
                    time.sleep(0.8)
                    route.continue_()

                page.route("**/api/chibi-redraw", delay_redraw)
                korean_btn = page.get_by_test_id("scene-korean")
                korean_btn.click()

                page.wait_for_function(
                    "() => document.querySelector('[data-testid=\"scene-korean\"]')?.disabled === true"
                )
                assert "预计需 10~25 秒" in korean_btn.inner_text()
                page.screenshot(path=str(SCREENSHOT_DIR / "03_ai_loading_state.png"))
                page.unroute("**/api/chibi-redraw")

                page.wait_for_function(
                    "() => document.querySelector('[data-testid=\"credits-left\"]')?.textContent?.includes('0')",
                    timeout=20000,
                )
                assert len(redraw_requests) == 1
                print("[E2E] AI 韩系漫改 Loading 禁用态与扣费(归0)渲染验证通过")

                # 7. 验证 AI 额度已为 0 时，依然可自由切回「1:1 真人写实」并永久无限导出长图
                page.get_by_test_id("scene-realistic").click()
                page.wait_for_timeout(180)
                assert page.get_by_test_id("card-lock-overlay").count() == 0, "额度为0仍保留已激活身份"
                page.get_by_test_id("generate-long-image-btn").click()
                modal = page.get_by_test_id("long-image-modal")
                modal.wait_for(state="visible")
                assert "长按下方图片" in modal.inner_text()
                page.wait_for_timeout(300)

                long_info = page.evaluate(
                    """() => {
                        const img = document.querySelector('[data-testid="long-image-result"]');
                        return img ? { w: img.naturalWidth, h: img.naturalHeight, complete: img.complete, src: img.src } : null;
                    }"""
                )
                assert long_info and long_info["complete"]
                assert long_info["w"] >= 1200, f"长图宽度应 >= 1200，实际 {long_info['w']}"
                assert long_info["h"] > long_info["w"], f"长图高度应大于宽度，实际 {long_info}"
                assert max(long_info["w"], long_info["h"]) <= 4096, f"长图最大边不应超过4096: {long_info}"

                page.screenshot(path=str(SCREENSHOT_DIR / "04_long_image_modal.png"))
                b64_png = long_info["src"].split(",", 1)[1]
                (SCREENSHOT_DIR / "05_exported_long_image.png").write_bytes(base64.b64decode(b64_png))
                print(f"[E2E] 额度归0后1:1写实长图导出验证通过: {long_info['w']}x{long_info['h']}")

                # 8. 新开空白页验证：未选图直接点击「AI 萌系 Q版」也会先触发文件选择框
                page2 = context.new_page()
                page2.goto(f"http://127.0.0.1:{web_port}/", wait_until="networkidle")
                with page2.expect_file_chooser() as fc_ai:
                    page2.get_by_test_id("scene-chibi").click()
                fc_ai.value.set_files(str(TEST_PORTRAIT))
                page2.get_by_test_id("pattern-preview-canvas").wait_for(state="visible")
                print("[E2E] 未选图点击 AI Q版自动触发选图联动验证通过")

                assert not console_errors, f"页面存在 JS 运行时错误: {console_errors}"
                browser.close()
        finally:
            for proc in (backend_proc, frontend_proc):
                if proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    else:
                        proc.terminate()
                        proc.wait(timeout=5)


if __name__ == "__main__":
    run_e2e()
    print("[OK] 全部移动端视觉与全链路 E2E 验收通过！")
