export type BrandId =
  | 'MARD'
  | 'COCO'
  | 'MANMAN'
  | 'PANPAN'
  | 'MIXIAOWO'
  | 'ARTKAL'
  | 'HAMA';

export type DisplayMode = 'pixel' | 'bead' | 'print';
export type RightClickAction = 'pan' | 'erase';

export type PaletteColor = {
  id: string;
  primaryBrand: BrandId;
  primaryCode: string;
  hex: string;
  rgb: [number, number, number];
  lab: [number, number, number];
  codes: Partial<Record<BrandId, string>>;
  group: string;
  name: string;
};

export type ProjectSettings = {
  showGrid: boolean;
  showCoordinates: boolean;
  showPegboardBoundaries: boolean;
  showLayerOverlap: boolean;
  showActiveLayerOnly: boolean;
  showColorCodes: boolean;
  beadDisplayMode: DisplayMode;
  beadsPerPack: number;
  rightClickAction: RightClickAction;
};

export type BeadLayer = {
  id: string;
  name: string;
  customName?: boolean;
  visible: boolean;
  locked: boolean;
  includeInUsage: boolean;
  opacity: number;
  cells: Array<string | null>;
};

export type BoardSettings = {
  boardWidth: number;
  boardHeight: number;
  showBoardIds: boolean;
};

export type BeadProject = {
  version: string;
  name: string;
  width: number;
  height: number;
  activeBrand: BrandId;
  paletteVersion: string;
  cells: Array<string | null>;
  layers: BeadLayer[];
  activeLayerId: string;
  settings: ProjectSettings;
  boardSettings: BoardSettings;
  createdAt: string;
  updatedAt: string;
};

export type UsageRow = {
  color: PaletteColor;
  count: number;
  packs: number;
};

export type BackgroundMode = 'keep' | 'remove-white';
export type GenerationStyle = 'cartoon' | 'realistic';
export type SceneMode = 'realistic' | 'anime' | 'korean' | 'chibi';

export type ConvertOptions = {
  width: number;
  maxColors: number;
  palette?: PaletteColor[];
  backgroundMode: BackgroundMode;
  backgroundColor: [number, number, number];
  tolerance: number;
  removeBackgroundDeltaE?: number;
  minIslandSize?: number;
  speckleReduction: number;
  generationStyle: GenerationStyle;
  /** 1:1 真人写实冷白皮柔光提亮与保边微锐化预处理 */
  portraitEnhance?: boolean;
  /** 受控误差扩散抖动（消除人脸明暗交界色斑） */
  enableDithering?: boolean;
  /** 抖动误差传递系数，默认 0.28 */
  ditherStrength?: number;
  /** 当前业务场景模式（用于韩系漫改专属保线与防吞色规则） */
  sceneMode?: SceneMode;
  /** 启用保线采样：全格高召回检测明度谷值深色线条，再配合 8-连通 L 型细化 */
  preserveDarkLines?: boolean;
  /** 相似色合并的严格 ΔE2000 上限（韩系漫改传 4.2） */
  mergeDeltaEThreshold?: number;
  /** 自动胸像裁切：基于肤色/主体聚类裁掉多余下部衣物与留白，集中分辨率给五官 */
  autoBustCrop?: boolean;
  /** 分体组件连接策略：默认仅微贴合距离<=2的邻近块，绝不绘制跨空域白柱 */
  bridgeMode?: 'none' | 'adjacent_only' | 'white_bridge';
  /** 是否自动裁除底部与主角色分离的扁平细碎文字条（表情包小板推荐） */
  stripBottomCaption?: boolean;
  /** 是否紧贴前景包围盒裁切并回收四周空白边缘以放大有效拼豆分辨率 */
  tightCropToSubject?: boolean;
};

export type ConvertResult = {
  width: number;
  height: number;
  cells: Array<string | null>;
  colorsUsed: number;
  totalBeads: number;
};
