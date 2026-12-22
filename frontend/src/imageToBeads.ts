import { deltaE2000, getColor, nearestPaletteColor, palette, rgbToLab } from './palette';
import type { ConvertOptions, ConvertResult, GenerationStyle, PaletteColor } from './types';

type StyleProfile = {
  sampleSide: number;
  backgroundThreshold: number;
  dominanceThreshold: number;
  candidateTargetRatio: number;
  candidateDistanceFactor: number;
  postStrengthBias: number;
  useAverageFallback: boolean;
};

type SampledCell = {
  samples: Array<[number, number, number]>;
  average: [number, number, number] | null;
  backgroundShare: number;
  /** 保线采样识别出的深色五官/手指描边中位像素 */
  lineOverrideRgb?: [number, number, number] | null;
  /** 保线采样识别出的高彩度唇色/腮红中位像素 */
  lipAccentRgb?: [number, number, number] | null;
};

const styleProfiles: Record<GenerationStyle, StyleProfile> = {
  cartoon: {
    sampleSide: 7,
    backgroundThreshold: 0.68,
    dominanceThreshold: 0.34,
    candidateTargetRatio: 0.58,
    candidateDistanceFactor: 1.25,
    postStrengthBias: 1,
    useAverageFallback: false,
  },
  realistic: {
    sampleSide: 5,
    backgroundThreshold: 0.55,
    dominanceThreshold: 0.26,
    candidateTargetRatio: 0.95,
    candidateDistanceFactor: 0.72,
    postStrengthBias: -1,
    useAverageFallback: true,
  },
};

const koreanProfile: StyleProfile = {
  sampleSide: 7,
  backgroundThreshold: 0.62,
  dominanceThreshold: 0.34,
  candidateTargetRatio: 0.94,
  candidateDistanceFactor: 0.65,
  postStrengthBias: 1,
  useAverageFallback: false,
};

/**
 * 从 File 文件加载图片并转换为拼豆像素网格（保留上游签名兼容）
 */
export async function imageFileToBeads(file: File, options: ConvertOptions): Promise<ConvertResult> {
  const image = await loadImageFromFile(file);
  return imageElementToBeads(image, options);
}

/**
 * 从已解码的 HTMLImageElement 直接同步执行色彩量化与拼豆采样
 * 便于切换板子尺寸、品牌色卡、控色上限与镂空开关时本地即时重算，不消耗后端次数
 */
export function imageElementToBeads(
  image: HTMLImageElement,
  options: ConvertOptions,
): ConvertResult {
  const sourceWidth = Math.max(1, image.naturalWidth || image.width);
  const sourceHeight = Math.max(1, image.naturalHeight || image.height);
  const targetLongest = Math.max(1, Math.round(options.width));

  // 若开启自动胸像裁切（主要针对写实人像），在采样前裁掉胸部以下大面积废衣物与多余头顶留白
  let cropX = 0;
  let cropY = 0;
  let cropW = sourceWidth;
  let cropH = sourceHeight;
  if (options.autoBustCrop) {
    const bustRect = detectPortraitBustCropRect(image, sourceWidth, sourceHeight);
    if (bustRect) {
      cropX = bustRect.x;
      cropY = bustRect.y;
      cropW = bustRect.w;
      cropH = bustRect.h;
    }
  }

  let width: number;
  let height: number;
  if (cropW >= cropH) {
    width = targetLongest;
    height = Math.max(1, Math.round((cropH / cropW) * targetLongest));
  } else {
    height = targetLongest;
    width = Math.max(1, Math.round((cropW / cropH) * targetLongest));
  }

  // 若开启真人写实预处理，将工作画布限制在 384px 内保证 5×5 双边滤波在移动端毫秒级完成
  const maxWorkSide = options.portraitEnhance ? 384 : Math.max(cropW, cropH);
  const workScale = Math.min(1, maxWorkSide / Math.max(cropW, cropH));
  const workWidth = Math.max(1, Math.round(cropW * workScale));
  const workHeight = Math.max(1, Math.round(cropH * workScale));

  const canvas = document.createElement('canvas');
  canvas.width = workWidth;
  canvas.height = workHeight;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  if (!context) throw new Error('Canvas 不可用');
  context.imageSmoothingEnabled = true;
  context.drawImage(image, cropX, cropY, cropW, cropH, 0, 0, workWidth, workHeight);
  const data = context.getImageData(0, 0, workWidth, workHeight).data;

  if (options.portraitEnhance) {
    preprocessPortraitForBeads(data, workWidth, workHeight);
  }

  const result = quantizePixelsToBeads(data, workWidth, workHeight, width, height, options);
  // 兜底：若极端纯白底图在去白底模式下被全部清空，自动切回保留背景重算一次
  if (result.totalBeads === 0 && options.backgroundMode === 'remove-white') {
    return quantizePixelsToBeads(data, workWidth, workHeight, width, height, {
      ...options,
      backgroundMode: 'keep',
    });
  }
  return result;
}

/**
 * 基于 YCbCr 肤色聚类的安全胸像构图裁切：
 * 仅在检测到清晰人脸肤色团块时，保守裁去顶部过多空白与胸部以下无信息量的衣物/暗色废区域，
 * 确保头肩五官获得更高的拼豆分辨率。
 */
function detectPortraitBustCropRect(
  image: HTMLImageElement,
  sourceWidth: number,
  sourceHeight: number,
): { x: number; y: number; w: number; h: number } | null {
  const thumbMax = 128;
  const scale = Math.min(1, thumbMax / Math.max(sourceWidth, sourceHeight));
  const tw = Math.max(16, Math.round(sourceWidth * scale));
  const th = Math.max(16, Math.round(sourceHeight * scale));

  const c = document.createElement('canvas');
  c.width = tw;
  c.height = th;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  if (!ctx) return null;
  ctx.drawImage(image, 0, 0, tw, th);
  const d = ctx.getImageData(0, 0, tw, th).data;

  const skinRowCount = new Int32Array(th);
  let skinTotal = 0;
  let minSX = tw;
  let maxSX = 0;
  let minSY = th;
  let maxSY = 0;

  // 统计偏上部主要肤色团块（避开底部手部/桌面反光）
  for (let y = 0; y < th; y += 1) {
    for (let x = 0; x < tw; x += 1) {
      const p = (y * tw + x) * 4;
      if (d[p + 3] < 24) continue;
      const r = d[p];
      const g = d[p + 1];
      const b = d[p + 2];
      if (isSkinRgbYcbcr(r, g, b)) {
        skinRowCount[y] += 1;
        skinTotal += 1;
        if (y < th * 0.78) {
          if (x < minSX) minSX = x;
          if (x > maxSX) maxSX = x;
          if (y < minSY) minSY = y;
          if (y > maxSY) maxSY = y;
        }
      }
    }
  }

  if (skinTotal < tw * th * 0.025 || maxSY <= minSY + 4 || maxSX <= minSX + 4) {
    return null;
  }

  // 定位上半区人脸主肤色密集区间（扫描到颈部/衣领连续 3 行低于阈值即止，防止底部手部拉低 faceBot）
  const upperLimit = Math.floor(th * 0.58);
  let rowPeak = 0;
  for (let y = 0; y < upperLimit; y += 1) {
    if (skinRowCount[y] > rowPeak) rowPeak = skinRowCount[y];
  }
  const thresh = Math.max(2, Math.floor(rowPeak * 0.35));
  let faceTop = -1;
  let faceBot = -1;
  let lowStreak = 0;
  for (let y = 0; y < Math.floor(th * 0.72); y += 1) {
    if (skinRowCount[y] >= thresh) {
      if (faceTop === -1) faceTop = y;
      faceBot = y;
      lowStreak = 0;
    } else if (faceTop !== -1) {
      lowStreak += 1;
      if (lowStreak >= 3) break;
    }
  }
  if (faceTop === -1 || faceBot <= faceTop + 4) return null;

  const faceH = faceBot - faceTop;
  // 仅对竖版半身/全身照片（高 > 宽×1.15）且人脸占比偏小时执行保守胸像裁切，绝不误切头顶
  if (sourceHeight <= sourceWidth * 1.15 || faceH >= th * 0.48) return null;

  const cropTopT = Math.max(0, Math.floor(faceTop - faceH * 0.58));
  const cropBotT = Math.min(th, Math.ceil(faceBot + faceH * 1.15));
  const newH = cropBotT - cropTopT;
  if (newH > th * 0.88 || newH < th * 0.48) return null;

  const cropY = Math.round(cropTopT / scale);
  const cropH = Math.min(sourceHeight - cropY, Math.round(newH / scale));
  return { x: 0, y: cropY, w: sourceWidth, h: cropH };
}

function isSkinRgbYcbcr(r: number, g: number, b: number): boolean {
  const y = 0.299 * r + 0.587 * g + 0.114 * b;
  if (y < 52 || y > 246) return false;
  const cb = 128 - 0.168736 * r - 0.331264 * g + 0.5 * b;
  const cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b;
  return cb >= 77 && cb <= 127 && cr >= 133 && cr <= 173 && r > b + 6;
}

/**
 * 轻量二值形态学闭运算（膨胀后腐蚀）：封堵卡通/表情包描边的细微压缩断口，防止漫水填充漏入主体内部
 */
function closeBinaryMask(src: Uint8Array, width: number, height: number, radius = 3): Uint8Array {
  const total = width * height;
  const dilated = new Uint8Array(total);
  // 可分离矩形膨胀（速度快且足够封闭断口）
  const temp = new Uint8Array(total);
  for (let y = 0; y < height; y += 1) {
    const rowOff = y * width;
    for (let x = 0; x < width; x += 1) {
      let hit = 0;
      const x0 = Math.max(0, x - radius);
      const x1 = Math.min(width - 1, x + radius);
      for (let kx = x0; kx <= x1; kx += 1) {
        if (src[rowOff + kx]) {
          hit = 1;
          break;
        }
      }
      temp[rowOff + x] = hit;
    }
  }
  for (let y = 0; y < height; y += 1) {
    const y0 = Math.max(0, y - radius);
    const y1 = Math.min(height - 1, y + radius);
    for (let x = 0; x < width; x += 1) {
      let hit = 0;
      for (let ky = y0; ky <= y1; ky += 1) {
        if (temp[ky * width + x]) {
          hit = 1;
          break;
        }
      }
      dilated[y * width + x] = hit;
    }
  }

  // 可分离矩形腐蚀
  const eroded = new Uint8Array(total);
  for (let y = 0; y < height; y += 1) {
    const rowOff = y * width;
    for (let x = 0; x < width; x += 1) {
      let all = 1;
      const x0 = Math.max(0, x - radius);
      const x1 = Math.min(width - 1, x + radius);
      for (let kx = x0; kx <= x1; kx += 1) {
        if (!dilated[rowOff + kx]) {
          all = 0;
          break;
        }
      }
      temp[rowOff + x] = all;
    }
  }
  for (let y = 0; y < height; y += 1) {
    const y0 = Math.max(0, y - radius);
    const y1 = Math.min(height - 1, y + radius);
    for (let x = 0; x < width; x += 1) {
      let all = 1;
      for (let ky = y0; ky <= y1; ky += 1) {
        if (!temp[ky * width + x]) {
          all = 0;
          break;
        }
      }
      eroded[y * width + x] = all;
    }
  }
  return eroded;
}

/**
 * 四角边缘连通域漫水填充（Flood Fill）：
 * 1. 先计算非透明像素（alpha >= 24）的实际内容包围盒 [minX, maxX, minY, maxY]，透明留白直接置空且不作连通通道；
 * 2. 仅从内容包围盒的四个角点及与其色差 ΔE2000 < 12 的外边界点发起 BFS（底边 y === maxY 中间 60% 躯干截断区不主动作为种子）；
 * 3. 仅当像素与角点基准色 ΔE2000 < deltaEThreshold (默认 14) 且与相邻前驱像素 ΔE2000 < 8 时才抠除，防止误抠白衬衫与封闭浅色。
 */
