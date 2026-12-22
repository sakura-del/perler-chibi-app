import domesticPalettesData from './data/domesticPalettes.json';
import type { BrandId, PaletteColor } from './types';

// 上游 Perler_Beads_Generator 内置完整 MARD 色卡（221 常规实色 + 70 特殊补充色 = 291 色）
const rawColorsCsv = `
A1,#FAF4C8
A2,#FFFFD5
A3,#FEFF8B
A4,#FBED56
A5,#F4D738
A6,#FEAC4C
A7,#FE8B4C
A8,#FFDA45
A9,#FF995B
A10,#F77C31
A11,#FFDD99
A12,#FE9F72
A13,#FFC365
A14,#FD543D
A15,#FFF365
A16,#FFFF9F
A17,#FFE36E
A18,#FEBE7D
A19,#FD7C72
A20,#FFD568
A21,#FFE395
A22,#F4F57D
A23,#E6C9B7
A24,#F7F8A2
A25,#FFD67D
A26,#FFC830
B1,#E6EE31
B2,#63F347
B3,#9EF780
B4,#5DE035
B5,#35E352
B6,#65E2A6
B7,#3DAF80
B8,#1C9C4F
B9,#27523A
B10,#95D3C2
B11,#5D722A
B12,#166F41
B13,#CAEB7B
B14,#ADE946
B15,#2E5132
B16,#C5ED9C
B17,#9BB13A
B18,#E6EE49
B19,#24B88C
B20,#C2F0CC
B21,#156A6B
B22,#0B3C43
B23,#303A21
B24,#EEFCA5
B25,#4E846D
B26,#8D7A35
B27,#CCE1AF
B28,#9EE5B9
B29,#C5E254
B30,#E2FCB1
B31,#B0E792
B32,#9CAB5A
C1,#E8FFE7
C2,#A9F9FC
C3,#A0E2FB
C4,#41CCFF
C5,#01ACEB
C6,#50AAF0
C7,#3677D2
C8,#0F54C0
C9,#324BCA
C10,#3EBCE2
C11,#28DDDE
C12,#1C334D
C13,#CDE8FF
C14,#D5FDFF
C15,#22C4C6
C16,#1557A8
C17,#04D1F6
C18,#1D3344
C19,#1887A2
C20,#176DAF
C21,#BEDDFF
C22,#67B4BE
C23,#C8E2FF
C24,#7CC4FF
C25,#A9E5E5
C26,#3CAED8
C27,#D3DFFA
C28,#BBCFED
C29,#34488E
D1,#AEB4F2
D2,#858EDD
D3,#2F54AF
D4,#182A84
D5,#B843C5
D6,#AC7BDE
D7,#8854B3
D8,#E2D3FF
D9,#D5B9F8
D10,#361851
D11,#B9BAE1
D12,#DE9AD4
D13,#B90095
D14,#8B279B
D15,#2F1F90
D16,#E3E1EE
D17,#C4D4F6
D18,#A45EC7
D19,#D8C3D7
D20,#9C32B2
D21,#9A009B
D22,#333A95
D23,#EBDAFC
D24,#7786E5
D25,#494FC7
D26,#DFC2F8
E1,#FDD3CC
E2,#FEC0DF
E3,#FFB7E7
E4,#E8649E
E5,#F551A2
E6,#F13D74
E7,#C63478
E8,#FFDBE9
E9,#E970CC
E10,#D33793
E11,#FCDDD2
E12,#F78FC3
E13,#B5006D
E14,#FFD1BA
E15,#F8C7C9
E16,#FFF3EB
E17,#FFE2EA
E18,#FFC7DB
E19,#FEBAD5
E20,#D8C7D1
E21,#BD9DA1
E22,#B785A1
E23,#937A8D
E24,#E1BCE8
F1,#FD957B
F2,#FC3D46
F3,#F74941
F4,#FC283C
F5,#E7002F
F6,#943630
F7,#971937
F8,#BC0028
F9,#E2677A
F10,#8A4526
F11,#5A2121
F12,#FD4E6A
F13,#F35744
F14,#FFA9AD
F15,#D30022
F16,#FEC2A6
F17,#E69C79
F18,#D37C46
F19,#C1444A
F20,#CD9391
F21,#F7B4C6
F22,#FDC0D0
F23,#F67E66
F24,#E698AA
F25,#E54B4F
G1,#FFE2CE
G2,#FFC4AA
G3,#F4C3A5
G4,#E1B383
G5,#EDB045
G6,#E99C17
G7,#9D5B3E
G8,#753832
G9,#E6B483
G10,#D98C39
G11,#E0C593
G12,#FFC890
G13,#B7714A
G14,#8D614C
G15,#FCF9E0
G16,#F2D9BA
G17,#78524B
G18,#FFE4CC
G19,#E07935
G20,#A94023
G21,#B88558
H1,#FDFBFF
H2,#FEFFFF
H3,#B6B1BA
H4,#89858C
H5,#48464E
H6,#2F2B2F
H7,#000000
H8,#E7D6DB
H9,#EDEDED
H10,#EEE9EA
H11,#CECDD5
H12,#FFF5ED
H13,#F5ECD2
H14,#CFD7D3
H15,#98A6A8
H16,#1D1414
H17,#F1EDED
H18,#FFFDF0
H19,#F6EFE2
H20,#949FA3
H21,#FFFBE1
H22,#CACAD4
H23,#9A9D94
M1,#BCC6B8
M2,#8AA386
M3,#697D80
M4,#E3D2BC
M5,#D0CCAA
M6,#B0A782
M7,#B4A497
M8,#B38281
M9,#A58767
M10,#C5B2BC
M11,#9F7594
M12,#644749
M13,#D19066
M14,#C77362
M15,#757D78
`;

