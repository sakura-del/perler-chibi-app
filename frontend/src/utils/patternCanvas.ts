import { getColor, mappedCode } from '../palette';
import type { BeadProject } from '../types';

export interface PatternRenderOptions {
  cellSize?: number;
  showColorCodes?: boolean;
  showCoordinates?: boolean;
  showGuideLines?: boolean;
}

function luminance(rgb: [number, number, number]): number {
  return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2];
}

/**
 * 将拼豆图纸渲染到指定 Canvas 上（包含 10 倍数坐标高亮、每 10 格次级加深辅助线、52x52 大板红线）
 */
export function drawPatternToCanvas(
  canvas: HTMLCanvasElement,
  project: BeadProject,
  options: PatternRenderOptions = {},
): void {
  const showColorCodes = options.showColorCodes ?? true;
  const showCoordinates = options.showCoordinates ?? true;
  const showGuideLines = options.showGuideLines ?? true;

  // 根据网格规模自适应单元格像素尺寸：104x104 使用 20px（约 2124x2124）确保放大400%依然锐利可读
  const defaultCellSize =
    project.width > 160 || project.height > 160
      ? 14
      : project.width > 112 || project.height > 112
        ? 16
        : project.width > 60 || project.height > 60
          ? 20
          : 24;
  const cellSize = options.cellSize ?? defaultCellSize;
  const coordBand = showCoordinates ? Math.max(24, Math.round(cellSize * 1.15)) : 0;

  const gridWidth = project.width * cellSize;
  const gridHeight = project.height * cellSize;
  const totalWidth = gridWidth + coordBand * 2;
  const totalHeight = gridHeight + coordBand * 2;

  canvas.width = totalWidth;
  canvas.height = totalHeight;

  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  ctx.fillStyle = '#FFFFFF';
  ctx.fillRect(0, 0, totalWidth, totalHeight);

  const gridLeft = coordBand;
  const gridTop = coordBand;

  // 1. 绘制四周坐标轴刻度带（10 的倍数高亮加粗，5 的倍数次级区分）
  if (showCoordinates && coordBand > 0) {
    ctx.save();
    const baseFontSize = Math.max(8, Math.min(11, Math.floor(cellSize * 0.44)));
    const tenFontSize = Math.min(13, Math.round(baseFontSize * 1.18));
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    const drawCoordCell = (
      rx: number,
      ry: number,
      rw: number,
      rh: number,
      num: number,
    ) => {
      const isTen = num % 10 === 0;
      const isFive = !isTen && num % 5 === 0;
      ctx.fillStyle = isTen ? '#FDE2C4' : isFive ? '#EFE7DD' : '#F9F6F1';
      ctx.fillRect(rx, ry, rw, rh);
      ctx.strokeStyle = isTen ? '#E59854' : '#DED5C8';
      ctx.lineWidth = isTen ? 1.1 : 0.7;
      ctx.strokeRect(rx, ry, rw, rh);

      ctx.fillStyle = isTen ? '#A82E14' : isFive ? '#4A4038' : '#7A6F66';
      ctx.font = `${isTen ? 800 : isFive ? 700 : 600} ${isTen ? tenFontSize : baseFontSize}px "DIN Alternate", "SF Pro Text", "Segoe UI", system-ui, sans-serif`;
      ctx.fillText(String(num), rx + rw / 2, ry + rh / 2 + 0.3, rw - 2);
    };

    for (let x = 0; x < project.width; x += 1) {
      const left = gridLeft + x * cellSize;
      drawCoordCell(left, 0, cellSize, coordBand, x + 1);
      drawCoordCell(left, gridTop + gridHeight, cellSize, coordBand, x + 1);
    }

    for (let y = 0; y < project.height; y += 1) {
      const top = gridTop + y * cellSize;
      drawCoordCell(0, top, coordBand, cellSize, y + 1);
      drawCoordCell(gridLeft + gridWidth, top, coordBand, cellSize, y + 1);
    }
    ctx.restore();
  }

  // 2. 绘制拼豆网格色块与单格色号（透明空置格仅留纯白底和浅灰辅助格线）
  for (let y = 0; y < project.height; y += 1) {
    for (let x = 0; x < project.width; x += 1) {
      const left = gridLeft + x * cellSize;
      const top = gridTop + y * cellSize;
      const color = getColor(project.cells[y * project.width + x]);

      if (color) {
        ctx.fillStyle = color.hex;
        ctx.fillRect(left, top, cellSize, cellSize);

        if (showColorCodes && cellSize >= 12) {
          const codeText = mappedCode(color, project.activeBrand);
          const factor = codeText.length >= 4 ? 0.33 : 0.44;
          const codeFontSize =
            codeText.length >= 4
              ? Math.max(7, Math.floor(cellSize * factor))
              : Math.min(11, Math.max(8, Math.floor(cellSize * factor)));
          ctx.fillStyle = luminance(color.rgb) < 130 ? '#FFFFFF' : '#1E1916';
          ctx.font = `700 ${codeFontSize}px "DIN Alternate", "SF Pro Text", "Segoe UI", system-ui, sans-serif`;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillText(codeText, left + cellSize / 2, top + cellSize / 2 + 0.3, cellSize - 2);
        }
        ctx.strokeStyle = 'rgba(120, 108, 96, 0.36)';
      } else {
        ctx.fillStyle = '#FFFFFF';
        ctx.fillRect(left, top, cellSize, cellSize);
        ctx.strokeStyle = 'rgba(180, 170, 158, 0.30)';
      }
      ctx.lineWidth = 0.6;
      ctx.strokeRect(left, top, cellSize, cellSize);
    }
  }

  // 3. 绘制辅助线（每 10 格次级加深炭褐线 + 每 52 格大板橙红粗分割线）
  if (showGuideLines) {
    ctx.save();
    const boardW = Math.max(1, project.boardSettings.boardWidth || 52);
    const boardH = Math.max(1, project.boardSettings.boardHeight || 52);

    ctx.strokeStyle = 'rgba(42, 35, 30, 0.78)';
    ctx.lineWidth = 1.7;
    for (let x = 10; x < project.width; x += 10) {
      if (x % boardW === 0) continue;
      const px = gridLeft + x * cellSize;
      ctx.beginPath();
      ctx.moveTo(px, gridTop);
      ctx.lineTo(px, gridTop + gridHeight);
      ctx.stroke();
    }
    for (let y = 10; y < project.height; y += 10) {
      if (y % boardH === 0) continue;
      const py = gridTop + y * cellSize;
      ctx.beginPath();
      ctx.moveTo(gridLeft, py);
      ctx.lineTo(gridLeft + gridWidth, py);
      ctx.stroke();
    }

    ctx.strokeStyle = 'rgba(232, 93, 63, 0.92)';
    ctx.lineWidth = 2.8;
    for (let bx = boardW; bx < project.width; bx += boardW) {
      const px = gridLeft + bx * cellSize;
      ctx.beginPath();
      ctx.moveTo(px, gridTop);
      ctx.lineTo(px, gridTop + gridHeight);
      ctx.stroke();
    }
    for (let by = boardH; by < project.height; by += boardH) {
      const py = gridTop + by * cellSize;
      ctx.beginPath();
      ctx.moveTo(gridLeft, py);
      ctx.lineTo(gridLeft + gridWidth, py);
      ctx.stroke();
    }
    ctx.restore();
  }

  // 4. 深炭外框
  ctx.strokeStyle = '#241E1A';
  ctx.lineWidth = 1.8;
  ctx.strokeRect(gridLeft, gridTop, gridWidth, gridHeight);
}

