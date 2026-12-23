import React, { useEffect, useMemo, useRef, useState } from 'react';
import { imageElementToBeads, loadImageFromSrc } from './imageToBeads';
import {
  brandLabels,
  colorDistance,
  getBrandOptionLabel,
  getBrandPalette,
  getColor,
  mappedCode,
} from './palette';
import { createProject, withCells } from './project';
import type { BeadProject, BrandId, PaletteColor, SceneMode } from './types';
import { summarizeUsage } from './usage';
import { buildPrintableLongImage, type BeadStatItem } from './utils/buildPrintableLongImage';
import {
  buildPrintablePdf,
  computePrintablePdfPlan,
  type BeadPitchMm,
  type PrintablePdfResult,
} from './utils/buildPrintablePdf';
import { compressImageForUpload, loadAiImageCache, saveAiImageCache } from './utils/imageCache';
import {
  drawPatternToCanvas,
  drawRealisticBeadsToCanvas,
  renderPatternGridCanvas,
  renderRealisticBeadsCanvas,
} from './utils/patternCanvas';

const CARD_STORAGE_KEY = 'pd_card_code';
const LAST_AI_SCENE_KEY = 'pd_last_ai_scene';
const PENDING_JOB_STORAGE_KEY = 'pd_pending_redraw_job';

type BoardSize = 52 | 78 | 104 | 156 | 208;
type SubjectType = 'auto' | 'pet' | 'couple';

type BoardOption = {
  size: BoardSize;
  label: string;
  desc: string;
};

type DifficultyOption = {
  maxColors: 15 | 24 | 28 | 48;
  label: string;
  desc: string;
};

const BOARD_OPTIONS: BoardOption[] = [
  { size: 52, label: '52×52', desc: '约13.5cm · 小挂件(细节有限)' },
  { size: 78, label: '78×78', desc: '约20cm · 推荐省半豆' },
  { size: 104, label: '104×104', desc: '约27cm · 四拼标准' },
  { size: 156, label: '156×156', desc: '约40cm · 九拼大图' },
  { size: 208, label: '208×208', desc: '约54cm · 十六拼巨幅' },
];

const SUBJECT_OPTIONS: Array<{ id: SubjectType; label: string }> = [
  { id: 'auto', label: '自动识别' },
  { id: 'pet', label: '🐾 宠物锁花纹' },
  { id: 'couple', label: '💑 情侣/双人' },
];

const DIFFICULTY_OPTIONS: DifficultyOption[] = [
  { maxColors: 15, label: '新手省钱', desc: '≤15色' },
  { maxColors: 24, label: '标准推荐', desc: '≤24色' },
  { maxColors: 28, label: '韩系精修', desc: '≤28色' },
  { maxColors: 48, label: '写实高还原', desc: '≤48色' },
];

// 国内五大主流拼豆品牌置顶，另保留国际扩展色卡
const BRAND_ORDER: BrandId[] = ['MARD', 'COCO', 'MANMAN', 'PANPAN', 'MIXIAOWO', 'ARTKAL', 'HAMA'];
const ZOOM_PRESETS = [100, 200, 300, 400];

const DEMO_CASES = [
  {
    id: 'cat',
    scene: 'chibi' as SceneMode,
    title: '🐱 萌宠 Q版 7色极简',
    sub: '二头身白底镂空 · 免卡密体验放大查色号与导出',
    src: '/demos/demo-cat.png',
    fileName: '实测案例-Q版橘猫.png',
  },
  {
    id: 'realistic',
    scene: 'realistic' as SceneMode,
    title: '📷 1:1 真人写实挂画',
    sub: '冷白皮柔光抖动 · 告别阴阳脸色斑',
    src: '/demos/demo-realistic.jpg',
    fileName: '实测案例-1比1真人写实.jpg',
  },
  {
    id: 'korean',
    scene: 'korean' as SceneMode,
    title: '💑 韩系原比例漫改',
    sub: '锁定原构图与互动pose · 不强改大头比例',
    src: '/demos/demo-korean.png',
    fileName: '实测案例-韩系原比例漫改.png',
  },
] as const;

const SCENE_LABELS: Record<SceneMode, string> = {
  realistic: '1:1 真人写实像素画',
  anime: '1:1 动漫/表情包直转',
  korean: 'AI 1:1 韩系原比例漫改',
  chibi: 'AI 萌系 Q版大头挂件',
};

function maskCardCode(code: string): string {
  const clean = code.trim().toUpperCase();
  if (clean.length <= 6) return clean;
  const dashIdx = clean.indexOf('-');
  const prefix = clean.slice(0, dashIdx > 0 ? dashIdx + 1 : 4);
  return `${prefix}****`;
}