// 珠光/夜光/果冻透明/全透明/荧光/特殊补充色系（新手套装通常不含）
const rawExtendedColorsCsv = `
P1,#FCF7F8
P2,#B0A9AC
P3,#AFDCAB
P4,#FEA49F
P5,#EE8C3E
P6,#5FD0A7
P7,#EB9270
P8,#F0D958
P9,#D9D9D9
P10,#D9C7EA
P11,#F3ECC9
P12,#E6EEF2
P13,#AACBEF
P14,#337680
P15,#668575
P16,#FEBF45
P17,#FEA324
P18,#FEB89F
P19,#FFFEEC
P20,#FEBECF
P21,#ECBEBF
P22,#E4A89F
P23,#A56268
Q1,#F2A5E8
Q2,#E9EC91
Q3,#FFFF00
Q4,#FFEBFA
Q5,#76CEDE
R1,#D50D21
R2,#F92F83
R3,#FD8324
R4,#F8EC31
R5,#35C75B
R6,#238891
R7,#19779D
R8,#1A60C3
R9,#9A56B4
R10,#FFDB4C
R11,#FFEBFA
R12,#D8D5CE
R13,#55514C
R14,#9FE4DF
R15,#77CEE9
R16,#3ECFCA
R17,#4A867A
R18,#7FCD9D
R19,#CDE55D
R20,#E8C7B4
R21,#AD6F3C
R22,#6C372F
R23,#FEB872
R24,#F3C1C0
R25,#C9675E
R26,#D293BE
R27,#EA8CB1
R28,#9C87D6
T1,#FFFFFF
Y1,#FD6FB4
Y2,#FEB481
Y3,#D7FAA0
Y4,#8BDBFA
Y5,#E987EA
ZG1,#DAABB3
ZG2,#D6AA87
ZG3,#C1BD8D
ZG4,#96869F
ZG5,#8490A6
ZG6,#94BFE2
ZG7,#E2A9D2
ZG8,#AB91C0
`;

