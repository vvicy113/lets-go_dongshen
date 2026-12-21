import { useCallback, useEffect, useState } from 'react';

export type DisplayScaleMode = 'auto' | 'standard' | 'large' | 'xlarge';

const STORAGE_KEY = 'alphareview_display_scale_v1';

export const DISPLAY_SCALE_OPTIONS: Array<{
  mode: DisplayScaleMode;
  label: string;
  shortLabel: string;
  desc: string;
}> = [
  { mode: 'auto', label: '智能适配 (推荐)', shortLabel: '自动', desc: '27寸/2K/4K大屏自动放大，笔记本保持紧凑' },
  { mode: 'standard', label: '标准紧凑 (100%)', shortLabel: '100%', desc: '适合 13~16寸 笔记本屏幕 (16px)' },
  { mode: 'large', label: '27寸大屏 (118%)', shortLabel: '27寸', desc: '推荐 27寸 2K/4K 显示器清晰模式 (19px)' },
  { mode: 'xlarge', label: '超大高清 (132%)', shortLabel: '大字', desc: '高可读性超大字号，护眼无压力 (21px)' },
];

export function computeRootFontSizePx(mode: DisplayScaleMode, viewportWidth: number): number {
  if (mode === 'standard') return 16;
  if (mode === 'large') return 19;
  if (mode === 'xlarge') return 21;
  // Smart auto scaling by active viewport width
  if (viewportWidth >= 2250) return 20;
  if (viewportWidth >= 1820) return 18.5;
  if (viewportWidth >= 1640) return 17;
  return 16;
}

export function useDisplayScale() {
  const [mode, setModeState] = useState<DisplayScaleMode>(() => {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY) as DisplayScaleMode | null;
      if (saved && ['auto', 'standard', 'large', 'xlarge'].includes(saved)) {
        return saved;
      }
    } catch {}
    return 'auto';
  });

  const [rootPx, setRootPx] = useState<number>(() =>
    typeof window !== 'undefined' ? computeRootFontSizePx(mode, window.innerWidth) : 16,
  );

  const applyScale = useCallback((nextMode: DisplayScaleMode, vw: number) => {
    const px = computeRootFontSizePx(nextMode, vw);
    document.documentElement.style.fontSize = `${px}px`;
    document.documentElement.dataset.displayScale = nextMode;
    setRootPx(px);
    // Notify ECharts / LightweightCharts canvases cleanly after font-size & layout settle
    requestAnimationFrame(() => {
      window.dispatchEvent(new Event('resize'));
    });
  }, []);

  useEffect(() => {
    applyScale(mode, window.innerWidth);
    const onResize = () => {
      applyScale(mode, window.innerWidth);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [mode, applyScale]);

  const setMode = useCallback((next: DisplayScaleMode) => {
    setModeState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {}
  }, []);

  return {
    mode,
    setMode,
    rootPx,
    scalePct: Math.round((rootPx / 16) * 100),
  };
}

export function useViewportMetrics() {
  const [size, setSize] = useState(() => ({
    width: typeof window !== 'undefined' ? window.innerWidth : 1440,
    height: typeof window !== 'undefined' ? window.innerHeight : 900,
  }));

  useEffect(() => {
    const onResize = () => {
      setSize({ width: window.innerWidth, height: window.innerHeight });
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // Dynamically stretch chart height on tall 27" screens (e.g. 1440px tall -> ~760px chart!)
  const workbenchChartHeight = Math.max(480, Math.min(820, Math.round(size.height - 230)));
  const drawerChartHeight = Math.max(410, Math.min(620, Math.round(size.height * 0.46)));
  const compareTileHeight = Math.max(220, Math.min(340, Math.round((size.height - 260) / 3)));

  return {
    ...size,
    workbenchChartHeight,
    drawerChartHeight,
    compareTileHeight,
  };
}
