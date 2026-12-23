import { getColor, mappedCode } from '../palette';
import type { BeadProject } from '../types';
import type { BeadStatItem } from './buildPrintableLongImage';

export type BeadPitchMm = 2.6 | 5.0;

export interface PrintablePdfTile {
  index: number;
  rowIdx: number;
  colIdx: number;
  label: string;
  xStart: number;
  yStart: number;
  cols: number;
  rows: number;
  beadCount: number;
}

export interface PrintablePdfPlan {
  pitchMm: BeadPitchMm;
  tileMaxCols: number;
  tileMaxRows: number;
  gridColsCount: number;
  gridRowsCount: number;
  tiles: PrintablePdfTile[];
  totalPages: number;
  finishedWidthCm: string;
  finishedHeightCm: string;
}

export interface PrintablePdfResult {
  blob: Blob;
  fileName: string;
  pageDataUrls: string[];
  pageTitles: string[];
  plan: PrintablePdfPlan;
}

// A4 物理尺寸（毫米）与 PDF 点尺寸（1 inch = 25.4mm = 72pt）
const A4_WIDTH_MM = 210;
const A4_HEIGHT_MM = 297;
const MM_TO_PT = 72 / 25.4;
const A4_WIDTH_PT = Number((A4_WIDTH_MM * MM_TO_PT).toFixed(2)); // 595.28
const A4_HEIGHT_PT = Number((A4_HEIGHT_MM * MM_TO_PT).toFixed(2)); // 841.89

// 采用 300 DPI 真激光印刷级分辨率（单页 2480×3508px），确保 2.6mm 格内色号打印到 A4 纸清晰锐利
const RENDER_DPI = 300;
const PX_PER_MM = RENDER_DPI / 25.4;
const DPI_SCALE = RENDER_DPI / 216;
const A4_WIDTH_PX = Math.round(A4_WIDTH_MM * PX_PER_MM); // 2480
const A4_HEIGHT_PX = Math.round(A4_HEIGHT_MM * PX_PER_MM); // 3508
const sc = (v: number): number => Math.round(v * DPI_SCALE);

const FONT_STACK = '"PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif';
const NUM_FONT_STACK = '"DIN Alternate", "SF Pro Text", "Segoe UI", monospace';

function luminance(rgb: [number, number, number]): number {
  return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2];
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

/**
 * 计算 A4 1:1 实体比例分页方案：
 * - 2.6mm 小豆：按 52×52 标准透明拼豆大板边界（135.2mm×135.2mm）分页，每页正好对应 1 块实体板；
 * - 5.0mm 大豆：按 32×44 格（160mm×220mm）分页，完整落入 A4 打印安全区。
 * 自动跳过纯空白（0 颗豆）的分块以节省打印纸张。
 */
export function computePrintablePdfPlan(
  project: BeadProject,
  pitchMm: BeadPitchMm = 2.6,
): PrintablePdfPlan {
  const tileMaxCols = pitchMm <= 3 ? Math.max(1, project.boardSettings.boardWidth || 52) : 32;
  const tileMaxRows = pitchMm <= 3 ? Math.max(1, project.boardSettings.boardHeight || 52) : 44;
  const gridColsCount = Math.max(1, Math.ceil(project.width / tileMaxCols));
  const gridRowsCount = Math.max(1, Math.ceil(project.height / tileMaxRows));

  const tiles: PrintablePdfTile[] = [];
  for (let r = 0; r < gridRowsCount; r += 1) {
    const yStart = r * tileMaxRows;
    const rows = Math.min(tileMaxRows, project.height - yStart);
    for (let c = 0; c < gridColsCount; c += 1) {
      const xStart = c * tileMaxCols;
      const cols = Math.min(tileMaxCols, project.width - xStart);
      let beadCount = 0;
      for (let dy = 0; dy < rows; dy += 1) {
        const rowOff = (yStart + dy) * project.width + xStart;
        for (let dx = 0; dx < cols; dx += 1) {
          if (project.cells[rowOff + dx]) beadCount += 1;
        }
      }
      if (beadCount === 0) continue;
      const rowLetter = String.fromCharCode(65 + (r % 26));
      tiles.push({
        index: tiles.length + 1,
        rowIdx: r,
        colIdx: c,
        label: `${rowLetter}${c + 1}`,
        xStart,
        yStart,
        cols,
        rows,
        beadCount,
      });
    }
  }

  // 兜底：极端空图保留第 1 块避免 0 页
  if (tiles.length === 0) {
    tiles.push({
      index: 1,
      rowIdx: 0,
      colIdx: 0,
      label: 'A1',
      xStart: 0,
      yStart: 0,
      cols: Math.min(tileMaxCols, project.width),
      rows: Math.min(tileMaxRows, project.height),
      beadCount: 0,
    });
  }

  return {
    pitchMm,
    tileMaxCols,
    tileMaxRows,
    gridColsCount,
    gridRowsCount,
    tiles,
    totalPages: 1 + tiles.length,
    finishedWidthCm: ((project.width * pitchMm) / 10).toFixed(1),
    finishedHeightCm: ((project.height * pitchMm) / 10).toFixed(1),
  };
}

