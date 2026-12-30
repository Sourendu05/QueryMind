// Talking to the API. The access key lives only in this variable: it is never saved,
// so closing or refreshing the page signs out.

let key = "";
let onSignOut = () => {};
let clockError = 0;

export function setKey(value: string) {
  key = value;
}

export function whenSignedOut(action: () => void) {
  onSignOut = action;
}

/** The server's time. A computer with a wrong clock must not see a wrong time left. */
export function serverNow(): number {
  return Date.now() + clockError;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
  /** The API did not answer. It may be starting again, so reading can be tried later. */
  get noAnswer() {
    return [0, 502, 503, 504].includes(this.status);
  }
}

/** A friendly message for a failed request. */
function explain(status: number, detail: unknown, reading = false): string {
  if (status === 401) return "That access key was not accepted.";
  if (status === 422) return "Please check what you typed: it is too short or too long.";
  if (typeof detail === "string") return `${detail[0].toUpperCase()}${detail.slice(1)}.`;
  if ([0, 502, 504].includes(status))
    return reading ? "This could not be read. It is tried again when the API answers."
      : "The API is not answering. If you started something, look at the earlier cases before you try again.";
  return `Something went wrong in the API (error ${status}). Try again.`;
}

export async function api<T>(method: string, path: string, body?: object): Promise<T> {
  // A browser refuses to send other characters in a header, and no real key has them.
  if (!/^[\x21-\x7e]+$/.test(key)) throw new ApiError(401, explain(401, null));
  let status = 0;
  let reply = null;
  try {
    const response = await fetch(`/api${path}`, {
      method,
      headers: { "X-API-Key": key, ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body),
    });
    status = response.status;
    const date = response.headers.get("Date");
    if (date) clockError = Date.parse(date) - Date.now();
    reply = await response.json();
    if (response.ok) return reply as T;
  } catch {
    if (status >= 200 && status < 300) status = 0; // the answer was cut off
  }
  if (status === 401) onSignOut();
  throw new ApiError(status, explain(status, reply?.detail, method === "GET" && path !== "/me"));
}

export function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something went wrong on this page.";
}
