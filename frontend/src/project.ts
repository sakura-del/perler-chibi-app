import { paletteVersion } from './palette';
import type { BeadLayer, BeadProject, BrandId } from './types';

export const autosaveKey = 'perler-beads-generator:draft';

export function createProject(
  width = 104,
  height = 104,
  name = 'Q版拼豆图纸',
  activeBrand: BrandId = 'MARD',
): BeadProject {
  const now = new Date().toISOString();
  const cells = emptyCells(width, height);
  return {
    version: '1.0.0',
    name,
    width,
    height,
    activeBrand,
    paletteVersion,
    cells,
    layers: [
      {
        id: 'base',
        name: 'Pattern',
        customName: false,
        visible: true,
        locked: false,
        includeInUsage: true,
        opacity: 1,
        cells,
      },
    ],
    activeLayerId: 'base',
    settings: {
      showGrid: true,
      showCoordinates: true,
      showPegboardBoundaries: true,
      showLayerOverlap: false,
      showActiveLayerOnly: false,
      showColorCodes: true,
      beadDisplayMode: 'bead',
      beadsPerPack: 500,
      rightClickAction: 'pan',
    },
    boardSettings: {
      boardWidth: 52,
      boardHeight: 52,
      showBoardIds: true,
    },
    createdAt: now,
    updatedAt: now,
  };
}

export function withCells(
  project: BeadProject,
  cells: Array<string | null>,
  width = project.width,
  height = project.height,
): BeadProject {
  const normalizedCells = normalizeCells(cells, width, height);
  const layers = normalizeLayers(project, width, height).map((layer) =>
    layer.id === project.activeLayerId && !layer.locked ? { ...layer, cells: normalizedCells } : layer,
  );
  return {
    ...project,
    width,
    height,
    cells: composeVisibleCells(layers, width, height),
    layers,
    updatedAt: new Date().toISOString(),
  };
}

export function composeVisibleCells(layers: BeadLayer[], width: number, height: number): Array<string | null> {
  const result = emptyCells(width, height);
  for (const layer of layers) {
    if (!layer.visible) continue;
    const cells = normalizeCells(layer.cells, width, height);
    cells.forEach((cell, index) => {
      if (cell) result[index] = cell;
    });
  }
  return result;
}

function normalizeLayers(project: BeadProject, width: number, height: number): BeadLayer[] {
  const legacyCells = normalizeCells(project.cells, width, height);
  const sourceLayers = project.layers?.length ? project.layers : createProject(width, height).layers;
  return sourceLayers.map((layer, index) => ({
    ...layer,
    customName: Boolean(layer.customName),
    cells: normalizeCells(layer.cells ?? (index === 0 ? legacyCells : []), width, height),
  }));
}

function normalizeCells(cells: Array<string | null> | undefined, width: number, height: number): Array<string | null> {
  const length = width * height;
  return Array.from({ length }, (_, index) => cells?.[index] ?? null);
}

function emptyCells(width: number, height: number): Array<string | null> {
  return Array.from({ length: width * height }, () => null);
}
