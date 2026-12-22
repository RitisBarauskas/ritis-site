/** Talking to the site's API (api/src/ritis_api/http): what a failure means, and when to give up. */
export type Failure =
  | 'invalid'
  | 'not_found'
  | 'conflict'
  | 'provider_down'
  | 'owner_away'
  | 'rate_limited'
  | 'timeout'
  | 'network'
  | 'server';

// The API names each failure in `detail`; a proxy or a host in front of it answers with the
// same HTTP statuses, so the status alone says little.
const FAILURE_BY_DETAIL: ReadonlyMap<string, Failure> = new Map([
  ['booking_not_found', 'not_found'],
  ['booking_conflict', 'conflict'],
  ['booking_busy', 'conflict'],
  ['payment_provider_unavailable', 'provider_down'],
  ['owner_not_reached', 'owner_away'],
]);

const TIMEOUT_MS = 20_000;

export class ApiError extends Error {
  constructor(readonly failure: Failure) {
    super(failure);
  }

  /** An error that did not come from talking to the API is a bug of ours, and reads so. */
  static failureOf(error: unknown): Failure {
    return error instanceof ApiError ? error.failure : 'server';
  }
}

export interface Answer {
  status: number;
  /** The JSON of the answer; null when it is something else. */
  body: unknown;
  headers: Headers;
}

/** The API's answer to a request it took; anything else is an ApiError. */
export async function ask(url: string, init: RequestInit): Promise<Answer> {
  // AbortSignal.timeout is missing from browsers still in use (Safari before 16, and the in-app
  // browsers built on it).
  const abort = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    abort.abort();
  }, TIMEOUT_MS);
  const lost = () => new ApiError(timedOut ? 'timeout' : 'network');
  try {
    let response: Response;
    try {
      response = await fetch(url, { ...init, signal: abort.signal });
    } catch {
      throw lost();
    }
    const body: unknown = await response.json().catch((error: unknown) => {
      // Not JSON is an answer to judge below; a body cut off on the way is a lost connection.
      if (error instanceof SyntaxError) return null;
      throw lost();
    });
    if (!response.ok) throw new ApiError(failureIn(response.status, body));
    return { status: response.status, body, headers: response.headers };
  } finally {
    clearTimeout(timer);
  }
}

function failureIn(status: number, body: unknown): Failure {
  // Busy means the same whoever says it: Cloud Run answers 429 itself when every instance is.
  if (status === 429) return 'rate_limited';
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return FAILURE_BY_DETAIL.get(detail) ?? 'server';
  // FastAPI's own validation answer: a list of the fields that failed.
  if (status === 422 && Array.isArray(detail)) return 'invalid';
  return 'server';
}