export function computeCornerFloodFillMask(
  data: Uint8ClampedArray,
  width: number,
  height: number,
  deltaEThreshold = 14,
): Uint8Array {
  const totalPixels = width * height;
  const mask = new Uint8Array(totalPixels);
  if (totalPixels === 0) return mask;

  const visited = new Uint8Array(totalPixels);
  let minX = width;
  let maxX = -1;
  let minY = height;
  let maxY = -1;

  // 1. 透明像素直接置空且标记 visited，同时计算非透明内容包围盒
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = y * width + x;
      if (data[idx * 4 + 3] < 24) {
        mask[idx] = 1;
        visited[idx] = 1;
      } else {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }

  if (maxX < minX || maxY < minY) return mask;

  // 懒缓存每个像素的 CIELAB 值，兼顾大图 BFS 性能与内存
  const labCache = new Float32Array(totalPixels * 3);
  const labReady = new Uint8Array(totalPixels);

  const getPixelLab = (idx: number): [number, number, number] => {
    if (labReady[idx]) {
      const base = idx * 3;
      return [labCache[base], labCache[base + 1], labCache[base + 2]];
    }
    const offset = idx * 4;
    const lab = rgbToLab([data[offset], data[offset + 1], data[offset + 2]]);
    const base = idx * 3;
    labCache[base] = lab[0];
    labCache[base + 1] = lab[1];
    labCache[base + 2] = lab[2];
    labReady[idx] = 1;
    return lab;
  };

  const corners: Array<[number, number]> = [
    [minX, minY],
    [maxX, minY],
    [minX, maxY],
    [maxX, maxY],
  ];
  const cornerIndices = corners.map(([cx, cy]) => cy * width + cx);
  const cornerOpaque = cornerIndices.map((idx) => data[idx * 4 + 3] >= 24);
  const cornerLabs = cornerIndices.map((idx, c) => (cornerOpaque[c] ? getPixelLab(idx) : null));

  // 检查顶部/多数角点是否为纯白 AI 背景（L* > 96 且低饱和度），防止半身照贴底边的米白/浅粉衣物被误抠
  const pureWhiteCorner = cornerLabs.find(
    (lab, idx) =>
      lab !== null &&
      idx < 2 &&
      lab[0] > 96 &&
      Math.hypot(lab[1], lab[2]) < 5,
  );

  const isConsistentCorner = (cIdx: number): boolean => {
    const lab = cornerLabs[cIdx];
    if (!lab) return false;
    let matches = 0;
    for (let j = 0; j < cornerLabs.length; j += 1) {
      const other = cornerLabs[j];
      if (other && deltaE2000(lab, other) < 14) {
        matches += 1;
      }
    }
    return matches >= 3;
  };

  const seedAvgLab = (() => {
    const valid = cornerLabs.filter((l): l is [number, number, number] => l !== null);
    if (valid.length === 0) return null;
    if (pureWhiteCorner) return pureWhiteCorner;
    // 取出现最多的角点基准色
    let best = valid[0];
    let bestCount = 0;
    for (const cand of valid) {
      let cnt = 0;
      for (const other of valid) {
        if (deltaE2000(cand, other) < 16) cnt += 1;
      }
      if (cnt > bestCount) {
        bestCount = cnt;
        best = cand;
      }
    }
    return best;
  })();

  // 临时形态学闭运算封堵细微轮廓断口，严禁背景洪水填充灌入表情包/角色白色腹部
  const barrierMask = new Uint8Array(totalPixels);
  if (seedAvgLab) {
    // 非纯白微信包浆表情包使用 160px 栅格 + radius=6 封堵原图较大的断线缺口（约 48px @ 640px）
    const targetB = pureWhiteCorner ? 256 : 160;
    const bScale = Math.min(1, targetB / Math.max(width, height));
    const bw = Math.max(16, Math.round(width * bScale));
    const bh = Math.max(16, Math.round(height * bScale));
    const inkSmall = new Uint8Array(bw * bh);
    for (let by = 0; by < bh; by += 1) {
      const sy = Math.min(height - 1, Math.floor(by / bScale));
      for (let bx = 0; bx < bw; bx += 1) {
        const sx = Math.min(width - 1, Math.floor(bx / bScale));
        const pIdx = sy * width + sx;
        if (data[pIdx * 4 + 3] < 24) continue;
        const pLab = getPixelLab(pIdx);
        // 明显偏离背景色的深色线条或实色前景作为闭运算墨线
        if (
          deltaE2000(pLab, seedAvgLab) >= (pureWhiteCorner ? 18 : 14) ||
          (seedAvgLab[0] > 78 && pLab[0] < (pureWhiteCorner ? 60 : 72))
        ) {
          inkSmall[by * bw + bx] = 1;
        }
      }
    }
    const closeRadius = pureWhiteCorner ? 3 : 6;
    const closedSmall = closeBinaryMask(inkSmall, bw, bh, closeRadius);
    for (let y = minY; y <= maxY; y += 1) {
      const by = Math.min(bh - 1, Math.floor(y * bScale));
      for (let x = minX; x <= maxX; x += 1) {
        const bx = Math.min(bw - 1, Math.floor(x * bScale));
        // 仅将“闭运算新填补的断口像素”标记为屏障，防止吞食外部纯白背景
        if (closedSmall[by * bw + bx] && !inkSmall[by * bw + bx]) {
          barrierMask[y * width + x] = 1;
        }
      }
    }
  }

  const boxW = maxX - minX + 1;
  const bottomSkipMinX = minX + boxW * 0.2;
  const bottomSkipMaxX = maxX - boxW * 0.2;
  const queue = new Int32Array(totalPixels);

  for (let c = 0; c < corners.length; c += 1) {
    const cornerLab = cornerLabs[c];
    const startIdx = cornerIndices[c];
    if (!cornerLab) continue;

    if (pureWhiteCorner) {
      // 纯白 AI 底图严格模式：仅允许与纯白背景一致的角点/边缘作为起点并收紧色差，保护贴边衣物
      if (deltaE2000(cornerLab, pureWhiteCorner) >= 6.0) continue;
    } else {
      // 实拍浅色墙面/微信灰底表情包模式：放宽 JPEG 压缩噪点容差
      const isValidBgSeed = cornerLab[0] >= 68 || isConsistentCorner(c);
      if (!isValidBgSeed) continue;
    }

    const seedLab = pureWhiteCorner ?? cornerLab;
    const seedMatchLimit = pureWhiteCorner ? 6.0 : 14;
    const globalDeltaLimit = pureWhiteCorner ? Math.min(deltaEThreshold, 7.5) : Math.max(deltaEThreshold, 16);
    const stepDeltaLimit = pureWhiteCorner ? 7.0 : 10;

    let head = 0;
    let tail = 0;

    const pushSeed = (idx: number) => {
      if (visited[idx] || barrierMask[idx] || data[idx * 4 + 3] < 24) return;
      if (deltaE2000(getPixelLab(idx), seedLab) < seedMatchLimit) {
        visited[idx] = 1;
        mask[idx] = 1;
        queue[tail++] = idx;
      }
    };

    pushSeed(startIdx);

    // 收集与该有效角点一致的外边界点（底边中间 60% 躯干截断区不主动作为种子）
    const [cornerX, cornerY] = corners[c];
    if (cornerY === minY) {
      for (let x = minX; x <= maxX; x += 1) pushSeed(minY * width + x);
    } else {
      for (let x = minX; x <= maxX; x += 1) {
        if (x >= bottomSkipMinX && x <= bottomSkipMaxX) continue;
        pushSeed(maxY * width + x);
      }
    }
    if (cornerX === minX) {
      for (let y = minY; y <= maxY; y += 1) pushSeed(y * width + minX);
    } else {
      for (let y = minY; y <= maxY; y += 1) pushSeed(y * width + maxX);
    }

    while (head < tail) {
      const curr = queue[head++];
      const currLab = getPixelLab(curr);
      const cx = curr % width;
      const cy = Math.floor(curr / width);

      const neighbors: number[] = [];
      if (cx > minX) neighbors.push(curr - 1);
      if (cx < maxX) neighbors.push(curr + 1);
      if (cy > minY) neighbors.push(curr - width);
      if (cy < maxY) neighbors.push(curr + width);

      for (let k = 0; k < neighbors.length; k += 1) {
        const nextIdx = neighbors[k];
        if (visited[nextIdx] || barrierMask[nextIdx] || data[nextIdx * 4 + 3] < 24) continue;

        const nextLab = getPixelLab(nextIdx);
        if (
          deltaE2000(nextLab, seedLab) < globalDeltaLimit &&
          deltaE2000(nextLab, currLab) < stepDeltaLimit
        ) {
          visited[nextIdx] = 1;
          mask[nextIdx] = 1;
          queue[tail++] = nextIdx;
        }
      }
    }
  }

  return mask;
}

/**
 * 写实人像专用前景背景分割掩码：
 * 从上/左/右边缘采样主导墙面背景色，结合边缘梯度阻断与 YCbCr 肤色保护进行泛洪分割，
 * 剔除模糊背景墙，避免浪费数千颗深棕/灰绿废豆。
 */
