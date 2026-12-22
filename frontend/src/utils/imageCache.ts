const DB_NAME = 'PerlerChibiCacheDB';
const STORE_NAME = 'images';
const AI_CACHE_KEY = 'latest_ai_chibi_data_url';

function openCacheDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(STORE_NAME)) {
        req.result.createObjectStore(STORE_NAME);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

/**
 * 将 AI 返回的 Q 版底图持久化至 IndexedDB（避免 5MB localStorage 配额溢出）
 */
export async function saveAiImageCache(dataUrl: string): Promise<void> {
  try {
    const db = await openCacheDB();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      tx.objectStore(STORE_NAME).put(dataUrl, AI_CACHE_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch {
    // 隐私模式禁用 IndexedDB 时静默降级为内存态
  }
}

/**
 * 从 IndexedDB 读取最近一次保存的 AI Q 版底图
 */
export async function loadAiImageCache(): Promise<string | null> {
  try {
    const db = await openCacheDB();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly');
      const req = tx.objectStore(STORE_NAME).get(AI_CACHE_KEY);
      req.onsuccess = () => resolve((req.result as string) || null);
      req.onerror = () => reject(req.error);
    });
  } catch {
    return null;
  }
}

function loadBitmapFallback(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('无法解码上传的图片'));
    };
    img.src = url;
  });
}

/**
 * 上传前在浏览器端将手机原图长边压缩至 1024px JPEG，大幅缩短移动网络上传耗时
 */
export async function compressImageForUpload(file: File, maxSide = 1024): Promise<Blob> {
  let source: ImageBitmap | HTMLImageElement;
  let srcW = 0;
  let srcH = 0;

  if (typeof createImageBitmap === 'function') {
    try {
      const bitmap = await createImageBitmap(file);
      source = bitmap;
      srcW = bitmap.width;
      srcH = bitmap.height;
    } catch {
      const img = await loadBitmapFallback(file);
      source = img;
      srcW = img.naturalWidth;
      srcH = img.naturalHeight;
    }
  } else {
    const img = await loadBitmapFallback(file);
    source = img;
    srcW = img.naturalWidth;
    srcH = img.naturalHeight;
  }

  const scale = Math.min(1, maxSide / Math.max(srcW, srcH));
  const w = Math.max(1, Math.round(srcW * scale));
  const h = Math.max(1, Math.round(srcH * scale));

  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    if ('close' in source && typeof source.close === 'function') source.close();
    throw new Error('Canvas 上下文初始化失败');
  }

  ctx.fillStyle = '#FFFFFF';
  ctx.fillRect(0, 0, w, h);
  ctx.drawImage(source, 0, 0, w, h);
  if ('close' in source && typeof source.close === 'function') {
    source.close();
  }

  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error('图片压缩失败'))),
      'image/jpeg',
      0.88,
    );
  });
}