// 从 MIT 协议仓库 liberatrrot/BeadPalette 提取的国际品牌核心示例色卡（Artkal / Hama）
const internationalExtracts: Record<'ARTKAL' | 'HAMA', Array<{ code: string; name: string; hex: string }>> = {
  ARTKAL: [
    { code: 'A01', name: 'White', hex: '#FFFFFF' },
    { code: 'A02', name: 'Black', hex: '#1A1A1A' },
    { code: 'A03', name: 'Red', hex: '#E4002B' },
    { code: 'A04', name: 'Orange', hex: '#FF8A00' },
    { code: 'A05', name: 'Yellow', hex: '#FFD200' },
    { code: 'A06', name: 'Lime', hex: '#BFFF00' },
    { code: 'A07', name: 'Green', hex: '#00A551' },
    { code: 'A08', name: 'Teal', hex: '#008080' },
    { code: 'A09', name: 'Cyan', hex: '#00FFFF' },
    { code: 'A10', name: 'Blue', hex: '#0072B5' },
    { code: 'A11', name: 'Magenta', hex: '#FF00FF' },
    { code: 'A12', name: 'Pink', hex: '#FF6FB5' },
    { code: 'A13', name: 'Purple', hex: '#8E44AD' },
    { code: 'A14', name: 'Brown', hex: '#8B5A2B' },
    { code: 'A15', name: 'Grey', hex: '#9E9E9E' },
    { code: 'A16', name: 'Maroon', hex: '#800000' },
  ],
  HAMA: [
    { code: 'H01', name: 'White', hex: '#FFFFFF' },
    { code: 'H02', name: 'Black', hex: '#24201E' },
    { code: 'H03', name: 'Red', hex: '#E4002B' },
    { code: 'H04', name: 'Orange', hex: '#FF8A00' },
    { code: 'H05', name: 'Yellow', hex: '#FFD200' },
    { code: 'H06', name: 'Light Green', hex: '#8FC93A' },
    { code: 'H07', name: 'Green', hex: '#00A551' },
    { code: 'H08', name: 'Dark Green', hex: '#006400' },
    { code: 'H09', name: 'Sky Blue', hex: '#87CEEB' },
    { code: 'H10', name: 'Blue', hex: '#0072B5' },
    { code: 'H11', name: 'Navy', hex: '#000080' },
    { code: 'H12', name: 'Brown', hex: '#8B5A2B' },
    { code: 'H13', name: 'Pink', hex: '#FF6FB5' },
    { code: 'H14', name: 'Purple', hex: '#8E44AD' },
    { code: 'H15', name: 'Grey', hex: '#9E9E9E' },
    { code: 'H16', name: 'Cream', hex: '#FFF3D6' },
  ],
};

export const brandLabels: Record<BrandId, string> = {
  MARD: 'MARD',
  COCO: 'COCO',
  MANMAN: '漫漫',
  PANPAN: '盼盼',
  MIXIAOWO: '咪小窝',
  ARTKAL: 'Artkal',
  HAMA: 'Hama',
};

export function getBrandOptionLabel(brand: BrandId, includeSpecialBeads = false): string {
  if (brand === 'MARD') {
    return includeSpecialBeads
      ? 'MARD（全量 291 色 · 含特殊豆）'
      : 'MARD（基础实色 221 色 · 新手推荐）';
  }
  const map: Record<Exclude<BrandId, 'MARD'>, string> = {
    COCO: 'COCO（真实 291 色）',
    MANMAN: '漫漫（真实 278 色）',
    PANPAN: '盼盼（真实 289 色 · 纯数字）',
    MIXIAOWO: '咪小窝（真实 290 色 · 纯数字）',
    ARTKAL: 'Artkal（国际扩展）',
    HAMA: 'Hama（国际扩展）',
  };
  return map[brand];
}

export const paletteVersion = 'cielab-5brands-v3';

const SPECIAL_MARD_CODE_RE = /^(P|Q|R|T|Y|ZG)\d+/i;

/**
 * 判断 MARD 色号是否属于珠光/夜光/果冻透明/荧光/ZG 等特殊补充豆
 */
export function isMardSpecialCode(code: string): boolean {
  return SPECIAL_MARD_CODE_RE.test(code.trim());
}

/**
 * 将 sRGB [0-255] 转换为 CIELAB (D65 标准光源) [L*, a*, b*]
 */
