// Use the same backend in development and in the packaged desktop app.
export function localBackendOrigin(value: string | undefined): string {
    const url = new URL(value ?? 'http://127.0.0.1:8760');
    if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
        || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
        throw new Error('Configure a local HTTP backend origin, for example http://127.0.0.1:8766.');
    }
    return url.origin;
}

export const API_BASE = localBackendOrigin(import.meta.env?.VITE_KONNECT_BACKEND_URL);

export async function apiFetch(input: string, options: RequestInit = {}): Promise<Response> {
    const url = input.startsWith('/api') ? `${API_BASE}${input}` : input;
    const timeout = AbortSignal.timeout(options.method && options.method !== 'GET' ? 600_000 : 60_000);
    const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
    try {
        return await fetch(url, { ...options, signal });
    } catch (error) {
        if (options.signal?.aborted) throw error;
        if (timeout.aborted) throw new Error('The local backend took too long to respond. Please retry.');
        throw new Error(`Cannot reach the configured local backend at ${API_BASE}. Start that backend, then retry.`);
    }
}
