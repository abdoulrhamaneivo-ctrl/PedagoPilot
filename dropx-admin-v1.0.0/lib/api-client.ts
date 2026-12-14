export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type ErrorPayload = {
  message?: string;
  detail?: string | Record<string, unknown>;
  code?: string;
  request_id?: string;
  errors?: unknown;
};

let csrfToken: string | null = null;
let csrfTokenRequest: Promise<string> | null = null;

export function createUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  try {
    crypto.getRandomValues(bytes);
  } catch {
    for (let index = 0; index < bytes.length; index += 1)
      bytes[index] = Math.floor(Math.random() * 256);
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

async function getCsrfToken(forceRefresh = false): Promise<string> {
  if (forceRefresh) {
    csrfToken = null;
    csrfTokenRequest = null;
  }
  if (csrfToken) return csrfToken;
  if (!csrfTokenRequest) {
    csrfTokenRequest = (async () => {
      const response = await fetch("/api/v1/auth/csrf/", {
        credentials: "same-origin",
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw await toApiError(response);
      const body = (await response.json()) as { csrf_token?: string };
      if (!body.csrf_token) throw new Error("Le serveur n’a pas fourni le jeton CSRF.");
      csrfToken = body.csrf_token;
      return csrfToken;
    })().catch((cause: unknown) => {
      csrfTokenRequest = null;
      throw cause;
    });
  }
  return csrfTokenRequest;
}

// Start waking the API while the user enters their credentials on Render Free.
export async function prepareApiSession(): Promise<void> {
  await getCsrfToken();
}

async function sendWithCsrf(url: string, init: RequestInit, headers: Headers): Promise<Response> {
  headers.set("X-CSRFToken", await getCsrfToken());
  const response = await fetch(url, { ...init, headers });
  if (response.status !== 403) return response;

  const errorBody = await response.clone().text();
  if (!/csrf/i.test(errorBody)) return response;

  // Django rotates the CSRF cookie when a session is established. Refresh once
  // for this request so a stale tab cannot keep sending the pre-login token.
  headers.set("X-CSRFToken", await getCsrfToken(true));
  return fetch(url, { ...init, headers });
}

function friendlyDetail(detail: ErrorPayload["detail"]): string | undefined {
  if (typeof detail === "string") return detail;
  if (!detail || typeof detail !== "object") return undefined;
  for (const value of Object.values(detail)) {
    if (typeof value === "string") return value;
    if (Array.isArray(value) && typeof value[0] === "string") return value[0];
  }
  return undefined;
}

async function toApiError(response: Response): Promise<ApiError> {
  let payload: ErrorPayload = {};
  try {
    payload = (await response.json()) as ErrorPayload;
  } catch {
    // Some infrastructure errors are plain text or empty responses.
  }
  const message =
    payload.message ??
    friendlyDetail(payload.detail) ??
    (typeof payload.errors === "string" ? payload.errors : undefined) ??
    `Le serveur a répondu avec le code ${response.status}.`;
  return new ApiError(message, response.status, payload.code, payload.request_id);
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  headers.set("Accept", headers.get("Accept") ?? "application/json");
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const url = `/api/v1/${path.replace(/^\//, "")}`;
  const requestInit: RequestInit = {
    ...init,
    method,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  };
  const response =
    method !== "GET" && method !== "HEAD" && method !== "OPTIONS"
      ? await sendWithCsrf(url, requestInit, headers)
      : await fetch(url, requestInit);
  if (!response.ok) throw await toApiError(response);
  if (path.replace(/^\//, "").startsWith("auth/login/")) invalidateCsrfToken();
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function apiStream(path: string, init: RequestInit): Promise<Response> {
  const headers = new Headers(init.headers);
  // DRF negotiates a JSON renderer before the view returns its manually streamed SSE body.
  // Asking for text/event-stream here makes DRF reject the request before it reaches the view.
  headers.set("Accept", "application/json");
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const url = `/api/v1/${path.replace(/^\//, "")}`;
  const response = await sendWithCsrf(
    url,
    {
      ...init,
      method: init.method ?? "POST",
      headers,
      credentials: "same-origin",
      cache: "no-store",
    },
    headers,
  );
  if (!response.ok) throw await toApiError(response);
  return response;
}

export function invalidateCsrfToken() {
  csrfToken = null;
  csrfTokenRequest = null;
}

export function messageForError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Votre session a expiré. Reconnectez-vous pour continuer.";
    if (error.code === "ROLE_NOT_ALLOWED") {
      return "Cette action n’est pas disponible pour le rôle de votre compte.";
    }
    if (error.code === "ACTIVE_ASSIGNMENT_REQUIRED") {
      return "Aucune affectation active n’est liée à votre compte. Demandez à l’administrateur de vérifier votre affectation.";
    }
    if (error.code === "PASSWORD_CHANGE_REQUIRED") {
      return "Changez votre mot de passe provisoire avant d’utiliser la plateforme.";
    }
    if (error.status === 403)
      return error.message || "Cette action est refusée par les règles d’accès.";
    if (error.status === 409) {
      if (error.message.toLowerCase().includes("completed or partially completed session")) {
        return "Cette séance a déjà été déclarée effectuée ou partiellement effectuée. Son planning est verrouillé.";
      }
      if (error.code === "ASSIGNMENT_CONFLICT") {
        return "Une affectation identique existe déjà. Si elle a été terminée aujourd’hui, annulez sa fin dans l’historique des affectations ; sinon créez une nouvelle affectation à partir d’aujourd’hui.";
      }
      if (error.code === "DECLARATION_CONFLICT" && error.message.toLowerCase().includes("schedule changed")) {
        return "Le planning a changé depuis son ouverture. Actualisez la page avant de réessayer.";
      }
      return error.message || "Cette opération entre en conflit avec l’état actuel. Actualisez les données puis réessayez.";
    }
    if (
      error.status === 422 &&
      error.message.toLowerCase().includes("only an assignment ended today can be reopened")
    ) {
      return "Cette affectation a été terminée un autre jour. Créez une nouvelle affectation à partir d’aujourd’hui pour conserver l’historique.";
    }
    if (error.status === 429)
      return "Trop de demandes rapprochées. Attendez un instant puis réessayez.";
    if (error.code === "IMPORT_SCANNER_UNAVAILABLE") {
      return "Le contrôle antivirus ClamAV n’est pas disponible sur le serveur. Le PDF n’a pas été envoyé; l’administrateur doit raccorder un scanner avant les imports.";
    }
    if (error.status >= 500) {
      return error.requestId
        ? `Erreur technique du serveur. Référence de suivi : ${error.requestId}.`
        : "Erreur technique du serveur. Réessayez dans un instant.";
    }
    return error.message;
  }
  if (error instanceof TypeError)
    return "Le serveur est injoignable. Vérifiez que le backend est démarré.";
  return error instanceof Error ? error.message : "Une erreur inattendue est survenue.";
}
