// The run a store manager follows is remembered per store for this browser tab.

const RUN_KEY = "servewell.store.run.";

export function storedRun(storeId: string): string | null {
  try {
    return window.sessionStorage.getItem(RUN_KEY + storeId);
  } catch {
    return null;
  }
}

export function rememberRun(storeId: string, runId: string | null) {
  try {
    if (runId) window.sessionStorage.setItem(RUN_KEY + storeId, runId);
    else window.sessionStorage.removeItem(RUN_KEY + storeId);
  } catch {
    // Remembering the run is a convenience only.
  }
}