/**
 * 离屏生成高清施工网格 Canvas，用于合成二合一长图
 */
export function renderPatternGridCanvas(
  project: BeadProject,
  options: PatternRenderOptions = {},
): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  drawPatternToCanvas(canvas, project, options);
  return canvas;
}

export interface RealisticRenderOptions {
  cellSize?: number;
  showPegboard?: boolean;
  padding?: number;
  /** 是否导出透明背景（用于零幻觉木纹摆盘合成） */
  transparentBg?: boolean;
}

function drawRoundedSquarePath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  size: number,
  radius: number,
): void {
  const r = Math.min(radius, size / 2);
  if (typeof ctx.roundRect === 'function') {
    ctx.beginPath();
    ctx.roundRect(x, y, size, size, r);
    return;
  }
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + size - r, y);
  ctx.quadraticCurveTo(x + size, y, x + size, y + r);
  ctx.lineTo(x + size, y + size - r);
  ctx.quadraticCurveTo(x + size, y + size, x + size - r, y + size);
  ctx.lineTo(x + r, y + size);
  ctx.quadraticCurveTo(x, y + size, x, y + size - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

function createBeadSprite(hex: string, rgb: [number, number, number], cellSize: number): HTMLCanvasElement {
  const pad = Math.max(2, Math.ceil(cellSize * 0.12));
  const size = cellSize + pad * 2;
  const sprite = document.createElement('canvas');
  sprite.width = size;
  sprite.height = size;
  const ctx = sprite.getContext('2d');
  if (!ctx) return sprite;

  const cx = size / 2;
  const cy = size / 2;
  // 饱满圆角微熔颗粒：占格子 92% 宽度
  const beadSize = cellSize * 0.92;
  const beadX = cx - beadSize / 2;
  const beadY = cy - beadSize / 2;
  const cornerR = beadSize * 0.38;
  const holeR = Math.max(1.0, cellSize * 0.13);
  const lum = luminance(rgb);

  // 1. 实体微熔圆角圆柱本体（实心填充，严禁 evenodd 挖穿露白底）
  ctx.save();
  ctx.fillStyle = hex;
  drawRoundedSquarePath(ctx, beadX, beadY, beadSize, cornerR);
  ctx.fill();

  // 极浅色/白色豆增加极轻暖灰外缘，防止与浅背景边缘融化
  if (lum > 215) {
    ctx.strokeStyle = 'rgba(110, 98, 86, 0.22)';
    ctx.lineWidth = Math.max(0.6, cellSize * 0.035);
    drawRoundedSquarePath(ctx, beadX, beadY, beadSize, cornerR);
    ctx.stroke();
  }

  // 2. 右下角微立体暗部弧
  ctx.strokeStyle = 'rgba(10, 8, 6, 0.22)';
  ctx.lineWidth = Math.max(0.9, cellSize * 0.08);
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy, beadSize * 0.36, Math.PI * 0.08, Math.PI * 0.48);
  ctx.stroke();

  // 3. 左上角克制高光弧（透明度严格控制在 0.16 以内，防止发灰泛白）
  ctx.strokeStyle = lum > 220 ? 'rgba(255, 255, 255, 0.16)' : 'rgba(255, 255, 255, 0.14)';
  ctx.lineWidth = Math.max(0.8, cellSize * 0.075);
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy, beadSize * 0.32, Math.PI * 1.1, Math.PI * 1.48);
  ctx.stroke();

  // 4. 中心微熔小孔：半径为格子的 13%，填充自身 RGB × 0.42 的深色暗影（严禁白孔）
  const holeRVal = Math.round(rgb[0] * 0.42);
  const holeGVal = Math.round(rgb[1] * 0.42);
  const holeBVal = Math.round(rgb[2] * 0.42);
  ctx.fillStyle = `rgb(${holeRVal}, ${holeGVal}, ${holeBVal})`;
  ctx.beginPath();
  ctx.arc(cx, cy, holeR, 0, Math.PI * 2);
  ctx.fill();

  ctx.strokeStyle = 'rgba(0, 0, 0, 0.18)';
  ctx.lineWidth = Math.max(0.5, cellSize * 0.03);
  ctx.beginPath();
  ctx.arc(cx, cy, holeR, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();

  return sprite;
}

