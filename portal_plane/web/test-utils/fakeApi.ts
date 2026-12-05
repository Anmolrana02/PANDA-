// A fake API client for component tests: only the given calls exist; any
// other call fails the test loudly.
import { vi } from "vitest";

import type { PandaApi } from "@/lib/api";

export function fakeApi(calls: Partial<PandaApi>): PandaApi {
  return new Proxy(calls as PandaApi, {
    get(target, name: string) {
      if (name in target) return target[name as keyof PandaApi];
      return vi.fn(() => {
        throw new Error(`unexpected API call: ${name}`);
      });
    },
  });
}