export function computePortraitBackgroundMask(
  data: Uint8ClampedArray,
  width: number,
  height: number,
): Uint8Array {
  const total = width * height;
  const mask = new Uint8Array(total);
  if (total === 0) return mask;

  const labCache = new Float32Array(total * 3);
  const labReady = new Uint8Array(total);
  const getLab = (idx: number): [number, number, number] => {
    if (labReady[idx]) {
      const b = idx * 3;
      return [labCache[b], labCache[b + 1], labCache[b + 2]];
    }
    const p = idx * 4;
    const lab = rgbToLab([data[p], data[p + 1], data[p + 2]]);
    const b = idx * 3;
    labCache[b] = lab[0];
    labCache[b + 1] = lab[1];
    labCache[b + 2] = lab[2];
    labReady[idx] = 1;
    return lab;
  };

  // 采样顶部与左右边缘（底部中间 60% 为躯干不作背景种子）
  const borderIndices: number[] = [];
  for (let x = 0; x < width; x += 2) borderIndices.push(x);
  for (let y = 0; y < Math.floor(height * 0.85); y += 2) {
    borderIndices.push(y * width);
    borderIndices.push(y * width + (width - 1));
  }

  // 轻量聚类寻找最多 2 个主导边缘背景色（收紧色差容差防止吞食白色衬衫/白大褂）
  const clusters: Array<{ lab: [number, number, number]; count: number }> = [];
  for (const idx of borderIndices) {
    const p = idx * 4;
    if (data[p + 3] < 24) {
      mask[idx] = 1;
      continue;
    }
    if (isSkinRgbYcbcr(data[p], data[p + 1], data[p + 2])) continue;
    const lab = getLab(idx);
    let matched = clusters.find((c) => deltaE2000(c.lab, lab) < 8);
    if (matched) {
      const n = matched.count + 1;
      matched.lab = [
        (matched.lab[0] * matched.count + lab[0]) / n,
        (matched.lab[1] * matched.count + lab[1]) / n,
        (matched.lab[2] * matched.count + lab[2]) / n,
      ];
      matched.count = n;
    } else {
      clusters.push({ lab: [lab[0], lab[1], lab[2]], count: 1 });
    }
  }
  clusters.sort((a, b) => b.count - a.count);
  const bgSeeds = clusters
    .slice(0, 2)
    .filter((c) => c.count >= Math.max(4, borderIndices.length * 0.14));

  if (bgSeeds.length === 0) return mask;

  // 计算简单亮度梯度作为前景发丝/衣领阻断墙
  const grad = new Float32Array(total);
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const idx = y * width + x;
      const pL = (idx - 1) * 4;
      const pR = (idx + 1) * 4;
      const pU = (idx - width) * 4;
      const pD = (idx + width) * 4;
      const gx =
        Math.abs(data[pR] - data[pL]) +
        Math.abs(data[pR + 1] - data[pL + 1]) +
        Math.abs(data[pR + 2] - data[pL + 2]);
      const gy =
        Math.abs(data[pD] - data[pU]) +
        Math.abs(data[pD + 1] - data[pU + 1]) +
        Math.abs(data[pD + 2] - data[pU + 2]);
      grad[idx] = (gx + gy) / 6;
    }
  }

  const visited = new Uint8Array(total);
  const queue = new Int32Array(total);
  let head = 0;
  let tail = 0;

  const matchesBgSeed = (lab: [number, number, number], maxDE: number): boolean =>
    bgSeeds.some(
      (s) =>
        deltaE2000(lab, s.lab) < maxDE &&
        Math.abs(lab[1] - s.lab[1]) < 6.5 &&
        Math.abs(lab[2] - s.lab[2]) < 6.5,
    );

  const trySeed = (idx: number) => {
    if (visited[idx] || data[idx * 4 + 3] < 24) return;
    const p = idx * 4;
    if (isSkinRgbYcbcr(data[p], data[p + 1], data[p + 2])) return;
    const lab = getLab(idx);
    if (matchesBgSeed(lab, 14)) {
      visited[idx] = 1;
      mask[idx] = 1;
      queue[tail++] = idx;
    }
  };

  for (let x = 0; x < width; x += 1) trySeed(x);
  for (let y = 0; y < Math.floor(height * 0.92); y += 1) {
    trySeed(y * width);
    trySeed(y * width + width - 1);
  }

  let removedCount = tail;
  while (head < tail) {
    const curr = queue[head++];
    const currLab = getLab(curr);
    const cx = curr % width;
    const cy = Math.floor(curr / width);
    const dirs = [
      cx > 0 ? curr - 1 : -1,
      cx < width - 1 ? curr + 1 : -1,
      cy > 0 ? curr - width : -1,
      cy < height - 1 ? curr + width : -1,
    ];
    for (let k = 0; k < 4; k += 1) {
      const nIdx = dirs[k];
      if (nIdx === -1 || visited[nIdx] || data[nIdx * 4 + 3] < 24) continue;
      if (grad[nIdx] > 12) continue;
      const p = nIdx * 4;
      if (isSkinRgbYcbcr(data[p], data[p + 1], data[p + 2])) continue;
      const nLab = getLab(nIdx);
      if (matchesBgSeed(nLab, 22) && deltaE2000(nLab, currLab) < 5.0) {
        visited[nIdx] = 1;
        mask[nIdx] = 1;
        queue[tail++] = nIdx;
        removedCount += 1;
      }
    }
  }

  // 1-pass 背景边缘去绿/去浅色溢边（仅清理紧邻背景、非肤色且接近背景色或偏冷绿高明度杂边）
  const fringeToRemove: number[] = [];
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const idx = y * width + x;
      if (mask[idx]) continue;
      const adjBg =
        mask[idx - 1] || mask[idx + 1] || mask[idx - width] || mask[idx + width];
      if (!adjBg) continue;
      const p = idx * 4;
      if (isSkinRgbYcbcr(data[p], data[p + 1], data[p + 2])) continue;
      const lab = getLab(idx);
      const isBgHalo =
        bgSeeds.some((s) => deltaE2000(lab, s.lab) < 16) ||
        (lab[0] > 72 && lab[1] < -3.5);
      if (isBgHalo) {
        fringeToRemove.push(idx);
      }
    }
  }
  for (const idx of fringeToRemove) {
    mask[idx] = 1;
    removedCount += 1;
  }

  // 安全保护：若意外抠掉超过 82% 或不到 2%，直接放弃写实背景移除保留原图
  if (removedCount > total * 0.82 || removedCount < total * 0.02) {
    mask.fill(0);
    return mask;
  }

  // 对前景掩码执行轻量形态学开运算（先腐蚀再取最大连通块再膨胀回原轮廓），彻底切断影棚渐晕残留的细长“背景触角”
  const fgRaw = new Uint8Array(total);
  for (let i = 0; i < total; i += 1) fgRaw[i] = mask[i] ? 0 : 1;

  const openRadius = Math.max(2, Math.round(Math.min(width, height) * 0.02));
  const eroded = new Uint8Array(total);
  const temp = new Uint8Array(total);
  for (let y = 0; y < height; y += 1) {
    const rowOff = y * width;
    for (let x = 0; x < width; x += 1) {
      let all = 1;
      const x0 = Math.max(0, x - openRadius);
      const x1 = Math.min(width - 1, x + openRadius);
      for (let kx = x0; kx <= x1; kx += 1) {
        if (!fgRaw[rowOff + kx]) {
          all = 0;
          break;
        }
      }
      temp[rowOff + x] = all;
    }
  }
  for (let y = 0; y < height; y += 1) {
    const y0 = Math.max(0, y - openRadius);
    const y1 = Math.min(height - 1, y + openRadius);
    for (let x = 0; x < width; x += 1) {
      let all = 1;
      for (let ky = y0; ky <= y1; ky += 1) {
        if (!temp[ky * width + x]) {
          all = 0;
          break;
        }
      }
      eroded[y * width + x] = all;
    }
  }

  // 在腐蚀后的核心前景上取最大连通块
  const fgComp = new Int32Array(total);
  fgComp.fill(-1);
  const fgSizes: number[] = [];
  let maxFgId = -1;
  let maxFgSize = 0;
  for (let start = 0; start < total; start += 1) {
    if (!eroded[start] || fgComp[start] !== -1) continue;
    const id = fgSizes.length;
    let h = 0;
    let t = 0;
    queue[t++] = start;
    fgComp[start] = id;
    while (h < t) {
      const curr = queue[h++];
      const cx = curr % width;
      const cy = Math.floor(curr / width);
      if (cx > 0 && eroded[curr - 1] && fgComp[curr - 1] === -1) {
        fgComp[curr - 1] = id;
        queue[t++] = curr - 1;
      }
      if (cx < width - 1 && eroded[curr + 1] && fgComp[curr + 1] === -1) {
        fgComp[curr + 1] = id;
        queue[t++] = curr + 1;
      }
      if (cy > 0 && eroded[curr - width] && fgComp[curr - width] === -1) {
        fgComp[curr - width] = id;
        queue[t++] = curr - width;
      }
      if (cy < height - 1 && eroded[curr + width] && fgComp[curr + width] === -1) {
        fgComp[curr + width] = id;
        queue[t++] = curr + width;
      }
    }
    fgSizes.push(t);
    if (t > maxFgSize) {
      maxFgSize = t;
      maxFgId = id;
    }
  }
  if (maxFgId !== -1) {
    const coreKeep = new Uint8Array(total);
    for (let i = 0; i < total; i += 1) {
      if (fgComp[i] === maxFgId) coreKeep[i] = 1;
    }
    // 膨胀回原始边界（仅保留原 fgRaw 中相连部分）
    const dRadius = openRadius + 2;
    for (let y = 0; y < height; y += 1) {
      const rowOff = y * width;
      for (let x = 0; x < width; x += 1) {
        let hit = 0;
        const x0 = Math.max(0, x - dRadius);
        const x1 = Math.min(width - 1, x + dRadius);
        for (let kx = x0; kx <= x1; kx += 1) {
          if (coreKeep[rowOff + kx]) {
            hit = 1;
            break;
          }
        }
        temp[rowOff + x] = hit;
      }
    }
    for (let y = 0; y < height; y += 1) {
      const y0 = Math.max(0, y - dRadius);
      const y1 = Math.min(height - 1, y + dRadius);
      for (let x = 0; x < width; x += 1) {
        let hit = 0;
        for (let ky = y0; ky <= y1; ky += 1) {
          if (temp[ky * width + x]) {
            hit = 1;
            break;
          }
        }
        mask[y * width + x] = hit && fgRaw[y * width + x] ? 0 : 1;
      }
    }
  }
  return mask;
}

/**
 * 物理可熨烫连通性清理：
 * 真实拼豆必须靠上下左右（4邻域）热熔粘连；对非空豆子格执行 4 邻域连通分量分析，
 * 保留最大主连通块及面积 >= minIslandSize 颗的有效附属块，剔除游离在外围的悬空孤岛碎豆。
 */
export function pruneFloatingIslands(
  cells: Array<string | null>,
  width: number,
  height: number,
  minIslandSize = 15,
): Array<string | null> {
  const total = width * height;
  if (total === 0 || cells.length === 0) return cells;

  const compId = new Int32Array(total);
  compId.fill(-1);
  const compSizes: number[] = [];
  const queue = new Int32Array(total);
  let maxSize = 0;

  for (let start = 0; start < total; start += 1) {
    if (!cells[start] || compId[start] !== -1) continue;
    const id = compSizes.length;
    let head = 0;
    let tail = 0;
    queue[tail++] = start;
    compId[start] = id;

    while (head < tail) {
      const curr = queue[head++];
      const cx = curr % width;
      const cy = Math.floor(curr / width);

      if (cx > 0) {
        const left = curr - 1;
        if (cells[left] && compId[left] === -1) {
          compId[left] = id;
          queue[tail++] = left;
        }
      }
      if (cx < width - 1) {
        const right = curr + 1;
        if (cells[right] && compId[right] === -1) {
          compId[right] = id;
          queue[tail++] = right;
        }
      }
      if (cy > 0) {
        const up = curr - width;
        if (cells[up] && compId[up] === -1) {
          compId[up] = id;
          queue[tail++] = up;
        }
      }
      if (cy < height - 1) {
        const down = curr + width;
        if (cells[down] && compId[down] === -1) {
          compId[down] = id;
          queue[tail++] = down;
        }
      }
    }

    compSizes.push(tail);
    if (tail > maxSize) maxSize = tail;
  }

  if (compSizes.length === 0) return cells;

  const next = cells.slice();
  for (let i = 0; i < total; i += 1) {
    const id = compId[i];
    if (id === -1) continue;
    const size = compSizes[id];
    if (size < minIslandSize && size < maxSize) {
      next[i] = null;
    }
  }
  return next;
}

function isContiguousHighlightCluster(
  color: PaletteColor | undefined,
  indices: number[],
  width: number,
): boolean {
  if (!color || indices.length < 2) return false;
  // 高明度低饱和高光点缀（如眼部高光）
  if (color.lab[0] <= 90 || colorChroma(color.rgb) >= 22) return false;
  for (let i = 0; i < indices.length; i += 1) {
    const x1 = indices[i] % width;
    const y1 = Math.floor(indices[i] / width);
    for (let j = i + 1; j < indices.length; j += 1) {
      const x2 = indices[j] % width;
      const y2 = Math.floor(indices[j] / width);
      if (Math.abs(x1 - x2) <= 1 && Math.abs(y1 - y2) <= 1) {
        return true;
      }
    }
  }
  return false;
}

/**
 * 极微量抗锯齿杂色归并：
 * 当全图总豆数 > minTotalBeads (1500) 时，若某个色号全图仅出现 <= maxTraceCount (3) 颗
 * 且不构成连续成簇高光，自动将其替换为其余已存在主色中 ΔE2000 最近的颜色，消除“× 1 颗”零星采购项。
 */
export function mergeTraceAntialiasColors(
  cells: Array<string | null>,
  width: number,
  _height: number,
  candidates: PaletteColor[],
  minTotalBeads = 1500,
  maxTraceCount = 3,
  preserveKoreanFeatures = false,
): Array<string | null> {
  const positionsByColor = new Map<string, number[]>();
  let totalBeads = 0;

  for (let i = 0; i < cells.length; i += 1) {
    const id = cells[i];
    if (!id) continue;
    totalBeads += 1;
    let list = positionsByColor.get(id);
    if (!list) {
      list = [];
      positionsByColor.set(id, list);
    }
    list.push(i);
  }

  // 小尺寸板（<=1500颗）保留眼睛/鼻尖等点缀色
  if (totalBeads <= minTotalBeads || positionsByColor.size <= 1) {
    return cells;
  }

  const colorMap = new Map<string, PaletteColor>();
  for (const c of candidates) colorMap.set(c.id, c);

  const lookupColor = (id: string): PaletteColor | undefined =>
    colorMap.get(id) ?? getColor(id);

  const majorColors: Array<{ id: string; color: PaletteColor }> = [];
  const traceIds: string[] = [];

  positionsByColor.forEach((indices, id) => {
    const color = lookupColor(id);
    if (!color) return;
    const chroma = colorChroma(color.rgb);
    const isEyeWhite = color.lab[0] > 93 && chroma < 10 && indices.length >= 3;
    // 清理 <= maxTraceCount(3) 颗的抗锯齿孤立杂色豆（含 korean 模式）；保留连续高光与 >=3 颗的纯白眼白
    if (
      indices.length > maxTraceCount ||
      isEyeWhite ||
      isContiguousHighlightCluster(color, indices, width)
    ) {
      majorColors.push({ id, color });
    } else {
      traceIds.push(id);
    }
  });
  void preserveKoreanFeatures;

  if (majorColors.length === 0 || traceIds.length === 0) {
    return cells;
  }

  const replacements = new Map<string, string>();
  for (const rareId of traceIds) {
    const rareColor = lookupColor(rareId);
    if (!rareColor) continue;
    let bestId = majorColors[0].id;
    let bestDist = Number.POSITIVE_INFINITY;
    for (const major of majorColors) {
      const dist = deltaE2000(rareColor.lab, major.color.lab);
      if (dist < bestDist) {
        bestDist = dist;
        bestId = major.id;
      }
    }
    replacements.set(rareId, bestId);
  }

  if (replacements.size === 0) return cells;

  const next = cells.slice();
  for (const [rareId, targetId] of replacements.entries()) {
    const indices = positionsByColor.get(rareId);
    if (!indices) continue;
    for (let k = 0; k < indices.length; k += 1) {
      next[indices[k]] = targetId;
    }
  }
  return next;
}