/**
 * 在 2D Canvas 上绘制高对比度「饱满微熔圆豆成品预览」：
 * 有豆区域使用深色微缝衬底 #2A2522 消除纱窗泛白，每颗豆子占格 92%，中心微熔暗孔为自身色 × 0.42
 */
export function drawRealisticBeadsToCanvas(
  canvas: HTMLCanvasElement,
  project: BeadProject,
  options: RealisticRenderOptions = {},
): void {
  const transparentBg = options.transparentBg ?? false;
  const showPegboard = transparentBg ? false : (options.showPegboard ?? true);
  const defaultCellSize =
    project.width > 160 || project.height > 160
      ? 12
      : project.width > 112 || project.height > 112
        ? 14
        : project.width > 60 || project.height > 60
          ? 18
          : 22;
  const cellSize = options.cellSize ?? defaultCellSize;
  const padding = options.padding ?? Math.round(cellSize * 1.1);

  const gridWidth = project.width * cellSize;
  const gridHeight = project.height * cellSize;
  const totalWidth = gridWidth + padding * 2;
  const totalHeight = gridHeight + padding * 2;

  canvas.width = totalWidth;
  canvas.height = totalHeight;

  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  // 背景底板：透明合成模式使用 clearRect，常规模式绘制浅暖底板
  if (transparentBg) {
    ctx.clearRect(0, 0, totalWidth, totalHeight);
  } else {
    ctx.fillStyle = showPegboard ? '#F2EFEA' : '#FFFFFF';
    ctx.fillRect(0, 0, totalWidth, totalHeight);
  }

  if (showPegboard) {
    // 钉板外框与淡接缝
    ctx.strokeStyle = '#DFD7CB';
    ctx.lineWidth = 1.5;
    ctx.strokeRect(padding, padding, gridWidth, gridHeight);

    const boardW = Math.max(1, project.boardSettings.boardWidth || 52);
    const boardH = Math.max(1, project.boardSettings.boardHeight || 52);
    ctx.strokeStyle = 'rgba(160, 148, 134, 0.36)';
    ctx.lineWidth = 1;
    for (let bx = boardW; bx < project.width; bx += boardW) {
      const px = padding + bx * cellSize;
      ctx.beginPath();
      ctx.moveTo(px, padding);
      ctx.lineTo(px, padding + gridHeight);
      ctx.stroke();
    }
    for (let by = boardH; by < project.height; by += boardH) {
      const py = padding + by * cellSize;
      ctx.beginPath();
      ctx.moveTo(padding, py);
      ctx.lineTo(padding + gridWidth, py);
      ctx.stroke();
    }

    // 所有钉板空位绘制淡灰钉柱圆点
    const pegR = Math.max(1, cellSize * 0.12);
    ctx.fillStyle = '#DDD5C9';
    for (let y = 0; y < project.height; y += 1) {
      for (let x = 0; x < project.width; x += 1) {
        if (project.cells[y * project.width + x]) continue;
        const cx = padding + (x + 0.5) * cellSize;
        const cy = padding + (y + 0.5) * cellSize;
        ctx.beginPath();
        ctx.arc(cx, cy, pegR, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  // 有豆区域先铺深色微缝衬底 #2A2522，彻底消除亮白缝隙纱窗感（空置背景格保持透明/底板）
  ctx.fillStyle = '#2A2522';
  for (let y = 0; y < project.height; y += 1) {
    for (let x = 0; x < project.width; x += 1) {
      if (!project.cells[y * project.width + x]) continue;
      ctx.fillRect(padding + x * cellSize, padding + y * cellSize, cellSize + 0.5, cellSize + 0.5);
    }
  }

  // Sprite 缓存：按颜色 ID 只绘制一次，极速平铺上万颗饱满微熔圆豆
  const spriteCache = new Map<string, HTMLCanvasElement>();
  const spritePad = Math.max(2, Math.ceil(cellSize * 0.12));

  for (let y = 0; y < project.height; y += 1) {
    for (let x = 0; x < project.width; x += 1) {
      const color = getColor(project.cells[y * project.width + x]);
      if (!color) continue;
      let sprite = spriteCache.get(color.id);
      if (!sprite) {
        sprite = createBeadSprite(color.hex, color.rgb, cellSize);
        spriteCache.set(color.id, sprite);
      }
      ctx.drawImage(
        sprite,
        padding + x * cellSize - spritePad,
        padding + y * cellSize - spritePad,
      );
    }
  }
}

/**
 * 离屏生成拟真圆豆成品图 Canvas（用于长图嵌入式缩略预览或导出）
 */
export function renderRealisticBeadsCanvas(
  project: BeadProject,
  options: RealisticRenderOptions = {},
): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  drawRealisticBeadsToCanvas(canvas, project, options);
  return canvas;
}