export default function App() {
  // 卡密状态
  const [cardInput, setCardInput] = useState('');
  const [boundCard, setBoundCard] = useState<string | null>(() => {
    try {
      return localStorage.getItem(CARD_STORAGE_KEY);
    } catch {
      return null;
    }
  });
  const [creditsLeft, setCreditsLeft] = useState<number | null>(null);
  const [cardChecking, setCardChecking] = useState(false);
  const [statusMsg, setStatusMsg] = useState<{ type: 'info' | 'error' | 'success'; text: string } | null>(null);

  // 原图与 AI 缓存底图状态
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [activeDemoLabel, setActiveDemoLabel] = useState<string | null>(null);
  const [sourceMeta, setSourceMeta] = useState<{ width: number; height: number } | null>(null);
  const [originalPreviewUrl, setOriginalPreviewUrl] = useState<string | null>(null);
  const [cachedAiDataUrl, setCachedAiDataUrl] = useState<string | null>(null);
  const [sceneMode, setSceneMode] = useState<SceneMode>('anime');
  const [aiLoadingScene, setAiLoadingScene] = useState<'korean' | 'chibi' | null>(null);
  const [previewView, setPreviewView] = useState<'chart' | 'realistic'>('realistic');
  const [activeImageEl, setActiveImageEl] = useState<HTMLImageElement | null>(null);
  const [cutoutImageEl, setCutoutImageEl] = useState<HTMLImageElement | null>(null);
  const [bgReady, setBgReady] = useState<boolean>(true);
  const isAiLoading = aiLoadingScene !== null;

  // 默认参数：78×78 黄金甜点尺寸 + 标准推荐 ≤24色 + 自动镂空省豆 + MARD 基础实色 221色
  const [boardSize, setBoardSize] = useState<BoardSize>(78);
  const [subjectType, setSubjectType] = useState<SubjectType>('auto');
  const [brand, setBrand] = useState<BrandId>('MARD');
  const [maxColors, setMaxColors] = useState<15 | 24 | 28 | 48>(24);
  const [removeBackground, setRemoveBackground] = useState<boolean>(true);
  const [enableDithering, setEnableDithering] = useState<boolean>(true);
  const [includeSpecialBeads, setIncludeSpecialBeads] = useState<boolean>(false);
  const [stripBottomCaptionPref, setStripBottomCaptionPref] = useState<boolean | null>(null);
  const [zoomScale, setZoomScale] = useState<number>(100);

  // 图纸项目、整色替换覆盖表与长图/PDF导出弹窗
  const [baseProject, setBaseProject] = useState<BeadProject>(() => createProject(78, 78, '拼豆定制图纸', 'MARD'));
  const [colorOverrides, setColorOverrides] = useState<Record<string, string>>({});
  const [replaceSourceColorId, setReplaceSourceColorId] = useState<string | null>(null);
  const [replaceSearchText, setReplaceSearchText] = useState('');

  const [longImageUrl, setLongImageUrl] = useState<string | null>(null);
  const [isExporting, setIsExporting] = useState(false);

  const [pdfModalOpen, setPdfModalOpen] = useState(false);
  const [pdfPitchMm, setPdfPitchMm] = useState<BeadPitchMm>(2.6);
  const [pdfResult, setPdfResult] = useState<PrintablePdfResult | null>(null);
  const [pdfActivePageIdx, setPdfActivePageIdx] = useState(0);
  const [isPdfExporting, setIsPdfExporting] = useState(false);

  const previewCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const cardInputRef = useRef<HTMLInputElement | null>(null);
  // 记录用户在未选图时点击的场景意图，选图完成后自动续接执行
  const pendingSceneRef = useRef<SceneMode | null>(null);
  // 记录当前已经收到结果的 AI 重绘签名，用于区分“断网重试(免费走24h缓存)”与“满意后再抽1次(强制重绘)”
  const lastCompletedAiSigRef = useRef<string | null>(null);
  // 内存缓存后端语义抠图 RGBA 结果，确保切换镂空开关 0ms 瞬时响应
  const bgCutoutCacheRef = useRef<Map<string, HTMLImageElement>>(new Map());
  const bgReqSeqRef = useRef(0);

  // 初始化：静默刷新卡密剩余额度 + 从 IndexedDB 恢复上次 AI 底图 + 自动找回中断未收到的重绘成品
  useEffect(() => {
    let cancelled = false;

    async function bootstrap() {
      const cached = await loadAiImageCache();
      if (!cancelled && cached) {
        setCachedAiDataUrl(cached);
      }

      const savedCode = (() => {
        try {
          return localStorage.getItem(CARD_STORAGE_KEY);
        } catch {
          return null;
        }
      })();
      if (savedCode) {
        try {
          const resp = await fetch(`/api/card/${encodeURIComponent(savedCode)}`);
          if (resp.ok) {
            const data = (await resp.json()) as { code: string; credits_left: number };
            if (!cancelled) {
              setBoundCard(data.code);
              setCreditsLeft(data.credits_left);
            }
            // 若上次在生成末尾意外切屏/断网，自动按 client_request_id 向服务端 0 扣次找回已完成底图
            const pendingRaw = (() => {
              try {
                return localStorage.getItem(PENDING_JOB_STORAGE_KEY);
              } catch {
                return null;
              }
            })();
            if (pendingRaw && !cancelled) {
              try {
                const pending = JSON.parse(pendingRaw) as {
                  requestId?: string;
                  cardCode?: string;
                  targetScene?: 'korean' | 'chibi';
                  createdAt?: number;
                };
                const within24h =
                  typeof pending.createdAt === 'number' &&
                  Date.now() - pending.createdAt < 24 * 3600 * 1000;
                if (
                  within24h &&
                  pending.requestId &&
                  pending.cardCode === data.code
                ) {
                  const jobResp = await fetch(
                    `/api/redraw-job/${encodeURIComponent(pending.requestId)}?card_code=${encodeURIComponent(data.code)}`,
                  );
                  if (jobResp.ok) {
                    const jobData = (await jobResp.json()) as {
                      found?: boolean;
                      image_base64?: string;
                      credits_left?: number;
                      style?: string;
                    };
                    if (jobData.found && jobData.image_base64 && !cancelled) {
                      await saveAiImageCache(jobData.image_base64);
                      setCachedAiDataUrl(jobData.image_base64);
                      const recoveredImg = await loadImageFromSrc(jobData.image_base64);
                      const recoveredScene: 'korean' | 'chibi' =
                        jobData.style === 'portrait' || pending.targetScene === 'korean'
                          ? 'korean'
                          : 'chibi';
                      setSceneMode(recoveredScene);
                      setRemoveBackground(true);
                      setMaxColors(24);
                      setEnableDithering(false);
                      setActiveImageEl(recoveredImg);
                      setPreviewView('chart');
                      if (typeof jobData.credits_left === 'number') {
                        setCreditsLeft(jobData.credits_left);
                      }
                      setStatusMsg({
                        type: 'success',
                        text: '已自动找回上次意外中断时完成的 AI 底图（本次未额外扣次）',
                      });
                    }
                  }
                }
                localStorage.removeItem(PENDING_JOB_STORAGE_KEY);
              } catch {
                try {
                  localStorage.removeItem(PENDING_JOB_STORAGE_KEY);
                } catch {
                  // 忽略存储异常
                }
              }
            }
          } else if (resp.status === 404 && !cancelled) {
            try {
              localStorage.removeItem(CARD_STORAGE_KEY);
            } catch {
              // 忽略存储异常
            }
            setBoundCard(null);
            setCreditsLeft(null);
          }
        } catch {
          // 离线或短暂网络抖动时保留本地卡密展示
        }
      }
    }

    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  // 释放本地 ObjectURL，避免手机 WebView 内存泄漏
  useEffect(() => {
    return () => {
      if (originalPreviewUrl && originalPreviewUrl.startsWith('blob:')) {
        URL.revokeObjectURL(originalPreviewUrl);
      }
    };
  }, [originalPreviewUrl]);

  const effectiveStripCaption =
    sceneMode === 'anime' ? (stripBottomCaptionPref ?? boardSize <= 64) : false;
  const minBoardForScene: BoardSize =
    sceneMode === 'realistic' ? 104 : sceneMode === 'korean' ? 78 : 52;
  const isSmallBoardLocked = minBoardForScene > 52;

  // 遵守像素物理边界：韩系漫改需 78 格起、真人写实需 104 四拼起，切入时自动跳转至合理尺寸
  useEffect(() => {
    if (boardSize < minBoardForScene) {
      setBoardSize(sceneMode === 'realistic' ? 156 : 104);
    }
  }, [boardSize, minBoardForScene, sceneMode]);

  // 当底图或本地参数变化时，纯本地实时重算像素图纸（零网络请求）
  useEffect(() => {
    if (!activeImageEl) return;
    // 语义 ONNX 抠图专供 1:1 真人写实照片；二次元/表情包（含自带透明 PNG 与微信灰底线稿）走原图或前端闭运算抠图，防止 ISNet 挖空白色线稿
    const sourceForBeads =
      removeBackground && sceneMode === 'realistic' && cutoutImageEl ? cutoutImageEl : activeImageEl;
    const activePalette = getBrandPalette(brand, { includeSpecialBeads });
    const isRealistic = sceneMode === 'realistic';
    const result = imageElementToBeads(sourceForBeads, {
      width: boardSize,
      maxColors,
      palette: activePalette,
      backgroundMode: removeBackground ? 'remove-white' : 'keep',
      backgroundColor: [255, 255, 255],
      tolerance: 26,
      removeBackgroundDeltaE: 14,
      minIslandSize: 15,
      speckleReduction: 1,
      generationStyle: isRealistic ? 'realistic' : 'cartoon',
      sceneMode,
      preserveDarkLines: !isRealistic,
      mergeDeltaEThreshold: sceneMode === 'korean' ? 5.0 : undefined,
      portraitEnhance: isRealistic,
      enableDithering: isRealistic && enableDithering,
      ditherStrength: 0.22,
      autoBustCrop: isRealistic,
      bridgeMode: 'adjacent_only',
      tightCropToSubject: removeBackground,
      stripBottomCaption: effectiveStripCaption,
    });

    const base = createProject(result.width, result.height, SCENE_LABELS[sceneMode], brand);
    const updated = withCells(base, result.cells, result.width, result.height);
    setBaseProject(updated);
    setColorOverrides({});
    setReplaceSourceColorId(null);
  }, [
    activeImageEl,
    cutoutImageEl,
    boardSize,
    brand,
    maxColors,
    sceneMode,
    removeBackground,
    enableDithering,
    includeSpecialBeads,
    effectiveStripCaption,
  ]);

  // 应用用户手工一键整色替换映射表，画布/统计/长图/PDF 实时同步且不丢原图
  const project = useMemo(() => {
    const overrideKeys = Object.keys(colorOverrides);
    if (overrideKeys.length === 0) return baseProject;
    const mappedCells = baseProject.cells.map((cell) => {
      if (!cell) return null;
      return colorOverrides[cell] ?? cell;
    });
    return withCells(baseProject, mappedCells, baseProject.width, baseProject.height);
  }, [baseProject, colorOverrides]);

  const activeBrandPalette = useMemo(
    () => getBrandPalette(brand, { includeSpecialBeads }),
    [brand, includeSpecialBeads],
  );

  const overrideCount = useMemo(() => Object.keys(colorOverrides).length, [colorOverrides]);
  const usageRows = useMemo(() => summarizeUsage(project), [project]);
  const totalBeads = useMemo(() => usageRows.reduce((sum, row) => sum + row.count, 0), [usageRows]);
  const hasPattern = totalBeads > 0;

  const pdfPlanPreview = useMemo(
    () => (hasPattern ? computePrintablePdfPlan(project, pdfPitchMm) : null),
    [hasPattern, project, pdfPitchMm],
  );

  // 打开 PDF 弹窗或切换豆径（2.6mm / 5.0mm）时实时重建 1:1 分页 PDF
  useEffect(() => {
    if (!pdfModalOpen || !hasPattern) return;
    setIsPdfExporting(true);
    const timer = window.setTimeout(() => {
      try {
        const realisticThumbCanvas = renderRealisticBeadsCanvas(project, {
          cellSize: 12,
          showPegboard: false,
          padding: 12,
        });
        const stats: BeadStatItem[] = usageRows.map((row) => ({
          code: mappedCode(row.color, brand),
          hex: row.color.hex,
          count: row.count,
        }));
        const res = buildPrintablePdf(
          project,
          stats,
          {
            brandLabel: brandLabels[brand],
            pitchMm: pdfPitchMm,
          },
          realisticThumbCanvas,
        );
        setPdfResult(res);
        setPdfActivePageIdx(0);
      } catch {
        setStatusMsg({ type: 'error', text: 'A4 分页 PDF 生成失败，请稍后重试' });
        setPdfModalOpen(false);
      } finally {
        setIsPdfExporting(false);
      }
    }, 30);
    return () => window.clearTimeout(timer);
  }, [pdfModalOpen, pdfPitchMm, hasPattern, project, usageRows, brand]);

  // 整色替换弹窗候选推荐：当前图内相近色（一键合并减色） + 同品牌色卡平替色（支持色号搜索）
  const replaceModalData = useMemo(() => {
    if (!replaceSourceColorId) return null;
    const sourceRow = usageRows.find((r) => r.color.id === replaceSourceColorId);
    const sourceColor = sourceRow?.color ?? getColor(replaceSourceColorId);
    if (!sourceColor) return null;

    const inPatternCandidates = usageRows
      .filter((r) => r.color.id !== sourceColor.id)
      .map((r) => ({
        color: r.color,
        count: r.count,
        distance: colorDistance(sourceColor.rgb, r.color.rgb),
      }))
      .sort((a, b) => a.distance - b.distance)
      .slice(0, 8);

    const keyword = replaceSearchText.trim().toUpperCase();
    const paletteCandidates: Array<{ color: PaletteColor; distance: number; inUseCount: number }> = [];
    const usageCountMap = new Map(usageRows.map((r) => [r.color.id, r.count]));
    for (const cand of activeBrandPalette) {
      if (cand.id === sourceColor.id) continue;
      const code = mappedCode(cand, brand).toUpperCase();
      if (keyword && !code.includes(keyword) && !cand.primaryCode.toUpperCase().includes(keyword)) {
        continue;
      }
      paletteCandidates.push({
        color: cand,
        distance: colorDistance(sourceColor.rgb, cand.rgb),
        inUseCount: usageCountMap.get(cand.id) ?? 0,
      });
    }
    paletteCandidates.sort((a, b) => a.distance - b.distance);

    return {
      sourceColor,
      sourceCount: sourceRow?.count ?? 0,
      inPatternCandidates,
      paletteCandidates: keyword ? paletteCandidates.slice(0, 24) : paletteCandidates.slice(0, 15),
    };
  }, [replaceSourceColorId, replaceSearchText, usageRows, activeBrandPalette, brand]);

  // 暴露只读全量统计与网格结构供自动化多场景压测看板精确校验（无 UI 影响）
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const colorMeta: Record<string, { hex: string; lab: [number, number, number]; code: string }> = {};
    for (const r of usageRows) {
      colorMeta[r.color.id] = {
        hex: r.color.hex,
        lab: r.color.lab,
        code: mappedCode(r.color, brand),
      };
    }
    (window as unknown as Record<string, unknown>).__PERLER_BENCH_STATS__ = {
      width: project.width,
      height: project.height,
      totalBeads,
      colorsUsed: usageRows.length,
      sceneMode,
      boardSize,
      maxColors,
      cells: project.cells,
      colorMeta,
      rows: usageRows.map((r) => ({
        code: mappedCode(r.color, brand),
        hex: r.color.hex,
        count: r.count,
        labL: r.color.lab[0],
      })),
    };
  }, [project.width, project.height, project.cells, totalBeads, usageRows, brand, sceneMode, boardSize, maxColors]);
  // 防白嫖锁定：上传自己照片且未激活有效卡密时，允许预览拟真成品，但锁定高清色号网格与长图导出；
  // 静态演示案例和已激活卡密用户（即使 AI 额度为 0）均可完整查看并导出本地图纸。
  const isChartLocked = Boolean(selectedFile) && !boundCard;

  // 绘制高清预览区 Canvas（支持「拟真圆豆成品」与「施工色号网格」实时切换）
  useEffect(() => {
    const canvas = previewCanvasRef.current;
    if (!canvas || !hasPattern) return;
    if (previewView === 'realistic') {
      const transparentBg =
        typeof window !== 'undefined' &&
        new URLSearchParams(window.location.search).get('showcaseTransparent') === '1';
      drawRealisticBeadsToCanvas(canvas, project, {
        showPegboard: !transparentBg,
        transparentBg,
      });
    } else {
      drawPatternToCanvas(canvas, project, {
        showColorCodes: true,
        showCoordinates: true,
        showGuideLines: true,
      });
    }
  }, [project, hasPattern, previewView]);

  function openFilePicker(intent: SceneMode | null = null) {
    pendingSceneRef.current = intent;
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
      fileInputRef.current.click();
    }
  }

  async function handleActivateCard(e: React.FormEvent) {
    e.preventDefault();
    const clean = cardInput.trim().toUpperCase();
    if (!clean) {
      setStatusMsg({ type: 'error', text: '请输入闲鱼自动发货的卡密（如 PD8-XXXX-XXXX）' });
      return;
    }

    setCardChecking(true);
    setStatusMsg(null);
    try {
      const resp = await fetch(`/api/card/${encodeURIComponent(clean)}`);
      const payload = (await resp.json()) as {
        code?: string;
        credits_left?: number;
        detail?: string;
      };
      if (!resp.ok) {
        setStatusMsg({ type: 'error', text: payload.detail || '卡密无效，请核对后重试' });
        return;
      }
      const verifiedCode = payload.code || clean;
      try {
        localStorage.setItem(CARD_STORAGE_KEY, verifiedCode);
      } catch {
        // 隐私模式降级
      }
      setBoundCard(verifiedCode);
      setCreditsLeft(payload.credits_left ?? 0);
      setCardInput('');
      setStatusMsg({
        type: 'success',
        text: `卡密激活成功，当前剩余 ${payload.credits_left ?? 0} 次 AI 精修`,
      });
    } catch {
      setStatusMsg({ type: 'error', text: '网络异常，暂时无法校验卡密，请稍后重试' });
    } finally {
      setCardChecking(false);
    }
  }

  function handleChangeCard() {
    try {
      localStorage.removeItem(CARD_STORAGE_KEY);
    } catch {
      // 忽略异常
    }
    setBoundCard(null);
    setCreditsLeft(null);
    setStatusMsg(null);
  }

  function focusCardActivation(message: string) {
    setStatusMsg({ type: 'error', text: message });
    cardInputRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    cardInputRef.current?.focus();
  }

  async function runAiRedraw(
    fileToSend: File,
    cardCodeToUse: string,
    targetScene: 'korean' | 'chibi',
  ) {
    if (isAiLoading) return;
    const styleToSend = targetScene === 'korean' ? 'portrait' : 'chibi';
    const effectiveTargetSize: BoardSize =
      targetScene === 'korean'
        ? boardSize < 78 || (subjectType === 'couple' && boardSize < 104)
          ? 104
          : boardSize
        : subjectType === 'couple' && boardSize < 104
          ? 104
          : boardSize;
    const sizeBucket = effectiveTargetSize <= 64 ? '52' : 'full';
    const redrawSig = `${cardCodeToUse}|${fileToSend.name}:${fileToSend.size}:${fileToSend.lastModified}|${styleToSend}|${sizeBucket}|${subjectType}`;
    // 只有当前页面已经展示过该图同参数的成功结果，再次点击才走强制重抽；意外断网重试则复用 24h 幂等缓存免扣次
    const forceRedraw = lastCompletedAiSigRef.current === redrawSig;
    const clientRequestId =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `req_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;

    try {
      localStorage.setItem(
        PENDING_JOB_STORAGE_KEY,
        JSON.stringify({
          requestId: clientRequestId,
          cardCode: cardCodeToUse,
          targetScene,
          createdAt: Date.now(),
        }),
      );
    } catch {
      // 隐私模式降级
    }

    setAiLoadingScene(targetScene);
    setStatusMsg({
      type: 'info',
      text: `正在绘制${SCENE_LABELS[targetScene]}底图，预计需 10~25 秒。生成中请勿关闭页面，若意外断连将自动退次或下次打开找回...`,
    });

    try {
      const compressedBlob = await compressImageForUpload(fileToSend, 1024);
      const formData = new FormData();
      formData.append('card_code', cardCodeToUse);
      formData.append('style', styleToSend);
      formData.append('target_size', String(effectiveTargetSize));
      formData.append('subject_type', subjectType);
      formData.append('client_request_id', clientRequestId);
      formData.append('force_redraw', forceRedraw ? 'true' : 'false');
      formData.append('file', compressedBlob, 'upload.jpg');

      const resp = await fetch('/api/chibi-redraw', {
        method: 'POST',
        body: formData,
      });
      const payload = (await resp.json()) as {
        credits_left?: number;
        cached?: boolean;
        image_base64?: string;
        detail?: string;
      };

      try {
        localStorage.removeItem(PENDING_JOB_STORAGE_KEY);
      } catch {
        // 忽略存储异常
      }

      if (!resp.ok || !payload.image_base64) {
        if (resp.status === 402) {
          setCreditsLeft(0);
        }
        setStatusMsg({
          type: 'error',
          text: payload.detail || 'AI 生成失败，本次未扣除卡密次数，请重试',
        });
        return;
      }

      if (typeof payload.credits_left === 'number') {
        setCreditsLeft(payload.credits_left);
      }

      lastCompletedAiSigRef.current = redrawSig;
      await saveAiImageCache(payload.image_base64);
      setCachedAiDataUrl(payload.image_base64);
      try {
        localStorage.setItem(LAST_AI_SCENE_KEY, targetScene);
      } catch {
        // 隐私模式降级
      }

      const aiImg = await loadImageFromSrc(payload.image_base64);
      setSceneMode(targetScene);
      // 保留合理尺寸：couple 默认 104；korean 开放 78/104（切入若 <78 或 >104 默认切 104）；chibi 保留 52/78/104
      setBoardSize((prev) => {
        if (subjectType === 'couple' && prev < 104) return 104;
        if (targetScene === 'korean') {
          return prev < 78 || prev > 104 ? 104 : prev;
        }
        return prev > 104 ? 78 : prev;
      });
      setRemoveBackground(true);
      setMaxColors(24);
      setEnableDithering(false);
      setActiveImageEl(aiImg);
      setPreviewView('chart');
      setStatusMsg({
        type: 'success',
        text: payload.cached
          ? '已复用 24 小时内同图 AI 底图（本次未额外扣次）；如需换角度可再次点击重抽 1 次'
          : `${SCENE_LABELS[targetScene]}底图已缓存！下方切换 78/104 尺寸与五大品牌色卡全免费；不满意当前花色或角度也可随时再抽 1 次`,
      });
    } catch {
      setStatusMsg({
        type: 'error',
        text: '网络连接中断或超时，系统已自动退次或暂存结果；请刷新页面查看或免费重试',
      });
    } finally {
      setAiLoadingScene(null);
    }
  }

  function applyLocalScenePreset(targetScene: 'realistic' | 'anime') {
    setSceneMode(targetScene);
    if (targetScene === 'realistic') {
      setBoardSize(156);
      setRemoveBackground(true);
      setMaxColors(24);
      setEnableDithering(true);
    } else {
      // 动漫/表情包直转默认 104×104，避免 78 格下角色脸部像素偏小
      setBoardSize(104);
      setRemoveBackground(true);
      setMaxColors(24);
      setEnableDithering(false);
    }
  }

  async function fetchSemanticCutout(file: File) {
    const cacheKey = `${file.name}:${file.size}:${file.lastModified}`;
    const cachedEl = bgCutoutCacheRef.current.get(cacheKey);
    if (cachedEl) {
      setCutoutImageEl(cachedEl);
      setBgReady(true);
      return;
    }

    const reqId = bgReqSeqRef.current + 1;
    bgReqSeqRef.current = reqId;
    setCutoutImageEl(null);
    setBgReady(false);

    try {
      const compressed = await compressImageForUpload(file, 1024);
      const fd = new FormData();
      fd.append('file', compressed, 'upload.jpg');
      const resp = await fetch('/api/remove-bg', { method: 'POST', body: fd });
      if (!resp.ok) {
        if (bgReqSeqRef.current === reqId) {
          setCutoutImageEl(null);
          setBgReady(true);
        }
        return;
      }
      const payload = (await resp.json()) as { image_base64?: string };
      if (!payload.image_base64) {
        if (bgReqSeqRef.current === reqId) {
          setCutoutImageEl(null);
          setBgReady(true);
        }
        return;
      }
      const rgbaImg = await loadImageFromSrc(payload.image_base64);
      bgCutoutCacheRef.current.set(cacheKey, rgbaImg);
      if (bgReqSeqRef.current === reqId) {
        setCutoutImageEl(rgbaImg);
        setBgReady(true);
      }
    } catch {
      if (bgReqSeqRef.current === reqId) {
        setCutoutImageEl(null);
        setBgReady(true);
      }
    }
  }

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    const pendingIntent = pendingSceneRef.current;
    pendingSceneRef.current = null;
    if (!file) return;

    setStatusMsg(null);
    const objectUrl = URL.createObjectURL(file);
    try {
      const img = await loadImageFromSrc(objectUrl);
      if (originalPreviewUrl && originalPreviewUrl.startsWith('blob:')) {
        URL.revokeObjectURL(originalPreviewUrl);
      }
      setSelectedFile(file);
      setActiveDemoLabel(null);
      setStripBottomCaptionPref(null);
      setSourceMeta({ width: img.naturalWidth, height: img.naturalHeight });
      setOriginalPreviewUrl(objectUrl);
      // 静默异步请求免费语义抠图，同时先以原图 0ms 立即出预览不阻塞 UI
      void fetchSemanticCutout(file);

      // 选图后立即渲染免费本地预览；若未激活卡密，先默认展示拟真圆豆成品验货
      if (!boundCard) {
        setPreviewView('realistic');
      } else {
        setPreviewView('chart');
      }

      if (pendingIntent === 'realistic') {
        applyLocalScenePreset('realistic');
        setActiveImageEl(img);
      } else if (pendingIntent === 'anime') {
        applyLocalScenePreset('anime');
        setActiveImageEl(img);
      } else if (pendingIntent === 'korean' || pendingIntent === 'chibi') {
        applyLocalScenePreset('anime');
        setActiveImageEl(img);
        if (!boundCard) {
          focusCardActivation(
            `已先为您生成拟真圆豆成品预览；若需「${SCENE_LABELS[pendingIntent]}」，请先在顶部输入并激活闲鱼卡密`,
          );
        } else if (creditsLeft !== null && creditsLeft <= 0) {
          setStatusMsg({
            type: 'error',
            text: '当前卡密 AI 次数已用完（但本地 1:1 写实与动漫直转仍可无限次免费导出）',
          });
        } else {
          await runAiRedraw(file, boundCard, pendingIntent);
        }
      } else {
        const nextLocalScene = sceneMode === 'realistic' ? 'realistic' : 'anime';
        applyLocalScenePreset(nextLocalScene);
        setActiveImageEl(img);
      }
    } catch {
      URL.revokeObjectURL(objectUrl);
      setStatusMsg({ type: 'error', text: '无法读取这张图片，请更换 JPG 或 PNG 格式照片重试' });
    }
  }

  async function handleLoadDemoCase(demo: (typeof DEMO_CASES)[number]) {
    if (isAiLoading) return;
    setStatusMsg(null);
    try {
      const img = await loadImageFromSrc(demo.src);
      if (originalPreviewUrl && originalPreviewUrl.startsWith('blob:')) {
        URL.revokeObjectURL(originalPreviewUrl);
      }
      // 切换免卡密静态演示案例不请求任何后端接口，确保 0 扣次与离线即开
      bgReqSeqRef.current += 1;
      setCutoutImageEl(null);
      setBgReady(true);
      setSelectedFile(null);
      setActiveDemoLabel(demo.fileName);
      setSourceMeta({ width: img.naturalWidth, height: img.naturalHeight });
      setOriginalPreviewUrl(demo.src);

      if (demo.scene === 'realistic') {
        applyLocalScenePreset('realistic');
      } else {
        setSceneMode(demo.scene);
        setBoardSize(demo.scene === 'chibi' ? 78 : 104);
        setRemoveBackground(true);
        setMaxColors(24);
        setEnableDithering(false);
      }
      setActiveImageEl(img);
      setPreviewView('chart');
      setStatusMsg({
        type: 'info',
        text: `已载入「${demo.title}」：支持切换拟真成品、放大 400% 查色号与导出长图，免卡密完整体验`,
      });
    } catch {
      setStatusMsg({ type: 'error', text: '实测案例加载失败，请刷新重试' });
    }
  }

  async function handleSelectScene(targetScene: SceneMode) {
    if (isAiLoading) return;
    setStatusMsg(null);

    if (targetScene === 'realistic' || targetScene === 'anime') {
      if (!originalPreviewUrl) {
        openFilePicker(targetScene);
        return;
      }
      try {
        const img = await loadImageFromSrc(originalPreviewUrl);
        applyLocalScenePreset(targetScene);
        setActiveImageEl(img);
        if (selectedFile && !boundCard) {
          setPreviewView('realistic');
        }
      } catch {
        setStatusMsg({ type: 'error', text: '原图加载失败，请重新选择图片' });
      }
      return;
    }

    // AI 场景（韩系漫改 / 萌系 Q版）：若用户还未上传自己照片，先触发选图
    if (!selectedFile) {
      openFilePicker(targetScene);
      return;
    }
    if (!boundCard) {
      focusCardActivation(`请先在顶部输入并激活闲鱼卡密，再使用「${SCENE_LABELS[targetScene]}」`);
      return;
    }
    if (creditsLeft !== null && creditsLeft <= 0) {
      setStatusMsg({
        type: 'error',
        text: '当前卡密的 AI 精修次数已用完（提示：本地 1:1 真人写实与动漫直转仍可无限次导出）',
      });
      return;
    }
    await runAiRedraw(selectedFile, boundCard, targetScene);
  }

  async function handleUseCachedAi() {
    if (!cachedAiDataUrl || isAiLoading) return;
    setStatusMsg(null);
    try {
      const img = await loadImageFromSrc(cachedAiDataUrl);
      const savedScene = (() => {
        try {
          return localStorage.getItem(LAST_AI_SCENE_KEY);
        } catch {
          return null;
        }
      })();
      const restoredScene: 'korean' | 'chibi' = savedScene === 'korean' ? 'korean' : 'chibi';
      setSceneMode(restoredScene);
      setBoardSize(104);
      setRemoveBackground(true);
      setMaxColors(24);
      setEnableDithering(false);
      setActiveImageEl(img);
      setStatusMsg({ type: 'info', text: '已免费载入上次 AI 底图，可自由切换尺寸与色卡' });
    } catch {
      setStatusMsg({ type: 'error', text: '缓存底图加载失败，请重新上传生成' });
    }
  }

  function handleGenerateLongImage() {
    if (!hasPattern || isExporting) return;
    if (isChartLocked) {
      focusCardActivation(
        '请先在顶部输入并激活闲鱼卡密，即可解锁清晰色号网格与无限次导出（含 1:1 写实与动漫直转）',
      );
      return;
    }
    setIsExporting(true);
    try {
      const hiResGridCanvas = renderPatternGridCanvas(project, {
        showColorCodes: true,
        showCoordinates: true,
        showGuideLines: true,
      });
      const realisticThumbCanvas = renderRealisticBeadsCanvas(project, {
        cellSize: 10,
        showPegboard: false,
        padding: 10,
      });
      const stats: BeadStatItem[] = usageRows.map((row) => ({
        code: mappedCode(row.color, brand),
        hex: row.color.hex,
        count: row.count,
      }));
      const dataUrl = buildPrintableLongImage(
        hiResGridCanvas,
        stats,
        {
          brand: brandLabels[brand],
          gridSizeLabel: `${project.width}×${project.height}`,
        },
        realisticThumbCanvas,
      );
      setLongImageUrl(dataUrl);
    } catch {
      setStatusMsg({ type: 'error', text: '长图生成失败，请稍微缩小板子尺寸重试' });
    } finally {
      setIsExporting(false);
    }
  }

  function handleOpenColorReplace(colorId: string) {
    if (isChartLocked) {
      focusCardActivation('请先在顶部输入并激活闲鱼卡密，即可点击色号一键整色替换');
      return;
    }
    setReplaceSearchText('');
    setReplaceSourceColorId(colorId);
  }

  function handleApplyColorReplace(sourceId: string, targetId: string) {
    if (sourceId === targetId) {
      setReplaceSourceColorId(null);
      return;
    }
    const sourceCol = getColor(sourceId);
    const targetCol = getColor(targetId);
    const sourceCount = usageRows.find((r) => r.color.id === sourceId)?.count ?? 0;

    setColorOverrides((prev) => {
      const next: Record<string, string> = {};
      for (const [origId, mappedId] of Object.entries(prev)) {
        const finalTarget = mappedId === sourceId ? targetId : mappedId;
        if (finalTarget !== origId) {
          next[origId] = finalTarget;
        }
      }
      if (targetId !== sourceId) {
        next[sourceId] = targetId;
      }
      return next;
    });
    setReplaceSourceColorId(null);
    setReplaceSearchText('');
    if (sourceCol && targetCol) {
      setStatusMsg({
        type: 'success',
        text: `已将全图 ${mappedCode(sourceCol, brand)}（${sourceCount}颗）替换为 ${mappedCode(targetCol, brand)}，预览与导出清单已实时同步`,
      });
    }
  }

  function handleResetColorOverrides() {
    setColorOverrides({});
    setStatusMsg({ type: 'info', text: '已恢复原始配色方案' });
  }

  function handleOpenPdfModal() {
    if (!hasPattern || isAiLoading) return;
    if (isChartLocked) {
      focusCardActivation(
        '请先在顶部输入并激活闲鱼卡密，即可导出 A4 1:1 实体比例分页打印 PDF',
      );
      return;
    }
    setPdfResult(null);
    setPdfActivePageIdx(0);
    setPdfModalOpen(true);
  }

  function handleDownloadPdfFile() {
    if (!pdfResult) return;
    const blobUrl = URL.createObjectURL(pdfResult.blob);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = pdfResult.fileName;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 8000);
  }

  function handleDesktopDownload() {
    if (!longImageUrl) return;
    const link = document.createElement('a');
    link.href = longImageUrl;
    link.download = `拼豆施工图纸_${brandLabels[brand]}_${project.width}x${project.height}.png`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  }

  return (
    <div className="mobile-shell">
      {/* 1. 吸顶工坊品牌与卡密状态栏 */}
      <header className="sticky-card-bar">
        <div className="brand-title-row">
          <div className="brand-identity">
            <span className="brand-peg-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="20" height="20">
                <rect x="3" y="5" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="8" y="3" width="4" height="4" rx="1" fill="#F29B38" />
                <rect x="13" y="3" width="4" height="4" rx="1" fill="#F29B38" />
                <rect x="18" y="5" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="3" y="10" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="8" y="8" width="4" height="4" rx="1" fill="#F8C868" />
                <rect x="13" y="8" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="18" y="10" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="8" y="13" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="13" y="13" width="4" height="4" rx="1" fill="#E85D3F" />
                <rect x="10.5" y="17.5" width="4" height="4" rx="1" fill="#C94124" />
              </svg>
            </span>
            <div>
              <h1 className="brand-logo">拼豆小铺 · 全画风图纸工坊</h1>
              <p className="brand-tagline">1:1写实挂画 · 韩系漫改 · 萌系Q版 · 五大色卡免安装</p>
            </div>
          </div>
          <span className="brand-sub">免注册</span>
        </div>

        {boundCard ? (
          <div className="card-bound-row" data-testid="card-bound-bar">
            <div className="card-bound-info">
              <span className="card-code-pill">卡密 {maskCardCode(boundCard)}</span>
              <span className="card-dot" aria-hidden="true">·</span>
              <span className="card-credits-text" data-testid="credits-left">
                剩余 AI 精修 <strong>{creditsLeft ?? '--'}</strong> 次
              </span>
            </div>
            <button type="button" className="btn-ghost-sm" onClick={handleChangeCard}>
              换卡
            </button>
          </div>
        ) : (
          <form className="card-form" onSubmit={handleActivateCard}>
            <input
              ref={cardInputRef}
              type="text"
              className="card-input"
              placeholder="输入闲鱼自动发货卡密 (如 PD8-XXXX-XXXX)"
              value={cardInput}
              onChange={(e) => setCardInput(e.target.value)}
              disabled={cardChecking}
              aria-label="输入闲鱼卡密"
            />
            <button type="submit" className="btn-activate" disabled={cardChecking}>
              {cardChecking ? '校验中...' : '激活'}
            </button>
          </form>
        )}
      </header>

      <main className="wizard-content">
        {statusMsg && (
          <div
            className={`status-banner status-${statusMsg.type} ${isAiLoading ? 'status-shimmer' : ''}`}
            role="status"
          >
            {statusMsg.text}
          </div>
        )}

        {/* 2. 上传与四大画风场景选择区 */}
        <section className="panel-card">
          <div className="section-header">
            <div className="section-title-group">
              <span className="step-num">01</span>
              <h2>上传照片与选择画风</h2>
            </div>
            <span className="free-tag">拟真成品免费看</span>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            className="hidden-file-input"
            onChange={handleFileChange}
            aria-label="上传照片"
          />

          {originalPreviewUrl && (selectedFile || activeDemoLabel) ? (
            <div className="uploaded-photo-card" data-testid="uploaded-photo-card">
              <img
                src={originalPreviewUrl}
                alt="当前原图缩略图"
                className="thumb-preview-lg"
                data-testid="original-thumb"
              />
              <div className="uploaded-photo-meta">
                <div className="uploaded-file-name">
                  {selectedFile ? selectedFile.name : activeDemoLabel}
                </div>
                <div className="uploaded-file-sub">
                  {sourceMeta ? `${sourceMeta.width}×${sourceMeta.height} · ` : ''}
                  {selectedFile ? SCENE_LABELS[sceneMode] : '免卡密预置实测案例'}
                </div>
              </div>
              <button
                type="button"
                className="btn-replace-photo"
                onClick={() => openFilePicker(null)}
                disabled={isAiLoading}
              >
                {selectedFile ? '更换照片' : '上传我的照片'}
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="btn-upload-hero"
              onClick={() => openFilePicker(null)}
              disabled={isAiLoading}
            >
              <span className="upload-hero-icon" aria-hidden="true">📷</span>
              <span className="upload-hero-title">点击上传人物 / 情侣 / 宠物 / 动漫图</span>
              <span className="upload-hero-sub">选图即刻免费生成拟真圆豆效果图，满意再激活导出色号</span>
            </button>
          )}

          {!selectedFile && (
            <div className="demo-cases-wrap" data-testid="demo-cases-bar">
              <div className="demo-cases-title">
                {activeDemoLabel ? '切换其他免卡密实测案例继续体验：' : '暂未选图？点击下方实测案例免卡密完整体验：'}
              </div>
              <div className="demo-cases-list">
                {DEMO_CASES.map((demo) => {
                  const isDemoActive = activeDemoLabel === demo.fileName;
                  return (
                    <button
                      key={demo.id}
                      type="button"
                      data-testid={`demo-case-${demo.id}`}
                      className={`demo-case-card ${isDemoActive ? 'active' : ''}`}
                      onClick={() => handleLoadDemoCase(demo)}
                      disabled={isAiLoading}
                    >
                      <img src={demo.src} alt={demo.title} className="demo-case-thumb" />
                      <div className="demo-case-meta">
                        <strong>{demo.title}</strong>
                        <span>{demo.sub}</span>
                      </div>
                      <span className="demo-case-action">{isDemoActive ? '体验中' : '免费体验'}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div className="subject-pill-bar" data-testid="subject-type-bar" role="group" aria-label="主体类型提示">
            <span className="subject-pill-label">主体：</span>
            {SUBJECT_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                data-testid={`subject-${opt.id}`}
                className={`subject-pill ${subjectType === opt.id ? 'active' : ''}`}
                onClick={() => setSubjectType(opt.id)}
                disabled={isAiLoading}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="scene-grid-2" data-testid="scene-selector-grid">
            <button
              type="button"
              data-testid="scene-chibi"
              className={`scene-card scene-ai ${sceneMode === 'chibi' ? 'active' : ''} ${aiLoadingScene === 'chibi' ? 'loading' : ''}`}
              onClick={() => handleSelectScene('chibi')}
              disabled={isAiLoading}
            >
              <div className="scene-card-top">
                <span className="scene-title">
                  {aiLoadingScene === 'chibi' && <span className="btn-spinner" aria-hidden="true" />}
                  {aiLoadingScene === 'chibi' ? 'AI Q版中' : '✨ 萌系Q版'}
                </span>
                <span className="scene-badge ai">主推 · -1次</span>
              </div>
              <span className="scene-sub">
                {aiLoadingScene === 'chibi' ? '预计需 10~25 秒，请勿关闭' : '单人/萌宠锁花纹 · 78/104推荐'}
              </span>
            </button>

            <button
              type="button"
              data-testid="scene-korean"
              className={`scene-card scene-ai ${sceneMode === 'korean' ? 'active' : ''} ${aiLoadingScene === 'korean' ? 'loading' : ''}`}
              onClick={() => handleSelectScene('korean')}
              disabled={isAiLoading}
            >
              <div className="scene-card-top">
                <span className="scene-title">
                  {aiLoadingScene === 'korean' && <span className="btn-spinner" aria-hidden="true" />}
                  {aiLoadingScene === 'korean' ? 'AI 漫改中' : '💑 韩系漫改'}
                </span>
                <span className="scene-badge ai">情侣 · -1次</span>
              </div>
              <span className="scene-sub">
                {aiLoadingScene === 'korean' ? '预计需 10~25 秒，请勿关闭' : '1:1 锁构图与合照互动姿势'}
              </span>
            </button>

            <button
              type="button"
              data-testid="scene-anime"
              className={`scene-card scene-card-wide ${sceneMode === 'anime' && activeImageEl ? 'active' : ''}`}
              onClick={() => handleSelectScene('anime')}
              disabled={isAiLoading}
            >
              <div className="scene-card-top">
                <span className="scene-title">🎨 动漫 / 表情包 1:1 直转（附赠）</span>
                <span className="scene-badge local">免扣次无限转</span>
              </div>
              <span className="scene-sub">纯原图直转（默认104格）· 适合简洁头像与梗图</span>
            </button>
          </div>

          <div className="ai-safe-notice" data-testid="ai-safe-notice">
            🛡️ 生成中请勿关闭页面；如遇断网/意外中断将自动退次或 24h 内免费找回，异常亦可联系客服补次
          </div>

          <button
            type="button"
            data-testid="scene-realistic"
            className={`scene-secondary-btn ${sceneMode === 'realistic' && activeImageEl ? 'active' : ''}`}
            onClick={() => handleSelectScene('realistic')}
            disabled={isAiLoading}
          >
            <span className="scene-secondary-title">📷 更多工具：1:1 真人写实直转（进阶相框大画·不推荐新手）</span>
            <span className="scene-badge local">无限转</span>
          </button>

          {sceneMode === 'realistic' && (
            <div className="board-hint-banner" data-testid="realistic-scene-hint">
              提示：真人写实为纯原图直转，建议上传面部光线充足、衣服与背景颜色反差明显的照片；逆光暗脸或白衣白墙建议优先选「AI 韩系漫改」。
            </div>
          )}

          {cachedAiDataUrl && (
            <button
              type="button"
              className="btn-cached-ai"
              onClick={handleUseCachedAi}
              disabled={isAiLoading}
            >
              ♻️ 使用上次 AI 底图（免费重算）
            </button>
          )}
        </section>

        {/* 3. 图纸画布预览区 */}
        <section className="panel-card">
          <div className="section-header">
            <div className="section-title-group">
              <span className="step-num">02</span>
              <h2>图纸效果预览</h2>
            </div>
            {hasPattern && (
              <span className="stat-badge" data-testid="pattern-stat-badge">
                {project.width}×{project.height} · {usageRows.length}色 · {totalBeads}颗
              </span>
            )}
          </div>

          {hasPattern ? (
            <>
              <div className="preview-view-tabs" data-testid="preview-view-toggle">
                <button
                  type="button"
                  data-testid="view-realistic-btn"
                  className={`preview-view-tab ${previewView === 'realistic' ? 'active' : ''}`}
                  onClick={() => setPreviewView('realistic')}
                >
                  ✨ 拟真圆豆成品
                </button>
                <button
                  type="button"
                  data-testid="view-chart-btn"
                  className={`preview-view-tab ${previewView === 'chart' ? 'active' : ''}`}
                  onClick={() => setPreviewView('chart')}
                >
                  🔢 施工色号网格{isChartLocked ? ' 🔒' : ''}
                </button>
              </div>

              <div className="zoom-toolbar">
                <div className="zoom-header-row">
                  <span className="zoom-label">缩放 {zoomScale}%</span>
                  <div className="zoom-pills">
                    {ZOOM_PRESETS.map((val) => (
                      <button
                        key={val}
                        type="button"
                        data-testid={`zoom-preset-${val}`}
                        className={`zoom-pill ${zoomScale === val ? 'active' : ''}`}
                        onClick={() => setZoomScale(val)}
                      >
                        {val}%
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="range"
                  min={100}
                  max={450}
                  step={25}
                  value={zoomScale}
                  onChange={(e) => setZoomScale(Number(e.target.value))}
                  className="zoom-slider"
                  aria-label="画布缩放滑块"
                />
              </div>

              <div className="canvas-stage">
                <div className="canvas-viewport" data-testid="canvas-viewport">
                  <canvas
                    ref={previewCanvasRef}
                    data-testid="pattern-preview-canvas"
                    data-bg-ready={bgReady ? '1' : '0'}
                    className={`pattern-canvas ${previewView === 'chart' && isChartLocked ? 'blurred' : ''}`}
                    style={{ width: `${zoomScale}%`, height: 'auto' }}
                  />
                </div>
                {previewView === 'chart' && isChartLocked && (
                  <div className="card-lock-overlay" data-testid="card-lock-overlay">
                    <div className="lock-card">
                      <strong>🔒 激活闲鱼卡密解锁高清色号与无水印施工长图</strong>
                      <p>激活后即可永久无限次导出本地 1:1 真人写实与动漫直转图纸</p>
                      <button
                        type="button"
                        className="btn-lock-focus"
                        onClick={() => focusCardActivation('请在顶部输入闲鱼卡密激活解锁清晰色号与长图导出')}
                      >
                        前往顶部输入卡密
                      </button>
                    </div>
                  </div>
                )}
              </div>

              <div className="usage-replace-bar">
                <span className="usage-replace-tip">
                  {isChartLocked
                    ? '🔒 激活卡密后可点击色号一键整色替换'
                    : '🎨 缺豆？点击任意色号一键整色替换 / 合并减色'}
                </span>
                {overrideCount > 0 && (
                  <button
                    type="button"
                    data-testid="reset-color-overrides-btn"
                    className="btn-reset-overrides"
                    onClick={handleResetColorOverrides}
                  >
                    ↩ 恢复原色 ({overrideCount})
                  </button>
                )}
              </div>

              <div className="mini-usage-strip" data-testid="mini-usage-strip">
                {usageRows.map((row) => {
                  const codeLabel = isChartLocked ? '**' : mappedCode(row.color, brand);
                  const isOverriddenTarget = Object.values(colorOverrides).includes(row.color.id);
                  return (
                    <button
                      key={row.color.id}
                      type="button"
                      data-testid={`usage-chip-${row.color.id}`}
                      className={`mini-chip mini-chip-btn ${isOverriddenTarget ? 'replaced' : ''}`}
                      title={isChartLocked ? '激活卡密后可替换色号' : `点击将全图 ${codeLabel} 替换为其他色号`}
                      onClick={() => handleOpenColorReplace(row.color.id)}
                    >
                      <span className="mini-swatch" style={{ backgroundColor: row.color.hex }} />
                      <span className="mini-code">{codeLabel}</span>
                      <span className="mini-count">×{row.count}</span>
                    </button>
                  );
                })}
              </div>
            </>
          ) : (
            <div className="empty-canvas-box">
              <p>选择照片或点击上方实测案例，立即生成拼豆图纸预览</p>
              <p className="empty-sub">支持 1:1 真人写实、韩系漫改与 Q版大头，切换尺寸/品牌零扣次</p>
            </div>
          )}
        </section>

        {/* 4. 三项傻瓜参数栏 + 底部保存大按钮 */}
        <section className="panel-card">
          <div className="section-header">
            <div className="section-title-group">
              <span className="step-num">03</span>
              <h2>本地免费微调参数</h2>
            </div>
            <span className="free-tag">0 扣次实时重算</span>
          </div>

          <div className="param-group">
            <label className="param-label">板子尺寸（2.6mm小豆成品尺寸，5mm大豆约×2）</label>
            <div className="option-grid-2 option-grid-board">
              {BOARD_OPTIONS.map((opt) => {
                const locked = opt.size < minBoardForScene;
                const lockText = minBoardForScene === 104 ? '需104四拼起' : '需78格起';
                return (
                  <button
                    key={opt.size}
                    type="button"
                    data-testid={`board-size-${opt.size}`}
                    className={`option-btn ${opt.size === 208 ? 'option-btn-wide' : ''} ${boardSize === opt.size ? 'active' : ''} ${locked ? 'disabled-locked' : ''}`}
                    disabled={locked}
                    onClick={() => {
                      if (!locked) setBoardSize(opt.size);
                    }}
                  >
                    <strong>{opt.label}</strong>
                    <span>{locked ? lockText : opt.desc}</span>
                  </button>
                );
              })}
            </div>
            {isSmallBoardLocked && (
              <div className="board-hint-banner" data-testid="small-board-hint">
                {sceneMode === 'realistic'
                  ? '💡 真人写实需 104×104 四拼起以保证五官可辨；小挂件请使用「✨ 萌系Q版」'
                  : '💡 韩系漫改需 78×78 起（双人情侣推荐 104×104）；52×52 单板挂件请用「✨ 萌系Q版」'}
              </div>
            )}
          </div>

          <div className="param-group">
            <label className="param-label" htmlFor="brand-select">
              色卡品牌（国内五大主流全量色卡）
            </label>
            <select
              id="brand-select"
              data-testid="brand-select"
              className="brand-select"
              value={brand}
              onChange={(e) => setBrand(e.target.value as BrandId)}
            >
              {BRAND_ORDER.map((id) => (
                <option key={id} value={id}>
                  {getBrandOptionLabel(id, includeSpecialBeads)}
                </option>
              ))}
            </select>

            {brand === 'MARD' && (
              <div className="sub-toggle-row" data-testid="mard-special-toggle">
                <button
                  type="button"
                  data-testid="mard-basic-btn"
                  className={`sub-toggle-btn ${!includeSpecialBeads ? 'active' : ''}`}
                  onClick={() => setIncludeSpecialBeads(false)}
                >
                  基础实色 221色（默认·推荐）
                </button>
                <button
                  type="button"
                  data-testid="mard-all-btn"
                  className={`sub-toggle-btn ${includeSpecialBeads ? 'active' : ''}`}
                  onClick={() => setIncludeSpecialBeads(true)}
                >
                  全量 291色（含特殊豆）
                </button>
              </div>
            )}
          </div>

          <div className="param-group">
            <label className="param-label">控色难度</label>
            <div className="option-grid-2">
              {DIFFICULTY_OPTIONS.map((opt) => (
                <button
                  key={opt.maxColors}
                  type="button"
                  data-testid={`difficulty-${opt.maxColors}`}
                  className={`option-btn ${maxColors === opt.maxColors ? 'active' : ''}`}
                  onClick={() => setMaxColors(opt.maxColors)}
                >
                  <strong>{opt.label}</strong>
                  <span>({opt.desc})</span>
                </button>
              ))}
            </div>
          </div>

          {sceneMode === 'realistic' && (
            <div className="param-group">
              <div className="switch-card">
                <div className="switch-text">
                  <div className="switch-title">细腻光影抖动（1:1 写实防色斑）</div>
                  <div className="switch-desc">
                    采用受控误差扩散过渡人脸明暗交界，消除生硬等高线色块
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={enableDithering}
                  aria-label="细腻光影抖动"
                  data-testid="toggle-dithering"
                  className={`switch-pill ${enableDithering ? 'on' : ''}`}
                  onClick={() => setEnableDithering((prev) => !prev)}
                >
                  <span className="switch-knob" />
                </button>
              </div>
            </div>
          )}

          <div className="param-group">
            <div className="switch-card">
              <div className="switch-text">
                <div className="switch-title">自动镂空背景（省豆模式）</div>
                <div className="switch-desc">
                  剔除四周连通白底/纯色背景，不渲染色号且不计入采购豆数
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={removeBackground}
                aria-label="自动镂空背景（省豆模式）"
                data-testid="toggle-remove-bg"
                className={`switch-pill ${removeBackground ? 'on' : ''}`}
                onClick={() => setRemoveBackground((prev) => !prev)}
              >
                <span className="switch-knob" />
              </button>
            </div>
          </div>

          {sceneMode === 'anime' && (
            <div className="param-group">
              <div className="switch-card">
                <div className="switch-text">
                  <div className="switch-title">自动裁除底部细碎小字（表情包推荐）</div>
                  <div className="switch-desc">
                    52×52 小板默认开启，截断底部无法看清的独立小字条并放大主体角色
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={effectiveStripCaption}
                  aria-label="自动裁除底部细碎小字"
                  data-testid="toggle-strip-caption"
                  className={`switch-pill ${effectiveStripCaption ? 'on' : ''}`}
                  onClick={() => setStripBottomCaptionPref((prev) => !(prev ?? boardSize <= 64))}
                >
                  <span className="switch-knob" />
                </button>
              </div>
            </div>
          )}
        </section>

        <div className="bottom-action-wrap">
          <button
            type="button"
            data-testid="generate-long-image-btn"
            className="btn-generate-long"
            disabled={!hasPattern || isExporting || isAiLoading}
            onClick={handleGenerateLongImage}
          >
            {isExporting
              ? '正在合成高清长图...'
              : isChartLocked
                ? '🔒 激活卡密解锁导出高清施工图纸 + 清单'
                : '📥 生成高清施工图纸 + 采购清单'}
          </button>

          <button
            type="button"
            data-testid="open-pdf-export-btn"
            className="btn-generate-pdf"
            disabled={!hasPattern || isAiLoading}
            onClick={handleOpenPdfModal}
          >
            {isChartLocked
              ? '🖨️ 激活卡密解锁 A4 1:1 垫板打印 PDF'
              : `🖨️ 导出 A4 1:1 垫板打印 PDF${pdfPlanPreview ? `（约 ${pdfPlanPreview.totalPages} 页 · 可垫透明板照摆）` : ''}`}
          </button>
        </div>
      </main>

      {/* 一键整色替换轻弹窗（缺豆平替 & 合并减色） */}
      {replaceModalData && (
        <div
          className="sheet-overlay"
          role="dialog"
          aria-modal="true"
          data-testid="color-replace-modal"
          onClick={() => setReplaceSourceColorId(null)}
        >
          <div className="sheet-card" onClick={(e) => e.stopPropagation()}>
            <div className="sheet-header">
              <div className="sheet-source-info">
                <span
                  className="sheet-source-swatch"
                  style={{ backgroundColor: replaceModalData.sourceColor.hex }}
                />
                <div>
                  <strong>
                    整色替换：{mappedCode(replaceModalData.sourceColor, brand)}（{replaceModalData.sourceCount}颗）
                  </strong>
                  <span>把全图该色号一键换成手头已有豆子，0 扣次可随时还原</span>
                </div>
              </div>
              <button
                type="button"
                className="sheet-close-btn"
                aria-label="关闭整色替换"
                onClick={() => setReplaceSourceColorId(null)}
              >
                ✕
              </button>
            </div>

            {replaceModalData.inPatternCandidates.length > 0 && (
              <div className="sheet-section">
                <div className="sheet-section-title">当前图纸已有相近色（点击一键合并减色）</div>
                <div className="replace-chip-grid">
                  {replaceModalData.inPatternCandidates.map((cand) => (
                    <button
                      key={cand.color.id}
                      type="button"
                      data-testid={`replace-inpattern-${cand.color.id}`}
                      className="replace-option-chip"
                      onClick={() =>
                        handleApplyColorReplace(replaceModalData.sourceColor.id, cand.color.id)
                      }
                    >
                      <span className="mini-swatch" style={{ backgroundColor: cand.color.hex }} />
                      <span className="replace-code">{mappedCode(cand.color, brand)}</span>
                      <span className="replace-meta">已有{cand.count}颗</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="sheet-section">
              <div className="sheet-section-title">
                {brandLabels[brand]} 色卡平替色号（按感知色差 ΔE 从近到远）
              </div>
              <input
                type="text"
                data-testid="replace-color-search"
                className="replace-search-input"
                placeholder="输入色号快速筛选（如 H7、F14、B10）"
                value={replaceSearchText}
                onChange={(e) => setReplaceSearchText(e.target.value)}
              />
              <div className="replace-chip-grid replace-chip-scroll">
                {replaceModalData.paletteCandidates.length > 0 ? (
                  replaceModalData.paletteCandidates.map((cand) => {
                    const tag = cand.distance < 6 ? '极近' : cand.distance < 12 ? '相近' : '可选';
                    return (
                      <button
                        key={cand.color.id}
                        type="button"
                        data-testid={`replace-palette-${cand.color.id}`}
                        className="replace-option-chip"
                        onClick={() =>
                          handleApplyColorReplace(replaceModalData.sourceColor.id, cand.color.id)
                        }
                      >
                        <span className="mini-swatch" style={{ backgroundColor: cand.color.hex }} />
                        <span className="replace-code">{mappedCode(cand.color, brand)}</span>
                        <span className="replace-meta">
                          {cand.inUseCount > 0 ? `图内${cand.inUseCount}颗` : tag}
                        </span>
                      </button>
                    );
                  })
                ) : (
                  <div className="replace-empty">未找到匹配色号，请核对输入</div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* A4 1:1 分页打印 PDF 导出与逐页长按保存弹窗 */}
      {pdfModalOpen && (
        <div className="modal-overlay" role="dialog" aria-modal="true" data-testid="pdf-export-modal">
          <div className="modal-tip-bar pdf-tip-bar">
            🖨️ A4 1:1 实体比例垫板打印：打印请务必选「100% 实际大小」，微信内可翻页长按每页存相册
          </div>

          <div className="pdf-control-bar">
            <div className="pdf-pitch-tabs">
              <button
                type="button"
                data-testid="pdf-pitch-2.6"
                className={`pdf-pitch-tab ${pdfPitchMm === 2.6 ? 'active' : ''}`}
                onClick={() => setPdfPitchMm(2.6)}
              >
                2.6mm 小豆（主流·52板分块）
              </button>
              <button
                type="button"
                data-testid="pdf-pitch-5"
                className={`pdf-pitch-tab ${pdfPitchMm === 5.0 ? 'active' : ''}`}
                onClick={() => setPdfPitchMm(5.0)}
              >
                5.0mm 大豆（32×44分块）
              </button>
            </div>
            {pdfPlanPreview && (
              <div className="pdf-plan-meta" data-testid="pdf-plan-meta">
                成品约 {pdfPlanPreview.finishedWidthCm}×{pdfPlanPreview.finishedHeightCm} cm · 共{' '}
                {pdfPlanPreview.totalPages} 页（1页总览清单 + {pdfPlanPreview.tiles.length}页分板）
              </div>
            )}
          </div>

          <div className="modal-scroll-body pdf-preview-body">
            {isPdfExporting || !pdfResult ? (
              <div className="pdf-loading-box">
                <span className="btn-spinner" aria-hidden="true" />
                <span>正在按 {pdfPitchMm}mm 实体比例排版 A4 分页图纸...</span>
              </div>
            ) : (
              <div className="pdf-page-stage">
                <div className="pdf-pager-row">
                  <button
                    type="button"
                    data-testid="pdf-prev-page"
                    className="pdf-pager-btn"
                    disabled={pdfActivePageIdx <= 0}
                    onClick={() => setPdfActivePageIdx((p) => Math.max(0, p - 1))}
                  >
                    ‹ 上一页
                  </button>
                  <span className="pdf-page-indicator" data-testid="pdf-page-indicator">
                    {pdfResult.pageTitles[pdfActivePageIdx]}
                  </span>
                  <button
                    type="button"
                    data-testid="pdf-next-page"
                    className="pdf-pager-btn"
                    disabled={pdfActivePageIdx >= pdfResult.pageDataUrls.length - 1}
                    onClick={() =>
                      setPdfActivePageIdx((p) => Math.min(pdfResult.pageDataUrls.length - 1, p + 1))
                    }
                  >
                    下一页 ›
                  </button>
                </div>

                <img
                  src={pdfResult.pageDataUrls[pdfActivePageIdx]}
                  alt={pdfResult.pageTitles[pdfActivePageIdx]}
                  className="modal-long-img pdf-page-img"
                  data-testid="pdf-page-img"
                />
              </div>
            )}
          </div>

          <div className="modal-footer">
            <button
              type="button"
              data-testid="download-pdf-btn"
              className="btn-download-pc"
              disabled={!pdfResult || isPdfExporting}
              onClick={handleDownloadPdfFile}
            >
              {pdfResult
                ? `📥 下载全套 A4 PDF（${pdfResult.plan.totalPages}页）`
                : '正在生成 PDF...'}
            </button>
            <button
              type="button"
              data-testid="close-pdf-modal-btn"
              className="btn-close-modal"
              onClick={() => setPdfModalOpen(false)}
            >
              返回修改
            </button>
          </div>
        </div>
      )}

      {/* 全屏施工长图 Modal（支持微信/闲鱼 WebView 长按保存） */}
      {longImageUrl && (
        <div className="modal-overlay" role="dialog" aria-modal="true" data-testid="long-image-modal">
          <div className="modal-tip-bar">
            📱 手机用户请直接长按下方图片 → 保存到相册（双指放大可看清每格色号）
          </div>
          <div className="modal-scroll-body">
            <img
              src={longImageUrl}
              alt="拼豆高清施工图纸与采购清单"
              className="modal-long-img"
              data-testid="long-image-result"
            />
          </div>
          <div className="modal-footer">
            <button type="button" className="btn-download-pc" onClick={handleDesktopDownload}>
              下载 PNG
            </button>
            <button
              type="button"
              className="btn-modal-pdf-jump"
              onClick={() => {
                setLongImageUrl(null);
                handleOpenPdfModal();
              }}
            >
              🖨️ 导出A4 PDF
            </button>
            <button
              type="button"
              className="btn-close-modal"
              onClick={() => setLongImageUrl(null)}
            >
              返回
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