function quantizePixelsToBeads(
  data: Uint8ClampedArray,
  sourceWidth: number,
  sourceHeight: number,
  width: number,
  height: number,
  options: ConvertOptions,
): ConvertResult {
  const activePalette = options.palette && options.palette.length > 0 ? options.palette : palette;
  const isKorean = options.sceneMode === 'korean';
  const profile = isKorean ? koreanProfile : styleProfiles[options.generationStyle ?? 'cartoon'];
  const requestedSpeckleStrength = options.speckleReduction ?? 0;
  const speckleStrength =
    requestedSpeckleStrength > 0 ? clampStrength(requestedSpeckleStrength + profile.postStrengthBias) : 0;
  const preserveDarkLines = options.preserveDarkLines ?? options.generationStyle !== 'realistic';
  const mergeDeltaEThreshold = options.mergeDeltaEThreshold;

  const bgMask =
    options.backgroundMode === 'remove-white'
      ? options.generationStyle === 'realistic'
        ? computePortraitBackgroundMask(data, sourceWidth, sourceHeight)
        : computeCornerFloodFillMask(data, sourceWidth, sourceHeight, options.removeBackgroundDeltaE ?? 14)
      : null;

  const sampledCells = sampleGridCells(
    data,
    sourceWidth,
    sourceHeight,
    width,
    height,
    bgMask,
    profile,
    speckleStrength,
    preserveDarkLines,
    isKorean,
  );
  const ranked = rankPaletteColors(sampledCells, options, activePalette, profile, isKorean);
  const candidates = selectCandidateColors(
    ranked,
    Math.max(2, options.maxColors),
    activePalette,
    speckleStrength,
    profile,
    isKorean,
  );
  const useDithering =
    options.generationStyle === 'realistic' && Boolean(options.enableDithering);
  let baseCells: Array<string | null>;

  if (useDithering) {
    const dithered = applyControlledFloydSteinberg(
      sampledCells,
      width,
      height,
      candidates,
      options.ditherStrength ?? 0.22,
    );
    // 写实轻量去噪：清理零星抖动麻点且保留五官高对比色
    const smoothed = reduceTinyRegions(dithered, width, height, 2, candidates, 9.0, false);
    baseCells = reduceSpeckles(smoothed, width, height, 2, candidates, 11.5);
  } else {
    const cellRgbCache = new Map<number, PaletteColor>();
    const cells = sampledCells.map((cell) => chooseCellColor(cell, candidates, profile, cellRgbCache));
    const mergedCells = mergeSimilarColors(cells, speckleStrength, candidates, mergeDeltaEThreshold);
    const compactCells = reduceTinyRegions(
      mergedCells,
      width,
      height,
      speckleStrength,
      candidates,
      mergeDeltaEThreshold,
      isKorean,
    );
    baseCells = reduceSpeckles(
      compactCells,
      width,
      height,
      speckleStrength,
      candidates,
      mergeDeltaEThreshold,
    );
  }

  const prunedCells = pruneFloatingIslands(
    baseCells,
    width,
    height,
    options.minIslandSize ?? 15,
  );
  // Step 1.3：网格层 8-连通 L 型冗余拐角细化（保留实心暗块与拓扑连通）
  const thinnedCells =
    options.generationStyle === 'realistic'
      ? prunedCells
      : thinLShapedDarkLineCorners(prunedCells, width, height, candidates);
  // Step 2：空间边缘过渡抗锯齿脏豆吸附（保护高饱和五官）
  const snappedCells = snapEdgeAntialiasHalos(thinnedCells, width, height, candidates);
  // Step 2.5：清理 4-孤立空间麻点杂色豆（保留连续 8-连通单宽线骨架与高对比瞳孔点缀）
  const cleanedCells = cleanupIsolatedSpeckles(
    snappedCells,
    width,
    height,
    candidates,
    options.generationStyle === 'realistic' ? 28 : 24,
  );
  // Step 3：物理可熨烫单一连通保障（内部孔洞回填 + 断开主体/文字 H1 白底桥接 + 脆弱对角单点实体色加固）
  const connectedCells = ensurePhysicallyConnected(
    cleanedCells,
    width,
    height,
    activePalette,
    options.sceneMode ?? (options.generationStyle === 'realistic' ? 'realistic' : 'anime'),
  );
  // Step 3.5：填洞加固后再温和清理一次完全孤立单豆（same8 === 0），不产生空洞且保护眼白高光
  const polishedCells = cleanupIsolatedSpeckles(
    connectedCells,
    width,
    height,
    candidates,
    options.generationStyle === 'realistic' ? 28 : 24,
    true,
  );
  // 最后清理全局极微量抗锯齿零星色号（放在连通填洞后，确保总豆数准确反映最终成图）
  const finalCells = mergeTraceAntialiasColors(
    polishedCells,
    width,
    height,
    candidates,
    1500,
    3,
    isKorean,
  );
  const colorsUsed = new Set(finalCells.filter(Boolean)).size;
  const totalBeads = finalCells.filter(Boolean).length;
  return { width, height, cells: finalCells, colorsUsed, totalBeads };
}

/**
 * 清理 4-邻域孤立且不构成合法 8-连通单宽线骨架（same8 !== 2）的散落杂色麻点豆，
 * 在保持线条连续性与高对比瞳孔/高光的同时，显著降低空间麻点噪点率。
 */
function cleanupIsolatedSpeckles(
  cells: Array<string | null>,
  width: number,
  height: number,
  candidates: PaletteColor[],
  maxDeltaE = 24,
  onlyZeroDegree = false,
): Array<string | null> {
  const colorMap = new Map<string, PaletteColor>();
  for (const c of candidates) colorMap.set(c.id, c);
  const lookup = (id: string | null): PaletteColor | undefined =>
    id ? colorMap.get(id) ?? getColor(id) : undefined;

  let curr = cells.slice();
  const maxPasses = onlyZeroDegree ? 1 : 2;
  for (let pass = 0; pass < maxPasses; pass += 1) {
    const next = curr.slice();
    let changed = false;
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const idx = y * width + x;
        const cid = curr[idx];
        if (!cid) continue;

        const adj4: string[] = [];
        if (x > 0 && curr[idx - 1]) adj4.push(curr[idx - 1]!);
        if (x < width - 1 && curr[idx + 1]) adj4.push(curr[idx + 1]!);
        if (y > 0 && curr[idx - width]) adj4.push(curr[idx - width]!);
        if (y < height - 1 && curr[idx + width]) adj4.push(curr[idx + width]!);

        if (adj4.length === 0 || adj4.includes(cid)) continue;

        // 计算 8-邻域同色度，合法单宽斜线骨架度数为 2 时予以保留
        let same8 = 0;
        const adj8: string[] = [];
        for (let dy = -1; dy <= 1; dy += 1) {
          const ny = y + dy;
          if (ny < 0 || ny >= height) continue;
          for (let dx = -1; dx <= 1; dx += 1) {
            if (dx === 0 && dy === 0) continue;
            const nx = x + dx;
            if (nx < 0 || nx >= width) continue;
            const nid = curr[ny * width + nx];
            if (!nid) continue;
            adj8.push(nid);
            if (nid === cid) same8 += 1;
          }
        }
        if (same8 === 2) continue;
        if (onlyZeroDegree && same8 !== 0) continue;

        // 仅保护内部（adj4.length === 4）的纯白眼白/高光豆（至少邻接 1 颗深色瞳孔/睫毛），避免保护外轮廓白痘点
        const selfCol = lookup(cid);
        if (!selfCol) continue;
        const selfChroma = Math.hypot(selfCol.lab[1], selfCol.lab[2]);
        const isPureEyeHighlight =
          adj4.length === 4 &&
          selfCol.lab[0] > 93 &&
          selfChroma < 10 &&
          adj4.some((nid) => {
            const nc = lookup(nid);
            return Boolean(nc && nc.lab[0] < 38);
          });
        if (isPureEyeHighlight) continue;

        // 在 4-邻域（不够则 8-邻域）寻找众数替换色
        const pool = adj4.length >= 2 ? adj4 : adj8;
        const counts = new Map<string, number>();
        for (const nid of pool) counts.set(nid, (counts.get(nid) ?? 0) + 1);
        const sorted = [...counts.entries()].sort((a, b) => {
          if (b[1] !== a[1]) return b[1] - a[1];
          const ca = lookup(a[0]);
          const cb = lookup(b[0]);
          const da = ca ? deltaE2000(selfCol.lab, ca.lab) : 999;
          const db = cb ? deltaE2000(selfCol.lab, cb.lab) : 999;
          return da - db;
        });
        if (sorted.length === 0) continue;
        const bestId = sorted[0][0];
        const bestCol = lookup(bestId);
        if (!bestCol) continue;
        // 色差过大的孤立高对比色（如红鼻尖/绿瞳孔/黑瞳）保留；同色系/抗锯齿杂点合并
        if (deltaE2000(selfCol.lab, bestCol.lab) <= maxDeltaE || same8 === 0) {
          // 保护黑眼珠/红唇不轻易被浅色吞没
          if (selfCol.lab[0] < 24 && bestCol.lab[0] > 70 && same8 >= 1) continue;
          if (selfChroma > 38 && deltaE2000(selfCol.lab, bestCol.lab) > 22) continue;
          next[idx] = bestId;
          changed = true;
        }
      }
    }
    curr = next;
    if (!changed) break;
  }
  return curr;
}

/** 判断 3×3 邻域内移除中心点后，其余深色豆是否依然保持为单一 8-连通分量 */
function remainsOne8ComponentIn3x3(
  isDark: (idx: number) => boolean,
  width: number,
  height: number,
  cx: number,
  cy: number,
): boolean {
  const nCoords: Array<[number, number]> = [];
  for (let dy = -1; dy <= 1; dy += 1) {
    for (let dx = -1; dx <= 1; dx += 1) {
      if (dx === 0 && dy === 0) continue;
      const nx = cx + dx;
      const ny = cy + dy;
      if (nx < 0 || ny < 0 || nx >= width || ny >= height) continue;
      if (isDark(ny * width + nx)) {
        nCoords.push([nx, ny]);
      }
    }
  }
  if (nCoords.length <= 1) return false;
  const visited = new Uint8Array(nCoords.length);
  const stack = [0];
  visited[0] = 1;
  let seen = 1;
  while (stack.length > 0) {
    const i = stack.pop()!;
    const [ax, ay] = nCoords[i];
    for (let j = 0; j < nCoords.length; j += 1) {
      if (visited[j]) continue;
      const [bx, by] = nCoords[j];
      if (Math.abs(ax - bx) <= 1 && Math.abs(ay - by) <= 1) {
        visited[j] = 1;
        seen += 1;
        stack.push(j);
      }
    }
  }
  return seen === nCoords.length;
}

/**
 * 网格级 8-连通 L 型冗余拐角细化（Pixel-Perfect Thinning）：
 * 仅在同时满足 L 型正交阶梯、非 2D 实心深色块边缘、且移除后 3×3 邻域仍保持单一 8-连通分量时，
 * 原地剔除冗余深色拐角，彻底消除跨格双倍粗锯齿黑块。
 */
export function thinLShapedDarkLineCorners(
  cells: Array<string | null>,
  width: number,
  height: number,
  candidates: PaletteColor[],
): Array<string | null> {
  const colorMap = new Map<string, PaletteColor>();
  for (const c of candidates) colorMap.set(c.id, c);
  const lookup = (id: string | null): PaletteColor | undefined =>
    id ? colorMap.get(id) ?? getColor(id) : undefined;

  const isDarkId = (id: string | null): boolean => {
    const c = lookup(id);
    return Boolean(c && c.lab[0] < 40);
  };

  const out = cells.slice();
  const isDarkAt = (idx: number): boolean => isDarkId(out[idx]);
  const corners: Array<[number, number]> = [
    [-1, -1],
    [-1, 1],
    [1, -1],
    [1, 1],
  ];

  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const idx = y * width + x;
      if (!isDarkAt(idx)) continue;

      for (const [dx, dy] of corners) {
        const ortho1 = y * width + (x + dx);
        const ortho2 = (y + dy) * width + x;
        const diagIn = (y + dy) * width + (x + dx);
        const diagOut = (y - dy) * width + (x - dx);
        // 1. 正交 L 型阶梯；2. 对角两侧均非深色（保护黑发/瞳孔/黑猫实心块）；3. 拓扑连通保护
        if (
          isDarkAt(ortho1) &&
          isDarkAt(ortho2) &&
          !isDarkAt(diagIn) &&
          !isDarkAt(diagOut) &&
          remainsOne8ComponentIn3x3(isDarkAt, width, height, x, y)
        ) {
          // 优先替换为正交外侧邻近的非深色主填充豆
          const candNeighbors = [
            out[(y - dy) * width + x],
            out[y * width + (x - dx)],
            out[diagOut],
            out[diagIn],
          ];
          const replacementCounts = new Map<string, number>();
          let hasNull = false;
          for (const nid of candNeighbors) {
            if (!nid) {
              hasNull = true;
              continue;
            }
            if (!isDarkId(nid)) {
              replacementCounts.set(nid, (replacementCounts.get(nid) ?? 0) + 1);
            }
          }
          if (replacementCounts.size > 0) {
            const best = [...replacementCounts.entries()].sort((a, b) => b[1] - a[1])[0][0];
            out[idx] = best;
          } else if (hasNull) {
            out[idx] = null;
          }
          break;
        }
      }
    }
  }
  return out;
}