export function rgbToLab(rgb: [number, number, number]): [number, number, number] {
  const linearize = (channel: number): number => {
    const v = channel / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };

  const r = linearize(rgb[0]);
  const g = linearize(rgb[1]);
  const b = linearize(rgb[2]);

  // sRGB -> XYZ (D65)
  const x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047;
  const y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000;
  const z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883;

  const f = (t: number): number => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  const fx = f(x);
  const fy = f(y);
  const fz = f(z);

  return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
}

/**
 * 标准 CIEDE2000 (ΔE00) 感知色差计算，有效消除浅色偏绿和肤色高光偏紫灰问题
 */
export function deltaE2000(
  lab1: [number, number, number],
  lab2: [number, number, number],
): number {
  const [L1, a1, b1] = lab1;
  const [L2, a2, b2] = lab2;
  const deg2rad = Math.PI / 180;
  const rad2deg = 180 / Math.PI;

  const C1 = Math.hypot(a1, b1);
  const C2 = Math.hypot(a2, b2);
  const Cbar = (C1 + C2) / 2;
  const Cbar7 = Cbar ** 7;
  const G = 0.5 * (1 - Math.sqrt(Cbar7 / (Cbar7 + 25 ** 7)));

  const a1Prime = (1 + G) * a1;
  const a2Prime = (1 + G) * a2;
  const C1Prime = Math.hypot(a1Prime, b1);
  const C2Prime = Math.hypot(a2Prime, b2);

  const hueAngle = (bVal: number, aPrimeVal: number): number => {
    if (bVal === 0 && aPrimeVal === 0) return 0;
    const angle = Math.atan2(bVal, aPrimeVal) * rad2deg;
    return angle >= 0 ? angle : angle + 360;
  };

  const h1Prime = hueAngle(b1, a1Prime);
  const h2Prime = hueAngle(b2, a2Prime);

  const dLPrime = L2 - L1;
  const dCPrime = C2Prime - C1Prime;

  let dhPrime = 0;
  if (C1Prime * C2Prime !== 0) {
    const diff = h2Prime - h1Prime;
    if (Math.abs(diff) <= 180) dhPrime = diff;
    else if (diff > 180) dhPrime = diff - 360;
    else dhPrime = diff + 360;
  }

  const dHPrime = 2 * Math.sqrt(C1Prime * C2Prime) * Math.sin((dhPrime / 2) * deg2rad);

  const LbarPrime = (L1 + L2) / 2;
  const CbarPrime = (C1Prime + C2Prime) / 2;

  let hbarPrime = h1Prime + h2Prime;
  if (C1Prime * C2Prime !== 0) {
    if (Math.abs(h1Prime - h2Prime) <= 180) hbarPrime = (h1Prime + h2Prime) / 2;
    else if (h1Prime + h2Prime < 360) hbarPrime = (h1Prime + h2Prime + 360) / 2;
    else hbarPrime = (h1Prime + h2Prime - 360) / 2;
  }

  const T =
    1 -
    0.17 * Math.cos((hbarPrime - 30) * deg2rad) +
    0.24 * Math.cos(2 * hbarPrime * deg2rad) +
    0.32 * Math.cos((3 * hbarPrime + 6) * deg2rad) -
    0.20 * Math.cos((4 * hbarPrime - 63) * deg2rad);

  const dTheta = 30 * Math.exp(-(((hbarPrime - 275) / 25) ** 2));
  const CbarPrime7 = CbarPrime ** 7;
  const RC = 2 * Math.sqrt(CbarPrime7 / (CbarPrime7 + 25 ** 7));

  const LbarMinus50Sq = (LbarPrime - 50) ** 2;
  const SL = 1 + (0.015 * LbarMinus50Sq) / Math.sqrt(20 + LbarMinus50Sq);
  const SC = 1 + 0.045 * CbarPrime;
  const SH = 1 + 0.015 * CbarPrime * T;
  const RT = -Math.sin(2 * dTheta * deg2rad) * RC;

  return Math.sqrt(
    (dLPrime / SL) ** 2 +
      (dCPrime / SC) ** 2 +
      (dHPrime / SH) ** 2 +
      RT * (dCPrime / SC) * (dHPrime / SH),
  );
}

