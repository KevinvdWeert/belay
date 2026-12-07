import { sleep } from "./sleep";

const MAX_ATTEMPTS = 5;

export async function retryWebhook(url: string, body: unknown): Promise<void> {
  for (let i = 0; i < MAX_ATTEMPTS; i++) {
    const res = await fetch(url, { method: "POST", body: JSON.stringify(body) });
    if (res.ok) return;
    await sleep(2 ** i * 1000);
  }
}

export const backoff = (n: number) => 2 ** n * 1000;

interface Hook {
  url: string;
}

type HookId = string;