/**
 * 空间边缘过渡抗锯齿脏豆吸附（Edge-Local Antialias Snapping）：
 * 检查夹在深色线条 A 与浅色主块 B（L*_B - L*_A >= 25）之间的单宽过渡豆 P，
 * 若 P 在 Lab 空间共线于线段 AB（t ∈ [0.12, 0.88] 且 d_perp < 16），吸附至 B（或保连通吸附至 A）。
 */
export function snapEdgeAntialiasHalos(
  cells: Array<string | null>,
  width: number,
  height: number,
  candidates: PaletteColor[],
): Array<string | null> {
  const colorMap = new Map<string, PaletteColor>();
  for (const c of candidates) colorMap.set(c.id, c);
  const lookup = (id: string | null): PaletteColor | undefined =>
    id ? colorMap.get(id) ?? getColor(id) : undefined;

  const isDarkForConn = (id: string | null): boolean => {
    const c = lookup(id);
    return Boolean(c && c.lab[0] < 48);
  };

  // 若某个豆子参与 2×2 同色实心方阵，视为合法色块而非单宽抗锯齿脏豆
  const isPartOf2x2Solid = (x: number, y: number, id: string): boolean => {
    for (let oy = -1; oy <= 0; oy += 1) {
      for (let ox = -1; ox <= 0; ox += 1) {
        const bx = x + ox;
        const by = y + oy;
        if (bx < 0 || by < 0 || bx + 1 >= width || by + 1 >= height) continue;
        if (
          cells[by * width + bx] === id &&
          cells[by * width + bx + 1] === id &&
          cells[(by + 1) * width + bx] === id &&
          cells[(by + 1) * width + bx + 1] === id
        ) {
          return true;
        }
      }
    }
    return false;
  };

  const out = cells.slice();
  const isDarkOutAt = (idx: number): boolean => isDarkForConn(out[idx]);
  const axisPairs: Array<[[number, number], [number, number]]> = [
    [[-1, 0], [1, 0]],
    [[0, -1], [0, 1]],
    [[-1, -1], [1, 1]],
    [[-1, 1], [1, -1]],
  ];

  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const idx = y * width + x;
      const pId = out[idx];
      if (!pId) continue;
      const pCol = lookup(pId);
      if (!pCol) continue;
      if (isPartOf2x2Solid(x, y, pId)) continue;

      const pChroma = Math.hypot(pCol.lab[1], pCol.lab[2]);
      for (const [[dx1, dy1], [dx2, dy2]] of axisPairs) {
        const id1 = out[(y + dy1) * width + (x + dx1)];
        const id2 = out[(y + dy2) * width + (x + dx2)];
        if (!id1 || !id2 || id1 === pId || id2 === pId) continue;
        const c1 = lookup(id1);
        const c2 = lookup(id2);
        if (!c1 || !c2) continue;

        let aId = id1;
        let bId = id2;
        let aCol = c1;
        let bCol = c2;
        if (c1.lab[0] > c2.lab[0]) {
          aId = id2;
          bId = id1;
          aCol = c2;
          bCol = c1;
        }
        if (bCol.lab[0] - aCol.lab[0] < 25) continue;

        const vL = bCol.lab[0] - aCol.lab[0];
        const vA = bCol.lab[1] - aCol.lab[1];
        const vB = bCol.lab[2] - aCol.lab[2];
        const lenSq = vL * vL + vA * vA + vB * vB;
        if (lenSq < 1e-4) continue;

        const dL = pCol.lab[0] - aCol.lab[0];
        const dA = pCol.lab[1] - aCol.lab[1];
        const dB = pCol.lab[2] - aCol.lab[2];
        const t = (dL * vL + dA * vA + dB * vB) / lenSq;
        if (t < 0.12 || t > 0.88) continue;

        const perpL = dL - t * vL;
        const perpA = dA - t * vA;
        const perpB = dB - t * vB;
        const dPerp = Math.sqrt(perpL * perpL + perpA * perpA + perpB * perpB);
        if (dPerp >= 16) continue;
        // 保护高饱和独立五官色（红唇/彩瞳/腮红）
        if (pChroma > 36 && dPerp > 8) continue;

        // 默认吸附到浅色主填充色 B；若破坏暗色线条 A 的局部 8-连通性则吸附到 A
        const wouldBreakDark =
          pCol.lab[0] < 48 && !remainsOne8ComponentIn3x3(isDarkOutAt, width, height, x, y);
        out[idx] = wouldBreakDark ? aId : bId;
        break;
      }
    }
  }
  return out;
}

/**
 * 物理可熨烫单一连通保障（Ensure Physically Connected）：
 * 1. 填实被主体外轮廓封闭的内部空洞（防止白熊腹部/衣领镂穿）；
 * 2. 清理游离小碎豆，并对多主体/带文字表情包添加 H1 纯白贴纸包边与最短桥接，确保 8-连通分量 === 1；
 * 3. 加固脆弱的纯对角单点接触处（可选用 H1 补强），确保现实热熔揭纸不散架。
 */
export function ensurePhysicallyConnected(
  cells: Array<string | null>,
  width: number,
  height: number,
  activePalette: PaletteColor[],
  sceneMode: string,
): Array<string | null> {
  const total = width * height;
  if (total === 0) return cells;

  const h1 =
    activePalette.find((c) => c.primaryCode === 'H1' || c.id === 'H1') ??
    nearestPaletteColor([253, 251, 255], activePalette);
  const backingId = h1.id;

  const out = cells.slice();

  // 1. 回填与外边缘不连通的内部封闭空洞（非 anime/chibi 仅回填 <= 220 格的小空洞，防误填）
  const extEmpty = new Uint8Array(total);
  const q = new Int32Array(total);
  let head = 0;
  let tail = 0;
  const pushEmpty = (idx: number) => {
    if (!out[idx] && !extEmpty[idx]) {
      extEmpty[idx] = 1;
      q[tail++] = idx;
    }
  };
  for (let x = 0; x < width; x += 1) {
    pushEmpty(x);
    pushEmpty((height - 1) * width + x);
  }
  for (let y = 0; y < height; y += 1) {
    pushEmpty(y * width);
    pushEmpty(y * width + (width - 1));
  }
  while (head < tail) {
    const curr = q[head++];
    const cx = curr % width;
    const cy = Math.floor(curr / width);
    if (cx > 0) pushEmpty(curr - 1);
    if (cx < width - 1) pushEmpty(curr + 1);
    if (cy > 0) pushEmpty(curr - width);
    if (cy < height - 1) pushEmpty(curr + width);
  }

  const maxHoleFill = sceneMode === 'anime' || sceneMode === 'chibi' ? total : 220;
  const holeVisited = new Uint8Array(total);
  for (let start = 0; start < total; start += 1) {
    if (out[start] || extEmpty[start] || holeVisited[start]) continue;
    const holePixels: number[] = [];
    let h = 0;
    let t = 0;
    q[t++] = start;
    holeVisited[start] = 1;
    while (h < t) {
      const curr = q[h++];
      holePixels.push(curr);
      const cx = curr % width;
      const cy = Math.floor(curr / width);
      const ns = [
        cx > 0 ? curr - 1 : -1,
        cx < width - 1 ? curr + 1 : -1,
        cy > 0 ? curr - width : -1,
        cy < height - 1 ? curr + width : -1,
      ];
      for (let k = 0; k < 4; k += 1) {
        const ni = ns[k];
        if (ni !== -1 && !out[ni] && !extEmpty[ni] && !holeVisited[ni]) {
          holeVisited[ni] = 1;
          q[t++] = ni;
        }
      }
    }
    if (holePixels.length <= maxHoleFill) {
      for (let k = 0; k < holePixels.length; k += 1) {
        out[holePixels[k]] = backingId;
      }
    }
  }

  // 2. 分析 8-连通分量
  const collectComponents8 = (): Array<number[]> => {
    const compId = new Int32Array(total);
    compId.fill(-1);
    const comps: Array<number[]> = [];
    for (let start = 0; start < total; start += 1) {
      if (!out[start] || compId[start] !== -1) continue;
      const id = comps.length;
      const pixels: number[] = [];
      let h = 0;
      let t = 0;
      q[t++] = start;
      compId[start] = id;
      while (h < t) {
        const curr = q[h++];
        pixels.push(curr);
        const cx = curr % width;
        const cy = Math.floor(curr / width);
        for (let dy = -1; dy <= 1; dy += 1) {
          const ny = cy + dy;
          if (ny < 0 || ny >= height) continue;
          for (let dx = -1; dx <= 1; dx += 1) {
            if (dx === 0 && dy === 0) continue;
            const nx = cx + dx;
            if (nx < 0 || nx >= width) continue;
            const ni = ny * width + nx;
            if (out[ni] && compId[ni] === -1) {
              compId[ni] = id;
              q[t++] = ni;
            }
          }
        }
      }
      comps.push(pixels);
    }
    comps.sort((a, b) => b.length - a.length);
    return comps;
  };

  let comps = collectComponents8();
  if (comps.length === 0) return out;

  // 清理外部游离飞须/孤立噪点碎块
  if (comps.length > 1) {
    if (sceneMode === 'anime') {
      // 保留主体与文字有效块（>= 5 颗），丢弃极小压缩尘点
      for (let i = 1; i < comps.length; i += 1) {
        if (comps[i].length < 5) {
          for (const p of comps[i]) out[p] = null;
        }
      }
      comps = collectComponents8();
    } else {
      // chibi / korean / realistic：只保留最大主连通块（及非常大的有效人物块 >= 8% 总豆数），剔除飞须碎豆
      const minKeep = Math.max(40, Math.floor(comps[0].length * 0.08));
      for (let i = 1; i < comps.length; i += 1) {
        if (comps[i].length < minKeep) {
          for (const p of comps[i]) out[p] = null;
        }
      }
      comps = collectComponents8();
    }
  }

  // 若仍存在多个合法分离块（如微信表情包底部文字与角色之间），以 1 格宽 H1 白底贴纸包边与最短桥接连体
  if (comps.length > 1) {
    // 1 格膨胀 H1 贴纸底托（把相近文字连成一整条）
    const toWhite: number[] = [];
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const idx = y * width + x;
        if (out[idx]) continue;
        const hasAdj =
          (x > 0 && out[idx - 1]) ||
          (x < width - 1 && out[idx + 1]) ||
          (y > 0 && out[idx - width]) ||
          (y < height - 1 && out[idx + width]);
        if (hasAdj) toWhite.push(idx);
      }
    }
    for (const idx of toWhite) out[idx] = backingId;

    // 重复用最短 H1 桥接把所有剩余分离块连接到最大主块
    comps = collectComponents8();
    while (comps.length > 1) {
      const mainPixels = comps[0];
      let bestA = mainPixels[0];
      let bestB = comps[1][0];
      let bestD = Number.POSITIVE_INFINITY;
      const stepM = Math.max(1, Math.floor(mainPixels.length / 400));
      for (let cIdx = 1; cIdx < comps.length; cIdx += 1) {
        const sub = comps[cIdx];
        const stepS = Math.max(1, Math.floor(sub.length / 120));
        for (let i = 0; i < mainPixels.length; i += stepM) {
          const mx = mainPixels[i] % width;
          const my = Math.floor(mainPixels[i] / width);
          for (let j = 0; j < sub.length; j += stepS) {
            const sx = sub[j] % width;
            const sy = Math.floor(sub[j] / width);
            const dist = (mx - sx) * (mx - sx) + (my - sy) * (my - sy);
            if (dist < bestD) {
              bestD = dist;
              bestA = mainPixels[i];
              bestB = sub[j];
            }
          }
        }
      }
      // 画一条 3 格宽的 4-连通 H1 桥（曼哈顿折线），确保物理熨烫更结实
      let x = bestA % width;
      let y = Math.floor(bestA / width);
      const tx = bestB % width;
      const ty = Math.floor(bestB / width);
      while (x !== tx || y !== ty) {
        for (let bx = x - 1; bx <= x + 1; bx += 1) {
          if (bx >= 0 && bx < width && !out[y * width + bx]) {
            out[y * width + bx] = backingId;
          }
        }
        if (y !== ty) y += y < ty ? 1 : -1;
        else if (x !== tx) x += x < tx ? 1 : -1;
      }
      comps = collectComponents8();
    }
  }

  // 3. 加固脆弱的纯对角单点接触（2×2 棋盘格），填充相邻实体豆色，消除暗色外轮廓上的白色“痘点”
  for (let y = 0; y < height - 1; y += 1) {
    for (let x = 0; x < width - 1; x += 1) {
      const a = y * width + x;
      const b = a + 1;
      const c = a + width;
      const d = c + 1;
      if (out[a] && out[d] && !out[b] && !out[c]) {
        out[b] = out[a];
      } else if (out[b] && out[c] && !out[a] && !out[d]) {
        out[a] = out[b];
      }
    }
  }

  return out;
}