/** 绘制页面底部的 50.0mm 物理校准标尺（打印防缩放核心校验） */
function drawCalibrationRuler(
  ctx: CanvasRenderingContext2D,
  leftPx: number,
  topPx: number,
  pitchMm: BeadPitchMm,
): void {
  const rulerMm = 50;
  const rulerPx = rulerMm * PX_PER_MM;

  ctx.save();
  ctx.strokeStyle = '#1E1916';
  ctx.fillStyle = '#1E1916';
  ctx.lineWidth = 2.2 * DPI_SCALE;

  // 主横线
  ctx.beginPath();
  ctx.moveTo(leftPx, topPx);
  ctx.lineTo(leftPx + rulerPx, topPx);
  ctx.stroke();

  // 毫米与厘米刻度线
  for (let mm = 0; mm <= rulerMm; mm += 1) {
    const x = leftPx + mm * PX_PER_MM;
    const isCm = mm % 10 === 0;
    const isHalfCm = !isCm && mm % 5 === 0;
    const tickH = sc(isCm ? 22 : isHalfCm ? 15 : 9);
    ctx.lineWidth = (isCm ? 2.2 : 1.2) * DPI_SCALE;
    ctx.beginPath();
    ctx.moveTo(x, topPx);
    ctx.lineTo(x, topPx + tickH);
    ctx.stroke();

    if (isCm) {
      ctx.font = `700 ${sc(18)}px ${NUM_FONT_STACK}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      ctx.fillText(`${mm / 10}`, x, topPx + sc(25));
    }
  }

  ctx.font = `700 ${sc(20)}px ${FONT_STACK}`;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.fillStyle = '#A82E14';
  ctx.fillText(
    `← 5.0 cm 实物校准尺（${pitchMm}mm豆 1:1 打印：请务必选“100% 实际大小”，勿勾选缩放适配）`,
    leftPx + rulerPx + sc(18),
    topPx + sc(14),
  );
  ctx.restore();
}

/** 渲染第 1 页：总览封面 + 拟真成品对照 + 分板拼接地图 + 全量豆子采购清单 */
function renderCoverPageCanvas(
  project: BeadProject,
  stats: BeadStatItem[],
  brandLabel: string,
  plan: PrintablePdfPlan,
  realisticPreviewCanvas?: HTMLCanvasElement | null,
): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  canvas.width = A4_WIDTH_PX;
  canvas.height = A4_HEIGHT_PX;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('无法创建 A4 封面 Canvas');

  ctx.fillStyle = '#FFFFFF';
  ctx.fillRect(0, 0, A4_WIDTH_PX, A4_HEIGHT_PX);

  const marginX = Math.round(14 * PX_PER_MM);
  const contentW = A4_WIDTH_PX - marginX * 2;
  const totalBeads = stats.reduce((acc, s) => acc + s.count, 0);

  // 1. 顶部标题横幅
  ctx.fillStyle = '#231F1D';
  ctx.font = `800 ${sc(44)}px ${FONT_STACK}`;
  ctx.fillText(
    `拼豆 A4 1:1 垫板打印图纸 · ${brandLabel}色卡`,
    marginX,
    Math.round(20 * PX_PER_MM),
  );

  ctx.fillStyle = '#6E655E';
  ctx.font = `700 ${sc(25)}px ${FONT_STACK}`;
  ctx.fillText(
    `规格 ${project.width}×${project.height} 格  |  ${plan.pitchMm}mm 豆成品约 ${plan.finishedWidthCm}×${plan.finishedHeightCm} cm  |  共 ${stats.length} 色 · ${totalBeads} 颗  |  全套 ${plan.totalPages} 页`,
    marginX,
    Math.round(27.5 * PX_PER_MM),
  );

  ctx.strokeStyle = '#E6DDD0';
  ctx.lineWidth = 3 * DPI_SCALE;
  ctx.beginPath();
  ctx.moveTo(marginX, Math.round(32 * PX_PER_MM));
  ctx.lineTo(A4_WIDTH_PX - marginX, Math.round(32 * PX_PER_MM));
  ctx.stroke();

  // 2. 中上部双栏：左栏拟真成品参考图 + 右栏分板拼接导航图 & 打印提醒
  const topBlockY = Math.round(36 * PX_PER_MM);
  const topBlockH = Math.round(88 * PX_PER_MM);
  const leftBoxW = Math.round(contentW * 0.54);
  const gapX = Math.round(6 * PX_PER_MM);
  const rightBoxX = marginX + leftBoxW + gapX;
  const rightBoxW = contentW - leftBoxW - gapX;

  // 左栏底框
  ctx.fillStyle = '#FAF7F2';
  drawRoundedRect(ctx, marginX, topBlockY, leftBoxW, topBlockH, sc(18));
  ctx.fill();
  ctx.strokeStyle = '#DFD5C7';
  ctx.lineWidth = 2 * DPI_SCALE;
  ctx.stroke();

  ctx.fillStyle = '#574C43';
  ctx.font = `700 ${sc(22)}px ${FONT_STACK}`;
  ctx.fillText('拟真成品对照图', marginX + sc(22), topBlockY + sc(36));

  if (realisticPreviewCanvas && realisticPreviewCanvas.width > 0) {
    const innerPad = sc(24);
    const availW = leftBoxW - innerPad * 2;
    const availH = topBlockH - sc(56) - innerPad;
    const ratio = Math.min(availW / realisticPreviewCanvas.width, availH / realisticPreviewCanvas.height);
    const dw = Math.round(realisticPreviewCanvas.width * ratio);
    const dh = Math.round(realisticPreviewCanvas.height * ratio);
    const dx = marginX + Math.round((leftBoxW - dw) / 2);
    const dy = topBlockY + sc(50) + Math.round((availH - dh) / 2);
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(realisticPreviewCanvas, dx, dy, dw, dh);
  }

  // 右栏上半：分板拼接定位图
  const mapH = Math.round(topBlockH * 0.62);
  ctx.fillStyle = '#FAF7F2';
  drawRoundedRect(ctx, rightBoxX, topBlockY, rightBoxW, mapH, sc(18));
  ctx.fill();
  ctx.strokeStyle = '#DFD5C7';
  ctx.lineWidth = 2 * DPI_SCALE;
  ctx.stroke();

  ctx.fillStyle = '#231F1D';
  ctx.font = `700 ${sc(22)}px ${FONT_STACK}`;
  ctx.fillText(`分板拼接地图（共 ${plan.tiles.length} 块）`, rightBoxX + sc(20), topBlockY + sc(34));

  const mapPad = sc(24);
  const mapAreaW = rightBoxW - mapPad * 2;
  const mapAreaH = mapH - sc(58) - mapPad;
  const cellW = Math.min(
    mapAreaW / plan.gridColsCount,
    mapAreaH / plan.gridRowsCount,
    sc(180),
  );
  const mapDrawW = cellW * plan.gridColsCount;
  const mapDrawH = cellW * plan.gridRowsCount;
  const mapStartX = rightBoxX + Math.round((rightBoxW - mapDrawW) / 2);
  const mapStartY = topBlockY + sc(48) + Math.round((mapAreaH - mapDrawH) / 2);

  const tileByCoord = new Map<string, PrintablePdfTile>();
  for (const t of plan.tiles) tileByCoord.set(`${t.rowIdx}:${t.colIdx}`, t);

  for (let r = 0; r < plan.gridRowsCount; r += 1) {
    for (let c = 0; c < plan.gridColsCount; c += 1) {
      const tx = mapStartX + c * cellW;
      const ty = mapStartY + r * cellW;
      const tile = tileByCoord.get(`${r}:${c}`);
      const inset = sc(3);
      ctx.fillStyle = tile ? '#FFF3E8' : '#F3EFEA';
      ctx.fillRect(tx + inset, ty + inset, cellW - inset * 2, cellW - inset * 2);
      ctx.strokeStyle = tile ? '#E85D3F' : '#D4CBC0';
      ctx.lineWidth = (tile ? 2.4 : 1.4) * DPI_SCALE;
      ctx.strokeRect(tx + inset, ty + inset, cellW - inset * 2, cellW - inset * 2);

      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      if (tile) {
        ctx.fillStyle = '#B83318';
        ctx.font = `800 ${Math.min(sc(26), Math.max(sc(16), Math.round(cellW * 0.28)))}px ${NUM_FONT_STACK}`;
        ctx.fillText(tile.label, tx + cellW / 2, ty + cellW * 0.42);
        ctx.fillStyle = '#6E655E';
        ctx.font = `700 ${Math.min(sc(18), Math.max(sc(12), Math.round(cellW * 0.19)))}px ${FONT_STACK}`;
        ctx.fillText(`第${tile.index + 1}页`, tx + cellW / 2, ty + cellW * 0.72);
      } else {
        ctx.fillStyle = '#A89F96';
        ctx.font = `600 ${sc(15)}px ${FONT_STACK}`;
        ctx.fillText('空', tx + cellW / 2, ty + cellW / 2);
      }
      ctx.textAlign = 'left';
      ctx.textBaseline = 'alphabetic';
    }
  }

  // 右栏下半：打印与垫板贴士
  const tipY = topBlockY + mapH + sc(14);
  const tipH = topBlockH - mapH - sc(14);
  ctx.fillStyle = '#FFF6E8';
  drawRoundedRect(ctx, rightBoxX, tipY, rightBoxW, tipH, sc(16));
  ctx.fill();
  ctx.strokeStyle = '#F0C78A';
  ctx.lineWidth = 2 * DPI_SCALE;
  ctx.stroke();

  ctx.fillStyle = '#9C4212';
  ctx.font = `800 ${sc(22)}px ${FONT_STACK}`;
  ctx.fillText('🖨️ 1:1 透明钉板垫底指南', rightBoxX + sc(20), tipY + sc(36));

  const tips = [
    '1. 打印缩放必须选「100% / 实际大小」',
    '2. 用尺子核对每页底部 5.0cm 校准标尺',
    '3. 沿黑色细虚线裁剪后直接垫在透明板下',
    '4. 坐标与 10 格加深线已对齐全局行/列号',
  ];
  ctx.fillStyle = '#574330';
  ctx.font = `600 ${sc(19)}px ${FONT_STACK}`;
  tips.forEach((line, idx) => {
    ctx.fillText(line, rightBoxX + sc(20), tipY + sc(72 + idx * 34), rightBoxW - sc(36));
  });

  // 3. 下半区：全量豆子色号采购清单（自适应 3 列或 4 列，确保多色不溢出）
  const listTopY = topBlockY + topBlockH + Math.round(8 * PX_PER_MM);
  ctx.fillStyle = '#231F1D';
  ctx.font = `800 ${sc(30)}px ${FONT_STACK}`;
  ctx.fillText('豆子色号备料采购清单（按用量从高到低）：', marginX, listTopY);

  const sortedStats = [...stats]
    .filter((s) => s.count > 0)
    .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code));

  const cols = sortedStats.length > 36 ? 4 : 3;
  const footerReserveY = A4_HEIGHT_PX - Math.round(16 * PX_PER_MM);
  const availListH = footerReserveY - (listTopY + sc(24));
  const rowsCount = Math.max(1, Math.ceil(sortedStats.length / cols));
  const rowGap = sc(sortedStats.length > 36 ? 10 : 14);
  const maxCardH = Math.min(sc(64), Math.floor((availListH - rowGap * (rowsCount - 1)) / rowsCount));
  const cardH = Math.max(sc(38), maxCardH);
  const colGap = sc(18);
  const colW = (contentW - colGap * (cols - 1)) / cols;
  const swatchSize = Math.min(sc(34), Math.max(sc(22), Math.round(cardH * 0.56)));
  const codeFont = Math.min(sc(25), Math.max(sc(18), Math.round(cardH * 0.42)));
  const countFont = Math.min(sc(22), Math.max(sc(16), Math.round(cardH * 0.37)));

  sortedStats.forEach((item, idx) => {
    const r = Math.floor(idx / cols);
    const c = idx % cols;
    const x = marginX + c * (colW + colGap);
    const y = listTopY + sc(24) + r * (cardH + rowGap);
    if (y + cardH > footerReserveY + sc(6)) return;

    ctx.fillStyle = '#FAF7F2';
    drawRoundedRect(ctx, x, y, colW, cardH, sc(11));
    ctx.fill();
    ctx.strokeStyle = '#E6DDD0';
    ctx.lineWidth = 1.6 * DPI_SCALE;
    ctx.stroke();

    const sx = x + sc(14);
    const sy = y + Math.round((cardH - swatchSize) / 2);
    ctx.fillStyle = item.hex;
    drawRoundedRect(ctx, sx, sy, swatchSize, swatchSize, sc(7));
    ctx.fill();
    ctx.strokeStyle = '#C9BFB2';
    ctx.lineWidth = 1.5 * DPI_SCALE;
    ctx.stroke();

    const midY = y + cardH / 2;
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#231F1D';
    ctx.font = `800 ${codeFont}px ${NUM_FONT_STACK}`;
    ctx.fillText(item.code, sx + swatchSize + sc(12), midY);

    ctx.fillStyle = '#574C43';
    ctx.font = `700 ${countFont}px ${FONT_STACK}`;
    ctx.textAlign = 'right';
    ctx.fillText(`× ${item.count} 颗`, x + colW - sc(14), midY);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'alphabetic';
  });

  // 页脚页码
  ctx.fillStyle = '#8C8178';
  ctx.font = `600 ${sc(19)}px ${FONT_STACK}`;
  ctx.textAlign = 'center';
  ctx.fillText(
    `第 1 / ${plan.totalPages} 页 · 总览与采购清单 · 拼豆图纸定制工坊 (300 DPI)`,
    A4_WIDTH_PX / 2,
    A4_HEIGHT_PX - Math.round(7.5 * PX_PER_MM),
  );
  ctx.textAlign = 'left';

  return canvas;
}

/** 渲染单页 1:1 物理尺寸施工分板（毫米级精度 + 全局坐标 + 裁切对准十字 + 5cm 校准尺） */
function renderTilePageCanvas(
  project: BeadProject,
  tile: PrintablePdfTile,
  brandLabel: string,
  plan: PrintablePdfPlan,
): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  canvas.width = A4_WIDTH_PX;
  canvas.height = A4_HEIGHT_PX;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('无法创建 A4 分板 Canvas');

  ctx.fillStyle = '#FFFFFF';
  ctx.fillRect(0, 0, A4_WIDTH_PX, A4_HEIGHT_PX);

  const marginX = Math.round(12 * PX_PER_MM);
  const pageNumber = tile.index + 1;
  const xEnd = tile.xStart + tile.cols;
  const yEnd = tile.yStart + tile.rows;

  // 1. 页眉信息
  ctx.fillStyle = '#231F1D';
  ctx.font = `800 ${sc(34)}px ${FONT_STACK}`;
  ctx.fillText(
    `分板 ${tile.label}  ·  ${brandLabel}色卡 (${plan.pitchMm}mm 1:1 实体比例)`,
    marginX,
    Math.round(15 * PX_PER_MM),
  );

  ctx.fillStyle = '#6E655E';
  ctx.font = `700 ${sc(22)}px ${FONT_STACK}`;
  ctx.fillText(
    `全局列 ${tile.xStart + 1}–${xEnd} / 行 ${tile.yStart + 1}–${yEnd}  ·  本板 ${tile.cols}×${tile.rows} 格 (${tile.beadCount} 颗豆)`,
    marginX,
    Math.round(21.5 * PX_PER_MM),
  );

  ctx.fillStyle = '#B83318';
  ctx.font = `800 ${sc(24)}px ${NUM_FONT_STACK}`;
  ctx.textAlign = 'right';
  ctx.fillText(
    `P${pageNumber} / ${plan.totalPages}`,
    A4_WIDTH_PX - marginX,
    Math.round(15.5 * PX_PER_MM),
  );
  ctx.textAlign = 'left';

  ctx.strokeStyle = '#E6DDD0';
  ctx.lineWidth = 2.5 * DPI_SCALE;
  ctx.beginPath();
  ctx.moveTo(marginX, Math.round(25 * PX_PER_MM));
  ctx.lineTo(A4_WIDTH_PX - marginX, Math.round(25 * PX_PER_MM));
  ctx.stroke();

  // 2. 严格 1:1 物理尺寸像素格计算（cellPx = pitchMm * PX_PER_MM，300 DPI 下 2.6mm ≈ 30.7px，绝不做拉伸拟合）
  const cellPx = plan.pitchMm * PX_PER_MM;
  const coordBandPx = Math.round(Math.max(sc(24), Math.min(sc(38), cellPx * 1.15)));
  const gridW = tile.cols * cellPx;
  const gridH = tile.rows * cellPx;

  // 在主体可用区域居中放置网格（保持 1:1 绝对尺寸）
  const bodyTopPx = Math.round(30 * PX_PER_MM);
  const bodyBottomPx = A4_HEIGHT_PX - Math.round(24 * PX_PER_MM);
  const gridLeft = Math.round((A4_WIDTH_PX - gridW) / 2);
  const gridTop = Math.round(bodyTopPx + Math.max(coordBandPx + sc(10), (bodyBottomPx - bodyTopPx - gridH) / 2));

  // 3. 绘制四角延伸裁切与拼板对齐十字线
  ctx.save();
  ctx.strokeStyle = '#8C8178';
  ctx.lineWidth = 1.4 * DPI_SCALE;
  ctx.setLineDash([sc(8), sc(6)]);
  const cropLen = Math.round(7 * PX_PER_MM);
  const corners: Array<[number, number, number, number]> = [
    [gridLeft, gridTop, -1, -1],
    [gridLeft + gridW, gridTop, 1, -1],
    [gridLeft, gridTop + gridH, -1, 1],
    [gridLeft + gridW, gridTop + gridH, 1, 1],
  ];
  for (const [cx, cy, sx, sy] of corners) {
    ctx.beginPath();
    ctx.moveTo(cx + sx * (coordBandPx + sc(4)), cy);
    ctx.lineTo(cx + sx * (coordBandPx + cropLen), cy);
    ctx.moveTo(cx, cy + sy * (coordBandPx + sc(4)));
    ctx.lineTo(cx, cy + sy * (coordBandPx + cropLen));
    ctx.stroke();
  }
  ctx.restore();

  // 4. 绘制四周全局真实坐标轴（10 的倍数橙红高亮）
  ctx.save();
  const baseCoordFont = Math.max(sc(9), Math.min(sc(16), Math.floor(cellPx * 0.44)));
  const tenCoordFont = Math.min(sc(18), Math.round(baseCoordFont * 1.15));
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';

  const drawCoord = (rx: number, ry: number, rw: number, rh: number, num: number) => {
    const isTen = num % 10 === 0;
    const isFive = !isTen && num % 5 === 0;
    ctx.fillStyle = isTen ? '#FDE2C4' : isFive ? '#EFE7DD' : '#F9F6F1';
    ctx.fillRect(rx, ry, rw, rh);
    ctx.strokeStyle = isTen ? '#E59854' : '#DED5C8';
    ctx.lineWidth = (isTen ? 1.2 : 0.7) * DPI_SCALE;
    ctx.strokeRect(rx, ry, rw, rh);
    ctx.fillStyle = isTen ? '#A82E14' : isFive ? '#4A4038' : '#7A6F66';
    ctx.font = `${isTen ? 800 : isFive ? 700 : 600} ${isTen ? tenCoordFont : baseCoordFont}px ${NUM_FONT_STACK}`;
    ctx.fillText(String(num), rx + rw / 2, ry + rh / 2 + 0.5, rw - 2);
  };

  for (let dx = 0; dx < tile.cols; dx += 1) {
    const globalCol = tile.xStart + dx + 1;
    const left = gridLeft + dx * cellPx;
    drawCoord(left, gridTop - coordBandPx, cellPx, coordBandPx, globalCol);
    drawCoord(left, gridTop + gridH, cellPx, coordBandPx, globalCol);
  }
  for (let dy = 0; dy < tile.rows; dy += 1) {
    const globalRow = tile.yStart + dy + 1;
    const top = gridTop + dy * cellPx;
    drawCoord(gridLeft - coordBandPx, top, coordBandPx, cellPx, globalRow);
    drawCoord(gridLeft + gridW, top, coordBandPx, cellPx, globalRow);
  }
  ctx.restore();

  // 5. 绘制网格色块与单格清晰色号（300 DPI 下大号高对比字体，纸面印刷清晰易读）
  const tileColorCounts = new Map<string, { code: string; hex: string; count: number }>();
  for (let dy = 0; dy < tile.rows; dy += 1) {
    const gy = tile.yStart + dy;
    const top = gridTop + dy * cellPx;
    for (let dx = 0; dx < tile.cols; dx += 1) {
      const gx = tile.xStart + dx;
      const left = gridLeft + dx * cellPx;
      const color = getColor(project.cells[gy * project.width + gx]);

      if (color) {
        const codeText = mappedCode(color, project.activeBrand);
        const bucket = tileColorCounts.get(color.id) ?? { code: codeText, hex: color.hex, count: 0 };
        bucket.count += 1;
        tileColorCounts.set(color.id, bucket);

        ctx.fillStyle = color.hex;
        ctx.fillRect(left, top, cellPx, cellPx);

        const factor = codeText.length >= 4 ? 0.36 : 0.46;
        const codeFontSize = Math.min(sc(18), Math.max(sc(9), Math.floor(cellPx * factor)));
        ctx.fillStyle = luminance(color.rgb) < 130 ? '#FFFFFF' : '#161210';
        ctx.font = `800 ${codeFontSize}px ${NUM_FONT_STACK}`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(codeText, left + cellPx / 2, top + cellPx / 2 + 0.5, cellPx - 2);
        ctx.strokeStyle = 'rgba(110, 98, 88, 0.38)';
      } else {
        ctx.fillStyle = '#FFFFFF';
        ctx.fillRect(left, top, cellPx, cellPx);
        ctx.strokeStyle = 'rgba(180, 170, 158, 0.28)';
      }
      ctx.lineWidth = 0.7 * DPI_SCALE;
      ctx.strokeRect(left, top, cellPx, cellPx);
    }
  }
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';

  // 6. 全局 10 格加深辅助线 + 52 格大板红线
  ctx.save();
  const boardW = Math.max(1, project.boardSettings.boardWidth || 52);
  const boardH = Math.max(1, project.boardSettings.boardHeight || 52);

  ctx.strokeStyle = 'rgba(35, 31, 29, 0.82)';
  ctx.lineWidth = 2.0 * DPI_SCALE;
  for (let dx = 1; dx < tile.cols; dx += 1) {
    const gCol = tile.xStart + dx;
    if (gCol % 10 === 0 && gCol % boardW !== 0) {
      const px = gridLeft + dx * cellPx;
      ctx.beginPath();
      ctx.moveTo(px, gridTop);
      ctx.lineTo(px, gridTop + gridH);
      ctx.stroke();
    }
  }
  for (let dy = 1; dy < tile.rows; dy += 1) {
    const gRow = tile.yStart + dy;
    if (gRow % 10 === 0 && gRow % boardH !== 0) {
      const py = gridTop + dy * cellPx;
      ctx.beginPath();
      ctx.moveTo(gridLeft, py);
      ctx.lineTo(gridLeft + gridW, py);
      ctx.stroke();
    }
  }

  ctx.strokeStyle = 'rgba(232, 93, 63, 0.92)';
  ctx.lineWidth = 3.0 * DPI_SCALE;
  for (let dx = 1; dx < tile.cols; dx += 1) {
    if ((tile.xStart + dx) % boardW === 0) {
      const px = gridLeft + dx * cellPx;
      ctx.beginPath();
      ctx.moveTo(px, gridTop);
      ctx.lineTo(px, gridTop + gridH);
      ctx.stroke();
    }
  }
  for (let dy = 1; dy < tile.rows; dy += 1) {
    if ((tile.yStart + dy) % boardH === 0) {
      const py = gridTop + dy * cellPx;
      ctx.beginPath();
      ctx.moveTo(gridLeft, py);
      ctx.lineTo(gridLeft + gridW, py);
      ctx.stroke();
    }
  }

  // 外框加粗
  ctx.strokeStyle = '#1E1916';
  ctx.lineWidth = 2.4 * DPI_SCALE;
  ctx.strokeRect(gridLeft, gridTop, gridW, gridH);
  ctx.restore();

  // 7. 本板主要色号迷你条（方便当前板备料）
  const topTileColors = [...tileColorCounts.values()]
    .sort((a, b) => b.count - a.count)
    .slice(0, 7);
  if (topTileColors.length > 0) {
    const stripY = A4_HEIGHT_PX - Math.round(21.5 * PX_PER_MM);
    let cursorX = marginX;
    ctx.fillStyle = '#6E655E';
    ctx.font = `700 ${sc(18)}px ${FONT_STACK}`;
    ctx.fillText('本板主色:', cursorX, stripY + sc(14));
    cursorX += sc(94);
    for (const item of topTileColors) {
      if (cursorX > A4_WIDTH_PX - marginX - sc(150)) break;
      ctx.fillStyle = item.hex;
      ctx.fillRect(cursorX, stripY - sc(2), sc(20), sc(20));
      ctx.strokeStyle = '#B8AEA2';
      ctx.lineWidth = 1 * DPI_SCALE;
      ctx.strokeRect(cursorX, stripY - sc(2), sc(20), sc(20));
      ctx.fillStyle = '#231F1D';
      ctx.font = `700 ${sc(18)}px ${NUM_FONT_STACK}`;
      const label = `${item.code}×${item.count}`;
      ctx.fillText(label, cursorX + sc(26), stripY + sc(14));
      cursorX += sc(26) + ctx.measureText(label).width + sc(18);
    }
  }

  // 8. 底部严格 50.0mm 实物校准标尺
  drawCalibrationRuler(
    ctx,
    marginX,
    A4_HEIGHT_PX - Math.round(13.5 * PX_PER_MM),
    plan.pitchMm,
  );

  return canvas;
}

function dataUrlToUint8Array(dataUrl: string): Uint8Array {
  const base64 = dataUrl.split(',')[1] ?? '';
  const bin = atob(base64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes;
}

/**
 * 零依赖 PDF 1.4 标准打包器：将多页 A4 高清 JPEG 图像精确封装为 595.28×841.89 pt（210×297mm）标准 PDF Blob
 */
function packJpegPagesToPdf(
  jpegPages: Array<{ bytes: Uint8Array; width: number; height: number }>,
): Blob {
  const encoder = new TextEncoder();
  const chunks: Uint8Array[] = [];
  let offset = 0;

  const pushBytes = (bytes: Uint8Array) => {
    chunks.push(bytes);
    offset += bytes.length;
  };
  const pushStr = (text: string) => {
    pushBytes(encoder.encode(text));
  };

  // PDF 1.4 文件头与标准二进制标记注释
  pushBytes(new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x34, 0x0a, 0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a]));

  const pageCount = jpegPages.length;
  const totalObjects = 2 + pageCount * 3;
  const offsets = new Int32Array(totalObjects + 1);

  // Object 1: Catalog
  offsets[1] = offset;
  pushStr('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n');

  // Object 2: Pages
  const kidsRefs = jpegPages.map((_, i) => `${3 + i * 3} 0 R`).join(' ');
  offsets[2] = offset;
  pushStr(`2 0 obj\n<< /Type /Pages /Kids [${kidsRefs}] /Count ${pageCount} >>\nendobj\n`);

  // 每页 3 个对象：Page、Image XObject、Content Stream
  for (let i = 0; i < pageCount; i += 1) {
    const page = jpegPages[i];
    const pageObjId = 3 + i * 3;
    const imgObjId = pageObjId + 1;
    const contentObjId = pageObjId + 2;

    offsets[pageObjId] = offset;
    pushStr(
      `${pageObjId} 0 obj\n` +
        `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${A4_WIDTH_PT} ${A4_HEIGHT_PT}] ` +
        `/Resources << /XObject << /Im0 ${imgObjId} 0 R >> >> /Contents ${contentObjId} 0 R >>\n` +
        `endobj\n`,
    );

    offsets[imgObjId] = offset;
    pushStr(
      `${imgObjId} 0 obj\n` +
        `<< /Type /XObject /Subtype /Image /Width ${page.width} /Height ${page.height} ` +
        `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${page.bytes.length} >>\n` +
        `stream\n`,
    );
    pushBytes(page.bytes);
    pushStr('\nendstream\nendobj\n');

    const streamText = `q\n${A4_WIDTH_PT} 0 0 ${A4_HEIGHT_PT} 0 0 cm\n/Im0 Do\nQ\n`;
    const streamBytes = encoder.encode(streamText);
    offsets[contentObjId] = offset;
    pushStr(`${contentObjId} 0 obj\n<< /Length ${streamBytes.length} >>\nstream\n`);
    pushBytes(streamBytes);
    pushStr('endstream\nendobj\n');
  }

  // 标准交叉引用表 xref
  const xrefOffset = offset;
  pushStr(`xref\n0 ${totalObjects + 1}\n`);
  pushStr('0000000000 65535 f \n');
  for (let id = 1; id <= totalObjects; id += 1) {
    const padded = String(offsets[id]).padStart(10, '0');
    pushStr(`${padded} 00000 n \n`);
  }

  pushStr(
    `trailer\n<< /Size ${totalObjects + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`,
  );

  return new Blob(chunks as BlobPart[], { type: 'application/pdf' });
}

/**
 * 生成 A4 1:1 实体比例分页打印 PDF（同时返回各页高清预览图 DataURL，支持移动端 WebView 逐页长按保存）
 */
export function buildPrintablePdf(
  project: BeadProject,
  stats: BeadStatItem[],
  meta: { brandLabel: string; pitchMm: BeadPitchMm },
  realisticPreviewCanvas?: HTMLCanvasElement | null,
): PrintablePdfResult {
  const plan = computePrintablePdfPlan(project, meta.pitchMm);
  const pageDataUrls: string[] = [];
  const pageTitles: string[] = [];
  const jpegPages: Array<{ bytes: Uint8Array; width: number; height: number }> = [];

  // 第 1 页：总览封面与备料清单
  const coverCanvas = renderCoverPageCanvas(
    project,
    stats,
    meta.brandLabel,
    plan,
    realisticPreviewCanvas,
  );
  const coverUrl = coverCanvas.toDataURL('image/jpeg', 0.94);
  pageDataUrls.push(coverUrl);
  pageTitles.push(`第 1/${plan.totalPages} 页 · 总览与备料清单`);
  jpegPages.push({
    bytes: dataUrlToUint8Array(coverUrl),
    width: coverCanvas.width,
    height: coverCanvas.height,
  });

  // 第 2..N 页：各分板 1:1 实体比例图纸
  for (const tile of plan.tiles) {
    const tileCanvas = renderTilePageCanvas(project, tile, meta.brandLabel, plan);
    const tileUrl = tileCanvas.toDataURL('image/jpeg', 0.94);
    pageDataUrls.push(tileUrl);
    pageTitles.push(
      `第 ${tile.index + 1}/${plan.totalPages} 页 · 分板 ${tile.label}（${tile.cols}×${tile.rows}）`,
    );
    jpegPages.push({
      bytes: dataUrlToUint8Array(tileUrl),
      width: tileCanvas.width,
      height: tileCanvas.height,
    });
  }

  const blob = packJpegPagesToPdf(jpegPages);
  const pitchTag = meta.pitchMm === 5 ? '5mm大豆' : '2.6mm小豆';
  const fileName = `拼豆A4_1比1打印_${meta.brandLabel}_${project.width}x${project.height}_${pitchTag}.pdf`;

  return {
    blob,
    fileName,
    pageDataUrls,
    pageTitles,
    plan,
  };
}
