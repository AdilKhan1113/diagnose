import type { DiagnoseEvent, Meta, StartOptions } from "./types";

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = (await res.json()) as { error?: string };
      if (body.error) detail = body.error;
    } catch {
      // not JSON
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchMeta(): Promise<Meta> {
  return json<Meta>(await fetch("/api/meta"));
}

export async function startSession(opts: StartOptions): Promise<string> {
  const res = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(opts),
  });
  return (await json<{ id: string }>(res)).id;
}

/** Subscribe to a session's server-sent events. Returns a function that stops listening. */
export function subscribe(
  id: string,
  onEvent: (ev: DiagnoseEvent) => void,
  onError: (message: string) => void,
): () => void {
  const source = new EventSource(`/api/sessions/${id}/events`);
  let finished = false;
  const handle = (msg: MessageEvent<string>) => {
    const ev = JSON.parse(msg.data) as DiagnoseEvent;
    if (ev.type === "finished" || ev.type === "error") {
      finished = true;
      source.close();
    }
    onEvent(ev);
  };
  for (const type of ["started", "chose", "observed", "finished", "error"]) {
    source.addEventListener(type, handle as EventListener);
  }
  source.onerror = () => {
    if (!finished) {
      // EventSource reconnects by itself (with Last-Event-ID); only give up if the server is gone.
      if (source.readyState === EventSource.CLOSED) onError("Lost the connection to the local Diagnose server.");
    }
  };
  return () => source.close();
}

export async function fetchReport(id: string, format: "md" | "html" | "json", redact: boolean): Promise<string> {
  const res = await fetch(`/api/sessions/${id}/report?format=${format}&redact=${redact}`);
  if (!res.ok) throw new Error(`Report not available (${res.status})`);
  return res.text();
}