export function loadImageFromSrc(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('无法加载图片资源'));
    image.src = src;
  });
}

function loadImageFromFile(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    const url = URL.createObjectURL(file);
    image.onload = () => {
      URL.revokeObjectURL(url);
      resolve(image);
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('无法解析选中的图片文件'));
    };
    image.src = url;
  });
}

function sampleGridCells(
  data: Uint8ClampedArray,
  sourceWidth: number,
  sourceHeight: number,
  width: number,
  height: number,
  bgMask: Uint8Array | null,
  profile: StyleProfile,
  speckleStrength: number,
  preserveDarkLines = false,
  preserveLipAccents = false,
): SampledCell[] {
  const cells: SampledCell[] = [];
  const totalSamples = profile.sampleSide * profile.sampleSide;
  const labCache = new Map<number, [number, number, number]>();
  const getLabCached = (rgb: [number, number, number]): [number, number, number] => {
    const key = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2];
    let lab = labCache.get(key);
    if (!lab) {
      lab = rgbToLab(rgb);
      labCache.set(key, lab);
    }
    return lab;
  };

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const samples: Array<[number, number, number]> = [];
      const rawSamples: Array<[number, number, number]> = [];
      let backgroundCount = 0;
      let r = 0;
      let g = 0;
      let b = 0;

      for (let sy = 0; sy < profile.sampleSide; sy += 1) {
        for (let sx = 0; sx < profile.sampleSide; sx += 1) {
          const sourceX = Math.min(
            sourceWidth - 1,
            Math.max(0, Math.floor(((x + (sx + 0.5) / profile.sampleSide) / width) * sourceWidth)),
          );
          const sourceY = Math.min(
            sourceHeight - 1,
            Math.max(0, Math.floor(((y + (sy + 0.5) / profile.sampleSide) / height) * sourceHeight)),
          );
          const pixelIndex = sourceY * sourceWidth + sourceX;
          const index = pixelIndex * 4;
          const alpha = data[index + 3];
          if (alpha < 24 || (bgMask !== null && bgMask[pixelIndex] === 1)) {
            backgroundCount += 1;
            continue;
          }
          const rgb: [number, number, number] = [data[index], data[index + 1], data[index + 2]];
          const simplified = simplifySourceRgb(rgb, speckleStrength);
          rawSamples.push(rgb);
          samples.push(simplified);
          r += simplified[0];
          g += simplified[1];
          b += simplified[2];
        }
      }

      let lineOverrideRgb: [number, number, number] | null = null;
      let lipAccentRgb: [number, number, number] | null = null;
      let forceOutlineKeep = false;

      if (preserveDarkLines && rawSamples.length >= 3) {
        const sampleLabs = rawSamples.map((rgb) => ({
          rgb,
          lab: getLabCached(rgb),
        }));
        const darkAbsolute = sampleLabs
          .filter((item) => item.lab[0] < 30)
          .sort((a, b) => a.lab[0] - b.lab[0]);
        // 即使格子背景占比较高（如 52×52 下的细外框），只要包含 >= 4 颗真正的纯黑描边像素也保留轮廓不让其断裂
        if (darkAbsolute.length >= 4 && backgroundCount / totalSamples >= profile.backgroundThreshold) {
          lineOverrideRgb = darkAbsolute[Math.floor(darkAbsolute.length / 2)].rgb;
          forceOutlineKeep = true;
        } else if (rawSamples.length >= 4 && backgroundCount / totalSamples < profile.backgroundThreshold) {
          const sortedL = sampleLabs.map((item) => item.lab[0]).sort((a, b) => a - b);
          const p75L = sortedL[Math.min(sortedL.length - 1, Math.floor(sortedL.length * 0.75))];
          // 仅保真正的深色描边实线（L* < 32 且明度落差 >= 28），既保留眼镜框/眼瞳又避免把白猫灰纹与白衬衫褶皱误染成黑点
          const darkLinePixels = sampleLabs
            .filter((item) => p75L - item.lab[0] >= 28 && item.lab[0] < 32)
            .sort((a, b) => a.lab[0] - b.lab[0]);
          const minLineHits = Math.max(4, Math.ceil(rawSamples.length * 0.22));

          if (darkLinePixels.length >= minLineHits) {
            lineOverrideRgb = darkLinePixels[Math.floor(darkLinePixels.length / 2)].rgb;
          } else if (preserveLipAccents) {
            // 保留珊瑚粉红润嘴唇/腮红（a* > 16）不被肤色均值淹没
            const accentPixels = sampleLabs
              .filter((item) => item.lab[1] > 16)
              .sort((a, b) => a.lab[1] - b.lab[1]);
            if (accentPixels.length >= 3 && accentPixels.length / rawSamples.length >= 0.24) {
              lipAccentRgb = accentPixels[Math.floor(accentPixels.length / 2)].rgb;
            }
          }
        }
      }

      cells.push({
        samples,
        average:
          samples.length > 0
            ? [Math.round(r / samples.length), Math.round(g / samples.length), Math.round(b / samples.length)]
            : null,
        backgroundShare: forceOutlineKeep ? 0 : backgroundCount / totalSamples,
        lineOverrideRgb,
        lipAccentRgb,
      });
    }
  }
  return cells;
}

function rankPaletteColors(
  sampledCells: SampledCell[],
  options: ConvertOptions,
  activePalette: PaletteColor[],
  profile: StyleProfile,
  isKorean = false,
): Array<{ color: PaletteColor; count: number; score: number }> {
  const counts = new Map<string, { color: PaletteColor; count: number }>();
  // 对同色阶 RGB 缓存最近拼豆色，将几十万采样点降为几千次查询
  const rgbCache = new Map<number, PaletteColor>();
  let total = 0;
  const addCount = (rgb: [number, number, number], weight: number) => {
    const key = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2];
    let color = rgbCache.get(key);
    if (!color) {
      color = nearestPaletteColor(rgb, activePalette);
      rgbCache.set(key, color);
    }
    const bucket = counts.get(color.id) ?? { color, count: 0 };
    bucket.count += weight;
    counts.set(color.id, bucket);
  };
  sampledCells.forEach((cell) => {
    if (cell.backgroundShare >= profile.backgroundThreshold || cell.samples.length === 0) return;
    cell.samples.forEach((rgb) => {
      total += 1;
      addCount(rgb, 1);
    });
    if (cell.lineOverrideRgb) {
      addCount(cell.lineOverrideRgb, isKorean ? 18 : 10);
    }
    if (cell.lipAccentRgb) {
      addCount(cell.lipAccentRgb, isKorean ? 22 : 12);
    }
  });
  const rows = [...counts.values()]
    .map((entry) => {
      const chroma = colorChroma(entry.color.rgb);
      const share = total > 0 ? entry.count / total : 0;
      const lightness = luminance(entry.color.rgb);
      const lipBoost = isKorean && entry.color.lab[1] > 16 ? 2.6 : 1;
      const accentBoost = chroma > 48 ? 2.25 : chroma > 28 ? 1.4 : 1;
      const minorityAccentBoost = chroma > 58 && share < 0.018 ? 2.45 : 1;
      const darkLineBoost = entry.color.lab[0] < 42 || lightness < 48 ? 1.65 : 1;
      const lightNeutralPenalty = lightness > 210 && chroma < 22 ? 0.82 : 1;
      return {
        ...entry,
        score: entry.count * accentBoost * minorityAccentBoost * darkLineBoost * lipBoost * lightNeutralPenalty,
      };
    })
    .sort((a, b) => b.score - a.score || b.count - a.count);
  return rows.length > 0
    ? rows
    : activePalette.slice(0, options.maxColors).map((color) => ({ color, count: 1, score: 1 }));
}

function selectCandidateColors(
  ranked: Array<{ color: PaletteColor; count: number; score: number }>,
  maxColors: number,
  activePalette: PaletteColor[],
  strength: number,
  profile: StyleProfile,
  isKorean = false,
): PaletteColor[] {
  const level = Math.max(0, Math.min(4, Math.round(strength)));
  const selected: PaletteColor[] = [];
  const selectedIds = new Set<string>();
  const add = (color: PaletteColor, allowSimilar = false) => {
    if (selectedIds.has(color.id) || selected.length >= maxColors) return false;
    if (!allowSimilar && selected.length > 0) {
      const chroma = colorChroma(color.rgb);
      const isProtectedLineOrLip = isKorean && (color.lab[0] < 42 || color.lab[1] > 16);
      // 已校准至 CIELAB ΔE2000 量纲
      const baseThreshold = isKorean
        ? isProtectedLineOrLip
          ? 3.2
          : 4.2
        : luminance(color.rgb) < 48 || chroma > 58
          ? 5.5
          : 10;
      const threshold = isKorean
        ? baseThreshold
        : (baseThreshold + level * (chroma > 58 ? 1.0 : 2.2)) * profile.candidateDistanceFactor;
      const nearestDistance = Math.min(...selected.map((item) => deltaE2000(color.lab, item.lab)));
      if (nearestDistance < threshold) return false;
    }
    selected.push(color);
    selectedIds.add(color.id);
    return true;
  };

  const chooseDiverseUntil = (targetCount: number) => {
    while (selected.length < Math.min(maxColors, targetCount)) {
      const choices = ranked
        .filter((entry) => !selectedIds.has(entry.color.id))
        .map((entry) => ({
          entry,
          diversityScore: candidateDiversityScore(entry, selected),
        }))
        .sort((a, b) => b.diversityScore - a.diversityScore);
      const added = choices.some((choice) => add(choice.entry.color));
      if (!added) break;
    }
  };

  const sortedByCount = [...ranked].sort((a, b) => b.count - a.count);
  sortedByCount.forEach((entry) => {
    if (selected.length < Math.ceil(maxColors * 0.28)) add(entry.color);
  });

  const protectedFeatureSlots = Math.max(2, Math.ceil(maxColors * (profile.useAverageFallback ? 0.28 : 0.22)));
  const featureCandidates = ranked
    .filter((entry) => isFeatureColor(entry.color, entry.count, ranked))
    .map((entry) => ({
      entry,
      featureScore: featureColorScore(entry, selected),
    }))
    .sort((a, b) => b.featureScore - a.featureScore);

  featureCandidates.forEach((choice) => {
    if (
      selected.length < maxColors &&
      selected.filter((color) => isFeaturePaletteColor(color)).length < protectedFeatureSlots
    ) {
      add(choice.entry.color, shouldAllowFeatureSimilarity(choice.entry.color, selected));
    }
  });

  ranked
    .filter((entry) => isFeaturePaletteColor(entry.color))
    .forEach((entry) => add(entry.color, shouldAllowFeatureSimilarity(entry.color, selected)));
  chooseDiverseUntil(Math.ceil(maxColors * profile.candidateTargetRatio));
  ranked.forEach((entry) => add(entry.color));
  if (profile.useAverageFallback || selected.length < Math.min(6, maxColors)) {
    ranked.forEach((entry) => add(entry.color, true));
  }

  return selected.length > 0 ? selected : activePalette.slice(0, maxColors);
}

function isFeatureColor(
  color: PaletteColor,
  count: number,
  ranked: Array<{ color: PaletteColor; count: number; score: number }>,
): boolean {
  const maxCount = Math.max(1, ranked[0]?.count ?? 1);
  const shareOfLargest = count / maxCount;
  const chroma = colorChroma(color.rgb);
  const lightness = luminance(color.rgb);
  if (chroma > 70 && shareOfLargest > 0.002) return true;
  if (chroma > 52 && shareOfLargest > 0.006) return true;
  if (lightness < 36 && shareOfLargest > 0.003) return true;
  return false;
}

function isFeaturePaletteColor(color: PaletteColor): boolean {
  return colorChroma(color.rgb) > 48 || luminance(color.rgb) < 45 || color.lab[1] > 16;
}

function shouldAllowFeatureSimilarity(color: PaletteColor, selected: PaletteColor[]): boolean {
  if (selected.length === 0) return false;
  const nearestDistance = Math.min(...selected.map((item) => deltaE2000(color.lab, item.lab)));
  const chroma = colorChroma(color.rgb);
  return chroma > 68 && nearestDistance > 4.5;
}

function featureColorScore(
  entry: { color: PaletteColor; count: number; score: number },
  selected: PaletteColor[],
): number {
  const chroma = colorChroma(entry.color.rgb);
  const lightness = luminance(entry.color.rgb);
  const selectedDistance =
    selected.length > 0
      ? Math.min(...selected.map((color) => deltaE2000(entry.color.lab, color.lab)))
      : 28;
  const saturationBoost = 1 + Math.min(3.2, chroma / 34);
  const contrastBoost = lightness < 42 ? 1.8 : 1;
  const differenceBoost = Math.max(0.8, Math.min(4.5, selectedDistance / 7));
  return Math.sqrt(Math.max(1, entry.count)) * saturationBoost * contrastBoost * differenceBoost;
}