function parseRawColors(csv: string): Array<{ code: string; hex: string }> {
  return csv
    .trim()
    .split('\n')
    .map((line) => {
      const [code, hex] = line.split(',');
      return { code: code.trim(), hex: hex.trim() };
    });
}

const rawColors = parseRawColors(rawColorsCsv);
const rawCompleteColors = [...rawColors, ...parseRawColors(rawExtendedColorsCsv)];

export function hexToRgb(hex: string): [number, number, number] {
  const normalized = hex.replace('#', '');
  const value = Number.parseInt(normalized, 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

function makeMardPalette(colors: Array<{ code: string; hex: string }>): PaletteColor[] {
  return colors.map(({ code, hex }) => {
    const rgb = hexToRgb(hex);
    const family = code.startsWith('ZG') ? 'ZG' : code[0];
    return {
      id: `mard-${code.toLowerCase()}`,
      primaryBrand: 'MARD',
      primaryCode: code,
      hex,
      rgb,
      lab: rgbToLab(rgb),
      group: family,
      name: `MARD ${code}`,
      codes: {
        MARD: code,
      },
    };
  });
}

// 默认基础实色 221 色（剔除 P/Q/R/T/Y/ZG 特殊补充色）与全量 291 色
export const basicPalette: PaletteColor[] = makeMardPalette(rawColors);
export const completePalette: PaletteColor[] = makeMardPalette(rawCompleteColors);
export const palette: PaletteColor[] = basicPalette;

type DomesticBrandKey = 'COCO' | 'MANMAN' | 'PANPAN' | 'MIXIAOWO';

function buildDomesticBrandPalette(brand: DomesticBrandKey): PaletteColor[] {
  const entries = (domesticPalettesData.brands[brand] ?? []) as Array<[string, string, string]>;
  const label = brandLabels[brand];
  return entries.map(([code, hex, group], idx) => {
    const rgb = hexToRgb(hex);
    return {
      id: `${brand.toLowerCase()}-${code.toLowerCase()}-${idx}`,
      primaryBrand: brand,
      primaryCode: code,
      hex,
      rgb,
      lab: rgbToLab(rgb),
      group: group || code[0] || 'X',
      name: `${label} ${code}`,
      codes: {
        [brand]: code,
      },
    };
  });
}

function buildInternationalBrandPalette(brand: 'ARTKAL' | 'HAMA'): PaletteColor[] {
  const extracts = internationalExtracts[brand];
  const baseColors: PaletteColor[] = extracts.map((entry) => {
    const rgb = hexToRgb(entry.hex);
    return {
      id: `${brand.toLowerCase()}-${entry.code.toLowerCase()}`,
      primaryBrand: brand,
      primaryCode: entry.code,
      hex: entry.hex,
      rgb,
      lab: rgbToLab(rgb),
      group: entry.code[0] ?? 'X',
      name: `${brandLabels[brand]} ${entry.name}`,
      codes: {
        [brand]: entry.code,
      },
    };
  });

  const supplemented: PaletteColor[] = [...baseColors];
  for (const mardItem of basicPalette) {
    const tooClose = baseColors.some((b) => deltaE2000(b.lab, mardItem.lab) < 5);
    if (tooClose) continue;
    const prefix = brand === 'ARTKAL' ? 'AK' : 'HM';
    const mapped = `${prefix}-${mardItem.primaryCode}`;
    supplemented.push({
      ...mardItem,
      id: `${brand.toLowerCase()}-${mardItem.primaryCode.toLowerCase()}`,
      primaryBrand: brand,
      primaryCode: mapped,
      name: `${brandLabels[brand]} ${mapped}`,
      codes: {
        [brand]: mapped,
        MARD: mardItem.primaryCode,
      },
    });
  }
  return supplemented;
}

const brandPalettes: Record<BrandId, PaletteColor[]> = {
  MARD: basicPalette,
  COCO: buildDomesticBrandPalette('COCO'),
  MANMAN: buildDomesticBrandPalette('MANMAN'),
  PANPAN: buildDomesticBrandPalette('PANPAN'),
  MIXIAOWO: buildDomesticBrandPalette('MIXIAOWO'),
  ARTKAL: buildInternationalBrandPalette('ARTKAL'),
  HAMA: buildInternationalBrandPalette('HAMA'),
};

// 全局 O(1) 颜色索引表，涵盖全量 291 MARD 与其余各大品牌色号
const colorIndex = new Map<string, PaletteColor>();
for (const item of completePalette) {
  colorIndex.set(item.id, item);
}
for (const list of Object.values(brandPalettes)) {
  for (const item of list) {
    colorIndex.set(item.id, item);
  }
}

export function getBrandPalette(
  brand: BrandId,
  options?: { includeSpecialBeads?: boolean },
): PaletteColor[] {
  if (brand === 'MARD') {
    return options?.includeSpecialBeads ? completePalette : basicPalette;
  }
  return brandPalettes[brand] ?? basicPalette;
}

export function getColor(id: string | null): PaletteColor | undefined {
  if (!id) return undefined;
  return colorIndex.get(id);
}

/**
 * 基于 CIELAB (ΔE2000) 感知色差寻找最接近的拼豆色号
 * 先通过超快 Lab 欧氏距离粗筛 Top-16 候选，再执行精确 CIEDE2000 排序，兼顾高精度与毫秒级响应
 */
export function nearestPaletteColor(
  rgb: [number, number, number],
  candidates: PaletteColor[] = palette,
): PaletteColor {
  const targetLab = rgbToLab(rgb);
  return nearestPaletteColorFromLab(targetLab, candidates);
}

export function nearestPaletteColorFromLab(
  targetLab: [number, number, number],
  candidates: PaletteColor[] = palette,
): PaletteColor {
  if (candidates.length <= 16) {
    let best = candidates[0];
    let bestDistance = Number.POSITIVE_INFINITY;
    for (let i = 0; i < candidates.length; i += 1) {
      const d = deltaE2000(targetLab, candidates[i].lab);
      if (d < bestDistance) {
        best = candidates[i];
        bestDistance = d;
      }
    }
    return best;
  }

  // 第一阶段：使用零三角函数的 Lab 欧氏平方距离快速找出最接近的 16 个候选色
  const topK = 16;
  const topIndices = new Int32Array(topK);
  const topSq = new Float64Array(topK);
  let filled = 0;
  let worstPos = 0;
  let worstVal = -1;

  for (let i = 0; i < candidates.length; i += 1) {
    const lab = candidates[i].lab;
    const dL = targetLab[0] - lab[0];
    const da = targetLab[1] - lab[1];
    const db = targetLab[2] - lab[2];
    const sq = dL * dL + da * da + db * db;

    if (filled < topK) {
      topIndices[filled] = i;
      topSq[filled] = sq;
      if (sq > worstVal) {
        worstVal = sq;
        worstPos = filled;
      }
      filled += 1;
    } else if (sq < worstVal) {
      topIndices[worstPos] = i;
      topSq[worstPos] = sq;
      worstVal = topSq[0];
      worstPos = 0;
      for (let k = 1; k < topK; k += 1) {
        if (topSq[k] > worstVal) {
          worstVal = topSq[k];
          worstPos = k;
        }
      }
    }
  }

  // 第二阶段：对 Top-16 候选计算精确 CIEDE2000
  let best = candidates[topIndices[0]];
  let bestDistance = Number.POSITIVE_INFINITY;
  for (let k = 0; k < filled; k += 1) {
    const candidate = candidates[topIndices[k]];
    const d = deltaE2000(targetLab, candidate.lab);
    if (d < bestDistance) {
      best = candidate;
      bestDistance = d;
    }
  }
  return best;
}

/**
 * 对外统一使用 CIELAB ΔE2000 感知色差（典型范围 0~100）
 */
export function colorDistance(
  a: [number, number, number],
  b: [number, number, number],
): number {
  return deltaE2000(rgbToLab(a), rgbToLab(b));
}

export function mappedCode(color: PaletteColor, brand: BrandId): string {
  return color.codes[brand] ?? color.primaryCode;
}
