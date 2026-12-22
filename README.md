# AI 全画风拼豆图纸自助生成系统（闲鱼卡密版）

面向移动端 WebView（闲鱼 / 微信内置浏览器及手机浏览器）的自助式拼豆图纸定制工坊：买家免注册输入卡密即可激活额度，支持本地无限次转图、AI 重绘底图缓存、`IndexedDB` 零扣次微调，以及一键导出“图纸 + 采购清单”二合一高清竖版 PNG 长图。

## 核心功能

- **四大画风入口**
  - `1:1 真人写实像素画`：全局线性 RGB 白平衡、保边双边滤波、色相跳变惩罚受控抖动、竖版自动胸像裁切与背景抠除（激活卡密后无限次本地导出）。
  - `1:1 动漫/表情包直转`：锐利平涂采样、形态学闭运算防漏底、H1 连体包边/桥接兜底（激活卡密后无限次本地导出）。
  - `AI 1:1 韩系原比例漫改`：锁定头身比与互动手势，输出紧凑头肩粗实线平涂底图（扣 1 次 AI 额度）。
  - `AI 萌系 Q版大头挂件`：二头身纯白底无模切边平涂底图，支持自动镂空省豆（扣 1 次 AI 额度）。
- **核心算法与工艺保障**
  - 全格高召回深色实线保线采样 + `8`-连通 L 型拐角细化 + 边缘 Lab 共线抗锯齿吸附 + 孤立麻点清理。
  - 物理可熨烫单一连通保障（内部孔洞回填 + 断开主体/文字 H1 白底桥接 + 脆弱对角单点实体色加固）。
  - 支持 `52×52` / `104×104` / `156×156` / `208×208` 拼豆板尺寸，以及 `≤15` / `≤24` / `≤28` / `≤48` 控色档位。
- **五大主流品牌色卡**
  - 内置 `MARD`（默认基础实色 221 色，可选全量 291 色）/ `COCO` / `漫漫` / `盼盼` / `咪小窝`（及 `Artkal` / `Hama` 扩展色卡），切换品牌零扣次。
- **双视图预览与防白嫖**
  - 支持「拟真圆豆成品」与「施工色号网格」实时切换与最高 `450%` 缩放查色号；内置免卡密实测演示案例；上传自备照片在未激活卡密前可免费预览成品、激活后解锁高清色号与长图导出。
- **防并发卡密网关与多模型支持**
  - SQLite `WAL` + `BEGIN IMMEDIATE` 原子预扣费，下游模型异常/超时/拦截自动回滚补回额度；支持 `mock` / `gemini`（Vertex AI 或 Gemini API，含 `thinking_level` 自动降级）/ `openai` 热切换。

## 目录结构

```text
perler-chibi-app/
├── backend/              # Python 3.11+ FastAPI + SQLite 卡密与 AI 网关
│   ├── app.py            # 核心 API 服务（原子扣费 + 异常回滚 + 多模型 Provider）
│   ├── gen_cards.py      # 闲鱼/阿奇索自动发货卡密批量生成 CLI
│   ├── test_api.py       # 后端单元测试（pytest）
│   ├── requirements.txt  # Python 最小化依赖
│   └── .env.example      # 环境变量模板（默认 mock 免 Key）
├── frontend/             # Vite + React + TypeScript 移动端 H5 前端
│   ├── src/              # 量化引擎、拟真圆豆渲染、长图合成、IndexedDB 缓存与 UI
│   └── public/demos/     # 免卡密静态演示案例
├── deploy/               # Nginx 同域反代与 systemd 服务单元配置
├── scripts/              # 8 场景批量压测看板与闲鱼展示套图合成脚本
└── tests/                # 移动端 Playwright E2E 与真机样张验收脚本
```

## 快速开始

### 1. 启动后端（`backend/`）

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# 生成测试卡密（默认写入 cards.db 并导出 txt）
python gen_cards.py --count 10 --credits 8

# 启动服务（默认 .env.example 为 IMAGE_PROVIDER=mock，免 API Key）
uvicorn app:app --host 127.0.0.1 --port 8000
```

> 接入真实图像模型时，请在本地 `backend/.env` 中将 `IMAGE_PROVIDER` 改为 `gemini` 或 `openai`，并填入对应密钥（`.env`、`*.db`、`xianyu_cards_*.txt` 均已被 `.gitignore` 排除，切勿提交密钥）。

### 2. 启动前端（`frontend/`）

```bash
cd frontend
npm install
npm run dev
```

构建生产产物：

```bash
npm run build
```

### 3. 运行测试与压测

```bash
# 后端单元测试
cd backend && pytest -v

# 移动端 390×844 全链路 E2E 测试（需先构建前端）
python tests/e2e_mobile.py

# 8 大真实需求场景压测看板
python scripts/run_real_demand_benchmark.py
```

## 部署

参考 [deploy/nginx.conf](deploy/nginx.conf)（托管 `frontend/dist` 并将 `/api/` 同域反代至 `127.0.0.1:8000`）与 [deploy/perler-api.service](deploy/perler-api.service)（Linux systemd 守护进程）。

## 致谢与许可

前端核心拼豆引擎底座改造自 MIT 协议开源项目 [Jett-Wu/Perler_Beads_Generator](https://github.com/Jett-Wu/Perler_Beads_Generator)，详见 [frontend/LICENSE](frontend/LICENSE)。