function candidateDiversityScore(
  entry: { color: PaletteColor; count: number; score: number },
  selected: PaletteColor[],
): number {
  if (selected.length === 0) return entry.score;
  const distance = Math.min(...selected.map((color) => deltaE2000(entry.color.lab, color.lab)));
  const chroma = colorChroma(entry.color.rgb);
  const lightness = luminance(entry.color.rgb);
  const distinctBoost = Math.max(0.35, Math.min(5.4, (distance / 8) ** 1.55));
  const featureBoost = chroma > 58 || lightness < 48 ? 2.15 : chroma > 34 ? 1.36 : 1;
  const countSignal = Math.sqrt(Math.max(1, entry.count));
  return countSignal * distinctBoost * featureBoost;
}

function chooseCellColor(
  cell: SampledCell,
  candidates: PaletteColor[],
  profile: StyleProfile,
  rgbCache: Map<number, PaletteColor>,
): string | null {
  if (cell.backgroundShare >= profile.backgroundThreshold || cell.samples.length === 0) return null;
  const pickNearest = (rgb: [number, number, number]): PaletteColor => {
    const key = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2];
    let color = rgbCache.get(key);
    if (!color) {
      color = nearestPaletteColor(rgb, candidates);
      rgbCache.set(key, color);
    }
    return color;
  };
  // 保线优先级：深色线条中位数 > 珊瑚粉红润唇/腮红 > 多数投票主色
  if (cell.lineOverrideRgb) {
    return pickNearest(cell.lineOverrideRgb).id;
  }
  if (cell.lipAccentRgb) {
    return pickNearest(cell.lipAccentRgb).id;
  }
  const counts = new Map<string, { color: PaletteColor; count: number }>();
  cell.samples.forEach((rgb) => {
    const color = pickNearest(rgb);
    const bucket = counts.get(color.id) ?? { color, count: 0 };
    bucket.count += 1;
    counts.set(color.id, bucket);
  });
  const ranked = [...counts.values()].sort((a, b) => b.count - a.count);
  const primary = ranked[0];
  if (!primary) return null;
  const primaryShare = primary.count / cell.samples.length;
  if (primaryShare >= profile.dominanceThreshold || !profile.useAverageFallback || !cell.average) {
    return primary.color.id;
  }
  return nearestPaletteColor(cell.average, candidates).id;
}

function reduceSpeckles(
  cells: Array<string | null>,
  width: number,
  height: number,
  strength: number,
  candidates: PaletteColor[],
  maxMergeDeltaE?: number,
): Array<string | null> {
  const iterations = Math.max(0, Math.min(4, Math.round(strength)));
  if (iterations === 0) return cells;
  const colorMap = new Map(candidates.map((color) => [color.id, color]));
  let next = cells.slice();
  for (let pass = 0; pass < iterations; pass += 1) {
    const current = next;
    next = current.slice();
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const index = y * width + x;
        const colorId = current[index];
        if (!colorId) continue;
        const neighbors = neighborColorIds(current, width, height, x, y);
        const sameCount = neighbors.filter((item) => item === colorId).length;
        const majority = majorityColor(neighbors);
        if (!majority.colorId) continue;
        if (
          !areSimilarColors(
            colorMap.get(colorId),
            colorMap.get(majority.colorId),
            strength,
            false,
            maxMergeDeltaE,
          )
        ) {
          continue;
        }
        const requiredMajority = iterations >= 4 ? (pass === 0 ? 3 : 4) : pass === 0 ? 4 : 5;
        const sameLimit = iterations >= 4 ? (pass === 0 ? 2 : 1) : pass === 0 ? 1 : 0;
        if (sameCount <= sameLimit && majority.count >= requiredMajority) {
          next[index] = majority.colorId;
        }
      }
    }
  }
  return next;
}

function reduceTinyRegions(
  cells: Array<string | null>,
  width: number,
  height: number,
  strength: number,
  candidates: PaletteColor[],
  maxMergeDeltaE?: number,
  preserveKoreanFeatures = false,
): Array<string | null> {
  const level = Math.max(0, Math.min(4, Math.round(strength)));
  const maxRegionSize = [0, 1, 2, 5, 9][level];
  if (maxRegionSize <= 0) return cells;
  const colorMap = new Map(candidates.map((color) => [color.id, color]));
  const next = cells.slice();
  const visited = new Uint8Array(cells.length);
  const offsets = [
    [1, 0],
    [-1, 0],
    [0, 1],
    [0, -1],
  ] as const;

  for (let start = 0; start < cells.length; start += 1) {
    const colorId = cells[start];
    if (!colorId || visited[start]) continue;
    const regionColor = colorMap.get(colorId);
    if (
      preserveKoreanFeatures &&
      regionColor &&
      (regionColor.lab[0] < 42 || regionColor.lab[1] > 16)
    ) {
      visited[start] = 1;
      continue;
    }
    const region: number[] = [];
    const borderCounts = new Map<string, number>();
    const queue = [start];
    visited[start] = 1;

    for (let cursor = 0; cursor < queue.length; cursor += 1) {
      const index = queue[cursor];
      region.push(index);
      const x = index % width;
      const y = Math.floor(index / width);
      offsets.forEach(([dx, dy]) => {
        const nx = x + dx;
        const ny = y + dy;
        if (nx < 0 || ny < 0 || nx >= width || ny >= height) return;
        const neighborIndex = ny * width + nx;
        const neighborColorId = cells[neighborIndex];
        if (neighborColorId === colorId && !visited[neighborIndex]) {
          visited[neighborIndex] = 1;
          queue.push(neighborIndex);
          return;
        }
        if (neighborColorId && neighborColorId !== colorId) {
          borderCounts.set(neighborColorId, (borderCounts.get(neighborColorId) ?? 0) + 1);
        }
      });
    }

    if (region.length > maxRegionSize || borderCounts.size === 0) continue;
    const replacement = [...borderCounts.entries()]
      .sort((a, b) => b[1] - a[1])
      .find(([neighborColorId]) =>
        areSimilarColors(
          regionColor,
          colorMap.get(neighborColorId),
          strength,
          true,
          maxMergeDeltaE,
        ),
      )?.[0];
    if (!replacement) continue;
    region.forEach((index) => {
      next[index] = replacement;
    });
  }

  return next;
}

function mergeSimilarColors(
  cells: Array<string | null>,
  strength: number,
  candidates: PaletteColor[],
  maxMergeDeltaE?: number,
): Array<string | null> {
  const level = Math.max(0, Math.min(4, Math.round(strength)));
  if (level === 0) return cells;
  const colorMap = new Map(candidates.map((color) => [color.id, color]));
  const counts = new Map<string, number>();
  cells.forEach((colorId) => {
    if (!colorId) return;
    counts.set(colorId, (counts.get(colorId) ?? 0) + 1);
  });
  const rows = [...counts.entries()]
    .flatMap(([colorId, count]) => {
      const color = colorMap.get(colorId);
      return color ? [{ colorId, color, count }] : [];
    })
    .sort((a, b) => b.count - a.count);
  const total = rows.reduce((sum, row) => sum + row.count, 0);
  const replacements = new Map<string, string>();

  rows.forEach((row, index) => {
    const rare = row.count <= Math.max(3, total * (0.006 + level * 0.003));
    const target = rows.slice(0, index).find((candidate) =>
      areSimilarColors(row.color, candidate.color, level, rare, maxMergeDeltaE),
    );
    if (target) replacements.set(row.colorId, replacements.get(target.colorId) ?? target.colorId);
  });

  if (replacements.size === 0) return cells;
  return cells.map((colorId) => (colorId ? replacements.get(colorId) ?? colorId : null));
}

function areSimilarColors(
  from: PaletteColor | undefined,
  to: PaletteColor | undefined,
  strength: number,
  rare: boolean,
  maxMergeDeltaE?: number,
): boolean {
  if (!from || !to || from.id === to.id) return false;
  const level = Math.max(0, Math.min(4, Math.round(strength)));
  const baseThreshold = [0, 5.5, 8.5, 11.5, 15][level];
  if (baseThreshold <= 0) return false;

  // 铁律 1：禁止将高彩度珊瑚粉唇色/腮红（a* > 16）与肤色或其他低红度色合并
  if (
    (from.lab[1] > 16 && to.lab[1] <= 15) ||
    (to.lab[1] > 16 && from.lab[1] <= 15) ||
    ((from.lab[1] > 16 || to.lab[1] > 16) && Math.abs(from.lab[1] - to.lab[1]) > 5)
  ) {
    return false;
  }

  // 铁律 2：禁止将深色描边（L* < 42）与中间色合并
  if ((from.lab[0] < 42 && to.lab[0] >= 42) || (to.lab[0] < 42 && from.lab[0] >= 42)) {
    return false;
  }

  const fromChroma = colorChroma(from.rgb);
  const toChroma = colorChroma(to.rgb);
  const fromLuminance = luminance(from.rgb);
  const toLuminance = luminance(to.rgb);
  // 保护极高明度近白（眼白/白衣）不被浅暖肤色误并
  const hasPureNearWhite =
    (from.lab[0] > 95 && fromChroma < 15) || (to.lab[0] > 95 && toChroma < 15);
  if (hasPureNearWhite && Math.abs(from.lab[0] - to.lab[0]) > 8) {
    return false;
  }

  const distance = deltaE2000(from.lab, to.lab);
  // 铁律 3：若显式传入严格合并上限（如韩系漫改 4.2），直接作为硬上限
  if (typeof maxMergeDeltaE === 'number') {
    return distance <= maxMergeDeltaE;
  }

  const saturationMismatch = Math.abs(fromChroma - toChroma);
  const luminanceMismatch = Math.abs(fromLuminance - toLuminance);
  const bothDark = fromLuminance < 84 && toLuminance < 84;
  const bothLightNeutral = fromLuminance > 188 && toLuminance > 188 && fromChroma < 46 && toChroma < 46;
  const bothMuted = fromLuminance > 96 && toLuminance > 96 && fromChroma < 82 && toChroma < 82;
  let threshold = baseThreshold * (rare ? 1.4 : 1);
  if (bothDark || bothLightNeutral || bothMuted) threshold *= 1.15;
  if (fromChroma > 78 || toChroma > 78) threshold *= 0.72;
  if (saturationMismatch > 56) threshold *= 0.6;
  if (luminanceMismatch > 86 && !bothDark) threshold *= 0.58;
  return distance <= threshold;
}

function neighborColorIds(
  cells: Array<string | null>,
  width: number,
  height: number,
  x: number,
  y: number,
): Array<string | null> {
  const result: Array<string | null> = [];
  for (let dy = -1; dy <= 1; dy += 1) {
    for (let dx = -1; dx <= 1; dx += 1) {
      if (dx === 0 && dy === 0) continue;
      const nx = x + dx;
      const ny = y + dy;
      if (nx < 0 || ny < 0 || nx >= width || ny >= height) continue;
      result.push(cells[ny * width + nx]);
    }
  }
  return result;
}

function majorityColor(colors: Array<string | null>): { colorId: string | null; count: number } {
  const counts = new Map<string, number>();
  colors.forEach((colorId) => {
    if (!colorId) return;
    counts.set(colorId, (counts.get(colorId) ?? 0) + 1);
  });
  return (
    [...counts.entries()]
      .map(([colorId, count]) => ({ colorId, count }))
      .sort((a, b) => b.count - a.count)[0] ?? { colorId: null, count: 0 }
  );
}

function luminance(rgb: [number, number, number]): number {
  return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2];
}

function colorChroma(rgb: [number, number, number]): number {
  return Math.max(...rgb) - Math.min(...rgb);
}

function simplifySourceRgb(rgb: [number, number, number], strength: number): [number, number, number] {
  const level = Math.max(0, Math.min(4, Math.round(strength)));
  if (level === 0) return rgb;
  const channelStep = [1, 5, 9, 14, 20][level];
  const neutralThreshold = [0, 8, 14, 20, 28][level];
  const chroma = colorChroma(rgb);
  if (chroma <= neutralThreshold) {
    const value = quantizeChannel(luminance(rgb), channelStep);
    return [value, value, value];
  }
  return [
    quantizeChannel(rgb[0], channelStep),
    quantizeChannel(rgb[1], channelStep),
    quantizeChannel(rgb[2], channelStep),
  ];
}

function quantizeChannel(value: number, step: number): number {
  return Math.max(0, Math.min(255, Math.round(value / step) * step));
}

