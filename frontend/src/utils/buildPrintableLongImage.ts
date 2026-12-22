export interface BeadStatItem {
  code: string;  // 色号，如 "H07" 或 "14"
  hex: string;   // 颜色HEX，如 "#1A1A1A"
  count: number; // 颗数，如 240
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
 * 将顶部图纸信息（可选右侧拟真成品缩略对照图）、高清拼豆网格与底部按用量降序的采购清单合成为竖版白底 PNG DataURL
 * 按目标画布宽度 scale = targetWidth / 1200 动态等比放大标题、色块与备料文字，避免高分辨率网格下底部清单过小
 */
export function buildPrintableLongImage(
  patternCanvas: HTMLCanvasElement,
  stats: BeadStatItem[],
  meta: { brand: string; gridSizeLabel: string },
  realisticPreviewCanvas?: HTMLCanvasElement | null,
): string {
  const sortedStats = [...stats]
    .filter((s) => s.count > 0)
    .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code));

  const roughScale = Math.max(1, patternCanvas.width / 1200);
  const roughPadding = Math.round(40 * roughScale);
  const targetWidth = Math.max(1200, patternCanvas.width + roughPadding * 2);

  // 根据最终长图宽度等比缩放全部排版尺寸（例如 2212px 下 scale ≈ 1.84）
  const scale = targetWidth / 1200;
  const padding = Math.round(40 * scale);
  const hasPreview = Boolean(
    realisticPreviewCanvas && realisticPreviewCanvas.width > 0 && realisticPreviewCanvas.height > 0,
  );
  const headerHeight = Math.round((hasPreview ? 152 : 112) * scale);

  const cols = 3;
  const colGap = Math.round(20 * scale);
  const rowGap = Math.round(14 * scale);
  const cardHeight = Math.round(54 * scale);
  const statRows = Math.max(1, Math.ceil(sortedStats.length / cols));
  const listTitleOffset = Math.round(62 * scale);
  const listItemsOffset = Math.round(88 * scale);
  const footerHeight =
    listItemsOffset + statRows * cardHeight + Math.max(0, statRows - 1) * rowGap + padding;

  const contentWidth = targetWidth - padding * 2;
  const patternScale = contentWidth / patternCanvas.width;
  const scaledPatternHeight = Math.round(patternCanvas.height * patternScale);
  const rawTotalHeight = headerHeight + scaledPatternHeight + footerHeight;

  // 最大边安全上限（4096px），确保 208×208 超大图纸在移动端 WebView 下不爆内存
  const maxAllowedSide = 4096;
  const outScale = Math.min(1, maxAllowedSide / targetWidth, maxAllowedSide / rawTotalHeight);

  const outCanvas = document.createElement('canvas');
  outCanvas.width = Math.max(1, Math.round(targetWidth * outScale));
  outCanvas.height = Math.max(1, Math.round(rawTotalHeight * outScale));

  const ctx = outCanvas.getContext('2d');
  if (!ctx) throw new Error('长图合成 Canvas 不可用');

  ctx.save();
  ctx.scale(outScale, outScale);
  ctx.fillStyle = '#FFFFFF';
  ctx.fillRect(0, 0, targetWidth, rawTotalHeight);

  const fontStack = '"PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif';
  const numFontStack = '"DIN Alternate", "SF Pro Text", "Segoe UI", monospace';

  // 1. 顶部标题与汇总统计 + 右侧拟真成品参考缩略图 + 暖杏分割线
  const totalBeads = sortedStats.reduce((acc, cur) => acc + cur.count, 0);
  const titleFontSize = Math.round(34 * scale);
  const summaryFontSize = Math.round(24 * scale);

  if (hasPreview && realisticPreviewCanvas) {
    const thumbBoxSize = Math.round(114 * scale);
    const thumbX = targetWidth - padding - thumbBoxSize;
    const thumbY = Math.round(16 * scale);

    ctx.fillStyle = '#231F1D';
    ctx.font = `bold ${titleFontSize}px ${fontStack}`;
    ctx.fillText(`拼豆施工图纸 · ${meta.brand}色卡 (${meta.gridSizeLabel})`, padding, Math.round(60 * scale));

    ctx.fillStyle = '#6E655E';
    ctx.font = `bold ${summaryFontSize}px ${fontStack}`;
    ctx.fillText(
      `共 ${sortedStats.length} 色 / 合计 ${totalBeads} 颗  ·  基础施工指南`,
      padding,
      Math.round(104 * scale),
    );

    // 成品参考缩略图底框
    ctx.fillStyle = '#FAF7F2';
    drawRoundedRect(ctx, thumbX, thumbY, thumbBoxSize, thumbBoxSize, Math.round(12 * scale));
    ctx.fill();
    ctx.strokeStyle = '#DFD5C7';
    ctx.lineWidth = Math.max(1.5, Math.round(1.8 * scale));
    ctx.stroke();

    const innerPad = Math.round(6 * scale);
    const maxDraw = thumbBoxSize - innerPad * 2;
    const pRatio = Math.min(
      maxDraw / realisticPreviewCanvas.width,
      maxDraw / realisticPreviewCanvas.height,
    );
    const drawW = Math.round(realisticPreviewCanvas.width * pRatio);
    const drawH = Math.round(realisticPreviewCanvas.height * pRatio);
    const drawX = thumbX + (thumbBoxSize - drawW) / 2;
    const drawY = thumbY + (thumbBoxSize - drawH) / 2;
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(realisticPreviewCanvas, drawX, drawY, drawW, drawH);

    // 缩略图左侧小标签
    ctx.fillStyle = '#8B7E72';
    ctx.font = `bold ${Math.round(17 * scale)}px ${fontStack}`;
    ctx.textAlign = 'right';
    ctx.fillText('拟真成品参考 →', thumbX - Math.round(14 * scale), Math.round(104 * scale));
    ctx.textAlign = 'left';
  } else {
    const titleY = Math.round(62 * scale);
    ctx.fillStyle = '#231F1D';
    ctx.font = `bold ${titleFontSize}px ${fontStack}`;
    ctx.fillText(`拼豆施工图纸 · ${meta.brand}色卡 (${meta.gridSizeLabel})`, padding, titleY);

    ctx.fillStyle = '#6E655E';
    ctx.font = `bold ${summaryFontSize}px ${fontStack}`;
    ctx.textAlign = 'right';
    ctx.fillText(`共 ${sortedStats.length} 色 / 合计 ${totalBeads} 颗`, targetWidth - padding, titleY);
    ctx.textAlign = 'left';
  }

  ctx.strokeStyle = '#E6DDD0';
  ctx.lineWidth = Math.max(2, Math.round(2.5 * scale));
  ctx.beginPath();
  ctx.moveTo(padding, headerHeight - Math.round(16 * scale));
  ctx.lineTo(targetWidth - padding, headerHeight - Math.round(16 * scale));
  ctx.stroke();

  // 2. 拼豆网格主体（关闭平滑插值，保持色号与像素格边缘锐利）
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(patternCanvas, padding, headerHeight, contentWidth, scaledPatternHeight);

  // 3. 底部豆子色号采购清单（3 列卡片式排布，等比放大色块与字号）
  const listSectionTop = headerHeight + scaledPatternHeight;
  const listTitleSize = Math.round(28 * scale);
  ctx.fillStyle = '#231F1D';
  ctx.font = `bold ${listTitleSize}px ${fontStack}`;
  ctx.fillText('豆子色号备料清单（按用量从高到低）：', padding, listSectionTop + listTitleOffset);

  const colWidth = (contentWidth - colGap * (cols - 1)) / cols;
  const swatchSize = Math.round(28 * scale);
  const codeFontSize = Math.round(23 * scale);
  const countFontSize = Math.round(21 * scale);
  const cardPadX = Math.round(14 * scale);

  sortedStats.forEach((item, idx) => {
    const r = Math.floor(idx / cols);
    const c = idx % cols;
    const x = padding + c * (colWidth + colGap);
    const y = listSectionTop + listItemsOffset + r * (cardHeight + rowGap);

    ctx.fillStyle = '#FAF7F2';
    drawRoundedRect(ctx, x, y, colWidth, cardHeight, Math.round(12 * scale));
    ctx.fill();
    ctx.strokeStyle = '#E6DDD0';
    ctx.lineWidth = Math.max(1.5, Math.round(1.5 * scale));
    ctx.stroke();

    const swatchX = x + cardPadX;
    const swatchY = y + (cardHeight - swatchSize) / 2;
    ctx.fillStyle = item.hex;
    drawRoundedRect(ctx, swatchX, swatchY, swatchSize, swatchSize, Math.round(7 * scale));
    ctx.fill();
    ctx.strokeStyle = '#CFC5B8';
    ctx.lineWidth = Math.max(1.5, Math.round(1.5 * scale));
    ctx.stroke();

    const textMidY = y + cardHeight / 2;
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#231F1D';
    ctx.font = `bold ${codeFontSize}px ${numFontStack}`;
    ctx.fillText(item.code, swatchX + swatchSize + Math.round(12 * scale), textMidY);

    ctx.fillStyle = '#574C43';
    ctx.font = `bold ${countFontSize}px ${fontStack}`;
    ctx.textAlign = 'right';
    ctx.fillText(`× ${item.count} 颗`, x + colWidth - cardPadX, textMidY);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'alphabetic';
  });

  ctx.restore();
  return outCanvas.toDataURL('image/png');
}
