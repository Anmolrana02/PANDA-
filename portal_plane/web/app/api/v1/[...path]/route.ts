// The browser's only way to the portal API (spec P2 A3): /api/v1/* is
// forwarded to PANDA_API_URL. The work is in lib/forward.ts.
import { apiUrlFromEnv, forward } from "@/lib/forward";

type Context = { params: Promise<{ path: string[] }> };

async function handle(
  request: Request,
  { params }: Context,
): Promise<Response> {
  const { path } = await params;
  return forward(request, path, { apiUrl: apiUrlFromEnv() });
}

export const GET = handle;
export const POST = handle;