function clampStrength(value: number): number {
  return Math.max(0, Math.min(4, Math.round(value)));
}

function clampChannel(value: number): number {
  return value < 0 ? 0 : value > 255 ? 255 : Math.round(value);
}

function srgbToLinear(c: number): number {
  const s = c / 255;
  return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
}

function linearToSrgb(c: number): number {
  const clamped = Math.max(0, Math.min(1, c));
  const s = clamped <= 0.0031308 ? clamped * 12.92 : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
  return clampChannel(s * 255);
}

/**
 * 1:1 真人写实照片预处理（全局线性白平衡 + 5×5 保边双边滤波版）：
 * 0. 线性 RGB 空间全局统一白平衡增益（钳位 [0.88, 1.14]，对全图亮暗一致应用，消除高光/暗部色相撕裂）；
 * 1. 保黑位柔和色调曲线（保护 L* < 22 的瞳孔与发色，饱和度 +8%）；
 * 2. 5×5 保边双边滤波（sigmaSpace=2.0, sigmaRange=24），平滑皮肤渐变消除迷彩麻点；
 * 3. 轻量边缘微锐化（0.22）。
 */
function preprocessPortraitForBeads(
  data: Uint8ClampedArray,
  width: number,
  height: number,
): void {
  const total = width * height;
  if (total === 0) return;

  // 步骤 0：线性 RGB 空间全局灰世界白平衡（剔除过暗/过曝极值，防止纯黑猫等偏色）
  let wbCount = 0;
  let sumLinR = 0;
  let sumLinG = 0;
  let sumLinB = 0;
  let opaqueCount = 0;
  for (let i = 0; i < total; i += 1) {
    const p = i * 4;
    if (data[p + 3] < 24) continue;
    opaqueCount += 1;
    const r = data[p];
    const g = data[p + 1];
    const b = data[p + 2];
    const lum = 0.299 * r + 0.587 * g + 0.114 * b;
    if (lum >= 25 && lum <= 240) {
      wbCount += 1;
      sumLinR += srgbToLinear(r);
      sumLinG += srgbToLinear(g);
      sumLinB += srgbToLinear(b);
    }
  }

  let gainR = 1;
  let gainG = 1;
  let gainB = 1;
  if (opaqueCount > 0 && wbCount / opaqueCount >= 0.15) {
    const meanR = sumLinR / wbCount;
    const meanG = sumLinG / wbCount;
    const meanB = sumLinB / wbCount;
    const avg = (meanR + meanG + meanB) / 3;
    if (avg > 0.02) {
      const clampG = (v: number) => Math.max(0.88, Math.min(1.14, v));
      // 温和收敛 65% 到中性灰世界，避免强色光场景过度反偏
      gainR = clampG(1 + (avg / Math.max(1e-4, meanR) - 1) * 0.65);
      gainG = clampG(1 + (avg / Math.max(1e-4, meanG) - 1) * 0.65);
      gainB = clampG(1 + (avg / Math.max(1e-4, meanB) - 1) * 0.65);
    }
  }

  // 步骤 1：全局一致应用线性白平衡 + 保黑位柔和色调曲线 + 饱和度 +8%
  const lit = new Float32Array(total * 3);
  for (let i = 0; i < total; i += 1) {
    const p = i * 4;
    if (data[p + 3] < 24) {
      lit[i * 3] = data[p];
      lit[i * 3 + 1] = data[p + 1];
      lit[i * 3 + 2] = data[p + 2];
      continue;
    }
    const r = linearToSrgb(srgbToLinear(data[p]) * gainR);
    const g = linearToSrgb(srgbToLinear(data[p + 1]) * gainG);
    const b = linearToSrgb(srgbToLinear(data[p + 2]) * gainB);
    const lStar = rgbToLab([r, g, b])[0];

    let gain = 1;
    if (lStar < 16) {
      gain = 0.96;
    } else if (lStar < 22) {
      gain = 1.0;
    } else if (lStar <= 84) {
      const t = (lStar - 22) / 62;
      const sCurve = 0.5 - 0.5 * Math.cos(Math.PI * t);
      gain = 0.99 + 0.055 * sCurve;
    } else {
      gain = 0.99;
    }

    const rr = r * gain;
    const gg = g * gain;
    const bb = b * gain;
    const lum = 0.299 * rr + 0.587 * gg + 0.114 * bb;
    const satBoost = 1.08;
    lit[i * 3] = clampChannel(lum + (rr - lum) * satBoost);
    lit[i * 3 + 1] = clampChannel(lum + (gg - lum) * satBoost);
    lit[i * 3 + 2] = clampChannel(lum + (bb - lum) * satBoost);
  }

  // 步骤 2：5×5 保边双边平滑（sigmaSpace=2.0, sigmaRange=24），抹平噪点同时保护五官边缘
  const smoothed = new Float32Array(total * 3);
  const spaceDenom = 2 * 2.0 * 2.0;
  const rangeDenom = 2 * 24 * 24;
  const spaceWeights: number[] = [];
  for (let dy = -2; dy <= 2; dy += 1) {
    for (let dx = -2; dx <= 2; dx += 1) {
      spaceWeights.push(Math.exp(-(dx * dx + dy * dy) / spaceDenom));
    }
  }

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = y * width + x;
      const cIdx = idx * 3;
      if (data[idx * 4 + 3] < 24) {
        smoothed[cIdx] = lit[cIdx];
        smoothed[cIdx + 1] = lit[cIdx + 1];
        smoothed[cIdx + 2] = lit[cIdx + 2];
        continue;
      }
      const cr = lit[cIdx];
      const cg = lit[cIdx + 1];
      const cb = lit[cIdx + 2];
      let wSum = 0;
      let rSum = 0;
      let gSum = 0;
      let bSum = 0;
      let k = 0;
      for (let dy = -2; dy <= 2; dy += 1) {
        const ny = y + dy;
        if (ny < 0 || ny >= height) {
          k += 5;
          continue;
        }
        for (let dx = -2; dx <= 2; dx += 1) {
          const sw = spaceWeights[k++];
          const nx = x + dx;
          if (nx < 0 || nx >= width) continue;
          const nIdx = (ny * width + nx) * 3;
          const dr = lit[nIdx] - cr;
          const dg = lit[nIdx + 1] - cg;
          const db = lit[nIdx + 2] - cb;
          const dist2 = dr * dr + dg * dg + db * db;
          const w = sw * Math.exp(-dist2 / rangeDenom);
          wSum += w;
          rSum += lit[nIdx] * w;
          gSum += lit[nIdx + 1] * w;
          bSum += lit[nIdx + 2] * w;
        }
      }
      smoothed[cIdx] = rSum / wSum;
      smoothed[cIdx + 1] = gSum / wSum;
      smoothed[cIdx + 2] = bSum / wSum;
    }
  }

  // 步骤 3：轻量边缘微锐化（0.22）
  const sharpAmount = 0.22;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = y * width + x;
      const p = idx * 4;
      if (data[p + 3] < 24) continue;
      const cIdx = idx * 3;
      const up = Math.max(0, y - 1) * width + x;
      const down = Math.min(height - 1, y + 1) * width + x;
      const left = y * width + Math.max(0, x - 1);
      const right = y * width + Math.min(width - 1, x + 1);
      for (let c = 0; c < 3; c += 1) {
        const blur =
          (smoothed[up * 3 + c] +
            smoothed[down * 3 + c] +
            smoothed[left * 3 + c] +
            smoothed[right * 3 + c]) *
          0.25;
        const val = smoothed[cIdx + c] + sharpAmount * (smoothed[cIdx + c] - blur);
        data[p + c] = clampChannel(val);
      }
    }
  }
}

function labHueDeg(lab: [number, number, number]): number {
  return (Math.atan2(lab[2], lab[1]) * 180) / Math.PI;
}

function hueAngleDiff(h1: number, h2: number): number {
  const diff = Math.abs(h1 - h2) % 360;
  return diff > 180 ? 360 - diff : diff;
}

/**
 * 受控蛇形 Floyd-Steinberg 误差扩散抖动（含相邻肤色跨色相跳变惩罚）：
 * 1. 收紧扩散强度至 0.22、误差钳位 [-18, 18]；
 * 2. 对平滑肤色相邻像素施加跨色相跳变惩罚（Δh > 20° 时额外加罚 (Δh - 20°) * 0.30），
 *    锁定脸部亮面到暗面在连贯的肤色色阶内，消除粉/黄/橘/灰交错迷彩斑。
 */
function applyControlledFloydSteinberg(
  sampledCells: SampledCell[],
  width: number,
  height: number,
  candidates: PaletteColor[],
  strength = 0.22,
): Array<string | null> {
  const count = width * height;
  const active = new Uint8Array(count);
  const workR = new Float32Array(count);
  const workG = new Float32Array(count);
  const workB = new Float32Array(count);
  const baseLabs: Array<[number, number, number] | null> = new Array(count).fill(null);

  for (let i = 0; i < count; i += 1) {
    const cell = sampledCells[i];
    if (!cell || cell.backgroundShare >= 0.45 || !cell.average) continue;
    active[i] = 1;
    workR[i] = cell.average[0];
    workG[i] = cell.average[1];
    workB[i] = cell.average[2];
    baseLabs[i] = rgbToLab(cell.average);
  }

  const out: Array<string | null> = new Array(count).fill(null);
  const chosenMap: Array<PaletteColor | null> = new Array(count).fill(null);
  const rgbCache = new Map<number, PaletteColor>();
  const clampErr = (v: number): number => Math.max(-18, Math.min(18, v));

  const isSkinLikeLab = (lab: [number, number, number]): boolean =>
    lab[0] >= 32 && lab[0] <= 93 && lab[1] >= 2 && lab[2] >= 3 && Math.hypot(lab[1], lab[2]) >= 6;

  for (let y = 0; y < height; y += 1) {
    const leftToRight = y % 2 === 0;
    const xStart = leftToRight ? 0 : width - 1;
    const xEnd = leftToRight ? width : -1;
    const step = leftToRight ? 1 : -1;

    for (let x = xStart; x !== xEnd; x += step) {
      const idx = y * width + x;
      if (!active[idx]) continue;

      const r = clampChannel(workR[idx]);
      const g = clampChannel(workG[idx]);
      const b = clampChannel(workB[idx]);
      const targetLab = rgbToLab([r, g, b]);

      // 收集相邻已选的平滑肤色豆色相作为连续性锚点
      let refHue: number | null = null;
      const curBaseLab = baseLabs[idx];
      if (curBaseLab && isSkinLikeLab(curBaseLab)) {
        const refCandidates: number[] = [];
        const prevX = x - step;
        if (prevX >= 0 && prevX < width) refCandidates.push(y * width + prevX);
        if (y > 0) refCandidates.push((y - 1) * width + x);
        for (const rIdx of refCandidates) {
          const rCol = chosenMap[rIdx];
          const rBase = baseLabs[rIdx];
          if (rCol && rBase && isSkinLikeLab(rBase) && Math.abs(rBase[0] - curBaseLab[0]) < 14) {
            refHue = labHueDeg(rCol.lab);
            break;
          }
        }
      }

      let chosen: PaletteColor;
      if (refHue !== null) {
        let best = candidates[0];
        let bestScore = Number.POSITIVE_INFINITY;
        for (let i = 0; i < candidates.length; i += 1) {
          const cand = candidates[i];
          let score = deltaE2000(targetLab, cand.lab);
          const dh = hueAngleDiff(refHue, labHueDeg(cand.lab));
          if (dh > 20) {
            score += (dh - 20) * 0.3;
          }
          if (score < bestScore) {
            bestScore = score;
            best = cand;
          }
        }
        chosen = best;
      } else {
        const key = (r << 16) | (g << 8) | b;
        let cached = rgbCache.get(key);
        if (!cached) {
          cached = nearestPaletteColor([r, g, b], candidates);
          rgbCache.set(key, cached);
        }
        chosen = cached;
      }

      out[idx] = chosen.id;
      chosenMap[idx] = chosen;

      const er = clampErr((workR[idx] - chosen.rgb[0]) * strength);
      const eg = clampErr((workG[idx] - chosen.rgb[1]) * strength);
      const eb = clampErr((workB[idx] - chosen.rgb[2]) * strength);

      const pushError = (nx: number, ny: number, weight: number) => {
        if (nx < 0 || ny < 0 || nx >= width || ny >= height) return;
        const nIdx = ny * width + nx;
        if (!active[nIdx]) return;
        workR[nIdx] += er * weight;
        workG[nIdx] += eg * weight;
        workB[nIdx] += eb * weight;
      };

      pushError(x + step, y, 7 / 16);
      pushError(x - step, y + 1, 3 / 16);
      pushError(x, y + 1, 5 / 16);
      pushError(x + step, y + 1, 1 / 16);
    }
  }

  return out;
}
