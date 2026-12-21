import { useCallback, useEffect, useRef, useState } from 'react';
import type { NavTab } from '../components/Sidebar';

export interface NavStateSnapshot {
  activeTab: NavTab;
  tradeDate: string;
  workbenchStock: string;
  drawerStock: string | null;
  activeConcept: string | null;
}

export interface NavEntry {
  id: number;
  timestamp: string;
  label: string;
  kind: 'tab' | 'stock' | 'drawer' | 'concept' | 'date';
  state: NavStateSnapshot;
}

function sameState(a: NavStateSnapshot, b: NavStateSnapshot): boolean {
  return (
    a.activeTab === b.activeTab &&
    a.tradeDate === b.tradeDate &&
    a.workbenchStock === b.workbenchStock &&
    a.drawerStock === b.drawerStock &&
    a.activeConcept === b.activeConcept
  );
}

function nowTimeStr(): string {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
}

export function useNavHistory(onRestore: (state: NavStateSnapshot) => void) {
  const [entries, setEntries] = useState<NavEntry[]>([]);
  const [cursor, setCursor] = useState<number>(-1);

  const entriesRef = useRef<NavEntry[]>([]);
  const cursorRef = useRef<number>(-1);
  const nextIdRef = useRef<number>(1);
  const restoringRef = useRef<boolean>(false);
  const onRestoreRef = useRef(onRestore);
  onRestoreRef.current = onRestore;

  const commit = useCallback((nextEntries: NavEntry[], nextCursor: number) => {
    entriesRef.current = nextEntries;
    cursorRef.current = nextCursor;
    setEntries(nextEntries);
    setCursor(nextCursor);
  }, []);

  const pushEntry = useCallback(
    (label: string, kind: NavEntry['kind'], state: NavStateSnapshot) => {
      if (restoringRef.current) return;
      const curList = entriesRef.current;
      const curIdx = cursorRef.current;
      if (curIdx >= 0 && curList[curIdx] && sameState(curList[curIdx].state, state)) {
        return;
      }

      const id = nextIdRef.current++;
      const entry: NavEntry = {
        id,
        timestamp: nowTimeStr(),
        label,
        kind,
        state: { ...state },
      };

      const base = curIdx >= 0 ? curList.slice(0, curIdx + 1) : [];
      const next = [...base, entry].slice(-40);
      const nextIdx = next.length - 1;
      commit(next, nextIdx);

      try {
        window.history.pushState({ alphareviewNavId: id }, '', `#step-${id}`);
      } catch {
        // Ignore history restrictions in sandboxed contexts
      }
    },
    [commit],
  );

  const restoreAt = useCallback(
    (targetIdx: number, syncBrowser = true) => {
      const list = entriesRef.current;
      if (targetIdx < 0 || targetIdx >= list.length) return;
      const target = list[targetIdx];
      restoringRef.current = true;
      commit(list, targetIdx);
      onRestoreRef.current(target.state);
      if (syncBrowser) {
        try {
          window.history.replaceState({ alphareviewNavId: target.id }, '', `#step-${target.id}`);
        } catch {}
      }
      setTimeout(() => {
        restoringRef.current = false;
      }, 0);
    },
    [commit],
  );

  const goBack = useCallback(() => {
    if (cursorRef.current > 0) {
      restoreAt(cursorRef.current - 1, true);
    }
  }, [restoreAt]);

  const goForward = useCallback(() => {
    if (cursorRef.current >= 0 && cursorRef.current < entriesRef.current.length - 1) {
      restoreAt(cursorRef.current + 1, true);
    }
  }, [restoreAt]);

  const jumpToIndex = useCallback(
    (idx: number) => {
      restoreAt(idx, true);
    },
    [restoreAt],
  );

  // Sync browser Back/Forward & mouse side buttons
  useEffect(() => {
    const onPopState = (e: PopStateEvent) => {
      const navId = e.state?.alphareviewNavId;
      if (!navId) return;
      const idx = entriesRef.current.findIndex((x) => x.id === navId);
      if (idx >= 0 && idx !== cursorRef.current) {
        restoreAt(idx, false);
      }
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [restoreAt]);

  // Global keyboard shortcuts: Cmd+[ / Cmd+] or Alt+Left / Alt+Right
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if ((e.metaKey && e.key === '[') || (e.altKey && e.key === 'ArrowLeft')) {
        if (cursorRef.current > 0) {
          e.preventDefault();
          goBack();
        }
      } else if ((e.metaKey && e.key === ']') || (e.altKey && e.key === 'ArrowRight')) {
        if (cursorRef.current >= 0 && cursorRef.current < entriesRef.current.length - 1) {
          e.preventDefault();
          goForward();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [goBack, goForward]);

  return {
    entries,
    cursor,
    canGoBack: cursor > 0,
    canGoForward: cursor >= 0 && cursor < entries.length - 1,
    pushEntry,
    goBack,
    goForward,
    jumpToIndex,
  };
}
